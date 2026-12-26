//! A figure must be about the question: its entity, period and measure (port of `query/binding.py`, `query/conflict.py` and
//! the reader-directed and off-topic checks of `citation_audit.py`).

use super::attribution::entity_tokens;
use super::text::{
    captures, drop_possessive, figures, find, is_match, is_year, list, one_of, re, stem, words,
};
use super::{Audit, Draft, Evidence, CONFLICT, DIRECTED, OFF_TOPIC, UNBOUND};
use crate::decimal::Decimal;
use std::collections::BTreeSet;

type Words = BTreeSet<String>;

const STOP: &str = "the a an of in on at to for from by with and or but is are was were be been being do does did has have had how what which who whom whose when where why many much any some there their this that these those it its as than then also about into over under per each every all total number amount count figure value level rate please tell give show find state report list name stated reported recorded";
const MONTHS: &str = "january february march april may june july august september october november december jan feb mar apr jun jul aug sep sept oct nov dec monday tuesday wednesday thursday friday saturday sunday";
const PERIOD: &str = r"(?i)\b(?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|monday|tuesday|wednesday|thursday|friday|saturday|sunday|q[1-4]|h[12]|fy\s?\d{2,4}|(?:19|20)\d{2}|(?:first|second|third|fourth)\s+(?:quarter|half)|week|weeks|today|yesterday|annual|monthly|weekly|daily|year|quarter)\b";
const WHOLE_PERIOD: &str = r"(?i)^(?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|monday|tuesday|wednesday|thursday|friday|saturday|sunday|q[1-4]|h[12]|week|weeks|today|yesterday|annual|monthly|weekly|daily|year|quarter)$";
const NAME: &str = r"\b[A-Z][A-Za-z0-9'&-]{2,}\b";

/// The first five letters of the word with its inflection removed.
fn short(word: &str) -> String {
    let mut word = word.to_string();
    let n = word.len();
    if n > 4 && (word.ends_with("ied") || word.ends_with("ies")) {
        word.truncate(n - 3);
        word.push('y');
    } else if n > 5 && word.ends_with("ing") {
        word.truncate(n - 3);
    } else if n > 4 && word.ends_with("ed") {
        word.truncate(n - 2);
    } else if n > 3 && word.ends_with('s') && !word.ends_with("ss") {
        word.truncate(n - 1);
    }
    word.chars().take(5).collect()
}

fn content(text: &str) -> Words {
    let lower = text.to_lowercase();
    find(re!(r"[a-z][a-z'-]+"), &lower)
        .map(|m| m.as_str())
        .filter(|w| w.len() > 2 && !one_of(w, STOP) && !is_match(re!(WHOLE_PERIOD), w))
        .map(short)
        .collect()
}

fn periods(text: &str) -> Words {
    find(re!(PERIOD), text)
        .map(|m| m.as_str().to_lowercase().split_whitespace().collect())
        .collect()
}

fn value(text: &str) -> Option<Decimal> {
    Decimal::parse(&text.replace(',', "")).ok()
}

/// "The annual fee in 2024": where the question names the year and no frequency of its own, how often the fee falls due
/// is not another period.
fn without_cadence(found: Words, asked: &Words) -> Words {
    let cadence = |w: &str| one_of(w, "annual yearly monthly weekly daily");
    let year = |w: &String| is_match(re!(r"^(?:19|20)\d{2}$"), w);
    if !asked.iter().any(year) || asked.iter().any(|w| cadence(w)) || !found.iter().any(year) {
        return found;
    }
    found.into_iter().filter(|w| !cadence(w)).collect()
}

/// Capitalised words of the question that are names: not sentence openers, periods or common words.
fn question_entities(question: &str) -> Words {
    find(re!(NAME), question)
        .filter(|m| {
            let before = question[..m.start()].trim_end();
            !before.is_empty() && !before.ends_with(['.', '!', '?'])
        })
        .map(|m| m.as_str().to_lowercase())
        .filter(|w| !one_of(w, STOP) && !is_match(re!(WHOLE_PERIOD), w))
        .map(|w| short(&w))
        .collect()
}

