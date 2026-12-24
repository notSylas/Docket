//! Currency, scale and measure (port of the unit checks of `query/verification.py`): a figure is not given in another scale
//! or currency than the cited source states, nor given a unit its measure cannot have.

use super::selection::parse_tables;
use super::text::{captures, find, is_match, number, re, replace};
use super::{Audit, Draft, Evidence, UNBOUND, UNIT_MISMATCH};
use crate::decimal::Decimal;
use std::collections::{BTreeMap, BTreeSet};

/// The power of ten a scale word means.
fn power(word: &str) -> Option<u32> {
    Some(match word.to_lowercase().as_str() {
        "thousand" | "thousands" | "000" | "000s" | "k" => 3,
        "lakh" | "lakhs" => 5,
        "million" | "millions" | "m" | "mn" => 6,
        "crore" | "crores" => 7,
        "billion" | "billions" | "bn" => 9,
        _ => return None,
    })
}

fn word(scale: u32) -> &'static str {
    match scale {
        3 => "thousand",
        5 => "lakh",
        6 => "million",
        7 => "crore",
        _ => "billion",
    }
}

/// Each number of `text` (citation tags removed by the caller) with the scale word written after it.
fn scaled(text: &str) -> Vec<(Decimal, Option<u32>)> {
    let figure = re!(r"(?<![\w.,])(-?(?:\d[\d,]*)(?:\.\d+)?)(?![\w])");
    captures(figure, text)
        .filter_map(|c| {
            let value = number(&c[1])?;
            let after: String = text[c.get(0)?.end()..].chars().take(24).collect();
            if is_match(re!(r"^[\s*_)(]{0,4}(?:%|per\s?cent)"), &after) {
                return None;
            }
            let tail = captures(
                re!(r"^[\s*_)(]{0,4}([A-Za-z]{1,9})?[\s*_]{0,2}([A-Za-z]{1,9})?"),
                &after,
            )
            .next();
            let part = |i| {
                tail.as_ref()
                    .and_then(|t| t.get(i))
                    .map(|m| m.as_str().to_lowercase())
            };
            let code = part(1).is_some_and(|w| currency_code(&w.to_uppercase()));
            let scale = part(1)
                .and_then(|w| power(&w))
                .or_else(|| code.then(|| part(2).and_then(|w| power(&w))).flatten());
            Some((value, scale))
        })
        .collect()
}

fn currency_code(word: &str) -> bool {
    super::text::one_of(
        word,
        "USD GBP EUR INR JPY CNY CHF AUD CAD NZD SGD HKD SEK NOK DKK ZAR AED BRL MXN KRW",
    )
}

/// The scale a caption or header declares, when it declares exactly one.
fn declared_scale(text: &str) -> Option<u32> {
    let pattern = re!(
        r"(?i)(?:\(|\bin\s+|\b[a-z]{3}\s+|[£$€]\s?|')\s*(thousands?|millions?|billions?|lakhs?|crores?|000s?|m|mn|bn|k)\b\)?"
    );
    let found: BTreeSet<u32> = captures(pattern, text)
        .filter_map(|c| power(&c[1]))
        .collect();
    (found.len() == 1)
        .then(|| found.into_iter().next())
        .flatten()
}

fn currencies(text: &str) -> BTreeSet<&'static str> {
    let mut out: BTreeSet<&'static str> = find(
        re!(r"(?<![A-Za-z])(?:USD|GBP|EUR|INR|JPY|CNY|CHF|AUD|CAD)(?![A-Za-z])"),
        text,
    )
    .filter_map(|m| {
        [
            "USD", "GBP", "EUR", "INR", "JPY", "CNY", "CHF", "AUD", "CAD",
        ]
        .into_iter()
        .find(|c| *c == m.as_str())
    })
    .collect();
    for (pattern, code) in [
        (re!(r"£|(?i)\bpounds? sterling\b|\bpounds\b"), "GBP"),
        (re!(r"€|(?i)\beuros?\b"), "EUR"),
        (re!(r"₹|(?i)\brupees?\b"), "INR"),
        (re!(r"\$|(?i)\bdollars?\b"), "USD"),
    ] {
        if is_match(pattern, text) {
            out.insert(code);
        }
    }
    out
}

