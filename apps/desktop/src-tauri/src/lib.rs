//! MusicalLab Studio desktop shell: window, engine supervisor and authenticated proxy.

mod engine;
#[cfg(windows)]
mod winjob;

use std::path::{Path, PathBuf};
use std::sync::Arc;

use serde_json::Value;
use tauri::{Manager, RunEvent, State};
use tauri_plugin_log::{RotationStrategy, Target, TargetKind, TimezoneStrategy};

use engine::{EngineCommand, EngineStatus, ProxyResponse, Supervisor};

type SupervisorState<'a> = State<'a, Arc<Supervisor>>;

#[tauri::command]
fn engine_status(supervisor: SupervisorState<'_>) -> EngineStatus {
    supervisor.status()
}

#[tauri::command]
async fn engine_request(
    supervisor: SupervisorState<'_>,
    method: String,
    path: String,
    body: Option<Value>,
) -> Result<ProxyResponse, String> {
    supervisor.request(&method, &path, body).await
}

#[tauri::command]
async fn engine_restart(supervisor: SupervisorState<'_>) -> Result<EngineStatus, String> {
    let supervisor = Arc::clone(supervisor.inner());
    tauri::async_runtime::spawn_blocking(move || {
        supervisor.stop();
        supervisor.start();
        supervisor.status()
    })
    .await
    .map_err(|err| format!("restart failed: {err}"))
}

/// Largest text the WebView may ask to save (a chord chart is a few KB).
const MAX_EXPORT_BYTES: usize = 2 * 1024 * 1024;

/// Saves a text export (Phase 06: chord chart) where the user chooses in the native save dialog.
/// The WebView passes only a suggested file name and the text, never a path: the path comes from
/// the dialog, the extension is forced to .txt, and nothing else on disk can be written this way.
/// Ok(None) when the user cancels.
#[tauri::command]
async fn save_text_file(app: tauri::AppHandle, suggested_name: String, contents: String) -> Result<Option<String>, String> {
    if contents.len() > MAX_EXPORT_BYTES {
        return Err("Texto grande demais para exportar.".into());
    }
    let name = safe_file_name(&suggested_name);
    tauri::async_runtime::spawn_blocking(move || {
        use tauri_plugin_dialog::DialogExt;
        let Some(chosen) = app.dialog().file().set_file_name(&name).add_filter("Texto", &["txt"]).blocking_save_file() else {
            return Ok(None);
        };
        let mut path = chosen.into_path().map_err(|err| format!("Caminho inválido: {err}"))?;
        if !path.extension().is_some_and(|ext| ext.eq_ignore_ascii_case("txt")) {
            path.set_extension("txt");
        }
        // UTF-8 with BOM: Windows editors then never guess another encoding for the accents.
        let mut bytes = Vec::with_capacity(contents.len() + 3);
        bytes.extend_from_slice(b"\xEF\xBB\xBF");
        bytes.extend_from_slice(contents.as_bytes());
        std::fs::write(&path, bytes).map_err(|err| format!("Falha ao gravar {}: {err}", path.display()))?;
        log::info!("Exported a text file ({} bytes)", contents.len());
        Ok(Some(path.display().to_string()))
    })
    .await
    .map_err(|err| format!("export failed: {err}"))?
}

/// A file name Windows accepts: no path separators or reserved characters, at most 100 chars.
fn safe_file_name(name: &str) -> String {
    let cleaned: String = name
        .chars()
        .filter(|c| !matches!(c, '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*') && !c.is_control())
        .take(100)
        .collect();
    let trimmed = cleaned.trim().trim_end_matches(['.', ' ']);
    if trimmed.is_empty() {
        "cifra.txt".into()
    } else {
        trimmed.into()
    }
}

