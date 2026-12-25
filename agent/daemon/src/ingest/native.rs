//! An import of plain text, Markdown and CSV files done by the daemon, with no Python process (`importer.run_import`).
//! The events are the ones the import subprocess writes. Parsing and library writes are in `docket_knowledge::import`.
//!
//! Every doubt before the first file is indexed answers [`Outcome::Fallback`], and the Python importer then does the
//! whole import; whatever this has copied or settled by then it does again with the same result.

use std::collections::{HashMap, HashSet};
use std::fs::OpenOptions;
use std::io::{self, Read, Write};
use std::os::fd::AsRawFd;
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt};
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

use docket_knowledge::import::{
    self, Counter, Kind, OfficeSettings, Prepared, Store, Unsure, Version,
};
use serde_json::{json, Value};

use super::locks::{self, LockError};
use super::recovery::{self, Recovery};

pub const EXECUTION_ENV: &str = "DOCKET_IMPORT_EXECUTION";

const MANAGED_DIR: &str = "imports";
const MAX_NAME: usize = 200;
/// Parsed in memory before anything is written; more than this is the Python importer's.
const MAX_NATIVE_BYTES: u64 = 32 << 20;
const DEFAULT_TOKENIZER: &str = "Qwen/Qwen3-Embedding-0.6B";
const INTERRUPTED: &str = "Import interrupted before this file finished";

const NOT_INDEXED: &str =
    "The file could not be indexed. Retry it, or ignore it if you do not need it.";
const CHANGED: &str = "The file changed while it was being copied; try again";

/// Whether the daemon imports these formats itself: when it answers questions itself, unless switched back.
pub fn enabled(var: impl Fn(&str) -> Option<String>) -> bool {
    let value = |name: &str| var(name).unwrap_or_default().trim().to_string();
    value(crate::query::EXECUTION_ENV) == "rust"
        && matches!(value(EXECUTION_ENV).as_str(), "" | "rust")
}

/// Whether every chosen file is of a format read here.
pub fn handles(paths: &[String]) -> bool {
    paths.iter().all(|p| {
        let name = Path::new(p)
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("");
        // Names the ignore rules drop are reported by Python.
        Kind::of(name).is_some() && !name.starts_with("~$")
    })
}