type Unit = (Option<&'static str>, Option<u32>);

/// What each printed value is declared in, and the values also printed with no declared unit.
fn declared(cited: &[&Evidence]) -> (BTreeMap<String, BTreeSet<Unit>>, BTreeSet<String>) {
    let mut declared: BTreeMap<String, BTreeSet<Unit>> = BTreeMap::new();
    let mut unknown = BTreeSet::new();
    let one =
        |set: BTreeSet<&'static str>| (set.len() == 1).then(|| set.into_iter().next()).flatten();
    for passage in cited {
        let text = &passage.trusted;
        for table in parse_tables(text) {
            let negated = is_match(
                re!(r"(?i)\bnot\s+(?:in\s+)?(?:thousands|millions|billions)"),
                &table.caption,
            );
            let caption = if negated { "" } else { table.caption.as_str() };
            // "prices in GBP thousands, volumes in units": a statement about named subjects is not applied to any column
            let scoped = is_match(re!(r",\s*\w+\s+(?:are\s+)?in\s"), caption);
            let caption = if scoped { "" } else { caption };
            for row in &table.rows {
                for (at, value) in row.values.iter().enumerate() {
                    let Some(value) = value else { continue };
                    let heading = table.header.get(at).map_or("", String::as_str);
                    let own = if heading.contains('(') { heading } else { "" };
                    let from = if currencies(own).is_empty() && declared_scale(own).is_none() {
                        caption
                    } else {
                        own
                    };
                    let unit = (one(currencies(from)), declared_scale(from));
                    if heading.contains('%') || unit == (None, None) {
                        unknown.insert(value.to_string());
                    } else {
                        declared.entry(value.to_string()).or_default().insert(unit);
                    }
                }
            }
        }
        let prose = replace(re!(r"(?m)^\s*\|.*$"), text, " ");
        unknown.extend(scaled(&prose).into_iter().map(|(v, _)| v.to_string()));
    }
    (declared, unknown)
}

/// A figure given with a scale word that a cited passage prints at a different, declared scale.
fn scale_disagreements(draft: &Draft) -> Vec<(Decimal, u32, u32)> {
    let mut stated: Vec<(Decimal, u32)> = vec![];
    for line in &draft.lines {
        for (value, scale) in scaled(&super::text::without_tags(line)) {
            if let Some(scale) = scale {
                if !stated.iter().any(|s| s.0 == value) {
                    stated.push((value, scale));
                }
            }
        }
    }
    let mut out = vec![];
    for (value, scale) in stated {
        let (mut held, mut unknown) = (BTreeSet::new(), false);
        for passage in draft.cited {
            for table in parse_tables(&passage.trusted) {
                let declared =
                    declared_scale(&format!("{} {}", table.caption, table.header.join(" ")));
                if table
                    .rows
                    .iter()
                    .any(|r| r.values.iter().flatten().any(|v| *v == value))
                {
                    match declared {
                        Some(s) => {
                            held.insert(s);
                        }
                        None => unknown = true,
                    }
                }
            }
            let prose = replace(re!(r"(?m)^\s*\|.*$"), &passage.trusted, " ");
            for (v, s) in scaled(&prose) {
                if v == value {
                    match s {
                        Some(s) => {
                            held.insert(s);
                        }
                        None => unknown = true,
                    }
                }
            }
        }
        if let Some(first) = held.iter().next() {
            if !held.contains(&scale) && !unknown {
                out.push((value, scale, *first));
            }
        }
    }
    out
}

/// The answer with the unit a cited table declares written after a figure that lacks it, and every figure given in a
/// currency the table does not state. Nothing is ever converted.
pub fn add_stated_units(
    question: &str,
    answer: &str,
    cited: &[&Evidence],
) -> (String, Vec<String>) {
    let (declared, unknown) = declared(cited);
    let mut wrong = vec![];
    if declared.is_empty() {
        return (answer.to_string(), wrong);
    }
    let asked: BTreeSet<String> = scaled(question)
        .into_iter()
        .map(|(v, _)| v.to_string())
        .collect();
    let mut lines: Vec<String> = answer.split('\n').map(str::to_string).collect();
    for line in &mut lines {
        if super::text::is_match(re!(r"^\s*(?:Note:|Computed by|\|)"), line) {
            continue;
        }
        let masked: String = {
            let mut masked = line.clone();
            for m in find(re!(r"\[[^\]]*\]"), line) {
                masked.replace_range(m.start()..m.end(), &" ".repeat(m.end() - m.start()));
            }
            masked
        };
        let found: Vec<(usize, usize)> = find(
            re!(r"(?<![\w.,/-])\d[\d,]*(?:\.\d+)?(?![\w/-]|[.,]\d)"),
            &masked,
        )
        .map(|m| (m.start(), m.end()))
        .collect();
        let mut shift = 0;
        for (start, end) in found {
            let Some(value) = number(&masked[start..end]) else {
                continue;
            };
            let value = value.to_string();
            let Some(units) = declared.get(&value).filter(|u| u.len() == 1) else {
                continue;
            };
            if unknown.contains(&value) || asked.contains(&value) {
                continue;
            }
            let Some(&(currency, scale)) = units.iter().next() else {
                continue;
            };
            let (start, end) = (start + shift, end + shift);
            let (before, after) = (&line[..start], &line[end..]);
            if is_match(re!(r"^[\s*]*%"), after) {
                continue;
            }
            let back: String = {
                let mut tail: Vec<char> = before.chars().rev().take(8).collect();
                tail.reverse();
                tail.into_iter().collect()
            };
            let next: String = after.chars().take(24).collect();
            let near = format!("{back} {next}");
            let codes = currencies(&near);
            if let Some(currency) = currency {
                let dollars = back.contains('$') && currency.ends_with('D');
                if !codes.is_empty() && !codes.contains(currency) && !dollars {
                    wrong.push(format!(
                        "{} is given in {} but the cited table states {currency}",
                        &line[start..end],
                        codes.iter().copied().collect::<Vec<_>>().join(", ")
                    ));
                    continue;
                }
            }
            let said = scale.is_some_and(|s| {
                scaled(&line[start..])
                    .first()
                    .is_some_and(|f| f.1 == Some(s))
            });
            let unit = match (scale, currency.filter(|_| codes.is_empty())) {
                (Some(s), currency) if !said => match currency {
                    Some(c) => format!("{c} {}", word(s)),
                    None => word(s).to_string(),
                },
                (_, Some(c)) => c.to_string(),
                _ => continue,
            };
            let cut = end + if after.starts_with("**") { 2 } else { 0 };
            line.insert_str(cut, &format!(" {unit}"));
            shift += unit.len() + 1;
        }
    }
    (lines.join("\n"), wrong)
}

pub(super) fn check(draft: &Draft, out: &mut Audit) {
    let non_money = re!(
        r"(?i)\b(?:scores?|points?|ratings?|rank\w*|index|percent\w*|share|ratio|count|number of|headcount|how many|days|hours|emissions?|tonnes?|mwh|kwh|beds|admissions|speed|temperature|capacity|grade)\b"
    );
    let money = re!(
        r"(?i)\b(?:cost|costs|price|prices|priced|fee|fees|revenue|sales|income|profit|loss|spend|spent|budget|salary|wage|wages|pay|paid|charge|charges|expenditure|turnover|dividend|debt|loan|worth|value|amount|money|gbp|usd|eur|pounds?|dollars?|euros?)\b"
    );
    let currency = re!(
        r"(?:[£$€]\s?\d|\d[\d,.]*\s*(?:\*\*)?\s*(?:GBP|USD|EUR|JPY|CHF)\b|\b(?:GBP|USD|EUR|JPY|CHF)\s*\d)"
    );
    if is_match(non_money, draft.question)
        && !is_match(money, draft.question)
        && draft.lines.iter().any(|l| is_match(currency, l))
    {
        out.push(
            UNIT_MISMATCH,
            "a currency unit is attached to a figure the question describes as a non-monetary measure",
        );
    }
    let wrong = scale_disagreements(draft);
    if let Some((value, stated, held)) = wrong.first() {
        out.push(
            UNBOUND,
            format!(
                "{value} is given in {}s but the cited table is in {}s",
                word(*stated),
                word(*held)
            ),
        );
        let figures: Vec<Decimal> = wrong.iter().map(|w| w.0.clone()).collect();
        out.withdraw(&figures);
    }
    let (_, contradicted) = add_stated_units(draft.question, &draft.lines.join("\n"), draft.cited);
    if let Some(first) = contradicted.into_iter().next() {
        out.push(UNIT_MISMATCH, first);
    }
}
