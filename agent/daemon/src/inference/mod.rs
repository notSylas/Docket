//! Where the native query path sends model requests, and the policy that keeps documents on this machine by default.
//!
//! Settings and their precedence are the Python worker's (`docket/inference/providers/provider.py`):
//! `DOCKET_INFERENCE_HOST`, else `OLLAMA_HOST`, else `DOCKET_KERNEL_MODEL_ADDR`, else `http://127.0.0.1:11434`.
//! What a kind of server says and is told is in `backend`; which models are asked, and how, in `models`.
//! `DOCKET_QUERY_MODEL_ADDR` (a loopback `ip:port`) overrides them for the native path only.
//!
//! - Loopback (`127.0.0.0/8`, `::1`, `localhost`) needs no setting. `localhost` is never looked up in DNS.
//! - Any other host needs `DOCKET_ALLOW_REMOTE_INFERENCE=true`: document text leaves this machine.
//! - A remote host must be `https`, with the certificate verified (built-in roots, or `SSL_CERT_FILE`). Plain `http`
//!   needs `DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE=true` as well, and never carries a token.
//! - No redirect is followed, no proxy is used, and no error or log line holds a token or a URL with credentials.

pub mod backend;
pub mod models;
mod transport;

#[cfg(test)]
mod tests;

pub(crate) use transport::{connected, refused_lately};
pub use transport::{http_status, Fault};

use std::net::IpAddr;
use std::path::PathBuf;
use std::sync::Arc;
use tokio_rustls::rustls::pki_types::{pem::PemObject, CertificateDer};
use tokio_rustls::rustls::{crypto::ring, ClientConfig, RootCertStore};

/// How long an embedding model is asked to stay loaded: `DOCKET_MODEL_KEEP_ALIVE`, else 10 minutes.
pub fn embed_keep_alive() -> String {
    std::env::var("DOCKET_MODEL_KEEP_ALIVE")
        .ok()
        .filter(|v| !v.trim().is_empty())
        .unwrap_or_else(|| "10m".into())
}

/// The context window used when `DOCKET_NUM_CTX` does not name one.
pub const DEFAULT_NUM_CTX: u32 = 8192;
/// The longest answer asked for when `DOCKET_NUM_PREDICT` does not name one.
pub const DEFAULT_NUM_PREDICT: u32 = 1024;

fn number(var: &impl Fn(&str) -> Option<String>, name: &str) -> Option<u32> {
    var(name).and_then(|v| v.trim().parse().ok())
}

/// `(num_ctx, num_predict)` of native model calls, as `var` sets them. A window too small to hold the instructions, or
/// no number at all, gives the default; an answer never takes more than half the window.
pub fn limits_from(var: impl Fn(&str) -> Option<String>) -> (u32, u32) {
    let ctx = number(&var, "DOCKET_NUM_CTX")
        .filter(|n| (2048..=1 << 20).contains(n))
        .unwrap_or(DEFAULT_NUM_CTX);
    let predict = number(&var, "DOCKET_NUM_PREDICT")
        .filter(|n| *n >= 128)
        .unwrap_or(DEFAULT_NUM_PREDICT)
        .min(ctx / 2);
    (ctx, predict)
}

/// [`limits_from`] this process.
pub fn limits() -> (u32, u32) {
    limits_from(|name| std::env::var(name).ok())
}

pub const ALLOW_REMOTE: &str = "DOCKET_ALLOW_REMOTE_INFERENCE";
pub const ALLOW_INSECURE_REMOTE: &str = "DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE";

/// Where the bearer token is read from, at each request. Never the token itself.
#[derive(Debug, Clone)]
enum Auth {
    None,
    Env(String),
    File(PathBuf),
}

/// A model server that the policy above has accepted.
#[derive(Debug, Clone)]
pub struct Endpoint {
    /// Name or address without brackets.
    host: String,
    port: u16,
    /// Path in front of `/api/...`, for a server behind a reverse proxy.
    prefix: String,
    tls: Option<Arc<ClientConfig>>,
    loopback: bool,
    auth: Auth,
    /// Tests only: where a made-up remote name is dialled, so that no name is looked up and nothing leaves.
    #[cfg(test)]
    dial: Option<std::net::SocketAddr>,
}

pub(crate) fn is_loopback_host(host: &str) -> bool {
    let name = host.to_ascii_lowercase();
    name == "localhost"
        || name.ends_with(".localhost")
        || name.parse::<IpAddr>().is_ok_and(|ip| ip.is_loopback())
}

/// The words pydantic reads as a boolean in the Python settings.
pub(crate) fn boolean(value: &str) -> Option<bool> {
    match value.trim().to_ascii_lowercase().as_str() {
        "1" | "true" | "yes" | "on" | "t" | "y" => Some(true),
        "0" | "false" | "no" | "off" | "f" | "n" => Some(false),
        _ => None,
    }
}

fn flag(var: &impl Fn(&str) -> Option<String>, name: &str) -> Result<bool, String> {
    match var(name) {
        None => Ok(false),
        Some(value) => boolean(&value).ok_or_else(|| format!("{name} must be true or false")),
    }
}

