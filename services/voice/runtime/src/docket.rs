//! Voice as a client of `docketd`: the same `/v1/ask` request typed clients send, so retrieval, scope, validation,
//! citations and abstention are all the engine's. Nothing here reasons about an answer.
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};
use std::io::Read;

use docket_proto::api::{parse_ask_event, AskEvent, AskRequest, AskResult, Scope, SourcesResponse, Turn};
use docket_proto::client::sse_events;
use serde_json::{json, Value};

use crate::engines::{Answerer, Outcome, Progress};
use crate::http;
use crate::session::Cancel;

/// The gateway socket, set once when answering through it: what was actually said is reported there so the stored conversation
/// keeps the spoken wording. Best effort; a failure never affects the turn.
static RECORD: std::sync::OnceLock<PathBuf> = std::sync::OnceLock::new();

pub fn set_record_socket(p: &Path) {
    let _ = RECORD.set(p.to_path_buf());
}

pub fn record_spoken(said: &[String], interrupted: bool) {
    let Some(sock) = RECORD.get() else { return };
    if said.is_empty() {
        return;
    }
    let body = json!({"spoken": said, "interrupted": interrupted}).to_string();
    let _ = http::unix_request(sock, "POST", "/v1/kivon/spoken", "application/json", body.as_bytes(), None);
}

/// The daemon accepts at most 12 turns of 20000 characters; send fewer.
const HISTORY_TURNS: usize = 6;
const HISTORY_CHARS: usize = 20000;
/// After a cancel the daemon is briefly busy stopping the old worker.
const RETRY_FOR: Duration = Duration::from_secs(30);

pub struct DocketAnswerer {
    socket: PathBuf,
    /// Chosen explicitly at start-up. Never derived from anything that was said.
    scope: Option<Scope>,
}

/// The one place a request is built, so typed and spoken questions cannot differ.
pub fn build_request(question: &str, scope: &Option<Scope>, history: &[(String, String)]) -> AskRequest {
    let clip = |s: &str| s.chars().take(HISTORY_CHARS).collect::<String>();
    let history = history[history.len().saturating_sub(HISTORY_TURNS)..]
        .iter()
        .map(|(q, a)| Turn { question: clip(q), answer: clip(a) })
        .collect();
    AskRequest { question: question.to_string(), scope: scope.clone(), stream: true, history }
}

pub struct ScopeChoice<'a> {
    pub source: Option<&'a str>,
    pub folder: Option<&'a str>,
    pub documents: Option<&'a str>,
}

impl DocketAnswerer {
    /// Connects and resolves the chosen scope against what the daemon actually has; an unknown source is an error.
    pub fn connect(socket: &Path, choice: ScopeChoice) -> anyhow::Result<Self> {
        let mut r = http::unix_request(socket, "GET", "/v1/sources", "application/json", b"", None)?;
        let mut text = String::new();
        r.read_to_string(&mut text)?;
        anyhow::ensure!(r.status == 200, "daemon refused /v1/sources: {} {text}", r.status);
        let sources: SourcesResponse = serde_json::from_str(&text)?;
        let source_id = match choice.source {
            None => None,
            Some(want) => Some(
                sources.sources.iter().find(|s| s.id == want || s.display_name == want).map(|s| s.id.clone()).ok_or_else(|| {
                    anyhow::anyhow!("no source called {want}; available: {}",
                                    sources.sources.iter().map(|s| s.display_name.as_str()).collect::<Vec<_>>().join(", "))
                })?,
            ),
        };
        let documents = choice.documents.map(|d| d.split(',').map(str::to_string).collect::<Vec<_>>());
        let folder = choice.folder.map(str::to_string);
        let scope = (source_id.is_some() || folder.is_some() || documents.is_some()).then_some(Scope { source_id, folder, documents });
        Ok(DocketAnswerer { socket: socket.to_path_buf(), scope })
    }

    /// Names of the documents inside the chosen scope. Used only to check what was heard.
    fn document_names(&self) -> anyhow::Result<Vec<String>> {
        let mut r = http::unix_request(&self.socket, "GET", "/v1/documents", "application/json", b"", None)?;
        let mut text = String::new();
        r.read_to_string(&mut text)?;
        anyhow::ensure!(r.status == 200, "daemon refused /v1/documents");
        let source = self.scope.as_ref().and_then(|s| s.source_id.clone());
        Ok(serde_json::from_str::<Value>(&text)?["documents"].as_array().into_iter().flatten()
            .filter(|d| source.as_deref().is_none_or(|s| d["source_id"].as_str() == Some(s)))
            .filter_map(|d| d["name"].as_str().map(str::to_string)).collect())
    }

