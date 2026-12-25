//! The only way the kernel reaches a model: a chat call, counted before it is sent, to a server on this machine unless
//! the person opted the planner into a remote one. It returns text. It cannot dispatch a tool or touch kernel state.

use crate::inference::backend::{backend, ChatRequest};
use crate::inference::models::{self, Setting, Thinking};
use crate::inference::Endpoint;
use crate::worker::CancelToken;
use serde_json::{json, Value};
use std::io::{Read, Seek, Write};
use std::net::SocketAddr;
use std::os::fd::AsRawFd;
use std::path::PathBuf;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tokio::io::{AsyncReadExt, AsyncWriteExt};

#[derive(Debug, PartialEq, Eq)]
pub enum ModelError {
    Budget,
    Cancelled,
    Timeout,
    Failed,
    /// The request would not fit the context window, so the model would silently lose part of it. Not sent.
    TooLong,
    /// Too many requests were ahead of this one, or it waited its full time. Not sent.
    Busy,
}

/// One finished call: the text, why it ended and what the service counted.
#[derive(Debug, Default, Clone, PartialEq, Eq)]
pub struct Reply {
    pub text: String,
    /// The service stopped at the output limit, so the text is not the whole answer.
    pub truncated: bool,
    pub prompt_tokens: Option<u64>,
    pub output_tokens: Option<u64>,
}

/// A cautious guess at the tokens in some text. Latin text runs about four characters a token; other scripts and long
/// runs of figures are far denser, so each such character counts as one.
pub fn estimate_tokens(text: &str) -> usize {
    let (mut letters, mut dense) = (0usize, 0usize);
    for c in text.chars() {
        if c.is_ascii() && !c.is_ascii_digit() {
            letters += 1;
        } else {
            dense += 1;
        }
    }
    letters / 4 + dense
}

/// How a call that never produced a reply is repeated: bounded, with a growing pause, and only for failures of the
/// connection or the service (nothing was said that could be wrong). Each repeat is a new request and is counted
/// like the first, so the generation cap covers every attempt.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Retry {
    /// Repeats after the first attempt.
    pub repeats: u32,
    pub first_pause: Duration,
}

impl Default for Retry {
    fn default() -> Self {
        Self {
            repeats: 2,
            first_pause: Duration::from_millis(250),
        }
    }
}

impl Retry {
    pub const NONE: Retry = Retry {
        repeats: 0,
        first_pause: Duration::ZERO,
    };
}

#[derive(Debug, Clone)]
pub struct Model {
    pub addr: SocketAddr,
    /// A server that needs more than a plain connection to `addr` (TLS, a token, a path, another machine). Accepted
    /// by the endpoint policy; `addr` is then unused.
    pub via: Option<Endpoint>,
    pub name: String,
    /// The generation counter shared with the document worker (one JSON line per dispatch).
    pub gen_log: Option<PathBuf>,
    pub gen_cap: Option<usize>,
    pub timeout: Duration,
    pub retry: Retry,
    /// 0 with a fixed seed reads the same request the same way every time.
    pub temperature: f64,
    pub seed: u64,
}

/// How long the service is asked to keep the model loaded after a call: `DOCKET_MODEL_KEEP_ALIVE`, else 30 minutes.
fn keep_alive() -> String {
    std::env::var("DOCKET_MODEL_KEEP_ALIVE")
        .ok()
        .filter(|v| !v.trim().is_empty())
        .unwrap_or_else(|| "30m".into())
}

/// What one attempt came to. Only `Transient` is ever repeated.
enum Attempt {
    Text(Reply),
    /// The connection failed or dropped before any reply, or the service answered 5xx/408/429.
    Transient(ModelError),
    /// Anything the service answered that repeating cannot change: a 4xx, a reply that is not a chat reply.
    Terminal,
}

