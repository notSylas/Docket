//! The plans that narrow or reshape the selected rows: thresholds, exclusions, grouping, ranking, shares and sums
//! across columns. Each column a plan needs must be named in full, and every condition is stated in the answer.

use std::collections::BTreeSet;

use crate::contract::{Aggregate, Operation, Pick};

use super::candidates::{assemble, Measure, Named, Outcome};
use super::group::Grouping;
use super::intent::Cues;
use super::refine::{self, Share};
use super::text::{clean, fold, same};
use super::threshold::{self, Threshold};
use super::view::{cell, View};
use super::{Cell, Plan, Rank};

#[derive(Clone, Copy)]
pub(super) struct Asked<'a> {
    pub view: &'a View<'a>,
    pub asked: &'a [String],
    pub cues: &'a Cues,
    pub measures: &'a [Measure],
    pub values: &'a [Named],
    pub periods: &'a [Named],
    /// The values the question excludes.
    pub without: &'a [Named],
    pub thresholds: &'a [Threshold],
    pub counted_rows: bool,
}

fn unsupported(why: &str) -> Outcome {
    Outcome::Unsupported(why.into())
}

fn clarify(why: &str) -> Outcome {
    Outcome::Clarify(why.into())
}

impl Asked<'_> {
    fn row(&self, id: &str) -> Option<usize> {
        self.view.table.rows.iter().position(|r| r.row_id == id)
    }

    /// A column named a second time just before the comparison ("revenue by region ... with revenue over 500").
    fn named_again(&self, wanted: &Threshold) -> Option<usize> {
        let mut end = wanted.start;
        while end > 0
            && matches!(
                self.asked[end - 1].as_str(),
                "is" | "was" | "are" | "were" | "of"
            )
        {
            end -= 1;
        }
        let beside: Vec<usize> = self
            .measures
            .iter()
            .map(|m| m.column)
            .filter(|&c| {
                let name = &self.view.columns[c].name;
                !name.is_empty()
                    && end >= name.len()
                    && name
                        .iter()
                        .zip(&self.asked[end - name.len()..end])
                        .all(|(a, b)| same(a, b))
            })
            .collect();
        match beside[..] {
            [one] => Some(one),
            _ => None,
        }
    }

    /// The column each comparison follows ("price is over 5") or precedes ("over 30 daily units").
    fn threshold_columns(&self) -> Result<Vec<usize>, Outcome> {
        let linking = |w: &String| {
            matches!(
                w.as_str(),
                "is" | "was" | "are" | "were" | "of" | "value" | "figure"
            )
        };
        let ends = |m: &Measure| m.matched.iter().next_back().map_or(0, |l| l + 1);
        let mut found: Vec<usize> = Vec::new();
        for (i, wanted) in self.thresholds.iter().enumerate() {
            let beside = self
                .measures
                .iter()
                .find(|m| {
                    ends(m) <= wanted.start && self.asked[ends(m)..wanted.start].iter().all(linking)
                })
                .or_else(|| self.measures.iter().find(|m| m.at == wanted.end))
                .map(|m| m.column)
                .or_else(|| self.named_again(wanted));
            // "over 100 and under 500": the second comparison is of the same column
            let carried = || {
                let previous = &self.thresholds[i.checked_sub(1)?];
                let gap = previous.end.min(wanted.start)..wanted.start;
                self.asked[gap]
                    .iter()
                    .all(|w| matches!(w.as_str(), "and" | "but") || linking(w))
                    .then(|| found[i - 1])
            };
            let Some(column) = beside.or_else(carried) else {
                return Err(clarify("say which column the threshold applies to"));
            };
            found.push(column);
        }
        Ok(found)
    }

    /// The rows the question selects, without printed totals, as a plan over `column`: named values and periods, less
    /// the excluded values, less the rows that fail a comparison.
    fn selection(&self, column: usize, against: &[usize]) -> Result<Plan, Outcome> {
        let view = self.view;
        let mut plan = assemble(
            view,
            Operation::Sum,
            &Cues::default(),
            &[column],
            self.values,
            self.periods,
        )?;
        let mut rows: Vec<usize> = plan
            .cells
            .iter()
            .filter_map(|c| self.row(&c.row_id))
            .collect();
        if !self.without.is_empty() {
            let mut columns = BTreeSet::new();
            for named in self.without {
                columns.insert(named.column);
                rows.retain(|r| !named.rows.contains(r));
            }
            for column in columns {
                let said: Vec<String> = self
                    .without
                    .iter()
                    .filter(|n| n.column == column)
                    .map(|n| clean(&n.said))
                    .collect();
                plan.conditions.push(format!(
                    "{} is not {}",
                    clean(&view.table.info.columns[column]),
                    said.join(" or ")
                ));
            }
        }
        for (wanted, &beside) in self.thresholds.iter().zip(against) {
            rows = threshold::filter(view, beside, &rows, wanted).map_err(Outcome::Clarify)?;
            plan.conditions.push(format!(
                "{} {} {}",
                clean(&view.table.info.columns[beside]),
                wanted.sign.said(),
                wanted.said
            ));
        }
        if rows.is_empty() {
            return Err(clarify("no row meets those conditions"));
        }
        if !self.without.is_empty() || !self.thresholds.is_empty() {
            plan.periods.clear();
        }
        plan.cells = rows
            .into_iter()
            .map(|r| Cell {
                row_id: view.table.rows[r].row_id.clone(),
                column,
            })
            .collect();
        Ok(plan)
    }

    fn full(&self) -> Result<Vec<usize>, Outcome> {
        if self.measures.iter().any(|m| !m.full) {
            return Err(clarify("name the column in full"));
        }
        Ok(self.measures.iter().map(|m| m.column).collect())
    }

    /// Thresholds, exclusions and grouping, alone or together.
    pub fn conditioned(
        &self,
        grouping: Option<Result<(Grouping, Vec<usize>), &'static str>>,
    ) -> Result<Plan, Outcome> {
        use Operation::*;
        let cues = self.cues;
        let grouping = match grouping {
            Some(Ok((g, _))) => Some(g),
            Some(Err(why)) => return Err(clarify(why)),
            None => None,
        };
        let columns = self.full()?;
        let against = self.threshold_columns()?;
        // the columns that are only compared against, and the one that is calculated
        let others: Vec<usize> = columns
            .iter()
            .copied()
            .filter(|c| !against.contains(c))
            .collect();
        let fallback = against.first().copied();
        if let Some(g) = grouping {
            let column = match others[..] {
                [one] => one,
                [] => match fallback {
                    Some(one) if g.aggregate != Aggregate::Count => one,
                    _ if g.aggregate == Aggregate::Count => fallback.unwrap_or(g.column),
                    _ => return Err(clarify("name the column to calculate per group")),
                },
                _ => return Err(unsupported("one column at a time can be calculated")),
            };
            // every selected row, then regrouped
            let mut plan = self.selection(column, &against)?;
            plan.operation = Group;
            plan.grouping = Some((g.column, g.aggregate, g.pick));
            return Ok(plan);
        }
        if cues.difference || cues.change || cues.percent || cues.compare {
            return Err(unsupported(
                "a comparison under a condition is not supported",
            ));
        }
        let calculating = cues.sum || cues.average || cues.max || cues.min;
        let counting = self.counted_rows || (cues.count && !calculating && others.is_empty());
        let listing = !calculating
            && !counting
            && others.is_empty()
            && self
                .asked
                .iter()
                .any(|w| matches!(w.as_str(), "which" | "list" | "show"));
        let operation = if counting || listing {
            if !others.is_empty() || calculating {
                return Err(unsupported("counting and calculating at once"));
            }
            Count
        } else {
            cues.operation(true).map_err(unsupported)?
        };
        let column = match others[..] {
            [] => match fallback {
                Some(one) => one,
                None if operation == Count => self.view.label.unwrap_or(0),
                None => return Err(clarify("name the column to calculate")),
            },
            [one] => one,
            _ => return Err(unsupported("one column at a time can be calculated")),
        };
        let mut plan = self.selection(column, &against)?;
        if operation == Lookup && plan.cells.len() != 1 {
            return Err(clarify(
                "several rows match; say which one, or ask for a total",
            ));
        }
        plan.operation = operation;
        plan.listed = listing;
        Ok(plan)
    }

    /// "top 3 shops by revenue", "second highest total by region".
    pub fn ranked(&self, rank: Rank) -> Result<Plan, Outcome> {
        let view = self.view;
        let columns = self.full()?;
        let against = self.threshold_columns()?;
        let others: Vec<usize> = columns
            .iter()
            .copied()
            .filter(|c| !against.contains(c))
            .collect();
        let column = match others[..] {
            [one] => one,
            [] if against.len() == 1 => against[0],
            _ => return Err(clarify("name the one column to rank by")),
        };
        if self.cues.difference || self.cues.change || self.cues.compare || self.cues.percent {
            return Err(unsupported(
                "ranking a change or comparison is not supported",
            ));
        }
        let Some(by) = refine::ranked_column(view, self.asked) else {
            return Err(clarify("say what should be ranked"));
        };
        let mut plan = self.selection(column, &against)?;
        let mut seen = BTreeSet::new();
        let repeated = !plan.cells.iter().all(|c| {
            self.row(&c.row_id)
                .is_some_and(|r| seen.insert(fold(cell(&view.table.rows[r], by))))
        });
        // one row per name is the figure itself; several are only added when the question says so
        let aggregate = match (repeated, self.cues.sum, self.cues.average) {
            (false, _, _) => Aggregate::Max,
            (true, true, false) => Aggregate::Sum,
            (true, false, true) => Aggregate::Average,
            _ => {
                return Err(clarify(
                    "several rows share a name; say whether to rank totals or averages",
                ))
            }
        };
        if seen.len() < rank.from {
            return Err(clarify("there are not that many to rank"));
        }
        plan.operation = Operation::Group;
        plan.grouping = Some((by, aggregate, Pick::All));
        plan.rank = Some(rank);
        Ok(plan)
    }

    /// Several figure columns added into one total.
    pub fn added_columns(&self) -> Result<Plan, Outcome> {
        let columns = self.full()?;
        if self.cues.average || self.cues.max || self.cues.min || self.cues.difference {
            return Err(unsupported("only a sum is taken across columns"));
        }
        let totals = |c: &usize| {
            self.view.columns[*c]
                .name
                .iter()
                .any(|w| w == "total" || w == "subtotal")
        };
        if columns.iter().any(totals) {
            return Err(unsupported(
                "a total column cannot be added to the columns it may include",
            ));
        }
        let mut plan = self.selection(columns[0], &[])?;
        // a printed total row in any of the columns is left out of all of them
        if self.values.is_empty() && self.periods.is_empty() {
            let view = self.view;
            plan.cells.retain(|c| {
                self.row(&c.row_id).is_some_and(|r| {
                    !columns
                        .iter()
                        .any(|&col| view.is_total(&view.table.rows[r], col))
                })
            });
        }
        let rows = std::mem::take(&mut plan.cells);
        plan.cells = columns
            .iter()
            .flat_map(|&column| {
                rows.iter().map(move |c| Cell {
                    row_id: c.row_id.clone(),
                    column,
                })
            })
            .collect();
        plan.periods.clear();
        Ok(plan)
    }

    /// A share of a total, or one column of a row as a percentage of another.
    pub fn share(&self, share: Share) -> Result<Plan, Outcome> {
        let columns = self.full()?;
        if self.cues.average || self.cues.max || self.cues.min || self.cues.difference {
            return Err(unsupported("a share of this kind is not supported"));
        }
        if !self.without.is_empty() && !self.thresholds.is_empty() {
            return Err(unsupported(
                "a share under two kinds of condition is not supported",
            ));
        }
        if share == Share::OfColumn {
            let [first, second] = columns[..] else {
                return Err(clarify(
                    "name the two columns: one as a percentage of the other",
                ));
            };
            if !self.thresholds.is_empty() || !self.without.is_empty() {
                return Err(unsupported("a share under a condition is not supported"));
            }
            let mut plan = self.selection(first, &[])?;
            if plan.cells.len() != 1 || (self.values.is_empty() && self.periods.is_empty()) {
                return Err(clarify("say which one row is meant"));
            }
            let row_id = plan.cells[0].row_id.clone();
            plan.cells.push(Cell {
                row_id,
                column: second,
            });
            plan.operation = Operation::PercentOfTotal;
            plan.periods.clear();
            return Ok(plan);
        }
        let against = self.threshold_columns()?;
        let others: Vec<usize> = columns
            .iter()
            .copied()
            .filter(|c| !against.contains(c))
            .collect();
        let column = match others[..] {
            [one] => one,
            [] if against.len() == 1 => against[0],
            _ => return Err(clarify("name the one column whose total is shared")),
        };
        let named: BTreeSet<usize> = self
            .values
            .iter()
            .chain(self.periods)
            .map(|n| n.column)
            .collect();
        // "what share of North's total was Alder" is a share of a part, which is not what this computes
        if named.len() > 1
            || (!named.is_empty() && !(self.without.is_empty() && against.is_empty()))
        {
            return Err(unsupported(
                "a share within a part of the table is not supported",
            ));
        }
        if named.is_empty() && self.without.is_empty() && against.is_empty() {
            return Err(clarify("say whose share is wanted"));
        }
        let part = self.selection(column, &against)?;
        let whole = Asked {
            values: &[],
            periods: &[],
            without: &[],
            thresholds: &[],
            ..*self
        }
        .selection(column, &[])?;
        let mut plan = whole;
        plan.part = part.cells.iter().map(|c| c.row_id.clone()).collect();
        if !plan
            .part
            .iter()
            .all(|id| plan.cells.iter().any(|c| &c.row_id == id))
        {
            return Err(unsupported("the part is not within the rows of the total"));
        }
        plan.conditions = part.conditions;
        plan.operation = Operation::PercentOfTotal;
        Ok(plan)
    }
}
