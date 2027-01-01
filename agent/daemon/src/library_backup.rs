//! `docketd library-backup` / `docketd library-restore`: folder snapshots of a library without Python.
//! A port of `operations/backup.py` (same files, manifest `format_version` 1, lock, checks and messages), so that a
//! snapshot made by either side restores with the other. `.zip` snapshots stay with Python.
//!
//! The library is always named with `--data`: there is no default, so nothing is opened that was not asked for.

use docket_platform::fsx::{self, NoFollow, Private};
use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::ffi::OsStr;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
#[cfg(target_os = "linux")]
use std::os::unix::ffi::OsStrExt;
use std::path::{Component, Path, PathBuf};
use std::time::{Duration, Instant};

use rusqlite::{Connection, OpenFlags};
use serde_json::{json, Map, Value};

use crate::ingest::locks::{self, LockError, WriterLock};

const MANIFEST: &str = "backup.json";
const DATABASE: &str = "docket.sqlite3";
const LOCK_FILENAME: &str = "library-writer.lock";
const MARKER: &str = ".docket-kernel-scratch";
const ROOT_FILES: [&str; 4] = [MARKER, DATABASE, "index_manifest.json", "preferences.json"];
const ROOT_TREES: [&str; 3] = ["evidence_store", "feedback", "lancedb"];
const RECORD_TREES: [&str; 2] = ["kernel", ".kernel/records"];
const PRIVATE_TREES: [&str; 5] = [
    "imports",
    "connectors",
    "removals",
    "kernel",
    ".kernel/records",
];
const RECORD_SKIP: [&str; 4] = ["web", "desk", "view", "pages"];
const SCRATCH: [&str; 3] = [".tmp", ".lock", ".part"];
const NOT_INCLUDED: &str =
    "logs, models, browser session data, sign-in secrets, the keyring key and your own source folders";
const MAX_MANIFEST: u64 = 32 << 20;
const BUSY_GIVE_UP: Duration = Duration::from_secs(5);

/// A message for the person.
#[derive(Debug)]
pub struct Failure(pub String);

type Result<T> = std::result::Result<T, Failure>;

fn fail<T>(message: impl Into<String>) -> Result<T> {
    Err(Failure(message.into()))
}

/// Path components as text. A name that is not UTF-8 cannot be written to a manifest.
fn parts(relative: &Path) -> Result<Vec<&str>> {
    relative
        .components()
        .map(|c| match c {
            Component::Normal(name) => name.to_str(),
            _ => None,
        })
        .collect::<Option<Vec<_>>>()
        .ok_or_else(|| Failure("The library or backup contains an unreadable file name.".into()))
}

fn scratch_name(name: &str) -> bool {
    SCRATCH.iter().any(|s| name.ends_with(s))
}

/// The private tree this file belongs to; `None` for anything that a snapshot does not hold.
fn tree_of(parts: &[&str]) -> Option<&'static str> {
    for tree in PRIVATE_TREES {
        let prefix: Vec<&str> = tree.split('/').collect();
        if parts.len() <= prefix.len() || parts[..prefix.len()] != prefix[..] {
            continue;
        }
        if parts.last().is_some_and(|n| scratch_name(n)) {
            return None;
        }
        let first = parts[prefix.len()];
        if RECORD_TREES.contains(&tree)
            && (RECORD_SKIP.contains(&first) || first.starts_with("profile-"))
        {
            return None;
        }
        return Some(tree);
    }
    None
}

/// What a snapshot would hold this file under.
fn category(parts: &[&str]) -> Option<&'static str> {
    if parts.len() == 1 {
        return ROOT_FILES.into_iter().find(|f| *f == parts[0]);
    }
    if parts.first() == Some(&"feedback") {
        return Some("feedback");
    }
    tree_of(parts)
}

fn entries(folder: &Path) -> io::Result<Vec<PathBuf>> {
    let mut all = fs::read_dir(folder)?
        .map(|e| e.map(|e| e.path()))
        .collect::<io::Result<Vec<_>>>()?;
    all.sort();
    Ok(all)
}

/// Every regular file below `root`. Links and special files are refused.
fn files(root: &Path) -> Result<Vec<PathBuf>> {
    let (mut found, mut stack) = (Vec::new(), vec![root.to_path_buf()]);
    while let Some(folder) = stack.pop() {
        if !folder.is_dir() {
            continue;
        }
        for path in entries(&folder)? {
            let kind = fs::symlink_metadata(&path)?.file_type();
            if kind.is_symlink() {
                return fail(
                    "The library or backup contains a symbolic link. Nothing was replaced.",
                );
            } else if kind.is_dir() {
                stack.push(path);
            } else if kind.is_file() {
                found.push(path);
            } else {
                return fail(
                    "The library or backup contains a special file. Nothing was replaced.",
                );
            }
        }
    }
    found.sort();
    Ok(found)
}

fn is_link(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok_and(|m| m.file_type().is_symlink())
}

/// Files of one private tree that a snapshot holds.
fn private_files(root: &Path, tree: &str) -> Result<Vec<PathBuf>> {
    let mut base = root.to_path_buf();
    for part in tree.split('/') {
        base.push(part);
        if is_link(&base) {
            return fail("The library contains a symbolic link.");
        }
    }
    let (mut found, mut stack) = (Vec::new(), Vec::new());
    if base.is_dir() {
        stack.push(base);
    }
    while let Some(folder) = stack.pop() {
        for path in entries(&folder)? {
            let meta = match fs::symlink_metadata(&path) {
                Ok(meta) => meta,
                // The running service replaced or removed it.
                Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
                Err(e) => return Err(e.into()),
            };
            let relative = path
                .strip_prefix(root)
                .map_err(|_| Failure("path".into()))?;
            let mut names = parts(relative)?;
            if meta.is_dir() {
                names.push("x");
                if tree_of(&names) == Some(tree) {
                    stack.push(path);
                }
            } else if tree_of(&names) == Some(tree) {
                if !meta.is_file() {
                    return fail("The library contains a symbolic link or a special file.");
                }
                found.push(path);
            }
        }
    }
    Ok(found)
}

