//! From a question and the stored tables to one plan, a short list a model may pick from, a clarification or a refusal.

use std::collections::BTreeSet;

use crate::contract::Operation;
use crate::query::{Table, TableInfo};

use super::group;
use super::intent::{self, Cues};
use super::period::{self, Part, Period};
use super::refine;
use super::reshape::Asked;
use super::select::{self, Candidate};
use super::text::{clean, fold, same, singular, words};
use super::threshold;
use super::view::{cell, period_words, Kind, View};
use super::{Cell, Decision, Plan};

const MAX_CANDIDATES: usize = 12;
const MAX_UNKNOWN_FOR_MODEL: usize = 3;

/// At most this many tables are loaded for one wording of a question, however large the library.
pub const LOAD_LIMIT: usize = 24;
/// What a word found in a file, sheet or column name counts for, against one found only among a table's values.
const HEADING_WEIGHT: f64 = 2.0;

/// The tables worth loading for one wording of a question.
pub struct Narrowed<'a> {
    pub tables: Vec<&'a TableInfo>,
    /// Zero, or how many tables that could be the one asked about are not in `tables` (more match equally than
    /// [`LOAD_LIMIT`]): no figure may then be taken from one of `tables` as if it were the only candidate.
    pub tied: usize,
}

/// The tables whose headings or names share a word with the question, or all of them when none does (a row value may be
/// the only thing named). Beyond [`LOAD_LIMIT`] they are ranked from what the listing holds (file, sheet and column
/// names and the words of the values), rarer words counting more; a group of equals is loaded whole or not at all.
pub fn narrow<'a>(question: &str, tables: &'a [TableInfo]) -> Narrowed<'a> {
    let asked = words(question);
    let headings = |info: &TableInfo| -> Vec<String> {
        info.columns
            .iter()
            .chain([&info.name, &info.source_name])
            .flat_map(|t| words(t))
            .collect()
    };
    let shares = |info: &TableInfo| {
        headings(info)
            .iter()
            .any(|w| !intent::filler(w) && asked.iter().any(|a| same(a, w)))
    };
    let mut found: Vec<&TableInfo> = tables.iter().filter(|t| shares(t)).collect();
    if found.is_empty() {
        found = tables.iter().collect();
    }
    if found.len() <= LOAD_LIMIT {
        return Narrowed {
            tables: found,
            tied: 0,
        };
    }
    let wanted: BTreeSet<&str> = asked
        .iter()
        .filter(|w| !intent::filler(w))
        .map(|w| singular(w))
        .collect();
    // for each table, the weight each asked word has in it
    let hits: Vec<Vec<f64>> = found
        .iter()
        .map(|info| {
            let heading: BTreeSet<String> = headings(info)
                .iter()
                .map(|w| singular(w).to_string())
                .collect();
            wanted
                .iter()
                .map(|w| {
                    if heading.contains(*w) {
                        HEADING_WEIGHT
                    } else if info.terms.contains(*w) {
                        1.0
                    } else {
                        0.0
                    }
                })
                .collect()
        })
        .collect();
    let rarity: Vec<f64> = (0..wanted.len())
        .map(|w| {
            let holding = hits.iter().filter(|h| h[w] > 0.0).count().max(1);
            (1.0 + found.len() as f64 / holding as f64).ln()
        })
        .collect();
    let scores: Vec<f64> = found
        .iter()
        .zip(&hits)
        .map(|(info, hit)| {
            let score: f64 = hit.iter().zip(&rarity).map(|(h, r)| h * r).sum();
            score
                + if names_file(&asked, info) {
                    1000.0
                } else {
                    0.0
                }
        })
        .collect();
    let mut ranked = scores.clone();
    ranked.sort_by(|a, b| b.total_cmp(a));
    let best = scores.iter().filter(|s| **s == ranked[0]).count();
    if best > LOAD_LIMIT {
        let sample = found
            .into_iter()
            .zip(scores)
            .filter(|(_, s)| *s == ranked[0])
            .map(|(t, _)| t)
            .take(LOAD_LIMIT)
            .collect();
        return Narrowed {
            tables: sample,
            tied: best,
        };
    }
    // everything above the first group of equals that does not fit
    let cut = ranked[LOAD_LIMIT];
    let loaded: Vec<usize> = (0..found.len()).filter(|&i| scores[i] > cut).collect();
    // A table left out is safely ignored only when a loaded one matches every word it does; otherwise there are
    // candidates that were never looked at, and nothing may be picked from the rest.
    let covered = |i: usize| {
        loaded.iter().any(|&l| {
            hits[i]
                .iter()
                .zip(&hits[l])
                .all(|(left_out, held)| held >= left_out)
        })
    };
    let mut unseen: Vec<usize> = (0..found.len())
        .filter(|&i| scores[i] <= cut && !covered(i))
        .collect();
    let tied = unseen.len();
    // the best of them fill what room is left, so that a question about them is recognised as one about a table
    unseen.sort_by(|&a, &b| scores[b].total_cmp(&scores[a]));
    unseen.truncate(LOAD_LIMIT - loaded.len());
    let mut chosen = loaded;
    chosen.extend(unseen);
    chosen.sort_unstable();
    Narrowed {
        tables: chosen.into_iter().map(|i| found[i]).collect(),
        tied,
    }
}

/// Every word of the file's name is said.
fn names_file(asked: &[String], info: &TableInfo) -> bool {
    let file = info.source_name.to_lowercase();
    let stem = words(
        file.rsplit_once('.')
            .map_or(file.as_str(), |(stem, _)| stem),
    );
    !stem.is_empty() && stem.iter().all(|w| asked.iter().any(|a| same(a, w)))
}

/// The tables [`narrow`] loads.
pub fn shortlist<'a>(question: &str, tables: &'a [TableInfo]) -> Vec<&'a TableInfo> {
    narrow(question, tables).tables
}

/// Which words of a question one table explains.
pub(super) struct Account {
    /// The question names a row, a period of one, a period column, the column that names rows, or the file itself.
    pub about_table: bool,
    pub claimed: BTreeSet<usize>,
    /// The claimed words that matched a column heading.
    pub measures: BTreeSet<usize>,
    pub numeric: bool,
}

pub(super) fn account(asked: &[String], table: &Table) -> Account {
    let view = View::new(table);
    let mut claimed = vec![false; asked.len()];
    let values = named_values(&view, asked, &mut claimed);
    let headed = headed_columns(&view, asked, &mut claimed);
    let periods = named_periods(&view, asked, &mut claimed);
    let mut found = measures(&view, asked, &claimed);
    let about_rows = values.as_ref().map_or(true, |v| !v.is_empty())
        || periods.as_ref().is_ok_and(|p| !p.is_empty())
        || !headed.is_empty();
    found.extend(headed);
    let measured: BTreeSet<usize> = found.iter().flat_map(|m| m.matched.clone()).collect();
    for &i in &measured {
        claimed[i] = true;
    }
    let cues = intent::cues(asked, &mut claimed);
    let said = |w: &String| asked.iter().any(|a| same(a, w));
    let file = table.info.source_name.to_lowercase();
    let stem = words(
        file.rsplit_once('.')
            .map_or(file.as_str(), |(stem, _)| stem),
    );
    let names_file = !stem.is_empty() && stem.iter().all(said);
    let names_label = view
        .label
        .is_some_and(|c| view.columns[c].name.iter().any(said));
    let says_table = asked
        .iter()
        .any(|w| matches!(w.as_str(), "table" | "spreadsheet" | "csv" | "sheet"));
    Account {
        about_table: about_rows || names_file || names_label || says_table,
        claimed: (0..asked.len()).filter(|&i| claimed[i]).collect(),
        measures: measured,
        numeric: cues.any() || cues.how_much,
    }
}

