//! From what the caller asked to search to the versions it may search. Mirrors `intelligence/query/scope.py` and
//! `knowledge/sources/documents.py`: a scope narrows the eligible set and never widens it.

use std::collections::{HashMap, HashSet};
use std::path::Path;

use docket_core::query::{Boundary, QueryError, ScopeRequest};
use rusqlite::{Connection, OptionalExtension};

use crate::eligibility::{document_id, eligible, Eligible};
use crate::paths::{folder_spellings, inside, normpath};
use crate::storage::{storage, Result};

const MAX_DOCUMENTS: usize = 50;
const MAX_DOCUMENT_ID_LENGTH: usize = 200;

pub(crate) fn resolve(
    connection: &Connection,
    data_dir: &Path,
    scope: &ScopeRequest,
) -> Result<Boundary> {
    let all = eligible(connection, data_dir)?;
    let version_ids: Vec<String> = match scope {
        ScopeRequest::All => all.versions.iter().map(|v| v.id.clone()).collect(),
        ScopeRequest::Source(source) => {
            let ids: Vec<String> = all
                .versions
                .iter()
                .filter(|v| &v.source_id == source)
                .map(|v| v.id.clone())
                .collect();
            if ids.is_empty() && !source_is_active(connection, source)? {
                return Err(QueryError::Unauthorized);
            }
            ids
        }
        ScopeRequest::Folder(folder) if !folder.is_empty() => {
            let spellings = folder_spellings(folder);
            all.versions
                .iter()
                .filter(|v| spellings.iter().any(|f| inside(&v.path, f)))
                .map(|v| v.id.clone())
                .collect()
        }
        ScopeRequest::Folder(_) => Vec::new(),
        ScopeRequest::Documents(ids) => documents(connection, &all, ids)?,
    };
    if version_ids.is_empty() {
        return Err(QueryError::NoContent);
    }
    Ok(Boundary { version_ids })
}

fn source_is_active(connection: &Connection, source: &str) -> Result<bool> {
    let status: Option<String> = connection
        .query_row("SELECT status FROM sources WHERE id = ?1", [source], |r| {
            r.get(0)
        })
        .optional()
        .map_err(storage)?;
    Ok(status.as_deref() == Some("ACTIVE"))
}

/// The current version of every selected document. One unavailable document refuses the whole selection.
fn documents(connection: &Connection, all: &Eligible, requested: &[String]) -> Result<Vec<String>> {
    let well_formed = requested.len() <= 10 * MAX_DOCUMENTS
        && requested.iter().all(|i| {
            !i.is_empty() && i.chars().count() <= MAX_DOCUMENT_ID_LENGTH && !i.contains('\0')
        });
    let mut seen = HashSet::new();
    let wanted: Vec<&str> = requested
        .iter()
        .map(String::as_str)
        .filter(|i| seen.insert(*i))
        .collect();
    if !well_formed || wanted.is_empty() || wanted.len() > MAX_DOCUMENTS {
        return Err(QueryError::Unauthorized);
    }
    // The current version of a document is its latest one that is not superseded, whatever its state.
    let mut statement = connection
        .prepare(
            "SELECT v.id, v.source_id, v.file_path, v.observed_at, s.path FROM evidence_versions v \
             JOIN sources s ON s.id = v.source_id WHERE v.status != 'SUPERSEDED' \
             AND s.status NOT IN ('DELETED', 'TOMBSTONED', 'HARD_DELETE_PENDING')",
        )
        .map_err(storage)?;
    let mut rows = statement.query([]).map_err(storage)?;
    let mut current: HashMap<(String, String), (String, String)> = HashMap::new();
    while let Some(row) = rows.next().map_err(storage)? {
        let id: String = row.get(0).map_err(storage)?;
        let source: String = row.get(1).map_err(storage)?;
        let file: Option<String> = row.get(2).map_err(storage)?;
        let observed: Option<String> = row.get(3).map_err(storage)?;
        let source_path: String = row.get(4).map_err(storage)?;
        let path = file.filter(|f| !f.is_empty()).unwrap_or(source_path);
        let order = (observed.unwrap_or_default(), id);
        let slot = current.entry((source, normpath(&path))).or_default();
        if *slot < order {
            *slot = order;
        }
    }
    let by_id: HashMap<String, &str> = current
        .iter()
        .map(|((source, path), (_, id))| (document_id(source, path), id.as_str()))
        .collect();
    let servable = all.servable();
    wanted
        .iter()
        .map(|document| {
            by_id
                .get(*document)
                .filter(|version| servable.contains(**version))
                .map(|version| version.to_string())
                .ok_or(QueryError::Unauthorized)
        })
        .collect()
}
