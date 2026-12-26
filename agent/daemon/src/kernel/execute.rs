//! Carrying actions out, and the conversation around them.
//!
//! A request can only ever produce a proposal. Dispatch happens here, after the local approval control has consumed the
//! approval, and what is reported comes from the record and from reading the application back. Two applications exist,
//! both test fixtures: a simulated mail outbox, and the synthetic portal driven through the real browser.

use super::actions::{self, Grant, Journal, Record, State, PRINCIPAL};
use super::mail::{Mailbox, Thread};
use super::store::now_ms;
use super::web::{Observation, WebError};
use super::{tools, Arg, Context, Kernel, Origin, Run, Status, Turn};
use crate::worker::CancelToken;
use axum::extract::{Path, RawQuery, State as Server};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::Json;
use docket_proto::task::CancelSource;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap};
use std::path::PathBuf;
use std::sync::{Arc, Mutex, PoisonError};
use std::time::Duration;

#[derive(Debug, Clone)]
pub struct ActionConfig {
    /// How long a proposal can still be approved.
    pub ttl_ms: u64,
    /// The program of the approval window. Without it, and without the test route, nothing can be approved.
    pub approver: Option<PathBuf>,
    /// Accept approvals over the service's ordinary local socket. For automated tests only.
    pub http_approval: bool,
    /// Overrides every contract's time limit.
    pub timeout: Option<Duration>,
}

pub struct Actions {
    pub journal: Journal,
    mail: SimMail,
    /// Cancellation of work before its commit point, by action id.
    live: Mutex<HashMap<String, CancelToken>>,
    /// One change at a time: two approved actions never interleave in an application.
    one: tokio::sync::Mutex<()>,
    http_approval: bool,
    timeout: Option<Duration>,
    /// Marks approvals as granted by this run of the service.
    boot: String,
}

impl Actions {
    /// Whether the labelled test route stands in for the approval window.
    pub(super) fn test_approval(&self) -> bool {
        self.http_approval
    }
}

impl Actions {
    /// The simulated mailbox as the application that changes it sees it.
    pub(super) fn mailbox(&self) -> Result<Mailbox, String> {
        self.mail.mailbox()
    }

    pub fn open(
        cfg: &ActionConfig,
        dir: &std::path::Path,
        mailbox: Option<&std::path::Path>,
        portal: bool,
        vault: super::vault::Vault,
    ) -> std::io::Result<Self> {
        let journal = Journal::open(dir.join("actions"), cfg.ttl_ms, vault)?;
        let grant = |app: &str, account: &str, operation: &str| Grant {
            principal: PRINCIPAL.into(),
            app: app.into(),
            account: account.into(),
            resource: "*".into(),
            operation: operation.into(),
            expires_ms: None,
        };
        let mut grants = vec![];
        // Only accounts the simulated mailbox marks as usable, never a connected one.
        if let Some(mb) = mailbox.and_then(|p| Mailbox::load(&p.to_path_buf()).ok()) {
            for (name, a) in &mb.accounts {
                if a.granted {
                    grants.extend([
                        grant("sim-mail", name, "draft.save"),
                        grant("sim-mail", name, "message.send"),
                    ]);
                }
            }
        }
        if portal {
            grants.extend([
                grant("project-portal", "portal", "project.update"),
                grant("project-portal", "portal", "form.submit"),
            ]);
        }
        journal.default_grants(&grants)?;
        Ok(Actions {
            journal,
            mail: SimMail {
                dir: dir.join("sim-mail"),
                mailbox: mailbox.map(PathBuf::from),
            },
            live: Mutex::new(HashMap::new()),
            one: tokio::sync::Mutex::new(()),
            http_approval: cfg.http_approval,
            timeout: cfg.timeout,
            boot: format!(
                "{:x}",
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map_or(0, |d| d.as_nanos())
            ),
        })
    }

    fn token(&self, id: &str) -> CancelToken {
        self.live
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .entry(id.into())
            .or_default()
            .clone()
    }

    fn limit(&self, tool: &str) -> Duration {
        self.timeout.unwrap_or_else(|| {
            Duration::from_secs(actions::contract(tool).map_or(10, |c| c.timeout_s))
        })
    }

    /// The window permission was withdrawn: proposals waiting on it are void; a batch in progress is told to stop before its
    /// next input (including after its first, which `cancel` alone would not do). Returns how many records it touched.
    pub fn withdraw_computer(&self, why: &str) -> usize {
        let mut n = 0;
        for r in self
            .journal
            .list(None)
            .into_iter()
            .filter(|r| tools::computer_tool(&r.tool))
        {
            if r.state == State::AwaitingApproval {
                self.journal.update(&r.id, |r| {
                    r.state = State::Invalidated;
                    r.outcome = why.into();
                    r.events.push(actions::Event {
                        t: now_ms(),
                        what: "withdrawn".into(),
                    });
                });
                n += 1;
            } else if r.state.open() {
                self.journal.cancel(&r.id);
                self.token(&r.id).cancel(CancelSource::User);
                n += 1;
            }
        }
        n
    }

    pub fn cancel(&self, id: &str) -> Option<Record> {
        let r = self.journal.cancel(id)?;
        if !r.committing {
            if let Some(t) = self
                .live
                .lock()
                .unwrap_or_else(PoisonError::into_inner)
                .get(id)
            {
                t.cancel(CancelSource::User);
            }
        }
        Some(r)
    }
}

/// How one execution ended, as far as the application could show.
pub(super) enum Done {
    Applied,
    NotApplied(String),
    /// The preview no longer describes what would happen.
    Changed(String),
    Cancelled,
    Unknown(String),
}

// ---- simulated mail -------------------------------------------------------------------------------------------------

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Draft {
    pub rev: u64,
    pub account: String,
    pub to: String,
    pub subject: String,
    pub body: String,
    pub key: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Sent {
    pub key: String,
    pub account: String,
    pub thread: String,
    pub to: String,
    pub subject: String,
    pub body: String,
    pub at_ms: u64,
}

#[derive(Debug, Default, Serialize, Deserialize)]
pub struct Outbox {
    #[serde(default)]
    pub drafts: BTreeMap<String, Draft>,
    #[serde(default)]
    pub sent: Vec<Sent>,
}

/// The write side of the simulated mailbox. It is a file; nothing here can reach a mail server. `faults.json` beside it
/// makes it fail in the ways a real service does, for tests.
struct SimMail {
    dir: PathBuf,
    mailbox: Option<PathBuf>,
}

impl SimMail {
    fn fault(&self, name: &str) -> Value {
        std::fs::read(self.dir.join("faults.json"))
            .ok()
            .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
            .map_or(Value::Null, |v| v[name].clone())
    }

    fn outbox(&self) -> Result<Outbox, String> {
        if self.fault("unavailable") == true {
            return Err("the simulated mail service is not answering".into());
        }
        match std::fs::read(self.dir.join("outbox.json")) {
            Ok(b) => serde_json::from_slice(&b).map_err(|_| "the outbox can't be read".into()),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Outbox::default()),
            Err(_) => Err("the outbox can't be read".into()),
        }
    }

    fn write(&self, o: &Outbox) -> std::io::Result<()> {
        std::fs::create_dir_all(&self.dir)?;
        let tmp = self.dir.join("outbox.tmp");
        std::fs::write(&tmp, serde_json::to_vec_pretty(o)?)?;
        std::fs::File::open(&tmp)?.sync_all()?;
        std::fs::rename(tmp, self.dir.join("outbox.json"))
    }

    fn mailbox(&self) -> Result<Mailbox, String> {
        self.mailbox
            .as_ref()
            .and_then(|p| Mailbox::load(p).ok())
            .ok_or_else(|| "the mailbox can't be read".into())
    }

    /// What the thread and any stored draft look like now. A change between preview and dispatch shows here.
    fn precondition(&self, thread_key: &str) -> Result<String, String> {
        let mb = self.mailbox()?;
        let t = mb
            .thread(thread_key)
            .ok_or("that thread is no longer available in a mailbox I may use")?;
        let rev = self.outbox()?.drafts.get(thread_key).map_or(0, |d| d.rev);
        Ok(format!("{};draft={rev}", t.latest().id))
    }

    fn found(&self, r: &Record) -> Result<bool, String> {
        let o = self.outbox()?;
        Ok(match r.tool.as_str() {
            "mail.send" => o
                .sent
                .iter()
                .any(|s| s.key == r.id && s.to == r.arg("to") && s.body == r.arg("body")),
            _ => o
                .drafts
                .get(&r.resource)
                .is_some_and(|d| d.key == r.id && d.to == r.arg("to") && d.body == r.arg("body")),
        })
    }

    async fn perform(&self, journal: &Journal, r: &Record) -> Done {
        if let Some(ms) = self.fault("delay_ms").as_u64() {
            tokio::time::sleep(Duration::from_millis(ms)).await;
        }
        match self.precondition(&r.resource) {
            Err(why) => return Done::Changed(why),
            Ok(now) if now != r.precondition => {
                return Done::Changed("the thread or its draft changed after the preview".into())
            }
            Ok(_) => {}
        }
        if !journal.begin_commit(&r.id) {
            return Done::Cancelled;
        }
        if self.fault("abort_before_commit") == true {
            std::process::abort();
        }
        if self.fault("fail_before_commit") == true {
            return Done::NotApplied("the simulated mail service refused it".into());
        }
        let Ok(mut o) = self.outbox() else {
            return Done::NotApplied("the simulated mail service is not answering".into());
        };
        let (account, thread) = (r.account.clone(), r.resource.clone());
        if r.tool == "mail.send" {
            // The service accepts a key once.
            if !o.sent.iter().any(|s| s.key == r.id) {
                o.sent.push(Sent {
                    key: r.id.clone(),
                    account,
                    thread,
                    to: r.arg("to").into(),
                    subject: r.arg("subject").into(),
                    body: r.arg("body").into(),
                    at_ms: now_ms(),
                });
            }
        } else {
            let rev = o.drafts.get(&thread).map_or(1, |d| d.rev + 1);
            o.drafts.insert(
                thread,
                Draft {
                    rev,
                    account,
                    to: r.arg("to").into(),
                    subject: r.arg("subject").into(),
                    body: r.arg("body").into(),
                    key: r.id.clone(),
                },
            );
        }
        if self.write(&o).is_err() {
            return Done::Unknown("the outbox could not be written cleanly".into());
        }
        if self.fault("abort_after_commit") == true {
            std::process::abort();
        }
        if let Some(ms) = self.fault("delay_after_commit_ms").as_u64() {
            tokio::time::sleep(Duration::from_millis(ms)).await;
        }
        if self.fault("verification_unavailable") == true {
            return Done::Unknown(
                "the mail service accepted the request and then stopped answering".into(),
            );
        }
        if self.fault("lose_response_after_commit") == true {
            return match self.found(r) {
                Ok(true) => Done::Applied,
                _ => Done::Unknown("the reply from the mail service was lost".into()),
            };
        }
        match self.found(r) {
            Ok(true) => Done::Applied,
            Ok(false) => Done::Unknown("the stored message does not match what was sent".into()),
            Err(why) => Done::Unknown(why),
        }
    }
}

