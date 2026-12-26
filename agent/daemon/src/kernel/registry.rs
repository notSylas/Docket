//! The one capability registry: what each part of the assistant does, what it needs, what it changes and whether it is
//! switched on here. The goals offered to the model, the refusal of a goal that is not available, the "what can you do"
//! answer and the desktop's list are all read from this. Inputs, outputs, permissions and cancellation of the individual
//! operations stay with their `ToolSpec` in `tools`, which each entry points at.

use super::cognition::{Enabled, GOALS};
use super::tools::{self, ToolSpec};
use super::{workspace_turn, Kernel};
use serde::Serialize;

/// A part that has to be switched on for a goal to be carried out.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Need {
    Mail,
    Browser,
    Actions,
    Workspace,
    Vision,
    Lookup,
    Pages,
    /// Any of the workspace, mail or the portal: a longer job needs somewhere to read from.
    Sources,
}

impl Need {
    pub fn met(self, on: Enabled) -> bool {
        match self {
            Need::Mail => on.mail,
            Need::Browser => on.web,
            Need::Actions => on.actions,
            Need::Workspace => on.workspace,
            Need::Vision => on.vision,
            Need::Lookup => on.lookup,
            Need::Pages => on.pages,
            Need::Sources => on.workspace || on.mail || on.web,
        }
    }

    /// Why a request that needs it was not carried out.
    pub fn why_not(self) -> &'static str {
        match self {
            Need::Mail => "no mailbox is configured",
            Need::Browser => "no browser is configured",
            Need::Actions => "this version can only read",
            Need::Workspace => "no workspace folder is available to this session",
            Need::Vision => "looking at pictures is switched off",
            Need::Lookup => "internet lookup is off or not installed",
            Need::Pages => "no page reader is switched on",
            Need::Sources => "there is no workspace, mailbox or portal to read from",
        }
    }
}

/// Everything a goal needs.
pub fn needs(goal: &str) -> Vec<Need> {
    let mut out = vec![];
    match goal {
        "web_lookup" => out.push(Need::Lookup),
        "read_address" => out.push(Need::Pages),
        "task_report" => out.push(Need::Workspace),
        "task_check" => out.push(Need::Sources),
        "send_reply" | "save_draft" | "draft_reply" | "read_mail" | "search_mail"
        | "mail_attention" | "compare_mail" | "task_followup" => out.push(Need::Mail),
        "update_project" | "submit_form" | "open_browser" | "close_browser" | "go_back"
        | "open_page" | "read_project" | "page_look" | "switch_tab" | "watch" => {
            out.push(Need::Browser)
        }
        "look_at_view" => out.push(Need::Vision),
        "task_update" => out.extend([Need::Browser, Need::Actions]),
        _ => {}
    }
    if workspace_turn::is_goal(goal) {
        out.push(Need::Workspace);
    }
    if matches!(
        goal,
        "update_project"
            | "send_reply"
            | "save_draft"
            | "submit_form"
            | "describe_pending"
            | "change_status"
            | "cancel_pending"
    ) || workspace_turn::is_change(goal)
    {
        out.push(Need::Actions);
    }
    out
}

/// The first thing a goal needs that is not switched on.
pub fn missing(goal: &str, on: Enabled) -> Option<Need> {
    needs(goal).into_iter().find(|n| !n.met(on))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum State {
    On,
    Simulated,
    Off,
    Unavailable,
}

impl State {
    fn word(self) -> &'static str {
        match self {
            State::On => "on",
            State::Simulated => "simulated",
            State::Off => "off",
            State::Unavailable => "unavailable",
        }
    }

    pub fn usable(self) -> bool {
        matches!(self, State::On | State::Simulated)
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Capability {
    pub id: &'static str,
    pub name: &'static str,
    pub state: State,
    pub note: String,
    /// The goals that reach it.
    pub operations: Vec<&'static str>,
    /// Its tools, with their inputs, outputs, permission, effect, time limit and cancellation.
    pub tools: Vec<&'static ToolSpec>,
    pub permission: &'static str,
    pub depends_on: &'static [&'static str],
    pub side_effects: &'static str,
    pub cancellable: bool,
    pub errors: &'static [&'static str],
}

struct Entry {
    id: &'static str,
    name: &'static str,
    goals: &'static [&'static str],
    prefixes: &'static [&'static str],
    permission: &'static str,
    depends_on: &'static [&'static str],
    side_effects: &'static str,
    cancellable: bool,
    errors: &'static [&'static str],
}

