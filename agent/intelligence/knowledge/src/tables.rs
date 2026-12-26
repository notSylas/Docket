//! Stored structured tables (`evidence_store/structure/v1/<version>.json`), read as `StructureReader.record` reads them:
//! the version must be in the boundary and current, and the record must belong to exactly that content.

use std::collections::{BTreeSet, HashMap};
use std::path::{Path, PathBuf};

use docket_core::plan::{singular, words};
use docket_core::query::{FileReading, QueryError, Row, Table, TableInfo};
use rusqlite::{Connection, OptionalExtension};
use serde_json::Value;

use crate::reading;
use crate::storage::{storage, Result};

const MAX_TERMS: usize = 4000;
const MAX_TERM_BYTES: usize = 40;
const SCHEMA: &str = "docket.structure";
const SCHEMA_VERSION: u32 = 1;
/// The builder whose headings and units this layer reads (`documents/structure/build.py`, `import/structure.rs`).
const BUILDER_VERSION: &str = "5";

pub(crate) fn record_path(data_dir: &Path, version: &str) -> PathBuf {
    data_dir.join(format!(
        "evidence_store/structure/v{SCHEMA_VERSION}/{version}.json"
    ))
}

/// The record for one version the caller has already found eligible; `None` when there is none or it does not match.
pub(crate) fn record(
    connection: &Connection,
    data_dir: &Path,
    version: &str,
) -> Result<Option<Value>> {
    if version.is_empty()
        || version.len() > 128
        || !version
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
    {
        return Ok(None);
    }
    let stored: Option<(String, String)> = connection
        .query_row(
            "SELECT content_hash, source_id FROM evidence_versions WHERE id = ?1",
            [version],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()
        .map_err(storage)?;
    let Some((content_hash, source_id)) = stored else {
        return Ok(None);
    };
    let Ok(bytes) = std::fs::read(record_path(data_dir, version)) else {
        return Ok(None);
    };
    let Ok(record) = serde_json::from_slice::<Value>(&bytes) else {
        return Ok(None);
    };
    let identity = &record["identity"];
    let matches = record["schema"] == SCHEMA
        && record["schema_version"]
            .as_u64()
            .is_none_or(|v| v == u64::from(SCHEMA_VERSION))
        && identity["content_hash"] == content_hash.as_str()
        && identity["source_id"] == source_id.as_str();
    Ok(matches.then_some(record))
}

fn list<'a>(value: &'a Value, key: &str) -> &'a [Value] {
    value[key].as_array().map_or(&[], Vec::as_slice)
}

pub(crate) fn text(value: &Value) -> String {
    match value {
        Value::Null => String::new(),
        Value::String(s) => s.clone(),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        other => other.to_string(),
    }
}

fn info(record: &Value, version: &str, position: usize, table: &Value) -> Result<TableInfo> {
    let field = |value: &Value| {
        value
            .as_str()
            .map(str::to_string)
            .ok_or_else(|| storage("a table record is malformed"))
    };
    Ok(TableInfo {
        table_id: field(&table["id"])?,
        version_id: version.to_string(),
        source_id: field(&record["identity"]["source_id"])?,
        source_name: field(&record["identity"]["file_name"])?,
        name: table["sheet"]
            .as_str()
            .filter(|s| !s.is_empty())
            .map_or_else(|| format!("Table {}", position + 1), str::to_string),
        columns: list(table, "columns")
            .iter()
            .map(|c| text(&c["name"]))
            .collect(),
        row_count: list(table, "rows").len(),
        terms: std::sync::Arc::new(terms(table)),
    })
}

