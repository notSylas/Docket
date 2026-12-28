//! Gmail, read only. Desktop OAuth (authorization code with PKCE, a loopback callback, consent in the system browser) and
//! the few GET calls the provider boundary needs. Endpoints are fixed; no other URL can be asked for. Tokens are never
//! logged, recorded or returned. Access tokens are held in memory only; the refresh token and the address may also be
//! kept in the desktop keyring, so that the account stays connected across restarts. Message content is untrusted text:
//! nothing in it is fetched, opened or run.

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
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

pub const SCOPE: &str = "https://www.googleapis.com/auth/gmail.readonly";
const UNCONFIRMED: &str =
    "Disconnected here, but Google did not confirm that access was withdrawn. Remove it under \
    myaccount.google.com/connections.";
const NOT_REMOVED: &str =
    "Disconnected here, but the saved sign-in could not be removed from your keyring. Docket will \
    not use it again.";
/// How long the keyring helper may take; an unlock prompt is answered by a person.
const KEYRING_WAIT: Duration = Duration::from_secs(60);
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
    /// The command that keeps the sign-in in the desktop keyring (`load`, `save` or `delete`, then the library folder).
    /// The token goes over its pipes only. `None`: the sign-in lasts as long as the service.
    pub keyring_cmd: Option<String>,
    /// Why the configured client file cannot be used. Gmail is then off.
    pub unusable: Option<String>,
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
            keyring_cmd: None,
            unusable: None,
        }
    }

    /// A client file that was named but cannot be used: nothing is asked of any server, and the reason is shown.
    pub fn broken(reason: String) -> Self {
        let mut cfg = Self::with(String::new(), None, "", "", "", "");
        cfg.unusable = Some(reason);
        cfg
    }

    /// The client file downloaded from Google Cloud for a "Desktop app" client. It stays outside the repository.
    pub fn from_client_file(path: &std::path::Path) -> Result<Self, String> {
        let text = std::fs::read_to_string(path)
            .map_err(|_| "the Gmail client file could not be read".to_string())?;
        let v: Value = serde_json::from_str(&text)
            .map_err(|_| "the Gmail client file is not JSON".to_string())?;
        let id = v["installed"]["client_id"]
            .as_str()
            .filter(|id| !id.is_empty())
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

    /// UI test builds only (`--features ui-test`): everything the service itself calls goes to a stand-in on this
    /// machine. The sign-in address stays Google's, so the window's own check of it is exercised.
    #[cfg(feature = "ui-test")]
    pub fn stand_in(&mut self, base: &str) {
        if let Ok(local) = Self::local(base) {
            (self.token_url, self.revoke_url, self.api) =
                (local.token_url, local.revoke_url, local.api);
        }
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

/// What the keyring keeps for one library.
struct Saved {
    refresh: String,
    account: String,
}

enum Restore {
    Done,
    /// Google could not be asked; the saved sign-in is kept and tried again.
    Later,
}

pub struct Gmail {
    cfg: GmailConfig,
    /// The library folder, which names the keyring entry: another library does not pick the account up.
    library: PathBuf,
    /// Held while the session and the keyring entry change together. Taken before `session`.
    vault: Mutex<()>,
    remembered: AtomicBool,
    restoring: AtomicBool,
    /// Which provider the kernel reads; a successful sign-in chooses this one.
    selected: Arc<AtomicBool>,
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
    pub fn new(cfg: GmailConfig, library: &Path, selected: Arc<AtomicBool>) -> Self {
        let agent = ureq::Agent::config_builder()
            .timeout_global(Some(cfg.timeout))
            .http_status_as_error(false)
            .max_redirects(0)
            .proxy(None)
            .build()
            .into();
        Gmail {
            cfg,
            library: library.to_path_buf(),
            vault: Mutex::new(()),
            remembered: AtomicBool::new(false),
            restoring: AtomicBool::new(false),
            selected,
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

    /// A sign-in is open in the browser.
    pub fn awaiting_consent(&self) -> bool {
        lock(&self.pending).is_some()
    }

    /// A saved sign-in is being restored.
    pub fn restoring(&self) -> bool {
        self.restoring.load(Ordering::SeqCst)
    }

    /// Stop the sign-in that is open in the browser, if one is. The account, its saved sign-in and a restore of it are
    /// left as they are.
    pub fn cancel_sign_in(&self) -> bool {
        let Some(pending) = lock(&self.pending).take() else {
            return false;
        };
        pending.store(true, Ordering::SeqCst);
        *lock(&self.last_error) = None;
        true
    }

    /// Whether the keyring holds the sign-in.
    pub fn remembered(&self) -> bool {
        self.remembered.load(Ordering::SeqCst)
    }

    // ---- the saved sign-in ------------------------------------------------------------------------------------------

    /// One run of the keyring helper: its exit code and output. Its error output is dropped, so nothing it might say
    /// about the token reaches a log.
    fn keyring(&self, action: &str, input: Option<&[u8]>) -> Option<(i32, Vec<u8>)> {
        let mut words = self.cfg.keyring_cmd.as_deref()?.split_whitespace();
        let mut child = Command::new(words.next()?)
            .args(words)
            .arg(action)
            .arg(&self.library)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .ok()?;
        let fed = child
            .stdin
            .take()
            .is_some_and(|mut pipe| input.is_none_or(|bytes| pipe.write_all(bytes).is_ok()));
        let deadline = Instant::now() + KEYRING_WAIT;
        loop {
            match child.try_wait() {
                Ok(Some(status)) => {
                    let mut out = vec![];
                    child.stdout.take()?.take(8192).read_to_end(&mut out).ok()?;
                    return status.code().filter(|_| fed).map(|code| (code, out));
                }
                Ok(None) if Instant::now() < deadline => {
                    std::thread::sleep(Duration::from_millis(20))
                }
                _ => {
                    let _ = child.kill();
                    let _ = child.wait();
                    return None;
                }
            }
        }
    }

    /// Left when a disconnect could not delete the keyring entry, so that the entry is never used again. No secret.
    fn forgotten(&self) -> PathBuf {
        self.library.join("gmail.forgotten")
    }

    fn saved(&self) -> Option<Saved> {
        if self.forgotten().exists() {
            self.forget();
            return None;
        }
        let (0, out) = self.keyring("load", None)? else {
            return None;
        };
        let v: Value = serde_json::from_slice(&out).ok()?;
        Some(Saved {
            refresh: v["refresh_token"]
                .as_str()
                .filter(|t| !t.is_empty())?
                .into(),
            account: v["account"].as_str()?.into(),
        })
    }

    /// Keep the sign-in in the keyring. Where that is not possible it stays in memory only, and no older entry is left.
    fn remember(&self, refresh: &str, account: &str) {
        if self.cfg.keyring_cmd.is_none() {
            return;
        }
        let secret = serde_json::json!({"refresh_token": refresh, "account": account}).to_string();
        if matches!(self.keyring("save", Some(secret.as_bytes())), Some((0, _))) {
            let _ = std::fs::remove_file(self.forgotten());
            self.remembered.store(true, Ordering::SeqCst);
        } else {
            self.forget();
            self.remembered.store(false, Ordering::SeqCst);
        }
    }

    /// Delete the keyring entry. `false`: it may still be there, and is marked so that it is never used.
    fn forget(&self) -> bool {
        if self.cfg.keyring_cmd.is_none() {
            return true;
        }
        let _ = std::fs::create_dir_all(&self.library);
        let _ = super::vault::write_private(&self.forgotten(), b"");
        if matches!(self.keyring("delete", None), Some((0, _))) {
            let _ = std::fs::remove_file(self.forgotten());
            self.remembered.store(false, Ordering::SeqCst);
            true
        } else {
            false
        }
    }

    /// Connect again with the saved sign-in, in the background. Google is asked before anything is read: the token must
    /// still work, carry exactly the read-only permission and belong to the same account.
    pub fn restore(self: &Arc<Self>) {
        if self.cfg.keyring_cmd.is_none() {
            return;
        }
        self.restoring.store(true, Ordering::SeqCst);
        let me = self.clone();
        let start = self.epoch();
        std::thread::spawn(move || {
            me.restore_from(start);
            me.restoring.store(false, Ordering::SeqCst);
        });
    }

    /// Whether nothing has happened since the restore began: no sign-in and no disconnect.
    fn untouched(&self, start: u64) -> bool {
        self.epoch() == start && lock(&self.session).is_none()
    }

    fn restore_from(&self, start: u64) {
        let saved = {
            let _vault = lock(&self.vault);
            let Some(saved) = self.saved().filter(|_| self.untouched(start)) else {
                return;
            };
            self.remembered.store(true, Ordering::SeqCst);
            saved
        };
        let mut wait = Duration::from_secs(5);
        while matches!(self.try_restore(&saved, start), Restore::Later) {
            self.say_unless_signing_in("Gmail could not be reached. Docket will try again.");
            self.restoring.store(false, Ordering::SeqCst);
            let until = Instant::now() + wait;
            while Instant::now() < until {
                if !self.untouched(start) {
                    return;
                }
                std::thread::sleep(Duration::from_millis(200));
            }
            wait = (wait * 3).min(Duration::from_secs(300));
            self.restoring.store(true, Ordering::SeqCst);
        }
    }

    fn say_unless_signing_in(&self, what: &str) {
        if !self.awaiting_consent() {
            *lock(&self.last_error) = Some(what.into());
        }
    }

    /// The saved sign-in cannot be used: delete it and, where it still grants something, hand it back.
    fn discard(&self, saved: &Saved, start: u64, why: &str, hand_back: bool) -> Restore {
        {
            let _vault = lock(&self.vault);
            if !self.untouched(start) {
                return Restore::Done;
            }
            self.forget();
            self.say_unless_signing_in(why);
        }
        if hand_back {
            self.revoke(&saved.refresh);
        }
        Restore::Done
    }

    fn try_restore(&self, saved: &Saved, start: u64) -> Restore {
        let Ok((status, v)) = self.refresh(&saved.refresh) else {
            return Restore::Later;
        };
        let access = match (status, v["access_token"].as_str()) {
            (200, Some(a)) => a,
            (400 | 401, _) if v["error"] == "invalid_grant" => {
                let why = "The Gmail sign-in has expired or was withdrawn. Connect again.";
                return self.discard(saved, start, why, false);
            }
            // The client file may be at fault, so the sign-in is kept for one that works.
            (400 | 401, _) => {
                self.say_unless_signing_in("Google refused the saved sign-in. Connect again.");
                return Restore::Done;
            }
            _ => return Restore::Later,
        };
        if !read_only(&v) {
            let why = "The saved permission is not read-only mail access. Connect again.";
            return self.discard(saved, start, why, true);
        }
        let profile = match self.get_with(access, "/profile", &[]) {
            Ok((200, p)) => p,
            _ => return Restore::Later,
        };
        let address = profile["emailAddress"].as_str().map(str::to_lowercase);
        let Some(address) = address.filter(|a| *a == saved.account && self.expected(a)) else {
            let why = "The saved sign-in is for a different account. Connect again.";
            return self.discard(saved, start, why, true);
        };
        let _vault = lock(&self.vault);
        if !self.untouched(start) {
            return Restore::Done;
        }
        let refresh = v["refresh_token"].as_str().unwrap_or(&saved.refresh);
        if refresh != saved.refresh {
            self.remember(refresh, &address);
        }
        *lock(&self.last_error) = None;
        self.publish(Session {
            access: access.into(),
            refresh: Some(refresh.into()),
            expires: expiry(&v),
            address,
        });
        Restore::Done
    }

    fn publish(&self, session: Session) {
        *lock(&self.session) = Some(session);
        self.selected.store(true, Ordering::SeqCst);
        self.epoch.fetch_add(1, Ordering::SeqCst);
    }

    fn expected(&self, address: &str) -> bool {
        !address.contains(':')
            && self
                .cfg
                .expected_account
                .as_ref()
                .is_none_or(|a| a.eq_ignore_ascii_case(address))
    }

    fn refresh(&self, token: &str) -> Result<(u16, Value), MailError> {
        let mut fields = vec![
            ("client_id", self.cfg.client_id.as_str()),
            ("refresh_token", token),
            ("grant_type", "refresh_token"),
        ];
        if let Some(c) = &self.cfg.client_secret {
            fields.push(("client_secret", c));
        }
        self.form(&self.cfg.token_url, &fields)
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
        if !read_only(&v) {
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
        if !self.expected(&address) {
            give_back();
            return Err("a different account was signed in than the one expected".into());
        }
        {
            let _vault = lock(&self.vault);
            if !cancel.load(Ordering::SeqCst) {
                match &refresh {
                    Some(token) => self.remember(token, &address),
                    None => _ = self.forget(),
                }
                self.publish(Session {
                    access: access.into(),
                    expires: expiry(&v),
                    refresh,
                    address,
                });
                return Ok(());
            }
        }
        give_back();
        Err("sign-in was cancelled".into())
    }

    /// Whether the service confirmed that the grant is withdrawn.
    fn revoke(&self, token: &str) -> bool {
        self.form(&self.cfg.revoke_url, &[("token", token)])
            .is_ok_and(|(status, _)| status == 200)
    }

    /// Forget the account first, here and in the keyring, then ask the service to withdraw the grant. While a sign-in
    /// is open in the browser and no account is connected, this only cancels it: `false`, and nothing else is touched.
    pub fn disconnect(&self) -> bool {
        let pending = lock(&self.pending).take();
        if let Some(p) = &pending {
            p.store(true, Ordering::SeqCst);
        }
        let vault = lock(&self.vault);
        if pending.is_some() && lock(&self.session).is_none() {
            *lock(&self.last_error) = None;
            return false;
        }
        let held = lock(&self.session).take();
        self.disconnects.fetch_add(1, Ordering::SeqCst);
        self.epoch.fetch_add(1, Ordering::SeqCst);
        let was_remembered = self.remembered();
        let token = match held {
            Some(s) => Some(s.refresh.unwrap_or(s.access)),
            None => self.saved().map(|s| s.refresh),
        };
        let removed = self.forget();
        drop(vault);
        let unconfirmed = match &token {
            Some(t) => !self.revoke(t),
            // It could not be read back, so it cannot be handed back either.
            None => was_remembered && !removed,
        };
        let mut said = vec![];
        if !removed && (was_remembered || token.is_some()) {
            said.push(NOT_REMOVED);
        }
        if unconfirmed {
            said.push(UNCONFIRMED);
        }
        *lock(&self.last_error) = (!said.is_empty()).then(|| said.join(" "));
        true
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
        let old = s.refresh.clone().ok_or(MailError::Expired)?;
        let (status, v) = self.refresh(&old)?;
        match (status, v["access_token"].as_str()) {
            (200, Some(a)) => {
                let access = a.to_string();
                s.access = access.clone();
                s.expires = expiry(&v);
                let new = v["refresh_token"].as_str().filter(|t| *t != old);
                if let Some(t) = new {
                    s.refresh = Some(t.into());
                    drop(held);
                    let _vault = lock(&self.vault);
                    if self.address().as_deref() == Some(account) {
                        self.remember(t, account);
                    }
                }
                Ok(access)
            }
            (400 | 401, _) => {
                *held = None;
                self.epoch.fetch_add(1, Ordering::SeqCst);
                drop(held);
                if v["error"] == "invalid_grant" {
                    let _vault = lock(&self.vault);
                    if self.address().is_none() {
                        self.forget();
                    }
                }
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

/// Exactly the read-only mail permission, neither more nor less nor unsaid.
fn read_only(token: &Value) -> bool {
    token["scope"]
        .as_str()
        .is_some_and(|s| s.split_whitespace().eq([SCOPE]))
}

fn expiry(token: &Value) -> Instant {
    Instant::now() + Duration::from_secs(token["expires_in"].as_u64().unwrap_or(3000))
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
