//! "total units by region", "which region has the highest total sales": which column groups the rows, and whether one
//! group is picked. The arithmetic per group is `execute`'s.

use std::collections::BTreeSet;

use crate::contract::{Aggregate, Pick};

use super::intent::Cues;
use super::text::{fold, same};
use super::view::{cell, Kind, View};

#[derive(Debug, Clone, Copy)]
pub struct Grouping {
    pub column: usize,
    pub aggregate: Aggregate,
    pub pick: Pick,
}

/// The column the question groups by, with the positions of the words that say so.
fn grouped_column(view: &View, asked: &[String], cues: &Cues) -> Option<(usize, Vec<usize>)> {
    let names = |column: usize, word: &str| {
        let c = &view.columns[column];
        matches!(c.kind, Kind::Label | Kind::Period) && c.name.iter().any(|w| same(w, word))
    };
    let columns = 0..view.columns.len();
    for at in 1..asked.len() {
        if !matches!(asked[at - 1].as_str(), "by" | "per" | "each" | "every") {
            continue;
        }
        if let Some(column) = columns.clone().find(|&c| names(c, &asked[at])) {
            return Some((column, vec![at - 1, at]));
        }
    }
    // "which region has the highest total": a group only when a total is asked for and regions repeat. Without a total,
    // the largest single row is as good a reading, so it is not decided here
    if !(cues.sum || cues.average || cues.count) {
        return None;
    }
    for at in 1..asked.len() {
        if !matches!(asked[at - 1].as_str(), "which" | "what") {
            continue;
        }
        if let Some(column) = columns
            .clone()
            .find(|&c| names(c, &asked[at]) && repeats(view, c))
        {
            return Some((column, vec![at]));
        }
    }
    None
}

fn repeats(view: &View, column: usize) -> bool {
    let mut seen = BTreeSet::new();
    !view
        .table
        .rows
        .iter()
        .filter(|r| !view.total_label(r))
        .all(|r| seen.insert(fold(cell(r, column))))
}

/// `None` when nothing groups. `Some(Err)` when the question groups but does not say what to do per group.
/// `counts_rows` says the question counts the rows themselves ("how many orders").
pub fn find(
    view: &View,
    asked: &[String],
    cues: &Cues,
    measured: bool,
    counts_rows: bool,
) -> Option<Result<(Grouping, Vec<usize>), &'static str>> {
    let (column, mut words) = grouped_column(view, asked, cues)?;
    words.extend((0..asked.len()).filter(|&i| {
        matches!(
            asked[i].as_str(),
            "breakdown" | "grouped" | "each" | "every"
        )
    }));
    if cues.difference || cues.change || cues.percent || cues.compare {
        return Some(Err(
            "a change or comparison between groups is not supported",
        ));
    }
    let pick = match (cues.max, cues.min) {
        (true, false) => Pick::Max,
        (false, true) => Pick::Min,
        (false, false) => Pick::All,
        (true, true) => return Some(Err("ask for the highest or the lowest, not both")),
    };
    let aggregate = if cues.average && !cues.sum {
        Aggregate::Average
    } else if cues.average {
        return Some(Err(
            "the question asks for more than one calculation at once",
        ));
    } else if counts_rows || (cues.count && !measured) {
        Aggregate::Count
    } else if cues.sum || cues.count || pick == Pick::All {
        Aggregate::Sum
    } else {
        return Some(Err(
            "say whether you mean the total or the average per group",
        ));
    };
    Some(Ok((
        Grouping {
            column,
            aggregate,
            pick,
        },
        words,
    )))
}
