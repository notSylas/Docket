//! Read-only fetch of public web pages (port of voice/kivon/net.py). Every hop is checked as an address, resolved, checked
//! to be public and then connected to by that address, so a name cannot be swapped for a private one in between. No
//! cookie, credential, referrer or proxy is ever used, and every request is written to the outbound log before it is made.

use super::super::pageread;
use std::io::Read as _;
use std::io::Write as _;
use std::net::{IpAddr, SocketAddr};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};
use tokio_rustls::rustls::pki_types::ServerName;
use tokio_rustls::rustls::{crypto::ring, ClientConfig, RootCertStore};
use tokio_rustls::TlsConnector;

pub const MAX_BYTES: usize = 1_500_000;
const MAX_HEAD: usize = 64 * 1024;
const TYPES: [&str; 4] = [
    "text/html",
    "application/xhtml+xml",
    "text/plain",
    "application/json",
];
const UA: &str = "kivon-experimental/0.1 (local research assistant)";
/// The log is kept to this much, and one older copy.
const MAX_LOG: u64 = 1 << 20;
const TIMEOUT: Duration = Duration::from_secs(8);
const REDIRECTS: usize = 3;

/// Why a page was not read. The words are for tests and logs; no caller shows them to anyone.
#[derive(Debug, PartialEq, Eq)]
pub struct Blocked(pub String);

fn blocked<T>(why: impl Into<String>) -> Result<T, Blocked> {
    Err(Blocked(why.into()))
}

#[derive(Debug)]
pub struct Page {
    pub url: String,
    pub kind: String,
    pub charset: Option<String>,
    pub body: Vec<u8>,
}

#[derive(Debug, Clone)]
pub struct Net {
    /// The outbound log.
    pub audit: PathBuf,
    /// Whether the log keeps what was sent (`DOCKET_LOOKUP_AUDIT_CONTENT=1`), not only where and how much.
    pub log_content: bool,
    /// Test only in practice: the stand-in sites speak plain HTTP.
    pub plain_http: bool,
    /// Test only: what names resolve to, and where connections really go. The address checks still run.
    #[cfg(test)]
    pub fake: Option<(std::collections::HashMap<String, Vec<IpAddr>>, SocketAddr)>,
}

/// Stricter than the page reader's list for IPv6: only global unicast, without the ranges set aside inside it.
pub fn public(ip: IpAddr) -> bool {
    if pageread::forbidden_ip(ip) {
        return false;
    }
    match ip {
        IpAddr::V4(_) => true,
        IpAddr::V6(a) => {
            let s = a.segments();
            (s[0] & 0xe000) == 0x2000
                && !(s[0] == 0x2001 && (s[1] < 0x0200 || s[1] == 0x0db8))
                && s[0] != 0x2002
                && !(s[0] == 0x3fff && s[1] < 0x1000)
        }
    }
}

/// `-> (address to ask, host, port, path and query)`.
pub fn validate(url: &str) -> Result<(pageread::Target, String), Blocked> {
    let target = pageread::validate_url(url).map_err(|e| Blocked(e.say()))?;
    if !matches!(target.port, 80 | 443) {
        return blocked("only the standard web ports are fetched");
    }
    let u = url::Url::parse(&target.url).map_err(|_| Blocked("malformed address".into()))?;
    // The two readings of the address must name the same server.
    if u.host_str() != Some(target.host.as_str()) && target.ip.is_none() {
        return blocked("ambiguous host name");
    }
    let mut path = u.path().to_string();
    if let Some(q) = u.query() {
        path.push('?');
        path.push_str(q);
    }
    Ok((target, path))
}

pub fn now() -> String {
    chrono::Local::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, false)
}