/// What one table makes of the question.
struct Reading {
    /// How many words the table accounts for; the best reading wins and equals are a clarification.
    score: usize,
    outcome: Outcome,
}

pub(super) enum Outcome {
    Plan(Box<Plan>),
    Choose(Vec<Candidate>),
    Clarify(String),
    Unsupported(String),
    Nothing,
}

fn headerless(table: &Table) -> bool {
    table.file.as_ref().is_some_and(|f| f.headerless)
}

/// Figures are asked for, or a sum, a count or a comparison.
fn numeric(asked: &[String]) -> bool {
    let cues = intent::cues(asked, &mut vec![false; asked.len()]);
    cues.any() || cues.how_much
}

/// Whether the question is about a table whose column names are unknown: it names the file and asks for figures or says
/// it is a table, or (when no other table reads it) names a value of the rows or asks for a figure of "the column".
fn about_headerless(asked: &[String], table: &Table, unread_elsewhere: bool) -> bool {
    let file = table.info.source_name.to_lowercase();
    let stem = words(
        file.rsplit_once('.')
            .map_or(file.as_str(), |(stem, _)| stem),
    );
    let names_file = !stem.is_empty() && stem.iter().all(|w| asked.iter().any(|a| same(a, w)));
    let says_table = asked.iter().any(|w| {
        matches!(
            w.as_str(),
            "table" | "spreadsheet" | "csv" | "sheet" | "column"
        )
    });
    let numeric = numeric(asked);
    if names_file && (numeric || says_table) {
        return true;
    }
    // a question for an explanation is answered from text, as for any other table
    let explains = asked
        .iter()
        .any(|w| matches!(w.as_str(), "why" | "explain" | "describe") || intent::prose(w));
    if !unread_elsewhere || explains && !numeric {
        return false;
    }
    let values = named_values(&View::new(table), asked, &mut vec![false; asked.len()]);
    values.map_or(true, |v| !v.is_empty()) || numeric && says_table
}

/// A question for figures whose whole scope is files with unnamed columns: there is nothing else it could be about, and
/// it is not to be answered from their passages.
pub fn headerless_scope<'a>(
    question: &str,
    tables: &[Table],
    versions: impl IntoIterator<Item = &'a String>,
) -> Option<String> {
    let mut versions = versions.into_iter().peekable();
    let only = versions.peek().is_some()
        && versions.all(|v| {
            tables
                .iter()
                .any(|t| t.info.version_id == *v && headerless(t))
        });
    (only && numeric(&words(question)))
        .then(|| tables.iter().find_map(|t| t.file.as_ref()?.refused.clone()))
        .flatten()
}

pub fn decide(question: &str, tables: &[Table]) -> Decision {
    let asked = words(question);
    let headed = decide_headed(question, &asked, tables);
    // another table that only offers its figures for the model to pick from, without the question naming anything of
    // it, has not read the question
    let unread = match headed {
        Decision::NotApplicable => true,
        Decision::Choose(_) => !tables
            .iter()
            .any(|t| !headerless(t) && account(&asked, t).about_table),
        _ => false,
    };
    let refusal = tables
        .iter()
        .filter(|t| headerless(t) && about_headerless(&asked, t, unread))
        .find_map(|t| t.file.as_ref()?.refused.clone());
    refusal.map_or(headed, Decision::Unsupported)
}

/// The decision over the tables whose columns are known; the others never compete with them.
fn decide_headed(question: &str, asked: &[String], tables: &[Table]) -> Decision {
    let readings: Vec<(&Table, Reading)> = tables
        .iter()
        .filter(|t| !headerless(t))
        .map(|t| (t, read(asked, t)))
        .collect();
    let rank = |r: &Reading| match r.outcome {
        Outcome::Nothing => 0,
        Outcome::Choose(_) => 1,
        _ => 2,
    };
    let Some(best) = readings.iter().map(|(_, r)| (rank(r), r.score)).max() else {
        return Decision::NotApplicable;
    };
    if best.0 == 0 {
        return Decision::NotApplicable;
    }
    if best.0 == 1 {
        let candidates: Vec<Candidate> = readings
            .into_iter()
            .filter_map(|(_, r)| match r.outcome {
                Outcome::Choose(c) => Some(c),
                _ => None,
            })
            .flatten()
            .collect();
        if candidates.len() > MAX_CANDIDATES {
            return Decision::Clarify(
                "several figures could be meant; name the column and the file".into(),
            );
        }
        return Decision::Choose(Box::new(select::selection(question, candidates)));
    }
    let mut top: Vec<(&Table, Reading)> = readings
        .into_iter()
        .filter(|(_, r)| (rank(r), r.score) == best)
        .collect();
    if top.len() > 1 {
        let names: BTreeSet<String> = top
            .iter()
            .map(|(t, _)| clean(&t.info.source_name))
            .collect();
        return Decision::Clarify(format!(
            "more than one table could be meant ({}); say which",
            names.into_iter().collect::<Vec<_>>().join(", ")
        ));
    }
    match top.remove(0).1.outcome {
        Outcome::Plan(plan) => Decision::Plan(*plan),
        Outcome::Clarify(why) => Decision::Clarify(why),
        Outcome::Unsupported(why) => Decision::Unsupported(why),
        Outcome::Choose(_) | Outcome::Nothing => Decision::NotApplicable,
    }
}

/// The first unclaimed run of question words that spells `phrase`.
fn find(asked: &[String], claimed: &[bool], phrase: &[String]) -> Option<usize> {
    if phrase.is_empty() || phrase.len() > asked.len() {
        return None;
    }
    (0..=asked.len() - phrase.len()).find(|&at| {
        phrase
            .iter()
            .enumerate()
            .all(|(i, w)| !claimed[at + i] && same(&asked[at + i], w))
    })
}

#[derive(Debug, Clone)]
pub(super) struct Named {
    pub at: usize,
    pub column: usize,
    pub rows: BTreeSet<usize>,
    pub said: String,
    pub period: Option<Period>,
    /// A quarter or half read from its month rows: it has a figure only as a total of them.
    pub summed: bool,
}

/// A period as written in an answer: "February", "Q1", "2025".
fn as_said(words: &[String]) -> String {
    words
        .iter()
        .map(|w| {
            let named = period::month_number(w).is_some() || w.starts_with(['q', 'h']);
            let mut chars = w.chars();
            match chars.next().filter(|_| named) {
                Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(),
                None => w.clone(),
            }
        })
        .collect::<Vec<_>>()
        .join(" ")
}

