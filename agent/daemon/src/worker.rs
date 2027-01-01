//! Supervision of the Python worker process.
//!
//! One task owns the child. Callers send it `Call`s over a channel, so at most
//! one request is on the wire at a time. It restarts a dead or hung worker
//! with exponential backoff, pings it while idle, and shuts it down cleanly.
//!
//! With `WorkerLifecycle::OnDemand` no process runs until a call needs one:
//! the daemon then reports `standby` (state `up`, so clients keep asking), a
//! poll (`CallOpts::from_write`) or the idle ping never starts or keeps one,
//! and it is stopped after the idle period, between calls only.
//! A policy/approval layer can later wrap `WorkerHandle::call`: every tool
//! invocation already goes through this one function.

use crate::config::{Config, WorkerLifecycle};
use crate::lines::{read_line, Line};
use docket_platform::process::{self, NewGroup};
use docket_proto::api::{WorkerInfo, WorkerState, WorkerStatus};
use docket_proto::rpc::{self, Incoming, Request, RpcError};
use docket_proto::task::{CancelSource, WorkerExit};
use serde_json::{json, Value};
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::io::{AsyncWriteExt, BufReader};
use tokio::process::{Child, ChildStdin, Command};
use tokio::sync::{mpsc, oneshot, watch};
use tokio::time::{timeout_at, Instant};
use tracing::{debug, info, warn};

/// Cooperative cancel flag for one call. The first `cancel` wins and records
/// who asked. Cancelling never touches the worker by itself: the supervisor
/// observes the token while it owns the call.
/// The longest protocol line and log line a worker may send.
const MAX_REPLY_BYTES: usize = 32 << 20;
const MAX_LOG_BYTES: usize = 16 << 10;

#[derive(Clone)]
pub struct CancelToken(Arc<watch::Sender<Option<CancelSource>>>);

impl Default for CancelToken {
    fn default() -> Self {
        Self::new()
    }
}

impl CancelToken {
    pub fn new() -> Self {
        Self(Arc::new(watch::channel(None).0))
    }

    /// True if this call set the source (it was not already cancelled).
    pub fn cancel(&self, by: CancelSource) -> bool {
        self.0.send_if_modified(|v| {
            if v.is_none() {
                *v = Some(by);
                true
            } else {
                false
            }
        })
    }

    pub fn source(&self) -> Option<CancelSource> {
        *self.0.borrow()
    }

    pub fn is_cancelled(&self) -> bool {
        self.source().is_some()
    }

    pub async fn cancelled(&self) -> CancelSource {
        let mut rx = self.0.subscribe();
        loop {
            if let Some(s) = *rx.borrow_and_update() {
                return s;
            }
            if rx.changed().await.is_err() {
                std::future::pending::<()>().await;
            }
        }
    }
}

/// One progress notification from the worker, tagged with the generation of
/// the worker process that sent it (1 for the first process, +1 per launch).
#[derive(Debug, Clone)]
pub struct Progress {
    pub generation: u64,
    pub params: Value,
}

/// Per-call options. `task` only labels log lines (never user content).
#[derive(Default)]
pub struct CallOpts {
    pub timeout: Duration,
    /// Absolute submission deadline, including channel admission and worker startup.
    pub deadline: Option<Instant>,
    /// Background upkeep nobody is waiting on (the health refresh): `timeout` counts from the write, not from submission, so the
    /// caller holds at most one such call in the queue. Never set for a request a person is waiting on. Such a call never
    /// starts an on-demand worker and does not keep one running.
    pub from_write: bool,
    /// Set by the supervisor when the request is about to be written. A caller whose deadline passes after that waits for the
    /// supervisor's own answer (bounded by the same deadline), so the worker's state is settled before anyone acts on the timeout.
    pub(crate) dispatched: Arc<AtomicBool>,
    pub progress: Option<mpsc::UnboundedSender<Progress>>,
    pub cancel: Option<CancelToken>,
    pub task: Option<String>,
    /// A timeout is reported to the caller but does NOT discard the worker.
    /// Only for advisory calls (`health`): a slow refresh is not proof of a
    /// hung worker. Real hang detection stays with the idle `ping` and with
    /// the ask timeout; crash/EOF handling is unchanged.
    pub soft_timeout: bool,
}

impl CallOpts {
    pub fn timeout(timeout: Duration) -> Self {
        Self {
            timeout,
            ..Self::default()
        }
    }

    /// Like [`CallOpts::timeout`], but a timeout leaves the worker running.
    pub fn soft(timeout: Duration) -> Self {
        Self {
            timeout,
            soft_timeout: true,
            ..Self::default()
        }
    }
}