impl Model {
    /// Record the call before it is made; refuse it when the cap is used up. Fails closed if the counter cannot be
    /// written. Same file, lock and line shape as the worker's counter, so one cap covers both.
    fn reserve(&self) -> Result<(), ModelError> {
        let Some(path) = &self.gen_log else {
            return if self.gen_cap.is_some() {
                Err(ModelError::Failed)
            } else {
                Ok(())
            };
        };
        let mut f = std::fs::OpenOptions::new()
            .create(true)
            .read(true)
            .append(true)
            .open(path)
            .map_err(|_| ModelError::Failed)?;
        // SAFETY: flock on a descriptor that stays open until `f` is dropped, which also releases the lock.
        if unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_EX) } != 0 {
            return Err(ModelError::Failed);
        }
        let used = counted(path, &mut f).map_err(|_| ModelError::Failed)?;
        if self.gen_cap.is_some_and(|cap| used >= cap) {
            return Err(ModelError::Budget);
        }
        let t = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs_f64())
            .unwrap_or(0.0);
        writeln!(
            f,
            "{}",
            json!({"n": used + 1, "t": t, "model": self.name, "by": "kernel"})
        )
        .map_err(|_| ModelError::Failed)
    }

    /// How many generations the shared counter holds: the kernel's own and the worker's, one line each.
    pub fn used(&self) -> usize {
        self.gen_log
            .as_ref()
            .and_then(|p| counted(p, &mut std::fs::File::open(p).ok()?).ok())
            .unwrap_or(0)
    }

    /// One non-streaming chat call, for callers that need only the text. Cancelling drops the connection, which stops the generation. A connection that fails or is
    /// reset before any reply, or a 5xx/408/429, is repeated up to `retry.repeats` times with a doubling
    /// pause; the cap is checked and the call recorded before every attempt, and cancelling ends the pause. A refusal of the
    /// request (4xx), a reply that cannot be read, a spent budget and a cancellation are final.
    pub async fn chat(
        &self,
        messages: Value,
        schema: Option<Value>,
        max_tokens: u32,
        cancel: &CancelToken,
    ) -> Result<String, ModelError> {
        self.chat_full(messages, schema, max_tokens, cancel)
            .await
            .map(|r| r.text)
    }

    /// `chat`, keeping why the reply ended and what was counted.
    pub async fn chat_full(
        &self,
        messages: Value,
        schema: Option<Value>,
        max_tokens: u32,
        cancel: &CancelToken,
    ) -> Result<Reply, ModelError> {
        self.chat_over_full(messages, schema, max_tokens, cancel, |body| self.send(body))
            .await
    }

    /// `chat`, reading the reply as it is written: `seen` is given everything written so far, each time there is more.
    /// The same request, counter, cap, timeout, repeats and cancellation. A repeat starts again from nothing.
    pub async fn chat_live(
        &self,
        messages: Value,
        schema: Option<Value>,
        max_tokens: u32,
        cancel: &CancelToken,
        seen: &(dyn Fn(&str) + Send + Sync),
    ) -> Result<Reply, ModelError> {
        self.chat_over_full(messages, schema, max_tokens, cancel, |body| {
            self.send_live(body, seen)
        })
        .await
    }

    async fn send_live(
        &self,
        body: String,
        seen: &(dyn Fn(&str) + Send + Sync),
    ) -> Result<Vec<u8>, bool> {
        if self.via.is_some() {
            // The whole reply at once: the words are offered when it has come.
            let raw = self.send(body).await?;
            if let Attempt::Text(reply) = classify(&raw) {
                seen(&reply.text);
            }
            return Ok(raw);
        }
        let body = match serde_json::from_str::<Value>(&body) {
            Ok(mut v) => {
                backend().stream(&mut v);
                v.to_string()
            }
            Err(_) => return Err(false),
        };
        let mut s = self.post(&body).await?;
        let mut reply = Live::default();
        let mut buf = [0u8; 8192];
        loop {
            let n = s.read(&mut buf).await.map_err(|_| true)?;
            if n == 0 {
                break;
            }
            if reply.push(&buf[..n]) {
                seen(&reply.content);
            }
            if reply.done || reply.raw.len() > 4 << 20 {
                break;
            }
        }
        reply.finish()
    }

    /// `chat` over the caller's transport: the same request, counter, cap, timeout, repeats and cancellation. `send`
    /// posts the body and returns the raw HTTP reply, or `Err` with whether asking again could help.
    pub(crate) async fn chat_over_full<F, Fut>(
        &self,
        messages: Value,
        schema: Option<Value>,
        max_tokens: u32,
        cancel: &CancelToken,
        send: F,
    ) -> Result<Reply, ModelError>
    where
        F: Fn(String) -> Fut,
        Fut: std::future::Future<Output = Result<Vec<u8>, bool>>,
    {
        let prompt: usize = messages.as_array().map_or(0, |all| {
            all.iter()
                .map(|m| estimate_tokens(m["content"].as_str().unwrap_or("")) + 4)
                .sum()
        });
        let num_ctx = crate::inference::limits().0;
        if prompt + 256 > num_ctx as usize {
            return Err(ModelError::TooLong);
        }
        let (think, reasoning) = tokio::select! {
            _ = cancel.cancelled() => return Err(ModelError::Cancelled),
            thinking = self.thinking() => thinking.request(Setting::from_env()),
        };
        // Prompts are packed to the window less the answer, so what the reasoning takes is added to the window.
        let num_ctx = num_ctx + reasoning;
        let body = backend()
            .chat_body(ChatRequest {
                model: &self.name,
                messages,
                schema,
                think,
                keep_alive: keep_alive(),
                temperature: self.temperature,
                seed: self.seed,
                num_ctx,
                num_predict: max_tokens + reasoning,
            })
            .to_string();
        let mut pause = self.retry.first_pause;
        for attempt in 0..=self.retry.repeats {
            if cancel.is_cancelled() {
                return Err(ModelError::Cancelled);
            }
            self.reserve()?;
            let sent = tokio::select! {
                _ = cancel.cancelled() => return Err(ModelError::Cancelled),
                r = tokio::time::timeout(self.timeout, send(body.clone())) => match r {
                    Ok(Ok(raw)) => classify(&raw),
                    Ok(Err(true)) => Attempt::Transient(ModelError::Failed),
                    Ok(Err(false)) => Attempt::Terminal,
                    // A model that took the whole allowance once would most likely take it again, holding the only slot.
                    Err(_) => return Err(ModelError::Timeout),
                },
            };
            match sent {
                // A prompt that filled the window was cut by the service, instructions first.
                Attempt::Text(r) if r.prompt_tokens.is_some_and(|n| n + 8 >= num_ctx.into()) => {
                    return Err(ModelError::TooLong)
                }
                Attempt::Text(r) => return Ok(r),
                Attempt::Terminal => return Err(ModelError::Failed),
                Attempt::Transient(e) if attempt == self.retry.repeats => return Err(e),
                Attempt::Transient(_) => {
                    tokio::select! {
                        _ = cancel.cancelled() => return Err(ModelError::Cancelled),
                        _ = tokio::time::sleep(pause) => {}
                    }
                    pause = pause.saturating_mul(2);
                }
            }
        }
        Err(ModelError::Failed)
    }

    /// How this model's reasoning is set, from the server that serves it.
    async fn thinking(&self) -> Thinking {
        let server = self
            .via
            .clone()
            .unwrap_or_else(|| Endpoint::local(self.addr));
        let described = models::describe(&server, &self.name).await;
        Thinking::of(&self.name, described.as_ref())
    }

    async fn post(&self, body: &str) -> Result<tokio::net::TcpStream, bool> {
        // A server that just refused several connections is not tried again for a few seconds.
        let server = (self.addr.ip().to_string(), self.addr.port());
        if crate::inference::refused_lately(&server) {
            return Err(true);
        }
        let taken = tokio::net::TcpStream::connect(self.addr).await;
        crate::inference::connected(server, taken.is_ok());
        let Ok(mut s) = taken else {
            return Err(true);
        };
        let head = format!("POST {} HTTP/1.1\r\nHost: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", backend().chat_path(), self.addr, body.len());
        if s.write_all(head.as_bytes()).await.is_err()
            || s.write_all(body.as_bytes()).await.is_err()
        {
            return Err(true);
        }
        Ok(s)
    }

    async fn send(&self, body: String) -> Result<Vec<u8>, bool> {
        if let Some(server) = &self.via {
            return server
                .post(backend().chat_path(), &body, 4 << 20)
                .await
                .map_err(|fault| fault.transient());
        }
        let s = self.post(&body).await?;
        let mut raw = Vec::new();
        if s.take(4 << 20).read_to_end(&mut raw).await.is_err() {
            return Err(true);
        }
        Ok(raw)
    }
}

