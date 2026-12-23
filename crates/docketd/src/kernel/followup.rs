//! Follow-ups that the conversation itself settles, read by code from the structured record of the earlier turns.
//!
//! * "What is the difference?" is the difference of the two figures the earlier turns resolved: never a question rewritten
//!   from file names, and never a figure that nobody resolved.
//! * "Use the revised report instead" (or "the other one", "the original") is a scope switch: the earlier question or
//!   questions are asked again of the named version when it is unambiguous, the turn is bound to that version, and the
//!   turns it replaces are marked superseded so that their figures are never carried forward.
//! * An ambiguity between versions is remembered on the turn that met it. A reply that names the version resolves it; a
//!   reply that does not leaves the safe abstention in place. The kernel never picks a version by policy.

use super::provenance::{self, Value as Figure};
use super::store::{Fact, Thread};
use super::{clip, Asked, Context, Evidence, Ran, Run, Status, Turn, TurnRequest, CONTEXT_CHARS};
use super::provenance::{Arg, Origin};
use docket_proto::api::{AskRequest, AskResult, Scope};
use std::collections::BTreeMap;

/// A library document as the follow-up resolver sees it.
#[derive(Debug, Clone, PartialEq)]
pub struct Doc {
    pub id: String,
    pub name: String,
}

const NEWER: [&str; 11] = ["revised", "updated", "amended", "corrected", "final", "latest", "newest", "newer", "new", "current", "revision"];
const OLDER: [&str; 9] = ["original", "old", "older", "earlier", "previous", "prior", "initial", "first", "superseded"];
const OTHER: [&str; 4] = ["other", "another", "different", "alternate"];
const CUES: [&str; 14] = ["use", "using", "switch", "switching", "instead", "rather", "prefer", "take", "try", "go", "pick", "choose", "select", "ask"];
const LEAD: [&str; 18] = ["please", "ok", "okay", "now", "actually", "no", "so", "well", "sorry", "then", "can", "could", "you", "would", "just", "let", "lets", "us"];
const QUESTION: [&str; 11] = ["what", "how", "why", "when", "where", "who", "which", "is", "are", "do", "does"];
const MAX_REPLAY: usize = 4;

fn words(text: &str) -> Vec<String> {
    text.to_lowercase().split(|c: char| !c.is_alphanumeric()).filter(|w| !w.is_empty()).map(String::from).collect()
}

fn is_marker(w: &str) -> bool {
    NEWER.contains(&w) || OLDER.contains(&w) || w == "copy" || w == "draft"
        || (w.len() > 1 && w.starts_with('v') && w[1..].bytes().all(|b| b.is_ascii_digit()))
        || (w.len() > 3 && w.starts_with("rev") && w[3..].bytes().all(|b| b.is_ascii_digit()))
}

/// The name without its version words: two documents with the same stem are versions of one report.
fn stem_key(name: &str) -> String {
    provenance::name_words(name).into_iter().filter(|w| !is_marker(w)).collect::<Vec<_>>().join(" ")
}

/// Groups of two or more documents that differ only by version words, in library order.
pub fn families(docs: &[Doc]) -> Vec<Vec<Doc>> {
    let mut groups: Vec<(String, Vec<Doc>)> = vec![];
    for d in docs {
        let key = stem_key(&d.name);
        match groups.iter_mut().find(|(k, _)| *k == key) {
            Some((_, g)) => g.push(d.clone()),
            None => groups.push((key, vec![d.clone()])),
        }
    }
    groups.into_iter().map(|(_, g)| g).filter(|g| g.len() > 1).collect()
}

/// What kind of follow-up a short utterance is. Nothing here reads a document or a figure.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Move {
    Difference,
    /// "Use the revised report instead."
    Switch,
    /// A bare reply that names a version ("the revised one"): meaningful only while a version question is open.
    Pick,
}

fn leading(said: &str) -> Vec<String> {
    words(said).into_iter().skip_while(|w| LEAD.contains(&w.as_str())).collect()
}

fn selects(w: &[String]) -> bool {
    w.iter().any(|x| NEWER.contains(&x.as_str()) || OLDER.contains(&x.as_str()) || OTHER.contains(&x.as_str()))
}

pub fn classify(said: &str) -> Option<Move> {
    let w = leading(said);
    let first = w.first()?;
    if QUESTION.contains(&first.as_str()) && !said.to_lowercase().contains("difference") {
        return None;
    }
    if is_difference(said) {
        return Some(Move::Difference);
    }
    if w.len() > 12 || QUESTION.contains(&first.as_str()) {
        return None;
    }
    let cue = w.iter().any(|x| CUES.contains(&x.as_str()));
    if cue {
        return Some(Move::Switch);
    }
    (w.len() <= 7 && selects(&w)).then_some(Move::Pick)
}

