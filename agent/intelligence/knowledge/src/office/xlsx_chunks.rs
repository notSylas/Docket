//! `xlsx_chunker.chunk_workbook` with the sheet and period context of `xlsx_context.py`.

use std::collections::HashSet;
use std::sync::LazyLock;

use chrono::Datelike;
use fancy_regex::Regex;
use serde_json::{json, Map, Value};

use super::text::{float_g, matches, regex, split_to_fit, strip, Writer};
use super::xlsx::{letters, range_text, Cell, Row, Sheet, Val};
use super::xlsx_layout::Layout;
use super::{refuse, Options, Refusal};
use crate::pyfmt::one_line;

const ITEM_MAX_CHARS: usize = 80;
const SHEET_CONTEXT_MAX_CHARS: usize = 270;
const MAX_TITLE_ROWS: usize = 4;
const MAX_NOTES: usize = 2_000;
const MAX_ROW_TEXT: usize = 1 << 20;
const MONTHS: [&str; 12] = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
];

static NOTES_SHEET: LazyLock<Regex> =
    LazyLock::new(|| regex(r"(?i)notes?|readme|about|info|assumptions|legend"));
static FY: LazyLock<Regex> = LazyLock::new(|| {
    regex(r"(?i)(?<![A-Za-z0-9])FY\s?(\d{4}|\d{2})\s?[-–/]\s?(\d{4}|\d{2})(?!\d)")
});
static PERIOD: LazyLock<Regex> =
    LazyLock::new(|| regex(r"(?<![A-Za-z0-9])(Q[1-4]|H[12])(?![A-Za-z0-9])"));
static KEYWORDS: LazyLock<Regex> = LazyLock::new(|| {
    regex(concat!(
        r"(?i)unit|inr|usd|eur|gbp|rupee|thousand|million|lakh|crore|currency|fiscal|period|",
        r"actual|budget|forecast|\bfy\b|fy\d|hidden|excluded|\bscope\b"
    ))
});
static MONTH_HEADER: LazyLock<Regex> =
    LazyLock::new(|| regex(r"(?i)^\s*(month|period|date|quarter)"));

fn trim(text: &str) -> String {
    let text = one_line(text);
    if text.chars().count() <= ITEM_MAX_CHARS {
        return text;
    }
    let cut: String = text.chars().take(ITEM_MAX_CHARS - 1).collect();
    format!("{}…", cut.trim_end_matches(crate::pyfmt::is_space))
}

fn fiscal_year_items(text: &str, out: &mut Vec<String>) -> Result<(), Refusal> {
    let hard = || refuse("text too complex to match");
    for found in FY.captures_iter(text) {
        let found = found.map_err(|_| hard())?;
        let (start, end) = (&found[1], &found[2]);
        if !start.chars().chain(end.chars()).all(|c| c.is_ascii_digit()) {
            return Err(refuse("a year written in non-Latin digits"));
        }
        let label = strip(&found[0]).to_string();
        let spaced = if end.len() == 2 && start.len() == 4 {
            let full = format!("{}{end}", &start[..2]);
            let later = full.parse::<u32>().ok() > start.parse::<u32>().ok();
            format!(
                "fiscal year {start} {}",
                if later { full.as_str() } else { end }
            )
        } else {
            format!("fiscal year {start} {end}")
        };
        out.push(label);
        out.push(spaced);
        if out.len() > 1000 {
            return Err(refuse("too many period labels"));
        }
    }
    Ok(())
}

fn values(row: &Row) -> impl Iterator<Item = &Val> {
    row.cells
        .iter()
        .filter(|c| !c.covered)
        .filter_map(|c| c.value.as_ref())
}

fn notes_lines(sheet: &Sheet, out: &mut Vec<String>) -> Result<(), Refusal> {
    for row in &sheet.rows {
        let texts: Vec<String> = values(row)
            .map(|v| strip(&v.str()).to_string())
            .filter(|v| !v.is_empty())
            .collect();
        let line = texts.join(": ");
        if !line.is_empty() && matches(&KEYWORDS, &line)? {
            out.push(line);
        }
    }
    Ok(())
}

fn title_lines(sheet: &Sheet) -> Result<Vec<String>, Refusal> {
    let mut lines = Vec::new();
    let labels: HashSet<&String> = sheet.headers.values().collect();
    if labels.len() == 1 && sheet.headers.len() > 1 {
        lines.extend(labels.into_iter().cloned());
    }
    for row in sheet.rows.iter().take(MAX_TITLE_ROWS) {
        let cells: Vec<&Val> = values(row).collect();
        let [Val::Text(text)] = cells[..] else { break };
        lines.push(strip(text).to_string());
    }
    let mut kept = Vec::new();
    for line in lines {
        if !line.is_empty() && matches(&KEYWORDS, &line)? {
            kept.push(line);
        }
    }
    Ok(kept)
}

