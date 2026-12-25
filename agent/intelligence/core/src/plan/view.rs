//! One stored table as the planner reads it: which columns name rows, which hold periods, figures or a unit, and which
//! rows are printed totals.

use crate::contract::Unit;
use crate::decimal::Decimal;
use crate::query::{Row, Table};
use std::collections::BTreeSet;

use super::period::{self, Period};
use super::text::{fold, words};
use super::value::{self, Amount, HeadingUnit};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Label,
    Period,
    Figure,
    /// Names the currency or unit of its row.
    Unit,
}

#[derive(Debug)]
pub struct Column {
    pub kind: Kind,
    pub unit: HeadingUnit,
    /// The heading's words without its unit words.
    pub name: Vec<String>,
    /// A figure column headed by a period ("2024", "Q2 2025").
    pub headed: Option<Period>,
}

pub struct View<'a> {
    pub table: &'a Table,
    pub columns: Vec<Column>,
    /// The first column that names rows.
    pub label: Option<usize>,
}

const UNIT_COLUMNS: [&str; 8] = [
    "currency",
    "ccy",
    "curr",
    "currency code",
    "unit",
    "units",
    "uom",
    "unit of measure",
];
/// A heading that may name the currency or unit of its row (when its cells are not numbers).
pub fn is_unit_column(title: &str) -> bool {
    UNIT_COLUMNS.contains(&fold(title).as_str())
}

const IDENTIFIERS: [&str; 6] = ["id", "code", "number", "no", "ref", "zip"];

pub fn cell(row: &Row, column: usize) -> &str {
    row.cells.get(column).map_or("", String::as_str)
}

impl<'a> View<'a> {
    pub fn new(table: &'a Table) -> Self {
        let mut columns: Vec<Column> = table
            .info
            .columns
            .iter()
            .enumerate()
            .map(|(index, title)| classify(table, index, title))
            .collect();
        if !columns.iter().any(|c| c.kind == Kind::Label) {
            for (index, column) in columns.iter_mut().enumerate() {
                if column.kind == Kind::Unit && names_business_units(table, index) {
                    column.kind = Kind::Label;
                }
            }
        }
        let label = columns
            .iter()
            .position(|c| c.kind == Kind::Label)
            .or_else(|| columns.iter().position(|c| c.kind == Kind::Period));
        View {
            table,
            columns,
            label,
        }
    }

    /// Why nothing may be computed from this table by this build. Comma-separated files and plain spreadsheets are read
    /// from their printed cells; every other format only as the library read it from the file.
    pub fn unreadable(&self) -> Option<String> {
        let name = self.table.info.source_name.to_lowercase();
        let plain = name.ends_with(".xlsx") && self.table.plain_spreadsheet;
        match &self.table.file {
            Some(file) if file.refused.is_some() => return file.refused.clone(),
            Some(file) if file.cells.len() != self.table.rows.len() => {
                return Some("the file was not read for every row of the table".into())
            }
            Some(_) => {}
            None if name.ends_with(".csv") || plain => {}
            None => {
                return Some(
                    "calculations over this file type are not yet supported natively".into(),
                )
            }
        }
        let unnamed = self
            .table
            .info
            .columns
            .iter()
            .enumerate()
            .filter(|(i, c)| c.trim().is_empty() || **c == format!("Column {}", i + 1))
            .count();
        (unnamed * 2 > self.columns.len()).then(|| "the column headings are not known".into())
    }

    pub fn period(&self, row: &Row, column: usize) -> Option<Period> {
        let years = self.columns[column]
            .name
            .iter()
            .any(|w| w == "year" || w == "fy");
        period::whole(&words(cell(row, column)), years)
    }

