//! Voice as a client of the docketd agent kernel. The kernel owns the conversation: what was said before, what a
//! request means, which tool runs and what is cancelled. This sends what was heard and speaks what comes back. No
//! gateway, no history, no offers, no rewriting here.
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use docket_proto::api::{AskResult, Phase};
use docket_proto::client::sse_events;
use serde_json::{json, Value};

use crate::engines::{Answerer, Outcome, Progress};
use crate::http;
use crate::session::Cancel;

pub struct KernelAnswerer {
    socket: PathBuf,
    /// Chosen at start-up, never from speech.
    source: Option<String>,
    /// `--documents`: chosen at start-up as well. The window's selection can only narrow it further.
    documents: Option<Vec<String>>,
    /// Where the window leaves the documents ticked in it (`DOCKET_VOICE_SCOPE`).
    scope_file: Option<PathBuf>,
    /// What the recogniser delivered for the request about to be sent; absent for typed text.
    heard: Mutex<Option<Value>>,
    next: AtomicU64,
    /// Document names, and when they were read.
    names: Mutex<Option<(Instant, Vec<String>)>>,
    /// Chosen at start-up (`--conversation`), never learned from the reply: the daemon's "current conversation" is
    /// what keeps voice and desktop together when a conversation is started elsewhere.
    conversation: Option<String>,
    /// The request and conversation of the last finished turn, to report what was heard of it.
    last: Mutex<Option<(String, String)>>,
}

impl KernelAnswerer {
    pub fn connect(socket: &Path, source: Option<&str>, documents: Option<&str>, conversation: Option<&str>) -> anyhow::Result<Self> {
        let documents = documents.map(document_list).transpose()?;
        let mut r = http::unix_request(socket, "GET", "/v1/kernel/tools", "application/json", b"", None)?;
        let mut text = String::new();
        r.read_to_string(&mut text)?;
        anyhow::ensure!(r.status == 200, "the daemon has no agent kernel (start it with DOCKET_KERNEL=on): {}", r.status);
        Ok(Self { socket: socket.to_path_buf(), source: source.map(str::to_string), documents,
                  scope_file: std::env::var_os("DOCKET_VOICE_SCOPE").map(PathBuf::from), heard: Mutex::new(None), next: AtomicU64::new(1), names: Mutex::new(None), conversation: conversation.map(str::to_string), last: Mutex::new(None) })
    }

    fn request_id(&self) -> String {
        let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0);
        format!("voice-{t:x}-{}", self.next.fetch_add(1, Ordering::Relaxed))
    }

    /// Said explicitly rather than inferred by the daemon from a closed connection, which it may notice late.
    fn cancel_turn(&self, request: &str) {
        let body = json!({"scope": "task", "request_id": request}).to_string();
        let _ = http::unix_request(&self.socket, "POST", "/v1/kernel/cancel", "application/json", body.as_bytes(), None);
    }
}

/// `--documents ID,ID`. Refused at start-up rather than ignored when it is not a usable selection.
pub fn document_list(text: &str) -> anyhow::Result<Vec<String>> {
    let ids: Vec<String> = text.split(',').map(str::trim).map(str::to_string).collect();
    anyhow::ensure!(docket_proto::documents::valid_scope_documents(&ids), "--documents takes a list of document ids, ID,ID");
    Ok(ids)
}

/// What the window says is ticked. An empty list is "no restriction"; a file that is absent or cannot be understood is
/// not, and is an error.
fn chosen(file: &Path) -> Result<Vec<String>, ()> {
    let ids: Vec<String> = serde_json::from_str(&std::fs::read_to_string(file).map_err(|_| ())?).map_err(|_| ())?;
    if ids.is_empty() || docket_proto::documents::valid_scope_documents(&ids) {
        Ok(ids)
    } else {
        Err(())
    }
}

const SCOPE_UNREADABLE: &str = "I couldn't read which documents are selected, so I didn't ask. Select them again in the window.";
const SCOPE_EMPTY: &str = "The documents ticked in the window are outside the ones I was started with, so I didn't ask.";

/// The documents a request is held to: the start-up list and the window's selection both restrict, neither widens.
/// `Err` is what to say instead of sending the request.
fn restriction(start: Option<&[String]>, window: Option<&Path>) -> Result<Vec<String>, &'static str> {
    let ticked = window.map(chosen).transpose().map_err(|_| SCOPE_UNREADABLE)?.unwrap_or_default();
    match start {
        None => Ok(ticked),
        Some(s) if ticked.is_empty() => Ok(s.to_vec()),
        Some(s) => {
            let both: Vec<String> = ticked.into_iter().filter(|d| s.contains(d)).collect();
            if both.is_empty() { Err(SCOPE_EMPTY) } else { Ok(both) }
        }
    }
}

