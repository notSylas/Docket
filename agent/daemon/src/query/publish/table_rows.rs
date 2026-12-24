//! Keeps an answer about a named table row on that row (port of `query/table_rows.py`). A model reading a long table can
//! report the row next to the one asked about, with the same confidence and a valid citation. For tables in PDF passages,
//! working only on the passages offered for the question: the rows the question names are copied to the end of the
//! context; a named row that was plainly read badly is said to be so instead of answered; and an answer that takes a
//! number from another row, or cites a passage without the row, is generated once more and otherwise replaced by the row.

use super::text::{find_all, is_match, re, regex, replace_all, CITATION_TAG};
use docket_core::query::Passage;
use std::collections::{BTreeMap, BTreeSet};

/// A name that picks out more rows than this is a filter, not a row.
const MAX_ROWS_PER_NAME: usize = 3;
const MAX_NAMED_ROWS: usize = 8;
/// A column "holds one value per cell" when this share of its filled cells is one word.
const SINGLE_SHARE: f64 = 0.9;
const MIN_OTHER_ROWS: usize = 5;

#[derive(Debug, Clone)]
struct Row {
    label: String,
    source: String,
    /// `None` when the passage's heading cannot be trusted.
    heading: Option<Vec<String>>,
    cells: Vec<String>,
}

#[derive(Debug, Default)]
pub struct NamedRows {
    /// (name in the question, readable row)
    rows: Vec<(String, Row)>,
    /// Names whose every copy was read badly.
    damaged: Vec<(String, Row)>,
}

fn cells(line: &str) -> Vec<String> {
    let body = line.trim();
    let body = body.strip_prefix('|').unwrap_or(body);
    let body = if body.ends_with('|') && !body.ends_with("\\|") {
        &body[..body.len() - 1]
    } else {
        body
    };
    re!(r"(?<!\\)\|")
        .split(body)
        .filter_map(Result::ok)
        .map(|c| c.trim().to_string())
        .collect()
}

/// A value's shape: digits as 9, words as a.
fn kind(value: &str) -> String {
    let digits = replace_all(re!(r"\d+"), value, "9");
    replace_all(re!(r"[^\W\d_]+"), &digits, "a")
}

fn has_digit(text: &str) -> bool {
    text.chars().any(|c| c.is_ascii_digit())
}

/// The top row looks like the rows under it: a parser sometimes returns a data row as the heading.
fn reads_as_data(heading: &[String], body: &[Vec<String>]) -> bool {
    let distinct: BTreeSet<&String> = heading.iter().collect();
    heading.iter().any(String::is_empty)
        || distinct.len() != heading.len()
        || heading.iter().enumerate().any(|(column, value)| {
            has_digit(value)
                && body
                    .iter()
                    .any(|row| row.get(column).is_some_and(|v| kind(v) == kind(value)))
        })
}

/// The data rows of the markdown tables in the PDF passages.
fn pdf_rows(passages: &[Passage]) -> Vec<Row> {
    let separator = re!(r"^\|(?:\s*:?-+:?\s*\|)+$");
    let mut out = vec![];
    for passage in passages
        .iter()
        .filter(|p| p.source_name.to_lowercase().ends_with(".pdf"))
    {
        let lines: Vec<&str> = passage.text.split('\n').collect();
        let mut i = 0;
        while i < lines.len() {
            if !(lines[i].starts_with('|')
                && lines
                    .get(i + 1)
                    .is_some_and(|l| is_match(separator, l.trim())))
            {
                i += 1;
                continue;
            }
            let mut end = i + 2;
            while end < lines.len() && lines[end].starts_with('|') {
                end += 1;
            }
            let heading = cells(lines[i]);
            let body: Vec<Vec<String>> = lines[i + 2..end].iter().map(|l| cells(l)).collect();
            let (trusted, data) = if reads_as_data(&heading, &body) {
                (None, [vec![heading], body].concat())
            } else {
                (Some(heading), body)
            };
            out.extend(data.into_iter().map(|cells| Row {
                label: passage.citation_label.clone(),
                source: passage.source_name.clone(),
                heading: trusted.clone(),
                cells,
            }));
            i = end;
        }
    }
    out
}

fn written_in(value: &str, text: &str) -> bool {
    let pattern = format!(r"(?i)(?<![\w-]){}(?![\w-])", fancy_regex::escape(value));
    is_match(&regex(&pattern), text)
}

fn is_year(text: &str) -> bool {
    is_match(re!(r"^(?:19|20)\d\d$"), text)
}

fn years(text: &str) -> usize {
    find_all(re!(r"(?<![\d.,])(?:19|20)\d\d(?![\d.,]\d)"), text).count()
}

