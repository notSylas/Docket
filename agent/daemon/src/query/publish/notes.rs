//! The application's own lines after a published answer (port of `citations.source_check` and `source_note`, and of the
//! index coverage statement). They say what was verified or could not be; they never change a claim or a citation.

use super::text::{find_all, is_match, re, regex, replace_all, without_tags};
use docket_core::audit::dates::printed_dates_as_years;
use docket_core::audit::text::canonical_numbers;
use docket_core::query::{IndexCoverage, Passage};
use std::collections::BTreeSet;

/// Added to the context of a question that asks for several documents.
/// For a question whose facts may stand in different files: each is then provable on its own.
pub const SEVERAL_FACTS: &str =
    "The question relates facts that may be in different files. State each fact in its own \
sentence, in the words of its chunk and with its own citation, before drawing them together.\n\n";

pub const MULTI_DOCUMENT: &str = "Several documents are asked about. Passages of each are above. If the passages of one \
document do not show a requested fact, say that the retrieved passages do not show it; do not say the document lacks it.\n\n";

fn numbers(text: &str) -> BTreeSet<String> {
    find_all(re!(r"(?<![\w.,-])\d[\d,]*(?:\.\d+)?"), text)
        .map(|n| n.replace(',', "").trim_end_matches('.').to_string())
        .collect()
}

/// Passage text with number spacing undone ("28 . 4" as "28.4") and thousands commas removed.
fn plain(text: &str) -> String {
    let joined = replace_all(re!(r"(?<=\d)\s*\.\s*(?=\d)"), text, ".");
    let joined = canonical_numbers(&joined);
    replace_all(re!(r"(?<=\d),(?=\d{3}(?!\d))"), &joined, "")
}

/// The number of a table named in `text` ("Table IV", "Schedule 3").
fn tables(text: &str) -> BTreeSet<String> {
    re!(r"(?i)(?<![\w-])(?:Table|Schedule|Exhibit)\s+((?:[IVXLC]+|[A-Z]|\d+)(?:[-.][A-Za-z0-9]+)*)(?![\w-])")
        .captures_iter(text)
        .filter_map(Result::ok)
        .map(|m| m[1].to_uppercase())
        .collect()
}

/// The stored table caption, which the passage's location line carries after "; Table: ".
fn caption(passage: &Passage) -> Option<&str> {
    let after = passage.section.as_deref()?.split_once("; Table: ")?.1;
    Some(after.rsplit_once(" (page").map_or(after, |p| p.0))
}

/// What the answer states that its cited passages do not bear out, and the captioned source of what they do. Empty when
/// there is nothing to say.
pub fn source_note(question: &str, answer: &str, cited: &[Passage]) -> String {
    let body = replace_all(re!(r"(?m)^\s*\d+[.)]\s"), &without_tags(answer), " ");
    // what the application computed or wrote about the answer is not a figure it claims from the passages
    let body: Vec<&str> = body
        .lines()
        .filter(|l| {
            !is_match(
                re!(r"^\s*(?:Note:|Not established:|Computed by Docket|- )"),
                l,
            )
        })
        .collect();
    let body = body.join("\n");
    if body.trim().is_empty() || cited.is_empty() {
        return String::new();
    }
    let named = tables(&body);
    let mut stated = body.clone();
    for name in &named {
        let pattern = format!(
            r"(?i)(?:Table|Schedule|Exhibit)\s+{}",
            fancy_regex::escape(name)
        );
        stated = replace_all(&regex(&pattern), &stated, " ");
    }
    let asked = numbers(&canonical_numbers(question));
    let held: Vec<&str> = cited.iter().map(|p| p.text.as_str()).collect();
    let stated = canonical_numbers(&printed_dates_as_years(&stated, &held));
    let figures: Vec<String> = numbers(&replace_all(re!(r"(?i)\bpages?\s+\d+"), &stated, " "))
        .into_iter()
        .filter(|f| !asked.contains(f))
        .collect();
    let holds = |passage: &Passage| {
        let text = plain(&passage.text);
        figures.iter().any(|f| {
            let pattern = format!(r"(?<![\w.,]){}(?!\d|[.,]\d)", fancy_regex::escape(f));
            is_match(&regex(&pattern), &text)
        })
    };
    let holding: Vec<&Passage> = cited.iter().filter(|p| holds(p)).collect();
    let mut lines = vec![];
    if !figures.is_empty() && holding.is_empty() {
        lines.push(format!(
            "Note: none of the cited passages contains the figure(s) stated above ({}); check the source before relying \
             on them.",
            figures.join(", ")
        ));
    }
    let verified: BTreeSet<String> = cited
        .iter()
        .filter_map(caption)
        .filter_map(|c| tables(c).into_iter().next())
        .collect();
    let wrong: Vec<String> = named
        .difference(&verified)
        .map(|n| format!("Table {n}"))
        .collect();
    if !verified.is_empty() && !wrong.is_empty() {
        let held: Vec<String> = verified.iter().map(|n| format!("Table {n}")).collect();
        lines.push(format!(
            "Note: the answer names {}, but the cited passages are from {}.",
            wrong.join(", "),
            held.join(", ")
        ));
    }
    let mut sources: Vec<String> = vec![];
    for passage in holding {
        let Some(caption) = caption(passage) else {
            continue;
        };
        let page = passage
            .page
            .map_or_else(String::new, |p| format!(" (page {p})"));
        let line = format!("Cited source: {}, {caption}{page}", passage.source_name);
        if !sources.contains(&line) {
            sources.push(line);
        }
    }
    lines.extend(sources);
    if lines.is_empty() {
        String::new()
    } else {
        format!("\n\n{}", lines.join("\n"))
    }
}

/// How much of the library is fully indexed.
pub fn coverage_statement(coverage: &IndexCoverage) -> String {
    format!(
        "{} of {} files fully indexed; the other {} are keyword-only so far.",
        coverage.ready,
        coverage.ready + coverage.keyword_only,
        coverage.keyword_only
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::query::fakes::passage;

    #[test]
    fn a_wrong_table_name_is_noted_and_the_captioned_source_given() {
        let mut held = passage("c1", "v1", "Depot | 208 |");
        held.section = Some("Section: Staff; Table: Table 3 Headcount (page 4)".into());
        held.page = Some(4);
        let note = source_note(
            "Headcount?",
            "Table 2 gives 208. [policy.txt #c1]",
            &[held.clone()],
        );
        assert!(
            note.contains("names Table 2, but the cited passages are from Table 3"),
            "{note}"
        );
        assert!(
            note.contains("Cited source: policy.txt, Table 3 Headcount (page 4)"),
            "{note}"
        );
        assert!(source_note("?", "The depot is open.", &[held]).is_empty());
        // A21: a figure with its unit attached is the same figure in the answer and in the passage
        let hours = passage("c3", "v1", "Core hours are 10am to 4pm on 16GB laptops.");
        assert!(
            source_note("?", "Core hours are 10am to 4pm on 16GB laptops.", &[hours]).is_empty()
        );
        assert!(source_note("?", "It has 9.", &[passage("c2", "v1", "x")])
            .contains("none of the cited"));
    }
}