const VOCABULARY_FRESH: Duration = Duration::from_secs(30);
const VOCABULARY_WAIT: Duration = Duration::from_secs(2);

/// Where a request that names no conversation would go now. The window can change it between a question asked back and
/// the reply to it. When it cannot be read the stamp differs, so the waiting question is withdrawn rather than sent.
fn current_conversation(socket: &Path) -> Option<String> {
    let mut r = http::unix_request_within(socket, "/v1/kernel/conversations", VOCABULARY_WAIT).ok()?;
    let mut text = String::new();
    r.read_to_string(&mut text).ok()?;
    let v: Value = serde_json::from_str(&text).ok()?;
    Some(v["current"].as_str().unwrap_or_default().to_string())
}

/// What a new draft adds to what has been said. None when it no longer begins with it (the daemon withdrew or rewrote it).
fn unsaid<'a>(said: &str, draft: &'a str) -> Option<&'a str> {
    draft.strip_prefix(said).filter(|rest| said.is_empty() || rest.is_empty() || rest.starts_with(char::is_whitespace))
}

/// The speakable result of a finished turn; `None` when nothing is to be said (replaced or cancelled).
pub fn result_of(turn: &Value) -> Option<AskResult> {
    let status = turn["status"].as_str().unwrap_or("");
    if matches!(status, "superseded" | "cancelled" | "running") {
        return None;
    }
    let mut result = json!({"answer": turn["answer"].as_str().unwrap_or(""), "abstained": status == "abstained",
                            "citations": if turn["citations"].is_array() { turn["citations"].clone() } else { json!([]) }});
    // What is wrong with the answer is said aloud too.
    for key in ["warning_codes", "completeness", "abstention_reason"] {
        if !turn[key].is_null() {
            result[key] = turn[key].clone();
        }
    }
    if turn["outcome"] == "partial" && turn["completeness"].is_null() {
        result["completeness"] = json!({"status": "incomplete"});
    }
    serde_json::from_value(result).ok()
}

/// Notices that ask for approval are kept apart: they are spoken as uninterruptible prompts, not appended to the answer.
pub fn split_notices<'a>(notices: impl Iterator<Item = &'a str>) -> (Vec<String>, Vec<String>) {
    let (mut approvals, mut others) = (vec![], vec![]);
    for n in notices {
        if n.contains("waiting for your approval") {
            approvals.push(n.to_string());
        } else {
            others.push(n.to_string());
        }
    }
    (approvals, others)
}

impl Answerer for KernelAnswerer {
    /// Read at most twice a minute, and never waited for long: a slow daemon must not hold up the turn that asks. What
    /// was read last is used meanwhile.
    fn vocabulary(&self) -> Vec<String> {
        let mut names = self.names.lock().unwrap();
        if let Some((_, list)) = names.as_ref().filter(|(at, _)| at.elapsed() < VOCABULARY_FRESH) {
            return list.clone();
        }
        let get = || -> anyhow::Result<Vec<String>> {
            let mut r = http::unix_request_within(&self.socket, "/v1/documents?limit=500", VOCABULARY_WAIT)?;
            let mut text = String::new();
            r.read_to_string(&mut text)?;
            Ok(serde_json::from_str::<Value>(&text)?["documents"].as_array().into_iter().flatten()
                .filter_map(|d| d["name"].as_str().map(str::to_string)).collect())
        };
        let list = get().unwrap_or_else(|_| names.as_ref().map(|n| n.1.clone()).unwrap_or_default());
        *names = Some((Instant::now(), list.clone()));
        list
    }

    fn context_stamp(&self) -> String {
        let asked_in = match &self.conversation {
            Some(c) => Some(c.clone()),
            None => current_conversation(&self.socket),
        };
        format!("{:?} {:?}", restriction(self.documents.as_deref(), self.scope_file.as_deref()), asked_in)
    }

    fn heard(&self, heard: Option<Value>) {
        *self.heard.lock().unwrap() = heard;
    }

