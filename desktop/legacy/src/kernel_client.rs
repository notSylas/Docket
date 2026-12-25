//! Experimental: send questions to the daemon's agent kernel instead of `/v1/ask`. Off unless `DOCKET_KERNEL_CLIENT=1`.
//! The kernel owns the conversation; the app's own history is not sent.

use docket_proto::api::AskResult;
use serde_json::{json, Value};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

/// Marks the stand-in task id the app stops a kernel turn by (the daemon's task id is not known until it answers).
pub const TASK_PREFIX: &str = "kernel:";

const UNCHECKED: &str = "\n\n(Worded by the local model; not checked against your documents.)";

/// Set from the service's own report (`kernel.v1` among its capabilities).
static ADVERTISED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// Record what the last answered status said about the kernel. A failed poll says nothing and changes nothing.
pub fn note_advertised(reported: Option<bool>) {
    if let Some(on) = reported {
        ADVERTISED.store(on, std::sync::atomic::Ordering::Relaxed);
    }
}

/// The kernel path is used when the service advertises it (`DOCKET_KERNEL_CLIENT=0` forces it off, `=1` forces it on).
pub fn enabled() -> bool {
    decide(
        std::env::var("DOCKET_KERNEL_CLIENT").ok().as_deref(),
        ADVERTISED.load(std::sync::atomic::Ordering::Relaxed),
    )
}

fn decide(env: Option<&str>, advertised: bool) -> bool {
    match env {
        Some("1") => true,
        Some("0") => false,
        _ => advertised,
    }
}

fn stamp(kind: &str) -> String {
    let n = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    format!("{kind}-{n:x}")
}

/// The conversation on screen. The kernel owns conversations; this only remembers which one the app is showing, so that
/// a typed request cannot land anywhere else.
static SHOWN: Mutex<Option<String>> = Mutex::new(None);

pub fn show(conversation: Option<String>) {
    *SHOWN
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner) = conversation;
}

pub fn shown() -> Option<String> {
    SHOWN
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
        .clone()
}

pub fn request_id() -> String {
    stamp("r")
}

pub fn turn_body(
    question: &str,
    conversation: Option<&str>,
    request: &str,
    source_id: Option<String>,
    documents: Vec<String>,
) -> String {
    let mut body = json!({"utterance": question, "request_id": request, "documents": documents, "stream": true});
    if let Some(c) = conversation {
        body["conversation_id"] = json!(c);
    }
    if let Some(s) = source_id {
        body["source_id"] = json!(s);
    }
    body.to_string()
}

pub fn cancel_body(request: &str) -> String {
    json!({"scope": "task", "request_id": request}).to_string()
}

pub enum Outcome {
    /// The answer to show, and the daemon task it came from (for opening citations).
    Answer(Box<AskResult>, Option<String>),
    Cancelled,
    Failed(String),
}

/// What the app should show. The status and the sentence are the runtime's; nothing is inferred here.
pub fn outcome(reply: &str) -> Outcome {
    let Ok(v) = serde_json::from_str::<Value>(reply) else {
        return Outcome::Failed("unexpected response from the service".into());
    };
    let turn = &v["turn"];
    let answer = turn["answer"].as_str().unwrap_or_default().to_string();
    let status = turn["status"].as_str().unwrap_or_default();
    match status {
        "cancelled" | "superseded" => Outcome::Cancelled,
        "answered" | "abstained" | "needs_clarification" => {
            let label = if turn["grounding"] == "model" {
                UNCHECKED
            } else {
                ""
            };
            let result = AskResult {
                answer: format!("{answer}{label}"),
                abstained: status == "abstained",
                citations: serde_json::from_value(turn["citations"].clone()).unwrap_or_default(),
                // The closed outcome as the runtime recorded it; never filled in here.
                answer_outcome: turn["outcome"]
                    .as_str()
                    .or_else(|| v["answer_status"].as_str())
                    .map(String::from),
                ..AskResult::default()
            };
            Outcome::Answer(
                Box::new(result),
                turn["action"]["task_id"].as_str().map(String::from),
            )
        }
        // A refusal is a status of its own, shown as one, never as a failure to connect or as an answer.
        "denied" => Outcome::Answer(
            Box::new(AskResult {
                answer,
                abstained: false,
                answer_outcome: Some("authorization_failure".into()),
                ..AskResult::default()
            }),
            None,
        ),
        "" => Outcome::Failed("unexpected response from the service".into()),
        _ => Outcome::Failed(answer),
    }
}

/// What a stored turn looks like on screen: the answer the runtime recorded, or the sentence for why there is none.
fn shown_turn(t: &Value) -> Value {
    let text = t["answer"].as_str().unwrap_or_default();
    let answer = match (t["status"].as_str(), t["revoked"].as_bool()) {
        (_, Some(true)) => {
            "This answer was removed because its source was removed or changed.".to_string()
        }
        (Some("superseded"), _) => "(replaced by your next request)".to_string(),
        _ if t["grounding"] == "model" => format!("{text}{UNCHECKED}"),
        _ => text.to_string(),
    };
    json!({"question": t["original"], "answer": answer, "abstained": t["status"] == "abstained", "citations": t["citations"], "answer_outcome": t["outcome"], "task_id": t["action"]["task_id"]})
}

/// A conversation command against the kernel, answered in the shape the conversation menu already reads. `list` is the
/// cheap form: which conversations exist and whether anything changed, without the turns.
/// Which mail the assistant reads and whether an account is connected, as the service reports it.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct MailView {
    pub gmail_selected: bool,
    pub simulated: bool,
    /// "disabled", "not_connected", "waiting_for_consent" or "connected".
    pub state: String,
    pub account: Option<String>,
    pub error: Option<String>,
    pub permission: String,
    pub retention: String,
}