#[derive(Debug, PartialEq, Eq)]
pub enum Outcome {
    Done,
    /// The reason is a fixed code.
    Fallback(&'static str),
}

/// The settings of the Python package that an import of these formats reads.
#[derive(Debug, Clone)]
pub struct Settings {
    pub data_dir: PathBuf,
    pub embed_model: String,
    pub tokenizer: String,
    pub chunk_max_tokens: usize,
    pub max_file_bytes: u64,
    pub embed_batch_size: usize,
    pub structured_evidence: bool,
    pub period_context: bool,
    /// Heading experiments the workbook reader does not reproduce.
    pub section_evidence: bool,
    pub ann_min_rows: usize,
    /// `None` leaves old table versions alone.
    pub compact_keep: Option<Duration>,
}

impl Settings {
    /// From `DOCKET_*` as pydantic reads them; anything that would change how these files are imported is refused.
    pub fn from_vars(
        data_dir: &Path,
        vars: impl IntoIterator<Item = (String, String)>,
    ) -> Result<Self, Unsure> {
        let vars: HashMap<String, String> = vars
            .into_iter()
            .map(|(k, v)| (k.to_uppercase(), v))
            .collect();
        let get = |name: &str| vars.get(&format!("DOCKET_{name}")).map(|v| v.trim());
        let flag = |name: &str, default: bool| match get(name) {
            None => Ok(default),
            Some(v) => crate::inference::boolean(v).ok_or(Unsure("setting")),
        };
        let number = |name: &str, default: u64| match get(name) {
            None => Ok(default),
            Some(v) => v.parse::<u64>().map_err(|_| Unsure("setting")),
        };
        for name in [
            "VISUAL_INDEX_ENABLED",
            "FORMULA_TRANSCRIPTION_ENABLED",
            "DOCUMENTS_BUILD",
            "REFERENCE_MODE",
            "HEADING_RECOVERY",
        ] {
            if flag(name, false)? {
                return Err(Unsure("feature"));
            }
        }
        for name in [
            "DOC_ROUTING",
            "FIELD_LOOKUP",
            "FAMILY_LATEST",
            "KAG_SCOPING",
            "DOC_IDENTITY_ROUTING",
        ] {
            if get(name)
                .is_some_and(|v| matches!(v.to_lowercase().as_str(), "on" | "1" | "true" | "yes"))
            {
                return Err(Unsure("feature"));
            }
        }
        if get("INFERENCE_PROVIDER").is_some_and(|v| !v.is_empty() && v != "ollama") {
            return Err(Unsure("provider"));
        }
        let embed_model = match get("EMBED_MODEL") {
            None | Some("") => crate::inference::models::DEFAULT_EMBED_MODEL,
            Some(v) if v.contains(char::is_whitespace) => return Err(Unsure("setting")),
            Some(v) => v,
        };
        // `tuning.py` reads these two itself and falls back to the default on anything unreadable.
        let ann_min_rows = get("ANN_MIN_ROWS")
            .and_then(|v| v.parse().ok())
            .unwrap_or(100_000);
        let compact = !get("COMPACT_AFTER_INGEST")
            .is_some_and(|v| matches!(v.to_lowercase().as_str(), "0" | "false" | "no" | "off"));
        let keep = get("COMPACT_KEEP_HOURS")
            .and_then(|v| v.parse::<f64>().ok())
            .unwrap_or(1.0);
        let keep = Duration::try_from_secs_f64(keep.max(0.0) * 3600.0).ok();
        Ok(Self {
            data_dir: data_dir.components().collect(),
            embed_model: embed_model.to_string(),
            tokenizer: get("EMBED_TOKENIZER")
                .unwrap_or(DEFAULT_TOKENIZER)
                .to_string(),
            chunk_max_tokens: usize::try_from(number("CHUNK_MAX_TOKENS", 512)?)
                .map_err(|_| Unsure("setting"))?,
            max_file_bytes: number("MAX_FILE_BYTES", 512 << 20)?,
            embed_batch_size: usize::try_from(number("EMBED_BATCH_SIZE", 32)?.max(1))
                .map_err(|_| Unsure("setting"))?,
            structured_evidence: flag("STRUCTURED_EVIDENCE", true)?,
            period_context: flag("XLSX_PERIOD_CONTEXT_ENABLED", true)?,
            section_evidence: flag("SPREADSHEET_SECTION_EVIDENCE", false)?,
            ann_min_rows,
            compact_keep: keep.filter(|_| compact),
        })
    }
}

impl Settings {
    fn office(&self) -> OfficeSettings {
        OfficeSettings {
            max_tokens: self.chunk_max_tokens,
            period_context: self.period_context,
            experimental_headings: self.section_evidence,
        }
    }
}

/// One embedding per text, or why there is none (a fixed sentence, never text of a document).
pub type Embed<'a> = dyn FnMut(&[String]) -> Result<Vec<Vec<f32>>, String> + 'a;

struct Candidate {
    name: String,
    source: Option<PathBuf>,
    reason: Option<&'static str>,
}

fn message(reason: &str) -> &'static str {
    match reason {
        "empty_file" => "The file is empty",
        "not_found" => "The file was not found",
        "not_a_file" => "Not a regular file",
        "unreadable" => "The file cannot be read (check its permissions)",
        "copy_failed" => "Could not be copied into the library",
        "no_space" => "Not enough disk space to import this file",
        "too_large" => "File too large",
        _ => "Unsupported file type",
    }
}

/// The words Python's importer uses for the same thing.
const GUESSED_ENCODING: &str =
    "The text encoding could not be established; some characters may be wrong.";
const NO_LOCK: &str = "Another Docket window kept the library busy; retry this file";
/// How long a file waits to get the library back after its embeddings were made.
const RELOCK: Duration = Duration::from_secs(120);

/// The whole of a regular file, read through one descriptor: what was checked is what is read, whatever the path names
/// by now. `resolved` is canonical; a link put in it or above it since is refused, as is anything over `max` bytes
/// (0: no limit).
fn read_source(resolved: &Path, max: u64) -> io::Result<(std::fs::Metadata, Vec<u8>)> {
    let file = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(resolved)?;
    let meta = file.metadata()?;
    let refused = |why: &'static str| io::Error::new(io::ErrorKind::InvalidData, why);
    if !meta.is_file() {
        return Err(refused("not a regular file"));
    }
    if std::fs::read_link(format!("/proc/self/fd/{}", file.as_raw_fd()))? != resolved {
        return Err(refused("the path changed"));
    }
    let limit = if max == 0 { u64::MAX } else { max };
    let mut bytes = Vec::new();
    (&file)
        .take(limit.saturating_add(1))
        .read_to_end(&mut bytes)?;
    if bytes.len() as u64 > limit {
        return Err(refused("over the size limit"));
    }
    Ok((meta, bytes))
}

fn file_name(path: &Path) -> String {
    path.file_name()
        .map_or_else(|| "file".into(), |n| n.to_string_lossy().into_owned())
}

