//! Dispatch of the analysis and simulated-mail tools for one turn: policy and argument provenance first, then the
//! adapter, then an answer composed by code. Adapters receive resolved, typed values, never the request to interpret.

use super::compose::{self, Composed, Objective};
use super::interpret;
use super::mail::{self, Found, Mailbox, Thread};
use super::model::ModelError;
use super::provider::{self, MailError};
use super::{
    browser, provenance, semantics, Arg, Context, Evidence, Origin, Run, Status, Turn, TurnRequest,
};
use crate::library_reads::{ReadError, ReadState};
use crate::worker::CallOpts;
use docket_proto::api::Citation;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

/// Words that point at a message already shown.
const POINTING: [&str; 14] = [
    "that", "this", "it", "its", "sender", "they", "them", "their", "earlier", "previous",
    "thread", "she", "he", "same",
];
/// Which read a mail-only request asks for, as `(tool, show)`. `None`: it asks for a change.
fn mail_request(said: &str, in_hand: bool) -> Option<(&'static str, &'static str)> {
    let lower = said.to_lowercase();
    let words: Vec<&str> = lower
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .collect();
    let has = |set: &[&str]| words.iter().any(|w| set.contains(w));
    let first = words
        .iter()
        .find(|w| {
            ![
                "please", "can", "could", "would", "you", "now", "and", "then", "just", "ok",
                "okay",
            ]
            .contains(w)
        })
        .copied()
        .unwrap_or_default();
    let change = [
        "send",
        "reply",
        "respond",
        "draft",
        "write",
        "compose",
        "forward",
        "delete",
        "archive",
        "mark",
        "label",
        "move",
        "unsubscribe",
        "trash",
    ];
    if semantics::external_write(said) || (change.contains(&first) && !lower.contains("send me")) {
        return None;
    }
    // Words that point at one email, not at the mailbox.
    let one = has(&["about", "thread"]) || has(&POINTING);
    let shown = has(&["show", "open", "read"]) && has(&["thread", "conversation"]);
    Some(if shown || has(&["whole", "entire", "full", "history"]) {
        ("mail.read", "history")
    } else if has(&["deadline", "deadlines", "due"]) {
        if one || (in_hand && !has(&["deadlines"])) {
            ("mail.read", "deadlines")
        } else {
            ("mail.attention", "deadlines")
        }
    } else if has(&["attention", "important", "urgent", "priority"])
        || (has(&["emails"]) && has(&["need", "needs"]))
    {
        ("mail.attention", "attention")
    } else if has(&[
        "ask",
        "asks",
        "asking",
        "asked",
        "want",
        "wants",
        "need",
        "needs",
        "expect",
        "expects",
        "expecting",
        "requesting",
    ]) {
        ("mail.read", "expectation")
    } else if has(&["change", "changes", "changed"]) {
        ("mail.read", "changes")
    } else if has(&["attachment", "attachments", "attached"]) {
        ("mail.read", "attachment")
    } else if !one
        && mail::specific_words(said)
            .iter()
            .all(|w| NOT_IDENTIFYING.contains(&w.as_str()))
    {
        ("mail.attention", "attention")
    } else {
        ("mail.search", "latest")
    })
}

const ORDINALS: [&str; 5] = ["first", "second", "third", "fourth", "fifth"];
/// Request words that happen to occur in subjects but identify no message.
const NOT_IDENTIFYING: [&str; 40] = [
    "sender",
    "expect",
    "change",
    "changed",
    "requirements",
    "deadline",
    "deadlines",
    "reply",
    "preview",
    "local",
    "prepare",
    "write",
    "draft",
    "saying",
    "tell",
    "say",
    "compare",
    "with",
    "project",
    "document",
    "explain",
    "previous",
    "earlier",
    "attention",
    "important",
    "need",
    "needs",
    "any",
    "there",
    "did",
    "have",
    "has",
    "they",
    "their",
    "them",
    "without",
    "sending",
    "anything",
    "their",
    "back",
];

pub(super) struct MailArgs {
    pub show: String,
    pub about: Option<String>,
    pub account: Option<String>,
    pub message: Option<String>,
    pub body: Option<String>,
    pub document: Option<String>,
    /// A thread the resolver already settled from the record and the mailbox. Never filled from model text.
    pub thread: Option<String>,
}

impl MailArgs {
    pub fn from(args: &BTreeMap<String, String>) -> Self {
        let get = |k: &str| args.get(k).cloned();
        Self {
            show: get("show").unwrap_or_default(),
            about: get("about"),
            account: get("account"),
            message: get("message"),
            body: get("body"),
            document: get("document"),
            thread: None,
        }
    }
}