impl MailView {
    pub fn read(v: &Value) -> Self {
        let text = |x: &Value| x.as_str().unwrap_or("").to_string();
        MailView {
            gmail_selected: v["selected"] == "gmail",
            simulated: v["simulated"]["available"] == true,
            state: text(&v["gmail"]["state"]),
            account: v["gmail"]["account"].as_str().map(String::from),
            error: v["gmail"]["error"].as_str().map(String::from),
            permission: text(&v["gmail"]["permission"]),
            retention: text(&v["gmail"]["retention"]),
        }
    }

    /// The button's words. The simulated mailbox is never described as a connection.
    pub fn label(&self) -> String {
        match (self.gmail_selected, self.state.as_str(), &self.account) {
            (false, _, _) if self.simulated => "Mail: simulated".into(),
            (true, "connected", Some(a)) => format!("Mail: {a}"),
            (true, "waiting_for_consent", _) => "Mail: waiting for sign-in".into(),
            (true, _, _) => "Mail: Gmail not connected".into(),
            _ => "Mail: none".into(),
        }
    }
}

/// Only Google's own consent page is ever handed to the system browser.
pub fn openable(url: &str) -> bool {
    url.starts_with("https://accounts.google.com/")
}

/// The controlled browser as the service last saw it.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct WebView {
    pub enabled: bool,
    pub open: bool,
    pub title: String,
    pub url: String,
    pub fields: Vec<(String, String)>,
    pub text: String,
    pub tabs: Vec<String>,
    pub elements: usize,
    pub blocked: Vec<String>,
    pub version: u64,
    /// The last picture the assistant took of the test application, if it took one.
    pub look: Option<Look>,
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct Look {
    pub id: String,
    pub size: [usize; 2],
    pub rgba: Vec<u8>,
    /// Where the last answer pointed, in picture pixels.
    pub marked: Vec<[f32; 4]>,
    pub lines: Vec<String>,
    pub version: u64,
    pub url: String,
}

impl Look {
    pub fn read(v: &Value) -> Option<Self> {
        use base64::Engine as _;
        let v = &v["view"];
        let bytes = base64::engine::general_purpose::STANDARD
            .decode(v["picture"].as_str()?)
            .ok()?;
        let (size, rgba) = decode_png(&bytes)?;
        let list = |x: &Value| x.as_array().cloned().unwrap_or_default();
        let marked = list(&v["highlighted"])
            .iter()
            .map(|b| [0, 1, 2, 3].map(|i| b[i].as_f64().unwrap_or(0.0) as f32))
            .collect();
        Some(Look {
            id: v["id"].as_str()?.to_string(),
            size,
            rgba,
            marked,
            version: v["version"].as_u64().unwrap_or(0),
            url: v["url"].as_str().unwrap_or("").to_string(),
            lines: list(&v["ocr"])
                .iter()
                .filter_map(|l| l["text"].as_str().map(String::from))
                .collect(),
        })
    }
}

/// An 8-bit RGB or RGBA picture, which is what the browser writes. Anything else or anything large is not shown.
fn decode_png(bytes: &[u8]) -> Option<([usize; 2], Vec<u8>)> {
    let mut reader = png::Decoder::new(std::io::Cursor::new(bytes))
        .read_info()
        .ok()?;
    let (w, h) = (reader.info().width as usize, reader.info().height as usize);
    if w == 0 || h == 0 || w > 2048 || h > 2048 {
        return None;
    }
    let mut buffer = vec![0; reader.output_buffer_size()?];
    let frame = reader.next_frame(&mut buffer).ok()?;
    buffer.truncate(frame.buffer_size());
    if frame.bit_depth != png::BitDepth::Eight {
        return None;
    }
    let rgba = match frame.color_type {
        png::ColorType::Rgba => buffer,
        png::ColorType::Rgb => buffer
            .as_chunks::<3>()
            .0
            .iter()
            .flat_map(|p| [p[0], p[1], p[2], 255])
            .collect(),
        _ => return None,
    };
    (rgba.len() == w * h * 4).then_some(([w, h], rgba))
}

impl WebView {
    pub fn read(v: &Value) -> Self {
        let text = |x: &Value| x.as_str().unwrap_or("").to_string();
        let list = |x: &Value| x.as_array().cloned().unwrap_or_default();
        let p = &v["page"];
        WebView {
            enabled: v["enabled"] == true,
            open: v["open"] == true,
            title: text(&p["title"]),
            url: text(&p["url"]),
            fields: list(&p["fields"])
                .iter()
                .map(|f| (text(&f[0]), text(&f[1])))
                .collect(),
            text: text(&p["text"]),
            tabs: list(&p["tabs"])
                .iter()
                .map(|t| {
                    format!(
                        "{}{}",
                        text(&t["title"]),
                        if t["current"] == true {
                            " (current)"
                        } else {
                            ""
                        }
                    )
                })
                .collect(),
            elements: list(&p["elements"]).len(),
            blocked: list(&p["blocked"]).iter().map(text).collect(),
            version: p["version"].as_u64().unwrap_or(0),
            look: None,
        }
    }

    pub fn label(&self) -> &'static str {
        if self.open {
            "Browser: open"
        } else {
            "Browser: closed"
        }
    }
}

