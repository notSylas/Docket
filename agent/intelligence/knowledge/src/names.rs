//! File names of versions, and the first passages of each: what `signals.py` and `identity_first.front_chunk_ids` read.

use std::collections::{BTreeSet, HashMap};
use std::path::Path;

use docket_core::query::{Boundary, DocumentName};
use rusqlite::Connection;

use crate::eligibility::eligible;
use crate::paths::file_name;
use crate::storage::{storage, Result};

const OPENING_PASSAGES: i64 = 6;

/// The names of the servable versions inside the boundary.
pub(crate) fn available(
    connection: &Connection,
    data_dir: &Path,
    boundary: &Boundary,
) -> Result<Vec<DocumentName>> {
    let now = eligible(connection, data_dir)?;
    let allowed: BTreeSet<&str> = boundary.version_ids.iter().map(String::as_str).collect();
    // only the versions asked about are read
    let mut statement = connection
        .prepare(
            "SELECT id, content_hash FROM evidence_versions WHERE id IN (SELECT value FROM json_each(?1))",
        )
        .map_err(storage)?;
    let wanted = serde_json::to_string(&allowed).map_err(storage)?;
    let hashes: HashMap<String, Option<String>> = statement
        .query_map([wanted], |r| Ok((r.get(0)?, r.get(1)?)))
        .map_err(storage)?
        .collect::<std::result::Result<_, _>>()
        .map_err(storage)?;
    Ok(now
        .versions
        .iter()
        .filter(|v| allowed.contains(v.id.as_str()))
        .map(|v| DocumentName {
            version_id: v.id.clone(),
            source_id: v.source_id.clone(),
            content_hash: hashes
                .get(&v.id)
                .cloned()
                .flatten()
                .unwrap_or_else(|| v.id.clone()),
            name: file_name(&v.path),
        })
        .collect())
}

pub(crate) fn unavailable(connection: &Connection) -> Result<Vec<String>> {
    let mut statement = connection
        .prepare(
            "SELECT DISTINCT COALESCE(v.file_path, s.path) FROM evidence_versions v \
             JOIN sources s ON s.id = v.source_id \
             WHERE NOT (s.status = 'ACTIVE' AND v.status IN ('READY', 'TEXT_READY'))",
        )
        .map_err(storage)?;
    let paths = statement
        .query_map([], |r| r.get::<_, Option<String>>(0))
        .map_err(storage)?
        .collect::<std::result::Result<Vec<_>, _>>()
        .map_err(storage)?;
    Ok(paths
        .into_iter()
        .flatten()
        .filter(|p| !p.is_empty())
        .map(|p| file_name(&p))
        .collect())
}

pub(crate) fn opening_chunks(
    connection: &Connection,
    allowed: &BTreeSet<&str>,
) -> Result<Vec<String>> {
    let mut statement = connection
        .prepare_cached(
            "SELECT id FROM chunks WHERE evidence_version_id = ?1 AND ordinal < ?2 ORDER BY ordinal",
        )
        .map_err(storage)?;
    let mut ids = vec![];
    for version in allowed {
        let found = statement
            .query_map((version, OPENING_PASSAGES), |r| r.get::<_, String>(0))
            .map_err(storage)?;
        for id in found {
            ids.push(id.map_err(storage)?);
        }
    }
    Ok(ids)
}