struct Url {
    https: bool,
    host: String,
    port: u16,
    prefix: String,
}

/// `host`, `host:port`, `http://host:port/` or `https://host/v1`. The messages never repeat the address: it may hold
/// a password. Without a scheme the port is Ollama's; with one it is the scheme's.
fn parse(raw: &str) -> Result<Url, String> {
    let raw = raw.trim();
    if raw.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return Err("The inference host must not contain whitespace".into());
    }
    if raw.contains(['?', '#']) {
        return Err("The inference host must not contain a query or fragment".into());
    }
    if raw.contains('@') {
        return Err("The inference host must not contain a user name or password; use DOCKET_INFERENCE_AUTH_ENV or DOCKET_INFERENCE_AUTH_FILE".into());
    }
    let (scheme, rest) = match raw.split_once("://") {
        Some((scheme, rest)) => (Some(scheme.to_ascii_lowercase()), rest),
        None => (None, raw),
    };
    let https = match scheme.as_deref() {
        None | Some("http") => false,
        Some("https") => true,
        Some(_) => return Err("The inference host must be an http or https address".into()),
    };
    let (authority, path) = match rest.find('/') {
        Some(at) => rest.split_at(at),
        None => (rest, ""),
    };
    let malformed = || "The inference host is malformed".to_string();
    let (host, port) = match authority.strip_prefix('[') {
        Some(v6) => {
            let (host, after) = v6.split_once(']').ok_or_else(malformed)?;
            host.parse::<std::net::Ipv6Addr>()
                .map_err(|_| malformed())?;
            match after {
                "" => (host, None),
                _ => (host, Some(after.strip_prefix(':').ok_or_else(malformed)?)),
            }
        }
        None => match authority.split_once(':') {
            Some((host, port)) => (host, Some(port)),
            None => (authority, None),
        },
    };
    let named = !host.is_empty()
        && host
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_' | ':'));
    if !named {
        return Err(malformed());
    }
    let port = match port {
        Some(p) => p
            .parse::<u16>()
            .ok()
            .filter(|p| *p > 0)
            .ok_or_else(malformed)?,
        None if scheme.is_none() => 11434,
        None if https => 443,
        None => 80,
    };
    let path = path.trim_end_matches('/');
    let prefix = path.strip_suffix("/v1").unwrap_or(path);
    Ok(Url {
        https,
        host: host.to_string(),
        port,
        prefix: prefix.to_string(),
    })
}

/// The base URL the Python provider would report (no trailing slash or `/v1`) and its host name. The same addresses are
/// refused as for a request.
pub(crate) fn normalized(raw: &str) -> Result<(String, String), String> {
    let url = parse(raw)?;
    let raw = raw.trim();
    let (scheme, rest) = raw.split_once("://").unwrap_or(("http", raw));
    let rest = rest.trim_end_matches('/');
    let rest = rest.strip_suffix("/v1").unwrap_or(rest);
    Ok((
        format!("{}://{rest}", scheme.to_ascii_lowercase()),
        url.host,
    ))
}

/// `SSL_CERT_FILE` replaces the built-in roots, as it does for the Python client. Nothing turns verification off.
fn tls_config(var: &impl Fn(&str) -> Option<String>) -> Result<Arc<ClientConfig>, String> {
    let mut roots = RootCertStore::empty();
    match var("SSL_CERT_FILE") {
        Some(path) => {
            let bad = || "SSL_CERT_FILE does not hold readable certificates".to_string();
            for cert in CertificateDer::pem_file_iter(path).map_err(|_| bad())? {
                roots.add(cert.map_err(|_| bad())?).map_err(|_| bad())?;
            }
            if roots.is_empty() {
                return Err(bad());
            }
        }
        None => roots.extend(webpki_roots::TLS_SERVER_ROOTS.iter().cloned()),
    }
    let config = ClientConfig::builder_with_provider(Arc::new(ring::default_provider()))
        .with_safe_default_protocol_versions()
        .map_err(|_| "TLS could not be set up")?
        .with_root_certificates(roots)
        .with_no_client_auth();
    Ok(Arc::new(config))
}