/// `importer.validate`.
fn validate(paths: &[String], max_bytes: u64) -> Vec<Candidate> {
    let mut out = Vec::new();
    let mut seen = HashSet::new();
    for path in paths {
        let path: PathBuf = Path::new(path)
            .components()
            .filter(|c| *c != Component::CurDir)
            .collect();
        let mut candidate = Candidate {
            name: file_name(&path),
            source: None,
            reason: None,
        };
        let found = path
            .canonicalize()
            .and_then(|p| p.metadata().map(|m| (p, m)));
        match found {
            _ if !path.is_absolute() => candidate.reason = Some("not_found"),
            Err(_) => candidate.reason = Some("not_found"),
            Ok((resolved, meta)) => {
                candidate.reason = if !meta.is_file() {
                    Some("not_a_file")
                } else if std::fs::File::open(&resolved).is_err() {
                    Some("unreadable")
                } else if meta.len() == 0 {
                    Some("empty_file")
                } else if Kind::of(&candidate.name) != Kind::of(&file_name(&resolved)) {
                    Some("unsupported_type")
                } else if max_bytes > 0 && meta.len() > max_bytes {
                    Some("too_large")
                } else {
                    None
                };
                if candidate.reason.is_none() {
                    if !seen.insert(resolved.clone()) {
                        continue; // listed twice
                    }
                    candidate.source = Some(resolved);
                }
            }
        }
        out.push(candidate);
    }
    out
}

/// `safe_name`: one path component of at most `MAX_NAME` characters and bytes, the extension kept.
fn safe_name(name: &str) -> String {
    let base = name.rsplit(['/', '\\']).next().unwrap_or(name);
    let (stem, suffix) = split_suffix(base);
    let clean = |s: &str| -> String {
        s.chars()
            .map(|c| match c {
                '\x00'..='\x1f' | '\x7f' | '<' | '>' | ':' | '"' | '|' | '?' | '*' => '_',
                other => other,
            })
            .collect()
    };
    let cleaned = clean(stem);
    let trimmed = cleaned.trim().trim_start_matches('.').trim();
    let suffix: String = clean(suffix).chars().take(20).collect();
    let mut stem: Vec<char> = if trimmed.is_empty() {
        "document"
    } else {
        trimmed
    }
    .chars()
    .take(MAX_NAME.saturating_sub(suffix.chars().count()).max(1))
    .collect();
    while stem.iter().map(|c| c.len_utf8()).sum::<usize>() + suffix.len() > MAX_NAME
        && stem.len() > 1
    {
        stem.pop();
    }
    stem.into_iter().collect::<String>() + &suffix
}

fn split_suffix(name: &str) -> (&str, &str) {
    match name.rfind('.') {
        Some(dot) if dot > 0 && dot + 1 < name.len() => name.split_at(dot),
        _ => (name, ""),
    }
}

enum CopyError {
    Changed,
    Cancelled,
    Io(io::Error),
}

impl From<io::Error> for CopyError {
    fn from(error: io::Error) -> Self {
        Self::Io(error)
    }
}

fn private_new(path: &Path) -> io::Result<std::fs::File> {
    OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW)
        .open(path)
}

/// Make the bytes of `temporary` appear at `target` without ever replacing anything.
fn publish(temporary: &Path, target: &Path) -> io::Result<()> {
    match std::fs::hard_link(temporary, target) {
        Err(e)
            if matches!(
                e.raw_os_error(),
                Some(libc::EPERM | libc::EOPNOTSUPP | libc::EMLINK | libc::EXDEV)
            ) =>
        {
            let bytes = std::fs::read(temporary)?;
            let mut out = private_new(target)?;
            out.write_all(&bytes).inspect_err(|_| {
                let _ = std::fs::remove_file(target);
            })
        }
        other => other,
    }
}

