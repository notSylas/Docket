//! Native document import: spawn `docket import-run` (one subprocess per
//! import, so the question-answering worker is never blocked), read its
//! JSON-lines events and expose them as a pollable status.
//!
//! The subprocess reuses the ingestion pipeline; this module only validates the
//! request shape, supervises the process and translates events. Absolute paths
//! go to the subprocess through a private manifest file and never come back.

use crate::config::Config;
use crate::inference::{self, Endpoint};
use crate::ingest::native;
use crate::ingest::preflight;
use crate::ingest::recovery::{self, Recovery};
use crate::kernel::embed::Embedder;
use crate::kernel::gate::Gate;
use crate::lines::{read_line, Line};
use crate::worker::CancelToken;
use docket_platform::process::{self, NewGroup};
use docket_proto::import::{
    ImportFile, ImportFileState, ImportState, ImportStatus, MAX_IMPORT_FILES, MAX_IMPORT_PATH_BYTES,
};
use serde::Deserialize;
use std::collections::{HashMap, VecDeque};
use std::path::PathBuf;
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::io::BufReader;
use tokio::process::Command;
use tracing::{info, warn};

const RETAINED: usize = 16;
const KILL_AFTER: Duration = Duration::from_secs(15);
const MAX_EVENT_BYTES: usize = 64 * 1024;
const EMBED_TIMEOUT: Duration = Duration::from_secs(300);

#[derive(Debug, PartialEq, Eq)]
pub enum StartError {
    /// Another import is still running.
    Busy,
    /// The request is malformed (one fixed message, no value echoed).
    Invalid,
    /// The import process could not be started.
    Spawn,
}

#[derive(Debug, PartialEq, Eq)]
pub enum CancelOutcome {
    NotFound,
    Accepted,
    Already(ImportState),
}

struct Job {
    status: ImportStatus,
    pid: Option<u32>,
    cancel: bool,
    /// The same request, for a native import, which has no process to signal.
    stop: Arc<AtomicBool>,
    /// And for the model request it may be waiting on.
    token: CancelToken,
    /// Final subprocess report, held until the child exits and the slot is free.
    outcome: Option<ImportState>,
    /// Indices into `status.files` of the accepted files, in processing order.
    accepted: Vec<usize>,
}

#[derive(Default)]
struct Inner {
    active: Option<String>,
    jobs: HashMap<String, Job>,
    order: VecDeque<String>,
    next: u64,
}

#[derive(Clone)]
pub struct Imports {
    inner: Arc<Mutex<Inner>>,
    cfg: Arc<Config>,
    boot: u64,
    /// Held while startup recovery runs: the backend takes the import lock then,
    /// so an import started alongside it would be refused as "already running".
    recovery: Arc<tokio::sync::Mutex<()>>,
    /// Refuse hopeless imports natively.
    preflight: bool,
    /// Import text, Markdown and CSV files in the daemon.
    native: bool,
    /// The one model slot, shared with questions; an import's batches give way to them.
    gate: Arc<Gate>,
}

#[derive(Deserialize)]
#[serde(tag = "event", rename_all = "snake_case")]
enum Event {
    Validated {
        files: Vec<EvFile>,
    },
    File {
        phase: String,
        index: usize,
        #[serde(default)]
        status: Option<String>,
        #[serde(default)]
        reason: Option<String>,
        #[serde(default)]
        message: Option<String>,
        #[serde(default)]
        chunks: u64,
    },
    Finished {
        status: String,
        #[serde(default)]
        source_id: Option<String>,
    },
    Error {
        #[serde(default)]
        message: Option<String>,
    },
}

#[derive(Deserialize)]
struct EvFile {
    name: String,
    status: String,
    #[serde(default)]
    reason: Option<String>,
    #[serde(default)]
    message: Option<String>,
}

/// Names are shown to people; keep them short and free of control characters.
fn clean(s: &str, max: usize) -> String {
    s.chars()
        .filter(|c| !c.is_control())
        .take(max)
        .collect::<String>()
}

fn valid_path(p: &str) -> bool {
    !p.is_empty()
        && p.len() <= MAX_IMPORT_PATH_BYTES
        && !p.contains('\0')
        && std::path::Path::new(p).is_absolute()
}

