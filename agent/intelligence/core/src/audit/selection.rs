//! Did the answer pick the right cell of a cited table (port of the selection checks of `query/verification.py`):
//! the extremum asked for, a row label that names several things, the row and column a figure sits in.

use super::text::{
    captures, drop_possessive, figures, is_match, is_year, number, one_of, re, replace, stem,
    without_tags, words,
};
use super::{Audit, Draft, AMBIGUOUS, CELL_UNBOUND, EXTREMUM};
use crate::decimal::Decimal;
use std::collections::{BTreeMap, BTreeSet};

type Words = BTreeSet<String>;

pub(super) struct Row {
    pub label: String,
    pub cells: Vec<String>,
    /// One per cell; the label column holds none.
    pub values: Vec<Option<Decimal>>,
    pub group: String,
    total: bool,
}

pub(super) struct Table {
    pub header: Vec<String>,
    pub rows: Vec<Row>,
    pub caption: String,
}

fn cell_value(cell: &str) -> Option<Decimal> {
    let cell = cell.replace('\u{2212}', "-");
    let pattern = re!(
        r"^[\s*_]*([-\u2212\u2013(]?)\s*[£$€]?\s*(\d[\d,]*(?:\.\d+)?)\s*(%|[A-Za-z]{0,3})?\)?[\s*_]*$"
    );
    let c = captures(pattern, &cell).next()?;
    let negative = matches!(&c[1], "-" | "\u{2212}" | "\u{2013}" | "(");
    number(&if negative {
        format!("-{}", &c[2])
    } else {
        c[2].to_string()
    })
}

fn split(line: &str) -> Vec<String> {
    line.trim()
        .trim_matches('|')
        .split('|')
        .map(|c| c.trim().trim_matches('*').trim().to_string())
        .collect()
}

/// Markdown tables of a passage; a row holding only a label starts a group.
pub(super) fn parse_tables(text: &str) -> Vec<Table> {
    let lines: Vec<&str> = text.lines().collect();
    let piped = |i: usize| {
        lines
            .get(i)
            .is_some_and(|l| l.trim_start().starts_with('|'))
    };
    let mut out = vec![];
    let mut i = 0;
    while i < lines.len() {
        let ruled = lines
            .get(i + 1)
            .is_some_and(|l| is_match(re!(r"^\s*\|[\s:|-]+\|\s*$"), l));
        if !piped(i) || !ruled {
            i += 1;
            continue;
        }
        let caption = (i.saturating_sub(3)..i)
            .rev()
            .find(|&k| !lines[k].trim().is_empty() && !piped(k))
            .map(|k| lines[k].trim().trim_matches(['*', '#', ' ']).to_string())
            .unwrap_or_default();
        let mut table = Table {
            header: split(lines[i]),
            rows: vec![],
            caption,
        };
        i += 2;
        let mut group = String::new();
        while piped(i) {
            let cells = split(lines[i]);
            i += 1;
            if cells.first().is_none_or(String::is_empty) {
                continue;
            }
            let values: Vec<Option<Decimal>> = std::iter::once(None)
                .chain(cells.iter().skip(1).map(|c| cell_value(c)))
                .collect();
            if cells.iter().skip(1).all(String::is_empty) {
                group = cells[0].clone();
                continue;
            }
            let total = is_match(
                re!(
                    r"(?i)\b(?:total|sub-?total|all|overall|grand|group|average|mean|median|sum)\b"
                ),
                &cells[0],
            );
            table.rows.push(Row {
                label: cells[0].clone(),
                cells,
                values,
                group: group.clone(),
                total,
            });
        }
        out.push(table);
    }
    out
}

fn tokens(text: &str) -> Words {
    const STOP: &str = "what which who whom whose when where how why was were is are did does the and for from with that this those these had has have its their his her than then into onto over under per each every any all";
    words(&drop_possessive(&text.to_lowercase()))
        .into_iter()
        .filter(|w| !one_of(w, STOP) && w.len() > 1)
        .map(|w| stem(&w))
        .collect()
}

