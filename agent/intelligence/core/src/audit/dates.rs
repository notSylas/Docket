//! Calendar dates: a stated number of days between two printed dates (port of `query/datediff.py`) and the first or last
//! day of a named month, which is a calendar fact rather than a claimed figure.

use super::text::{captures, is_match, one_of, re, replace, stated, without_tags};
use super::Evidence;
use crate::decimal::Decimal;

const MONTHS: [&str; 12] = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
];

fn month(name: &str) -> Option<u32> {
    let key = name.to_lowercase();
    MONTHS
        .iter()
        .position(|m| m.starts_with(&key) || (key == "sept" && *m == "september"))
        .map(|i| i as u32 + 1)
}

fn length(year: i64, month: u32) -> u32 {
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    match month {
        2 => 28 + u32::from(leap),
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    }
}

/// Days since a fixed origin.
fn ordinal(year: i64, month: u32, day: u32) -> Option<i64> {
    if !(1..=12).contains(&month) || day == 0 || day > length(year, month) {
        return None;
    }
    let y = year - 1;
    let before: u32 = (1..month).map(|m| length(year, m)).sum();
    Some(y * 365 + y / 4 - y / 100 + y / 400 + i64::from(before + day))
}

/// Every full date of `text`: where it is written, and its year, month and day.
fn written_dates(text: &str) -> Vec<(std::ops::Range<usize>, i64, u32, u32)> {
    let mut out = vec![];
    let mut add = |c: &fancy_regex::Captures, y: &str, m: Option<u32>, d: &str| {
        if let (Ok(y), Some(m), Ok(d), Some(all)) = (y.parse(), m, d.parse(), c.get(0)) {
            if ordinal(y, m, d).is_some() {
                out.push((all.range(), y, m, d));
            }
        }
    };
    let dmy = re!(
        r"(?i)\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?,?\s+((?:19|20)\d{2})\b"
    );
    let mdy = re!(
        r"(?i)\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{2})\b"
    );
    for c in captures(dmy, text) {
        add(&c, &c[3], month(&c[2]), &c[1]);
    }
    for c in captures(mdy, text) {
        add(&c, &c[3], month(&c[1]), &c[2]);
    }
    for c in captures(re!(r"\b((?:19|20)\d{2})-(\d{2})-(\d{2})\b"), text) {
        add(&c, &c[1], c[2].parse().ok(), &c[3]);
    }
    out.sort_by_key(|d| d.0.start);
    out
}

fn dates_in(text: &str) -> Vec<i64> {
    written_dates(text)
        .into_iter()
        .filter_map(|(_, y, m, d)| ordinal(y, m, d))
        .collect()
}

fn rewrite_dates(text: &str, with: impl Fn(i64, u32, u32) -> Option<String>) -> String {
    let mut out = String::new();
    let mut at = 0;
    for (range, y, m, d) in written_dates(text) {
        if let Some(new) = (range.start >= at).then(|| with(y, m, d)).flatten() {
            out.push_str(&text[at..range.start]);
            out.push_str(&new);
            at = range.end;
        }
    }
    out.push_str(&text[at..]);
    out
}

/// Full dates written one way ("1 March 2027" and "2027-03-01" are both "date20270301"), for comparing word by word.
pub fn canonical_dates(text: &str) -> String {
    rewrite_dates(text, |y, m, d| Some(format!("date{y}{m:02}{d:02}")))
}

/// A date the evidence prints, in whatever form, is left as its year alone, as a printed ISO date is read: its day is
/// then not a figure of its own. A date the evidence does not print is left, so that its day still has to be found.
pub fn printed_dates_as_years(line: &str, evidence: &[&str]) -> String {
    let printed: Vec<i64> = evidence.iter().flat_map(|t| dates_in(t)).collect();
    rewrite_dates(line, |y, m, d| {
        ordinal(y, m, d)
            .is_some_and(|o| printed.contains(&o))
            .then(|| y.to_string())
    })
}

/// Is `target` the number of days between two dates that the answer writes and a cited passage or the question prints.
pub fn day_count(target: &Decimal, claims: &str, question: &str, cited: &[&Evidence]) -> bool {
    let counted = captures(
        re!(r"(?i)(?<![\w.,])(\d{1,6}(?:,\d{3})*)\s*(?:calendar\s+|whole\s+)?days?\b"),
        claims,
    )
    .any(|c| Decimal::parse(&c[1].replace(',', "")).is_ok_and(|d| d == *target));
    let Ok(days) = target.to_string().parse::<i64>() else {
        return false;
    };
    if days <= 0 || !counted {
        return false;
    }
    let mut printed = dates_in(question);
    for passage in cited {
        printed.extend(dates_in(&passage.trusted));
    }
    let written: Vec<i64> = dates_in(claims)
        .into_iter()
        .filter(|d| printed.contains(d))
        .collect();
    written
        .iter()
        .any(|a| written.iter().any(|b| b - a == days))
}