impl Imports {
    pub fn new(cfg: &Config, boot: u64, gate: Arc<Gate>) -> Self {
        Self {
            inner: Arc::default(),
            cfg: Arc::new(cfg.clone()),
            boot,
            recovery: Arc::default(),
            preflight: std::env::var("DOCKET_IMPORT_PREFLIGHT").is_ok_and(|v| v == "rust"),
            native: native::enabled(|name| std::env::var(name).ok()),
            gate,
        }
    }

    /// Taken before startup recovery is scheduled, and released when it ends.
    /// Imports accepted in between start once it has been released.
    pub fn hold_for_recovery(&self) -> Option<tokio::sync::OwnedMutexGuard<()>> {
        self.recovery.clone().try_lock_owned().ok()
    }

    pub fn status(&self, id: &str) -> Option<ImportStatus> {
        self.inner
            .lock()
            .ok()?
            .jobs
            .get(id)
            .map(|j| j.status.clone())
    }

    /// Once at daemon start: ask the backend to settle versions a killed import
    /// left PENDING. The backend holds the managed folder's import lock while it
    /// does so, so an import that is actually running (even an orphan of a crashed
    /// daemon) is never touched. Failures only log; nothing here blocks start-up.
    ///
    /// Nothing is launched when the named library provably needs nothing (`docket_knowledge::recovery_needed`): no
    /// migration, no interrupted removal or import. With no named library the daemon cannot look, so it asks.
    pub async fn recover_on_start(&self) {
        // A removal cut short by a crash is finished here first, so it does not need a Python recovery process.
        if let Some(native) =
            crate::library_reads::NativeReads::from_env(self.cfg.data_dir.as_deref())
        {
            native.finish_pending_removals().await;
        }
        if let Some(dir) = self.cfg.data_dir.clone() {
            let check =
                tokio::task::spawn_blocking(move || docket_knowledge::recovery_needed(&dir));
            match check.await {
                Ok(None) => {
                    info!(target: "docketd::import", "startup recovery not needed");
                    return;
                }
                Ok(Some(reason)) => {
                    info!(target: "docketd::import", reason, "startup recovery needed");
                    if matches!(reason, "pending_import" | "stale_copy")
                        && self.settle_natively().await
                    {
                        return;
                    }
                }
                Err(_) => warn!(target: "docketd::import", "startup recovery check failed"),
            }
        }
        let Some((exe, args)) = self.cfg.import_cmd.split_first() else {
            return;
        };
        let mut cmd = Command::new(exe);
        cmd.args(args)
            .arg("--recover-only")
            .new_group()
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .kill_on_drop(true);
        if let Some(d) = &self.cfg.data_dir {
            cmd.env("DOCKET_DATA_DIR", d);
        }
        let Ok(mut child) = cmd.spawn() else {
            warn!(target: "docketd::import", "recovery could not start");
            return;
        };
        if let Some(pid) = child.id() {
            let _ = process::adopt_pid(pid);
        }
        let Some(out) = child.stdout.take() else {
            return;
        };
        let run = async {
            let (mut out, mut line) = (BufReader::new(out), Vec::new());
            while let Ok(read) = read_line(&mut out, &mut line, MAX_EVENT_BYTES).await {
                if read == Line::End {
                    break;
                }
                if let Ok(v) = serde_json::from_slice::<serde_json::Value>(&line) {
                    if v["event"] == "recovery" {
                        info!(target: "docketd::import", status = %v["status"], recovered = %v["recovered"], "startup recovery");
                    }
                }
            }
            let _ = child.wait().await;
        };
        if tokio::time::timeout(Duration::from_secs(120), run)
            .await
            .is_err()
        {
            warn!(target: "docketd::import", "startup recovery timed out");
        }
    }