macro_rules! entry {
    ($id:literal, $name:literal, $goals:expr, $prefixes:expr, $permission:literal, $deps:expr, $effects:literal, $cancel:literal, $errors:expr) => {
        Entry {
            id: $id,
            name: $name,
            goals: $goals,
            prefixes: $prefixes,
            permission: $permission,
            depends_on: $deps,
            side_effects: $effects,
            cancellable: $cancel,
            errors: $errors,
        }
    };
}

/// In the order the desktop shows them.
const ENTRIES: [Entry; 14] = [
    entry!(
        "documents",
        "Ask your documents",
        &["ask_documents", "observe_documents", "list_documents"],
        &["documents."],
        "library.read",
        &["document engine", "local model"],
        "none",
        true,
        &[
            "no evidence",
            "ambiguous document",
            "engine busy or not answering"
        ]
    ),
    entry!(
        "files",
        "Workspace files",
        &[
            "list_files",
            "find_files",
            "read_file",
            "file_info",
            "compare_files",
            "ask_file",
            "create_file",
            "rename_file",
            "copy_file",
            "edit_file",
            "list_apps",
            "open_in_app",
            "app_status",
            "close_app"
        ],
        &["workspace.", "app."],
        "workspace.read",
        &["workspace folder"],
        "writes to the workspace folder only, each after approval",
        true,
        &[
            "not granted to this session",
            "file not found",
            "changed since it was proposed"
        ]
    ),
    entry!(
        "browser",
        "Browser",
        &[
            "open_browser",
            "close_browser",
            "go_back",
            "open_page",
            "read_project",
            "page_look",
            "switch_tab",
            "update_project",
            "submit_form"
        ],
        &["browser.", "portal."],
        "browser.portal",
        &["sandboxed browser"],
        "changes to the portal only, each after approval",
        true,
        &["browser not open", "page changed", "element not found"]
    ),
    entry!(
        "vision",
        "Test applications on screen",
        &["look_at_view"],
        &[],
        "browser.portal",
        &["private display"],
        "none",
        true,
        &["nothing open", "cannot read the picture"]
    ),
    entry!(
        "computer",
        "Computer control",
        &[],
        &["computer."],
        "computer.window",
        &["a window you select", "approval"],
        "clicks and typing in that one window, each step after approval",
        true,
        &["no window selected", "window changed"]
    ),
    entry!(
        "pages",
        "Reading web pages",
        &["read_address"],
        &[],
        "browser.portal",
        &["page reader"],
        "none",
        true,
        &["private address refused", "page not reachable"]
    ),
    entry!(
        "pictures",
        "Looking at pictures",
        &[],
        &[],
        "browser.portal",
        &["browser"],
        "none",
        true,
        &["cannot read the picture"]
    ),
    entry!(
        "email",
        "Email",
        &[
            "read_mail",
            "search_mail",
            "mail_attention",
            "compare_mail",
            "draft_reply",
            "send_reply",
            "save_draft",
            "task_followup"
        ],
        &["mail."],
        "mail.read",
        &["mailbox"],
        "sending or saving a draft in the simulated mailbox, after approval",
        true,
        &[
            "not connected",
            "which message is unclear",
            "service unreachable"
        ]
    ),
    entry!(
        "changes",
        "Changes",
        &["describe_pending", "change_status", "cancel_pending"],
        &[],
        "per action",
        &["approval on screen"],
        "only what was approved",
        true,
        &["approval expired", "target changed"]
    ),
    entry!(
        "reminders",
        "Reminders and watches",
        &[
            "remind",
            "list_reminders",
            "change_reminder",
            "watch",
            "notices"
        ],
        &[],
        "local schedule",
        &["Docket running"],
        "schedules a notification once you say yes",
        true,
        &["time unclear", "nothing matching"]
    ),
    entry!(
        "web",
        "Internet lookup",
        &["web_lookup"],
        &[],
        "network",
        &["lookup part", "your consent"],
        "the words of the question are sent to outside services",
        true,
        &["off", "service unreachable"]
    ),
    entry!(
        "memory",
        "Meaning-based memory search",
        &[
            "remember",
            "recall_memory",
            "forget_memory",
            "correct_memory"
        ],
        &[],
        "local memory",
        &[],
        "keeps or drops a fact once you say yes",
        true,
        &["memory off", "looks like a secret"]
    ),
    entry!(
        "calculations",
        "Calculations",
        &["calculate"],
        &["calculator"],
        "compute",
        &[],
        "none",
        false,
        &[
            "not arithmetic",
            "a figure with no source",
            "mixed currencies"
        ]
    ),
    entry!(
        "voice",
        "Voice",
        &[],
        &[],
        "microphone, in the voice program",
        &["voice program"],
        "none",
        true,
        &["not heard clearly"]
    ),
];

