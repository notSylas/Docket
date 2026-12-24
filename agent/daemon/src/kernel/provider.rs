//! The boundary between the kernel and wherever mail comes from. A provider answers typed requests and nothing else: it
//! is never handed the user's sentence, calls no model and no tool, and has no way to write. The kernel builds a bounded
//! snapshot from it, and says what it did not look at.

use super::mail::{Account, Mailbox, Message};
use std::collections::BTreeMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MailError {
    NotConnected,
    Expired,
    Denied,
    RateLimited,
    Timeout,
    Unavailable,
    Malformed,
    NotFound,
    Cancelled,
}

impl MailError {
    pub fn say(self) -> &'static str {
        match self {
            Self::NotConnected => "no mail account is connected",
            Self::Expired => "the sign-in has expired; connect the account again",
            Self::Denied => "the account did not permit that",
            Self::RateLimited => "the mail service is limiting requests; try again shortly",
            Self::Timeout => "the mail service did not answer in time",
            Self::Unavailable => "the mail service could not be reached",
            Self::Malformed => "the mail service sent something I could not read",
            Self::NotFound => "that message is not there",
            Self::Cancelled => "cancelled",
        }
    }

    /// Failures after which nothing else from this provider should be tried or shown.
    fn fatal(self) -> bool {
        matches!(
            self,
            Self::NotConnected | Self::Expired | Self::Denied | Self::Cancelled
        )
    }
}

#[derive(Debug, Clone)]
pub struct Identity {
    /// The name evidence is filed under. It changes when the account behind it changes, and holds no colon.
    pub account: String,
    pub address: String,
    pub granted: bool,
}

/// Words the kernel chose. None means the most recent threads.
#[derive(Debug, Default, Clone)]
pub struct Query {
    pub words: Vec<String>,
}

pub struct Page {
    pub threads: Vec<String>,
    pub next: Option<String>,
}

pub struct Fetched {
    pub messages: Vec<Message>,
    /// Something in the thread was left out.
    pub truncated: bool,
}

pub trait MailProvider: Send + Sync {
    /// "simulated" or "gmail".
    fn kind(&self) -> &'static str;
    fn identities(&self) -> Result<Vec<Identity>, MailError>;
    /// Thread ids, newest first.
    fn search(
        &self,
        account: &str,
        query: &Query,
        page: Option<&str>,
        limit: usize,
        cancel: &AtomicBool,
    ) -> Result<Page, MailError>;
    fn thread(&self, account: &str, id: &str, cancel: &AtomicBool) -> Result<Fetched, MailError>;
    /// One message as it is now; `None` when it is gone.
    fn message(
        &self,
        account: &str,
        id: &str,
        cancel: &AtomicBool,
    ) -> Result<Option<Message>, MailError>;
}

#[derive(Debug, Clone, Copy)]
pub struct Limits {
    pub recent: usize,
    pub matching: usize,
    pub page: usize,
}

impl Limits {
    pub const LIVE: Self = Limits {
        recent: 25,
        matching: 10,
        page: 10,
    };
    pub const SIMULATED: Self = Limits {
        recent: 1000,
        matching: 0,
        page: 1000,
    };
}

fn pages(
    p: &dyn MailProvider,
    account: &str,
    query: &Query,
    want: usize,
    page: usize,
    cancel: &AtomicBool,
) -> Result<(Vec<String>, bool), MailError> {
    let mut out: Vec<String> = vec![];
    let mut token: Option<String> = None;
    loop {
        if cancel.load(Ordering::SeqCst) {
            return Err(MailError::Cancelled);
        }
        let got = p.search(
            account,
            query,
            token.as_deref(),
            page.min(want - out.len()),
            cancel,
        )?;
        out.extend(got.threads);
        token = got.next;
        if token.is_none() || out.len() >= want {
            let more = token.is_some() || out.len() > want;
            out.truncate(want);
            return Ok((out, more));
        }
    }
}