/// "What is the difference?" with nothing said about what to compare: no month, figure or file named, no other document.
pub fn is_difference(said: &str) -> bool {
    let w = words(said);
    if w.is_empty() || w.len() > 9 || !provenance::anchors(said).is_empty() {
        return false;
    }
    let joined = w.join(" ");
    let asks = w.iter().any(|x| matches!(x.as_str(), "difference" | "differ" | "differs" | "gap"))
        || ["how much more", "how much less", "how much higher", "how much lower", "how much bigger", "how much smaller"].iter().any(|p| joined.contains(p));
    asks && !w.iter().any(|x| matches!(x.as_str(), "version" | "versions" | "file" | "files" | "document" | "documents" | "report" | "reports" | "sheet" | "sheets"))
}

/// The version the user's words pick out of `family`, or `None` when they do not pick exactly one. `prior` is the
/// document the conversation was last bound to, which "the other one" is relative to.
pub fn choose(said: &str, family: &[Doc], prior: Option<&str>) -> Option<Doc> {
    let w = words(said);
    let sets: Vec<Vec<String>> = family.iter().map(|d| provenance::name_words(&d.name)).collect();
    let common = |t: &String| sets.iter().all(|s| s.contains(t));
    // The words that tell this one apart ("revised", "v2", "final") when the user says one of them.
    let hits: Vec<usize> = sets.iter().map(|s| s.iter().filter(|t| !common(t) && w.contains(t)).count()).collect();
    let best = hits.iter().copied().max().unwrap_or(0);
    if best > 0 {
        let at: Vec<usize> = (0..family.len()).filter(|i| hits[*i] == best).collect();
        return (at.len() == 1).then(|| family[at[0]].clone());
    }
    let marked = |s: &Vec<String>, list: &[&str]| s.iter().any(|t| list.contains(&t.as_str()));
    let only = |idx: Vec<usize>| (idx.len() == 1).then(|| family[idx[0]].clone());
    if w.iter().any(|x| NEWER.contains(&x.as_str())) {
        return only((0..family.len()).filter(|i| marked(&sets[*i], &NEWER)).collect());
    }
    if w.iter().any(|x| OLDER.contains(&x.as_str())) {
        let named = (0..family.len()).filter(|i| marked(&sets[*i], &OLDER)).collect::<Vec<_>>();
        if named.len() == 1 {
            return only(named);
        }
        // The one that carries no version word, when another one does.
        let plain = (0..family.len()).filter(|i| !sets[*i].iter().any(|t| is_marker(t))).collect::<Vec<_>>();
        return if plain.len() == 1 && plain.len() < family.len() { only(plain) } else { None };
    }
    if w.iter().any(|x| OTHER.contains(&x.as_str())) {
        let held = prior.and_then(|p| family.iter().position(|d| d.id == p))?;
        return only((0..family.len()).filter(|i| *i != held).collect());
    }
    None
}

/// The one figure an answer states: the only figure, or the only one with a unit.
pub fn single_figure(answer: &str) -> Option<Figure> {
    let all = provenance::figures(answer);
    match all.len() {
        0 => None,
        1 => all.into_iter().next(),
        _ => {
            let mut with_unit = all.into_iter().filter(|f| f.unit.is_some());
            match (with_unit.next(), with_unit.next()) {
                (Some(f), None) => Some(f),
                _ => None,
            }
        }
    }
}

/// The figure a document answer resolved: the engine's typed value when it gave one (a table answer), else the one figure its prose states.
pub fn resolved_figure(r: &AskResult) -> Option<Figure> {
    match &r.resolved_value {
        Some(v) if v.number.parse::<f64>().is_ok() => Some(Figure { number: v.number.clone(), unit: v.unit.clone() }),
        _ => single_figure(&r.answer),
    }
}

/// `larger - smaller` for two figures in the same unit.
pub fn difference(a: &Figure, b: &Figure) -> Option<String> {
    if a.unit != b.unit {
        return None;
    }
    let (x, y): (f64, f64) = (a.number.parse().ok()?, b.number.parse().ok()?);
    Some(if x >= y { format!("{} - {}", a.number, b.number) } else { format!("{} - {}", b.number, a.number) })
}

