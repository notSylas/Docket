//! The structured record of a CSV file: `extract_csv`, `derive_value`, `assemble` and `link_csv`, written where
//! `structure_store.py` writes it.

use std::collections::HashMap;

use fancy_regex::Regex;
use serde_json::{json, Value};

use super::pyjson::{dumps, Layout};
use super::text::sha256_hex;
use super::Unsure;
use crate::pyfmt::is_space;

pub(crate) struct CsvSheet {
    pub records: Vec<Vec<String>>,
    pub has_header: bool,
    pub delimiter: String,
    /// No field holds anything: Python records no table.
    pub empty: bool,
}

/// What the record says it was built from.
pub(crate) struct Identity<'a> {
    pub source_id: &'a str,
    pub version_id: &'a str,
    pub content_hash: &'a str,
    pub file_name: &'a str,
    pub parser_name: &'a str,
    pub parser_version: &'a str,
}

/// `assemble`'s envelope around one kind of body.
fn envelope(identity: &Identity<'_>, kind: &str, tables: Vec<Value>) -> Value {
    json!({
        "schema": "docket.structure", "schema_version": 1, "builder_version": "5",
        "identity": {
            "source_id": identity.source_id, "evidence_version_id": identity.version_id,
            "content_hash": identity.content_hash, "file_name": identity.file_name,
            "parser_name": identity.parser_name, "parser_version": identity.parser_version,
        },
        "kind": kind, "blocks": [], "sections": [], "tables": tables,
    })
}

/// A workbook's record (`assemble` and `link_workbook`): `body` is what `extract_workbook` returns, `chunks` each
/// chunk's id and its unit's locator, in order.
pub(crate) fn workbook(
    identity: &Identity<'_>,
    body: &Value,
    chunks: &[(&str, &str)],
) -> Result<Value, Unsure> {
    let bad = || Unsure("workbook_record");
    let empty = |key: &str| body[key].as_array().is_some_and(Vec::is_empty);
    if !empty("blocks") || !empty("sections") {
        return Err(bad());
    }
    // A row's passages are the chunks whose range starts on it.
    let mut by_row: HashMap<(String, u64), Vec<&str>> = HashMap::new();
    for (chunk, locator) in chunks {
        let locator: Value = serde_json::from_str(locator).map_err(|_| bad())?;
        let cells = locator["range"].as_str().unwrap_or("");
        let number: String = cells
            .chars()
            .skip_while(|c| !c.is_ascii_digit())
            .take_while(char::is_ascii_digit)
            .collect();
        if let (Some(sheet), Ok(row)) = (locator["sheet"].as_str(), number.parse()) {
            by_row
                .entry((sheet.to_string(), row))
                .or_default()
                .push(chunk);
        }
    }
    let mut tables = Vec::new();
    for (position, table) in body["tables"]
        .as_array()
        .ok_or_else(bad)?
        .iter()
        .enumerate()
    {
        let mut table = table.clone();
        let sheet = table["sheet"].clone();
        let columns = table["columns"].as_array_mut().ok_or_else(bad)?;
        let names: Vec<Value> = columns.iter().map(|c| c["name"].clone()).collect();
        let table_id = id(
            "st",
            &json!([identity.version_id, 1, position, sheet, names]),
        );
        let mut column_ids = Vec::new();
        for column in columns {
            let column_id = id("sc", &json!([table_id, column["index"], column["name"]]));
            column["id"] = column_id.clone().into();
            column_ids.push(column_id);
        }
        for (index, row) in table["rows"]
            .as_array_mut()
            .ok_or_else(bad)?
            .iter_mut()
            .enumerate()
        {
            let cells = row["cells"].as_array_mut().ok_or_else(bad)?;
            let values: Vec<Value> = cells
                .iter()
                .map(|c| json!([c["column"], c.get("joined_value").unwrap_or(&c["value"])]))
                .collect();
            let row_id = id("sr", &json!([table_id, index, values]));
            for cell in cells {
                let column = cell["column"].as_u64().ok_or_else(bad)? as usize;
                cell["column_id"] = column_ids.get(column).ok_or_else(bad)?.clone().into();
            }
            row["id"] = row_id.into();
            row["index"] = index.into();
            let number = row["locator"]["row"].as_u64().ok_or_else(bad)?;
            let passages = sheet
                .as_str()
                .and_then(|s| by_row.get(&(s.to_string(), number)))
                .cloned()
                .unwrap_or_default();
            row["coverage"] = if passages.is_empty() { 0.0 } else { 1.0 }.into();
            row["passages"] = passages.into();
        }
        table["id"] = table_id.into();
        table["header_passages"] = json!([]);
        tables.push(table);
    }
    Ok(envelope(identity, "workbook", tables))
}

