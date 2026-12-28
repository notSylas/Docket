//! Which mail the kernel reads: the simulated mailbox or a connected Gmail account. One at a time, chosen by the user.

use super::gmail::{Gmail, GmailConfig, SCOPE};
use super::provider::{Limits, MailError, MailProvider, Simulated};
use super::store::Evidence;
use super::{mail, Kernel};
use axum::extract::State;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

pub struct MailHub {
    simulated: Option<Arc<Simulated>>,
    gmail: Option<Arc<Gmail>>,
    /// Gmail is the selected provider. A successful sign-in selects it.
    live: Arc<AtomicBool>,
    /// Why the configured client file cannot be used.
    unusable: Option<String>,
}

impl MailHub {
    /// `library` names the saved sign-in, which is restored in the background.
    pub fn new(mailbox: Option<PathBuf>, gmail: Option<GmailConfig>, library: &Path) -> Self {
        let simulated = mailbox.map(|p| Arc::new(Simulated(p)));
        let unusable = gmail.as_ref().and_then(|c| c.unusable.clone());
        let gmail = gmail.filter(|c| c.unusable.is_none());
        let live = Arc::new(AtomicBool::new(simulated.is_none() && gmail.is_some()));
        let gmail = gmail.map(|c| Arc::new(Gmail::new(c, library, live.clone())));
        if let Some(g) = &gmail {
            g.restore();
        }
        MailHub {
            simulated,
            gmail,
            live,
            unusable,
        }
    }

    pub fn configured(&self) -> bool {
        self.simulated.is_some() || self.gmail.is_some()
    }

    fn live(&self) -> bool {
        self.live.load(Ordering::SeqCst)
    }

    /// Changes whenever the connected account does.
    pub fn epoch(&self) -> u64 {
        if self.live() {
            self.gmail.as_ref().map_or(0, |g| g.epoch())
        } else {
            0
        }
    }

    /// The selected provider. A selected but unconnected account is an error, never a quiet fall back to the other.
    pub fn active(&self) -> Result<(Arc<dyn MailProvider>, Limits, u64), MailError> {
        let epoch = self.epoch();
        if self.live() {
            let g = self
                .gmail
                .clone()
                .filter(|g| g.address().is_some())
                .ok_or(MailError::NotConnected)?;
            Ok((g, Limits::LIVE, epoch))
        } else {
            Ok((
                self.simulated.clone().ok_or(MailError::NotConnected)?,
                Limits::SIMULATED,
                epoch,
            ))
        }
    }

    /// The provider that holds this account's evidence, if it may still be read.
    fn holder(&self, account: &str) -> Option<Arc<dyn MailProvider>> {
        if account.contains('@') {
            self.gmail
                .clone()
                .filter(|g| g.address().as_deref() == Some(account))
                .map(|g| g as Arc<dyn MailProvider>)
        } else {
            self.simulated.clone().map(|s| s as Arc<dyn MailProvider>)
        }
    }

    /// Whether a message an answer rested on is still there and unchanged. `None`: it cannot be checked just now.
    pub async fn unchanged(&self, e: &Evidence) -> Option<bool> {
        let (account, print) = e.version_id.strip_prefix("mail:")?.split_once(':')?;
        let Some(p) = self.holder(account) else {
            return Some(false);
        };
        let (account, print, id) = (account.to_string(), print.to_string(), e.chunk_id.clone());
        tokio::task::spawn_blocking(move || {
            match p.message(&account, &id, &AtomicBool::new(false)) {
                Ok(m) => Some(m.is_some_and(|m| mail::fingerprint(&m) == print)),
                Err(MailError::NotConnected | MailError::Denied) => Some(false),
                Err(_) => None,
            }
        })
        .await
        .ok()
        .flatten()
    }

    /// Whether any of these threads holds a message the answer did not see.
    pub async fn newer(&self, keys: &[String], seen: &[String]) -> bool {
        let wanted: Vec<(Arc<dyn MailProvider>, String, String)> = keys
            .iter()
            .filter_map(|k| k.strip_prefix("mail:")?.split_once(':'))
            .filter_map(|(a, t)| Some((self.holder(a)?, a.to_string(), t.to_string())))
            .collect();
        let seen = seen.to_vec();
        tokio::task::spawn_blocking(move || {
            wanted.iter().any(|(p, a, t)| {
                p.thread(a, t, &AtomicBool::new(false))
                    .is_ok_and(|f| f.messages.iter().any(|m| !seen.contains(&m.id)))
            })
        })
        .await
        .unwrap_or(false)
    }

