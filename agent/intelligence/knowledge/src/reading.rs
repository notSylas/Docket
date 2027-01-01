//! A PDF, DOCX or formatted spreadsheet table as the file states it: whether it may be computed over at all, and each
//! figure with its unit from the cell, the heading, the number format or a note printed with the table. The checks of
//! `intelligence/tables/{integrity,units}.py`; where Python labels a doubtful result, this refuses it.

use docket_platform::fsx;
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::path::{Path, PathBuf};
use std::sync::{LazyLock, Mutex, PoisonError};

use docket_core::contract::Unit;
use docket_core::decimal::Decimal;
use docket_core::plan::{
    amount, heading, is_missing, is_unit_column, unit_of, Amount, HeadingUnit,
};
use docket_core::query::FileReading;
use rusqlite::Connection;
use serde_json::Value;

use crate::storage::{storage, Result};
use crate::tables::{record_path, text};
use crate::{originals, pdf_check, unit_notes};

use unit_notes::Stated;

fn list<'a>(value: &'a Value, key: &str) -> &'a [Value] {
    value[key].as_array().map_or(&[], Vec::as_slice)
}

fn set(value: &Value) -> bool {
    !(value.is_null() || value == false)
}

fn file_name(record: &Value) -> String {
    record["identity"]["file_name"]
        .as_str()
        .unwrap_or_default()
        .to_lowercase()
}

/// Words by which a document says that a printed figure is not the one to use.
const REVISIONS: [&str; 14] = [
    "revis",
    "restat",
    "correct",
    "amend",
    "updat",
    "errat",
    "supersed",
    "adjust",
    "reclassif",
    "exclud",
    "should read",
    "should be",
    " now ",
    "added to",
];

fn revision(line: &str) -> bool {
    let line = format!(" {} ", line.to_lowercase());
    REVISIONS.iter().any(|w| line.contains(w))
}

fn prose(record: &Value, table: &Value) -> Vec<String> {
    let blocks = list(record, "blocks")
        .iter()
        .filter(|b| !matches!(b["kind"].as_str(), Some("table" | "heading" | "furniture")))
        .map(|b| text(&b["text"]));
    let beside = list(table, "preamble")
        .iter()
        .chain(list(table, "notes_below"))
        .flat_map(|item| {
            item["cells"]
                .as_object()
                .into_iter()
                .flat_map(|cells| cells.values().map(text))
        });
    blocks.chain(beside).collect()
}

fn names(column: &Value) -> String {
    list(column, "header_path")
        .iter()
        .map(text)
        .collect::<Vec<_>>()
        .join(" ")
}

/// Why the table cannot be taken to be complete and correctly labelled, from the record alone.
fn structure_problem(record: &Value, table: &Value) -> Option<&'static str> {
    if table["header_basis"] == "none" {
        return Some("its column headings are not known");
    }
    let columns = list(table, "columns");
    let rows = list(table, "rows");
    let unheaded = columns
        .iter()
        .filter(|c| list(c, "header_path").is_empty())
        .count();
    if unheaded * 2 > columns.len() {
        return Some(
            "most columns have no heading, so the headings may not be where they were read",
        );
    }
    let consecutive = |key: &str, first: Option<u64>| {
        let numbers: Vec<u64> = rows
            .iter()
            .filter_map(|r| r["locator"][key].as_u64())
            .collect();
        let start = first.or_else(|| numbers.first().copied()).unwrap_or(0);
        numbers.len() == rows.len() && numbers.iter().zip(start..).all(|(a, b)| *a == b)
    };
    match record["kind"].as_str() {
        Some("workbook") => {
            if set(&table["filtered"]) {
                return Some("the sheet has an active filter, so which rows count is not clear");
            }
            if !list(table, "hidden_columns").is_empty()
                || rows.iter().any(|r| set(&r["locator"]["hidden"]))
            {
                return Some("the sheet hides rows or columns of the table");
            }
            (!consecutive("row", None)).then_some(
                "the sheet has blank rows inside the data and may hold more than one table",
            )
        }
        Some("csv") => {
            if text(&table["encoding"]).contains("fallback") {
                return Some("the file's text encoding could not be established");
            }
            let first = table["header_record"].as_u64().unwrap_or(1) + 1;
            if !consecutive("record", Some(first)) {
                return Some(
                    "the file has blank records inside the data and may hold more than one table",
                );
            }
            rows.iter()
                .any(|r| list(r, "cells").len() != columns.len())
                .then_some("some records have a different number of fields from the headings")
        }
        _ => {
            let heads = |t: &Value| -> Vec<String> {
                list(t, "columns")
                    .iter()
                    .map(|c| names(c).to_lowercase())
                    .collect()
            };
            // two tables with the same headings may be one table split by the author or by a page break
            let twin = list(record, "tables").iter().any(|other| {
                other["id"] != table["id"]
                    && (heads(other) == heads(table)
                        || (other["header_basis"] == "none"
                            && list(other, "columns").len() == columns.len()))
            });
            if twin {
                return Some("another table in the document may be its continuation");
            }
            rows.iter()
                .any(|r| list(r, "cells").is_empty())
                .then_some("a row has no cells")
        }
    }
}

