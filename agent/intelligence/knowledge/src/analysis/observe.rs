//! What can be computed from one stored table: extremes, changes over ordered periods, gaps and conflicts. Every figure
//! is a stored cell computed with exact decimals; nothing infers a cause or fills a missing value.

use std::cmp::Ordering;
use std::collections::{HashMap, HashSet};

use docket_core::decimal::Decimal;
use docket_core::plan::amount;
use fancy_regex::Regex;
use serde_json::{json, Value};

use crate::pyfmt::casefold;
use crate::tables::text;

/// Python's default decimal context.
const PRECISION: u32 = 28;
const UNUSUAL_MIN_ROWS: usize = 6;

const PERIOD: &str = r"(?i)^(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?:[ -]\d{2,4})?|q[1-4](?:[ -]?\d{2,4})?|(?:19|20)\d\d(?:-\d\d){0,2}|week \d+)$";
const COSTLIKE: &str = r"(?i)\b(cost|costs|expense|expenses|spend|spending)\b";
const REVENUELIKE: &str = r"(?i)\b(revenue|sales|income|takings)\b";

/// What one document yields, in the worker's shape.
#[derive(Default)]
pub(super) struct Found {
    pub items: Vec<Value>,
    pub sentences: Vec<Value>,
    pub possible: Vec<String>,
}

pub(super) fn pattern(source: &str) -> Regex {
    Regex::new(source).expect("a fixed pattern")
}

/// The cell's whole original value as text.
pub(super) fn cell_text(cell: &Value) -> String {
    text(cell.get("joined_value").unwrap_or(&cell["value"]))
}

/// The value without trailing zeros.
fn show(value: &Decimal) -> String {
    let mut shown = value
        .mul(&Decimal::from_u64(1), PRECISION)
        .unwrap_or_else(|_| value.clone())
        .to_string();
    if shown.contains('.') {
        shown.truncate(shown.trim_end_matches('0').trim_end_matches('.').len());
    }
    if shown == "-0" {
        return "0".into();
    }
    shown
}

fn minus(a: &Decimal, b: &Decimal) -> Option<Decimal> {
    a.sub(b, PRECISION).ok()
}

fn percent(change: &Decimal, base: &Decimal) -> Option<String> {
    let value = change
        .div(&base.abs(), PRECISION)
        .and_then(|v| v.mul(&Decimal::from_u64(100), PRECISION))
        .ok()?;
    Some(format!("{}%", show(&value.quantize(2, true))))
}

fn signed(change: &Decimal) -> String {
    let plus = if change.compare(&Decimal::zero()) == Ordering::Greater {
        "+"
    } else {
        ""
    };
    format!("{plus}{}", show(change))
}

fn ratio(change: &Decimal, base: &Decimal) -> String {
    match percent(change, base) {
        Some(p) if !base.is_zero() => format!(", {p}"),
        _ => String::new(),
    }
}

fn strings(value: &Value) -> Vec<&str> {
    value
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .collect()
}

/// One numeric column: its name and the value of each row that has one.
struct Numeric {
    name: String,
    values: Vec<Option<Decimal>>,
}

impl Numeric {
    fn at(&self, row: usize) -> Option<&Decimal> {
        self.values[row].as_ref()
    }

    fn present(&self) -> Vec<(usize, &Decimal)> {
        self.values
            .iter()
            .enumerate()
            .filter_map(|(i, v)| v.as_ref().map(|v| (i, v)))
            .collect()
    }
}

