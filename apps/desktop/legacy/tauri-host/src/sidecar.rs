//! Sidecar process management.
//!
//! The desktop host owns the lifecycle of the Python engine sidecar and relays
//! newline-delimited JSON between it and the webview.
//!
//! Responsibilities:
//!
//! * Spawn the sidecar with a restricted environment.
//! * Frame requests and responses over the sidecar's stdin/stdout.
//! * Correlate responses to requests by id.
//! * Forward engine events to the webview.
//! * Shut down gracefully, falling back to termination only as a last resort.

use std::collections::HashMap;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::Stdio;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tauri::{AppHandle, Emitter};
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader as TokioBufReader};
use tokio::process::{Child, ChildStdin, Command};
use tokio::sync::{oneshot, Mutex as AsyncMutex};

/// The protocol version this host speaks.
const PROTOCOL_VERSION: u32 = 1;

/// Maximum size of a single protocol frame.
const MAX_FRAME_BYTES: usize = 8 * 1024 * 1024;

/// Event name used to push engine events to the webview.
pub const EVENT_NAME: &str = "vydrill://event";

/// The in-flight requests, keyed by request id.
///
/// Each entry is the channel that will receive the engine's response for that
/// request. The reader task completes the channel when the frame arrives.
type PendingRequests =
    Arc<Mutex<HashMap<String, oneshot::Sender<Result<Value, SidecarError>>>>>;

/// A request sent to the engine.
#[derive(Debug, Serialize)]
struct EngineRequest {
    protocol_version: u32,
    request_id: String,
    #[serde(rename = "type")]
    request_type: String,
    payload: Value,
}

/// A frame received from the engine.
#[derive(Debug, Deserialize)]
struct EngineFrame {
    #[serde(default)]
    request_id: String,
    #[serde(rename = "type", default)]
    frame_type: String,
    #[serde(default)]
    ok: bool,
    #[serde(default)]
    payload: Value,
    #[serde(default)]
    error: Option<Value>,
}

/// Errors surfaced to the frontend.
#[derive(Debug, thiserror::Error)]
pub enum SidecarError {
    #[error("The media engine is not running: {0}")]
    NotRunning(String),

    #[error("The media engine did not respond in time")]
    Timeout,

    #[error("The media engine could not be started: {0}")]
    Spawn(String),

    #[error("The media engine failed: {0}")]
    Protocol(String),

    #[error("{0}")]
    Engine(Value),
}

impl serde::Serialize for SidecarError {
    fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut map = serde_json::Map::new();
        map.insert("code".into(), json!(self.code()));
        map.insert("message".into(), json!(self.to_string()));
        map.insert("retryable".into(), json!(self.retryable()));
        map.insert("details".into(), json!({}));
        map.serialize(serializer)
    }
}

impl SidecarError {
    fn code(&self) -> &'static str {
        match self {
            SidecarError::NotRunning(_) => "PROCESS_SIDECAR_NOT_RUNNING",
            SidecarError::Timeout => "PROCESS_SIDECAR_TIMEOUT",
            SidecarError::Spawn(_) => "PROCESS_SIDECAR_SPAWN_FAILED",
            SidecarError::Protocol(_) => "PROTOCOL_INVALID",
            SidecarError::Engine(_) => "ENGINE_ERROR",
        }
    }

    fn retryable(&self) -> bool {
        matches!(self, SidecarError::Timeout)
    }
}

/// A handle to the running engine sidecar.
pub struct Sidecar {
    stdin: AsyncMutex<ChildStdin>,
    pending: PendingRequests,
    child: AsyncMutex<Option<Child>>,
    counter: AtomicU64,
}

impl Sidecar {
    /// Spawn the sidecar and start the reader task.
    pub async fn spawn(app: AppHandle) -> Result<Arc<Self>, SidecarError> {
        let (command, args, envs) = resolve_engine_command();

        let mut cmd = Command::new(&command);
        cmd.args(&args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .kill_on_drop(true);

        for (key, value) in envs {
            cmd.env(key, value);
        }

        let mut child = cmd
            .spawn()
            .map_err(|error| SidecarError::Spawn(format!("{command}: {error}")))?;

        let stdin = child
            .stdin
            .take()
            .ok_or_else(|| SidecarError::Spawn("The engine stdin pipe was not created.".into()))?;
        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| SidecarError::Spawn("The engine stdout pipe was not created.".into()))?;
        let stderr = child
            .stderr
            .take()
            .ok_or_else(|| SidecarError::Spawn("The engine stderr pipe was not created.".into()))?;

        let pending: PendingRequests = Arc::new(Mutex::new(HashMap::new()));

        let sidecar = Arc::new(Self {
            stdin: AsyncMutex::new(stdin),
            pending: Arc::clone(&pending),
            child: AsyncMutex::new(Some(child)),
            counter: AtomicU64::new(0),
        });

        spawn_reader(app.clone(), stdout, Arc::clone(&pending));
        spawn_log_pump(stderr);

        log::info!("media engine sidecar started: {command} {}", args.join(" "));
        Ok(sidecar)
    }

