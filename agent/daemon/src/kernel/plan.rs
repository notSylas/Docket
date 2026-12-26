//! A message with several requests: a bounded plan whose steps are each carried out by the ordinary single-request path,
//! so that provenance, permission and approval are checked for each exactly as if it had been typed alone.
//!
//! A step is always a run of the user's own words. The split is made by code where the wording allows; a split proposed
//! by the model is accepted only if it passes the same checks. Each step is its own turn in the one conversation store;
//! the turn holding the whole message keeps no copy of their answers, so revoking or erasing a step erases it everywhere.

use super::actions::State as ActionState;
use super::store::{self, Status, Turn};
use super::{clip, execute, referent, Context, Run, TurnRequest};
use serde::{Deserialize, Serialize};
use std::time::{Duration, Instant};

pub const MAX_STEPS: usize = 4;
/// Requests beyond this in one message are not listed one by one: the message is refused.
const MAX_LISTED: usize = 8;
const MAX_CHARS: usize = 500;
/// No further step is started after this.
const PLAN_TIME: Duration = Duration::from_secs(600);
/// The `path` of the turn that holds the whole message.
pub const PLAN: &str = "plan";

/// What a step's turn records about its place in the plan.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Link {
    pub parent: String,
    pub n: usize,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub depends_on: Option<usize>,
    /// "answered", "needs_clarification", "waiting_for_approval", "unavailable", "failed", "no_answer", "declined",
    /// "not_run" or "cancelled". Written by code from the step's recorded status, never from its words.
    pub state: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Part {
    pub text: String,
    /// The number (from 1) of the earlier step this one needs.
    pub depends_on: Option<usize>,
}

#[derive(Debug, Clone, Copy)]
struct Word<'a> {
    at: usize,
    end: usize,
    raw: &'a str,
}

fn words(said: &str) -> Vec<Word<'_>> {
    let mut out = vec![];
    let mut start = None;
    for (i, c) in said.char_indices() {
        match (c.is_whitespace(), start) {
            (false, None) => start = Some(i),
            (true, Some(at)) => {
                out.push(Word {
                    at,
                    end: i,
                    raw: &said[at..i],
                });
                start = None;
            }
            _ => {}
        }
    }
    if let Some(at) = start {
        out.push(Word {
            at,
            end: said.len(),
            raw: &said[at..],
        });
    }
    out
}

fn bare(w: &str) -> String {
    w.to_lowercase()
        .replace('\u{2019}', "'")
        .trim_matches(|c: char| !c.is_alphanumeric())
        .to_string()
}

/// Words that may stand between two requests without being either.
const JOINING: [&str; 13] = [
    "and", "then", "also", "please", "after", "that", "finally", "next", "plus", "first", "second",
    "can", "could",
];
const QUESTION: [&str; 20] = [
    "what", "what's", "who", "who's", "whom", "whose", "when", "where", "where's", "which", "why",
    "how", "is", "are", "does", "do", "did", "can", "could", "will",
];
const ASKING: [&str; 5] = ["would", "was", "were", "has", "have"];
const TELLING: [&str; 30] = [
    "remind",
    "set",
    "send",
    "draft",
    "reply",
    "write",
    "list",
    "open",
    "close",
    "show",
    "tell",
    "summarise",
    "summarize",
    "find",
    "search",
    "read",
    "check",
    "calculate",
    "remember",
    "create",
    "rename",
    "copy",
    "look",
    "compare",
    "email",
    "cancel",
    "move",
    "snooze",
    "give",
    "explain",
];

fn starter(words: &[String]) -> bool {
    let mut w = words.iter().map(String::as_str).skip_while(|w| {
        matches!(
            *w,
            "and" | "then" | "also" | "please" | "first" | "finally" | "next" | "plus"
        )
    });
    let Some(first) = w.next() else { return false };
    QUESTION.contains(&first) || ASKING.contains(&first) || TELLING.contains(&first)
}

fn telling(words: &[String]) -> bool {
    words
        .iter()
        .find(|w| !matches!(w.as_str(), "and" | "then" | "also" | "please" | "first"))
        .is_some_and(|w| TELLING.contains(&w.as_str()))
}

