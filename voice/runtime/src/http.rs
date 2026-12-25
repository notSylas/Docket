//! Tiny HTTP/1.1 client for the loopback services and the daemon socket. Owning the socket is what lets a cancel unblock a pending read.
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::os::unix::net::UnixStream;
use std::path::Path;
use std::time::Duration;

use crate::session::Cancel;

pub struct Body {
    r: BufReader<Box<dyn Read + Send>>,
    pub status: u16,
    pub headers: Vec<(String, String)>,
    chunked: bool,
    left: usize, // bytes left in the current chunk or in a Content-Length body
    sized: bool,
    done: bool,
}

impl Read for Body {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        if self.done || buf.is_empty() {
            return Ok(0);
        }
        if self.chunked && self.left == 0 {
            let mut line = String::new();
            self.r.read_line(&mut line)?;
            if line == "\r\n" {
                line.clear();
                self.r.read_line(&mut line)?;
            }
            let n = usize::from_str_radix(line.trim().split(';').next().unwrap_or(""), 16)
                .map_err(|_| std::io::Error::new(std::io::ErrorKind::UnexpectedEof, "truncated chunked body"))?;
            if n == 0 {
                self.done = true;
                return Ok(0);
            }
            self.left = n;
        }
        let cap = if self.chunked || self.sized { buf.len().min(self.left) } else { buf.len() };
        if self.sized && cap == 0 {
            self.done = true;
            return Ok(0);
        }
        let n = self.r.read(&mut buf[..cap])?;
        if n == 0 {
            if (self.chunked || self.sized) && self.left > 0 {
                return Err(std::io::Error::new(std::io::ErrorKind::UnexpectedEof, "truncated body"));
            }
            self.done = true;
        }
        if self.chunked || self.sized {
            self.left -= n;
        }
        Ok(n)
    }
}

pub fn request(port: u16, method: &str, path: &str, ctype: &str, body: &[u8], cancel: Option<&Cancel>) -> anyhow::Result<Body> {
    let s = TcpStream::connect(("127.0.0.1", port))?;
    s.set_read_timeout(Some(Duration::from_secs(180)))?;
    s.set_nodelay(true)?;
    if let Some(c) = cancel {
        c.register(&s)?;
    }
    let token = if crate::proc::is_helper(port) { format!("X-Docket-Token: {}\r\n", crate::proc::helper_token()) } else { String::new() };
    let mut b = send(s, method, path, ctype, &token, body)?;
    if b.status != 200 {
        let mut msg = String::new();
        let _ = (&mut b).take(400).read_to_string(&mut msg);
        anyhow::bail!("HTTP {} from 127.0.0.1:{port}{path}: {msg}", b.status);
    }
    Ok(b)
}

/// Same, over a Unix socket. Any status is returned so the caller can react to it.
pub fn unix_request(socket: &Path, method: &str, path: &str, accept: &str, body: &[u8], cancel: Option<&Cancel>) -> anyhow::Result<Body> {
    let s = UnixStream::connect(socket).map_err(|e| anyhow::anyhow!("cannot reach the daemon at {}: {e}", socket.display()))?;
    s.set_read_timeout(Some(Duration::from_secs(330)))?;
    if let Some(c) = cancel {
        c.register(&s)?;
    }
    send(s, method, path, "application/json", &format!("Accept: {accept}\r\n"), body)
}

/// A short GET whose caller cannot afford to wait: each read gives up after `wait`.
pub fn unix_request_within(socket: &Path, path: &str, wait: Duration) -> anyhow::Result<Body> {
    let s = UnixStream::connect(socket)?;
    s.set_read_timeout(Some(wait))?;
    s.set_write_timeout(Some(wait))?;
    let b = send(s, "GET", path, "application/json", "Accept: application/json\r\n", b"")?;
    anyhow::ensure!(b.status == 200, "HTTP {} for {path}", b.status);
    Ok(b)
}

fn send<S: Read + Write + Send + 'static>(mut s: S, method: &str, path: &str, ctype: &str, extra: &str, body: &[u8]) -> anyhow::Result<Body> {
    write!(s, "{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: {ctype}\r\n{extra}Content-Length: {}\r\nConnection: close\r\n\r\n", body.len())?;
    s.write_all(body)?;
    let mut r = BufReader::new(Box::new(s) as Box<dyn Read + Send>);
    let mut status = String::new();
    r.read_line(&mut status)?;
    let code: u16 = status.split_whitespace().nth(1).and_then(|c| c.parse().ok()).ok_or_else(|| anyhow::anyhow!("connection closed before a reply"))?;
    let (mut chunked, mut len, mut headers) = (false, None, Vec::new());
    loop {
        let mut h = String::new();
        if r.read_line(&mut h)? == 0 || h == "\r\n" {
            break;
        }
        let Some((k, v)) = h.trim_end().split_once(':') else { continue };
        let (k, v) = (k.to_ascii_lowercase(), v.trim().to_string());
        if k == "transfer-encoding" && v.eq_ignore_ascii_case("chunked") {
            chunked = true;
        }
        if k == "content-length" {
            len = v.parse::<usize>().ok();
        }
        headers.push((k, v));
    }
    let sized = !chunked && len.is_some();
    Ok(Body { r, status: code, headers, chunked, left: if sized { len.unwrap() } else { 0 }, sized, done: false })
}