pub fn web(socket: &std::path::Path, limit: std::time::Duration) -> Result<WebView, String> {
    let get = |path: &str| -> Result<Value, String> {
        let r = docket_proto::client::request(socket, "GET", path, &[], None, Some(limit))
            .map_err(|_| "Could not reach the assistant.".to_string())?;
        serde_json::from_str(&r.text().unwrap_or_default())
            .map_err(|_| "unexpected response from the service".to_string())
    };
    let mut view = WebView::read(&get("/v1/kernel/web")?);
    if view.open {
        view.look = get("/v1/kernel/view").ok().and_then(|v| Look::read(&v));
    }
    Ok(view)
}

/// The synthetic workspace as the service reports it. Absent when it is not enabled.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct WorkspaceView {
    pub enabled: bool,
    pub revoked: bool,
    pub id: String,
    pub root: String,
    pub operations: Vec<String>,
    /// (path, size, is a folder)
    pub files: Vec<(String, u64, bool)>,
    /// (name, file types)
    pub apps: Vec<(String, String)>,
    /// (instance id, application, file, state)
    pub open: Vec<(String, String, String, String)>,
}

impl WorkspaceView {
    pub fn read(v: &Value) -> Self {
        let text = |x: &Value| x.as_str().unwrap_or("").to_string();
        let list = |x: &Value| x.as_array().cloned().unwrap_or_default();
        let words = |x: &Value| list(x).iter().map(text).collect::<Vec<_>>();
        WorkspaceView {
            enabled: v["enabled"] == true,
            revoked: v["revoked"] == true,
            id: text(&v["id"]),
            root: text(&v["root"]),
            operations: words(&v["operations"]),
            files: list(&v["files"])
                .iter()
                .map(|f| {
                    (
                        text(&f["path"]),
                        f["size"].as_u64().unwrap_or(0),
                        f["dir"] == true,
                    )
                })
                .collect(),
            apps: list(&v["apps"])
                .iter()
                .map(|a| (text(&a["name"]), words(&a["types"]).join(", ")))
                .collect(),
            open: list(&v["open"])
                .iter()
                .map(|x| {
                    (
                        text(&x["id"]),
                        text(&x["app"]),
                        text(&x["path"]),
                        text(&x["state"]),
                    )
                })
                .collect(),
        }
    }

    /// What the service's permission allows, in the panel's words.
    pub fn permission(&self) -> String {
        if self.revoked {
            "Permission withdrawn".into()
        } else {
            format!("Allowed: {}", self.operations.join(", "))
        }
    }
}

/// Read the workspace, after doing `action` ("revoke", or "close" with an instance id) if one is given.
pub fn workspace(
    socket: &std::path::Path,
    action: Option<(&str, Value)>,
    limit: std::time::Duration,
) -> Result<WorkspaceView, String> {
    let call = |method: &str, path: &str, body: Option<String>| -> Result<Value, String> {
        let headers: &[(&str, &str)] = if body.is_some() {
            &[("Content-Type", "application/json")]
        } else {
            &[]
        };
        let r = docket_proto::client::request(
            socket,
            method,
            path,
            headers,
            body.as_deref().map(str::as_bytes),
            Some(limit),
        )
        .map_err(|_| "Could not reach the assistant.".to_string())?;
        let code = r.status;
        let v: Value = serde_json::from_str(&r.text().unwrap_or_default())
            .map_err(|_| "unexpected response from the service".to_string())?;
        if code == 200 {
            Ok(v)
        } else {
            Err(v["error"]["message"]
                .as_str()
                .unwrap_or("that did not work")
                .to_string())
        }
    };
    match action {
        Some(("revoke", _)) => drop(call("POST", "/v1/kernel/workspace/revoke", None)?),
        Some(("close", body)) => drop(call(
            "POST",
            "/v1/kernel/workspace/close",
            Some(body.to_string()),
        )?),
        _ => {}
    }
    Ok(WorkspaceView::read(&call(
        "GET",
        "/v1/kernel/workspace",
        None,
    )?))
}

/// One state-changing action as the service records it. The preview is the service's, derived from what would run.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct ActionView {
    pub id: String,
    pub state: String,
    pub digest: String,
    pub target: String,
    pub preview: Vec<(String, String)>,
    pub report: String,
    pub expires_in_ms: u64,
}

impl ActionView {
    pub fn read(v: &Value) -> Self {
        let text = |x: &Value| x.as_str().unwrap_or("").to_string();
        ActionView {
            id: text(&v["id"]),
            state: text(&v["state"]),
            digest: text(&v["digest"]),
            target: text(&v["target"]),
            preview: v["preview"]
                .as_array()
                .cloned()
                .unwrap_or_default()
                .iter()
                .map(|r| (text(&r[0]), text(&r[1])))
                .collect(),
            report: text(&v["report"]),
            expires_in_ms: v["expires_in_ms"].as_u64().unwrap_or(0),
        }
    }

    pub fn waiting(&self) -> bool {
        self.state == "awaiting_approval"
    }

    /// The one-word state shown on the card.
    pub fn badge(&self) -> &'static str {
        match self.state.as_str() {
            "awaiting_approval" => "Waiting for approval",
            "executing" | "verifying" => "Carrying out",
            "succeeded" => "Done and verified",
            "failed" => "Failed",
            "denied" => "Not permitted",
            "rejected" => "Rejected",
            "expired" => "Expired",
            "invalidated" => "Out of date",
            "cancelled" => "Cancelled",
            "outcome_unknown" | "reconciliation_required" => "Outcome unknown",
            "reconciled" => "Checked afterwards",
            _ => "Unknown state",
        }
    }
}

