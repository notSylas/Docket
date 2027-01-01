use std::path::{Path, PathBuf};
use std::time::Duration;

/// When the Python worker runs (`DOCKET_WORKER_LIFECYCLE`).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub enum WorkerLifecycle {
    /// Started with the daemon and kept running.
    #[default]
    Always,
    /// Started by the first call that needs it, never by polling, and stopped after `idle` without such a call
    /// (`DOCKET_WORKER_IDLE_MS`, default 5 minutes; zero: once started it stays).
    OnDemand { idle: Duration },
}

impl WorkerLifecycle {
    fn parse(mode: Option<&str>, idle: Duration) -> Result<Self, String> {
        match mode {
            None | Some("" | "always") => Ok(Self::Always),
            Some("on_demand") => Ok(Self::OnDemand { idle }),
            Some(_) => Err("DOCKET_WORKER_LIFECYCLE must be `always` or `on_demand`".into()),
        }
    }

    pub fn on_demand(self) -> bool {
        matches!(self, Self::OnDemand { .. })
    }
}

/// Everything the daemon needs to run. `from_env` reads the documented
/// variables; tests build it directly.
#[derive(Debug, Clone)]
pub struct Config {
    /// Unix socket path. Default: `$XDG_RUNTIME_DIR/docket/docketd.sock`.
    pub socket: PathBuf,
    /// True when `socket` came from the default location (the private
    /// directory rules then apply to its parent).
    pub socket_is_default: bool,
    /// Worker command and arguments (split on whitespace).
    pub worker_cmd: Vec<String>,
    pub worker_lifecycle: WorkerLifecycle,
    /// Command that imports chosen files (`docket import-run`); `--manifest FILE` is appended.
    pub import_cmd: Vec<String>,
    /// Passed to the worker as `DOCKET_DATA_DIR` when set.
    pub data_dir: Option<PathBuf>,
    /// Limit for one `query.ask`.
    pub ask_timeout: Duration,
    /// Limit for any other worker call.
    pub call_timeout: Duration,
    /// Limit for the worker to answer its first ping after launch.
    pub startup_timeout: Duration,
    /// Idle health-check period.
    pub ping_interval: Duration,
    /// First restart delay; doubles per consecutive failure up to `backoff_max`.
    pub backoff_base: Duration,
    pub backoff_max: Duration,
    /// Serve `/v1/tasks...` and advertise `tasks.v1`. `DOCKET_TASKS=off` hides both.
    pub tasks_enabled: bool,
    /// How long a cancelled worker may take to exit after SIGTERM before the
    /// whole process group is killed.
    pub cancel_grace: Duration,
    /// Events retained per task for `Last-Event-ID` replay.
    pub task_tail: usize,
    /// Pass the worker's opt-in development trace (`diagnostic_trace`) on to clients. Off unless `DOCKET_DIAG_TRACE=1`: when off the
    /// daemon drops any trace a worker sent.
    pub diag_trace: bool,
    /// Finished tasks kept for listing and replay.
    pub retained_tasks: usize,
    /// Tasks allowed to wait behind the running one (`POST /v1/tasks` only).
    pub max_queued: usize,
    /// How often the daemon asks an idle worker for `health`. Zero disables
    /// the refresh (and the `status.v2` capability).
    pub health_interval: Duration,
    /// A health section older than this is reported `stale`.
    pub health_stale: Duration,
    /// Limit for one `health` call. A miss only marks the health sections
    /// stale (`health_timeout`); the worker is NOT replaced for it (real hang
    /// detection is the idle ping and the ask timeout). It is also the longest
    /// a question can wait behind a health call already in flight.
    pub health_timeout: Duration,
    /// Limit for one `evidence.get` read (`POST /v1/evidence/get`). It is a
    /// soft timeout like `health`: a miss answers `timeout` and never kills or
    /// replaces the worker. It bounds how long the DAEMON waits for the reply.
    /// The worker handles one request at a time, so a question that arrives
    /// while a read is still running waits for that read to finish: normally
    /// milliseconds (indexed SQLite reads, no model), and in a pathological
    /// case bounded by SQLite's 15 s busy timeout, not by this value. A read
    /// is refused as `busy` once a question holds the ask slot.
    pub evidence_timeout: Duration,
    /// An import whose subprocess reports nothing for this long is stopped (its process group ended) and reported
    /// failed, so a wedged import can never hold the one import slot forever. A file is reported when it starts and
    /// when it ends; zero disables the watchdog. `DOCKET_IMPORT_STALL_MS`, default 20 minutes.
    pub import_stall: Duration,
}