/// Words whose speaker is dictating: what follows "and" is part of what is being dictated.
fn dictates(part: &[String]) -> bool {
    let text = format!(" {} ", part.join(" "));
    let first = part.first().map(String::as_str).unwrap_or("");
    matches!(first, "remember" | "write" | "note")
        || text.contains(" remind me ")
            && [" to ", " that ", " about "].iter().any(|m| text.contains(m))
        || [" saying ", " that i ", " tell them ", " let them know "]
            .iter()
            .any(|m| text.contains(m))
        // "Say" dictates after an instruction; in "what did Sam say" it is only what is asked.
        || telling(part) && text.contains(" say ")
        || first == "tell" && !matches!(part.get(1).map(String::as_str), Some("me" | "us"))
}

/// Why a message is not split: it is one request, or splitting it could change what it asks for.
fn one_request(said: &str, parts: &[Vec<String>]) -> Option<&'static str> {
    if said.contains(['"', '\u{201c}', '`']) || said.contains(": ") {
        return Some("it quotes or dictates words");
    }
    let all = format!(" {} ", parts.concat().join(" "));
    if [
        " if ",
        " unless ",
        " whether ",
        " happens ",
        " don't ",
        " do not ",
        " never ",
        " without ",
    ]
    .iter()
    .any(|m| all.contains(m))
    {
        return Some("it has a condition or says not to do something");
    }
    let wondering = |p: &[String]| {
        let t = format!(" {} ", p.join(" "));
        [
            " should ",
            " how to ",
            " how do i ",
            " how can i ",
            " would i ",
        ]
        .iter()
        .any(|m| t.contains(m))
    };
    for (i, p) in parts.iter().enumerate() {
        if execute::intent(&p.join(" ")) == Some(execute::Intent::ApprovalWords)
            || super::plain_stop(&p.join(" "))
        {
            return Some("part of it approves or stops something");
        }
        if i == 0 {
            continue;
        }
        if telling(p) && parts[..i].iter().any(|q| wondering(q)) {
            return Some("it asks about doing something");
        }
        // "Explain why." has nothing of its own to explain: it is about the request before it.
        let mut rest = p
            .iter()
            .map(String::as_str)
            .skip_while(|w| matches!(*w, "and" | "then" | "also" | "please"));
        if matches!(rest.next(), Some("explain" | "why"))
            && rest.all(|w| {
                matches!(
                    w,
                    "why" | "how" | "it" | "that" | "this" | "the" | "difference" | "please"
                )
            })
        {
            return Some("it asks to explain the request before it");
        }
        let t = format!(" {} ", p.join(" "));
        // One comparison: the later words only make sense with the things the earlier ones named.
        let compares = [
            " cheaper",
            " dearer",
            " difference",
            " differ ",
            " by how much",
            " how much more ",
            " how much less ",
            " which one ",
            " more than ",
            " less than ",
            " higher than ",
            " lower than ",
        ]
        .iter()
        .any(|m| t.contains(m))
            || p.iter()
                .skip_while(|w| matches!(w.as_str(), "and" | "then" | "also"))
                .next()
                .is_some_and(|w| w == "which")
            || p.last().is_some_and(|w| w == "by");
        if compares {
            return Some("it is one comparison");
        }
    }
    None
}

/// Whether a step leans on the one before it.
fn leans_on_previous(before: &[String], part: &[String]) -> bool {
    let t = format!(" {} ", part.join(" "));
    before.iter().any(|w| w == "then" || w == "after")
        || part.first().is_some_and(|w| w == "then")
        || [
            " it ",
            " its ",
            " them ",
            " they ",
            " those ",
            " him ",
            " her ",
            " their ",
            " his ",
            " the same ",
            " the result ",
            " the answer ",
        ]
        .iter()
        .any(|m| t.contains(m))
        || part.last().is_some_and(|w| w == "that" || w == "this")
}

struct Span {
    from: usize,
    to: usize,
}