enum Pick<'a> {
    Thread(Thread<'a>, Origin),
    Ask(String),
    Several(Vec<Thread<'a>>),
}

/// The threads recorded answers were about, newest answer first.
fn recorded(context: &Context) -> Vec<(String, Vec<String>)> {
    context
        .actions()
        .filter(|(_, a)| !a.entities.is_empty())
        .map(|(_, a)| (a.id.clone(), a.entities.clone()))
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
        .collect()
}

/// The messages an answer drew on, as sources the user can open: newest first, a handful.
fn mail_sources(mb: &Mailbox, used: &[(String, String)]) -> Vec<Citation> {
    let mut found: Vec<(&str, &mail::Message)> = used
        .iter()
        .filter_map(|(a, id)| mb.message(a, id).map(|m| (a.as_str(), m)))
        .collect();
    found.sort_by(|a, b| b.1.date.cmp(&a.1.date));
    found.dedup_by(|a, b| a.1.id == b.1.id);
    found
        .into_iter()
        .take(8)
        .map(|(account, m)| Citation {
            label: format!("[email {}]", m.id),
            source_display_name: format!(
                "Email from {}, {}: {}",
                mail::person(&m.from),
                mail::day(&m.date),
                m.subject
            ),
            chunk_id: m.id.clone(),
            excerpt: format!(
                "From: {}\n{}",
                m.from,
                m.body.chars().take(600).collect::<String>()
            ),
            source_id: Some("mail".into()),
            evidence_version_id: Some(format!("mail:{account}:{}", mail::fingerprint(m))),
            resolved_chunk_id: None,
            note: None,
        })
        .collect()
}

/// Which thread is meant. Entities and the user's own words decide; `about` helps only with words somebody said.
fn pick<'a>(
    mb: &'a Mailbox,
    context: &Context,
    said: &str,
    args: &MailArgs,
    account: Option<&str>,
) -> Pick<'a> {
    let history = recorded(context);
    let w: Vec<String> = said
        .to_lowercase()
        .split(|c: char| !(c.is_alphanumeric() || c == '\''))
        .filter(|w| !w.is_empty())
        .map(|w| w.trim_end_matches("'s").to_string())
        .collect();
    let from_context = |key: &str, action: &str| {
        mb.thread(key).map(|t| {
            Pick::Thread(
                t,
                Origin::ContextReference {
                    action: action.to_string(),
                },
            )
        })
    };

    // "the second one" of a list just shown.
    if let Some(n) = ORDINALS.iter().position(|o| w.iter().any(|x| x == o)) {
        if let Some((action, keys)) = history.iter().find(|(_, k)| k.len() > 1) {
            if let Some(p) = keys.get(n).and_then(|k| from_context(k, action)) {
                return p;
            }
        }
    }
    let identifying: Vec<String> = mail::specific_words(said)
        .into_iter()
        .filter(|x| !NOT_IDENTIFYING.contains(&x.as_str()))
        .collect();
    let pointing = w.iter().any(|x| POINTING.contains(&x.as_str()));
    let newest = w
        .iter()
        .any(|x| ["latest", "newest", "recent", "last"].contains(&x.as_str()));
    let stem = |x: &str| x.chars().take(5).collect::<String>();
    let wanted: Vec<String> = identifying.iter().map(|x| stem(x)).collect();
    let head: Vec<Thread> = mb
        .threads(account)
        .into_iter()
        .filter(|t| {
            t.messages
                .iter()
                .flat_map(|m| {
                    mail::specific_words(&format!("{} {}", m.subject, mail::person(&m.from)))
                })
                .any(|x| wanted.contains(&stem(&x)))
        })
        .collect();
    let current = history
        .first()
        .and_then(|(a, k)| k.first().map(|k| (a.clone(), k.clone())));
    if let Some((action, key)) = &current {
        // What was just discussed stands unless the words plainly name something else.
        if head.is_empty() || (pointing && head.iter().any(|t| t.key() == *key)) {
            let spoke_of_mail = semantics::about_mail(said) || w.iter().any(|x| x == "message");
            let answering = w
                .iter()
                .any(|x| ["reply", "draft", "respond", "response"].contains(&x.as_str()));
            if pointing
                || spoke_of_mail
                || answering
                || args.show == "deadlines"
                || semantics::leans(said, false)
            {
                if let Some(p) = from_context(key, action) {
                    return p;
                }
            }
        }
    }
    if let Some(people) = mb.ambiguous_person(said) {
        return Pick::Ask(format!("Do you mean {}?", people.join(" or ")));
    }
    if !head.is_empty() {
        return match mb.find(&identifying.join(" "), account, newest) {
            Found::One(t) => Pick::Thread(t, Origin::UserRequest),
            Found::Several(v) => Pick::Several(v),
            Found::None => Pick::Ask("Which email do you mean?".into()),
        };
    }
    // The model's description, limited to words the user or an earlier result used.
    let heard = format!(
        "{said} {}",
        context
            .turns
            .iter()
            .filter_map(|t| t.action.as_ref())
            .map(|a| a.brief.as_str())
            .collect::<Vec<_>>()
            .join(" ")
    )
    .to_lowercase();
    let described: Vec<String> = args
        .about
        .as_deref()
        .map(mail::specific_words)
        .unwrap_or_default()
        .into_iter()
        .filter(|x| heard.contains(x.as_str()))
        .collect();
    let text = if described.is_empty() {
        identifying.join(" ")
    } else {
        described.join(" ")
    };
    match mb.find(&text, account, newest) {
        Found::One(t) => Pick::Thread(t, Origin::ModelProposed),
        Found::Several(v) => Pick::Several(v),
        Found::None => match mb
            .threads(account)
            .into_iter()
            .find(|t| !t.newsletter())
            .filter(|_| newest && identifying.is_empty())
        {
            Some(t) => Pick::Thread(t, Origin::UserRequest),
            None => Pick::Ask("Which email do you mean? Name the sender or the subject.".into()),
        },
    }
}