    /// The repair that needs no index change. `false` leaves it to the Python process, having changed no row.
    async fn settle_natively(&self) -> bool {
        let Some(dir) = self.cfg.data_dir.clone() else {
            return false;
        };
        match tokio::task::spawn_blocking(move || recovery::settle_interrupted(&dir)).await {
            Ok(Recovery::Settled(recovered)) => {
                info!(target: "docketd::import", recovered, "startup recovery, native");
                true
            }
            Ok(Recovery::Busy) => {
                info!(target: "docketd::import", "startup recovery skipped: library busy");
                true
            }
            Ok(Recovery::NeedsPython(reason)) => {
                info!(target: "docketd::import", reason, "startup recovery needs the backend");
                false
            }
            Err(_) => false,
        }
    }

    /// Validate the request shape and start the subprocess.
    pub async fn start(&self, paths: Vec<String>) -> Result<String, StartError> {
        if paths.is_empty()
            || paths.len() > MAX_IMPORT_FILES
            || !paths.iter().all(|p| valid_path(p))
        {
            return Err(StartError::Invalid);
        }
        let id = {
            let mut g = self.inner.lock().map_err(|_| StartError::Spawn)?;
            if g.active.is_some() {
                return Err(StartError::Busy);
            }
            g.next += 1;
            let id = format!("imp_{:08x}_{:04x}", self.boot, g.next);
            g.active = Some(id.clone());
            g.jobs.insert(
                id.clone(),
                Job {
                    status: ImportStatus {
                        import_id: id.clone(),
                        state: ImportState::Validating,
                        files: vec![],
                        source_id: None,
                        message: None,
                        done: 0,
                        total: paths.len() as u64,
                    },
                    pid: None,
                    cancel: false,
                    stop: Arc::default(),
                    token: CancelToken::new(),
                    outcome: None,
                    accepted: vec![],
                },
            );
            g.order.push_back(id.clone());
            while g.order.len() > RETAINED {
                if let Some(old) = g.order.pop_front() {
                    if g.active.as_deref() != Some(&old) {
                        g.jobs.remove(&old);
                    }
                }
            }
            id
        };
        if self.refuse_natively(&id, &paths) {
            return Ok(id);
        }
        if self.recovery.try_lock().is_ok() {
            return match self.spawn(&id, &paths).await {
                Ok(()) => Ok(id),
                Err(e) => {
                    self.fail(&id, "The import could not be started.");
                    Err(e)
                }
            };
        }
        // Accept now (it holds the one import slot) and start after recovery.
        let (this, waiting) = (self.clone(), id.clone());
        tokio::spawn(async move {
            drop(this.recovery.lock().await);
            if this.cancel_requested(&waiting) {
                this.conclude(&waiting, false, None);
            } else if this.spawn(&waiting, &paths).await.is_err() {
                this.fail(&waiting, "The import could not be started.");
            }
        });
        Ok(id)
    }

    /// With `DOCKET_IMPORT_PREFLIGHT=rust`, an import none of whose files can be accepted ends here, without starting
    /// the import process.
    fn refuse_natively(&self, id: &str, paths: &[String]) -> bool {
        if !self.preflight {
            return false;
        }
        let Some(files) = preflight::all_refused(paths) else {
            return false;
        };
        {
            let Ok(mut g) = self.inner.lock() else {
                return false;
            };
            if let Some(job) = g.jobs.get_mut(id) {
                job.status.total = files.len() as u64;
                job.status.done = job.status.total;
                job.status.files = files
                    .into_iter()
                    .map(|mut f| {
                        f.name = clean(&f.name, 200);
                        f
                    })
                    .collect();
                job.outcome = Some(ImportState::Failed);
            }
        }
        self.conclude(id, true, None);
        true
    }

    fn cancel_requested(&self, id: &str) -> bool {
        self.inner
            .lock()
            .ok()
            .and_then(|g| g.jobs.get(id).map(|j| j.cancel))
            .unwrap_or(false)
    }

