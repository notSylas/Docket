//! Removing one document from the library, step for step as `knowledge/sources/removal.py`, with the same journal, so
//! either implementation can finish what the other began:
//!
//! 1. a journal entry (0600, `removals/<document id>.json`);
//! 2. one transaction supersedes every version of the document, after which nothing serves it;
//! 3. index entries, structured records, rows, blobs and Docket's managed copy are deleted;
//! 4. the database and vector tables are compacted (best effort) and the journal entry is removed.
//!
//! The user's own file is never deleted. Every step can be repeated.

use std::collections::{BTreeMap, BTreeSet};
use std::io::Write;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::time::Duration;

use docket_core::query::QueryError;
use lance::Dataset;
use rusqlite::{params, Connection, OpenFlags, OptionalExtension, TransactionBehavior};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::eligibility::document_id;
use crate::paths::{file_name, normpath, real};
use crate::storage::{storage, Result};
use crate::writer_lock::{lock_library, WRITER_WAIT};

const JOURNAL_DIR: &str = "removals";
const MANAGED_DIR: &str = "imports";
const VECTOR_TABLES: [&str; 2] = ["chunks", "pages"];

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Removal {
    Removed {
        name: String,
        source_id: String,
        version_ids: Vec<String>,
        /// False only when the deleted copy was Docket's own managed copy.
        original_kept: bool,
    },
    NotFound,
    /// Another writer holds the library; nothing was changed.
    Busy,
}

/// The points between steps, for tests that stop a removal part-way.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Step {
    Journalled,
    Superseded,
    Recorded,
    Unindexed,
    RowsDeleted,
    BytesDeleted,
    Compacted,
}

type Hook<'a> = dyn FnMut(Step) -> Result<()> + 'a;

#[derive(Serialize, Deserialize)]
struct Entry {
    source_id: String,
    path: String,
    managed: bool,
    hashes: BTreeSet<String>,
    version_ids: BTreeSet<String>,
    /// The passages of those versions, read before their rows go: saved feedback names them.
    #[serde(default)]
    chunk_ids: BTreeSet<String>,
}

/// Remove `id`. `Unsupported` means nothing was changed and the Python worker has to do it (a schema to migrate, or a
/// vector table from before version filtering).
pub fn remove_document(data_dir: &Path, id: &str) -> Result<Removal> {
    remove_document_with(data_dir, id, WRITER_WAIT, &mut |_| Ok(()))
}

/// `remove_document` with the writer wait and a hook after each step.
pub fn remove_document_with(
    data_dir: &Path,
    id: &str,
    wait: Duration,
    hook: &mut Hook<'_>,
) -> Result<Removal> {
    // The id becomes a file name, so it is checked before anything else.
    let well_formed = id.strip_prefix("doc_").is_some_and(|h| {
        h.len() == 32 && h.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
    });
    if !well_formed || !data_dir.join("docket.sqlite3").is_file() {
        return Ok(Removal::NotFound);
    }
    let runtime = runtime()?;
    preflight(data_dir, &runtime)?;
    let Some(_lock) = lock_library(data_dir, "removing a document", wait)? else {
        return Ok(Removal::Busy);
    };
    let journal = data_dir.join(JOURNAL_DIR).join(format!("{id}.json"));
    if !journal.is_file() {
        let database = open(data_dir)?;
        let Some((source_id, path, source_path)) = find(&database, id)? else {
            return Ok(Removal::NotFound);
        };
        let managed = real(&source_path) == managed_folder(data_dir);
        write_journal(
            &journal,
            &Entry {
                source_id,
                path,
                managed,
                hashes: BTreeSet::new(),
                version_ids: BTreeSet::new(),
                chunk_ids: BTreeSet::new(),
            },
        )?;
    }
    hook(Step::Journalled)?;
    carry_out(data_dir, &journal, &runtime, hook)
}

/// Finish every interrupted removal and say how many there were. `None` when another writer holds the library.
pub fn finish_removals(data_dir: &Path) -> Result<Option<usize>> {
    if pending(data_dir)?.is_empty() {
        return Ok(Some(0));
    }
    let runtime = runtime()?;
    preflight(data_dir, &runtime)?;
    let Some(_lock) = lock_library(data_dir, "finishing a document removal", WRITER_WAIT)? else {
        return Ok(None);
    };
    let journals = pending(data_dir)?;
    for journal in &journals {
        carry_out(data_dir, journal, &runtime, &mut |_| Ok(()))?;
    }
    Ok(Some(journals.len()))
}