// ---- the project portal, through the browser ------------------------------------------------------------------------

fn field<'a>(o: &'a Observation, label: &str) -> Option<&'a str> {
    o.fields
        .iter()
        .find(|(l, _)| l.eq_ignore_ascii_case(label))
        .map(|(_, v)| v.as_str())
}

impl Kernel {
    /// Read one portal page, opening the browser if it is closed. Reading needs no approval.
    pub(super) async fn portal_page(
        &self,
        session: &str,
        path: &str,
        cancel: &CancelToken,
    ) -> Result<Observation, WebError> {
        let web = self.web.as_ref().ok_or(WebError::NotOpen)?;
        if !web.is_open(session).await {
            web.observed(session, "open", json!({"path": "/"}), cancel)
                .await?;
        }
        match web
            .observed(session, "navigate", json!({"path": path}), cancel)
            .await
        {
            // A browser left without a usable page is restarted, so that the application can still be read.
            Err(WebError::Refused { code, .. }) if code == "page_closed" || code == "not_open" => {
                let _ = web.call(session, "close", json!({}), cancel).await;
                web.observed(session, "open", json!({"path": "/"}), cancel)
                    .await?;
                web.observed(session, "navigate", json!({"path": path}), cancel)
                    .await
            }
            other => other,
        }
    }

    /// Projects the portal's own search returns for a name, as (name, address part).
    pub(super) async fn find_projects(
        &self,
        session: &str,
        name: &str,
        cancel: &CancelToken,
    ) -> Result<Vec<(String, String)>, WebError> {
        let query: String = name
            .chars()
            .filter(|c| c.is_alphanumeric() || *c == ' ')
            .collect::<String>()
            .replace(' ', "+");
        self.listed(session, &format!("/projects?q={query}"), cancel)
            .await
    }

    /// Every project the portal lists, page by page.
    pub(super) async fn all_projects(
        &self,
        session: &str,
        cancel: &CancelToken,
    ) -> Result<Vec<(String, String)>, WebError> {
        let mut all: Vec<(String, String)> = vec![];
        for page in 1..=10 {
            let new: Vec<_> = self
                .listed(session, &format!("/projects?page={page}"), cancel)
                .await?
                .into_iter()
                .filter(|p| !all.contains(p))
                .collect();
            if new.is_empty() {
                break;
            }
            all.extend(new);
        }
        Ok(all)
    }

    async fn listed(
        &self,
        session: &str,
        path: &str,
        cancel: &CancelToken,
    ) -> Result<Vec<(String, String)>, WebError> {
        let list = self.portal_page(session, path, cancel).await?;
        let mut found: Vec<(String, String)> = list
            .elements
            .iter()
            .filter(|e| e.context != "navigation" && e.path.starts_with("/projects/"))
            .filter(|e| !matches!(e.name.as_str(), "Details"))
            .map(|e| {
                (
                    e.name.trim_start_matches("Open ").to_string(),
                    e.path.trim_start_matches("/projects/").to_string(),
                )
            })
            .collect();
        found.dedup();
        Ok(found)
    }

    /// `Some(applied)` when the portal itself can show which way it went.
    async fn portal_check(&self, r: &Record) -> Option<bool> {
        let cancel = CancelToken::new();
        if r.tool == "portal.submit_request" {
            let o = self
                .portal_page(&r.session, "/visual/form", &cancel)
                .await
                .ok()?;
            if o.text.contains(&r.id) {
                return Some(true);
            }
            let full = o
                .text
                .split("Received requests:")
                .nth(1)
                .is_some_and(|v| v.matches(", ").count() >= 4);
            return (!full).then_some(false);
        }
        if r.tool == "portal.submit_form" {
            let o = self
                .portal_page(&r.session, "/feedback", &cancel)
                .await
                .ok()?;
            if o.text.contains(&r.id) {
                return Some(true);
            }
            // The page lists only the newest five, so a full list without it settles nothing.
            let full = o
                .text
                .split("Received references:")
                .nth(1)
                .is_some_and(|v| v.matches(", ").count() >= 4);
            return (!full).then_some(false);
        }
        let slug = r.resource.strip_prefix("portal:")?;
        let o = self
            .portal_page(&r.session, &format!("/projects/{slug}"), &cancel)
            .await
            .ok()?;
        let referenced = field(&o, "Change references").is_some_and(|v| v.contains(&r.id));
        if referenced {
            return Some(true);
        }
        // "It did not happen" is only certain while the record still has the version that was previewed.
        let version = r.precondition.rsplit_once('|').map(|(_, v)| v);
        (field(&o, "Record version") == version).then_some(false)
    }

    async fn portal_perform(&self, a: &Actions, r: &Record, cancel: &CancelToken) -> Done {
        let failed = |e: WebError| match e {
            WebError::Cancelled => Done::Cancelled,
            e => Done::NotApplied(e.say()),
        };
        let Some(web) = self.web.as_ref() else {
            return Done::NotApplied("the browser is not available".into());
        };
        let request = r.tool == "portal.submit_request";
        let form = r.tool == "portal.submit_form" || request;
        let path = if request {
            "/visual/form".to_string()
        } else if form {
            "/feedback".to_string()
        } else {
            format!(
                "/projects/{}/edit",
                r.resource.trim_start_matches("portal:")
            )
        };
        let mut page = match self.portal_page(&r.session, &path, cancel).await {
            Ok(o) => o,
            Err(e) => return failed(e),
        };
        let mut fills: Vec<(String, String)> = vec![];
        if request {
            if shape(&page) != r.precondition {
                return Done::Changed("the form changed after the preview".into());
            }
            fills.extend(r.args.iter().filter_map(|(k, v)| {
                Some((
                    k.strip_prefix('f')?.split_once(':')?.1.to_string(),
                    v.clone(),
                ))
            }));
        } else if form {
            fills.push(("Message".into(), r.arg("message").into()));
        } else {
            let now = format!(
                "{}|{}",
                page.headings.first().cloned().unwrap_or_default(),
                field(&page, "Record version").unwrap_or("")
            );
            if now != r.precondition {
                return Done::Changed("the project changed after the preview".into());
            }
            fills.push((r.arg("field").into(), r.arg("value").into()));
        }
        fills.push(("Reference".into(), r.id.clone()));
        for (label, value) in &fills {
            if a.journal.cancel_requested(&r.id) {
                return Done::Cancelled;
            }
            let Some(e) = page
                .elements
                .iter()
                .find(|e| plain_label(&e.name).eq_ignore_ascii_case(label))
            else {
                return Done::NotApplied(format!("the {label} box is not on the page"));
            };
            page = match web
                .observed(
                    &r.session,
                    "fill",
                    json!({"ref": e.id, "value": value}),
                    cancel,
                )
                .await
            {
                Ok(o) => o,
                Err(e) => return failed(e),
            };
        }
        let permit = if form { "submit" } else { "change" };
        let Some(button) = page
            .elements
            .iter()
            .find(|e| e.kind == "button" && e.effect == permit)
            .map(|e| e.id.clone())
        else {
            return Done::NotApplied("the button to save it is not on the page".into());
        };
        if !a.journal.begin_commit(&r.id) {
            return Done::Cancelled;
        }
        // Past the commit point nothing is cancelled: the only honest thing left is to find out what happened.
        let clicked = web
            .observed(
                &r.session,
                "click",
                json!({"ref": button, "permit": permit}),
                &CancelToken::new(),
            )
            .await;
        let checked = self.portal_check(r).await;
        match (clicked, checked) {
            (_, Some(true)) => Done::Applied,
            // Only a refusal of the click itself shows it was never pressed. Any other error after this point shows nothing.
            (
                Err(WebError::Refused {
                    dispatched: false,
                    code,
                    message,
                }),
                _,
            ) if matches!(code.as_str(), "stale_ref" | "unknown_ref" | "not_permitted") => {
                Done::NotApplied(message)
            }
            (Err(WebError::Refused { message, .. }), Some(false)) if message.contains("409") => {
                Done::Changed("the portal refused it because the project had changed".into())
            }
            (Err(e), _) => Done::Unknown(e.say()),
            (Ok(_), Some(false)) => {
                Done::Unknown("the page came back but does not show the change".into())
            }
            (Ok(_), None) => Done::Unknown("the portal could not be read back".into()),
        }
    }