impl Run<'_> {
    /// Wait for a tool, unless the turn is cancelled or replaced first.
    async fn unless_stopped<T>(&self, work: impl std::future::Future<Output = T>) -> Option<T> {
        tokio::select! {
            _ = self.active.model.cancelled() => None,
            out = work => Some(out),
        }
    }

    /// `documents.analyze`: read by the daemon itself in native mode, else (and for what it cannot read) by the worker.
    async fn analyze(&self, params: Value) -> Result<Vec<Value>, &'static str> {
        let documents = |v: Value| v["documents"].as_array().cloned().unwrap_or_default();
        let native = match &self.k.library {
            Some(library) => match library.state().await {
                ReadState::Ready => Some(library),
                // A removal another writer keeps unfinished: nothing is analysed until it is done.
                ReadState::Held => return Err("the document engine did not answer"),
                ReadState::Worker => None,
            },
            None => None,
        };
        if let Some(library) = native {
            match self
                .unless_stopped(library.analyze(&params, self.k.call_timeout))
                .await
            {
                None => return Err("cancelled"),
                Some(Ok(v)) => return Ok(documents(v)),
                Some(Err(ReadError::Unsupported)) => {}
                Some(Err(_)) => return Err("the document engine did not answer"),
            }
        }
        if !self
            .k
            .worker
            .meta()
            .features
            .iter()
            .any(|f| f == "documents.analyze.v1")
        {
            return Err("this document engine cannot analyse");
        }
        let call = self.k.worker.call(
            "documents.analyze",
            params,
            CallOpts::soft(self.k.call_timeout),
        );
        match self.unless_stopped(call).await {
            None => Err("cancelled"),
            Some(Ok(v)) => Ok(documents(v)),
            Some(Err(_)) => Err("the document engine did not answer"),
        }
    }

    /// Whether the library holds evidence about what was asked, so that it must not be answered from general knowledge.
    pub(super) async fn library_covers(&self, said: &str) -> bool {
        let Ok(docs) = self
            .analyze(json!({"mode": "coverage", "query": said}))
            .await
        else {
            return false;
        };
        let definite = semantics::definite(said);
        docs.iter().any(|d| {
            let n = |k: &str| d[k].as_u64().unwrap_or(0);
            let (matched, wanted, title) = (n("matched"), n("wanted").max(1), n("title_matched"));
            let most = matched * 5 >= wanted * 3;
            (matched >= 3 && most) || (definite && (title >= 2 || (matched >= 2 && most)))
        })
    }

    /// Whether any document holds any word of what was asked: enough to be worth searching, not evidence of anything.
    pub(super) async fn library_mentions(&self, said: &str) -> bool {
        self.analyze(json!({"mode": "coverage", "query": said}))
            .await
            .is_ok_and(|docs| {
                docs.iter()
                    .any(|d| d["matched"].as_u64().is_some_and(|n| n > 0))
            })
    }

    /// Whether one passage or table holds two words of what was asked, or the only one: enough to answer from the
    /// documents or say they do not settle it, rather than from general knowledge.
    pub(super) async fn library_bears(&self, said: &str) -> bool {
        self.analyze(json!({"mode": "coverage", "query": said}))
            .await
            .is_ok_and(|docs| {
                docs.iter().any(|d| {
                    let n = |k: &str| d[k].as_u64().unwrap_or(0);
                    n("matched") >= 2 || (n("matched") == 1 && n("wanted") == 1)
                })
            })
    }

    pub(super) async fn observe(
        &mut self,
        turn: &mut Turn,
        context: &Context,
        objective: &str,
        document: Option<&str>,
    ) {
        let goal = match objective {
            "possibilities" => Objective::Possibilities,
            "recommendation" => Objective::Recommendation,
            _ => Objective::Observations,
        };
        let Ok(inventory) = self.inventory().await else {
            return self.end(
                turn,
                Status::Failed,
                "I couldn't read the library just now.",
            );
        };
        // The documents the last document answer rested on: what "here" means, and what "next" moves past.
        let discussed: Vec<String> = context
            .actions()
            .filter(|(_, a)| {
                a.evidence
                    .iter()
                    .any(|e| !e.version_id.starts_with("mail:"))
            })
            .last()
            .map(|(_, a)| {
                a.evidence
                    .iter()
                    .filter(|e| !e.version_id.starts_with("mail:"))
                    .map(|e| e.name.clone())
                    .collect()
            })
            .unwrap_or_default();
        let named: Vec<&(String, String)> = inventory
            .iter()
            .filter(|(_, n)| {
                provenance::names_document(&turn.original, n)
                    || document.is_some_and(|d| {
                        provenance::names_document(&turn.original, d)
                            && provenance::name_words(d) == provenance::name_words(n)
                    })
            })
            .collect();
        let narrowed: Vec<&(String, String)> = if goal == Objective::Recommendation {
            vec![]
        } else if !named.is_empty() {
            named
        } else if let Some(one) = part_named(&inventory, &turn.original) {
            vec![one]
        } else {
            inventory
                .iter()
                .filter(|(_, n)| discussed.contains(n))
                .collect()
        };
        let origin = if narrowed.is_empty() {
            Origin::Config
        } else {
            Origin::UserRequest
        };
        let mut args = BTreeMap::from([(
            "objective".to_string(),
            Arg::new(objective, Origin::UserRequest),
        )]);
        if !narrowed.is_empty() {
            args.insert(
                "document".into(),
                Arg::new(
                    narrowed
                        .iter()
                        .map(|d| d.1.clone())
                        .collect::<Vec<_>>()
                        .join(", "),
                    origin,
                ),
            );
        }
        if !self.dispatch(turn, "documents.observe", args) {
            return;
        }
        let mut ids: Vec<&String> = narrowed.iter().map(|d| &d.0).collect();
        // The client's selection bounds what is analysed, not only what may be named.
        if ids.is_empty() && self.authz.selected() {
            let mut permitted: Vec<&(String, String)> = inventory.iter().collect();
            permitted.sort_by_key(|d| d.1.to_lowercase());
            ids = permitted.iter().take(50).map(|d| &d.0).collect();
            if ids.is_empty() {
                return self.finish(
                    turn,
                    Status::Abstained,
                    "No document you selected can be read just now.",
                );
            }
        }
        let params = if ids.is_empty() {
            json!({"mode": "analyze"})
        } else {
            json!({"mode": "analyze", "ids": ids})
        };
        let docs = match self.analyze(params).await {
            Ok(d) => d,
            Err(why) => {
                return self.finish(
                    turn,
                    Status::Failed,
                    &format!("I couldn't analyse the files: {why}."),
                )
            }
        };
        // Files whose observations this conversation has already been given.
        let reported: Vec<String> = context
            .actions()
            .filter(|(_, a)| {
                a.args
                    .get("objective")
                    .is_some_and(|o| o.value == "observations")
            })
            .flat_map(|(_, a)| a.evidence.iter().map(|e| e.name.clone()))
            .collect();
        let out = compose::analysis(
            &docs,
            goal,
            if goal == Objective::Possibilities {
                &reported
            } else {
                &discussed
            },
        );
        let mut evidence = vec![];
        let mut citations = vec![];
        for (i, chunk) in &out.cited {
            let Some(c) = docs[*i]["citations"]
                .as_array()
                .into_iter()
                .flatten()
                .find(|c| c["chunk_id"] == chunk.as_str())
            else {
                continue;
            };
            let document_id = c["document_id"].as_str().unwrap_or_default().to_string();
            let Ok(c) = serde_json::from_value::<Citation>(c.clone()) else {
                continue;
            };
            if let Some(v) = &c.evidence_version_id {
                if !evidence.iter().any(|e: &Evidence| e.chunk_id == c.chunk_id) {
                    evidence.push(Evidence {
                        chunk_id: c.chunk_id.clone(),
                        version_id: v.clone(),
                        document_id,
                        name: c.source_display_name.clone(),
                    });
                    citations.push(c);
                }
            }
        }
        if let Some(a) = &mut turn.action {
            a.values = provenance::figures(&out.text);
            a.evidence = evidence;
            a.brief = format!("{objective} about {}", out.documents.join(", "));
        }
        turn.citations = citations;
        turn.grounding = "documents".into();
        let text = match self.worded(turn, &out.observed).await {
            Some(summary) => format!(
                "In short, worded by the model from the items below: {summary}\n\n{}",
                out.text
            ),
            None => out.text,
        };
        if !self.stopped() {
            self.finish(turn, Status::Answered, &text);
        }
    }

    /// A bounded copy of the selected account, fetched off the async threads and abandoned on cancel.
    pub(super) async fn snapshot(
        &mut self,
        turn: &mut Turn,
        context: &Context,
        tool: &str,
        about: Option<&str>,
    ) -> Result<(Mailbox, u64), MailError> {
        let (p, limits, epoch) = self.k.mail.active()?;
        if p.kind() != "simulated" {
            turn.source_account = p.identities()?.first().map(|i| i.account.clone());
        }
        let words: Vec<String> = if tool == "mail.attention" {
            vec![]
        } else {
            mail::specific_words(&format!("{} {}", turn.original, about.unwrap_or_default()))
                .into_iter()
                .filter(|w| {
                    !NOT_IDENTIFYING.contains(&w.as_str()) && !POINTING.contains(&w.as_str())
                })
                .collect()
        };
        let known: Vec<(String, String)> = recorded(context)
            .into_iter()
            .flat_map(|(_, keys)| keys)
            .filter_map(|k| {
                k.strip_prefix("mail:")
                    .and_then(|k| k.split_once(':'))
                    .map(|(a, t)| (a.to_string(), t.to_string()))
            })
            .collect();
        let cancel = Arc::new(AtomicBool::new(false));
        let flag = cancel.clone();
        let work = tokio::task::spawn_blocking(move || {
            provider::snapshot(&*p, &words, &known, limits, &flag)
        });
        match self.unless_stopped(work).await {
            None => {
                cancel.store(true, Ordering::SeqCst);
                Err(MailError::Cancelled)
            }
            Some(done) => done
                .map_err(|_| MailError::Unavailable)?
                .map(|mb| (mb, epoch)),
        }
    }

    /// A plain wording of the observations, only if it adds nothing to them. Any failure leaves the computed list.
    pub(super) async fn worded(&mut self, turn: &mut Turn, observed: &[String]) -> Option<String> {
        if !self.k.interpret || observed.len() < 2 || self.stopped() {
            return None;
        }
        self.send("phase", json!({"phase": "wording"}));
        let _one = self.generation().await?;
        let got = self
            .k
            .model
            .chat(
                interpret::messages(&observed.join("\n")),
                None,
                interpret::MAX_TOKENS,
                &self.active.model,
            )
            .await;
        if !matches!(got, Err(ModelError::Budget)) {
            self.calls += 1;
        }
        let summary = interpret::accept(&got.ok()?, observed);
        if summary.is_none() {
            turn.notes.push(
                "the model's wording added something the figures do not say, so it was not used"
                    .into(),
            );
        }
        summary
    }

    fn publish_mail(&mut self, turn: &mut Turn, mb: &Mailbox, out: Composed, status: Status) {
        if let Some(a) = &mut turn.action {
            a.evidence = out
                .messages
                .iter()
                .filter_map(|(account, id)| {
                    mb.message(account, id).map(|m| Evidence {
                        document_id: String::new(),
                        chunk_id: m.id.clone(),
                        version_id: format!("mail:{account}:{}", mail::fingerprint(m)),
                        name: m.subject.clone(),
                    })
                })
                .collect();
            a.values = provenance::figures(&out.text);
            a.entities = out.threads;
            a.brief = out.brief;
        }
        turn.citations = mail_sources(mb, &out.messages);
        turn.grounding = "email".into();
        let text = if mb.note.is_empty() {
            out.text
        } else {
            format!("{}\n{}", out.text, mb.note)
        };
        self.finish(turn, status, &text);
    }

    /// A turn the client marked as being about mail: read or searched by the words alone, with no model, and never
    /// answered from documents or the web, remembered, or turned into a change.
    pub(super) async fn mail_only(
        &mut self,
        req: &TurnRequest,
        turn: &mut Turn,
        context: &Context,
    ) {
        turn.path = "mail".into();
        if !self.k.mail.configured() || matches!(self.k.mail.active(), Err(MailError::NotConnected))
        {
            return self.end(turn, Status::Failed, "No mail account is connected, so there is no mail to read. Connect Gmail and ask again.");
        }
        let Some((tool, show)) = mail_request(&turn.normalized, one_thread_in_hand(context)) else {
            return self.end(turn, Status::Denied, "With Gmail selected I can only read and search your mail, so nothing has been sent, changed or deleted.");
        };
        let args = MailArgs::from(&BTreeMap::from([("show".to_string(), show.to_string())]));
        self.mail_tool(req, turn, context, tool, args).await;
    }

    pub(super) async fn mail_tool(
        &mut self,
        req: &TurnRequest,
        turn: &mut Turn,
        context: &Context,
        tool: &str,
        args: MailArgs,
    ) {
        let (mb, epoch) = match self
            .snapshot(turn, context, tool, args.about.as_deref())
            .await
        {
            Ok(got) => got,
            Err(MailError::Cancelled) => {
                return self.end(
                    turn,
                    Status::Cancelled,
                    "That was cancelled, so there is no answer.",
                )
            }
            Err(why) => {
                return self.end(
                    turn,
                    Status::Failed,
                    &format!("I can't read mail: {}.", why.say()),
                )
            }
        };
        // Disconnected while it was being read: nothing of it is used.
        if self.k.mail.epoch() != epoch {
            return self.end(
                turn,
                Status::Failed,
                "The mail account was disconnected, so I haven't used it.",
            );
        }
        // Policy: the account decides what may be read, whatever was proposed.
        let wanted = args.account.as_deref().map(str::to_lowercase);
        if mb.restricted_named(&turn.original).is_some()
            || wanted
                .as_deref()
                .and_then(|a| mb.accounts.get(a))
                .is_some_and(|a| !a.granted)
        {
            turn.notes
                .push("an account this session may not read".into());
            return self.end(
                turn,
                Status::Denied,
                "I'm not allowed to read that account, so I haven't.",
            );
        }
        let account = mb.named(&turn.original).map(String::from);
        // An id is usable only if a recorded result or the user supplied it. Anything else the planner put there is
        // dropped, and the message is chosen from the user's words and the conversation, as if it had said nothing.
        let mut by_id = None;
        let given = args.message.as_ref().filter(|id| {
            (id.chars().any(|c| c.is_ascii_digit()) && turn.original.contains(id.as_str()))
                || context
                    .actions()
                    .flat_map(|(_, a)| a.evidence.iter())
                    .any(|e| e.chunk_id == **id && e.version_id.starts_with("mail:"))
                || context.actions().any(|(_, a)| a.entities.contains(*id))
        });
        if args.message.is_some() && given.is_none() {
            turn.notes
                .push("a message id nobody gave was not used".into());
        }
        if let Some(id) = given {
            by_id = mb
                .threads(account.as_deref())
                .into_iter()
                .find(|t| t.key() == *id || t.messages.iter().any(|m| m.id == *id));
            if by_id.is_none() {
                return self.end(
                    turn,
                    Status::Failed,
                    "That message is not in a mailbox I can read.",
                );
            }
        }
        let mut recorded = BTreeMap::new();
        if let Some(a) = &account {
            recorded.insert(
                "account".to_string(),
                Arg::new(a.clone(), Origin::UserRequest),
            );
        }
        if !args.show.is_empty() {
            recorded.insert(
                "show".to_string(),
                Arg::new(args.show.clone(), Origin::ModelProposed),
            );
        }

        // Tools over the whole mailbox.
        let thread_scoped = args.show == "deadlines"
            && tool == "mail.attention"
            && (turn
                .original
                .to_lowercase()
                .split(|c: char| !c.is_alphanumeric())
                .any(|w| POINTING.contains(&w))
                || (turn
                    .original
                    .to_lowercase()
                    .split(|c: char| !c.is_alphanumeric())
                    .any(|w| w == "deadline")
                    && one_thread_in_hand(context)));
        // "The deadline" is one thing: the one in the email in hand. Only a request for deadlines in general goes across
        // the mailbox, and when nothing says which, it is asked, not searched for.
        let words: Vec<String> = turn
            .original
            .to_lowercase()
            .split(|c: char| !c.is_alphanumeric())
            .map(String::from)
            .collect();
        let broad = words.iter().any(|w| {
            [
                "deadlines",
                "emails",
                "inbox",
                "mail",
                "all",
                "any",
                "everything",
                "other",
            ]
            .contains(&w.as_str())
        });
        let one_deadline = args.show == "deadlines"
            && words.iter().any(|w| w == "deadline" || w == "due")
            && !broad;
        if tool == "mail.attention"
            && one_deadline
            && !context.turns.is_empty()
            && recorded_thread(context).is_none_or(|_| !one_thread_in_hand(context))
        {
            return self.end(turn, Status::NeedsClarification, "Which deadline do you mean? Name the email or the document, or ask for all the deadlines in your mail.");
        }
        match tool {
            "mail.accounts" => {
                if self.dispatch(turn, tool, recorded) {
                    self.publish_mail(turn, &mb, compose::accounts(&mb), Status::Answered);
                }
                return;
            }
            "mail.attention" if !thread_scoped || recorded_thread(context).is_none() => {
                if !self.dispatch(turn, tool, recorded) {
                    return;
                }
                let scope = account.as_deref();
                let out = match args.show.as_str() {
                    "deadlines" => compose::all_deadlines(&mb, scope),
                    "most_important" => compose::needs_attention(&mb, scope, true),
                    _ => compose::needs_attention(&mb, scope, false),
                };
                return self.publish_mail(turn, &mb, out, Status::Answered);
            }
            _ => {}
        }

        if by_id.is_none() {
            by_id = args.thread.as_deref().and_then(|k| mb.thread(k));
        }
        let picked = match by_id {
            Some(t) => Pick::Thread(t, Origin::UserRequest),
            None => pick(&mb, context, &turn.original, &args, account.as_deref()),
        };
        let thread = match picked {
            Pick::Thread(t, origin) => {
                recorded.insert("thread".to_string(), Arg::new(t.key(), origin));
                t
            }
            Pick::Ask(question) => return self.end(turn, Status::NeedsClarification, &question),
            Pick::Several(threads) => {
                if self.dispatch(turn, "mail.search", recorded) {
                    let out =
                        compose::list(&threads, "More than one thread fits. Which do you mean?");
                    self.publish_mail(turn, &mb, out, Status::Answered);
                }
                return;
            }
        };
        match tool {
            "mail.reply_preview" => {
                let body = args.body.unwrap_or_default();
                // The body is model text: a figure or date in it must have been said or be in the thread.
                let source = format!(
                    "{} {}",
                    turn.original,
                    thread
                        .messages
                        .iter()
                        .map(|m| m.body.as_str())
                        .collect::<Vec<_>>()
                        .join(" ")
                );
                // Or be in an answer the files gave earlier in this conversation, which the preview then says.
                let findings = mail::findings(&context.turns);
                let traced = provenance::trace(&body, &source, &findings);
                let invented = traced.iter().any(|(_, o)| *o == Origin::Unresolved);
                let (used, from_files) = mail::used_findings(&context.turns, &traced);
                let stray = body.split_whitespace().any(|w| {
                    w.contains('@')
                        && !source.contains(w.trim_matches(|c: char| !c.is_alphanumeric()))
                });
                if invented || stray {
                    turn.notes
                        .push("the draft added details nobody gave".into());
                    return self.end(turn, Status::NeedsClarification, "My draft would have added details you didn't give. What should the reply say?");
                }
                recorded.insert(
                    "body".to_string(),
                    Arg::new(body.clone(), Origin::ModelProposed),
                );
                if self.dispatch(turn, tool, recorded) {
                    let mut out = compose::preview(&thread, &body);
                    out.text.push_str(&from_files);
                    if let Some(a) = &mut turn.action {
                        // Revoking a file the draft took a figure from takes the draft with it.
                        a.derived_from = used;
                    }
                    self.publish_mail(turn, &mb, out, Status::Answered);
                }
            }
            "mail.compare" => {
                self.compare(req, turn, &mb, &thread, args.document.as_deref(), recorded)
                    .await
            }
            "mail.search" => {
                if self.dispatch(turn, tool, recorded) {
                    self.publish_mail(turn, &mb, compose::latest(&thread), Status::Answered);
                }
            }
            _ => {
                if args.show == "view" {
                    return self.view(turn, &mb, &thread, recorded).await;
                }
                if !self.dispatch(turn, "mail.read", recorded) {
                    return;
                }
                let said = turn.original.to_lowercase();
                let progress = [
                    "outstanding",
                    "already done",
                    "have i done",
                    "still to do",
                    "left to do",
                ]
                .iter()
                .any(|w| said.contains(w));
                let out = match args.show.as_str() {
                    "latest" | "history" | "expectation" | "changes" if progress => {
                        compose::status(&thread)
                    }
                    "history" => compose::history(&thread),
                    "expectation" => compose::expectation(&thread),
                    "changes" => compose::changes(&thread),
                    "deadlines" => compose::thread_deadlines(&thread),
                    "attachment" => match compose::attachment(&thread, "") {
                        Some(o) => o,
                        // "What have they sent over?" can be read as asking for a file. Unless a file was what was asked
                        // for, what they said is the answer.
                        None if !["attach", "file", "document", "pdf", "enclos"]
                            .iter()
                            .any(|w| said.contains(w)) =>
                        {
                            compose::latest(&thread)
                        }
                        None => {
                            return self.finish(
                                turn,
                                Status::Failed,
                                "That thread has no attachment.",
                            )
                        }
                    },
                    _ => compose::latest(&thread),
                };
                self.publish_mail(turn, &mb, out, Status::Answered);
            }
        }
    }

    async fn compare(
        &mut self,
        _req: &TurnRequest,
        turn: &mut Turn,
        mb: &Mailbox,
        thread: &Thread<'_>,
        document: Option<&str>,
        mut recorded: BTreeMap<String, Arg>,
    ) {
        let Ok(inventory) = self.inventory().await else {
            return self.end(
                turn,
                Status::Failed,
                "I couldn't read the library just now.",
            );
        };
        let named = inventory.iter().find(|(_, n)| {
            provenance::names_document(&turn.original, n)
                || document.is_some_and(|d| {
                    provenance::names_document(&turn.original, d)
                        && provenance::name_words(d) == provenance::name_words(n)
                })
        });
        let chosen = match named {
            Some((id, name)) => Some((id.clone(), name.clone())),
            None => {
                // The document sharing most words with the thread; a tie is not broken by guessing.
                let query: String = thread
                    .messages
                    .iter()
                    .map(|m| format!("{} {}", m.subject, m.body))
                    .collect::<Vec<_>>()
                    .join(" ")
                    .chars()
                    .take(4000)
                    .collect();
                let docs = self
                    .analyze(json!({"mode": "coverage", "query": query}))
                    .await
                    .unwrap_or_default();
                let score = |d: &Value| {
                    (
                        d["matched"].as_u64().unwrap_or(0),
                        d["title_matched"].as_u64().unwrap_or(0),
                    )
                };
                let mut prose: Vec<&Value> = docs
                    .iter()
                    .filter(|d| d["tabular"] != true && d["matched"].as_u64().unwrap_or(0) >= 3)
                    .collect();
                prose.sort_by_key(|d| std::cmp::Reverse(score(d)));
                prose
                    .first()
                    .filter(|d| prose.get(1).is_none_or(|o| score(o) < score(d)))
                    .and_then(|d| {
                        Some((
                            d["document_id"].as_str()?.to_string(),
                            d["name"].as_str()?.to_string(),
                        ))
                    })
            }
        };
        let Some((id, name)) = chosen else {
            return self.end(
                turn,
                Status::NeedsClarification,
                "Which document should I compare it with?",
            );
        };
        recorded.insert(
            "document".into(),
            Arg::new(
                name.clone(),
                if named.is_some() {
                    Origin::UserRequest
                } else {
                    Origin::Config
                },
            ),
        );
        if !self.dispatch(turn, "mail.compare", recorded) {
            return;
        }
        let docs = match self.analyze(json!({"mode": "analyze", "ids": [id]})).await {
            Ok(d) => d,
            Err(why) => {
                return self.finish(
                    turn,
                    Status::Failed,
                    &format!("I couldn't read {name}: {why}."),
                )
            }
        };
        let Some(doc) = docs.first() else {
            return self.finish(turn, Status::Failed, &format!("I couldn't read {name}."));
        };
        let citations: Vec<Citation> = doc["citations"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|c| serde_json::from_value(c.clone()).ok())
            .collect();
        let stated = if doc["sentences"].as_array().is_some_and(|a| !a.is_empty()) {
            &doc["sentences"]
        } else {
            &doc["items"]
        };
        let items: Vec<(String, String)> = stated
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|i| {
                let chunk = i["chunk_ids"][0].as_str()?;
                let label = citations
                    .iter()
                    .find(|c| c.chunk_id == chunk)?
                    .label
                    .clone();
                Some((i["text"].as_str()?.to_string(), label))
            })
            .collect();
        let out = compose::compare(thread, &name, &items);
        let used: Vec<&Citation> = citations
            .iter()
            .filter(|c| out.text.contains(&c.label))
            .collect();
        let extra: Vec<Evidence> = used
            .iter()
            .filter_map(|c| {
                c.evidence_version_id.as_ref().map(|v| Evidence {
                    chunk_id: c.chunk_id.clone(),
                    version_id: v.clone(),
                    document_id: doc["document_id"].as_str().unwrap_or_default().into(),
                    name: c.source_display_name.clone(),
                })
            })
            .collect();
        turn.citations = used
            .into_iter()
            .cloned()
            .chain(mail_sources(mb, &out.messages))
            .collect();
        if let Some(a) = &mut turn.action {
            a.evidence = out
                .messages
                .iter()
                .filter_map(|(account, id)| {
                    mb.message(account, id).map(|m| Evidence {
                        document_id: String::new(),
                        chunk_id: m.id.clone(),
                        version_id: format!("mail:{account}:{}", mail::fingerprint(m)),
                        name: m.subject.clone(),
                    })
                })
                .chain(extra)
                .collect();
            a.values = provenance::figures(&out.text);
            a.entities = out.threads;
            a.brief = format!("{} compared with {name}", out.brief);
        }
        turn.grounding = "email".into();
        self.finish(turn, Status::Answered, &out.text);
    }

    /// Open the thread in the isolated browser view: load the inbox, follow its link, and check what is on the page.
    async fn view(
        &mut self,
        turn: &mut Turn,
        mb: &Mailbox,
        thread: &Thread<'_>,
        recorded: BTreeMap<String, Arg>,
    ) {
        let Some(program) = self.k.browser.clone().filter(|_| !mb.live) else {
            return self.end(turn, Status::Failed, "The browser view is not enabled.");
        };
        if !self.dispatch(turn, "mail.read", recorded) {
            return;
        }
        let root = self.k.view_dir.join(&self.active.turn);
        let outcome = self
            .browse(&browser::Browser { program }, &root, mb, thread)
            .await;
        let _ = std::fs::remove_dir_all(&root);
        match outcome {
            Ok(()) => {
                let mut out = compose::latest(thread);
                out.text = format!("Opened {} in the isolated browser view: I loaded the inbox page, followed its link and confirmed the latest message is on the page.\n{}", thread.subject(), out.text);
                self.publish_mail(turn, mb, out, Status::Answered);
            }
            Err(why) => self.finish(
                turn,
                Status::Failed,
                &format!("I couldn't open the view: {why}."),
            ),
        }
    }

    async fn browse(
        &self,
        b: &browser::Browser,
        root: &std::path::Path,
        mb: &Mailbox,
        thread: &Thread<'_>,
    ) -> Result<(), &'static str> {
        let inbox = browser::write_pages(&root.join("pages"), &mb.threads(None))
            .map_err(|_| "the pages could not be written")?;
        self.send("phase", json!({"phase": "loading_inbox"}));
        let first = self
            .unless_stopped(b.dom(&inbox, &root.join("profile-1")))
            .await
            .ok_or("cancelled")??;
        let link = browser::link_for(&first, &thread.key())
            .ok_or("the message is not listed on the inbox page")?;
        self.send("phase", json!({"phase": "opening_thread"}));
        let page = self
            .unless_stopped(b.dom(&root.join("pages").join(link), &root.join("profile-2")))
            .await
            .ok_or("cancelled")??;
        self.send("phase", json!({"phase": "checking_page"}));
        page.contains(&format!("data-message=\"{}\"", thread.latest().id))
            .then_some(())
            .ok_or("the page does not show the expected message")
    }
}

