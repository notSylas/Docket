//! A question the assistant is waiting on, as typed state: what was asked for, the one argument that is missing and the
//! verified candidates for it. The reply is read here, by code. It supplies that argument and nothing else; anything that
//! is not an answer is left for the ordinary path, and the question stays open until it expires or is withdrawn.

use super::cognition::Reading;
use serde::{Deserialize, Serialize};

pub const TTL_MS: u64 = 10 * 60 * 1000;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Choice {
    /// What fills the argument: a thread key, a file path, a portal project or a person's full name.
    pub id: String,
    pub label: String,
    /// Other words that tell this one apart (a company, a subject).
    #[serde(default)]
    pub also: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Clarification {
    /// The request as the user made it.
    pub original: String,
    pub reading: Reading,
    /// "mail", "workspace" or "portal".
    pub capability: String,
    /// "person", "thread", "file" or "project".
    pub missing: String,
    pub candidates: Vec<Choice>,
    pub expires_ms: u64,
}

#[derive(Debug, PartialEq)]
pub enum Reply {
    Chosen(usize),
    Withdrawn,
    NotAnAnswer,
}

/// Lower case words, with British spellings folded so that "Harbour" finds "Harbor".
fn words(text: &str) -> Vec<String> {
    text.to_lowercase()
        .replace('\u{2019}', "'")
        .replace("'s", "")
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .map(|w| w.replace("our", "or"))
        .collect()
}

const FILLER: [&str; 22] = [
    "the", "one", "a", "an", "at", "from", "of", "i", "mean", "meant", "please", "that", "this",
    "it", "is", "to", "with", "and", "about", "no", "not", "yes",
];
const NEW_REQUEST: [&str; 17] = [
    "what",
    "what's",
    "how",
    "show",
    "list",
    "open",
    "tell",
    "when",
    "where",
    "why",
    "who",
    "can",
    "could",
    "start",
    "search",
    "create",
    "summarise",
];

pub fn read(c: &Clarification, said: &str) -> Reply {
    let w = words(said);
    let first = said.trim().to_lowercase();
    let head = first
        .split_whitespace()
        .next()
        .unwrap_or("")
        .trim_matches(|c: char| !c.is_alphanumeric() && c != '\'')
        .to_string();
    if w.is_empty() || w.len() > 14 || NEW_REQUEST.contains(&head.as_str()) {
        return Reply::NotAnAnswer;
    }
    // "not the Menon one": what follows "not" is ruled out.
    let ruled: Vec<String> = w
        .iter()
        .zip(w.iter().skip(1))
        .filter(|(a, _)| *a == "not")
        .flat_map(|(a, _)| {
            let from = w.iter().position(|x| x == a).map_or(w.len(), |i| i + 1);
            w[from..]
                .iter()
                .filter(|x| !FILLER.contains(&x.as_str()))
                .take(1)
                .cloned()
        })
        .collect();
    let sets: Vec<Vec<String>> = c
        .candidates
        .iter()
        .map(|x| {
            let mut s = words(&format!("{} {}", x.label, x.also));
            let joined: Vec<String> = s.windows(2).map(|p| p.concat()).collect();
            s.extend(joined);
            s
        })
        .collect();
    // Only words that do not fit every candidate tell them apart.
    let apart = |t: &str| !FILLER.contains(&t) && !sets.iter().all(|s| s.iter().any(|x| x == t));
    let mut said_words: Vec<String> = w.clone();
    said_words.extend(w.windows(2).map(|p| p.concat()));
    let score: Vec<usize> = sets
        .iter()
        .map(|s| {
            if ruled.iter().any(|r| s.contains(r) && apart(r)) {
                return 0;
            }
            let mut hit: Vec<&str> = said_words
                .iter()
                .map(String::as_str)
                .filter(|t| !ruled.iter().any(|r| r == t) && apart(t) && s.iter().any(|x| x == t))
                .collect();
            hit.dedup();
            hit.len()
        })
        .collect();
    let best = score.iter().copied().max().unwrap_or(0);
    if best > 0 {
        let at: Vec<usize> = score
            .iter()
            .enumerate()
            .filter(|(_, s)| **s == best)
            .map(|(i, _)| i)
            .collect();
        return if at.len() == 1 {
            Reply::Chosen(at[0])
        } else {
            Reply::NotAnAnswer
        };
    }
    // "not the X one" with two candidates leaves the other.
    if !ruled.is_empty() && c.candidates.len() == 2 {
        let out: Vec<usize> = (0..2)
            .filter(|i| ruled.iter().any(|r| sets[*i].contains(r)))
            .collect();
        if out.len() == 1 {
            return Reply::Chosen(1 - out[0]);
        }
    }
    if w.len() <= 5 {
        let n = c.candidates.len();
        let ordinal = [
            ("first", 0),
            ("former", 0),
            ("second", 1),
            ("latter", n.saturating_sub(1)),
            ("third", 2),
            ("last", n.saturating_sub(1)),
        ]
        .iter()
        .find(|(o, _)| w.iter().any(|x| x == o))
        .map(|(_, i)| *i);
        if let Some(i) = ordinal.filter(|i| *i < n) {
            return Reply::Chosen(i);
        }
    }
    let plain = first.trim_end_matches(['.', '!', ',']);
    if matches!(
        plain,
        "no" | "neither"
            | "none"
            | "neither of them"
            | "none of them"
            | "forget it"
            | "never mind"
            | "nevermind"
            | "cancel"
            | "cancel that"
            | "leave it"
            | "drop it"
            | "scrap that"
    ) {
        return Reply::Withdrawn;
    }
    Reply::NotAnAnswer
}

#[cfg(test)]
mod tests {
    use super::*;

    fn asked(cands: &[(&str, &str)]) -> Clarification {
        Clarification {
            original: "send it to Priya".into(),
            reading: Reading::default(),
            capability: "mail".into(),
            missing: "person".into(),
            candidates: cands
                .iter()
                .map(|(l, a)| Choice {
                    id: (*l).into(),
                    label: (*l).into(),
                    also: (*a).into(),
                })
                .collect(),
            expires_ms: u64::MAX,
        }
    }

    #[test]
    fn a_reply_picks_one_candidate_or_is_left_alone() {
        let c = asked(&[
            ("Priya Shah", "harbourfoods Invoice export is failing"),
            ("Priya Menon", "northwind Holiday rota"),
        ]);
        for said in [
            "The Harbour Foods one.",
            "Shah",
            "I mean the one about the invoice export",
            "the first",
            "not the Menon one",
            "no, Priya Shah",
        ] {
            assert_eq!(read(&c, said), Reply::Chosen(0), "{said}");
        }
        for said in ["Menon", "the second one", "the holiday rota person"] {
            assert_eq!(read(&c, said), Reply::Chosen(1), "{said}");
        }
        // Still both, a new request, or an unrelated question: none of these choose.
        for said in [
            "Priya",
            "what is 12 plus 9",
            "show me the Atlas status report",
            "how are you",
        ] {
            assert_eq!(read(&c, said), Reply::NotAnAnswer, "{said}");
        }
        for said in ["neither", "Never mind.", "no"] {
            assert_eq!(read(&c, said), Reply::Withdrawn, "{said}");
        }
        let files = asked(&[
            ("reports/Atlas-status-report.md", ""),
            ("reports/Atlas-budget-report.md", ""),
        ]);
        assert_eq!(read(&files, "the budget one"), Reply::Chosen(1));
        assert_eq!(read(&files, "the Atlas report"), Reply::NotAnAnswer);
    }
}
