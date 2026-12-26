//! State-changing actions: the contracts, the grants, and the durable record of every one from proposal to outcome.
//!
//! An action is separate from the turn that asked for it. It is written to disk before anything is dispatched, changes
//! state only under one lock, and is never retried: an outcome that cannot be confirmed stays unknown until the
//! application's own state settles it. One daemon owns a journal (an exclusive file lock). The records are plain files:
//! they are not tamper-proof and deleting them is not forensic erasure.

use super::approval::{self, Approval};
use super::store::now_ms;
use super::tools::Effect;
use super::vault::Vault;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::os::fd::AsRawFd;
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard, PoisonError};

/// The single local user. There are no other principals and no administrator that skips a check.
pub const PRINCIPAL: &str = "local";

/// What each state-changing tool promises. `tools::REGISTRY` names the tool and its arguments; this says the rest.
#[derive(Debug, Serialize)]
pub struct Contract {
    pub id: &'static str,
    pub version: u32,
    pub effect: Effect,
    pub app: &'static str,
    pub capability: &'static str,
    pub scope: &'static str,
    pub output: &'static str,
    pub provenance: &'static str,
    pub approval: &'static str,
    pub timeout_s: u64,
    pub cancellation: &'static str,
    pub commit_point: &'static str,
    pub idempotency: &'static str,
    pub verification: &'static str,
    pub recovery: &'static str,
    pub sensitive: &'static str,
}

const APPROVAL: &str =
    "every time, from the local approval control, bound to a digest of the exact operation";
const RECOVERY: &str = "never retried; reconciled by reading the application's state";

macro_rules! workspace_contract {
    ($id:literal, $app:literal, $capability:literal, $commit:literal, $verification:literal) => {
        Contract {
            id: $id,
            version: 1,
            effect: Effect::LocalReversible,
            app: $app,
            capability: $capability,
            scope: "one file in the granted workspace",
            output: "the state read back",
            provenance: "file resolved by code; names and words from the user",
            approval: APPROVAL,
            timeout_s: 15,
            cancellation: "honoured until the commit point",
            commit_point: $commit,
            idempotency:
                "never over an existing name; bound to the file's identity and content digest",
            verification: $verification,
            recovery: RECOVERY,
            sensitive: "content is kept in the action's payload file",
        }
    };
}