fn dedupe(items: Vec<String>) -> Vec<String> {
    let mut seen = HashSet::new();
    items
        .into_iter()
        .filter(|i| !i.is_empty() && seen.insert(i.to_lowercase()))
        .collect()
}

fn cap(items: Vec<String>) -> Vec<String> {
    let mut used = 0;
    let mut out: Vec<String> = Vec::new();
    for item in items {
        let extra = item.chars().count() + if out.is_empty() { 0 } else { 2 };
        if used + extra > SHEET_CONTEXT_MAX_CHARS {
            continue;
        }
        used += extra;
        out.push(item);
    }
    out
}

fn sheet_contexts(stem: &str, sheets: &[Sheet]) -> Result<Vec<Vec<String>>, Refusal> {
    let mut notes = Vec::new();
    for sheet in sheets {
        if matches(&NOTES_SHEET, &sheet.name)? {
            notes_lines(sheet, &mut notes)?;
        }
        if notes.len() > MAX_NOTES {
            return Err(refuse("more note lines than the limit"));
        }
    }
    let notes: Vec<String> = dedupe(notes.iter().map(|n| trim(n)).collect());
    // A note that names sheets applies to those sheets only; one that names none, to all (`xlsx_context._applies`).
    let mut names = Vec::new();
    for sheet in sheets {
        if !matches(&NOTES_SHEET, &sheet.name)? {
            let pattern = format!(
                r"(?i)(?<![A-Za-z0-9]){}(?![A-Za-z0-9])",
                fancy_regex::escape(&sheet.name)
            );
            let named = Regex::new(&pattern).map_err(|_| refuse("text too complex to match"))?;
            names.push((sheet.name.as_str(), named));
        }
    }
    let mut applies = Vec::with_capacity(notes.len());
    for note in &notes {
        let mut named = Vec::new();
        for (name, pattern) in &names {
            if matches(pattern, note)? {
                named.push(*name);
            }
        }
        applies.push(named);
    }
    let mut out = Vec::new();
    for sheet in sheets {
        let is_notes = matches(&NOTES_SHEET, &sheet.name)?;
        let titles = if is_notes {
            Vec::new()
        } else {
            title_lines(sheet)?
        };
        let mut items = Vec::new();
        for source in [stem, sheet.name.as_str()]
            .into_iter()
            .chain(titles.iter().map(String::as_str))
        {
            fiscal_year_items(source, &mut items)?;
        }
        for source in [stem, sheet.name.as_str()] {
            for found in PERIOD.captures_iter(source) {
                let found = found.map_err(|_| refuse("text too complex to match"))?;
                items.push(found[1].to_string());
            }
        }
        if !is_notes {
            items.extend(
                notes
                    .iter()
                    .zip(&applies)
                    .filter(|(_, named)| named.is_empty() || named.contains(&sheet.name.as_str()))
                    .map(|(note, _)| note.clone()),
            );
        }
        items.extend(titles.iter().map(|t| trim(t)));
        out.push(cap(dedupe(items)));
    }
    Ok(out)
}

fn month(text: &str) -> Option<&'static str> {
    let key = strip(text).trim_end_matches('.').to_lowercase();
    if key == "sept" {
        return Some("September");
    }
    MONTHS
        .into_iter()
        .find(|m| key == m.to_lowercase() || key == m[..3].to_lowercase())
}

fn row_context(sheet_items: &[String], sheet: &Sheet, row: &Row) -> Result<Vec<String>, Refusal> {
    let mut items = Vec::new();
    for cell in &row.cells {
        let Some(value) = cell
            .value
            .as_ref()
            .filter(|_| !cell.covered && cell.error.is_none())
        else {
            continue;
        };
        let Some(header) = sheet.headers.get(&cell.column) else {
            continue;
        };
        if !matches(&MONTH_HEADER, header)? {
            continue;
        }
        match value {
            Val::DateTime(d) => items.push(format!("{} {}", MONTHS[d.month0() as usize], d.year())),
            Val::Text(t) => items.extend(month(t).map(String::from)),
            _ => {}
        }
    }
    let mut items = dedupe(items);
    items.extend(sheet_items.iter().cloned());
    Ok(dedupe(items))
}