/// The words of the rows' values, bounded, for choosing which tables a question is worth loading. Numbers are left out
/// unless they name a year: a figure is what a question asks for, not what it names a table by.
fn terms(table: &Value) -> BTreeSet<String> {
    let mut found = BTreeSet::new();
    for row in list(table, "rows") {
        for cell in list(row, "cells") {
            for word in words(&text(cell.get("joined_value").unwrap_or(&cell["value"]))) {
                let year = word.len() == 4 && (word.starts_with("19") || word.starts_with("20"));
                if (year || word.chars().any(char::is_alphabetic)) && word.len() <= MAX_TERM_BYTES {
                    found.insert(singular(&word).to_string());
                }
                if found.len() >= MAX_TERMS {
                    return found;
                }
            }
        }
    }
    found
}

pub(crate) fn infos(record: &Value, version: &str) -> Result<Vec<TableInfo>> {
    list(record, "tables")
        .iter()
        .enumerate()
        .map(|(n, t)| info(record, version, n, t))
        .collect()
}

/// Each passage of the version with the columns it holds, when its locator names them (CSV): a row passage lists them,
/// a library indexed earlier has one cell per passage.
fn chunk_locators(connection: &Connection, version: &str) -> Result<HashMap<String, Vec<u64>>> {
    let mut statement = connection
        .prepare(
            "SELECT c.id, u.locator_json FROM chunks c JOIN evidence_units u ON u.id = c.evidence_unit_id \
             WHERE c.evidence_version_id = ?1",
        )
        .map_err(storage)?;
    let rows = statement
        .query_map([version], |r| {
            let locator: Option<String> = r.get(1)?;
            let locator = locator.and_then(|t| serde_json::from_str::<Value>(&t).ok());
            let columns = locator.map_or_else(Vec::new, |l| match l["columns"].as_array() {
                Some(columns) => columns.iter().filter_map(Value::as_u64).collect(),
                None => l["column"].as_u64().into_iter().collect(),
            });
            Ok((r.get(0)?, columns))
        })
        .map_err(storage)?;
    rows.collect::<std::result::Result<_, _>>().map_err(storage)
}

/// Whether the passage holds column `number` (counted from 1).
fn holds(chunks: &HashMap<String, Vec<u64>>, passage: &str, number: Option<u64>) -> bool {
    number.is_some_and(|n| chunks.get(passage).is_some_and(|c| c.contains(&n)))
}

/// The named table of this record, rows as printed. `None` when the record does not hold it.
pub(crate) fn table(
    connection: &Connection,
    data_dir: &Path,
    record: &Value,
    version: &str,
    table_id: &str,
) -> Result<Option<Table>> {
    let Some((position, table)) = list(record, "tables")
        .iter()
        .enumerate()
        .find(|(_, t)| t["id"] == table_id)
    else {
        return Ok(None);
    };
    // The same refusals the Python engine makes before it reads any figure.
    let file = record["identity"]["file_name"]
        .as_str()
        .unwrap_or_default()
        .to_lowercase();
    if record["kind"] == "document" && !(file.ends_with(".pdf") || file.ends_with(".docx")) {
        return Err(QueryError::Unsupported(
            "tables in this file type cannot be computed over".into(),
        ));
    }
    let info = info(record, version, position, table)?;
    let chunks = chunk_locators(connection, version)?;
    let per_cell = record["kind"] == "csv";
    let columns = list(table, "columns");
    let mut rows = Vec::with_capacity(info.row_count);
    for row in list(table, "rows") {
        let passages = list(row, "passages");
        if passages
            .iter()
            .any(|p| p.as_str().is_none_or(|p| !chunks.contains_key(p)))
        {
            // Python links the rows to the new passages again; this layer does not.
            return Err(QueryError::Unsupported(
                "the table's passages were re-chunked since it was recorded".into(),
            ));
        }
        // indexed once per row: a wide table is not searched cell by cell
        let mut cells: HashMap<&str, &Value> = HashMap::new();
        for cell in list(row, "cells") {
            if let Some(column) = cell["column_id"].as_str() {
                cells.entry(column).or_insert(cell);
            }
        }
        let first = passages.first().and_then(Value::as_str);
        let mut values = Vec::with_capacity(columns.len());
        let mut citing = Vec::with_capacity(columns.len());
        for column in columns {
            let cell = column["id"].as_str().and_then(|id| cells.get(id));
            values.push(cell.map_or_else(String::new, |c| {
                text(c.get("joined_value").unwrap_or(&c["value"]))
            }));
            citing.push(if per_cell {
                // The passage of this very column of this row; a cell with none is cited by nothing, not by a neighbour.
                let number = column["index"].as_u64().map(|i| i + 1);
                passages
                    .iter()
                    .filter_map(Value::as_str)
                    .find(|p| holds(&chunks, p, number))
                    .map(str::to_string)
            } else {
                first.map(str::to_string)
            });
        }
        rows.push(Row {
            row_id: text(&row["id"]),
            chunk_id: first.map(str::to_string),
            cells: values,
            cell_chunk_ids: citing,
        });
    }
    let plain_spreadsheet = plain(record, table) && !has_context(connection, version)?;
    // Nothing may be computed from a table with unnamed columns. It is still returned, so that the planner can tell a
    // question about it from one that only shares the library with it.
    let stale = record["builder_version"]
        .as_str()
        .is_some_and(|v| v != BUILDER_VERSION);
    let file = if stale {
        Some(FileReading {
            refused: Some(
                "this table was read by an older version of Docket; re-index the file to compute over it".into(),
            ),
            ..FileReading::default()
        })
    } else if table["header_basis"] == "none" {
        Some(FileReading {
            refused: Some("the table has no header that can be read reliably".into()),
            headerless: true,
            ..FileReading::default()
        })
    } else {
        reading::read(
            connection,
            data_dir,
            record,
            version,
            table,
            plain_spreadsheet,
        )?
    };
    Ok(Some(Table {
        info,
        rows,
        plain_spreadsheet,
        file,
    }))
}

