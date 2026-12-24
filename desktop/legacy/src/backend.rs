//! Talks to `docketd` from background threads so the UI never blocks.

use crate::kernel_client;
use crate::model::{task_step, TaskStep};
use crate::status_view::FetchError;
use docket_proto::api::{
    parse_ask_event, ApiError, AskEvent, AskRequest, AskResult, Phase, Scope, SourceInfo,
    SourcesResponse, StatusResponse,
};
use docket_proto::client::{self, sse_events};
use docket_proto::task::{parse_task_event, CreateTaskRequest, CreateTaskResponse, TaskKind};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{channel, Receiver, Sender};
use std::sync::Arc;
use std::time::{Duration, Instant};

const SHORT: Duration = Duration::from_secs(5);
const ASK_READ: Duration = Duration::from_secs(600);
/// Status is polled this often (the daemon answers from a cache, never the worker).
const STATUS_EVERY: Duration = Duration::from_secs(2);
/// `/v1/sources` asks the worker, so it is refreshed this often, and only while
/// no question runs (last good list is kept meanwhile).
const SOURCES_EVERY: Duration = Duration::from_secs(10);

pub enum Event {
    Evidence {
        generation: u64,
        result: crate::evidence::ReadResult,
    },
    Status(Result<StatusResponse, FetchError>),
    Sources(Result<Vec<SourceInfo>, String>),
    Phase(Phase),
    /// A kernel request was sent (its words), or the kernel reported a lifecycle event about it.
    KernelStep(String, serde_json::Value),
    /// Mail provider status, or why the last mail action failed.
    Mail(Result<kernel_client::MailView, String>),
    Web(Result<kernel_client::WebView, String>),
    Workspace(Result<kernel_client::WorkspaceView, String>),
    Actions(Result<(Option<Vec<kernel_client::ActionView>>, Option<String>), String>),
    /// The task list; `commanded` marks the reply to a button press.
    About(Result<serde_json::Value, String>),
    Memory {
        result: Result<serde_json::Value, String>,
        commanded: bool,
    },
    Work {
        result: Result<(Vec<kernel_client::WorkTask>, Option<String>), String>,
        commanded: bool,
    },
    /// A piece of the streamed answer: shown as unverified until `Answer`.
    Delta(String),
    Answer(Box<AskResult>, f64),
    AskFailed(String),
    DaemonStarted(Result<(), String>),
    /// The daemon accepted an import (its id) or refused it (a plain message).
    ImportStarted(Result<String, String>),
    Documents(Result<docket_proto::documents::DocumentsResponse, String>),
    /// A document removal finished: a sentence to show, or why it did not happen.
    DocumentRemoved(Result<String, String>),
    /// Latest status of the selected documents (`ids=`), independent of the page shown.
    SelectedDocuments(Result<docket_proto::documents::DocumentsResponse, String>),
    ImportStatus(Result<docket_proto::import::ImportStatus, String>),
    /// The daemon accepted the question as a task (needed to stop it).
    TaskStarted(String),
    /// The question was stopped; the partial text is gone.
    Cancelled,
    /// The stop request could not be delivered.
    StopFailed {
        task_id: String,
        message: String,
    },
    /// The gateway's answer to a conversation command (list, new, switch, rename, delete).
    Conversations(Result<serde_json::Value, String>),
}

pub struct Backend {
    evidence: crate::evidence::Reader,
    socket: PathBuf,
    tx: Sender<Event>,
    pub rx: Receiver<Event>,
    ctx: eframe::egui::Context,
    /// A question is running: do not refresh sources (it would queue behind it).
    asking: Arc<AtomicBool>,
    /// This backend started the daemon it talks to, so it (and only it) stops it.
    started_daemon: bool,
}

fn send(tx: &Sender<Event>, ctx: &eframe::egui::Context, ev: Event) -> bool {
    let ok = tx.send(ev).is_ok();
    ctx.request_repaint();
    ok
}

pub fn socket_path() -> Result<PathBuf, String> {
    match std::env::var_os("DOCKET_SOCKET") {
        Some(p) => Ok(PathBuf::from(p)),
        None => client::default_socket_path(),
    }
}