#[derive(Debug)]
pub enum CallError {
    /// No worker could be started (or one is in restart backoff).
    Unavailable(String),
    Timeout,
    /// The worker exited or closed its output mid-call.
    Crashed,
    /// The worker answered with a JSON-RPC error.
    Rpc(RpcError),
    /// The call was cancelled. `worker` says how its process ended, or is
    /// `None` when the worker never received the request.
    Cancelled {
        by: CancelSource,
        worker: Option<WorkerExit>,
    },
}

struct Call {
    method: String,
    params: Value,
    opts: CallOpts,
    reply: oneshot::Sender<Result<Value, CallError>>,
}

/// The optional methods of the worker shipped with this daemon (`FEATURES` in `interfaces/worker.py`, held equal by a
/// test). On demand they are advertised before the first start, so that a client can make the call that starts it; the
/// worker's own list replaces them once it has run.
const BUNDLED_FEATURES: [&str; 10] = [
    "health.v1",
    "sources.counts.v1",
    "ask.meta.v1",
    "evidence.v1",
    "documents.v1",
    "documents.search.v1",
    "scope.documents.v1",
    "documents.remove.v1",
    "documents.analyze.v1",
    "config.v1",
];

/// Consecutive failed starts or crashes after which an on-demand worker is reported down instead of standing by. A later
/// call still tries again (no sooner than the backoff allows); one success resets the count.
const BROKEN_AFTER: u32 = 3;

/// What the supervisor knows about the worker process beyond `WorkerInfo`.
/// Read by `/v1/status`; never contains messages, only closed codes.
#[derive(Debug, Clone, Default)]
pub struct WorkerMeta {
    /// `features` of the worker's last start-up `ping` (empty for an old
    /// worker). Kept while the worker is down so the capability does not flap.
    pub features: Vec<String>,
    /// Generation of the current (or last) worker process; 0 before launch.
    pub generation: u64,
    /// Unexpected failures: crash, hung call, failed start. Not user cancels.
    pub crashes: u64,
    pub last_error_code: Option<&'static str>,
    /// Epoch ms when the worker entered its current state.
    pub since_ms: u64,
    /// Epoch ms of the last successful exchange of any kind.
    pub last_ok_ms: Option<u64>,
}

fn now_ms() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

#[derive(Clone)]
pub struct WorkerHandle {
    tx: mpsc::Sender<Call>,
    info: Arc<Mutex<WorkerInfo>>,
    meta: Arc<Mutex<WorkerMeta>>,
    on_demand: bool,
}

impl WorkerHandle {
    /// Start the supervisor task. It stops when `shutdown` flips to true.
    pub fn spawn(
        cfg: &Config,
        shutdown: watch::Receiver<bool>,
    ) -> (Self, tokio::task::JoinHandle<()>) {
        let (tx, rx) = mpsc::channel(8);
        let on_demand = cfg.worker_lifecycle.on_demand();
        let info = Arc::new(Mutex::new(WorkerInfo {
            state: if on_demand {
                WorkerState::Up
            } else {
                WorkerState::Down
            },
            restarts: 0,
            model: String::new(),
            chunks: None,
            standby: on_demand,
        }));
        let meta = Arc::new(Mutex::new(WorkerMeta {
            since_ms: now_ms(),
            features: if on_demand {
                BUNDLED_FEATURES.map(String::from).to_vec()
            } else {
                Vec::new()
            },
            ..WorkerMeta::default()
        }));
        let sup = Supervisor {
            cfg: cfg.clone(),
            info: info.clone(),
            meta: meta.clone(),
            child: None,
            generation: 0,
            next_id: 1,
            failures: 0,
            retry_at: Instant::now(),
            starts: 0,
            planned_stops: 0,
            last_used: Instant::now(),
            shutdown: shutdown.clone(),
        };
        let task = tokio::spawn(sup.run(rx, shutdown));
        (
            Self {
                tx,
                info,
                meta,
                on_demand,
            },
            task,
        )
    }

    #[cfg(test)]
    pub(crate) fn scripted(
        result: Value,
        delay: Duration,
    ) -> (Self, Arc<std::sync::atomic::AtomicUsize>) {
        let (tx, mut rx) = mpsc::channel::<Call>(8);
        let calls = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let count = calls.clone();
        tokio::spawn(async move {
            while let Some(call) = rx.recv().await {
                count.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                if let Some(progress) = &call.opts.progress {
                    let _ = progress.send(Progress {
                        generation: 1,
                        params: json!({"text": "SYNTHETIC-UNCHECKED-DRAFT"}),
                    });
                }
                tokio::time::sleep(delay).await;
                let _ = call.reply.send(Ok(result.clone()));
            }
        });
        (
            Self {
                tx,
                info: Arc::new(Mutex::new(WorkerInfo {
                    state: WorkerState::Up,
                    restarts: 0,
                    model: "scripted".into(),
                    chunks: Some(1),
                    standby: false,
                })),
                meta: Arc::new(Mutex::new(WorkerMeta::default())),
                on_demand: false,
            },
            calls,
        )
    }