/// The most recent threads of each readable account, those matching `words`, and those the conversation already holds.
/// What was not reviewed is left on the mailbox, in words for the user.
pub fn snapshot(
    p: &dyn MailProvider,
    words: &[String],
    known: &[(String, String)],
    limits: Limits,
    cancel: &AtomicBool,
) -> Result<Mailbox, MailError> {
    let mut accounts = BTreeMap::new();
    let mut partial = vec![];
    for who in p.identities()? {
        let mut messages = vec![];
        if who.granted {
            let (mut ids, more) = pages(
                p,
                &who.account,
                &Query::default(),
                limits.recent,
                limits.page,
                cancel,
            )?;
            let recent = ids.len();
            if !words.is_empty() && limits.matching > 0 {
                let (found, more_found) = pages(
                    p,
                    &who.account,
                    &Query {
                        words: words.to_vec(),
                    },
                    limits.matching,
                    limits.page,
                    cancel,
                )?;
                ids.extend(
                    found
                        .into_iter()
                        .filter(|i| !ids.contains(i))
                        .collect::<Vec<_>>(),
                );
                if more_found {
                    partial.push("more threads match those words than I retrieved".to_string());
                }
            }
            for (account, id) in known {
                if *account == who.account && !ids.contains(id) {
                    ids.push(id.clone());
                }
            }
            if more {
                partial.push(format!("only the {recent} most recent threads and those found by searching were reviewed"));
            }
            let (mut failed, mut cut, mut why) = (0, false, None);
            for id in &ids {
                if cancel.load(Ordering::SeqCst) {
                    return Err(MailError::Cancelled);
                }
                match p.thread(&who.account, id, cancel) {
                    Ok(t) => {
                        cut |= t.truncated;
                        messages.extend(t.messages);
                    }
                    Err(e) if e.fatal() => return Err(e),
                    Err(MailError::NotFound) => {}
                    Err(e) => (failed, why) = (failed + 1, Some(e)),
                }
            }
            if let Some(e) = why {
                if messages.is_empty() {
                    return Err(e);
                }
                partial.push(format!(
                    "{failed} thread(s) could not be retrieved ({})",
                    e.say()
                ));
            }
            if cut {
                partial.push(
                    "some message content was too large or unreadable and was left out".to_string(),
                );
            }
        }
        accounts.insert(
            who.account,
            Account {
                address: who.address,
                granted: who.granted,
                messages,
            },
        );
    }
    let note = if partial.is_empty() {
        String::new()
    } else {
        format!("Note: this is not your whole mail: {}.", partial.join("; "))
    };
    Ok(Mailbox {
        accounts,
        live: p.kind() != "simulated",
        note,
    })
}

/// The simulated mailbox: a file, read afresh on every request so that a change in it is seen.
pub struct Simulated(pub PathBuf);

impl Simulated {
    fn load(&self) -> Result<Mailbox, MailError> {
        Mailbox::load(&self.0).map_err(|_| MailError::Unavailable)
    }
}

impl MailProvider for Simulated {
    fn kind(&self) -> &'static str {
        "simulated"
    }

    fn identities(&self) -> Result<Vec<Identity>, MailError> {
        Ok(self
            .load()?
            .accounts
            .into_iter()
            .map(|(account, a)| Identity {
                account,
                address: a.address,
                granted: a.granted,
            })
            .collect())
    }

    fn search(
        &self,
        account: &str,
        query: &Query,
        page: Option<&str>,
        limit: usize,
        _: &AtomicBool,
    ) -> Result<Page, MailError> {
        let mb = self.load()?;
        if !mb.accounts.get(account).is_some_and(|a| a.granted) {
            return Err(MailError::Denied);
        }
        let all: Vec<String> = mb
            .threads(Some(account))
            .into_iter()
            .filter(|t| {
                query.words.is_empty()
                    || t.messages.iter().any(|m| {
                        let text = format!("{} {} {}", m.subject, m.from, m.body).to_lowercase();
                        query.words.iter().any(|w| text.contains(&w.to_lowercase()))
                    })
            })
            .map(|t| t.messages[0].thread.clone())
            .collect();
        let from: usize = page.and_then(|p| p.parse().ok()).unwrap_or(0);
        let threads: Vec<String> = all.iter().skip(from).take(limit).cloned().collect();
        let next = (from + threads.len() < all.len()).then(|| (from + threads.len()).to_string());
        Ok(Page { threads, next })
    }

    fn thread(&self, account: &str, id: &str, _: &AtomicBool) -> Result<Fetched, MailError> {
        let mb = self.load()?;
        let a = mb
            .accounts
            .get(account)
            .filter(|a| a.granted)
            .ok_or(MailError::Denied)?;
        let messages: Vec<Message> = a
            .messages
            .iter()
            .filter(|m| m.thread == id)
            .cloned()
            .collect();
        if messages.is_empty() {
            return Err(MailError::NotFound);
        }
        Ok(Fetched {
            messages,
            truncated: false,
        })
    }

    fn message(
        &self,
        account: &str,
        id: &str,
        _: &AtomicBool,
    ) -> Result<Option<Message>, MailError> {
        Ok(self.load()?.message(account, id).cloned())
    }
}
