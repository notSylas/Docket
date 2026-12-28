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

/// The sentences of `text` that print a total, each with the figure printed.
fn stated(text: &str) -> Vec<(String, String)> {
    static TOTAL: std::sync::LazyLock<Option<regex::Regex>> = std::sync::LazyLock::new(|| {
        regex::Regex::new(
            r"(?i)\btotal(?:\s+(?:amount|due|payable|price|cost|value|charge|to\s+pay|including\s+vat|inc\.?\s+vat))*\s*(?:[:=]|is\b|of\b|was\b)?\s*(?:(?:gbp|usd|eur|inr|rs\.?)\b\s*|[£$€₹]\s*)?(\d[\d,]*(?:\.\d+)?)",
        )
        .ok()
    });
    let Some(total) = TOTAL.as_ref() else {
        return vec![];
    };
    text.lines()
        .flat_map(|line| line.split_inclusive(". "))
        .filter_map(|sentence| {
            let figure = total.captures(sentence)?.get(1)?.as_str();
            Some((sentence.trim().to_string(), plain(figure)))
        })
        .collect()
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
    let rows: BTreeSet<&String> = table
        .rows
        .iter()
        .flat_map(|r| r.chunk_id.iter().chain(r.cell_chunk_ids.iter().flatten()))
        .collect();
    let mut quotes = vec![];
    let mut differs = false;
    for passage in knowledge.search("total", None, &own, SEARCHED).await? {
        if passage.version_id != *version || rows.contains(&passage.chunk_id) {
            continue;
        }
        for (sentence, figure) in stated(&passage.text) {
            if showable(&sentence) && quotes.len() < QUOTED {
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