impl Endpoint {
    /// `var` yields only settings that are set and not blank.
    pub fn from_vars(var: &impl Fn(&str) -> Option<String>) -> Result<Self, String> {
        if let Some(addr) = var("DOCKET_QUERY_MODEL_ADDR") {
            let addr: std::net::SocketAddr = addr
                .trim()
                .parse()
                .map_err(|_| "DOCKET_QUERY_MODEL_ADDR must be an ip:port")?;
            if !addr.ip().is_loopback() {
                return Err(format!(
                    "DOCKET_QUERY_MODEL_ADDR must be a loopback address; name a remote server with DOCKET_INFERENCE_HOST and {ALLOW_REMOTE}"
                ));
            }
            return Ok(Self::local(addr));
        }
        let kind = var("DOCKET_INFERENCE_PROVIDER").map(|k| k.trim().to_ascii_lowercase());
        if kind.as_deref().is_some_and(|k| k != "ollama") {
            return Err("DOCKET_INFERENCE_PROVIDER: native questions support only ollama".into());
        }
        let raw = var("DOCKET_INFERENCE_HOST")
            .or_else(|| var("OLLAMA_HOST"))
            .or_else(|| var("DOCKET_KERNEL_MODEL_ADDR"))
            .unwrap_or_else(|| "http://127.0.0.1:11434".into());
        let url = parse(&raw)?;
        let auth = match (
            var("DOCKET_INFERENCE_AUTH_ENV"),
            var("DOCKET_INFERENCE_AUTH_FILE"),
        ) {
            (Some(_), Some(_)) => {
                return Err(
                    "Set only one of DOCKET_INFERENCE_AUTH_ENV and DOCKET_INFERENCE_AUTH_FILE"
                        .into(),
                )
            }
            (Some(name), None) => Auth::Env(name.trim().to_string()),
            (None, Some(path)) => {
                let path = path.trim();
                Auth::File(
                    match (
                        path.strip_prefix("~/"),
                        var(if cfg!(windows) { "USERPROFILE" } else { "HOME" }),
                    ) {
                        (Some(rest), Some(home)) => PathBuf::from(home).join(rest),
                        _ => PathBuf::from(path),
                    },
                )
            }
            (None, None) => Auth::None,
        };
        let loopback = is_loopback_host(&url.host);
        let allow_remote = flag(var, ALLOW_REMOTE)?;
        let allow_insecure = flag(var, ALLOW_INSECURE_REMOTE)?;
        if !loopback {
            let host = &url.host;
            if !allow_remote {
                return Err(format!(
                    "The inference host {host} is not this machine, and document text would leave it. Set {ALLOW_REMOTE}=true to allow that. No request was sent."
                ));
            }
            if !url.https {
                if !allow_insecure {
                    return Err(format!(
                        "The inference host {host} is remote and not https: document text would cross the network unencrypted. Use https, or set {ALLOW_INSECURE_REMOTE}=true. No request was sent."
                    ));
                }
                if !matches!(auth, Auth::None) {
                    return Err("A token is never sent to a remote host over plain http; use https. No request was sent.".into());
                }
            }
        }
        Ok(Self {
            tls: url.https.then(|| tls_config(var)).transpose()?,
            host: url.host,
            port: url.port,
            prefix: url.prefix,
            loopback,
            auth,
            #[cfg(test)]
            dial: None,
        })
    }

    /// A plain server on this machine at `addr`.
    pub(crate) fn local(addr: std::net::SocketAddr) -> Self {
        Self {
            host: addr.ip().to_string(),
            port: addr.port(),
            prefix: String::new(),
            tls: None,
            loopback: true,
            auth: Auth::None,
            #[cfg(test)]
            dial: None,
        }
    }

    pub fn is_loopback(&self) -> bool {
        self.loopback
    }

    /// The address to connect to, when nothing but a plain connection to this machine is needed.
    pub(crate) fn plain_loopback(&self) -> Option<std::net::SocketAddr> {
        if !self.loopback || self.tls.is_some() || !self.prefix.is_empty() {
            return None;
        }
        if !matches!(self.auth, Auth::None) {
            return None;
        }
        let ip = match self.host.parse::<IpAddr>() {
            Ok(ip) => ip,
            Err(_) => IpAddr::V4(std::net::Ipv4Addr::LOCALHOST),
        };
        Some((ip, self.port).into())
    }

    /// Internal capability-cache identity; never exposed in an API or log.
    pub(crate) fn description_key(&self) -> String {
        format!(
            "{}:{}:{}:{}:{:?}",
            self.tls.is_some(),
            self.host,
            self.port,
            self.prefix,
            self.auth
        )
    }

    /// `host:port`, without scheme, path or credentials.
    pub fn label(&self) -> String {
        if self.host.contains(':') {
            format!("[{}]:{}", self.host, self.port)
        } else {
            format!("{}:{}", self.host, self.port)
        }
    }

    /// What to tell the log when document text leaves this machine. `None` for a loopback server.
    pub fn leaves_machine(&self) -> Option<String> {
        (!self.loopback).then(|| {
            format!(
                "REMOTE INFERENCE ENABLED: documents, retrieved passages and questions leave this machine for {}{}",
                self.host,
                if self.tls.is_some() {
                    ""
                } else {
                    " UNENCRYPTED (plain http)"
                }
            )
        })
    }
}

#[cfg(test)]
mod limit_tests {
    use super::limits_from;

    #[test]
    fn the_window_and_answer_length_follow_the_settings_within_bounds() {
        let with = |ctx: &'static str, predict: &'static str| {
            limits_from(move |name| {
                Some(
                    if name == "DOCKET_NUM_CTX" {
                        ctx
                    } else {
                        predict
                    }
                    .to_string(),
                )
            })
        };
        assert_eq!(limits_from(|_| None), (8192, 1024));
        assert_eq!(with("32768", "4096"), (32768, 4096));
        assert_eq!(with("4096", "9000"), (4096, 2048));
        assert_eq!(with("12", "x"), (8192, 1024));
    }
}