fn http_error(body: &str, status: u16) -> String {
    match serde_json::from_str::<ApiError>(body) {
        Ok(e) => e.error.message,
        Err(_) => format!("service returned HTTP {status}"),
    }
}

/// Errors are typed, never carry message text (it could contain paths).
pub fn fetch_status(socket: &Path) -> Result<StatusResponse, FetchError> {
    let r = client::get(socket, "/v1/status", SHORT).map_err(|_| FetchError::Unreachable)?;
    let code = r.status;
    let body = r.text().map_err(|_| FetchError::Unreachable)?;
    if code != 200 {
        return Err(FetchError::Http(code));
    }
    serde_json::from_str(&body).map_err(|_| FetchError::Protocol)
}

fn fetch_sources(socket: &Path) -> Result<Vec<SourceInfo>, String> {
    let r =
        client::get(socket, "/v1/sources", Duration::from_secs(30)).map_err(|e| e.to_string())?;
    let code = r.status;
    let body = r.text().map_err(|e| e.to_string())?;
    if code != 200 {
        return Err(http_error(&body, code));
    }
    serde_json::from_str::<SourcesResponse>(&body)
        .map(|s| s.sources)
        .map_err(|e| e.to_string())
}

/// Percent-encode a search text for a query string (unreserved characters pass through).
fn percent_encode(text: &str) -> String {
    let mut out = String::new();
    for b in text.bytes() {
        if b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.' | b'~') {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{b:02X}"));
        }
    }
    out
}

/// The request scope: explicit documents win over a source, never combined.
fn scope_for(source_id: Option<String>, documents: Vec<String>) -> Option<Scope> {
    if !documents.is_empty() {
        return Some(Scope {
            source_id: None,
            folder: None,
            documents: Some(documents),
        });
    }
    source_id.map(|id| Scope {
        source_id: Some(id),
        folder: None,
        documents: None,
    })
}

/// Where to find the daemon binary: `DOCKETD_BIN`, next to this executable, or PATH.
fn daemon_binary() -> PathBuf {
    if let Some(p) = std::env::var_os("DOCKETD_BIN") {
        return PathBuf::from(p);
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let cand = dir.join("docketd");
            if cand.exists() {
                return cand;
            }
        }
    }
    PathBuf::from("docketd")
}

impl Backend {
    pub fn new(socket: PathBuf, ctx: eframe::egui::Context) -> Self {
        let (tx, rx) = channel();
        Self {
            evidence: crate::evidence::Reader::new(socket.clone(), tx.clone(), ctx.clone()),
            socket,
            tx,
            rx,
            ctx,
            asking: Arc::new(AtomicBool::new(false)),
            started_daemon: false,
        }
    }