    /// Import in the daemon when it can, else start the import process.
    async fn spawn(&self, id: &str, paths: &[String]) -> Result<(), StartError> {
        let data_dir = self.cfg.data_dir.as_deref();
        let Some(data_dir) = data_dir.filter(|_| self.native && native::handles(paths)) else {
            return self.spawn_python(id, paths).await;
        };
        let (this, id, paths) = (self.clone(), id.to_string(), paths.to_vec());
        let data_dir = data_dir.to_path_buf();
        tokio::spawn(async move {
            let (worker, job, chosen) = (this.clone(), id.clone(), paths.clone());
            let ran =
                tokio::task::spawn_blocking(move || worker.run_native(&job, &data_dir, &chosen));
            match ran.await {
                Ok(Ok(finished)) => this.conclude(&id, finished, None),
                Ok(Err(reason)) => {
                    info!(target: "docketd::import", reason, "import left to the backend");
                    if this.cancel_requested(&id) {
                        this.conclude(&id, false, None);
                    } else if this.spawn_python(&id, &paths).await.is_err() {
                        this.fail(&id, "The import could not be started.");
                    }
                }
                Err(_) => this.conclude(&id, false, None),
            }
        });
        Ok(())
    }

    /// Runs on a blocking thread. `Ok` says whether a final event was reported.
    fn run_native(
        &self,
        id: &str,
        data_dir: &std::path::Path,
        paths: &[String],
    ) -> Result<bool, &'static str> {
        let vars = std::env::vars_os()
            .filter_map(|(k, v)| Some((k.into_string().ok()?, v.into_string().ok()?)));
        let settings = native::Settings::from_vars(data_dir, vars).map_err(|u| u.0)?;
        let endpoint =
            Endpoint::from_vars(&|name| std::env::var(name).ok().filter(|v| !v.trim().is_empty()))
                .map_err(|_| "inference_settings")?;
        let (stop, token) = self
            .inner
            .lock()
            .ok()
            .and_then(|g| g.jobs.get(id).map(|j| (j.stop.clone(), j.token.clone())))
            .ok_or("job")?;
        let runtime = tokio::runtime::Handle::current();
        let model = settings.embed_model.clone();
        let gate = self.gate.clone();
        let mut embed = |texts: &[String]| embed(&runtime, &gate, &endpoint, &model, texts, &token);
        let mut finished = false;
        let mut emit = |event: serde_json::Value| {
            if let Ok(event) = serde_json::from_value::<Event>(event) {
                finished |= self.apply(id, event);
            }
        };
        match native::run(&settings, paths, &mut embed, &mut emit, &stop) {
            native::Outcome::Done => Ok(finished),
            native::Outcome::Fallback(reason) => Err(reason),
        }
    }

    async fn spawn_python(&self, id: &str, paths: &[String]) -> Result<(), StartError> {
        let manifest = write_manifest(id, paths).map_err(|_| StartError::Spawn)?;
        let Some((exe, args)) = self.cfg.import_cmd.split_first() else {
            return Err(StartError::Spawn);
        };
        let mut cmd = Command::new(exe);
        cmd.args(args)
            .arg("--manifest")
            .arg(&manifest)
            .new_group()
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .kill_on_drop(true);
        if let Some(d) = &self.cfg.data_dir {
            cmd.env("DOCKET_DATA_DIR", d);
        }
        let mut child = cmd.spawn().map_err(|e| {
            warn!(target: "docketd::import", error = %e, "import spawn failed");
            let _ = std::fs::remove_file(&manifest);
            StartError::Spawn
        })?;
        let pid = child.id();
        if let Some(pid) = pid {
            let _ = process::adopt_pid(pid);
        }
        if let Ok(mut g) = self.inner.lock() {
            if let Some(j) = g.jobs.get_mut(id) {
                j.pid = pid;
            }
        }
        // A cancel that arrived before the process existed had nothing to signal.
        if self.cancel_requested(id) {
            signal_group(pid, false);
        }
        let stdout = child.stdout.take();
        let stderr = child.stderr.take();
        let this = self.clone();
        let id = id.to_string();
        tokio::spawn(async move {
            if let Some(err) = stderr {
                tokio::spawn(async move {
                    let (mut r, mut line) = (BufReader::new(err), Vec::new());
                    while let Ok(read) = read_line(&mut r, &mut line, MAX_EVENT_BYTES).await {
                        if read == Line::End {
                            break;
                        }
                        info!(target: "import", "{}", String::from_utf8_lossy(&line));
                    }
                });
            }
            let mut finished = false;
            let mut stalled = false;
            let stall = this.cfg.import_stall;
            if let Some(out) = stdout {
                let mut r = BufReader::new(out);
                let mut buf = Vec::new();
                loop {
                    let read = read_line(&mut r, &mut buf, MAX_EVENT_BYTES);
                    let next = if stall.is_zero() {
                        Ok(read.await)
                    } else {
                        tokio::time::timeout(stall, read).await
                    };
                    match next {
                        Err(_) => {
                            // No event for `stall`: the subprocess is wedged. End its whole process group (parse
                            // workers included); `conclude` below reports it and frees the one import slot.
                            warn!(target: "docketd::import", "import reported nothing for too long; stopping it");
                            stalled = true;
                            this.mark_stalled(&id);
                            signal_group(pid, false);
                            tokio::time::sleep(KILL_AFTER.min(Duration::from_secs(5))).await;
                            signal_group(pid, true);
                            break;
                        }
                        Ok(Ok(Line::End)) | Ok(Err(_)) => break,
                        Ok(Ok(Line::Cut)) => continue,
                        Ok(Ok(Line::Whole)) => {
                            if let Ok(ev) = serde_json::from_slice::<Event>(&buf) {
                                finished |= this.apply(&id, ev);
                            }
                        }
                    }
                }
            }
            let code = child.wait().await.ok().and_then(|s| s.code());
            let finished = finished && !stalled;
            let _ = std::fs::remove_file(&manifest);
            this.conclude(&id, finished, code);
        });
        Ok(())
    }

    /// Say why a wedged import ended; `conclude` keeps a message that is already set.
    fn mark_stalled(&self, id: &str) {
        if let Ok(mut g) = self.inner.lock() {
            if let Some(j) = g.jobs.get_mut(id) {
                if !j.status.state.is_terminal() {
                    j.status.message = Some(
                        "The import stopped responding and was ended. Files already indexed are kept; try again."
                            .into(),
                    );
                }
            }
        }
    }

    fn fail(&self, id: &str, message: &str) {
        if let Ok(mut g) = self.inner.lock() {
            if let Some(j) = g.jobs.get_mut(id) {
                j.status.state = ImportState::Failed;
                j.status.message = Some(message.into());
            }
            if g.active.as_deref() == Some(id) {
                g.active = None;
            }
        }
    }

    /// Apply one event; returns true when it was the final one.
    fn apply(&self, id: &str, ev: Event) -> bool {
        let Ok(mut g) = self.inner.lock() else {
            return false;
        };
        let Some(job) = g.jobs.get_mut(id) else {
            return false;
        };
        match ev {
            Event::Validated { files } => {
                job.status.files = files
                    .into_iter()
                    .map(|f| {
                        let rejected = f.status != "accepted";
                        ImportFile {
                            name: clean(&f.name, 200),
                            state: if rejected {
                                ImportFileState::Rejected
                            } else {
                                ImportFileState::Queued
                            },
                            reason: f.reason.map(|r| clean(&r, 64)),
                            message: f.message.map(|m| clean(&m, 300)),
                            chunks: 0,
                        }
                    })
                    .collect();
                job.accepted = job
                    .status
                    .files
                    .iter()
                    .enumerate()
                    .filter(|(_, f)| f.state == ImportFileState::Queued)
                    .map(|(i, _)| i)
                    .collect();
                job.status.total = job.status.files.len() as u64;
                job.status.done = job.status.total - job.accepted.len() as u64;
                if !job.cancel {
                    job.status.state = ImportState::Ingesting;
                }
                false
            }
            Event::File {
                phase,
                index,
                status,
                reason,
                message,
                chunks,
            } => {
                let Some(&slot) = index.checked_sub(1).and_then(|i| job.accepted.get(i)) else {
                    return false;
                };
                let f = &mut job.status.files[slot];
                if phase == "start" {
                    f.state = ImportFileState::Processing;
                } else {
                    f.state = match status.as_deref() {
                        Some("ingested") => ImportFileState::Ingested,
                        Some("unchanged") => ImportFileState::Unchanged,
                        Some("skipped") => ImportFileState::Skipped,
                        Some("cancelled") => ImportFileState::Cancelled,
                        _ => ImportFileState::Failed,
                    };
                    f.reason = reason.map(|r| clean(&r, 64));
                    f.message = message.map(|m| clean(&m, 300));
                    f.chunks = chunks;
                    job.status.done += 1;
                }
                false
            }
            Event::Finished { status, source_id } => {
                job.status.source_id = source_id.map(|s| clean(&s, 100));
                job.outcome = Some(match status.as_str() {
                    "succeeded" => ImportState::Succeeded,
                    "partial" => ImportState::Partial,
                    "cancelled" => ImportState::Cancelled,
                    _ => ImportState::Failed,
                });
                true
            }
            Event::Error { message } => {
                job.outcome = Some(ImportState::Failed);
                job.status.message = Some(
                    message
                        .map(|m| clean(&m, 300))
                        .unwrap_or_else(|| "The import failed.".into()),
                );
                false
            }
        }
    }

    /// The subprocess ended. If it never sent a final event, say what happened.
    fn conclude(&self, id: &str, finished: bool, code: Option<i32>) {
        let Ok(mut g) = self.inner.lock() else { return };
        if let Some(job) = g.jobs.get_mut(id) {
            // Publish terminal status in the same critical section that frees
            // the active slot, after the child released its writer lock.
            if let Some(outcome) = job.outcome.take() {
                job.status.state = outcome;
            }
            if !finished {
                if job.cancel {
                    job.status.state = ImportState::Cancelled;
                } else if !job.status.state.is_terminal() {
                    job.status.state = ImportState::Failed;
                    if job.status.message.is_none() {
                        job.status.message = Some(
                            "The import stopped unexpectedly. Files already indexed are kept; try again."
                                .into(),
                        );
                    }
                }
            }
            if job.status.state.is_terminal() {
                let cancelled = job.cancel || job.status.state == ImportState::Cancelled;
                settle_unfinished(&mut job.status, cancelled);
            }
            job.pid = None;
            info!(target: "docketd::import", state = ?job.status.state, ?code, "import finished");
        }
        if g.active.as_deref() == Some(id) {
            g.active = None;
        }
    }

    pub fn cancel(&self, id: &str) -> CancelOutcome {
        let pid = {
            let Ok(mut g) = self.inner.lock() else {
                return CancelOutcome::NotFound;
            };
            let Some(job) = g.jobs.get_mut(id) else {
                return CancelOutcome::NotFound;
            };
            if job.status.state.is_terminal() {
                return CancelOutcome::Already(job.status.state);
            }
            if job.status.state == ImportState::Cancelling {
                return CancelOutcome::Already(ImportState::Cancelling);
            }
            job.cancel = true;
            job.stop.store(true, Ordering::SeqCst);
            job.token.cancel(docket_proto::task::CancelSource::User);
            job.status.state = ImportState::Cancelling;
            job.pid
        };
        signal_group(pid, false);
        let this = self.clone();
        let id = id.to_string();
        tokio::spawn(async move {
            tokio::time::sleep(KILL_AFTER).await;
            let pid = this
                .inner
                .lock()
                .ok()
                .and_then(|g| g.jobs.get(&id).and_then(|j| j.pid));
            signal_group(pid, true);
        });
        CancelOutcome::Accepted
    }

    /// Daemon shutdown: ask a running import to stop, give it `grace`, then kill
    /// its whole process group (parse workers included). The next import
    /// settles anything left half-done.
    pub async fn shutdown(&self, grace: Duration) {
        self.cancel_all();
        let t0 = std::time::Instant::now();
        loop {
            let (active, pid) = {
                let Ok(g) = self.inner.lock() else { return };
                let pid = g
                    .active
                    .as_ref()
                    .and_then(|id| g.jobs.get(id))
                    .and_then(|j| j.pid);
                (g.active.is_some(), pid)
            };
            if !active {
                return;
            }
            if t0.elapsed() >= grace {
                signal_group(pid, true);
                return;
            }
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
    }

    /// Stop whatever is running (daemon shutdown).
    pub fn cancel_all(&self) {
        let ids: Vec<String> = self
            .inner
            .lock()
            .map(|g| g.active.iter().cloned().collect())
            .unwrap_or_default();
        for id in ids {
            let _ = self.cancel(&id);
        }
    }
}