fn pending(data_dir: &Path) -> Result<Vec<PathBuf>> {
    let entries = match std::fs::read_dir(data_dir.join(JOURNAL_DIR)) {
        Ok(entries) => entries,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(storage(e)),
    };
    let mut found = Vec::new();
    for entry in entries {
        let entry = entry.map_err(storage)?;
        let name = entry.file_name().to_string_lossy().into_owned();
        if name.starts_with("doc_") && name.ends_with(".json") {
            found.push(entry.path());
        }
    }
    found.sort();
    Ok(found)
}

fn runtime() -> Result<tokio::runtime::Runtime> {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .map_err(storage)
}

async fn open_table(data_dir: &Path, table: &str) -> Result<Option<Dataset>> {
    let directory = data_dir.join("lancedb").join(format!("{table}.lance"));
    if !directory.is_dir() {
        return Ok(None);
    }
    let uri = directory
        .to_str()
        .ok_or_else(|| storage("the data folder path is not UTF-8"))?;
    let dataset = Dataset::open(uri).await.map_err(storage)?;
    if dataset.schema().field("evidence_version_id").is_none() {
        return Err(QueryError::Unsupported(
            "the vector index predates version filtering".into(),
        ));
    }
    Ok(Some(dataset))
}

/// Everything that would stop step 3 half way is refused before anything is written.
fn preflight(data_dir: &Path, runtime: &tokio::runtime::Runtime) -> Result<()> {
    if !crate::recovery::schema_is_current(&data_dir.join("docket.sqlite3")) {
        return Err(QueryError::Unsupported(
            "the library needs a migration".into(),
        ));
    }
    for table in VECTOR_TABLES {
        runtime.block_on(open_table(data_dir, table))?;
    }
    Ok(())
}

/// A writing connection set up as the Python engine sets up its own.
fn open(data_dir: &Path) -> Result<Connection> {
    let connection = Connection::open_with_flags(
        data_dir.join("docket.sqlite3"),
        OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )
    .map_err(storage)?;
    connection
        .busy_timeout(Duration::from_millis(15_000))
        .map_err(storage)?;
    connection
        .execute_batch(
            "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON; PRAGMA secure_delete=ON;",
        )
        .map_err(storage)?;
    Ok(connection)
}

/// `(source id, file path, source path)` of a document. Superseded versions count: old content must go too.
fn find(database: &Connection, id: &str) -> Result<Option<(String, String, String)>> {
    let mut statement = database
        .prepare(
            "SELECT DISTINCT v.source_id, v.file_path, s.path FROM evidence_versions v \
             JOIN sources s ON s.id = v.source_id",
        )
        .map_err(storage)?;
    let mut rows = statement.query([]).map_err(storage)?;
    while let Some(row) = rows.next().map_err(storage)? {
        let source_id: String = row.get(0).map_err(storage)?;
        let file_path: Option<String> = row.get(1).map_err(storage)?;
        let source_path: String = row.get(2).map_err(storage)?;
        let path = file_path
            .filter(|p| !p.is_empty())
            .unwrap_or_else(|| source_path.clone());
        if document_id(&source_id, &path) == id {
            return Ok(Some((source_id, path, source_path)));
        }
    }
    Ok(None)
}

fn managed_folder(data_dir: &Path) -> String {
    real(&data_dir.join(MANAGED_DIR).to_string_lossy())
}

fn write_journal(path: &Path, entry: &Entry) -> Result<()> {
    let folder = path.parent().ok_or_else(|| storage("journal folder"))?;
    std::fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(folder)
        .map_err(storage)?;
    let temporary = path.with_extension(format!("{}.tmp", std::process::id()));
    let mut file = std::fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(&temporary)
        .map_err(storage)?;
    file.write_all(&serde_json::to_vec(entry).map_err(storage)?)
        .map_err(storage)?;
    file.sync_all().map_err(storage)?;
    std::fs::rename(&temporary, path).map_err(storage)?;
    std::fs::File::open(folder)
        .and_then(|f| f.sync_all())
        .map_err(storage)
}