/// Checks a set of spans of the user's words and makes the plan from them. Everything outside the spans must be joining
/// words, so that nothing asked for is left out.
fn assemble(said: &str, all: &[Word], spans: &[Span], by_model: bool) -> Option<Vec<Part>> {
    let low: Vec<String> = all.iter().map(|w| bare(w.raw)).collect();
    let mut covered = 0;
    let mut gaps = vec![];
    for s in spans {
        if s.from < covered || s.to <= s.from || s.to > all.len() {
            return None;
        }
        let gap = low[covered..s.from].to_vec();
        if !gap
            .iter()
            .all(|w| w.is_empty() || w == "you" || JOINING.contains(&w.as_str()))
        {
            return None;
        }
        gaps.push(gap);
        covered = s.to;
    }
    if !low[covered..].iter().all(|w| w.is_empty() || w == "please") {
        return None;
    }
    let parts: Vec<Vec<String>> = spans
        .iter()
        .map(|s| {
            low[s.from..s.to]
                .iter()
                .filter(|w| !w.is_empty())
                .cloned()
                .collect()
        })
        .collect();
    // A part the model marked out may open otherwise ("the deposit figure too"), but is more than a bare name.
    let requests = |p: &Vec<String>| p.len() >= 2 && starter(p) || by_model && p.len() >= 3;
    if parts.len() < 2 || !parts.iter().all(requests) || one_request(said, &parts).is_some() {
        return None;
    }
    Some(
        spans
            .iter()
            .enumerate()
            .map(|(i, s)| Part {
                text: said[all[s.from].at..all[s.to - 1].end]
                    .trim_end_matches([',', ';'])
                    .to_string(),
                depends_on: (i > 0 && leans_on_previous(&gaps[i], &parts[i])).then_some(i),
            })
            .collect(),
    )
}

/// The deterministic split. `None`: the message is taken as one request.
pub fn split(said: &str) -> Option<Vec<Part>> {
    let said = said.trim();
    if said.chars().count() > MAX_CHARS {
        return None;
    }
    let all = words(said);
    let low: Vec<String> = all.iter().map(|w| bare(w.raw)).collect();
    let mut spans: Vec<Span> = vec![];
    let mut from = 0;
    let mut i = 1;
    while i < all.len() {
        let previous = all[i - 1].raw;
        let sentence =
            previous.ends_with(['?', ';', '.']) || said[all[i - 1].end..all[i].at].contains('\n');
        let connector = matches!(low[i].as_str(), "and" | "then" | "also" | "plus");
        if !sentence && !connector {
            i += 1;
            continue;
        }
        // The run of joining words, and the request that follows it.
        let mut next = i;
        while next < all.len()
            && (matches!(
                low[next].as_str(),
                "and" | "then" | "also" | "plus" | "please" | "finally"
            ) || low[next] == "after" && low.get(next + 1).is_some_and(|w| w == "that")
                || low[next] == "that" && next > 0 && low[next - 1] == "after")
        {
            next += 1;
        }
        if next >= all.len() || !starter(&low[next..]) {
            i += 1;
            continue;
        }
        let part = &low[from..i];
        let part: Vec<String> = part.iter().filter(|w| !w.is_empty()).cloned().collect();
        if dictates(&part) {
            // Only a plain question of its own gets out of dictated words.
            let asks = matches!(
                low[next].as_str(),
                "what" | "who" | "when" | "where" | "how" | "which" | "why"
            ) && said.ends_with('?');
            let also = low[i..next].iter().any(|w| w == "also");
            if !(asks && (sentence || also)) {
                i += 1;
                continue;
            }
        }
        spans.push(Span { from, to: i });
        from = next;
        i = next + 1;
    }
    spans.push(Span {
        from,
        to: all.len(),
    });
    if spans.len() > MAX_LISTED {
        return None;
    }
    assemble(said, &all, &spans, false)
}

/// A split the model proposed, one part per line: each must be a run of the user's own words, in order, with nothing but
/// joining words between them.
pub fn proposed(said: &str, text: &str) -> Option<Vec<Part>> {
    let said = said.trim();
    let all = words(said);
    let low: Vec<String> = all.iter().map(|w| bare(w.raw)).collect();
    let mut spans = vec![];
    let mut from = 0;
    for line in text.lines().map(str::trim).filter(|l| !l.is_empty()) {
        let wanted: Vec<String> = words(line)
            .iter()
            .map(|w| bare(w.raw))
            .filter(|w| !w.is_empty())
            .collect();
        if wanted.is_empty() {
            return None;
        }
        let at = (from..all.len()).find(|&at| {
            at + wanted.len() <= all.len() && low[at..at + wanted.len()] == wanted[..]
        })?;
        spans.push(Span {
            from: at,
            to: at + wanted.len(),
        });
        from = at + wanted.len();
    }
    if spans.len() > MAX_LISTED {
        return None;
    }
    assemble(said, &all, &spans, true)
}