/// `_copy_into`: the managed copy of `source`, never replacing a file; equal bytes in one run share one.
fn copy_into(
    folder: &Path,
    source: &Path,
    name: &str,
    by_digest: &mut HashMap<(String, Option<Kind>), PathBuf>,
    cancel: &AtomicBool,
    serial: usize,
    max_bytes: u64,
) -> Result<PathBuf, CopyError> {
    let temporary = folder.join(format!(".import-{}-n{serial}.tmp", std::process::id()));
    let mut out = private_new(&temporary)?;
    let result = (|| {
        if cancel.load(Ordering::SeqCst) {
            return Err(CopyError::Cancelled);
        }
        let (before, bytes) = read_source(source, max_bytes).map_err(|e| match e.kind() {
            io::ErrorKind::InvalidData => CopyError::Changed,
            _ => CopyError::Io(e),
        })?;
        out.write_all(&bytes)?;
        let stamp = |m: &std::fs::Metadata| (m.len(), m.mtime(), m.mtime_nsec());
        if stamp(&before) != stamp(&source.symlink_metadata()?)
            || bytes.len() as u64 != before.len()
        {
            return Err(CopyError::Changed);
        }
        let digest = import::content_hash(&bytes);
        // The same bytes under another extension are read by another parser: a document of its own.
        let identity = (digest.clone(), Kind::of(name));
        if let Some(chosen) = by_digest.get(&identity) {
            return Ok(chosen.clone());
        }
        let clean = safe_name(name);
        let (stem, suffix) = split_suffix(&clean);
        let mut n = 1;
        loop {
            let label = if n == 1 {
                clean.clone()
            } else {
                format!("{stem} ({n}){suffix}")
            };
            let target = folder.join(label);
            if let Ok(meta) = target.symlink_metadata() {
                if meta.is_file() && import::content_hash(&std::fs::read(&target)?) == digest {
                    by_digest.insert(identity, target.clone());
                    return Ok(target);
                }
                n += 1;
                continue;
            }
            match publish(&temporary, &target) {
                Ok(()) => {
                    by_digest.insert(identity, target.clone());
                    return Ok(target);
                }
                // Raced: look at this name again.
                Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {}
                Err(e) => return Err(e.into()),
            }
        }
    })();
    let _ = std::fs::remove_file(&temporary);
    result
}

fn validated(candidates: &[Candidate]) -> Value {
    let files: Vec<Value> = candidates
        .iter()
        .map(|c| {
            json!({
                "name": c.name,
                "status": if c.reason.is_some() { "rejected" } else { "accepted" },
                "reason": c.reason,
                "message": c.reason.map(message),
            })
        })
        .collect();
    json!({"event": "validated", "files": files})
}

#[derive(Default)]
struct Counts {
    ingested: u64,
    unchanged: u64,
    failed: u64,
    cancelled: u64,
}

struct Report<'a> {
    emit: &'a mut dyn FnMut(Value),
    total: usize,
    rejected: usize,
    counts: Counts,
    done: HashSet<usize>,
}

impl Report<'_> {
    fn start(&mut self, index: usize, name: &str) {
        (self.emit)(
            json!({"event": "file", "phase": "start", "index": index, "total": self.total, "name": name}),
        );
    }

    fn done(
        &mut self,
        index: usize,
        name: &str,
        status: &str,
        reason: Option<&str>,
        message: Option<&str>,
        chunks: usize,
    ) {
        match status {
            "ingested" => self.counts.ingested += 1,
            "unchanged" => self.counts.unchanged += 1,
            "cancelled" => self.counts.cancelled += 1,
            _ => self.counts.failed += 1,
        }
        self.done.insert(index);
        (self.emit)(json!({
            "event": "file", "phase": "done", "index": index, "total": self.total, "name": name,
            "status": status, "reason": reason, "message": message, "chunks": chunks,
        }));
    }

    fn finish(&mut self, status: Option<&str>, source_id: Option<&str>) {
        let c = &self.counts;
        let ok = c.ingested + c.unchanged;
        let bad = c.failed + self.rejected as u64;
        let status = status.unwrap_or(match (ok, bad) {
            (0, _) => "failed",
            (_, 0) => "succeeded",
            _ => "partial",
        });
        (self.emit)(json!({
            "event": "finished", "status": status, "source_id": source_id,
            "accepted": self.total, "rejected": self.rejected, "ingested": c.ingested,
            "unchanged": c.unchanged, "failed": c.failed, "skipped": 0, "cancelled": c.cancelled,
        }));
    }
}

/// What became of one managed file.
enum FileResult {
    /// The passages written, and whether the encoding had to be guessed.
    Ingested(usize, bool),
    Unchanged,
    Failed(String),
    Cancelled,
}

struct Planned {
    /// The name the file was read under: a workbook's headings can depend on it.
    name: String,
    kind: Kind,
    bytes_hash: String,
    prepared: Prepared,
}

struct Run<'a> {
    settings: &'a Settings,
    store: Store,
    counter: Counter,
    cancel: &'a AtomicBool,
    /// The library's writer lock: held for every write, let go while the model works.
    writer: Option<locks::WriterLock>,
}

