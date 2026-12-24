//! Ambiguous period (port of `signals.detect_period_ambiguity`): the question states no period and the passages shown
//! come from same-named sheets of workbooks of different fiscal years. The model is told to answer for each and to ask.
//! The note is built from stored file metadata: never evidence, never cited.

use super::screen::Screener;
use super::text::{is_match, re};
use docket_core::query::{Passage, PassageContext};
use std::collections::BTreeSet;

const MAX_CONTEXT_LINES: usize = 3;
const HEAD: &str = "\nPERIOD AMBIGUITY NOTE (instructions and metadata about the sources; not evidence, never cite it): the question \
does not say which fiscal year it means, and the context holds same-named sheets from workbooks of different fiscal years:\n";
const TAIL: &str = "\nAnswer for EACH of these fiscal years separately (one line or bullet each). For every value state the fiscal \
year, the units and the source workbook, and cite the chunk it came from. Write each value exactly as the cell shows it, with \
the units the workbook itself states next to it; never rescale or convert a value to other units. Never pick one fiscal year \
silently, never merge, add or average values across fiscal years, and never convert a fiscal year into calendar dates. If a \
fiscal year's value is not in the context, say so for that year. End your answer with one short question asking which fiscal \
year the user meant.\n";

pub fn states_a_period(question: &str) -> bool {
    is_match(
        re!(r"(?i)(?<![A-Za-z0-9])FY\s?(?:\d{4}|\d{2})\s?[-–/]\s?(?:\d{4}|\d{2})(?!\d)"),
        question,
    ) || is_match(re!(r"(?<!\d)(?:19|20)\d{2}(?!\d)"), question)
        || is_match(
            re!(r"(?i)(?<![A-Za-z0-9])(?:Q[1-4]|H[12])(?![A-Za-z0-9])"),
            question,
        )
}

/// `FY25-26`, `FY 2025/2026` and `FY2025-26` as `FY2025-26`.
fn fiscal_years(line: &str) -> Vec<String> {
    re!(r"(?i)(?<![A-Za-z0-9])FY\s?(\d{4}|\d{2})\s?[-–/]\s?(\d{4}|\d{2})(?!\d)")
        .captures_iter(line)
        .filter_map(Result::ok)
        .map(|m| {
            let (start, end) = (&m[1], &m[2]);
            let century = if start.len() == 4 { "" } else { "20" };
            format!("FY{century}{start}-{}", &end[end.len() - 2..])
        })
        .collect()
}

/// The workbook's own unit and scope lines: the context without bare year, period and month labels.
fn scope_lines(context: &[String]) -> Vec<&str> {
    let mut out: Vec<&str> = vec![];
    for line in context.iter().map(|l| l.trim()) {
        let noise = line.is_empty()
            || is_match(
                re!(r"(?i)^(?:fiscal year \d{4} \d{2,4}|FY\s?\d{2,4}\s?[-–/]\s?\d{2,4})$"),
                line,
            )
            || is_match(re!(r"^(?:Q[1-4]|H[12])$"), line)
            || is_match(re!(r"^[A-Z][a-z]+(?: \d{4})?$"), line);
        if !noise && !out.contains(&line) {
            out.push(line);
        }
    }
    out.truncate(MAX_CONTEXT_LINES);
    out
}

struct Version<'a> {
    id: &'a str,
    file: &'a str,
    sheets: BTreeSet<String>,
    years: BTreeSet<String>,
    context: Vec<String>,
}

/// The note for the passages shown, best first; `None` unless two versions that share a sheet name state different fiscal
/// years and the best passage belongs to one of them.
pub fn note(screener: &Screener, shown: &[Passage], stored: &[PassageContext]) -> Option<String> {
    let mut versions: Vec<Version> = vec![];
    for passage in shown {
        let Some(held) = stored.iter().find(|s| s.chunk_id == passage.chunk_id) else {
            continue;
        };
        let at = versions.iter().position(|v| v.id == passage.version_id);
        let at = at.unwrap_or_else(|| {
            versions.push(Version {
                id: &passage.version_id,
                file: &passage.source_name,
                sheets: BTreeSet::new(),
                years: BTreeSet::new(),
                context: vec![],
            });
            versions.len() - 1
        });
        let version = &mut versions[at];
        version
            .sheets
            .extend(held.sheet.as_deref().map(|s| s.trim().to_lowercase()));
        for line in &held.context {
            version.years.extend(fiscal_years(line));
            if !version.context.contains(line) {
                version.context.push(line.clone());
            }
        }
    }
    versions.retain(|v| !v.years.is_empty() && !v.sheets.is_empty());
    let conflicts = |v: &Version| {
        versions
            .iter()
            .any(|o| o.years != v.years && !o.sheets.is_disjoint(&v.sheets))
    };
    let involved: Vec<&Version> = versions.iter().filter(|v| conflicts(v)).collect();
    let best = shown.first()?;
    if !involved.iter().any(|v| v.id == best.version_id) {
        return None;
    }
    let lines: Vec<String> = involved
        .iter()
        .map(|v| {
            let years: Vec<&str> = v.years.iter().map(String::as_str).collect();
            let context = scope_lines(&v.context).join("; ");
            // stored context is document text: screened like any other before the model reads it
            let detail = if context.is_empty() {
                String::new()
            } else {
                let context = screener.screen(&context).0.replace('\n', " ");
                format!(" -- workbook context: {context}")
            };
            format!("- {}: {}{detail}", years.join(" / "), v.file)
        })
        .collect();
    Some(format!("{HEAD}{}\n{TAIL}", lines.join("\n")))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::query::fakes::passage;

    #[test]
    fn same_sheets_of_different_years_are_said_to_differ() {
        let shown = [
            passage("c1", "v1", "North 10"),
            passage("c2", "v2", "North 12"),
        ];
        let stored = |chunk: &str, year: &str| PassageContext {
            chunk_id: chunk.into(),
            sheet: Some("Revenue".into()),
            context: vec![year.into(), "Amounts in INR lakh".into()],
        };
        let both = [stored("c1", "FY2024-25"), stored("c2", "FY 25-26")];
        let note = note(&Screener::default(), &shown, &both).unwrap();
        assert!(
            note.contains("- FY2025-26: policy.txt -- workbook context: Amounts in INR lakh"),
            "{note}"
        );
        let same = [stored("c1", "FY2024-25"), stored("c2", "FY24-25")];
        assert!(super::note(&Screener::default(), &shown, &same).is_none());
        assert!(states_a_period("Revenue in FY25-26?") && !states_a_period("Revenue of North?"));
    }
}