/// A streamed reply as it arrives: the raw bytes, how far they have been decoded, and what the model has written.
#[derive(Default)]
struct Live {
    raw: Vec<u8>,
    /// Bytes of `raw` already taken into `line`.
    at: usize,
    chunked: Option<bool>,
    line: Vec<u8>,
    content: String,
    done: bool,
    /// The closing line of the stream: why it ended and what was counted.
    last: Value,
}

impl Live {
    /// Take what arrived. True when the model's text grew.
    fn push(&mut self, bytes: &[u8]) -> bool {
        self.raw.extend_from_slice(bytes);
        if self.chunked.is_none() {
            let Some(split) = self.raw.windows(4).position(|w| w == b"\r\n\r\n") else {
                return false;
            };
            let head = String::from_utf8_lossy(&self.raw[..split]).to_lowercase();
            if head.split_whitespace().nth(1) != Some("200") {
                return false;
            }
            self.chunked = Some(head.contains("transfer-encoding: chunked"));
            self.at = split + 4;
        }
        if self.chunked == Some(true) {
            // Only whole chunks are taken; the rest waits for more bytes.
            while let Some((from, size)) = chunk_at(&self.raw[self.at..]) {
                let start = self.at + from;
                if size == 0 || self.raw.len() < start + size + 2 {
                    break;
                }
                self.line.extend_from_slice(&self.raw[start..start + size]);
                self.at = start + size + 2;
            }
        } else {
            self.line.extend_from_slice(&self.raw[self.at..]);
            self.at = self.raw.len();
        }
        let before = self.content.len();
        while let Some(end) = self.line.iter().position(|b| *b == b'\n') {
            let line: Vec<u8> = self.line.drain(..=end).collect();
            self.take(&line);
        }
        self.content.len() > before
    }