/// One long-running task as the service reports it. Nothing here is worked out by the window.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct WorkTask {
    pub id: String,
    pub number: u64,
    pub title: String,
    pub goal: String,
    pub state: String,
    pub status: String,
    /// (title, state, note)
    pub steps: Vec<(String, String, String)>,
    pub result: String,
    pub error: String,
    pub evidence: Vec<String>,
    /// The choices of the question it is waiting on.
    pub choices: Vec<String>,
    /// (target, report) of its change.
    pub action: Option<(String, String)>,
    pub created_ms: u64,
    pub updated_ms: u64,
    pub cancel: bool,
    pub pause: bool,
    pub resume: bool,
}

impl WorkTask {
    pub fn read(v: &Value) -> Self {
        let text = |x: &Value| x.as_str().unwrap_or("").to_string();
        let list = |x: &Value| x.as_array().cloned().unwrap_or_default();
        WorkTask {
            id: text(&v["id"]),
            number: v["number"].as_u64().unwrap_or(0),
            title: text(&v["title"]),
            goal: text(&v["goal"]),
            state: text(&v["state"]),
            status: text(&v["status"]),
            steps: list(&v["steps"])
                .iter()
                .map(|s| (text(&s["title"]), text(&s["state"]), text(&s["note"])))
                .collect(),
            result: text(&v["result"]),
            error: text(&v["error"]),
            evidence: list(&v["evidence"]).iter().map(text).collect(),
            choices: list(&v["question"]["choices"]).iter().map(text).collect(),
            action: v["action"]
                .is_object()
                .then(|| (text(&v["action"]["target"]), text(&v["action"]["report"]))),
            created_ms: v["created_ms"].as_u64().unwrap_or(0),
            updated_ms: v["updated_ms"].as_u64().unwrap_or(0),
            cancel: v["can"]["cancel"] == true,
            pause: v["can"]["pause"] == true,
            resume: v["can"]["resume"] == true,
        }
    }

    pub fn needs_you(&self) -> bool {
        matches!(
            self.state.as_str(),
            "waiting_clarification" | "waiting_approval"
        )
    }
}

/// The tasks, newest first, after doing `command` (task id, "cancel" | "pause" | "resume" | "answer-N") if one is given.
/// What the service said about the command, or why it refused, comes back as the second value.
pub fn work(
    socket: &std::path::Path,
    command: Option<(&str, &str)>,
    limit: std::time::Duration,
) -> Result<(Vec<WorkTask>, Option<String>), String> {
    let call = |method: &str, path: &str| -> Result<(u16, Value), String> {
        let r = docket_proto::client::request(socket, method, path, &[], None, Some(limit))
            .map_err(|_| "Could not reach the assistant.".to_string())?;
        let code = r.status;
        Ok((
            code,
            serde_json::from_str(&r.text().unwrap_or_default())
                .map_err(|_| "unexpected response from the service".to_string())?,
        ))
    };
    let mut said = None;
    if let Some((id, verb)) = command {
        let (code, v) = call(
            "POST",
            &format!("/v1/kernel/work/{id}/{verb}?session_id=local"),
        )?;
        said = Some(if code == 200 {
            v["said"].as_str().unwrap_or("Done.").to_string()
        } else {
            v["error"]["message"]
                .as_str()
                .unwrap_or("That did not work.")
                .to_string()
        });
    }
    let (code, v) = call("GET", "/v1/kernel/work?session_id=local")?;
    let tasks = v["tasks"]
        .as_array()
        .filter(|_| code == 200)
        .ok_or("unexpected response from the service")?;
    Ok((tasks.iter().map(WorkTask::read).collect(), said))
}

/// What the service says it can do, and where it keeps things.
pub fn about(socket: &std::path::Path, limit: std::time::Duration) -> Result<Value, String> {
    let r = docket_proto::client::request(
        socket,
        "GET",
        "/v1/kernel/about?session_id=local",
        &[],
        None,
        Some(limit),
    )
    .map_err(|_| "Could not reach the assistant.".to_string())?;
    let code = r.status;
    let v: Value = serde_json::from_str(&r.text().unwrap_or_default())
        .map_err(|_| "unexpected response from the service".to_string())?;
    if code != 200 || !v["capabilities"].is_array() {
        return Err("unexpected response from the service".into());
    }
    Ok(v)
}

/// What this user's session holds: saved entries, proposals, scheduled items and notifications. With a command
/// ("forget" | "correct" | "accept" | …, id, new value) it is done first and the reply carries what was said.
pub fn memory(
    socket: &std::path::Path,
    command: Option<(&str, &str, Option<&str>)>,
    limit: std::time::Duration,
) -> Result<Value, String> {
    // Agreeing to keep something is not taken over the ordinary socket (SAF-05).
    if let Some(("accept", id, shown)) = command {
        return accept_memory(socket, id, shown.unwrap_or(""), limit);
    }
    let (method, path, body) = match command {
        Some((verb, id, value)) => (
            "POST",
            format!("/v1/kernel/memory/{verb}/{id}?session_id=local"),
            value.map(|v| serde_json::json!({"value": v}).to_string()),
        ),
        None => (
            "GET",
            "/v1/kernel/memory?session_id=local".to_string(),
            None,
        ),
    };
    let headers: &[(&str, &str)] = if body.is_some() {
        &[("Content-Type", "application/json")]
    } else {
        &[]
    };
    let r = docket_proto::client::request(
        socket,
        method,
        &path,
        headers,
        body.as_deref().map(str::as_bytes),
        Some(limit),
    )
    .map_err(|_| "Could not reach the assistant.".to_string())?;
    let code = r.status;
    let v: Value = serde_json::from_str(&r.text().unwrap_or_default())
        .map_err(|_| "unexpected response from the service".to_string())?;
    if code != 200 || !v["records"].is_array() {
        return Err("unexpected response from the service".into());
    }
    Ok(v)
}

