//! The writes of one managed import, in the tables, files and vector rows the Python pipeline writes. The caller holds
//! the library's import and writer locks.
//!
//! Crash safety differs from Python only in being narrower: a version's vectors are appended while it is `PENDING`
//! (invisible to search), then its units, chunks, keyword rows and `READY` are committed in one transaction. A killed
//! import therefore leaves a `PENDING` version without rows, which either startup recovery settles.

use docket_platform::{fsx, sys};
use std::collections::BTreeSet;
use std::fs::{File, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use arrow_array::{
    Array, FixedSizeListArray, Float32Array, RecordBatch, RecordBatchIterator, StringArray,
};
use arrow_schema::{DataType, Schema};
use futures_util::TryStreamExt;
use lance::index::DatasetIndexExt;
use lance::Dataset;
use rusqlite::{params, Connection, OpenFlags, OptionalExtension, TransactionBehavior};
use serde_json::{json, Value};

use super::pyjson::{dumps, Layout};
use super::structure::{self, Identity};
use super::text::{sha256_hex, Prepared, Structure};
use super::Unsure;
use crate::office::Recipe;
use crate::writer_lock::utc_now;

const COLUMNS: [&str; 5] = [
    "chunk_id",
    "source_id",
    "text",
    "evidence_version_id",
    "vector",
];

/// A write that did not happen; the message is stored as the file's failure and never holds document text.
#[derive(Debug)]
pub struct Failed(pub String);

impl<E: std::error::Error> From<E> for Failed {
    fn from(error: E) -> Self {
        Self(error.to_string())
    }
}

type Result<T> = std::result::Result<T, Failed>;

/// The stored version of one file's bytes.
pub struct Version {
    pub id: String,
    pub content_hash: String,
    /// The same bytes are already indexed: nothing to do.
    pub unchanged: bool,
}

/// What `index` wrote.
pub struct Indexed {
    pub chunks: usize,
}

/// `(id, content hash, status, source mtime)` of a file's current version.
type Current = (String, String, String, Option<f64>);

pub struct Store {
    data_dir: PathBuf,
    database: Connection,
    table: Dataset,
    runtime: tokio::runtime::Runtime,
    source_id: String,
    dimension: usize,
}

fn new_id(prefix: &str) -> Result<String> {
    let mut bytes = [0u8; 16];
    sys::random(&mut bytes)?;
    bytes[6] = bytes[6] & 0x0f | 0x40;
    bytes[8] = bytes[8] & 0x3f | 0x80;
    let hex: String = bytes.iter().map(|b| format!("{b:02x}")).collect();
    Ok(format!("{prefix}_{hex}"))
}

/// Seconds since 1970 as Python's `st_mtime` has them: whole seconds plus nanoseconds, each converted on its own.
fn epoch_seconds(meta: &std::fs::Metadata) -> std::io::Result<f64> {
    Ok(
        match meta.modified()?.duration_since(std::time::UNIX_EPOCH) {
            Ok(after) => after.as_secs() as f64 + 1e-9 * f64::from(after.subsec_nanos()),
            Err(before) => -before.duration().as_secs_f64(),
        },
    )
}

/// A UTC time as SQLAlchemy stores a datetime.
fn now() -> String {
    let iso = utc_now().replace('T', " ");
    iso.strip_suffix("+00:00").unwrap_or(&iso).to_string()
}

/// A new folder and everything written here is its owner's alone, whatever the umask.
fn private_folder(folder: &Path) -> std::io::Result<()> {
    fsx::make_private_dir(folder)
}

fn private_new(path: &Path) -> std::io::Result<File> {
    fsx::mode(OpenOptions::new().write(true).create_new(true), 0o600).open(path)
}

/// Linux only: elsewhere the caller copies.
#[cfg(not(target_os = "linux"))]
fn clone_into(_source: &Path, _target: &Path, _hash: &str) -> bool {
    false
}

#[cfg(target_os = "linux")]
/// Make `target` a copy-on-write clone of `source`, when the filesystem can and the clone is exactly `hash`. It shares
/// the disk blocks of the managed copy, and a later edit of that copy does not reach it.
fn clone_into(source: &Path, target: &Path, hash: &str) -> bool {
    use std::os::fd::AsRawFd;
    /// `FICLONE` of `linux/fs.h`.
    const FICLONE: u64 = 0x4004_9409;
    let Some(folder) = target.parent() else {
        return false;
    };
    let Ok(temporary) = new_id(".tmp").map(|name| folder.join(name)) else {
        return false;
    };
    let cloned = (|| -> std::io::Result<bool> {
        private_folder(folder)?;
        let from = File::open(source)?;
        let to = private_new(&temporary)?;
        // SAFETY: both descriptors are open for the whole call, and FICLONE takes the source descriptor by value.
        if unsafe { libc::ioctl(to.as_raw_fd(), FICLONE as _, from.as_raw_fd()) } != 0 {
            return Ok(false);
        }
        to.sync_all()?;
        if sha256_hex(&std::fs::read(&temporary)?) != hash {
            return Ok(false);
        }
        std::fs::rename(&temporary, target)?;
        Ok(true)
    })()
    .unwrap_or(false);
    if !cloned {
        let _ = std::fs::remove_file(&temporary);
    }
    cloned
}

fn atomic_write(path: &Path, bytes: &[u8]) -> Result<()> {
    let folder = path.parent().ok_or_else(|| Failed("no folder".into()))?;
    private_folder(folder)?;
    let temporary = folder.join(new_id(".tmp")?);
    let written = (|| {
        let mut file = private_new(&temporary)?;
        file.write_all(bytes)?;
        file.sync_all()?;
        std::fs::rename(&temporary, path)
    })();
    if written.is_err() {
        let _ = std::fs::remove_file(&temporary);
    }
    Ok(written?)
}

/// `mimetypes.guess_type` for the three extensions: the system's table wins, as in Python.
fn mime_type(name: &str) -> Option<String> {
    let suffix = name.rsplit_once('.')?.1;
    let system = std::fs::read_to_string("/etc/mime.types").unwrap_or_default();
    let listed = |wanted: &str| {
        system.lines().rev().find_map(|line| {
            let mut words = line.split('#').next()?.split_whitespace();
            let kind = words.next()?;
            words.any(|w| w == wanted).then(|| kind.to_string())
        })
    };
    let built_in = |wanted: &str| match wanted {
        "txt" => Some("text/plain".to_string()),
        "md" => Some("text/markdown".to_string()),
        "csv" => Some("text/csv".to_string()),
        _ => None,
    };
    let lower = suffix.to_lowercase();
    listed(suffix)
        .or_else(|| built_in(suffix))
        .or_else(|| listed(&lower))
        .or_else(|| built_in(&lower))
}

/// Why a file with nothing to search is not `READY`.
pub const NO_TEXT: &str = "No searchable text was found in this file";

/// `CONTEXT_LINE_MAX_CHARS`.
const CONTEXT_LINE_MAX_CHARS: usize = 400;
/// `BREADCRUMB_MAX_CHARS`.
const BREADCRUMB_MAX_CHARS: usize = 300;
const NO_CONTENT: &str = "no_extractable_content";

/// The text the two indexes see of each chunk: `file name > headings`, a row's `Context:` line, then the chunk
/// (`index/context.py`).
pub(crate) fn index_texts(file_name: &str, prepared: &Prepared) -> Vec<String> {
    let trimmed = |s: &str| s.trim_matches(crate::pyfmt::is_space).to_string();
    prepared
        .units
        .iter()
        .map(|unit| {
            let segments: Vec<String> = std::iter::once(trimmed(file_name))
                .chain(unit.heading_path.iter().map(|h| trimmed(h)))
                .filter(|s| !s.is_empty())
                .collect();
            let context: Vec<String> = unit
                .context
                .iter()
                .map(|c| trimmed(c))
                .filter(|c| !c.is_empty())
                .collect();
            // File name and headings count against the embedding input too: the file name and the nearest heading stay.
            let mut prefix = segments.join(" > ");
            let length = prefix.chars().count();
            if length > BREADCRUMB_MAX_CHARS {
                let half = BREADCRUMB_MAX_CHARS / 2;
                let head: String = prefix.chars().take(half).collect();
                let tail: String = prefix.chars().skip(length - half).collect();
                prefix = format!("{head} ... {tail}");
            }
            if !context.is_empty() {
                let joined: String = context
                    .join("; ")
                    .chars()
                    .take(CONTEXT_LINE_MAX_CHARS)
                    .collect();
                if !prefix.is_empty() {
                    prefix.push('\n');
                }
                prefix = format!("{prefix}Context: {joined}");
            }
            if prefix.is_empty() {
                unit.text.clone()
            } else {
                format!("{prefix}\n{}", unit.text)
            }
        })
        .collect()
}

fn quoted(value: &str) -> String {
    format!("'{}'", value.replace('\'', "''"))
}

impl Store {
    /// The library as it is, or why the Python importer has to take this import. Changes nothing.
    pub fn open(
        data_dir: &Path,
        embed_model: &str,
        tokenizer: &str,
        ann_min_rows: usize,
    ) -> std::result::Result<Self, Unsure> {
        if crate::native_read_blocker(data_dir).is_some() {
            return Err(Unsure("schema_or_removal"));
        }
        let database = data_dir.join("docket.sqlite3");
        let folder = data_dir.join("imports");
        let chunks = data_dir.join("lancedb").join("chunks.lance");
        if !database.is_file() || !folder.is_dir() || !chunks.is_dir() {
            return Err(Unsure("new_library"));
        }
        // Page images and their index belong to settings this importer does not run under.
        if data_dir.join("lancedb").join("pages.lance").exists() {
            return Err(Unsure("visual_index"));
        }
        if folder.join(".docketignore").exists() {
            return Err(Unsure("ignore_rules"));
        }
        let failed = |_| Unsure("database");
        let connection = Connection::open_with_flags(
            &database,
            OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NO_MUTEX,
        )
        .map_err(failed)?;
        connection
            .busy_timeout(Duration::from_secs(15))
            .map_err(failed)?;
        connection
            .execute_batch(
                "PRAGMA foreign_keys=ON; PRAGMA secure_delete=ON; PRAGMA synchronous=NORMAL;",
            )
            .map_err(failed)?;
        let tables: i64 = connection
            .query_row(
                "SELECT COUNT(*) FROM sqlite_master WHERE name IN ('fts_chunks', 'fts_chunk_map')",
                [],
                |r| r.get(0),
            )
            .map_err(failed)?;
        if tables != 2 {
            return Err(Unsure("keyword_index"));
        }
        let source: Option<(String, String, Option<String>)> = {
            let mut statement = connection
                .prepare("SELECT id, path, rules_json FROM sources WHERE source_type = 'local_folder' AND status = 'ACTIVE'")
                .map_err(failed)?;
            let rows = statement
                .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))
                .map_err(failed)?
                .collect::<rusqlite::Result<Vec<(String, String, Option<String>)>>>()
                .map_err(failed)?;
            rows.into_iter()
                .find(|(_, path, _)| Path::new(path) == folder)
        };
        let Some((source_id, _, rules)) = source else {
            return Err(Unsure("no_managed_source"));
        };
        if rules.is_some_and(|r| !r.is_empty()) {
            return Err(Unsure("ignore_rules"));
        }
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|_| Unsure("runtime"))?;
        let uri = chunks.to_str().ok_or(Unsure("path"))?;
        let table = runtime
            .block_on(Dataset::open(uri))
            .map_err(|_| Unsure("vector_table"))?;
        let schema = Schema::from(table.schema());
        let text_columns = COLUMNS[..4].iter().all(|name| {
            schema
                .field_with_name(name)
                .is_ok_and(|f| f.data_type() == &DataType::Utf8)
        });
        let dimension = match schema.field_with_name("vector").map(|f| f.data_type()) {
            Ok(DataType::FixedSizeList(item, size)) if item.data_type() == &DataType::Float32 => {
                usize::try_from(*size).map_err(|_| Unsure("vector_table"))?
            }
            _ => return Err(Unsure("vector_table")),
        };
        if !text_columns || schema.fields().len() != COLUMNS.len() {
            return Err(Unsure("vector_table"));
        }
        let vector_field = table
            .schema()
            .field("vector")
            .map(|f| f.id)
            .ok_or(Unsure("vector_table"))?;
        let indices = runtime
            .block_on(table.load_indices())
            .map_err(|_| Unsure("vector_table"))?;
        let rows = runtime
            .block_on(table.count_rows(None))
            .map_err(|_| Unsure("vector_table"))?;
        // Building and maintaining the approximate index stays with Python.
        if indices.iter().any(|i| i.fields.contains(&vector_field)) || rows + 10_000 >= ann_min_rows
        {
            return Err(Unsure("ann_index"));
        }
        let manifest: Value = std::fs::read(data_dir.join("index_manifest.json"))
            .ok()
            .and_then(|bytes| serde_json::from_slice(&bytes).ok())
            .ok_or(Unsure("index_manifest"))?;
        if manifest["embed_model"] != embed_model
            || manifest["embed_dimension"] != dimension
            || manifest["tokenizer"] != tokenizer
        {
            return Err(Unsure("index_manifest"));
        }
        Ok(Self {
            data_dir: data_dir.to_path_buf(),
            database: connection,
            table,
            runtime,
            source_id,
            dimension,
        })
    }

    pub fn source_id(&self) -> &str {
        &self.source_id
    }

    pub fn dimension(&self) -> usize {
        self.dimension
    }

    /// The current version of a managed file: `(id, content hash, status, source mtime)`.
    fn current(&self, path: &str) -> Result<Option<Current>> {
        Ok(self
            .database
            .query_row(
                "SELECT id, content_hash, status, source_mtime FROM evidence_versions \
                 WHERE source_id = ?1 AND file_path = ?2 AND status != 'SUPERSEDED'",
                [&self.source_id, path],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
            )
            .optional()?)
    }

    /// Refuse, before anything is written for it, a state whose repair is Python's.
    pub fn check_target(&self, path: &str) -> std::result::Result<(), Unsure> {
        let failed = |_| Unsure("database");
        let (current, documents, partly, ready): (i64, bool, bool, i64) = self
            .database
            .query_row(
                "SELECT COUNT(*), \
                 COALESCE(MAX(EXISTS(SELECT 1 FROM documents d WHERE d.evidence_version_id = v.id)), 0), \
                 COALESCE(MAX(v.status != 'READY' AND (EXISTS(SELECT 1 FROM chunks c WHERE c.evidence_version_id = v.id) \
                   OR EXISTS(SELECT 1 FROM evidence_units u WHERE u.evidence_version_id = v.id))), 0), \
                 COALESCE(SUM(v.status = 'TEXT_READY'), 0) \
                 FROM evidence_versions v WHERE v.source_id = ?1 AND v.file_path = ?2 AND v.status != 'SUPERSEDED'",
                [&self.source_id, path],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
            )
            .map_err(failed)?;
        if current > 1 || documents || partly || ready > 0 {
            return Err(Unsure("version_state"));
        }
        Ok(())
    }

    /// Whether `bytes_hash` is what is indexed for `path`, so that nothing needs embedding.
    pub fn is_indexed(&self, path: &str, content_hash: &str) -> Result<bool> {
        Ok(self
            .current(path)?
            .is_some_and(|c| c.1 == content_hash && c.2 == "READY"))
    }

    /// See writes made by others since the table was opened; for a caller that let the writer lock go.
    pub fn refresh(&mut self) -> Result<()> {
        self.runtime.block_on(self.table.checkout_latest())?;
        Ok(())
    }

    /// Whether a `READY` version was read and cut the way `recipe` would now.
    fn same_recipe(&self, version: &str, recipe: &Recipe) -> Result<bool> {
        Ok(self.database.query_row(
            "SELECT v.parser_name = ?2 AND v.parser_version = ?3 \
             AND EXISTS(SELECT 1 FROM chunks c WHERE c.evidence_version_id = v.id) \
             AND NOT EXISTS(SELECT 1 FROM chunks c WHERE c.evidence_version_id = v.id AND c.chunk_recipe_id != ?4) \
             FROM evidence_versions v WHERE v.id = ?1",
            params![
                version,
                recipe.parser_name,
                recipe.parser_version,
                recipe.id()
            ],
            |r| r.get(0),
        )?)
    }

    /// Whether these bytes were already read and found to hold nothing to search.
    fn has_no_content(&self, hash: &str) -> bool {
        std::fs::read(self.manifest_path(hash))
            .ok()
            .and_then(|bytes| serde_json::from_slice::<Value>(&bytes).ok())
            .is_some_and(|manifest| manifest["coverage"] == NO_CONTENT)
    }

    /// `EvidenceManager.ingest_file`: keep the bytes and make (or find) the file's current version. `bytes` are the
    /// ones `prepared` was read from, so what is stored and what is indexed cannot differ.
    pub fn version(&mut self, path: &Path, bytes: &[u8], prepared: &Prepared) -> Result<Version> {
        let name = path
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_default();
        let stored = path.to_str().ok_or_else(|| Failed("path".into()))?;
        let meta = std::fs::metadata(path)?;
        // As Python computes `st_mtime`, so that its unchanged check matches.
        let mtime = epoch_seconds(&meta)?;
        let hash = sha256_hex(bytes);
        let current = self.current(stored)?;
        if let Some((id, content_hash, status, seen)) = &current {
            if *content_hash == hash {
                if *seen != Some(mtime) {
                    self.database.execute(
                        "UPDATE evidence_versions SET source_mtime = ?1 WHERE id = ?2",
                        params![mtime, id],
                    )?;
                }
                let ready = status == "READY";
                // Same bytes read differently now (a parser or chunking change) is a new version.
                if !ready
                    || self.same_recipe(id, &prepared.recipe)?
                    || (prepared.units.is_empty() && self.has_no_content(&hash))
                {
                    return Ok(Version {
                        id: id.clone(),
                        content_hash: hash,
                        unchanged: ready,
                    });
                }
            }
        }
        let store = self.data_dir.join("evidence_store");
        let object = store.join("objects").join(&hash[..2]).join(&hash);
        if !object.exists() && !clone_into(path, &object, &hash) {
            atomic_write(&object, bytes)?;
        }
        let mime = mime_type(&name);
        self.write_manifest(
            &hash,
            &json!({"byte_size": bytes.len(), "mime_type": mime, "original_filename": name}),
        )?;
        let id = new_id("ev")?;
        let reference = new_id("ebr")?;
        let transaction = self
            .database
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        if let Some((old, ..)) = &current {
            transaction.execute(
                "UPDATE evidence_versions SET status = 'SUPERSEDED' WHERE id = ?1",
                [old],
            )?;
        }
        transaction.execute(
            "INSERT INTO evidence_versions (id, source_id, file_path, content_hash, byte_size, mime_type, observed_at, \
             parser_name, parser_version, status, source_mtime) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, 'PENDING', ?10)",
            params![id, self.source_id, stored, hash, bytes.len() as i64, mime, now(), prepared.recipe.parser_name,
                    prepared.recipe.parser_version, mtime],
        )?;
        transaction.execute(
            "INSERT INTO evidence_blob_references (id, content_hash, referencing_table, referencing_id, role, created_at) \
             VALUES (?1, ?2, 'evidence_versions', ?3, 'content', ?4)",
            params![reference, hash, id, now()],
        )?;
        transaction.commit()?;
        if let Some((old, ..)) = current {
            self.drop_version_entries(&old)?;
        }
        Ok(Version {
            id,
            content_hash: hash,
            unchanged: false,
        })
    }

    fn manifest_path(&self, hash: &str) -> PathBuf {
        self.data_dir
            .join("evidence_store/manifests")
            .join(&hash[..2])
            .join(format!("{hash}.json"))
    }

    fn write_manifest(&self, hash: &str, manifest: &Value) -> Result<()> {
        atomic_write(
            &self.manifest_path(hash),
            dumps(manifest, Layout::Indented, true).as_bytes(),
        )
    }

    /// Keyword and vector entries of a version that has just been superseded.
    fn drop_version_entries(&mut self, version: &str) -> Result<()> {
        let transaction = self
            .database
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        transaction.execute(
            "DELETE FROM fts_chunks WHERE rowid IN (SELECT fts_rowid FROM fts_chunk_map WHERE evidence_version_id = ?1)",
            [version],
        )?;
        transaction.execute(
            "DELETE FROM fts_chunk_map WHERE evidence_version_id = ?1",
            [version],
        )?;
        transaction.commit()?;
        self.runtime.block_on(
            self.table
                .delete(&format!("evidence_version_id = {}", quoted(version))),
        )?;
        Ok(())
    }

    fn append(&mut self, rows: [Vec<&str>; 4], vectors: &[Vec<f32>]) -> Result<()> {
        let schema = Arc::new(Schema::from(self.table.schema()));
        let DataType::FixedSizeList(item, size) = schema.field_with_name("vector")?.data_type()
        else {
            return Err(Failed("vector column".into()));
        };
        let values = Float32Array::from_iter_values(vectors.iter().flatten().copied());
        let vector: Arc<dyn Array> = Arc::new(FixedSizeListArray::try_new(
            item.clone(),
            *size,
            Arc::new(values),
            None,
        )?);
        let [ids, sources, texts, versions] = rows;
        let columns = schema
            .fields()
            .iter()
            .map(|field| -> Arc<dyn Array> {
                match field.name().as_str() {
                    "chunk_id" => Arc::new(StringArray::from(ids.clone())),
                    "source_id" => Arc::new(StringArray::from(sources.clone())),
                    "text" => Arc::new(StringArray::from(texts.clone())),
                    "evidence_version_id" => Arc::new(StringArray::from(versions.clone())),
                    _ => vector.clone(),
                }
            })
            .collect();
        let batch = RecordBatch::try_new(schema.clone(), columns)?;
        let reader = RecordBatchIterator::new([Ok(batch)], schema);
        self.runtime.block_on(self.table.append(reader, None))?;
        Ok(())
    }

    /// The `chunk_recipes` row of this file's chunking, and its id.
    fn recipe(&self, recipe: &Recipe) -> Result<String> {
        let id = recipe.id();
        self.database.execute(
            "INSERT OR IGNORE INTO chunk_recipes (id, chunk_size, overlap, splitter, parser_name, parser_version, created_at) \
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
            params![id, recipe.chunk_size as i64, recipe.overlap as i64, recipe.splitter, recipe.parser_name,
                    recipe.parser_version, now()],
        )?;
        Ok(id)
    }

    /// Chunk, index and make `READY` one `PENDING` version. `vectors` holds one embedding of `index_texts` per chunk.
    pub fn index(
        &mut self,
        version: &Version,
        file_name: &str,
        prepared: &Prepared,
        vectors: &[Vec<f32>],
        structured: bool,
    ) -> Result<Indexed> {
        if vectors.len() != prepared.units.len()
            || vectors.iter().any(|v| v.len() != self.dimension)
        {
            return Err(Failed(
                "the embedding model returned vectors of the wrong size".into(),
            ));
        }
        // The version may have been removed or replaced while its vectors were being made.
        let status: Option<String> = self
            .database
            .query_row(
                "SELECT status FROM evidence_versions WHERE id = ?1",
                [&version.id],
                |r| r.get(0),
            )
            .optional()?;
        if !matches!(status.as_deref(), Some("PENDING" | "FAILED")) {
            return Err(Failed(
                "the file changed in the library while it was being indexed".into(),
            ));
        }
        if let Some(decoded) = &prepared.decoded {
            let mut manifest: Value =
                serde_json::from_slice(&std::fs::read(self.manifest_path(&version.content_hash))?)?;
            manifest["decoded_text"] = json!({
                "encoding": decoded.encoding, "lossy": decoded.lossy, "version": 1, "sha256": decoded.text_sha256,
            });
            self.write_manifest(&version.content_hash, &manifest)?;
        }
        if prepared.units.is_empty() {
            let mut manifest: Value =
                serde_json::from_slice(&std::fs::read(self.manifest_path(&version.content_hash))?)?;
            manifest["coverage"] = NO_CONTENT.into();
            self.write_manifest(&version.content_hash, &manifest)?;
        }
        let recipe = self.recipe(&prepared.recipe)?;
        let chunk_ids: Vec<String> = prepared
            .units
            .iter()
            .enumerate()
            .map(|(ordinal, unit)| {
                let raw = format!("{}|{recipe}|{ordinal}|{}", version.id, unit.content_hash);
                format!("chk_{}", sha256_hex(raw.as_bytes()))
            })
            .collect();
        if !chunk_ids.is_empty() {
            // Vectors an interrupted attempt on this same version left.
            self.runtime.block_on(
                self.table
                    .delete(&format!("evidence_version_id = {}", quoted(&version.id))),
            )?;
            let source = self.source_id.clone();
            let rows = [
                chunk_ids.iter().map(String::as_str).collect(),
                vec![source.as_str(); chunk_ids.len()],
                prepared.units.iter().map(|u| u.text.as_str()).collect(),
                vec![version.id.as_str(); chunk_ids.len()],
            ];
            self.append(rows, vectors)?;
        }
        if structured && !matches!(prepared.structure, Structure::None) {
            // Never a reason to fail the file: the chunks are the evidence, with or without it.
            if self
                .structure(version, file_name, prepared, &chunk_ids)
                .is_err()
            {
                tracing::warn!("import: structured evidence was not stored");
            }
        }
        let texts = index_texts(file_name, prepared);
        let transaction = self
            .database
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        for (ordinal, ((unit, chunk_id), indexed)) in prepared
            .units
            .iter()
            .zip(&chunk_ids)
            .zip(&texts)
            .enumerate()
        {
            let unit_id = new_id("eu")?;
            transaction.execute(
                "INSERT INTO evidence_units (id, evidence_version_id, unit_index, heading, content_hash, unit_kind, \
                 locator_json) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
                params![unit_id, version.id, ordinal as i64, unit.heading, unit.content_hash, unit.kind, unit.locator_json],
            )?;
            transaction.execute(
                "INSERT INTO chunks (id, source_id, evidence_version_id, evidence_unit_id, chunk_recipe_id, ordinal, \
                 heading, text, content_hash, provenance, provisional) \
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, 'extracted', 0)",
                params![chunk_id, self.source_id, version.id, unit_id, recipe, ordinal as i64, unit.heading, unit.text,
                        unit.content_hash],
            )?;
            transaction.execute(
                "INSERT INTO fts_chunks (chunk_id, text, evidence_version_id, source_id) VALUES (?1, ?2, ?3, ?4)",
                params![chunk_id, indexed, version.id, self.source_id],
            )?;
            let row = transaction.last_insert_rowid();
            transaction.execute(
                "INSERT OR REPLACE INTO fts_chunk_map (chunk_id, fts_rowid, source_id, evidence_version_id) \
                 VALUES (?1, ?2, ?3, ?4)",
                params![chunk_id, row, self.source_id, version.id],
            )?;
        }
        transaction.execute(
            "UPDATE evidence_versions SET status = 'READY', failure_reason = NULL WHERE id = ?1 AND status != 'SUPERSEDED'",
            [&version.id],
        )?;
        transaction.commit()?;
        Ok(Indexed {
            chunks: chunk_ids.len(),
        })
    }

    fn structure(
        &self,
        version: &Version,
        file_name: &str,
        prepared: &Prepared,
        chunk_ids: &[String],
    ) -> Result<()> {
        let identity = Identity {
            source_id: &self.source_id,
            version_id: &version.id,
            content_hash: &version.content_hash,
            file_name,
            parser_name: prepared.recipe.parser_name,
            parser_version: prepared.recipe.parser_version,
        };
        let units = || prepared.units.iter().zip(chunk_ids);
        let record = match &prepared.structure {
            Structure::None => return Ok(()),
            Structure::Csv(sheet) => {
                let cells: Vec<(String, u64, u64)> = units()
                    .filter_map(|(unit, id)| Some((id, unit.cells.as_ref()?)))
                    .flat_map(|(id, (r, columns))| columns.iter().map(|c| (id.clone(), *r, *c)))
                    .collect();
                let encoding = prepared.decoded.as_ref().map_or("", |d| d.encoding);
                structure::record(&identity, encoding, sheet, &cells)
            }
            Structure::Workbook(body) => {
                let rows: Vec<(&str, &str)> = units()
                    .map(|(unit, id)| (id.as_str(), unit.locator_json.as_str()))
                    .collect();
                structure::workbook(&identity, body, &rows)
            }
        }
        .map_err(|unsure| Failed(unsure.0.into()))?;
        let path = self
            .data_dir
            .join("evidence_store/structure/v1")
            .join(format!("{}.json", version.id));
        atomic_write(&path, dumps(&record, Layout::Compact, false).as_bytes())
    }

    pub fn fail(&mut self, version: &str, reason: &str) -> Result<()> {
        self.database.execute(
            "UPDATE evidence_versions SET status = 'FAILED', failure_reason = ?2 WHERE id = ?1 AND status != 'SUPERSEDED'",
            [version, reason],
        )?;
        Ok(())
    }

    /// The `ingestion_jobs` row of this run and one result row per file.
    pub fn begin_job(&mut self, paths: &[String]) -> Result<String> {
        let job = new_id("job")?;
        let transaction = self
            .database
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        transaction.execute(
            "INSERT INTO ingestion_jobs (id, source_id, status, started_at, stats_json) \
             VALUES (?1, ?2, 'RUNNING', ?3, '{\"file_details_version\": 1}')",
            params![job, self.source_id, now()],
        )?;
        for path in paths {
            transaction.execute(
                "INSERT INTO ingestion_file_results (id, job_id, path, outcome, chunks_written) \
                 VALUES (?1, ?2, ?3, 'pending', 0)",
                params![new_id("file")?, job, path],
            )?;
        }
        transaction.commit()?;
        Ok(job)
    }

    pub fn file_started(&mut self, job: &str, path: &str) -> Result<()> {
        self.database.execute(
            "UPDATE ingestion_file_results SET outcome = 'running', started_at = ?3 WHERE job_id = ?1 AND path = ?2",
            params![job, path, now()],
        )?;
        Ok(())
    }

    pub fn file_done(
        &mut self,
        job: &str,
        path: &str,
        outcome: &str,
        chunks: usize,
        reason: Option<&str>,
    ) -> Result<()> {
        self.database.execute(
            "UPDATE ingestion_file_results SET outcome = ?3, chunks_written = ?4, failure_reason = ?5, \
             finished_at = ?6 WHERE job_id = ?1 AND path = ?2",
            params![job, path, outcome, chunks as i64, reason, now()],
        )?;
        Ok(())
    }

    /// `status` is the stored enum name; files never finished are closed as Python closes them.
    pub fn finish_job(
        &mut self,
        job: &str,
        status: &str,
        error: Option<&str>,
        stats: &str,
    ) -> Result<()> {
        self.database.execute(
            "UPDATE ingestion_file_results SET failure_reason = \
             'Stopped before this file finished. Retry the library update.', \
             outcome = CASE WHEN started_at IS NULL THEN 'cancelled' ELSE 'interrupted' END, finished_at = ?2 \
             WHERE job_id = ?1 AND outcome IN ('pending', 'running')",
            params![job, now()],
        )?;
        self.database.execute(
            "UPDATE ingestion_jobs SET status = ?2, finished_at = ?3, error = ?4, stats_json = ?5 WHERE id = ?1",
            params![job, status, now(), error, stats],
        )?;
        Ok(())
    }

    /// The end-of-run pass: index entries of the source that no servable chunk owns are removed.
    pub fn reconcile(&mut self) -> Result<()> {
        let ids = |sql: &str| -> Result<BTreeSet<String>> {
            let mut statement = self.database.prepare(sql)?;
            let found = statement
                .query_map([&self.source_id], |r| r.get(0))?
                .collect::<rusqlite::Result<_>>()?;
            Ok(found)
        };
        let current = ids(
            "SELECT c.id FROM chunks c JOIN evidence_versions v ON v.id = c.evidence_version_id \
             WHERE v.source_id = ?1 AND v.status IN ('READY', 'TEXT_READY')",
        )?;
        let mut indexed = ids("SELECT chunk_id FROM fts_chunk_map WHERE source_id = ?1")?;
        let filter = format!("source_id = {}", quoted(&self.source_id));
        let batches: Vec<RecordBatch> = self.runtime.block_on(async {
            let mut scan = self.table.scan();
            scan.filter(&filter)?;
            scan.project(&["chunk_id"])?;
            scan.try_into_stream().await?.try_collect().await
        })?;
        for batch in &batches {
            if let Some(column) = batch
                .column_by_name("chunk_id")
                .and_then(|c| c.as_any().downcast_ref::<StringArray>())
            {
                indexed.extend((0..batch.num_rows()).map(|r| column.value(r).to_string()));
            }
        }
        let stale: Vec<&String> = indexed.difference(&current).collect();
        if stale.is_empty() {
            return Ok(());
        }
        for id in &stale {
            self.database.execute(
                "DELETE FROM fts_chunks WHERE rowid IN (SELECT fts_rowid FROM fts_chunk_map WHERE chunk_id = ?1)",
                [id],
            )?;
            self.database
                .execute("DELETE FROM fts_chunk_map WHERE chunk_id = ?1", [id])?;
        }
        let list: Vec<String> = stale.iter().map(|id| quoted(id)).collect();
        self.runtime.block_on(
            self.table
                .delete(&format!("chunk_id IN ({})", list.join(", "))),
        )?;
        Ok(())
    }

    /// Compact the vector table and drop its old versions. The version that was current until now stays, for a search
    /// still reading it, and so does anything younger than `keep`; removing an old version only deletes index files no
    /// kept version names. Best effort, as in Python: an interrupted pass is finished by the next one.
    pub fn maintain(&mut self, keep: Duration) {
        let done: std::result::Result<(), Failed> = self.runtime.block_on(async {
            self.table.checkout_latest().await?;
            let previous = self.table.version().version;
            lance::dataset::optimize::compact_files(&mut self.table, Default::default(), None)
                .await?;
            let keep = chrono::Duration::from_std(keep)?;
            let policy = lance::dataset::cleanup::CleanupPolicy {
                before_timestamp: Some(chrono::Utc::now() - keep),
                before_version: Some(previous),
                ..Default::default()
            };
            self.table.cleanup_with_policy(policy).await?;
            Ok(())
        });
        if done.is_err() {
            tracing::warn!("import: vector compaction failed");
        }
    }
}