/// A fiscal, half, quarter or calendar period: it dates a column, it is never the name of a row.
fn period_label() -> &'static fancy_regex::Regex {
    re!(
        r"(?i)(?<![\w])(?:(?:FY|CY|H[12]|Q[1-4])[-\s]?(?:\d{2}|\d{4})(?:[-/]\d{2,4})?|(?:19|20)\d{2}[-/](?:\d{2}|\d{4}))(?![\w])"
    )
}

/// A row of words only once periods and years are set aside: a repeated heading row names nothing.
fn heading_like(row: &Row) -> bool {
    if row.cells.len() < 2 || row.cells.iter().all(String::is_empty) {
        return false;
    }
    let joined = row.cells.join(" ");
    let without = replace_all(period_label(), &joined, " ");
    let without = replace_all(re!(r"(?<![\d.,])(?:19|20)\d\d(?![\d.,]\d)"), &without, " ");
    !has_digit(&without)
        && (is_match(period_label(), &joined) || is_match(re!(r"(?:19|20)\d\d"), &joined))
}

/// The question writes out one of the table's column headings, the first column's aside.
fn asks_a_column(question: &str, row: &Row) -> bool {
    row.heading.iter().flatten().skip(1).any(|head| {
        let label = replace_all(re!(r"\([^)]*\)"), head, " ");
        let label = label.trim();
        label.chars().count() >= 4
            && label.split_whitespace().count() <= 4
            && written_in(label, question)
    })
}

/// What in the question picks out this row: an identifier standing in one of its cells, or the whole of its first cell
/// when the question also names one of the column headings. A bare year names a row only when the question is about a
/// table, and never a column-heading row.
fn names(question: &str, row: &Row) -> Vec<String> {
    if heading_like(row) {
        return vec![];
    }
    let identifier =
        re!(r"(?<![\w.,/-])(?=[\w./-]*\d)[A-Za-z0-9][\w./-]{2,}[A-Za-z0-9%](?![\w/-])");
    let year_heading = !row.cells.first().is_some_and(|c| is_year(c))
        && row.cells.iter().map(|c| years(c)).sum::<usize>() >= 2;
    let table_cue = re!(r"(?i)\b(?:tables?|rows?|columns?|schedules?|tabulated|spreadsheets?)\b");
    let skip_years = !is_match(table_cue, question) || year_heading;
    let asked: BTreeMap<String, &str> = find_all(identifier, question)
        .filter(|m| {
            !period_label()
                .find(m)
                .ok()
                .flatten()
                .is_some_and(|p| p.as_str().len() == m.len())
        })
        .filter(|m| !(skip_years && is_year(m)))
        .map(|m| (m.to_lowercase(), m))
        .collect();
    let mut found: Vec<String> = vec![];
    for cell in &row.cells {
        for part in std::iter::once(cell.as_str()).chain(cell.split_whitespace()) {
            if let Some(name) = asked.get(&part.to_lowercase()) {
                if !found.iter().any(|f| f == name) {
                    found.push(name.to_string());
                }
            }
        }
    }
    let first = row.cells.first().map_or("", String::as_str);
    if skip_years && is_year(first) {
        return found;
    }
    if first.chars().count() >= 4
        && found.is_empty()
        && written_in(first, question)
        && asks_a_column(question, row)
    {
        found.push(first.to_string());
    }
    found
}

/// Why this row was plainly read badly, judged against the document's other rows of the same width.
fn damaged(row: &Row, others: &[Row]) -> bool {
    let peers: Vec<&Row> = others
        .iter()
        .filter(|o| {
            o.source == row.source && o.cells.len() == row.cells.len() && o.cells != row.cells
        })
        .collect();
    if peers.len() < MIN_OTHER_ROWS {
        return false;
    }
    let mut blank = 0;
    for (column, value) in row.cells.iter().enumerate() {
        let filled: Vec<&str> = peers
            .iter()
            .map(|p| p.cells[column].as_str())
            .filter(|c| !c.is_empty())
            .collect();
        if value.is_empty() {
            blank += usize::from(filled.len() as f64 >= SINGLE_SHARE * peers.len() as f64);
            continue;
        }
        let words: Vec<&str> = value.split_whitespace().collect();
        if words.len() < 2 || filled.len() < MIN_OTHER_ROWS {
            continue;
        }
        let single: Vec<&str> = filled
            .iter()
            .copied()
            .filter(|v| v.split_whitespace().count() == 1)
            .collect();
        if (single.len() as f64) < SINGLE_SHARE * filled.len() as f64 {
            continue;
        }
        let mut shapes: BTreeMap<String, usize> = BTreeMap::new();
        for v in &single {
            *shapes.entry(kind(v)).or_default() += 1;
        }
        let Some((usual, count)) = shapes.into_iter().max_by_key(|s| s.1) else {
            continue;
        };
        let numbered = has_digit(&usual);
        let shaped = words.iter().filter(|w| kind(w) == usual).count();
        if (numbered && shaped >= 1)
            || (!numbered && words.iter().all(|w| single.contains(w)))
            || (count == single.len() && shaped >= 2 && numbered)
        {
            return true;
        }
    }
    blank >= 2 && blank * 2 >= row.cells.len()
}