/// Whether the message could hold more than one request, so that the model is offered the choice of saying so.
pub fn could_be_several(said: &str) -> bool {
    let low = format!(" {} ", said.to_lowercase());
    [" and ", " then ", " also ", "; "]
        .iter()
        .any(|m| low.contains(m))
        || low.matches('?').count() > 1
}

fn word_of(state: &str) -> &'static str {
    match state {
        "answered" => "answered",
        "needs_clarification" => "needs your answer",
        "waiting_for_approval" => "waiting for your yes",
        "unavailable" => "unavailable",
        "failed" => "failed",
        "no_answer" => "no answer found",
        "declined" => "not allowed",
        "cancelled" => "cancelled",
        _ => "not run",
    }
}

/// The turn holding the whole message, as it is shown: the steps' answers as they stand now.
pub fn compose(parent: &mut Turn, turns: &[Turn]) {
    let mut steps: Vec<(&Turn, &Link)> = turns
        .iter()
        .filter_map(|t| t.step.as_deref().map(|l| (t, l)))
        .filter(|(_, l)| l.parent == parent.id)
        .collect();
    steps.sort_by_key(|(_, l)| l.n);
    if steps.is_empty() || parent.status == Status::Superseded {
        return;
    }
    if parent.status == Status::Cancelled {
        let lines: Vec<String> = steps
            .iter()
            .map(|(t, l)| {
                let did = match l.state.as_str() {
                    "not_run" => "was not run",
                    "cancelled" => "was stopped before it finished",
                    // A reminder or memory setting that needs no approval has already taken effect.
                    _ => "had already run; its answer was discarded, and anything it changed in reminders or memory stays",
                };
                format!("{}. \u{201c}{}\u{201d} {did}.", l.n, clip(&t.original, 200))
            })
            .collect();
        parent.answer = format!(
            "That was cancelled. Nothing further was started.\n{}",
            lines.join("\n")
        );
        return;
    }
    let done = steps.iter().filter(|(_, l)| l.state == "answered").count();
    let mut text = if done == steps.len() {
        format!("{} requests:", steps.len())
    } else {
        format!("{} requests, {done} answered:", steps.len())
    };
    let mut citations: Vec<docket_proto::api::Citation> = vec![];
    for (t, l) in steps {
        let mut answer = t.answer.clone();
        for c in &t.citations {
            let mut c = c.clone();
            let clashes = |label: &str, all: &[docket_proto::api::Citation]| {
                all.iter()
                    .any(|x| x.label == label && x.chunk_id != c.chunk_id)
            };
            if citations
                .iter()
                .any(|x| x.label == c.label && x.chunk_id == c.chunk_id)
            {
                continue;
            }
            // Two steps may number their passages alike; the later one is renumbered in its text and its source.
            if clashes(&c.label, &citations) {
                if let Some((head, _)) = c.label.rsplit_once('#') {
                    let label = (2..)
                        .map(|n| format!("{head}#{n}]"))
                        .find(|l| !clashes(l, &citations));
                    if let Some(label) = label {
                        answer = answer.replace(&c.label, &label);
                        c.label = label;
                    }
                }
            }
            citations.push(c);
        }
        text.push_str(&format!(
            "\n\n{}. {} \u{2014} {}\n{}",
            l.n,
            clip(&t.original, 200),
            word_of(&l.state),
            answer
        ));
    }
    parent.answer = text;
    parent.citations = citations;
}

/// The overall status of a plan from its steps: never "answered and complete" unless every step was.
fn overall(states: &[(String, Status)]) -> (Status, &'static str) {
    let done = states.iter().filter(|(s, _)| s == "answered").count();
    if done == states.len() {
        (Status::Answered, "complete")
    } else if states.iter().any(|(s, _)| s == "needs_clarification") {
        (Status::NeedsClarification, "clarification_required")
    } else if done > 0 || states.iter().any(|(s, _)| s == "waiting_for_approval") {
        (Status::Answered, "partial")
    } else {
        let first = states.first().map_or(Status::Failed, |s| s.1);
        let outcome = match first {
            Status::Denied => "authorization_failure",
            Status::Abstained => "insufficient_evidence",
            Status::Cancelled => "cancelled",
            _ => "infrastructure_failure",
        };
        (first, outcome)
    }
}