const NO_ANSWER: &str =
    "The embedding model did not answer. Check that Ollama is running, then retry.";
const NOT_INSTALLED: &str =
    "The embedding model is not installed in the model server. Pull it, then retry.";
const REFUSED: &str =
    "The model server refused the embedding request. Check the embedding model setting.";

/// What one attempt came to; only `Transient` is worth another.
#[derive(Debug, PartialEq)]
enum Attempt {
    Vectors(Vec<Vec<f32>>),
    Transient,
    Permanent(&'static str),
}

fn classify(raw: &[u8], count: usize) -> Attempt {
    match inference::http_status(raw) {
        // A 200 that cannot be read may have been cut off.
        Some(200) => Embedder::vectors(raw, count).map_or(Attempt::Transient, Attempt::Vectors),
        Some(404) => Attempt::Permanent(NOT_INSTALLED),
        Some(408 | 429 | 500..) | None => Attempt::Transient,
        Some(_) => Attempt::Permanent(REFUSED),
    }
}

/// `embed_texts`: a request that may yet succeed is tried three times. It waits its turn behind questions, and a
/// cancelled import drops the connection at once.
fn embed(
    runtime: &tokio::runtime::Handle,
    gate: &Arc<Gate>,
    endpoint: &Endpoint,
    model: &str,
    texts: &[String],
    cancel: &CancelToken,
) -> Result<Vec<Vec<f32>>, String> {
    const CANCELLED: &str = "The import was cancelled.";
    let body = serde_json::json!({
        "model": model, "input": texts, "keep_alive": inference::embed_keep_alive(),
    })
    .to_string();
    runtime.block_on(async {
        for attempt in 0..3u32 {
            if attempt > 0 {
                tokio::select! {
                    _ = cancel.cancelled() => return Err(CANCELLED.into()),
                    _ = tokio::time::sleep(Duration::from_millis(500 << (attempt - 1))) => {}
                }
            }
            if endpoint.unavailable() {
                break;
            }
            let Some(_turn) = gate.acquire(true, cancel).await else {
                return Err(CANCELLED.into());
            };
            let reply = tokio::select! {
                _ = cancel.cancelled() => return Err(CANCELLED.into()),
                reply = tokio::time::timeout(EMBED_TIMEOUT, endpoint.post("/api/embed", &body, 64 << 20)) => reply,
            };
            match reply {
                Ok(Ok(raw)) => match classify(&raw, texts.len()) {
                    Attempt::Vectors(found) => return Ok(found),
                    Attempt::Permanent(why) => return Err(why.into()),
                    Attempt::Transient => {}
                },
                Ok(Err(fault)) if !fault.transient() => return Err(fault.reason().into()),
                Ok(Err(_)) | Err(_) => {}
            }
        }
        Err(NO_ANSWER.into())
    })
}

/// Files still waiting or running when an import ends were not imported.
fn settle_unfinished(status: &mut ImportStatus, cancelled: bool) {
    for f in &mut status.files {
        if matches!(
            f.state,
            ImportFileState::Queued | ImportFileState::Processing
        ) {
            f.state = ImportFileState::Cancelled;
            f.reason = Some(
                if cancelled {
                    "cancelled"
                } else {
                    "not_confirmed"
                }
                .into(),
            );
            f.message = Some(
                if cancelled {
                    "Not imported: the import was cancelled."
                } else {
                    "Not confirmed: the import stopped before this file was reported. Check the Library, or import it again."
                }
                .into(),
            );
            status.done += 1;
        }
    }
}

fn signal_group(pid: Option<u32>, force: bool) {
    if let Some(pid) = pid.filter(|p| *p > 1) {
        if force {
            process::kill_group(pid);
        } else {
            process::terminate_group(pid);
        }
    }
}

/// A private (0600) manifest in the temp directory; removed when the import ends.
fn write_manifest(id: &str, paths: &[String]) -> std::io::Result<PathBuf> {
    use std::io::Write;
    static SEQ: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let seq = SEQ.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let file = std::env::temp_dir().join(format!(
        "docketd-{id}-{}-{seq}-{nanos:x}.json",
        std::process::id()
    ));
    let mut f = docket_platform::fsx::mode(
        std::fs::OpenOptions::new().write(true).create_new(true),
        0o600,
    )
    .open(&file)?;
    f.write_all(serde_json::json!({ "paths": paths }).to_string().as_bytes())?;
    Ok(file)
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    fn endpoint(addr: std::net::SocketAddr) -> Endpoint {
        let addr = addr.to_string();
        Endpoint::from_vars(&|name| (name == "DOCKET_QUERY_MODEL_ADDR").then(|| addr.clone()))
            .unwrap()
    }

    /// Counts the requests and answers each with `status`; `None` never answers.
    async fn server(status: Option<&'static str>) -> (Endpoint, Arc<Mutex<u32>>) {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let asked: Arc<Mutex<u32>> = Arc::default();
        let count = asked.clone();
        tokio::spawn(async move {
            let mut held = Vec::new();
            while let Ok((mut stream, _)) = listener.accept().await {
                let mut request = [0; 4096];
                let _ = stream.read(&mut request).await;
                *count.lock().unwrap() += 1;
                match status {
                    Some(status) => {
                        let reply = format!("HTTP/1.1 {status}\r\nContent-Length: 0\r\n\r\n");
                        let _ = stream.write_all(reply.as_bytes()).await;
                        // Closing with part of the request unread resets the connection on Windows before the
                        // answer is read: close this side only and read the rest.
                        tokio::spawn(async move {
                            let _ = stream.shutdown().await;
                            let mut rest = [0; 4096];
                            while stream.read(&mut rest).await.is_ok_and(|n| n > 0) {}
                        });
                    }
                    None => held.push(stream),
                }
            }
        });
        (endpoint(addr), asked)
    }

    async fn ask(
        endpoint: Endpoint,
        gate: Arc<Gate>,
        cancel: CancelToken,
    ) -> Result<Vec<Vec<f32>>, String> {
        let runtime = tokio::runtime::Handle::current();
        tokio::task::spawn_blocking(move || {
            embed(&runtime, &gate, &endpoint, "m", &["text".into()], &cancel)
        })
        .await
        .unwrap()
    }

    #[tokio::test]
    async fn a_failure_that_cannot_change_is_not_repeated() {
        for (status, attempts, reason) in [
            ("404 Not Found", 1, NOT_INSTALLED),
            ("400 Bad Request", 1, REFUSED),
            ("503 Busy", 3, NO_ANSWER),
        ] {
            let (endpoint, asked) = server(Some(status)).await;
            let got = ask(endpoint, Arc::default(), CancelToken::new()).await;
            assert_eq!(got.unwrap_err(), reason);
            assert_eq!(*asked.lock().unwrap(), attempts, "{status}");
        }
    }

    #[tokio::test]
    async fn an_import_waits_behind_a_question_and_cancel_drops_its_request() {
        let (endpoint, asked) = server(None).await;
        let gate: Arc<Gate> = Arc::default();
        let question = gate.acquire(false, &CancelToken::new()).await.unwrap();
        let cancel = CancelToken::new();
        let import = tokio::spawn(ask(endpoint, gate.clone(), cancel.clone()));
        tokio::time::sleep(Duration::from_millis(200)).await;
        assert_eq!(
            *asked.lock().unwrap(),
            0,
            "nothing is sent while a question generates"
        );
        drop(question);
        tokio::time::sleep(Duration::from_millis(200)).await;
        assert_eq!(*asked.lock().unwrap(), 1);
        cancel.cancel(docket_proto::task::CancelSource::User);
        let ended = tokio::time::timeout(Duration::from_secs(5), import).await;
        assert!(ended.expect("the request is dropped").unwrap().is_err());
    }

    #[tokio::test]
    async fn a_server_that_refuses_connections_is_left_alone_for_a_moment() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = listener.local_addr().unwrap();
        drop(listener);
        let endpoint = endpoint(addr);
        for _ in 0..3 {
            assert!(!endpoint.unavailable());
            assert!(endpoint.post("/api/embed", "{}", 1024).await.is_err());
        }
        assert!(endpoint.unavailable());
    }
}
