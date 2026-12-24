//! Does the question's label name more than one thing in the evidence an answer cites? A table row label held under
//! several group headings, with no group named in the question, is answered by asking which one, never by picking one.
//! Mirrors `intelligence/query/referents.py`. Only cited (hence authorized) text is read.

use super::publish::showable;
use super::publish::text::{find_all, is_match, re};
use super::respond::{Outcome, Reply};
use std::collections::BTreeSet;

const MAX_CANDIDATES: usize = 6;
const STOP: &str = "a an and are as at be by did do does for from how in is it its of on or the to was were what which \
who whom when where why with total much many me us our my your their this that these those per";
/// A word that turns a row label into another measure: "net assets" is not the row "Assets".
const QUALIFIERS: &str = "net gross adjusted underlying free average avg median pre post";

struct Row {
    label: String,
    parent: String,
    header: Vec<String>,
    cells: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Candidate {
    pub parent: String,
    pub value: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Ambiguity {
    pub label: String,
    pub candidates: Vec<Candidate>,
}

fn listed(list: &str, word: &str) -> bool {
    list.split_whitespace().any(|w| w == word)
}

fn words(text: &str) -> Vec<String> {
    let lowered = text.to_lowercase();
    find_all(re!(r"[a-z0-9]+(?:[.,][0-9]+)*"), &lowered)
        .map(str::to_string)
        .collect()
}

/// The words of a label or heading that carry meaning.
fn key(text: &str) -> Vec<String> {
    words(text)
        .into_iter()
        .filter(|w| !listed(STOP, w))
        .collect()
}

/// The labelled rows of every markdown table in `text`, each under the group heading row above it.
fn rows(text: &str) -> Vec<Row> {
    let mut out = vec![];
    let mut header: Option<Vec<String>> = None;
    let mut parent = String::new();
    for line in text.lines() {
        if !line.trim_start().starts_with('|') {
            (header, parent) = (None, String::new());
            continue;
        }
        let cells: Vec<String> = line
            .trim()
            .trim_matches('|')
            .split('|')
            .map(|c| c.trim().to_string())
            .collect();
        let rule = cells.iter().any(|c| !c.is_empty())
            && cells
                .iter()
                .filter(|c| !c.is_empty())
                .all(|c| is_match(re!(r"^:?-{2,}:?$"), c));
        if rule {
            continue;
        }
        let Some(header) = &header else {
            (header, parent) = (Some(cells), String::new());
            continue;
        };
        let mut cells = cells.into_iter();
        let label = cells.next().unwrap_or_default();
        let rest: Vec<String> = cells.collect();
        if label.is_empty() {
            continue;
        }
        if rest.iter().all(String::is_empty) {
            parent = label;
            continue;
        }
        out.push(Row {
            label,
            parent: parent.clone(),
            header: header.clone(),
            cells: rest,
        });
    }
    out
}

/// The cell of the column whose heading words the question names best.
fn value_for<'a>(row: &'a Row, question: &BTreeSet<&str>) -> Option<&'a String> {
    let (mut best, mut at) = (0, None);
    for (i, head) in row.header.iter().skip(1).enumerate() {
        let named: BTreeSet<String> = key(head)
            .into_iter()
            .filter(|w| !matches!(w.as_str(), "quarter" | "half" | "year" | "full"))
            .filter(|w| question.contains(w.as_str()))
            .collect();
        if named.len() > best {
            (best, at) = (named.len(), Some(i));
        }
    }
    row.cells.get(at?).filter(|c| !c.is_empty())
}

/// The question puts a measure-changing word directly before the label's words.
fn qualified(label: &[String], question: &[String]) -> bool {
    let kept: Vec<&String> = question.iter().filter(|w| !listed(STOP, w)).collect();
    let n = label.len();
    (1..(kept.len() + 1).saturating_sub(n)).any(|i| {
        listed(QUALIFIERS, kept[i - 1]) && kept[i..i + n].iter().zip(label).all(|(a, b)| *a == b)
    })
}