pub const CONTRACTS: [Contract; 11] = [
    workspace_contract!("workspace.create", "workspace", "workspace.write", "the new name appears", "the file is read back and its digest compared"),
    workspace_contract!("workspace.rename", "workspace", "workspace.write", "the file is renamed", "both names are read back"),
    workspace_contract!("workspace.copy", "workspace", "workspace.write", "the new name appears", "the copy's digest is compared"),
    workspace_contract!("workspace.edit", "workspace", "workspace.write", "the two versions are swapped", "the file is read back and its digest compared"),
    workspace_contract!("app.open", "native-apps", "workspace.read", "the application is started", "the application reports the digest it opened"),
    Contract { id: "mail.save_draft", version: 1, effect: Effect::LocalReversible, app: "sim-mail", capability: "draft.save",
        scope: "one thread in one granted account", output: "draft id and revision", provenance: "thread from the mailbox; body shown in full",
        approval: APPROVAL, timeout_s: 10, cancellation: "honoured until the outbox is written", commit_point: "the outbox file is replaced",
        idempotency: "the action id is stored with the draft", verification: "the stored draft is read back and compared", recovery: RECOVERY,
        sensitive: "body and recipient are kept in the action's payload file and removed with its conversation" },
    Contract { id: "mail.send", version: 1, effect: Effect::ExternalIrreversible, app: "sim-mail", capability: "message.send",
        scope: "one recipient, one thread, one granted account", output: "a record in the simulated sent list", provenance: "recipient from the thread or typed by the user; body shown in full",
        approval: APPROVAL, timeout_s: 10, cancellation: "honoured until the outbox is written; afterwards the message stays sent",
        commit_point: "the outbox file is replaced", idempotency: "the action id is the send key; a key is accepted once",
        verification: "the sent list is read back for the key and the content", recovery: RECOVERY,
        sensitive: "body and recipient are kept in the action's payload file and removed with its conversation" },
    Contract { id: "portal.update", version: 1, effect: Effect::ExternalReversible, app: "project-portal", capability: "project.update",
        scope: "one field of one project", output: "the project page as read afterwards", provenance: "project from the portal's pages; value from the user's words and the field's own options",
        approval: APPROVAL, timeout_s: 60, cancellation: "honoured until the save button is pressed", commit_point: "the save button is pressed",
        idempotency: "the action id is submitted as the change reference; the portal accepts it once and only against the version shown",
        verification: "the project page is read again for the value and the reference", recovery: RECOVERY, sensitive: "project fields only" },
    Contract { id: "portal.submit_form", version: 1, effect: Effect::ExternalIrreversible, app: "project-portal", capability: "form.submit",
        scope: "the test feedback form", output: "the confirmation page", provenance: "the message typed by the user",
        approval: APPROVAL, timeout_s: 60, cancellation: "honoured until the form is submitted", commit_point: "the send button is pressed",
        idempotency: "the action id is sent with the form", verification: "the confirmation page names the reference", recovery: RECOVERY,
        sensitive: "the message is kept in the action's payload file" },
    Contract { id: "portal.submit_request", version: 1, effect: Effect::ExternalIrreversible, app: "project-portal", capability: "form.submit",
        scope: "the test site request form", output: "the confirmation page", provenance: "the values in the form when it was prepared, typed or read from a named file",
        approval: APPROVAL, timeout_s: 60, cancellation: "honoured until the form is submitted", commit_point: "the send button is pressed",
        idempotency: "the action id is sent with the form", verification: "the form page lists the reference", recovery: RECOVERY,
        sensitive: "the field values are kept in the action's payload file" },
    Contract { id: "computer.act", version: 1, effect: Effect::ExternalIrreversible, app: "computer-use", capability: "computer.window",
        scope: "one window the person selected, in one application", output: "the window read back after each step", provenance: "steps from a client; node names and window text are data",
        approval: APPROVAL, timeout_s: 60, cancellation: "honoured before every input; input already sent is not undone",
        commit_point: "the first input is delivered", idempotency: "bound to the digest of the exact steps and the window's content when the preview was made; never repeated",
        verification: "each step's declared result is read back from the window", recovery: RECOVERY,
        sensitive: "typed text is kept in the action's payload file and removed with its conversation" },
];

pub fn contract(id: &str) -> Option<&'static Contract> {
    CONTRACTS.iter().find(|c| c.id == id)
}

// ---- grants ---------------------------------------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Grant {
    pub principal: String,
    pub app: String,
    /// An account name, or `*`.
    pub account: String,
    /// A resource id, or `*`.
    pub resource: String,
    pub operation: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub expires_ms: Option<u64>,
}

impl Grant {
    fn covers(&self, app: &str, account: &str, resource: &str, operation: &str, now: u64) -> bool {
        self.principal == PRINCIPAL
            && self.app == app
            && self.operation == operation
            && (self.account == "*" || self.account == account)
            && (self.resource == "*" || self.resource == resource)
            && self.expires_ms.is_none_or(|e| now <= e)
    }
}

// ---- records --------------------------------------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum State {
    Denied,
    AwaitingApproval,
    Executing,
    Verifying,
    Succeeded,
    Failed,
    Rejected,
    Expired,
    /// The preview no longer describes what would happen.
    Invalidated,
    /// Cancelled before the commit point: nothing changed.
    Cancelled,
    OutcomeUnknown,
    /// The daemon stopped while this was in flight; the application has not been asked yet.
    ReconciliationRequired,
    /// Settled afterwards from the application's state; `applied` says which way.
    Reconciled,
}

impl State {
    pub fn open(self) -> bool {
        matches!(
            self,
            State::AwaitingApproval | State::Executing | State::Verifying
        )
    }