    fn answer(&self, question: &str, cancel: &Cancel, on: &mut dyn FnMut(Progress)) -> anyhow::Result<Outcome> {
        self.last.lock().unwrap().take();
        let request = self.request_id();
        let heard = self.heard.lock().unwrap().take();
        // Drafts are whole sentences that already passed the checks the finished reply must pass; they are spoken as they
        // come, so that speaking does not wait for the whole answer.
        let mut body = json!({"utterance": question, "request_id": request, "stream": true, "drafts": true,
                              "channel": if heard.is_some() { "voice" } else { "typed" }});
        // The same conversation as the desktop: a client naming none continues the session's current one in the daemon's
        // one store. A conversation is named only when the person asked to join a particular one.
        if let Some(c) = &self.conversation {
            body["conversation_id"] = json!(c);
        }
        if let Some(h) = heard {
            body["heard"] = h;
        }
        if let Some(s) = &self.source {
            body["source_id"] = json!(s);
        }
        // The documents this program was started with, and those ticked in the window. The daemon checks every one.
        match restriction(self.documents.as_deref(), self.scope_file.as_deref()) {
            Ok(ids) if ids.is_empty() => {}
            Ok(ids) => body["documents"] = json!(ids),
            // Nothing is sent: asking the whole library instead would answer from documents the person left out.
            Err(why) => {
                let refused = result_of(&json!({"status": "abstained", "answer": why}));
                return Ok(Outcome { meta: json!({"request_id": request, "scope": "refused"}), verified: refused.map(Box::new), ..Default::default() });
            }
        }
        if cancel.is_cancelled() {
            return Ok(Outcome::default());
        }
        let mut result: Option<Value> = None;
        let mut said = String::new();
        let read = (|| -> anyhow::Result<()> {
            let mut r = http::unix_request(&self.socket, "POST", "/v1/kernel/turns", "text/event-stream", body.to_string().as_bytes(), Some(cancel))?;
            if r.status != 200 {
                let mut text = String::new();
                let _ = (&mut r).take(2000).read_to_string(&mut text);
                anyhow::bail!("the kernel refused the request: {} {text}", r.status);
            }
            for ev in sse_events(r) {
                let ev = ev?;
                if cancel.is_cancelled() {
                    break;
                }
                let data: Value = serde_json::from_str(&ev.data).unwrap_or(Value::Null);
                match ev.event.as_str() {
                    "phase" => {
                        if let Some(p) = data["phase"].as_str().and_then(Phase::parse) {
                            on(Progress::Phase(p));
                        }
                    }
                    "draft" => {
                        let draft = data["text"].as_str().unwrap_or("").trim_end();
                        if let Some(more) = unsaid(&said, draft).filter(|m| !m.trim().is_empty()) {
                            on(Progress::Token(more));
                            said = draft.to_string();
                        }
                    }
                    "result" => {
                        result = Some(data);
                        break;
                    }
                    "error" => anyhow::bail!("kernel: {}", data["error"]["message"].as_str().unwrap_or("failed")),
                    _ => {}
                }
            }
            Ok(())
        })();
        // A finished turn is stored whether or not its speech is then cut off.
        if let Some(c) = result.as_ref().and_then(|v| v["conversation_id"].as_str()) {
            *self.last.lock().unwrap() = Some((request.clone(), c.to_string()));
        }
        if cancel.is_cancelled() {
            self.cancel_turn(&request);
            return Ok(Outcome { meta: json!({"request_id": request, "cancelled": true}), verified: None, ..Default::default() });
        }
        read?;
        let v = result.ok_or_else(|| anyhow::anyhow!("the kernel's stream ended without a result"))?;
        let turn = &v["turn"];
        let meta = json!({"request_id": request, "conversation_id": v["conversation_id"], "turn_id": turn["id"], "status": turn["status"],
                          "grounding": turn["grounding"], "model_calls": v["model_calls"], "kernel_ms": v["elapsed_ms"]});
        // A task that finished or needs something is mentioned after the answer, never over speech.
        let (approvals, others) = split_notices(v["notices"].as_array().into_iter().flatten().filter_map(Value::as_str));
        let verified = result_of(turn).map(|mut r| {
            for n in &others {
                r.answer.push(' ');
                r.answer.push_str(n);
            }
            Box::new(r)
        });
        Ok(Outcome { meta, verified, approvals, asks: turn["status"] == "needs_clarification", said })
    }