/// The months a quarter or half year is made of.
fn months_of(part: Part) -> Option<std::ops::RangeInclusive<u8>> {
    match part {
        Part::Quarter(q) => Some(q * 3 - 2..=q * 3),
        Part::Half(h) => Some(h * 6 - 5..=h * 6),
        _ => None,
    }
}

/// Whether two words differ by one letter typed wrong, left out, added or swapped with its neighbour.
fn one_slip(a: &str, b: &str) -> bool {
    let (a, b): (Vec<char>, Vec<char>) = (a.chars().collect(), b.chars().collect());
    let start = a.iter().zip(&b).take_while(|(x, y)| x == y).count();
    let end = a[start..]
        .iter()
        .rev()
        .zip(b[start..].iter().rev())
        .take_while(|(x, y)| x == y)
        .count();
    let (x, y) = (&a[start..a.len() - end], &b[start..b.len() - end]);
    match (x.len(), y.len()) {
        (1, 0) | (0, 1) | (1, 1) => true,
        (2, 2) => x[0] == y[1] && x[1] == y[0],
        _ => false,
    }
}

/// The reason with the row name or heading the unknown word was probably meant to be.
fn suggesting(why: String, view: &View, word: &str) -> String {
    if word.len() < 4 || word.chars().any(|c| c.is_ascii_digit()) {
        return why;
    }
    let rows = view.table.rows.iter().flat_map(|row| {
        (0..view.columns.len())
            .filter(|&c| view.columns[c].kind == Kind::Label)
            .map(move |c| cell(row, c))
    });
    let mut printed = view
        .table
        .info
        .columns
        .iter()
        .map(String::as_str)
        .chain(rows)
        .flat_map(|t| t.split_whitespace());
    match printed.find(|p| one_slip(&p.to_lowercase(), word)) {
        Some(meant) => format!("{why}; did you mean {:?}?", clean(meant)),
        None => why,
    }
}

/// Rows the question names by a printed value. Longer values claim their words first.
fn named_values(view: &View, asked: &[String], claimed: &mut [bool]) -> Result<Vec<Named>, String> {
    let mut values: Vec<(Vec<String>, usize, String)> = Vec::new();
    for (column, c) in view.columns.iter().enumerate() {
        if !matches!(c.kind, Kind::Label | Kind::Period) {
            continue;
        }
        for row in &view.table.rows {
            if view.total_label(row)
                || (c.kind == Kind::Period && view.period(row, column).is_some())
            {
                continue;
            }
            let text = cell(row, column).trim();
            let phrase = words(text);
            let filler_only = phrase.iter().all(|w| intent::filler(w));
            if !filler_only && !values.iter().any(|(p, c, _)| *c == column && *p == phrase) {
                values.push((phrase, column, text.to_string()));
            }
        }
    }
    values.sort_by(|a, b| b.0.len().cmp(&a.0.len()).then_with(|| a.cmp(b)));
    let mut found: Vec<Named> = Vec::new();
    for (phrase, column, text) in values {
        let rows: BTreeSet<usize> = view
            .table
            .rows
            .iter()
            .enumerate()
            .filter(|(_, r)| words(cell(r, column)) == phrase)
            .map(|(i, _)| i)
            .collect();
        if let Some(at) = find(asked, claimed, &phrase) {
            claimed[at..at + phrase.len()].fill(true);
            found.push(Named {
                at,
                column,
                rows,
                said: text,
                period: None,
                summed: false,
            });
        } else if let Some(other) = found
            .iter()
            .find(|n| words(&n.said) == phrase && n.column != column)
        {
            if other.rows != rows {
                return Err(format!(
                    "{:?} appears in more than one column; say which is meant",
                    clean(&text)
                ));
            }
        }
    }
    Ok(found)
}

/// Rows the question names by month, quarter, half or year. `Err` when a period it names cannot be found or fixed.
fn named_periods(
    view: &View,
    asked: &[String],
    claimed: &mut [bool],
) -> Result<Vec<Named>, String> {
    let columns: Vec<usize> = (0..view.columns.len())
        .filter(|&i| view.columns[i].kind == Kind::Period)
        .collect();
    let headings: Vec<String> = view
        .table
        .info
        .columns
        .iter()
        .chain([&view.table.info.name, &view.table.info.source_name])
        .flat_map(|t| words(t))
        .collect();
    let mut found = Vec::new();
    let mut at = 0;
    while at < asked.len() {
        let Some((wanted, used)) = period::at(asked, at).filter(|_| !claimed[at]) else {
            at += 1;
            continue;
        };
        let said = as_said(&asked[at..at + used]);
        let mut rows = BTreeSet::new();
        let mut years = BTreeSet::new();
        let mut column = None;
        let mut undated = false;
        for &c in &columns {
            for (i, row) in view.table.rows.iter().enumerate() {
                let Some(held) = view
                    .operand_period(row, c)
                    .filter(|_| !view.total_label(row))
                else {
                    continue;
                };
                let matches = if wanted.part == Part::Year {
                    held.year == wanted.year
                } else {
                    held.part == wanted.part
                        && (held.year == wanted.year
                            || held.year.is_none()
                            || wanted.year.is_none())
                };
                if matches {
                    rows.insert(i);
                    years.extend(held.year);
                    undated |= held.year.is_none();
                    column = Some(c);
                }
            }
            if column.is_some() {
                break;
            }
        }
        // a quarter or half over monthly rows, only when every one of its months is there
        let mut summed = false;
        if let Some(months) = months_of(wanted.part).filter(|_| column.is_none()) {
            for &c in &columns {
                let mut seen = BTreeSet::new();
                for (i, row) in view.table.rows.iter().enumerate() {
                    let Some(held) = view
                        .operand_period(row, c)
                        .filter(|_| !view.total_label(row))
                    else {
                        continue;
                    };
                    let same_year =
                        held.year == wanted.year || held.year.is_none() || wanted.year.is_none();
                    match held.part {
                        Part::Month(m) if months.contains(&m) && same_year => {
                            rows.insert(i);
                            years.extend(held.year);
                            undated |= held.year.is_none();
                            seen.insert(m);
                        }
                        _ => {}
                    }
                }
                if seen.len() == months.clone().count() {
                    column = Some(c);
                    summed = true;
                    break;
                }
                rows.clear();
                years.clear();
                undated = false;
            }
        }
        // a year the rows do not carry must be one the file or a heading names, and no other
        if let Some(year) = wanted.year.filter(|_| undated || column.is_none()) {
            let stated: BTreeSet<u16> = headings.iter().filter_map(|w| period::year(w)).collect();
            if stated.iter().any(|&y| y != year) && !stated.contains(&year) {
                return Err(format!("the table is for another year than {year}"));
            }
            if !stated.contains(&year) {
                return Err(format!("the table does not show that it covers {year}"));
            }
            if column.is_none() && wanted.part == Part::Year {
                claimed[at..at + used].fill(true);
                at += used;
                continue;
            }
        }
        let Some(column) = column else {
            return Err(format!("no row covers {said:?}"));
        };
        if wanted.year.is_none() && years.len() > 1 {
            return Err(format!("{said:?} occurs in more than one year; say which"));
        }
        claimed[at..at + used].fill(true);
        found.push(Named {
            at,
            column,
            rows,
            said,
            period: Some(Period {
                year: wanted.year.or_else(|| years.first().copied()),
                part: wanted.part,
            }),
            summed,
        });
        at += used;
    }
    Ok(found)
}