/// Period words by kind: month, quarter or half, year.
fn periods(text: &str) -> BTreeMap<u8, Words> {
    let mut plain = text.to_lowercase();
    for (pattern, to) in [
        (re!(r"\b(?:first|1st)\s+quarter\b"), "q1"),
        (re!(r"\b(?:second|2nd)\s+quarter\b"), "q2"),
        (re!(r"\b(?:third|3rd)\s+quarter\b"), "q3"),
        (re!(r"\b(?:fourth|4th)\s+quarter\b"), "q4"),
        (re!(r"\bfirst\s+half\b"), "h1"),
        (re!(r"\bsecond\s+half\b"), "h2"),
    ] {
        plain = replace(pattern, &plain, to);
    }
    let plain = replace(re!(r"\bfy\s?((?:19|20)\d{2})\b"), &plain, "$1");
    let mut out: BTreeMap<u8, Words> = BTreeMap::new();
    for t in tokens(&plain) {
        let kind = if one_of(&t, "jan feb mar apr may jun jul aug sep oct nov dec") {
            0
        } else if one_of(&t, "q1 q2 q3 q4 h1 h2") {
            1
        } else if is_match(re!(r"^(?:19|20)\d{2}$"), &t) {
            2
        } else {
            continue;
        };
        out.entry(kind).or_default().insert(t);
    }
    out
}

fn extremum(question: &str, stated: &[Decimal], tables: &[Table]) -> Option<String> {
    let high = is_match(
        re!(
            r"(?i)\b(?:highest|largest|biggest|greatest|most(?!\s+recent)|strongest|fastest|best[- ]performing)\b"
        ),
        question,
    );
    let low = is_match(
        re!(
            r"(?i)\b(?:lowest|smallest|least(?!\s+recent)|fewest|weakest|slowest|worst[- ]performing|poorest)\b"
        ),
        question,
    );
    if high == low || stated.is_empty() {
        return None;
    }
    let asked = tokens(question);
    let pick = |values: Vec<&Decimal>| {
        values
            .into_iter()
            .reduce(|a, b| {
                let better = if high {
                    b.compare(a).is_gt()
                } else {
                    b.compare(a).is_lt()
                };
                if better {
                    b
                } else {
                    a
                }
            })
            .cloned()
    };
    let mut verdict = None;
    for table in tables {
        let columns = table.rows.iter().map(|r| r.values.len()).max().unwrap_or(0);
        for c in 1..columns {
            let body: Vec<(&Row, &Decimal)> = table
                .rows
                .iter()
                .filter(|r| !r.total)
                .filter_map(|r| Some((r, r.values.get(c)?.as_ref()?)))
                .collect();
            if body.len() < 3 {
                continue;
            }
            let Some(overall) = pick(body.iter().map(|b| b.1).collect()) else {
                continue;
            };
            for (row, value) in body.iter().filter(|b| stated.contains(b.1)) {
                let peers = pick(
                    body.iter()
                        .filter(|b| b.0.group == row.group)
                        .map(|b| b.1)
                        .collect(),
                );
                let named = pick(
                    body.iter()
                        .filter(|b| {
                            let t = tokens(&b.0.label);
                            !t.is_empty() && t.is_subset(&asked)
                        })
                        .map(|b| b.1)
                        .collect(),
                );
                if **value == overall
                    || Some(*value) == peers.as_ref()
                    || Some(*value) == named.as_ref()
                {
                    return None; // an extremum of one reading of the question
                }
                let best = body.iter().find(|b| *b.1 == overall).map(|b| &b.0.label);
                verdict.get_or_insert(format!(
                    "the {} of the cited column is {overall} ({}), not {value}",
                    if high { "max" } else { "min" },
                    best.map_or("", String::as_str),
                ));
            }
        }
    }
    verdict
}