    fn documents(&self) -> anyhow::Result<Vec<Value>> {
        let mut r = http::unix_request(&self.socket, "GET", "/v1/documents?limit=500", "application/json", b"", None)?;
        let mut text = String::new();
        r.read_to_string(&mut text)?;
        anyhow::ensure!(r.status == 200, "daemon refused /v1/documents");
        Ok(serde_json::from_str::<Value>(&text)?["documents"].as_array().cloned().unwrap_or_default())
    }

    pub fn describe_scope(&self) -> String {
        match &self.scope {
            None => "whole library".into(),
            Some(s) => serde_json::to_string(s).unwrap_or_default(),
        }
    }

    fn open(&self, body: &[u8], cancel: &Cancel) -> anyhow::Result<(http::Body, u32)> {
        let start = Instant::now();
        let mut retries = 0;
        loop {
            let mut r = http::unix_request(&self.socket, "POST", "/v1/ask", "text/event-stream", body, Some(cancel))?;
            if r.status == 200 {
                return Ok((r, retries));
            }
            let mut text = String::new();
            let _ = (&mut r).take(2000).read_to_string(&mut text);
            let code = serde_json::from_str::<Value>(&text).ok().and_then(|v| v["error"]["code"].as_str().map(str::to_string)).unwrap_or_default();
            let transient = code == "busy" || code == "worker_unavailable";
            anyhow::ensure!(transient && start.elapsed() < RETRY_FOR && !cancel.is_cancelled(), "daemon refused the question: {} {text}", r.status);
            retries += 1;
            std::thread::sleep(Duration::from_millis(100));
        }
    }
}

impl Answerer for DocketAnswerer {
    fn vocabulary(&self) -> Vec<String> {
        self.document_names().unwrap_or_default()
    }

    fn evidence_stamp(&self, names: &[String]) -> Option<String> {
        if names.is_empty() {
            return Some(String::new());
        }
        stamp(&self.documents().ok()?, names)
    }