pub(super) struct Measure {
    pub column: usize,
    /// Where the question names it.
    pub at: usize,
    pub full: bool,
    pub matched: BTreeSet<usize>,
}

/// A file named in full ("Harbor Menu Prices") is not also a column ("Price") when another column is asked about.
fn claim_file_name(view: &View, asked: &[String], claimed: &mut [bool]) {
    let file = view.table.info.source_name.to_lowercase();
    let stem = words(
        file.rsplit_once('.')
            .map_or(file.as_str(), |(stem, _)| stem),
    );
    let Some(at) = find(asked, claimed, &stem).filter(|_| stem.len() > 1) else {
        return;
    };
    let mut without = claimed.to_vec();
    without[at..at + stem.len()].fill(true);
    if !measures(view, asked, &without).is_empty() {
        claimed.copy_from_slice(&without);
    }
}

/// Figure columns whose heading words the question uses. Among overlapping headings the fullest match wins; headings
/// that tie on the same words are all returned.
fn measures(view: &View, asked: &[String], claimed: &[bool]) -> Vec<Measure> {
    let mut found = Vec::new();
    for (column, c) in view.columns.iter().enumerate() {
        if c.kind != Kind::Figure {
            continue;
        }
        let name: Vec<&String> = c.name.iter().filter(|w| !intent::filler(w)).collect();
        let matched: BTreeSet<usize> = name
            .iter()
            .filter_map(|w| (0..asked.len()).find(|&i| !claimed[i] && same(&asked[i], w)))
            .collect();
        // a heading is not named by the operation word it happens to share ("total", "average")
        let telling = matched.iter().any(|&i| {
            !matches!(
                asked[i].as_str(),
                "total" | "number" | "count" | "average" | "percent"
            )
        });
        // only a generic word of the heading may go unsaid
        let full = !name.is_empty()
            && name.iter().all(|w| {
                matches!(w.as_str(), "total" | "amount" | "value" | "figure")
                    || matched.iter().any(|&i| same(&asked[i], w))
            });
        if let Some(&at) = matched.first().filter(|_| telling || full) {
            found.push(Measure {
                column,
                at,
                full,
                matched,
            });
        }
    }
    let beaten: Vec<usize> = found
        .iter()
        .filter(|a| {
            found.iter().any(|b| {
                a.column != b.column
                    && a.matched.is_subset(&b.matched)
                    && (a.matched.len() < b.matched.len() && (b.full || !a.full)
                        || a.matched == b.matched && b.full && !a.full)
            })
        })
        .map(|m| m.column)
        .collect();
    found.retain(|m| !beaten.contains(&m.column));
    found.sort_by_key(|m| m.at);
    found
}

fn headed_columns(view: &View, asked: &[String], claimed: &mut [bool]) -> Vec<Measure> {
    let mut found = Vec::new();
    for (column, c) in view.columns.iter().enumerate() {
        if c.headed.is_none() {
            continue;
        }
        let name = period_words(&view.table.info.columns[column]);
        // two columns headed by the same period both match, and are then asked about
        if let Some(at) = find(asked, claimed, &name) {
            found.push(Measure {
                column,
                at,
                full: true,
                matched: (at..at + name.len()).collect(),
            });
        }
    }
    for m in &found {
        for &i in &m.matched {
            claimed[i] = true;
        }
    }
    found
}

fn light_verb_before_superlative(asked: &[String], i: usize) -> bool {
    let after = if asked.get(i + 1).is_some_and(|w| w == "the") {
        i + 2
    } else {
        i + 1
    };
    matches!(
        asked[i].as_str(),
        "handled" | "processed" | "sold" | "recorded" | "reported"
    ) && asked.get(after).is_some_and(|w| {
        matches!(
            w.as_str(),
            "most" | "fewest" | "least" | "highest" | "lowest" | "largest" | "smallest"
        )
    })
}

/// A comparison with a number that no plan here expresses.
fn unread_threshold(asked: &[String], claimed: &[bool]) -> bool {
    (1..asked.len()).any(|i| {
        !claimed[i]
            && asked[i].starts_with(|c: char| c.is_ascii_digit())
            && matches!(
                asked[i - 1].as_str(),
                "over"
                    | "above"
                    | "below"
                    | "under"
                    | "than"
                    | "least"
                    | "most"
                    | "exceeding"
                    | "exceeds"
            )
    })
}

