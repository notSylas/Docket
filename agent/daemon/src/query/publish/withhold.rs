//! A claim carrying a figure that nothing supports does not survive into any answer (port of `query/enforcement.py`).

use super::text::{contains, figures, re, without_tags};
use docket_core::decimal::Decimal;

pub const WITHDRAWN_NOTE: &str = "Not established: a figure for this question could not be confirmed from the cited passages, so none is given.";
pub const PARTIAL_NOTE: &str = "Not established: one or more figures in the draft answer could not be confirmed from the cited passages and were withheld; only what the passages support is shown.";

pub enum Withheld {
    /// Nothing material is left: the answer is an abstention that states no figure.
    Withdrawn,
    /// The draft without the claims that carried an unsupported figure.
    Partial(String),
}

fn figures_of(text: &str) -> Vec<Decimal> {
    figures(&without_tags(text))
}

fn is_year(d: &Decimal) -> bool {
    let text = d.to_string();
    text.len() == 4 && (text.starts_with("19") || text.starts_with("20"))
}

pub fn withhold(answer: &str, unsupported: &[Decimal], question: &str) -> Withheld {
    let sentence = re!(r"(?<=[.!?])\s+(?=[A-Z\[(])");
    let bad = |s: &str| figures_of(s).iter().any(|d| contains(unsupported, d));
    let mut kept: Vec<&str> = vec![];
    for line in answer.lines().filter(|l| !l.trim().is_empty()) {
        let mut at = 0;
        for cut in sentence.find_iter(line).filter_map(Result::ok) {
            kept.push(&line[at..cut.start()]);
            at = cut.end();
        }
        kept.push(&line[at..]);
    }
    kept.retain(|s| !s.trim().is_empty() && !bad(s));
    let asked = figures(question);
    let material = kept
        .iter()
        .flat_map(|s| figures_of(s))
        .any(|d| !contains(&asked, &d) && !is_year(&d));
    let text = kept.join("\n");
    if !material || bad(&text) {
        return Withheld::Withdrawn;
    }
    Withheld::Partial(text)
}