fn delete_file(path: &Path) -> Result<()> {
    match std::fs::remove_file(path) {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => Err(storage(e)),
        _ => Ok(()),
    }
}

/// `json.dumps` text of a string: ASCII only.
fn python_string(text: &str) -> String {
    let quoted = Value::String(text.to_string()).to_string();
    let mut out = String::with_capacity(quoted.len());
    for c in quoted.chars() {
        if c <= '~' {
            out.push(c);
        } else {
            for unit in c.encode_utf16(&mut [0; 2]) {
                out.push_str(&format!("\\u{unit:04x}"));
            }
        }
    }
    out
}

/// The source's rules with `relative` among the ignored files, as `dump_rules_json` writes them; `None` when it is there
/// already.
fn rules_with_ignored(stored: Option<&str>, relative: &str) -> Option<String> {
    let parsed = stored
        .and_then(|s| serde_json::from_str::<Value>(s).ok())
        .unwrap_or(Value::Null);
    let list = |key: &str| -> Vec<String> {
        parsed[key]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|v| v.as_str().map(String::from))
            .collect()
    };
    let mut ignored = list("ignored_files");
    if ignored.iter().any(|f| f == relative) {
        return None;
    }
    ignored.push(relative.to_string());
    let array = |values: &[String]| {
        let items: Vec<String> = values.iter().map(|v| python_string(v)).collect();
        format!("[{}]", items.join(", "))
    };
    Some(format!(
        "{{\"exclude\": {}, \"ignored_files\": {}, \"include\": {}, \"version\": 1}}",
        array(&list("exclude")),
        array(&ignored),
        array(&list("include")),
    ))
}

/// `os.path.relpath` for a file inside `folder`; `None` for the folder itself and for anything Python leaves unrecorded.
fn relative_inside(path: &str, folder: &str) -> Option<String> {
    let (path, folder) = (normpath(path), normpath(folder));
    if !path.starts_with('/') || !folder.starts_with('/') {
        return None;
    }
    let rest = Path::new(&path).strip_prefix(&folder).ok()?.to_str()?;
    (!rest.is_empty() && !rest.starts_with("..")).then(|| rest.to_string())
}

struct Version {
    id: String,
    hashes: Vec<String>,
}

fn versions_of(
    database: &Connection,
    source_id: &str,
    source_path: &str,
    path: &str,
) -> Result<Vec<Version>> {
    let wanted = normpath(path);
    let mut statement = database
        .prepare(
            "SELECT id, file_path, content_hash, page_images_json FROM evidence_versions WHERE source_id = ?1",
        )
        .map_err(storage)?;
    let mut rows = statement.query([source_id]).map_err(storage)?;
    let mut found = Vec::new();
    while let Some(row) = rows.next().map_err(storage)? {
        let file_path: Option<String> = row.get(1).map_err(storage)?;
        let own = file_path.filter(|p| !p.is_empty());
        if normpath(own.as_deref().unwrap_or(source_path)) != wanted {
            continue;
        }
        let mut hashes = vec![row.get::<_, String>(2).map_err(storage)?];
        let images: Option<String> = row.get(3).map_err(storage)?;
        if let Some(images) = images.filter(|i| !i.is_empty()) {
            let map: BTreeMap<String, String> =
                serde_json::from_str(&images).map_err(|_| storage("unreadable page images"))?;
            hashes.extend(map.into_values());
        }
        found.push(Version {
            id: row.get(0).map_err(storage)?,
            hashes,
        });
    }
    Ok(found)
}