    fn answer(&self, history: &[(String, String)], question: &str, cancel: &Cancel, on: &mut dyn FnMut(Progress)) -> anyhow::Result<Outcome> {
        let request = build_request(question, &self.scope, history);
        let (body, retries) = self.open(&serde_json::to_vec(&request)?, cancel)?;
        let request_id = body.headers.iter().find(|(k, _)| k == "x-request-id").map(|(_, v)| v.clone());
        let mut unvalidated = 0u32;
        let mut result: Option<Box<AskResult>> = None;
        for ev in sse_events(body) {
            let ev = ev?;
            if cancel.is_cancelled() {
                break;
            }
            match parse_ask_event(&ev.event, &ev.data) {
                Some(AskEvent::Phase(p)) => on(Progress::Phase(p)),
                // Unvalidated text is counted and dropped: it is never shown or spoken as an answer.
                Some(AskEvent::Delta(_)) => unvalidated += 1,
                Some(AskEvent::Result(r)) => result = Some(r),
                Some(AskEvent::Error(m)) => anyhow::bail!("daemon: {m}"),
                None => {}
            }
        }
        anyhow::ensure!(result.is_some() || cancel.is_cancelled(), "the daemon's stream ended without a result");
        let meta = json!({"request_id": request_id, "retries_while_busy": retries, "deltas_ignored": unvalidated,
                          "request": request, "result": result});
        Ok(Outcome { meta, verified: result, ..Default::default() })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use std::os::unix::net::UnixListener;

    /// A fake daemon that records request bodies and replays a scripted stream.
    fn fake(replies: Vec<String>) -> (PathBuf, std::thread::JoinHandle<Vec<String>>) {
        let path = std::env::temp_dir().join(format!("dv-test-{}-{:?}.sock", std::process::id(), std::thread::current().id()));
        let _ = std::fs::remove_file(&path);
        let l = UnixListener::bind(&path).unwrap();
        let h = std::thread::spawn(move || {
            let mut bodies = vec![];
            for reply in replies {
                let (mut s, _) = l.accept().unwrap();
                let mut got = Vec::new();
                let mut buf = [0u8; 4096];
                loop {
                    let n = s.read(&mut buf).unwrap();
                    got.extend_from_slice(&buf[..n]);
                    let text = String::from_utf8_lossy(&got).into_owned();
                    if let Some((head, body)) = text.split_once("\r\n\r\n") {
                        let len: usize = head.lines().find_map(|l| l.strip_prefix("Content-Length: ")).unwrap().parse().unwrap();
                        if body.len() >= len {
                            bodies.push(body.to_string());
                            break;
                        }
                    }
                }
                s.write_all(reply.as_bytes()).unwrap();
            }
            bodies
        });
        (path, h)
    }

    const OK: &str = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\nevent: phase\ndata: {\"phase\":\"retrieving\"}\n\n\
event: delta\ndata: {\"text\":\"WRONG 999\"}\n\nevent: result\ndata: {\"answer\":\"4725\",\"abstained\":false}\n\n";
    const BUSY: &str = "HTTP/1.1 429 Too Many Requests\r\nContent-Length: 62\r\n\r\n{\"error\":{\"code\":\"busy\",\"message\":\"busy\",\"request_id\":\"r1\"}}";

    #[test]
    fn typed_and_spoken_requests_are_identical_and_deltas_are_never_passed_on() {
        let (path, h) = fake(vec![OK.into(), OK.into()]);
        let a = DocketAnswerer { socket: path, scope: Some(Scope { source_id: Some("src_1".into()), ..Default::default() }) };
        let history = vec![("earlier?".to_string(), "yes".to_string())];
        for _ in 0..2 {
            let (mut tokens, mut phases) = (0, 0);
            let out = a.answer(&history, "What was July revenue?", &Cancel::default(), &mut |p| match p {
                Progress::Token(_) => tokens += 1,
                Progress::Phase(_) => phases += 1,
            }).unwrap();
            assert_eq!((tokens, phases), (0, 1));
            assert_eq!(out.verified.unwrap().answer, "4725");
        }
        let bodies = h.join().unwrap();
        assert_eq!(bodies[0], bodies[1]);
        let v: Value = serde_json::from_str(&bodies[0]).unwrap();
        assert_eq!(v["stream"], true);
        assert_eq!(v["scope"]["source_id"], "src_1");
        assert_eq!(v["history"][0]["answer"], "yes");
    }

    #[test]
    fn busy_is_retried_and_a_truncated_stream_is_an_error() {
        let cut = "HTTP/1.1 200 OK\r\n\r\nevent: delta\ndata: {\"text\":\"4\"}\n\n";
        let (path, h) = fake(vec![BUSY.into(), cut.into()]);
        let a = DocketAnswerer { socket: path, scope: None };
        let err = a.answer(&[], "q", &Cancel::default(), &mut |_| {}).err().unwrap();
        assert!(err.to_string().contains("without a result"), "{err}");
        assert_eq!(h.join().unwrap().len(), 2);
    }

    #[test]
    fn history_is_bounded() {
        let many: Vec<_> = (0..20).map(|i| (format!("q{i}"), "a".repeat(30000))).collect();
        let r = build_request("x", &None, &many);
        assert_eq!(r.history.len(), 6);
        assert_eq!(r.history[0].question, "q14");
        assert_eq!(r.history[0].answer.len(), 20000);
    }
}

/// Name and indexing time of every named document, only if all of them are searchable now.
fn stamp(documents: &[Value], names: &[String]) -> Option<String> {
    // Every document of that name counts, so removing one of two same-named files also changes the stamp.
    names.iter().map(|n| {
        let mut seen: Vec<&str> = documents.iter()
            .filter(|d| d["name"].as_str() == Some(n) && d["status"].as_str().unwrap_or("ready") == "ready")
            .map(|d| d["indexed_at"].as_str().unwrap_or(""))
            .collect();
        seen.sort_unstable();
        (!seen.is_empty()).then(|| format!("{n}@{};", seen.join(",")))
    }).collect()
}

#[cfg(test)]
mod stamp_tests {
    use super::*;

    #[test]
    fn a_revoked_missing_or_reindexed_source_changes_or_removes_the_stamp() {
        let docs = |status: &str, at: &str| vec![json!({"name": "a.pdf", "status": status, "indexed_at": at})];
        let names = vec!["a.pdf".to_string()];
        let first = stamp(&docs("ready", "t1"), &names);
        assert!(first.is_some());
        assert_eq!(stamp(&docs("unavailable", "t1"), &names), None);
        assert_eq!(stamp(&[], &names), None);
        assert_ne!(stamp(&docs("ready", "t2"), &names), first);
    }
}