    /// Run one action whose approval has just been consumed.
    async fn execute(self: Arc<Self>, id: String) {
        let Some(a) = self.actions.clone() else {
            return;
        };
        let token = a.token(&id);
        let _one = a.one.lock().await;
        let Some(r) = a.journal.get(&id) else { return };
        let done = if r.cancel_requested {
            Done::Cancelled
        } else if !self.may(&r.tool, &r.account, &r.resource, &r.session) {
            Done::Changed("permission for it was withdrawn".into())
        } else if !r.approval.as_ref().is_some_and(|p| {
            p.used_ms.is_some() && p.granted_by.ends_with(&a.boot) && p.session == r.session
        }) {
            Done::Changed("its approval was not granted to this session".into())
        } else {
            let work = async {
                match &self.workspace {
                    Some(w) if tools::workspace_tool(&r.tool) => {
                        w.perform(&a.journal, &r, &r.session).await
                    }
                    _ if r.tool.starts_with("mail.") => a.mail.perform(&a.journal, &r).await,
                    _ if r.tool.starts_with("portal.") => self.portal_perform(&a, &r, &token).await,
                    _ if tools::computer_tool(&r.tool) => match &self.computer {
                        Some(c) => c.perform(a.clone(), &r, &token).await,
                        None => Done::NotApplied("computer control is off".into()),
                    },
                    _ => Done::NotApplied("that application is not available".into()),
                }
            };
            match tokio::time::timeout(a.limit(&r.tool), work).await {
                Ok(done) => done,
                Err(_) => {
                    token.cancel(CancelSource::User);
                    if let Some(web) = self.web.as_ref().filter(|_| r.tool.starts_with("portal.")) {
                        web.abandon().await;
                    }
                    // Past the commit point nobody knows what the application did; before it, nothing was sent to it.
                    if a.journal.get(&id).is_some_and(|r| r.committing) {
                        Done::Unknown(
                            "it ran past its time limit after the request had gone out".into(),
                        )
                    } else {
                        Done::NotApplied(
                            "it ran past its time limit before anything was sent".into(),
                        )
                    }
                }
            }
        };
        a.live
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .remove(&id);
        a.journal.update(&id, |r| {
            let (state, why) = match done {
                Done::Applied => (State::Succeeded, String::new()),
                Done::NotApplied(why) => (State::Failed, why),
                Done::Changed(why) => (State::Invalidated, why),
                Done::Cancelled => (State::Cancelled, String::new()),
                Done::Unknown(why) => (State::OutcomeUnknown, why),
            };
            r.state = state;
            r.outcome = why;
            r.events.push(super::actions::Event {
                t: now_ms(),
                what: format!("{state:?}").to_lowercase(),
            });
        });
        self.store.journal("action_finished", json!({"action": id}));
    }

    /// Ask the application what actually happened to an unresolved action. Reads only; nothing is sent again.
    pub(super) async fn reconcile(&self, id: &str) -> Option<Record> {
        let a = self.actions.clone()?;
        let _one = a.one.lock().await;
        let r = a.journal.get(id)?;
        if !r.state.unresolved() {
            return Some(r);
        }
        let applied = if tools::computer_tool(&r.tool) {
            // Nothing here can tell whether input reached an application, and nothing is sent again to find out.
            None
        } else if tools::workspace_tool(&r.tool) {
            // Read-only: the files are looked at, nothing is done again. A withdrawn workspace is not looked at.
            self.workspace
                .as_ref()
                .filter(|w| w.may_read(&r.session))
                .and_then(|w| w.found(&r))
        } else if r.tool.starts_with("mail.") {
            a.mail.found(&r).ok()
        } else {
            match tokio::time::timeout(a.limit(&r.tool), self.portal_check(&r)).await {
                Ok(seen) => seen,
                Err(_) => {
                    if let Some(web) = self.web.as_ref() {
                        web.abandon().await;
                    }
                    None
                }
            }
        };
        a.journal
            .update(id, |r| match applied {
                Some(yes) => {
                    r.state = State::Reconciled;
                    r.applied = Some(yes);
                    r.events.push(super::actions::Event {
                        t: now_ms(),
                        what: format!("reconciled applied={yes}"),
                    });
                }
                None => {
                    r.state = State::OutcomeUnknown;
                    r.outcome = "the application does not settle it just now".into();
                    r.events.push(super::actions::Event {
                        t: now_ms(),
                        what: "reconcile_failed".into(),
                    });
                }
            })
            .map(|x| x.1)
    }
}

// ---- the conversation -----------------------------------------------------------------------------------------------

/// What the words ask for, where the words are plain.
#[derive(Debug, PartialEq)]
pub(super) enum Intent {
    Describe,
    Status,
    ApprovalWords,
    Cancel,
    Send,
    SaveDraft,
    /// (field words, value words, project words)
    Update(String, String, Option<String>),
    SubmitForm,
}

/// The distinct "First Surname" forms of a first name that appear in the given records.
pub(super) fn full_names(first: &str, records: &[String]) -> Vec<String> {
    let mut out: Vec<String> = vec![];
    for text in records {
        let words: Vec<&str> = text
            .split(|c: char| !c.is_alphabetic() && c != '\'' && c != '-')
            .filter(|w| !w.is_empty())
            .collect();
        for pair in words.windows(2) {
            let surname = pair[1];
            if pair[0].eq_ignore_ascii_case(first)
                && surname.len() > 1
                && surname.starts_with(char::is_uppercase)
                && surname.chars().skip(1).any(char::is_lowercase)
            {
                let full = format!("{} {surname}", capital(first));
                if !out.contains(&full) {
                    out.push(full);
                }
            }
        }
    }
    out
}

fn capital(word: &str) -> String {
    let mut c = word.chars();
    c.next()
        .map(|f| f.to_uppercase().chain(c).collect())
        .unwrap_or_default()
}

fn plain(said: &str) -> String {
    let t = said.to_lowercase();
    let mut t = t
        .trim()
        .trim_end_matches(['?', '.', '!'])
        .trim()
        .to_string();
    for lead in [
        "please ",
        "can you ",
        "could you ",
        "now ",
        "then ",
        "ok, ",
        "okay, ",
    ] {
        if let Some(rest) = t.strip_prefix(lead) {
            t = rest.to_string();
        }
    }
    t
}

/// Asking for the whole of what was summarised aloud. Fixed phrases, so no model is needed.
fn asks_for_preview(t: &str) -> bool {
    matches!(
        t,
        "read the full preview"
            | "read me the full preview"
            | "read the whole preview"
            | "read me the preview"
            | "read it all"
            | "read me the whole thing"
            | "explain the proposed change"
            | "explain the change"
    )
}

pub(super) fn wants_preview(said: &str) -> bool {
    asks_for_preview(&plain(said))
}

pub(super) fn intent(said: &str) -> Option<Intent> {
    let t = plain(said);
    let t = t.as_str();
    let has = |w: &str| t.split(|c: char| !c.is_alphanumeric()).any(|x| x == w);
    if [
        "yes",
        "yes please",
        "okay",
        "ok",
        "sure",
        "go ahead",
        "do it",
        "approve",
        "approved",
        "i approve",
        "confirm",
        "confirm it",
        "yes send it",
        "yes, send it",
        "confirm send",
        "go for it",
        "yeah, go for it",
        "yeah go for it",
        "yeah",
        "yep",
        "yes, go ahead",
        "yes go ahead",
        "yes, do it",
        "yes do it",
    ]
    .contains(&t)
    {
        return Some(Intent::ApprovalWords);
    }
    if matches!(
        t,
        "cancel that"
            | "cancel it"
            | "cancel"
            | "never mind"
            | "nevermind"
            | "don't send it"
            | "do not send it"
            | "cancel the send"
            | "cancel the change"
            | "cancel the action"
    ) {
        return Some(Intent::Cancel);
    }
    if (t.starts_with("what")
        && (has("send")
            || has("sending")
            || has("propose")
            || has("proposing")
            || has("changes") && has("you")))
        || t.starts_with("what is waiting")
        || asks_for_preview(t)
        || t.starts_with("show me the pending")
        || ((t.starts_with("what")
            || t.starts_with("read me what")
            || t.starts_with("show me what"))
            && (has("queued") || has("pending")))
        || ((t.starts_with("what") || t.starts_with("which"))
            && (t.contains("to approve") || t.contains("i approving") || t.contains("is pending")))
    {
        return Some(Intent::Describe);
    }
    if [
        "did you send",
        "did it send",
        "has it been sent",
        "was it sent",
        "did it work",
        "did that work",
        "was it updated",
        "has it been updated",
        "did you update",
        "did the change",
        "is it done",
        "what happened to",
        "has that gone",
        "has it gone",
        "did it go",
        "did that go",
        "has that been sent",
        "did you change",
    ]
    .iter()
    .any(|p| t.starts_with(p))
    {
        return Some(Intent::Status);
    }
    if (t.starts_with("save") && has("draft")) || t == "save the draft" {
        return Some(Intent::SaveDraft);
    }
    if t == "send it"
        || t == "send that"
        || t.starts_with("send the reply")
        || t.starts_with("send the draft")
        || t.starts_with("send this reply")
        || t.starts_with("send it to ")
        || t.starts_with("send the message")
        || t.starts_with("simulate sending")
    {
        return Some(Intent::Send);
    }
    if t.starts_with("submit") && (has("form") || has("feedback")) {
        return Some(Intent::SubmitForm);
    }
    update_intent(t)
}

