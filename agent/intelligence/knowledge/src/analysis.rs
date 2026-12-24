//! `documents.analyze` (`intelligence/analysis/observe.py`), read-only and model-free: how much of a request each
//! document holds, and what can be computed or quoted from it. The replies have the worker's shape.

mod conditions;
mod observe;

use std::collections::{BTreeSet, HashSet};
use std::path::Path;

use docket_core::query::QueryError;
use rusqlite::Connection;
use serde_json::{json, Value};

use crate::eligibility::eligible;
use crate::evidence::resolve;
use crate::listing::{current_ready, Ready};
use crate::pyfmt::{casefold, chars, extension};
use crate::storage::{connect, storage, Result};
use crate::tables;

const TABULAR: [&str; 5] = ["csv", "tsv", "xlsx", "xlsm", "xls"];
const MAX_DOCUMENTS: usize = 50;
const MAX_CHUNKS: usize = 400;
const MAX_ITEMS: usize = 40;

/// The request, already validated by the caller.
#[derive(Debug, Clone)]
pub enum Analysis {
    /// Per document, the share of the query's subject words found together.
    Coverage {
        query: String,
        ids: Option<Vec<String>>,
    },
    /// Computed observations and quoted conditions.
    Observations { ids: Option<Vec<String>> },
}

struct Chunk {
    id: String,
    text: String,
}

const STOP: &str = "what which when where who why how is are was were the a an of in on for to me my our your you i we can \
    could would should please tell give show explain about with do does did much many be have has had any some there from \
    between okay so well now just actually us am if or and like that this these those it its their his her they them than \
    then take takes need needs";

/// The subject words of a text, cut to five characters.
fn stems(text: &str) -> BTreeSet<String> {
    text.split(|c: char| !c.is_alphanumeric())
        .filter(|w| w.chars().count() > 2)
        .filter_map(|w| {
            let folded = casefold(w);
            (!STOP.split_whitespace().any(|s| s == folded)).then(|| chars(&folded, 5))
        })
        .collect()
}

fn tabular(name: &str) -> bool {
    TABULAR.contains(&extension(name).to_lowercase().as_str())
}

/// `Path(name).stem`.
fn stem(name: &str) -> &str {
    let extension = extension(name);
    if extension.is_empty() {
        name
    } else {
        &name[..name.len() - extension.len() - 1]
    }
}

fn chunks(connection: &Connection, version: &str) -> Result<Vec<Chunk>> {
    let mut statement = connection
        .prepare_cached(
            "SELECT c.id, c.text FROM chunks c JOIN evidence_units u ON c.evidence_unit_id = u.id \
             WHERE c.evidence_version_id = ?1 ORDER BY c.ordinal, c.id LIMIT ?2",
        )
        .map_err(storage)?;
    let rows = statement
        .query_map((version, MAX_CHUNKS as i64), |r| {
            Ok(Chunk {
                id: r.get(0)?,
                text: r.get(1)?,
            })
        })
        .map_err(storage)?;
    rows.collect::<std::result::Result<_, _>>().map_err(storage)
}

fn tables_of(connection: &Connection, data_dir: &Path, version: &str) -> Result<Vec<Value>> {
    Ok(tables::record(connection, data_dir, version)?
        .and_then(|r| r["tables"].as_array().cloned())
        .unwrap_or_default())
}

/// The record names passages that are gone (the file was re-chunked). The worker links them again; this layer does not.
fn check_passages(connection: &Connection, version: &str, tables: &[Value]) -> Result<()> {
    if tables.is_empty() {
        return Ok(());
    }
    let mut statement = connection
        .prepare_cached("SELECT id FROM chunks WHERE evidence_version_id = ?1")
        .map_err(storage)?;
    let held: HashSet<String> = statement
        .query_map([version], |r| r.get(0))
        .map_err(storage)?
        .collect::<std::result::Result<_, _>>()
        .map_err(storage)?;
    let gone = tables.iter().any(|t| {
        t["rows"]
            .as_array()
            .into_iter()
            .flatten()
            .map(|r| &r["passages"])
            .chain([&t["header_passages"]])
            .flat_map(|p| p.as_array().into_iter().flatten())
            .any(|p| p.as_str().is_none_or(|p| !held.contains(p)))
    });
    if gone {
        return Err(QueryError::Unsupported(
            "a table's passages were re-chunked since it was recorded".into(),
        ));
    }
    Ok(())
}