/// Checks every format shares beyond the CSV ones: citable rows and no cell standing for several.
fn cell_problem(table: &Value) -> Option<&'static str> {
    for row in list(table, "rows") {
        if row["coverage"].as_f64().unwrap_or(0.0) < 0.999 || list(row, "passages").is_empty() {
            return Some("some rows cannot be traced to a citable passage");
        }
        let merged = list(row, "cells").iter().any(|c| {
            c["column_span"].as_u64().is_some_and(|n| n > 1)
                || c["row_span"].as_u64().is_some_and(|n| n > 1)
                || ["merged_from_row", "merged_range", "merged_into_anchor"]
                    .iter()
                    .any(|key| set(&c[*key]))
        });
        if merged {
            return Some("the table has merged cells among its rows");
        }
    }
    None
}

/// The currency a spreadsheet number format shows; `Err` when the format prints words of its own.
fn format_currency(format: &str) -> std::result::Result<BTreeSet<String>, ()> {
    let mut found = BTreeSet::new();
    let mut rest = String::new();
    let mut chars = format.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            // "[$€-407]" names a sign, "[$-409]" only a locale, "[Red]" a colour
            '[' => {
                let inside: String = chars.by_ref().take_while(|&c| c != ']').collect();
                if let Some(sign) = inside.strip_prefix('$') {
                    rest.push_str(sign.split('-').next().unwrap_or(""));
                }
            }
            '"' => {
                let inside: String = chars.by_ref().take_while(|&c| c != '"').collect();
                rest.push(' ');
                rest.push_str(&inside);
                rest.push(' ');
            }
            '\\' | '_' | '*' => {
                let next = chars.next();
                if c == '\\' {
                    rest.extend(next);
                }
            }
            _ => rest.push(c),
        }
    }
    for (symbol, code) in [
        ("$", "USD"),
        ("£", "GBP"),
        ("€", "EUR"),
        ("₹", "INR"),
        ("¥", "JPY/CNY"),
    ] {
        if rest.contains(symbol) {
            found.insert(code.to_string());
        }
    }
    for word in rest.split(|c: char| !c.is_alphabetic()) {
        if word.len() < 2 || word.chars().all(|c| "ymdhsYMDHSeE".contains(c)) {
            continue;
        }
        match docket_core::plan::currency_word(&word.to_lowercase()) {
            Some(code) => found.insert(code.to_string()),
            None if word == "General" => false,
            None => return Err(()),
        };
    }
    Ok(found)
}

/// Headings that count things. A note in a currency is not about them; a bare scale note may or may not be.
const COUNTED: [&str; 24] = [
    "units",
    "unit",
    "qty",
    "quantity",
    "count",
    "number",
    "headcount",
    "staff",
    "visits",
    "visitors",
    "items",
    "people",
    "employees",
    "orders",
    "crates",
    "seats",
    "vehicles",
    "beds",
    "pupils",
    "patients",
    "customers",
    "calls",
    "tickets",
    "volume",
];