/// `cited` is the text of each passage the answer cites, in citation order. `None` when the label names one referent or
/// the question or the answer settles which.
pub fn check<'a>(
    question: &str,
    answer: &str,
    cited: impl IntoIterator<Item = &'a str>,
) -> Option<Ambiguity> {
    let question_words = words(question);
    let q: BTreeSet<&str> = question_words.iter().map(String::as_str).collect();
    let answer_words: BTreeSet<String> = words(answer).into_iter().collect();
    if q.is_empty() {
        return None;
    }
    let said_by = |parent: &str, said: &dyn Fn(&str) -> bool| {
        let key = key(parent);
        !key.is_empty() && key.iter().all(|w| said(w))
    };
    for text in cited {
        let mut matches: Vec<(Vec<String>, Vec<Row>)> = vec![];
        for row in rows(text) {
            let label = key(&row.label);
            if label.is_empty()
                || !label.iter().all(|w| q.contains(w.as_str()))
                || qualified(&label, &question_words)
            {
                continue;
            }
            match matches.iter_mut().find(|(l, _)| *l == label) {
                Some(entry) => entry.1.push(row),
                None => matches.push((label, vec![row])),
            }
        }
        for (_, rows) in matches {
            let mut parents: Vec<(String, &Row)> = vec![];
            for row in &rows {
                let parent = row.parent.to_lowercase();
                if !parent.is_empty() && !parents.iter().any(|(p, _)| *p == parent) {
                    parents.push((parent, row));
                }
            }
            if parents.len() < 2
                || parents.iter().any(|(p, _)| said_by(p, &|w| q.contains(w)))
                || parents
                    .iter()
                    .filter(|(p, _)| said_by(p, &|w| answer_words.contains(w)))
                    .count()
                    >= 2
            {
                continue;
            }
            let candidates: Vec<Candidate> = parents
                .iter()
                .take(MAX_CANDIDATES)
                .map(|(_, r)| Candidate {
                    parent: r.parent.clone(),
                    value: value_for(r, &q).cloned(),
                })
                .collect();
            // only one candidate carries the measure the question names: nothing is left to choose between
            let asks_column = parents[0]
                .1
                .header
                .iter()
                .skip(1)
                .any(|h| key(h).iter().any(|w| q.contains(w.as_str())));
            if candidates.iter().filter(|c| c.value.is_some()).count() == 1
                && rows.iter().any(|r| value_for(r, &q).is_some())
                && asks_column
            {
                continue;
            }
            return Some(Ambiguity {
                label: rows[0].label.clone(),
                candidates,
            });
        }
    }
    None
}

/// Each candidate with its own value, and the question that settles it.
pub fn clarification(found: &Ambiguity) -> String {
    let groups: Vec<&str> = found.candidates.iter().map(|c| c.parent.as_str()).collect();
    let shown: Vec<String> = found
        .candidates
        .iter()
        .map(|c| match &c.value {
            Some(value) => format!("{}: {value}", c.parent),
            None => c.parent.clone(),
        })
        .collect();
    format!(
        "\"{}\" appears under more than one group in the cited table ({}), and the question does not say which one it \
         means, so no single figure is given. By group: {}. Which group do you mean?",
        found.label,
        groups.join(", "),
        shown.join("; ")
    )
}

/// A given prose answer whose subject is ambiguous in its own citations becomes a request to say which is meant.
/// `question` is the person's own wording, never a rewrite.
pub fn review(question: &str, mut reply: Reply) -> Reply {
    if reply.abstained || reply.outcome == Outcome::ClarificationRequired {
        return reply;
    }
    let cited = reply.citations.iter().map(|c| c.text.as_str());
    let Some(found) = check(question, &reply.answer, cited) else {
        return reply;
    };
    let text = clarification(&found);
    // the clarification repeats labels and values from the documents
    reply.answer = if showable(&text) {
        text
    } else {
        "More than one group of the cited table has a row for this. Name the group you mean in the question."
            .to_string()
    };
    reply.outcome = Outcome::ClarificationRequired;
    reply.resolved_value = None;
    reply
}