    pub fn unresolved(self) -> bool {
        matches!(self, State::OutcomeUnknown | State::ReconciliationRequired)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Event {
    pub t: u64,
    pub what: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Record {
    pub id: String,
    pub tool: String,
    pub version: u32,
    pub effect: Effect,
    pub conversation: String,
    pub turn: String,
    pub session: String,
    pub account: String,
    pub resource: String,
    /// The resource as a person would name it.
    pub target: String,
    /// The change reaches a real application, not one of the test fixtures.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub real: bool,
    /// What the application must still look like for the approved operation to be the one shown.
    pub precondition: String,
    pub digest: String,
    pub approval: Option<Approval>,
    pub state: State,
    /// Set once nothing can stop the change any more.
    pub committing: bool,
    pub cancel_requested: bool,
    /// For a settled unknown outcome: whether the change is there.
    #[serde(default)]
    pub applied: Option<bool>,
    #[serde(default)]
    pub outcome: String,
    pub attempts: u32,
    pub created_ms: u64,
    pub events: Vec<Event>,
    /// The executable arguments. Stored apart from the rest, and the preview is derived from exactly these.
    #[serde(skip)]
    pub args: BTreeMap<String, String>,
}

impl Record {
    pub fn arg(&self, name: &str) -> &str {
        self.args.get(name).map_or("", String::as_str)
    }

    pub fn computed_digest(&self) -> String {
        approval::digest(
            &self.tool,
            self.version,
            PRINCIPAL,
            &self.account,
            &self.resource,
            &self.args,
            &self.precondition,
        )
    }

    /// What the person approving is shown. Derived from the executable arguments and nothing else.
    pub fn preview(&self) -> Vec<(String, String)> {
        let row = |a: &str, b: &str| (a.to_string(), b.to_string());
        if self.withdrawn() {
            return vec![row(
                "Operation",
                "A workspace action whose content was removed when the permission was withdrawn",
            )];
        }
        let mut out = vec![];
        match self.tool.as_str() {
            "mail.send" | "mail.save_draft" => {
                out.push(row(
                    "Operation",
                    if self.tool == "mail.send" {
                        "Send this reply (simulated: no mail leaves this computer)"
                    } else {
                        "Save this reply as a draft (simulated mailbox)"
                    },
                ));
                out.push(row("Application", "Simulated mail"));
                out.push(row("Account", &self.account));
                out.push(row("Thread", &self.target));
                out.push(row("To", self.arg("to")));
                out.push(row("Subject", self.arg("subject")));
                out.push(row("Message", self.arg("body")));
                out.push(row(
                    "Effect",
                    if self.tool == "mail.send" {
                        "A message is added to the simulated sent list. It cannot be taken back."
                    } else {
                        "A draft is stored. It can be changed or replaced."
                    },
                ));
            }
            "portal.update" => {
                out.push(row(
                    "Operation",
                    "Change one field of a project (synthetic portal)",
                ));
                out.push(row("Application", "Project portal (test fixture)"));
                out.push(row("Project", &self.target));
                out.push(row(
                    self.arg("field"),
                    &format!("{}  →  {}", self.arg("before"), self.arg("value")),
                ));
                out.push(row("Effect", "The project record changes. It can be changed back by another approved action."));
            }
            "portal.submit_request" => {
                out.push(row(
                    "Operation",
                    "Submit the site request form (synthetic portal)",
                ));
                out.push(row("Application", "Project portal (test fixture)"));
                out.push(row("Form", self.arg("form")));
                for (key, value) in self
                    .args
                    .iter()
                    .filter(|(k, _)| k.starts_with('f') && k.contains(':'))
                {
                    let label = key.split_once(':').map_or("", |(_, l)| l);
                    out.push(row(
                        label,
                        if value.is_empty() {
                            "(left empty)"
                        } else {
                            value
                        },
                    ));
                }
                out.push(row("Read from", self.arg("read_from")));
                out.push(row(
                    "Effect",
                    "The form is submitted. It cannot be withdrawn.",
                ));
            }
            "portal.submit_form" => {
                out.push(row(
                    "Operation",
                    "Submit the feedback form (synthetic portal)",
                ));
                out.push(row("Application", "Project portal (test fixture)"));
                out.push(row("Message", self.arg("message")));
                out.push(row(
                    "Effect",
                    "The form is submitted. It cannot be withdrawn.",
                ));
            }
            "workspace.create" | "workspace.rename" | "workspace.copy" | "workspace.edit"
            | "app.open" => {
                let version = self
                    .precondition
                    .rsplit(':')
                    .next()
                    .filter(|v| v.len() >= 12)
                    .map(|v| &v[..12]);
                out.push(row(
                    "Operation",
                    match self.tool.as_str() {
                        "workspace.create" => "Create a new text file",
                        "workspace.rename" => "Rename a file",
                        "workspace.copy" => "Copy a file",
                        "workspace.edit" => "Replace words in a file",
                        _ => "Open a file in a test application",
                    },
                ));
                out.push(row(
                    "Workspace",
                    &format!("{} (synthetic scratch files)", self.account),
                ));
                out.push(row("File", self.arg("path")));
                out.push(row(
                    "Current version",
                    &version.map_or_else(
                        || "does not exist yet".to_string(),
                        |v| format!("{v} (digest)"),
                    ),
                ));
                match self.tool.as_str() {
                    "workspace.create" => out.push(row("Message", self.arg("content"))),
                    "workspace.rename" => out.push(row(
                        "Name",
                        &format!("{}  →  {}", self.arg("path"), self.arg("to")),
                    )),
                    "workspace.copy" => out.push(row("New copy", self.arg("to"))),
                    "workspace.edit" => {
                        out.push(row(
                            "Words",
                            &format!("“{}”  →  “{}”", self.arg("find"), self.arg("replace")),
                        ));
                        out.push(row(
                            &format!("Before (line {})", self.arg("line")),
                            self.arg("before"),
                        ));
                        out.push(row("After", self.arg("after")));
                    }
                    _ => out.push(row("Application", self.arg("app"))),
                }
                if matches!(
                    self.tool.as_str(),
                    "workspace.create" | "workspace.rename" | "workspace.copy"
                ) {
                    out.push(row(
                        "Collision",
                        "No file has the new name now; if one appears, nothing is done.",
                    ));
                }
                out.push(row("Effect", match self.tool.as_str() {
                    "workspace.edit" => "The file's content changes. The earlier version is not kept.",
                    "app.open" => "A sandboxed test application starts, with a copy of this one file and no network.",
                    "workspace.rename" => "The file gets the new name. It can be renamed back.",
                    _ => "A new file is written. Nothing existing is changed.",
                }));
            }
            "computer.act" => {
                out.push(row(
                    "Operation",
                    "Operate one window with input (clicks, typing, keys)",
                ));
                out.push(row("Application", &self.account));
                out.push(row("Window", &self.target));
                for (i, line) in super::computer::describe(self.arg("steps"))
                    .into_iter()
                    .enumerate()
                {
                    out.push(row(
                        &format!("Step {}", i + 1),
                        line.split_once(". ").map(|x| x.1).unwrap_or(&line),
                    ));
                }
                out.push(row("Scope", "Only this window. If anything about it or a target changes, the batch stops before the next input."));
                out.push(row("Effect", "Input is sent to a real application. Typed text, clicks and key presses cannot be taken back."));
            }
            _ => out.push(row("Operation", "Unknown operation")),
        }
        out
    }

    /// Its arguments were dropped with the workspace permission.
    fn withdrawn(&self) -> bool {
        super::tools::workspace_tool(&self.tool) && self.args.is_empty()
    }

    /// One line, from the recorded state. Nothing a model writes decides it.
    pub fn report(&self) -> String {
        if self.withdrawn() {
            return format!(
                "A workspace action ({:?}). Its details were removed with the permission.",
                self.state
            )
            .to_lowercase();
        }
        let what = match self.tool.as_str() {
            "mail.send" => format!("the simulated message to {}", self.arg("to")),
            "mail.save_draft" => format!("the simulated draft to {}", self.arg("to")),
            "portal.update" => format!(
                "the change of {}’s {} to {}",
                self.target,
                self.arg("field"),
                self.arg("value")
            ),
            "workspace.create" => format!("creating {}", self.arg("path")),
            "workspace.rename" => format!("renaming {} to {}", self.arg("path"), self.arg("to")),
            "workspace.copy" => format!("copying {} to {}", self.arg("path"), self.arg("to")),
            "workspace.edit" => format!("the edit of {}", self.arg("path")),
            "app.open" => format!("opening {} in the {}", self.arg("path"), self.arg("app")),
            "computer.act" => format!("operating the “{}” window", self.target),
            _ => "the form submission".to_string(),
        };
        let cancelled_late = self.cancel_requested && self.committing;
        let note = if cancelled_late {
            " Your cancel arrived after the change had been made, so it was not undone."
        } else {
            ""
        };
        match self.state {
            State::AwaitingApproval => format!("Waiting for your approval in the desktop: {what}. Nothing has been changed."),
            State::Executing | State::Verifying => format!("Carrying out {what} now. I can't say yet whether it has happened."),
            State::Succeeded => match self.tool.as_str() {
                "mail.send" => format!("The simulated message was sent to {} and verified. No real email left this computer.{note}", self.arg("to")),
                "mail.save_draft" => format!("The draft was saved in the simulated mailbox and verified. Nothing has been sent.{note}"),
                "portal.update" => format!("{}’s {} is now {}, verified on the page.{note}", self.target, self.arg("field"), self.arg("value")),
                "workspace.create" => format!("{} was created and read back.{note}", self.arg("path")),
                "workspace.rename" => format!("{} is now called {}, checked on disk.{note}", self.arg("path"), self.arg("to")),
                "workspace.copy" => format!("{} was copied to {} and read back.{note}", self.arg("path"), self.arg("to")),
                "workspace.edit" => format!("{} was edited and read back.{note}", self.arg("path")),
                "app.open" => format!("The {} reported that it opened {}. It runs headless, so nothing appears on screen.{note}", self.arg("app"), self.arg("path")),
                // A change being seen is not the same as the wanted change being seen.
                "computer.act" if self.arg("steps").contains("\"window_changed\"") => format!("Every step in the “{}” window was sent and the window changed. I can't tell whether it did what you wanted, so please look.{note}", self.target),
                "computer.act" => format!("Every step in the “{}” window was sent and its result was seen.{note}", self.target),
                _ => format!("The form was submitted in the test portal and confirmed.{note}"),
            },
            State::Failed => format!("It failed: {}. Nothing was changed by {what}.", self.outcome),
            State::Denied => format!("I haven't done it: {}.", self.outcome),
            State::Rejected => format!("You rejected {what}. Nothing was changed."),
            State::Expired => format!("The approval window for {what} passed. Nothing was changed."),
            State::Invalidated => format!("I did not carry out {what}: {}. Nothing was changed by it.", self.outcome),
            State::Cancelled => format!("Cancelled {what} before any change was made."),
            State::OutcomeUnknown => format!("I can't yet confirm whether {what} happened: {}. I have not repeated it.", self.outcome),
            State::ReconciliationRequired => format!("The service stopped while carrying out {what}. I can't yet confirm whether it happened, and I have not repeated it."),
            State::Reconciled if self.tool == "app.open" => if self.applied == Some(true) { format!("Checked afterwards: {} is open.", self.arg("path")) }
                else { format!("Checked afterwards: the application with {} is not open now.", self.arg("path")) },
            State::Reconciled => match self.applied {
                Some(true) => format!("Checked afterwards: {what} did happen."),
                _ => format!("Checked afterwards: {what} did not happen."),
            },
        }
    }
}

// ---- the journal ----------------------------------------------------------------------------------------------------

pub struct Journal {
    dir: PathBuf,
    lock: Mutex<()>,
    vault: Vault,
    /// Held for the life of the daemon.
    _owner: std::fs::File,
    pub ttl_ms: u64,
}

impl Drop for Journal {
    /// Closing is not enough: a child being started holds a copy of the descriptor until it execs, and with it the lock.
    fn drop(&mut self) {
        // SAFETY: flock on a descriptor this value owns; no memory is involved.
        unsafe { libc::flock(self._owner.as_raw_fd(), libc::LOCK_UN) };
    }
}

impl Journal {
    pub fn open(dir: PathBuf, ttl_ms: u64, vault: Vault) -> std::io::Result<Self> {
        std::fs::create_dir_all(&dir)?;
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700))?;
        let owner = std::fs::OpenOptions::new()
            .create(true)
            .write(true)
            .truncate(false)
            .mode(0o600)
            .open(dir.join("owner.lock"))?;
        // SAFETY: flock on a descriptor this function owns; no memory is involved.
        if unsafe { libc::flock(owner.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } != 0 {
            return Err(std::io::Error::other(
                "another service already owns the action journal",
            ));
        }
        let journal = Journal {
            dir,
            lock: Mutex::new(()),
            _owner: owner,
            ttl_ms,
            vault,
        };
        journal.recover();
        Ok(journal)
    }

    /// Whatever was in flight when the last daemon stopped is never resumed. An approval does not outlive its service.
    fn recover(&self) {
        for mut r in self.all() {
            let next = match r.state {
                State::Executing | State::Verifying => State::ReconciliationRequired,
                State::AwaitingApproval => State::Invalidated,
                _ => continue,
            };
            if next == State::Invalidated {
                r.outcome = "the service restarted before it was approved".into();
            }
            r.state = next;
            r.events.push(Event {
                t: now_ms(),
                what: "restart".into(),
            });
            let _ = self.save(&r);
        }
    }

    fn guard(&self) -> MutexGuard<'_, ()> {
        self.lock.lock().unwrap_or_else(PoisonError::into_inner)
    }

    fn path(&self, id: &str, payload: bool) -> PathBuf {
        self.dir.join(format!(
            "{id}.{}",
            if payload {
                "payload.json"
            } else {
                "action.json"
            }
        ))
    }

    pub fn save(&self, r: &Record) -> std::io::Result<()> {
        self.vault.write(
            &self.path(&r.id, false),
            &serde_json::to_vec(r).map_err(std::io::Error::other)?,
        )
    }

    fn read(&self, id: &str) -> Option<Record> {
        if !super::store::valid_id(id) {
            return None;
        }
        let mut r: Record =
            serde_json::from_slice(&self.vault.read(&self.path(id, false)).ok()?).ok()?;
        r.args = self
            .vault
            .read(&self.path(id, true))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_default();
        Some(r)
    }

    pub fn get(&self, id: &str) -> Option<Record> {
        let _g = self.guard();
        self.read(id)
    }

    fn all(&self) -> Vec<Record> {
        let Ok(dir) = std::fs::read_dir(&self.dir) else {
            return vec![];
        };
        let mut out: Vec<Record> = dir
            .flatten()
            .filter_map(|e| {
                e.file_name()
                    .to_string_lossy()
                    .strip_suffix(".action.json")
                    .map(String::from)
            })
            .filter_map(|id| self.read(&id))
            .collect();
        out.sort_by(|a, b| {
            a.created_ms
                .cmp(&b.created_ms)
                .then_with(|| a.id.cmp(&b.id))
        });
        out
    }

    /// Oldest first, with anything past its window already marked so.
    pub fn list(&self, conversation: Option<&str>) -> Vec<Record> {
        let _g = self.guard();
        let now = now_ms();
        let mut out = self.all();
        out.retain(|r| conversation.is_none_or(|c| r.conversation == c));
        for r in &mut out {
            if r.state == State::AwaitingApproval
                && r.approval.as_ref().is_some_and(|a| now > a.expires_ms)
            {
                r.state = State::Expired;
                r.events.push(Event {
                    t: now,
                    what: "expired".into(),
                });
                let _ = self.save(r);
            }
        }
        out
    }

    /// Read, change and write one record. Every transition goes through here, so two callers cannot both win one.
    pub fn update<R>(&self, id: &str, f: impl FnOnce(&mut Record) -> R) -> Option<(R, Record)> {
        let _g = self.guard();
        let mut r = self.read(id)?;
        let got = f(&mut r);
        self.save(&r).ok()?;
        Some((got, r))
    }

    /// Record a new proposal and open its approval window. The same operation already open is returned instead, and one
    /// that succeeded, or whose outcome is unknown, is not proposed again.
    pub fn propose(&self, mut r: Record) -> Result<(Record, bool), Box<(String, Record)>> {
        r.digest = r.computed_digest();
        let _g = self.guard();
        let now = now_ms();
        let same = |x: &Record| {
            x.tool == r.tool
                && x.account == r.account
                && x.resource == r.resource
                && x.args == r.args
                && x.conversation == r.conversation
        };
        if let Some(x) = self.all().into_iter().rev().find(|x| same(x) && (x.state.open() || x.state.unresolved()
            // A file or an application can be in the same position again; the precondition and collision checks guard those.
            || (x.state == State::Succeeded && x.tool != "portal.update" && !super::tools::workspace_tool(&x.tool)))) {
            return match x.state {
                State::AwaitingApproval if x.approval.as_ref().is_some_and(|a| now <= a.expires_ms) && x.precondition == r.precondition => Ok((x, false)),
                State::AwaitingApproval => Ok((self.insert(r, now)?, true)),
                State::Succeeded => Err(Box::new(("that has already been done".into(), x))),
                _ => Err(Box::new(("an identical action has not finished or its outcome is unknown; check it first".into(), x))),
            };
        }
        // A newer proposal for the same thing replaces an older one that is still waiting.
        for mut old in self.all() {
            if old.state == State::AwaitingApproval
                && old.tool == r.tool
                && old.resource == r.resource
                && old.conversation == r.conversation
            {
                old.state = State::Invalidated;
                old.outcome = "a newer version of it was prepared".into();
                old.events.push(Event {
                    t: now,
                    what: "replaced".into(),
                });
                let _ = self.save(&old);
            }
        }
        Ok((self.insert(r, now)?, true))
    }

    fn insert(&self, mut r: Record, now: u64) -> Result<Record, Box<(String, Record)>> {
        r.approval = Some(Approval::issue(
            &r.id,
            &r.digest,
            &r.session,
            now,
            self.ttl_ms,
        ));
        r.state = State::AwaitingApproval;
        r.events.push(Event {
            t: now,
            what: "proposed".into(),
        });
        let lost = |r: &Record| Box::new(("it couldn't be recorded".to_string(), r.clone()));
        let payload = serde_json::to_vec(&r.args).map_err(|_| lost(&r))?;
        self.vault
            .write(&self.path(&r.id, true), &payload)
            .and_then(|_| self.save(&r))
            .map_err(|_| lost(&r))?;
        Ok(r)
    }

    /// The point of no return, decided under the lock: a cancel either arrives before this and stops the change, or after
    /// it and is only noted. The intent is on disk before the application is touched.
    pub fn begin_commit(&self, id: &str) -> bool {
        self.update(id, |r| {
            if r.cancel_requested || r.state != State::Executing || r.committing {
                return false;
            }
            r.committing = true;
            r.attempts += 1;
            r.events.push(Event {
                t: now_ms(),
                what: "committing".into(),
            });
            true
        })
        .is_some_and(|(ok, _)| ok)
    }

    pub fn cancel_requested(&self, id: &str) -> bool {
        self.get(id).is_some_and(|r| r.cancel_requested)
    }

    /// Cancel one action. Returns its record as it then stands.
    pub fn cancel(&self, id: &str) -> Option<Record> {
        self.update(id, |r| match r.state {
            State::AwaitingApproval => {
                r.state = State::Cancelled;
                r.events.push(Event {
                    t: now_ms(),
                    what: "cancelled".into(),
                });
            }
            State::Executing | State::Verifying => {
                r.cancel_requested = true;
                r.events.push(Event {
                    t: now_ms(),
                    what: if r.committing {
                        "cancel_after_commit"
                    } else {
                        "cancel_requested"
                    }
                    .into(),
                });
            }
            _ => {}
        })
        .map(|x| x.1)
    }

    /// A permission was withdrawn: what waits on it is void, what runs is told to stop, and settled records lose their
    /// content.
    pub fn withdraw(&self, account: &str, why: &str) {
        for r in self
            .list(None)
            .into_iter()
            .filter(|r| r.account == account && super::tools::workspace_tool(&r.tool))
        {
            if r.state == State::AwaitingApproval {
                self.update(&r.id, |r| {
                    r.state = State::Invalidated;
                    r.outcome = why.into();
                    r.events.push(Event {
                        t: now_ms(),
                        what: "withdrawn".into(),
                    });
                });
            } else if r.state.open() {
                self.cancel(&r.id);
            }
            let _g = self.guard();
            if self
                .read(&r.id)
                .is_some_and(|r| !r.state.unresolved() && !r.state.open())
            {
                let _ = std::fs::remove_file(self.path(&r.id, true));
            }
        }
    }

    /// The conversation is being deleted: its payloads go, and only unresolved outcomes keep a bare record.
    pub fn forget(&self, conversation: &str) {
        for r in self.list(Some(conversation)) {
            let _ = self.cancel(&r.id);
            let _g = self.guard();
            let _ = std::fs::remove_file(self.path(&r.id, true));
            let _ = std::fs::remove_file(self.path(&r.id, false).with_extension("tmp"));
            if self
                .read(&r.id)
                .is_some_and(|r| !r.state.unresolved() && !r.state.open())
            {
                let _ = std::fs::remove_file(self.path(&r.id, false));
            }
        }
    }

    pub fn grants(&self) -> Vec<Grant> {
        self.vault
            .read(&self.dir.join("grants.json"))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_default()
    }

    pub fn set_grants(&self, grants: &[Grant]) -> std::io::Result<()> {
        self.vault.write(
            &self.dir.join("grants.json"),
            &serde_json::to_vec_pretty(grants).map_err(std::io::Error::other)?,
        )
    }

    /// Written once, when actions are first switched on for this data directory. After that it is the user's.
    pub fn default_grants(&self, grants: &[Grant]) -> std::io::Result<()> {
        if self.dir.join("grants.json").exists() {
            return Ok(());
        }
        self.set_grants(grants)
    }

    /// Default deny. A missing, unreadable or expired grant is no grant.
    pub fn allowed(&self, tool: &str, account: &str, resource: &str) -> bool {
        let Some(c) = contract(tool) else {
            return false;
        };
        let now = now_ms();
        self.grants()
            .iter()
            .any(|g| g.covers(c.app, account, resource, c.capability, now))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn record(id: &str, to: &str) -> Record {
        Record {
            real: false,
            id: id.into(),
            tool: "mail.send".into(),
            version: 1,
            effect: Effect::ExternalIrreversible,
            conversation: "c".into(),
            turn: "t".into(),
            session: "local".into(),
            account: "work".into(),
            resource: "mail:work:t1".into(),
            target: "Deploy".into(),
            precondition: "m1".into(),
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
            args: BTreeMap::from([
                ("to".to_string(), to.to_string()),
                ("body".to_string(), "Hi".to_string()),
            ]),
        }
    }

    #[test]
    fn a_restart_never_resumes_and_one_journal_has_one_owner() {
        let dir = tempfile::tempdir().unwrap();
        let j = Journal::open(dir.path().into(), 60_000, Default::default()).unwrap();
        assert!(Journal::open(dir.path().into(), 60_000, Default::default()).is_err());
        let (waiting, _) = j.propose(record("a1", "a@x")).unwrap();
        let (running, _) = j
            .propose(Record {
                resource: "mail:work:t2".into(),
                ..record("a2", "b@x")
            })
            .unwrap();
        j.update(&running.id, |r| r.state = State::Executing)
            .unwrap();
        assert!(
            j.begin_commit("a2") && !j.begin_commit("a2"),
            "one dispatch per action"
        );
        drop(j);
        let j = Journal::open(dir.path().into(), 60_000, Default::default()).unwrap();
        assert_eq!(j.get(&waiting.id).unwrap().state, State::Invalidated);
        assert_eq!(j.get("a2").unwrap().state, State::ReconciliationRequired);
        assert!(
            j.propose(record("a3", "b@x")).is_ok(),
            "another resource is free"
        );
        assert!(
            j.propose(Record {
                resource: "mail:work:t2".into(),
                ..record("a4", "b@x")
            })
            .is_err(),
            "an unknown outcome blocks a repeat"
        );
    }

    #[test]
    fn cancel_wins_before_the_commit_point_and_not_after() {
        let dir = tempfile::tempdir().unwrap();
        let j = Journal::open(dir.path().into(), 60_000, Default::default()).unwrap();
        for (id, commit_first) in [("a1", false), ("a2", true)] {
            j.propose(Record {
                resource: id.into(),
                ..record(id, "a@x")
            })
            .unwrap();
            j.update(id, |r| r.state = State::Executing).unwrap();
            if commit_first {
                assert!(j.begin_commit(id));
            }
            j.cancel(id);
            assert!(!j.begin_commit(id));
            assert_eq!(j.get(id).unwrap().committing, commit_first);
        }
    }

    #[test]
    fn grants_default_to_no_and_expire() {
        let dir = tempfile::tempdir().unwrap();
        let j = Journal::open(dir.path().into(), 60_000, Default::default()).unwrap();
        assert!(!j.allowed("mail.send", "work", "r"));
        let g = |account: &str, expires_ms| Grant {
            principal: PRINCIPAL.into(),
            app: "sim-mail".into(),
            account: account.into(),
            resource: "*".into(),
            operation: "message.send".into(),
            expires_ms,
        };
        j.set_grants(&[g("work", None), g("personal", Some(1))])
            .unwrap();
        assert!(j.allowed("mail.send", "work", "r"));
        assert!(
            !j.allowed("mail.send", "personal", "r")
                && !j.allowed("mail.send", "finance", "r")
                && !j.allowed("mail.save_draft", "work", "r")
                && !j.allowed("shell.run", "work", "r")
        );
    }
}