/// The table rows the question names, among the passages shown to the model. `passages` hold only trusted text.
pub fn named_rows(question: &str, passages: &[Passage]) -> NamedRows {
    let rows = pdf_rows(passages);
    let mut by_name: Vec<(String, Vec<&Row>)> = vec![];
    for row in &rows {
        for name in names(question, row) {
            let index = by_name.iter().position(|n| n.0 == name).unwrap_or_else(|| {
                by_name.push((name, vec![]));
                by_name.len() - 1
            });
            let copies = &mut by_name[index].1;
            // the same row stored twice (overlapping passages) counts once, from the better-ranked passage
            if !copies
                .iter()
                .any(|c| c.source == row.source && c.cells == row.cells)
            {
                copies.push(row);
            }
        }
    }
    let mut out = NamedRows::default();
    for (name, copies) in by_name {
        if copies.len() > MAX_ROWS_PER_NAME {
            continue;
        }
        let good: Vec<&&Row> = copies.iter().filter(|r| !damaged(r, &rows)).collect();
        if good.is_empty() {
            out.damaged.push((name, copies[0].clone()));
        } else {
            out.rows
                .extend(good.into_iter().map(|r| (name.clone(), (*r).clone())));
        }
    }
    out.rows.truncate(MAX_NAMED_ROWS);
    out
}

fn shown(row: &Row) -> String {
    match &row.heading {
        Some(heading) if heading.len() == row.cells.len() => heading
            .iter()
            .zip(&row.cells)
            .map(|(head, value)| {
                let value = if value.is_empty() { "(blank)" } else { value };
                format!("{head}: {value}")
            })
            .collect::<Vec<_>>()
            .join("; "),
        _ => format!("| {} |", row.cells.join(" | ")),
    }
}

/// The number-bearing words of `text`, written one way.
fn values(text: &str) -> BTreeSet<String> {
    let text = replace_all(re!(r"(?<=\d),(?=\d{3}(?!\d))"), text, "");
    find_all(re!(r"[\w.%/-]*\d[\w.%/-]*"), &text)
        .filter_map(|word| {
            let mut word = word.trim_matches(['.', '-', '/']).to_lowercase();
            if is_match(re!(r"^-?\d+\.\d+%?$"), &word) {
                let percent = if word.ends_with('%') { "%" } else { "" };
                let number = word.trim_end_matches('%');
                word = number
                    .trim_end_matches('0')
                    .trim_end_matches('.')
                    .to_string()
                    + percent;
            }
            (!word.is_empty()).then_some(word)
        })
        .collect()
}

impl NamedRows {
    pub fn is_empty(&self) -> bool {
        self.rows.is_empty()
    }

    pub fn has_damaged(&self) -> bool {
        !self.damaged.is_empty()
    }

    fn names(&self) -> String {
        let mut names: Vec<&str> = vec![];
        for (name, _) in &self.rows {
            if !names.contains(&name.as_str()) {
                names.push(name);
            }
        }
        names.join(", ")
    }

    /// The addition to the prompt, or nothing when the question names no readable row.
    pub fn note(&self) -> String {
        if self.rows.is_empty() {
            return String::new();
        }
        let listed: Vec<String> = self
            .rows
            .iter()
            .map(|(_, row)| format!("{}\n{}", row.label, shown(row)))
            .collect();
        format!(
            "Rows named in the question, copied from the table passages above. Take the values for {} from these rows \
             only, and cite the tag shown with the row:\n{}\n\n",
            self.names(),
            listed.join("\n")
        )
    }

    /// The reply when a named row cannot be trusted: no values from it. Other named rows are quoted as they were read.
    pub fn unreadable_answer(&self) -> String {
        let mut lines: Vec<String> = self
            .damaged
            .iter()
            .map(|(name, row)| {
                format!(
                    "I can't give reliable values for {name}: its table row in {} was not read cleanly from the PDF. \
                     Check the cited passage against the page. {}",
                    row.source, row.label
                )
            })
            .collect();
        lines.extend(
            self.rows
                .iter()
                .map(|(_, row)| format!("As read from the file: {} {}", shown(row), row.label)),
        );
        lines.join("\n")
    }