    pub fn info(&self) -> WorkerInfo {
        self.info.lock().map(|g| g.clone()).unwrap_or(WorkerInfo {
            state: WorkerState::Down,
            restarts: 0,
            model: String::new(),
            chunks: None,
            standby: false,
        })
    }

    pub fn on_demand(&self) -> bool {
        self.on_demand
    }

    /// Start an on-demand worker ahead of a call whose own time limit is too short to include a start. Does nothing when
    /// the worker already runs, or under `Always`. `limit` bounds only the wait.
    pub async fn wake(&self, limit: Duration) -> Result<(), CallError> {
        let info = self.info();
        if !self.on_demand || (info.state == WorkerState::Up && !info.standby) {
            return Ok(());
        }
        self.call("ping", Value::Null, CallOpts::soft(limit))
            .await
            .map(drop)
    }

    pub fn meta(&self) -> WorkerMeta {
        self.meta.lock().map(|g| g.clone()).unwrap_or_default()
    }

    pub async fn call(
        &self,
        method: &str,
        params: Value,
        mut opts: CallOpts,
    ) -> Result<Value, CallError> {
        if opts.from_write {
            let (reply, rx) = oneshot::channel();
            let shut = || CallError::Unavailable("service is shutting down".into());
            self.tx
                .send(Call {
                    method: method.into(),
                    params,
                    opts,
                    reply,
                })
                .await
                .map_err(|_| shut())?;
            return rx.await.unwrap_or_else(|_| Err(shut()));
        }
        let deadline = opts
            .deadline
            .unwrap_or_else(|| Instant::now() + opts.timeout);
        opts.deadline = Some(deadline);
        if Instant::now() >= deadline {
            return Err(CallError::Timeout);
        }
        let cancel = opts.cancel.clone();
        let abandon = opts.cancel.clone().filter(|_| self.on_demand);
        let dispatched = opts.dispatched.clone();
        let (reply, mut rx) = oneshot::channel();
        let call = Call {
            method: method.into(),
            params,
            opts,
            reply,
        };
        tokio::select! {
            biased;
            by = async { match cancel { Some(c) => c.cancelled().await, None => std::future::pending().await } } =>
                return Err(CallError::Cancelled { by, worker: None }),
            sent = timeout_at(deadline, self.tx.send(call)) => {
                sent.map_err(|_| CallError::Timeout)?
                    .map_err(|_| CallError::Unavailable("service is shutting down".into()))?;
            }
        }
        // On demand, a call may be waiting for a start: a cancel before the request is written ends the wait at once.
        let abandoned = async {
            if let Some(c) = abandon {
                let by = c.cancelled().await;
                if !dispatched.load(Ordering::SeqCst) {
                    return by;
                }
            }
            std::future::pending().await
        };
        let reply = async {
            match timeout_at(deadline, &mut rx).await {
                Ok(answer) => Ok(answer),
                Err(_) if dispatched.load(Ordering::SeqCst) => Ok((&mut rx).await),
                Err(_) => Err(CallError::Timeout),
            }
        };
        let answer = tokio::select! {
            biased;
            answer = reply => answer?,
            by = abandoned => return Err(CallError::Cancelled { by, worker: None }),
        };
        answer.unwrap_or(Err(CallError::Unavailable(
            "service is shutting down".into(),
        )))
    }
}

struct Running {
    pid: Option<u32>,
    child: Child,
    stdin: ChildStdin,
    lines: mpsc::Receiver<String>,
}

struct Supervisor {
    cfg: Config,
    info: Arc<Mutex<WorkerInfo>>,
    meta: Arc<Mutex<WorkerMeta>>,
    child: Option<Running>,
    /// Generation of the current worker process; 0 before the first launch.
    generation: u64,
    next_id: u64,
    failures: u32,
    retry_at: Instant,
    starts: u64,
    /// On-demand stops and cancels, so that the launches that follow them are not reported as restarts.
    planned_stops: u64,
    /// When the last call that was not a poll ended; the idle period counts from here.
    last_used: Instant,
    shutdown: watch::Receiver<bool>,
}

/// Resolves once the daemon is stopping.
async fn stopping(mut shutdown: watch::Receiver<bool>) {
    let _ = shutdown.wait_for(|stop| *stop).await;
}

impl Supervisor {
    fn set_state(&self, state: WorkerState) {
        self.set_info(state, false);
    }

    /// On demand with no process: nothing is wrong, the next call starts one.
    fn stand_by(&self) {
        self.set_info(WorkerState::Up, true);
    }