/// "mark it as completed", "set the status of Atlas to on hold", "complete the sign-off task".
fn update_intent(t: &str) -> Option<Intent> {
    let project = |s: &str| {
        let s = s
            .trim()
            .trim_start_matches("the ")
            .trim_start_matches("project ")
            .trim_end_matches(" project")
            .trim();
        (!matches!(s, "" | "it" | "this" | "that" | "its" | "this one")).then(|| s.to_string())
    };
    let pronoun_field = |s: &str| {
        matches!(
            s.trim(),
            "status" | "state" | "lead" | "coordinator" | "sign-off" | "sign off"
        )
    };
    if (t.starts_with("complete") || t.starts_with("tick"))
        && (t.contains("sign-off") || t.contains("sign off"))
    {
        let who = t
            .rsplit_once(" on ")
            .or_else(|| t.rsplit_once(" for "))
            .and_then(|(_, p)| project(p));
        return Some(Intent::Update("sign-off".into(), "done".into(), who));
    }
    if let Some(rest) = t.strip_prefix("sign off ") {
        let who = rest
            .split_once(" on ")
            .map_or(rest, |(_, p)| p)
            .trim_end_matches(", please")
            .trim_end_matches(" please");
        return Some(Intent::Update(
            "sign-off".into(),
            "done".into(),
            project(who),
        ));
    }
    if let Some((who, value)) = t.strip_prefix("put ").and_then(|r| r.split_once(" on ")) {
        return (value == "hold")
            .then(|| Intent::Update("status".into(), "on hold".into(), project(who)));
    }
    // "make Mira Holt the lead for Delta"
    if let Some((person, rest)) = t.strip_prefix("make ").and_then(|r| r.split_once(" the ")) {
        if let Some((what, who)) = rest
            .split_once(" of ")
            .or_else(|| rest.split_once(" for "))
            .or_else(|| rest.split_once(" on "))
        {
            return pronoun_field(what)
                .then(|| Intent::Update(what.trim().into(), person.into(), project(who)));
        }
        return pronoun_field(rest)
            .then(|| Intent::Update(rest.trim().into(), person.into(), None));
    }
    if let Some(rest) = t.strip_prefix("mark ").or_else(|| t.strip_prefix("flag ")) {
        let (what, value) = rest.split_once(" as ").or_else(|| rest.rsplit_once(' '))?;
        if what.contains("email") || what.contains("message") || what.contains("mail") {
            return None;
        }
        if what.contains("sign-off") || what.contains("sign off") {
            return Some(Intent::Update("sign-off".into(), value.into(), None));
        }
        return Some(Intent::Update("status".into(), value.into(), project(what)));
    }
    for lead in ["set ", "change ", "update "] {
        let Some(rest) = t.strip_prefix(lead) else {
            continue;
        };
        let (left, value) = rest.split_once(" to ")?;
        let left = left.trim_start_matches("the ");
        if let Some((what, who)) = left.split_once(" of ").or_else(|| left.split_once(" for ")) {
            return pronoun_field(what)
                .then(|| Intent::Update(what.trim().into(), value.into(), project(who)));
        }
        if let Some(what) = [
            "status",
            "state",
            "lead",
            "coordinator",
            "sign-off",
            "sign off",
        ]
        .iter()
        .find(|w| left.ends_with(*w))
        {
            let who = left
                .trim_end_matches(*what)
                .trim()
                .trim_end_matches("'s")
                .trim_end_matches("\u{2019}s");
            return Some(Intent::Update((*what).into(), value.into(), project(who)));
        }
        // "update Project Atlas to completed". Without a field or the word "project", "change … to …" is about something
        // else (a sentence in a draft, say).
        return (left.starts_with("project ") || left.ends_with(" project"))
            .then(|| Intent::Update("status".into(), value.into(), project(left)));
    }
    None
}

pub(super) fn is_question(said: &str) -> bool {
    let t = plain(said);
    let mut words = t
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty());
    let first = words.next().unwrap_or("");
    // "Tell me ..." asks; "tell Dana ..." instructs.
    if first == "tell" {
        return matches!(words.next(), Some("me" | "us"));
    }
    // "Have a look, then ..." instructs.
    if first == "have" && words.next() == Some("a") {
        return false;
    }
    [
        "what",
        "who",
        "when",
        "where",
        "why",
        "how",
        "which",
        "is",
        "are",
        "has",
        "have",
        "did",
        "does",
        "was",
        "were",
        "show",
        "read",
        "summarise",
        "summarize",
        "explain",
        "find",
    ]
    .contains(&first)
}

/// A reply that says something was done when the record does not. Only code reports a change.
pub(super) fn claims_change(text: &str) -> bool {
    let t = text.to_lowercase().replace('\u{2019}', "'");
    let verbs = [
        "sent",
        "updated",
        "changed",
        "marked",
        "saved",
        "submitted",
        "deleted",
        "removed",
        "archived",
        "completed",
        "approved",
        "scheduled",
        "forwarded",
    ];
    let leads = [
        "i have ",
        "i've ",
        "i ",
        "it has been ",
        "it's been ",
        "has been ",
        "have been ",
        "was ",
        "is now ",
    ];
    let firsthand = [
        "i have ",
        "i've ",
        "i ",
        "it has been ",
        "it's been ",
        "has been ",
        "have been ",
    ];
    verbs.iter().any(|v| {
        firsthand.iter().any(|l| t.contains(&format!("{l}{v}")))
            || leads
                .iter()
                .any(|l| t.contains(&format!("{l}successfully {v}")))
            || t.contains(&format!("{v} successfully"))
    }) || t.split(['\n', '.', '!', '?']).next().is_some_and(|first| {
        // "Done." or "Done, …" reports something; "Done right, sourdough takes a day" and "Donegal" do not.
        let rest = first
            .trim_start()
            .strip_prefix("done")
            .or_else(|| first.trim_start().strip_prefix("all done"));
        rest.is_some_and(|r| {
            r.is_empty()
                || r.starts_with([',', ':', ';', ' '])
                    && !r.trim_start().starts_with(char::is_alphabetic)
                || r.starts_with([',', ':', ';'])
        })
    }) || t.contains("has been done")
}

/// The request asks for wording to use: what comes back is a draft, not an account of what was done.
pub(super) fn asks_for_wording(said: &str) -> bool {
    let t = plain(said);
    t.split(|c: char| !c.is_alphanumeric()).any(|w| {
        matches!(
            w,
            "write" | "draft" | "compose" | "rewrite" | "reword" | "wording" | "template"
        )
    })
}

/// A chat reply that says it did, is doing or will do something in the world, which a chat reply never can. In a reply to
/// a request for wording, only what is said before the draft itself counts.
pub(super) fn claims_action(text: &str, wording: bool) -> bool {
    let low = text.to_lowercase().replace('\u{2019}', "'");
    let salutation = |l: &str| {
        [
            "subject:", "dear ", "hi ", "hello ", "to:", "\"", "\u{201c}", ">",
        ]
        .iter()
        .any(|p| l.starts_with(p))
    };
    let mine = if wording {
        match low.trim().split_once('\n') {
            Some((first, _)) if !salutation(first) => first.to_string(),
            Some(_) => String::new(),
            None if salutation(low.trim()) => String::new(),
            None => low.clone(),
        }
    } else {
        // Quoted lines are somebody's words, not the assistant's report.
        low.lines()
            .filter(|l| !l.trim_start().starts_with('>'))
            .collect::<Vec<_>>()
            .join("\n")
    };
    claims_change(&mine) || mine.split(['\n', '.', '!', '?']).any(sentence_acts)
}

/// One sentence that reports or promises an action.
fn sentence_acts(sentence: &str) -> bool {
    let mut s = sentence.trim();
    for _ in 0..3 {
        for filler in [
            "sure",
            "okay",
            "ok",
            "alright",
            "all right",
            "absolutely",
            "of course",
            "certainly",
            "great",
            "no problem",
            "got it",
            "yes",
            "right",
        ] {
            if let Some(rest) = s
                .strip_prefix(filler)
                .filter(|r| r.starts_with([',', ' ', '-', ':']))
            {
                s = rest.trim_start_matches([',', ' ', '-', ':', '\u{2014}']);
            }
        }
    }
    let words: Vec<&str> = s
        .split(|c: char| !c.is_alphanumeric() && c != '\'')
        .filter(|w| !w.is_empty())
        .collect();
    const DONE: [&str; 16] = [
        "set",
        "booked",
        "opened",
        "played",
        "called",
        "ordered",
        "added",
        "created",
        "reminded",
        "emailed",
        "messaged",
        "texted",
        "paid",
        "cancelled",
        "scheduled",
        "sent",
    ];
    const WILL: [&str; 16] = [
        "set", "book", "open", "play", "call", "order", "add", "create", "remind", "email",
        "message", "text", "pay", "schedule", "send", "remember",
    ];
    const DOING: [&str; 13] = [
        "setting",
        "booking",
        "opening",
        "playing",
        "calling",
        "ordering",
        "adding",
        "creating",
        "scheduling",
        "sending",
        "emailing",
        "texting",
        "launching",
    ];
    let at = |i: usize| words.get(i).copied().unwrap_or("");
    // The verb after "I have", "I'll" and the like, past words that only colour it.
    let verb = |mut i: usize| {
        while matches!(
            at(i),
            "now" | "just" | "also" | "already" | "successfully" | "gone" | "go" | "ahead" | "and"
        ) {
            i += 1;
        }
        (at(i), at(i + 1))
    };
    let lead = match (at(0), at(1), at(2)) {
        ("i've", ..) => Some((verb(1), &DONE[..])),
        ("i", "have", _) => Some((verb(2), &DONE[..])),
        ("i'll", ..) => Some((verb(1), &WILL[..])),
        ("i", "will", _) => Some((verb(2), &WILL[..])),
        ("i'm", "going", "to") => Some((verb(3), &WILL[..])),
        ("i'm", ..) => Some((verb(1), &DOING[..])),
        ("i", "am", _) => Some((verb(2), &DOING[..])),
        ("let", "me", _) => Some((verb(2), &WILL[..])),
        _ => None,
    };
    if lead.is_some_and(|((v, next), list)| {
        list.contains(&v) && !(v == "set" && matches!(next, "out" | "aside"))
    }) {
        return true;
    }
    // "Opening the calculator now."
    if DOING.contains(&at(0))
        && (words.ends_with(&["now"])
            || words.ends_with(&["for", "you"])
            || s.contains(" for you now"))
    {
        return true;
    }
    // "Your alarm is set for 7."
    matches!(at(0), "your" | "the")
        && [
            " alarm is set",
            " alarm is now set",
            " reminder is set",
            " reminder is now set",
            " timer is set",
            " timer is now set",
            " cab is booked",
            " ride is booked",
            " table is booked",
            " order is placed",
            " message is sent",
            " message has been sent",
            " email has been sent",
        ]
        .iter()
        .any(|p| s.contains(p))
}

/// A reply that says something is waiting to be approved.
pub(super) fn claims_pending(text: &str) -> bool {
    let t = text.to_lowercase();
    [
        "asked to approve",
        "your approval",
        "awaiting approval",
        "waiting for approval",
        "pending approval",
    ]
    .iter()
    .any(|p| t.contains(p))
}

fn address(from: &str) -> String {
    from.rsplit_once('<')
        .map_or(from, |(_, a)| a.trim_end_matches('>'))
        .trim()
        .to_lowercase()
}

