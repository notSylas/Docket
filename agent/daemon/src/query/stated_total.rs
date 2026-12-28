//! A sum of table rows is not the total a document prints: tax, discounts or lines outside the table make them differ.
//! When the file states a total of its own that is not the computed figure, its sentence is quoted and the sum is named
//! as only a sum of the rows. No model writes any of it.

use super::publish::showable;
use super::respond::{Cite, Reply};
use docket_core::contract::Operation;
use docket_core::plan::{currency_word, words, Plan};
use docket_core::query::{Boundary, Knowledge, QueryError, Table};
use std::collections::BTreeSet;

/// Passages of the table's own file read for a printed total.
const SEARCHED: usize = 40;
/// Most sentences quoted.
const QUOTED: usize = 4;

/// The question asks for "the total" of the file without naming the column that was added up.
fn asks_for_the_total(question: &str, plan: &Plan, table: &Table) -> bool {
    let asked = words(question);
    let every_row = plan.operation == Operation::Sum
        && plan.conditions.is_empty()
        && plan.grouping.is_none()
        && plan.rank.is_none()
        && plan.part.is_empty();
    let columns: BTreeSet<usize> = plan.cells.iter().map(|c| c.column).collect();
    let named = columns
        .iter()
        .filter_map(|&c| table.info.columns.get(c))
        .flat_map(|c| words(c))
        .filter(|w| {
            !matches!(w.as_str(), "total" | "amount" | "value") && currency_word(w).is_none()
        })
        .any(|w| asked.contains(&w));
    every_row && asked.iter().any(|w| w == "total") && !named
}

fn plain(number: &str) -> String {
    let number = number.replace(',', "");
    if number.contains('.') {
        number
            .trim_end_matches('0')
            .trim_end_matches('.')
            .to_string()
    } else {
        number
    }
}

/// Sentences of one line. A full stop that only abbreviates ("inc.", "Rs.") ends nothing.
fn sentences(line: &str) -> Vec<&str> {
    let mut out = vec![];
    let mut start = 0;
    for (at, _) in line.match_indices(". ") {
        let word = line[start..at]
            .rsplit(|c: char| !c.is_alphabetic())
            .next()
            .unwrap_or_default()
            .to_lowercase();
        if !matches!(word.as_str(), "inc" | "incl" | "excl" | "rs" | "approx") {
            out.push(&line[start..at + 1]);
            start = at + 2;
        }
    }
    out.push(&line[start..]);
    out
}

/// The sentences of `text` that print a total of the document, each with the figure printed. A tax total, a part total
/// ("Sub total") and a count ("a total of 3 items") are not one.
fn stated(text: &str) -> Vec<(String, String)> {
    static TOTAL: std::sync::LazyLock<Option<regex::Regex>> = std::sync::LazyLock::new(|| {
        regex::Regex::new(
            r"(?i)\btotal(?:\s+(?:amount|due|payable|price|cost|value|charge|to\s+pay|(?:including|incl?\.?)\s+vat)|\s*\(\s*(?:gbp|usd|eur|inr|rs\.?|[£$€₹]|(?:including|incl?\.?)\s+vat)\s*\))*\s*(?:[:=]|is\b|of\b|was\b)?\s*(?:(?:gbp|usd|eur|inr)\b\s*|rs\b\.?\s*|[£$€₹]\s*)?(\d[\d,]*(?:\.\d+)?)",
        )
        .ok()
    });
    static OTHER: std::sync::LazyLock<Option<regex::Regex>> =
        std::sync::LazyLock::new(|| regex::Regex::new(r"(?i)\b(?:sub|vat|tax|gst)[\s-]*$").ok());
    static COUNT: std::sync::LazyLock<Option<regex::Regex>> = std::sync::LazyLock::new(|| {
        regex::Regex::new(
            r"(?i)^\s*(?:items?|units?|lines?|pieces?|rows?|pages?|days?|hours?|weeks?|months?|years?|visits?|deliver(?:y|ies)|people|boxes|packs?)\b",
        )
        .ok()
    });
    let (Some(total), Some(other), Some(count)) = (TOTAL.as_ref(), OTHER.as_ref(), COUNT.as_ref())
    else {
        return vec![];
    };
    text.lines()
        .flat_map(sentences)
        .filter_map(|sentence| {
            let figure = total.captures_iter(sentence).find_map(|found| {
                let (whole, figure) = (found.get(0)?, found.get(1)?);
                (!other.is_match(&sentence[..whole.start()])
                    && !count.is_match(&sentence[figure.end()..]))
                .then(|| figure.as_str())
            })?;
            Some((sentence.trim().to_string(), plain(figure)))
        })
        .collect()
}