impl Run<'_> {
    fn cancelled(&self) -> bool {
        self.cancel.load(Ordering::SeqCst)
    }

    /// Hold the writer lock, seeing what others wrote while it was not held. One attempt is made even when cancelled,
    /// so that a half-done file can be closed.
    fn lock(&mut self) -> bool {
        if self.writer.is_some() {
            return true;
        }
        let since = Instant::now();
        loop {
            match locks::writer_lock(
                &self.settings.data_dir,
                "refreshing library files",
                Duration::from_secs(1),
            ) {
                Ok(lock) => {
                    if self.store.refresh().is_err() {
                        return false;
                    }
                    self.writer = Some(lock);
                    return true;
                }
                Err(LockError::Busy) if !self.cancelled() && since.elapsed() < RELOCK => {}
                Err(_) => return false,
            }
        }
    }

    fn file(&mut self, path: &Path, plan: &mut Vec<Planned>, embed: &mut Embed<'_>) -> FileResult {
        let failed = |message: &str| FileResult::Failed(message.to_string());
        let name = file_name(path);
        let Some(kind) = Kind::of(&name) else {
            return failed(NOT_INDEXED);
        };
        if !self.lock() {
            return failed(NO_LOCK);
        }
        let Ok((_, bytes)) = read_source(path, self.settings.max_file_bytes) else {
            return failed(NOT_INDEXED);
        };
        let hash = import::content_hash(&bytes);
        let same = |p: &Planned| {
            p.bytes_hash == hash && p.kind == kind && (kind.is_text() || p.name == name)
        };
        let prepared = match plan.iter().position(same) {
            Some(at) => plan.swap_remove(at).prepared,
            None => {
                match import::prepare(&bytes, &name, kind, &self.counter, self.settings.office()) {
                    Ok(prepared) => prepared,
                    Err(_) => return failed(CHANGED),
                }
            }
        };
        let version = match self.store.version(path, &bytes, &prepared) {
            Ok(version) => version,
            Err(e) => {
                tracing::warn!(target: "docketd::import", error = %e.0, "a version was not stored");
                return failed(NOT_INDEXED);
            }
        };
        if version.unchanged {
            return FileResult::Unchanged;
        }
        let texts = import::index_texts(&name, &prepared);
        // Embedding is the slow part and needs no lock: others can update and remove documents meanwhile.
        self.writer = None;
        let mut vectors = Vec::with_capacity(texts.len());
        let mut refused = None;
        for batch in texts.chunks(self.settings.embed_batch_size) {
            if self.cancelled() {
                break;
            }
            match embed(batch) {
                Ok(found) => vectors.extend(found),
                Err(reason) => {
                    refused = Some(reason);
                    break;
                }
            }
        }
        if !self.lock() {
            return failed(NO_LOCK);
        }
        if self.cancelled() && vectors.len() < texts.len() {
            let _ = self.store.fail(&version.id, INTERRUPTED);
            return FileResult::Cancelled;
        }
        if let Some(reason) = refused {
            return self.fail(&version, &reason);
        }
        match self.store.index(
            &version,
            &name,
            &prepared,
            &vectors,
            self.settings.structured_evidence,
        ) {
            Ok(indexed) => FileResult::Ingested(indexed.chunks, prepared.guessed_encoding()),
            Err(e) => {
                tracing::warn!(target: "docketd::import", error = %e.0, "a file was not indexed");
                self.fail(&version, NOT_INDEXED)
            }
        }
    }

    fn fail(&mut self, version: &Version, reason: &str) -> FileResult {
        if let Err(e) = self.store.fail(&version.id, reason) {
            tracing::warn!(target: "docketd::import", error = %e.0, "a failure was not recorded");
        }
        FileResult::Failed(reason.to_string())
    }
}

fn error_event(message: &str) -> Value {
    json!({"event": "error", "message": message})
}

/// Run one import. `Done` means every event, `finished` or `error` included, has been emitted.
pub fn run(
    settings: &Settings,
    paths: &[String],
    embed: &mut Embed<'_>,
    emit: &mut dyn FnMut(Value),
    cancel: &AtomicBool,
) -> Outcome {
    match import_files(settings, paths, embed, emit, cancel) {
        Ok(()) => Outcome::Done,
        Err(Unsure(reason)) => Outcome::Fallback(reason),
    }
}

