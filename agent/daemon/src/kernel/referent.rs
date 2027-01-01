//! A follow-up whose subject is a pronoun ("By how much did it change?", "And for the other?") is never forwarded to the
//! document engine as if it were a standalone question. Its referent is read, by code, from the structured facts that the
//! earlier turns of the conversation resolved; when no single antecedent exists the turn asks which one is meant.

use super::semantics;
use super::store::Turn;
use crate::query::request::FOLLOWS_MARKER;

/// What the words of a follow-up leave open.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Open {
    /// "it", "that", "this": exactly one earlier subject.
    One,
    /// "them", "those", "both": every earlier subject of the last turn.
    Several,
    /// "the other one": needs a set to choose the other of, so it is always asked.
    Other,
}

const SINGULAR: [&str; 6] = ["it", "its", "that", "that's", "this", "it's"];
const PLURAL: [&str; 6] = ["them", "they", "those", "these", "both", "their"];
const OTHER: [&str; 3] = ["other", "another", "others"];

/// The referent a question leaves open, if its own words do not say what it is about: a referring word plus at most one
/// subject word, and no file named. "What does it say about the lease?" names its subject and stands on its own.
pub fn open_referent(utterance: &str) -> Option<Open> {
    let w = semantics::words(utterance);
    if period_follow_up(utterance, &w) {
        return Some(Open::One);
    }
    let kind = if w.iter().any(|x| OTHER.contains(&x.as_str())) {
        Open::Other
    } else if w.iter().any(|x| PLURAL.contains(&x.as_str())) {
        Open::Several
    } else if w.iter().any(|x| SINGULAR.contains(&x.as_str())) {
        Open::One
    } else {
        return None;
    };
    if super::provenance::anchors(utterance)
        .iter()
        .any(|a| a.contains('.'))
    {
        return None;
    }
    let own = semantics::subject(utterance)
        .into_iter()
        .filter(|s| {
            !w.iter().any(|x| {
                (SINGULAR.contains(&x.as_str())
                    || PLURAL.contains(&x.as_str())
                    || OTHER.contains(&x.as_str()))
                    && x.chars().take(5).collect::<String>() == *s
            })
        })
        .count();
    (own <= 1).then_some(kind)
}

const PERIOD_WORDS: [&str; 8] = ["half", "quarter", "ytd", "h1", "h2", "q1", "q2", "q3"];

/// "And what was the total for the first half of the financial year?", "And the previous quarter?": a follow-up that changes only the
/// multi-month period of the question before it. It names no subject of its own (no file, no pronoun), so its entity, measure, year
/// and version come from the earlier question, which the engine is given with it ("this follows the earlier question"). A single
/// month ("And April?") is not one: the follow-up machinery already handles it.
fn period_follow_up(utterance: &str, w: &[String]) -> bool {
    let lead = matches!(w.first().map(String::as_str), Some("and" | "also" | "then"))
        || utterance
            .trim_start()
            .to_lowercase()
            .starts_with("what about")
        || utterance
            .trim_start()
            .to_lowercase()
            .starts_with("how about");
    let period = w
        .iter()
        .any(|x| PERIOD_WORDS.contains(&x.as_str()) || x == "q4" || x == "year-to-date")
        || utterance.to_lowercase().contains("year to date")
        || utterance.to_lowercase().contains("same period")
        || w.windows(2).any(|p| {
            matches!(
                p[0].as_str(),
                "previous" | "prior" | "preceding" | "next" | "following"
            ) && matches!(p[1].as_str(), "quarter" | "half" | "period")
        });
    lead && period
        && !super::provenance::anchors(utterance)
            .iter()
            .any(|a| a.contains('.'))
}

/// Whether the words say what they are about by themselves, so that a pointing word in them is not left open.
pub fn names_something(utterance: &str) -> bool {
    super::provenance::anchors(utterance)
        .iter()
        .any(|a| a.contains('.'))
}

/// The distinct standalone questions the last published document turn of the thread resolved, oldest first.
pub fn antecedents(turns: &[Turn]) -> Vec<(String, String)> {
    let last = turns
        .iter()
        .rev()
        .filter(|t| !t.unpublished && !t.revoked)
        .find(|t| {
            t.thread.as_ref().is_some_and(|th| {
                th.superseded_by.is_none() && th.facts.iter().any(|f| !f.question.is_empty())
            })
        });
    let Some(t) = last else { return vec![] };
    let action = t
        .action
        .as_ref()
        .map_or_else(|| t.id.clone(), |a| a.id.clone());
    let mut out: Vec<(String, String)> = vec![];
    for f in t
        .thread
        .iter()
        .flat_map(|x| x.facts.iter())
        .filter(|f| !f.question.is_empty())
    {
        if !out.iter().any(|(q, _)| *q == f.question) {
            out.push((f.question.clone(), action.clone()));
        }
    }
    out
}

#[derive(Debug, PartialEq)]
pub enum Resolution {
    /// Forward this question; it was made standalone from the thread (the action it leans on is named).
    Resolved { question: String, action: String },
    /// Do not forward anything: say this and wait for the user.
    Ask(String),
    /// Nothing open or nothing to check against: leave the question as it was.
    Untouched,
}

