//! A planned figure over a stored table: `docket_core` binds the plan to the cells, runs the arithmetic with its checks and
//! writes the lines. This adds the citations. No model writes any of it.

use super::publish::citations::ABSTENTION;
use super::publish::showable;
use super::respond::{Cite, Outcome, Reply};
use docket_core::contract::{Operation, RefusalCode};
use docket_core::execute::execute;
use docket_core::plan::{bind, phrase, Plan};
use docket_core::query::{Boundary, Table};

/// Most passages one answer cites (the task's grant limit).
const MAX_CITED_ROWS: usize = 64;

fn refused(code: RefusalCode, message: &str) -> Reply {
    let text = format!("{ABSTENTION}\nNot established: {message}");
    let (outcome, reason) = match code {
        RefusalCode::Unauthorized => (Outcome::AuthorizationFailure, "PERMISSION_CHANGED"),
        RefusalCode::AmbiguousRow => (Outcome::ClarificationRequired, "INSUFFICIENT_SUPPORT"),
        RefusalCode::Unsupported => (Outcome::UnsupportedOperation, "INVALID_DERIVATION"),
        _ => (Outcome::InsufficientEvidence, "INVALID_DERIVATION"),
    };
    Reply::abstain(text, outcome).because(reason)
}

fn label(table: &Table, chunk: &str) -> String {
    // the same short id the passage labels and the Python path print
    let short: String = chunk.chars().take(12).collect();
    format!("[{} #{short}]", table.info.source_name)
}

const WITHHELD: &str = "(withheld)";

/// A cell or heading as an excerpt shows it: one that reads as an instruction is left out on its own.
fn shown(text: &str) -> &str {
    if showable(text) {
        text
    } else {
        WITHHELD
    }
}

/// The passage behind a citation as the table prints it: each of its rows with the column names.
fn printed(table: &Table, chunk: &str) -> String {
    table
        .rows
        .iter()
        .filter(|r| {
            r.chunk_id.as_deref() == Some(chunk)
                || r.cell_chunk_ids.iter().flatten().any(|c| c == chunk)
        })
        .map(|r| {
            table
                .info
                .columns
                .iter()
                .zip(&r.cells)
                .map(|(c, v)| format!("{}: {}", shown(c), shown(v)))
                .collect::<Vec<_>>()
                .join("; ")
        })
        .collect::<Vec<_>>()
        .join("\n")
}

pub fn answer(plan: &Plan, table: &Table, boundary: &Boundary) -> Reply {
    let result = bind(plan, table, &boundary.version_ids).and_then(|request| execute(&request));
    let result = match result {
        Ok(result) => result,
        Err(refusal) => return refused(refusal.code, &refusal.message),
    };
    let phrased = phrase(plan, table, &result);
    if phrased.chunk_ids.is_empty() {
        return refused(
            RefusalCode::InvalidPlan,
            "the computation names no evidence that can be cited",
        );
    }
    // every figure is read from a cell of this table, in this version, with a passage the table itself names
    let held = |chunk: &String| !printed(table, chunk).is_empty();
    if !boundary.version_ids.contains(&table.info.version_id) {
        return refused(
            RefusalCode::Unauthorized,
            "the table is not of an authorized version",
        );
    }
    if !phrased.chunk_ids.iter().all(held) {
        return refused(
            RefusalCode::InvalidPlan,
            "a passage the computation cites is not one of the table's",
        );
    }
    // The lines are what is stated; cells and columns they do not use are only excerpted, and redacted there.
    if !phrased.lines.iter().all(|l| showable(&l.text)) || !showable(&table.info.source_name) {
        return refused(
            RefusalCode::InvalidPlan,
            "the table holds instruction-like text, so nothing is shown from it",
        );
    }
    let cited = &phrased.chunk_ids[..phrased.chunk_ids.len().min(MAX_CITED_ROWS)];
    let mut lines: Vec<String> = phrased
        .lines
        .iter()
        .map(|line| {
            let tags = line
                .chunk_ids
                .iter()
                .filter(|c| cited.contains(c))
                .map(|c| label(table, c));
            std::iter::once(line.text.clone())
                .chain(tags)
                .collect::<Vec<_>>()
                .join(" ")
        })
        .collect();
    if phrased.chunk_ids.len() > cited.len() {
        lines.push(format!(
            "({} further rows were used and are not cited.)",
            phrased.chunk_ids.len() - cited.len()
        ));
    }
    // the headings the figures were read under, within the same limit of cited passages
    let headings: Vec<&(usize, String)> = plan
        .heading_chunk_ids
        .iter()
        .take(MAX_CITED_ROWS - cited.len())
        .collect();
    let heading_text = |column: usize| {
        table
            .info
            .columns
            .get(column)
            .map_or_else(String::new, |c| shown(c).to_string())
    };
    if !headings.is_empty() {
        let tags: Vec<String> = headings.iter().map(|(_, c)| label(table, c)).collect();
        if let Some(footer) = lines
            .iter_mut()
            .find(|l| l.starts_with("Computed by Docket"))
        {
            footer.push_str(&format!(" Column headings: {}", tags.join(" ")));
        }
    }
    let citations = cited
        .iter()
        .map(|chunk| (chunk, printed(table, chunk)))
        .chain(
            headings
                .iter()
                .map(|(column, chunk)| (chunk, heading_text(*column))),
        )
        .map(|(chunk, text)| Cite {
            label: label(table, chunk),
            source_display_name: table.info.source_name.clone(),
            chunk_id: chunk.clone(),
            text,
            source_id: table.info.source_id.clone(),
            version_id: table.info.version_id.clone(),
            document_id: None,
        })
        .collect();
    // The one figure a later turn may refer to.
    let single = result.groups.is_empty() && plan.operation != Operation::Compare;
    let resolved_value = single
        .then(|| result.rounded.clone().or_else(|| result.value.clone()))
        .flatten()
        .map(|number| {
            let unit = (result.unit_label != "no stated unit").then(|| result.unit_label.clone());
            (number, unit)
        });
    Reply {
        answer: lines.join("\n"),
        abstained: false,
        outcome: Outcome::Complete,
        citations,
        abstention_reason: None,
        violations: vec![],
        warnings: vec![],
        resolved_value,
        completeness: None,
        unverified: None,
    }
}