fn env_ms(name: &str, default: u64) -> Duration {
    Duration::from_millis(
        std::env::var(name)
            .ok()
            .and_then(|v| v.parse().ok())
            .unwrap_or(default),
    )
}

/// Like `env_ms`, but a value that parses and is outside `min..=max` is an
/// error (an unparsable value falls back to the default, as for `env_ms`).
fn env_ms_bounded(name: &str, default: u64, min: u64, max: u64) -> Result<Duration, String> {
    match std::env::var(name).ok().and_then(|v| v.parse::<u64>().ok()) {
        None => Ok(Duration::from_millis(default)),
        Some(v) if (min..=max).contains(&v) => Ok(Duration::from_millis(v)),
        Some(_) => Err(format!("{name} must be between {min} and {max}")),
    }
}

fn env_usize(name: &str, default: usize) -> usize {
    std::env::var(name)
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(default)
}

impl Config {
    /// Variables: `DOCKET_WORKER_CMD` (default `docket worker`),
    /// `DOCKET_WORKER_LIFECYCLE` and `DOCKET_WORKER_IDLE_MS` (see [`WorkerLifecycle`]),
    /// `DOCKET_IMPORT_CMD` (default: the worker command with `worker` replaced by `import-run`),
    /// `DOCKET_DATA_DIR`, `DOCKET_SOCKET` (override), `XDG_RUNTIME_DIR`,
    /// plus millisecond tuning knobs `DOCKET_ASK_TIMEOUT_MS`,
    /// `DOCKET_CALL_TIMEOUT_MS`, `DOCKET_STARTUP_TIMEOUT_MS`,
    /// `DOCKET_PING_INTERVAL_MS`, `DOCKET_BACKOFF_BASE_MS`, `DOCKET_BACKOFF_MAX_MS`,
    /// `DOCKET_CANCEL_GRACE_MS`, and for tasks `DOCKET_TASKS` (`off` hides the
    /// task routes), `DOCKET_TASK_TAIL`, `DOCKET_RETAINED_TASKS`, `DOCKET_MAX_QUEUED_TASKS`, and for
    /// status `DOCKET_HEALTH_INTERVAL_MS` (15000; 0 = off), `DOCKET_HEALTH_STALE_MS`
    /// (3x the interval) and `DOCKET_HEALTH_TIMEOUT_MS` (2000), and for evidence
    /// reads `DOCKET_EVIDENCE_TIMEOUT_MS` (3000; accepted range 100..=60000, a
    /// value outside it is a start-up error). `DOCKET_ISOLATED=1` (tests and development harnesses) refuses to start unless
    /// the data, socket and worker are named explicitly and none of them is the person's installation or library.
    pub fn from_env() -> Result<Self, String> {
        if std::env::var_os("DOCKET_ISOLATED").is_some_and(|v| v == "1") {
            check_isolated(|name| std::env::var(name).ok())?;
        }
        let (socket, socket_is_default) = match std::env::var_os("DOCKET_SOCKET") {
            Some(p) => (PathBuf::from(p), false),
            None => (default_socket_path()?, true),
        };
        let cmd = std::env::var("DOCKET_WORKER_CMD").unwrap_or_else(|_| "docket worker".into());
        let worker_cmd = docket_proto::split_command(&cmd);
        if worker_cmd.is_empty() {
            return Err("DOCKET_WORKER_CMD is empty".into());
        }
        let import_cmd: Vec<String> = match std::env::var("DOCKET_IMPORT_CMD") {
            Ok(c) => docket_proto::split_command(&c),
            Err(_) => {
                let mut c = worker_cmd.clone();
                match c.last_mut() {
                    Some(last) if last == "worker" => *last = "import-run".into(),
                    _ => c.push("import-run".into()),
                }
                c
            }
        };
        let evidence_timeout = env_ms_bounded("DOCKET_EVIDENCE_TIMEOUT_MS", 3_000, 100, 60_000)?;
        let health_interval = env_ms("DOCKET_HEALTH_INTERVAL_MS", 15_000);
        Ok(Self {
            socket,
            socket_is_default,
            worker_cmd,
            worker_lifecycle: WorkerLifecycle::parse(
                std::env::var("DOCKET_WORKER_LIFECYCLE").ok().as_deref(),
                env_ms("DOCKET_WORKER_IDLE_MS", 300_000),
            )?,
            import_cmd,
            data_dir: std::env::var_os("DOCKET_DATA_DIR").map(PathBuf::from),
            ask_timeout: env_ms("DOCKET_ASK_TIMEOUT_MS", 300_000),
            call_timeout: env_ms("DOCKET_CALL_TIMEOUT_MS", 15_000),
            startup_timeout: env_ms("DOCKET_STARTUP_TIMEOUT_MS", 120_000),
            ping_interval: env_ms("DOCKET_PING_INTERVAL_MS", 10_000),
            backoff_base: env_ms("DOCKET_BACKOFF_BASE_MS", 500),
            backoff_max: env_ms("DOCKET_BACKOFF_MAX_MS", 10_000),
            tasks_enabled: !matches!(
                std::env::var("DOCKET_TASKS").ok().as_deref(),
                Some("off" | "0" | "false" | "no")
            ),
            cancel_grace: env_ms("DOCKET_CANCEL_GRACE_MS", 750),
            task_tail: env_usize("DOCKET_TASK_TAIL", 4096),
            diag_trace: docket_proto::api::AskResult::trace_enabled(),
            retained_tasks: env_usize("DOCKET_RETAINED_TASKS", 16),
            max_queued: env_usize("DOCKET_MAX_QUEUED_TASKS", 1),
            health_interval,
            health_stale: env_ms(
                "DOCKET_HEALTH_STALE_MS",
                (health_interval.as_millis() as u64).saturating_mul(3),
            ),
            health_timeout: env_ms("DOCKET_HEALTH_TIMEOUT_MS", 2_000),
            evidence_timeout,
            import_stall: env_ms("DOCKET_IMPORT_STALL_MS", 1_200_000),
        })
    }
}