fn id(prefix: &str, parts: &Value) -> String {
    let digest = sha256_hex(dumps(parts, Layout::Spaced, false).as_bytes());
    format!("{prefix}_{}", &digest[..24])
}

struct Values {
    number: Regex,
    date: Regex,
}

impl Values {
    fn new() -> Result<Self, Unsure> {
        const S: &str = r"[\s\x1c-\x1f]*";
        let number = format!(
            r"\A(?P<open>\()?{S}(?P<sign>[-+−])?{S}(?P<currency>[$£€¥₹])?{S}(?P<sign2>[-−])?{S}(?P<number>(?:[0-9]{{1,3}}(?:,[0-9]{{3}})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+){S}(?P<percent>%)?{S}(?P<close>\))?\z"
        );
        let compile = |p: &str| Regex::new(p).map_err(|_| Unsure("pattern"));
        Ok(Self {
            number: compile(&number)?,
            date: compile(r"\A([0-9]{4})-([0-9]{2})-([0-9]{2})\z")?,
        })
    }

    /// `derive_value`: the one number or date a value can only mean.
    fn derive(&self, text: &str) -> Result<Option<Value>, Unsure> {
        let failed = |_| Unsure("pattern_backtracking");
        let value = text.trim_matches(is_space);
        if let Some(found) = self.date.captures(value).map_err(failed)? {
            let part = |i: usize| {
                found
                    .get(i)
                    .and_then(|m| m.as_str().parse::<u32>().ok())
                    .unwrap_or(0)
            };
            let (year, month, day) = (part(1), part(2), part(3));
            let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
            let days = match month {
                1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
                4 | 6 | 9 | 11 => 30,
                2 => 28 + u32::from(leap),
                _ => 0,
            };
            let real = year >= 1 && day >= 1 && day <= days;
            return Ok(real.then(|| json!({"type": "date", "date": value})));
        }
        let Some(found) = self.number.captures(value).map_err(failed)? else {
            return Ok(None);
        };
        let group = |name: &str| found.name(name).map(|m| m.as_str());
        let open = group("open").is_some();
        if open != group("close").is_some() {
            return Ok(None);
        }
        let number = group("number").unwrap_or("");
        let bytes = number.as_bytes();
        if bytes.len() > 1 && bytes[0] == b'0' && bytes[1].is_ascii_digit() {
            return Ok(None); // an identifier or code, not a quantity
        }
        let signs: Vec<&str> = [group("sign"), group("sign2")]
            .into_iter()
            .flatten()
            .collect();
        if signs.len() > 1 || (open && !signs.is_empty()) {
            return Ok(None);
        }
        let negative = open || signs.first().is_some_and(|s| *s != "+");
        // `str(Decimal(...))` of an unsigned literal without an exponent.
        let plain = number.replace(',', "");
        let (whole, fraction) = plain.split_once('.').unwrap_or((&plain, ""));
        let digits = format!("{whole}{fraction}");
        let significant = digits.trim_start_matches('0');
        // Beyond these Python rounds, or writes an exponent.
        if significant.len() > 28 || fraction.len() > 6 {
            return Err(Unsure("long_number"));
        }
        let whole = whole.trim_start_matches('0');
        let mut amount = String::from(if whole.is_empty() { "0" } else { whole });
        if !fraction.is_empty() {
            amount = format!("{amount}.{fraction}");
        }
        // The unary minus of a zero is a plain zero.
        if negative && !significant.is_empty() {
            amount.insert(0, '-');
        }
        let mut out = json!({"type": "number", "number": amount});
        if let Some(currency) = group("currency") {
            out["currency"] = currency.into();
        }
        if group("percent").is_some() {
            out["percent"] = true.into();
        }
        Ok(Some(out))
    }
}

fn filled(value: &str) -> bool {
    !value.chars().all(is_space)
}

