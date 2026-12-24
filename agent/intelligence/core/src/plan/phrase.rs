//! The answer text, built from a verified result and the stored rows. No model writes any of it.

use std::collections::BTreeSet;

use crate::contract::*;
use crate::decimal::Decimal;
use crate::query::Table;

use super::text::{clean, fold};
use super::view::{cell, View};
use super::Plan;

const MAX_LISTED: usize = 20;

/// One line of the answer and the passages it rests on; the caller writes their citation labels after it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Line {
    pub text: String,
    pub chunk_ids: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Phrased {
    pub lines: Vec<Line>,
    /// Every passage behind the figure, each once, in operand order.
    pub chunk_ids: Vec<String>,
}

fn grouped(number: &str) -> String {
    let (sign, rest) = number.strip_prefix('-').map_or(("", number), |r| ("-", r));
    let (whole, fraction) = rest
        .split_once('.')
        .map_or((rest, String::new()), |(w, f)| (w, format!(".{f}")));
    let mut out = String::new();
    for (i, c) in whole.chars().enumerate() {
        if i > 0 && (whole.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    format!("{sign}{out}{fraction}")
}

fn amount(number: &str, unit: &Unit) -> String {
    let text = grouped(number);
    let named = Unit {
        percent: false,
        ..unit.clone()
    };
    let words = if named == Unit::default() {
        String::new()
    } else {
        format!(" {}", named.label())
    };
    if unit.percent {
        format!("{text}%{words}")
    } else {
        format!("{text}{words}")
    }
}

pub fn phrase(plan: &Plan, table: &Table, result: &VerifiedResult) -> Phrased {
    let view = View::new(table);
    let info = &table.info;
    let of = |ids: &[String]| -> Vec<String> {
        let mut seen = BTreeSet::new();
        ids.iter()
            .filter_map(|id| {
                let (row, column) = id.rsplit_once('/')?;
                let column = column.strip_prefix("col")?.parse().ok()?;
                table
                    .rows
                    .iter()
                    .find(|r| r.row_id == row)?
                    .cell_chunk(column)
                    .cloned()
            })
            .filter(|c| seen.insert(c.clone()))
            .collect()
    };
    let all = of(&result.lineage);
    let name = |row_id: &str| {
        table
            .rows
            .iter()
            .find(|r| r.row_id == row_id)
            .map_or_else(String::new, |r| clean(&view.row_name(r)))
    };
    let column = |i: usize| clean(&info.columns[i]);
    let first = plan.cells.first().map_or(0, |c| c.column);
    let where_ = if plan.conditions.is_empty() {
        String::new()
    } else {
        format!(" where {}", plan.conditions.join(" and "))
    };
    let printed = |i: usize| {
        let c = &plan.cells[i];
        table
            .rows
            .iter()
            .find(|r| r.row_id == c.row_id)
            .map_or_else(String::new, |r| clean(cell(r, c.column)))
    };
    let value = result.value.as_deref().unwrap_or("");
    let shown = result.rounded.as_deref().unwrap_or(value);
    let approx = if result.rounded.is_some() {
        " (rounded)"
    } else {
        ""
    };
    let mut lines = Vec::new();
    let mut line = |text: String, chunk_ids: Vec<String>| lines.push(Line { text, chunk_ids });
    use Operation::*;
    match plan.operation {
        Lookup => {
            line(
                format!("{}{where_}: {}", column(first), amount(value, &result.unit)),
                all.clone(),
            );
        }
        Difference | Compare | PercentChange => {
            for (i, c) in plan.cells.iter().enumerate() {
                line(
                    format!(
                        "- {} of {}: {}",
                        column(c.column),
                        name(&c.row_id),
                        printed(i)
                    ),
                    of(std::slice::from_ref(&c.row_id)),
                );
            }
            let text = match (plan.operation, result.relation.as_deref()) {
                (PercentChange, _) => {
                    let exact = Decimal::parse(value).unwrap_or_else(|_| Decimal::zero());
                    let short = exact.quantize(2, true);
                    let approx = if short == exact { "" } else { " (rounded)" };
                    format!("Percentage change (from the first to the second): {short}%{approx}")
                }
                (Compare, Some("equal")) => "The two values are equal.".into(),
                (Compare, Some(relation)) => format!(
                    "The first is {relation} than the second, by {}.",
                    amount(value.trim_start_matches('-'), &result.unit)
                ),
                _ => format!(
                    "Difference (first minus second): {}",
                    amount(value, &result.unit)
                ),
            };
            line(text, all.clone());
        }
        Count if plan.listed => {
            line(format!("{value} rows{where_}:"), all.clone());
            for c in &plan.cells {
                let held = table
                    .rows
                    .iter()
                    .find(|r| r.row_id == c.row_id)
                    .map_or_else(String::new, |r| clean(cell(r, c.column)));
                line(
                    format!("- {}: {} {held}", name(&c.row_id), column(c.column)),
                    of(std::slice::from_ref(&c.row_id)),
                );
            }
        }
        Count => line(format!("Count of rows{where_}: {value}"), all.clone()),
        Group => {
            let Some((by, aggregate, pick)) = plan.grouping else {
                return Phrased {
                    lines: vec![],
                    chunk_ids: vec![],
                };
            };
            // a group as the source prints it, from the first row that falls in it
            let title = |folded: &str| {
                table
                    .rows
                    .iter()
                    .find(|r| fold(cell(r, by)) == folded)
                    .map_or_else(|| clean(folded), |r| clean(cell(r, by)))
            };
            let measure = match aggregate {
                Aggregate::Count => "rows".to_string(),
                Aggregate::Sum => format!("total {}", column(first)),
                Aggregate::Average => format!("average {}", column(first)),
                Aggregate::Min => format!("lowest {}", column(first)),
                Aggregate::Max => format!("highest {}", column(first)),
            };
            let shown = |g: &GroupResult| {
                let approx = if g.rounded.is_some() {
                    " (rounded)"
                } else {
                    ""
                };
                format!(
                    "{}{approx}",
                    amount(g.rounded.as_ref().unwrap_or(&g.value), &result.unit)
                )
            };
            if pick == Pick::All {
                line(
                    format!("By {}{where_}, {measure}:", column(by)),
                    all.clone(),
                );
                for g in &result.groups {
                    line(
                        format!("- {}: {}", title(&g.group), shown(g)),
                        of(&g.members),
                    );
                }
            } else {
                let word = if pick == Pick::Max {
                    "highest"
                } else {
                    "lowest"
                };
                let names: Vec<String> = result.groups.iter().map(|g| title(&g.group)).collect();
                let best = result.groups.first().map_or_else(String::new, &shown);
                line(
                    format!(
                        "{} has the {word} {measure} by {}{where_}: {best}",
                        names.join(" and "),
                        column(by)
                    ),
                    of(&result.winners),
                );
                line(
                    format!("Compared across {} rows.", plan.cells.len()),
                    all.clone(),
                );
            }
        }
        Argmin | Argmax => {
            let word = if plan.operation == Argmax {
                "highest"
            } else {
                "lowest"
            };
            let winner = result
                .winners
                .first()
                .and_then(|id| id.rsplit_once('/'))
                .map_or("", |(row, _)| row);
            line(
                format!(
                    "{} has the {word} {}{where_}: {}",
                    name(winner),
                    column(first),
                    amount(value, &result.unit)
                ),
                of(&result.winners),
            );
            line(
                format!("Compared across {} rows.", plan.cells.len()),
                all.clone(),
            );
        }
        _ => {
            let word = match plan.operation {
                Sum => "Sum",
                Average => "Average",
                Min => "Lowest",
                Max => "Highest",
                _ => "Result",
            };
            let holders: Vec<String> = result
                .winners
                .iter()
                .take(5)
                .filter_map(|id| id.rsplit_once('/').map(|(row, _)| name(row)))
                .collect();
            let holders = if holders.is_empty() {
                String::new()
            } else {
                format!(", for {}", holders.join(", "))
            };
            line(
                format!(
                    "{word} of {} over {} rows{where_}: {}{approx}{holders}",
                    column(first),
                    plan.cells.len(),
                    amount(shown, &result.unit)
                ),
                all.clone(),
            );
            if !plan.conditions.is_empty() && plan.cells.len() <= MAX_LISTED {
                for (i, c) in plan.cells.iter().enumerate() {
                    line(
                        format!("- {}: {}", name(&c.row_id), printed(i)),
                        of(std::slice::from_ref(&c.row_id)),
                    );
                }
            }
        }
    }
    if !plan.excluded_totals.is_empty() {
        let names: Vec<String> = plan.excluded_totals.iter().map(|r| name(r)).collect();
        line(
            format!(
                "Note: the printed total ({}) was left out.",
                names.join(", ")
            ),
            vec![],
        );
    }
    let sheet = clean(&info.source_name);
    line(
        format!("Computed by Docket from the table in {sheet}."),
        vec![],
    );
    Phrased {
        lines,
        chunk_ids: all,
    }
}
