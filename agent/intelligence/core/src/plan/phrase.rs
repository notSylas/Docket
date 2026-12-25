//! The answer text, built from a verified result and the stored rows. No model writes any of it.

use std::collections::BTreeSet;

use crate::contract::*;
use crate::decimal::Decimal;
use crate::query::Table;

use super::text::{clean, fold};
use super::view::{cell, View};
use super::{Plan, Rank};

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

/// The groups in order with their positions, cut to the positions asked. "Top 3" counts every group that is not beaten by
/// three others; "second highest" is the second different figure. Ties are all listed.
fn ranked(groups: &[GroupResult], rank: Rank) -> Vec<(usize, &GroupResult)> {
    let figure = |g: &GroupResult| Decimal::parse(&g.value).unwrap_or_else(|_| Decimal::zero());
    let mut order: Vec<&GroupResult> = groups.iter().collect();
    order.sort_by(|a, b| {
        let found = figure(a).compare(&figure(b));
        if rank.descending {
            found.reverse()
        } else {
            found
        }
    });
    let ordinal = rank.from > 1;
    let mut position = 0;
    let mut previous: Option<Decimal> = None;
    let mut kept = Vec::new();
    for (i, g) in order.into_iter().enumerate() {
        let value = figure(g);
        if previous.as_ref() != Some(&value) {
            position = if ordinal { position + 1 } else { i + 1 };
        }
        previous = Some(value);
        if (rank.from..=rank.to).contains(&position) {
            kept.push((position, g));
        }
    }
    kept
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
    let columns_read: Vec<String> = {
        let mut seen = BTreeSet::new();
        plan.cells
            .iter()
            .filter(|c| seen.insert(c.column))
            .map(|c| column(c.column))
            .collect()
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
        PercentOfTotal => {
            let exact = Decimal::parse(value).unwrap_or_else(|_| Decimal::zero());
            let short = exact.quantize(2, true);
            let approx = if short == exact { "" } else { " (rounded)" };
            if plan.part.is_empty() {
                for (i, c) in plan.cells.iter().enumerate() {
                    line(
                        format!(
                            "- {} of {}: {}",
                            column(c.column),
                            name(&c.row_id),
                            printed(i)
                        ),
                        of(std::slice::from_ref(&result.lineage[i])),
                    );
                }
                line(
                    format!("The first as a percentage of the second: {short}%{approx}"),
                    all.clone(),
                );
            } else {
                line(
                    format!(
                        "Share of the total {}{where_} ({} of {} rows): {short}%{approx}",
                        column(first),
                        plan.part.len(),
                        plan.cells.len()
                    ),
                    all.clone(),
                );
            }
        }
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
                    of(std::slice::from_ref(&result.lineage[i])),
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
            for (i, c) in plan.cells.iter().enumerate() {
                let held = table
                    .rows
                    .iter()
                    .find(|r| r.row_id == c.row_id)
                    .map_or_else(String::new, |r| clean(cell(r, c.column)));
                let text = if Some(c.column) == plan.label_column {
                    format!("- {}", name(&c.row_id))
                } else {
                    format!("- {}: {} {held}", name(&c.row_id), column(c.column))
                };
                line(text, of(std::slice::from_ref(&result.lineage[i])));
            }
        }
        Count => {
            let rows = if value == "1" { "row" } else { "rows" };
            line(
                format!(
                    "{} {rows}{}.",
                    grouped(value),
                    if where_.is_empty() {
                        " in the table".to_string()
                    } else {
                        where_.clone()
                    }
                ),
                all.clone(),
            )
        }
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
            // a ranked row's only figure is the column itself, not an aggregate of it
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
            if let Some(rank) = plan.rank {
                line(
                    format!(
                        "By {}{where_}, ranked from the {} {}:",
                        column(by),
                        if rank.descending { "highest" } else { "lowest" },
                        column(first)
                    ),
                    all.clone(),
                );
                for (position, g) in ranked(&result.groups, rank) {
                    line(
                        format!("{position}. {}: {}", title(&g.group), shown(g)),
                        of(&g.members),
                    );
                }
            } else if pick == Pick::All {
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
                Sum => "total",
                Average => "average",
                Min => "lowest",
                Max => "highest",
                _ => "result",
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
            let read = plan.cells.len() / columns_read.len().max(1);
            line(
                format!(
                    "The {word} {}{where_} is {}{approx}{holders} ({read} {}).",
                    columns_read.join(" and "),
                    amount(shown, &result.unit),
                    if read == 1 { "row" } else { "rows" }
                ),
                all.clone(),
            );
            if !plan.conditions.is_empty() && plan.cells.len() <= MAX_LISTED {
                for (i, c) in plan.cells.iter().enumerate() {
                    let which = if columns_read.len() > 1 {
                        format!(", {}", column(c.column))
                    } else {
                        String::new()
                    };
                    line(
                        format!("- {}{which}: {}", name(&c.row_id), printed(i)),
                        of(std::slice::from_ref(&result.lineage[i])),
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
