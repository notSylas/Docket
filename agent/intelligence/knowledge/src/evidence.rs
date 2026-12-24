//! Citable passages from SQLite (`knowledge/retrieval/resolver.py`). The one place citation labels are built.

use std::collections::{BTreeSet, HashMap};

use docket_core::query::{Passage, QueryError};
use rusqlite::{params_from_iter, Connection, OptionalExtension};

use crate::eligibility::document_id;
use crate::location::{describe, Position};
use crate::paths::file_name;
use crate::storage::{placeholders, storage, Result};

const BATCH: usize = 500;

fn load(
    connection: &Connection,
    ids: &[&str],
    allowed: &BTreeSet<&str>,
) -> Result<HashMap<String, Passage>> {
    let mut found = HashMap::new();
    for batch in ids.chunks(BATCH) {
        let sql = format!(
            "SELECT c.id, c.text, c.source_id, c.evidence_version_id, c.heading, c.page_start, c.page_end, c.ordinal, \
             v.file_path, s.path, u.unit_kind, u.locator_json FROM chunks c \
             JOIN sources s ON c.source_id = s.id JOIN evidence_versions v ON c.evidence_version_id = v.id \
             JOIN evidence_units u ON c.evidence_unit_id = u.id \
             WHERE c.id IN ({}) AND s.status = 'ACTIVE' AND v.status IN ('READY', 'TEXT_READY')",
            placeholders(batch.len())
        );
        let mut statement = connection.prepare(&sql).map_err(storage)?;
        let mut rows = statement.query(params_from_iter(batch)).map_err(storage)?;
        while let Some(row) = rows.next().map_err(storage)? {
            let passage = passage(row).map_err(storage)?;
            if allowed.contains(passage.version_id.as_str()) {
                found.insert(passage.chunk_id.clone(), passage);
            }
        }
    }
    Ok(found)
}

fn passage(row: &rusqlite::Row) -> rusqlite::Result<Passage> {
    let chunk_id: String = row.get(0)?;
    let source_id: String = row.get(2)?;
    let heading: Option<String> = row.get(4)?;
    let page_start: Option<i64> = row.get(5)?;
    let version_file: Option<String> = row.get(8)?;
    let path = match version_file.filter(|f| !f.is_empty()) {
        Some(file) => file,
        None => row.get(9)?,
    };
    let name = file_name(&path);
    let unit_kind: String = row.get(10)?;
    let locator: Option<String> = row.get(11)?;
    let section = describe(&Position {
        file_name: &name,
        heading: heading.as_deref(),
        unit_kind: &unit_kind,
        locator_json: locator.as_deref(),
        page_start,
        page_end: row.get(6)?,
        ordinal: row.get(7)?,
    });
    let label = format!(
        "[{name} #{}]",
        chunk_id.chars().take(12).collect::<String>()
    );
    Ok(Passage {
        document_id: Some(document_id(&source_id, &path)),
        chunk_id,
        source_id,
        version_id: row.get(3)?,
        source_name: name,
        citation_label: label,
        text: row.get(1)?,
        score: 0.0,
        page: page_start,
        section,
    })
}

/// The passages for `ids`, in that order. An id that is missing, revoked or outside `allowed` refuses the whole read.
/// A provisional id that was replaced by full indexing resolves to its replacement.
pub(crate) fn resolve(
    connection: &Connection,
    ids: &[&str],
    allowed: &BTreeSet<&str>,
) -> Result<Vec<Passage>> {
    let found = load(connection, ids, allowed)?;
    let mut aliases = HashMap::new();
    for id in ids.iter().filter(|id| !found.contains_key(**id)) {
        let new: Option<Option<String>> = connection
            .query_row(
                "SELECT new_chunk_id FROM chunk_aliases WHERE old_chunk_id = ?1",
                [id],
                |r| r.get(0),
            )
            .optional()
            .map_err(storage)?;
        if let Some(Some(new)) = new {
            aliases.insert(id.to_string(), new);
        }
    }
    let replacements: Vec<&str> = aliases.values().map(String::as_str).collect();
    let replaced = load(connection, &replacements, allowed)?;
    ids.iter()
        .map(|id| {
            found
                .get(*id)
                .or_else(|| aliases.get(*id).and_then(|new| replaced.get(new)))
                .cloned()
                .ok_or(QueryError::Unauthorized)
        })
        .collect()
}
