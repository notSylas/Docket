//! The one place an approval can come from: a window the daemon starts itself, talking over an unnamed socket pair.
//!
//! The channel has no address, so no other process can connect to it, and the daemon and the window are not dumpable, so
//! another process of the same user cannot take the descriptor from them or read their memory. A request to open the
//! window only shows it; it approves nothing.
//!
//! What this does not establish: that a person pressed the button. A process running as the same user can still send
//! synthetic input to an X11 window, replace the program that is started, or change how the daemon is launched.

use super::{execute, Kernel};
use axum::extract::State as Server;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde::Deserialize;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};

/// The descriptor the approval window finds its channel on.

pub struct Approver {
    command: PathBuf,
    open: AtomicBool,
    channels: AtomicU64,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    id: String,
    #[serde(default)]
    digest: String,
}

/// Other processes of this user may not attach to this one or open its descriptors.
pub fn undumpable() {
    // Linux only. macOS relies on the signed app's hardened runtime; Windows has no equivalent against the same user.
    #[cfg(target_os = "linux")]
    // SAFETY: a process-wide flag; no memory is involved.
    unsafe {
        libc::prctl(libc::PR_SET_DUMPABLE, 0, 0, 0, 0)
    };
}

impl Approver {
    pub fn new(command: PathBuf) -> Self {
        undumpable();
        Approver {
            command,
            open: AtomicBool::new(false),
            channels: AtomicU64::new(0),
        }
    }

    /// Start the window if none is open. One at a time.
    fn start(self: &Arc<Self>, kernel: Arc<Kernel>) -> std::io::Result<()> {
        if self.open.swap(true, Ordering::SeqCst) {
            return Ok(());
        }
        let started = (|| {
            let mut command = std::process::Command::new(&self.command);
            command.env_remove("DOCKET_KERNEL_APPROVER");
            let pending = docket_platform::ipc::child_channel(&mut command)?;
            let mut child = command.spawn()?;
            let pid = child.id();
            Ok::<_, std::io::Error>((pending, pid, std::thread::spawn(move || child.wait())))
        })();
        let (pending, pid, _child) =
            started.inspect_err(|_| self.open.store(false, Ordering::SeqCst))?;
        let channel = self.channels.fetch_add(1, Ordering::SeqCst) + 1;
        let me = self.clone();
        tokio::spawn(async move {
            let Ok(stream) = pending.connect(pid).await else {
                me.open.store(false, Ordering::SeqCst);
                return;
            };
            let (read, mut write) = tokio::io::split(stream);
            let mut lines = BufReader::new(read).lines();
            while let Ok(Some(line)) = lines.next_line().await {
                let reply = match serde_json::from_str::<Request>(&line) {
                    Ok(r) if r.op == "approve" => {
                        execute::decide(&kernel, &r.id, &r.digest, &format!("window:{channel}"))
                            .await
                    }
                    Ok(r) if r.op == "reject" => execute::decline(&kernel, &r.id),
                    Ok(r) if r.op == "consent" => kernel.consent(&r.id, &r.digest, true),
                    Ok(r) if r.op == "decline" => kernel.consent(&r.id, &r.digest, false),
                    _ => (400, json!({"error": {"message": "not a decision"}})),
                };
                let out = json!({"status": reply.0, "body": reply.1}).to_string() + "\n";
                if write.write_all(out.as_bytes()).await.is_err() {
                    break;
                }
            }
            me.open.store(false, Ordering::SeqCst);
        });
        Ok(())
    }
}

fn state(k: &Kernel) -> Value {
    let a = k.approver.as_ref();
    json!({"available": a.is_some(), "open": a.is_some_and(|a| a.open.load(Ordering::SeqCst))})
}

pub async fn status(Server(k): Server<Arc<Kernel>>) -> Response {
    Json(state(&k)).into_response()
}

/// Show the approval window. Anyone on the local socket may ask; showing it decides nothing.
pub async fn open(Server(k): Server<Arc<Kernel>>) -> Response {
    let Some(a) = k.approver.clone() else {
        return (
            StatusCode::NOT_FOUND,
            Json(json!({"error": {"message": "no approval window is configured"}})),
        )
            .into_response();
    };
    match a.start(k.clone()) {
        Ok(()) => Json(state(&k)).into_response(),
        Err(_) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(json!({"error": {"message": "the approval window could not be started"}})),
        )
            .into_response(),
    }
}