fn read(asked: &[String], table: &Table) -> Reading {
    let view = View::new(table);
    let mut claimed = vec![false; asked.len()];
    let nothing = |score| Reading {
        score,
        outcome: Outcome::Nothing,
    };
    let values = named_values(&view, asked, &mut claimed);
    // a column headed by a period is named before the same words are read as a row's period
    let headed = headed_columns(&view, asked, &mut claimed);
    let periods = named_periods(&view, asked, &mut claimed);
    claim_file_name(&view, asked, &mut claimed);
    let spoken: Vec<(usize, usize)> = values
        .iter()
        .chain(&periods)
        .flatten()
        .map(|n| (n.at, n.said.split_whitespace().count()))
        .collect();
    let left_out = refine::exclusions(asked, &mut claimed, &spoken);
    let mut without: Vec<Named> = Vec::new();
    let mut keep = |named: Result<Vec<Named>, String>| {
        named.map(|list| {
            let (excluded, kept): (Vec<Named>, Vec<Named>) =
                list.into_iter().partition(|n| left_out.contains(&n.at));
            without.extend(excluded);
            kept
        })
    };
    let values = keep(values);
    let periods = keep(periods);
    let mut measures = measures(&view, asked, &claimed);
    measures.extend(headed);
    measures.sort_by_key(|m| m.at);
    for m in &measures {
        for &i in &m.matched {
            claimed[i] = true;
        }
    }
    let engaged = !measures.is_empty()
        || values.as_ref().is_ok_and(|v| !v.is_empty())
        || periods.as_ref().is_ok_and(|p| !p.is_empty())
        || !without.is_empty();
    let thresholds = match threshold::find(asked, &claimed) {
        Ok(found) => found,
        Err(why) if engaged => {
            return Reading {
                score: claimed.iter().filter(|c| **c).count(),
                outcome: Outcome::Unsupported(why.into()),
            }
        }
        Err(_) => vec![],
    };
    for t in &thresholds {
        claimed[t.start..t.end].fill(true);
    }
    // a column of percentages is asked for by name: "percentage" then says nothing about a share
    let percentages = measures.iter().any(|m| {
        view.columns[m.column].unit.percent
            || table
                .rows
                .first()
                .is_some_and(|r| view.unit(r, m.column).is_ok_and(|u| u.percent))
    });
    let share = (engaged && !percentages)
        .then(|| refine::share(asked, &mut claimed))
        .flatten();
    let rank = match refine::ranking(asked, &mut claimed) {
        Ok(found) => found,
        Err(why) => {
            return Reading {
                score: claimed.iter().filter(|c| **c).count(),
                outcome: Outcome::Unsupported(why.into()),
            }
        }
    };
    let cues = intent::cues(asked, &mut claimed);
    let numeric =
        cues.any() || cues.how_much || !thresholds.is_empty() || share.is_some() || rank.is_some();
    // "how many months", "number of rows": the rows themselves are counted
    let counted_rows = (2..asked.len()).any(|i| {
        matches!(
            (asked[i - 2].as_str(), asked[i - 1].as_str()),
            ("how", "many") | ("number", "of")
        ) && (names_rows(&view, &asked[i]) || asked[i] == "rows")
    });
    let grouping = group::find(&view, asked, &cues, !measures.is_empty(), counted_rows);
    if let Some(Ok((_, said))) = &grouping {
        for &i in said {
            claimed[i] = true;
        }
    }
    // words that name the table or what its rows are
    let around: Vec<String> = table
        .info
        .columns
        .iter()
        .chain([&table.info.name, &table.info.source_name])
        .flat_map(|t| words(t))
        .collect();
    let mut row_noun = false;
    for i in 0..asked.len() {
        if !claimed[i]
            && around.iter().any(|w| same(w, &asked[i]))
            && period::year(&asked[i]).is_none()
        {
            claimed[i] = true;
            row_noun |= view
                .label
                .is_some_and(|c| view.columns[c].name.iter().any(|w| same(w, &asked[i])));
        }
    }
    // "sold the fewest Units": the verb adds nothing once the column is named in full. A column named only in part keeps
    // it unread, so "sold" is never answered from "Units Returned".
    if !measures.is_empty() && measures.iter().all(|m| m.full) {
        for i in 0..asked.len() {
            claimed[i] |= light_verb_before_superlative(asked, i);
        }
    }
    let score = claimed.iter().filter(|c| **c).count();
    let outcome = |outcome| Reading { score, outcome };
    let explains = asked
        .iter()
        .any(|w| matches!(w.as_str(), "why" | "explain" | "describe"));
    if explains || asked.iter().any(|w| intent::prose(w)) && !cues.any() {
        return nothing(score);
    }
    if !engaged && !(numeric && !measures_absent_and_empty(&view)) {
        return nothing(score);
    }
    let unsupported = (0..asked.len())
        .filter(|&i| !claimed[i])
        .find_map(|i| intent::unsupported(&asked[i]));
    let unknown: Vec<usize> = (0..asked.len())
        .filter(|&i| {
            !claimed[i] && !intent::filler(&asked[i]) && intent::unsupported(&asked[i]).is_none()
        })
        .collect();
    if let Some(why) = unsupported.or_else(|| {
        unread_threshold(asked, &claimed).then_some("a threshold condition is not supported")
    }) {
        return if engaged {
            outcome(Outcome::Unsupported(why.into()))
        } else {
            nothing(score)
        };
    }
    // why a period was not read says more than that one of its words matched nothing
    if let Err(why) = &periods {
        if engaged && (numeric || !measures.is_empty()) {
            return outcome(Outcome::Clarify(why.clone()));
        }
    }
    let conditional = |i: usize| {
        let mut before = i;
        while before > 0 && matches!(asked[before - 1].as_str(), "the" | "a" | "an") {
            before -= 1;
        }
        before > 0 && intent::introduces_condition(&asked[before - 1])
    };
    let has_digit = |i: usize| asked[i].chars().any(|c| c.is_ascii_digit());
    if let Some(&i) = unknown.iter().find(|&&i| has_digit(i) || conditional(i)) {
        return if engaged && numeric_or_rows(&cues, &values, &periods) {
            outcome(Outcome::Clarify(suggesting(
                format!("nothing in the table matches {:?}", asked[i]),
                &view,
                &asked[i],
            )))
        } else {
            nothing(score)
        };
    }
    let (values, periods) = match (values, periods) {
        (Ok(v), Ok(p)) => (v, p),
        (Err(why), _) | (_, Err(why)) => {
            return if engaged && (numeric || !measures.is_empty()) {
                outcome(Outcome::Clarify(why))
            } else {
                nothing(score)
            }
        }
    };
    if let Some(part) = periods.iter().find(|p| p.summed) {
        if !cues.sum {
            return if engaged {
                outcome(Outcome::Clarify(format!(
                    "the table lists months; ask for the total to add up {}",
                    part.said
                )))
            } else {
                nothing(score)
            };
        }
    }
    if !unknown.is_empty() {
        // an enumerated reading would drop the condition or the grouping
        if measures.is_empty()
            && thresholds.is_empty()
            && without.is_empty()
            && share.is_none()
            && rank.is_none()
            && grouping.is_none()
            && unknown.len() <= MAX_UNKNOWN_FOR_MODEL
            && (numeric || engaged)
        {
            let values = match partly_named(&view, asked, &unknown, values, &periods) {
                Ok(values) => values,
                Err(why) => return outcome(Outcome::Clarify(why)),
            };
            let candidates = enumerate(&view, &cues, &values, &periods);
            return if candidates.is_empty() {
                nothing(score)
            } else {
                outcome(Outcome::Choose(candidates))
            };
        }
        return if !measures.is_empty() && numeric {
            outcome(Outcome::Clarify(suggesting(
                format!("{:?} is not something the table states", asked[unknown[0]]),
                &view,
                &asked[unknown[0]],
            )))
        } else {
            nothing(score)
        };
    }
    let spans: Vec<(usize, usize)> = measures
        .iter()
        .map(|m| (m.at, m.matched.iter().next_back().map_or(m.at, |l| l + 1)))
        .collect();
    let added = measures.len() > 1
        && cues.sum
        && thresholds.is_empty()
        && share.is_none()
        && measures.iter().all(|m| m.full)
        && refine::adds_columns(asked, &spans);
    if !thresholds.is_empty()
        || grouping.is_some()
        || !without.is_empty()
        || share.is_some()
        || rank.is_some()
        || added
    {
        if !engaged && !(numeric && (grouping.is_some() || rank.is_some())) {
            return nothing(score);
        }
        let asked_for = Asked {
            view: &view,
            asked,
            cues: &cues,
            measures: &measures,
            values: &values,
            periods: &periods,
            without: &without,
            thresholds: &thresholds,
            counted_rows,
        };
        let built = match (share, rank) {
            (Some(_), Some(_)) => Err(Outcome::Unsupported(
                "a share and a ranking at once are not supported".into(),
            )),
            (Some(share), None) if grouping.is_none() => asked_for.share(share),
            (Some(_), None) => Err(Outcome::Unsupported(
                "shares per group are not supported".into(),
            )),
            (None, Some(rank)) => asked_for.ranked(rank),
            (None, None) if added => asked_for.added_columns(),
            (None, None) => asked_for.conditioned(grouping),
        };
        return outcome(match built {
            Ok(plan) => match view.unreadable() {
                Some(why) => Outcome::Unsupported(why),
                None => Outcome::Plan(Box::new(plan)),
            },
            Err(other) => other,
        });
    }
    // two figures added only when the words say so
    if measures.len() > 1 && cues.sum && !cues.difference && !cues.compare && !cues.percent {
        return outcome(Outcome::Clarify(
            "say whether you want each total separately or the columns added together".into(),
        ));
    }
    // "by region" asks for one figure per group
    let grouped = (1..asked.len()).any(|i| asked[i - 1] == "by" && names_rows(&view, &asked[i]));
    // "how many months had sales" counts rows that meet a condition; it does not add the figures up
    if grouped || counted_rows && !measures.is_empty() {
        return if engaged {
            outcome(Outcome::Unsupported(
                "grouping and conditional counting are not supported".into(),
            ))
        } else {
            nothing(score)
        };
    }
    let columns: Vec<usize> = measures.iter().map(|m| m.column).collect();
    // two headings matched by the very same words cannot be told apart
    if measures.iter().any(|a| {
        measures
            .iter()
            .any(|b| a.column != b.column && a.matched == b.matched)
    }) {
        let names: Vec<String> = columns
            .iter()
            .map(|&c| clean(&table.info.columns[c]))
            .collect();
        return outcome(Outcome::Clarify(format!(
            "which column is meant: {}?",
            names.join(" or ")
        )));
    }
    // a heading only partly said ("sales" for "Sales Returns") is a judgment, not a rule
    if measures.iter().any(|m| !m.full) {
        let candidates: Vec<Candidate> = match cues.operation(true) {
            Ok(op) if view.unreadable().is_none() => columns
                .iter()
                .filter_map(|&c| assemble(&view, op, &cues, &[c], &values, &periods).ok())
                .map(|plan| select::candidate(&view, plan))
                .collect(),
            _ => vec![],
        };
        return match candidates.len() {
            0 => nothing(score),
            1 => outcome(Outcome::Choose(candidates)),
            _ => outcome(Outcome::Clarify(format!(
                "which column is meant: {}?",
                columns
                    .iter()
                    .map(|&c| clean(&table.info.columns[c]))
                    .collect::<Vec<_>>()
                    .join(" or ")
            ))),
        };
    }
    if columns.is_empty() {
        let count = cues.count && (row_noun || asked.iter().any(|w| w == "rows"));
        if !count {
            let candidates = enumerate(&view, &cues, &values, &periods);
            return if candidates.is_empty() || !numeric {
                nothing(score)
            } else {
                outcome(Outcome::Choose(candidates))
            };
        }
    } else if !numeric && values.is_empty() && periods.is_empty() && table.rows.len() != 1 {
        return nothing(score);
    }
    match cues
        .operation(!columns.is_empty())
        .map_err(|why| Outcome::Unsupported(why.into()))
        .and_then(|op| assemble(&view, op, &cues, &columns, &values, &periods))
    {
        Ok(plan)
            if matches!(
                plan.operation,
                Operation::Count | Operation::Argmax | Operation::Argmin
            ) && repeats(&view, asked, &plan.cells) =>
        {
            outcome(if plan.operation == Operation::Count {
                Outcome::Unsupported("grouping rows is not supported".into())
            } else {
                Outcome::Unsupported(
                    "rows repeat for what you named: ask for the highest or lowest total per group, or name the \
single row you mean"
                        .into(),
                )
            })
        }
        Ok(plan) => outcome(match view.unreadable() {
            Some(why) => Outcome::Unsupported(why),
            None => Outcome::Plan(Box::new(plan)),
        }),
        Err(other) => outcome(other),
    }
}

