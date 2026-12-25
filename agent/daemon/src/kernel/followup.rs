//! Follow-ups that the conversation itself settles, read by code from the structured record of the earlier turns.
//!
//! * "What is the difference?" is the difference of the two figures the earlier turns resolved: never a question rewritten
//!   from file names, and never a figure that nobody resolved.
//! * "Use the revised report instead" (or "the other one", "the original") is a scope switch: the earlier question or
//!   questions are asked again of the named version when it is unambiguous, the turn is bound to that version, and the
//!   turns it replaces are marked superseded so that their figures are never carried forward.
//! * An ambiguity between versions is remembered on the turn that met it. A reply that names the version resolves it; a
//!   reply that does not leaves the safe abstention in place. The kernel never picks a version by policy.

use super::compare::{self, Op, Why};
use super::provenance::{self, Value as Figure};
use super::provenance::{Arg, Origin};
use super::store::{Fact, Thread};
use super::{clip, Asked, Context, Evidence, Ran, Run, Status, Turn, TurnRequest, CONTEXT_CHARS};
use docket_proto::api::{AskRequest, AskResult, Scope};
use std::collections::BTreeMap;

/// A library document as the follow-up resolver sees it.
#[derive(Debug, Clone, PartialEq)]
pub struct Doc {
    pub id: String,
    pub name: String,
}

const NEWER: [&str; 11] = [
    "revised",
    "updated",
    "amended",
    "corrected",
    "final",
    "latest",
    "newest",
    "newer",
    "new",
    "current",
    "revision",
];
const OLDER: [&str; 9] = [
    "original",
    "old",
    "older",
    "earlier",
    "previous",
    "prior",
    "initial",
    "first",
    "superseded",
];
const OTHER: [&str; 4] = ["other", "another", "different", "alternate"];
const CUES: [&str; 14] = [
    "use",
    "using",
    "switch",
    "switching",
    "instead",
    "rather",
    "prefer",
    "take",
    "try",
    "go",
    "pick",
    "choose",
    "select",
    "ask",
];
const LEAD: [&str; 18] = [
    "please", "ok", "okay", "now", "actually", "no", "so", "well", "sorry", "then", "can", "could",
    "you", "would", "just", "let", "lets", "us",
];
const QUESTION: [&str; 11] = [
    "what", "how", "why", "when", "where", "who", "which", "is", "are", "do", "does",
];
const MAX_REPLAY: usize = 4;

fn words(text: &str) -> Vec<String> {
    text.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .map(String::from)
        .collect()
}

fn is_marker(w: &str) -> bool {
    NEWER.contains(&w)
        || OLDER.contains(&w)
        || w == "copy"
        || w == "draft"
        || (w.len() > 1 && w.starts_with('v') && w[1..].bytes().all(|b| b.is_ascii_digit()))
        || (w.len() > 3 && w.starts_with("rev") && w[3..].bytes().all(|b| b.is_ascii_digit()))
}

/// The name without its version words: two documents with the same stem are versions of one report.
fn stem_key(name: &str) -> String {
    provenance::name_words(name)
        .into_iter()
        .filter(|w| !is_marker(w))
        .collect::<Vec<_>>()
        .join(" ")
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
    groups
        .into_iter()
        .map(|(_, g)| g)
        .filter(|g| g.len() > 1)
        .collect()
}

/// What kind of follow-up a short utterance is. Nothing here reads a document or a figure.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Move {
    Difference,
    /// "By how much did it change?", "What is the percentage change?": the change between two resolved figures, with its direction stated.
    Change,
    /// "Use the revised report instead."
    Switch,
    /// A bare reply that names a version ("the revised one"): meaningful only while a version question is open.
    Pick,
}

fn leading(said: &str) -> Vec<String> {
    words(said)
        .into_iter()
        .skip_while(|w| LEAD.contains(&w.as_str()))
        .collect()
}

fn selects(w: &[String]) -> bool {
    w.iter().any(|x| {
        NEWER.contains(&x.as_str()) || OLDER.contains(&x.as_str()) || OTHER.contains(&x.as_str())
    })
}