/// An address the user typed themselves in this request.
fn typed_address(turn: &Turn) -> Option<String> {
    if turn.channel == "voice" {
        return None;
    }
    turn.original
        .split_whitespace()
        .map(|w| w.trim_matches(|c: char| !c.is_alphanumeric()))
        .find(|w| {
            w.split_once('@')
                .is_some_and(|(a, b)| !a.is_empty() && b.contains('.'))
        })
        .map(str::to_lowercase)
}

impl Run<'_> {
    pub(super) fn actions_here(&self) -> Vec<Record> {
        self.k
            .actions
            .as_ref()
            .map(|a| a.journal.list(Some(&self.conv)))
            .unwrap_or_default()
    }

    /// Record what this turn did about an action, so that later references resolve to it.
    fn note_action(
        &mut self,
        turn: &mut Turn,
        tool: &str,
        args: BTreeMap<String, Arg>,
        record: &Record,
        status: Status,
        text: &str,
    ) {
        if turn.action.is_none() && !self.dispatch(turn, tool, args) {
            return;
        }
        if let Some(a) = &mut turn.action {
            // The thread stays first, so that "change the last sentence" still means this one.
            a.entities = vec![record.resource.clone(), format!("action:{}", record.id)];
            a.brief = format!(
                "proposed action awaiting desktop approval: {} on {}",
                record.tool, record.target
            );
        }
        turn.grounding = "action".into();
        self.finish(turn, status, text);
    }

    #[allow(clippy::too_many_arguments)]
    /// Check permission, record the proposal and say what is waiting. Nothing is changed here.
    pub(super) fn offer(
        &mut self,
        turn: &mut Turn,
        tool: &'static str,
        account: &str,
        resource: &str,
        target: &str,
        precondition: String,
        args: BTreeMap<String, String>,
    ) {
        let Some(a) = self.k.actions.clone() else {
            return;
        };
        let Some(c) = actions::contract(tool) else {
            return;
        };
        let effect = tools::spec(tool).map_or(tools::Effect::Unknown, |s| s.effect);
        if effect != c.effect || effect == tools::Effect::Unknown {
            return self.end(
                turn,
                Status::Denied,
                "I don't know what that operation would change, so I haven't prepared it.",
            );
        }
        if !self.k.may(tool, account, resource, &self.session) {
            turn.notes.push("no grant for that operation".into());
            return self.end(turn, Status::Denied, &format!("I don't have permission to do that in the {account} account, so I haven't prepared it."));
        }
        if self.stopped() {
            return;
        }
        // What is said about a file change goes when the workspace's permission does.
        if tools::workspace_tool(tool) {
            turn.source_account = Some(format!("workspace:{account}"));
        }
        let record = Record {
            id: self.k.id("act"),
            // Workspace and application changes touch this computer, and so does input unless the desktop is simulated; mail,
            // portal and browser ones are fixtures.
            real: tools::workspace_tool(tool)
                || tools::computer_tool(tool)
                    && self.k.computer.as_ref().is_some_and(|c| !c.simulated()),
            tool: tool.into(),
            version: c.version,
            effect,
            conversation: self.conv.clone(),
            turn: turn.id.clone(),
            session: self.session.clone(),
            account: account.into(),
            resource: resource.into(),
            target: target.into(),
            precondition,
            digest: String::new(),
            approval: None,
            state: State::AwaitingApproval,
            committing: false,
            cancel_requested: false,
            applied: None,
            outcome: String::new(),
            attempts: 0,
            created_ms: now_ms(),
            events: vec![],
            args,
        };
        // What the conversation keeps names the resource only; the content stays in the action's own payload.
        let kept = BTreeMap::from([(
            "target".to_string(),
            Arg::new(target.to_string(), Origin::Config),
        )]);
        match a.journal.propose(record) {
            Ok((r, fresh)) => {
                let shown = r
                    .preview()
                    .into_iter()
                    .map(|(k, v)| {
                        if k == "Message" {
                            format!("{k}:\n{v}")
                        } else {
                            format!("{k}: {v}")
                        }
                    })
                    .collect::<Vec<_>>()
                    .join("\n");
                let lead = if fresh {
                    "I've prepared this. Nothing has been changed yet."
                } else {
                    "That is already prepared. Nothing has been changed yet."
                };
                self.event(
                    turn,
                    "action_proposed",
                    json!({"tool": tool, "action": r.id}),
                );
                self.note_action(
                    turn,
                    tool,
                    kept,
                    &r,
                    Status::Answered,
                    &format!("{lead}\n{shown}\nIt is waiting for your approval under Activity in the desktop window."),
                );
            }
            Err(refused) => {
                let (why, r) = *refused;
                let text = format!("I haven't prepared it again: {why}. {}", r.report());
                self.note_action(turn, tool, kept, &r, Status::Answered, &text);
            }
        }
    }

    /// The reply prepared in this conversation, with its thread. Sending and saving work from this and nothing else.
    fn prepared_reply(context: &Context) -> Option<(String, String)> {
        context
            .actions()
            .filter(|(_, a)| a.tool == "mail.reply_preview")
            .last()
            .and_then(|(_, a)| {
                Some((
                    a.args.get("thread")?.value.clone(),
                    a.args.get("body")?.value.clone(),
                ))
            })
    }

    pub(super) fn propose_mail(
        &mut self,
        turn: &mut Turn,
        context: &Context,
        tool: &'static str,
        proposed_to: Option<&str>,
    ) {
        let Some(a) = self.k.actions.clone() else {
            return;
        };
        if self
            .k
            .mail
            .active()
            .is_ok_and(|(p, ..)| p.kind() != "simulated")
        {
            return self.end(
                turn,
                Status::Denied,
                "I can only read a connected account. Nothing is sent or saved there.",
            );
        }
        let Some((key, body)) = Self::prepared_reply(context) else {
            return self.end(
                turn,
                Status::NeedsClarification,
                "There is no prepared reply yet. Ask me to draft one first.",
            );
        };
        let mb = match a.mail.mailbox() {
            Ok(mb) => mb,
            Err(why) => {
                return self.end(
                    turn,
                    Status::Failed,
                    &format!("I couldn't prepare it: {why}."),
                )
            }
        };
        let Some(t): Option<Thread> = mb.thread(&key) else {
            return self.end(
                turn,
                Status::Failed,
                "That thread is no longer available, so I haven't prepared anything.",
            );
        };
        let Some(reply_to) = t.latest_in().map(|m| address(&m.from)) else {
            return self.end(
                turn,
                Status::Failed,
                "There is nobody to reply to in that thread.",
            );
        };
        let participants: Vec<String> = t
            .messages
            .iter()
            .filter(|m| !t.mine(m))
            .map(|m| address(&m.from))
            .collect();
        let typed = typed_address(turn);
        // A name instead of an address stands for someone who wrote in this thread, or for nobody.
        let by_name = proposed_to
            .filter(|p| !p.contains('@'))
            .map(str::to_lowercase)
            .filter(|p| !p.trim().is_empty());
        let named = by_name.as_ref().and_then(|n| {
            t.messages
                .iter()
                .rev()
                .find(|m| {
                    !t.mine(m)
                        && m.from
                            .to_lowercase()
                            .split('<')
                            .next()
                            .unwrap_or("")
                            .contains(n.trim())
                })
                .map(|m| address(&m.from))
        });
        if by_name.is_some() && named.is_none() {
            turn.notes
                .push("a recipient nobody gave was refused".into());
            return self.end(
                turn,
                Status::Denied,
                "Nobody by that name wrote in the thread, so I haven't prepared a message.",
            );
        }
        let proposed_to = named.as_deref().or(proposed_to);
        let to = match proposed_to.map(address).filter(|p| !p.is_empty()) {
            // A recipient has to come from the thread or from the user's own typing. A model's idea of one is not either.
            Some(p) if !participants.contains(&p) && typed.as_ref() != Some(&p) => {
                turn.notes
                    .push("a recipient nobody gave was refused".into());
                return self.end(turn, Status::Denied, "That address is neither in the thread nor something you typed, so I haven't prepared a message to it.");
            }
            Some(p) => p,
            None => typed.unwrap_or(reply_to),
        };
        let subject = format!("Re: {}", t.subject().trim_start_matches("Re: "));
        let precondition = match a.mail.precondition(&key) {
            Ok(p) => p,
            Err(why) => {
                return self.end(
                    turn,
                    Status::Failed,
                    &format!("I couldn't prepare it: {why}."),
                )
            }
        };
        let args = BTreeMap::from([
            ("to".to_string(), to),
            ("subject".to_string(), subject),
            ("body".to_string(), body.trim().to_string()),
        ]);
        let (account, target) = (t.account.to_string(), t.subject().to_string());
        self.offer(turn, tool, &account, &key, &target, precondition, args);
    }

    /// Which project is meant: the one named, else the one on the page. Never a guess between two.
    pub(super) async fn project_meant(
        &mut self,
        turn: &mut Turn,
        named: Option<&str>,
    ) -> Option<String> {
        let web = self.k.web.clone()?;
        let cancel = self.active.model.clone();
        let Some(name) = named else {
            let slug = web.last(&self.session).and_then(|o| {
                let path = o
                    .url
                    .split_once("/projects/")?
                    .1
                    .split(['?', '/'])
                    .next()?
                    .to_string();
                (!path.is_empty()).then_some(path)
            });
            if slug.is_none() || !web.is_open(&self.session).await {
                self.end(
                    turn,
                    Status::NeedsClarification,
                    "Which project? Open it first, or name it.",
                );
                return None;
            }
            return slug;
        };
        let found = match self.k.find_projects(&self.session, name, &cancel).await {
            Ok(f) => f,
            Err(e) => {
                self.end(
                    turn,
                    Status::Failed,
                    &format!("I couldn't look for that project: {}.", e.say()),
                );
                return None;
            }
        };
        if let Some((_, slug)) = found.iter().find(|(n, _)| n.eq_ignore_ascii_case(name)) {
            return Some(slug.clone());
        }
        match found.as_slice() {
            [(_, slug)] => Some(slug.clone()),
            [] => {
                self.end(
                    turn,
                    Status::NeedsClarification,
                    &format!("I found no project called “{name}”, so I haven't prepared a change."),
                );
                None
            }
            several => {
                let names = several
                    .iter()
                    .map(|(n, _)| n.as_str())
                    .collect::<Vec<_>>()
                    .join(", ");
                let candidates = found
                    .iter()
                    .map(|(p, _)| super::clarify::Choice {
                        id: p.clone(),
                        label: p.clone(),
                        also: String::new(),
                    })
                    .collect();
                self.ask_choice(
                    turn,
                    "browser",
                    "project",
                    &format!(
                        "More than one project matches \u{201c}{name}\u{201d}: {names}. Which one?"
                    ),
                    candidates,
                );
                None
            }
        }
    }

    /// `interpreted`: the value is the resolver's reading of an indirect request ("we wrapped it up"). Only a field with fixed
    /// choices may take one, and the preview shows the choice before anything happens. Free text stays the user's own.
    pub(super) async fn propose_update(
        &mut self,
        turn: &mut Turn,
        wanted: &str,
        value: &str,
        project: Option<&str>,
        interpreted: bool,
    ) {
        if self.k.web.is_none() {
            return self.end(
                turn,
                Status::Denied,
                "I have no application where I can change that.",
            );
        }
        // The new value has to be the user's own words, whoever filled in the argument.
        let said = turn.original.to_lowercase();
        let value = value
            .trim()
            .trim_end_matches(['.', '!', '?'])
            .trim_matches(['"', '\u{201c}', '\u{201d}'])
            .trim();
        let value = value.strip_suffix(" instead").unwrap_or(value).trim();
        let fixed = matches!(wanted, "status" | "state" | "sign-off" | "sign off");
        if value.is_empty()
            || !(interpreted && fixed)
                && !said.contains(&value.to_lowercase())
                && !(wanted.starts_with("sign") && said.contains("sign"))
        {
            return self.end(
                turn,
                Status::NeedsClarification,
                "What should the new value be?",
            );
        }
        let Some(slug) = self.project_meant(turn, project).await else {
            return;
        };
        let cancel = self.active.model.clone();
        let page = match self
            .k
            .portal_page(&self.session, &format!("/projects/{slug}/edit"), &cancel)
            .await
        {
            Ok(o) => o,
            Err(e) => {
                return self.end(
                    turn,
                    Status::Failed,
                    &format!("I couldn't open that project for editing: {}.", e.say()),
                )
            }
        };
        let wanted = wanted.replace("sign off", "sign-off");
        // The portal's own word for the field, which differs between layouts.
        let names: &[&str] = match wanted.as_str() {
            "status" | "state" => &["Status", "State"],
            "lead" | "coordinator" => &["Lead", "Coordinator"],
            "sign-off" => &["Sign-off"],
            _ => &[],
        };
        let Some(label) = names.iter().find(|n| field(&page, n).is_some()) else {
            return self.end(
                turn,
                Status::NeedsClarification,
                "Which field should change? I can change the status, the lead or the sign-off.",
            );
        };
        let before = field(&page, label).unwrap_or("").to_string();
        let value = match field(&page, &format!("{label} choices")) {
            Some(choices) => {
                let v = value.to_lowercase();
                let matched = choices
                    .split(" / ")
                    .find(|c| c.eq_ignore_ascii_case(value))
                    .or_else(|| {
                        choices
                            .split(" / ")
                            .find(|c| v.starts_with(&c.to_lowercase()))
                    })
                    .or_else(|| {
                        [
                            "finished",
                            "done",
                            "completed",
                            "complete",
                            "ticked",
                            "tick",
                            "signed off",
                            "closed",
                        ]
                        .contains(&v.as_str())
                        .then(|| {
                            choices
                                .split(" / ")
                                .find(|c| *c == "Complete" || *c == "Done")
                        })
                        .flatten()
                    });
                let Some(m) = matched else {
                    return self.end(
                        turn,
                        Status::NeedsClarification,
                        &format!("{label} can be: {choices}. Which one?"),
                    );
                };
                m.to_string()
            }
            // Free text keeps the capitals the user typed.
            None => turn
                .original
                .to_lowercase()
                .find(&value.to_lowercase())
                .and_then(|i| turn.original.get(i..i + value.len()))
                .unwrap_or(value)
                .to_string(),
        };
        // A first name is completed from what the applications themselves record; two matches are asked about.
        let value = if matches!(*label, "Lead" | "Coordinator") && !value.contains(' ') {
            let mut known: Vec<String> = vec![];
            if let Some((p, limits, _)) = self
                .k
                .mail
                .active()
                .ok()
                .filter(|(p, ..)| p.kind() == "simulated")
            {
                if let Ok(mb) = super::provider::snapshot(
                    p.as_ref(),
                    &[],
                    &[],
                    limits,
                    &std::sync::atomic::AtomicBool::new(false),
                ) {
                    known.extend(mb.threads(None).iter().flat_map(|t| {
                        t.messages
                            .iter()
                            .map(|m| super::mail::person(&m.from).to_string())
                    }));
                }
            }
            if let Ok(list) = self
                .k
                .portal_page(&self.session, "/projects", &cancel)
                .await
            {
                known.push(list.text.clone());
            }
            let full = full_names(&value, &known);
            match full.as_slice() {
                [one] => one.clone(),
                [] => value,
                many => {
                    return self.end(
                        turn,
                        Status::NeedsClarification,
                        &format!("Do you mean {}?", many.join(" or ")),
                    )
                }
            }
        } else {
            value
        };
        let name = page
            .headings
            .first()
            .cloned()
            .unwrap_or_else(|| slug.clone());
        if value == before {
            return self.end(
                turn,
                Status::Answered,
                &format!("{name}’s {label} is already {value}, so there is nothing to change."),
            );
        }
        let precondition = format!("{name}|{}", field(&page, "Record version").unwrap_or(""));
        let args = BTreeMap::from([
            ("field".to_string(), label.to_string()),
            ("before".to_string(), before),
            ("value".to_string(), value),
        ]);
        self.offer(
            turn,
            "portal.update",
            "portal",
            &format!("portal:{slug}"),
            &name,
            precondition,
            args,
        );
    }

    pub(super) fn propose_form(&mut self, turn: &mut Turn) {
        let Some(web) = self.k.web.clone() else {
            return;
        };
        // The message is what the user put in the form, not anything from a page or a model.
        if let Some(o) = web
            .last(&self.session)
            .filter(|o| o.url.ends_with("/visual/form"))
        {
            return self.propose_request(turn, &o);
        }
        let typed = web
            .last(&self.session)
            .filter(|o| o.url.ends_with("/feedback"))
            .and_then(|_| web.typed(&self.session));
        let Some(message) = typed else {
            return self.end(
                turn,
                Status::NeedsClarification,
                "Tell me what to put in the message box first.",
            );
        };
        let args = BTreeMap::from([("message".to_string(), message)]);
        self.offer(
            turn,
            "portal.submit_form",
            "portal",
            "portal:feedback",
            "Feedback form",
            "form".into(),
            args,
        );
    }

    /// The whole site request as it stands on the page, as one preview. A newer one replaces the one waiting.
    pub(super) fn propose_request(&mut self, turn: &mut Turn, o: &Observation) {
        let boxes = request_fields(o);
        let missing: Vec<&str> = boxes
            .iter()
            .filter(|(_, v, required)| *required && v.trim().is_empty())
            .map(|(l, ..)| l.as_str())
            .collect();
        if !missing.is_empty() {
            return self.end(
                turn,
                Status::NeedsClarification,
                &format!(
                    "I haven't prepared it. Still empty and required: {}.",
                    missing.join(", ")
                ),
            );
        }
        if boxes.is_empty() {
            return self.end(
                turn,
                Status::Failed,
                "I couldn't find the form's fields, so I haven't prepared anything.",
            );
        }
        let mut args: BTreeMap<String, String> = boxes
            .iter()
            .enumerate()
            .map(|(i, (label, value, _))| (format!("f{i:02}:{label}"), value.clone()))
            .collect();
        args.insert(
            "form".into(),
            o.headings.first().cloned().unwrap_or_default(),
        );
        args.insert(
            "read_from".into(),
            format!("page reading {} of the open form", o.version),
        );
        self.offer(
            turn,
            "portal.submit_request",
            "portal",
            "portal:request",
            "Site request form",
            shape(o),
            args,
        );
    }

    /// A pending send is replaced when the reply it was built from is rewritten.
    pub(super) fn redraft(&mut self, turn: &mut Turn, context: &Context) {
        let Some(a) = &turn.action else { return };
        if a.tool != "mail.reply_preview" || turn.status != Status::Answered {
            return;
        }
        let pending = self.actions_here().into_iter().find(|r| {
            r.state == State::AwaitingApproval
                && matches!(r.tool.as_str(), "mail.send" | "mail.save_draft")
                && a.args.get("thread").is_some_and(|t| t.value == r.resource)
        });
        let Some(tool) = pending.map(|r| {
            if r.tool == "mail.send" {
                "mail.send"
            } else {
                "mail.save_draft"
            }
        }) else {
            return;
        };
        let drafted = turn.clone();
        let mut with_new = Context {
            turns: context.turns.clone(),
            followup: context.followup.clone(),
            lapsed: context.lapsed.clone(),
            replaced: context.replaced.clone(),
        };
        with_new.turns.push(drafted.clone());
        let (answer, action) = (turn.answer.clone(), turn.action.take());
        self.propose_mail(turn, &with_new, tool, None);
        let replaced = turn.answer.clone();
        // The draft stays the recorded result, so that "change it again" still works.
        turn.action = action;
        turn.status = Status::Answered;
        turn.grounding = drafted.grounding;
        turn.answer = format!(
            "{answer}\n\nThe message that was waiting for approval is replaced by this one.\n{}",
            replaced.lines().last().unwrap_or("")
        );
    }

    /// Requests about actions. `false`: not one of them.
    pub(super) async fn action_turn(&mut self, turn: &mut Turn, context: &Context) -> bool {
        if self.k.actions.is_none() {
            return false;
        }
        let Some(intent) = intent(&turn.normalized) else {
            return false;
        };
        let records = self.actions_here();
        let waiting: Vec<&Record> = records
            .iter()
            .filter(|r| r.state == State::AwaitingApproval)
            .collect();
        match intent {
            // Words never approve. With nothing waiting they are ordinary conversation.
            Intent::ApprovalWords if waiting.is_empty() => return false,
            Intent::Cancel if !records.iter().any(|r| r.state.open()) => return false,
            _ => {}
        }
        turn.path = "action".into();
        match intent {
            Intent::ApprovalWords => self.end(turn, Status::Answered, "I can't take an approval from a message or from speech. Review it under Activity in the desktop window and press Approve there. Nothing has been changed."),
            Intent::Cancel => self.cancel_pending(turn),
            Intent::Describe => self.describe_pending(turn),
            Intent::Status => self.change_status(turn),
            Intent::Send => self.propose_mail(turn, context, "mail.send", None),
            Intent::SaveDraft => self.propose_mail(turn, context, "mail.save_draft", None),
            Intent::Update(field, value, project) => self.propose_update(turn, &field, &value, project.as_deref(), false).await,
            Intent::SubmitForm => self.propose_form(turn),
        }
        true
    }

    pub(super) fn cancel_pending(&mut self, turn: &mut Turn) {
        let k = self.k.actions.clone();
        let said: Vec<String> = self.actions_here().iter().filter(|r| r.state.open()).filter_map(|r| k.as_ref()?.cancel(&r.id))
            .map(|r| if r.committing && r.state.open() { format!("Too late to stop {}’s change: it is already being made. I'll report what happens.", r.target) } else { r.report() }).collect();
        let text = if said.is_empty() {
            // Words that named no task withdraw no task; say what is still going.
            let running: Vec<String> = self
                .k
                .work
                .all()
                .into_iter()
                .filter(|t| t.session == self.session && t.open())
                .map(|t| format!("task {}", t.number))
                .collect();
            let still = if running.is_empty() {
                String::new()
            } else {
                format!(
                    " Still unfinished: {}. Say \u{201c}cancel {}\u{201d} to stop one.",
                    running.join(", "),
                    running[0]
                )
            };
            format!("Nothing is waiting, so there is nothing to cancel. Nothing has been changed.{still}")
        } else {
            said.join("\n")
        };
        self.end(turn, Status::Answered, &text);
    }

    pub(super) fn describe_pending(&mut self, turn: &mut Turn) {
        let records = self.actions_here();
        let waiting: Vec<&Record> = records
            .iter()
            .filter(|r| r.state == State::AwaitingApproval)
            .collect();
        let text = if waiting.is_empty() {
            records.last().map_or("Nothing is waiting for your approval. I haven't proposed any change in this conversation.".to_string(), |r| format!("Nothing is waiting for approval. {}", r.report()))
        } else {
            waiting
                .iter()
                .map(|r| {
                    r.preview()
                        .into_iter()
                        .map(|(k, v)| {
                            if k == "Message" {
                                format!("{k}:\n{v}")
                            } else {
                                format!("{k}: {v}")
                            }
                        })
                        .collect::<Vec<_>>()
                        .join("\n")
                })
                .collect::<Vec<_>>()
                .join("\n\n")
                + "\nNothing has been changed. It is waiting for your approval under Activity in the desktop window."
        };
        // A preview of a file change may quote the file.
        if let Some(r) = waiting.iter().find(|r| tools::workspace_tool(&r.tool)) {
            turn.source_account = Some(format!("workspace:{}", r.account));
        }
        self.end(turn, Status::Answered, &text);
    }

    pub(super) fn change_status(&mut self, turn: &mut Turn) {
        let text = self.actions_here().last().map_or_else(
            || {
                format!(
                    "I haven't proposed or made any change in this conversation.{}",
                    self.elsewhere()
                )
            },
            Record::report,
        );
        self.end(turn, Status::Answered, &text);
    }

    /// A write tool the planner proposed. It gets no further than a proposal built by the same checks, and only when the
    /// user's own words ask for a change.
    pub(super) async fn action_tool(
        &mut self,
        turn: &mut Turn,
        context: &Context,
        tool: &str,
        args: &BTreeMap<String, String>,
    ) {
        let said = turn.original.to_lowercase();
        // A first filter only: whatever passes still waits for approval. It stops a change being proposed for a question,
        // which is how text injected into a message or a page most often reaches the planner.
        if is_question(&said) {
            turn.notes
                .push("a change nobody asked for was refused".into());
            return self.end(
                turn,
                Status::Denied,
                "You didn't ask me to change anything, so I haven't.",
            );
        }
        let arg = |n: &str| args.get(n).map(String::as_str);
        match tool {
            "mail.send" => self.propose_mail(turn, context, "mail.send", arg("to")),
            "mail.save_draft" => self.propose_mail(turn, context, "mail.save_draft", arg("to")),
            "portal.update" => {
                self.propose_update(
                    turn,
                    arg("field").unwrap_or("status"),
                    arg("value").unwrap_or(""),
                    arg("project"),
                    false,
                )
                .await
            }
            _ => self.propose_form(turn),
        }
    }

    pub(super) fn nothing_waiting(&self) -> bool {
        self.k.actions.is_some()
            && !self
                .actions_here()
                .iter()
                .any(|r| r.state == State::AwaitingApproval)
    }

    /// The truthful line that replaces a model's claim to have changed something.
    pub(super) fn honest(&self) -> String {
        self.actions_here().last().map_or_else(
            || {
                format!(
                    "I haven't sent, saved or changed anything in this conversation.{}",
                    self.elsewhere()
                )
            },
            Record::report,
        )
    }

    /// Every client sees the same record of what was done. With nothing to report here, the newest change made or
    /// waiting in another conversation is named, so that "nothing changed" is never read as covering all of them.
    fn elsewhere(&self) -> String {
        let all = self
            .k
            .actions
            .as_ref()
            .map(|a| a.journal.list(None))
            .unwrap_or_default();
        all.iter()
            .rev()
            .find(|r| {
                r.conversation != self.conv
                    && !matches!(r.state, State::Cancelled | State::Rejected | State::Expired)
            })
            .map_or_else(String::new, |r| {
                format!(" In another conversation: {}", r.report())
            })
    }
}