fn fragment(sheet: &Sheet, cell: &Cell, band: Option<&[Vec<String>]>) -> Option<String> {
    let value = cell.value.as_ref().filter(|_| !cell.covered)?;
    let label = band
        .and_then(|paths| paths.get(cell.column as usize - 1))
        .filter(|path| !path.is_empty())
        .map(|path| path.join(" / "))
        .or_else(|| sheet.headers.get(&cell.column).cloned())
        .unwrap_or_else(|| format!("Column {}", letters(cell.column)));
    if let Some(error) = &cell.error {
        let reason = if cell.formula.is_some() {
            "cached formula result is an error"
        } else {
            "stored value is an error literal"
        };
        let formula = cell
            .formula
            .as_ref()
            .map(|f| format!("; formula: {f}"))
            .unwrap_or_default();
        return Some(format!(
            "{label}: [UNRESOLVED -- {error}] ({reason}{formula})"
        ));
    }
    let shown = match value {
        Val::DateTime(_) => value.isoformat(),
        other => other.str(),
    };
    let mut notes = Vec::new();
    if let Some(formula) = &cell.formula {
        notes.push(format!(
            "formula: {formula}, cached result as of this workbook version"
        ));
    }
    if cell.percent {
        let number = match value {
            Val::Int(i) => Some(*i as f64),
            Val::Float(f) => Some(*f),
            Val::Bool(b) => Some(f64::from(u8::from(*b))),
            _ => None,
        };
        if let Some(number) = number {
            notes.push(format!("~{}% per cell formatting", float_g(number * 100.0)));
        }
    }
    if let Some(scale) = &cell.scale {
        notes.push(format!("display scale: {scale}"));
    }
    if let Some(range) = cell.merged {
        notes.push(format!("merged {}", range_text(range)));
    }
    let notes = if notes.is_empty() {
        String::new()
    } else {
        format!(" ({})", notes.join("; "))
    };
    Some(format!("{label}: {shown}{notes}"))
}

pub(super) fn chunk(
    stem: &str,
    sheets: &[Sheet],
    layouts: &[Option<Layout>],
    options: &Options,
) -> Result<Writer, Refusal> {
    let contexts = if options.period_context {
        Some(sheet_contexts(stem, sheets)?)
    } else {
        None
    };
    let mut writer = Writer::default();
    for (index, (sheet, layout)) in sheets.iter().zip(layouts).enumerate() {
        for row in &sheet.rows {
            let mut header = format!("Sheet: {} | Row: {}", sheet.name, row.row);
            let mut band = None;
            if let Some(layout) = layout {
                band = layout
                    .band
                    .as_ref()
                    .filter(|_| layout.table_rows.contains(&row.row))
                    .map(|b| b.paths.as_slice());
                if let Some((path, _)) = layout.paths.get(&row.row) {
                    header.push_str(&format!(" | Section: {}", path.join(" / ")));
                }
            }
            let mut notes = Vec::new();
            if row.hidden {
                notes.push("hidden row");
            }
            if sheet.filtered {
                notes.push("sheet has an active filter");
            }
            if !notes.is_empty() {
                header.push_str(&format!(" [{}]", notes.join("; ")));
            }
            let mut fragments = Vec::new();
            let mut length = header.len();
            for cell in &row.cells {
                if let Some(fragment) = fragment(sheet, cell, band) {
                    length += fragment.len();
                    if length > MAX_ROW_TEXT {
                        return Err(refuse("a row over the length limit"));
                    }
                    fragments.push(fragment);
                }
            }
            if fragments.is_empty() {
                continue;
            }
            let text = format!("{header}\n{}", fragments.join("\n"));
            let (Some(first), Some(last)) = (row.cells.first(), row.cells.last()) else {
                continue;
            };
            let mut locator = Map::new();
            locator.insert("sheet".into(), sheet.name.clone().into());
            locator.insert(
                "range".into(),
                format!(
                    "{}{}:{}{}",
                    letters(first.column),
                    row.row,
                    letters(last.column),
                    row.row
                )
                .into(),
            );
            if row.hidden {
                locator.insert("hidden".into(), true.into());
            }
            if sheet.filtered {
                locator.insert("filtered".into(), true.into());
            }
            let errors: Vec<String> = row
                .cells
                .iter()
                .filter(|c| c.error.is_some())
                .map(Cell::coordinate)
                .collect();
            if !errors.is_empty() {
                locator.insert("error_cells".into(), json!(errors));
            }
            let mut merged: Vec<String> = row
                .cells
                .iter()
                .filter_map(|c| c.merged.map(range_text))
                .collect();
            merged.sort();
            merged.dedup();
            if !merged.is_empty() {
                locator.insert("merged_ranges".into(), json!(merged));
            }
            if let Some(contexts) = &contexts {
                let context = row_context(&contexts[index], sheet, row)?;
                if !context.is_empty() {
                    locator.insert("context".into(), Value::from(context));
                }
            }
            let parts = if options.fits(&text) {
                vec![text]
            } else if matches!(options.counter, super::Counter::Bounded) {
                return Err(refuse("a row that may need splitting, and no tokenizer"));
            } else {
                let (first_line, body) = text.split_once('\n').unwrap_or((text.as_str(), ""));
                split_to_fit(body, options, first_line)?
                    .into_iter()
                    .map(|part| format!("{first_line}\n{part}"))
                    .collect()
            };
            writer.emit(&sheet.name, "range", &locator, parts)?;
        }
    }
    Ok(writer)
}