fn names_rows(view: &View, word: &str) -> bool {
    view.columns.iter().any(|c| {
        matches!(c.kind, Kind::Label | Kind::Period) && c.name.iter().any(|w| same(w, word))
    })
}

/// A count of "regions", or the "region" with the most, is only a row-by-row question when no region repeats.
fn repeats(view: &View, asked: &[String], cells: &[Cell]) -> bool {
    view.columns.iter().enumerate().any(|(i, c)| {
        let mentioned = matches!(c.kind, Kind::Label | Kind::Period)
            && c.name.iter().any(|w| asked.iter().any(|a| same(a, w)));
        let mut seen = BTreeSet::new();
        mentioned
            && !cells.iter().all(|wanted| {
                view.table
                    .rows
                    .iter()
                    .find(|r| r.row_id == wanted.row_id)
                    .is_some_and(|r| seen.insert(fold(cell(r, i))))
            })
    })
}

fn measures_absent_and_empty(view: &View) -> bool {
    !view.columns.iter().any(|c| c.kind == Kind::Figure)
}

fn numeric_or_rows(
    cues: &Cues,
    values: &Result<Vec<Named>, String>,
    periods: &Result<Vec<Named>, String>,
) -> bool {
    cues.any()
        || cues.how_much
        || values.as_ref().map_or(true, |v| !v.is_empty())
        || periods.as_ref().map_or(true, |p| !p.is_empty())
}

/// The plans a model may choose among when no heading was named: the operation read from the words, over each figure column.
fn enumerate(view: &View, cues: &Cues, values: &[Named], periods: &[Named]) -> Vec<Candidate> {
    if view.unreadable().is_some() {
        return vec![];
    }
    let Ok(operation) = cues.operation(true) else {
        return vec![];
    };
    (0..view.columns.len())
        .filter(|&c| view.columns[c].kind == Kind::Figure)
        .filter_map(|c| assemble(view, operation, cues, &[c], values, periods).ok())
        .map(|plan| select::candidate(view, plan))
        .collect()
}