    fn set_info(&self, state: WorkerState, standby: bool) {
        let changed = match self.info.lock() {
            Ok(mut i) => {
                let changed = i.state != state || i.standby != standby;
                i.state = state;
                i.standby = standby;
                changed
            }
            Err(_) => false,
        };
        if changed {
            if let Ok(mut m) = self.meta.lock() {
                m.since_ms = now_ms();
            }
        }
    }

    fn note_ok(&self) {
        if let Ok(mut m) = self.meta.lock() {
            m.last_ok_ms = Some(now_ms());
        }
    }

    fn note_failure(&self, code: &'static str) {
        if let Ok(mut m) = self.meta.lock() {
            m.crashes += 1;
            m.last_error_code = Some(code);
        }
    }

    async fn run(mut self, mut rx: mpsc::Receiver<Call>, mut shutdown: watch::Receiver<bool>) {
        let mut tick = tokio::time::interval(self.cfg.ping_interval);
        tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
        // Start eagerly so the first question does not pay for Python start-up (not on demand).
        self.maintain().await;
        loop {
            let idle_at = match self.cfg.worker_lifecycle {
                WorkerLifecycle::OnDemand { idle } if self.child.is_some() && !idle.is_zero() => {
                    self.last_used.checked_add(idle)
                }
                _ => None,
            };
            tokio::select! {
                biased;
                _ = shutdown.changed() => break,
                call = rx.recv() => match call {
                    Some(c) => self.handle(c).await,
                    None => break,
                },
                // Between calls only, and after any call already queued.
                _ = tokio::time::sleep_until(idle_at.unwrap_or_else(Instant::now)), if idle_at.is_some() => {
                    self.idle_stop().await;
                }
                _ = tick.tick() => self.maintain().await,
            }
        }
        self.stop_child().await;
        self.set_state(WorkerState::Down);
    }

    async fn idle_stop(&mut self) {
        info!(target: "docketd::worker", generation = self.generation, "idle worker stopped");
        self.stop_child().await;
        self.planned_stops += 1;
        self.stand_by();
    }

    /// Idle upkeep: (re)start when due, otherwise ping. On demand nothing is started here; after a failure the worker
    /// stands by again once the backoff has passed, unless it keeps failing.
    async fn maintain(&mut self) {
        if self.child.is_none() {
            if self.cfg.worker_lifecycle.on_demand() {
                if Instant::now() >= self.retry_at && self.failures < BROKEN_AFTER {
                    self.stand_by();
                }
            } else if Instant::now() >= self.retry_at {
                let _ = self.ensure_started().await;
            }
            return;
        }
        let t = self.cfg.call_timeout;
        if let Err(e) = self
            .exchange("ping", Value::Null, CallOpts::timeout(t))
            .await
        {
            warn!(target: "docketd::worker", error = ?e_kind(&e), "idle ping failed");
        }
    }

    async fn handle(&mut self, mut call: Call) {
        // Cancelled while still queued behind another call: the worker never
        // saw the request, so there is nothing to terminate.
        if let Some(by) = call.opts.cancel.as_ref().and_then(CancelToken::source) {
            let _ = call
                .reply
                .send(Err(CallError::Cancelled { by, worker: None }));
            return;
        }
        let deadline = (!call.opts.from_write).then(|| {
            call.opts
                .deadline
                .unwrap_or_else(|| Instant::now() + call.opts.timeout)
        });
        let expired = |reply: &oneshot::Sender<Result<Value, CallError>>| {
            reply.is_closed() || deadline.is_some_and(|d| Instant::now() >= d)
        };
        if expired(&call.reply) {
            let _ = call.reply.send(Err(CallError::Timeout));
            return;
        }
        let poll = call.opts.from_write;
        if poll && self.child.is_none() && self.cfg.worker_lifecycle.on_demand() {
            let _ = call.reply.send(Err(CallError::Unavailable(
                "the worker is not running".into(),
            )));
            return;
        }
        // Startup keeps its own limit: a short-lived caller (a health check) must not kill a worker that is still starting. That
        // caller has already been answered by its own deadline, and its expired request is never written.
        let on_demand = self.cfg.worker_lifecycle.on_demand();
        let started = {
            let start = self.ensure_started();
            tokio::pin!(start);
            tokio::select! {
                biased;
                started = &mut start => started,
                // The caller gave up (deadline or cancel) while the worker starts. Its progress channel is dropped now, so
                // that its task can finish and free the question slot; the start goes on for the next caller.
                _ = call.reply.closed(), if on_demand => {
                    call.opts.progress = None;
                    start.await
                }
            }
        };
        let cancelled = call.opts.cancel.as_ref().and_then(CancelToken::source);
        let result = match started {
            Ok(()) if expired(&call.reply) => Err(CallError::Timeout),
            Ok(()) if cancelled.is_some() => Err(CallError::Cancelled {
                by: cancelled.unwrap_or(CancelSource::User),
                worker: None,
            }),
            Ok(()) => {
                call.opts.dispatched.store(true, Ordering::SeqCst);
                self.exchange(&call.method, call.params, call.opts).await
            }
            Err(e) => Err(e),
        };
        let cancelled_by = match &result {
            Err(CallError::Cancelled { by, .. }) => Some(*by),
            _ => None,
        };
        if !poll {
            self.last_used = Instant::now();
        }
        let _ = call.reply.send(result);
        if self.cfg.worker_lifecycle.on_demand() {
            // A cancel that ended the process: the next call starts another.
            if cancelled_by.is_some() && self.child.is_none() {
                self.planned_stops += 1;
                self.stand_by();
            }
            return;
        }
        // A user cancel is not a failure: bring the worker back immediately,
        // with no backoff. Not during shutdown.
        if cancelled_by.is_some_and(|b| b != CancelSource::Shutdown) && self.child.is_none() {
            let _ = self.ensure_started().await;
        }
    }