/// The last answer was about exactly one email thread.
pub(super) fn one_thread_in_hand(context: &Context) -> bool {
    context
        .turns
        .last()
        .and_then(|t| t.action.as_ref())
        .is_some_and(|a| {
            a.entities.len() == 1 && a.evidence.iter().any(|e| e.version_id.starts_with("mail:"))
        })
}

fn recorded_thread(context: &Context) -> Option<String> {
    recorded(context)
        .first()
        .and_then(|(_, k)| k.first().cloned())
}

/// "The box office figures" for Theatre-Box-Office.csv: at least two words of one file's name, and of no other's.
fn part_named<'a>(inventory: &'a [(String, String)], said: &str) -> Option<&'a (String, String)> {
    let said = provenance::name_words(said);
    let mut hits = inventory.iter().filter(|(_, n)| {
        provenance::name_words(n)
            .iter()
            .filter(|w| w.len() > 2 && said.contains(w))
            .count()
            >= 2
    });
    match (hits.next(), hits.next()) {
        (Some(one), None) => Some(one),
        _ => None,
    }
}

impl Run<'_> {
    /// After a document answer to "when does X need ...": if X writes to the user and the mail says otherwise, say both.
    pub(super) async fn cross_check(
        &mut self,
        turn: &mut Turn,
        context: &Context,
        answer: &str,
        abstained: bool,
        citations: &[Citation],
    ) -> Option<(String, Vec<Citation>, Vec<Evidence>)> {
        let said = format!(
            " {} ",
            turn.original
                .to_lowercase()
                .replace(|c: char| !c.is_alphanumeric(), " ")
        );
        let asks = |any: &[&str]| any.iter().any(|w| said.contains(w));
        // A connected mailbox is read only when mail is already part of this request or conversation: a name alone is not a
        // reason, and a request that says it is about documents stays there.
        let mail_in_play = semantics::about_mail(&turn.original)
            || context.actions().any(|(_, a)| a.tool.starts_with("mail."));
        if !mail_in_play || asks(&[" document ", " documents ", " file says ", " according to "]) {
            return None;
        }
        if !self.k.mail.configured()
            || !asks(&[" when ", " what date ", " which date "])
            || !asks(&[
                " need",
                " want",
                " expect",
                " require",
                " due ",
                " deadline",
                " ask",
            ])
        {
            return None;
        }
        let (mb, _) = self
            .snapshot(turn, context, "mail.search", Some(&turn.original.clone()))
            .await
            .ok()?;
        let excerpts: Vec<String> = citations.iter().map(|c| c.excerpt.clone()).collect();
        let out = compose::other_source(&mb, &turn.original, answer, abstained, &excerpts)?;
        let evidence = out
            .messages
            .iter()
            .filter_map(|(account, id)| {
                mb.message(account, id).map(|m| Evidence {
                    document_id: String::new(),
                    chunk_id: m.id.clone(),
                    version_id: format!("mail:{account}:{}", mail::fingerprint(m)),
                    name: m.subject.clone(),
                })
            })
            .collect();
        turn.notes
            .push("your mail was checked for the same date".into());
        Some((out.text, mail_sources(&mb, &out.messages), evidence))
    }
}