fn tls() -> Result<Arc<ClientConfig>, Blocked> {
    let mut roots = RootCertStore::empty();
    roots.extend(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
    Ok(Arc::new(
        ClientConfig::builder_with_provider(Arc::new(ring::default_provider()))
            .with_safe_default_protocol_versions()
            .map_err(|_| Blocked("TLS could not be set up".into()))?
            .with_root_certificates(roots)
            .with_no_client_auth(),
    ))
}

impl Net {
    pub fn new(audit: PathBuf) -> Self {
        Self {
            audit,
            log_content: std::env::var("DOCKET_LOOKUP_AUDIT_CONTENT").is_ok_and(|v| v == "1"),
            plain_http: false,
            #[cfg(test)]
            fake: None,
        }
    }

    /// Every request that can leave the machine is written here before it is made. No log, no request.
    pub fn record(&self, purpose: &str, destination: &str, sent: &str) -> Result<(), Blocked> {
        use docket_platform::fsx::Private;
        // Queries and addresses carry the person's words, and this file outlives the conversation they came from.
        let mut line = serde_json::json!({"time": now(), "purpose": purpose, "destination": destination, "sent_chars": sent.chars().count()});
        if self.log_content {
            line["sent"] = sent.into();
        }
        let write = || -> std::io::Result<()> {
            if let Some(dir) = self.audit.parent() {
                std::fs::create_dir_all(dir)?;
            }
            if std::fs::metadata(&self.audit).is_ok_and(|m| m.len() > MAX_LOG) {
                std::fs::rename(&self.audit, self.audit.with_extension("jsonl.1"))?;
            }
            let mut f = std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .private_mode(0o600)
                .open(&self.audit)?;
            f.write_all(format!("{line}\n").as_bytes())
        };
        write().map_err(|_| Blocked("the outbound log could not be written".into()))
    }

    pub async fn public_addresses(&self, host: &str, port: u16) -> Result<Vec<IpAddr>, Blocked> {
        let name = host.trim_start_matches('[').trim_end_matches(']');
        #[cfg(test)]
        let faked = self.fake.as_ref().map(|(names, _)| {
            names
                .get(name)
                .cloned()
                .or_else(|| name.parse().ok().map(|ip| vec![ip]))
                .unwrap_or_default()
        });
        #[cfg(not(test))]
        let faked: Option<Vec<IpAddr>> = None;
        let ips: Vec<IpAddr> = match faked {
            Some(ips) => ips,
            None => tokio::net::lookup_host((name, port))
                .await
                .map_err(|_| Blocked(format!("cannot resolve {host}")))?
                .map(|a| a.ip())
                .collect(),
        };
        if ips.is_empty() {
            return blocked(format!("cannot resolve {host}"));
        }
        if !ips.iter().all(|ip| public(*ip)) {
            return blocked(format!("{host} resolves to a non-public address"));
        }
        Ok(ips)
    }

    pub async fn fetch(&self, url: &str, purpose: &str) -> Result<Page, Blocked> {
        tokio::time::timeout(TIMEOUT, self.follow(url, purpose))
            .await
            .unwrap_or_else(|_| blocked("page too slow"))
    }

    async fn follow(&self, url: &str, purpose: &str) -> Result<Page, Blocked> {
        let mut url = url.to_string();
        for hop in 0..=REDIRECTS {
            // Evidence comes over TLS only: a first address is upgraded, and a redirect back down is refused.
            if !self.plain_http && url.to_ascii_lowercase().starts_with("http:") {
                if hop > 0 {
                    return blocked("redirected away from HTTPS");
                }
                url = format!("https:{}", &url[5..]);
            }
            let (target, path) = validate(&url)?;
            let ip = self.public_addresses(&target.host, target.port).await?[0];
            self.record(purpose, &target.host, &url)?;
            #[allow(unused_mut)]
            let mut at = SocketAddr::new(ip, target.port);
            #[cfg(test)]
            if let Some((_, to)) = &self.fake {
                at = *to;
            }
            let dropped = |e: std::io::Error| Blocked(format!("{}: {e}", target.host));
            let stream = tokio::net::TcpStream::connect(at).await.map_err(dropped)?;
            let request = format!(
                "GET {path} HTTP/1.1\r\nHost: {}\r\nUser-Agent: {UA}\r\nAccept: {}\r\nAccept-Encoding: gzip\r\nConnection: close\r\n\r\n",
                target.host,
                TYPES.join(", ")
            );
            #[cfg(test)]
            let secure = url.to_ascii_lowercase().starts_with("https:") && self.fake.is_none();
            #[cfg(not(test))]
            let secure = url.to_ascii_lowercase().starts_with("https:");
            let reply = if secure {
                let name = match target.ip {
                    Some(ip) => ServerName::IpAddress(ip.into()),
                    None => ServerName::try_from(target.host.clone())
                        .map_err(|_| Blocked("malformed host name".into()))?,
                };
                let stream = TlsConnector::from(tls()?)
                    .connect(name, stream)
                    .await
                    .map_err(dropped)?;
                exchange(stream, &request).await?
            } else {
                exchange(stream, &request).await?
            };
            match reply {
                Reply::Redirect(to) => {
                    url = url::Url::parse(&url)
                        .and_then(|u| u.join(&to))
                        .map_err(|_| Blocked("malformed redirect".into()))?
                        .to_string();
                }
                Reply::Page(mut page) => {
                    page.url = url;
                    return Ok(page);
                }
            }
        }
        blocked("too many redirects")
    }
}

enum Reply {
    Redirect(String),
    Page(Page),
}

async fn more(stream: &mut (impl AsyncRead + Unpin), buf: &mut Vec<u8>) -> Result<usize, Blocked> {
    let mut piece = [0u8; 16 * 1024];
    let n = stream
        .read(&mut piece)
        .await
        .map_err(|e| Blocked(format!("the connection failed: {e}")))?;
    buf.extend_from_slice(&piece[..n]);
    Ok(n)
}

async fn exchange(
    mut stream: impl AsyncRead + AsyncWrite + Unpin,
    request: &str,
) -> Result<Reply, Blocked> {
    let gone = |_| Blocked("the connection failed".into());
    stream.write_all(request.as_bytes()).await.map_err(gone)?;
    stream.flush().await.map_err(gone)?;
    let mut buf = Vec::new();
    let split = loop {
        if let Some(i) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
            break i;
        }
        if buf.len() > MAX_HEAD || more(&mut stream, &mut buf).await? == 0 {
            return blocked("no readable reply");
        }
    };
    let head = String::from_utf8_lossy(&buf[..split]).into_owned();
    let mut body = buf.split_off(split + 4);
    let mut lines = head.split("\r\n");
    let status: u16 = lines
        .next()
        .filter(|l| l.starts_with("HTTP/"))
        .and_then(|l| l.split_whitespace().nth(1))
        .and_then(|s| s.parse().ok())
        .ok_or(Blocked("not an HTTP reply".into()))?;
    let headers: Vec<(String, String)> = lines
        .filter_map(|l| l.split_once(':'))
        .map(|(k, v)| (k.to_ascii_lowercase(), v.trim().to_string()))
        .collect();
    let header = |name: &str| {
        headers
            .iter()
            .find(|(k, _)| k == name)
            .map_or("", |(_, v)| v.as_str())
    };
    if matches!(status, 301 | 302 | 303 | 307 | 308) {
        return Ok(Reply::Redirect(header("location").to_string()));
    }
    if status != 200 {
        return blocked(format!("answered {status}"));
    }
    let content_type = header("content-type");
    let kind = content_type
        .split(';')
        .next()
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    if !TYPES.contains(&kind.as_str()) {
        return blocked("unsupported content type");
    }
    let charset = content_type.split(';').skip(1).find_map(|p| {
        let (k, v) = p.split_once('=')?;
        k.trim()
            .eq_ignore_ascii_case("charset")
            .then(|| v.trim().trim_matches('"').to_string())
    });
    let chunked = header("transfer-encoding")
        .to_ascii_lowercase()
        .contains("chunked");
    let length = header("content-length").parse::<usize>().ok();
    let data = if chunked {
        unchunk(&mut stream, body).await?
    } else {
        loop {
            if body.len() > MAX_BYTES {
                return blocked("page too large");
            }
            if length.is_some_and(|l| body.len() >= l) {
                break;
            }
            if more(&mut stream, &mut body).await? == 0 {
                if length.is_some() {
                    return blocked("the reply was cut short");
                }
                break;
            }
        }
        body.truncate(length.unwrap_or(usize::MAX));
        body
    };
    let data = match header("content-encoding").to_ascii_lowercase().as_str() {
        "" | "identity" => data,
        "gzip" => {
            let mut out = Vec::new();
            flate2::read::GzDecoder::new(data.as_slice())
                .take(MAX_BYTES as u64 * 4)
                .read_to_end(&mut out)
                .map_err(|_| Blocked("broken compression".into()))?;
            out
        }
        _ => return blocked("unsupported encoding"),
    };
    Ok(Reply::Page(Page {
        url: String::new(),
        kind,
        charset,
        body: data,
    }))
}