/// Words the question leaves unread that are part of a row's name ("lifting strops" for "Lifting strop 6 m") pick out
/// rows as surely as a whole name does, so no reading over every row may be offered. One such row is the only reading;
/// several, or words from different rows, are asked back.
fn partly_named(
    view: &View,
    asked: &[String],
    unknown: &[usize],
    mut values: Vec<Named>,
    periods: &[Named],
) -> Result<Vec<Named>, String> {
    let labels: Vec<usize> = (0..view.columns.len())
        .filter(|&c| view.columns[c].kind == Kind::Label)
        .collect();
    let rows: Vec<(usize, Vec<String>)> = view
        .table
        .rows
        .iter()
        .enumerate()
        .filter(|(_, row)| !view.total_label(row))
        .map(|(i, row)| {
            (
                i,
                labels.iter().flat_map(|&c| words(cell(row, c))).collect(),
            )
        })
        .collect();
    let holds = |held: &[String], i: usize| held.iter().any(|w| same(w, &asked[i]));
    let part: Vec<usize> = unknown
        .iter()
        .copied()
        .filter(|&i| rows.iter().any(|(_, held)| holds(held, i)))
        .collect();
    if part.is_empty() {
        return Ok(values);
    }
    let selected: Vec<&(usize, Vec<String>)> = rows
        .iter()
        .filter(|(r, _)| values.iter().all(|v| v.rows.contains(r)))
        .collect();
    let meant: Vec<usize> = selected
        .iter()
        .filter(|(_, held)| part.iter().all(|&i| holds(held, i)))
        .map(|(r, _)| *r)
        .collect();
    // every row in view is one of them, so nothing is left out or added
    if !meant.is_empty() && meant.len() == selected.len() {
        return Ok(values);
    }
    let said = part
        .iter()
        .map(|&i| asked[i].as_str())
        .collect::<Vec<_>>()
        .join(" ");
    let why = format!("{said:?} names only part of the rows; name the row as the file prints it");
    // A word the question holds besides these may say something else about the rows, so nothing is picked for it.
    if unknown
        .iter()
        .any(|i| !part.contains(i) && !only_says_listed(&asked[*i]))
    {
        return Err(why);
    }
    let (&[row], true, true) = (&meant[..], values.is_empty(), periods.is_empty()) else {
        return Err(why);
    };
    let Some(column) = labels.iter().copied().find(|&c| {
        words(cell(&view.table.rows[row], c))
            .iter()
            .any(|w| part.iter().any(|&i| same(w, &asked[i])))
    }) else {
        return Err(why);
    };
    // One word picks a row only where it is what the row is, not a word describing it ("order" in "Order handling").
    if part.len() == 1
        && !same(
            &head(&words(cell(&view.table.rows[row], column))),
            &asked[part[0]],
        )
    {
        return Err(why);
    }
    values.push(Named {
        at: part[0],
        column,
        rows: [row].into(),
        said: cell(&view.table.rows[row], column).trim().to_string(),
        period: None,
        summed: false,
    });
    Ok(values)
}

/// Words that say a row is on the document and nothing about which rows are meant. "paid", "delivered" or "returned"
/// could be a condition, so they are not among them.
fn only_says_listed(word: &str) -> bool {
    matches!(
        word,
        "billed"
            | "invoiced"
            | "charged"
            | "listed"
            | "ordered"
            | "shown"
            | "recorded"
            | "stated"
            | "invoice"
            | "document"
            | "file"
            | "table"
            | "sheet"
    )
}

/// What a row name names: its last word before any size ("strop" in "Lifting strop 6 m").
fn head(name: &[String]) -> String {
    name.iter()
        .take_while(|w| !w.chars().any(|c| c.is_ascii_digit()))
        .last()
        .cloned()
        .unwrap_or_default()
}

/// The rows the named values and periods select: any of the values of one column, and all columns together.
fn select_rows(view: &View, named: &[&Named]) -> Result<(Vec<usize>, Vec<String>), Outcome> {
    let columns: BTreeSet<usize> = named.iter().map(|n| n.column).collect();
    let mut rows: BTreeSet<usize> = (0..view.table.rows.len()).collect();
    let mut conditions = Vec::new();
    for column in columns {
        let here: Vec<&&Named> = named.iter().filter(|n| n.column == column).collect();
        let any: BTreeSet<usize> = here.iter().flat_map(|n| n.rows.iter().copied()).collect();
        rows.retain(|r| any.contains(r));
        let said: Vec<String> = here.iter().map(|n| clean(&n.said)).collect();
        conditions.push(format!(
            "{} is {}",
            clean(&view.table.info.columns[column]),
            said.join(" or ")
        ));
    }
    // every value the question names must be in the result, or it would be silently left out
    if let Some(lost) = named.iter().find(|n| n.rows.is_disjoint(&rows)) {
        return Err(Outcome::Clarify(format!(
            "no row has {:?} together with the rest of the question",
            clean(&lost.said)
        )));
    }
    Ok((rows.into_iter().collect(), conditions))
}

/// "January to March": the two ends become every month row between them.
fn expand_range(view: &View, periods: &mut Vec<Named>) -> Result<(), Outcome> {
    let [first, last] = &periods[..] else {
        return Err(Outcome::Clarify(
            "name the first and last period of the range".into(),
        ));
    };
    let (Some(a), Some(b)) = (first.period, last.period) else {
        return Ok(());
    };
    let step = |p: Period| match p.part {
        Part::Month(m) => Some((m, 12)),
        Part::Quarter(q) => Some((q, 4)),
        Part::Half(h) => Some((h, 2)),
        Part::Year => None,
    };
    let count = |p: Period| match step(p) {
        Some((n, per)) => p.year.map_or(0, i32::from) * per + i32::from(n),
        None => p.year.map_or(0, i32::from),
    };
    if !a.same_kind(&b) || a.year.is_some() != b.year.is_some() || count(a) >= count(b) {
        return Err(Outcome::Clarify(
            "that range of periods is not clear".into(),
        ));
    }
    let column = first.column;
    let mut rows = BTreeSet::new();
    let mut seen = BTreeSet::new();
    for (i, row) in view.table.rows.iter().enumerate() {
        let Some(held) = view
            .operand_period(row, column)
            .filter(|p| p.same_kind(&a) && !view.total_label(row))
        else {
            continue;
        };
        let held = Period {
            year: held.year.filter(|_| a.year.is_some()),
            part: held.part,
        };
        if (count(a)..=count(b)).contains(&count(held)) {
            rows.insert(i);
            seen.insert(count(held));
        }
    }
    if seen.len() as i32 != count(b) - count(a) + 1 {
        return Err(Outcome::Clarify(
            "the table does not hold every period of that range".into(),
        ));
    }
    let said = format!("{} to {}", first.said, last.said);
    *periods = vec![Named {
        at: first.at,
        column,
        rows,
        said,
        period: None,
        summed: false,
    }];
    Ok(())
}

