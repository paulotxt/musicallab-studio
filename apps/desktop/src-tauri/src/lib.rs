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

/// Development: the project venv, by absolute path. Release: the PyInstaller sidecar (Phase 07).
fn engine_command() -> Result<EngineCommand, String> {
    if cfg!(debug_assertions) {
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
        Ok(EngineCommand { program: python, args: vec!["-m".into(), "musicallab_engine".into()], cwd })
    } else {
        Err("Esta build de release ainda não inclui o motor empacotado (sidecar previsto para a Fase 07).".into())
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
        // the engine, which validates it before reading (security.validate_source_path).
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            let dir = data_dir(app)?;
            let supervisor = Supervisor::new(engine_command(), dir);
            app.manage(Arc::clone(&supervisor));
            std::thread::spawn(move || supervisor.start());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![engine_status, engine_request, engine_restart])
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