/// The record with every row linked to `chunks`, given as `(chunk id, record, column)` in order.
pub(crate) fn record(
    identity: &Identity<'_>,
    encoding: &str,
    sheet: &CsvSheet,
    chunks: &[(String, u64, u64)],
) -> Result<Value, Unsure> {
    let mut by_cell: HashMap<(u64, u64), Vec<&str>> = HashMap::new();
    for (chunk, row, column) in chunks {
        by_cell.entry((*row, *column)).or_default().push(chunk);
    }
    let mut tables = Vec::new();
    if !sheet.empty {
        let values = Values::new()?;
        let version = identity.version_id;
        let headers = sheet.records.first().filter(|_| sheet.has_header);
        let width = sheet.records.iter().map(Vec::len).max().unwrap_or(0);
        let names: Vec<String> = (0..width)
            .map(|i| {
                headers
                    .and_then(|h| h.get(i))
                    .filter(|h| !h.is_empty())
                    .map_or_else(|| format!("Column {}", i + 1), String::clone)
            })
            .collect();
        let table_id = id("st", &json!([version, 1, 0, null, names]));
        let columns: Vec<Value> = names
            .iter()
            .enumerate()
            .map(|(i, name)| {
                let header = headers.and_then(|h| h.get(i)).filter(|h| !h.is_empty());
                let path: Vec<&String> = header.into_iter().collect();
                json!({"index": i, "name": name, "header_path": path,
                       "id": id("sc", &json!([table_id, i, name]))})
            })
            .collect();
        let head = usize::from(sheet.has_header);
        let mut rows = Vec::new();
        for (index, record) in sheet.records.iter().enumerate().skip(head) {
            if !record.iter().any(|v| filled(v)) {
                continue;
            }
            let number = index as u64 + 1;
            let mut cells = Vec::new();
            let mut pairs = Vec::new();
            let (mut passages, mut wanted, mut found) = (Vec::new(), 0u32, 0u32);
            for (column, value) in record.iter().enumerate() {
                let mut cell = json!({
                    "column": column, "value": value, "value_type": "text",
                    "locator": {"record": number, "column": column + 1},
                    "column_id": columns[column]["id"],
                });
                if let Some(derived) = values.derive(value)? {
                    cell["derived"] = derived;
                }
                cells.push(cell);
                pairs.push(json!([column, value]));
                if filled(value) {
                    wanted += 1;
                    if let Some(ids) = by_cell.get(&(number, column as u64 + 1)) {
                        found += 1;
                        for id in ids {
                            if !passages.contains(id) {
                                passages.push(*id);
                            }
                        }
                    }
                }
            }
            let coverage = if wanted == 0 {
                1.0
            } else {
                (f64::from(found) / f64::from(wanted) * 10_000.0).round() / 10_000.0
            };
            rows.push(json!({
                "locator": {"record": number}, "cells": cells, "index": rows.len(),
                "id": id("sr", &json!([table_id, rows.len(), pairs])),
                "passages": passages, "coverage": coverage,
            }));
        }
        let mut header_passages: Vec<&str> = Vec::new();
        if sheet.has_header {
            for column in 1..=width as u64 {
                for id in by_cell.get(&(1, column)).into_iter().flatten() {
                    if !header_passages.contains(id) {
                        header_passages.push(*id);
                    }
                }
            }
        }
        tables.push(json!({
            "columns": columns, "rows": rows, "id": table_id,
            "header_basis": if sheet.has_header { "first_record" } else { "none" },
            "delimiter": sheet.delimiter, "encoding": encoding,
            "header_passages": header_passages,
        }));
    }
    Ok(envelope(identity, "csv", tables))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn values_are_derived_as_python_derives_them() {
        let values = Values::new().unwrap();
        let number = |t: &str| {
            values
                .derive(t)
                .unwrap()
                .map(|v| v["number"].as_str().unwrap_or("").to_string())
        };
        assert_eq!(number("(1,234.50)").as_deref(), Some("-1234.50"));
        assert_eq!(number("$ -0.00").as_deref(), Some("0.00"));
        assert_eq!(number(".5 %").as_deref(), Some("0.5"));
        assert_eq!(number("007"), None);
        assert_eq!(number("1.234,5"), None);
        assert!(values.derive("2026-02-30").unwrap().is_none());
    }
}
