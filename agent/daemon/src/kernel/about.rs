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
    fn about(&self, session: &str) -> Value {
        let item = |name: &str, state: &str, note: &str| json!({"name": name, "state": state, "note": note});
        let on = |yes: bool| if yes { "on" } else { "off" };
        let mail = match () {
            _ if !self.mail.configured() => {
                item("Email", "off", "No mailbox. Docket never sends real email.")
            }
            _ if self.mail.active().is_ok_and(|(p, ..)| p.kind() == "gmail") => item(
                "Email",
                "on",
                "Gmail, read only. Docket cannot send or change anything there.",
            ),
            _ => item(
                "Email",
                "simulated",
                "A made-up mailbox. Nothing is sent to anyone.",
            ),
        };
        let workspace = self.workspace.as_ref().is_some_and(|w| w.may_read(session));
        let vision = self.web.as_ref().is_some_and(|w| w.vision().is_some());
        let capabilities = vec![
            item("Ask your documents", "on", "Answers quote the documents you imported."),
            item("Workspace files", if workspace { "simulated" } else { "off" },
                 if workspace { "A scratch folder of made-up files, not your own folders." } else { "No folder is available." }),
            item("Browser", if self.web.is_some() { "simulated" } else { "off" },
                 if self.web.is_some() { "A sandboxed browser over a made-up portal, with no network." } else { "Not started." }),
            item("Test applications on screen", if self.desk.is_some() { "simulated" } else { "off" },
                 "Only Docket's own test applications on a private display. Your desktop is never captured or controlled."),
            item("Looking at pictures", on(vision), "Pictures of those test applications only."),
            mail,
            item("Changes", if self.actions.is_some() { "simulated" } else { "off" },
                 if self.actions.is_some() { "Only to the test data above, each after you approve the exact change." } else { "Read only: nothing can be changed." }),
            item("Reminders and watches", "on", "They run only while Docket is running, and can only read and notify."),
            item("Meaning-based memory search", on(self.embed.is_some()), "A local embedding model; vectors are kept in memory only."),
        ];
        json!({
            "experimental": true,
            "data_dir": self.dir.display().to_string(),
            "encrypted": self.vault_on,
            "memory_enabled": self.memory.enabled(session),
            "saved": self.memory.all(session).len(),
            "model": self.model.name,
            "capabilities": capabilities,
            "never": ["send real email", "run shell commands", "control your desktop or ordinary browser", "buy or pay for anything", "send anything off this computer"],
        })
    }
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
