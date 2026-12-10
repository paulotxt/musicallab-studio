//! Starts, watches and stops the Python engine process (ADR-004).

use std::io::{BufRead, BufReader, Read};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread;
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::Value;

use super::handshake::{parse_event, EngineEvent};
use super::proxy::{validate_method, validate_path};
use super::token::generate_token;

const HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(60);
const GRACEFUL_STOP_TIMEOUT: Duration = Duration::from_secs(5);
const REQUEST_TIMEOUT: Duration = Duration::from_secs(120);

/// Lines of a child pipe, decoded lossily. `BufRead::lines` stops at the first invalid UTF-8
/// byte; a reader that stops leaves the pipe undrained and the engine blocks on its next write.
fn lossy_lines<R: Read>(reader: R) -> impl Iterator<Item = String> {
    let mut reader = BufReader::new(reader);
    let mut buf = Vec::new();
    std::iter::from_fn(move || {
        buf.clear();
        match reader.read_until(b'\n', &mut buf) {
            Ok(0) | Err(_) => None,
            Ok(_) => Some(String::from_utf8_lossy(&buf).trim_end_matches(['\r', '\n']).to_owned()),
        }
    })
}

/// How to launch the engine. In development it is the project venv's python, by absolute path
/// (never via PATH: on Windows `python` may resolve to the Microsoft Store stub). In release it is
/// the embedded CPython of the engine runtime shipped as a resource (ADR-021).
#[derive(Debug, Clone)]
pub struct EngineCommand {
    pub program: PathBuf,
    pub args: Vec<String>,
    pub cwd: PathBuf,
    /// Extra environment for the engine (packaged runtime: MLAB_ENGINE_PACKAGED, MLAB_FFMPEG_DIR).
    pub env: Vec<(String, String)>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum EngineState {
    Starting,
    Ready,
    Failed,
    Stopped,
}

#[derive(Debug, Clone, Serialize)]
pub struct EngineStatus {
    pub state: EngineState,
    pub version: Option<String>,
    pub pid: Option<u32>,
    pub data_dir: Option<String>,
    pub error: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct ProxyResponse {
    pub status: u16,
    pub body: Value,
}

struct Inner {
    state: EngineState,
    generation: u64,
    token: String,
    port: Option<u16>,
    engine_pid: Option<u32>,
    version: Option<String>,
    error: Option<String>,
    child: Option<Child>,
    stdin: Option<ChildStdin>,
}

pub struct Supervisor {
    command: Result<EngineCommand, String>,
    data_dir: PathBuf,
    inner: Mutex<Inner>,
    client: reqwest::Client,
}

impl Supervisor {
    pub fn new(command: Result<EngineCommand, String>, data_dir: PathBuf) -> Arc<Self> {
        let client = reqwest::Client::builder()
            .timeout(REQUEST_TIMEOUT)
            .no_proxy()
            .build()
            .expect("HTTP client");
        Arc::new(Self {
            command,
            data_dir,
            inner: Mutex::new(Inner {
                state: EngineState::Stopped,
                generation: 0,
                token: String::new(),
                port: None,
                engine_pid: None,
                version: None,
                error: None,
                child: None,
                stdin: None,
            }),
            client,
        })
    }

    fn lock(&self) -> MutexGuard<'_, Inner> {
        self.inner.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    pub fn status(&self) -> EngineStatus {
        let inner = self.lock();
        EngineStatus {
            state: inner.state,
            version: inner.version.clone(),
            pid: inner.engine_pid,
            data_dir: Some(self.data_dir.display().to_string()),
            error: inner.error.clone(),
        }
    }