    /// How often the user has disconnected, so that work which spans a disconnect can be recognised.
    pub fn disconnects(&self) -> u64 {
        self.gmail.as_ref().map_or(0, |g| g.disconnects())
    }

    fn describe(&self) -> Value {
        let gmail = self.gmail.as_ref();
        let account = gmail.and_then(|g| g.address());
        let error = gmail
            .and_then(|g| g.last_error())
            .or_else(|| self.unusable.clone());
        let remembered = gmail.is_some_and(|g| g.remembered());
        let retention = if remembered {
            "The sign-in is kept in your desktop keyring until you disconnect."
        } else {
            "The sign-in is kept in memory only."
        };
        json!({
            "selected": if self.live() { "gmail" } else { "simulated" },
            "simulated": { "available": self.simulated.is_some() },
            "gmail": {
                "enabled": gmail.is_some(),
                "state": match gmail {
                    None => "disabled",
                    Some(g) if g.address().is_some() => "connected",
                    Some(g) if g.awaiting_consent() => "waiting_for_consent",
                    Some(_) => "not_connected",
                },
                "account": account,
                "error": error,
                "scope": SCOPE,
                "permission": "Read messages and settings. It cannot send, draft, change or delete.",
                "retention": format!("{retention} Answers drawn from mail are erased on disconnect and when the service restarts."),
            },
            "gmail_connection": {
                "configured": gmail.is_some(),
                "connected": account.is_some(),
                "connecting": account.is_none() && gmail.is_some_and(|g| g.awaiting_consent()),
                "restoring": account.is_none() && gmail.is_some_and(|g| g.restoring() && !g.awaiting_consent()),
                "account": account,
                "error": error,
                "remembered": remembered,
            },
        })
    }
}

fn fail(status: StatusCode, message: &str) -> Response {
    (status, Json(json!({"error": {"message": message}}))).into_response()
}

pub async fn status(State(k): State<Arc<Kernel>>) -> Response {
    Json(k.mail.describe()).into_response()
}

pub async fn select(State(k): State<Arc<Kernel>>, Json(req): Json<Value>) -> Response {
    let live = match req["provider"].as_str() {
        Some("gmail") if k.mail.gmail.is_some() => true,
        Some("simulated") if k.mail.simulated.is_some() => false,
        _ => {
            return fail(
                StatusCode::BAD_REQUEST,
                "that mail provider is not available",
            )
        }
    };
    k.mail.live.store(live, Ordering::SeqCst);
    k.store
        .journal("mail_selected", json!({"provider": req["provider"]}));
    Json(k.mail.describe()).into_response()
}

/// Gives the address to open in the system browser. Nothing is read until consent comes back.
pub async fn connect(State(k): State<Arc<Kernel>>) -> Response {
    let Some(g) = k.mail.gmail.clone() else {
        return fail(
            StatusCode::FORBIDDEN,
            "Gmail is not enabled in this installation",
        );
    };
    if g.address().is_some() {
        return fail(StatusCode::CONFLICT, "disconnect the current account first");
    }
    match g.connect() {
        Ok(url) => {
            k.store.journal("mail_connect_started", json!({}));
            Json(json!({"open": url})).into_response()
        }
        Err(e) => fail(StatusCode::INTERNAL_SERVER_ERROR, e.say()),
    }
}

/// Stops a sign-in open in the browser. It never disconnects an account or removes a saved sign-in.
pub async fn cancel(State(k): State<Arc<Kernel>>) -> Response {
    if k.mail.gmail.as_ref().is_some_and(|g| g.cancel_sign_in()) {
        k.store.journal("mail_connect_cancelled", json!({}));
    }
    Json(k.mail.describe()).into_response()
}

pub async fn disconnect(State(k): State<Arc<Kernel>>) -> Response {
    let Some(g) = k.mail.gmail.clone() else {
        return fail(
            StatusCode::FORBIDDEN,
            "Gmail is not enabled in this installation",
        );
    };
    let account = g.address();
    let done = tokio::task::spawn_blocking(move || g.disconnect()).await;
    // A cancelled sign-in disconnected nothing, so nothing is erased.
    if matches!(done, Ok(false)) {
        k.store.journal("mail_connect_cancelled", json!({}));
        return Json(k.mail.describe()).into_response();
    }
    let erased = k.store.erase_account(account.as_deref());
    k.store
        .journal("mail_disconnected", json!({"answers_erased": erased}));
    if done.is_err() {
        return fail(
            StatusCode::INTERNAL_SERVER_ERROR,
            "disconnecting did not finish",
        );
    }
    Json(k.mail.describe()).into_response()
}
