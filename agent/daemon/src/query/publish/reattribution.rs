//! A figure the cited passages do not print, but another offered passage of a cited document does, is cited to that
//! passage (port of `query/reattribution.py`). This moves the citation, never the verification: every check runs on the
//! enlarged set of citations exactly as before. A figure no offered passage prints stays unsupported.

use super::text::{figures, find_all, is_match, re, without_pages, without_tags};
use docket_core::decimal::Decimal;
use docket_core::query::Passage;
use std::collections::BTreeSet;

const MAX_ADDED: usize = 4;

/// Figures of `text` written as whole numbers, not parts of a longer number or of an identifier, each with whether it is
/// a percentage.
fn printed(text: &str) -> Vec<(Decimal, bool)> {
    let token = re!(
        r"(?<![\w.,/\-+])[$\u20ac\u00a3\u20b9]?((?:[1-9]\d{0,2}(?:,\d{3})+|0|[1-9]\d*)(?:\.\d+)?|0?\.\d+)(\s?%|\s?percent\b|\s?per\s?cent\b)?(?![\w.,/\-]*\d|[\w])"
    );
    let identifier = re!(
        r"(?i)(?:\bpages?|\bpp?\.|\bno\.|\bnos\.|\bref(?:erence)?|\bid|\brow|\bsection|\bsec\.|\bfig(?:ure)?\.?|\btable|\bnote|\bitem|\bclause|\bline|#)\s*$"
    );
    token
        .captures_iter(text)
        .filter_map(Result::ok)
        .filter_map(|found| {
            let start = found.get(0)?.start();
            let before = text[..start]
                .char_indices()
                .rev()
                .nth(11)
                .map_or(0, |(i, _)| i);
            if is_match(identifier, &text[before..start]) {
                return None;
            }
            let value = Decimal::parse(&found.get(1)?.as_str().replace(',', "")).ok()?;
            Some((value, found.get(2).is_some()))
        })
        .collect()
}

fn prints(text: &str, value: &Decimal, percent: Option<bool>) -> bool {
    printed(text)
        .iter()
        .any(|(v, p)| v == value && percent.is_none_or(|want| *p == want))
}

fn long_words(text: &str) -> BTreeSet<String> {
    find_all(re!(r"[A-Za-z]{4,}"), text)
        .map(str::to_lowercase)
        .collect()
}

/// The words of the lines or sentences of `text` that carry the figure.
fn words_around(text: &str, value: &Decimal) -> BTreeSet<String> {
    re!(r"\n|(?<=[.;])\s")
        .split(text)
        .filter_map(Result::ok)
        .filter(|line| prints(line, value, None))
        .flat_map(long_words)
        .collect()
}

/// The draft with the labels of the passages that print its unsupported figures added at the end. `offered` holds what
/// may support a claim; `cited` are chunk ids of it.
pub fn reattribute(draft: &str, cited: &[String], offered: &[Passage], question: &str) -> String {
    let (held, others): (Vec<&Passage>, Vec<&Passage>) =
        offered.iter().partition(|p| cited.contains(&p.chunk_id));
    if held.is_empty() || others.is_empty() {
        return draft.to_string();
    }
    let versions: BTreeSet<&str> = held.iter().map(|p| p.version_id.as_str()).collect();
    let mut known = figures(question);
    for p in &held {
        known.extend(figures(&p.text));
    }
    let meta = re!(
        r"(?i)^\s*(?:Note:|Not established:|Computed by Docket|Column headings|Row label as stored|Not verified|Cited source|Only the first passages)"
    );
    let mut missing: Vec<(Decimal, String)> = vec![];
    for line in draft
        .lines()
        .filter(|l| !l.trim().is_empty() && !is_match(meta, l))
    {
        let claim = without_tags(&without_pages(line));
        for value in figures(&claim) {
            if !known.contains(&value) && !missing.iter().any(|(v, _)| *v == value) {
                missing.push((value, claim.clone()));
            }
        }
    }
    let mut added: Vec<&Passage> = vec![];
    for (value, line) in missing {
        if added.iter().any(|p| prints(&p.text, &value, None)) {
            continue;
        }
        let percent = prints(&line, &value, Some(true));
        let candidates: Vec<&Passage> = others
            .iter()
            .copied()
            .filter(|p| versions.contains(p.version_id.as_str()))
            .filter(|p| !added.iter().any(|a| a.chunk_id == p.chunk_id))
            .filter(|p| prints(&p.text, &value, Some(percent)))
            .collect();
        // among several, only the one that shares the answer line's own words around the figure
        let chosen = if candidates.len() > 1 {
            let mut asked = long_words(&line);
            asked.extend(long_words(question));
            let mut scored: Vec<(usize, &Passage)> = candidates
                .iter()
                .map(|p| {
                    (
                        words_around(&p.text, &value).intersection(&asked).count(),
                        *p,
                    )
                })
                .collect();
            scored.sort_by_key(|s| std::cmp::Reverse(s.0));
            (scored[0].0 > 0 && scored[0].0 != scored[1].0).then_some(scored[0].1)
        } else {
            candidates.first().copied()
        };
        added.extend(chosen);
        if added.len() >= MAX_ADDED {
            break;
        }
    }
    let mut out = draft.to_string();
    for p in added {
        out.push('\n');
        out.push_str(&p.citation_label);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::query::fakes::passage;

    #[test]
    fn a_figure_printed_next_door_is_cited_there() {
        let offered = [
            passage("c1", "v1", "Harbour Depot, staff overview."),
            passage("c2", "v1", "Harbour Depot employs 208 people."),
            passage("c3", "v2", "Harbour Depot employs 208 people."),
        ];
        let draft = "Harbour Depot employs 208 people. [policy.txt #c1]";
        let out = reattribute(draft, &["c1".into()], &offered, "Staff at Harbour Depot?");
        assert_eq!(out, format!("{draft}\n[policy.txt #c2]"));
        let part = [
            passage("c1", "v1", "x"),
            passage("c2", "v1", "Ref 208 and 12,208."),
        ];
        assert_eq!(reattribute(draft, &["c1".into()], &part, ""), draft);
    }
}