/// The packaged engine runtime (ADR-021, built by infrastructure/scripts/build_engine_runtime.py):
/// embedded CPython whose `._pth` limits sys.path to the runtime, `-I` (isolated: no PYTHON* env,
/// no user site, no script/cwd on sys.path), the LGPL FFmpeg next to it.
fn packaged_engine(dir: &Path) -> Result<EngineCommand, String> {
    let python = dir.join("python").join("python.exe");
    let app = dir.join("app");
    let ffmpeg = dir.join("ffmpeg");
    if !python.is_file() || !app.join("musicallab_engine").is_dir() || !ffmpeg.join("ffmpeg.exe").is_file() {
        return Err(format!("Motor do MusicalLab incompleto em {}. Reinstale o aplicativo.", dir.display()));
    }
    let strip = |p: PathBuf| -> String {
        // canonicalize() returns \\?\ paths on Windows; plain ones keep Python and FFmpeg happy.
        let s = p.to_string_lossy().into_owned();
        s.strip_prefix(r"\\?\").map(str::to_owned).unwrap_or(s)
    };
    let canonical = |p: &Path| p.canonicalize().map(strip).map_err(|err| err.to_string());
    Ok(EngineCommand {
        program: PathBuf::from(canonical(&python)?),
        args: vec!["-I".into(), "-m".into(), "musicallab_engine".into()],
        cwd: PathBuf::from(canonical(&app)?),
        env: vec![
            ("MLAB_ENGINE_PACKAGED".into(), "1".into()),
            ("MLAB_FFMPEG_DIR".into(), canonical(&ffmpeg)?),
        ],
    })
}

/// Development: the project venv, by absolute path, or the packaged runtime when MLAB_ENGINE_DIR
/// points to one (to test build/engine from the dev app). Release: the runtime in the resources.
fn engine_command(resource_dir: Option<PathBuf>) -> Result<EngineCommand, String> {
    if cfg!(debug_assertions) {
        if let Some(dir) = std::env::var_os("MLAB_ENGINE_DIR") {
            return packaged_engine(Path::new(&dir));
        }
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../engines/ai-engine");
        let python = if cfg!(windows) {
            root.join(".venv/Scripts/python.exe")
        } else {
            root.join(".venv/bin/python")
        };
        let python = python
            .canonicalize()
            .map_err(|_| format!("Python do motor não encontrado em {}. Crie o venv (docs/development).", python.display()))?;
        let cwd = root.canonicalize().map_err(|err| err.to_string())?;
        Ok(EngineCommand { program: python, args: vec!["-m".into(), "musicallab_engine".into()], cwd, env: Vec::new() })
    } else {
        let dir = resource_dir.ok_or("Pasta de recursos do aplicativo não encontrada.")?;
        packaged_engine(&dir.join("engine"))
    }
}

fn data_dir(app: &tauri::App) -> Result<PathBuf, Box<dyn std::error::Error>> {
    // %LOCALAPPDATA%\com.musicallab.studio on Windows: large, machine-local data must not roam.
    let dir = app.path().app_local_data_dir()?;
    std::fs::create_dir_all(dir.join("logs"))?;
    Ok(dir)
}

pub fn run() {
    #[cfg(windows)]
    winjob::kill_children_with_app();

    let app = tauri::Builder::default()
        .plugin(
            tauri_plugin_log::Builder::new()
                .clear_targets()
                // app_log_dir == <app_local_data_dir>\logs on Windows, next to engine.log
                .target(Target::new(TargetKind::LogDir { file_name: Some("app".into()) }))
                .target(Target::new(TargetKind::Stderr))
                .level(log::LevelFilter::Info)
                .timezone_strategy(TimezoneStrategy::UseLocal) // same clock as engine.log
                .max_file_size(5 * 1024 * 1024)
                .rotation_strategy(RotationStrategy::KeepSome(5))
                .build(),
        )
        // Native open-file dialog only (capability: dialog:allow-open). The chosen path is sent to
        // the engine, which validates it before reading (security.validate_source_path). The save
        // dialog is opened from Rust only (save_text_file), never by the WebView.
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            let dir = data_dir(app)?;
            let supervisor = Supervisor::new(engine_command(app.path().resource_dir().ok()), dir);
            app.manage(Arc::clone(&supervisor));
            std::thread::spawn(move || supervisor.start());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![engine_status, engine_request, engine_restart, save_text_file])
        .build(tauri::generate_context!())
        .expect("failed to build MusicalLab Studio");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            if let Some(supervisor) = handle.try_state::<Arc<Supervisor>>() {
                supervisor.stop();
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::safe_file_name;

    #[test]
    fn export_names_cannot_escape_the_chosen_folder() {
        assert_eq!(safe_file_name("Laços (C).txt"), "Laços (C).txt");
        assert_eq!(safe_file_name(r"..\..\Windows\win.ini"), "....Windowswin.ini");
        assert_eq!(safe_file_name("a/b:c*d?e\"f<g>h|i"), "abcdefghi");
        assert_eq!(safe_file_name(" .. "), "cifra.txt");
        assert_eq!(safe_file_name("x\u{0}y\n"), "xy");
        assert_eq!(safe_file_name(&"z".repeat(300)).len(), 100);
    }
}