    fn take(&mut self, line: &[u8]) {
        let Ok(v) = serde_json::from_slice::<Value>(line) else {
            return;
        };
        let (piece, done) = backend().parse_piece(&v);
        if let Some(piece) = piece {
            self.content.push_str(piece);
        }
        if done {
            self.done = true;
            self.last = v;
        }
    }

    /// The reply in the shape `classify` reads. A stream that ended before the model said it was done was dropped.
    fn finish(mut self) -> Result<Vec<u8>, bool> {
        if self.chunked.is_none() {
            // Not a 200, or no head at all: `classify` decides from what came.
            return Ok(self.raw);
        }
        // A service that ignored the request to stream sends one object with no newline.
        let rest = std::mem::take(&mut self.line);
        if !rest.is_empty() {
            let whole = self.content.is_empty()
                && serde_json::from_slice::<Value>(&rest)
                    .is_ok_and(|v| backend().parse_piece(&v).0.is_some());
            self.take(&rest);
            self.done |= whole;
        }
        if !self.done {
            return Err(true);
        }
        let body = backend().joined(self.content, &self.last);
        Ok(format!("HTTP/1.1 200 OK\r\n\r\n{body}").into_bytes())
    }
}

/// Where the next chunk's data starts and how long it is, once its size line is whole.
fn chunk_at(rest: &[u8]) -> Option<(usize, usize)> {
    let line = rest.windows(2).position(|w| w == b"\r\n")?;
    let size = std::str::from_utf8(&rest[..line]).ok()?.split(';').next()?;
    let size = usize::from_str_radix(size.trim(), 16).ok()?;
    (size <= 4 << 20).then_some((line + 2, size))
}

/// What a raw HTTP reply to a chat call came to.
fn classify(raw: &[u8]) -> Attempt {
    // Nothing came back at all, or the reply was cut off inside its head: the connection was dropped.
    let Some(split) = raw.windows(4).position(|w| w == b"\r\n\r\n") else {
        return Attempt::Transient(ModelError::Failed);
    };
    let status: u16 = String::from_utf8_lossy(&raw[..split])
        .split_whitespace()
        .nth(1)
        .and_then(|c| c.parse().ok())
        .unwrap_or(0);
    if (500..600).contains(&status) || matches!(status, 408 | 429) {
        return Attempt::Transient(ModelError::Failed);
    }
    let Some(text) = body_of(raw) else {
        return Attempt::Terminal;
    };
    let v = serde_json::from_slice::<Value>(&text).unwrap_or_default();
    backend()
        .parse_reply(&v)
        .map_or(Attempt::Terminal, Attempt::Text)
}

/// How far a counter file has been read: its identity, the bytes up to the last whole line, and the lines in them.
type Seen = (u64, u64, u64, usize);

/// The non-empty lines in the counter, reading only what was appended since the last look. A file that was replaced or
/// got shorter is read again from the start.
fn counted(path: &std::path::Path, f: &mut std::fs::File) -> std::io::Result<usize> {
    use std::os::unix::fs::MetadataExt;
    static SEEN: std::sync::Mutex<std::collections::BTreeMap<PathBuf, Seen>> =
        std::sync::Mutex::new(std::collections::BTreeMap::new());
    let meta = f.metadata()?;
    let mut seen = SEEN
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    let (dev, ino, mut from, mut lines) = seen
        .get(path)
        .copied()
        .filter(|s| (s.0, s.1) == (meta.dev(), meta.ino()) && s.2 <= meta.len())
        .unwrap_or((meta.dev(), meta.ino(), 0, 0));
    let mut tail = Vec::new();
    f.seek(std::io::SeekFrom::Start(from))?;
    f.read_to_end(&mut tail)?;
    let whole = tail.iter().rposition(|b| *b == b'\n').map_or(0, |i| i + 1);
    let count = |b: &[u8]| {
        b.split(|c| *c == b'\n')
            .filter(|l| !l.iter().all(u8::is_ascii_whitespace))
            .count()
    };
    lines += count(&tail[..whole]);
    from += whole as u64;
    seen.insert(path.to_path_buf(), (dev, ino, from, lines));
    Ok(lines + count(&tail[whole..]))
}

