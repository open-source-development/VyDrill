//! VyDrill desktop host.
//!
//! The Rust host owns the window, the command allowlist and the Python
//! engine sidecar. It contains no media logic and no source-specific rules —
//! those belong to the engine.

mod sidecar;

use std::sync::Arc;

use serde_json::{json, Value};
use tauri::{Manager, RunEvent, State};
use tokio::sync::OnceCell;

use crate::sidecar::{Sidecar, SidecarError};

/// The commands the webview is allowed to invoke.
///
/// This is an explicit allowlist. There is deliberately no generic
/// "execute", "read file" or "make request" command — the engine validates
/// every request as well.
const ALLOWED_COMMANDS: &[&str] = &[
    "ping",
    "app.get_status",
    "source.validate_url",
    "source.list",
    "source.discover",
    "job.create",
    "job.list",
    "job.get",
    "job.pause",
    "job.resume",
    "job.cancel",
    "job.retry",
    "playlist.discover",
    "playlist.enqueue",
    "media.probe",
    "media.convert",
    "library.search",
    "library.remove",
    "settings.get",
    "settings.update",
    "profiles.list",
    "diagnostics.export",
    "diagnostics.health",
    "capabilities.get",
];

/// Application state shared between the window and the commands.
struct AppState {
    /// The sidecar is created asynchronously at startup. Commands await this
    /// cell, so the first request waits for the engine rather than failing.
    sidecar: OnceCell<Arc<Sidecar>>,
}

/// Relay a command from the webview to the engine sidecar.
///
/// # Errors
/// Returns a structured error when the command is not allowlisted, when the
/// sidecar is not running, or when the engine reports a failure.
#[tauri::command]
async fn vydrill_request(
    app: tauri::AppHandle,
    state: State<'_, AppState>,
    command: String,
    payload: Option<Value>,
) -> Result<Value, SidecarError> {
    if !ALLOWED_COMMANDS.contains(&command.as_str()) {
        log::warn!("rejected a non-allowlisted command: {command}");
        return Err(SidecarError::Protocol(format!(
            "The command '{command}' is not allowed."
        )));
    }

    let payload = payload.unwrap_or_else(|| json!({}));

    // `get_or_try_init` starts the engine on the first request and returns
    // the same handle to every later one. The sidecar handle is needed so the
    // reader task can push engine events to the webview.
    let sidecar = state
        .sidecar
        .get_or_try_init(|| Sidecar::spawn(app.clone()))
        .await?;

    sidecar.request(&command, payload).await
}

/// Report whether the desktop shell is running.
///
/// The frontend uses this to distinguish the real app from a browser preview.
#[tauri::command]
fn vydrill_is_desktop() -> bool {
    true
}

/// Build and run the Tauri application.
#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    env_logger::Builder::from_env(env_logger::Env::default().default_filter_or("info")).init();

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .setup(|app| {
            app.manage(AppState {
                sidecar: OnceCell::new(),
            });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![vydrill_request, vydrill_is_desktop])
        .build(tauri::generate_context!())
        .expect("error while building the VyDrill application");

    app.run(|handle, event| {
        if let RunEvent::ExitRequested { .. } = event {
            // Ask the engine to stop cleanly without blocking the exit path.
            // The child is killed as a last resort by `kill_on_drop`.
            let state = handle.state::<AppState>();
            if let Some(sidecar) = state.sidecar.get().cloned() {
                tauri::async_runtime::spawn(async move {
                    sidecar.shutdown().await;
                });
            }
        }
    });
}