/// The heading passage of each column of a CSV table; other formats repeat their headings inside the row passages.
pub(crate) fn headings(
    connection: &Connection,
    record: &Value,
    version: &str,
    table_id: &str,
) -> Result<Vec<Option<String>>> {
    let Some(table) = list(record, "tables")
        .iter()
        .find(|t| t["id"] == table_id)
        .filter(|_| record["kind"] == "csv")
    else {
        return Ok(vec![]);
    };
    let chunks = chunk_locators(connection, version)?;
    Ok(list(table, "columns")
        .iter()
        .map(|column| {
            let number = column["index"].as_u64().map(|i| i + 1);
            list(table, "header_passages")
                .iter()
                .filter_map(Value::as_str)
                .find(|p| holds(&chunks, p, number))
                .map(str::to_string)
        })
        .collect())
}

/// Number formats that only say how many places are shown.
const PLAIN_FORMATS: [&str; 5] = ["General", "0", "0.00", "#,##0", "#,##0.00"];

/// A one-table workbook whose sheet is a heading row and complete rows of unformatted values. Anything else (a title
/// above the headings, a note, a scale or currency format, a formula, a merged or hidden cell) is left to Python.
fn plain(record: &Value, table: &Value) -> bool {
    let unset = |value: &Value| value.is_null() || value == false;
    let empty = |key: &str| table[key].as_array().is_none_or(Vec::is_empty);
    let columns = list(table, "columns");
    let headed = columns.iter().all(|c| {
        let letter = c["letter"].as_str().unwrap_or_default();
        let name = c["name"].as_str().unwrap_or_default();
        !name.trim().is_empty() && name != format!("Column {letter}")
    });
    let value = |cell: &Value| {
        !text(&cell["value"]).trim().is_empty()
            && [
                "formula",
                "display_scale",
                "merged_range",
                "merged_into_anchor",
            ]
            .iter()
            .all(|key| unset(&cell[*key]))
            && cell["number_format"]
                .as_str()
                .is_none_or(|f| PLAIN_FORMATS.contains(&f))
    };
    record["kind"] == "workbook"
        && list(record, "tables").len() == 1
        && table["header_basis"] == "first_non_empty_row"
        && table["header_row"] == 1
        && unset(&table["filtered"])
        && empty("merged_ranges")
        && empty("hidden_columns")
        && headed
        && list(table, "rows").iter().all(|row| {
            unset(&row["role"])
                && unset(&row["context"])
                && unset(&row["locator"]["hidden"])
                && list(row, "cells").len() == columns.len()
                && list(row, "cells").iter().all(value)
        })
}