/// The body of a `200` response, undoing chunked encoding.
pub(crate) fn body_of(raw: &[u8]) -> Option<Vec<u8>> {
    let split = raw.windows(4).position(|w| w == b"\r\n\r\n")?;
    let head = String::from_utf8_lossy(&raw[..split]).to_lowercase();
    if head.split_whitespace().nth(1) != Some("200") {
        return None;
    }
    let mut rest = &raw[split + 4..];
    if !head.contains("transfer-encoding: chunked") {
        return Some(rest.to_vec());
    }
    let mut out = vec![];
    loop {
        let line = rest.windows(2).position(|w| w == b"\r\n")?;
        let size = usize::from_str_radix(
            std::str::from_utf8(&rest[..line])
                .ok()?
                .split(';')
                .next()?
                .trim(),
            16,
        )
        .ok()?;
        if size == 0 {
            return Some(out);
        }
        out.extend_from_slice(rest.get(line + 2..line + 2 + size)?);
        rest = rest.get(line + 4 + size..)?;
    }
}

#[cfg(test)]
mod tests {
    #[tokio::test]
    async fn a_server_that_keeps_refusing_is_left_alone_for_a_moment() {
        let free = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = free.local_addr().unwrap();
        drop(free);
        let model = Model {
            addr,
            via: None,
            name: "none".into(),
            gen_log: None,
            gen_cap: None,
            timeout: Duration::from_secs(5),
            retry: Retry::NONE,
            temperature: 0.0,
            seed: 7,
        };
        for _ in 0..3 {
            assert!(model.post("{}").await.is_err());
        }
        // Listening again, and still not tried until the pause is over.
        let _listening = std::net::TcpListener::bind(addr).unwrap();
        assert!(model.post("{}").await.is_err());
    }

    use super::*;

    #[tokio::test]
    async fn a_reasoning_model_gets_a_wider_window_as_well_as_a_longer_reply() {
        let asked = async |name: &str| {
            let model = Model {
                via: None,
                addr: "127.0.0.1:1".parse().unwrap(),
                name: name.into(),
                gen_log: None,
                gen_cap: None,
                timeout: Duration::from_secs(5),
                retry: Retry::NONE,
                temperature: 0.0,
                seed: 7,
            };
            let seen = std::sync::Mutex::new(String::new());
            let _ = model
                .chat_over_full(json!([]), None, 1000, &CancelToken::default(), |body| {
                    *seen.lock().unwrap() = body;
                    async { Err(false) }
                })
                .await;
            let sent: serde_json::Value =
                serde_json::from_str(&seen.into_inner().unwrap()).unwrap();
            let option = |k: &str| sent["options"][k].as_u64().unwrap();
            (option("num_ctx"), option("num_predict"))
        };
        let (window, reply) = asked("qwen3:14b").await;
        assert_eq!(asked("gpt-oss:20b").await, (window + 1200, reply + 1200));
    }

    #[tokio::test]
    async fn the_server_is_asked_once_how_a_model_reasons_and_the_question_is_not_counted() {
        const SHOWN: &str =
            r#"{"capabilities":["completion","thinking"],"details":{"family":"gptoss"}}"#;
        let dir = tempfile::tempdir().unwrap();
        let log = dir.path().join("g.jsonl");
        // Described once, then two chat calls.
        let (addr, hits, shows) =
            stub_described(vec![Reply_::Json(OK), Reply_::Json(OK)], Some(SHOWN)).await;
        let m = with(addr, &log, Some(2), Retry::NONE, Duration::from_secs(2));
        for _ in 0..2 {
            let said = m.chat(json!([]), None, 16, &CancelToken::default()).await;
            assert_eq!(said.as_deref(), Ok("hello"));
        }
        assert_eq!(hits.load(std::sync::atomic::Ordering::SeqCst), 2);
        assert_eq!(shows.load(std::sync::atomic::Ordering::SeqCst), 1);
        assert_eq!(lines(&log), 2);
    }