    /// Spawns the engine. Returns immediately; readiness arrives through the handshake thread.
    pub fn start(self: &Arc<Self>) {
        let command = match &self.command {
            Ok(command) => command.clone(),
            Err(reason) => {
                self.fail(None, reason.clone());
                return;
            }
        };
        let token = match generate_token() {
            Ok(token) => token,
            Err(err) => {
                self.fail(None, format!("could not generate session token: {err}"));
                return;
            }
        };

        let mut cmd = Command::new(&command.program);
        cmd.args(&command.args)
            .current_dir(&command.cwd)
            .env("MLAB_SESSION_TOKEN", &token)
            .env("MLAB_DATA_DIR", &self.data_dir)
            .env("MLAB_PARENT_PID", std::process::id().to_string())
            .env("MLAB_WATCH_STDIN", "1")
            .env("PYTHONUNBUFFERED", "1")
            .env("PYTHONIOENCODING", "utf-8")
            .env("OTEL_SDK_DISABLED", "true")
            .env_remove("PYTHONHOME")
            .env_remove("PYTHONPATH")
            .envs(command.env.iter().map(|(k, v)| (k.as_str(), v.as_str())))
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        for (key, _) in std::env::vars_os() {
            if key.to_string_lossy().starts_with("OTEL_") && key != "OTEL_SDK_DISABLED" {
                cmd.env_remove(key);
            }
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let generation = {
            let mut inner = self.lock();
            inner.generation += 1;
            inner.state = EngineState::Starting;
            inner.token = token;
            inner.port = None;
            inner.engine_pid = None;
            inner.version = None;
            inner.error = None;
            inner.generation
        };

        let mut child = match cmd.spawn() {
            Ok(child) => child,
            Err(err) => {
                self.fail(Some(generation), format!("could not start engine {:?}: {err}", command.program));
                return;
            }
        };
        log::info!("engine process spawned (pid {})", child.id());

        let stdout = child.stdout.take().expect("piped stdout");
        let stderr = child.stderr.take().expect("piped stderr");
        {
            let mut inner = self.lock();
            inner.stdin = child.stdin.take();
            inner.child = Some(child);
        }

        let this = Arc::clone(self);
        thread::Builder::new()
            .name("engine-stdout".into())
            .spawn(move || this.read_stdout(generation, stdout))
            .expect("spawn stdout reader");

        thread::Builder::new()
            .name("engine-stderr".into())
            .spawn(move || {
                for line in lossy_lines(stderr) {
                    log::info!(target: "engine", "{line}");
                }
            })
            .expect("spawn stderr reader");

        let this = Arc::clone(self);
        thread::Builder::new()
            .name("engine-handshake-timeout".into())
            .spawn(move || {
                thread::sleep(HANDSHAKE_TIMEOUT);
                let timed_out = {
                    let inner = this.lock();
                    inner.generation == generation && inner.state == EngineState::Starting
                };
                if timed_out {
                    this.fail(Some(generation), "engine did not report ready within 60 s".into());
                    this.stop();
                }
            })
            .expect("spawn timeout watcher");
    }

    fn read_stdout(&self, generation: u64, stdout: std::process::ChildStdout) {
        for line in lossy_lines(stdout) {
            match parse_event(&line) {
                Some(EngineEvent::Ready { port, pid, version, api }) => {
                    let mut inner = self.lock();
                    if inner.generation != generation {
                        return;
                    }
                    log::info!("engine ready: port {port}, pid {pid}, version {version}, api {api}");
                    inner.state = EngineState::Ready;
                    inner.port = Some(port);
                    inner.engine_pid = Some(pid);
                    inner.version = Some(version);
                }
                Some(EngineEvent::Fatal { message }) => {
                    log::error!("engine fatal: {message}");
                    self.fail(Some(generation), message);
                }
                None => log::debug!(target: "engine", "stdout: {line}"),
            }
        }
        let mut inner = self.lock();
        if inner.generation == generation && matches!(inner.state, EngineState::Starting | EngineState::Ready) {
            inner.state = EngineState::Failed;
            inner.port = None;
            inner.error.get_or_insert_with(|| "engine process exited unexpectedly".into());
            log::error!("engine process exited unexpectedly");
        }
    }

    fn fail(&self, generation: Option<u64>, message: String) {
        let mut inner = self.lock();
        if generation.is_some_and(|g| g != inner.generation) {
            return;
        }
        inner.state = EngineState::Failed;
        inner.port = None;
        inner.error = Some(message);
    }

    /// Closes the engine's stdin (it exits on EOF), waits, then force-kills the process tree.
    pub fn stop(&self) {
        let (child, stdin) = {
            let mut inner = self.lock();
            inner.generation += 1; // detach reader threads of the old process
            if inner.state != EngineState::Failed {
                inner.state = EngineState::Stopped;
            }
            inner.port = None;
            (inner.child.take(), inner.stdin.take())
        };
        drop(stdin);
        let Some(mut child) = child else { return };

        let deadline = Instant::now() + GRACEFUL_STOP_TIMEOUT;
        while Instant::now() < deadline {
            match child.try_wait() {
                Ok(Some(status)) => {
                    log::info!("engine exited: {status}");
                    return;
                }
                Ok(None) => thread::sleep(Duration::from_millis(50)),
                Err(err) => {
                    log::warn!("engine wait failed: {err}");
                    break;
                }
            }
        }
        log::warn!("engine did not exit in time; killing process tree");
        kill_tree(&mut child);
    }

    pub async fn request(&self, method: &str, path: &str, body: Option<Value>) -> Result<ProxyResponse, String> {
        let method = validate_method(method)?;
        validate_path(path)?;
        let (port, token) = {
            let inner = self.lock();
            match (inner.state, inner.port) {
                (EngineState::Ready, Some(port)) => (port, inner.token.clone()),
                (state, _) => return Err(format!("engine not ready ({state:?})")),
            }
        };

        let mut request = self
            .client
            .request(method, format!("http://127.0.0.1:{port}{path}"))
            .bearer_auth(token);
        if let Some(body) = body.filter(|b| !b.is_null()) {
            request = request.json(&body);
        }
        let response = request.send().await.map_err(|err| format!("engine request failed: {err}"))?;
        let status = response.status().as_u16();
        let text = response.text().await.map_err(|err| format!("engine response unreadable: {err}"))?;
        let body = if text.is_empty() {
            Value::Null
        } else {
            serde_json::from_str(&text).unwrap_or(Value::String(text))
        };
        Ok(ProxyResponse { status, body })
    }
}

fn kill_tree(child: &mut Child) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        // The venv python.exe is a launcher with the real interpreter as a child: kill the tree.
        let _ = Command::new("taskkill")
            .args(["/PID", &child.id().to_string(), "/T", "/F"])
            .creation_flags(0x0800_0000)
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
    let _ = child.kill();
    let _ = child.wait();
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lossy_lines_keep_reading_after_invalid_utf8() {
        let data: &[u8] = b"Imported Can\xe7\xe3o.mp3\r\nnext \xc3\xa7 line\nlast";
        let lines: Vec<String> = lossy_lines(data).collect();
        assert_eq!(lines, vec!["Imported Can\u{FFFD}\u{FFFD}o.mp3", "next ç line", "last"]);
    }