pub(super) fn table(table: &Value, found: &mut Found) {
    let empty = Vec::new();
    let columns = table["columns"].as_array().unwrap_or(&empty);
    let rows = table["rows"].as_array().unwrap_or(&empty);
    if columns.len() < 2 || rows.is_empty() {
        return;
    }
    let by_row: Vec<HashMap<String, &Value>> = rows
        .iter()
        .map(|r| {
            r["cells"]
                .as_array()
                .into_iter()
                .flatten()
                .map(|c| (text(&c["column_id"]), c))
                .collect()
        })
        .collect();
    let raw = |column: &Value| -> Vec<String> {
        let id = text(&column["id"]);
        by_row
            .iter()
            .map(|r| r.get(&id).map_or_else(String::new, |c| cell_text(c)))
            .map(|t| t.trim().to_string())
            .collect()
    };
    let label_name = text(&columns[0]["name"]);
    let labels = raw(&columns[0]);
    let period = pattern(PERIOD);
    let ordered = rows.len() > 1
        && labels
            .iter()
            .filter(|l| !l.is_empty())
            .all(|l| period.is_match(l).unwrap_or(false));
    let headings = strings(&table["header_passages"]);
    let label = |i: usize| labels[i].as_str();

    let add =
        |found: &mut Found, kind: &str, said: String, indexes: &[usize], values: &[&Decimal]| {
            let mut seen = HashSet::new();
            let cited: Vec<&str> = indexes
                .iter()
                .flat_map(|i| strings(&rows[*i]["passages"]))
                .chain(headings.iter().copied())
                .filter(|p| seen.insert(*p))
                .collect();
            let values: Vec<String> = values.iter().map(|v| show(v)).collect();
            found
                .items
                .push(json!({"kind": kind, "text": said, "chunk_ids": cited, "values": values}));
        };

    let mut numeric: Vec<Numeric> = Vec::new();
    for column in &columns[1..] {
        let cells = raw(column);
        let values: Vec<Option<Decimal>> = cells
            .iter()
            .map(|t| {
                (!t.is_empty())
                    .then(|| amount(t))
                    .flatten()
                    .and_then(|a| Decimal::parse(&a.number).ok())
            })
            .collect();
        let filled = cells.iter().filter(|t| !t.is_empty()).count();
        let parsed = values.iter().flatten().count();
        if filled == 0 || parsed < (filled * 8 / 10).max(2) {
            continue;
        }
        numeric.push(Numeric {
            name: text(&column["name"]),
            values,
        });
        let column = numeric.last().expect("just pushed");
        let name = &column.name;
        let missing: Vec<usize> = (0..rows.len())
            .filter(|i| column.at(*i).is_none())
            .collect();
        if !missing.is_empty() {
            let named: Vec<String> = missing
                .iter()
                .map(|&i| match label(i) {
                    "" => format!("row {}", i + 1),
                    l => l.to_string(),
                })
                .collect();
            let said = format!("{name} has no usable value for {}.", named.join(", "));
            add(found, "missing", said, &missing, &[]);
        }
        let present = column.present();
        if present.len() < 2 {
            continue;
        }
        let (mut high, mut low) = (present[0], present[0]);
        for &entry in &present[1..] {
            if entry.1.compare(high.1) == Ordering::Greater {
                high = entry;
            }
            if entry.1.compare(low.1) == Ordering::Less {
                low = entry;
            }
        }
        if high.1 != low.1 {
            let said = format!(
                "{name} was highest for {} ({}) and lowest for {} ({}).",
                label(high.0),
                show(high.1),
                label(low.0),
                show(low.1)
            );
            add(found, "extremes", said, &[high.0, low.0], &[high.1, low.1]);
        }
        if !ordered {
            continue;
        }
        let (first, last, before) = (
            present[0],
            present[present.len() - 1],
            present[present.len() - 2],
        );
        let Some(change) = minus(last.1, first.1) else {
            continue;
        };
        let word = match change.compare(&Decimal::zero()) {
            Ordering::Greater => "rose",
            Ordering::Less => "fell",
            Ordering::Equal => "was unchanged",
        };
        let all = |way: Ordering| present.windows(2).all(|w| w[1].1.compare(w[0].1) == way);
        let steady = present.len() > 2 && (all(Ordering::Greater) || all(Ordering::Less));
        let said = format!(
            "{name} {word} from {} in {} to {} in {} ({}{}){}.",
            show(first.1),
            label(first.0),
            show(last.1),
            label(last.0),
            signed(&change),
            ratio(&change, first.1),
            if steady {
                ", moving the same way every period"
            } else {
                ""
            }
        );
        add(
            found,
            "trend",
            said,
            &[first.0, last.0],
            &[first.1, last.1, &change],
        );
        if present.len() > 2 {
            if let Some(step) = minus(last.1, before.1) {
                let said = format!(
                    "{name} changed by {}{} from {} to {}.",
                    signed(&step),
                    ratio(&step, before.1),
                    label(before.0),
                    label(last.0)
                );
                add(
                    found,
                    "latest_change",
                    said,
                    &[before.0, last.0],
                    &[before.1, last.1, &step],
                );
            }
        }
        if present.len() >= UNUSUAL_MIN_ROWS {
            let mut sorted: Vec<&Decimal> = present.iter().map(|e| e.1).collect();
            sorted.sort_by(|a, b| a.compare(b));
            let middle = sorted[sorted.len() / 2];
            let mut distances: Vec<Decimal> = sorted
                .iter()
                .filter_map(|v| minus(v, middle).map(|d| d.abs()))
                .collect();
            distances.sort_by(|a, b| a.compare(b));
            let spread = distances.get(distances.len() / 2);
            if let Some(limit) = spread
                .filter(|s| !s.is_zero())
                .and_then(|s| s.mul(&Decimal::from_u64(4), PRECISION).ok())
            {
                for &(i, value) in &present {
                    let far = minus(value, middle)
                        .is_some_and(|d| d.abs().compare(&limit) == Ordering::Greater);
                    if far {
                        let said = format!(
                            "{name} for {} ({}) is far from the typical value ({}).",
                            label(i),
                            show(value),
                            show(middle)
                        );
                        add(found, "unusual", said, &[i], &[value, middle]);
                    }
                }
            }
        }
        found
            .possible
            .push(format!("how {name} changes by {label_name}"));
    }

    let mut repeated: HashMap<String, usize> = HashMap::new();
    for i in 0..rows.len() {
        let j = *repeated.entry(casefold(label(i))).or_insert(i);
        if label(i).is_empty() || j == i {
            continue;
        }
        for column in &numeric {
            if let (Some(now), Some(then)) = (column.at(i), column.at(j)) {
                if now != then {
                    let said = format!(
                        "{} appears twice with different {}: {} and {}.",
                        label(i),
                        column.name,
                        show(then),
                        show(now)
                    );
                    add(found, "conflict", said, &[j, i], &[then, now]);
                }
            }
        }
    }

    let like = |source: &str| {
        let wanted = pattern(source);
        numeric
            .iter()
            .find(|c| wanted.is_match(&c.name).unwrap_or(false))
    };
    if let (Some(revenue), Some(cost), true) = (like(REVENUELIKE), like(COSTLIKE), ordered) {
        let both: Vec<usize> = (0..rows.len())
            .filter(|i| revenue.at(*i).is_some() && cost.at(*i).is_some())
            .collect();
        if both.len() >= 2 {
            let (first, last) = (both[0], both[both.len() - 1]);
            let value = |c: &Numeric, i: usize| c.at(i).cloned().unwrap_or_else(Decimal::zero);
            let (r0, r1) = (value(revenue, first), value(revenue, last));
            let (c0, c1) = (value(cost, first), value(cost, last));
            if let (Some(g0), Some(g1)) = (minus(&r0, &c0), minus(&r1, &c1)) {
                let said = format!(
                    "{} less {} was {} in {} and {} in {}. That is only the difference between these two columns; the file does not say it is profit.",
                    revenue.name, cost.name, show(&g0), label(first), show(&g1), label(last)
                );
                add(found, "relation", said, &[first, last], &[&g0, &g1]);
            }
            if !r0.is_zero() && !c0.is_zero() {
                let a = minus(&r1, &r0).and_then(|d| percent(&d, &r0));
                let b = minus(&c1, &c0).and_then(|d| percent(&d, &c0));
                if let (Some(a), Some(b)) = (a, b) {
                    let said = format!(
                        "Between {} and {}, {} changed by {a} and {} by {b}.",
                        label(first),
                        label(last),
                        revenue.name,
                        cost.name
                    );
                    add(found, "relation", said, &[first, last], &[]);
                }
            }
            found
                .possible
                .push(format!("how {} moves against {}", revenue.name, cost.name));
        }
    }
    if numeric.len() >= 2 {
        found
            .possible
            .push(format!("{} against {}", numeric[0].name, numeric[1].name));
    }
}