/// Step 2: one transaction after which nothing serves the document.
fn supersede(database: &mut Connection, entry: &Entry) -> Result<Vec<Version>> {
    let transaction = database
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(storage)?;
    let source: Option<(String, Option<String>)> = transaction
        .query_row(
            "SELECT path, rules_json FROM sources WHERE id = ?1",
            [&entry.source_id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()
        .map_err(storage)?;
    let mut versions = Vec::new();
    if let Some((source_path, rules)) = source {
        versions = versions_of(&transaction, &entry.source_id, &source_path, &entry.path)?;
        for version in &versions {
            transaction
                .execute(
                    "UPDATE evidence_versions SET status = 'SUPERSEDED' WHERE id = ?1",
                    [&version.id],
                )
                .map_err(storage)?;
        }
        if !entry.managed {
            let changed = relative_inside(&entry.path, &source_path)
                .and_then(|relative| rules_with_ignored(rules.as_deref(), &relative));
            if let Some(changed) = changed {
                transaction
                    .execute(
                        "UPDATE sources SET rules_json = ?1, \
                         updated_at = strftime('%Y-%m-%d %H:%M:%f', 'now') || '000' WHERE id = ?2",
                        params![changed, entry.source_id],
                    )
                    .map_err(storage)?;
            }
        }
    }
    transaction
        .execute(
            "DELETE FROM ingest_queue WHERE source_id = ?1 AND file_path = ?2",
            params![entry.source_id, entry.path],
        )
        .map_err(storage)?;
    transaction.commit().map_err(storage)?;
    Ok(versions)
}

fn delete_keyword_entries(database: &mut Connection, version_id: &str) -> Result<()> {
    let transaction = database
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(storage)?;
    for statement in [
        "DELETE FROM fts_chunks WHERE rowid IN (SELECT fts_rowid FROM fts_chunk_map WHERE evidence_version_id = ?1)",
        "DELETE FROM fts_chunk_map WHERE evidence_version_id = ?1",
    ] {
        transaction
            .execute(statement, [version_id])
            .map_err(storage)?;
    }
    transaction.commit().map_err(storage)
}

async fn delete_vectors(data_dir: &Path, version_ids: &BTreeSet<String>) -> Result<()> {
    for table in VECTOR_TABLES {
        let Some(mut dataset) = open_table(data_dir, table).await? else {
            continue;
        };
        for id in version_ids {
            let predicate = format!("evidence_version_id = '{}'", id.replace('\'', "''"));
            dataset.delete(&predicate).await.map_err(storage)?;
        }
    }
    Ok(())
}

fn delete_structures(data_dir: &Path, version_ids: &BTreeSet<String>) -> Result<()> {
    let root = data_dir.join("evidence_store").join("structure");
    if !root.is_dir() {
        return Ok(());
    }
    for folder in std::fs::read_dir(root).map_err(storage)? {
        let folder = folder.map_err(storage)?.path();
        for id in version_ids {
            let plain = (1..=128).contains(&id.len())
                && id
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-');
            let path = folder.join(format!("{id}.json"));
            if plain && path.is_file() {
                delete_file(&path)?;
            }
        }
    }
    Ok(())
}

/// Delete the rows and return the hashes nothing refers to any more.
fn delete_rows(database: &mut Connection, entry: &Entry) -> Result<Vec<String>> {
    let transaction = database
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(storage)?;
    for id in &entry.version_ids {
        for statement in [
            "DELETE FROM evidence_blob_references WHERE referencing_table = 'evidence_versions' AND referencing_id = ?1",
            "DELETE FROM chunk_aliases WHERE evidence_version_id = ?1",
            "DELETE FROM document_fields WHERE document_id IN (SELECT id FROM documents WHERE evidence_version_id = ?1)",
            "DELETE FROM documents WHERE evidence_version_id = ?1",
            "DELETE FROM chunks WHERE evidence_version_id = ?1",
            "DELETE FROM evidence_units WHERE evidence_version_id = ?1",
            "DELETE FROM evidence_versions WHERE id = ?1",
        ] {
            transaction.execute(statement, [id]).map_err(storage)?;
        }
    }
    transaction
        .execute_batch(
            "DELETE FROM kag_entity_variants WHERE entity_id IN (SELECT e.id FROM kag_entities e \
             WHERE NOT EXISTS (SELECT 1 FROM kag_document_entities de WHERE de.entity_id = e.id)); \
             DELETE FROM kag_entities WHERE NOT EXISTS \
             (SELECT 1 FROM kag_document_entities de WHERE de.entity_id = kag_entities.id);",
        )
        .map_err(storage)?;
    let mut unreferenced = Vec::new();
    for hash in &entry.hashes {
        let count: i64 = transaction
            .query_row(
                "SELECT COUNT(*) FROM evidence_blob_references WHERE content_hash = ?1",
                [hash],
                |r| r.get(0),
            )
            .map_err(storage)?;
        if count == 0 {
            unreferenced.push(hash.clone());
        }
    }
    transaction.commit().map_err(storage)?;
    Ok(unreferenced)
}

/// The object, a trashed copy and the manifest.
fn destroy_blob(data_dir: &Path, hash: &str) -> Result<()> {
    if hash.len() < 2 || !hash.bytes().all(|b| b.is_ascii_alphanumeric()) {
        return Err(storage("a stored content hash is not a hash"));
    }
    let store = data_dir.join("evidence_store");
    delete_file(&store.join("objects").join(&hash[..2]).join(hash))?;
    delete_file(&store.join("trash").join(hash))?;
    let manifest = format!("{hash}.json");
    delete_file(&store.join("manifests").join(&hash[..2]).join(manifest))
}

/// Only Docket's own copy: a file directly inside the managed folder. A symlink is removed itself, never its target.
fn delete_managed_copy(data_dir: &Path, path: &str) -> Result<()> {
    let parent = Path::new(path)
        .parent()
        .map(|p| p.to_string_lossy().into_owned())
        .unwrap_or_default();
    if parent.is_empty() || real(&parent) != managed_folder(data_dir) {
        tracing::warn!(
            "removal: a managed document is not inside the managed folder; no file deleted"
        );
        return Ok(());
    }
    delete_file(Path::new(path))
}

async fn compact_table(data_dir: &Path, table: &str) -> Result<()> {
    let Some(mut dataset) = open_table(data_dir, table).await? else {
        return Ok(());
    };
    lance::dataset::optimize::compact_files(&mut dataset, Default::default(), None)
        .await
        .map_err(storage)?;
    dataset
        .cleanup_old_versions(chrono::Duration::zero(), Some(true), None)
        .await
        .map_err(storage)?;
    Ok(())
}

/// Best effort, as in Python: the rows are already deleted and compaction can happen later.
fn compact(data_dir: &Path, database: &Connection, runtime: &tokio::runtime::Runtime) {
    for table in VECTOR_TABLES {
        if runtime.block_on(compact_table(data_dir, table)).is_err() {
            tracing::warn!("removal: vector compaction failed");
        }
    }
    for statement in [
        "INSERT INTO fts_chunks(fts_chunks) VALUES('optimize')",
        "INSERT INTO fts_documents(fts_documents) VALUES('optimize')",
        "VACUUM",
        "PRAGMA wal_checkpoint(TRUNCATE)",
    ] {
        if database.execute_batch(statement).is_err() {
            tracing::warn!("removal: database compaction failed");
        }
    }
}

/// Destroy every saved question and answer that cited a removed document, as `FeedbackStore.purge` in
/// `operations/feedback.py` does: the whole capture and its reviews. A line that cannot be read cannot be attributed, so
/// it goes too. The caller holds the library's writer lock.
fn purge_feedback(
    data_dir: &Path,
    versions: &BTreeSet<String>,
    chunks: &BTreeSet<String>,
) -> Result<()> {
    let folder = data_dir.join("feedback");
    let path = folder.join("items.jsonl");
    let linked = |p: &Path| p.symlink_metadata().is_ok_and(|m| m.is_symlink());
    if !path.is_file() || linked(&path) || linked(&folder) {
        return Ok(());
    }
    let held = std::fs::read(&path).map_err(storage)?;
    let named = |citation: &Value, key: &str, ids: &BTreeSet<String>| {
        citation[key].as_str().is_some_and(|id| ids.contains(id))
    };
    let mut events = vec![];
    for line in held.split(|b| *b == b'\n') {
        let Ok(event) = serde_json::from_slice::<Value>(line) else {
            continue;
        };
        let Some(id) = event["id"].as_str().map(String::from) else {
            continue;
        };
        let hit = event["citations"].as_array().is_some_and(|all| {
            all.iter()
                .any(|c| named(c, "evidence_version_id", versions) || named(c, "chunk_id", chunks))
        });
        events.push((line, id, hit));
    }
    let gone: BTreeSet<&String> = events.iter().filter(|e| e.2).map(|e| &e.1).collect();
    if gone.is_empty() {
        return Ok(());
    }
    let kept: Vec<u8> = events
        .iter()
        .filter(|e| !gone.contains(&e.1))
        .flat_map(|e| e.0.iter().copied().chain([b'\n']))
        .collect();
    let temporary = folder.join(format!(".items-{}.tmp", std::process::id()));
    let mut file = std::fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(&temporary)
        .map_err(storage)?;
    file.write_all(&kept).map_err(storage)?;
    file.sync_all().map_err(storage)?;
    std::fs::rename(&temporary, &path).map_err(storage)
}

fn carry_out(
    data_dir: &Path,
    journal: &Path,
    runtime: &tokio::runtime::Runtime,
    hook: &mut Hook<'_>,
) -> Result<Removal> {
    let text = std::fs::read(journal).map_err(storage)?;
    let mut entry: Entry =
        serde_json::from_slice(&text).map_err(|_| storage("unreadable removal journal"))?;
    let mut database = open(data_dir)?;

    let versions = supersede(&mut database, &entry)?;
    hook(Step::Superseded)?;
    for version in versions {
        entry.version_ids.insert(version.id);
        entry.hashes.extend(version.hashes);
    }
    for id in &entry.version_ids {
        let mut statement = database
            .prepare("SELECT id FROM chunks WHERE evidence_version_id = ?1")
            .map_err(storage)?;
        for chunk in statement
            .query_map([id], |row| row.get::<_, String>(0))
            .map_err(storage)?
        {
            entry.chunk_ids.insert(chunk.map_err(storage)?);
        }
    }
    // So a later attempt still knows what to destroy once the rows are gone.
    write_journal(journal, &entry)?;
    hook(Step::Recorded)?;

    for id in &entry.version_ids {
        delete_keyword_entries(&mut database, id)?;
    }
    runtime.block_on(delete_vectors(data_dir, &entry.version_ids))?;
    delete_structures(data_dir, &entry.version_ids)?;
    purge_feedback(data_dir, &entry.version_ids, &entry.chunk_ids)?;
    hook(Step::Unindexed)?;

    let unreferenced = delete_rows(&mut database, &entry)?;
    hook(Step::RowsDeleted)?;
    for hash in &unreferenced {
        destroy_blob(data_dir, hash)?;
    }
    if entry.managed {
        delete_managed_copy(data_dir, &entry.path)?;
    }
    hook(Step::BytesDeleted)?;

    compact(data_dir, &database, runtime);
    hook(Step::Compacted)?;
    delete_file(journal)?;
    Ok(Removal::Removed {
        name: file_name(&entry.path),
        source_id: entry.source_id,
        version_ids: entry.version_ids.into_iter().collect(),
        original_kept: !entry.managed,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn saved_feedback_that_quoted_a_removed_document_is_destroyed() {
        let dir = std::env::temp_dir().join(format!("docket-feedback-{}", std::process::id()));
        std::fs::create_dir_all(dir.join("feedback")).unwrap();
        let path = dir.join("feedback/items.jsonl");
        let lines = [
            r#"{"id":"a","event":"capture","answer":"secret","citations":[{"chunk_id":"c1","evidence_version_id":"v1"}]}"#,
            r#"{"id":"b","event":"capture","answer":"kept","citations":[{"chunk_id":"c2","evidence_version_id":"v2"}]}"#,
            r#"{"id":"a","event":"review","expected":"secret"}"#,
            "torn line",
        ];
        std::fs::write(&path, lines.join("\n")).unwrap();
        purge_feedback(&dir, &BTreeSet::from(["v1".into()]), &BTreeSet::new()).unwrap();
        let left = std::fs::read_to_string(&path).unwrap();
        std::fs::remove_dir_all(&dir).unwrap();
        assert_eq!(left, format!("{}\n", lines[1]));
    }

    #[test]
    fn rules_are_written_as_python_writes_them() {
        assert_eq!(
            rules_with_ignored(None, "a/é.txt").as_deref(),
            Some(
                r#"{"exclude": [], "ignored_files": ["a/\u00e9.txt"], "include": [], "version": 1}"#
            )
        );
        assert_eq!(
            rules_with_ignored(Some(r#"{"exclude":["x"],"ignored_files":["b"]}"#), "b"),
            None
        );
    }

    #[test]
    fn only_files_inside_the_folder_are_recorded() {
        assert_eq!(
            relative_inside("/a/b/c.txt", "/a").as_deref(),
            Some("b/c.txt")
        );
        assert_eq!(relative_inside("/a", "/a"), None);
        assert_eq!(relative_inside("/ab/c.txt", "/a"), None);
    }
}