const WRITE_FAILED: &str =
    "The files could not be read or written. Check disk space and permissions.";

impl From<io::Error> for Failure {
    fn from(error: io::Error) -> Self {
        Failure(format!("{WRITE_FAILED} ({})", error.kind()))
    }
}

fn hex(digest: &[u8]) -> String {
    digest.iter().map(|b| format!("{b:02x}")).collect()
}

/// One read pass: size and SHA-256 of `stream`, written to `out`, refusing more than `limit` bytes.
fn pipe(
    mut stream: impl Read,
    mut out: impl Write,
    limit: u64,
) -> io::Result<Option<(u64, String)>> {
    let mut digest = ring::digest::Context::new(&ring::digest::SHA256);
    let (mut block, mut size) = (vec![0u8; 1 << 20], 0u64);
    loop {
        let read = stream.read(&mut block)?;
        if read == 0 {
            break;
        }
        size += read as u64;
        if size > limit {
            return Ok(None);
        }
        digest.update(&block[..read]);
        out.write_all(&block[..read])?;
    }
    Ok(Some((size, hex(digest.finish().as_ref()))))
}

fn open_nofollow(path: &Path) -> io::Result<File> {
    OpenOptions::new().read(true).nofollow().open(path)
}

fn hash(path: &Path) -> io::Result<(u64, String)> {
    Ok(pipe(open_nofollow(path)?, io::sink(), u64::MAX)?.unwrap_or_default())
}

fn private_dirs(path: &Path) -> io::Result<()> {
    fs::DirBuilder::new()
        .recursive(true)
        .private_mode(0o700)
        .create(path)
}

/// Copy in one pass and flush, so no later pass has to open the copy again.
fn copy_hashed(source: &Path, target: &Path) -> io::Result<(u64, String)> {
    let stream = open_nofollow(source)?;
    if let Some(parent) = target.parent() {
        private_dirs(parent)?;
    }
    let out = File::create(target)?;
    let copied = pipe(stream, &out, u64::MAX)?.unwrap_or_default();
    out.sync_all()?;
    Ok(copied)
}

fn chmod(path: &Path, mode: u32) -> io::Result<()> {
    fsx::set_mode(path, mode)
}

/// Owner-only permissions on everything private in a snapshot or a restored library.
fn make_private(root: &Path) -> Result<()> {
    for tree in ["feedback"].iter().chain(PRIVATE_TREES.iter()) {
        let base = root.join(tree);
        if !base.is_dir() {
            continue;
        }
        chmod(&base, 0o700)?;
        let mut stack = vec![base];
        while let Some(folder) = stack.pop() {
            for path in entries(&folder)? {
                let kind = fs::symlink_metadata(&path)?.file_type();
                if kind.is_dir() {
                    chmod(&path, 0o700)?;
                    stack.push(path);
                } else if kind.is_file() {
                    chmod(&path, 0o600)?;
                }
            }
        }
    }
    if root.join(".kernel").is_dir() {
        chmod(&root.join(".kernel"), 0o700)?;
    }
    Ok(())
}

fn count(folder: &Path, deep: bool, suffix: &str) -> usize {
    let Ok(all) = entries(folder) else { return 0 };
    all.iter()
        .map(|p| {
            if p.is_dir() && !is_link(p) {
                return if deep { count(p, deep, suffix) } else { 0 };
            }
            let name = p.file_name().and_then(OsStr::to_str).unwrap_or("");
            usize::from(p.is_file() && !scratch_name(name) && name.ends_with(suffix))
        })
        .sum()
}

/// What a library or snapshot folder holds, in words. Counts files; reads none.
pub fn contents(root: &Path) -> String {
    let mut found = Vec::new();
    if root.join(DATABASE).is_file() {
        found.push("documents and their index".to_string());
    }
    let records = |sub: &str, deep: bool| -> usize {
        RECORD_TREES
            .iter()
            .map(|tree| count(&root.join(tree).join(sub), deep, ".json"))
            .sum()
    };
    for (number, name) in [
        (records("conversations", false), "conversations"),
        (records("memory/records", false), "saved memories"),
        (records("schedule/jobs", false), "reminders"),
        (records("work", true), "task records"),
        (records("actions", true), "action records"),
        (count(&root.join("imports"), true, ""), "imported files"),
        (
            count(&root.join("connectors"), true, ".eml"),
            "mail messages",
        ),
    ] {
        if number > 0 {
            found.push(format!("{number} {name}"));
        }
    }
    if RECORD_TREES
        .iter()
        .any(|tree| root.join(tree).join("vault.check").is_file())
    {
        found.push(
            "records sealed with your keyring key (the same key is needed to open them)".into(),
        );
    }
    if found.is_empty() {
        "no documents, conversations or imported files".into()
    } else {
        found.join(", ")
    }
}

pub fn describe(snapshot: &Path) -> String {
    format!(
        "Included: {}.\nNot included: {NOT_INCLUDED}.",
        contents(snapshot)
    )
}

/// A manifest name that is a normalised relative path to something a snapshot holds.
fn safe_relative(name: &str) -> Result<PathBuf> {
    let parts: Vec<&str> = name.split('/').collect();
    if name.contains(['\\', '\0']) || parts.iter().any(|p| matches!(*p, "" | "." | "..")) {
        return fail("The backup contains an unsafe file path.");
    }
    let known = (parts.len() == 1 && ROOT_FILES.contains(&name))
        || (parts.len() > 1 && ROOT_TREES.contains(&parts[0]))
        || tree_of(&parts).is_some();
    if !known {
        return fail(format!("The backup contains an unexpected file: {name}"));
    }
    Ok(parts.iter().collect())
}

