//! Gmail, read only. Desktop OAuth (authorization code with PKCE, a loopback callback, consent in the system browser) and
//! the few GET calls the provider boundary needs. Endpoints are fixed; no other URL can be asked for. Tokens are held in
//! memory only and are never logged, recorded or returned. Message content is untrusted text: nothing in it is fetched,
//! opened or run.

use super::mail::{Attachment, Message};
use super::provider::{Fetched, Identity, MailError, MailProvider, Page, Query};
use base64::{
    engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD},
    Engine,
};
use ring::rand::{SecureRandom, SystemRandom};
use serde_json::Value;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

pub const SCOPE: &str = "https://www.googleapis.com/auth/gmail.readonly";
const UNCONFIRMED: &str =
    "Disconnected here, but Google did not confirm that access was withdrawn. Remove it under \
    myaccount.google.com/connections.";
const MAX_BODY_BYTES: u64 = 4 << 20;
const MAX_MESSAGES: usize = 50;
const MAX_TEXT: usize = 20_000;

#[derive(Clone)]
pub struct GmailConfig {
    pub client_id: String,
    pub client_secret: Option<String>,
    auth_url: String,
    token_url: String,
    revoke_url: String,
    api: String,
    /// When set, only this address may be connected.
    pub expected_account: Option<String>,
    pub timeout: Duration,
    /// How long the loopback callback waits for the browser.
    pub consent_wait: Duration,
}

/// The client secret is not printed, wherever this ends up.
impl std::fmt::Debug for GmailConfig {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("GmailConfig")
            .field("client_id", &self.client_id)
            .field("api", &self.api)
            .finish_non_exhaustive()
    }
}

impl GmailConfig {
    fn with(
        client_id: String,
        client_secret: Option<String>,
        auth: &str,
        token: &str,
        revoke: &str,
        api: &str,
    ) -> Self {
        GmailConfig {
            client_id,
            client_secret,
            auth_url: auth.into(),
            token_url: token.into(),
            revoke_url: revoke.into(),
            api: api.into(),
            expected_account: None,
            timeout: Duration::from_secs(10),
            consent_wait: Duration::from_secs(180),
        }
    }

    /// The client file downloaded from Google Cloud for a "Desktop app" client. It stays outside the repository.
    pub fn from_client_file(path: &std::path::Path) -> Result<Self, String> {
        let text = std::fs::read_to_string(path)
            .map_err(|_| "the Gmail client file could not be read".to_string())?;
        let v: Value = serde_json::from_str(&text)
            .map_err(|_| "the Gmail client file is not JSON".to_string())?;
        let id = v["installed"]["client_id"]
            .as_str()
            .ok_or("the Gmail client file is not a desktop-app client")?;
        Ok(Self::with(
            id.into(),
            v["installed"]["client_secret"].as_str().map(String::from),
            "https://accounts.google.com/o/oauth2/v2/auth",
            "https://oauth2.googleapis.com/token",
            "https://oauth2.googleapis.com/revoke",
            "https://gmail.googleapis.com/gmail/v1/users/me",
        ))
    }

    /// A stand-in server on this machine, for transport tests. Only a loopback base is accepted.
    pub fn local(base: &str) -> Result<Self, String> {
        if !base.starts_with("http://127.0.0.1:") {
            return Err("a test endpoint must be on 127.0.0.1".into());
        }
        Ok(Self::with(
            "test-client".into(),
            Some("test-secret".into()),
            &format!("{base}/auth"),
            &format!("{base}/token"),
            &format!("{base}/revoke"),
            &format!("{base}/gmail/v1/users/me"),
        ))
    }
}

struct Session {
    access: String,
    refresh: Option<String>,
    expires: Instant,
    address: String,
}

pub struct Gmail {
    cfg: GmailConfig,
    agent: ureq::Agent,
    session: Mutex<Option<Session>>,
    /// Bumped on every connect and disconnect, so that work started before cannot publish after.
    epoch: AtomicU64,
    disconnects: AtomicU64,
    pending: Mutex<Option<Arc<AtomicBool>>>,
    last_error: Mutex<Option<String>>,
}

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(PoisonError::into_inner)
}

fn encode(s: &str) -> String {
    s.bytes()
        .map(|b| {
            if b.is_ascii_alphanumeric() || b"-._~".contains(&b) {
                (b as char).to_string()
            } else {
                format!("%{b:02X}")
            }
        })
        .collect()
}

