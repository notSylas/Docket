//! What may be published from a generated draft. Every step fails closed: a passage that may not be read cannot be cited, a
//! figure nothing supports is withheld, and prose the passages do not establish is replaced by the passages themselves.

pub mod citations;
pub mod derivation;
pub mod screen;
pub mod support;
pub mod text;
pub mod withhold;

use citations::ABSTENTION;
use docket_core::query::{Boundary, Passage};
use support::{prove_or_quote, Support};
use withhold::{withhold, Withheld, PARTIAL_NOTE, WITHDRAWN_NOTE};

/// The draft after every check, with the passages it rests on and the closed codes of what did not hold.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Published {
    pub answer: String,
    pub abstained: bool,
    /// Chunk ids, in the order the passages were offered.
    pub cited: Vec<String>,
    pub violations: Vec<&'static str>,
    pub warnings: Vec<&'static str>,
}

fn abstain(
    answer: String,
    violations: Vec<&'static str>,
    warnings: Vec<&'static str>,
) -> Published {
    Published {
        answer,
        abstained: true,
        cited: vec![],
        violations,
        warnings,
    }
}

/// Two passages that word the same statement with different figures: the figure given is not a settled one.
fn conflicting(cited: &[Support], offered: &[Support], answer: &str) -> bool {
    let stated = text::figures(&text::without_tags(answer));
    let shape = |s: &str| {
        let words: std::collections::BTreeSet<String> = s
            .to_lowercase()
            .split(|c: char| !c.is_alphabetic())
            .filter(|w| !w.is_empty())
            .map(str::to_string)
            .collect();
        (words, text::figures(s))
    };
    let lines =
        |p: &Support| -> Vec<_> { text::segments(&p.text).iter().map(|s| shape(s)).collect() };
    let all: Vec<_> = offered.iter().flat_map(lines).collect();
    cited.iter().flat_map(lines).any(|(words, held)| {
        words.len() >= 4
            && held.iter().any(|d| text::contains(&stated, d))
            && all.iter().any(|(other, theirs)| {
                *other == words
                    && !theirs.is_empty()
                    && held.iter().any(|d| !text::contains(theirs, d))
            })
    })
}

/// Check a draft against the passages the model was offered. `offered` holds the passages as stored.
pub fn publish(question: &str, draft: &str, offered: &[Passage], boundary: &Boundary) -> Published {
    let draft = citations::compile(draft, offered);
    let verdict = citations::check(&draft, offered, boundary);
    if verdict.is_abstention {
        return abstain(ABSTENTION.into(), vec![], vec![]);
    }
    let mut warnings = vec![];
    if draft.trim().is_empty() {
        warnings.push("empty_answer");
    }
    if verdict.uncited {
        warnings.push("no_citations");
    }
    if !verdict.unknown.is_empty() {
        warnings.push("unknown_citation");
    }
    if !warnings.is_empty() {
        return abstain(ABSTENTION.into(), vec![], warnings);
    }

    let supports: Vec<Support> = offered
        .iter()
        .map(|p| Support {
            chunk_id: p.chunk_id.clone(),
            label: p.citation_label.clone(),
            section: p.section.clone(),
            text: screen::trusted_text(&p.text),
        })
        .collect();
    let cited: Vec<Support> = supports
        .iter()
        .filter(|s| verdict.cited.contains(&s.chunk_id))
        .cloned()
        .collect();
    let readable: Vec<(&str, &str, &str)> = cited
        .iter()
        .filter_map(|s| {
            let passage = offered.iter().find(|p| p.chunk_id == s.chunk_id)?;
            Some((
                s.chunk_id.as_str(),
                passage.version_id.as_str(),
                s.text.as_str(),
            ))
        })
        .collect();
    let Some(checked) = derivation::check(
        &text::without_tags(&draft),
        question,
        &readable,
        &boundary.version_ids,
    ) else {
        return abstain(ABSTENTION.into(), vec!["audit_unavailable"], vec![]);
    };

    let mut violations = vec![];
    let mut body = draft.clone();
    if !checked.unsupported.is_empty() {
        violations.push("figure_withheld");
        match withhold(&draft, &checked.unsupported, question) {
            Withheld::Withdrawn => {
                return abstain(
                    format!("{ABSTENTION}\n{WITHDRAWN_NOTE}"),
                    violations,
                    vec![],
                )
            }
            Withheld::Partial(rest) => body = rest,
        }
    }
    let Some(proven) = prove_or_quote(question, &body, &cited, &checked.derived.verified) else {
        violations.push("claim_unsupported");
        return abstain(ABSTENTION.into(), violations, vec![]);
    };
    let mut answer = proven.answer;
    if proven.limited {
        violations.push("prose_limited");
    } else if violations.contains(&"figure_withheld") {
        answer.push('\n');
        answer.push_str(PARTIAL_NOTE);
    }
    if conflicting(&cited, &supports, &answer) {
        violations.push("source_conflict");
        answer.push_str("\nNot established: the sources disagree about a figure given above; it is not confirmed.");
    }
    if !proven.limited
        && text::is_match(
            text::re!(
                r"(?i)\b(?:does|do|did) not (?:specify|state|mention|provide|contain|include|give|list|say|show)\b|\bnot (?:specified|stated|mentioned|provided|included|given|listed|available)\b|\bno (?:information|mention|data)\b|\bnot explicitly\b"
            ),
            &answer,
        )
    {
        answer.push_str("\n\nNote: where the answer says something is not specified or provided, that describes the passages retrieved for this question; it does not establish that the document lacks the information.");
    }
    Published {
        answer,
        abstained: false,
        cited: offered
            .iter()
            .filter(|p| proven.cited.contains(&p.chunk_id))
            .map(|p| p.chunk_id.clone())
            .collect(),
        violations,
        warnings: vec![],
    }
}