    /// The reply when a generated answer strayed from the row: the row itself.
    pub fn quoted_answer(&self) -> String {
        let listed: Vec<String> = self
            .rows
            .iter()
            .map(|(_, row)| format!("{} {}", shown(row), row.label))
            .collect();
        format!(
            "I could not give a reliable answer from this table. This is the row as read from the file; check it \
             against the page.\n{}",
            listed.join("\n")
        )
    }

    /// The labels of the passages a reply written here cites.
    pub fn labels(&self) -> BTreeSet<&str> {
        self.rows
            .iter()
            .chain(&self.damaged)
            .map(|(_, row)| row.label.as_str())
            .collect()
    }

    /// Numbers in `answer` that the passages show only in table rows other than the ones asked about. Values of a row
    /// the answer itself names are allowed, as are those in the question, in prose and in headings.
    pub fn stray_values(&self, question: &str, answer: &str, passages: &[Passage]) -> Vec<String> {
        if self.rows.is_empty() {
            return vec![];
        }
        let said = replace_all(&CITATION_TAG, answer, " ");
        let said = replace_all(re!(r"(?m)^\s*\d+[.)]\s"), &said, " ");
        let stated = values(&replace_all(re!(r"(?i)\bpages?\s+\d+"), &said, " "));
        let mut allowed = values(question);
        for passage in passages {
            let prose: Vec<&str> = passage
                .text
                .split('\n')
                .filter(|l| !l.starts_with('|'))
                .collect();
            allowed.extend(values(&prose.join("\n")));
        }
        let mut others = BTreeSet::new();
        for row in pdf_rows(passages) {
            let held = values(&row.cells.join(" | "));
            let first = row.cells.first().map(|c| values(c)).unwrap_or_default();
            if let Some(heading) = &row.heading {
                allowed.extend(values(&heading.join(" | ")));
            }
            if self.rows.iter().any(|(_, r)| r.cells == row.cells)
                || (!first.is_empty() && first.is_subset(&stated))
            {
                allowed.extend(held);
            } else {
                others.extend(held);
            }
        }
        stated
            .into_iter()
            .filter(|v| !allowed.contains(v) && others.contains(v))
            .collect()
    }

    /// False when the answer cites passages none of which holds a named row.
    pub fn cites_the_row(&self, cited_labels: &[&str], passages: &[Passage]) -> bool {
        if self.rows.is_empty() || cited_labels.is_empty() {
            return true;
        }
        pdf_rows(passages).iter().any(|row| {
            cited_labels.contains(&row.label.as_str())
                && self.rows.iter().any(|(_, r)| r.cells == row.cells)
        })
    }

    pub fn repair_instruction(&self, strays: &[String]) -> String {
        let problem = if strays.is_empty() {
            "it cited a passage that does not hold the row".to_string()
        } else {
            format!(
                "it stated {}, which belong to other rows",
                strays.join(", ")
            )
        };
        format!(
            "\n\nYour previous answer was wrong: {problem}. Answer again using only the rows listed under 'Rows named \
             in the question' for {}, and cite the tag shown with the row.",
            self.names()
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::query::fakes::passage;

    fn pdf(text: &str) -> Vec<Passage> {
        let mut p = passage("c1", "v1", text);
        p.source_name = "parts.pdf".into();
        vec![p]
    }

    const TABLE: &str =
        "| Part | Torque | Stock |\n|---|---|---|\n| AX-100 | 12 | 40 |\n| AX-200 | 18 | 55 |";

    #[test]
    fn a_named_row_is_copied_and_the_next_rows_numbers_are_strays() {
        let passages = pdf(TABLE);
        let question = "What is the torque of AX-100?";
        let named = named_rows(question, &passages);
        assert!(named.note().contains("Part: AX-100; Torque: 12; Stock: 40"));
        assert_eq!(
            named.stray_values(question, "The torque is 18.", &passages),
            ["18"]
        );
        assert!(named
            .stray_values(question, "The torque is 12. [policy.txt #c1]", &passages)
            .is_empty());
        assert!(named_rows("What is the warranty?", &passages).is_empty());
        // only PDF tables are read this way
        assert!(named_rows(question, &[passage("c1", "v1", TABLE)]).is_empty());
    }

    #[test]
    fn a_badly_read_row_is_said_to_be_so() {
        let rows: String = (1..7)
            .map(|n| format!("| BX-10{n} | {n}0 | 7{n} |\n"))
            .collect();
        let text =
            format!("| Part | Torque | Stock |\n|---|---|---|\n{rows}| BX-200 | 18 21 | 55 |");
        let named = named_rows("What is the torque of BX-200?", &pdf(&text));
        assert!(named.has_damaged() && named.is_empty());
        assert!(named
            .unreadable_answer()
            .starts_with("I can't give reliable values for BX-200"));
    }
}