    fn schedule_backoff(&mut self) {
        self.failures = self.failures.saturating_add(1);
        let factor = 1u32 << (self.failures - 1).min(16);
        let delay = (self.cfg.backoff_base * factor).min(self.cfg.backoff_max);
        self.retry_at = Instant::now() + delay;
        debug!(target: "docketd::worker", delay_ms = delay.as_millis() as u64, "restart backoff");
    }

    async fn ensure_started(&mut self) -> Result<(), CallError> {
        if self.child.is_some() {
            return Ok(());
        }
        if Instant::now() < self.retry_at {
            return Err(CallError::Unavailable(
                "worker is restarting; try again shortly".into(),
            ));
        }
        self.set_state(WorkerState::Starting);
        let mut cmd = Command::new(&self.cfg.worker_cmd[0]);
        cmd.args(&self.cfg.worker_cmd[1..])
            // Own process group, so a kill reaches anything the worker spawned.
            .new_group()
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .kill_on_drop(true)
            // Libraries in the worker can upload prompts when a developer's shell asks for tracing. Nothing is uploaded.
            .env("LANGSMITH_TRACING", "false")
            .env("LANGCHAIN_TRACING_V2", "false");
        if let Some(d) = &self.cfg.data_dir {
            cmd.env("DOCKET_DATA_DIR", d);
        }
        // The worker's arithmetic seam runs this same binary as `docketd execute` (see `rust_execution`).
        if let Some(exe) = std::env::current_exe()
            .ok()
            .filter(|p| p.file_name().is_some_and(|n| n == "docketd"))
        {
            cmd.env("DOCKET_RUST_EXECUTION_BIN", exe);
        }
        let mut child = match cmd.spawn() {
            Ok(c) => c,
            Err(e) => {
                warn!(target: "docketd::worker", error = %e, "worker spawn failed");
                self.note_failure("spawn_failed");
                self.set_state(WorkerState::Down);
                self.schedule_backoff();
                return Err(CallError::Unavailable("could not start the worker".into()));
            }
        };
        if let Some(pid) = child.id() {
            let _ = process::adopt_pid(pid);
        }
        let (Some(stdin), Some(stdout), Some(stderr)) =
            (child.stdin.take(), child.stdout.take(), child.stderr.take())
        else {
            self.set_state(WorkerState::Down);
            self.schedule_backoff();
            return Err(CallError::Unavailable("worker pipes unavailable".into()));
        };
        let (ltx, lrx) = mpsc::channel(256);
        tokio::spawn(async move {
            let mut r = BufReader::new(stdout);
            let mut buf = Vec::new();
            loop {
                // A worker that sends a longer line has lost the protocol: it is replaced, as after a crash.
                match read_line(&mut r, &mut buf, MAX_REPLY_BYTES).await {
                    Ok(Line::End | Line::Cut) | Err(_) => break,
                    Ok(Line::Whole) => {
                        let s = String::from_utf8_lossy(&buf).into_owned();
                        if ltx.send(s).await.is_err() {
                            break;
                        }
                    }
                }
            }
        });
        tokio::spawn(async move {
            let (mut r, mut line) = (BufReader::new(stderr), Vec::new());
            while let Ok(read) = read_line(&mut r, &mut line, MAX_LOG_BYTES).await {
                if read == Line::End {
                    break;
                }
                info!(target: "worker", "{}", String::from_utf8_lossy(&line));
            }
        });
        self.generation += 1;
        if let Ok(mut m) = self.meta.lock() {
            m.generation = self.generation;
            // On demand the last known list stays, so a request that arrives during a start is not told it is unsupported.
            if !self.cfg.worker_lifecycle.on_demand() {
                m.features.clear();
            }
        }
        self.child = Some(Running {
            pid: child.id(),
            child,
            stdin,
            lines: lrx,
        });
        self.starts += 1;
        info!(target: "docketd::worker", starts = self.starts,
            generation = self.generation, "worker launched");

        let stop = stopping(self.shutdown.clone());
        let ready = tokio::select! {
            biased;
            _ = stop => None,
            ready = self.handshake() => Some(ready),
        };
        match ready {
            Some(ready) => ready,
            // The daemon is stopping: do not wait out a slow start.
            None => {
                self.stop_child().await;
                self.set_state(WorkerState::Down);
                Err(CallError::Unavailable("service is shutting down".into()))
            }
        }
    }