    #[test]
    fn reads_plain_and_chunked_bodies_and_refuses_errors() {
        assert_eq!(
            body_of(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nhi").unwrap(),
            b"hi"
        );
        assert_eq!(body_of(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nhi\r\n1\r\n!\r\n0\r\n\r\n").unwrap(), b"hi!");
        assert!(body_of(b"HTTP/1.1 500 X\r\n\r\nno").is_none());
    }

    #[test]
    fn a_streamed_reply_is_read_piece_by_piece_however_the_bytes_arrive() {
        let pieces = [
            "{\"message\":{\"content\":\"Hel\"},\"done\":false}\n",
            "{\"message\":{\"content\":\"lo\"},\"done\":false}\n",
            "{\"message\":{\"content\":\"\"},\"done\":true}\n",
        ];
        let mut wire = "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n".to_string();
        for p in pieces {
            wire.push_str(&format!("{:x}\r\n{p}\r\n", p.len()));
        }
        wire.push_str("0\r\n\r\n");
        for step in [1, 7, wire.len()] {
            let mut live = Live::default();
            let mut grew = vec![];
            for part in wire.as_bytes().chunks(step) {
                if live.push(part) {
                    grew.push(live.content.clone());
                }
            }
            assert_eq!(grew.last().map(String::as_str), Some("Hello"), "{step}");
            assert!(
                matches!(classify(&live.finish().unwrap()), Attempt::Text(t) if t.text == "Hello")
            );
        }
        // Cut off before the model said it was done: a dropped connection, which may be asked again.
        let mut live = Live::default();
        live.push(&wire.as_bytes()[..wire.find("lo").unwrap()]);
        assert_eq!(live.finish(), Err(true));
    }

    #[tokio::test]
    async fn a_service_that_does_not_stream_is_still_read() {
        let dir = tempfile::tempdir().unwrap();
        let (addr, _) = stub(vec![Reply_::Json(OK)]).await;
        let m = with(
            addr,
            &dir.path().join("g"),
            None,
            Retry::NONE,
            Duration::from_secs(2),
        );
        assert_eq!(
            m.chat_live(json!([]), None, 8, &CancelToken::new(), &|_| {})
                .await
                .map(|r| r.text),
            Ok("hello".to_string())
        );
    }

    #[test]
    fn a_cut_off_reply_says_so_and_an_over_long_prompt_is_not_sent() {
        let raw = b"HTTP/1.1 200 OK\r\n\r\n{\"message\":{\"content\":\"one, two\"},\"done_reason\":\"length\",\"eval_count\":5}";
        assert!(
            matches!(classify(raw), Attempt::Text(r) if r.truncated && r.output_tokens == Some(5))
        );
        // Non-Latin text is counted per character, not per four.
        assert!(estimate_tokens(&"\u{4e00}".repeat(9000)) >= 9000);
        assert!(estimate_tokens(&"word ".repeat(2000)) < 3000);
    }

    #[tokio::test]
    async fn a_prompt_that_would_be_cut_is_refused_before_it_is_counted() {
        let dir = tempfile::tempdir().unwrap();
        let log = dir.path().join("g.jsonl");
        let (addr, hits) = stub(vec![Reply_::Json(OK)]).await;
        let m = with(addr, &log, None, Retry::NONE, Duration::from_secs(2));
        let long = json!([{"role": "user", "content": "\u{4e00}".repeat(9000)}]);
        assert_eq!(
            m.chat(long, None, 8, &CancelToken::new()).await,
            Err(ModelError::TooLong)
        );
        assert_eq!(
            (hits.load(std::sync::atomic::Ordering::SeqCst), lines(&log)),
            (0, 0)
        );
    }

    #[test]
    fn the_counter_follows_appends_and_replacement() {
        let dir = tempfile::tempdir().unwrap();
        let log = dir.path().join("g.jsonl");
        std::fs::write(&log, "{}\n{}\n").unwrap();
        let m = with(
            "127.0.0.1:9".parse().unwrap(),
            &log,
            None,
            Retry::NONE,
            Duration::from_secs(1),
        );
        assert_eq!(m.used(), 2);
        std::fs::write(&log, "{}\n{}\n{}\n{}").unwrap();
        assert_eq!(m.used(), 4);
        std::fs::write(&log, "{}\n").unwrap();
        assert_eq!(m.used(), 1);
    }

    #[test]
    fn the_counter_is_checked_before_dispatch() {
        let dir = tempfile::tempdir().unwrap();
        let log = dir.path().join("g.jsonl");
        std::fs::write(&log, "{\"n\":1}\n").unwrap(); // a generation the worker already made
        let m = Model {
            addr: "127.0.0.1:9".parse().unwrap(),
            via: None,
            name: "m".into(),
            gen_log: Some(log.clone()),
            gen_cap: Some(2),
            timeout: Duration::from_secs(1),
            retry: Retry::NONE,
            temperature: 0.0,
            seed: 7,
        };
        assert_eq!(m.reserve(), Ok(()));
        assert_eq!(m.reserve(), Err(ModelError::Budget));
        assert_eq!(std::fs::read_to_string(log).unwrap().lines().count(), 2);
    }

    /// A scripted stand-in for the model service: one entry per accepted connection, in order.
    #[allow(non_camel_case_types)]
    enum Reply_ {
        /// Accept and close without a byte (a reset).
        Drop,
        Status(u16),
        Json(&'static str),
        /// Accept and never answer.
        Hang,
    }

    async fn stub(
        script: Vec<Reply_>,
    ) -> (SocketAddr, std::sync::Arc<std::sync::atomic::AtomicUsize>) {
        let (addr, hits, _) = stub_described(script, None).await;
        (addr, hits)
    }

    async fn stub_described(
        script: Vec<Reply_>,
        description: Option<&'static str>,
    ) -> (
        SocketAddr,
        std::sync::Arc<std::sync::atomic::AtomicUsize>,
        std::sync::Arc<std::sync::atomic::AtomicUsize>,
    ) {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let shows = std::sync::Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let shown = shows.clone();
        let hits = std::sync::Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let seen = hits.clone();
        tokio::spawn(async move {
            let mut script = script.into_iter();
            while let Ok((mut c, _)) = listener.accept().await {
                let mut raw = Vec::new();
                let _ = tokio::time::timeout(Duration::from_millis(300), async {
                    let mut buf = [0u8; 8192];
                    loop {
                        let n = tokio::io::AsyncReadExt::read(&mut c, &mut buf)
                            .await
                            .unwrap_or(0);
                        raw.extend_from_slice(&buf[..n]);
                        let whole = String::from_utf8_lossy(&raw)
                            .split_once("\r\n\r\n")
                            .is_some_and(|(head, body)| {
                                let length = head
                                    .to_ascii_lowercase()
                                    .lines()
                                    .find_map(|line| {
                                        line.strip_prefix("content-length:").map(str::trim)
                                    })
                                    .and_then(|v| v.parse::<usize>().ok())
                                    .unwrap_or(0);
                                body.len() >= length
                            });
                        if n == 0 || whole {
                            break;
                        }
                    }
                })
                .await;
                if raw.starts_with(b"POST /api/show ") {
                    shown.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                    let body = description.unwrap_or("");
                    let status = if description.is_some() { 200 } else { 404 };
                    let reply = format!("HTTP/1.1 {status} X\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len());
                    let _ = c.write_all(reply.as_bytes()).await;
                    continue;
                }
                let Some(reply) = script.next() else { break };
                seen.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                let out = match reply {
                    Reply_::Drop => String::new(),
                    Reply_::Status(code) => format!(
                        "HTTP/1.1 {code} X\r\nContent-Length: 2\r\nConnection: close\r\n\r\nno"
                    ),
                    Reply_::Json(b) => format!(
                        "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{b}",
                        b.len()
                    ),
                    Reply_::Hang => {
                        // Held open in the background so that the next connection can still be accepted.
                        tokio::spawn(async move {
                            tokio::time::sleep(Duration::from_secs(5)).await;
                            drop(c);
                        });
                        continue;
                    }
                };
                let _ = c.write_all(out.as_bytes()).await;
            }
        });
        (addr, hits, shows)
    }

    const OK: &str = r#"{"message":{"content":" hello "}}"#;

    fn with(
        addr: SocketAddr,
        log: &std::path::Path,
        cap: Option<usize>,
        retry: Retry,
        timeout: Duration,
    ) -> Model {
        Model {
            addr,
            via: None,
            name: "m".into(),
            gen_log: Some(log.to_path_buf()),
            gen_cap: cap,
            timeout,
            retry,
            temperature: 0.0,
            seed: 7,
        }
    }

    fn quick(repeats: u32) -> Retry {
        Retry {
            repeats,
            first_pause: Duration::from_millis(5),
        }
    }

    fn lines(log: &std::path::Path) -> usize {
        std::fs::read_to_string(log).map_or(0, |t| t.lines().count())
    }

    #[tokio::test]
    async fn a_reset_and_a_5xx_are_repeated_and_every_attempt_is_counted() {
        let dir = tempfile::tempdir().unwrap();
        let log = dir.path().join("g.jsonl");
        let (addr, hits) = stub(vec![Reply_::Drop, Reply_::Status(503), Reply_::Json(OK)]).await;
        let m = with(addr, &log, Some(10), quick(2), Duration::from_secs(2));
        assert_eq!(
            m.chat(json!([]), None, 8, &CancelToken::new()).await,
            Ok("hello".to_string())
        );
        assert_eq!(
            (hits.load(std::sync::atomic::Ordering::SeqCst), lines(&log)),
            (3, 3),
            "three requests, three counted generations"
        );
    }

    #[tokio::test]
    async fn repeats_are_bounded_and_the_last_transient_failure_is_reported() {
        let dir = tempfile::tempdir().unwrap();
        let log = dir.path().join("g.jsonl");
        let (addr, hits) = stub(vec![
            Reply_::Status(502),
            Reply_::Status(500),
            Reply_::Status(503),
            Reply_::Json(OK),
        ])
        .await;
        let m = with(addr, &log, None, quick(2), Duration::from_secs(2));
        assert_eq!(
            m.chat(json!([]), None, 8, &CancelToken::new()).await,
            Err(ModelError::Failed)
        );
        assert_eq!(
            (hits.load(std::sync::atomic::Ordering::SeqCst), lines(&log)),
            (3, 3),
            "one attempt and two repeats, never more"
        );
    }

    #[tokio::test]
    async fn a_refused_request_or_an_unreadable_reply_is_never_repeated() {
        for reply in [
            Reply_::Status(400),
            Reply_::Status(404),
            Reply_::Json("not json"),
            Reply_::Json(r#"{"message":{}}"#),
        ] {
            let dir = tempfile::tempdir().unwrap();
            let log = dir.path().join("g.jsonl");
            let (addr, hits) = stub(vec![reply, Reply_::Json(OK)]).await;
            let m = with(addr, &log, None, quick(2), Duration::from_secs(2));
            assert_eq!(
                m.chat(json!([]), None, 8, &CancelToken::new()).await,
                Err(ModelError::Failed)
            );
            assert_eq!(
                (hits.load(std::sync::atomic::Ordering::SeqCst), lines(&log)),
                (1, 1)
            );
        }
    }

    #[tokio::test]
    async fn a_timeout_is_not_repeated() {
        let dir = tempfile::tempdir().unwrap();
        let log = dir.path().join("g.jsonl");
        let (addr, hits) = stub(vec![Reply_::Hang, Reply_::Json(OK)]).await;
        let m = with(addr, &log, None, quick(2), Duration::from_millis(150));
        assert_eq!(
            m.chat(json!([]), None, 8, &CancelToken::new()).await,
            Err(ModelError::Timeout)
        );
        assert_eq!(
            (hits.load(std::sync::atomic::Ordering::SeqCst), lines(&log)),
            (1, 1)
        );
    }

    #[tokio::test]
    async fn the_cap_stops_repeats_before_they_are_sent() {
        let dir = tempfile::tempdir().unwrap();
        let log = dir.path().join("g.jsonl");
        let (addr, hits) = stub(vec![Reply_::Status(503), Reply_::Json(OK)]).await;
        let m = with(addr, &log, Some(1), quick(2), Duration::from_secs(2));
        assert_eq!(
            m.chat(json!([]), None, 8, &CancelToken::new()).await,
            Err(ModelError::Budget)
        );
        assert_eq!(
            (hits.load(std::sync::atomic::Ordering::SeqCst), lines(&log)),
            (1, 1),
            "the second attempt was refused by the cap, not sent"
        );
    }

    #[tokio::test]
    async fn cancelling_ends_the_pause_between_attempts() {
        let dir = tempfile::tempdir().unwrap();
        let log = dir.path().join("g.jsonl");
        let (addr, hits) = stub(vec![Reply_::Status(503), Reply_::Json(OK)]).await;
        let m = with(
            addr,
            &log,
            None,
            Retry {
                repeats: 2,
                first_pause: Duration::from_secs(30),
            },
            Duration::from_secs(2),
        );
        let cancel = CancelToken::new();
        let stopper = cancel.clone();
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_millis(200)).await;
            stopper.cancel(docket_proto::task::CancelSource::User);
        });
        let started = std::time::Instant::now();
        assert_eq!(
            m.chat(json!([]), None, 8, &cancel).await,
            Err(ModelError::Cancelled)
        );
        assert!(started.elapsed() < Duration::from_secs(5));
        assert_eq!(hits.load(std::sync::atomic::Ordering::SeqCst), 1);
    }
}