/// Agree to a proposal the only two ways the service takes it: over this window's private approval channel, bound to the
/// digest of what was shown; otherwise by asking for the confirmation window, which decides nothing by itself.
fn accept_memory(
    socket: &std::path::Path,
    id: &str,
    shown: &str,
    limit: std::time::Duration,
) -> Result<Value, String> {
    let said = match decide_privately(id, "consent", shown, limit) {
        Some(reply) => {
            let (code, v) = reply?;
            let words = if code == 200 {
                v["message"].as_str()
            } else {
                v["error"]["message"].as_str()
            };
            words.unwrap_or("That did not work.").to_string()
        }
        None => {
            let opened = docket_proto::client::request(
                socket,
                "POST",
                "/v1/kernel/approver",
                &[],
                None,
                Some(limit),
            )
            .map_err(|_| "Could not reach the assistant.".to_string())?;
            if opened.status == 200 {
                "Confirm it in the confirmation window, or say \u{201c}save it\u{201d} in the conversation.".to_string()
            } else {
                "This window cannot confirm that. Say \u{201c}save it\u{201d} in the conversation."
                    .to_string()
            }
        }
    };
    let mut state = memory(socket, None, limit)?;
    state["message"] = Value::String(said);
    Ok(state)
}

/// The private channel to the service that started this window: the only place an approval is accepted.
static APPROVALS: std::sync::Mutex<Option<std::os::unix::net::UnixStream>> =
    std::sync::Mutex::new(None);

/// Take the channel the service handed over, if it did. Called once, before anything else is started: the descriptor must
/// not reach a program this one launches, and no other process may take it from this one.
pub fn adopt_approval_channel() {
    use std::os::fd::FromRawFd;
    let Some(fd) = std::env::var("DOCKET_APPROVAL_FD")
        .ok()
        .and_then(|v| v.parse::<i32>().ok())
    else {
        return;
    };
    std::env::remove_var("DOCKET_APPROVAL_FD");
    // SAFETY: a process flag, a flag on the named descriptor, and ownership of that descriptor, which the service passed
    // to this process for this purpose. F_SETFD fails if it is not open.
    unsafe {
        libc::prctl(libc::PR_SET_DUMPABLE, 0, 0, 0, 0);
        if fd > 2 && libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC) == 0 {
            *APPROVALS
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner) =
                Some(std::os::unix::net::UnixStream::from_raw_fd(fd));
        }
    }
}

/// Send one decision over the private channel. `None`: there is no channel.
fn decide_privately(
    id: &str,
    what: &str,
    digest: &str,
    limit: std::time::Duration,
) -> Option<Result<(u16, Value), String>> {
    use std::io::{BufRead, Write};
    let mut held = APPROVALS
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    let stream = held.as_mut()?;
    let lost = || {
        "The approval channel to the assistant was lost. Close this window and open it again."
            .to_string()
    };
    let out = (|| {
        stream.set_read_timeout(Some(limit)).map_err(|_| lost())?;
        let line = serde_json::json!({"op": what, "id": id, "digest": digest}).to_string() + "\n";
        stream.write_all(line.as_bytes()).map_err(|_| lost())?;
        let mut reply = String::new();
        std::io::BufReader::new(&mut *stream)
            .read_line(&mut reply)
            .map_err(|_| lost())?;
        let v: Value = serde_json::from_str(&reply).map_err(|_| lost())?;
        Ok((v["status"].as_u64().unwrap_or(0) as u16, v["body"].clone()))
    })();
    // A half-read reply would be taken for the next one, so a failed exchange ends the channel.
    if out.is_err() {
        *held = None;
    }
    Some(out)
}

/// The actions, after doing `decision` (action id, "approve" | "reject" | "cancel" | "reconcile", digest) if one is given.
/// `None` when the service has no actions switched on. A refused decision comes back as the second value.
pub fn actions(
    socket: &std::path::Path,
    decision: Option<(&str, &str, &str)>,
    limit: std::time::Duration,
) -> Result<(Option<Vec<ActionView>>, Option<String>), String> {
    let call = |method: &str, path: &str, body: Option<String>| -> Result<(u16, Value), String> {
        let headers: &[(&str, &str)] = if body.is_some() {
            &[("Content-Type", "application/json")]
        } else {
            &[]
        };
        let r = docket_proto::client::request(
            socket,
            method,
            path,
            headers,
            body.as_deref().map(str::as_bytes),
            Some(limit),
        )
        .map_err(|_| "Could not reach the assistant.".to_string())?;
        let code = r.status;
        Ok((
            code,
            serde_json::from_str(&r.text().unwrap_or_default()).unwrap_or(Value::Null),
        ))
    };
    let mut refused = None;
    if let Some((id, what, digest)) = decision {
        let body = (what == "approve").then(|| serde_json::json!({"digest": digest}).to_string());
        let private = matches!(what, "approve" | "reject")
            .then(|| decide_privately(id, what, digest, limit))
            .flatten();
        let (code, v) = match private {
            Some(r) => r?,
            None => call("POST", &format!("/v1/kernel/actions/{id}/{what}"), body)?,
        };
        if code != 200 {
            refused = Some(
                v["error"]["message"]
                    .as_str()
                    .unwrap_or("that did not work")
                    .to_string(),
            );
        }
    }
    let (_, v) = call("GET", "/v1/kernel/actions", None)?;
    let list = (v["enabled"] == true).then(|| {
        v["actions"]
            .as_array()
            .cloned()
            .unwrap_or_default()
            .iter()
            .map(ActionView::read)
            .collect()
    });
    Ok((list, refused))
}

