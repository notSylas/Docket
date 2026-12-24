//! One HTTP request on one connection. Dropping the future closes the connection, which stops a generation.

use super::{Auth, Endpoint};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};
use tokio::net::TcpStream;
use tokio_rustls::rustls::pki_types::ServerName;
use tokio_rustls::TlsConnector;

/// Why there is no reply. None of these carries anything from a setting or from the server.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Fault {
    /// The connection failed or dropped.
    Dropped,
    /// The server's certificate or TLS was not accepted. Nothing was sent.
    Untrusted,
    /// The configured token could not be read. Nothing was sent.
    Token,
    TooLarge,
}

impl Fault {
    /// Whether asking again could change the outcome.
    pub fn transient(self) -> bool {
        self == Self::Dropped
    }

    pub fn reason(self) -> &'static str {
        match self {
            Self::Dropped => "the model server could not be reached",
            Self::Untrusted => "the model server's certificate or TLS was not accepted",
            Self::Token => "the configured inference token could not be read",
            Self::TooLarge => "the model server's reply was too large",
        }
    }
}

impl Endpoint {
    fn token(&self) -> Result<Option<String>, Fault> {
        let value = match &self.auth {
            Auth::None => return Ok(None),
            Auth::Env(name) => std::env::var(name).map_err(|_| Fault::Token)?,
            Auth::File(path) => std::fs::read_to_string(path).map_err(|_| Fault::Token)?,
        };
        let value = value.trim();
        if value.is_empty() || value.chars().any(char::is_control) {
            return Err(Fault::Token);
        }
        Ok(Some(value.to_string()))
    }

    async fn connect(&self) -> std::io::Result<TcpStream> {
        #[cfg(test)]
        if let Some(addr) = self.dial {
            return TcpStream::connect(addr).await;
        }
        // A loopback name is never looked up: whatever a resolver says, it means this machine.
        let name = self.host.to_ascii_lowercase();
        if name == "localhost" || name.ends_with(".localhost") {
            return match TcpStream::connect((std::net::Ipv4Addr::LOCALHOST, self.port)).await {
                Ok(s) => Ok(s),
                Err(_) => TcpStream::connect((std::net::Ipv6Addr::LOCALHOST, self.port)).await,
            };
        }
        TcpStream::connect((self.host.as_str(), self.port)).await
    }

    /// The raw reply (head and body) of one `POST`, at most `limit` bytes. A redirect is just a reply that is not 200.
    pub async fn post(&self, path: &str, body: &str, limit: usize) -> Result<Vec<u8>, Fault> {
        let auth = match self.token()? {
            Some(t) => format!("Authorization: Bearer {t}\r\n"),
            None => String::new(),
        };
        let host = if self.host.contains(':') {
            format!("[{}]", self.host)
        } else {
            self.host.clone()
        };
        let head = format!(
            "POST {}{path} HTTP/1.1\r\nHost: {host}:{}\r\nContent-Type: application/json\r\n{auth}Content-Length: {}\r\nConnection: close\r\n\r\n",
            self.prefix,
            self.port,
            body.len()
        );
        let stream = self.connect().await.map_err(|_| Fault::Dropped)?;
        let Some(tls) = &self.tls else {
            return exchange(stream, &head, body, limit).await;
        };
        let name = ServerName::try_from(self.host.clone()).map_err(|_| Fault::Untrusted)?;
        let stream = TlsConnector::from(tls.clone())
            .connect(name, stream)
            .await
            .map_err(|e| {
                if e.get_ref()
                    .is_some_and(|inner| inner.is::<tokio_rustls::rustls::Error>())
                {
                    Fault::Untrusted
                } else {
                    Fault::Dropped
                }
            })?;
        exchange(stream, &head, body, limit).await
    }
}

async fn exchange(
    mut stream: impl AsyncRead + AsyncWrite + Unpin,
    head: &str,
    body: &str,
    limit: usize,
) -> Result<Vec<u8>, Fault> {
    let dropped = |_| Fault::Dropped;
    stream.write_all(head.as_bytes()).await.map_err(dropped)?;
    stream.write_all(body.as_bytes()).await.map_err(dropped)?;
    stream.flush().await.map_err(dropped)?;
    let mut raw = Vec::new();
    let mut piece = [0u8; 16 * 1024];
    // Stop at the end the reply declares. A reply cut off short of it, and without TLS's closing notice, is an error.
    while !complete(&raw) {
        let n = stream.read(&mut piece).await.map_err(dropped)?;
        if n == 0 {
            break;
        }
        if raw.len() + n > limit {
            return Err(Fault::TooLarge);
        }
        raw.extend_from_slice(&piece[..n]);
    }
    Ok(raw)
}

/// Whether the declared length, or the last chunk, has arrived.
fn complete(raw: &[u8]) -> bool {
    let Some(split) = raw.windows(4).position(|w| w == b"\r\n\r\n") else {
        return false;
    };
    let head = String::from_utf8_lossy(&raw[..split]).to_ascii_lowercase();
    let mut rest = &raw[split + 4..];
    if head.contains("transfer-encoding: chunked") {
        loop {
            let Some(line) = rest.windows(2).position(|w| w == b"\r\n") else {
                return false;
            };
            let size = std::str::from_utf8(&rest[..line])
                .ok()
                .and_then(|l| usize::from_str_radix(l.split(';').next()?.trim(), 16).ok());
            match size {
                Some(0) => return true,
                Some(size) => match rest.get(line.saturating_add(4).saturating_add(size)..) {
                    Some(next) => rest = next,
                    None => return false,
                },
                None => return false,
            }
        }
    }
    head.lines()
        .find_map(|l| l.strip_prefix("content-length:"))
        .and_then(|v| v.trim().parse::<usize>().ok())
        .is_some_and(|length| rest.len() >= length)
}