impl Kernel {
    /// What is switched on for this session, whatever the request.
    pub(super) fn enabled_for(&self, session: &str) -> Enabled {
        Enabled {
            mail: self.mail.configured(),
            web: self.web.is_some(),
            actions: self.actions.is_some(),
            workspace: self.workspace.as_ref().is_some_and(|w| w.may_read(session)),
            vision: self.web.as_ref().is_some_and(|w| w.vision().is_some()),
            lookup: super::lookup::available() && super::lookup::enabled(),
            pages: self.pageread.is_some() && self.cognition,
            many: false,
        }
    }

    /// The registry as this service is configured now, for this session.
    pub(super) fn registry(&self, session: &str) -> Vec<Capability> {
        let on = self.enabled_for(session);
        ENTRIES
            .iter()
            .map(|e| {
                let (state, note) = self.state_of(e.id, on);
                Capability {
                    id: e.id,
                    name: e.name,
                    state,
                    note,
                    operations: e
                        .goals
                        .iter()
                        .copied()
                        .filter(|g| GOALS.contains(g) && missing(g, on).is_none())
                        .collect(),
                    tools: tools::REGISTRY
                        .iter()
                        .filter(|t| e.prefixes.iter().any(|p| t.id.starts_with(p)))
                        .collect(),
                    permission: e.permission,
                    depends_on: e.depends_on,
                    side_effects: e.side_effects,
                    cancellable: e.cancellable,
                    errors: e.errors,
                }
            })
            .collect()
    }

    fn state_of(&self, id: &str, on: Enabled) -> (State, String) {
        let pick = |yes: bool, state: State, yes_note: &str, no_note: &str| {
            if yes {
                (state, yes_note.to_string())
            } else {
                (State::Off, no_note.to_string())
            }
        };
        match id {
            "documents" => (State::On, "Answers quote the documents you imported.".into()),
            "files" => pick(
                on.workspace,
                State::Simulated,
                "A scratch folder of made-up files, not your own folders.",
                "No folder is available.",
            ),
            "browser" => pick(
                on.web,
                State::Simulated,
                "A sandboxed browser over a made-up portal, with no network.",
                "Not started.",
            ),
            "vision" => pick(
                self.desk.is_some(),
                State::Simulated,
                "Only Docket's own test applications on a private display. Your desktop is never captured or controlled.",
                "Only Docket's own test applications on a private display. Your desktop is never captured or controlled.",
            ),
            "computer" => match &self.computer {
                Some(c) => (
                    if c.simulated() { State::Simulated } else { State::On },
                    "One window you select, on a separate display; every step needs your approval. It is not driven from conversation.".into(),
                ),
                None => (
                    State::Off,
                    "Docket cannot click or type in your applications.".into(),
                ),
            },
            "pages" => pick(
                self.pageread.is_some(),
                State::On,
                "A page at an address you type is fetched in a sandbox and quoted.",
                "No page reader is switched on.",
            ),
            "pictures" => pick(
                on.vision,
                State::On,
                "Pictures of those test applications only.",
                "Pictures of those test applications only.",
            ),
            "email" if !on.mail => (
                State::Off,
                "No mailbox. Docket never sends real email.".into(),
            ),
            "email" if self.mail.active().is_ok_and(|(p, ..)| p.kind() == "gmail") => (
                State::On,
                "Gmail, read only. Docket cannot send or change anything there.".into(),
            ),
            "email" => (
                State::Simulated,
                "A made-up mailbox. Nothing is sent to anyone.".into(),
            ),
            "changes" => pick(
                on.actions,
                State::Simulated,
                "Only to the test data above, each after you approve the exact change.",
                "Read only: nothing can be changed.",
            ),
            "reminders" => (
                State::On,
                "They run only while Docket is running, and can only read and notify.".into(),
            ),
            "web" if !super::lookup::available() => (
                State::Unavailable,
                "The part that looks things up is not installed, so nothing is sent to the internet.".into(),
            ),
            "web" => pick(
                on.lookup,
                State::On,
                "Questions that need the internet are sent to outside services, in your words. Weather sends the place.",
                "Nothing you ask is sent to the internet.",
            ),
            "memory" => pick(
                self.embed.is_some(),
                State::On,
                "A local embedding model; vectors are kept in memory only.",
                "A local embedding model; vectors are kept in memory only.",
            ),
            "calculations" => (State::On, "Exact decimal arithmetic on figures that have a source.".into()),
            _ => (
                State::On,
                "Spoken requests take the same path as typed ones; the voice program handles the audio.".into(),
            ),
        }
    }

