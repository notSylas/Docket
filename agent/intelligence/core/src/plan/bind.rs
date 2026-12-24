//! A validated plan and its stored table to the request `execute` verifies, with the evidence of every operand.

use crate::contract::*;
use crate::query::Table;

use super::candidates::measure_name;
use super::view::{cell, View};
use super::Plan;

const MAX_ROWS: usize = 10_000;

fn refuse<T>(code: RefusalCode, message: impl Into<String>) -> Result<T, Refusal> {
    Err(Refusal {
        code,
        message: message.into(),
        operands: vec![],
    })
}

/// `authorized` is the question's boundary: the versions this caller may read.
pub fn bind(
    plan: &Plan,
    table: &Table,
    authorized: &[String],
) -> Result<ExecutionRequest, Refusal> {
    let info = &table.info;
    if info.table_id != plan.table_id || info.version_id != plan.version_id {
        return refuse(RefusalCode::InvalidPlan, "the plan is for another table");
    }
    if !authorized.contains(&info.version_id) {
        return refuse(
            RefusalCode::Unauthorized,
            "the table is not among the documents that may be searched",
        );
    }
    let view = View::new(table);
    if let Some(why) = view.unreadable() {
        return refuse(RefusalCode::Unsupported, why);
    }
    if table.rows.len() > MAX_ROWS || table.rows.len() != info.row_count {
        return refuse(
            RefusalCode::IncompleteCoverage,
            "the whole table was not read",
        );
    }
    let counting = plan.operation == Operation::Count
        || matches!(plan.grouping, Some((_, Aggregate::Count, _)));
    let pairwise = matches!(
        plan.operation,
        Operation::Difference | Operation::PercentChange | Operation::Compare
    );
    let mut operands = Vec::with_capacity(plan.cells.len());
    for wanted in &plan.cells {
        let Some(row) = table.rows.iter().find(|r| r.row_id == wanted.row_id) else {
            return refuse(
                RefusalCode::InvalidPlan,
                "a selected row is not in the table",
            );
        };
        if wanted.column >= info.columns.len() {
            return refuse(
                RefusalCode::InvalidPlan,
                "a selected column is not in the table",
            );
        }
        let Some(chunk) = row.cell_chunk(wanted.column) else {
            return refuse(
                RefusalCode::IncompleteCoverage,
                "a figure cannot be traced to a citable passage",
            );
        };
        let missing = |message| Refusal {
            code: RefusalCode::MissingValues,
            message,
            operands: vec![],
        };
        let (value, unit) = if counting {
            (None, Unit::default())
        } else {
            let amount = view.amount(row, wanted.column).map_err(missing)?;
            let unit = view.unit(row, wanted.column).map_err(|message| Refusal {
                code: RefusalCode::IncompatibleUnits,
                message,
                operands: vec![],
            })?;
            (Some(amount.number), unit)
        };
        let column_id = format!("col{}", wanted.column);
        operands.push(BoundOperand {
            id: format!("{}/{column_id}", row.row_id),
            value,
            unit,
            version_id: info.version_id.clone(),
            factor: None,
            entity: view
                .label
                .map(|c| super::text::fold(cell(row, c)))
                .filter(|e| !e.is_empty()),
            measure: Some(measure_name(table, wanted.column)),
            period: view
                .operand_period(row, wanted.column)
                .and_then(|p| p.key()),
            group: match plan.grouping {
                Some((column, ..)) => {
                    let named = super::text::fold(cell(row, column));
                    if named.is_empty() {
                        return Err(missing(format!("a row names no {}", info.columns[column])));
                    }
                    Some(named)
                }
                None => None,
            },
            members: vec![],
            total_line: !pairwise && view.total_label(row),
            evidence: vec![EvidenceRef {
                id: chunk.clone(),
                version_id: info.version_id.clone(),
                table_id: Some(info.table_id.clone()),
                row_id: Some(row.row_id.clone()),
                column_id: Some(column_id),
                text: Some(cell(row, wanted.column).to_string()),
                ..EvidenceRef::default()
            }],
        });
    }
    // a share of a total: the operands of the part are marked, and all of them make the whole
    let shared = !plan.part.is_empty();
    if shared {
        for (operand, wanted) in operands.iter_mut().zip(&plan.cells) {
            operand.group = plan
                .part
                .contains(&wanted.row_id)
                .then(|| "part".to_string());
        }
    }
    let mut measures: Vec<String> = operands.iter().filter_map(|o| o.measure.clone()).collect();
    measures.sort();
    measures.dedup();
    Ok(ExecutionRequest {
        v: CONTRACT_VERSION,
        operation: plan.operation,
        constraints: Constraints {
            authorized_versions: authorized.to_vec(),
            expected_operands: Some(plan.cells.len()),
            required_measures: measures,
            required_periods: plan.periods.clone(),
            same_version: true,
            ..Constraints::default()
        },
        operands,
        aggregate: plan
            .grouping
            .map(|g| g.1)
            .or(shared.then_some(Aggregate::Sum)),
        pick: plan.grouping.map(|g| g.2),
        places: None,
        precision: None,
    })
}
