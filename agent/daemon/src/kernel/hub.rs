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
use std::path::PathBuf;
use std::sync::atomic::AtomicBool;
use std::sync::{Arc, Mutex, PoisonError};

pub struct MailHub {
    simulated: Option<Arc<Simulated>>,
    gmail: Option<Arc<Gmail>>,
    live: Mutex<bool>,
}

impl MailHub {
    pub fn new(mailbox: Option<PathBuf>, gmail: Option<GmailConfig>) -> Self {
        let simulated = mailbox.map(|p| Arc::new(Simulated(p)));
        let gmail = gmail.map(|c| Arc::new(Gmail::new(c)));
        let live = Mutex::new(simulated.is_none() && gmail.is_some());
        MailHub {
            simulated,
            gmail,
            live,
        }
    }

    pub fn configured(&self) -> bool {
        self.simulated.is_some() || self.gmail.is_some()
    }

    fn live(&self) -> bool {
        *self.live.lock().unwrap_or_else(PoisonError::into_inner)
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
        json!({
            "selected": if self.live() { "gmail" } else { "simulated" },
            "simulated": { "available": self.simulated.is_some() },
            "gmail": {
                "enabled": gmail.is_some(),
                "state": match gmail {
                    None => "disabled",
                    Some(g) if g.address().is_some() => "connected",
                    Some(g) if g.connecting() => "waiting_for_consent",
                    Some(_) => "not_connected",
                },
                "account": account,
                "error": gmail.and_then(|g| g.last_error()),
                "scope": SCOPE,
                "permission": "Read messages and settings. It cannot send, draft, change or delete.",
                "retention": "The sign-in is kept in memory only. Answers drawn from mail are erased on disconnect and when the service restarts.",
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
    *k.mail.live.lock().unwrap_or_else(PoisonError::into_inner) = live;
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

pub async fn disconnect(State(k): State<Arc<Kernel>>) -> Response {
    let Some(g) = k.mail.gmail.clone() else {
        return fail(
            StatusCode::FORBIDDEN,
            "Gmail is not enabled in this installation",
        );
    };
    let account = g.address();
    let done = tokio::task::spawn_blocking(move || g.disconnect()).await;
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