/// What an isolated run must not reach, under the person's home: the library, the installed builds and the installed CLI.
const INSTALLED: [&str; 6] = [
    "Library/Application Support/Docket",
    "AppData/Local/Docket",
    ".local/share/docket",
    ".local/share/pipx",
    ".local/opt",
    ".local/bin",
];

/// A path in the form containment compares. Windows and macOS file names ignore case, and Windows spells one path
/// with either separator and with or without its `\\?\` prefix.
fn comparable(path: &Path) -> PathBuf {
    if !cfg!(any(windows, target_os = "macos")) {
        return path.to_path_buf();
    }
    let text = path.to_string_lossy().replace('\\', "/").to_lowercase();
    PathBuf::from(text.strip_prefix("//?/").unwrap_or(&text))
}

fn check_isolated(var: impl Fn(&str) -> Option<String>) -> Result<(), String> {
    let refuse = |what: String| Err(format!("isolated run refused: {what}"));
    let home = var(if cfg!(windows) { "USERPROFILE" } else { "HOME" }).map(PathBuf::from);
    let mut named = vec![];
    for name in ["DOCKET_DATA_DIR", "DOCKET_SOCKET", "DOCKET_WORKER_CMD"] {
        match var(name).filter(|v| !v.trim().is_empty()) {
            Some(value) => named.push((name, value)),
            None => return refuse(format!("{name} is not set")),
        }
    }
    named.extend(var("DOCKET_IMPORT_CMD").map(|v| ("DOCKET_IMPORT_CMD", v)));
    for (name, value) in named {
        let words = match name.ends_with("_CMD") {
            true => docket_proto::split_command(&value),
            false => vec![value.clone()],
        };
        if name.ends_with("_CMD")
            && words
                .first()
                .is_some_and(|program| matches!(program.as_str(), "docket" | "docketd"))
        {
            return refuse(format!("{name} would run whatever `docket` is on PATH"));
        }
        for word in &words {
            let installed = home.as_deref().is_some_and(|home| {
                let path = std::fs::canonicalize(word).unwrap_or_else(|_| PathBuf::from(word));
                INSTALLED.iter().any(|dir| {
                    let installed = comparable(&home.join(dir));
                    comparable(&path).starts_with(&installed)
                        || comparable(Path::new(word)).starts_with(&installed)
                })
            });
            if installed {
                return refuse(format!("{name} points into the installed application"));
            }
        }
    }
    Ok(())
}