fn decode(s: &str) -> String {
    let b = s.as_bytes();
    let (mut out, mut i) = (vec![], 0);
    while i < b.len() {
        match b[i] {
            b'%' if i + 2 < b.len() => {
                match u8::from_str_radix(s.get(i + 1..i + 3).unwrap_or("zz"), 16) {
                    Ok(v) => (out.push(v), i += 3).1,
                    Err(_) => (out.push(b'%'), i += 1).1,
                }
            }
            b'+' => (out.push(b' '), i += 1).1,
            c => (out.push(c), i += 1).1,
        }
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn random_token() -> Result<String, MailError> {
    let mut bytes = [0u8; 32];
    SystemRandom::new()
        .fill(&mut bytes)
        .map_err(|_| MailError::Unavailable)?;
    Ok(URL_SAFE_NO_PAD.encode(bytes))
}

fn challenge(verifier: &str) -> String {
    URL_SAFE_NO_PAD.encode(ring::digest::digest(
        &ring::digest::SHA256,
        verifier.as_bytes(),
    ))
}

/// A thread or message id as the service issues them; anything else never reaches a URL.
fn valid_id(id: &str) -> bool {
    (1..=64).contains(&id.len())
        && id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}

impl Gmail {
    pub fn new(cfg: GmailConfig) -> Self {
        let agent = ureq::Agent::config_builder()
            .timeout_global(Some(cfg.timeout))
            .http_status_as_error(false)
            .max_redirects(0)
            .proxy(None)
            .build()
            .into();
        Gmail {
            cfg,
            agent,
            session: Mutex::new(None),
            epoch: AtomicU64::new(1),
            disconnects: AtomicU64::new(0),
            pending: Mutex::new(None),
            last_error: Mutex::new(None),
        }
    }

    pub fn address(&self) -> Option<String> {
        lock(&self.session).as_ref().map(|s| s.address.clone())
    }

    pub fn disconnects(&self) -> u64 {
        self.disconnects.load(Ordering::SeqCst)
    }

    pub fn epoch(&self) -> u64 {
        self.epoch.load(Ordering::SeqCst)
    }

    pub fn connecting(&self) -> bool {
        lock(&self.pending).is_some()
    }

    pub fn last_error(&self) -> Option<String> {
        lock(&self.last_error).clone()
    }

    fn form(&self, url: &str, fields: &[(&str, &str)]) -> Result<(u16, Value), MailError> {
        let got = self.agent.post(url).send_form(fields.iter().copied());
        Self::read(got)
    }

    fn read(
        got: Result<ureq::http::Response<ureq::Body>, ureq::Error>,
    ) -> Result<(u16, Value), MailError> {
        let mut r = got.map_err(|e| match e {
            ureq::Error::Timeout(_) => MailError::Timeout,
            _ => MailError::Unavailable,
        })?;
        let status = r.status().as_u16();
        let text = r
            .body_mut()
            .with_config()
            .limit(MAX_BODY_BYTES)
            .read_to_string()
            .map_err(|e| match e {
                ureq::Error::Timeout(_) => MailError::Timeout,
                _ => MailError::Malformed,
            })?;
        match serde_json::from_str(&text) {
            Ok(v) => Ok((status, v)),
            Err(_) if status == 200 && text.is_empty() => Ok((status, Value::Null)),
            Err(_) if status == 200 => Err(MailError::Malformed),
            Err(_) => Ok((status, Value::Null)),
        }
    }

    // ---- consent ----------------------------------------------------------------------------------------------------

    /// Listen on a loopback port and give back the address to open in the system browser. The exchange happens when the
    /// browser comes back; a second call replaces the first.
    pub fn connect(self: &Arc<Self>) -> Result<String, MailError> {
        let listener = TcpListener::bind("127.0.0.1:0").map_err(|_| MailError::Unavailable)?;
        listener
            .set_nonblocking(true)
            .map_err(|_| MailError::Unavailable)?;
        let redirect = format!(
            "http://127.0.0.1:{}",
            listener
                .local_addr()
                .map_err(|_| MailError::Unavailable)?
                .port()
        );
        let (state, verifier) = (random_token()?, random_token()?);
        let mut url = format!("{}?client_id={}&redirect_uri={}&response_type=code&scope={}&code_challenge={}&code_challenge_method=S256&state={}",
                              self.cfg.auth_url, encode(&self.cfg.client_id), encode(&redirect), encode(SCOPE), challenge(&verifier), state);
        if let Some(a) = &self.cfg.expected_account {
            url.push_str(&format!("&login_hint={}", encode(a)));
        }
        let cancel = Arc::new(AtomicBool::new(false));
        if let Some(older) = lock(&self.pending).replace(cancel.clone()) {
            older.store(true, Ordering::SeqCst);
        }
        *lock(&self.last_error) = None;
        let me = self.clone();
        std::thread::spawn(move || {
            let outcome = me
                .await_callback(&listener, &state, &cancel)
                .and_then(|code| me.exchange(&code, &verifier, &redirect, &cancel));
            let mut pending = lock(&me.pending);
            if pending.as_ref().is_some_and(|p| Arc::ptr_eq(p, &cancel)) {
                *pending = None;
                if let Err(e) = outcome {
                    *lock(&me.last_error) = Some(e);
                }
            }
        });
        Ok(url)
    }

    /// Only a request carrying this attempt's state is listened to.
    fn await_callback(
        &self,
        listener: &TcpListener,
        state: &str,
        cancel: &AtomicBool,
    ) -> Result<String, String> {
        let deadline = Instant::now() + self.cfg.consent_wait;
        let mut strays = 0;
        while Instant::now() < deadline && strays < 20 {
            if cancel.load(Ordering::SeqCst) {
                return Err("sign-in was cancelled".into());
            }
            let Ok((mut s, peer)) = listener.accept() else {
                std::thread::sleep(Duration::from_millis(50));
                continue;
            };
            if !peer.ip().is_loopback() {
                continue;
            }
            let query = request_query(&mut s);
            let field = |k: &str| {
                query
                    .split('&')
                    .find_map(|p| p.strip_prefix(k).and_then(|p| p.strip_prefix('=')))
                    .map(decode)
            };
            if field("state").as_deref() != Some(state) {
                strays += 1;
                reply(
                    &mut s,
                    "400 Bad Request",
                    "This is not the sign-in Docket is waiting for.",
                );
                continue;
            }
            if let Some(e) = field("error") {
                reply(
                    &mut s,
                    "200 OK",
                    "Access was not granted. You can close this window.",
                );
                return Err(if e == "access_denied" {
                    "access was not granted".into()
                } else {
                    "the sign-in failed".into()
                });
            }
            let Some(code) = field("code") else {
                strays += 1;
                reply(&mut s, "400 Bad Request", "The reply was incomplete.");
                continue;
            };
            reply(
                &mut s,
                "200 OK",
                "Docket has the reply. You can close this window and return to Docket.",
            );
            return Ok(code);
        }
        Err("no reply from the browser in time".into())
    }

    fn exchange(
        &self,
        code: &str,
        verifier: &str,
        redirect: &str,
        cancel: &AtomicBool,
    ) -> Result<(), String> {
        let mut fields = vec![
            ("client_id", self.cfg.client_id.as_str()),
            ("code", code),
            ("code_verifier", verifier),
            ("grant_type", "authorization_code"),
            ("redirect_uri", redirect),
        ];
        if let Some(s) = &self.cfg.client_secret {
            fields.push(("client_secret", s));
        }
        let (status, v) = self
            .form(&self.cfg.token_url, &fields)
            .map_err(|e| e.say().to_string())?;
        let (Some(access), 200) = (v["access_token"].as_str(), status) else {
            return Err("the sign-in code was refused".into());
        };
        let refresh = v["refresh_token"].as_str().map(String::from);
        let give_back = || {
            self.revoke(refresh.as_deref().unwrap_or(access));
        };
        // Exactly read-only mail: more than that is handed back, not kept.
        let scopes: Vec<&str> = v["scope"]
            .as_str()
            .unwrap_or("")
            .split_whitespace()
            .collect();
        if scopes != [SCOPE] {
            give_back();
            return Err("the permission granted was not read-only mail access".into());
        }
        let (status, profile) = self
            .get_with(access, "/profile", &[])
            .map_err(|e| e.say().to_string())?;
        let Some(address) = profile["emailAddress"]
            .as_str()
            .filter(|_| status == 200)
            .map(str::to_lowercase)
        else {
            give_back();
            return Err("the account could not be identified".into());
        };
        if address.contains(':')
            || self
                .cfg
                .expected_account
                .as_ref()
                .is_some_and(|a| !a.eq_ignore_ascii_case(&address))
        {
            give_back();
            return Err("a different account was signed in than the one expected".into());
        }
        if cancel.load(Ordering::SeqCst) {
            give_back();
            return Err("sign-in was cancelled".into());
        }
        let expires =
            Instant::now() + Duration::from_secs(v["expires_in"].as_u64().unwrap_or(3000));
        *lock(&self.session) = Some(Session {
            access: access.into(),
            refresh,
            expires,
            address,
        });
        self.epoch.fetch_add(1, Ordering::SeqCst);
        Ok(())
    }

    /// Whether the service confirmed that the grant is withdrawn.
    fn revoke(&self, token: &str) -> bool {
        self.form(&self.cfg.revoke_url, &[("token", token)])
            .is_ok_and(|(status, _)| status == 200)
    }

    /// Forget the account first, then ask the service to withdraw the grant.
    pub fn disconnect(&self) {
        if let Some(p) = lock(&self.pending).take() {
            p.store(true, Ordering::SeqCst);
        }
        let held = lock(&self.session).take();
        self.disconnects.fetch_add(1, Ordering::SeqCst);
        self.epoch.fetch_add(1, Ordering::SeqCst);
        if let Some(s) = held {
            let withdrawn = self.revoke(s.refresh.as_deref().unwrap_or(&s.access));
            *lock(&self.last_error) = (!withdrawn).then(|| UNCONFIRMED.to_string());
        }
    }

    // ---- calls ------------------------------------------------------------------------------------------------------

    fn get_with(
        &self,
        access: &str,
        path: &str,
        query: &[(&str, &str)],
    ) -> Result<(u16, Value), MailError> {
        let tail: Vec<String> = query
            .iter()
            .map(|(k, v)| format!("{k}={}", encode(v)))
            .collect();
        let url = format!(
            "{}{path}{}{}",
            self.cfg.api,
            if tail.is_empty() { "" } else { "?" },
            tail.join("&")
        );
        Self::read(
            self.agent
                .get(&url)
                .header("Authorization", &format!("Bearer {access}"))
                .call(),
        )
    }

    /// The access token for this account, refreshed when it has run out.
    fn access(&self, account: &str, force: bool) -> Result<String, MailError> {
        let mut held = lock(&self.session);
        let s = held.as_mut().ok_or(MailError::NotConnected)?;
        if s.address != account {
            return Err(MailError::NotConnected);
        }
        if !force && s.expires > Instant::now() + Duration::from_secs(30) {
            return Ok(s.access.clone());
        }
        let refresh = s.refresh.clone().ok_or(MailError::Expired)?;
        let mut fields = vec![
            ("client_id", self.cfg.client_id.as_str()),
            ("refresh_token", refresh.as_str()),
            ("grant_type", "refresh_token"),
        ];
        if let Some(c) = &self.cfg.client_secret {
            fields.push(("client_secret", c));
        }
        let (status, v) = self.form(&self.cfg.token_url, &fields)?;
        match (status, v["access_token"].as_str()) {
            (200, Some(a)) => {
                s.access = a.into();
                s.expires =
                    Instant::now() + Duration::from_secs(v["expires_in"].as_u64().unwrap_or(3000));
                Ok(s.access.clone())
            }
            (400 | 401, _) => {
                *held = None;
                self.epoch.fetch_add(1, Ordering::SeqCst);
                Err(MailError::Expired)
            }
            _ => Err(MailError::Unavailable),
        }
    }

    /// One GET for the connected account: one refresh on 401, one backed-off retry when limited or failing.
    fn get(
        &self,
        account: &str,
        path: &str,
        query: &[(&str, &str)],
        cancel: &AtomicBool,
    ) -> Result<Value, MailError> {
        let (mut refreshed, mut retried) = (false, false);
        let mut access = self.access(account, false)?;
        loop {
            if cancel.load(Ordering::SeqCst) {
                return Err(MailError::Cancelled);
            }
            let (status, v) = self.get_with(&access, path, query)?;
            let reason = v["error"]["errors"][0]["reason"].as_str().unwrap_or("");
            let failure = match status {
                200 => return Ok(v),
                401 if !refreshed => {
                    refreshed = true;
                    access = self.access(account, true)?;
                    continue;
                }
                401 => MailError::Expired,
                403 if reason.to_lowercase().contains("ratelimit")
                    || reason == "dailyLimitExceeded" =>
                {
                    MailError::RateLimited
                }
                403 => MailError::Denied,
                404 => MailError::NotFound,
                429 => MailError::RateLimited,
                500..=599 => MailError::Unavailable,
                _ => MailError::Malformed,
            };
            if !retried && matches!(failure, MailError::RateLimited | MailError::Unavailable) {
                retried = true;
                std::thread::sleep(Duration::from_secs(1));
                continue;
            }
            return Err(failure);
        }
    }
}

fn request_query(s: &mut TcpStream) -> String {
    let _ = s.set_nonblocking(false);
    let _ = s.set_read_timeout(Some(Duration::from_secs(5)));
    let mut buf = vec![0u8; 8192];
    let mut n = 0;
    while n < buf.len() && !buf[..n].windows(2).any(|w| w == b"\r\n") {
        match s.read(&mut buf[n..]) {
            Ok(0) | Err(_) => break,
            Ok(got) => n += got,
        }
    }
    let line = String::from_utf8_lossy(&buf[..n])
        .lines()
        .next()
        .unwrap_or("")
        .to_string();
    let target = line
        .strip_prefix("GET ")
        .and_then(|l| l.split(' ').next())
        .unwrap_or("");
    target.strip_prefix("/?").unwrap_or("").to_string()
}

fn reply(s: &mut TcpStream, status: &str, text: &str) {
    let body = format!("<!doctype html><meta charset=utf-8><title>Docket</title><p>{text}</p>");
    let _ = write!(s, "HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\nCache-Control: no-store\r\nReferrer-Policy: no-referrer\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len());
}

// ---- messages -------------------------------------------------------------------------------------------------------

/// `=?utf-8?B?…?=` and `Q` header words; anything else is left as it is.
fn header_text(raw: &str) -> String {
    let mut out = String::new();
    let mut rest = raw;
    while let Some(start) = rest.find("=?") {
        let after = &rest[start + 2..];
        let mut parts = after.splitn(3, '?');
        let (charset, kind, tail) = (parts.next(), parts.next(), parts.next());
        let decoded = match (charset, kind, tail.and_then(|t| t.split_once("?="))) {
            (Some(c), Some(k), Some((data, _))) if c.eq_ignore_ascii_case("utf-8") => match k {
                "B" | "b" => STANDARD.decode(data).ok(),
                "Q" | "q" => Some(
                    decode(&data.replace('_', " ").replace('+', "%2B").replace('=', "%"))
                        .into_bytes(),
                ),
                _ => None,
            }
            .map(|b| (String::from_utf8_lossy(&b).into_owned(), data.len())),
            _ => None,
        };
        match decoded {
            Some((text, len)) => {
                let before = &rest[..start];
                if !before.trim().is_empty() {
                    out.push_str(before);
                }
                out.push_str(&text);
                let used = start
                    + 2
                    + charset.map_or(0, str::len)
                    + 1
                    + kind.map_or(0, str::len)
                    + 1
                    + len
                    + 2;
                rest = &rest[used..];
            }
            None => {
                out.push_str(&rest[..start + 2]);
                rest = after;
            }
        }
    }
    out.push_str(rest);
    out
}

/// Readable text from HTML: tags, scripts and styles removed. Nothing it points at is loaded.
fn plain_from_html(html: &str) -> String {
    let lower = html.to_ascii_lowercase();
    let (mut out, mut i) = (String::new(), 0);
    while i < html.len() {
        if lower[i..].starts_with('<') {
            let skip = ["script", "style", "head"]
                .iter()
                .find(|t| lower[i + 1..].starts_with(**t));
            let end = match skip {
                Some(t) => lower[i..].find(&format!("</{t}")).map(|e| i + e),
                None => Some(i),
            };
            let Some(end) = end else { break };
            let tag = &lower[i + 1..];
            if ["br", "p", "/p", "div", "/div", "li", "tr"]
                .iter()
                .any(|t| tag.starts_with(*t))
            {
                out.push('\n');
            }
            i = lower[end..].find('>').map_or(html.len(), |e| end + e + 1);
        } else {
            let next = lower[i..].find('<').map_or(html.len(), |e| i + e);
            out.push_str(&html[i..next]);
            i = next;
        }
    }
    let out = out
        .replace("&nbsp;", " ")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&#39;", "'")
        .replace("&amp;", "&");
    out.lines()
        .map(str::trim)
        .filter(|l| !l.is_empty())
        .collect::<Vec<_>>()
        .join("\n")
}

/// The words this message adds: quoted history is dropped, so an earlier requirement is not read as a new one.
fn unquoted(text: &str) -> String {
    let mut out = vec![];
    for line in text.lines() {
        let t = line.trim();
        if (t.starts_with("On ") && t.ends_with("wrote:")) || t.starts_with("-----Original Message")
        {
            break;
        }
        if !t.starts_with('>') {
            out.push(line.trim_end());
        }
    }
    out.join("\n").trim().to_string()
}

#[derive(Default)]
struct Parts {
    plain: Vec<String>,
    html: Vec<String>,
    files: Vec<String>,
    cut: bool,
}

fn walk(part: &Value, out: &mut Parts, depth: usize) {
    if depth > 8 {
        out.cut = true;
        return;
    }
    if let Some(name) = part["filename"].as_str().filter(|n| !n.is_empty()) {
        out.files.push(header_text(name));
        return;
    }
    let mime = part["mimeType"].as_str().unwrap_or("").to_ascii_lowercase();
    if mime.starts_with("text/") {
        match part["body"]["data"]
            .as_str()
            .map(|d| URL_SAFE_NO_PAD.decode(d.trim_end_matches('=')))
        {
            Some(Ok(bytes)) => {
                let text = String::from_utf8_lossy(&bytes).into_owned();
                if mime == "text/html" {
                    out.html.push(text)
                } else {
                    out.plain.push(text)
                }
            }
            // Held apart from the message, or not decodable: said, not fetched.
            Some(Err(_)) => out.cut = true,
            None if part["body"]["attachmentId"].is_string() => out.cut = true,
            None => {}
        }
    }
    for p in part["parts"].as_array().into_iter().flatten() {
        walk(p, out, depth + 1);
    }
}

fn local_date(ms: i64) -> String {
    let secs = (ms / 1000) as libc::time_t;
    // SAFETY: localtime_r writes only into the zeroed struct passed to it.
    let tm = unsafe {
        let mut tm: libc::tm = std::mem::zeroed();
        libc::localtime_r(&secs, &mut tm);
        tm
    };
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}",
        tm.tm_year + 1900,
        tm.tm_mon + 1,
        tm.tm_mday,
        tm.tm_hour,
        tm.tm_min
    )
}

/// One API message, and whether anything in it was left out. `None` when a field it cannot do without is missing.
fn message(v: &Value) -> Option<(Message, bool)> {
    let (id, thread) = (v["id"].as_str()?, v["threadId"].as_str()?);
    let ms: i64 = v["internalDate"].as_str()?.parse().ok()?;
    if !valid_id(id) || !valid_id(thread) || !v["payload"].is_object() {
        return None;
    }
    let header = |name: &str| {
        v["payload"]["headers"]
            .as_array()
            .into_iter()
            .flatten()
            .find(|h| {
                h["name"]
                    .as_str()
                    .is_some_and(|n| n.eq_ignore_ascii_case(name))
            })
            .and_then(|h| h["value"].as_str())
            .map(header_text)
    };
    let mut parts = Parts::default();
    walk(&v["payload"], &mut parts, 0);
    let text = if parts.plain.is_empty() {
        plain_from_html(&parts.html.join("\n"))
    } else {
        parts.plain.join("\n")
    };
    let mut body = unquoted(&text.replace("\r\n", "\n"));
    let mut cut = parts.cut;
    if body.chars().count() > MAX_TEXT {
        body = body.chars().take(MAX_TEXT).collect();
        cut = true;
    }
    let list = header("List-Unsubscribe").is_some()
        || v["labelIds"]
            .as_array()
            .into_iter()
            .flatten()
            .any(|l| l == "CATEGORY_PROMOTIONS");
    let from = header("From")
        .unwrap_or_else(|| "(unknown sender)".into())
        .replace('"', "");
    Some((
        Message {
            id: id.into(),
            thread: thread.into(),
            from,
            date: local_date(ms),
            subject: header("Subject").unwrap_or_else(|| "(no subject)".into()),
            body,
            list,
            attachments: parts
                .files
                .into_iter()
                .map(|name| Attachment {
                    name,
                    text: String::new(),
                })
                .collect(),
        },
        cut,
    ))
}

impl MailProvider for Gmail {
    fn kind(&self) -> &'static str {
        "gmail"
    }

    fn identities(&self) -> Result<Vec<Identity>, MailError> {
        let address = self.address().ok_or(MailError::NotConnected)?;
        Ok(vec![Identity {
            account: address.clone(),
            address,
            granted: true,
        }])
    }

    fn search(
        &self,
        account: &str,
        query: &Query,
        page: Option<&str>,
        limit: usize,
        cancel: &AtomicBool,
    ) -> Result<Page, MailError> {
        let max = limit.clamp(1, 100).to_string();
        let words: Vec<String> = query
            .words
            .iter()
            .map(|w| {
                w.chars()
                    .filter(|c| c.is_alphanumeric())
                    .collect::<String>()
            })
            .filter(|w| w.len() > 1)
            .take(6)
            .collect();
        // Braces are the service's "any of these".
        let q = format!("{{{}}}", words.join(" "));
        let mut params = vec![("maxResults", max.as_str())];
        if !words.is_empty() {
            params.push(("q", q.as_str()));
        }
        if let Some(p) = page {
            params.push(("pageToken", p));
        }
        let v = self.get(account, "/threads", &params, cancel)?;
        let listed = match &v["threads"] {
            Value::Null => vec![],
            Value::Array(a) => a.clone(),
            _ => return Err(MailError::Malformed),
        };
        let threads = listed
            .iter()
            .map(|t| {
                t["id"]
                    .as_str()
                    .filter(|i| valid_id(i))
                    .map(String::from)
                    .ok_or(MailError::Malformed)
            })
            .collect::<Result<_, _>>()?;
        Ok(Page {
            threads,
            next: v["nextPageToken"].as_str().map(String::from),
        })
    }

    fn thread(&self, account: &str, id: &str, cancel: &AtomicBool) -> Result<Fetched, MailError> {
        if !valid_id(id) {
            return Err(MailError::NotFound);
        }
        let v = self.get(
            account,
            &format!("/threads/{id}"),
            &[("format", "full")],
            cancel,
        )?;
        let raw = v["messages"]
            .as_array()
            .filter(|a| !a.is_empty())
            .ok_or(MailError::Malformed)?;
        let skip = raw.len().saturating_sub(MAX_MESSAGES);
        let mut truncated = skip > 0;
        let mut messages = vec![];
        for m in &raw[skip..] {
            match message(m).filter(|(m, _)| m.thread == id) {
                Some((m, cut)) => {
                    truncated |= cut;
                    messages.push(m);
                }
                None => truncated = true,
            }
        }
        if messages.is_empty() {
            return Err(MailError::Malformed);
        }
        messages.sort_by(|a, b| a.date.cmp(&b.date));
        Ok(Fetched {
            messages,
            truncated,
        })
    }

    fn message(
        &self,
        account: &str,
        id: &str,
        cancel: &AtomicBool,
    ) -> Result<Option<Message>, MailError> {
        if !valid_id(id) {
            return Ok(None);
        }
        match self.get(
            account,
            &format!("/messages/{id}"),
            &[("format", "full")],
            cancel,
        ) {
            Ok(v) => message(&v)
                .map(|(m, _)| Some(m))
                .ok_or(MailError::Malformed),
            Err(MailError::NotFound) => Ok(None),
            Err(e) => Err(e),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pkce_follows_the_published_example() {
        // RFC 7636, appendix B.
        assert_eq!(
            challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"),
            "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
        );
        let (a, b) = (random_token().unwrap(), random_token().unwrap());
        assert!(a != b && a.len() == 43);
    }

    #[test]
    fn text_is_taken_from_the_message_and_nothing_in_it_is_followed() {
        assert_eq!(plain_from_html("<style>p{x}</style><p>Ship by <b>Friday</b></p><script>steal()</script><img src=http://x/y>"), "Ship by Friday");
        assert_eq!(
            unquoted(
                "Move it to Tuesday.\n> Deploy Thursday.\nOn Mon, Dana wrote:\nDeploy Thursday."
            ),
            "Move it to Tuesday."
        );
        assert_eq!(header_text("=?UTF-8?B?UmVsZWFzZQ==?= plan"), "Release plan");
        assert_eq!(header_text("=?utf-8?Q?Caf=C3=A9_menu?="), "Café menu");
        assert!(
            GmailConfig::local("http://example.com:80").is_err()
                && !valid_id("../x")
                && !valid_id("a?b")
        );
    }
}
