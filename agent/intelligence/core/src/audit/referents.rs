//! Does the question's label name more than one thing in a cited table (port of `query/referents.py`). If so the reply is a
//! question listing every candidate, never one silently picked.

use super::text::{find, is_match, one_of, re};
use super::Draft;
use std::collections::BTreeSet;

const STOP: &str = "a an and are as at be by did do does for from how in is it its of on or the to was were what which who whom when where why with total much many me us our my your their this that these those per";
const QUALIFIERS: &str = "net gross adjusted underlying free average avg median pre post";

fn words(text: &str) -> Vec<String> {
    let lower = text.to_lowercase();
    find(re!(r"[a-z0-9]+(?:[.,][0-9]+)*"), &lower)
        .map(|m| m.as_str().to_string())
        .collect()
}

fn key(words: &[String]) -> Vec<String> {
    words.iter().filter(|w| !one_of(w, STOP)).cloned().collect()
}

struct Row {
    label: String,
    parent: String,
    header: Vec<String>,
    cells: Vec<String>,
}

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
        let Some(head) = &header else {
            (header, parent) = (Some(cells), String::new());
            continue;
        };
        let Some(label) = cells.first().filter(|l| !l.is_empty()) else {
            continue;
        };
        if cells[1..].iter().all(String::is_empty) {
            parent = label.clone();
            continue;
        }
        out.push(Row {
            label: label.clone(),
            parent: parent.clone(),
            header: head.clone(),
            cells: cells[1..].to_vec(),
        });
    }
    out
}

/// The cell of the column the question names by its heading words.
fn value_for<'a>(row: &'a Row, question: &BTreeSet<String>) -> Option<&'a str> {
    let mut best = (0, None);
    for (i, head) in row.header.iter().skip(1).enumerate() {
        let score = words(head)
            .into_iter()
            .filter(|w| {
                !one_of(w, STOP) && !one_of(w, "quarter half year full") && question.contains(w)
            })
            .collect::<BTreeSet<_>>()
            .len();
        if score > best.0 {
            best = (score, Some(i));
        }
    }
    row.cells
        .get(best.1?)
        .map(String::as_str)
        .filter(|c| !c.is_empty())
}

pub(super) fn check(draft: &Draft) -> Option<String> {
    let asked = words(draft.question);
    let q: BTreeSet<String> = asked.iter().cloned().collect();
    let answered: BTreeSet<String> = words(draft.answer).into_iter().collect();
    let kept = key(&asked);
    let qualified = |label: &[String]| {
        (1..=kept.len().saturating_sub(label.len())).any(|i| {
            one_of(&kept[i - 1], QUALIFIERS) && kept.get(i..i + label.len()) == Some(label)
        })
    };
    for passage in draft.cited {
        let all = rows(&passage.trusted);
        let mut labels: Vec<Vec<String>> = vec![];
        for row in &all {
            let label = key(&words(&row.label));
            if !label.is_empty()
                && label.iter().all(|w| q.contains(w))
                && !qualified(&label)
                && !labels.contains(&label)
            {
                labels.push(label);
            }
        }
        for label in labels {
            let matched: Vec<&Row> = all
                .iter()
                .filter(|r| key(&words(&r.label)) == label)
                .collect();
            let mut parents: Vec<&Row> = vec![];
            for row in &matched {
                if !row.parent.is_empty()
                    && !parents
                        .iter()
                        .any(|p| p.parent.to_lowercase() == row.parent.to_lowercase())
                {
                    parents.push(row);
                }
            }
            if parents.len() < 2 {
                continue;
            }
            let said = |names: &BTreeSet<String>| {
                parents
                    .iter()
                    .filter(|r| {
                        let k = key(&words(&r.parent));
                        !k.is_empty() && k.iter().all(|w| names.contains(w))
                    })
                    .count()
            };
            if said(&q) > 0 || said(&answered) >= 2 {
                continue;
            }
            parents.truncate(6);
            let only_one = parents
                .iter()
                .filter(|r| value_for(r, &q).is_some())
                .count()
                == 1
                && matched.iter().any(|r| value_for(r, &q).is_some())
                && parents.first().is_some_and(|r| {
                    r.header
                        .iter()
                        .skip(1)
                        .any(|h| words(h).iter().any(|w| !one_of(w, STOP) && q.contains(w)))
                });
            if only_one {
                continue;
            }
            let groups = parents
                .iter()
                .map(|r| r.parent.as_str())
                .collect::<Vec<_>>()
                .join(", ");
            let shown = parents
                .iter()
                .map(|r| match value_for(r, &q) {
                    Some(v) => format!("{}: {v}", r.parent),
                    None => r.parent.clone(),
                })
                .collect::<Vec<_>>()
                .join("; ");
            return Some(format!(
                "\"{}\" appears under more than one group in the cited table ({groups}), and the question does not say which one it means, so no single figure is given. By group: {shown}. Which group do you mean?",
                matched[0].label
            ));
        }
    }
    None
}