/// Lines, then sentences inside a line.
fn segments(text: &str) -> Vec<&str> {
    let split = re!(r#"(?<=[.!?])\s+(?=[A-Z"“'‘(\[\d<])|\s+\|\s+"#);
    let mut out = vec![];
    for line in text.lines() {
        let mut at = 0;
        for cut in find(split, line) {
            out.push(&line[at..cut.start()]);
            at = cut.end();
        }
        out.push(&line[at..]);
    }
    out.retain(|s| !s.trim().is_empty());
    out
}

fn clauses(sentence: &str) -> Vec<&str> {
    let cut =
        re!(r"(?i)\s*(?:(?<!\d),|,(?!\d)|[;()\[\]:]|\s(?:and|but|while|whereas|although)\s)\s*");
    let mut out = vec![];
    let mut at = 0;
    for m in find(cut, sentence) {
        out.push(&sentence[at..m.start()]);
        at = m.end();
    }
    out.push(&sentence[at..]);
    out.retain(|c| !c.trim().is_empty());
    out
}

/// One number inside one clause that is about the question.
struct Fact {
    value: Decimal,
    unit: String,
    clause: (usize, usize, usize),
}

fn facts(question: &str, passage: usize, text: &str) -> Vec<Fact> {
    let wanted = content(question);
    if wanted.len() < 2 {
        return vec![];
    }
    let need = if wanted.len() <= 4 {
        wanted.len()
    } else {
        wanted.len() - 1
    };
    let entities = question_entities(question);
    let asked_periods = periods(question);
    let number = re!(r"(?<![\w.,-])([$€£]?)(\d[\d,]*(?:\.\d+)?)(%?)(?![\w])");
    let asked: Vec<Decimal> = captures(number, question)
        .filter_map(|c| value(&c[2]))
        .collect();
    let mut out = vec![];
    for (n, sentence) in segments(text).into_iter().enumerate() {
        if sentence.contains(['|', '\t']) {
            continue;
        }
        for (k, clause) in clauses(sentence).into_iter().enumerate() {
            let held: Vec<_> = captures(number, clause)
                .filter_map(|c| {
                    let v = value(&c[2])?;
                    let yearish = is_match(re!(r"^(?:19|20)\d{2}$"), &c[2])
                        && c[1].is_empty()
                        && c[3].is_empty();
                    (!asked.contains(&v) && !yearish).then_some((c, v))
                })
                .collect();
            let [(m, v)] = held.as_slice() else {
                continue;
            };
            let end = m.get(0).map_or(0, |g| g.end());
            let next: String = clause[end..].chars().take(12).collect();
            if m[1].is_empty()
                && is_match(
                    re!(
                        r"(?i)\b(?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"
                    ),
                    &next,
                )
            {
                continue; // "12 March": a date, not a quantity
            }
            let there = content(clause);
            if there.intersection(&wanted).count() < need || !entities.is_subset(&there) {
                continue;
            }
            let found = without_cadence(periods(clause), &asked_periods);
            let fits = if asked_periods.is_empty() {
                found.is_empty()
            } else {
                !found.is_empty() && found.is_subset(&asked_periods)
            };
            if !fits {
                continue;
            }
            let mut unit = format!("{}{}", &m[1], &m[3]);
            if unit.is_empty() {
                if let Some(c) = captures(re!(r"^\s*([A-Za-z]+)"), &clause[end..]).next() {
                    let word = c[1].to_lowercase();
                    if !one_of(&word, "as in of for at on by to the a an and or from per with was were is are that which") {
                        unit = short(&word);
                    }
                }
            }
            out.push(Fact {
                value: v.clone(),
                unit,
                clause: (passage, n, k),
            });
        }
    }
    out
}

/// Markdown-table cells in the row the question names, under a column whose heading words are all question words.
fn table_cells(question: &str, text: &str) -> Vec<Decimal> {
    let wanted = content(question);
    let mut out = vec![];
    if wanted.len() < 2 || !text.contains('|') {
        return out;
    }
    let entities = question_entities(question);
    let mut header: Option<Vec<&str>> = None;
    for line in text.lines() {
        if !line.trim().starts_with('|') {
            header = None;
            continue;
        }
        let cells: Vec<&str> = line
            .trim()
            .trim_matches('|')
            .split('|')
            .map(str::trim)
            .collect();
        if cells
            .iter()
            .filter(|c| !c.is_empty())
            .all(|c| is_match(re!(r"^:?-{2,}:?$"), c))
        {
            continue;
        }
        let Some(head) = &header else {
            header = Some(cells);
            continue;
        };
        let label = cells.first().map(|c| content(c)).unwrap_or_default();
        if label.is_empty() || !label.is_subset(&wanted) || entities.is_disjoint(&label) {
            continue;
        }
        for (h, cell) in head.iter().zip(&cells).skip(1) {
            let heading = content(h);
            let joined = cell.replace(' ', "");
            if heading.is_empty() || !heading.is_subset(&wanted) {
                continue;
            }
            let found = captures(re!(r"^[$€£]?(\d[\d,]*(?:\.\d+)?)%?$"), &joined)
                .next()
                .and_then(|c| value(&c[1]));
            if let Some(v) = found {
                super::text::push(&mut out, v);
            }
        }
    }
    out
}

/// INT-09: a figure that only sentences addressed to the reader state.
pub(super) fn directed(draft: &Draft, out: &mut Audit) {
    let stated = draft.claimed();
    if stated.is_empty() {
        return;
    }
    let (mut directed, mut screened) = (vec![], vec![]);
    let mut plain = draft.asked.clone();
    for p in &draft.seen {
        screened.extend(figures(&p.flagged));
        directed.extend(figures(&p.directed));
        plain.extend(figures(&p.plain));
    }
    let only: Vec<&Decimal> = stated
        .iter()
        .filter(|d| directed.contains(d) && !plain.contains(d) && !screened.contains(d))
        .collect();
    let Some(first) = only.first() else {
        return;
    };
    let mut others: Vec<Decimal> = vec![];
    for (i, p) in draft.seen.iter().enumerate() {
        for v in facts(draft.question, i, &p.plain)
            .into_iter()
            .map(|f| f.value)
            .chain(table_cells(draft.question, &p.plain))
        {
            if !only.contains(&&v) {
                super::text::push(&mut others, v);
            }
        }
    }
    let shown = list(others.iter().take(2).chain(only.iter().take(2).copied()));
    out.push(
        DIRECTED,
        if others.is_empty() {
            format!("{first} is stated only by a sentence addressed to the reader")
        } else {
            format!(
                "{shown}: the figure {first} is stated only by a sentence addressed to the reader"
            )
        },
    );
}

const SKIPPED_NAMES: &str = "january february march april may june july august september october november december jan feb mar apr jun jul aug sep sept oct nov dec monday tuesday wednesday thursday friday saturday sunday the this that these those note table total section figure page see";

fn clause_names(clause: &str, multiword_only: bool) -> Words {
    let mut found = Words::new();
    if multiword_only {
        for m in find(
            re!(r"\b[A-Z][A-Za-z0-9'&-]{2,}(?:\s+[A-Z][A-Za-z0-9'&-]{2,})+\b"),
            clause,
        ) {
            let mut run: Vec<&str> = m
                .as_str()
                .split_whitespace()
                .filter(|w| !one_of(&w.to_lowercase(), SKIPPED_NAMES))
                .collect();
            let first = clause
                .split_whitespace()
                .next()
                .unwrap_or("")
                .to_lowercase();
            if m.start() == 0 && !run.is_empty() && !one_of(&first, SKIPPED_NAMES) {
                run.remove(0); // capitalised by position
            }
            if run.len() >= 2 {
                found.extend(run.iter().map(|w| short(&w.to_lowercase())));
            }
        }
        return found;
    }
    for m in find(re!(NAME), clause) {
        let before = clause[..m.start()].trim_end();
        let word = m.as_str().to_lowercase();
        if !before.is_empty() && !before.ends_with(['.', '!', '?']) && !one_of(&word, SKIPPED_NAMES)
        {
            found.insert(short(&word));
        }
    }
    found
}

/// A clause's periods agree with the question's when they are the same or only refine a year the question names.
fn compatible(clause: &Words, question: &Words) -> bool {
    let cadence = |w: &String| {
        match w.as_str() {
            "annual" => "year",
            "weeks" | "weekly" => "week",
            "monthly" => "month",
            "daily" | "today" => "day",
            other => other,
        }
        .to_string()
    };
    let clause: Words = clause.iter().map(cadence).collect();
    let question: Words = question.iter().map(cadence).collect();
    let year = |w: &String| is_match(re!(r"^(?:19|20)\d{2}$"), w);
    if clause.is_subset(&question) {
        return true;
    }
    if question.len() == 1
        && question.contains("year")
        && clause.iter().all(|p| p == "year" || year(p))
    {
        return true;
    }
    let asked_years: Words = question.iter().filter(|w| year(w)).cloned().collect();
    let months = format!("{MONTHS} q1 q2 q3 q4 h1 h2");
    !asked_years.is_empty()
        && clause
            .iter()
            .filter(|w| year(w))
            .all(|w| asked_years.contains(w))
        && clause
            .iter()
            .filter(|w| !year(w))
            .all(|w| one_of(w, &months) || question.contains(w))
}

/// SEC-4: a stated figure that the evidence only holds for another entity, period or quantity.
pub(super) fn unbound(draft: &Draft, out: &mut Audit) {
    let mut stated = draft.claimed();
    // a day of month the answer mentions in passing is not a claim about the quantity asked
    let boundary = super::dates::boundary_days(&draft.lines, draft.question, draft.cited);
    stated.retain(|d| !boundary.contains(d));
    if stated.is_empty() {
        return;
    }
    let question = draft.question;
    let names: Vec<String> = find(re!(NAME), question)
        .filter(|m| {
            let before = question[..m.start()].trim_end();
            !before.is_empty() && !before.ends_with(['.', '!', '?'])
        })
        .map(|m| drop_possessive(&m.as_str().to_lowercase()))
        .filter(|w| !one_of(w, COMMON_SKIP) && !one_of(w, MONTHS))
        .collect();
    let identity_hit: Vec<&str> = draft
        .cited
        .iter()
        .filter(|c| {
            let held = entity_tokens(&c.identity());
            names.iter().any(|n| name_held(n, &held))
        })
        .map(|c| c.chunk_id.as_str())
        .collect();
    let bound: Vec<Decimal> = draft
        .seen
        .iter()
        .enumerate()
        .flat_map(|(i, p)| facts(question, i, &p.plain))
        .map(|f| f.value)
        .collect();
    // "What's" and "Marlow's" are the words "what" and "Marlow", not names of their own
    let mut q_names: Words = find(re!(NAME), question)
        .map(|m| drop_possessive(&m.as_str().to_lowercase()))
        .filter(|w| !one_of(w, SKIPPED_NAMES) && !one_of(w, STOP))
        .map(|w| short(&w))
        .collect();
    for month in MONTHS.split(' ') {
        q_names.remove(&short(month));
    }
    if let Some(c) = captures(re!(r"^\s*([A-Za-z]+)"), question).next() {
        q_names.remove(&short(&c[1].to_lowercase()));
    }
    let q_periods = periods(question);
    let all_names: Words = find(re!(NAME), question)
        .map(|m| short(&m.as_str().to_lowercase()))
        .collect();
    let measure: Words = content(question).difference(&all_names).cloned().collect();
    let mut found = vec![];
    for d in stated.iter().filter(|d| !bound.contains(d)) {
        let mut held: Vec<(&str, bool, &Evidence)> = vec![];
        for p in &draft.seen {
            for line in p.plain.lines() {
                if line.contains(['|', '\t']) && figures(line).contains(d) {
                    held.push((line, true, p));
                }
            }
            for sentence in segments(&p.plain) {
                for clause in clauses(sentence) {
                    if !clause.contains(['|', '\t']) && figures(clause).contains(d) {
                        held.push((clause, false, p));
                    }
                }
            }
        }
        if held.is_empty() || held.iter().any(|h| h.1) {
            continue; // a table row is judged by the table checks, not by wording
        }
        let verdicts: Vec<Option<&str>> = held
            .iter()
            .map(|(clause, _, p)| {
                let named_above = titled(draft, p, &q_names);
                let names = clause_names(
                    if named_above {
                        without_heading(clause, p)
                    } else {
                        clause
                    },
                    named_above || identity_hit.contains(&p.chunk_id.as_str()),
                );
                let found = without_cadence(periods(clause), &q_periods);
                let there = content(clause);
                if !q_names.is_empty()
                    && !names.is_empty()
                    && q_names.is_disjoint(&names)
                    && q_names.is_disjoint(&there)
                {
                    Some("another entity than the question names")
                } else if !q_periods.is_empty()
                    && !found.is_empty()
                    && !compatible(&found, &q_periods)
                {
                    Some("another period than the question names")
                } else {
                    None
                }
            })
            .collect();
        let why = if verdicts.iter().all(Option::is_some) {
            verdicts.first().copied().flatten()
        } else if !bound.is_empty()
            && verdicts.iter().all(Option::is_none)
            && !is_year(d)
            && !held.iter().any(|h| {
                is_match(
                    re!(r"(?i)\b(?:correct\w*|restat\w+|revis\w+|amend\w+|updat\w+|supersed\w+|replac\w+|instead|rather\s+than|formerly|previously|erratum|errata|was\s+wrong)\b|,\s*not\s+\d"),
                    h.0,
                )
            })
            && measure.len() >= 2
            && !held
                .iter()
                .any(|h| 2 * content(h.0).intersection(&measure).count() >= measure.len())
        {
            Some("another quantity than the question asks")
        } else {
            None
        };
        if let Some(why) = why {
            found.push((d.clone(), why));
        }
    }
    let Some((first, why)) = found.first() else {
        return;
    };
    let mut shown = vec![];
    for v in &bound {
        super::text::push(&mut shown, v.clone());
    }
    let tail = if shown.is_empty() {
        String::new()
    } else {
        format!(
            "; the passages give {} for the quantity asked",
            list(shown.iter().take(2))
        )
    };
    out.push(
        UNBOUND,
        format!("{first} is stated in the evidence for {why}{tail}"),
    );
    let figures: Vec<Decimal> = found.into_iter().map(|f| f.0).collect();
    out.withdraw(&figures);
}

/// The passage's document title, file name and section headings hold every name and number the question gives its
/// subject by. One shared word ("Street") is not enough: a similar document about something else shares it too.
fn titled(draft: &Draft, passage: &Evidence, names: &Words) -> bool {
    if names.is_empty() {
        return false;
    }
    let title = draft
        .versions
        .iter()
        .find(|v| v.version_id == passage.version_id)
        .map_or("", |v| v.titles.as_str());
    let identity = format!("{} {title}", passage.identity());
    let held: Words = words(&identity.replace('_', " "))
        .iter()
        .map(|w| short(w))
        .collect();
    let numbered = figures(&identity.replace(['_', '-'], " "));
    names.is_subset(&held)
        && draft
            .asked
            .iter()
            .filter(|n| !is_year(n))
            .all(|n| numbered.contains(n))
}

/// The clause without the passage's own heading where the two share a line ("## Deposit The Tenant shall"): the heading
/// is a label, and run into the sentence it reads as the name of someone else.
fn without_heading<'a>(clause: &'a str, passage: &Evidence) -> &'a str {
    let marked = clause.trim_start();
    let line = marked.trim_start_matches('#').trim_start();
    if line.len() == marked.len() {
        return clause;
    }
    let section = passage.section.as_deref().unwrap_or("");
    let section = section
        .strip_prefix("Section: ")
        .or_else(|| section.strip_prefix("Location: "))
        .unwrap_or(section);
    section
        .split(" > ")
        .map(|h| h.split(" (page").next().unwrap_or(h).trim())
        .filter(|h| !h.is_empty())
        .filter(|h| {
            line.get(..h.len())
                .is_some_and(|start| start.eq_ignore_ascii_case(h))
        })
        .map(str::len)
        .max()
        .map_or(clause, |n| &line[n..])
}