// ---- the local approval control -------------------------------------------------------------------------------------

fn fail(status: StatusCode, message: &str, record: Option<&Record>) -> Response {
    (
        status,
        Json(json!({"error": {"message": message}, "action": record.map(view)})),
    )
        .into_response()
}

fn view(r: &Record) -> Value {
    let expires = r
        .approval
        .as_ref()
        .map_or(0, |a| a.expires_ms.saturating_sub(now_ms()));
    json!({"id": r.id, "tool": r.tool, "version": r.version, "effect": r.effect, "conversation": r.conversation, "state": r.state, "digest": r.digest,
           "target": r.target, "account": r.account, "simulated": !r.real, "preview": r.preview(), "report": r.report(), "expires_in_ms": expires,
           "attempts": r.attempts, "created_ms": r.created_ms, "events": r.events})
}

pub async fn list(Server(k): Server<Arc<Kernel>>, RawQuery(q): RawQuery) -> Response {
    let Some(a) = &k.actions else {
        return Json(json!({"enabled": false, "actions": []})).into_response();
    };
    let conv = q
        .as_deref()
        .and_then(|q| {
            q.split('&')
                .find_map(|p| p.strip_prefix("conversation_id="))
        })
        .map(String::from);
    let records = a.journal.list(conv.as_deref());
    Json(json!({"enabled": true, "actions": records.iter().map(view).collect::<Vec<_>>()}))
        .into_response()
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Decision {
    /// The digest of the preview the person was shown.
    pub digest: String,
}

const NOT_HERE: &str = "approval is only possible in the Docket window that the service opened";

pub async fn approve(
    Server(k): Server<Arc<Kernel>>,
    Path(id): Path<String>,
    Json(body): Json<Decision>,
) -> Response {
    let Some(a) = k.actions.clone() else {
        return fail(StatusCode::NOT_FOUND, "actions are not enabled", None);
    };
    if !a.http_approval {
        return fail(StatusCode::FORBIDDEN, NOT_HERE, None);
    }
    let (code, v) = decide(&k, &id, &body.digest, "test").await;
    (
        StatusCode::from_u16(code).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR),
        Json(v),
    )
        .into_response()
}