    /// The period of one operand: its column's heading, else the row's period column (with the row's year column).
    pub fn operand_period(&self, row: &Row, column: usize) -> Option<Period> {
        if let Some(headed) = self.columns[column].headed {
            return Some(headed);
        }
        let mut year = None;
        let mut found = None;
        for (i, c) in self.columns.iter().enumerate() {
            match self.period(row, i).filter(|_| c.kind == Kind::Period) {
                Some(p) if p.part == period::Part::Year => year = p.year,
                Some(p) => found = Some(p),
                None => {}
            }
        }
        match (found, year) {
            (Some(p), y) => Some(Period {
                year: p.year.or(y),
                part: p.part,
            }),
            (None, Some(y)) => Some(Period {
                year: Some(y),
                part: period::Part::Year,
            }),
            (None, None) => None,
        }
    }

    /// The cell as the library read it from the file, when it did.
    fn stated(&self, row: &Row, column: usize) -> Option<Result<(String, Unit), String>> {
        let file = self.table.file.as_ref()?;
        let at = self.table.rows.iter().position(|r| std::ptr::eq(r, row));
        Some(
            at.and_then(|at| file.cells.get(at)?.get(column).cloned())
                .unwrap_or_else(|| Err("a figure was not read from the file".into())),
        )
    }

    pub fn amount(&self, row: &Row, column: usize) -> Result<Amount, String> {
        if let Some(stated) = self.stated(row, column) {
            return stated.map(|(number, unit)| Amount {
                number,
                currency: None,
                percent: unit.percent,
            });
        }
        let text = cell(row, column);
        let title = &self.table.info.columns[column];
        if value::is_missing(text) {
            return Err(format!(
                "{title} has no value in one of the rows; it is not treated as zero"
            ));
        }
        // "1,25" in the same column says the comma is a decimal mark, so "1,250" could be read two ways
        let comma_decimal = text.contains(',')
            && self.table.rows.iter().any(|r| {
                let other = cell(r, column).trim();
                other.rsplit_once(',').is_some_and(|(_, tail)| {
                    (1..=2).contains(&tail.len()) && tail.bytes().all(|b| b.is_ascii_digit())
                })
            });
        value::amount(text)
            .filter(|_| !comma_decimal)
            .ok_or_else(|| {
                format!("{title} holds {text:?}, which is not a number that can be read one way")
            })
    }

    pub fn unit(&self, row: &Row, column: usize) -> Result<Unit, String> {
        if let Some(stated) = self.stated(row, column) {
            return stated.map(|(_, unit)| unit);
        }
        let qualifiers: Vec<(&str, &str)> = self
            .columns
            .iter()
            .enumerate()
            .filter(|(_, c)| c.kind == Kind::Unit)
            .map(|(i, _)| (self.table.info.columns[i].as_str(), cell(row, i)))
            .collect();
        value::unit_of(
            &self.columns[column].unit,
            &self.amount(row, column)?,
            &qualifiers,
        )
    }

    /// The words that name a row: everything that is not a figure or a unit.
    pub fn row_name(&self, row: &Row) -> String {
        let parts: Vec<&str> = self
            .columns
            .iter()
            .enumerate()
            .filter(|(_, c)| matches!(c.kind, Kind::Label | Kind::Period))
            .map(|(i, _)| cell(row, i).trim())
            .filter(|t| !t.is_empty())
            .collect();
        if parts.is_empty() {
            "a row".to_string()
        } else {
            parts.join(", ")
        }
    }

    /// Printed total or subtotal lines: by their label, or because the figure in `column` equals the sum of all the others.
    pub fn is_total(&self, row: &Row, column: usize) -> bool {
        self.total_label(row) || self.sum_of_others(row, column)
    }

    pub fn total_label(&self, row: &Row) -> bool {
        let marked = |f: &crate::query::FileReading| f.total_rows.contains(&row.row_id);
        if self.table.file.as_ref().is_some_and(marked) {
            return true;
        }
        self.columns
            .iter()
            .enumerate()
            .filter(|(_, c)| matches!(c.kind, Kind::Label | Kind::Period))
            .any(|(i, _)| total_words(&words(cell(row, i))))
    }