    /// The first exchanges with a freshly launched process.
    async fn handshake(&mut self) -> Result<(), CallError> {
        let startup = self.cfg.startup_timeout;
        match self
            .exchange("ping", Value::Null, CallOpts::timeout(startup))
            .await
        {
            Ok(pong) => {
                // Additive capabilities; an old worker has none.
                let features: Vec<String> = pong
                    .get("features")
                    .and_then(Value::as_array)
                    .map(|a| {
                        a.iter()
                            .filter_map(Value::as_str)
                            .filter(|f| f.len() <= 40)
                            .map(String::from)
                            .collect()
                    })
                    .unwrap_or_default();
                if let Ok(mut m) = self.meta.lock() {
                    m.features = features;
                }
            }
            Err(e) => {
                warn!(target: "docketd::worker", error = ?e_kind(&e), "worker failed its first ping");
                return Err(CallError::Unavailable("worker did not become ready".into()));
            }
        }
        // Best effort: cache model name and index size for /v1/status.
        let t = self.cfg.call_timeout;
        if let Ok(v) = self
            .exchange("status", Value::Null, CallOpts::timeout(t))
            .await
        {
            if let Ok(s) = serde_json::from_value::<WorkerStatus>(v) {
                if let Ok(mut i) = self.info.lock() {
                    i.model = s.model;
                    i.chunks = s.chunks;
                }
            }
        }
        if self.starts > 1 {
            if let Ok(mut i) = self.info.lock() {
                i.restarts = (self.starts - 1).saturating_sub(self.planned_stops);
            }
        }
        Ok(())
    }

    /// One request/response exchange. Any failure other than a clean RPC
    /// error discards the child and schedules a restart. A cancel also
    /// discards the child, but is not a failure: no backoff, no counter.
    async fn exchange(
        &mut self,
        method: &str,
        params: Value,
        opts: CallOpts,
    ) -> Result<Value, CallError> {
        let id = self.next_id;
        self.next_id += 1;
        let line = Request::new(id, method, params).to_line();
        let deadline = opts
            .deadline
            .unwrap_or_else(|| Instant::now() + opts.timeout);
        if Instant::now() >= deadline {
            return Err(CallError::Timeout);
        }
        let generation = self.generation;
        let cancel = opts.cancel.clone();
        let soft = opts.soft_timeout;
        let progress = opts.progress;
        let outcome = {
            let Some(run) = self.child.as_mut() else {
                return Err(CallError::Unavailable("worker is not running".into()));
            };
            // Drop anything left over from before this call.
            while run.lines.try_recv().is_ok() {}
            let work = async {
                let write = async {
                    run.stdin.write_all(line.as_bytes()).await?;
                    run.stdin.flush().await
                };
                match timeout_at(deadline, write).await {
                    Ok(Ok(())) => read_response(run, id, deadline, progress, generation).await,
                    Ok(Err(_)) => Err(CallError::Crashed),
                    Err(_) => Err(CallError::Timeout),
                }
            };
            let cancelled = async {
                match &cancel {
                    Some(c) => c.cancelled().await,
                    None => std::future::pending().await,
                }
            };
            tokio::select! {
                biased;
                by = cancelled => Err(CallError::Cancelled { by, worker: None }),
                r = work => r,
            }
        };
        match outcome {
            Ok(v) => {
                self.failures = 0;
                self.set_state(WorkerState::Up);
                self.note_ok();
                Ok(v)
            }
            Err(CallError::Rpc(e)) => {
                self.failures = 0;
                self.set_state(WorkerState::Up);
                self.note_ok();
                Err(CallError::Rpc(e))
            }
            Err(CallError::Cancelled { by, .. }) => {
                let how = self.terminate(self.cfg.cancel_grace, true).await;
                self.set_state(WorkerState::Down);
                // Not a failure: leave `failures` alone and allow an
                // immediate restart.
                self.retry_at = Instant::now();
                info!(target: "docketd::worker", task = ?opts.task, generation,
                    how = ?how, "worker terminated for a cancelled call");
                Err(CallError::Cancelled {
                    by,
                    worker: Some(how),
                })
            }
            // Advisory call timed out: the worker is neither killed nor counted
            // as crashed. A late reply is dropped by id in the next exchange.
            Err(CallError::Timeout) if soft => {
                debug!(target: "docketd::worker", method, generation,
                    "advisory call timed out; worker kept");
                Err(CallError::Timeout)
            }
            Err(e) => {
                warn!(target: "docketd::worker", method, task = ?opts.task, generation,
                    "worker call failed; restarting worker");
                self.note_failure(match &e {
                    CallError::Timeout => "worker_timeout",
                    CallError::Crashed => "worker_crashed",
                    _ => "worker_unavailable",
                });
                self.stop_child().await;
                self.set_state(WorkerState::Down);
                self.schedule_backoff();
                Err(e)
            }
        }
    }