struct Column<'a> {
    id: &'a Value,
    header: String,
    path: usize,
    unit: HeadingUnit,
    counted: bool,
}

/// One figure of one cell with its unit, or why it has none that can be trusted.
fn figure(
    column: &Column,
    cell: Option<&Value>,
    notes: &Stated,
    qualifiers: &[(String, String)],
    comma_decimal: bool,
) -> std::result::Result<(String, Unit), String> {
    let title = &column.header;
    let missing = || format!("{title} has no value in one of the rows; it is not treated as zero");
    let cell = cell.ok_or_else(missing)?;
    let value = text(cell.get("joined_value").unwrap_or(&cell["value"]));
    if is_missing(&value) {
        return Err(missing());
    }
    let unreadable =
        || format!("{title} holds {value:?}, which is not a number that can be read one way");
    let mut unit = column.unit.clone();
    // a note in a currency is about money, not about how many of something there are
    let none = Stated::default();
    let notes = if column.counted && !notes.currencies.is_empty() {
        &none
    } else {
        notes
    };
    let found = match cell["value_type"].as_str() {
        Some("number") => {
            let number = cell["derived"]["number"].as_str().ok_or_else(unreadable)?;
            let number = Decimal::parse(number)
                .map_err(|_| unreadable())?
                .to_string();
            unit.currencies.extend(
                format_currency(cell["number_format"].as_str().unwrap_or_default()).map_err(
                    |()| format!("the number format of {title} prints words of its own"),
                )?,
            );
            Amount {
                number,
                currency: None,
                percent: cell["derived"]["percent"] == true,
            }
        }
        Some("text") => amount(&value)
            .filter(|_| !(comma_decimal && value.contains(',')))
            .ok_or_else(unreadable)?,
        _ => {
            return Err(format!(
                "{title} holds a formula error or something that is not a number"
            ))
        }
    };
    if set(&cell["display_scale"]) {
        unit.scales
            .insert(format!("displayed in {}", text(&cell["display_scale"])));
    }
    // a unit in the column heading or the cell wins; the note fills in what they leave out
    if !(unit.percent || found.percent) && unit.measures.is_empty() {
        let money = unit.currencies.is_empty() && found.currency.is_none();
        let scaled = unit.scales.is_empty();
        let adds = (money && !notes.currencies.is_empty()) || (scaled && !notes.scales.is_empty());
        if adds && column.counted {
            return Err(format!(
                "a note gives a scale and {title} may be a count; its unit cannot be told"
            ));
        }
        let lower = title.to_lowercase();
        if scaled
            && !notes.scales.is_empty()
            && column.path > 1
            && [
                "(dollars)",
                "(usd)",
                "(euros)",
                "(pounds)",
                "(gbp)",
                "(eur)",
            ]
            .iter()
            .any(|w| lower.contains(w))
        {
            return Err(format!(
                "it is not clear whether the note's scale applies to {title}"
            ));
        }
        if money {
            unit.currencies.extend(notes.currencies.iter().cloned());
        }
        if scaled {
            unit.scales.extend(notes.scales.iter().cloned());
        }
        unit.measures.extend(notes.measures.iter().cloned());
    }
    let qualifiers: Vec<(&str, &str)> = qualifiers
        .iter()
        .map(|(c, v)| (c.as_str(), v.as_str()))
        .collect();
    let unit = unit_of(&unit, &found, &qualifiers)?;
    Ok((found.number, unit))
}

fn cell_of<'a>(row: &'a Value, column: &Value) -> Option<&'a Value> {
    list(row, "cells")
        .iter()
        .find(|c| c["column_id"] == *column)
}

