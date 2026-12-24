//! The document-level view of the library (`documents.list`): one record per (source, file), its current version only.
//! Mirrors `knowledge/sources/documents.py`; no absolute path, version id or chunk id leaves this module.

use std::collections::{HashMap, HashSet};
use std::path::Path;

use rusqlite::{params_from_iter, Connection};
use serde_json::{json, Value};

use crate::eligibility::document_id;
use crate::failure_text::document_error;
use crate::paths::{absolute, normpath};
use crate::pyfmt::{basename, casefold, display_names, extension, is_space, Named};
use crate::storage::{connect, placeholders, storage, Result};

const DEFAULT_LIMIT: usize = 200;

/// The request, already validated by the caller.
#[derive(Debug, Clone, Default)]
pub struct DocumentQuery {
    pub source_id: Option<String>,
    pub limit: Option<usize>,
    pub offset: usize,
    pub query: Option<String>,
    pub ids: Option<Vec<String>>,
}

struct Current {
    document_id: String,
    source_id: String,
    path: String,
    source_path: String,
    version_id: String,
    version_status: String,
    source_status: String,
    observed_at: String,
}

fn current(connection: &Connection, source_id: Option<&str>) -> Result<Vec<Current>> {
    let mut statement = connection
        .prepare(
            "SELECT v.id, v.source_id, v.file_path, v.status, v.observed_at, s.path, s.status \
             FROM evidence_versions v JOIN sources s ON s.id = v.source_id WHERE v.status != 'SUPERSEDED' \
             AND s.status NOT IN ('DELETED', 'TOMBSTONED', 'HARD_DELETE_PENDING') \
             AND (?1 IS NULL OR v.source_id = ?1)",
        )
        .map_err(storage)?;
    let mut rows = statement.query([source_id]).map_err(storage)?;
    let mut best: HashMap<(String, String), Current> = HashMap::new();
    while let Some(row) = rows.next().map_err(storage)? {
        let text = |i: usize| row.get::<_, Option<String>>(i).map_err(storage);
        let source_path = text(5)?.unwrap_or_default();
        let version = Current {
            document_id: String::new(),
            source_id: text(1)?.unwrap_or_default(),
            path: text(2)?
                .filter(|p| !p.is_empty())
                .unwrap_or_else(|| source_path.clone()),
            source_path,
            version_id: text(0)?.unwrap_or_default(),
            version_status: text(3)?.unwrap_or_default(),
            source_status: text(6)?.unwrap_or_default(),
            observed_at: text(4)?.unwrap_or_default(),
        };
        let key = (version.source_id.clone(), normpath(&version.path));
        let newer = best.get(&key).is_none_or(|held| {
            (&held.observed_at, &held.version_id) < (&version.observed_at, &version.version_id)
        });
        if newer {
            best.insert(key, version);
        }
    }
    Ok(best
        .into_values()
        .map(|d| Current {
            document_id: document_id(&d.source_id, &d.path),
            ..d
        })
        .collect())
}

fn relative_dir(path: &str, source_path: &str) -> String {
    let normalized = normpath(path);
    let parent = match normalized.rfind('/') {
        Some(0) => "/",
        Some(end) => &normalized[..end],
        None => ".",
    };
    let (dir, root) = (absolute(parent), absolute(source_path));
    match Path::new(&dir).strip_prefix(&root) {
        Ok(rest) => rest.to_string_lossy().into_owned(),
        Err(_) => String::new(),
    }
}

/// The stored UTC time as `isoformat()` with `Z`.
fn iso(stored: &str) -> Option<String> {
    if stored.is_empty() {
        return None;
    }
    let text = stored.replacen(' ', "T", 1);
    let text = text.strip_suffix(".000000").unwrap_or(&text);
    Some(format!("{}Z", text.trim_end_matches('Z')))
}

fn status(document: &Current) -> &'static str {
    if document.source_status != "ACTIVE" {
        return "unavailable";
    }
    match document.version_status.as_str() {
        "READY" | "TEXT_READY" => "ready",
        "PENDING" => "processing",
        "SUPERSEDED" => "unavailable",
        _ => "failed",
    }
}

fn names(connection: &Connection) -> Result<HashMap<String, String>> {
    let mut statement = connection
        .prepare(
            "SELECT id, path, display_name FROM sources WHERE status != 'DELETED' ORDER BY rowid",
        )
        .map_err(storage)?;
    let sources = statement
        .query_map([], |r| {
            Ok(Named {
                id: r.get(0)?,
                path: r.get(1)?,
                display_name: r.get(2)?,
            })
        })
        .map_err(storage)?
        .collect::<rusqlite::Result<Vec<_>>>()
        .map_err(storage)?;
    Ok(display_names(&sources))
}

fn library_total(connection: &Connection, source_id: Option<&str>) -> Result<usize> {
    connection
        .query_row(
            "SELECT COUNT(*) FROM (SELECT DISTINCT v.source_id, coalesce(v.file_path, s.path) FROM evidence_versions v \
             JOIN sources s ON s.id = v.source_id WHERE v.status != 'SUPERSEDED' \
             AND s.status NOT IN ('DELETED', 'TOMBSTONED', 'HARD_DELETE_PENDING') AND (?1 IS NULL OR v.source_id = ?1))",
            [source_id],
            |r| r.get::<_, i64>(0),
        )
        .map(|n| n as usize)
        .map_err(storage)
}