async fn unchunk(
    stream: &mut (impl AsyncRead + Unpin),
    mut buf: Vec<u8>,
) -> Result<Vec<u8>, Blocked> {
    let cut = || Blocked("the reply was cut short".into());
    let mut out = Vec::new();
    let mut at = 0;
    loop {
        let end = loop {
            if let Some(i) = buf[at..].windows(2).position(|w| w == b"\r\n") {
                break at + i;
            }
            if buf.len() - at > 1024 || more(stream, &mut buf).await? == 0 {
                return Err(cut());
            }
        };
        let size = std::str::from_utf8(&buf[at..end])
            .ok()
            .and_then(|l| usize::from_str_radix(l.split(';').next()?.trim(), 16).ok())
            .ok_or_else(cut)?;
        if size == 0 {
            return Ok(out);
        }
        if size > MAX_BYTES || out.len() + size > MAX_BYTES {
            return blocked("page too large");
        }
        while buf.len() < end + 2 + size + 2 {
            if more(stream, &mut buf).await? == 0 {
                return Err(cut());
            }
        }
        out.extend_from_slice(&buf[end + 2..end + 2 + size]);
        buf.drain(..end + 2 + size + 2);
        at = 0;
    }
}

#[cfg(test)]
mod flaw_tests {
    use super::*;

    #[test]
    fn the_outbound_log_keeps_sizes_and_not_words() {
        let dir = tempfile::tempdir().unwrap();
        let mut net = Net::new(dir.path().join("outbound.jsonl"));
        net.log_content = false;
        net.record("search", "http://127.0.0.1", "quartz falcon")
            .unwrap();
        let log = std::fs::read_to_string(&net.audit).unwrap();
        assert!(
            log.contains("\"sent_chars\":13") && !log.contains("quartz"),
            "{log}"
        );
        std::fs::write(&net.audit, vec![b'x'; MAX_LOG as usize + 1]).unwrap();
        net.record("search", "http://127.0.0.1", "again").unwrap();
        assert!(std::fs::metadata(&net.audit).unwrap().len() < 1000);
    }
}