pub(super) fn assemble(
    view: &View,
    operation: Operation,
    cues: &Cues,
    columns: &[usize],
    values: &[Named],
    periods: &[Named],
) -> Result<Plan, Outcome> {
    use Operation::*;
    let pairwise = matches!(operation, Difference | PercentChange | Compare);
    let mut periods = periods.to_vec();
    let ranged = cues.between || cues.to && (cues.from || periods.len() + values.len() >= 2);
    if ranged && !pairwise {
        if periods.len() == 2 {
            expand_range(view, &mut periods)?;
        } else if values.len() + periods.len() >= 2 && (cues.from || cues.between) {
            // the two ends of a range of names say nothing about what lies between them
            return Err(Outcome::Unsupported(
                "a range can only be read over months, quarters or years".into(),
            ));
        }
    }
    let table = &view.table;
    let row_id = |r: usize| table.rows[r].row_id.clone();
    let mut named: Vec<&Named> = values.iter().chain(&periods).collect();
    named.sort_by_key(|n| n.at);
    let mut excluded = Vec::new();
    let mut conditions = Vec::new();
    let cells: Vec<Cell> = if pairwise {
        match columns {
            [column] => {
                // two sides: the values of the one column that differs between them, the rest shared
                let mut by_column: std::collections::BTreeMap<usize, Vec<&Named>> =
                    Default::default();
                for n in &named {
                    by_column.entry(n.column).or_default().push(n);
                }
                let sides: Vec<&Vec<&Named>> =
                    by_column.values().filter(|v| v.len() == 2).collect();
                if sides.len() != 1 || by_column.values().any(|v| v.len() > 2) {
                    return Err(Outcome::Clarify(
                        "name exactly the two rows to compare".into(),
                    ));
                }
                let shared: Vec<&Named> = by_column
                    .values()
                    .filter(|v| v.len() == 1)
                    .map(|v| v[0])
                    .collect();
                let mut picked = Vec::new();
                for side in sides[0] {
                    let mut with = shared.clone();
                    with.push(side);
                    let (rows, said) = select_rows(view, &with)?;
                    let [row] = rows[..] else {
                        return Err(Outcome::Clarify(format!(
                            "{} rows match {:?}; say which one",
                            rows.len(),
                            clean(&side.said)
                        )));
                    };
                    conditions.push(said.join(" and "));
                    picked.push((row, side.period));
                }
                orient(&mut picked, &mut conditions, operation, cues)?;
                picked
                    .into_iter()
                    .map(|(r, _)| Cell {
                        row_id: row_id(r),
                        column: *column,
                    })
                    .collect()
            }
            [first, second] => {
                let (rows, said) = select_rows(view, &named)?;
                let [row] = rows[..] else {
                    return Err(Outcome::Clarify("say which one row is meant".into()));
                };
                conditions = said;
                let mut picked = vec![
                    (*first, view.columns[*first].headed),
                    (*second, view.columns[*second].headed),
                ];
                let mut ignored = vec![String::new(), String::new()];
                orient(&mut picked, &mut ignored, operation, cues)?;
                picked
                    .into_iter()
                    .map(|(column, _)| Cell {
                        row_id: row_id(row),
                        column,
                    })
                    .collect()
            }
            _ => return Err(Outcome::Clarify("name the two figures to compare".into())),
        }
    } else {
        let column = match (columns, operation) {
            ([], Count) => view.label.unwrap_or(0),
            ([one], _) => *one,
            _ => {
                return Err(Outcome::Unsupported(
                    "one column at a time can be calculated".into(),
                ))
            }
        };
        let (mut rows, said) = select_rows(view, &named)?;
        conditions = said;
        if operation == Lookup {
            if rows.len() != 1 || (named.is_empty() && table.rows.len() != 1) {
                return Err(Outcome::Clarify(if named.is_empty() {
                    "say which row is meant".into()
                } else {
                    format!(
                        "{} rows match; say which one, or ask for a total",
                        rows.len()
                    )
                }));
            }
        } else if named.is_empty() {
            // over every row: a bare period heading over line items would add unlike things
            if view.columns[column].headed.is_some() {
                return Err(Outcome::Clarify("say which line is meant".into()));
            }
            rows.retain(|&r| {
                let total = view.is_total(&table.rows[r], column);
                if total {
                    excluded.push(row_id(r));
                }
                !total
            });
        }
        rows.into_iter()
            .map(|r| Cell {
                row_id: row_id(r),
                column,
            })
            .collect()
    };
    if cells.is_empty() {
        return Err(Outcome::Clarify("no row matches the request".into()));
    }
    let mut required: Vec<String> = periods.iter().filter_map(|n| n.period?.key()).collect();
    let kinds: Vec<Option<Period>> = cells
        .iter()
        .map(|c| {
            table
                .rows
                .iter()
                .find(|r| r.row_id == c.row_id)
                .and_then(|r| view.operand_period(r, c.column))
                .filter(|p| p.year.is_some())
        })
        .collect();
    let comparable = periods.iter().all(|n| {
        n.period
            .is_some_and(|a| kinds.iter().all(|k| k.is_some_and(|b| a.same_kind(&b))))
    });
    if !comparable {
        required.clear();
    }
    Ok(Plan {
        table_id: table.info.table_id.clone(),
        version_id: table.info.version_id.clone(),
        operation,
        cells,
        label_column: view.label,
        conditions,
        excluded_totals: excluded,
        periods: required,
        grouping: None,
        listed: false,
        heading_chunk_ids: vec![],
        rank: None,
        part: vec![],
    })
}

/// The order of two sides. A change runs from the earlier (or the "from") side to the other; a difference or comparison
/// keeps the order the question names them in.
fn orient<T: Copy>(
    picked: &mut [(T, Option<Period>)],
    conditions: &mut [String],
    operation: Operation,
    cues: &Cues,
) -> Result<(), Outcome> {
    if !(cues.change || operation == Operation::PercentChange) {
        return Ok(());
    }
    let order = |p: &Option<Period>| p.and_then(|p| p.order());
    let base_first = if cues.from && cues.to {
        true
    } else {
        match (order(&picked[0].1), order(&picked[1].1)) {
            (Some(a), Some(b)) if a != b => a < b,
            _ => {
                return Err(Outcome::Clarify(
                    "say which figure the change is from and which it is to".into(),
                ))
            }
        }
    };
    // percent_change reads (base, new); difference reads (new, base)
    if base_first != (operation == Operation::PercentChange) {
        picked.swap(0, 1);
        conditions.swap(0, 1);
    }
    Ok(())
}

/// Folded text of a heading, the name of a measure in an operand.
pub fn measure_name(table: &Table, column: usize) -> String {
    fold(&table.info.columns[column])
}

#[cfg(test)]
mod narrowing {
    use super::*;

    fn info(n: usize, file: &str, value: &str) -> TableInfo {
        TableInfo {
            table_id: format!("t{n}"),
            version_id: format!("v{n}"),
            source_id: "s".into(),
            source_name: file.into(),
            name: "Table 1".into(),
            columns: vec!["Region".into(), "Sales".into()],
            row_count: 1,
            terms: std::sync::Arc::new([value.to_string()].into()),
        }
    }

    #[test]
    fn a_large_library_loads_only_the_tables_that_match_best_and_says_when_too_many_tie() {
        let mut tables: Vec<TableInfo> = (0..100)
            .map(|n| info(n, &format!("book{n}.csv"), "south"))
            .collect();
        tables.push(info(100, "other.csv", "north"));
        let found = narrow("What were the sales for the North region?", &tables);
        assert_eq!(found.tied, 0);
        assert_eq!(found.tables.len(), 1);
        assert_eq!(found.tables[0].table_id, "t100");

        let found = narrow("What were the sales for the South region?", &tables);
        assert_eq!((found.tied, found.tables.len()), (100, LOAD_LIMIT));

        let found = narrow("South sales in book7", &tables);
        assert_eq!(found.tied, 0);
        assert_eq!(found.tables[0].table_id, "t7");

        // the one table matching a rare word does not stand for many that match other words
        tables.push(info(101, "costs.csv", "total"));
        let found = narrow("total South sales", &tables);
        assert_eq!((found.tables.len(), found.tied), (LOAD_LIMIT, 100));
        assert!(found.tables.iter().any(|t| t.table_id == "t101"));

        // a small library is loaded as before
        assert_eq!(
            narrow("sales", &tables[..LOAD_LIMIT]).tables.len(),
            LOAD_LIMIT
        );
    }
}