impl Run<'_> {
    pub(super) async fn plainer(&mut self, turn: &mut Turn, body: &str) -> (String, &'static str) {
        const AS_CHECKED: &str = "I couldn't say that more simply without risking a change in meaning, so here it is as checked:\n";
        let mut lines: Vec<String> = body.lines().map(String::from).collect();
        // Headings and very short lines are already plain.
        let long: Vec<usize> = (0..lines.len())
            .filter(|i| lines[*i].split_whitespace().count() >= 9)
            .take(12)
            .collect();
        if long.is_empty() || !self.k.interpret || self.stopped() {
            return (body.into(), AS_CHECKED);
        }
        self.send("phase", json!({"phase": "wording"}));
        // In a line that quotes someone, only the quoted words are rewritten; the date and name around them stay put.
        let spans: Vec<(usize, usize)> = long.iter().map(|i| quoted_span(&lines[*i])).collect();
        let asked: Vec<String> = long
            .iter()
            .zip(&spans)
            .map(|(i, (a, b))| {
                lines[*i][*a..*b]
                    .trim_matches(['“', '”', '-', ' '])
                    .to_string()
            })
            .collect();
        let Some(_one) = self.generation().await else {
            return (body.into(), AS_CHECKED);
        };
        let got = self
            .k
            .model
            .chat(
                interpret::plain_messages(&asked),
                Some(interpret::plain_schema()),
                interpret::PLAIN_TOKENS,
                &self.active.model,
            )
            .await;
        if !matches!(got, Err(ModelError::Budget)) {
            self.calls += 1;
        }
        let new: Vec<String> = got
            .ok()
            .and_then(|t| serde_json::from_str::<Value>(&t).ok())
            .and_then(|v| serde_json::from_value(v["lines"].clone()).ok())
            .unwrap_or_default();
        let mut changed = 0;
        for (((at, span), was), now) in long
            .iter()
            .zip(&spans)
            .zip(&asked)
            .zip(&new)
            .filter(|_| new.len() == asked.len())
        {
            if let Some(plain) = interpret::accept_line(was, now).filter(|p| p != was) {
                let bullet = if span.0 == 0 && lines[*at].starts_with("- ") {
                    "- "
                } else {
                    ""
                };
                lines[*at].replace_range(span.0..span.1, &format!("{bullet}{plain}"));
                changed += 1;
            }
        }
        if changed < long.len() {
            turn.notes.push(format!("{} of {} lines are kept as written, because a plainer version would have changed them", long.len() - changed, long.len()));
        }
        if changed == 0 {
            return (body.into(), AS_CHECKED);
        }
        (lines.join("\n"), "In plainer words, line by line. Rewritten lines are the model's wording; the exact text is in the answer above.\n")
    }
}

/// The first quotation in a line, marks included, or the whole line.
fn quoted_span(line: &str) -> (usize, usize) {
    match (line.find('“'), line.rfind('”')) {
        (Some(a), Some(b)) if b > a => (a, b + '”'.len_utf8()),
        _ => (0, line.len()),
    }
}