pub fn classify(said: &str) -> Option<Move> {
    if super::compare::is_change(said) {
        return Some(Move::Change);
    }
    if is_difference(said) {
        return Some(Move::Difference);
    }
    let w = leading(said);
    let first = w.first()?;
    if QUESTION.contains(&first.as_str()) {
        return None;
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

/// "What is the difference?" with nothing said about what to compare: no month, figure or file named, no other document, and no
/// subject of its own ("What is the difference in staffing?" is a question about staffing, not about the two figures).
pub fn is_difference(said: &str) -> bool {
    let w = words(said);
    if w.is_empty() || w.len() > 9 || !provenance::anchors(said).is_empty() {
        return false;
    }
    const COMPARATIVE: [&str; 14] = [
        "more",
        "less",
        "higher",
        "lower",
        "bigger",
        "smaller",
        "greater",
        "larger",
        "up",
        "down",
        "above",
        "below",
        "apart",
        "different",
    ];
    let joined = w.join(" ");
    let how_much = w.windows(3).any(|p| {
        p[0] == "how"
            && ((p[1] == "much" && COMPARATIVE.contains(&p[2].as_str()))
                || (p[1] == "far" && p[2] == "apart")
                || (p[1] == "different"))
    }) || joined.ends_with("how different");
    let asks = w.iter().any(|x| {
        matches!(
            x.as_str(),
            "difference" | "differences" | "differ" | "differs" | "gap" | "apart"
        )
    }) || how_much;
    // Every other word is function or deictic: anything else names a subject of its own.
    const OPEN: [&str; 41] = [
        "what", "whats", "s", "is", "are", "was", "were", "the", "a", "an", "that", "this", "it",
        "its", "they", "them", "and", "then", "now", "between", "two", "figures", "numbers",
        "values", "how", "much", "of", "than", "does", "do", "did", "there", "exactly", "so", "ok",
        "please", "tell", "me", "give", "show", "be",
    ];
    let subject = w.iter().any(|x| {
        !(OPEN.contains(&x.as_str())
            || COMPARATIVE.contains(&x.as_str())
            || LEAD.contains(&x.as_str())
            || matches!(
                x.as_str(),
                "difference"
                    | "differences"
                    | "differ"
                    | "differs"
                    | "gap"
                    | "far"
                    | "different"
                    | "compared"
                    | "to"
                    | "relative"
            ))
    });
    asks && !subject
        && !w.iter().any(|x| {
            matches!(
                x.as_str(),
                "version"
                    | "versions"
                    | "file"
                    | "files"
                    | "document"
                    | "documents"
                    | "report"
                    | "reports"
                    | "sheet"
                    | "sheets"
            )
        })
}

/// The version the user's words pick out of `family`, or `None` when they do not pick exactly one. `prior` is the
/// document the conversation was last bound to, which "the other one" is relative to.
pub fn choose(said: &str, family: &[Doc], prior: Option<&str>) -> Option<Doc> {
    let w = words(said);
    let sets: Vec<Vec<String>> = family
        .iter()
        .map(|d| provenance::name_words(&d.name))
        .collect();
    let common = |t: &String| sets.iter().all(|s| s.contains(t));
    // The words that tell this one apart ("revised", "v2", "final") when the user says one of them.
    let hits: Vec<usize> = sets
        .iter()
        .map(|s| s.iter().filter(|t| !common(t) && w.contains(t)).count())
        .collect();
    let best = hits.iter().copied().max().unwrap_or(0);
    if best > 0 {
        let at: Vec<usize> = (0..family.len()).filter(|i| hits[*i] == best).collect();
        return (at.len() == 1).then(|| family[at[0]].clone());
    }
    let marked = |s: &Vec<String>, list: &[&str]| s.iter().any(|t| list.contains(&t.as_str()));
    let only = |idx: Vec<usize>| (idx.len() == 1).then(|| family[idx[0]].clone());
    if w.iter().any(|x| NEWER.contains(&x.as_str())) {
        return only(
            (0..family.len())
                .filter(|i| marked(&sets[*i], &NEWER))
                .collect(),
        );
    }
    if w.iter().any(|x| OLDER.contains(&x.as_str())) {
        let named = (0..family.len())
            .filter(|i| marked(&sets[*i], &OLDER))
            .collect::<Vec<_>>();
        if named.len() == 1 {
            return only(named);
        }
        // The one that carries no version word, when another one does.
        let plain = (0..family.len())
            .filter(|i| !sets[*i].iter().any(|t| is_marker(t)))
            .collect::<Vec<_>>();
        return if plain.len() == 1 && plain.len() < family.len() {
            only(plain)
        } else {
            None
        };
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
    let one = match all.len() {
        0 => None,
        1 => all.into_iter().next(),
        _ => {
            let mut with_unit = all.into_iter().filter(|f| f.unit.is_some());
            match (with_unit.next(), with_unit.next()) {
                (Some(f), None) => Some(f),
                _ => None,
            }
        }
    }?;
    Some(if printed_negative(answer, &one.number) {
        Figure {
            number: format!("-{}", one.number),
            ..one
        }
    } else {
        one
    })
}

/// Whether every printing of `number` in the text carries a minus sign directly before it ("-1,500", "\u{2212}12.5", "$-40").
/// `provenance::figures` drops the sign, and a loss read as a gain would reverse a change or a difference, so the sign is checked
/// where a prose answer's figure is taken as an operand. Mixed printings (a sign on one, none on another) are not read as negative.
fn printed_negative(text: &str, number: &str) -> bool {
    let (mut signed, mut unsigned) = (0, 0);
    let chars: Vec<char> = text.chars().collect();
    let target: Vec<char> = number.chars().collect();
    let strip = |s: &[char]| s.iter().filter(|c| **c != ',').collect::<String>();
    let mut i = 0;
    while i < chars.len() {
        if chars[i].is_ascii_digit()
            && (i == 0
                || !(chars[i - 1].is_ascii_digit()
                    || matches!(chars[i - 1], ',' | '.')
                        && i >= 2
                        && chars[i - 2].is_ascii_digit()))
        {
            let mut j = i;
            while j < chars.len()
                && (chars[j].is_ascii_digit()
                    || (matches!(chars[j], ',' | '.')
                        && chars.get(j + 1).is_some_and(char::is_ascii_digit)))
            {
                j += 1;
            }
            let found: String = strip(&chars[i..j]);
            let want: String = target.iter().collect();
            if provenance::figures(&found)
                .first()
                .is_some_and(|f| f.number == want)
            {
                let before: Vec<char> = chars[..i]
                    .iter()
                    .rev()
                    .skip_while(|c| matches!(**c, '$' | '\u{20b9}' | '\u{20ac}' | '\u{a3}'))
                    .take(2)
                    .copied()
                    .collect();
                let minus = matches!(before.first(), Some('-' | '\u{2212}'))
                    && before.get(1).is_none_or(|c| !c.is_alphanumeric());
                if minus {
                    signed += 1
                } else {
                    unsigned += 1
                }
            }
            i = j;
        } else {
            i += 1;
        }
    }
    signed > 0 && unsigned == 0
}

pub fn quoted(r: &AskResult) -> bool {
    r.citation_violations.iter().any(|c| c == "prose_limited")
}

/// The figure a document answer resolved: the engine's typed value when it gave one (a table answer), else the one figure its prose states.
pub fn resolved_figure(r: &AskResult) -> Option<Figure> {
    // Quoted passages stand in for an answer that could not be proved: no figure in them is the answer.
    if quoted(r) {
        return None;
    }
    match &r.resolved_value {
        Some(v) if v.number.parse::<f64>().is_ok() => Some(Figure {
            number: v.number.clone(),
            unit: v.unit.clone(),
        }),
        _ => single_figure(&r.answer),
    }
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
    !t.unpublished
        && t.thread
            .as_ref()
            .is_some_and(|th| th.superseded_by.is_none())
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
        let run: Vec<&&Turn> = live
            .iter()
            .rev()
            .take_while(|t| {
                t.thread
                    .as_ref()
                    .is_some_and(|x| x.kind == "ask" && !x.pending.is_empty())
            })
            .collect();
        questions = run
            .iter()
            .rev()
            .flat_map(|t| {
                t.thread
                    .iter()
                    .flat_map(|x| x.facts.iter().map(|f| f.question.clone()))
            })
            .collect();
    }
    questions.dedup();
    let mut seen = vec![];
    questions.retain(|q| {
        !q.is_empty() && !seen.contains(q) && {
            seen.push(q.clone());
            true
        }
    });
    if questions.len() > MAX_REPLAY {
        questions.drain(..questions.len() - MAX_REPLAY);
    }
    if questions.is_empty() {
        return None;
    }
    difference_asked |= live
        .iter()
        .rev()
        .take_while(|t| t.thread.as_ref().is_some_and(|x| x.kind != "ask"))
        .any(|t| t.thread.as_ref().is_some_and(|x| x.difference));
    let replaces = live
        .iter()
        .filter(|t| {
            let x = t.thread.as_ref().unwrap();
            x.facts.iter().any(|f| questions.contains(&f.question))
                || (difference_asked && x.kind == "difference")
        })
        .map(|t| t.id.clone())
        .collect();
    let mut docs: Vec<String> = live
        .iter()
        .flat_map(|t| t.thread.iter().flat_map(|x| x.docs.iter().cloned()))
        .collect();
    docs.sort();
    docs.dedup();
    Some(Chain {
        questions,
        difference: difference_asked,
        pending: !th.pending.is_empty(),
        replaces,
        docs,
        bound: live.iter().rev().find_map(|t| {
            t.thread
                .as_ref()
                .and_then(|x| x.pin.as_ref())
                .map(|p| p.0.clone())
        }),
        action: live
            .iter()
            .rev()
            .find_map(|t| t.action.as_ref().map(|a| a.id.clone())),
    })
}

fn names(docs: &[Doc]) -> String {
    docs.iter()
        .map(|d| d.name.as_str())
        .collect::<Vec<_>>()
        .join(" or ")
}

fn dedup_evidence(list: &mut Vec<Evidence>) {
    let mut seen: Vec<(String, String)> = vec![];
    list.retain(|e| {
        let k = (e.chunk_id.clone(), e.version_id.clone());
        !seen.contains(&k) && {
            seen.push(k);
            true
        }
    });
}

/// A stored figure that a later turn may lean on: it has a value, and the turn that produced it ended as a given, complete answer.
/// A figure of a withdrawn, qualified, revoked or unpublished turn is never one, whatever was stored with it.
pub fn usable(t: &Turn, f: &Fact) -> bool {
    f.value.is_some()
        && t.status == Status::Answered
        && !t.revoked
        && !t.unpublished
        && t.outcome.as_deref().is_none_or(|o| o == "complete")
}

impl Run<'_> {
    /// The library documents this turn may use: the client's own selection bounds them.
    async fn scoped_library(&self, req: &TurnRequest) -> Result<Vec<Doc>, ()> {
        let all = self.library().await?;
        Ok(all
            .into_iter()
            .filter(|d| req.documents.is_empty() || req.documents.contains(&d.document_id))
            .filter(|d| req.source_id.as_ref().is_none_or(|s| *s == d.source_id))
            .map(|d| Doc {
                id: d.document_id,
                name: d.name,
            })
            .collect())
    }

    /// The document an unscoped question stays with, if the conversation has one. An elliptical follow-up ("And April?")
    /// stays with what the last document answer read. A choice between versions of one document also holds for a question
    /// about the same subject. Any other question searches the whole library: having named a file once does not hide the
    /// rest from what is asked next.
    pub(super) async fn bound_version(
        &self,
        context: &Context,
        said: &str,
        question: &str,
    ) -> Option<(String, String, String)> {
        let leaning = super::semantics::leans(said, context.pending().is_some());
        let latest = context
            .turns
            .iter()
            .rev()
            .find(|t| t.thread.as_ref().is_some_and(|th| th.kind == "ask"));
        let docs: Vec<Doc> = self
            .inventory()
            .await
            .ok()?
            .into_iter()
            .map(|(id, name)| Doc { id, name })
            .collect();
        let versions = families(&docs);
        let (t, pinned) = context
            .turns
            .iter()
            .rev()
            .find_map(|t| Some((t, t.thread.as_ref()?.pin.as_ref()?)))?;
        let chosen = versions.iter().flatten().any(|d| d.id == pinned.0);
        let same_subject = || {
            t.thread.as_ref().is_some_and(|th| {
                th.facts
                    .iter()
                    .any(|f| super::semantics::related(&f.question, question))
            })
        };
        let stays = if chosen {
            leaning || same_subject()
        } else {
            leaning && latest.is_some_and(|l| l.id == t.id)
        };
        if !stays {
            return None;
        }
        let action = t
            .action
            .as_ref()
            .map_or_else(|| t.id.clone(), |a| a.id.clone());
        docs.into_iter()
            .find(|d| d.id == pinned.0)
            .map(|d| (d.id, d.name, action))
    }

    /// After a document answer: what it resolved (for "and April?" and "the difference"), and, when the engine could not
    /// tell which of several versions to read, the versions that could have answered (a pending clarification).
    pub(super) async fn note_thread(
        &mut self,
        req: &TurnRequest,
        turn: &mut Turn,
        question: &str,
        r: &AskResult,
        pinned: Option<(String, String)>,
    ) {
        let answered = !r.abstained
            && !r.citations.is_empty()
            && r.answer_outcome
                .as_deref()
                .and_then(docket_proto::turn::AnswerOutcome::parse)
                .is_none_or(|o| o.is_answered());
        // Only a complete answer leaves a figure for later turns: a partial or withdrawn one binds none.
        let complete = r.answer_outcome.as_deref().is_none_or(|o| o == "complete");
        let value = (answered && complete && !r.carries_unsupported_figure())
            .then(|| resolved_figure(r))
            .flatten();
        let versions: Vec<String> = r
            .citations
            .iter()
            .filter_map(|c| c.evidence_version_id.clone())
            .collect();
        let ambiguous = r.abstained
            && r.answer_outcome.as_deref() == Some("clarification_required")
            && pinned.is_none();
        let pending = if ambiguous {
            self.scoped_library(req)
                .await
                .map(|d| {
                    families(&d)
                        .into_iter()
                        .flatten()
                        .map(|d| (d.id, d.name))
                        .collect()
                })
                .unwrap_or_default()
        } else {
            vec![]
        };
        let mut docs: Vec<String> = r
            .citations
            .iter()
            .map(|c| c.source_display_name.clone())
            .collect();
        docs.sort();
        docs.dedup();
        turn.thread = Some(Thread {
            kind: "ask".into(),
            facts: vec![Fact {
                question: question.to_string(),
                value,
                versions,
                cites: if answered && complete {
                    r.citations.clone()
                } else {
                    vec![]
                },
            }],
            pending,
            pin: pinned,
            docs,
            difference: false,
            superseded_by: None,
        });
    }

    /// A continuation ("And April?") of a conversation whose last document question is still waiting for the user to say which
    /// version to read: the engine is not asked again, because nothing has changed that could make it choose. The new question
    /// joins the waiting ones, so that the reply that names a version answers every one of them. Only a short continuation that
    /// names no library document qualifies; anything that stands on its own goes to the engine as before.
    pub(super) async fn remembered_version_question(
        &mut self,
        req: &TurnRequest,
        turn: &mut Turn,
        context: &Context,
        question: &str,
    ) -> bool {
        if !super::semantics::leans(&turn.original, true) {
            return false;
        }
        let Some(open) = chain(&context.turns).filter(|c| c.pending) else {
            return false;
        };
        // About the same thing as a question that is waiting; a different subject ("And the rent?") is the engine's to answer.
        if !open
            .questions
            .iter()
            .any(|q| super::semantics::related(q, question))
        {
            return false;
        }
        let Some(pending) = context
            .turns
            .iter()
            .rev()
            .filter(|t| threaded(t))
            .find_map(|t| {
                t.thread
                    .as_ref()
                    .filter(|x| !x.pending.is_empty())
                    .map(|x| x.pending.clone())
            })
        else {
            return false;
        };
        let Ok(library) = self.scoped_library(req).await else {
            return false;
        };
        if library.iter().any(|d| {
            provenance::names_document(&turn.original, &d.name)
                || provenance::names_document(question, &d.name)
        }) || selects(&words(&turn.original))
        {
            return false;
        }
        turn.path = "deterministic".into();
        turn.notes.push("the version question from the previous turn is still open, so the engine was not asked again".into());
        turn.outcome = Some("clarification_required".into());
        turn.grounding = "none".into();
        let cands: Vec<Doc> = pending
            .iter()
            .map(|(id, name)| Doc {
                id: id.clone(),
                name: name.clone(),
            })
            .collect();
        turn.thread = Some(Thread {
            kind: "ask".into(),
            facts: vec![Fact {
                question: question.to_string(),
                value: None,
                ..Default::default()
            }],
            pending,
            pin: None,
            docs: vec![],
            difference: false,
            superseded_by: None,
        });
        let say = format!("More than one version could answer ({}), so no figure has been given. Tell me which version to use.", names(&cands));
        self.end(turn, Status::NeedsClarification, &say);
        true
    }

    pub(super) async fn followup_turn(
        &mut self,
        req: &TurnRequest,
        turn: &mut Turn,
        context: &Context,
    ) -> bool {
        let Some(m) = classify(&turn.normalized) else {
            return false;
        };
        match m {
            Move::Difference => self.difference_turn(turn, context),
            Move::Change => self.compare_turn(turn, context, super::compare::Op::Change),
            Move::Switch | Move::Pick => self.switch_turn(req, turn, context, m).await,
        }
    }

    fn difference_turn(&mut self, turn: &mut Turn, context: &Context) -> bool {
        self.compare_turn(turn, context, Op::Difference)
    }

    /// The difference or change of the two figures the conversation resolved last, or a precise request for what is missing.
    /// Operands must be usable (a complete, published, un-revoked answer), cited, in one unit, and the same measure of the same
    /// entity; they differ in the period or (for a change) the document version. The answer names both operands, their unit and
    /// sources, and says which way the subtraction goes.
    fn compare_turn(&mut self, turn: &mut Turn, context: &Context, op: Op) -> bool {
        let across = op == Op::Change;
        let mut pool: Vec<&Turn> = context.turns.iter().collect();
        if across {
            pool.extend(context.replaced.iter());
            pool.sort_by_key(|t| t.at_ms);
        }
        let facts: Vec<(&Turn, &Fact)> = pool
            .iter()
            .filter(|t| t.status != Status::Failed)
            .flat_map(|t| {
                t.thread
                    .iter()
                    .filter(|x| x.kind != "difference")
                    .flat_map(move |x| x.facts.iter().map(move |f| (*t, f)))
            })
            .collect();
        // The two newest distinct figures (a figure is its question, and for a change also the version it rests on), oldest first.
        let key = |f: &Fact| {
            let mut v = f.versions.clone();
            v.sort();
            v.dedup();
            (f.question.clone(), if across { v } else { vec![] })
        };
        let mut recent: Vec<(&Turn, &Fact)> = vec![];
        for (t, f) in facts.iter().rev() {
            if !recent.iter().any(|(_, g)| key(g) == key(f)) {
                recent.push((*t, *f));
            }
            if recent.len() == 2 {
                break;
            }
        }
        if recent.is_empty() || (across && recent.len() < 2) {
            return false;
        }
        // Three or more distinct figures of one measure and no comparison made yet: which two is the user's to say.
        if !across
            && recent.len() == 2
            && !context.turns.iter().any(|t| {
                t.status == Status::Answered
                    && t.thread.as_ref().is_some_and(|x| x.kind == "difference")
            })
        {
            let measure = compare::measure_key(&recent[0].1.question);
            let mut same: Vec<&Fact> = vec![];
            for (_, f) in facts.iter() {
                // distinct figures: the same measure at a different period (or version); one question asked twice is one figure
                let again = |g: &&Fact| {
                    compare::period_key(&g.question) == compare::period_key(&f.question)
                        && g.versions == f.versions
                };
                if f.value.is_some()
                    && compare::measure_key(&f.question) == measure
                    && !same.iter().any(again)
                {
                    same.push(*f);
                }
            }
            if same.len() >= 3 {
                let names: Vec<String> = same.iter().map(|f| compare::label(f, f)).collect();
                turn.notes.push("a difference was asked for with three or more figures of one measure resolved; the pair was not guessed".into());
                turn.thread = Some(Thread {
                    kind: "ask".into(),
                    facts: vec![],
                    pending: vec![],
                    pin: None,
                    docs: vec![],
                    difference: false,
                    superseded_by: None,
                });
                turn.outcome = Some("clarification_required".into());
                turn.grounding = "none".into();
                turn.answer = format!("More than two figures have been resolved ({}), so a difference could be between any two of them. Which two do you mean?", names.join(", "));
                turn.status = Status::NeedsClarification;
                return true;
            }
        }
        recent.reverse();
        let pending: Vec<(String, String)> = context
            .turns
            .iter()
            .rev()
            .find_map(|t| {
                t.thread
                    .as_ref()
                    .filter(|x| !x.pending.is_empty())
                    .map(|x| x.pending.clone())
            })
            .unwrap_or_default();
        let open =
            |turn: &mut Turn, say: String, facts: Vec<Fact>, pending: Vec<(String, String)>| {
                turn.thread = Some(Thread {
                    kind: "difference".into(),
                    facts,
                    pending,
                    pin: None,
                    docs: vec![],
                    difference: true,
                    superseded_by: None,
                });
                turn.outcome = Some("clarification_required".into());
                turn.grounding = "none".into();
                turn.answer = say;
                turn.status = Status::NeedsClarification;
            };
        let kept: Vec<Fact> = recent.iter().map(|(_, f)| (*f).clone()).collect();
        let noun = if across { "change" } else { "difference" };
        if recent.len() < 2 || recent.iter().any(|(t, f)| !usable(t, f)) {
            let say = if pending.is_empty() {
                format!("I can't give a {noun} yet: {} of the two figures it needs {} resolved so far. Which figures do you mean?",
                        if recent.len() < 2 { "only one" } else { "not both" }, if recent.len() < 2 { "has been" } else { "have been" })
            } else {
                let cands: Vec<Doc> = pending
                    .iter()
                    .map(|(id, name)| Doc {
                        id: id.clone(),
                        name: name.clone(),
                    })
                    .collect();
                format!("I can't give a {noun} yet: more than one version could answer ({}), so no figure has been given. Tell me which version to use.", names(&cands))
            };
            turn.notes.push(format!(
                "a {noun} was asked for before two usable figures were resolved"
            ));
            open(turn, say, kept, pending);
            return true;
        }
        let (a, b) = (recent[0].1, recent[1].1);
        if let Err(why) = compare::comparable(a, b, across) {
            let note = format!("the two figures were not compared: {why:?}");
            let say = match why {
                Why::NoSource => format!("I can't give a {noun}: one of the two figures has no cited source, so I haven't used it. Which figures do you mean?"),
                Why::Unit(x, y) => format!("Those two figures are not in the same unit ({x} and {y}), so I haven't compared them."),
                Why::Measure => format!("Those two figures answer different questions (\"{}\" and \"{}\"), so they are not the same measure of the same thing and I haven't compared them. Which two figures do you mean?",
                                        clip(&a.question, 90), clip(&b.question, 90)),
                Why::Nothing => format!("Those two figures are the same measure for the same period and version, so there is nothing to compare. Which {} do you mean?", if across { "change" } else { "two figures" }),
                Why::BothVersionAndPeriod => "Those two figures differ in both the period and the document version, so a comparison would mix two things. Which version do you want both from?".into(),
                Why::Versions => "Those two figures come from different versions of the document, so I haven't compared them. Which version do you want both from?".into(),
            };
            turn.notes.push(note);
            open(turn, say, kept, pending);
            return true;
        }
        let Some(said) = compare::render(op, compare::wants_percent(&turn.original), a, b) else {
            return false;
        };
        debug_assert!(usable(recent[0].0, a) && usable(recent[1].0, b));
        let act = |t: &Turn| {
            t.action
                .as_ref()
                .map_or_else(|| t.id.clone(), |x| x.id.clone())
        };
        let (ida, idb) = (act(recent[0].0), act(recent[1].0));
        let origin = |n: &str| Origin::ToolResult {
            action: if a
                .value
                .as_ref()
                .is_some_and(|v| v.number.trim_start_matches('-') == n.trim_start_matches('-'))
            {
                ida.clone()
            } else {
                idb.clone()
            },
        };
        let parts: Vec<(String, Origin)> = provenance::figures(&said.expression)
            .into_iter()
            .map(|v| {
                let o = origin(&v.number);
                (v.number, o)
            })
            .collect();
        let mut derived = vec![ida, idb];
        derived.dedup();
        turn.notes.push(format!(
            "the {noun} of the two figures resolved earlier in this conversation; direction stated"
        ));
        turn.refers_to = derived.clone();
        let args = BTreeMap::from([(
            "expression".to_string(),
            Arg {
                value: said.expression.clone(),
                origin: Origin::ModelProposed,
                parts,
            },
        )]);
        if !self.dispatch(turn, "calculator", args) {
            return true;
        }
        let mut cites: Vec<docket_proto::api::Citation> = vec![];
        for c in a.cites.iter().chain(b.cites.iter()) {
            if !cites
                .iter()
                .any(|x| x.chunk_id == c.chunk_id && x.evidence_version_id == c.evidence_version_id)
            {
                cites.push(c.clone());
            }
        }
        let held: Vec<Evidence> = recent
            .iter()
            .filter_map(|(t, _)| t.action.as_ref())
            .flat_map(|x| x.evidence.clone())
            .collect();
        if let Some(act) = &mut turn.action {
            act.values = said.values.clone();
            act.derived_from = derived;
            act.evidence = cites
                .iter()
                .filter_map(|c| {
                    c.evidence_version_id.as_ref().map(|v| Evidence {
                        chunk_id: c
                            .resolved_chunk_id
                            .clone()
                            .unwrap_or_else(|| c.chunk_id.clone()),
                        version_id: v.clone(),
                        document_id: held
                            .iter()
                            .find(|e| &e.version_id == v && !e.document_id.is_empty())
                            .map(|e| e.document_id.clone())
                            .unwrap_or_default(),
                        name: c.source_display_name.clone(),
                    })
                })
                .collect();
        }
        turn.citations = cites;
        turn.grounding = "computed".into();
        turn.thread = Some(Thread {
            kind: "difference".into(),
            facts: kept,
            pending: vec![],
            pin: None,
            docs: vec![],
            difference: true,
            superseded_by: None,
        });
        self.finish(turn, Status::Answered, &said.text);
        true
    }

    /// Ask the earlier question or questions again of the version the user named, and bind the conversation to it.
    async fn switch_turn(
        &mut self,
        req: &TurnRequest,
        turn: &mut Turn,
        context: &Context,
        m: Move,
    ) -> bool {
        let Some(conv) = self.k.store.load(&self.conv) else {
            return false;
        };
        let prior: Vec<Turn> = conv
            .turns
            .into_iter()
            .take_while(|t| t.id != turn.id)
            .collect();
        let Some(chain) = chain(&prior) else {
            return false;
        };
        if m == Move::Pick && !chain.pending {
            return false;
        }
        let Ok(library) = self.scoped_library(req).await else {
            return false;
        };
        let said = turn.normalized.clone();
        // The documents that could be meant: the family of the documents the thread drew on, or else the one family there is.
        let cited: Vec<Doc> = library
            .iter()
            .filter(|d| {
                chain.docs.contains(&d.name) || chain.bound.as_deref() == Some(d.id.as_str())
            })
            .cloned()
            .collect();
        let families = families(&library);
        let mut family: Vec<Doc> = families
            .iter()
            .find(|f| f.iter().any(|d| cited.contains(d)))
            .cloned()
            .unwrap_or_default();
        if family.is_empty() {
            let named: Vec<&Vec<Doc>> = families
                .iter()
                .filter(|f| f.iter().any(|d| provenance::names_document(&said, &d.name)))
                .collect();
            family = match (families.len(), named.len()) {
                (1, _) => families[0].clone(),
                (_, 1) => named[0].clone(),
                _ => vec![],
            };
        }
        let said_a_version = selects(&words(&said))
            || family
                .iter()
                .any(|d| provenance::names_document(&said, &d.name));
        let chosen = if family.len() > 1 {
            choose(&said, &family, chain.bound.as_deref())
        } else if family.is_empty()
            && cited.len() == 1
            && context
                .followup
                .dropped
                .iter()
                .any(|d| d.name == cited[0].name)
        {
            // One document whose cited version is gone: the version the user means is its current one.
            Some(cited[0].clone())
        } else {
            None
        };
        let Some(target) = chosen else {
            if !said_a_version || (family.is_empty() && m == Move::Switch) {
                return false;
            }
            turn.notes
                .push("the version asked for could not be told from the words".into());
            turn.outcome = Some("clarification_required".into());
            turn.thread = Some(Thread {
                kind: "ask".into(),
                facts: vec![],
                pending: family
                    .iter()
                    .map(|d| (d.id.clone(), d.name.clone()))
                    .collect(),
                pin: None,
                docs: vec![],
                difference: false,
                superseded_by: None,
            });
            let say = if family.len() > 1 {
                format!(
                    "I can't tell which version you mean: {}. Name the file.",
                    names(&family)
                )
            } else {
                "I can't tell which version you mean. Name the file.".to_string()
            };
            self.end(turn, Status::NeedsClarification, &say);
            return true;
        };
        turn.path = "deterministic".into();
        turn.relation = "scope_switch".into();
        turn.notes.push(format!(
            "you chose {}, so the earlier question{} asked again of it",
            target.name,
            if chain.questions.len() == 1 {
                " was"
            } else {
                "s were"
            }
        ));
        let last = chain.questions.last().cloned().unwrap_or_default();
        let origin =
            chain
                .action
                .clone()
                .map_or(Origin::UserRequest, |action| Origin::ContextReference {
                    action,
                });
        let args = BTreeMap::from([
            (
                "question".to_string(),
                Arg {
                    value: last,
                    origin,
                    parts: vec![],
                },
            ),
            (
                "document".to_string(),
                Arg::new(target.name.clone(), Origin::UserRequest),
            ),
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
        // Each question is read with the ones already asked again of this file; the other version's answers are not sent.
        let mut asked: Vec<docket_proto::api::Turn> = vec![];
        for q in &chain.questions {
            let scope = Scope {
                source_id: req.source_id.clone(),
                folder: None,
                documents: Some(vec![target.id.clone()]),
            };
            let ask = AskRequest {
                question: q.clone(),
                scope: Some(scope),
                stream: false,
                history: asked.clone(),
            };
            let ran = match self.worker_ask(turn, ask).await {
                Asked::NoSlot => {
                    return self.stop_switch(
                        turn,
                        Status::Cancelled,
                        "That was cancelled, so there is no answer.",
                    )
                }
                Asked::Busy => return self.stop_switch(
                    turn,
                    Status::Busy,
                    "The document engine is busy with other questions, so I haven't run this one.",
                ),
                Asked::Lost => {
                    return self.stop_switch(
                        turn,
                        Status::Failed,
                        "The question was lost before it was answered.",
                    )
                }
                Asked::Ran(r) => r,
            };
            if self.stopped() {
                turn.outcome = Some("cancelled".into());
                return self.stop_switch(
                    turn,
                    Status::Cancelled,
                    "That was cancelled, so there is no answer.",
                );
            }
            let Ran {
                result,
                error,
                cancelled,
                ..
            } = ran;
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
                    return self.stop_switch(
                        turn,
                        Status::Cancelled,
                        "That was cancelled, so there is no answer.",
                    );
                }
                let (code, why) =
                    error.unwrap_or_else(|| (String::new(), "it did not answer".into()));
                let (status, outcome) = match code.as_str() {
                    "no_content" => (Status::Abstained, "insufficient_evidence"),
                    "bad_request" => (Status::Abstained, "unsupported_operation"),
                    _ => (Status::Failed, "infrastructure_failure"),
                };
                turn.outcome = Some(outcome.into());
                return self.stop_switch(
                    turn,
                    status,
                    &format!("I couldn't get an answer from {}: {why}.", target.name),
                );
            };
            let ok = !r.abstained
                && !r.citations.is_empty()
                && r.answer_outcome
                    .as_deref()
                    .and_then(docket_proto::turn::AnswerOutcome::parse)
                    .is_none_or(|o| o.is_answered());
            let value = (ok
                && r.answer_outcome.as_deref().is_none_or(|o| o == "complete")
                && !r.carries_unsupported_figure())
            .then(|| resolved_figure(&r))
            .flatten();
            let versions: Vec<String> = r
                .citations
                .iter()
                .filter_map(|c| c.evidence_version_id.clone())
                .collect();
            if asked.len() == 6 {
                asked.remove(0);
            }
            asked.push(docket_proto::api::Turn {
                question: q.chars().take(500).collect(),
                answer: if ok {
                    r.answer.chars().take(1_000).collect()
                } else {
                    String::new()
                },
            });
            traces.extend(r.diagnostic_trace.clone());
            if ok {
                answered += 1;
                values.extend(provenance::figures(&r.answer));
                evidence.extend(r.citations.iter().filter_map(|c| {
                    c.evidence_version_id.as_ref().map(|v| Evidence {
                        chunk_id: c
                            .resolved_chunk_id
                            .clone()
                            .unwrap_or_else(|| c.chunk_id.clone()),
                        version_id: v.clone(),
                        document_id: r.document_of(&c.chunk_id),
                        name: c.source_display_name.clone(),
                    })
                }));
                turn.citations.extend(r.citations.clone());
            }
            outcomes.push(r.answer_outcome.clone().unwrap_or_else(|| {
                if ok {
                    "complete".into()
                } else {
                    "insufficient_evidence".into()
                }
            }));
            lines.push(r.answer.clone());
            facts.push(Fact {
                question: q.clone(),
                cites: if value.is_some() {
                    r.citations.clone()
                } else {
                    vec![]
                },
                value,
                versions,
            });
        }
        // A difference that was asked for is computed again, by code, from the figures this version gave.
        if chain.difference && facts.len() >= 2 && facts.iter().all(|f| f.value.is_some()) {
            let (x, y) = (&facts[facts.len() - 2], &facts[facts.len() - 1]);
            if compare::comparable(x, y, false).is_ok() {
                if let Some(said) = compare::render(Op::Difference, false, x, y) {
                    lines.push(said.text);
                    values.extend(said.values);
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
            turn.diagnostic_trace =
                Some(if bytes > docket_proto::api::AskResult::TRACE_MAX_BYTES {
                    serde_json::json!({"truncated": true, "bytes": bytes})
                } else {
                    all
                });
        }
        let all = answered == chain.questions.len();
        turn.outcome = Some(if all {
            if outcomes.iter().any(|o| o != "complete") {
                "partial".to_string()
            } else {
                "complete".to_string()
            }
        } else if answered > 0 {
            "partial".to_string()
        } else {
            outcomes
                .first()
                .cloned()
                .unwrap_or_else(|| "insufficient_evidence".into())
        });
        let status = if answered > 0 {
            Status::Answered
        } else {
            Status::Abstained
        };
        turn.thread = Some(Thread {
            kind: "switch".into(),
            facts,
            pending: vec![],
            pin: Some((target.id.clone(), target.name.clone())),
            docs: vec![target.name.clone()],
            difference: chain.difference,
            superseded_by: None,
        });
        let text = format!(
            "Using {}:\n{}",
            target.name,
            lines
                .iter()
                .map(|l| clip(l, CONTEXT_CHARS * 4))
                .collect::<Vec<_>>()
                .join("\n")
        );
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
        Doc {
            id: id.into(),
            name: name.into(),
        }
    }

    #[test]
    fn short_follow_ups_are_told_apart_without_reading_a_document() {
        assert_eq!(classify("What is the difference?"), Some(Move::Difference));
        assert_eq!(
            classify("And how much more is that?"),
            Some(Move::Difference)
        );
        assert_eq!(
            classify("Use the revised report instead."),
            Some(Move::Switch)
        );
        assert_eq!(
            classify("Can you switch to the original version"),
            Some(Move::Switch)
        );
        assert_eq!(classify("the revised one"), Some(Move::Pick));
        // Naming a month, a file or another document makes it a request of its own.
        for said in ["What is the difference between March and April?", "What is the difference between the two reports?", "What was the expenditure in March?",
                     "Is the revised report better?", "Tell me about the original plan in detail please and also explain why it was changed so much"] {
            assert_eq!(classify(said), None, "{said}");
        }
    }

    #[test]
    fn versions_of_one_report_are_a_family_and_the_words_pick_exactly_one() {
        let lib = [
            doc("a", "Monthly_Expenditure_2026.xlsx"),
            doc("b", "Monthly_Expenditure_2026_Revised.xlsx"),
            doc("c", "Lease.pdf"),
            doc("d", "Roster v1.xlsx"),
            doc("e", "Roster v2.xlsx"),
        ];
        let fams = families(&lib);
        assert_eq!(fams.len(), 2);
        let f = &fams[0];
        for (said, want) in [
            ("use the revised report", "b"),
            ("the revised one", "b"),
            ("use the original", "a"),
            ("switch to the latest version", "b"),
            ("use the older one", "a"),
        ] {
            assert_eq!(
                choose(said, f, None).map(|d| d.id),
                Some(want.to_string()),
                "{said}"
            );
        }
        // The other one needs a version to be the other of; without one nothing is picked.
        assert_eq!(choose("use the other one", f, None), None);
        assert_eq!(
            choose("use the other one", f, Some("a")).map(|d| d.id),
            Some("b".into())
        );
        assert_eq!(
            choose("use v2", &fams[1], None).map(|d| d.id),
            Some("e".into())
        );
        assert_eq!(choose("use the report", f, None), None);
    }

    #[test]
    fn the_difference_is_computed_in_one_unit_only_and_a_single_figure_is_resolved_or_none() {
        let f = |n: &str, u: Option<&str>| Figure {
            number: n.into(),
            unit: u.map(String::from),
        };
        assert_eq!(
            single_figure("Expenditure in March was 12,900 rupees. [Kiln-Sales.xlsx#1]"),
            Some(f("12900", Some("INR")))
        );
        assert_eq!(
            single_figure("12 items cost 400 rupees"),
            Some(f("400", Some("INR")))
        );
        assert_eq!(single_figure("12 items and 13 pieces"), None);
    }

    fn stored(status: Status, outcome: Option<&str>, value: bool) -> (Turn, Fact) {
        let mut t: Turn = serde_json::from_value(serde_json::json!({
            "id": "t1", "request_id": "r1", "original": "q", "normalized": "q", "channel": "typed", "status": "answered",
            "proposal": null, "relation": "", "refers_to": [], "path": "model", "action": null, "answer": "x", "grounding": "documents"
        })).unwrap();
        t.status = status;
        t.outcome = outcome.map(String::from);
        let f = Fact {
            question: "q".into(),
            value: value.then(|| Figure {
                number: "211".into(),
                unit: None,
            }),
            ..Default::default()
        };
        (t, f)
    }

    #[test]
    fn a_stored_figure_is_usable_only_from_a_complete_answered_turn() {
        let ok = stored(Status::Answered, Some("complete"), true);
        assert!(usable(&ok.0, &ok.1));
        assert!(usable(
            &stored(Status::Answered, None, true).0,
            &stored(Status::Answered, None, true).1
        ));
        // a figure stored with anything else is never one to lean on, whatever the stored value says (mutation: a value injected into the store)
        for (status, outcome) in [
            (Status::Answered, Some("partial")),
            (Status::Answered, Some("insufficient_evidence")),
            (Status::Abstained, Some("insufficient_evidence")),
            (Status::NeedsClarification, Some("clarification_required")),
            (Status::Failed, None),
            (Status::Denied, Some("authorization_failure")),
        ] {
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

    #[test]
    fn difference_paraphrases_lean_on_the_two_figures_and_a_subject_makes_it_a_question() {
        for said in [
            "What is the difference?",
            "How much more is that?",
            "How much higher is it?",
            "How much lower is it than that?",
            "What's the gap?",
            "How far apart are they?",
            "How much less?",
            "What is the difference between them?",
        ] {
            assert_eq!(classify(said), Some(Move::Difference), "{said}");
        }
        for said in [
            "What is the difference in staffing?",
            "What is the gap in the budget?",
            "How much higher is the Libraries figure?",
            "What is the difference between the two reports?",
            "How much more did it cost in March?",
        ] {
            assert_ne!(classify(said), Some(Move::Difference), "{said}");
        }
        assert_eq!(
            classify("By what percent did it increase?"),
            Some(Move::Change)
        );
        assert_eq!(classify("What's the delta?"), Some(Move::Change));
    }

    #[test]
    fn a_minus_sign_in_a_prose_answer_is_kept_and_a_mixed_printing_is_not_read_as_negative() {
        let f = |n: &str, u: Option<&str>| Figure {
            number: n.into(),
            unit: u.map(String::from),
        };
        assert_eq!(
            single_figure("The net result was -1,500 USD."),
            Some(f("-1500", Some("USD")))
        );
        assert_eq!(
            single_figure("The net result was \u{2212}12.5%."),
            Some(f("-12.5", Some("percent")))
        );
        assert_eq!(
            single_figure("Revenue in Q1-2025 was 40 USD."),
            Some(f("40", Some("USD")))
        );
        assert_eq!(single_figure("The result was 15 USD, not -15 USD."), None);
    }
}

#[cfg(test)]
mod quoted_tests {
    use super::*;

    #[test]
    fn a_figure_in_quoted_passages_is_not_the_resolved_answer() {
        let mut r: AskResult = serde_json::from_value(serde_json::json!({
            "answer": "The cited passages state:\n> The fee is 275 USD.", "abstained": false, "citation_violations": ["prose_limited"]
        }))
        .unwrap();
        assert_eq!(resolved_figure(&r), None);
        r.citation_violations.clear();
        assert_eq!(resolved_figure(&r).map(|f| f.number), Some("275".into()));
    }
}