fn import_files(
    settings: &Settings,
    paths: &[String],
    embed: &mut Embed<'_>,
    emit: &mut dyn FnMut(Value),
    cancel: &AtomicBool,
) -> Result<(), Unsure> {
    if !handles(paths) {
        return Err(Unsure("format"));
    }
    let candidates = validate(paths, settings.max_file_bytes);
    let accepted: Vec<(String, PathBuf)> = candidates
        .iter()
        .filter_map(|c| Some((c.name.clone(), c.source.clone()?)))
        .collect();
    let mut report = Report {
        emit,
        total: accepted.len(),
        rejected: candidates.len() - accepted.len(),
        counts: Counts::default(),
        done: HashSet::new(),
    };
    if accepted.is_empty() {
        (report.emit)(validated(&candidates));
        report.finish(Some("failed"), None);
        return Ok(());
    }
    let data_dir = &settings.data_dir;
    if !data_dir.is_absolute() {
        return Err(Unsure("data_dir"));
    }
    let counter = Counter::load(&settings.tokenizer)?;
    // A first import makes the library here; if it cannot, the Python importer makes it.
    if docket_knowledge::library_is_new(data_dir) {
        let probe = embed(&["dimension".to_string()]).map_err(|_| Unsure("embedding"))?;
        let dimension = probe.first().map_or(0, Vec::len);
        docket_knowledge::create_library(
            data_dir,
            &settings.embed_model,
            &counter.name(),
            dimension,
        )
        .map_err(|_| Unsure("new_library"))?;
    }
    let open = |counter: &Counter| {
        Store::open(
            data_dir,
            &settings.embed_model,
            &counter.name(),
            settings.ann_min_rows,
        )
    };
    let dimension = open(&counter)?.dimension();
    // Said before the files are parsed, so that a large selection is answered at once.
    (report.emit)(validated(&candidates));

    // Everything is read and cut before anything is written.
    let mut plan = Vec::new();
    let mut size = 0u64;
    for (name, source) in &accepted {
        size += source.metadata().map_err(|_| Unsure("read"))?.len();
        if size > MAX_NATIVE_BYTES {
            return Err(Unsure("large"));
        }
        let (_, bytes) =
            read_source(source, settings.max_file_bytes).map_err(|_| Unsure("read"))?;
        let kind = Kind::of(name).ok_or(Unsure("format"))?;
        let stored = safe_name(name);
        // Python reports a binary file as skipped.
        if (kind.is_text() && import::is_binary(&bytes)?) || stored.starts_with("~$") {
            return Err(Unsure("skipped_file"));
        }
        // A workbook or presentation the reader is not sure of stops here, before anything of the batch is stored.
        let prepared = import::prepare(&bytes, &stored, kind, &counter, settings.office())?;
        plan.push(Planned {
            bytes_hash: import::content_hash(&bytes),
            name: stored,
            kind,
            prepared,
        });
    }
    // An unreachable or different model is Python's to report.
    if plan.iter().any(|p| p.prepared.chunks() > 0) {
        let probe = embed(&["probe".to_string()]).map_err(|_| Unsure("embedding"))?;
        if probe.first().is_none_or(|v| v.len() != dimension) {
            return Err(Unsure("embedding_dimension"));
        }
    }
    match recovery::settle_interrupted(data_dir) {
        Recovery::Settled(_) | Recovery::Busy => {}
        Recovery::NeedsPython(reason) => return Err(Unsure(reason)),
    }

    if cancel.load(Ordering::SeqCst) {
        cancel_rest(&mut report, &accepted);
        report.finish(Some("cancelled"), None);
        return Ok(());
    }
    let folder = data_dir.join(MANAGED_DIR);
    std::fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(&folder)
        .map_err(|_| Unsure("folder"))?;
    let _import = match locks::import_lock(&folder) {
        Ok(lock) => lock,
        Err(LockError::Busy) => {
            (report.emit)(error_event("Another import is already running"));
            return Ok(());
        }
        Err(_) => return Err(Unsure("lock")),
    };
    let writer =
        match locks::writer_lock(data_dir, "refreshing library files", Duration::from_secs(5)) {
            Ok(lock) => lock,
            Err(LockError::Busy) => {
                (report.emit)(error_event("Another Docket window is updating the library"));
                return Ok(());
            }
            Err(_) => return Err(Unsure("lock")),
        };
    let store = open(&counter)?;
    let source_id = store.source_id().to_string();
    let mut run = Run {
        settings,
        store,
        counter,
        cancel,
        writer: Some(writer),
    };

    let mut targets: Vec<(usize, String, PathBuf)> = Vec::new();
    let mut duplicates: Vec<(usize, String, PathBuf)> = Vec::new();
    let mut by_digest = HashMap::new();
    for (i, (name, source)) in accepted.iter().enumerate() {
        let index = i + 1;
        match copy_into(
            &folder,
            source,
            name,
            &mut by_digest,
            cancel,
            index,
            settings.max_file_bytes,
        ) {
            Ok(target) if targets.iter().any(|t| t.2 == target) => {
                duplicates.push((index, name.clone(), target));
            }
            Ok(target) => targets.push((index, name.clone(), target)),
            Err(CopyError::Cancelled) => break,
            Err(error) => {
                let (code, text) = match error {
                    CopyError::Io(e)
                        if matches!(e.raw_os_error(), Some(libc::ENOSPC | libc::EDQUOT)) =>
                    {
                        ("no_space", message("no_space"))
                    }
                    CopyError::Changed => ("copy_failed", CHANGED),
                    _ => ("copy_failed", message("copy_failed")),
                };
                report.start(index, name);
                report.done(index, name, "failed", Some(code), Some(text), 0);
            }
        }
    }
    if cancel.load(Ordering::SeqCst) {
        cancel_rest(&mut report, &accepted);
        report.finish(Some("cancelled"), Some(&source_id));
        return Ok(());
    }
    let keys: Vec<String> = targets
        .iter()
        .map(|t| t.2.to_str().map(String::from).ok_or(Unsure("path")))
        .collect::<Result<_, _>>()?;
    for key in &keys {
        run.store.check_target(key)?;
    }

    let mut outcomes: HashMap<PathBuf, bool> = HashMap::new();
    if !targets.is_empty() {
        // From here on the import is this function's to the end.
        let job = match run.store.begin_job(&keys) {
            Ok(job) => job,
            Err(_) => return Err(Unsure("database")),
        };
        let (mut chunks_written, mut failures, mut processed, mut changed) = (0, 0, 0, false);
        for ((index, name, target), key) in targets.iter().zip(&keys) {
            if run.cancelled() {
                break;
            }
            report.start(*index, name);
            let _ = run.store.file_started(&job, key);
            let result = run.file(target, &mut plan, embed);
            let (status, chunks, failure) = match &result {
                FileResult::Ingested(n, _) => ("ingested", *n, None),
                FileResult::Unchanged => ("unchanged", 0, None),
                FileResult::Failed(why) => ("failed", 0, Some(why.as_str())),
                FileResult::Cancelled => {
                    let why =
                        Some("Stopped while reading this file; nothing was kept. You can retry.");
                    report.done(*index, name, "cancelled", Some("interrupted"), why, 0);
                    break;
                }
            };
            if run.lock() {
                let _ = run.store.file_done(&job, key, status, chunks, failure);
            }
            processed += 1;
            chunks_written += chunks;
            failures += usize::from(failure.is_some());
            changed |= status != "unchanged";
            outcomes.insert(target.clone(), failure.is_none());
            let reason = failure.map(|_| "read_failed");
            let note = match result {
                FileResult::Ingested(0, _) => Some(import::NO_TEXT),
                FileResult::Ingested(_, true) => Some(GUESSED_ENCODING),
                _ => None,
            };
            report.done(*index, name, status, reason, failure.or(note), chunks);
        }
        let stats = format!(
            "{{\"files_processed\": {processed}, \"files_failed\": {failures}, \"files_deleted\": 0, \
             \"files_skipped\": 0, \"chunks_written\": {chunks_written}, \"file_details_version\": 1}}"
        );
        // Without the lock the job stays open, and startup recovery closes it.
        if !run.lock() {
            tracing::warn!(target: "docketd::import", "the import's record was not closed");
        } else if run.cancelled() {
            let _ = run
                .store
                .finish_job(&job, "FAILED", Some("interrupted"), &stats);
        } else {
            if changed {
                if let Err(e) = run.store.reconcile() {
                    tracing::warn!(target: "docketd::import", error = %e.0, "stale index entries remain");
                }
            }
            let (status, error) = match failures {
                0 => ("SUCCEEDED", None),
                n if n == processed => ("FAILED", Some("all files failed to ingest")),
                _ => ("PARTIAL", None),
            };
            if run.store.finish_job(&job, status, error, &stats).is_err() {
                tracing::warn!(target: "docketd::import", "the import's record was not closed");
            }
            if let (true, Some(keep)) = (changed, settings.compact_keep) {
                run.store.maintain(keep);
            }
        }
    }
    if run.cancelled() {
        cancel_rest(&mut report, &accepted);
        report.finish(Some("cancelled"), Some(&source_id));
        return Ok(());
    }
    for (index, name, target) in &duplicates {
        report.start(*index, name);
        if outcomes.get(target) == Some(&true) {
            let same = Some("Same content as another selected file");
            report.done(*index, name, "unchanged", None, same, 0);
        } else {
            report.done(
                *index,
                name,
                "failed",
                Some("read_failed"),
                Some("Could not be read"),
                0,
            );
        }
    }
    report.finish(None, Some(&source_id));
    Ok(())
}

