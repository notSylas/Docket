//! A rule stated for a range ("Grade 5 and above") applies to a value inside the range (port of
//! `query/range_clause.py`). Whether the question's value lies in a range a passage states is a comparison of two numbers,
//! so code does it: once as a note to the model, and once more when the answer still says the passages do not specify what
//! that clause specifies.

use super::text::{find_all, is_match, re, regex};
use docket_core::query::Passage;
use fancy_regex::Regex;
use std::collections::BTreeSet;

const RANK_WORDS: &str =
    "grade|band|level|tier|class|category|step|rank|scale|stage|bracket|zone|group";
const NOT_SCOPE: &str =
    "january february march april may june july august september october november december monday \
tuesday wednesday thursday friday saturday sunday i";
const MAX_SENTENCE: usize = 400;

pub struct Clause {
    /// The citation label of the passage that states it.
    pub label: String,
    pub sentence: String,
    /// The words that state the range.
    pub range: String,
    /// The value the question names, as "Grade 6".
    pub asked: String,
}

/// The one "<Label> <number>" the question names; `None` when it names none or several different ones.
fn asked(question: &str) -> Option<(String, u32)> {
    let mut found = BTreeSet::new();
    let lower = regex(&format!(r"\b({RANK_WORDS})\s+(\d{{1,3}})\b"));
    for pattern in [re!(r"\b([A-Z][a-z]{2,})\s+(\d{1,3})\b"), &lower] {
        for c in pattern.captures_iter(question).filter_map(Result::ok) {
            if let (Some(word), Some(n)) = (c.get(1), c.get(2)) {
                found.insert((
                    word.as_str().to_lowercase(),
                    n.as_str().parse::<u32>().ok()?,
                ));
            }
        }
    }
    (found.len() == 1).then(|| found.pop_first()).flatten()
}

/// Capitalised words that name a team, place or document inside `text` (not its first word, the label, months or days).
fn scope_words(text: &str, label: &str) -> BTreeSet<String> {
    find_all(re!(r"[A-Za-z][A-Za-z'-]+"), text)
        .skip(1)
        .filter(|w| w.starts_with(|c: char| c.is_uppercase()))
        .map(str::to_lowercase)
        .filter(|w| {
            !NOT_SCOPE.split(' ').any(|n| n == w)
                && w.trim_end_matches('s') != label.trim_end_matches('s')
        })
        .collect()
}

#[derive(Clone, Copy)]
enum Holds {
    AtLeast,
    Above,
    AtMost,
    Below,
    Span,
}

impl Holds {
    fn holds(self, x: u32, bound: u32, upper: Option<u32>) -> bool {
        match self {
            Self::AtLeast => x >= bound,
            Self::Above => x > bound,
            Self::AtMost => x <= bound,
            Self::Below => x < bound,
            Self::Span => upper.is_some_and(|upper| bound <= x && x <= upper),
        }
    }
}

fn ranges(label: &str) -> Vec<(Regex, Holds)> {
    let w = fancy_regex::escape(label);
    let n = r"(\d{1,3})";
    [
        (format!(r"(?i)\b{w}s?\s+{n}\s*(?:and|or)\s+(?:above|over|higher|upwards|more|greater)\b"), Holds::AtLeast),
        (format!(r"(?i)\b{w}s?\s+{n}\s*\+"), Holds::AtLeast),
        (format!(r"(?i)\b(?:at least|from)\s+{w}\s+{n}\b(?!\s*(?:to|-|\u2013))"), Holds::AtLeast),
        (format!(r"(?i)\b{w}s?\s+{n}\s*(?:and|or)\s+(?:below|under|lower|less|fewer)\b"), Holds::AtMost),
        (format!(r"(?i)\b(?:up to|below|under)\s+{w}\s+{n}\b"), Holds::Below),
        (format!(r"(?i)\b{w}s?\s+{n}\s*(?:to|-|\u2013|through)\s*(?:{w}\s+)?{n}\b"), Holds::Span),
        (format!(r"(?i)\b{w}s?\s+between\s+{n}\s+and\s+{n}\b"), Holds::Span),
        (format!(r"(?i)\b(?:above|over|more than|greater than|higher than|exceeding|beyond)\s+{w}\s+{n}\b"), Holds::Above),
    ]
    .into_iter()
    .map(|(p, holds)| (regex(&p), holds))
    .collect()
}