fn ambiguous(question: &str, stated: &[Decimal], tables: &[Table]) -> Option<String> {
    let asked = tokens(question);
    for table in tables {
        let mut by_label: BTreeMap<String, Vec<&Row>> = BTreeMap::new();
        for row in table
            .rows
            .iter()
            .filter(|r| !r.total && !r.group.is_empty())
        {
            by_label
                .entry(row.label.to_lowercase())
                .or_default()
                .push(row);
        }
        for (label, rows) in by_label {
            let words = tokens(&label);
            if rows.len() < 2 || words.is_empty() || !words.is_subset(&asked) {
                continue;
            }
            let groups: BTreeSet<&str> = rows.iter().map(|r| r.group.as_str()).collect();
            if groups.len() < 2 || groups.iter().any(|g| !tokens(g).is_disjoint(&asked)) {
                continue;
            }
            let columns = rows.iter().map(|r| r.values.len()).max().unwrap_or(0);
            for c in 1..columns {
                let values: Vec<(&str, &Decimal)> = rows
                    .iter()
                    .filter_map(|r| Some((r.group.as_str(), r.values.get(c)?.as_ref()?)))
                    .collect();
                let mine = values.iter().filter(|v| stated.contains(v.1)).count();
                let differ = values.windows(2).any(|w| w[0].1 != w[1].1);
                if values.len() < 2 || mine != 1 || !differ {
                    continue;
                }
                let leaf = |h: &str| tokens(h.split(" - ").last().unwrap_or(""));
                let header = table.header.get(c).map_or("", String::as_str);
                if !leaf(header).is_disjoint(&asked)
                    || table
                        .header
                        .iter()
                        .skip(1)
                        .all(|h| leaf(h).is_disjoint(&asked))
                {
                    let readings = values
                        .iter()
                        .take(5)
                        .map(|(g, v)| format!("{g}: {v}"))
                        .collect::<Vec<_>>()
                        .join("; ");
                    return Some(format!(
                        "{:?} occurs under several groups and the question names none ({readings})",
                        rows[0].label
                    ));
                }
            }
        }
    }
    None
}

fn cell_binding(
    question: &str,
    claims: &str,
    d: &Decimal,
    tables: &[Table],
) -> Option<&'static str> {
    let mut named = tokens(question);
    named.extend(tokens(claims));
    let asked = periods(question);
    let mut reason = None;
    for table in tables {
        for row in &table.rows {
            for (c, value) in row.values.iter().enumerate() {
                if value.as_ref() != Some(d) {
                    continue;
                }
                if !is_match(re!(r"[A-Za-z]"), &row.label)
                    || row
                        .cells
                        .get(1..c)
                        .unwrap_or(&[])
                        .iter()
                        .any(String::is_empty)
                {
                    return None;
                }
                let label_ok = !tokens(&row.label).is_disjoint(&named)
                    || !tokens(&row.group).is_disjoint(&named);
                let header = table.header.get(c).map_or("", String::as_str);
                let held = periods(header.split(" - ").last().unwrap_or(""));
                let period_ok = !asked
                    .iter()
                    .any(|(kind, want)| held.get(kind).is_some_and(|h| h.is_disjoint(want)));
                if label_ok && period_ok {
                    return None;
                }
                reason.get_or_insert(if label_ok {
                    "the column is another period than asked"
                } else {
                    "row label not named by the question"
                });
            }
        }
    }
    reason
}

pub(super) fn check(draft: &Draft, out: &mut Audit) {
    let tables: Vec<Table> = draft
        .cited
        .iter()
        .flat_map(|p| parse_tables(&p.trusted))
        .collect();
    if tables.is_empty() {
        return;
    }
    let proven: Vec<&Decimal> = draft.proofs.iter().map(|p| &p.value).collect();
    let stated: Vec<Decimal> = draft
        .claimed()
        .into_iter()
        .filter(|d| !proven.contains(&d))
        .collect();
    if let Some(detail) = extremum(draft.question, &stated, &tables) {
        out.push(EXTREMUM, detail);
    }
    if let Some(detail) = ambiguous(draft.question, &stated, &tables) {
        out.push(AMBIGUOUS, detail);
    }
    let claims = without_tags(&draft.lines.join(" "));
    let prose: Vec<Decimal> = draft
        .cited
        .iter()
        .flat_map(|p| figures(&replace(re!(r"(?m)^\s*\|.*$"), &p.trusted, " ")))
        .collect();
    for d in stated.iter().filter(|d| !prose.contains(d) && !is_year(d)) {
        if let Some(why) = cell_binding(draft.question, &claims, d, &tables) {
            out.push(CELL_UNBOUND, format!("{d}: {why}"));
            out.withdraw(std::slice::from_ref(d));
            break;
        }
    }
}