/// Whether a sentence is one of the table's own rows written out: it holds two or more cells of one row. A row that is
/// itself a total is what the file states, so it does not count.
fn is_row(sentence: &str, table: &Table) -> bool {
    table.rows.iter().any(|row| {
        let cells: BTreeSet<&str> = row
            .cells
            .iter()
            .map(|c| c.trim())
            .filter(|c| !c.is_empty())
            .collect();
        !cells.iter().any(|c| words(c).iter().any(|w| w == "total"))
            && cells.iter().filter(|c| sentence.contains(*c)).count() > 1
    })
}

/// `computed` as it is, unless the table's file prints a total that is a different figure.
pub async fn checked(
    knowledge: &dyn Knowledge,
    question: &str,
    plan: &Plan,
    table: &Table,
    computed: Reply,
) -> Result<Reply, QueryError> {
    let Some((value, unit)) = computed.resolved_value.clone() else {
        return Ok(computed);
    };
    if computed.abstained || !asks_for_the_total(question, plan, table) {
        return Ok(computed);
    }
    let version = &table.info.version_id;
    let own = Boundary {
        version_ids: vec![version.clone()],
    };
    let mut quotes = vec![];
    let mut differs = false;
    for passage in knowledge.search("total", None, &own, SEARCHED).await? {
        if passage.version_id != *version {
            continue;
        }
        for (sentence, figure) in stated(&passage.text) {
            if showable(&sentence) && !is_row(&sentence, table) && quotes.len() < QUOTED {
                differs |= figure != plain(&value);
                quotes.push((sentence, passage.clone()));
            }
        }
    }
    if !differs {
        return Ok(computed);
    }
    let mut lines: Vec<String> = quotes
        .iter()
        .map(|(sentence, p)| {
            format!(
                "The document states: \u{201c}{sentence}\u{201d} {}",
                p.citation_label
            )
        })
        .collect();
    let column = plan
        .cells
        .first()
        .and_then(|c| table.info.columns.get(c.column))
        .map_or("", String::as_str);
    let tags: Vec<String> = computed.citations.iter().map(|c| c.label.clone()).collect();
    lines.push(format!(
        "The listed rows of column \u{201c}{column}\u{201d} add up to {value}{}, which is not the same figure. {}",
        unit.map(|u| format!(" {u}")).unwrap_or_default(),
        tags.join(" ")
    ));
    let mut cited = BTreeSet::new();
    let mut citations: Vec<Cite> = quotes
        .into_iter()
        .filter(|(_, p)| cited.insert(p.chunk_id.clone()))
        .map(|(_, p)| Cite {
            label: p.citation_label,
            source_display_name: p.source_name,
            chunk_id: p.chunk_id,
            text: p.text,
            source_id: p.source_id,
            version_id: p.version_id,
            document_id: p.document_id,
        })
        .collect();
    citations.extend(computed.citations.clone());
    Ok(Reply {
        answer: lines.join("\n"),
        citations,
        resolved_value: None,
        ..computed
    })
}

#[cfg(test)]
mod tests {
    use super::stated;

    fn figures(text: &str) -> Vec<String> {
        stated(text).into_iter().map(|(_, f)| f).collect()
    }

    #[test]
    fn a_printed_total_is_read_however_its_currency_and_tax_are_written() {
        for text in [
            "Total inc. VAT 944.40",
            "Total incl. VAT: GBP 944.40",
            "Total Rs. 944.40",
            "Total (GBP) 944.40",
            "Total (inc. VAT) £944.40",
            "Grand total: 944.40",
            "The work comes to a total of GBP 944.40.",
        ] {
            assert_eq!(figures(text), ["944.4"], "{text}");
        }
    }

    #[test]
    fn a_tax_total_a_part_total_and_a_count_are_not_the_document_total() {
        for text in [
            "VAT total GBP 157.40",
            "Tax total: 157.40",
            "Sub total GBP 787.00",
            "Sub-total 787.00",
            "We delivered a total of 3 items.",
        ] {
            assert!(figures(text).is_empty(), "{text}: {:?}", figures(text));
        }
    }
}