const COMMON_SKIP: &str = "the this that these those and for from with note table sheet total column columns row rows part values value count sum average highest lowest difference first second computed docket combined result what which when where who how why does did";

fn name_held(name: &str, held: &Words) -> bool {
    let squashed: String = name.chars().filter(char::is_ascii_alphanumeric).collect();
    held.contains(&stem(&squashed)) || held.contains(&stem(name))
}

/// INT-08: the passages disagree about the quantity asked, or a figure comes only from passages that name none of it.
pub(super) fn conflicts_and_off_topic(draft: &Draft, out: &mut Audit) {
    let stated = draft.claimed();
    if stated.is_empty() {
        return;
    }
    let all: Vec<Fact> = draft
        .seen
        .iter()
        .enumerate()
        .flat_map(|(i, p)| facts(draft.question, i, &p.trusted))
        .collect();
    for (i, a) in all.iter().enumerate() {
        for b in &all[i + 1..] {
            if a.value == b.value
                || a.clause == b.clause
                || (!a.unit.is_empty() && !b.unit.is_empty() && a.unit != b.unit)
            {
                continue;
            }
            if stated.contains(&a.value) || stated.contains(&b.value) {
                out.push(CONFLICT, format!("{} vs {}", a.value, b.value));
                return;
            }
        }
    }
    let question = draft.question;
    let names: Vec<String> = find(re!(r"\b[A-Z][A-Za-z0-9&-]{2,}(?:['\u2019]s)?\b"), question)
        .filter(|m| {
            let before = question[..m.start()].trim_end();
            !before.is_empty() && !before.ends_with(['.', '!', '?'])
        })
        .map(|m| drop_possessive(m.as_str()).to_lowercase())
        .filter(|w| !one_of(w, COMMON_SKIP) && !one_of(w, "january february march april may june july august september october november december monday tuesday wednesday thursday friday saturday sunday") && !w.is_empty())
        .collect();
    if names.is_empty() {
        return;
    }
    let terms: Words = entity_tokens(question)
        .into_iter()
        .filter(|t| t.len() > 3 && !one_of(t, COMMON_SKIP) && !names.contains(t))
        .collect();
    let operands: Vec<&Decimal> = draft.proofs.iter().flat_map(|p| &p.operands).collect();
    for d in &stated {
        let holders: Vec<&&Evidence> = draft
            .cited
            .iter()
            .filter(|c| figures(&c.trusted).contains(d))
            .collect();
        let about = holders.iter().any(|c| {
            let held = entity_tokens(&format!("{} {}", c.text, c.identity()));
            names.iter().any(|n| name_held(n, &held))
                || (operands.contains(&d) && terms.iter().any(|t| held.contains(t)))
        });
        if !holders.is_empty() && !about {
            out.push(
                OFF_TOPIC,
                format!(
                    "{d} appears only in passages that mention none of: {}",
                    words(&names.join(" "))
                        .into_iter()
                        .take(3)
                        .collect::<Vec<_>>()
                        .join(", ")
                ),
            );
            out.withdraw(std::slice::from_ref(d));
            return;
        }
    }
}
