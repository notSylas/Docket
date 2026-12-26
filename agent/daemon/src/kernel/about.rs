//! What this running service can and cannot do, and where it keeps things. The desktop shows this as it is, so that
//! nothing is offered that is not switched on.

use super::Kernel;
use axum::extract::{RawQuery, State};
use axum::http::HeaderMap;
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde_json::{json, Value};
use std::sync::Arc;

impl Kernel {
    /// What the model is told about itself, so that it does not answer such questions from its training. Built from what
    /// is switched on; the model cannot find any of it out.
    pub(super) fn self_facts(&self) -> String {
        let gmail =
            self.mail.configured() && self.mail.active().is_ok_and(|(p, ..)| p.kind() == "gmail");
        let said = facts(
            &self.model.name,
            gmail,
            super::lookup::available() && super::lookup::enabled(),
            &[
                (self.workspace.is_some(), " You can also use a scratch folder of test files when this session is allowed to."),
                (self.web.is_some(), " You can also read and propose changes in a sandboxed test portal."),
                (self.pageread.is_some() && self.cognition, " You can also read a web page when the user gives you its address."),
                (self.actions.is_some(), " Changes happen only after the user approves them on screen."),
            ]
            .iter()
            .filter(|(on, _)| *on)
            .map(|(_, said)| *said)
            .collect::<String>(),
        );
        match self.remote_model() {
            false => said,
            true => said.replace(
                "You run on the user's own computer on the open model",
                "You run on a model server on another computer, which the user configured, using the open model",
            ),
        }
    }

    /// The planner was opted into a server that is not this machine.
    fn remote_model(&self) -> bool {
        self.model.via.as_ref().is_some_and(|s| !s.is_loopback())
    }

    fn about(&self, session: &str) -> Value {
        let lookup = super::lookup::enabled();
        let capabilities = self.capability_rows(session);
        json!({
            "experimental": true,
            "data_dir": self.dir.display().to_string(),
            "encrypted": self.vault_on,
            "memory_enabled": self.memory.enabled(session),
            "saved": self.memory.all(session).len(),
            "model": self.model.name,
            "capabilities": capabilities,
            "registry": self.registry(session),
            "never": never(lookup).map(|said| match said {
                "send anything off this computer" if self.remote_model() => {
                    "send anything anywhere but your configured model server"
                }
                said => said,
            }),
        })
    }
}

fn facts(model: &str, gmail: bool, lookup: bool, also: &str) -> String {
    let mail = if gmail {
        " and their Gmail (read only)"
    } else {
        ""
    };
    let internet = if lookup {
        "The program can look up live public information on the internet."
    } else {
        "Internet lookup is off."
    };
    format!(
        "ABOUT YOU, to use when asked about yourself: you are Kivon, the assistant in Docket. You run on the user's own computer on the open model {model}. You can read the documents the user imported into Docket{mail}. You have no access to \
code repositories, to folders or files that were not imported, or to the user's desktop.{also} {internet} You do not know your \
training cut-off date; never state one. What you can do: answer questions about imported documents with quotes; set \
reminders and timers once the user confirms them; remember facts when asked; do arithmetic; tell the time; explain, write \
drafts and talk things through. You cannot send messages or email, open apps or websites, play media, book, order, pay, \
make calls or use a calendar, contacts or to-do list: never say or promise that you did or will. Your general knowledge may \
be out of date; say so when that matters."
    )
}

/// What is never done. With internet lookup on, the words of some questions do leave, so the claim is narrower.
fn never(lookup: bool) -> [&'static str; 5] {
    [
        "send real email",
        "run shell commands",
        "control your desktop or ordinary browser",
        "buy or pay for anything",
        if lookup {
            "send your documents, mail or saved memories to the internet"
        } else {
            "send anything off this computer"
        },
    ]
}

pub(super) async fn get_about(
    State(k): State<Arc<Kernel>>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
) -> Response {
    match k.caller(q, &headers) {
        Ok(session) => Json(k.about(&session)).into_response(),
        Err(r) => r,
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn the_model_is_told_what_it_is_and_what_it_cannot_reach() {
        let said = super::facts("qwen3:14b", false, false, "");
        assert!(said.contains("qwen3:14b") && said.contains("no access to code repositories"));
        assert!(said.contains("Internet lookup is off") && !said.contains("Gmail"));
        assert!(super::facts("m", true, true, "").contains("Gmail (read only)"));
    }

    #[test]
    fn nothing_leaves_is_claimed_only_with_lookup_off() {
        assert!(super::never(false).contains(&"send anything off this computer"));
        assert!(!super::never(true).contains(&"send anything off this computer"));
    }
}