    /// The desktop's rows.
    pub(super) fn capability_rows(&self, session: &str) -> Vec<serde_json::Value> {
        self.registry(session)
            .into_iter()
            .map(|c| serde_json::json!({"name": c.name, "state": c.state.word(), "note": c.note}))
            .collect()
    }

    /// "What can you do?" and "why can't you …?", answered from the registry. `None`: it is something else.
    pub(super) fn capability_answer(&self, said: &str, session: &str) -> Option<String> {
        let low = said.to_lowercase().replace('\u{2019}', "'");
        let low = low.trim().trim_end_matches(['?', '.', '!']).trim();
        let registry = self.registry(session);
        if matches!(
            low,
            "what can you do"
                | "what can you do for me"
                | "what can you help with"
                | "what can you help me with"
                | "what are you able to do"
        ) {
            let line = |c: &Capability| {
                // The memory row is about the search index; what matters here is that facts can be kept.
                match c.id {
                    "memory" => {
                        "\u{2022} Memory: keeps what you ask me to, once you say yes.".into()
                    }
                    _ => format!("\u{2022} {}: {}", c.name, c.note),
                }
            };
            let can: Vec<String> = registry
                .iter()
                .filter(|c| c.id == "memory" || (c.state.usable() && c.id != "pictures"))
                .map(line)
                .collect();
            let cannot: Vec<String> = registry
                .iter()
                .filter(|c| !c.state.usable() && !matches!(c.id, "memory" | "pictures" | "vision"))
                .map(line)
                .collect();
            let mut text = format!("Here:\n{}", can.join("\n"));
            if !cannot.is_empty() {
                text.push_str(&format!("\n\nNot available here:\n{}", cannot.join("\n")));
            }
            return Some(text);
        }
        let rest = [
            "why can't you ",
            "why cannot you ",
            "why can you not ",
            "why won't you ",
        ]
        .iter()
        .find_map(|p| low.strip_prefix(p))?;
        let words: Vec<&str> = rest.split(|c: char| !c.is_alphanumeric()).collect();
        let any = |list: &[&str]| words.iter().any(|w| list.contains(w));
        let id = [
            ("email", &["email", "emails", "mail", "send", "inbox"][..]),
            ("browser", &["browser", "browse", "website", "portal"][..]),
            ("computer", &["computer", "click", "type", "desktop"][..]),
            ("files", &["file", "files", "folder", "folders"][..]),
            ("web", &["internet", "online", "search", "google"][..]),
            ("pages", &["page", "link", "url"][..]),
            ("reminders", &["remind", "reminder", "alarm", "timer"][..]),
        ]
        .into_iter()
        .find(|(_, list)| any(list))?
        .0;
        let c = registry.iter().find(|c| c.id == id)?;
        let lead = if c.state.usable() {
            format!("{} is available here.", c.name)
        } else {
            format!("{} is not available here.", c.name)
        };
        Some(format!("{lead} {}", c.note))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_goal_on_offer_belongs_to_one_capability_or_to_conversation() {
        const CONVERSATION: [&str; 11] = [
            "statement",
            "unsupported",
            "recall",
            "rephrase",
            "chat",
            "clarify",
            "resume_conversation",
            "task_check",
            "task_report",
            "task_update",
            "many_requests",
        ];
        for goal in GOALS {
            let owners = ENTRIES.iter().filter(|e| e.goals.contains(&goal)).count();
            assert_eq!(owners, usize::from(!CONVERSATION.contains(&goal)), "{goal}");
        }
        for t in tools::REGISTRY {
            let owners = ENTRIES
                .iter()
                .filter(|e| e.prefixes.iter().any(|p| t.id.starts_with(p)))
                .count();
            assert_eq!(owners, 1, "{}", t.id);
        }
    }

    #[test]
    fn what_is_missing_is_named() {
        let none = Enabled::default();
        assert_eq!(missing("read_mail", none), Some(Need::Mail));
        assert_eq!(missing("calculate", none), None);
        let read_only = Enabled {
            mail: true,
            ..Enabled::default()
        };
        assert_eq!(missing("send_reply", read_only), Some(Need::Actions));
    }
}
