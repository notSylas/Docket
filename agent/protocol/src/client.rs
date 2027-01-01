//! Minimal blocking HTTP/1.1 client over the local connection (a Unix socket, or a named pipe on Windows).
//!
//! Enough for `docketd`'s local API: sends `Connection: close`, understands
//! `Content-Length`, chunked and read-until-close bodies, and exposes the body
//! as a `Read` so server-sent events can be consumed as they arrive.

use docket_platform::ipc::Stream;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::time::Duration;

pub struct HttpResponse {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    pub body: Body,
}

impl HttpResponse {
    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case(name))
            .map(|(_, v)| v.as_str())
    }

    /// Read the whole body as text.
    pub fn text(mut self) -> io::Result<String> {
        let mut s = String::new();
        self.body.read_to_string(&mut s)?;
        Ok(s)
    }
}

enum Mode {
    Length(u64),
    Chunked { left: u64, done: bool },
    UntilClose,
}

pub struct Body {
    inner: BufReader<Stream>,
    mode: Mode,
}

impl Read for Body {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        match &mut self.mode {
            Mode::Length(left) => {
                if *left == 0 {
                    return Ok(0);
                }
                let max = (*left).min(buf.len() as u64) as usize;
                let n = self.inner.read(&mut buf[..max])?;
                *left -= n as u64;
                Ok(n)
            }
            Mode::UntilClose => self.inner.read(buf),
            Mode::Chunked { left, done } => {
                if *done {
                    return Ok(0);
                }
                if *left == 0 {
                    let mut line = String::new();
                    self.inner.read_line(&mut line)?;
                    let size = line.trim().split(';').next().unwrap_or("");
                    let size = u64::from_str_radix(size, 16).map_err(|_| {
                        io::Error::new(io::ErrorKind::InvalidData, "bad chunk size")
                    })?;
                    if size == 0 {
                        *done = true;
                        return Ok(0);
                    }
                    *left = size;
                }
                let max = (*left).min(buf.len() as u64) as usize;
                let n = self.inner.read(&mut buf[..max])?;
                if n == 0 {
                    return Err(io::ErrorKind::UnexpectedEof.into());
                }
                *left -= n as u64;
                if *left == 0 {
                    let mut crlf = String::new();
                    self.inner.read_line(&mut crlf)?;
                }
                Ok(n)
            }
        }
    }
}

/// Send one request and return once the response headers have been read.
pub fn request(
    socket: &Path,
    method: &str,
    path: &str,
    headers: &[(&str, &str)],
    body: Option<&[u8]>,
    read_timeout: Option<Duration>,
) -> io::Result<HttpResponse> {
    let mut stream = Stream::connect(socket)?;
    stream.set_read_timeout(read_timeout)?;
    stream.set_write_timeout(Some(Duration::from_secs(10)))?;
    let mut head = format!("{method} {path} HTTP/1.1\r\nHost: docketd\r\nConnection: close\r\n");
    for (k, v) in headers {
        head.push_str(&format!("{k}: {v}\r\n"));
    }
    if let Some(b) = body {
        head.push_str(&format!("Content-Length: {}\r\n", b.len()));
    }
    head.push_str("\r\n");
    // Head and body go in one write. A route that answers without reading its body may close as soon as it has the head,
    // and a separate body write then fails with a broken pipe although the request was served.
    let mut message = head.into_bytes();
    message.extend_from_slice(body.unwrap_or_default());
    // The service may answer and close while a large body is still being sent (413). The answer is then waiting to be
    // read, so a broken write is only reported when there is none.
    let sent = stream.write_all(&message).and_then(|_| stream.flush());
    if let Err(e) = &sent {
        if !matches!(
            e.kind(),
            io::ErrorKind::BrokenPipe | io::ErrorKind::ConnectionReset
        ) {
            return Err(sent.unwrap_err());
        }
    }

    let mut reader = BufReader::new(stream);
    let mut status_line = String::new();
    let status = reader.read_line(&mut status_line).ok().and_then(|_| {
        status_line
            .split_whitespace()
            .nth(1)
            .and_then(|s| s.parse::<u16>().ok())
    });
    let Some(status) = status else {
        return Err(sent
            .err()
            .unwrap_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "bad status line")));
    };
    let mut headers = Vec::new();
    loop {
        let mut line = String::new();
        if reader.read_line(&mut line)? == 0 {
            return Err(io::ErrorKind::UnexpectedEof.into());
        }
        let line = line.trim_end();
        if line.is_empty() {
            break;
        }
        if let Some((k, v)) = line.split_once(':') {
            headers.push((k.trim().to_string(), v.trim().to_string()));
        }
    }
    let find = |n: &str| {
        headers
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case(n))
            .map(|(_, v)| v.clone())
    };
    let mode = if find("transfer-encoding").is_some_and(|v| v.eq_ignore_ascii_case("chunked")) {
        Mode::Chunked {
            left: 0,
            done: false,
        }
    } else if let Some(n) = find("content-length").and_then(|v| v.parse().ok()) {
        Mode::Length(n)
    } else {
        Mode::UntilClose
    };
    Ok(HttpResponse {
        status,
        headers,
        body: Body {
            inner: reader,
            mode,
        },
    })
}