/// Read the mail status, after doing `action` (a path under /v1/kernel/mail) if one is given. A connect action also
/// returns the address to open.
pub fn mail(
    socket: &std::path::Path,
    action: Option<(&str, Value)>,
    limit: std::time::Duration,
) -> Result<(MailView, Option<String>), String> {
    let call = |method: &str, path: &str, body: Option<String>| -> Result<Value, String> {
        let headers: &[(&str, &str)] = if body.is_some() {
            &[("Content-Type", "application/json")]
        } else {
            &[]
        };
        let r = docket_proto::client::request(
            socket,
            method,
            path,
            headers,
            body.as_deref().map(str::as_bytes),
            Some(limit),
        )
        .map_err(|_| "Could not reach the assistant.".to_string())?;
        let code = r.status;
        let v: Value = serde_json::from_str(&r.text().unwrap_or_default())
            .map_err(|_| "unexpected response from the service".to_string())?;
        if code == 200 {
            Ok(v)
        } else {
            Err(v["error"]["message"]
                .as_str()
                .unwrap_or("that did not work")
                .to_string())
        }
    };
    let mut open = None;
    if let Some((name, body)) = action {
        open = call(
            "POST",
            &format!("/v1/kernel/mail/{name}"),
            Some(body.to_string()),
        )?["open"]
            .as_str()
            .map(String::from);
    }
    Ok((MailView::read(&call("GET", "/v1/kernel/mail", None)?), open))
}

pub fn conversations(
    socket: &std::path::Path,
    command: Option<Value>,
    limit: std::time::Duration,
) -> Result<Value, String> {
    let call = |method: &str, path: &str| -> Result<Value, String> {
        let r = docket_proto::client::request(socket, method, path, &[], None, Some(limit))
            .map_err(|_| "Could not reach the assistant.".to_string())?;
        let code = r.status;
        let v: Value = serde_json::from_str(&r.text().unwrap_or_default())
            .map_err(|_| "unexpected response from the service".to_string())?;
        if code == 200 {
            Ok(v)
        } else {
            Err(v["error"]["message"]
                .as_str()
                .unwrap_or("the conversation could not be changed")
                .to_string())
        }
    };
    let command = command.unwrap_or(Value::Null);
    let action = command["action"].as_str().unwrap_or("load");
    let id = command["id"].as_str().filter(|i| {
        i.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
    });
    match (action, id) {
        ("new", _) => drop(call("POST", "/v1/kernel/conversations")?),
        ("switch", Some(id)) => drop(call(
            "POST",
            &format!("/v1/kernel/conversations/{id}/select"),
        )?),
        ("delete", Some(id)) => drop(call("DELETE", &format!("/v1/kernel/conversations/{id}"))?),
        _ => {}
    }
    let mut state = call("GET", "/v1/kernel/conversations")?;
    let current = state["current"].as_str().map(String::from);
    let entry = state["conversations"]
        .as_array()
        .into_iter()
        .flatten()
        .find(|c| c["id"].as_str() == current.as_deref())
        .cloned()
        .unwrap_or_default();
    state["stamp"] = json!(format!(
        "{}:{}:{}",
        current.clone().unwrap_or_default(),
        entry["turns"],
        entry["finished"]
    ));
    if let Some(q) = command["query"].as_str().map(str::to_lowercase) {
        if let Some(list) = state["conversations"].as_array_mut() {
            list.retain(|c| {
                c["title"]
                    .as_str()
                    .is_some_and(|t| t.to_lowercase().contains(&q))
            });
        }
    }
    if action != "list" && action != "search" {
        let turns = match &current {
            Some(c) => call("GET", &format!("/v1/kernel/conversations/{c}"))?["turns"].clone(),
            None => json!([]),
        };
        state["turns"] = turns
            .as_array()
            .into_iter()
            .flatten()
            .filter(|t| t["status"] != "running")
            .map(shown_turn)
            .collect();
    }
    Ok(state)
}

/// What the runtime reported about one request, in order. Nothing here is inferred or timed by the window.
#[derive(Debug, Default, Clone, PartialEq)]
pub struct TaskView {
    pub request: String,
    /// (what happened, finished)
    pub steps: Vec<(String, bool)>,
    /// Set once the runtime has given a final status.
    pub outcome: Option<String>,
}

fn tool_label(tool: &str) -> &str {
    match tool {
        "documents.ask" => "Asking your documents",
        "documents.list" => "Listing your documents",
        "documents.observe" => "Analysing your files",
        "calculator" => "Calculating",
        "recall" => "Returning an earlier result",
        "mail.accounts" => "Checking mail accounts",
        "mail.search" => "Searching mail",
        "browser.open" => "Opening the browser",
        "browser.observe" | "browser.list_tabs" => "Reading the page",
        "browser.click" | "browser.submit" | "browser.fill" => "Using the page",
        "browser.back" | "browser.select_tab" => "Moving between pages",
        "browser.find" => "Looking through the portal",
        "browser.close" => "Closing the browser",
        "mail.read" => "Reading a mail thread",
        "mail.attention" => "Ranking mail by the stated rules",
        "mail.compare" => "Comparing mail with a document",
        "mail.reply_preview" => "Preparing a local draft preview",
        other => other,
    }
}