/// Unit lines the workbook keeps with each passage (the sheet's notes above the headings).
fn sheet_notes(connection: &Connection, version: &str) -> Result<BTreeMap<String, Vec<String>>> {
    let mut statement = connection
        .prepare(
            "SELECT c.id, u.locator_json FROM evidence_units u JOIN chunks c ON c.evidence_unit_id = u.id \
             WHERE c.evidence_version_id = ?1 AND u.locator_json LIKE '%\"context\"%'",
        )
        .map_err(storage)?;
    let rows = statement
        .query_map([version], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
        })
        .map_err(storage)?;
    let mut out = BTreeMap::new();
    for row in rows {
        let (chunk, locator) = row.map_err(storage)?;
        let locator: Value = serde_json::from_str(&locator).unwrap_or_default();
        out.insert(chunk, list(&locator, "context").iter().map(text).collect());
    }
    Ok(out)
}

/// The unit lines that apply to the table, merged; `Err` when one of them cannot be read or they disagree.
fn notes(lines: &BTreeSet<String>) -> std::result::Result<Stated, String> {
    let mut all = Stated::default();
    for line in lines {
        let found = unit_notes::read(line).ok_or_else(|| {
            format!("the file states a unit in a way this build cannot read ({line:?})")
        })?;
        all.currencies.extend(found.currencies);
        all.scales.extend(found.scales);
        all.measures.extend(found.measures);
    }
    if all.currencies.len() > 1 || all.scales.len() > 1 || all.measures.len() > 1 {
        return Err("the file states more than one unit for this table".into());
    }
    Ok(all)
}

/// A verdict is kept while the record file is the one it was made from: checking a PDF table reads its whole original,
/// and one question reads every table it might be about. The record names the content, so the original cannot differ.
type Key = (PathBuf, String);
type Stamp = (u64, u64, Option<std::time::SystemTime>);
static CHECKED: LazyLock<Mutex<HashMap<Key, (Stamp, FileReading)>>> = LazyLock::new(Mutex::default);
const REMEMBERED: usize = 256;

/// `None` for the tables whose printed cells say everything: comma-separated files and plain spreadsheets.
pub(crate) fn read(
    connection: &Connection,
    data_dir: &Path,
    record: &Value,
    version: &str,
    table: &Value,
    plain: bool,
) -> Result<Option<FileReading>> {
    let path = record_path(data_dir, version);
    let stamp = std::fs::metadata(&path).ok().map(|f| {
        (
            fsx::path_identity(&path).map_or(0, |id| id.ino),
            f.len(),
            f.modified().ok(),
        )
    });
    let key = (path, text(&table["id"]));
    let checked = || CHECKED.lock().unwrap_or_else(PoisonError::into_inner);
    if let Some((then, found)) = checked().get(&key) {
        if Some(*then) == stamp {
            return Ok(Some(found.clone()));
        }
    }
    let found = check(connection, data_dir, record, version, table, plain)?;
    // only a table that passed: a refusal may be for a file that is back the next time
    if let Some((stamp, reading)) = stamp.zip(found.as_ref().filter(|f| f.refused.is_none())) {
        let mut checked = checked();
        if checked.len() >= REMEMBERED {
            checked.clear();
        }
        checked.insert(key, (stamp, reading.clone()));
    }
    Ok(found)
}