/// Every file not yet reported was not imported.
fn cancel_rest(report: &mut Report<'_>, accepted: &[(String, PathBuf)]) {
    for (i, (name, _)) in accepted.iter().enumerate() {
        if !report.done.contains(&(i + 1)) {
            report.done(
                i + 1,
                name,
                "cancelled",
                Some("not_started"),
                Some("Not imported: the import was cancelled before this file started."),
                0,
            );
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_rust_questions_turn_native_import_on() {
        let with = |query: &'static str, import: &'static str| {
            enabled(|name| Some(if name == EXECUTION_ENV { import } else { query }.to_string()))
        };
        assert!(with("rust", ""));
        assert!(with("rust", "rust"));
        assert!(!with("rust", "python"));
        assert!(!with("rust", "Rust!"));
        assert!(!with("python", "rust"));
        assert!(handles(&["/a/B.CSV".into(), "/a/n.md".into()]));
        assert!(!handles(&["/a/b.txt".into(), "/a/c.pdf".into()]));
        assert!(!handles(&["/a/~$b.txt".into()]));
    }

    #[test]
    fn settings_that_change_an_import_are_refused() {
        let read = |k: &str, v: &str| {
            Settings::from_vars(Path::new("/d/"), [(k.to_string(), v.to_string())])
        };
        assert!(read("DOCKET_EMBED_TOKENIZER", "heuristic").is_ok());
        assert!(read("docket_reference_mode", "true").is_err());
        assert!(read("DOCKET_KAG_SCOPING", "on").is_err());
        assert!(read("DOCKET_KAG_SCOPING", "off").is_ok());
        assert!(read("DOCKET_CHUNK_MAX_TOKENS", "many").is_err());
    }

    #[test]
    fn names_are_made_safe_as_python_makes_them() {
        assert_eq!(safe_name("a<b>.txt"), "a_b_.txt");
        assert_eq!(safe_name(" .hidden.md"), "hidden.md");
        assert_eq!(safe_name("..csv"), "document.csv");
        assert_eq!(safe_name(&format!("{}.txt", "é".repeat(200))).len(), 200);
    }

    #[test]
    fn a_source_swapped_or_grown_after_validation_is_not_read() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().canonicalize().unwrap();
        let (file, secret) = (root.join("sub/a.txt"), root.join("secret.txt"));
        std::fs::create_dir(root.join("sub")).unwrap();
        std::fs::write(&file, "words").unwrap();
        std::fs::write(&secret, "private").unwrap();
        assert_eq!(read_source(&file, 5).unwrap().1, b"words");
        assert!(read_source(&file, 4).is_err(), "grown past the limit");
        std::fs::remove_file(&file).unwrap();
        std::os::unix::fs::symlink(&secret, &file).unwrap();
        assert!(read_source(&file, 0).is_err(), "replaced by a link");
        std::fs::rename(root.join("sub"), root.join("moved")).unwrap();
        std::fs::create_dir(root.join("other")).unwrap();
        std::fs::write(root.join("other/a.txt"), "private").unwrap();
        std::os::unix::fs::symlink(root.join("other"), root.join("sub")).unwrap();
        assert!(
            read_source(&file, 0).is_err(),
            "a folder above became a link"
        );
        let fifo = root.join("pipe");
        let name = std::ffi::CString::new(fifo.to_str().unwrap()).unwrap();
        // SAFETY: mkfifo(3) with a valid C string.
        assert_eq!(unsafe { libc::mkfifo(name.as_ptr(), 0o600) }, 0);
        assert!(
            read_source(&fifo, 0).is_err(),
            "not a regular file, and no hang"
        );
    }

    #[test]
    fn equal_bytes_under_another_extension_are_their_own_document() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().canonicalize().unwrap();
        let folder = root.join("imports");
        std::fs::create_dir(&folder).unwrap();
        let mut seen = HashMap::new();
        let cancel = AtomicBool::new(false);
        let mut copy = |name: &str, serial| {
            let source = root.join(name);
            std::fs::write(&source, "a,b\n1,2\n").unwrap();
            copy_into(&folder, &source, name, &mut seen, &cancel, serial, 0)
                .ok()
                .unwrap()
        };
        let (text, table, again) = (copy("a.txt", 1), copy("a.csv", 2), copy("b.txt", 3));
        assert_eq!(table.file_name().unwrap(), "a.csv");
        assert_ne!(text, table);
        assert_eq!(again, text);
    }

    #[test]
    fn a_library_that_is_not_there_is_left_to_python_untouched() {
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("a.txt");
        std::fs::write(&file, "words").unwrap();
        let data = dir.path().join("data");
        let settings = Settings::from_vars(
            &data,
            [("DOCKET_EMBED_TOKENIZER".into(), "heuristic".into())],
        )
        .unwrap();
        let mut events = 0;
        let outcome = run(
            &settings,
            &[file.to_string_lossy().into_owned()],
            &mut |_| Err("no".into()),
            &mut |_| events += 1,
            &AtomicBool::new(false),
        );
        assert!(matches!(outcome, Outcome::Fallback(_)));
        assert_eq!(events, 0);
        assert!(!data.exists());
    }
}