    /// Best effort: a failure never affects the turn, and the daemon takes it as neither a request nor permission.
    fn spoke(&self, words: &str, completed: bool) {
        let Some((request, conversation)) = self.last.lock().unwrap().take() else { return };
        let body = json!({"conversation_id": conversation, "request_id": request, "spoken": words, "completed": completed}).to_string();
        let _ = http::unix_request(&self.socket, "POST", "/v1/kernel/turns/heard", "application/json", body.as_bytes(), None);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_unreadable_selection_is_refused_and_both_restrictions_narrow() {
        let dir = std::env::temp_dir().join(format!("voice-scope-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("scope");
        assert_eq!(restriction(None, None), Ok(vec![]));
        assert_eq!(restriction(None, Some(&file)), Err(SCOPE_UNREADABLE), "a missing file is not 'everything'");
        for bad in ["", "[", "{}", "[\"a\", 3]", "[\"\"]"] {
            std::fs::write(&file, bad).unwrap();
            assert_eq!(restriction(None, Some(&file)), Err(SCOPE_UNREADABLE), "{bad:?}");
        }
        std::fs::write(&file, "[]").unwrap();
        assert_eq!(restriction(None, Some(&file)), Ok(vec![]));
        let start = document_list("doc_a, doc_b").unwrap();
        assert_eq!(restriction(Some(&start), Some(&file)), Ok(start.clone()));
        std::fs::write(&file, "[\"doc_b\",\"doc_c\"]").unwrap();
        assert_eq!(restriction(Some(&start), Some(&file)), Ok(vec!["doc_b".to_string()]));
        assert_eq!(restriction(None, Some(&file)), Ok(vec!["doc_b".to_string(), "doc_c".to_string()]));
        std::fs::write(&file, "[\"doc_c\"]").unwrap();
        assert_eq!(restriction(Some(&start), Some(&file)), Err(SCOPE_EMPTY));
        for bad in ["", ",", "doc_a,"] {
            assert!(document_list(bad).is_err(), "{bad:?}");
        }
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn another_conversation_selected_in_the_window_changes_the_stamp() {
        use std::io::Write;
        let dir = std::env::temp_dir().join(format!("voice-conversation-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let socket = dir.join("d.sock");
        let _ = std::fs::remove_file(&socket);
        let listener = std::os::unix::net::UnixListener::bind(&socket).unwrap();
        let daemon = std::thread::spawn(move || {
            for current in ["c1", "c2", "c2"] {
                let (mut s, _) = listener.accept().unwrap();
                // The whole request is read before answering: closing on half of it fails the client's write.
                let (mut asked, mut part) = (Vec::new(), [0; 4096]);
                while !asked.windows(4).any(|w| w == b"\r\n\r\n") {
                    let n = s.read(&mut part).unwrap();
                    assert!(n > 0, "the request ended early");
                    asked.extend_from_slice(&part[..n]);
                }
                let body = format!("{{\"current\":\"{current}\"}}");
                write!(s, "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len()).unwrap();
            }
        });
        let voice = KernelAnswerer {
            socket: socket.clone(), source: None, documents: None, scope_file: None, heard: Mutex::new(None),
            next: AtomicU64::new(1), names: Mutex::new(None), conversation: None, last: Mutex::new(None),
        };
        let asked = voice.context_stamp();
        let switched = voice.context_stamp();
        assert_ne!(asked, switched);
        assert_eq!(switched, voice.context_stamp());
        daemon.join().unwrap();
        // A daemon that cannot be asked is not "the same conversation".
        assert_ne!(voice.context_stamp(), switched);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn approval_notices_are_kept_apart_from_the_answer() {
        let (a, o) = split_notices(["Task 3 is waiting for your approval.", "Task 2 has finished."].into_iter());
        assert_eq!((a, o), (vec!["Task 3 is waiting for your approval.".to_string()], vec!["Task 2 has finished.".to_string()]));
    }

    #[test]
    fn a_draft_adds_only_what_has_not_been_said() {
        assert_eq!(unsaid("", "One."), Some("One."));
        assert_eq!(unsaid("One.", "One. Two."), Some(" Two."));
        assert_eq!(unsaid("One.", "One."), Some(""));
        assert_eq!(unsaid("One.", ""), None);
        assert_eq!(unsaid("It is 3.", "It is 3.5 now."), None);
    }

    #[test]
    fn replaced_and_cancelled_turns_say_nothing_and_clarifications_are_spoken() {
        for quiet in ["superseded", "cancelled"] {
            assert!(result_of(&json!({"status": quiet, "answer": "old"})).is_none());
        }
        let part = result_of(&json!({"status": "answered", "outcome": "partial", "answer": "Ten."})).unwrap();
        assert_eq!(part.completeness.unwrap().status, "incomplete");
        let r = result_of(&json!({"status": "needs_clarification", "answer": "Which month?"})).unwrap();
        assert_eq!((r.answer.as_str(), r.abstained), ("Which month?", false));
        assert!(result_of(&json!({"status": "abstained", "answer": "I don't know."})).unwrap().abstained);
    }
}

#[cfg(test)]
mod heard_tests {
    use super::*;
    use std::io::{Read, Write};

    fn request(s: &mut std::os::unix::net::UnixStream) -> String {
        let (mut got, mut part) = (Vec::new(), [0; 4096]);
        loop {
            let n = s.read(&mut part).unwrap();
            got.extend_from_slice(&part[..n]);
            let text = String::from_utf8_lossy(&got).into_owned();
            if let Some((head, body)) = text.split_once("\r\n\r\n") {
                let len: usize = head.lines().find_map(|l| l.strip_prefix("Content-Length: ")).unwrap().parse().unwrap();
                if body.len() >= len || n == 0 {
                    return text;
                }
            }
            assert!(n > 0, "the request ended early");
        }
    }

    #[test]
    fn what_was_heard_is_reported_once_against_the_turn_it_was_said_for() {
        let path = std::env::temp_dir().join(format!("voice-heard-{}.sock", std::process::id()));
        let _ = std::fs::remove_file(&path);
        let server = std::os::unix::net::UnixListener::bind(&path).unwrap();
        let daemon = std::thread::spawn(move || {
            let turn = "event: result\ndata: {\"conversation_id\":\"c7\",\"turn\":{\"status\":\"answered\",\"answer\":\"Ten.\"}}\n\n";
            ["{}", turn, "{}"].iter().map(|body| {
                let (mut s, _) = server.accept().unwrap();
                let asked = request(&mut s);
                write!(s, "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len()).unwrap();
                asked
            }).collect::<Vec<_>>()
        });
        let voice = KernelAnswerer::connect(&path, None, None, None).unwrap();
        // Nothing has been answered, so there is nothing to report.
        voice.spoke("early", true);
        voice.answer("how many", &Cancel::default(), &mut |_| {}).unwrap();
        voice.spoke("Ten.", false);
        voice.spoke("Ten.", false);
        let asked = daemon.join().unwrap();
        assert!(asked[2].starts_with("POST /v1/kernel/turns/heard "), "{}", asked[2]);
        let body: Value = serde_json::from_str(asked[2].split_once("\r\n\r\n").unwrap().1).unwrap();
        let sent: Value = serde_json::from_str(asked[1].split_once("\r\n\r\n").unwrap().1).unwrap();
        assert_eq!(body, json!({"conversation_id": "c7", "request_id": sent["request_id"], "spoken": "Ten.", "completed": false}));
        let _ = std::fs::remove_file(&path);
    }
}

#[cfg(test)]
mod vocabulary_tests {
    use super::*;
    use std::io::{Read, Write};

    #[test]
    fn document_names_are_asked_for_rarely_and_never_waited_on_for_long() {
        let path = std::env::temp_dir().join(format!("voice-names-{}.sock", std::process::id()));
        let _ = std::fs::remove_file(&path);
        let server = std::os::unix::net::UnixListener::bind(&path).unwrap();
        let asked = std::sync::Arc::new(AtomicU64::new(0));
        let count = asked.clone();
        std::thread::spawn(move || {
            let mut held = Vec::new();
            for mut stream in server.incoming().flatten() {
                let mut head = [0u8; 512];
                let n = stream.read(&mut head).unwrap_or(0);
                // The tool list answers; the document list never does.
                if head[..n].starts_with(b"GET /v1/kernel/tools") {
                    let _ = stream.write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}");
                } else {
                    count.fetch_add(1, Ordering::SeqCst);
                    held.push(stream);
                }
            }
        });
        let k = KernelAnswerer::connect(&path, None, None, None).unwrap();
        let from = Instant::now();
        assert!(k.vocabulary().is_empty());
        assert!(k.vocabulary().is_empty());
        assert!(from.elapsed() < VOCABULARY_WAIT * 2, "{:?}", from.elapsed());
        assert_eq!(asked.load(Ordering::SeqCst), 1);
        let _ = std::fs::remove_file(&path);
    }
}
