//! The only way the kernel reaches a model: a local, loopback Ollama chat call, counted before it is sent. It returns
//! text. It cannot dispatch a tool or touch kernel state.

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
}

#[derive(Debug, Clone)]
pub struct Model {
    pub addr: SocketAddr,
    pub name: String,
    /// The generation counter shared with the document worker (one JSON line per dispatch).
    pub gen_log: Option<PathBuf>,
    pub gen_cap: Option<usize>,
    pub timeout: Duration,
}

impl Model {
    /// Record the call before it is made; refuse it when the cap is used up. Fails closed if the counter cannot be
    /// written. Same file, lock and line shape as the worker's counter, so one cap covers both.
    fn reserve(&self) -> Result<(), ModelError> {
        let Some(path) = &self.gen_log else {
            return if self.gen_cap.is_some() { Err(ModelError::Failed) } else { Ok(()) };
        };
        let mut f = std::fs::OpenOptions::new().create(true).read(true).append(true).open(path).map_err(|_| ModelError::Failed)?;
        // SAFETY: flock on a descriptor that stays open until `f` is dropped, which also releases the lock.
        if unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_EX) } != 0 {
            return Err(ModelError::Failed);
        }
        let mut text = String::new();
        f.seek(std::io::SeekFrom::Start(0)).and_then(|_| f.read_to_string(&mut text)).map_err(|_| ModelError::Failed)?;
        let used = text.lines().filter(|l| !l.trim().is_empty()).count();
        if self.gen_cap.is_some_and(|cap| used >= cap) {
            return Err(ModelError::Budget);
        }
        let t = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0);
        writeln!(f, "{}", json!({"n": used + 1, "t": t, "model": self.name, "by": "kernel"})).map_err(|_| ModelError::Failed)
    }

    /// How many generations the shared counter holds: the kernel's own and the worker's, one line each.
    pub fn used(&self) -> usize {
        self.gen_log.as_ref().and_then(|p| std::fs::read_to_string(p).ok()).map_or(0, |t| t.lines().filter(|l| !l.trim().is_empty()).count())
    }

    /// One non-streaming chat call. Cancelling drops the connection, which stops the generation.
    pub async fn chat(&self, messages: Value, schema: Option<Value>, max_tokens: u32, cancel: &CancelToken) -> Result<String, ModelError> {
        if cancel.is_cancelled() {
            return Err(ModelError::Cancelled);
        }
        self.reserve()?;
        // gpt-oss cannot switch reasoning off; its lowest level needs room beside the answer. Others run without it.
        let (think, max_tokens) = if self.name.starts_with("gpt-oss") { (json!("low"), max_tokens + 1200) } else { (json!(false), max_tokens) };
        let mut body = json!({"model": self.name, "messages": messages, "stream": false, "think": think, "keep_alive": "10m",
                              "options": {"temperature": 0, "seed": 7, "num_ctx": 8192, "num_predict": max_tokens}});
        if let Some(s) = schema {
            body["format"] = s;
        }
        tokio::select! {
            _ = cancel.cancelled() => Err(ModelError::Cancelled),
            r = tokio::time::timeout(self.timeout, self.post(body.to_string())) => r.map_err(|_| ModelError::Timeout)?,
        }
    }

    async fn post(&self, body: String) -> Result<String, ModelError> {
        let fail = |_| ModelError::Failed;
        let mut s = tokio::net::TcpStream::connect(self.addr).await.map_err(fail)?;
        let head = format!("POST /api/chat HTTP/1.1\r\nHost: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", self.addr, body.len());
        s.write_all(head.as_bytes()).await.map_err(fail)?;
        s.write_all(body.as_bytes()).await.map_err(fail)?;
        let mut raw = Vec::new();
        s.take(4 << 20).read_to_end(&mut raw).await.map_err(fail)?;
        let text = body_of(&raw).ok_or(ModelError::Failed)?;
        let v: Value = serde_json::from_slice(&text).map_err(|_| ModelError::Failed)?;
        v["message"]["content"].as_str().map(|c| c.trim().to_string()).ok_or(ModelError::Failed)
    }
}

/// The body of a `200` response, undoing chunked encoding.
pub(super) fn body_of(raw: &[u8]) -> Option<Vec<u8>> {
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
        let size = usize::from_str_radix(std::str::from_utf8(&rest[..line]).ok()?.split(';').next()?.trim(), 16).ok()?;
        if size == 0 {
            return Some(out);
        }
        out.extend_from_slice(rest.get(line + 2..line + 2 + size)?);
        rest = rest.get(line + 4 + size..)?;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_plain_and_chunked_bodies_and_refuses_errors() {
        assert_eq!(body_of(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nhi").unwrap(), b"hi");
        assert_eq!(body_of(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nhi\r\n1\r\n!\r\n0\r\n\r\n").unwrap(), b"hi!");
        assert!(body_of(b"HTTP/1.1 500 X\r\n\r\nno").is_none());
    }

    #[test]
    fn the_counter_is_checked_before_dispatch() {
        let dir = tempfile::tempdir().unwrap();
        let log = dir.path().join("g.jsonl");
        std::fs::write(&log, "{\"n\":1}\n").unwrap(); // a generation the worker already made
        let m = Model { addr: "127.0.0.1:9".parse().unwrap(), name: "m".into(), gen_log: Some(log.clone()), gen_cap: Some(2), timeout: Duration::from_secs(1) };
        assert_eq!(m.reserve(), Ok(()));
        assert_eq!(m.reserve(), Err(ModelError::Budget));
        assert_eq!(std::fs::read_to_string(log).unwrap().lines().count(), 2);
    }
}