    async fn stop_child(&mut self) {
        let _ = self.terminate(Duration::from_secs(2), false).await;
    }

    /// End the current worker and everything in its process group, and report
    /// how. `urgent` (a cancel): the worker is busy and will not read stdin,
    /// so ask with SIGTERM, wait `grace`, then SIGKILL the whole group.
    /// Otherwise: close stdin (EOF asks it to exit), wait `grace`, then kill.
    async fn terminate(&mut self, grace: Duration, urgent: bool) -> WorkerExit {
        let Some(mut r) = self.child.take() else {
            return WorkerExit::AlreadyDead;
        };
        let was_dead = matches!(r.child.try_wait(), Ok(Some(_)));
        if !was_dead {
            if urgent {
                signal_group(r.pid, false);
            }
            drop(r.stdin);
        }
        let how = if was_dead {
            WorkerExit::AlreadyDead
        } else if tokio::time::timeout(grace, r.child.wait()).await.is_ok() {
            WorkerExit::Exited
        } else {
            signal_group(r.pid, true);
            let _ = tokio::time::timeout(Duration::from_secs(5), r.child.wait()).await;
            WorkerExit::Killed
        };
        // Sweep stragglers (children the worker started) in the same group.
        signal_group(r.pid, true);
        how
    }
}

/// Signal every process in the worker's process group (the worker is its
/// leader). ESRCH (group already empty) is expected and ignored.
fn signal_group(pid: Option<u32>, force: bool) {
    if let Some(pid) = pid.filter(|p| *p > 1) {
        if force {
            process::kill_group(pid);
        } else {
            process::terminate_group(pid);
        }
    }
}

fn e_kind(e: &CallError) -> &'static str {
    match e {
        CallError::Unavailable(_) => "unavailable",
        CallError::Timeout => "timeout",
        CallError::Crashed => "crashed",
        CallError::Rpc(_) => "rpc",
        CallError::Cancelled { .. } => "cancelled",
    }
}

async fn read_response(
    run: &mut Running,
    id: u64,
    deadline: Instant,
    progress: Option<mpsc::UnboundedSender<Progress>>,
    generation: u64,
) -> Result<Value, CallError> {
    let mut noise = 0u32;
    loop {
        let line = match timeout_at(deadline, run.lines.recv()).await {
            Err(_) => return Err(CallError::Timeout),
            Ok(None) => return Err(CallError::Crashed),
            Ok(Some(l)) => l,
        };
        match rpc::parse_line(&line) {
            Ok(Incoming::Response(r)) => {
                if r.id.as_ref().and_then(Value::as_u64) != Some(id) {
                    // A parse error reply has a null id: the worker rejected
                    // a line it could not read, so this call cannot succeed.
                    if r.id.is_none() {
                        if let Some(e) = r.error {
                            return Err(CallError::Rpc(e));
                        }
                    }
                    continue;
                }
                return match (r.result, r.error) {
                    (_, Some(e)) => Err(CallError::Rpc(e)),
                    (Some(v), None) => Ok(v),
                    (None, None) => Ok(json!(null)),
                };
            }
            Ok(Incoming::Notification { method, params }) => {
                if method == "progress" || method == "delta" {
                    if let Some(tx) = &progress {
                        let _ = tx.send(Progress { generation, params });
                    }
                }
            }
            Err(rpc::Noise::Empty) => {}
            Err(_) => {
                // Never log the content: it is not ours to repeat.
                noise += 1;
                debug!(target: "docketd::worker", len = line.len(), noise, "ignored non-protocol line");
            }
        }
    }
}

#[cfg(test)]
mod bundled_feature_tests {
    #[test]
    fn the_assumed_features_are_the_workers_own() {
        let source = include_str!("../../python/src/docket/interfaces/worker.py");
        let listed = source
            .lines()
            .find_map(|l| l.strip_prefix("FEATURES = "))
            .expect("worker.py lists FEATURES on one line");
        assert_eq!(
            serde_json::from_str::<Vec<String>>(listed).unwrap(),
            super::BUNDLED_FEATURES
        );
    }
}

