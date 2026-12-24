//! Stored structured tables (`evidence_store/structure/v1/<version>.json`), read as `StructureReader.record` reads them:
//! the version must be in the boundary and current, and the record must belong to exactly that content.

use std::collections::HashMap;
use std::path::Path;

use docket_core::query::{QueryError, Row, Table, TableInfo};
use rusqlite::{Connection, OptionalExtension};
use serde_json::Value;

use crate::storage::{storage, Result};

const SCHEMA: &str = "docket.structure";
const SCHEMA_VERSION: u32 = 1;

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
    let path = data_dir.join(format!(
        "evidence_store/structure/v{SCHEMA_VERSION}/{version}.json"
    ));
    let Ok(bytes) = std::fs::read(path) else {
        return Ok(None);
    };
    let Ok(record) = serde_json::from_slice::<Value>(&bytes) else {
        return Ok(None);
    };
    let identity = &record["identity"];
    let matches = record["schema"] == SCHEMA
        && identity["content_hash"] == content_hash.as_str()
        && identity["source_id"] == source_id.as_str();
    Ok(matches.then_some(record))
}

fn list<'a>(value: &'a Value, key: &str) -> &'a [Value] {
    value[key].as_array().map_or(&[], Vec::as_slice)
}

fn text(value: &Value) -> String {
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
    })
}

pub(crate) fn infos(record: &Value, version: &str) -> Result<Vec<TableInfo>> {
    list(record, "tables")
        .iter()
        .enumerate()
        .map(|(n, t)| info(record, version, n, t))
        .collect()
}

/// Each passage of the version with the column it holds, when its locator names one (CSV).
fn chunk_locators(connection: &Connection, version: &str) -> Result<HashMap<String, Option<u64>>> {
    let mut statement = connection
        .prepare(
            "SELECT c.id, u.locator_json FROM chunks c JOIN evidence_units u ON u.id = c.evidence_unit_id \
             WHERE c.evidence_version_id = ?1",
        )
        .map_err(storage)?;
    let rows = statement
        .query_map([version], |r| {
            let locator: Option<String> = r.get(1)?;
            let column = locator
                .and_then(|t| serde_json::from_str::<Value>(&t).ok())
                .and_then(|l| l["column"].as_u64());
            Ok((r.get(0)?, column))
        })
        .map_err(storage)?;
    rows.collect::<std::result::Result<_, _>>().map_err(storage)
}

/// The named table of this record, rows as printed. `None` when the record does not hold it.
pub(crate) fn table(
    connection: &Connection,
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
    if table["header_basis"] == "none" {
        return Err(QueryError::Unsupported(
            "the table has no header that can be read reliably".into(),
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
        let cells = list(row, "cells");
        let first = passages.first().and_then(Value::as_str);
        let mut values = Vec::with_capacity(columns.len());
        let mut citing = Vec::with_capacity(columns.len());
        for column in columns {
            let cell = cells.iter().find(|cell| cell["column_id"] == column["id"]);
            values.push(cell.map_or_else(String::new, |c| {
                text(c.get("joined_value").unwrap_or(&c["value"]))
            }));
            citing.push(if per_cell {
                // The passage of this very column of this row; a cell with none is cited by nothing, not by a neighbour.
                let number = column["index"].as_u64().map(|i| i + 1);
                passages
                    .iter()
                    .filter_map(Value::as_str)
                    .find(|p| number.is_some() && chunks.get(*p).is_some_and(|c| *c == number))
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
    Ok(Some(Table { info, rows }))
}
