//! Several questions in one message. Each part is tracked on its own: a published answer that passes one over says so, and
//! when the draft's wording could not be established, each part is answered with the one source sentence that settles it,
//! word for word, or is named as not established. Nothing here writes a statement of its own.

use super::conclusion::{Drawn, Fact};
use super::support::topics;
use super::text::{figures, is_match, re};
use std::collections::BTreeSet;

/// The questions of a message that asks more than one. Empty for a single question.
pub fn parts(question: &str) -> Vec<String> {
    let found: Vec<String> = re!(
        r"(?i)\?\s+|;\s+|,?\s+and\s+(?:also\s+)?(?=(?:what|who|whom|when|where|how|which)\b)|,\s*(?:and\s+)?also\s+"
    )
    .split(question.trim())
    .filter_map(Result::ok)
    .map(|p| p.trim().trim_end_matches(['?', '.']).to_string())
    .filter(|p| !p.is_empty())
    .collect();
    let asks = |p: &String| {
        is_match(
            re!(
                r"(?i)^(?:and |so |also )?(?:what|who|whom|when|where|how|which|is|are|does|do|can|will)\b"
            ),
            p,
        )
    };
    if found.len() > 1 && found.iter().all(asks) {
        found
    } else {
        vec![]
    }
}

/// The words each part is about. A part that says "it" is about what the one before it named.
fn subjects(parts: &[String]) -> Vec<BTreeSet<String>> {
    const FILLER: &str = " tell give need happen fast soon ";
    let mut out: Vec<BTreeSet<String>> = vec![];
    for part in parts {
        let mut words = topics(part);
        words.retain(|w| !FILLER.contains(&format!(" {w} ")) && w != "s");
        if is_match(re!(r"(?i)\b(?:it|its|they|them|that|this)\b"), part) {
            words.remove("it");
            words.remove("its");
            words.extend(out.last().cloned().unwrap_or_default());
        }
        out.push(words);
    }
    out
}

/// "How much", "how long" and "when" are answered by a figure.
fn wants_figure(part: &str) -> bool {
    is_match(
        re!(r"(?i)\b(?:how (?:much|many|long|fast|soon|often|quickly)|when)\b"),
        part,
    )
}

/// The parts a published answer says nothing about.
pub fn passed_over(question: &str, answer: &str) -> Vec<String> {
    let parts = parts(question);
    let said = topics(answer);
    let numbers = !figures(&super::text::without_tags(answer)).is_empty();
    subjects(&parts)
        .into_iter()
        .zip(parts)
        .filter(|(words, part)| {
            !words.is_empty() && words.is_disjoint(&said) && !(numbers && wants_figure(part))
        })
        .map(|(_, part)| part)
        .collect()
}

pub fn not_established(part: &str) -> String {
    format!("Not established: no single statement in the passages found settles “{part}”.")
}

/// Each part answered by the one sentence that holds every word it is about, or named as not established. `None` for a
/// single question, or when no part can be answered that way.
pub fn answered(question: &str, facts: &[Fact]) -> Option<Drawn> {
    let parts = parts(question);
    let (mut lines, mut missing, mut cited) = (vec![], vec![], vec![]);
    for (words, part) in subjects(&parts).into_iter().zip(&parts) {
        let mut found: Vec<(usize, &Fact)> = vec![];
        for fact in facts {
            let said = topics(&fact.text);
            let held = words.intersection(&said).count();
            let around = topics(&fact.about);
            if held == 0
                || !words.iter().all(|w| said.contains(w) || around.contains(w))
                || (wants_figure(part)
                    && figures(&fact.text).is_empty()
                    && !is_match(
                        re!(
                            r"(?i)\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|daily|weekly|monthly|january|february|march|april|june|july|august|september|october|november|december)\b"
                        ),
                        &fact.text,
                    ))
                || found.iter().any(|f| f.1.text == fact.text)
            {
                continue;
            }
            found.push((held, fact));
        }
        let best = found.iter().map(|f| f.0).max().unwrap_or(0);
        found.retain(|f| f.0 == best);
        match found.as_slice() {
            // a sentence the next one takes back is not given without it
            [(_, fact)] if !fact.excepted => {
                let line = format!("{} {}", fact.text.trim(), fact.label);
                if !lines.contains(&line) {
                    lines.push(line);
                }
                if !cited.contains(&fact.chunk_id) {
                    cited.push(fact.chunk_id.clone());
                }
            }
            _ => missing.push(not_established(part)),
        }
    }
    if lines.is_empty() {
        return None;
    }
    lines.extend(missing);
    Some(Drawn {
        answer: lines.join("\n"),
        cited,
    })
}

#[cfg(test)]
mod tests {
    use crate::query::fakes::passage;
    use crate::query::publish::publish;
    use docket_core::query::Boundary;

    const LEASE: &str = "# Lease: 12 Quay Street\nThe tenant is Harbor Bakery Ltd. The landlord is M. Osei.\nThe monthly rent is 1,450 pounds, due on the first of each month.\nThe deposit is 2,900 pounds and is returned within 30 days of the lease ending.\nNo pets are allowed except assistance animals.";

    fn published(question: &str, draft: &str) -> crate::query::publish::Published {
        let boundary = Boundary {
            version_ids: vec!["v1".into()],
        };
        publish(
            question,
            &format!("{draft} [policy.txt #c1]"),
            &[passage("c1", "v1", LEASE)],
            &boundary,
            &[],
        )
    }

    #[test]
    fn each_question_of_a_message_is_answered_or_named() {
        // a draft that cannot be established: each part gets its own sentence, not the whole passage
        let out = published(
            "Who is the landlord and what is the monthly rent?",
            "Your landlord, a certain Osei, charges rent of 1,450 pounds a month.",
        );
        assert!(!out.abstained, "{}", out.answer);
        assert_eq!(
            out.answer,
            "The tenant is Harbor Bakery Ltd. The landlord is M. Osei. [policy.txt #c1]\nThe monthly rent is 1,450 pounds, due on the first of each month. [policy.txt #c1]"
        );
        let out = published(
            "Who is the landlord and where is the parking?",
            "Osei is in charge and parking is round the back.",
        );
        assert!(
            out.answer.contains("The landlord is M. Osei.")
                && out.answer.contains("settles “where is the parking”")
                && !out.answer.contains("round the back"),
            "{}",
            out.answer
        );
        // a proven draft that answers only one part says which it left
        let out = published(
            "Who is the landlord and where is the parking?",
            "The landlord is M. Osei.",
        );
        assert!(
            out.answer.contains("The landlord is M. Osei")
                && out.answer.contains("settles “where is the parking”"),
            "{}",
            out.answer
        );
    }
}