/// What the earlier thread asks to have asked again.
#[derive(Debug, Default)]
pub struct Chain {
    pub questions: Vec<String>,
    /// A difference was asked for and is computed again from the new figures.
    pub difference: bool,
    /// The newest document turn ended on an unanswered version question.
    pub pending: bool,
    /// The turns a switch replaces.
    pub replaces: Vec<String>,
    /// Names of the documents the thread drew on.
    pub docs: Vec<String>,
    /// The document the conversation was last bound to.
    pub bound: Option<String>,
    pub action: Option<String>,
}

fn threaded(t: &Turn) -> bool {
    !t.unpublished && t.thread.as_ref().is_some_and(|th| th.superseded_by.is_none())
}

/// The questions to ask again, from the stored turns (oldest first, before the current one).
pub fn chain(prior: &[Turn]) -> Option<Chain> {
    let live: Vec<&Turn> = prior.iter().filter(|t| threaded(t)).collect();
    let base = live.last()?;
    let th = base.thread.as_ref()?;
    let mut questions: Vec<String> = th.facts.iter().map(|f| f.question.clone()).collect();
    let mut difference_asked = th.difference || th.kind == "difference";
    if th.kind == "ask" && !th.pending.is_empty() {
        // Every question in the trailing run that met the same unanswered version question still wants its answer.
        let run: Vec<&&Turn> = live.iter().rev().take_while(|t| t.thread.as_ref().is_some_and(|x| x.kind == "ask" && !x.pending.is_empty())).collect();
        questions = run.iter().rev().flat_map(|t| t.thread.iter().flat_map(|x| x.facts.iter().map(|f| f.question.clone()))).collect();
    }
    questions.dedup();
    let mut seen = vec![];
    questions.retain(|q| !q.is_empty() && !seen.contains(q) && { seen.push(q.clone()); true });
    if questions.len() > MAX_REPLAY {
        questions.drain(..questions.len() - MAX_REPLAY);
    }
    if questions.is_empty() {
        return None;
    }
    difference_asked |= live.iter().rev().take_while(|t| t.thread.as_ref().is_some_and(|x| x.kind != "ask")).any(|t| t.thread.as_ref().is_some_and(|x| x.difference));
    let replaces = live.iter().filter(|t| {
        let x = t.thread.as_ref().unwrap();
        x.facts.iter().any(|f| questions.contains(&f.question)) || (difference_asked && x.kind == "difference")
    }).map(|t| t.id.clone()).collect();
    let mut docs: Vec<String> = live.iter().flat_map(|t| t.thread.iter().flat_map(|x| x.docs.iter().cloned())).collect();
    docs.sort();
    docs.dedup();
    Some(Chain {
        questions, difference: difference_asked, pending: !th.pending.is_empty(), replaces, docs,
        bound: live.iter().rev().find_map(|t| t.thread.as_ref().and_then(|x| x.pin.as_ref()).map(|p| p.0.clone())),
        action: live.iter().rev().find_map(|t| t.action.as_ref().map(|a| a.id.clone())),
    })
}

fn names(docs: &[Doc]) -> String {
    docs.iter().map(|d| d.name.as_str()).collect::<Vec<_>>().join(" or ")
}

fn dedup_evidence(list: &mut Vec<Evidence>) {
    let mut seen: Vec<(String, String)> = vec![];
    list.retain(|e| {
        let k = (e.chunk_id.clone(), e.version_id.clone());
        !seen.contains(&k) && { seen.push(k); true }
    });
}

/// A stored figure that a later turn may lean on: it has a value, and the turn that produced it ended as a given, complete answer.
/// A figure of a withdrawn, qualified, revoked or unpublished turn is never one, whatever was stored with it.
pub fn usable(t: &Turn, f: &Fact) -> bool {
    f.value.is_some() && t.status == Status::Answered && !t.revoked && !t.unpublished
        && t.outcome.as_deref().is_none_or(|o| o == "complete")
}