pub use docket_proto::client::default_socket_path;

#[cfg(test)]
mod lifecycle_tests {
    use super::{Duration, WorkerLifecycle};

    #[test]
    fn the_default_is_always_and_a_misspelling_is_refused() {
        let idle = Duration::from_secs(1);
        for mode in [None, Some(""), Some("always")] {
            assert_eq!(
                WorkerLifecycle::parse(mode, idle),
                Ok(WorkerLifecycle::Always)
            );
        }
        assert_eq!(
            WorkerLifecycle::parse(Some("on_demand"), idle),
            Ok(WorkerLifecycle::OnDemand { idle })
        );
        assert!(WorkerLifecycle::parse(Some("on-demand"), idle).is_err());
    }
}

#[cfg(test)]
mod isolation_tests {
    use super::check_isolated;
    use std::collections::HashMap;

    fn check(changes: &[(&str, Option<&str>)]) -> Result<(), String> {
        let mut env: HashMap<&str, &str> = HashMap::from([
            ("HOME", "/home/someone"),
            ("USERPROFILE", "/home/someone"),
            ("DOCKET_DATA_DIR", "/tmp/t/data"),
            ("DOCKET_SOCKET", "/tmp/t/d.sock"),
            ("DOCKET_WORKER_CMD", "/usr/bin/python3 fake_worker.py"),
        ]);
        for (name, value) in changes {
            match value {
                Some(v) => env.insert(name, v),
                None => env.remove(name),
            };
        }
        check_isolated(|name| env.get(name).map(|v| v.to_string()))
    }

    #[test]
    fn an_explicit_scratch_environment_is_accepted() {
        assert_eq!(check(&[]), Ok(()));
    }

    #[test]
    fn nothing_is_taken_from_a_default() {
        for name in ["DOCKET_DATA_DIR", "DOCKET_SOCKET", "DOCKET_WORKER_CMD"] {
            assert!(check(&[(name, None)]).is_err(), "{name}");
        }
    }

    #[test]
    fn the_installed_application_and_library_are_refused() {
        for (name, value) in [
            ("DOCKET_WORKER_CMD", "docket worker"),
            ("DOCKET_IMPORT_CMD", "docket import-run"),
            (
                "DOCKET_WORKER_CMD",
                "/home/someone/.local/bin/docket worker",
            ),
            (
                "DOCKET_WORKER_CMD",
                "/home/someone/.local/opt/docket/python -m docket worker",
            ),
            ("DOCKET_DATA_DIR", "/home/someone/.local/share/docket"),
        ] {
            assert!(check(&[(name, Some(value))]).is_err(), "{value}");
        }
    }
}