fn check(
    connection: &Connection,
    data_dir: &Path,
    record: &Value,
    version: &str,
    table: &Value,
    plain: bool,
) -> Result<Option<FileReading>> {
    let refused = |why: String| {
        Ok(Some(FileReading {
            refused: Some(why),
            ..FileReading::default()
        }))
    };
    let kind = record["kind"].as_str().unwrap_or_default();
    if kind == "csv" {
        return match structure_problem(record, table) {
            Some(why) => refused(why.into()),
            None => Ok(None),
        };
    }
    if plain {
        return Ok(None);
    }
    let name = file_name(record);
    if !(kind == "workbook" || name.ends_with(".pdf") || name.ends_with(".docx")) {
        return Ok(None);
    }
    if let Some(why) = structure_problem(record, table).or_else(|| cell_problem(table)) {
        return refused(why.into());
    }
    if prose(record, table).iter().any(|line| revision(line)) {
        return refused(
            "the file says figures were revised or adjusted; they are not applied here".into(),
        );
    }
    if table
        .get("context_ambiguities")
        .is_some_and(|a| !a.is_null() && a != &Value::Array(vec![]))
    {
        return refused(
            "a unit statement beside the table could belong to it or to the next one".into(),
        );
    }

    let rows = list(table, "rows");
    let mut lines = BTreeSet::new();
    if kind == "workbook" {
        let stored = sheet_notes(connection, version)?;
        let beside = rows
            .iter()
            .flat_map(|r| list(r, "passages"))
            .filter_map(|p| stored.get(p.as_str()?))
            .flatten()
            .cloned()
            .chain(prose(record, table));
        lines.extend(beside.filter(|line| unit_notes::mentions(line)));
    } else {
        // the parser's own unit declarations for this table
        for item in list(table, "preamble") {
            if item["declaration"] == true {
                lines.extend(
                    item["cells"]
                        .as_object()
                        .into_iter()
                        .flat_map(|c| c.values().map(text)),
                );
            }
        }
    }
    let notes = match notes(&lines) {
        Ok(notes) => notes,
        Err(why) => return refused(why),
    };

    if name.ends_with(".pdf") {
        let why = match originals::bytes(connection, data_dir, version)? {
            Some(original) => pdf_check::problem(record, table, &original),
            None => Some("the original PDF is not available to check the table against".into()),
        };
        if let Some(why) = why {
            return refused(why);
        }
    }

    let columns: Vec<Column> = list(table, "columns")
        .iter()
        .map(|c| {
            let mut header = names(c);
            if header.is_empty() {
                header = text(&c["name"]);
            }
            let (unit, words) = heading(&header);
            Column {
                id: &c["id"],
                path: list(c, "header_path").len(),
                counted: words.iter().any(|w| COUNTED.contains(&w.as_str())),
                header,
                unit,
            }
        })
        .collect();
    let value_of = |row: &Value, column: &Column| {
        cell_of(row, column.id).map_or_else(String::new, |c| {
            text(c.get("joined_value").unwrap_or(&c["value"]))
        })
    };
    let unit_columns: Vec<usize> = (0..columns.len())
        .filter(|&i| {
            is_unit_column(&columns[i].header)
                && !rows
                    .iter()
                    .any(|r| amount(&value_of(r, &columns[i])).is_some())
        })
        .collect();
    let comma_decimal: Vec<bool> = columns
        .iter()
        .map(|column| {
            rows.iter().any(|r| {
                value_of(r, column)
                    .trim()
                    .rsplit_once(',')
                    .is_some_and(|(_, tail)| {
                        (1..=2).contains(&tail.len()) && tail.bytes().all(|b| b.is_ascii_digit())
                    })
            })
        })
        .collect();
    let cells = rows
        .iter()
        .map(|row| {
            let qualifiers: Vec<(String, String)> = unit_columns
                .iter()
                .map(|&i| (columns[i].header.clone(), value_of(row, &columns[i])))
                .collect();
            columns
                .iter()
                .zip(&comma_decimal)
                .map(|(column, &comma)| {
                    figure(column, cell_of(row, column.id), &notes, &qualifiers, comma)
                })
                .collect()
        })
        .collect();
    let total_rows = rows
        .iter()
        .filter(|row| {
            list(row, "cells").iter().any(|c| {
                let formula = text(&c["formula"]).replace(' ', "").to_uppercase();
                ["=SUM(", "=+SUM(", "=SUBTOTAL(", "=AVERAGE(", "=AGGREGATE("]
                    .iter()
                    .any(|f| formula.starts_with(f))
            })
        })
        .map(|row| text(&row["id"]))
        .collect();
    Ok(Some(FileReading {
        refused: None,
        headerless: false,
        cells,
        total_rows,
    }))
}