    pub fn context(&self) -> eframe::egui::Context {
        self.ctx.clone()
    }
    pub fn read_evidence(&self, request: docket_proto::evidence::EvidenceRequest) -> u64 {
        self.evidence.request(request)
    }
    pub fn invalidate_evidence(&self) {
        self.evidence.invalidate();
    }
    /// Evidence capability failures require a fresh capability observation.
    pub fn refresh_status(&self) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            send(&tx, &ctx, Event::Status(fetch_status(&socket)));
        });
    }

    /// Tell the poller whether a question is running.
    pub fn set_asking(&self, on: bool) {
        self.asking.store(on, Ordering::Relaxed);
    }

    /// Connect to a running daemon or launch one, then keep polling it.
    pub fn start(&mut self) {
        let socket = self.socket.clone();
        let (tx, ctx) = (self.tx.clone(), self.ctx.clone());
        let asking = self.asking.clone();
        if fetch_status(&socket).is_err() {
            // Owned by this process (stopped on exit, window close or SIGTERM/SIGINT/SIGHUP) unless DOCKET_SHARED_DAEMON=1.
            let mut command = std::process::Command::new(daemon_binary());
            if let Some(file) = crate::settings::path() {
                crate::settings::apply(&crate::settings::load(&file), &mut command);
            }
            match docket_proto::lifecycle::spawn_command(
                command,
                docket_proto::lifecycle::shared_requested(),
            ) {
                Ok(docket_proto::lifecycle::Started::Owned(_)) => self.started_daemon = true,
                Ok(_) => {}
                Err(e) => {
                    send(
                        &tx,
                        &ctx,
                        Event::DaemonStarted(Err(format!("could not start docketd: {e}"))),
                    );
                }
            }
        }
        std::thread::spawn(move || {
            // Wait for the socket to answer (only matters when we launched it).
            let t0 = Instant::now();
            let mut started = false;
            while t0.elapsed() < Duration::from_secs(15) {
                if fetch_status(&socket).is_ok() {
                    started = true;
                    break;
                }
                std::thread::sleep(Duration::from_millis(150));
            }
            if started {
                send(&tx, &ctx, Event::DaemonStarted(Ok(())));
            }
            let mut have_sources = false;
            let in_flight = Arc::new(AtomicBool::new(false));
            let failed = Arc::new(AtomicBool::new(false));
            let mut last_sources = Instant::now();
            loop {
                let st = fetch_status(&socket);
                let up = st.is_ok();
                // Periodic refresh only against a daemon with `status.v2`
                // (an old daemon keeps today's load-once behaviour).
                let v2 = st
                    .as_ref()
                    .is_ok_and(|s| s.health.is_some() && s.has_capability("status.v2"));
                if !send(&tx, &ctx, Event::Status(st)) {
                    return;
                }
                if failed.swap(false, Ordering::AcqRel) {
                    have_sources = false; // retry soon, as before
                }
                let asking = asking.load(Ordering::Relaxed);
                let due =
                    !have_sources || (v2 && !asking && last_sources.elapsed() >= SOURCES_EVERY);
                if up && due && !in_flight.swap(true, Ordering::AcqRel) {
                    // Own thread: a slow worker never delays the status poll.
                    last_sources = Instant::now();
                    have_sources = true;
                    let (socket, tx, ctx, flag, failed) = (
                        socket.clone(),
                        tx.clone(),
                        ctx.clone(),
                        in_flight.clone(),
                        failed.clone(),
                    );
                    std::thread::spawn(move || {
                        let r = fetch_sources(&socket);
                        failed.store(r.is_err(), Ordering::Release);
                        send(&tx, &ctx, Event::Sources(r));
                        flag.store(false, Ordering::Release);
                    });
                }
                if !up {
                    have_sources = false;
                }
                std::thread::sleep(STATUS_EVERY);
            }
        });
    }

    /// Start importing the chosen files (absolute paths; sent only to the local daemon).
    pub fn import_start(&self, paths: Vec<String>) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            let body = serde_json::to_vec(&docket_proto::import::ImportRequest { paths })
                .unwrap_or_default();
            let res = client::request(
                &socket,
                "POST",
                "/v1/imports",
                &[("Content-Type", "application/json")],
                Some(&body),
                Some(SHORT),
            )
            .map_err(|_| "Could not reach the local service.".to_string())
            .and_then(|r| {
                let code = r.status;
                let text = r.text().unwrap_or_default();
                if code == 202 {
                    serde_json::from_str::<docket_proto::import::ImportCreated>(&text)
                        .map(|c| c.import_id)
                        .map_err(|_| "The service answered unexpectedly.".to_string())
                } else {
                    Err(http_error(&text, code))
                }
            });
            send(&tx, &ctx, Event::ImportStarted(res));
        });
    }

    pub fn import_poll(&self, id: String) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            let res = client::get(&socket, &format!("/v1/imports/{id}"), SHORT)
                .map_err(|_| "Could not reach the local service.".to_string())
                .and_then(|r| {
                    let code = r.status;
                    let text = r.text().unwrap_or_default();
                    if code == 200 {
                        serde_json::from_str(&text)
                            .map_err(|_| "The service answered unexpectedly.".to_string())
                    } else {
                        Err(http_error(&text, code))
                    }
                });
            send(&tx, &ctx, Event::ImportStatus(res));
        });
    }

    pub fn import_cancel(&self, id: String) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            let _ = client::request(
                &socket,
                "POST",
                &format!("/v1/imports/{id}/cancel"),
                &[],
                None,
                Some(SHORT),
            );
            // The next poll reports "cancelling" or the final state.
            ctx.request_repaint();
            drop(tx);
        });
    }

    fn fetch_documents(
        socket: &Path,
        path: &str,
    ) -> Result<docket_proto::documents::DocumentsResponse, String> {
        client::get(socket, path, SHORT)
            .map_err(|_| "Could not reach the local service.".to_string())
            .and_then(|r| {
                let code = r.status;
                let text = r.text().unwrap_or_default();
                if code == 200 {
                    serde_json::from_str(&text)
                        .map_err(|_| "The service answered unexpectedly.".to_string())
                } else {
                    Err(http_error(&text, code))
                }
            })
    }

    /// One page of the document-level library, searched and ordered by the service.
    pub fn refresh_documents(&self, query: &str, offset: u64, limit: u64) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        let mut path = format!("/v1/documents?limit={limit}&offset={offset}");
        if !query.is_empty() {
            path.push_str("&query=");
            path.push_str(&percent_encode(query));
        }
        std::thread::spawn(move || {
            send(
                &tx,
                &ctx,
                Event::Documents(Self::fetch_documents(&socket, &path)),
            );
        });
    }

    /// The current status of specific documents (the selection), wherever they sit in the library.
    pub fn refresh_selected_documents(&self, ids: &[String]) {
        if ids.is_empty() {
            return;
        }
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        let path = format!("/v1/documents?ids={}", ids.join(","));
        std::thread::spawn(move || {
            send(
                &tx,
                &ctx,
                Event::SelectedDocuments(Self::fetch_documents(&socket, &path)),
            );
        });
    }

    pub fn refresh_sources(&self) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            send(&tx, &ctx, Event::Sources(fetch_sources(&socket)));
        });
    }

    /// Remove one document from the library (never the user's own file). The reply arrives as `Event::DocumentRemoved`.
    pub fn remove_document(&self, document_id: String) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            let body = serde_json::json!({ "document_id": document_id }).to_string();
            let res = client::post_json(&socket, "/v1/documents/remove", &body, None, Duration::from_secs(300))
                .map_err(|_| "Could not reach the library service; the document may not have been removed.".to_string())
                .and_then(|r| {
                    let code = r.status;
                    let text = r.text().unwrap_or_default();
                    if code != 200 {
                        return Err(http_error(&text, code));
                    }
                    let v: serde_json::Value = serde_json::from_str(&text).map_err(|_| http_error(&text, code))?;
                    let name = v["name"].as_str().unwrap_or("The document");
                    Ok(if v["original_kept"].as_bool() == Some(false) {
                        format!("Removed {name} from Docket, including Docket's imported copy. The file you imported it from was not touched.")
                    } else {
                        format!("Removed {name} from Docket. Your file on disk was not touched.")
                    })
                });
            send(&tx, &ctx, Event::DocumentRemoved(res));
        });
    }

    /// A conversation command for the KIVON gateway (`None` lists). The answer arrives as `Event::Conversations`.
    pub fn conversations(&self, body: Option<serde_json::Value>) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            if kernel_client::enabled() {
                let res = kernel_client::conversations(&socket, body, SHORT);
                send(&tx, &ctx, Event::Conversations(res));
                return;
            }
            let r = match body {
                Some(b) => client::post_json(
                    &socket,
                    "/v1/kivon/conversations",
                    &b.to_string(),
                    None,
                    SHORT,
                ),
                None => client::get(&socket, "/v1/kivon/conversations", SHORT),
            };
            let res = r
                .map_err(|_| "Could not reach the assistant.".to_string())
                .and_then(|r| {
                    let code = r.status;
                    let text = r.text().unwrap_or_default();
                    serde_json::from_str::<serde_json::Value>(&text)
                        .map_err(|_| http_error(&text, code))
                });
            send(&tx, &ctx, Event::Conversations(res));
        });
    }

    /// Mail status after an optional action, optionally after a pause (used while waiting for the browser).
    pub fn web(&self) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || send(&tx, &ctx, Event::Web(kernel_client::web(&socket, SHORT))));
    }

    /// The workspace after an optional revoke or close.
    pub fn workspace(&self, action: Option<(&'static str, serde_json::Value)>) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            send(
                &tx,
                &ctx,
                Event::Workspace(kernel_client::workspace(&socket, action, SHORT)),
            )
        });
    }

    /// Approval can take as long as the action does, so it is given longer than a status read.
    pub fn actions(&self, decision: Option<(String, &'static str, String)>) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            let d = decision
                .as_ref()
                .map(|(id, what, digest)| (id.as_str(), *what, digest.as_str()));
            let limit = if d.is_some() {
                Duration::from_secs(90)
            } else {
                SHORT
            };
            send(
                &tx,
                &ctx,
                Event::Actions(kernel_client::actions(&socket, d, limit)),
            );
        });
    }

    /// What the running service can do and where it keeps things.
    pub fn about(&self) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            send(
                &tx,
                &ctx,
                Event::About(kernel_client::about(&socket, SHORT)),
            )
        });
    }

    /// Memory, schedule and notifications after an optional command.
    pub fn memory(&self, command: Option<(String, String, Option<String>)>) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            let c = command
                .as_ref()
                .map(|(verb, id, value)| (verb.as_str(), id.as_str(), value.as_deref()));
            let result = kernel_client::memory(&socket, c, SHORT);
            send(
                &tx,
                &ctx,
                Event::Memory {
                    result,
                    commanded: c.is_some(),
                },
            );
        });
    }

    /// The task list after an optional cancel, pause, resume or answer.
    pub fn work(&self, command: Option<(String, String)>) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            let c = command
                .as_ref()
                .map(|(id, verb)| (id.as_str(), verb.as_str()));
            let result = kernel_client::work(&socket, c, SHORT);
            send(
                &tx,
                &ctx,
                Event::Work {
                    result,
                    commanded: c.is_some(),
                },
            );
        });
    }

    pub fn mail(&self, action: Option<(&'static str, serde_json::Value)>, after: Duration) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            std::thread::sleep(after);
            let got = kernel_client::mail(&socket, action, SHORT).and_then(|(view, open)| {
                match open {
                    Some(url) if kernel_client::openable(&url) => {
                        std::process::Command::new("xdg-open")
                            .arg(&url)
                            .spawn()
                            .map_err(|_| "The system browser could not be opened.".to_string())?;
                    }
                    Some(_) => {
                        return Err(
                            "The sign-in address was not Google's, so it was not opened."
                                .to_string(),
                        )
                    }
                    None => {}
                }
                Ok(view)
            });
            send(&tx, &ctx, Event::Mail(got));
        });
    }

    /// Ask to stop a running task. The outcome arrives as the task's own
    /// events (`Cancelled`); only a failure to send is reported here.
    pub fn cancel(&self, task_id: String) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            let res = match task_id.strip_prefix(kernel_client::TASK_PREFIX) {
                Some(request) => client::post_json(
                    &socket,
                    "/v1/kernel/cancel",
                    &kernel_client::cancel_body(request),
                    None,
                    SHORT,
                ),
                None => client::request(
                    &socket,
                    "POST",
                    &format!("/v1/tasks/{task_id}/cancel"),
                    &[],
                    None,
                    Some(SHORT),
                ),
            };
            let res = res.map_err(|e| e.to_string()).and_then(|r| {
                let code = r.status;
                let body = r.text().unwrap_or_default();
                if code == 200 {
                    Ok(())
                } else {
                    Err(http_error(&body, code))
                }
            });
            if let Err(e) = res {
                send(
                    &tx,
                    &ctx,
                    Event::StopFailed {
                        task_id,
                        message: format!("could not stop: {e}"),
                    },
                );
            }
        });
    }

    /// Ask a question. With `use_tasks` (the daemon advertises `tasks.v1`) it
    /// runs as a task so it can be stopped; otherwise the plain `/v1/ask`.
    pub fn ask(
        &self,
        question: String,
        source_id: Option<String>,
        documents: Vec<String>,
        use_tasks: bool,
        history: Vec<docket_proto::api::Turn>,
    ) {
        if kernel_client::enabled() {
            self.ask_kernel(question, source_id, documents);
        } else if use_tasks {
            self.ask_task(question, source_id, documents, history);
        } else {
            self.ask_legacy(question, source_id, documents, history);
        }
    }

    /// Experimental path through the agent kernel (`DOCKET_KERNEL_CLIENT=1`).
    fn ask_kernel(&self, question: String, source_id: Option<String>, documents: Vec<String>) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            let t0 = Instant::now();
            let request = kernel_client::request_id();
            let body = kernel_client::turn_body(
                &question,
                kernel_client::shown().as_deref(),
                &request,
                source_id,
                documents,
            );
            send(
                &tx,
                &ctx,
                Event::TaskStarted(format!("{}{request}", kernel_client::TASK_PREFIX)),
            );
            send(
                &tx,
                &ctx,
                Event::KernelStep("request".into(), serde_json::json!({"question": question})),
            );
            let fail = |m: String| {
                send(
                    &tx,
                    &ctx,
                    Event::KernelStep("error".into(), serde_json::Value::Null),
                );
                send(&tx, &ctx, Event::AskFailed(m));
            };
            let resp = match client::request(
                &socket,
                "POST",
                "/v1/kernel/turns",
                &[("Content-Type", "application/json")],
                Some(body.as_bytes()),
                Some(ASK_READ),
            ) {
                Ok(r) => r,
                Err(e) => return fail(format!("cannot reach the service: {e}")),
            };
            if resp.status != 200 {
                let code = resp.status;
                return fail(http_error(&resp.text().unwrap_or_default(), code));
            }
            // The kernel's own lifecycle: phases as they happen, then the recorded result.
            for ev in sse_events(resp.body) {
                let Ok(ev) = ev else {
                    return fail("connection to the service was lost".into());
                };
                send(
                    &tx,
                    &ctx,
                    Event::KernelStep(
                        ev.event.clone(),
                        serde_json::from_str(&ev.data).unwrap_or_default(),
                    ),
                );
                if ev.event == "phase" {
                    let data: serde_json::Value =
                        serde_json::from_str(&ev.data).unwrap_or_default();
                    if let Some(p) = data["phase"].as_str().and_then(Phase::parse) {
                        send(&tx, &ctx, Event::Phase(p));
                    }
                } else if ev.event == "result" || ev.event == "error" {
                    match kernel_client::outcome(&ev.data) {
                        kernel_client::Outcome::Answer(result, task) => {
                            if let Some(id) = task {
                                send(&tx, &ctx, Event::TaskStarted(id));
                            }
                            send(&tx, &ctx, Event::Answer(result, t0.elapsed().as_secs_f64()));
                        }
                        kernel_client::Outcome::Cancelled => {
                            send(&tx, &ctx, Event::Cancelled);
                        }
                        kernel_client::Outcome::Failed(m) => {
                            fail(m);
                        }
                    }
                    return;
                }
            }
            fail("connection to the service was lost".into())
        });
    }

    fn ask_task(
        &self,
        question: String,
        source_id: Option<String>,
        documents: Vec<String>,
        history: Vec<docket_proto::api::Turn>,
    ) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            let t0 = Instant::now();
            let req = CreateTaskRequest {
                kind: TaskKind::Ask,
                question,
                scope: scope_for(source_id, documents),
                stream: true,
                deadline_ms: None,
                history,
            };
            let body = serde_json::to_string(&req).unwrap_or_default();
            let fail = |m: String| {
                send(&tx, &ctx, Event::AskFailed(m));
            };
            let resp = match client::post_json(&socket, "/v1/tasks", &body, None, SHORT) {
                Ok(r) => r,
                Err(e) => return fail(format!("cannot reach the service: {e}")),
            };
            let code = resp.status;
            let text = resp.text().unwrap_or_default();
            if code != 202 {
                return fail(http_error(&text, code));
            }
            let Ok(created) = serde_json::from_str::<CreateTaskResponse>(&text) else {
                return fail("unexpected response from the service".into());
            };
            let id = created.task_id.0;
            send(&tx, &ctx, Event::TaskStarted(id.clone()));
            let path = format!("/v1/tasks/{id}/events");
            let resp = match client::request(&socket, "GET", &path, &[], None, Some(ASK_READ)) {
                Ok(r) if r.status == 200 => r,
                Ok(r) => {
                    let code = r.status;
                    return fail(http_error(&r.text().unwrap_or_default(), code));
                }
                Err(e) => return fail(format!("cannot reach the service: {e}")),
            };
            let mut last_error = None;
            for ev in sse_events(resp.body) {
                let Ok(ev) = ev else {
                    return fail("connection to the service was lost".into());
                };
                // Unknown or malformed events are skipped, as for /v1/ask.
                let Some(te) = parse_task_event(&ev.data) else {
                    continue;
                };
                match task_step(&te.body, &mut last_error) {
                    TaskStep::Phase(p) => {
                        send(&tx, &ctx, Event::Phase(p));
                    }
                    TaskStep::Delta(t) => {
                        send(&tx, &ctx, Event::Delta(t));
                    }
                    TaskStep::Answer(r) => {
                        send(&tx, &ctx, Event::Answer(r, t0.elapsed().as_secs_f64()));
                        return;
                    }
                    TaskStep::Failed(m) => return fail(m),
                    TaskStep::Cancelled => {
                        send(&tx, &ctx, Event::Cancelled);
                        return;
                    }
                    TaskStep::Skip => {}
                }
            }
            fail("the service ended the answer early".into());
        });
    }

    fn ask_legacy(
        &self,
        question: String,
        source_id: Option<String>,
        documents: Vec<String>,
        history: Vec<docket_proto::api::Turn>,
    ) {
        let (socket, tx, ctx) = (self.socket.clone(), self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            let t0 = Instant::now();
            let req = AskRequest {
                question,
                scope: scope_for(source_id, documents),
                stream: true,
                history,
            };
            let body = serde_json::to_string(&req).unwrap_or_default();
            let resp = match client::post_json(
                &socket,
                "/v1/ask",
                &body,
                Some("text/event-stream"),
                ASK_READ,
            ) {
                Ok(r) => r,
                Err(e) => {
                    send(
                        &tx,
                        &ctx,
                        Event::AskFailed(format!("cannot reach the service: {e}")),
                    );
                    return;
                }
            };
            if resp.status != 200 {
                let code = resp.status;
                let text = resp.text().unwrap_or_default();
                send(&tx, &ctx, Event::AskFailed(http_error(&text, code)));
                return;
            }
            for ev in sse_events(resp.body) {
                let Ok(ev) = ev else {
                    send(
                        &tx,
                        &ctx,
                        Event::AskFailed("connection to the service was lost".into()),
                    );
                    return;
                };
                match parse_ask_event(&ev.event, &ev.data) {
                    Some(AskEvent::Phase(p)) => {
                        send(&tx, &ctx, Event::Phase(p));
                    }
                    Some(AskEvent::Delta(t)) => {
                        send(&tx, &ctx, Event::Delta(t));
                    }
                    Some(AskEvent::Result(r)) => {
                        send(&tx, &ctx, Event::Answer(r, t0.elapsed().as_secs_f64()));
                        return;
                    }
                    Some(AskEvent::Error(msg)) => {
                        send(&tx, &ctx, Event::AskFailed(msg));
                        return;
                    }
                    None if ev.event == "result" => break,
                    None => {}
                }
            }
            send(
                &tx,
                &ctx,
                Event::AskFailed("the service ended the answer early".into()),
            );
        });
    }
}

impl Drop for Backend {
    /// Stop a daemon this app launched (and the worker in its process group); leave a pre-existing or shared one running.
    fn drop(&mut self) {
        if self.started_daemon {
            docket_proto::lifecycle::shutdown();
        }
    }
}

#[cfg(test)]
mod e2e_tests;
