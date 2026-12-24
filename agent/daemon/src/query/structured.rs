//! A planned operation over stored tables. Nothing the planner says about a value is believed: each operand is found in a
//! row of a table read inside this question's boundary, and `docket_core` runs the arithmetic and its semantic checks.
//! The answer is written by code from the result.

use super::planner::PlannedExecution;
use super::publish::citations::ABSTENTION;
use super::respond::{Cite, Outcome, Reply};
use docket_core::contract::{BoundOperand, Operation, RefusalCode, VerifiedResult};
use docket_core::decimal::Decimal;
use docket_core::query::{Boundary, Knowledge, QueryError, Row, Table};

/// Most rows one answer cites (the task's grant limit).
const MAX_CITED_ROWS: usize = 64;

/// The number a cell prints: separators, currency and percent signs removed, parentheses negative.
fn cell_value(cell: &str) -> Option<Decimal> {
    let text = cell.trim().replace('\u{2212}', "-");
    let (negative, text) = match text.strip_prefix('(').and_then(|t| t.strip_suffix(')')) {
        Some(inner) => (true, inner.to_string()),
        None => (false, text),
    };
    let digits: String = text
        .chars()
        .filter(|c| !matches!(c, ',' | '£' | '$' | '€' | '¥' | '%' | ' ' | '\u{a0}'))
        .collect();
    let value = Decimal::parse(&digits).ok()?;
    Some(if negative { value.neg() } else { value })
}

/// The rows an operand was read from, or `None` when any part of its evidence does not hold up.
fn bind<'a>(operand: &BoundOperand, tables: &'a [Table]) -> Option<Vec<(&'a Table, &'a Row)>> {
    let value = match &operand.value {
        Some(v) => Some(Decimal::parse(v).ok()?),
        None => None,
    };
    let mut rows = vec![];
    for evidence in &operand.evidence {
        let table = tables
            .iter()
            .find(|t| Some(&t.info.table_id) == evidence.table_id.as_ref())?;
        let row = table
            .rows
            .iter()
            .find(|r| Some(&r.row_id) == evidence.row_id.as_ref())?;
        if evidence.version_id != table.info.version_id
            || operand.version_id != table.info.version_id
            || row.chunk_id.is_none()
        {
            return None;
        }
        let column = evidence
            .column_id
            .as_ref()
            .and_then(|c| table.info.columns.iter().position(|name| name == c));
        let printed = |cell: &String| cell_value(cell) == value;
        let held = match (&value, column) {
            (None, _) => true,
            (Some(_), Some(i)) => row.cells.get(i).is_some_and(printed),
            (Some(_), None) => row.cells.iter().any(printed),
        };
        if !held {
            return None;
        }
        rows.push((table, row));
    }
    (!rows.is_empty()).then_some(rows)
}

fn name(operation: Operation) -> &'static str {
    use Operation::*;
    match operation {
        Lookup => "Value",
        Sum => "Total",
        Average => "Average",
        Min => "Lowest",
        Max => "Highest",
        Argmin => "Lowest",
        Argmax => "Highest",
        Count => "Count",
        Group => "Grouped result",
        Difference => "Difference",
        Compare => "Comparison",
        Multiply => "Product",
        Divide => "Quotient",
        PercentOfTotal => "Share of total (percent)",
        PercentChange => "Percent change",
        Convert => "Converted value",
        Round => "Rounded value",
    }
}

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

fn render(result: &VerifiedResult, rows: &[(&Table, &Row)]) -> (String, Vec<Cite>) {
    let mut cites: Vec<Cite> = vec![];
    let mut lines = vec![];
    for (table, row) in rows.iter().take(MAX_CITED_ROWS) {
        let Some(chunk) = &row.chunk_id else { continue };
        let label = format!("[{} #{chunk}]", table.info.source_name);
        let shown = table
            .info
            .columns
            .iter()
            .zip(&row.cells)
            .map(|(c, v)| format!("{c}: {v}"))
            .collect::<Vec<_>>()
            .join("; ");
        lines.push(format!("- {shown} {label}"));
        match cites.iter_mut().find(|c| c.chunk_id == *chunk) {
            Some(cite) => {
                cite.text.push('\n');
                cite.text.push_str(&shown);
            }
            None => cites.push(Cite {
                label,
                source_display_name: table.info.source_name.clone(),
                chunk_id: chunk.clone(),
                text: shown,
                source_id: table.info.source_id.clone(),
                version_id: table.info.version_id.clone(),
                document_id: None,
            }),
        }
    }
    let unit = if result.unit_label == "no stated unit" {
        String::new()
    } else {
        format!(" {}", result.unit_label)
    };
    let mut out = vec![];
    if let Some(value) = result.rounded.as_ref().or(result.value.as_ref()) {
        out.push(format!("{}: {value}{unit}", name(result.operation)));
    }
    if let Some(relation) = &result.relation {
        out.push(format!("Comparison: {relation}"));
    }
    for group in &result.groups {
        let value = group.rounded.as_ref().unwrap_or(&group.value);
        out.push(format!("{}: {value}{unit}", group.group));
    }
    out.push(format!("Computed from {} row(s):", rows.len()));
    out.extend(lines);
    if rows.len() > MAX_CITED_ROWS {
        out.push(format!(
            "({} further rows were used and are not listed.)",
            rows.len() - MAX_CITED_ROWS
        ));
    }
    (out.join("\n"), cites)
}

pub async fn answer(
    knowledge: &dyn Knowledge,
    mut plan: PlannedExecution,
    boundary: &Boundary,
) -> Result<Reply, QueryError> {
    let mut tables = vec![];
    for id in &plan.table_ids {
        let table = knowledge.table(id, boundary).await?;
        if !boundary.version_ids.contains(&table.info.version_id) {
            return Err(QueryError::Unauthorized);
        }
        tables.push(table);
    }
    plan.request.constraints.authorized_versions = boundary.version_ids.clone();
    let mut bound = vec![];
    for operand in &plan.request.operands {
        let Some(rows) = bind(operand, &tables) else {
            return Ok(refused(
                RefusalCode::InvalidPlan,
                "a planned value could not be found in the stored table it names",
            ));
        };
        bound.push((operand.id.clone(), rows));
    }
    let result = match docket_core::execute::execute(&plan.request) {
        Ok(result) => result,
        Err(refusal) => return Ok(refused(refusal.code, &refusal.message)),
    };
    // Only the rows that went in, each once, in operation order.
    let mut rows: Vec<(&Table, &Row)> = vec![];
    for id in &result.lineage {
        for (_, found) in bound.iter().filter(|(i, _)| i == id) {
            for &(table, row) in found {
                if !rows.iter().any(|(_, r)| std::ptr::eq(*r, row)) {
                    rows.push((table, row));
                }
            }
        }
    }
    let (answer, citations) = render(&result, &rows);
    if citations.is_empty() {
        return Ok(refused(
            RefusalCode::InvalidPlan,
            "the computation names no evidence that can be cited",
        ));
    }
    let single = result.groups.is_empty() && result.relation.is_none();
    let resolved_value = single
        .then(|| result.rounded.clone().or_else(|| result.value.clone()))
        .flatten()
        .map(|number| {
            let unit = (result.unit_label != "no stated unit").then(|| result.unit_label.clone());
            (number, unit)
        });
    Ok(Reply {
        answer,
        abstained: false,
        outcome: Outcome::Complete,
        citations,
        abstention_reason: None,
        violations: vec![],
        warnings: vec![],
        resolved_value,
    })
}