fn coverage(
    connection: &Connection,
    data_dir: &Path,
    documents: &[Ready],
    query: &str,
) -> Result<Vec<Value>> {
    let wanted = stems(query);
    if wanted.is_empty() {
        return Ok(Vec::new());
    }
    let held = |words: &BTreeSet<String>| wanted.intersection(words).cloned().collect();
    documents
        .iter()
        .map(|d| {
            let titled = stems(&stem(&d.name).replace(['-', '_'], " "));
            let is_tabular = tabular(&d.name);
            let best: BTreeSet<String> = if is_tabular {
                let mut words = titled.clone();
                for table in tables_of(connection, data_dir, &d.version_id)? {
                    let list = |key: &str| table[key].as_array().cloned().unwrap_or_default();
                    let columns: Vec<String> = list("columns")
                        .iter()
                        .map(|c| tables::text(&c["name"]))
                        .collect();
                    words.extend(stems(&columns.join(" ")));
                    let labels: Vec<String> = list("rows")
                        .iter()
                        .filter_map(|r| r["cells"].get(0))
                        .map(observe::cell_text)
                        .collect();
                    words.extend(stems(&labels.join(" ")));
                }
                held(&words)
            } else {
                let mut best: BTreeSet<String> = held(&titled);
                for chunk in chunks(connection, &d.version_id)? {
                    let mut words = stems(&chunk.text);
                    words.extend(titled.iter().cloned());
                    let found: BTreeSet<String> = held(&words);
                    if found.len() > best.len() {
                        best = found;
                    }
                }
                best
            };
            Ok(json!({
                "document_id": d.document_id,
                "name": d.name,
                "tabular": is_tabular,
                "matched": best.len(),
                "wanted": wanted.len(),
                "title_matched": wanted.intersection(&titled).count(),
            }))
        })
        .collect()
}

/// Citations for the passages the items name, one per passage.
fn citations(connection: &Connection, version: &str, used: &[&str]) -> Result<Vec<Value>> {
    let mut seen = HashSet::new();
    let ids: Vec<&str> = used.iter().copied().filter(|id| seen.insert(*id)).collect();
    let mut resolved = HashSet::new();
    Ok(resolve(connection, &ids, &BTreeSet::from([version]))?
        .into_iter()
        .filter(|p| resolved.insert(p.chunk_id.clone()))
        .map(|p| {
            json!({
                "label": p.citation_label,
                "source_display_name": p.source_name,
                "chunk_id": p.chunk_id,
                "excerpt": chars(&p.text, 400),
                "source_id": p.source_id,
                "document_id": p.document_id,
                "evidence_version_id": p.version_id,
            })
        })
        .collect())
}

fn observations(connection: &Connection, data_dir: &Path, d: &Ready) -> Result<Value> {
    let tables = tables_of(connection, data_dir, &d.version_id)?;
    check_passages(connection, &d.version_id, &tables)?;
    let is_tabular = tabular(&d.name);
    let mut found = observe::Found::default();
    for table in &tables {
        observe::table(table, &mut found);
    }
    if !is_tabular {
        let chunks = chunks(connection, &d.version_id)?;
        conditions::read(
            chunks.iter().map(|c| (c.id.as_str(), c.text.as_str())),
            &mut found,
        );
    }
    found.items.truncate(MAX_ITEMS);
    found.sentences.truncate(MAX_ITEMS * 2);
    let used: Vec<&str> = found
        .items
        .iter()
        .chain(&found.sentences)
        .flat_map(|item| item["chunk_ids"].as_array().into_iter().flatten())
        .filter_map(Value::as_str)
        .collect();
    let cited = citations(connection, &d.version_id, &used)?;
    Ok(json!({
        "document_id": d.document_id,
        "name": d.name,
        "version_id": d.version_id,
        "tabular": is_tabular,
        "items": found.items,
        "possible": found.possible,
        "sentences": found.sentences,
        "citations": cited,
    }))
}

/// The `documents.analyze` result over the documents that are ready now, by name. A library with no database holds none.
pub fn analyze_documents(data_dir: &Path, request: &Analysis) -> Result<Value> {
    let database = data_dir.join("docket.sqlite3");
    if !database.exists() {
        return Ok(json!({"documents": []}));
    }
    let connection = connect(&database)?;
    connection.execute_batch("BEGIN").map_err(storage)?;
    let ids = match request {
        Analysis::Coverage { ids, .. } | Analysis::Observations { ids } => ids,
    };
    let servable = eligible(&connection, data_dir)?;
    let servable = servable.servable();
    let mut documents = current_ready(&connection)?;
    documents.retain(|d| {
        servable.contains(d.version_id.as_str())
            && ids.as_ref().is_none_or(|ids| ids.contains(&d.document_id))
    });
    documents.sort_by_cached_key(|d| (casefold(&d.name), d.document_id.clone()));
    documents.truncate(MAX_DOCUMENTS);
    let out = match request {
        Analysis::Coverage { query, .. } => coverage(&connection, data_dir, &documents, query)?,
        Analysis::Observations { .. } => documents
            .iter()
            .map(|d| observations(&connection, data_dir, d))
            .collect::<Result<_>>()?,
    };
    Ok(json!({ "documents": out }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn subject_words_and_stems_are_read_as_python_reads_them() {
        let words: Vec<String> = stems("What are the Revenue_figures for STRAẞE, or an ox?")
            .into_iter()
            .collect();
        assert_eq!(words, ["figur", "reven", "stras"]);
        assert_eq!(stem("a.tar.gz"), "a.tar");
        assert_eq!(stem(".hidden"), ".hidden");
        assert!(tabular("Sales.XLSX") && !tabular("sales.pdf"));
    }
}