fn listed(q: &[(String, String)]) -> String {
    q.iter()
        .map(|(q, _)| format!("\"{q}\""))
        .collect::<Vec<_>>()
        .join(" or ")
}

/// `selected` is true when the client chose documents: with one in play "it" may be that document, so no antecedent is
/// demanded of the conversation (but an antecedent that exists still binds).
pub fn resolve(utterance: &str, turns: &[Turn], selected: bool) -> Resolution {
    let Some(open) = open_referent(utterance) else {
        return Resolution::Untouched;
    };
    let found = antecedents(turns);
    let said = utterance.split_whitespace().collect::<Vec<_>>().join(" ");
    match (open, found.len()) {
        (_, 0) if selected => Resolution::Untouched,
        (_, 0) => Resolution::Ask("I can't tell what you are referring to: nothing earlier in this conversation resolved a figure or a document. What do you mean?".into()),
        (Open::Other, _) => Resolution::Ask(format!("I can't tell which one you mean by \"the other\". Earlier I looked at {}. Which one, and what about it?", listed(&found))),
        (Open::One, 1) | (Open::Several, _) => {
            let action = found[0].1.clone();
            let list = found.iter().map(|(q, _)| q.as_str()).collect::<Vec<_>>().join("; ");
            Resolution::Resolved { question: format!("{said} {FOLLOWS_MARKER} {list})"), action }
        }
        (Open::One, _) => Resolution::Ask(format!("More than one earlier question could be meant by that: {}. Which one do you mean?", listed(&found))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::kernel::store::{Fact, Thread};
    use serde_json::json;

    fn turn(id: &str, questions: &[&str], superseded: bool) -> Turn {
        let mut t: Turn = serde_json::from_value(json!({
            "id": id, "request_id": format!("r-{id}"), "original": "q", "normalized": "q", "channel": "typed", "status": "answered",
            "proposal": null, "relation": "", "refers_to": [], "path": "model", "action": null, "answer": "x", "grounding": "documents"
        })).unwrap();
        t.thread = Some(Thread {
            kind: "ask".into(),
            facts: questions
                .iter()
                .map(|q| Fact {
                    question: q.to_string(),
                    value: None,
                    ..Default::default()
                })
                .collect(),
            superseded_by: superseded.then(|| "z".to_string()),
            ..Default::default()
        });
        t
    }

    #[test]
    fn referring_words_with_no_subject_of_their_own_are_open() {
        assert_eq!(open_referent("By how much did it change?"), Some(Open::One));
        assert_eq!(open_referent("and what about that?"), Some(Open::One));
        assert_eq!(open_referent("How do they compare?"), Some(Open::Several));
        assert_eq!(open_referent("And for the other?"), Some(Open::Other));
        // A follow-up that changes only the multi-month period leans on the earlier question for everything else.
        for said in [
            "And what was the total for the first half of the financial year?",
            "And the previous quarter?",
            "What about Q3?",
            "And year to date?",
            "And the same period last year?",
        ] {
            assert_eq!(open_referent(said), Some(Open::One), "{said}");
        }
        for said in [
            "And April?",
            "What was the total for Parks for the first half of the financial year?",
            "And the half-yearly report in Budget.xlsx?",
        ] {
            assert_eq!(open_referent(said), None, "{said}");
        }
        // These name their own subject, a file, or have no referring word.
        for said in [
            "What does it say about the lease?",
            "What was revenue in March?",
            "How much is the rent in Orchard-Lease.pdf for it?",
            "And April?",
        ] {
            assert_eq!(open_referent(said), None, "{said}");
        }
    }

    #[test]
    fn one_antecedent_binds_two_ask_and_none_asks() {
        let one = vec![turn("1", &["What was revenue in March?"], false)];
        match resolve("By how much did it change?", &one, false) {
            Resolution::Resolved { question, .. } => assert!(
                question.contains("What was revenue in March?")
                    && question.starts_with("By how much did it change?")
            ),
            other => panic!("{other:?}"),
        }
        let two = vec![turn(
            "1",
            &["What was revenue in March?", "What was rent in March?"],
            false,
        )];
        assert!(
            matches!(resolve("By how much did it change?", &two, false), Resolution::Ask(m) if m.contains("revenue") && m.contains("rent"))
        );
        assert!(matches!(
            resolve("And for the other?", &one, false),
            Resolution::Ask(_)
        ));
        assert!(matches!(
            resolve("By how much did it change?", &[], false),
            Resolution::Ask(_)
        ));
        // A superseded thread is never an antecedent.
        assert!(matches!(
            resolve(
                "By how much did it change?",
                &[turn("1", &["old"], true)],
                false
            ),
            Resolution::Ask(_)
        ));
        // With a client-selected document, "it" may be that document; nothing is demanded of the thread.
        assert_eq!(
            resolve("What does it cost?", &[], true),
            Resolution::Untouched
        );
        // Several subjects are all carried by a plural referent.
        assert!(matches!(
            resolve("How do they compare?", &two, false),
            Resolution::Resolved { .. }
        ));
    }
}