#[cfg(test)]
mod deadline_tests {
    use super::*;

    fn handle(tx: mpsc::Sender<Call>) -> WorkerHandle {
        WorkerHandle {
            tx,
            info: Arc::new(Mutex::new(WorkerInfo {
                state: WorkerState::Down,
                restarts: 0,
                model: String::new(),
                chunks: None,
                standby: false,
            })),
            meta: Arc::new(Mutex::new(WorkerMeta::default())),
            on_demand: false,
        }
    }

    #[tokio::test]
    async fn an_expired_supervisor_queue_item_starts_no_process() {
        let mut cfg = Config::from_env().unwrap();
        cfg.worker_cmd = vec!["/usr/bin/false".into()];
        let (tx, _rx) = mpsc::channel(1);
        let handle = handle(tx);
        let mut supervisor = Supervisor {
            cfg,
            info: handle.info,
            meta: handle.meta,
            child: None,
            generation: 0,
            next_id: 1,
            failures: 0,
            retry_at: Instant::now(),
            starts: 0,
            planned_stops: 0,
            last_used: Instant::now(),
            shutdown: watch::channel(false).1,
        };
        let (reply, rx) = oneshot::channel();
        supervisor
            .handle(Call {
                method: "query.ask".into(),
                params: Value::Null,
                opts: CallOpts {
                    deadline: Some(Instant::now() - Duration::from_millis(1)),
                    ..CallOpts::default()
                },
                reply,
            })
            .await;
        assert!(matches!(rx.await.unwrap(), Err(CallError::Timeout)));
        assert_eq!(supervisor.starts, 0);
        assert!(supervisor.child.is_none());
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn caller_budget_includes_a_slow_scripted_worker_startup() {
        let dir = tempfile::tempdir().unwrap();
        let worker = dir.path().join("slow.py");
        let requests = dir.path().join("requests");
        std::fs::write(&worker, r#"import sys,time,json
for line in sys.stdin:
    request=json.loads(line)
    with open(sys.argv[1], 'a') as out: out.write(request['method']+'\n')
    if request['method']=='ping': time.sleep(.1)
    print(json.dumps({'jsonrpc':'2.0','id':request['id'],'result':{'pong':True,'protocol':1}}),flush=True)
"#).unwrap();
        let mut cfg = Config::from_env().unwrap();
        cfg.worker_cmd = vec![
            "/usr/bin/python3".into(),
            worker.display().to_string(),
            requests.display().to_string(),
        ];
        cfg.data_dir = Some(dir.path().to_path_buf());
        cfg.startup_timeout = Duration::from_secs(1);
        cfg.call_timeout = Duration::from_millis(300);
        cfg.ping_interval = Duration::from_secs(60);
        let (stop, shutdown) = watch::channel(false);
        let (worker, join) = WorkerHandle::spawn(&cfg, shutdown);
        let result = worker
            .call(
                "query.ask",
                Value::Null,
                CallOpts::timeout(Duration::from_millis(10)),
            )
            .await;
        assert!(matches!(result, Err(CallError::Timeout)), "{result:?}");
        tokio::time::sleep(Duration::from_millis(250)).await;
        stop.send(true).unwrap();
        tokio::time::timeout(Duration::from_secs(2), join)
            .await
            .unwrap()
            .unwrap();
        assert!(!std::fs::read_to_string(requests)
            .unwrap_or_default()
            .contains("query.ask"));
    }

    #[tokio::test]
    async fn reply_wait_counts_toward_the_call_deadline() {
        let (tx, mut rx) = mpsc::channel::<Call>(1);
        tokio::spawn(async move {
            let call = rx.recv().await.unwrap();
            tokio::time::sleep(Duration::from_millis(60)).await;
            let _ = call.reply.send(Ok(json!({"unchecked": true})));
        });
        let result = handle(tx)
            .call(
                "query.ask",
                Value::Null,
                CallOpts::timeout(Duration::from_millis(10)),
            )
            .await;
        assert!(matches!(result, Err(CallError::Timeout)), "{result:?}");
    }

    #[tokio::test]
    async fn congested_channel_cannot_extend_the_call_deadline() {
        let (tx, _rx) = mpsc::channel::<Call>(1);
        let (reply, _) = oneshot::channel();
        tx.send(Call {
            method: "occupied".into(),
            params: Value::Null,
            opts: CallOpts::default(),
            reply,
        })
        .await
        .unwrap();
        let result = tokio::time::timeout(
            Duration::from_millis(80),
            handle(tx).call(
                "query.ask",
                Value::Null,
                CallOpts::timeout(Duration::from_millis(10)),
            ),
        )
        .await;
        assert!(matches!(result, Ok(Err(CallError::Timeout))), "{result:?}");
    }
}