impl Run<'_> {
    /// The library documents this turn may use: the client's own selection bounds them.
    async fn scoped_library(&self, req: &TurnRequest) -> Result<Vec<Doc>, ()> {
        let all = self.library().await?;
        Ok(all.into_iter()
            .filter(|d| req.documents.is_empty() || req.documents.contains(&d.document_id))
            .filter(|d| req.source_id.as_ref().is_none_or(|s| *s == d.source_id))
            .map(|d| Doc { id: d.document_id, name: d.name }).collect())
    }

    /// A version the user chose earlier and that is still in the library: the one an unscoped question stays with.
    pub(super) async fn bound_version(&self, context: &Context) -> Option<(String, String, String)> {
        let (id, action) = context.turns.iter().rev().find_map(|t| {
            let th = t.thread.as_ref()?;
            th.pin.as_ref().map(|p| (p.0.clone(), t.action.as_ref().map_or_else(|| t.id.clone(), |a| a.id.clone())))
        })?;
        let docs = self.inventory().await.ok()?;
        docs.into_iter().find(|(d, _)| *d == id).map(|(id, name)| (id, name, action))
    }

    /// After a document answer: what it resolved (for "and April?" and "the difference"), and, when the engine could not
    /// tell which of several versions to read, the versions that could have answered (a pending clarification).
    pub(super) async fn note_thread(&mut self, req: &TurnRequest, turn: &mut Turn, question: &str, r: &AskResult, pinned: Option<(String, String)>) {
        let answered = !r.abstained && !r.citations.is_empty()
            && r.answer_outcome.as_deref().and_then(docket_proto::turn::AnswerOutcome::parse).is_none_or(|o| o.is_answered());
        // Only a complete answer leaves a figure for later turns: a partial or withdrawn one binds none.
        let complete = r.answer_outcome.as_deref().is_none_or(|o| o == "complete");
        let value = (answered && complete && !r.carries_unsupported_figure()).then(|| resolved_figure(r)).flatten();
        let versions: Vec<String> = r.citations.iter().filter_map(|c| c.evidence_version_id.clone()).collect();
        let ambiguous = r.abstained && r.answer_outcome.as_deref() == Some("clarification_required") && pinned.is_none();
        let pending = if ambiguous {
            self.scoped_library(req).await.map(|d| families(&d).into_iter().flatten().map(|d| (d.id, d.name)).collect()).unwrap_or_default()
        } else {
            vec![]
        };
        let mut docs: Vec<String> = r.citations.iter().map(|c| c.source_display_name.clone()).collect();
        docs.sort();
        docs.dedup();
        turn.thread = Some(Thread {
            kind: "ask".into(), facts: vec![Fact { question: question.to_string(), value, versions }], pending, pin: pinned, docs,
            difference: false, superseded_by: None,
        });
    }

    /// A continuation ("And April?") of a conversation whose last document question is still waiting for the user to say which
    /// version to read: the engine is not asked again, because nothing has changed that could make it choose. The new question
    /// joins the waiting ones, so that the reply that names a version answers every one of them. Only a short continuation that
    /// names no library document qualifies; anything that stands on its own goes to the engine as before.
    pub(super) async fn remembered_version_question(&mut self, req: &TurnRequest, turn: &mut Turn, context: &Context, question: &str) -> bool {
        if !super::semantics::leans(&turn.original, true) {
            return false;
        }
        let Some(open) = chain(&context.turns).filter(|c| c.pending) else { return false };
        // About the same thing as a question that is waiting; a different subject ("And the rent?") is the engine's to answer.
        if !open.questions.iter().any(|q| super::semantics::related(q, question)) {
            return false;
        }
        let Some(pending) = context.turns.iter().rev().filter(|t| threaded(t)).find_map(|t| t.thread.as_ref().filter(|x| !x.pending.is_empty()).map(|x| x.pending.clone())) else { return false };
        let Ok(library) = self.scoped_library(req).await else { return false };
        if library.iter().any(|d| provenance::names_document(&turn.original, &d.name) || provenance::names_document(question, &d.name)) || selects(&words(&turn.original)) {
            return false;
        }
        turn.path = "deterministic".into();
        turn.notes.push("the version question from the previous turn is still open, so the engine was not asked again".into());
        turn.outcome = Some("clarification_required".into());
        turn.grounding = "none".into();
        let cands: Vec<Doc> = pending.iter().map(|(id, name)| Doc { id: id.clone(), name: name.clone() }).collect();
        turn.thread = Some(Thread { kind: "ask".into(), facts: vec![Fact { question: question.to_string(), value: None, versions: vec![] }], pending, pin: None, docs: vec![], difference: false, superseded_by: None });
        let say = format!("More than one version could answer ({}), so no figure has been given. Tell me which version to use.", names(&cands));
        self.end(turn, Status::NeedsClarification, &say);
        true
    }

    pub(super) async fn followup_turn(&mut self, req: &TurnRequest, turn: &mut Turn, context: &Context) -> bool {
        let Some(m) = classify(&turn.normalized) else { return false };
        match m {
            Move::Difference => self.difference_turn(turn, context),
            Move::Switch | Move::Pick => self.switch_turn(req, turn, context, m).await,
        }
    }

    /// The difference of the two figures the conversation resolved last, or a precise request for what is missing.
    fn difference_turn(&mut self, turn: &mut Turn, context: &Context) -> bool {
        let facts: Vec<(&Turn, &Fact)> = context.turns.iter().filter(|t| t.status != Status::Failed)
            .flat_map(|t| t.thread.iter().filter(|x| x.kind != "difference").flat_map(move |x| x.facts.iter().map(move |f| (t, f)))).collect();
        // The two newest questions (distinct), oldest first.
        let mut recent: Vec<(&Turn, &Fact)> = vec![];
        for (t, f) in facts.iter().rev() {
            if !recent.iter().any(|(_, g)| g.question == f.question) {
                recent.push((*t, *f));
            }
            if recent.len() == 2 {
                break;
            }
        }
        if recent.is_empty() {
            return false;
        }
        recent.reverse();
        let pending: Vec<(String, String)> = context.turns.iter().rev().find_map(|t| t.thread.as_ref().filter(|x| !x.pending.is_empty()).map(|x| x.pending.clone())).unwrap_or_default();
        let open = |turn: &mut Turn, say: String, facts: Vec<Fact>, pending: Vec<(String, String)>| {
            turn.thread = Some(Thread { kind: "difference".into(), facts, pending, pin: None, docs: vec![], difference: true, superseded_by: None });
            turn.outcome = Some("clarification_required".into());
            turn.grounding = "none".into();
            turn.answer = say;
            turn.status = Status::NeedsClarification;
        };
        let kept: Vec<Fact> = recent.iter().map(|(_, f)| (*f).clone()).collect();
        if recent.len() < 2 || recent.iter().any(|(t, f)| !usable(t, f)) {
            let say = if pending.is_empty() {
                format!("I can't give a difference yet: {} of the two figures it needs {} resolved so far. Which figures do you mean?",
                        if recent.len() < 2 { "only one" } else { "not both" }, if recent.len() < 2 { "has been" } else { "have been" })
            } else {
                let cands: Vec<Doc> = pending.iter().map(|(id, name)| Doc { id: id.clone(), name: name.clone() }).collect();
                format!("I can't give a difference yet: more than one version could answer ({}), so no figure has been given. Tell me which version to use.", names(&cands))
            };
            turn.notes.push("a difference was asked for before two figures were resolved".into());
            open(turn, say, kept, pending);
            return true;
        }
        // Figures that rest on different versions are not compared.
        let versions = |f: &Fact| { let mut v = f.versions.clone(); v.sort(); v.dedup(); v };
        let (a, b) = (recent[0].1, recent[1].1);
        if !versions(a).is_empty() && !versions(b).is_empty() && versions(a) != versions(b) {
            turn.notes.push("the two figures rest on different versions".into());
            open(turn, "Those two figures come from different versions of the document, so I haven't compared them. Which version do you want both from?".into(), kept, pending);
            return true;
        }
        let (Some(x), Some(y)) = (a.value.clone(), b.value.clone()) else { return false };
        debug_assert!(usable(recent[0].0, a) && usable(recent[1].0, b));
        let Some(expression) = difference(&x, &y) else {
            turn.notes.push("the two figures are in different units".into());
            open(turn, "Those two figures are not in the same unit, so I haven't compared them.".into(), kept, pending);
            return true;
        };
        turn.notes.push("the difference of the two figures resolved earlier in this conversation".into());
        self.calculate(turn, context, &expression);
        turn.thread = Some(Thread { kind: "difference".into(), facts: kept, pending: vec![], pin: None, docs: vec![], difference: true, superseded_by: None });
        true
    }

    /// Ask the earlier question or questions again of the version the user named, and bind the conversation to it.
    async fn switch_turn(&mut self, req: &TurnRequest, turn: &mut Turn, context: &Context, m: Move) -> bool {
        let Some(conv) = self.k.store.load(&self.conv) else { return false };
        let prior: Vec<Turn> = conv.turns.into_iter().take_while(|t| t.id != turn.id).collect();
        let Some(chain) = chain(&prior) else { return false };
        if m == Move::Pick && !chain.pending {
            return false;
        }
        let Ok(library) = self.scoped_library(req).await else { return false };
        let said = turn.normalized.clone();
        // The documents that could be meant: the family of the documents the thread drew on, or else the one family there is.
        let cited: Vec<Doc> = library.iter().filter(|d| chain.docs.contains(&d.name) || chain.bound.as_deref() == Some(d.id.as_str())).cloned().collect();
        let families = families(&library);
        let mut family: Vec<Doc> = families.iter().find(|f| f.iter().any(|d| cited.contains(d))).cloned().unwrap_or_default();
        if family.is_empty() {
            let named: Vec<&Vec<Doc>> = families.iter().filter(|f| f.iter().any(|d| provenance::names_document(&said, &d.name))).collect();
            family = match (families.len(), named.len()) {
                (1, _) => families[0].clone(),
                (_, 1) => named[0].clone(),
                _ => vec![],
            };
        }
        let said_a_version = selects(&words(&said)) || family.iter().any(|d| provenance::names_document(&said, &d.name));
        let chosen = if family.len() > 1 {
            choose(&said, &family, chain.bound.as_deref())
        } else if family.is_empty() && cited.len() == 1 && context.followup.dropped.iter().any(|d| d.name == cited[0].name) {
            // One document whose cited version is gone: the version the user means is its current one.
            Some(cited[0].clone())
        } else {
            None
        };
        let Some(target) = chosen else {
            if !said_a_version || (family.is_empty() && m == Move::Switch) {
                return false;
            }
            turn.notes.push("the version asked for could not be told from the words".into());
            turn.outcome = Some("clarification_required".into());
            turn.thread = Some(Thread { kind: "ask".into(), facts: vec![], pending: family.iter().map(|d| (d.id.clone(), d.name.clone())).collect(), pin: None, docs: vec![], difference: false, superseded_by: None });
            let say = if family.len() > 1 { format!("I can't tell which version you mean: {}. Name the file.", names(&family)) } else { "I can't tell which version you mean. Name the file.".to_string() };
            self.end(turn, Status::NeedsClarification, &say);
            return true;
        };
        turn.path = "deterministic".into();
        turn.relation = "scope_switch".into();
        turn.notes.push(format!("you chose {}, so the earlier question{} asked again of it", target.name, if chain.questions.len() == 1 { " was" } else { "s were" }));
        let last = chain.questions.last().cloned().unwrap_or_default();
        let origin = chain.action.clone().map_or(Origin::UserRequest, |action| Origin::ContextReference { action });
        let args = BTreeMap::from([
            ("question".to_string(), Arg { value: last, origin, parts: vec![] }),
            ("document".to_string(), Arg::new(target.name.clone(), Origin::UserRequest)),
        ]);
        if !self.dispatch(turn, "documents.ask", args) {
            return true;
        }
        let mut lines: Vec<String> = vec![];
        let mut facts: Vec<Fact> = vec![];
        let mut evidence: Vec<Evidence> = vec![];
        let mut values: Vec<Figure> = vec![];
        let mut outcomes: Vec<String> = vec![];
        let mut traces: Vec<serde_json::Value> = vec![];
        let mut answered = 0;
        for q in &chain.questions {
            let scope = Scope { source_id: req.source_id.clone(), folder: None, documents: Some(vec![target.id.clone()]) };
            let ask = AskRequest { question: q.clone(), scope: Some(scope), stream: false, history: vec![] };
            let ran = match self.worker_ask(turn, ask).await {
                Asked::NoSlot => return self.stop_switch(turn, Status::Cancelled, "That was cancelled, so there is no answer."),
                Asked::Busy => return self.stop_switch(turn, Status::Busy, "The document engine is busy with other questions, so I haven't run this one."),
                Asked::Lost => return self.stop_switch(turn, Status::Failed, "The question was lost before it was answered."),
                Asked::Ran(r) => r,
            };
            if self.stopped() {
                turn.outcome = Some("cancelled".into());
                return self.stop_switch(turn, Status::Cancelled, "That was cancelled, so there is no answer.");
            }
            let Ran { result, error, cancelled, .. } = ran;
            let result = match result {
                Some(mut r) => {
                    r.enforce_verification();
                    self.guard_trace(&mut r).await;
                    Some(r)
                }
                None => None,
            };
            let Some(r) = result else {
                if cancelled {
                    turn.outcome = Some("cancelled".into());
                    return self.stop_switch(turn, Status::Cancelled, "That was cancelled, so there is no answer.");
                }
                let (code, why) = error.unwrap_or_else(|| (String::new(), "it did not answer".into()));
                let (status, outcome) = match code.as_str() {
                    "no_content" => (Status::Abstained, "insufficient_evidence"),
                    "bad_request" => (Status::Abstained, "unsupported_operation"),
                    _ => (Status::Failed, "infrastructure_failure"),
                };
                turn.outcome = Some(outcome.into());
                return self.stop_switch(turn, status, &format!("I couldn't get an answer from {}: {why}.", target.name));
            };
            let ok = !r.abstained && !r.citations.is_empty()
                && r.answer_outcome.as_deref().and_then(docket_proto::turn::AnswerOutcome::parse).is_none_or(|o| o.is_answered());
            let value = (ok && r.answer_outcome.as_deref().is_none_or(|o| o == "complete") && !r.carries_unsupported_figure()).then(|| resolved_figure(&r)).flatten();
            let versions: Vec<String> = r.citations.iter().filter_map(|c| c.evidence_version_id.clone()).collect();
            traces.extend(r.diagnostic_trace.clone());
            if ok {
                answered += 1;
                values.extend(provenance::figures(&r.answer));
                evidence.extend(r.citations.iter().filter_map(|c| c.evidence_version_id.as_ref().map(|v| Evidence {
                    chunk_id: c.resolved_chunk_id.clone().unwrap_or_else(|| c.chunk_id.clone()), version_id: v.clone(), name: c.source_display_name.clone() })));
                turn.citations.extend(r.citations.clone());
            }
            outcomes.push(r.answer_outcome.clone().unwrap_or_else(|| if ok { "complete".into() } else { "insufficient_evidence".into() }));
            lines.push(r.answer.clone());
            facts.push(Fact { question: q.clone(), value, versions });
        }
        // A difference that was asked for is computed again, by code, from the figures this version gave.
        let figures: Vec<Figure> = facts.iter().filter_map(|f| f.value.clone()).collect();
        if chain.difference && figures.len() >= 2 && facts.iter().all(|f| f.value.is_some()) {
            let n = figures.len();
            if let Some(expression) = difference(&figures[n - 2], &figures[n - 1]) {
                if let Ok(v) = super::tools::evaluate(&expression) {
                    let unit = figures[n - 1].unit.clone();
                    let shown = format!("{}{}", v.show(), unit.as_deref().map(|u| format!(" {u}")).unwrap_or_default());
                    lines.push(format!("The difference is {expression} = {shown}."));
                    values.push(Figure { number: v.show(), unit });
                }
            }
        }
        dedup_evidence(&mut evidence);
        if let Some(a) = &mut turn.action {
            a.evidence = evidence;
            a.values = values;
        }
        turn.grounding = "documents".into();
        if !traces.is_empty() {
            let all = serde_json::Value::Array(traces);
            let bytes = all.to_string().len();
            turn.diagnostic_trace = Some(if bytes > docket_proto::api::AskResult::TRACE_MAX_BYTES { serde_json::json!({"truncated": true, "bytes": bytes}) } else { all });
        }
        let all = answered == chain.questions.len();
        turn.outcome = Some(if all { if outcomes.iter().any(|o| o != "complete") { "partial".to_string() } else { "complete".to_string() } }
                            else if answered > 0 { "partial".to_string() } else { outcomes.first().cloned().unwrap_or_else(|| "insufficient_evidence".into()) });
        let status = if answered > 0 { Status::Answered } else { Status::Abstained };
        turn.thread = Some(Thread {
            kind: "switch".into(), facts, pending: vec![], pin: Some((target.id.clone(), target.name.clone())), docs: vec![target.name.clone()],
            difference: chain.difference, superseded_by: None,
        });
        let text = format!("Using {}:\n{}", target.name, lines.iter().map(|l| clip(l, CONTEXT_CHARS * 4)).collect::<Vec<_>>().join("\n"));
        // The turns this one replaces: their figures belong to the version the user left.
        let (old, by) = (chain.replaces.clone(), turn.id.clone());
        let _ = self.k.store.amend(&self.conv, |c| {
            for t in c.turns.iter_mut().filter(|t| old.contains(&t.id)) {
                if let Some(th) = &mut t.thread {
                    th.superseded_by = Some(by.clone());
                }
            }
        });
        self.finish(turn, status, &text);
        true
    }

    fn stop_switch(&mut self, turn: &mut Turn, status: Status, text: &str) -> bool {
        self.finish(turn, status, text);
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn doc(id: &str, name: &str) -> Doc {
        Doc { id: id.into(), name: name.into() }
    }

    #[test]
    fn short_follow_ups_are_told_apart_without_reading_a_document() {
        assert_eq!(classify("What is the difference?"), Some(Move::Difference));
        assert_eq!(classify("And how much more is that?"), Some(Move::Difference));
        assert_eq!(classify("Use the revised report instead."), Some(Move::Switch));
        assert_eq!(classify("Can you switch to the original version"), Some(Move::Switch));
        assert_eq!(classify("the revised one"), Some(Move::Pick));
        // Naming a month, a file or another document makes it a request of its own.
        for said in ["What is the difference between March and April?", "What is the difference between the two reports?", "What was the expenditure in March?",
                     "Is the revised report better?", "Tell me about the original plan in detail please and also explain why it was changed so much"] {
            assert_eq!(classify(said), None, "{said}");
        }
    }

    #[test]
    fn versions_of_one_report_are_a_family_and_the_words_pick_exactly_one() {
        let lib = [doc("a", "Monthly_Expenditure_2026.xlsx"), doc("b", "Monthly_Expenditure_2026_Revised.xlsx"), doc("c", "Lease.pdf"), doc("d", "Roster v1.xlsx"), doc("e", "Roster v2.xlsx")];
        let fams = families(&lib);
        assert_eq!(fams.len(), 2);
        let f = &fams[0];
        for (said, want) in [("use the revised report", "b"), ("the revised one", "b"), ("use the original", "a"), ("switch to the latest version", "b"), ("use the older one", "a")] {
            assert_eq!(choose(said, f, None).map(|d| d.id), Some(want.to_string()), "{said}");
        }
        // The other one needs a version to be the other of; without one nothing is picked.
        assert_eq!(choose("use the other one", f, None), None);
        assert_eq!(choose("use the other one", f, Some("a")).map(|d| d.id), Some("b".into()));
        assert_eq!(choose("use v2", &fams[1], None).map(|d| d.id), Some("e".into()));
        assert_eq!(choose("use the report", f, None), None);
    }

    #[test]
    fn the_difference_is_computed_in_one_unit_only_and_a_single_figure_is_resolved_or_none() {
        let f = |n: &str, u: Option<&str>| Figure { number: n.into(), unit: u.map(String::from) };
        assert_eq!(difference(&f("12900", Some("INR")), &f("14950", Some("INR"))).as_deref(), Some("14950 - 12900"));
        assert_eq!(difference(&f("1", Some("INR")), &f("2", None)), None);
        assert_eq!(single_figure("Expenditure in March was 12,900 rupees. [Kiln-Sales.xlsx#1]"), Some(f("12900", Some("INR"))));
        assert_eq!(single_figure("12 items cost 400 rupees"), Some(f("400", Some("INR"))));
        assert_eq!(single_figure("12 items and 13 pieces"), None);
    }

    fn stored(status: Status, outcome: Option<&str>, value: bool) -> (Turn, Fact) {
        let mut t: Turn = serde_json::from_value(serde_json::json!({
            "id": "t1", "request_id": "r1", "original": "q", "normalized": "q", "channel": "typed", "status": "answered",
            "proposal": null, "relation": "", "refers_to": [], "path": "model", "action": null, "answer": "x", "grounding": "documents"
        })).unwrap();
        t.status = status;
        t.outcome = outcome.map(String::from);
        let f = Fact { question: "q".into(), value: value.then(|| Figure { number: "211".into(), unit: None }), versions: vec![] };
        (t, f)
    }

    #[test]
    fn a_stored_figure_is_usable_only_from_a_complete_answered_turn() {
        let ok = stored(Status::Answered, Some("complete"), true);
        assert!(usable(&ok.0, &ok.1));
        assert!(usable(&stored(Status::Answered, None, true).0, &stored(Status::Answered, None, true).1));
        // a figure stored with anything else is never one to lean on, whatever the stored value says (mutation: a value injected into the store)
        for (status, outcome) in [(Status::Answered, Some("partial")), (Status::Answered, Some("insufficient_evidence")), (Status::Abstained, Some("insufficient_evidence")),
                                  (Status::NeedsClarification, Some("clarification_required")), (Status::Failed, None), (Status::Denied, Some("authorization_failure"))] {
            let (t, f) = stored(status, outcome, true);
            assert!(!usable(&t, &f), "{status:?} {outcome:?}");
        }
        let (mut t, f) = stored(Status::Answered, Some("complete"), true);
        t.revoked = true;
        assert!(!usable(&t, &f));
        t.revoked = false;
        t.unpublished = true;
        assert!(!usable(&t, &f));
        let (t, f) = stored(Status::Answered, Some("complete"), false);
        assert!(!usable(&t, &f));
    }
}