    fn dev_engine() -> Option<EngineCommand> {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../engines/ai-engine");
        let python = root.join(".venv/Scripts/python.exe");
        python.exists().then(|| EngineCommand {
            program: python,
            args: vec!["-m".into(), "musicallab_engine".into()],
            cwd: root,
            env: Vec::new(),
        })
    }

    #[test]
    fn missing_command_reports_failure() {
        let sup = Supervisor::new(Err("not packaged".into()), std::env::temp_dir());
        sup.start();
        let status = sup.status();
        assert_eq!(status.state, EngineState::Failed);
        assert_eq!(status.error.as_deref(), Some("not packaged"));
    }

    #[test]
    fn request_rejected_when_not_ready() {
        let sup = Supervisor::new(Err("x".into()), std::env::temp_dir());
        let result = tauri::async_runtime::block_on(sup.request("GET", "/api/v1/health", None));
        assert!(result.unwrap_err().contains("not ready"));
    }

    /// Full lifecycle against the real engine: handshake, authenticated proxy, persistence, stop.
    #[test]
    fn real_engine_lifecycle() {
        let Some(command) = dev_engine() else {
            eprintln!("skipping: engine venv not found");
            return;
        };
        let data_dir = std::env::temp_dir().join(format!("mlab-rust-test-{}", std::process::id()));
        let sup = Supervisor::new(Ok(command), data_dir.clone());
        sup.start();

        let deadline = Instant::now() + Duration::from_secs(60);
        while sup.status().state == EngineState::Starting && Instant::now() < deadline {
            thread::sleep(Duration::from_millis(100));
        }
        let status = sup.status();
        assert_eq!(status.state, EngineState::Ready, "{:?}", status.error);
        let engine_pid = status.pid.expect("engine pid");

        let health = tauri::async_runtime::block_on(sup.request("GET", "/api/v1/health", None)).unwrap();
        assert_eq!(health.status, 200);
        assert_eq!(health.body["status"], "ok");

        let created = tauri::async_runtime::block_on(sup.request(
            "POST",
            "/api/v1/projects",
            Some(serde_json::json!({"name": "Rust test"})),
        ))
        .unwrap();
        assert_eq!(created.status, 201);

        let rejected = tauri::async_runtime::block_on(sup.request("GET", "/api/v1/../secret", None));
        assert!(rejected.is_err());

        sup.stop();
        assert_eq!(sup.status().state, EngineState::Stopped);
        thread::sleep(Duration::from_millis(500));
        assert!(!process_alive(engine_pid), "engine process {engine_pid} survived stop()");

        // Restart on the same data dir: the project persisted.
        sup.start();
        let deadline = Instant::now() + Duration::from_secs(60);
        while sup.status().state == EngineState::Starting && Instant::now() < deadline {
            thread::sleep(Duration::from_millis(100));
        }
        let list = tauri::async_runtime::block_on(sup.request("GET", "/api/v1/projects", None)).unwrap();
        assert_eq!(list.body[0]["name"], "Rust test");
        sup.stop();
        let _ = std::fs::remove_dir_all(data_dir);
    }

    fn process_alive(pid: u32) -> bool {
        #[cfg(windows)]
        {
            let out = Command::new("tasklist")
                .args(["/FI", &format!("PID eq {pid}"), "/NH", "/FO", "CSV"])
                .output()
                .expect("tasklist");
            String::from_utf8_lossy(&out.stdout).contains(&format!("\"{pid}\""))
        }
        #[cfg(not(windows))]
        {
            std::path::Path::new(&format!("/proc/{pid}")).exists()
        }
    }
}