const ASKS_DATE: &str = r"(?i)\b(?:when|what\s+date|which\s+date|on\s+what\s+date|what\s+day|which\s+day|how\s+many\s+days|deadline|due)\b";

/// The day numeral of a period boundary the answer spells out, when a cited passage names the month.
pub(crate) fn boundary_days(lines: &[String], question: &str, cited: &[&Evidence]) -> Vec<Decimal> {
    if is_match(re!(ASKS_DATE), question) {
        return vec![];
    }
    let held = cited
        .iter()
        .map(|p| p.trusted.to_lowercase())
        .collect::<Vec<_>>()
        .join(" ");
    let text = lines
        .iter()
        .map(|l| without_tags(l))
        .collect::<Vec<_>>()
        .join(" ");
    let day_first = re!(
        r"(?i)\b(\d{1,2})(?:st|nd|rd|th)?\s+(january|february|september|november|december|october|august|march|april|june|july|sept|may|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec)\b\.?(?:,?\s+((?:19|20)\d{2}))?"
    );
    let month_first = re!(
        r"(?i)\b(january|february|september|november|december|october|august|march|april|june|july|sept|may|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec)\b\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s+((?:19|20)\d{2}))?"
    );
    let mut out = vec![];
    for (pattern, day_at, month_at) in [(day_first, 1, 2), (month_first, 2, 1)] {
        for c in captures(pattern, &text) {
            let (Ok(day), name) = (c[day_at].parse::<u32>(), c[month_at].to_lowercase()) else {
                continue;
            };
            let key: String = name.chars().take(3).collect();
            let named = held
                .split(|c: char| !c.is_ascii_alphabetic())
                .any(|w| w.starts_with(&key));
            let Some(number) = month(&key).filter(|_| named) else {
                continue;
            };
            let year = c.get(3).and_then(|y| y.as_str().parse().ok());
            let last = match year {
                Some(y) => day == length(y, number),
                None => day == length(2023, number) || day == length(2024, number),
            };
            if day == 1 || last {
                super::text::push(&mut out, Decimal::from_u64(u64::from(day)));
            }
        }
    }
    // a figure the answer also writes outside a date stays a stated figure
    let rest = replace(month_first, &replace(day_first, &text, " "), " ");
    let outside = stated(&[rest]);
    out.retain(|d| !outside.contains(d));
    out
}

/// A follow-up whose referent the question itself does not carry: no calculation can be checked against it.
pub fn underspecified(question: &str) -> bool {
    const SKIP: &str = "the this that these those and for from with note table sheet total column columns row rows part values value count sum average highest lowest difference first second computed docket combined result what which when where who how why does did much many was were are change changed differ differs";
    let lower = question.to_lowercase();
    let mut content: Vec<&str> = lower
        .split(|c: char| !c.is_ascii_lowercase())
        .filter(|w| w.len() >= 3 && !one_of(w, SKIP))
        .collect();
    content.sort_unstable();
    content.dedup();
    is_match(
        re!(r"(?i)\b(?:it|its|that|this|they|them|those|these|there|then|same)\b"),
        question,
    ) && content.len() <= 1
        && super::text::figures(question).is_empty()
}

/// Day-of-month numerals of dates the answer mentions in passing and writes nowhere else.
pub fn day_numerals(answer: &str, question: &str) -> Vec<Decimal> {
    if is_match(re!(ASKS_DATE), question) {
        return vec![];
    }
    let text = super::text::claim_lines(answer).join(" ");
    let month = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)";
    let full = super::text::compile(&format!(
        r"(?i)\b\d{{1,2}}(?:st|nd|rd|th)?\s+{month}\s*,?\s+((?:19|20)\d{{2}})\b"
    ));
    let dated = super::text::compile(&format!(
        r"(?i)\b(\d{{1,2}})(?:st|nd|rd|th)?\s+{month}\b|\b{month}\s+(\d{{1,2}})(?:st|nd|rd|th)?\b"
    ));
    let mut days = vec![];
    for c in captures(&dated, &text) {
        if let Some(day) = c.get(1).or_else(|| c.get(2)) {
            days.extend(Decimal::parse(day.as_str()));
        }
    }
    for c in captures(&full, &text) {
        days.extend(Decimal::parse(&c[1]));
    }
    let rest = replace(&dated, &replace(&full, &text, " "), " ");
    let outside = stated(&[rest]);
    days.retain(|d| !outside.contains(d));
    days
}