/// The single clause whose range holds the value asked about; `None` when there is none or the covering clauses differ.
/// A sentence scoped to something the question does not name is not applied. `passages` hold only trusted text.
pub fn covering(question: &str, passages: &[Passage]) -> Option<Clause> {
    let (label, number) = asked(question)?;
    let named = scope_words(question, &label);
    let ranges = ranges(&label);
    let mut title = label.clone();
    title.get_mut(..1)?.make_ascii_uppercase();
    let mut found: Vec<Clause> = vec![];
    for passage in passages {
        for sentence in re!(r"(?<=[.!?])\s+|\n+")
            .split(&passage.text)
            .filter_map(Result::ok)
            .map(str::trim)
        {
            if !sentence.contains(|c: char| c.is_ascii_digit())
                || !scope_words(sentence, &label).is_subset(&named)
            {
                continue;
            }
            for (pattern, kind) in &ranges {
                for c in pattern.captures_iter(sentence).filter_map(Result::ok) {
                    let bound = |i: usize| c.get(i).and_then(|m| m.as_str().parse().ok());
                    let (Some(all), Some(low)) = (c.get(0), bound(1)) else {
                        continue;
                    };
                    if kind.holds(number, low, bound(2)) {
                        found.push(Clause {
                            label: passage.citation_label.clone(),
                            sentence: sentence.chars().take(MAX_SENTENCE).collect(),
                            range: all.as_str().to_string(),
                            asked: format!("{title} {number}"),
                        });
                    }
                }
            }
        }
    }
    // several covering ranges must be one and the same clause, never two different rules
    let same = |a: &Clause, b: &Clause| {
        a.sentence == b.sentence && a.range.to_lowercase() == b.range.to_lowercase()
    };
    let agreed = found.iter().all(|c| same(c, &found[0]));
    found.into_iter().next().filter(|_| agreed)
}

pub fn model_note(clause: &Clause) -> String {
    let Clause {
        label,
        sentence,
        range,
        ..
    } = clause;
    format!(
        "\n\nThe question names a value that lies inside a range one passage states: the clause \"{sentence}\" {label} \
         covers it (\"{range}\"). Apply that clause to the value asked about and say which range covers it; do not say the \
         context does not specify it."
    )
}

/// For an answer that says the passages do not specify what the covering clause specifies: the clause quoted with its
/// citation, to be checked in the answer's place, and the line that says why it applies.
pub fn repair(clause: &Clause, answer: &str) -> Option<(String, String)> {
    let absent = re!(
        r"(?i)\b(?:does|do|did) not (?:specify|state|mention|provide|say|include|give|list|show)\b|\bnot (?:specified|stated|mentioned|provided)\b|\bno (?:information|mention)\b"
    );
    let Clause {
        label,
        sentence,
        range,
        asked,
    } = clause;
    is_match(absent, answer).then(|| {
        (
            format!("{sentence} {label}"),
            format!("The value asked about ({asked}) lies in the range \"{range}\" of this clause, so the clause applies to it."),
        )
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::query::fakes::passage;

    #[test]
    fn a_range_clause_covers_the_value_asked_about() {
        let passages = [passage(
            "c1",
            "v1",
            "Notice periods.\nEmployees at Grade 5 and above must give 3 months notice.",
        )];
        let clause = covering("What notice must Grade 6 give?", &passages).unwrap();
        assert_eq!(clause.range, "Grade 5 and above");
        assert!(repair(&clause, "The context does not specify it.")
            .unwrap()
            .0
            .starts_with("Employees at Grade 5 and above"));
        assert_eq!(repair(&clause, "Three months."), None);
        assert!(covering("What notice must Grade 4 give?", &passages).is_none());
        assert!(covering("Grade 6 or Grade 7?", &passages).is_none());
    }
}