    fn sum_of_others(&self, row: &Row, column: usize) -> bool {
        let number =
            |r: &Row| value::amount(cell(r, column)).and_then(|a| Decimal::parse(&a.number).ok());
        let Some(mine) = number(row) else {
            return false;
        };
        let others: Vec<Decimal> = self
            .table
            .rows
            .iter()
            .filter(|r| r.row_id != row.row_id)
            .filter_map(number)
            .collect();
        if others.len() < 3 || others.iter().all(Decimal::is_zero) {
            return false;
        }
        let Ok(total) = others.iter().try_fold(Decimal::zero(), |t, v| t.add(v, 60)) else {
            return false;
        };
        let places = others.iter().map(Decimal::places).max().unwrap_or(0);
        // whole numbers must add up exactly; rounded ones may be out by half a unit of the last place per row
        let allowed = if places == 0 {
            Decimal::zero()
        } else {
            Decimal::from_u64(others.len() as u64 * 5).scaleb(-i64::from(places) - 1)
        };
        total
            .sub(&mine, 60)
            .is_ok_and(|d| d.abs().compare(&allowed) != std::cmp::Ordering::Greater)
    }
}

/// A heading's words as a period reads them: "FY 2024" heads the year 2024.
pub fn period_words(title: &str) -> Vec<String> {
    words(title).into_iter().filter(|w| w != "fy").collect()
}

fn total_words(label: &[String]) -> bool {
    let is = |i: usize, w: &str| label.get(i).is_some_and(|l| l == w);
    let any = |w: &str| label.iter().any(|l| l == w);
    matches!(
        label.first().map(String::as_str),
        Some(
            "total"
                | "totals"
                | "subtotal"
                | "subtotals"
                | "overall"
                | "combined"
                | "sum"
                | "all"
                | "average"
        )
    ) || is(0, "grand")
        || is(0, "sub") && (is(1, "total") || is(1, "totals"))
        || any("total") && (any("year") || any("annual"))
        || (is(0, "full") || is(0, "whole")) && is(1, "year")
        || label
            .last()
            .is_some_and(|l| l == "total" || l == "subtotal")
}

/// "Unit" as a part of an organisation: the only text column, a different name on every row, and none of them a unit of
/// measure, currency or scale.
fn names_business_units(table: &Table, index: usize) -> bool {
    let mut seen = BTreeSet::new();
    fold(&table.info.columns[index]) == "unit"
        && table.rows.iter().all(|r| {
            let text = cell(r, index).trim();
            let (unit, _) = value::heading(text);
            !value::is_missing(text)
                && value::currency_word(&text.to_lowercase()).is_none()
                && unit.currencies.is_empty()
                && unit.measures.is_empty()
                && unit.scales.is_empty()
                && seen.insert(fold(text))
        })
}

fn classify(table: &Table, index: usize, title: &str) -> Column {
    let (unit, name) = value::heading(title);
    // a total line under a column of months does not make it a column of names
    let filled: Vec<&str> = table
        .rows
        .iter()
        .filter(|r| !r.cells.iter().any(|c| total_words(&words(c))))
        .map(|r| cell(r, index).trim())
        .filter(|t| !value::is_missing(t))
        .collect();
    let years = name.iter().any(|w| w == "year" || w == "fy");
    let periods = filled
        .iter()
        .filter(|t| period::whole(&words(t), years).is_some())
        .count();
    let numbers = filled.iter().filter(|t| value::amount(t).is_some()).count();
    let identifier = name
        .last()
        .is_some_and(|w| IDENTIFIERS.contains(&w.as_str()));
    let kind = if !filled.is_empty() && periods == filled.len() {
        Kind::Period
    } else if UNIT_COLUMNS.contains(&fold(title).as_str()) && numbers == 0 {
        Kind::Unit
    } else if numbers * 2 >= filled.len().max(1) && !identifier {
        Kind::Figure
    } else {
        Kind::Label
    };
    let headed = period::whole(&period_words(title), true).filter(|_| kind == Kind::Figure);
    Column {
        kind,
        unit,
        name,
        headed,
    }
}