fn read_only(path: &Path) -> rusqlite::Result<Connection> {
    let db = Connection::open_with_flags(
        path,
        OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )?;
    db.busy_timeout(Duration::from_secs(5))?;
    Ok(db)
}

fn database(root: &Path) -> Result<Connection> {
    let path = root.join(DATABASE);
    if !path.is_file() || is_link(&path) {
        return fail(format!(
            "The library database is missing in {}.",
            root.display()
        ));
    }
    read_only(&path).map_err(|_| Failure("The library database could not be opened.".into()))
}

fn index_raw(root: &Path) -> Result<Value> {
    let damaged = || Failure("The index manifest is missing or damaged.".into());
    match fs::read_to_string(root.join("index_manifest.json")) {
        Ok(text) => serde_json::from_str(&text).map_err(|_| damaged()),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(Value::Null),
        Err(_) => Err(damaged()),
    }
}

fn hex_digest(text: &str) -> bool {
    text.len() == 64 && text.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

fn object_path(root: &Path, digest: &str) -> PathBuf {
    root.join("evidence_store/objects")
        .join(&digest[..2])
        .join(digest)
}

/// Whether the evidence manifest says this content is held by reference.
fn by_reference(root: &Path, digest: &str) -> bool {
    let path = root
        .join("evidence_store/manifests")
        .join(&digest[..2])
        .join(format!("{digest}.json"));
    fs::read_to_string(path)
        .ok()
        .and_then(|t| serde_json::from_str::<Value>(&t).ok())
        .is_some_and(|v| v.get("storage").and_then(Value::as_str) == Some("reference"))
}

/// Original references and vector metadata, checked locally without models. `verified` holds content hashes whose
/// bytes were already hashed in this run; those are only checked for presence.
pub fn check_library(
    root: &Path,
    expected_index: &Value,
    expected_revision: Option<&str>,
    verified: &HashSet<String>,
) -> Result<String> {
    let unreadable = || {
        Failure(
            "The library could not be verified. The database or index metadata is damaged.".into(),
        )
    };
    let db = database(root)?;
    let sql = |_: rusqlite::Error| unreadable();
    let integrity: Vec<String> = db
        .prepare("PRAGMA integrity_check")
        .and_then(|mut q| q.query_map([], |r| r.get(0))?.collect())
        .map_err(sql)?;
    if integrity != ["ok"] {
        return fail("The restored database failed its integrity check.");
    }
    let broken = db
        .prepare("PRAGMA foreign_key_check")
        .and_then(|mut q| q.exists([]))
        .map_err(sql)?;
    if broken {
        return fail("The restored database has broken references.");
    }
    let revision: String = db
        .query_row("SELECT version_num FROM alembic_version", [], |r| r.get(0))
        .map_err(sql)?;
    if expected_revision.is_some_and(|e| e != revision) {
        return fail("The database migration revision does not match the backup manifest.");
    }
    let originals: Vec<Option<String>> = db
        .prepare("SELECT DISTINCT content_hash FROM evidence_versions WHERE status IN ('READY', 'TEXT_READY')")
        .and_then(|mut q| q.query_map([], |r| r.get(0))?.collect())
        .map_err(sql)?;
    for digest in originals {
        let Some(digest) = digest.filter(|d| hex_digest(d)) else {
            return fail("A stored original has an invalid content hash.");
        };
        let path = object_path(root, &digest);
        if !path.exists() && by_reference(root, &digest) {
            continue; // reference mode: the original stays in the user's folder
        }
        if !path.is_file()
            || is_link(&path)
            || (!verified.contains(&digest) && hash(&path)?.1 != digest)
        {
            return fail(format!(
                "A READY document's original is missing or damaged: {}.",
                &digest[..12]
            ));
        }
    }
    let ready_chunks: i64 = db
        .query_row(
            "SELECT COUNT(*) FROM chunks c JOIN evidence_versions v \
             ON c.evidence_version_id = v.id WHERE v.status = 'READY'",
            [],
            |r| r.get(0),
        )
        .map_err(sql)?;
    if index_raw(root)? != *expected_index {
        return fail("The index manifest does not match the backup manifest.");
    }
    let dimension = match expected_index {
        Value::Null => None,
        manifest => Some(manifest_dimension(manifest).ok_or_else(unreadable)?),
    };
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    let mut has_chunks = false;
    for table in ["chunks", "pages"] {
        if !root.join("lancedb").join(format!("{table}.lance")).is_dir() {
            continue;
        }
        has_chunks |= table == "chunks";
        let Some(expected) = dimension else {
            return fail("The vector store has no index manifest. Reindex before backing up.");
        };
        let found = runtime
            .block_on(docket_knowledge::vector_table_dimension(root, table))
            .map_err(|_| unreadable())?;
        if found != expected {
            return fail("The vector dimensions do not match the index manifest.");
        }
    }
    if ready_chunks > 0 && !has_chunks {
        return fail("The library's document vector index is missing.");
    }
    Ok(revision)
}

/// The dimension of a manifest `knowledge/index/manifest.py` would accept.
fn manifest_dimension(manifest: &Value) -> Option<u64> {
    const REQUIRED: [&str; 7] = [
        "schema_version",
        "embed_model",
        "embed_dimension",
        "embed_instruction",
        "tokenizer",
        "created_at",
        "updated_at",
    ];
    const OPTIONAL: [&str; 3] = ["index_text_version", "ann_index", "embed_digest"];
    let map = manifest.as_object()?;
    if !REQUIRED.iter().all(|k| map.contains_key(*k))
        || !map
            .keys()
            .all(|k| REQUIRED.contains(&k.as_str()) || OPTIONAL.contains(&k.as_str()))
    {
        return None;
    }
    map.get("embed_dimension")?.as_u64()
}

fn now_iso() -> String {
    chrono::Utc::now()
        .format("%Y-%m-%dT%H:%M:%S%.6f+00:00")
        .to_string()
}

fn stamp() -> String {
    chrono::Utc::now().format("%Y%m%dT%H%M%S%6fZ").to_string()
}

/// A new owner-only folder `parent/prefix<random>`.
fn new_folder(parent: &Path, prefix: &str) -> Result<PathBuf> {
    use ring::rand::{SecureRandom, SystemRandom};
    let mut bytes = [0u8; 6];
    SystemRandom::new()
        .fill(&mut bytes)
        .map_err(|_| Failure(WRITE_FAILED.into()))?;
    let path = parent.join(format!("{prefix}{}", hex(&bytes)));
    fs::DirBuilder::new().private_mode(0o700).create(&path)?;
    Ok(path)
}

/// Removed when dropped unless kept.
struct Staging(Option<PathBuf>);

impl Drop for Staging {
    fn drop(&mut self) {
        if let Some(path) = self.0.take() {
            let _ = fs::remove_dir_all(path);
        }
    }
}

fn sync_directory(path: &Path) -> io::Result<()> {
    fsx::sync_dir(path)
}

/// Flush every folder, deepest first. Files were flushed as they were written.
fn sync_tree(root: &Path) -> io::Result<()> {
    for path in entries(root)? {
        if fs::symlink_metadata(&path)?.is_dir() {
            sync_tree(&path)?;
        }
    }
    sync_directory(root)
}

/// `Path.resolve()`: links followed as far as the path exists.
fn resolve(path: &Path) -> io::Result<PathBuf> {
    let mut base = std::path::absolute(path)?;
    let mut rest = Vec::new();
    loop {
        match base.canonicalize() {
            Ok(mut real) => {
                real.extend(rest.iter().rev());
                return Ok(real);
            }
            Err(_) => match (base.file_name().map(OsStr::to_owned), base.parent()) {
                (Some(name), Some(parent)) => {
                    rest.push(name);
                    base = parent.to_path_buf();
                }
                _ => {
                    return Err(io::Error::new(
                        io::ErrorKind::InvalidInput,
                        "unresolvable path",
                    ))
                }
            },
        }
    }
}

fn lock(root: &Path, operation: &str) -> Result<WriterLock> {
    locks::writer_lock(root, operation, Duration::from_secs(5)).map_err(|e| match e {
        LockError::Busy => {
            let owner: Value = fs::read_to_string(root.join(LOCK_FILENAME))
                .ok()
                .and_then(|t| serde_json::from_str(&t).ok())
                .unwrap_or(Value::Null);
            let text = |key: &str, other: &str| match owner.get(key) {
                Some(Value::String(s)) => s.clone(),
                Some(v) => v.to_string(),
                None => other.to_string(),
            };
            Failure(format!(
                "The library is being updated by process {}, started {}, doing {}. Waited 5 seconds. \
                 Try again when that update finishes.",
                text("pid", "unknown"),
                text("started_at", "unknown"),
                text("operation", "a library update")
            ))
        }
        LockError::Replaced => Failure(
            "The library was restored by another Docket window. Restart this window before updating the library."
                .into(),
        ),
        LockError::Io(e) => e.into(),
    })
}

fn copy_database(source: &Connection, target: &Path) -> Result<()> {
    use rusqlite::backup::{Backup, StepResult};
    let unwritable = |_: rusqlite::Error| Failure(WRITE_FAILED.into());
    let mut copied = Connection::open(target).map_err(unwritable)?;
    {
        let backup = Backup::new(source, &mut copied).map_err(unwritable)?;
        let mut busy_since: Option<Instant> = None;
        loop {
            match backup.step(256).map_err(unwritable)? {
                StepResult::Done => break,
                StepResult::More => busy_since = None,
                _ => {
                    if busy_since.get_or_insert_with(Instant::now).elapsed() >= BUSY_GIVE_UP {
                        return fail("The database is busy. Try the backup again when the other update finishes.");
                    }
                    std::thread::sleep(Duration::from_millis(50));
                }
            }
        }
    }
    copied
        .query_row("PRAGMA journal_mode=DELETE", [], |_| Ok(()))
        .map_err(unwritable)
}

/// Content hashes the snapshot database still references (best effort).
fn needed_objects(database: &Path) -> HashSet<String> {
    read_only(database)
        .and_then(|db| {
            db.prepare("SELECT DISTINCT content_hash FROM evidence_blob_references")?
                .query_map([], |r| r.get(0))?
                .collect()
        })
        .unwrap_or_default()
}

/// Evidence objects (digest to size) that a previous folder snapshot already holds.
fn previous_objects(reuse: Option<&Path>) -> BTreeMap<String, u64> {
    let mut reusable = BTreeMap::new();
    let Some(reuse) = reuse else { return reusable };
    let Some(previous) = fs::read_to_string(reuse.join(MANIFEST))
        .ok()
        .and_then(|t| serde_json::from_str::<Value>(&t).ok())
    else {
        return reusable;
    };
    let Some(records) = previous.get("files").and_then(Value::as_object) else {
        return reusable;
    };
    for (name, record) in records {
        let parts: Vec<&str> = name.split('/').collect();
        let [store, objects, shard, digest] = parts[..] else {
            continue;
        };
        let size = record.get("size").and_then(Value::as_u64);
        if store == "evidence_store"
            && objects == "objects"
            && hex_digest(digest)
            && shard == &digest[..2]
            && record.get("sha256").and_then(Value::as_str) == Some(digest)
            && fs::symlink_metadata(reuse.join(name))
                .is_ok_and(|m| m.is_file() && Some(m.len()) == size)
        {
            reusable.insert(digest.to_string(), size.unwrap_or(0));
        }
    }
    reusable
}

fn relative_name(root: &Path, path: &Path) -> Result<String> {
    let relative = path
        .strip_prefix(root)
        .map_err(|_| Failure("path".into()))?;
    Ok(parts(relative)?.join("/"))
}

/// A verified folder snapshot of the library. The writer lock is held while the mutable parts are captured; evidence
/// objects are immutable and named by their hash, so they are copied after it is released.
pub fn backup(
    data_dir: &Path,
    destination: Option<&Path>,
    reuse_from: Option<&Path>,
) -> Result<PathBuf> {
    let root = resolve(data_dir)?;
    let target = match destination {
        Some(d) => d.to_path_buf(),
        None => root
            .parent()
            .unwrap_or(Path::new("/"))
            .join(format!("docket-backup-{}", stamp())),
    };
    let target = resolve(&target)?;
    if target.starts_with(&root) {
        return fail("Choose a backup destination outside the library data directory.");
    }
    if target
        .extension()
        .is_some_and(|e| e.eq_ignore_ascii_case("zip"))
    {
        return fail("Zip backups are written by the Python command.");
    }
    if target.exists() {
        return fail("The backup destination already exists. Choose a new name.");
    }
    let reuse = reuse_from.map(resolve).transpose()?;
    // An uninitialised folder gets no lock file and no database merely for being asked about.
    drop(database(&root)?);

    let mut records: BTreeMap<String, (u64, String)> = BTreeMap::new();
    let mut pending = Vec::new();
    let mut staging = Staging(None);
    let parent = target.parent().unwrap_or(Path::new("/")).to_path_buf();
    let payload;
    {
        let _lock = lock(&root, "backing up the library")?;
        let source = database(&root)?;
        fs::create_dir_all(&parent)?;
        let folder = new_folder(&parent, ".docket-backup-")?;
        payload = folder.join("payload");
        staging.0 = Some(folder);
        private_dirs(&payload)?;
        let copy = payload.join(DATABASE);
        copy_database(&source, &copy)?;
        drop(source);
        fsx::sync_file(&copy)?;
        records.insert(DATABASE.into(), hash(&copy)?);
        for name in ROOT_FILES.iter().filter(|n| **n != DATABASE) {
            let path = root.join(name);
            if is_link(&path) {
                return fail("The library contains a symbolic link.");
            }
            if path.exists() {
                records.insert((*name).into(), copy_hashed(&path, &payload.join(name))?);
            }
        }
        let objects = root.join("evidence_store/objects");
        for name in ROOT_TREES {
            let tree = root.join(name);
            if is_link(&tree) {
                return fail("The library contains a symbolic link.");
            }
            for path in files(&tree)? {
                if path.starts_with(&objects) {
                    let temporary = path
                        .file_name()
                        .and_then(OsStr::to_str)
                        .is_some_and(|n| n.starts_with(".tmp-"));
                    if !temporary {
                        pending.push(path);
                    }
                    continue;
                }
                let relative = relative_name(&root, &path)?;
                records.insert(
                    relative.clone(),
                    copy_hashed(&path, &payload.join(relative))?,
                );
            }
        }
        for tree in PRIVATE_TREES {
            for path in private_files(&root, tree)? {
                let relative = relative_name(&root, &path)?;
                match copy_hashed(&path, &payload.join(&relative)) {
                    Ok(record) => {
                        records.insert(relative, record);
                    }
                    // Removed by the running service while we were copying.
                    Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
                    Err(e) => return Err(e.into()),
                }
            }
        }
        make_private(&payload)?;
    }
    let needed = needed_objects(&payload.join(DATABASE));
    let reusable = previous_objects(reuse.as_deref());
    let mut verified = HashSet::new();
    for path in pending {
        let relative = relative_name(&root, &path)?;
        let digest = path
            .file_name()
            .and_then(OsStr::to_str)
            .unwrap_or("")
            .to_string();
        let named = hex_digest(&digest);
        let copied = payload.join(&relative);
        if let (true, Some(size), Some(reuse)) = (named, reusable.get(&digest), reuse.as_deref()) {
            if let Some(folder) = copied.parent() {
                private_dirs(folder)?;
            }
            if fs::hard_link(reuse.join(&relative), &copied).is_ok() {
                records.insert(relative, (*size, digest.clone()));
                verified.insert(digest);
                continue;
            }
        }
        let record = match copy_hashed(&path, &copied) {
            Ok(record) => record,
            Err(e) if e.kind() == io::ErrorKind::NotFound => {
                let trashed = root.join("evidence_store/trash").join(&digest);
                if !needed.contains(&digest) {
                    continue; // no longer referenced by the snapshot
                }
                if !trashed.is_file() {
                    return fail("The library changed while it was being backed up. Try again.");
                }
                copy_hashed(&trashed, &copied)? // moved to trash after the snapshot
            }
            Err(e) => return Err(e.into()),
        };
        if named {
            if record.1 != digest {
                return fail(format!("A stored original is damaged: {}.", &digest[..12]));
            }
            verified.insert(digest);
        }
        records.insert(relative, record);
    }
    let index = index_raw(&payload)?;
    let revision = check_library(&payload, &index, None, &verified)?;
    let mut listed = Map::new();
    for path in files(&payload)? {
        let name = relative_name(&payload, &path)?;
        let (size, digest) = match records.get(&name) {
            Some(record) => record.clone(),
            None => hash(&path)?,
        };
        listed.insert(name, json!({"size": size, "sha256": digest}));
    }
    let manifest = json!({
        "format_version": 1,
        "created_at": now_iso(),
        "docket_version": env!("CARGO_PKG_VERSION"),
        "migration_revision": revision,
        "index_manifest": index,
        "files": listed,
        "data_dir": root.to_str(),
    });
    let mut file = File::create(payload.join(MANIFEST))?;
    file.write_all(
        serde_json::to_string_pretty(&manifest)
            .map_err(|_| Failure(WRITE_FAILED.into()))?
            .as_bytes(),
    )?;
    file.sync_all()?;
    sync_tree(&payload)?;
    rename(&payload, &target, Publish::New)?;
    sync_directory(&parent)?;
    Ok(target)
}

/// Copy the snapshot's listed files into `staging`, verifying each, before anything is swapped.
fn read_snapshot(source: &Path, staging: &Path) -> Result<Value> {
    let corrupt =
        || Failure("The backup cannot be read or is corrupt. Nothing was replaced.".into());
    if is_link(source) || !source.is_dir() {
        return Err(corrupt());
    }
    let mut present = BTreeSet::new();
    for path in files(source)? {
        present.insert(relative_name(source, &path)?);
    }
    let manifest_path = source.join(MANIFEST);
    if !present.contains(MANIFEST) || manifest_path.metadata()?.len() > MAX_MANIFEST {
        return fail("The backup manifest is missing or too large.");
    }
    let manifest: Value =
        serde_json::from_slice(&fs::read(manifest_path)?).map_err(|_| corrupt())?;
    if manifest.get("format_version").and_then(Value::as_u64) != Some(1) {
        return fail("This backup format is not supported.");
    }
    let Some(records) = manifest
        .get("files")
        .and_then(Value::as_object)
        .filter(|r| r.contains_key(DATABASE))
    else {
        return fail("The backup has no database file record.");
    };
    let mut listed: BTreeSet<String> = records.keys().cloned().collect();
    listed.insert(MANIFEST.into());
    if present != listed {
        return fail("The backup is incomplete or contains unlisted files.");
    }
    if manifest
        .get("migration_revision")
        .and_then(Value::as_str)
        .is_none()
        || manifest.get("index_manifest").is_none()
    {
        return fail("The backup is missing migration or index metadata.");
    }
    for (name, record) in records {
        let relative = safe_relative(name)?;
        let Some(expected) = record.get("size").and_then(Value::as_u64) else {
            return fail("The backup contains an invalid file size.");
        };
        let path = staging.join(&relative);
        if let Some(folder) = path.parent() {
            private_dirs(folder)?;
        }
        let out = File::create(&path)?;
        let Some((size, digest)) = pipe(open_nofollow(&source.join(&relative))?, &out, expected)?
        else {
            return fail(format!("A backup file has an incorrect size: {name}"));
        };
        out.sync_all()?;
        if size != expected || record.get("sha256").and_then(Value::as_str) != Some(&digest) {
            return fail(format!("A backup file is missing or damaged: {name}"));
        }
    }
    make_private(staging)?;
    Ok(manifest)
}

#[derive(Clone, Copy)]
enum Publish {
    /// Only if nothing has the name.
    New,
    /// Swap two folders in one step, so neither library path ever disappears. Not available on Windows, where a restore
    /// over an existing library is therefore refused.
    Exchange,
}

fn rename(left: &Path, right: &Path, how: Publish) -> Result<()> {
    let done = match how {
        Publish::New => fsx::rename_noreplace(left, right),
        Publish::Exchange => fsx::rename_exchange(left, right),
    };
    match done {
        Ok(()) => Ok(()),
        Err(e)
            if matches!(
                e.kind(),
                io::ErrorKind::Unsupported | io::ErrorKind::InvalidInput
            ) =>
        {
            fail("This filesystem does not support safe directory restore.")
        }
        Err(e) => Err(e.into()),
    }
}

#[cfg(target_os = "linux")]
/// The library used when `DOCKET_DATA_DIR` is not set (`core.config.default_data_dir`).
fn default_data_dir(var: impl Fn(&str) -> Option<PathBuf>) -> PathBuf {
    let var = |name: &str| var(name).map(PathBuf::into_os_string);
    docket_platform::places::config_dir(&var)
        .and_then(|config| fs::read_to_string(config.join("library")).ok())
        .map(|t| PathBuf::from(t.trim()))
        .filter(|p| p.is_absolute() && p.is_dir())
        .or_else(|| docket_platform::places::library_dir(&var))
        .unwrap_or_default()
}

/// Systems without `/proc` cannot say which library a running service holds, so any service answering on the usual
/// socket stops a restore.
#[cfg(not(target_os = "linux"))]
fn service_using(_root: &Path) -> Option<u32> {
    let socket = std::env::var_os("DOCKET_SOCKET")
        .map(PathBuf::from)
        .or_else(|| docket_proto::client::default_socket_path().ok())?;
    docket_platform::ipc::answers(&socket).then_some(0)
}

/// Process id of a running Docket service on this library.
#[cfg(target_os = "linux")]
fn service_using(root: &Path) -> Option<u32> {
    for entry in fs::read_dir("/proc").ok()?.flatten() {
        let Some(pid) = entry
            .file_name()
            .to_str()
            .and_then(|n| n.parse::<u32>().ok())
        else {
            continue;
        };
        if pid == std::process::id() {
            continue;
        }
        let Ok(cmdline) = fs::read(entry.path().join("cmdline")) else {
            continue;
        };
        let mut args = cmdline.split(|b| *b == 0);
        let program = Path::new(OsStr::from_bytes(args.next().unwrap_or_default()));
        if program.file_name() != Some(OsStr::new("docketd"))
            || args.next().is_some_and(|a| a.starts_with(b"library-"))
        {
            continue;
        }
        let Ok(environ) = fs::read(entry.path().join("environ")) else {
            continue;
        };
        let var = |name: &str| {
            environ.split(|b| *b == 0).find_map(|item| {
                let value = item.strip_prefix(name.as_bytes())?.strip_prefix(b"=")?;
                (!value.is_empty()).then(|| PathBuf::from(OsStr::from_bytes(value)))
            })
        };
        let named = var("DOCKET_DATA_DIR").unwrap_or_else(|| default_data_dir(var));
        if resolve(&named).is_ok_and(|n| n == root) {
            return Some(pid);
        }
    }
    None
}

/// Belongs to the database being replaced, so it must not follow into the restored one.
fn database_owned(first: &str) -> bool {
    first.starts_with(DATABASE)
        || [
            "index_manifest.json",
            "lancedb",
            "evidence_store",
            "removals",
            LOCK_FILENAME,
        ]
        .contains(&first)
}

/// Copy into the restored library everything current that the snapshot does not hold. Returns top names.
fn carry_over(root: &Path, staging: &Path, covered: &HashSet<&str>) -> Result<Vec<String>> {
    let mut carried = BTreeSet::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(folder) = stack.pop() {
        for path in entries(&folder)? {
            let relative = path
                .strip_prefix(root)
                .map_err(|_| Failure("path".into()))?;
            let target = staging.join(relative);
            let meta = fs::symlink_metadata(&path)?;
            let names = parts(relative)?;
            if database_owned(names[0]) {
                continue;
            }
            if meta.is_dir() {
                if !target.exists() {
                    fs::DirBuilder::new()
                        .private_mode(fsx::unix_mode(&meta) & 0o7777 | 0o700)
                        .create(&target)?;
                }
                stack.push(path);
                continue;
            }
            let kind = category(&names);
            if kind.is_some_and(|k| covered.contains(k)) || fs::symlink_metadata(&target).is_ok() {
                continue;
            }
            if meta.file_type().is_symlink() {
                fsx::symlink(&fs::read_link(&path)?, &target)?;
            } else if meta.is_file() {
                fs::copy(&path, &target)?;
                // Writable for the time it takes to keep the original's modification time.
                chmod(&target, 0o600)?;
                let copied = OpenOptions::new().write(true).open(&target)?;
                copied.set_modified(meta.modified()?)?;
                copied.sync_all()?;
                fs::set_permissions(&target, meta.permissions())?;
            } else {
                continue; // a socket or pipe of a stopped service
            }
            carried.insert(kind.unwrap_or(names[0]).to_string());
        }
    }
    // A library that was sealed stays sealed: the service seals the restored plain records when it opens them.
    for tree in RECORD_TREES {
        let check = root.join(tree).join("vault.check");
        let restored = staging.join(tree).join("vault.check");
        if check.is_file() && covered.contains(tree) && !restored.exists() {
            fs::copy(check, restored)?;
        }
    }
    carried.remove(MARKER);
    Ok(carried.into_iter().collect())
}

/// A snapshot restored to another folder: point records of imported and mail copies at their new place.
fn rebase_paths(staging: &Path, old: &str, new: &str) -> Result<()> {
    let unreadable = |_: rusqlite::Error| {
        Failure("The backup cannot be read or is corrupt. Nothing was replaced.".into())
    };
    let mut db = Connection::open(staging.join(DATABASE)).map_err(unreadable)?;
    let tx = db.transaction().map_err(unreadable)?;
    for (table, column) in [
        ("sources", "path"),
        ("authorized_sources", "scope_path"),
        ("evidence_versions", "file_path"),
        ("ingest_queue", "file_path"),
        ("ingestion_file_results", "path"),
    ] {
        let present = tx
            .prepare("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?")
            .and_then(|mut q| q.exists([table]))
            .map_err(unreadable)?;
        if !present {
            continue;
        }
        for tree in ["imports", "connectors"] {
            let (before, after) = (format!("{old}/{tree}"), format!("{new}/{tree}"));
            // SQLite counts characters, not bytes.
            let length = before.chars().count() as i64;
            tx.execute(
                &format!(
                    "UPDATE {table} SET {column} = ?1 || substr({column}, ?2) \
                     WHERE {column} = ?3 OR substr({column}, 1, ?4) = ?5"
                ),
                rusqlite::params![after, length + 1, before, length + 1, format!("{before}/")],
            )
            .map_err(unreadable)?;
        }
    }
    tx.commit().map_err(unreadable)?;
    let journals = staging.join("removals");
    if !journals.is_dir() {
        return Ok(());
    }
    let damaged =
        || Failure("The backup holds a damaged removal record. Nothing was replaced.".into());
    for journal in entries(&journals)? {
        if journal.extension() != Some(OsStr::new("json")) {
            continue;
        }
        let mut entry: Value =
            serde_json::from_slice(&fs::read(&journal)?).map_err(|_| damaged())?;
        let path = entry
            .get("path")
            .and_then(Value::as_str)
            .ok_or_else(damaged)?;
        if path.starts_with(&format!("{old}/imports/"))
            || path.starts_with(&format!("{old}/connectors/"))
        {
            entry["path"] = Value::String(format!("{new}{}", &path[old.len()..]));
            fs::write(&journal, entry.to_string())?;
        }
    }
    Ok(())
}

#[derive(Debug)]
pub struct Restored {
    /// The library as it was, whole.
    pub previous: PathBuf,
    /// Names of what the snapshot does not hold and was carried over.
    pub carried: Vec<String>,
}

/// Replace the library with a verified folder snapshot. Nothing is deleted.
pub fn restore(data_dir: &Path, source: &Path, force: bool) -> Result<Restored> {
    let root = resolve(data_dir)?;
    let source = resolve(source)?;
    if source.starts_with(&root) {
        return fail("Restore from a backup outside the library data directory.");
    }
    fs::create_dir_all(&root)?;
    let _lock = lock(&root, "restoring the library")?;
    let occupied = entries(&root)?
        .iter()
        .any(|p| p.file_name() != Some(OsStr::new(LOCK_FILENAME)));
    if !force && occupied {
        return fail("The library data directory is not empty. Use --force to keep it as a dated side copy and restore.");
    }
    if let Some(pid) = service_using(&root) {
        return fail(format!(
            "Docket is running on this library (process {pid}). Close it, then restore."
        ));
    }
    let (Some(parent), Some(name)) = (root.parent(), root.file_name().and_then(OsStr::to_str))
    else {
        return fail("The library data directory cannot be restored into.");
    };
    // Not hidden: after the swap this is the previous library, and the person has to be able to find it.
    let folder = new_folder(parent, &format!("{name}.previous-{}-", stamp()))?;
    let mut staging = Staging(Some(folder.clone()));
    let manifest = read_snapshot(&source, &folder)?;
    let records = manifest["files"].as_object().cloned().unwrap_or_default();
    // Every file was hashed against the manifest; an object recorded under its own name is already proven.
    let proven: HashSet<String> = records
        .iter()
        .filter_map(|(name, record)| {
            let digest = name
                .strip_prefix("evidence_store/objects/")?
                .rsplit('/')
                .next()?;
            (record["sha256"].as_str() == Some(digest)).then(|| digest.to_string())
        })
        .collect();
    let index = manifest["index_manifest"].clone();
    let revision = manifest["migration_revision"].as_str();
    check_library(&folder, &index, revision, &proven)?;
    let here = root.to_str().unwrap_or_default();
    if let Some(old) = manifest["data_dir"].as_str().filter(|old| *old != here) {
        if root.to_str().is_none() {
            return fail("The library path is not readable text.");
        }
        rebase_paths(&folder, old, here)?;
    }
    let covered: HashSet<&str> = records
        .keys()
        .filter_map(|name| category(&name.split('/').collect::<Vec<_>>()))
        .collect();
    let carried = carry_over(&root, &folder, &covered)?;
    // Waiting writers may already hold this inode open; linking it keeps them all on the same lock.
    fs::hard_link(root.join(LOCK_FILENAME), folder.join(LOCK_FILENAME))?;
    sync_tree(&folder)?;
    rename(&root, &folder, Publish::Exchange)?;
    // From here `folder` is the previous library and is never removed.
    staging.0 = None;
    let checked =
        check_library(&root, &index, revision, &proven).and_then(|_| Ok(sync_directory(parent)?));
    if let Err(error) = checked {
        rename(&root, &folder, Publish::Exchange)?;
        staging.0 = Some(folder);
        sync_directory(parent)?;
        return Err(error);
    }
    Ok(Restored {
        previous: folder,
        carried,
    })
}

const USAGE: &str = "usage: docketd library-backup --data DIR [DEST] [--incremental-from DIR]\n       docketd library-restore --data DIR SOURCE [--force]";

/// The two subcommands; the exit code.
pub fn command(name: &str, args: impl IntoIterator<Item = std::ffi::OsString>) -> i32 {
    let (mut data, mut reuse, mut force, mut rest) = (None, None, false, Vec::new());
    let mut args = args.into_iter();
    while let Some(arg) = args.next() {
        match arg.to_str() {
            Some("--data") => data = args.next().map(PathBuf::from),
            Some("--incremental-from") => reuse = args.next().map(PathBuf::from),
            Some("--force") => force = true,
            Some(option) if option.starts_with("--") => {
                eprintln!("{USAGE}");
                return 2;
            }
            _ => rest.push(PathBuf::from(arg)),
        }
    }
    let Some(data) = data.filter(|d| !d.as_os_str().is_empty()) else {
        eprintln!("{USAGE}");
        return 2;
    };
    let outcome = match (name, rest.as_slice()) {
        ("library-backup", [] | [_]) if !force => {
            println!("Library: {}", data.display());
            backup(&data, rest.first().map(PathBuf::as_path), reuse.as_deref()).map(|saved| {
                println!("Library backup saved to {}", saved.display());
                println!("{}", describe(&saved));
            })
        }
        ("library-restore", [source]) if reuse.is_none() => {
            println!("Library: {}", data.display());
            restore(&data, source, force).map(|done| {
                println!(
                    "Library restored. Previous data kept at {}",
                    done.previous.display()
                );
                println!("That folder holds: {}.", contents(&done.previous));
                println!("The restored library holds: {}.", contents(&data));
                if !done.carried.is_empty() {
                    println!(
                        "Carried over because the backup does not have it: {}.",
                        done.carried.join(", ")
                    );
                }
                println!("Restart any other Docket windows to use the restored library.");
            })
        }
        _ => {
            eprintln!("{USAGE}");
            return 2;
        }
    };
    match outcome {
        Ok(()) => 0,
        Err(Failure(message)) => {
            eprintln!("{message}");
            1
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_listed_places_may_be_restored_to() {
        for name in [
            "docket.sqlite3",
            "evidence_store/objects/ab/cd",
            "imports/a.txt",
            ".kernel/records/memory/records/1.json",
        ] {
            assert!(safe_relative(name).is_ok(), "{name}");
        }
        for name in [
            "",
            "/etc/passwd",
            "../x",
            "imports/../x",
            "imports//x",
            "imports/./x",
            "imports/x/",
            "a\\b",
            "logs/x",
            "imports",
            "kernel/web/x",
            "kernel/profile-1/x",
            "imports/x.tmp",
        ] {
            assert!(safe_relative(name).is_err(), "{name}");
        }
    }

    #[test]
    fn a_folder_without_a_library_is_left_untouched() {
        let dir = tempfile::tempdir().unwrap();
        let empty = dir.path().join("empty");
        fs::create_dir(&empty).unwrap();
        let error = backup(&empty, Some(&dir.path().join("out")), None).unwrap_err();
        assert!(error.0.contains("database is missing"), "{}", error.0);
        assert_eq!(fs::read_dir(&empty).unwrap().count(), 0);
        assert!(!dir.path().join("out").exists());
    }
}