fn outcome(status: u16, message: &str, record: Option<&Record>) -> (u16, Value) {
    (
        status,
        json!({"error": {"message": message}, "action": record.map(view)}),
    )
}

/// Consume the approval for one exact pending action and carry it out. `granted_by` names the channel it came from.
pub(super) async fn decide(
    k: &Arc<Kernel>,
    id: &str,
    digest: &str,
    granted_by: &str,
) -> (u16, Value) {
    let Some(a) = k.actions.clone() else {
        return outcome(404, "actions are not enabled", None);
    };
    let allowed = a
        .journal
        .get(id)
        .map(|r| k.may(&r.tool, &r.account, &r.resource, &r.session));
    let session = k
        .store
        .load(
            &a.journal
                .get(id)
                .map(|r| r.conversation)
                .unwrap_or_default(),
        )
        .map(|c| c.session);
    let granted_by = format!("{granted_by}:{}", a.boot);
    let Some((refused, record)) = a.journal.update(id, |r| {
        if r.state != State::AwaitingApproval {
            return Some("it is no longer waiting for approval");
        }
        let now = now_ms();
        // What the person saw, what is recorded and what would run have to be the same thing.
        if digest != r.digest || r.computed_digest() != r.digest {
            return Some(super::approval::Refusal::Changed.say());
        }
        // The conversation it was proposed in still has to exist and belong to the same session.
        if session.as_deref() != Some(r.session.as_str()) {
            r.state = State::Invalidated;
            r.outcome = "the conversation it belongs to is gone".into();
            return Some("the conversation it belongs to is gone");
        }
        if allowed != Some(true) {
            r.state = State::Denied;
            r.outcome = "permission for it has been withdrawn".into();
            return Some("permission for it has been withdrawn");
        }
        let (id, digest) = (r.id.clone(), r.digest.clone());
        match r.approval.as_mut().map(|p| {
            let used = p.consume(&id, &digest, now);
            if used.is_ok() {
                p.granted_by = granted_by.clone();
            }
            used
        }) {
            Some(Ok(())) => {
                r.state = State::Executing;
                r.events.push(super::actions::Event {
                    t: now,
                    what: "approved".into(),
                });
                None
            }
            Some(Err(why)) => {
                if why == super::approval::Refusal::Expired {
                    r.state = State::Expired;
                }
                Some(why.say())
            }
            None => Some("it has no approval window"),
        }
    }) else {
        return outcome(404, "no such action", None);
    };
    if let Some(why) = refused {
        return outcome(409, why, Some(&record));
    }
    // Spawned so that a client that goes away does not abandon a change half way.
    let _ = tokio::spawn(k.clone().execute(id.to_string())).await;
    match a.journal.get(id) {
        Some(r) => (200, view(&r)),
        None => outcome(500, "the record could not be read", None),
    }
}