impl Run<'_> {
    /// The state of a step that ran, from what was recorded and what is now waiting, not from its wording.
    fn state_after(&mut self, turn: &Turn) -> &'static str {
        let proposed = self
            .actions_here()
            .iter()
            .any(|r| r.turn == turn.id && r.state == ActionState::AwaitingApproval);
        if proposed || self.k.awaits_yes(&self.session, turn) {
            return "waiting_for_approval";
        }
        match turn.status {
            Status::Answered => "answered",
            Status::NeedsClarification => "needs_clarification",
            Status::Abstained => "no_answer",
            Status::Denied if self.unavailable => "unavailable",
            Status::Denied => "declined",
            Status::Cancelled | Status::Superseded => "cancelled",
            _ => "failed",
        }
    }

    /// A proposal that a later step replaced is not reported as still waiting.
    fn no_longer_waiting(&mut self, parent: &str, states: &mut [(String, Status)]) {
        let Some(c) = self.k.store.load(&self.conv) else {
            return;
        };
        for t in c.turns {
            let Some(n) = t
                .step
                .as_ref()
                .filter(|l| l.parent == parent && l.state == "waiting_for_approval")
                .map(|l| l.n)
            else {
                continue;
            };
            if self.state_after(&t) == "waiting_for_approval" {
                continue;
            }
            states[n - 1] = ("not_run".into(), Status::Cancelled);
            let _ = self.k.store.amend(&self.conv, |c| {
                if let Some(x) = c.turns.iter_mut().find(|x| x.id == t.id) {
                    if let Some(l) = &mut x.step {
                        l.state = "not_run".into();
                    }
                    x.answer = "A later request in this message replaced this, so it is no longer waiting. Ask for it on its own.".into();
                }
            });
        }
    }

    /// Carry out the steps in order. Every one ends with a recorded state, including those not started.
    pub(super) async fn run_plan(&mut self, req: &TurnRequest, turn: &mut Turn, parts: Vec<Part>) {
        turn.path = PLAN.into();
        turn.grounding = "none".into();
        turn.proposal = Some(
            serde_json::json!({"steps": parts.iter().map(|p| serde_json::json!({
            "request": p.text, "depends_on": p.depends_on})).collect::<Vec<_>>()}),
        );
        let room = self
            .k
            .store
            .load(&self.conv)
            .is_some_and(|c| c.turns.len() + parts.len() <= store::MAX_TURNS);
        if !room {
            return self.end(turn, Status::Failed, "This conversation is too full for several requests at once, so I did none of them. Start a new one.");
        }
        // The message is recorded as a plan before any step, so that a step never reads it as something said before.
        let record = turn.clone();
        if self
            .k
            .store
            .amend(&self.conv, |c| {
                if let Some(t) = c.turns.iter_mut().find(|t| t.id == record.id) {
                    *t = record.clone();
                }
            })
            .is_err()
        {
            return self.end(
                turn,
                Status::Failed,
                "I couldn't record the plan, so I did nothing.",
            );
        }
        self.event(turn, "plan", serde_json::json!({"steps": parts.len()}));
        let started = Instant::now();
        // Steps are not shown while they are written: only their recorded answers are.
        let drafts = std::mem::replace(&mut self.drafts, false);
        self.draft = None;
        self.in_plan = true;
        let mut states: Vec<(String, Status)> = vec![];
        let mut spent = false;
        for (i, part) in parts.iter().enumerate() {
            let n = i + 1;
            let blocked = part
                .depends_on
                .and_then(|j| states.get(j - 1).map(|s| (j, s.0.clone())))
                .filter(|(_, s)| s != "answered");
            let not_run = if self.stopped() {
                Some("It was not run: you stopped the request.".to_string())
            } else if i >= MAX_STEPS {
                Some(format!("It was not run: I take at most {MAX_STEPS} requests in one message. Ask it again."))
            } else if spent {
                Some(
                    "It was not run: the local model's generation allowance is used up."
                        .to_string(),
                )
            } else if started.elapsed() > PLAN_TIME {
                Some(
                    "It was not run: the time allowed for one message ran out. Ask it again."
                        .to_string(),
                )
            } else {
                blocked.map(|(j, s)| {
                    format!(
                        "It was not run: it needs request {j}, which is {}.",
                        word_of(&s)
                    )
                })
            };
            let mut step = Turn::new(self.k.id("tr"), self.k.id("r"), &part.text, &turn.channel);
            step.step = Some(Box::new(Link {
                parent: turn.id.clone(),
                n,
                depends_on: part.depends_on,
                state: "not_run".into(),
            }));
            step.unpublished = not_run.is_some();
            if let Some(why) = &not_run {
                (step.status, step.answer) = (Status::Cancelled, why.clone());
            }
            let pushed = step.clone();
            let _ = self.k.store.amend(&self.conv, |c| c.turns.push(pushed));
            if not_run.is_some() {
                states.push(("not_run".into(), Status::Cancelled));
                continue;
            }
            self.send(
                "step",
                serde_json::json!({"n": n, "of": parts.len(), "request": part.text}),
            );
            (self.chosen, self.cut_off, self.unavailable) = (None, false, false);
            self.reading = Default::default();
            let mut asked = req.clone();
            (asked.utterance, asked.heard) = (part.text.clone(), None);
            let disconnects = self.k.mail.disconnects();
            Box::pin(self.turn(&asked, &mut step)).await;
            if self.cut_off && step.grounding == "model" && step.status == Status::Answered {
                step.answer
                    .push_str("\n\n(This reply reached its length limit and stops early.)");
            }
            self.memory_against_live(&mut step);
            spent |= step.status == Status::BudgetExhausted;
            let state = self.state_after(&step);
            if let Some(l) = &mut step.step {
                l.state = state.into();
            }
            self.k.close_turn(
                self.active,
                &self.conv,
                &self.session,
                &mut step,
                disconnects,
            );
            super::lock(&self.k.followups).remove(&step.id);
            self.steps.extend(step.action.clone());
            states.push((state.into(), step.status));
        }
        self.drafts = drafts;
        self.in_plan = false;
        self.no_longer_waiting(&turn.id, &mut states);
        // A question one step asked stays the last thing said, so that the next message can answer it.
        let _ = self.k.store.amend(&self.conv, |c| {
            if let Some(at) = c.turns.iter().position(|t| {
                t.status == Status::NeedsClarification
                    && t.step.as_ref().is_some_and(|l| l.parent == turn.id)
            }) {
                let asked = c.turns.remove(at);
                c.turns.push(asked);
            }
        });
        let (status, outcome) = overall(&states);
        turn.status = status;
        turn.outcome = Some(outcome.into());
    }

    /// "It" straight after several answers about different things is asked about, never taken to mean the last one.
    pub(super) fn which_of_the_answers(&mut self, turn: &mut Turn, context: &Context) -> bool {
        let w = super::semantics::words(&turn.original);
        let pointing = w.iter().any(|x| x == "it" || x == "its")
            || matches!(w.last().map(String::as_str), Some("that" | "this"));
        if !pointing || referent::names_something(&turn.original) {
            return false;
        }
        // Picked up from an earlier conversation that was about more than one file.
        let files = self.k.resumed_files(&context.turns, &self.session);
        if files.len() > 1 {
            turn.outcome = Some("clarification_required".into());
            self.end(
                turn,
                Status::NeedsClarification,
                &format!(
                    "That conversation was about {}. Which one do you mean?",
                    files.join(" and ")
                ),
            );
            return true;
        }
        let Some(parent) = context
            .turns
            .last()
            .and_then(|t| t.step.as_ref().map(|l| l.parent.clone()))
        else {
            return false;
        };
        let answered: Vec<&Turn> = context
            .turns
            .iter()
            .filter(|t| t.step.as_ref().is_some_and(|l| l.parent == parent))
            .filter(|t| t.status == Status::Answered)
            // Only things "it" could stand for: what was read from a document or a mail thread.
            .filter(|t| matches!(t.grounding.as_str(), "documents" | "email" | "web"))
            .collect();
        let subject = |t: &Turn| {
            t.citations
                .first()
                .map(|c| c.source_display_name.clone())
                .unwrap_or_default()
        };
        let mut subjects: Vec<String> = answered.iter().map(|t| subject(t)).collect();
        subjects.sort();
        subjects.dedup();
        if subjects.len() < 2 {
            return false;
        }
        let listed: Vec<String> = answered
            .iter()
            .map(|t| format!("\u{201c}{}\u{201d}", clip(&t.original, 120)))
            .collect();
        turn.outcome = Some("clarification_required".into());
        self.end(
            turn,
            Status::NeedsClarification,
            &format!("Which do you mean by that: {}?", listed.join(" or ")),
        );
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn texts(said: &str) -> Vec<String> {
        split(said).map_or_else(Vec::new, |p| p.into_iter().map(|p| p.text).collect())
    }

    #[test]
    fn several_requests_are_told_apart_and_dependencies_marked() {
        assert_eq!(
            texts("Who is the landlord and what is the rent?"),
            ["Who is the landlord", "what is the rent?"]
        );
        assert_eq!(
            texts("compare the two contracts and remind me Friday to reply"),
            ["compare the two contracts", "remind me Friday to reply"]
        );
        assert_eq!(
            texts("What is the rent? When does the lease end?"),
            ["What is the rent?", "When does the lease end?"]
        );
        assert_eq!(texts("what did Sam say and have I replied?").len(), 2);
        let p = split("what is the rent and then remind me to pay it").unwrap();
        assert_eq!(p[1].depends_on, Some(1), "{p:?}");
        let p = split("Who is the landlord and what is the rent?").unwrap();
        assert_eq!(p[1].depends_on, None);
    }

    #[test]
    fn one_request_is_left_whole() {
        for said in [
            "what is the rent and the deposit?",
            "compare the rent in the old lease and the new lease",
            "what is the rent in each lease and which is cheaper?",
            "Which lease is cheaper? Explain why.",
            "what is the rent and explain the difference",
            "which lease is cheaper and by how much?",
            "what is the rent here and how much more is it than last year?",
            "what happens if I cancel the lease and send them the keys?",
            "should I renew and send the notice?",
            "remind me to call Sam and send him the report",
            "reply saying I will be late and tell them why",
            "remember that the plumber is Ravi and is cheap",
            "don't send it and tell me what it says",
            "tell me about salt and pepper",
            "email Sam to say I am late and ask him to call",
            "I am planning a trip. What should I pack?",
            "what is the rent and approve it",
            "Is it raining?",
        ] {
            assert!(split(said).is_none(), "{said}: {:?}", split(said));
        }
    }

    #[test]
    fn a_proposed_split_must_be_the_users_own_words_with_nothing_left_out() {
        let said = "find out the notice period, the deposit too, and remind me Monday to write";
        assert!(
            proposed(
                said,
                "find out the notice period\nremind me Monday to write"
            )
            .is_none(),
            "a part dropped"
        );
        let said = "look up the notice period and also the deposit amount";
        assert!(
            proposed(said, "look up the notice period\nsend the deposit").is_none(),
            "invented"
        );
        let said = "read the lease and remind me Monday";
        assert_eq!(
            proposed(said, "read the lease\nremind me Monday")
                .unwrap()
                .len(),
            2
        );
        assert!(
            proposed(said, "remind me Monday\nread the lease").is_none(),
            "order"
        );
        assert!(
            proposed(said, "read the lease").is_none(),
            "one part is not a split"
        );
        assert!(
            proposed("don't send it and tell me why", "send it\ntell me why").is_none(),
            "negation cut off"
        );
        assert!(
            proposed("open it if he agrees and list files", "open it\nlist files").is_none(),
            "condition cut off"
        );
    }

    #[test]
    fn partial_results_are_never_called_complete() {
        let s = |a: &str| (a.to_string(), Status::Answered);
        assert_eq!(overall(&[s("answered"), s("answered")]).1, "complete");
        assert_eq!(overall(&[s("answered"), s("failed")]).1, "partial");
        assert_eq!(
            overall(&[s("answered"), s("needs_clarification")]).0,
            Status::NeedsClarification
        );
        let failed = ("failed".to_string(), Status::Failed);
        assert_eq!(overall(&[failed.clone(), failed]).0, Status::Failed);
    }
}