impl TaskView {
    pub fn new(request: &str) -> Self {
        Self {
            request: request.to_string(),
            ..Self::default()
        }
    }

    fn close(&mut self) {
        self.steps.iter_mut().for_each(|s| s.1 = true);
    }

    fn start(&mut self, what: &str) {
        self.close();
        self.steps.push((what.to_string(), false));
    }

    pub fn apply(&mut self, event: &str, data: &Value) {
        let word = |k: &str| data[k].as_str().unwrap_or("");
        match event {
            "turn_accepted" => self.start("Accepted"),
            "resolving" => self.start("Working out what was asked"),
            "action_started" => self.start(tool_label(word("tool"))),
            "action_finished" => self.close(),
            "phase" => match word("phase") {
                "loading_inbox" => self.start("Browser view: loading the inbox page"),
                "opening_thread" => self.start("Browser view: following the link"),
                "checking_page" => self.start("Browser view: checking the page"),
                "retrieving" => self.start("Retrieving passages"),
                "answering" => self.start("Writing the answer"),
                "validating" => self.start("Checking citations"),
                _ => {}
            },
            "result" => {
                self.close();
                self.outcome = Some(
                    match data["turn"]["status"].as_str().unwrap_or("") {
                        "answered" => "Result ready",
                        "abstained" => "Finished: the evidence did not support an answer",
                        "needs_clarification" => "Waiting for your answer to a question",
                        "cancelled" => "Cancelled: no result",
                        "superseded" => "Replaced by a newer request",
                        "denied" => "Refused: not permitted",
                        "busy" => "Not run: the engine was busy",
                        "budget_exhausted" => "Not run: the model allowance is used up",
                        _ => "Failed",
                    }
                    .to_string(),
                );
            }
            "error" => {
                self.close();
                // The app also reports a refused turn as a failed request; the kernel's own word for it stands.
                self.outcome.get_or_insert_with(|| "Failed".into());
            }
            _ => {}
        }
    }