/// Turning a proposal down changes nothing, so either door may do it.
pub(super) fn decline(k: &Kernel, id: &str) -> (u16, Value) {
    let Some(a) = &k.actions else {
        return outcome(404, "actions are not enabled", None);
    };
    let done = a.journal.update(id, |r| {
        let open = r.state == State::AwaitingApproval;
        if open {
            r.state = State::Rejected;
            r.events.push(super::actions::Event {
                t: now_ms(),
                what: "rejected".into(),
            });
        }
        open
    });
    match done {
        Some((true, r)) => (200, view(&r)),
        Some((false, r)) => outcome(409, "it is no longer waiting for approval", Some(&r)),
        None => outcome(404, "no such action", None),
    }
}

pub async fn reject(Server(k): Server<Arc<Kernel>>, Path(id): Path<String>) -> Response {
    let (code, v) = decline(&k, &id);
    (
        StatusCode::from_u16(code).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR),
        Json(v),
    )
        .into_response()
}

pub async fn cancel(Server(k): Server<Arc<Kernel>>, Path(id): Path<String>) -> Response {
    match k.actions.as_ref().and_then(|a| a.cancel(&id)) {
        Some(r) => Json(view(&r)).into_response(),
        None => fail(StatusCode::NOT_FOUND, "no such action", None),
    }
}

pub async fn check(Server(k): Server<Arc<Kernel>>, Path(id): Path<String>) -> Response {
    match k.reconcile(&id).await {
        Some(r) => Json(view(&r)).into_response(),
        None => fail(StatusCode::NOT_FOUND, "no such action", None),
    }
}

pub async fn grants(Server(k): Server<Arc<Kernel>>) -> Response {
    Json(json!({"grants": k.actions.as_ref().map(|a| a.journal.grants()).unwrap_or_default()}))
        .into_response()
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Revoke {
    pub app: String,
    pub account: Option<String>,
    pub operation: Option<String>,
}

/// Permissions can be taken away here. There is deliberately no route that gives one.
pub async fn revoke(Server(k): Server<Arc<Kernel>>, Json(body): Json<Revoke>) -> Response {
    let Some(a) = &k.actions else {
        return fail(StatusCode::NOT_FOUND, "actions are not enabled", None);
    };
    let mut grants = a.journal.grants();
    let before = grants.len();
    grants.retain(|g| {
        !(g.app == body.app
            && body.account.as_ref().is_none_or(|x| *x == g.account)
            && body.operation.as_ref().is_none_or(|x| *x == g.operation))
    });
    if a.journal.set_grants(&grants).is_err() {
        return fail(
            StatusCode::INTERNAL_SERVER_ERROR,
            "the permissions could not be saved",
            None,
        );
    }
    Json(json!({"revoked": before - grants.len()})).into_response()
}

pub(super) fn plain_label(name: &str) -> &str {
    name.trim_end_matches(['*', ' '])
}

/// The form's boxes as `(label, entered value, required)`, without the executor's own reference box.
pub(super) fn request_fields(o: &Observation) -> Vec<(String, String, bool)> {
    o.elements
        .iter()
        .filter(|e| {
            (e.kind == "textbox" || e.kind == "combobox") && plain_label(&e.name) != "Reference"
        })
        .filter_map(|e| {
            Some((
                plain_label(&e.name).to_string(),
                e.value.clone()?,
                e.required,
            ))
        })
        .collect()
}

/// What the form asks for, so that an approval does not carry over to a different form.
fn shape(o: &Observation) -> String {
    let asked: Vec<String> = request_fields(o)
        .into_iter()
        .map(|(label, _, required)| format!("{label}{}", if required { "*" } else { "" }))
        .collect();
    format!(
        "{}|{}",
        o.headings.first().cloned().unwrap_or_default(),
        asked.join(",")
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_first_name_is_completed_only_from_records_and_two_matches_stay_two() {
        let records = [
            "Delta In progress Owen Park 12,750".to_string(),
            "Sana Iqbal".to_string(),
            "sana wrote".to_string(),
        ];
        assert_eq!(
            super::full_names("sana", &records),
            ["Sana Iqbal"].map(String::from)
        );
        assert_eq!(super::full_names("Owen", &records), ["Owen Park"]);
        assert!(super::full_names("Mira", &records).is_empty());
        assert_eq!(
            super::full_names("Priya", &["Priya Menon".into(), "Priya Shah".into()]).len(),
            2
        );
    }

    #[test]
    fn plain_requests_for_changes_are_recognised_and_words_never_become_approval() {
        let update = |f: &str, v: &str, p: Option<&str>| {
            Some(Intent::Update(f.into(), v.into(), p.map(String::from)))
        };
        assert_eq!(
            intent("Mark it as completed."),
            update("status", "completed", None)
        );
        assert_eq!(
            intent("Set the status of Project Atlas to on hold"),
            update("status", "on hold", Some("atlas"))
        );
        assert_eq!(
            intent("Change Beacon's lead to Mira Holt."),
            update("lead", "mira holt", Some("beacon"))
        );
        assert_eq!(
            intent("Update Project Atlas to completed."),
            update("status", "completed", Some("atlas"))
        );
        assert_eq!(
            intent("Complete the sign-off task."),
            update("sign-off", "done", None)
        );
        assert_eq!(
            intent("Put Beacon on hold."),
            update("status", "on hold", Some("beacon"))
        );
        assert_eq!(
            intent("Could you flag this one as finished?"),
            update("status", "finished", None)
        );
        assert_eq!(
            intent("Make Mira Holt the lead for Delta."),
            update("lead", "mira holt", Some("delta"))
        );
        assert_eq!(
            intent("Tick the sign-off on Cobalt."),
            update("sign-off", "done", Some("cobalt"))
        );
        assert_eq!(
            intent("Sign off the Sorrel Intake Desk, please."),
            update("sign-off", "done", Some("sorrel intake desk"))
        );
        assert_eq!(intent("Has that gone out?"), Some(Intent::Status));
        assert_eq!(intent("Did you change it?"), Some(Intent::Status));
        assert_eq!(intent("Yes, go ahead."), Some(Intent::ApprovalWords));
        assert_eq!(intent("Read me what is queued up."), Some(Intent::Describe));
        assert_eq!(intent("Yeah, go for it."), Some(Intent::ApprovalWords));
        assert!(
            is_question("what does the stand confirmation say?")
                && !is_question("hand it over to lena sato")
                && !is_question("right, fire that off to them.")
        );
        assert_eq!(intent("Send it."), Some(Intent::Send));
        assert_eq!(
            intent("What exactly are you going to send?"),
            Some(Intent::Describe)
        );
        assert_eq!(intent("Read the full preview."), Some(Intent::Describe));
        assert_eq!(
            intent("Explain the proposed change."),
            Some(Intent::Describe)
        );
        assert_eq!(
            intent("What changes are you proposing?"),
            Some(Intent::Describe)
        );
        assert_eq!(
            intent("What am I being asked to approve?"),
            Some(Intent::Describe)
        );
        assert_eq!(intent("Which message is pending?"), Some(Intent::Describe));
        assert!(
            claims_pending("You are being asked to approve a change.")
                && !claims_pending("The approved budget is 22,400.")
        );
        assert_eq!(intent("Did you send it?"), Some(Intent::Status));
        for said in ["Okay.", "Yes", "Go ahead", "Yes, send it", "approve"] {
            assert_eq!(intent(said), Some(Intent::ApprovalWords), "{said}");
        }
        for said in [
            "Change the last sentence to ask for them today",
            "Send me the figures",
            "Mark the email as read",
            "Compare that deadline with my document",
            "Update me on the project",
            "What is its status?",
        ] {
            assert!(
                !matches!(intent(said), Some(Intent::Send | Intent::Update(..))),
                "{said}: {:?}",
                intent(said)
            );
        }
    }

    #[test]
    fn only_the_record_may_say_something_was_done() {
        for claim in [
            "I've sent the email.",
            "Done! The status is updated.",
            "The message was successfully sent.",
            "I have marked it as complete.",
            "It has been submitted.",
        ] {
            assert!(claims_change(claim), "{claim}");
        }
        for fine in [
            "Kubernetes was released in 2014.",
            "I can't send anything.",
            "The pot is changed by firing.",
            "A deployment is updated by rolling.",
        ] {
            assert!(!claims_change(fine), "{fine}");
        }
    }
    #[test]
    fn a_chat_reply_cannot_claim_it_acted_and_drafts_and_advice_survive() {
        for claim in [
            "I've set an alarm for 7 am.",
            "Opening the calculator now.",
            "Sure, booking a cab for you now. It will arrive in 10 minutes.",
            "Playing your songs now.",
            "I'll send that to Bob right away.",
            "I'll remember that.",
            "Done.",
            "Done, your alarm is on.",
        ] {
            assert!(claims_action(claim, false), "{claim}");
        }
        for fine in [
            "Done right, sourdough takes a day.",
            "Donegal is in the north of Ireland.",
            "I can't open apps, but I can tell you how.",
            "I'll explain how it works.",
            "Booking early is usually cheaper.",
            "I would send a short note first.",
        ] {
            assert!(!claims_action(fine, false), "{fine}");
        }
        let draft = "Here is a draft you can use:\n\nSubject: Leave\n\nDear Sam,\nI have completed the handover and I will send the notes.";
        assert!(!claims_action(draft, true));
        assert!(claims_action("I've sent it to your boss.", true));
    }
}