pub fn get(socket: &Path, path: &str, timeout: Duration) -> io::Result<HttpResponse> {
    request(socket, "GET", path, &[], None, Some(timeout))
}

pub fn post_json(
    socket: &Path,
    path: &str,
    json: &str,
    accept: Option<&str>,
    timeout: Duration,
) -> io::Result<HttpResponse> {
    let mut h = vec![("Content-Type", "application/json")];
    if let Some(a) = accept {
        h.push(("Accept", a));
    }
    request(
        socket,
        "POST",
        path,
        &h,
        Some(json.as_bytes()),
        Some(timeout),
    )
}

/// One server-sent event.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SseEvent {
    pub event: String,
    pub data: String,
}

/// Iterate SSE events from a response body until it ends.
pub fn sse_events<R: Read>(body: R) -> impl Iterator<Item = io::Result<SseEvent>> {
    let mut lines = BufReader::new(body).lines();
    let mut event = String::new();
    let mut data = String::new();
    std::iter::from_fn(move || loop {
        match lines.next() {
            None => return None,
            Some(Err(e)) => return Some(Err(e)),
            Some(Ok(line)) => {
                if line.is_empty() {
                    if !data.is_empty() || !event.is_empty() {
                        let ev = SseEvent {
                            event: if event.is_empty() {
                                "message".into()
                            } else {
                                std::mem::take(&mut event)
                            },
                            data: std::mem::take(&mut data),
                        };
                        return Some(Ok(ev));
                    }
                } else if let Some(v) = line.strip_prefix("event:") {
                    event = v.trim().to_string();
                } else if let Some(v) = line.strip_prefix("data:") {
                    if !data.is_empty() {
                        data.push('\n');
                    }
                    data.push_str(v.strip_prefix(' ').unwrap_or(v));
                }
            }
        }
    })
}

/// The daemon's default socket: `$XDG_RUNTIME_DIR/docket/docketd.sock` on Linux, a folder in the user's application
/// data on macOS and Windows (where the path names a pipe).
pub fn default_socket_path() -> Result<PathBuf, String> {
    let (variable, below): (&str, &[&str]) = if cfg!(windows) {
        ("LOCALAPPDATA", &["Docket", "run"])
    } else if cfg!(target_os = "macos") {
        ("HOME", &["Library", "Application Support", "Docket", "run"])
    } else {
        ("XDG_RUNTIME_DIR", &["docket"])
    };
    let dir = std::env::var_os(variable)
        .filter(|v| !v.is_empty())
        .ok_or(format!(
            "{variable} is not set; set DOCKET_SOCKET to choose a socket path"
        ))?;
    let mut path = PathBuf::from(dir);
    path.extend(below);
    Ok(path.join("docketd.sock"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sse_parser_groups_events() {
        let raw = "event: phase\ndata: {\"phase\":\"reading\"}\n\n: keepalive\n\nevent: result\ndata: a\ndata: b\n\n";
        let evs: Vec<_> = sse_events(raw.as_bytes()).map(Result::unwrap).collect();
        assert_eq!(evs.len(), 2);
        assert_eq!(evs[0].event, "phase");
        assert_eq!(evs[1].data, "a\nb");
    }
}

#[cfg(test)]
mod early_answer {
    use super::*;
    use docket_platform::ipc::Listener;

    /// A service that refuses from the headers alone and closes, with most of the body unread.
    #[test]
    fn an_answer_sent_before_the_body_was_read_is_still_received() {
        let path = std::env::temp_dir().join(format!("docket-early-{}.sock", std::process::id()));
        let _ = std::fs::remove_file(&path);
        let listener = Listener::bind(&path).unwrap();
        let server = std::thread::spawn(move || {
            for _ in 0..20 {
                let (mut s, _) = listener.accept().unwrap();
                let mut head = [0u8; 64];
                let _ = s.read(&mut head).unwrap();
                s.write_all(b"HTTP/1.1 413 Payload Too Large\r\nContent-Length: 0\r\n\r\n")
                    .unwrap();
            }
        });
        let body = vec![b'a'; 4 << 20];
        for _ in 0..20 {
            let got = request(
                &path,
                "POST",
                "/v1/ask",
                &[],
                Some(&body),
                Some(Duration::from_secs(5)),
            )
            .map(|r| r.status);
            assert_eq!(got.ok(), Some(413));
        }
        server.join().unwrap();
        let _ = std::fs::remove_file(&path);
    }
}