fn matches(document: &Current, needle: &str, names: &HashMap<String, String>) -> bool {
    let name = basename(&document.path);
    let folder = relative_dir(&document.path, &document.source_path);
    let source = names.get(&document.source_id).map_or("", String::as_str);
    [name, &folder, source, extension(name)]
        .iter()
        .any(|field| casefold(field).contains(needle))
}

fn record(
    connection: &Connection,
    d: &Current,
    names: &HashMap<String, String>,
    chunks: i64,
) -> Result<Value> {
    let name = basename(&d.path);
    let mut out = json!({
        "document_id": d.document_id,
        "name": name,
        "file_type": extension(name).to_lowercase(),
        "relative_dir": relative_dir(&d.path, &d.source_path),
        "source_id": d.source_id,
        "source_name": names.get(&d.source_id).map_or("", String::as_str),
        "source_status": d.source_status.to_lowercase(),
        "status": status(d),
        "version_status": d.version_status.to_lowercase(),
        "indexed_at": iso(&d.observed_at),
        "error": Value::Null,
        "chunks": chunks,
    });
    if d.version_status == "FAILED" {
        let reason: Option<String> = connection
            .query_row(
                "SELECT failure_reason FROM evidence_versions WHERE id = ?1",
                [&d.version_id],
                |r| r.get(0),
            )
            .map_err(storage)?;
        out["error"] = json!(document_error(reason.as_deref().unwrap_or(""), name));
    }
    Ok(out)
}

fn chunk_counts(connection: &Connection, page: &[&Current]) -> Result<HashMap<String, i64>> {
    let mut counts = HashMap::new();
    for batch in page.chunks(500) {
        let sql = format!(
            "SELECT evidence_version_id, COUNT(*) FROM chunks WHERE evidence_version_id IN ({}) GROUP BY 1",
            placeholders(batch.len())
        );
        let mut statement = connection.prepare(&sql).map_err(storage)?;
        let mut rows = statement
            .query(params_from_iter(batch.iter().map(|d| &d.version_id)))
            .map_err(storage)?;
        while let Some(row) = rows.next().map_err(storage)? {
            counts.insert(
                row.get::<_, String>(0).map_err(storage)?,
                row.get(1).map_err(storage)?,
            );
        }
    }
    Ok(counts)
}

/// A document that can be asked about now.
pub(crate) struct Ready {
    pub document_id: String,
    pub version_id: String,
    pub name: String,
}

/// The current version of each document, where it is ready.
pub(crate) fn current_ready(connection: &Connection) -> Result<Vec<Ready>> {
    Ok(current(connection, None)?
        .into_iter()
        .filter(|d| status(d) == "ready")
        .map(|d| Ready {
            name: basename(&d.path).to_string(),
            document_id: d.document_id,
            version_id: d.version_id,
        })
        .collect())
}

/// The `documents.list` result. A library with no database holds no documents.
pub fn list_documents(data_dir: &Path, request: &DocumentQuery) -> Result<Value> {
    let database = data_dir.join("docket.sqlite3");
    if !database.exists() {
        return Ok(json!({"documents": [], "total": 0, "library_total": 0, "has_more": false}));
    }
    let connection = connect(&database)?;
    connection.execute_batch("BEGIN").map_err(storage)?;
    let names = names(&connection)?;
    let source = request.source_id.as_deref();
    let mut documents = current(&connection, source)?;
    let (page, total, everything, has_more): (Vec<&Current>, usize, usize, bool) =
        match &request.ids {
            Some(ids) => {
                let mut seen = HashSet::new();
                let by_id: HashMap<&str, &Current> = documents
                    .iter()
                    .map(|d| (d.document_id.as_str(), d))
                    .collect();
                let page: Vec<&Current> = ids
                    .iter()
                    .filter(|id| seen.insert(id.as_str()))
                    .filter_map(|id| by_id.get(id.as_str()).copied())
                    .collect();
                let found = page.len();
                (page, found, library_total(&connection, source)?, false)
            }
            None => {
                let needle = casefold(
                    request
                        .query
                        .as_deref()
                        .unwrap_or("")
                        .trim_matches(is_space),
                );
                if !needle.is_empty() {
                    documents.retain(|d| matches(d, &needle, &names));
                }
                documents.sort_by_cached_key(|d| {
                    (
                        casefold(basename(&d.path)),
                        casefold(&relative_dir(&d.path, &d.source_path)),
                        d.document_id.clone(),
                    )
                });
                let total = documents.len();
                let everything = if needle.is_empty() {
                    total
                } else {
                    library_total(&connection, source)?
                };
                let page: Vec<&Current> = documents
                    .iter()
                    .skip(request.offset)
                    .take(request.limit.unwrap_or(DEFAULT_LIMIT))
                    .collect();
                let has_more = request.offset + page.len() < total;
                (page, total, everything, has_more)
            }
        };
    let counts = chunk_counts(&connection, &page)?;
    let records = page
        .iter()
        .map(|d| {
            record(
                &connection,
                d,
                &names,
                counts.get(&d.version_id).copied().unwrap_or(0),
            )
        })
        .collect::<Result<Vec<_>>>()?;
    Ok(
        json!({"documents": records, "total": total, "library_total": everything, "has_more": has_more}),
    )
}
