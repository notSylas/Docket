//! A new library, as the first Python import would have made it: the database at the head schema (`schema.sql`), the
//! managed source of the `imports` folder, the empty vector table and the index manifest. Only what is absent is made, and
//! never beside existing documents: a library that holds any version is left exactly as it is.

use std::fs::{File, OpenOptions};
use std::io::Read;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::Path;
use std::sync::Arc;

use arrow_array::{RecordBatch, RecordBatchIterator};
use arrow_schema::{DataType, Field, Schema};
use lance::Dataset;
use rusqlite::{params, Connection, TransactionBehavior};
use serde_json::json;

use crate::storage::{storage, Result};
use crate::writer_lock::{lock_library, utc_now, WRITER_WAIT};

const SCHEMA: &str = include_str!("schema.sql");
/// `knowledge/index/context.py`: the file name and headings are embedded before the text.
const INDEX_TEXT_VERSION: u32 = 2;

/// Whether an import here would be the library's first: no vector table yet.
pub fn library_is_new(data_dir: &Path) -> bool {
    data_dir.is_absolute() && !data_dir.join("lancedb").join("chunks.lance").exists()
}

fn folder(path: &Path) -> Result<()> {
    std::fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(path)
        .map_err(storage)
}

fn new_id(prefix: &str) -> Result<String> {
    let mut bytes = [0u8; 16];
    File::open("/dev/urandom")
        .and_then(|mut f| f.read_exact(&mut bytes))
        .map_err(storage)?;
    let hex: String = bytes.iter().map(|b| format!("{b:02x}")).collect();
    Ok(format!("{prefix}_{hex}"))
}

/// The database alone, complete or not there at all. `ensure_schema`'s lock keeps a Python process from migrating the
/// same empty file at the same time.
fn create_database(database: &Path) -> Result<()> {
    let lock = OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .mode(0o600)
        .open(database.with_extension("sqlite3.migrate.lock"))
        .map_err(storage)?;
    lock.lock().map_err(storage)?;
    if database.exists() {
        return Ok(());
    }
    let part = database.with_extension("sqlite3.new");
    let _ = std::fs::remove_file(&part);
    OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o600)
        .open(&part)
        .map_err(storage)?;
    let connection = Connection::open(&part).map_err(storage)?;
    connection.execute_batch(SCHEMA).map_err(storage)?;
    connection.close().map_err(|(_, e)| storage(e))?;
    std::fs::rename(&part, database).map_err(storage)
}

fn add_managed_source(database: &Path, imports: &str) -> Result<()> {
    let mut connection = Connection::open(database).map_err(storage)?;
    connection
        .execute_batch("PRAGMA foreign_keys=ON; PRAGMA journal_mode=WAL;")
        .map_err(storage)?;
    let transaction = connection
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(storage)?;
    let count = |sql: &str| -> Result<i64> {
        transaction
            .query_row(sql, [], |r| r.get(0))
            .map_err(storage)
    };
    if count("SELECT COUNT(*) FROM evidence_versions")? != 0 {
        return Err(storage("the library already holds documents"));
    }
    let registered: i64 = transaction
        .query_row(
            "SELECT COUNT(*) FROM sources WHERE path = ?1",
            [imports],
            |r| r.get(0),
        )
        .map_err(storage)?;
    if registered == 0 {
        let now = utc_now().replace('T', " ").replace("+00:00", "");
        let existing: Option<String> = transaction
            .query_row(
                "SELECT MIN(id) FROM workspaces WHERE name = 'default'",
                [],
                |r| r.get(0),
            )
            .map_err(storage)?;
        let workspace = match existing {
            Some(id) => id,
            None => {
                let id = new_id("ws")?;
                transaction
                    .execute(
                        "INSERT INTO workspaces (id, name, created_at) VALUES (?1, 'default', ?2)",
                        params![id, now],
                    )
                    .map_err(storage)?;
                id
            }
        };
        let authorized = new_id("auth")?;
        transaction
            .execute(
                "INSERT INTO authorized_sources (id, workspace_id, scope_path, created_at) VALUES (?1, ?2, ?3, ?4)",
                params![authorized, workspace, imports, now],
            )
            .map_err(storage)?;
        transaction
            .execute(
                "INSERT INTO sources (id, workspace_id, authorized_source_id, source_type, path, status, created_at, \
                 updated_at, display_name) VALUES (?1, ?2, ?3, 'local_folder', ?4, 'ACTIVE', ?5, ?5, 'Imported documents')",
                params![new_id("src")?, workspace, authorized, imports, now],
            )
            .map_err(storage)?;
    }
    transaction.commit().map_err(storage)
}