    /// Send a command to the engine and await its response.
    pub async fn request(
        &self,
        command: &str,
        payload: Value,
    ) -> Result<Value, SidecarError> {
        let request_id = format!("r{}-{}", std::process::id(), self.counter.fetch_add(1, Ordering::Relaxed));

        let (tx, rx) = oneshot::channel();
        {
            let mut pending = self.pending.lock().unwrap();
            pending.insert(request_id.clone(), tx);
        }

        let frame = EngineRequest {
            protocol_version: PROTOCOL_VERSION,
            request_id: request_id.clone(),
            request_type: command.to_string(),
            payload,
        };

        let encoded = serde_json::to_vec(&frame)
            .map_err(|error| SidecarError::Protocol(error.to_string()))?;

        {
            let mut stdin = self.stdin.lock().await;
            stdin
                .write_all(&encoded)
                .await
                .map_err(|error| SidecarError::NotRunning(error.to_string()))?;
            stdin
                .write_all(b"\n")
                .await
                .map_err(|error| SidecarError::NotRunning(error.to_string()))?;
            stdin
                .flush()
                .await
                .map_err(|error| SidecarError::NotRunning(error.to_string()))?;
        }

        match tokio::time::timeout(Duration::from_secs(300), rx).await {
            Ok(Ok(result)) => result,
            Ok(Err(_)) => {
                self.pending.lock().unwrap().remove(&request_id);
                Err(SidecarError::Protocol(
                    "The engine closed the request channel.".into(),
                ))
            }
            Err(_) => {
                self.pending.lock().unwrap().remove(&request_id);
                Err(SidecarError::Timeout)
            }
        }
    }

    /// Ask the engine to stop, then make sure it is gone.
    pub async fn shutdown(&self) {
        // Closing stdin signals the engine's read loop to end.
        {
            let mut stdin = self.stdin.lock().await;
            let _ = stdin.shutdown().await;
        }

        let mut guard = self.child.lock().await;
        if let Some(child) = guard.as_mut() {
            // Give the engine a moment to exit cleanly.
            let deadline = std::time::Instant::now() + Duration::from_secs(5);
            loop {
                match child.try_wait() {
                    Ok(Some(_)) => break,
                    Ok(None) if std::time::Instant::now() < deadline => {
                        tokio::time::sleep(Duration::from_millis(100)).await;
                    }
                    _ => {
                        let _ = child.kill().await;
                        break;
                    }
                }
            }
        }
        *guard = None;
        log::info!("media engine sidecar stopped");
    }
}

/// Read engine frames and dispatch responses and events.
fn spawn_reader(app: AppHandle, stdout: tokio::process::ChildStdout, pending: PendingRequests) {
    tauri::async_runtime::spawn(async move {
        let mut lines = TokioBufReader::new(stdout).lines();

        while let Ok(Some(line)) = lines.next_line().await {
            let line = line.trim();
            if line.is_empty() {
                continue;
            }
            if line.len() > MAX_FRAME_BYTES {
                log::warn!("ignoring an oversized engine frame ({} bytes)", line.len());
                continue;
            }

            let frame: EngineFrame = match serde_json::from_str(line) {
                Ok(frame) => frame,
                Err(error) => {
                    log::warn!("ignoring a malformed engine frame: {error}");
                    continue;
                }
            };

            if frame.frame_type == "response" {
                let sender = {
                    let mut guard = pending.lock().unwrap();
                    guard.remove(&frame.request_id)
                };
                if let Some(sender) = sender {
                    let result = if frame.ok {
                        Ok(frame.payload)
                    } else {
                        Err(SidecarError::Engine(
                            frame.error.unwrap_or_else(|| json!({
                                "code": "ENGINE_ERROR",
                                "message": "The engine reported an unspecified error.",
                                "retryable": false,
                            })),
                        ))
                    };
                    let _ = sender.send(result);
                }
                continue;
            }

            // Anything else is an event: forward it to the webview.
            let event = json!({
                "type": frame.frame_type,
                "payload": frame.payload,
            });
            if let Err(error) = app.emit(EVENT_NAME, &event) {
                log::warn!("could not forward an engine event to the webview: {error}");
            }
        }

        log::info!("the engine stdout stream ended");

        // Fail every outstanding request so the UI does not hang.
        let mut guard = pending.lock().unwrap();
        for (_, sender) in guard.drain() {
            let _ = sender.send(Err(SidecarError::NotRunning(
                "The media engine exited unexpectedly.".into(),
            )));
        }
    });
}

/// Forward engine stderr into the application log.
fn spawn_log_pump(stderr: tokio::process::ChildStderr) {
    tauri::async_runtime::spawn(async move {
        let mut lines = TokioBufReader::new(stderr).lines();
        while let Ok(Some(line)) = lines.next_line().await {
            let trimmed = line.trim();
            if !trimmed.is_empty() {
                log::info!("engine: {trimmed}");
            }
        }
    });
}

