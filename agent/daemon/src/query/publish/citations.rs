//! Attribution is built by the application, not the model: bare labels are re-bracketed, invented tags removed, and an
//! uncited sentence is attributed only to a passage that holds all its figures and most of its words. What is cited, and
//! which tags name nothing, is decided by `docket_core::citations`.

use super::text::{find_all, re, replace_all, sentence_spans, CITATION_TAG};
use docket_core::citations::{validate, CitationRequest, CitationResult, Offered};
use docket_core::query::{Boundary, Passage};
use std::collections::BTreeSet;

pub const ABSTENTION: &str = "I don't know based on the available evidence.";

pub(super) fn repair_bare(mut answer: String, offered: &[Passage]) -> String {
    for p in offered {
        let label = &p.citation_label;
        let Some(bare) = label.strip_prefix('[').and_then(|l| l.strip_suffix(']')) else {
            continue;
        };
        if answer.contains(label) {
            continue;
        }
        let mut out = String::new();
        let mut at = 0;
        for (start, found) in answer.match_indices(bare) {
            let after = answer[start + found.len()..].chars().next();
            let joined = answer[..start].ends_with('[')
                || after.is_some_and(|c| c.is_alphanumeric() || c == '_' || c == ']');
            if joined || start < at {
                continue;
            }
            out.push_str(&answer[at..start]);
            out.push_str(label);
            at = start + found.len();
        }
        out.push_str(&answer[at..]);
        answer = out;
    }
    answer
}

fn attribute(sentence: &str, offered: &[Passage]) -> Option<String> {
    const STOP: &str = " this that with from have were which their there about what when also than into been such ";
    let words: BTreeSet<String> = find_all(re!(r"[A-Za-z][A-Za-z'-]{3,}"), sentence)
        .map(str::to_lowercase)
        .filter(|w| !STOP.contains(&format!(" {w} ")))
        .collect();
    let numbers: Vec<String> = find_all(re!(r"(?<![\w.,])\d[\d,]*(?:\.\d+)?(?![\w])"), sentence)
        .map(|n| n.replace(',', "").trim_end_matches('.').to_string())
        .collect();
    if numbers.is_empty() && words.len() < 3 {
        return None;
    }
    let mut best: Option<(&Passage, f64)> = None;
    for p in offered {
        let text = p.text.replace(',', "");
        if !numbers.iter().all(|n| text.contains(n)) {
            continue;
        }
        let folded = text.to_lowercase();
        let share = words.iter().filter(|w| folded.contains(w.as_str())).count() as f64
            / words.len().max(1) as f64;
        if share > best.map_or(0.0, |b| b.1) {
            best = Some((p, share));
        }
    }
    best.filter(|b| b.1 >= 0.5)
        .map(|b| b.0.citation_label.clone())
}

/// Make the answer's attributions the application's own.
pub fn compile(answer: &str, offered: &[Passage]) -> String {
    let mut answer = repair_bare(answer.to_string(), offered);
    let unknown: BTreeSet<String> = find_all(&CITATION_TAG, &answer)
        .filter(|t| !offered.iter().any(|p| p.citation_label == *t))
        .map(str::to_string)
        .collect();
    for tag in unknown {
        answer = answer.replace(&tag, "");
    }
    let answer = super::text::replace_all(re!(r"[ \t]{2,}"), &answer, " ");
    let answer = super::text::replace_all(re!(r"[ \t]+([.,;:])"), &answer, "$1");
    if answer.trim().is_empty() || answer.trim() == ABSTENTION {
        return answer;
    }
    answer
        .split('\n')
        .map(|line| {
            let mut line = line.to_string();
            // from the end, so that the earlier positions stay true
            for (start, end) in sentence_spans(&line).into_iter().rev() {
                let sentence = &line[start..end];
                if offered.iter().any(|p| sentence.contains(&p.citation_label)) {
                    continue;
                }
                // the number of a list item is not a figure of the sentence
                let said = replace_all(re!(r"^(?:[-*•]\s+|\d{1,3}[.)]\s+)"), sentence, "");
                if let Some(label) = attribute(&said, offered) {
                    line.insert_str(end, &format!(" {label}"));
                }
            }
            line
        })
        .collect::<Vec<_>>()
        .join("\n")
}

/// The core's verdict over the passages that were offered, limited to the versions this question may read.
pub fn check(answer: &str, offered: &[Passage], boundary: &Boundary) -> CitationResult {
    validate(&CitationRequest {
        answer: answer.to_string(),
        offered: offered
            .iter()
            .map(|p| Offered {
                id: p.chunk_id.clone(),
                version_id: p.version_id.clone(),
                label: p.citation_label.clone(),
            })
            .collect(),
        abstention_phrase: ABSTENTION.to_string(),
        authorized_versions: Some(boundary.version_ids.clone()),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::query::fakes::passage;

    /// A03: tags are added where the sentence ends and the answer's own lines are kept.
    #[test]
    fn a_numbered_list_keeps_its_lines() {
        let source = passage(
            "c1",
            "v1",
            "Switch off the mains supply. Open the front panel carefully.",
        );
        let draft =
            "The steps are:\n\n1. Switch off the mains supply.\n2. Open the front panel carefully.";
        assert_eq!(
            compile(draft, &[source]),
            "The steps are:\n\n1. Switch off the mains supply. [policy.txt #c1]\n2. Open the front panel carefully. [policy.txt #c1]"
        );
    }
}