    /// One line for the window: completed steps are marked, the running one is last.
    pub fn line(&self) -> String {
        let steps: Vec<String> = self
            .steps
            .iter()
            .map(|(s, done)| {
                if *done {
                    format!("✔ {s}")
                } else {
                    format!("… {s}")
                }
            })
            .collect();
        steps.join("   ")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn status_and_wording_come_from_the_runtime() {
        let ok = r#"{"turn":{"status":"answered","grounding":"documents","answer":"42,000 [a#1]","action":{"task_id":"t-1"},
                     "citations":[{"label":"[a#1]","source_display_name":"a","chunk_id":"c"}]}}"#;
        let Outcome::Answer(r, task) = outcome(ok) else {
            panic!()
        };
        assert_eq!(
            (r.answer.as_str(), r.citations.len(), task.as_deref()),
            ("42,000 [a#1]", 1, Some("t-1"))
        );
        let Outcome::Answer(r, _) =
            outcome(r#"{"turn":{"status":"answered","grounding":"model","answer":"Hi."}}"#)
        else {
            panic!()
        };
        assert!(r.answer.contains("not checked against your documents"));
        assert!(
            matches!(outcome(r#"{"turn":{"status":"failed","answer":"I couldn't."}}"#), Outcome::Failed(m) if m == "I couldn't.")
        );
        assert!(matches!(
            outcome(r#"{"turn":{"status":"cancelled","answer":""}}"#),
            Outcome::Cancelled
        ));
        assert!(matches!(outcome("{}"), Outcome::Failed(_)));
    }

    #[test]
    fn the_closed_outcome_is_passed_on_unchanged_and_a_refusal_is_not_an_error() {
        let turn = |status: &str, outcome: &str| {
            format!(
                r#"{{"turn":{{"status":"{status}","grounding":"documents","answer":"text","outcome":"{outcome}"}}}}"#
            )
        };
        for (status, outcome) in [
            ("answered", "partial"),
            ("answered", "complete"),
            ("abstained", "insufficient_evidence"),
            ("abstained", "unsupported_operation"),
            ("needs_clarification", "clarification_required"),
        ] {
            let Outcome::Answer(r, _) = outcome_of_reply(&turn(status, outcome)) else {
                panic!("{status}")
            };
            assert_eq!(r.answer_outcome.as_deref(), Some(outcome));
            assert_eq!(r.abstained, status == "abstained");
        }
        let Outcome::Answer(r, _) = outcome_of_reply(&turn("denied", "authorization_failure"))
        else {
            panic!()
        };
        assert_eq!(
            (r.answer_outcome.as_deref(), r.abstained),
            (Some("authorization_failure"), false)
        );
        // The envelope's answer_status is the fallback when the turn carries none.
        let Outcome::Answer(r, _) = outcome_of_reply(
            r#"{"answer_status":"partial","turn":{"status":"answered","answer":"x"}}"#,
        ) else {
            panic!()
        };
        assert_eq!(r.answer_outcome.as_deref(), Some("partial"));
        assert!(matches!(
            outcome_of_reply(&turn("failed", "infrastructure_failure")),
            Outcome::Failed(_)
        ));
    }

    fn outcome_of_reply(s: &str) -> Outcome {
        outcome(s)
    }

    #[test]
    fn the_kernel_path_follows_the_service_unless_forced() {
        assert!(decide(None, true) && !decide(None, false));
        assert!(decide(Some("1"), false) && !decide(Some("0"), true));
        assert!(decide(Some(""), true));
    }

    #[test]
    fn the_workspace_panel_shows_what_the_service_reports() {
        let v = WorkspaceView::read(
            &json!({"enabled": true, "revoked": false, "id": "ws-1", "operations": ["read", "write"],
            "files": [{"path": "reports/a.md", "size": 3, "dir": false}], "apps": [{"name": "Text viewer", "types": ["md", "txt"]}],
            "open": [{"id": "act-1", "app": "viewer", "path": "reports/a.md", "state": "running"}]}),
        );
        assert_eq!(
            (
                v.permission().as_str(),
                v.files[0].0.as_str(),
                v.apps[0].1.as_str(),
                v.open[0].3.as_str()
            ),
            ("Allowed: read, write", "reports/a.md", "md, txt", "running")
        );
        let gone = WorkspaceView::read(
            &json!({"enabled": true, "revoked": true, "operations": ["read"], "files": []}),
        );
        assert_eq!(gone.permission(), "Permission withdrawn");
        assert!(!WorkspaceView::read(&json!({"enabled": false})).enabled);
    }

    #[test]
    fn a_simulated_mailbox_is_never_shown_as_connected() {
        let v = |selected: &str, state: &str| {
            MailView::read(
                &json!({"selected": selected, "simulated": {"available": true},
            "gmail": {"state": state, "account": (state == "connected").then_some("a@b.example")}}),
            )
        };
        assert_eq!(v("simulated", "connected").label(), "Mail: simulated");
        assert_eq!(
            v("gmail", "not_connected").label(),
            "Mail: Gmail not connected"
        );
        assert_eq!(v("gmail", "connected").label(), "Mail: a@b.example");
        assert!(
            openable("https://accounts.google.com/o/oauth2/v2/auth?x=1")
                && !openable("https://accounts.google.com.evil.example/")
                && !openable("file:///etc/passwd")
        );
    }

    #[test]
    fn the_task_view_shows_only_what_was_reported() {
        let mut v = TaskView::new("find the email");
        for (event, data) in [
            ("turn_accepted", json!({})),
            ("resolving", json!({})),
            ("action_started", json!({"tool": "mail.search"})),
        ] {
            v.apply(event, &data);
        }
        assert!(v.line().ends_with("… Searching mail") && v.outcome.is_none());
        v.apply("result", &json!({"turn": {"status": "cancelled"}}));
        assert_eq!(v.outcome.as_deref(), Some("Cancelled: no result"));
        assert!(!v.line().contains('…'));
        let mut v = TaskView::new("send it");
        v.apply("result", &json!({"turn": {"status": "denied"}}));
        v.apply("error", &json!(null));
        assert_eq!(v.outcome.as_deref(), Some("Refused: not permitted"));
    }
}

#[cfg(test)]
mod memory_accept_tests {
    use super::*;
    use std::io::{BufRead, Read, Write};
    use std::sync::{Arc, Mutex};

    #[test]
    fn agreeing_goes_by_the_private_channel_or_the_confirmation_window_never_the_plain_route() {
        let path = std::env::temp_dir().join(format!("legacy-accept-{}.sock", std::process::id()));
        let _ = std::fs::remove_file(&path);
        let server = std::os::unix::net::UnixListener::bind(&path).unwrap();
        let asked: Arc<Mutex<Vec<String>>> = Default::default();
        let log = asked.clone();
        std::thread::spawn(move || {
            for mut stream in server.incoming().flatten() {
                let mut head = [0u8; 2048];
                let n = stream.read(&mut head).unwrap_or(0);
                let line = String::from_utf8_lossy(&head[..n])
                    .lines()
                    .next()
                    .unwrap_or("")
                    .to_string();
                log.lock().unwrap().push(line);
                let body = r#"{"records":[]}"#;
                let _ = write!(
                    stream,
                    "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                    body.len()
                );
            }
        });
        let wait = std::time::Duration::from_secs(5);
        let reply = memory(&path, Some(("accept", "p1", Some("d1"))), wait).unwrap();
        assert!(
            reply["message"]
                .as_str()
                .unwrap()
                .contains("confirmation window"),
            "{reply}"
        );
        {
            let seen = asked.lock().unwrap();
            assert!(seen[0].starts_with("POST /v1/kernel/approver"), "{seen:?}");
            assert!(
                !seen.iter().any(|l| l.contains("/memory/accept")),
                "{seen:?}"
            );
        }
        // With the channel the service handed over: the decision goes there, with what was shown.
        let (mine, theirs) = std::os::unix::net::UnixStream::pair().unwrap();
        *APPROVALS.lock().unwrap() = Some(mine);
        let service = std::thread::spawn(move || {
            let mut line = String::new();
            std::io::BufReader::new(&theirs)
                .read_line(&mut line)
                .unwrap();
            (&theirs)
                .write_all(b"{\"status\":200,\"body\":{\"message\":\"Saved.\"}}\n")
                .unwrap();
            serde_json::from_str::<Value>(&line).unwrap()
        });
        let reply = memory(&path, Some(("accept", "p1", Some("d1"))), wait);
        *APPROVALS.lock().unwrap() = None;
        assert_eq!(reply.unwrap()["message"], "Saved.");
        assert_eq!(
            service.join().unwrap(),
            serde_json::json!({"op": "consent", "id": "p1", "digest": "d1"})
        );
        let _ = std::fs::remove_file(&path);
    }
}