/// Work out how to launch the engine.
///
/// Order of preference:
///
/// 1. `VYDRILL_ENGINE_CMD` — an explicit command (development).
/// 2. The Tauri sidecar binary bundled next to the executable (release).
/// 3. `python3 -m vydrill_engine` from the source checkout (development).
fn resolve_engine_command() -> (String, Vec<String>, Vec<(String, String)>) {
    let mut envs: Vec<(String, String)> = Vec::new();

    if let Ok(command) = std::env::var("VYDRILL_ENGINE_CMD") {
        let mut parts = command.split_whitespace().map(str::to_string);
        let program = parts.next().unwrap_or_else(|| "python3".into());
        let args: Vec<String> = parts.collect();
        return (program, args, envs);
    }

    // Tauri stages a bundled sidecar next to the application executable using
    // the plain name; the target-triple suffix used at build time is stripped.
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            for name in sidecar_binary_names() {
                let candidate = dir.join(&name);
                if candidate.is_file() {
                    return (candidate.to_string_lossy().into_owned(), Vec::new(), envs);
                }
            }
        }
    }

    // Development fallback: run the engine from the source checkout.
    if let Ok(python) = std::env::var("VYDRILL_PYTHON") {
        envs.push(("PYTHONPATH".into(), backend_root()));
        return (python, vec!["-m".into(), "vydrill_engine".into()], envs);
    }

    envs.push(("PYTHONPATH".into(), backend_root()));
    ("python3".into(), vec!["-m".into(), "vydrill_engine".into()], envs)
}

/// The file names to look for when staging the sidecar next to the executable.
///
/// Tauri strips the target triple when it stages a bundled sidecar next to the
/// application binary, so the deployed name is the plain `vydrill-engine`
/// (`vydrill-engine.exe` on Windows). The triple-suffixed name — the one the
/// build script writes into `binaries/` — is accepted as well, so a sidecar
/// that was placed there by hand is still found.
fn sidecar_binary_names() -> Vec<String> {
    let stem = "vydrill-engine";
    let triple = if cfg!(target_os = "windows") {
        "x86_64-pc-windows-msvc"
    } else if cfg!(target_os = "macos") {
        if cfg!(target_arch = "aarch64") {
            "aarch64-apple-darwin"
        } else {
            "x86_64-apple-darwin"
        }
    } else if cfg!(target_arch = "aarch64") {
        "aarch64-unknown-linux-gnu"
    } else {
        "x86_64-unknown-linux-gnu"
    };
    let extension = if cfg!(target_os = "windows") { ".exe" } else { "" };

    vec![
        format!("{stem}{extension}"),
        format!("{stem}-{triple}{extension}"),
    ]
}

/// Locate the backend source directory for development runs.
fn backend_root() -> String {
    // src-tauri -> apps/desktop -> apps -> VyDrill
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let candidates = [
        manifest.join("../../backend"),
        manifest.join("../backend"),
    ];
    for candidate in candidates {
        if candidate.join("vydrill_engine").is_dir() {
            return candidate.to_string_lossy().into_owned();
        }
    }
    String::new()
}

/// Read the engine's stdout synchronously (used by the CLI smoke test).
#[allow(dead_code)]
pub fn read_lines<R: std::io::Read>(reader: R) -> Vec<String> {
    BufReader::new(reader)
        .lines()
        .map_while(Result::ok)
        .filter(|line| !line.trim().is_empty())
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sidecar_names_include_the_deployed_plain_name() {
        let names = sidecar_binary_names();
        assert_eq!(
            names.first().map(String::as_str),
            Some(if cfg!(target_os = "windows") {
                "vydrill-engine.exe"
            } else {
                "vydrill-engine"
            })
        );
    }

    #[test]
    fn sidecar_names_include_the_target_triple_name() {
        let names = sidecar_binary_names();
        let triple_name = names.last().expect("a triple-suffixed name");
        assert!(triple_name.starts_with("vydrill-engine-"), "{triple_name}");
        if cfg!(target_os = "windows") {
            assert!(triple_name.ends_with(".exe"), "{triple_name}");
        }
    }

    #[test]
    fn sidecar_names_are_distinct() {
        let names = sidecar_binary_names();
        assert_eq!(names.len(), 2);
        assert_ne!(names[0], names[1]);
    }

    #[test]
    fn error_codes_are_distinct() {
        let codes = [
            SidecarError::NotRunning("x".into()).code(),
            SidecarError::Timeout.code(),
            SidecarError::Spawn("x".into()).code(),
            SidecarError::Protocol("x".into()).code(),
            SidecarError::Engine(json!({})).code(),
        ];
        let unique: std::collections::BTreeSet<_> = codes.iter().collect();
        assert_eq!(unique.len(), codes.len());
    }

    #[test]
    fn only_timeouts_are_retryable() {
        assert!(SidecarError::Timeout.retryable());
        assert!(!SidecarError::NotRunning("x".into()).retryable());
        assert!(!SidecarError::Engine(json!({})).retryable());
    }
}