fn create_vector_table(uri: &str, dimension: i32) -> Result<()> {
    let text = |name: &str| Field::new(name, DataType::Utf8, true);
    let item = Arc::new(Field::new("item", DataType::Float32, true));
    let schema = Arc::new(Schema::new(vec![
        text("chunk_id"),
        text("source_id"),
        text("text"),
        text("evidence_version_id"),
        Field::new("vector", DataType::FixedSizeList(item, dimension), true),
    ]));
    let batch = RecordBatch::new_empty(schema.clone());
    let rows = RecordBatchIterator::new([Ok(batch)], schema);
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .map_err(storage)?;
    runtime
        .block_on(Dataset::write(rows, uri, None))
        .map_err(storage)?;
    Ok(())
}

/// Make what a first import needs. `dimension` is that of `embed_model`'s vectors, `tokenizer` the chunk counter's name.
pub fn create_library(
    data_dir: &Path,
    embed_model: &str,
    tokenizer: &str,
    dimension: usize,
) -> Result<()> {
    let dimension_i32 = i32::try_from(dimension)
        .ok()
        .filter(|d| *d > 0)
        .ok_or_else(|| storage("vector dimension"))?;
    folder(data_dir)?;
    let _writer = lock_library(data_dir, "create library", WRITER_WAIT)?
        .ok_or_else(|| storage("the library is busy"))?;
    if !library_is_new(data_dir) {
        return Ok(());
    }
    // Vectors of other documents' text, or a manifest of another model, mean this is not an empty library.
    let manifest = data_dir.join("index_manifest.json");
    if manifest.exists() {
        return Err(storage("an index manifest without its table"));
    }
    for name in [
        "lancedb",
        "imports",
        "evidence_store/objects",
        "evidence_store/manifests",
        "evidence_store/quarantine",
        "evidence_store/trash",
    ] {
        folder(&data_dir.join(name))?;
    }
    let database = data_dir.join("docket.sqlite3");
    create_database(&database)?;
    if !crate::recovery::schema_is_current(&database) {
        return Err(storage("the database needs a migration"));
    }
    let imports = data_dir.join("imports");
    add_managed_source(&database, imports.to_str().ok_or_else(|| storage("path"))?)?;
    let now = utc_now();
    let written = json!({
        "schema_version": 1, "embed_model": embed_model, "embed_dimension": dimension, "embed_instruction": null,
        "tokenizer": tokenizer, "created_at": now, "updated_at": now, "index_text_version": INDEX_TEXT_VERSION,
        "ann_index": null, "embed_digest": null,
    });
    // The manifest last but one: the table's presence is what says the library is made.
    let part = data_dir.join(".index_manifest.new");
    std::fs::write(&part, serde_json::to_vec_pretty(&written).map_err(storage)?)
        .map_err(storage)?;
    let chunks = data_dir.join("lancedb").join("chunks.lance");
    std::fs::rename(&part, &manifest).map_err(storage)?;
    create_vector_table(
        chunks.to_str().ok_or_else(|| storage("path"))?,
        dimension_i32,
    )
    .inspect_err(|_| {
        let _ = std::fs::remove_file(&manifest);
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::import::Store;

    #[test]
    fn a_new_library_is_one_the_importer_opens() {
        let scratch = std::env::temp_dir().join(format!("dk-create-{}", new_id("t").unwrap()));
        assert!(library_is_new(&scratch));
        create_library(&scratch, "embed:test", "heuristic:test", 8).unwrap();
        assert!(!library_is_new(&scratch));
        let store = Store::open(&scratch, "embed:test", "heuristic:test", 100_000).unwrap();
        assert_eq!(store.dimension(), 8);
        // A second call changes nothing.
        create_library(&scratch, "other", "other", 4).unwrap();
        assert!(Store::open(&scratch, "embed:test", "heuristic:test", 100_000).is_ok());
        std::fs::remove_dir_all(&scratch).unwrap();
    }
}