/// Unit, scope or period lines the workbook states beside its rows.
fn has_context(connection: &Connection, version: &str) -> Result<bool> {
    connection
        .query_row(
            "SELECT EXISTS (SELECT 1 FROM evidence_units u JOIN chunks c ON c.evidence_unit_id = u.id \
             WHERE c.evidence_version_id = ?1 AND u.locator_json LIKE '%\"context\"%')",
            [version],
            |r| r.get(0),
        )
        .map_err(storage)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn record(cell: Value, sheet: Value) -> (Value, Value) {
        let mut table = json!({
            "header_basis": "first_non_empty_row", "header_row": 1, "merged_ranges": [], "hidden_columns": [],
            "filtered": false,
            "columns": [{"name": "Item", "letter": "A"}, {"name": "Qty", "letter": "B"}],
            "rows": [{"locator": {"row": 2}, "cells": [{"value": "Kettle"}, cell]}],
        });
        for (key, value) in sheet.as_object().cloned().unwrap_or_default() {
            table[key] = value;
        }
        (
            json!({"kind": "workbook", "tables": [table.clone()]}),
            table,
        )
    }

    #[test]
    fn a_table_of_an_older_builder_is_not_computed_over() {
        let connection = Connection::open_in_memory().unwrap();
        connection
            .execute_batch(
                "CREATE TABLE evidence_units (id TEXT, locator_json TEXT);
                 CREATE TABLE chunks (id TEXT, evidence_unit_id TEXT, evidence_version_id TEXT);",
            )
            .unwrap();
        let record = |builder: &str| {
            json!({"kind": "csv", "builder_version": builder, "identity": {"file_name": "a.csv", "source_id": "s"},
                "tables": [{"id": "t", "columns": [{"id": "c0", "name": "Qty", "index": 0}], "rows": []}]})
        };
        let refused = |builder: &str| {
            let found = table(
                &connection,
                Path::new("/nonexistent"),
                &record(builder),
                "v",
                "t",
            )
            .unwrap()
            .unwrap();
            found.file.and_then(|f| f.refused)
        };
        assert!(refused("3").unwrap().contains("older version"));
        assert!(refused(BUILDER_VERSION).is_none_or(|why| !why.contains("older version")));
    }

    #[test]
    fn only_a_workbook_that_states_nothing_more_is_plain() {
        let is_plain = |cell: Value, sheet: Value| {
            let (record, table) = record(cell, sheet);
            plain(&record, &table)
        };
        assert!(is_plain(json!({"value": 4}), json!({})));
        assert!(is_plain(
            json!({"value": 4.5, "number_format": "#,##0.00"}),
            json!({})
        ));
        for cell in [
            json!({"value": 4, "number_format": "#,##0,"}),
            json!({"value": 0.2, "number_format": "0%"}),
            json!({"value": 4, "number_format": "\"$\"#,##0"}),
            json!({"value": 4, "formula": "=A1"}),
            json!({"value": 4, "merged_range": "A2:B2"}),
            json!({"value": ""}),
        ] {
            assert!(!is_plain(cell.clone(), json!({})), "{cell}");
        }
        for sheet in [
            json!({"header_row": 3}),
            json!({"header_basis": "sheet_header_band"}),
            json!({"filtered": true}),
            json!({"hidden_columns": ["C"]}),
            json!({"columns": [{"name": "Amounts in thousands", "letter": "A"}, {"name": "Column B", "letter": "B"}]}),
        ] {
            assert!(!is_plain(json!({"value": 4}), sheet.clone()), "{sheet}");
        }
    }
}
