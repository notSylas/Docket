//! "over 1,000", "at least 5": one comparison against a figure column, read from the words and applied to printed cells.

use std::cmp::Ordering;

use crate::decimal::Decimal;

use super::period;
use super::value;
use super::view::{cell, View};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Sign {
    Over,
    Under,
    AtLeast,
    AtMost,
}

impl Sign {
    pub fn said(self) -> &'static str {
        match self {
            Self::Over => "is over",
            Self::Under => "is under",
            Self::AtLeast => "is at least",
            Self::AtMost => "is at most",
        }
    }

    fn holds(self, found: Ordering) -> bool {
        match self {
            Self::Over => found == Ordering::Greater,
            Self::Under => found == Ordering::Less,
            Self::AtLeast => found != Ordering::Less,
            Self::AtMost => found != Ordering::Greater,
        }
    }
}

#[derive(Debug, Clone)]
pub struct Threshold {
    pub sign: Sign,
    /// The number as the question writes it.
    pub said: String,
    number: Decimal,
    percent: bool,
    /// The question words the comparison occupies.
    pub start: usize,
    pub end: usize,
}

const SCALES: [&str; 12] = [
    "thousand",
    "thousands",
    "million",
    "millions",
    "billion",
    "billions",
    "lakh",
    "lakhs",
    "crore",
    "crores",
    "k",
    "m",
];

/// The sign a comparison phrase ending just before `at` states, and where the phrase starts.
fn before(asked: &[String], at: usize) -> Option<(Sign, usize)> {
    let word = |back: usize| at.checked_sub(back).map(|i| asked[i].as_str());
    Some(match (word(2), word(1)?) {
        (_, "over" | "above" | "exceeding" | "exceeds") => (Sign::Over, at - 1),
        (_, "under" | "below") => (Sign::Under, at - 1),
        (Some("more" | "greater" | "higher" | "larger"), "than") => (Sign::Over, at - 2),
        (Some("less" | "fewer" | "lower" | "smaller"), "than") => (Sign::Under, at - 2),
        (Some("at"), "least") => (Sign::AtLeast, at - 2),
        (Some("at"), "most") => (Sign::AtMost, at - 2),
        _ => return None,
    })
}

/// "5 or more", starting just after the number.
fn after(asked: &[String], at: usize) -> Option<Sign> {
    if asked.get(at + 1)? != "or" {
        return None;
    }
    Some(match asked.get(at + 2)?.as_str() {
        "more" | "over" | "above" | "higher" => Sign::AtLeast,
        "less" | "fewer" | "under" | "below" | "lower" => Sign::AtMost,
        _ => return None,
    })
}

/// "between 100 and 200", starting at the word "between": both ends, inclusive.
fn range(asked: &[String], claimed: &[bool], at: usize) -> Option<Vec<Threshold>> {
    if asked[at] != "between"
        || asked.get(at + 2)? != "and"
        || claimed[at..at + 4].iter().any(|c| *c)
    {
        return None;
    }
    let end = |i: usize| {
        let token = asked.get(i)?;
        if !token.starts_with(|c: char| c.is_ascii_digit()) || period::year(token).is_some() {
            return None;
        }
        let number = value::amount(token).and_then(|a| Decimal::parse(&a.number).ok())?;
        Some(Threshold {
            sign: if i == at + 1 {
                Sign::AtLeast
            } else {
                Sign::AtMost
            },
            said: token.clone(),
            number,
            percent: false,
            start: at,
            end: at + 4,
        })
    };
    Some(vec![end(at + 1)?, end(at + 3)?])
}

/// The comparisons in the question, at most two (both must hold). `Err` for more, or a number with a scale word.
pub fn find(asked: &[String], claimed: &[bool]) -> Result<Vec<Threshold>, &'static str> {
    let mut found: Vec<Threshold> = Vec::new();
    let mut at = 0;
    while at < asked.len() {
        if let Some(ends) = claimed
            .get(at..at + 4)
            .and_then(|_| range(asked, claimed, at))
        {
            found.extend(ends);
            at += 4;
            continue;
        }
        let token = &asked[at];
        let number = (!claimed[at]
            && token.starts_with(|c: char| c.is_ascii_digit())
            && period::year(token).is_none())
        .then(|| value::amount(token).and_then(|a| Decimal::parse(&a.number).ok()))
        .flatten();
        let Some(number) = number else {
            at += 1;
            continue;
        };
        let (sign, start, mut end) = match (before(asked, at), after(asked, at)) {
            (Some((sign, start)), None) => (sign, start, at + 1),
            (None, Some(sign)) => (sign, at, at + 3),
            (None, None) => {
                at += 1;
                continue;
            }
            (Some(_), Some(_)) => return Err("the threshold is stated two ways"),
        };
        if (start..end).any(|i| claimed[i]) {
            at += 1;
            continue;
        }
        let percent = asked.get(end).is_some_and(|w| w == "percent");
        end += usize::from(percent);
        if asked.get(end).is_some_and(|w| SCALES.contains(&w.as_str())) {
            return Err("a threshold with a scale word is not supported");
        }
        found.push(Threshold {
            sign,
            said: token.clone(),
            number,
            percent,
            start,
            end,
        });
        at = end;
    }
    if found.len() > 2 {
        return Err("more than two thresholds at once are not supported");
    }
    if let [first, second] = &found[..] {
        let between = first.end.min(second.start)..second.start;
        if asked[between].iter().any(|w| w == "or") {
            return Err("a choice between thresholds is not supported");
        }
    }
    Ok(found)
}

/// Which of `rows` meet the comparison. Every one of them must state a figure in the column, all in one unit.
pub fn filter(
    view: &View,
    column: usize,
    rows: &[usize],
    wanted: &Threshold,
) -> Result<Vec<usize>, String> {
    let mut kept = Vec::new();
    let mut unit = None;
    for &r in rows {
        let row = &view.table.rows[r];
        let amount = view.amount(row, column)?;
        let held = view.unit(row, column)?;
        if wanted.percent && !held.percent {
            return Err(format!(
                "{} is not a percentage",
                view.table.info.columns[column]
            ));
        }
        if unit.get_or_insert_with(|| held.clone()) != &held {
            return Err(format!(
                "{} is not stated in one unit",
                view.table.info.columns[column]
            ));
        }
        let number = Decimal::parse(&amount.number)
            .map_err(|_| format!("{:?} is not a number", cell(row, column)))?;
        if wanted.sign.holds(number.compare(&wanted.number)) {
            kept.push(r);
        }
    }
    Ok(kept)
}
