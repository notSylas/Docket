//! `DOCKET_WORKER_LIFECYCLE=on_demand`: the real daemon on a Unix socket, driving the fake worker.

use docket_proto::api::{StatusResponse, WorkerState};
use docket_proto::client;
use docketd::config::{Config, WorkerLifecycle};
use std::path::PathBuf;
use std::time::{Duration, Instant};
use tempfile::TempDir;
use tokio::sync::oneshot;

const T: Duration = Duration::from_secs(20);
const LONG: Duration = Duration::from_secs(60);

struct Daemon {
    sock: PathBuf,
    dir: TempDir,
    stop: Option<oneshot::Sender<()>>,
    task: Option<tokio::task::JoinHandle<std::io::Result<()>>>,
}

impl Daemon {
    /// Fake worker, frequent pings and health polls, the given idle period.
    async fn start(extra: &[&str], idle: Duration) -> Self {
        let dir = tempfile::tempdir().unwrap();
        let script = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/fake_worker.py");
        let mut cmd = vec![
            "python3".to_string(),
            script.into(),
            "--pidfile".into(),
            dir.path().join("pid").display().to_string(),
            "--startlog".into(),
            dir.path().join("starts").display().to_string(),
        ];
        cmd.extend(extra.iter().map(|s| s.to_string()));
        Self::start_cmd(dir, cmd, idle).await
    }

    async fn start_cmd(dir: TempDir, worker_cmd: Vec<String>, idle: Duration) -> Self {
        let sock = dir.path().join("rt").join("docket").join("docketd.sock");
        let cfg = Config {
            socket: sock.clone(),
            socket_is_default: true,
            worker_cmd,
            worker_lifecycle: WorkerLifecycle::OnDemand { idle },
            import_cmd: vec![],
            data_dir: None,
            ask_timeout: Duration::from_secs(20),
            call_timeout: Duration::from_secs(10),
            startup_timeout: Duration::from_secs(20),
            ping_interval: Duration::from_millis(50),
            backoff_base: Duration::from_millis(50),
            backoff_max: Duration::from_millis(100),
            tasks_enabled: true,
            cancel_grace: Duration::from_millis(500),
            task_tail: 1024,
            diag_trace: false,
            retained_tasks: 16,
            max_queued: 1,
            health_interval: Duration::from_millis(50),
            health_stale: Duration::from_secs(5),
            health_timeout: Duration::from_secs(2),
            evidence_timeout: Duration::from_millis(500),
            import_stall: Duration::ZERO,
        };
        let (stop, rx) = oneshot::channel::<()>();
        let task = tokio::spawn(docketd::serve(cfg, async {
            let _ = rx.await;
        }));
        let t0 = Instant::now();
        while !docket_platform::ipc::answers(&sock) {
            assert!(t0.elapsed() < T, "socket never appeared");
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
        Self {
            sock,
            dir,
            stop: Some(stop),
            task: Some(task),
        }
    }

    async fn get(&self, path: &'static str) -> (u16, String) {
        let s = self.sock.clone();
        tokio::task::spawn_blocking(move || {
            let r = client::get(&s, path, T).unwrap();
            (r.status, r.text().unwrap())
        })
        .await
        .unwrap()
    }

    async fn post(&self, path: &'static str, body: serde_json::Value) -> (u16, String) {
        let s = self.sock.clone();
        tokio::task::spawn_blocking(move || {
            let r = client::post_json(&s, path, &body.to_string(), None, T).unwrap();
            (r.status, r.text().unwrap())
        })
        .await
        .unwrap()
    }

    async fn ask(&self, q: &str) -> (u16, String) {
        self.post("/v1/ask", serde_json::json!({ "question": q }))
            .await
    }

    async fn status(&self) -> StatusResponse {
        serde_json::from_str(&self.get("/v1/status").await.1).unwrap()
    }

    async fn wait(&self, what: &str, test: impl Fn(&StatusResponse) -> bool) -> StatusResponse {
        let t0 = Instant::now();
        loop {
            let s = self.status().await;
            if test(&s) {
                return s;
            }
            assert!(t0.elapsed() < T, "never {what}: {:?}", s.worker);
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    }

    fn starts(&self) -> usize {
        std::fs::read_to_string(self.dir.path().join("starts"))
            .map(|s| s.lines().count())
            .unwrap_or(0)
    }

    fn read_pid(&self, name: &str) -> i32 {
        std::fs::read_to_string(self.dir.path().join(name))
            .unwrap()
            .trim()
            .parse()
            .unwrap()
    }

    async fn stop(&mut self) {
        if let Some(tx) = self.stop.take() {
            let _ = tx.send(());
        }
        if let Some(t) = self.task.take() {
            t.await.unwrap().unwrap();
        }
    }
}

/// Gone or a zombie waiting for its parent.
fn gone(pid: i32) -> bool {
    std::fs::read_to_string(format!("/proc/{pid}/stat"))
        .map(|s| s.rsplit(')').next().unwrap_or("").trim().starts_with('Z'))
        .unwrap_or(true)
}

async fn until_gone(pid: i32) {
    let t0 = Instant::now();
    while !gone(pid) {
        assert!(t0.elapsed() < T, "process {pid} still runs");
        tokio::time::sleep(Duration::from_millis(10)).await;
    }
}

#[tokio::test]
async fn nothing_starts_at_boot_and_polling_never_starts_it() {
    let mut d = Daemon::start(&["--health"], LONG).await;
    tokio::time::sleep(Duration::from_millis(500)).await;
    let s = d.status().await;
    assert_eq!(
        (s.worker.state, s.worker.standby),
        (WorkerState::Up, true),
        "{:?}",
        s.worker
    );
    // What the bundled worker can do is offered, or no client would make the call that starts it.
    for capability in [
        "tasks.v1",
        "status.v2",
        "evidence.v1",
        "documents.v1",
        "documents.remove.v1",
    ] {
        assert!(
            s.capabilities.iter().any(|c| c == capability),
            "{capability}"
        );
    }
    let health = s.health.unwrap();
    assert_eq!(health.refresh_error_code, None);
    assert_eq!(health.worker_process.last_error_code, None);
    assert_eq!(health.worker_process.crashes, 0);
    assert!(d.get("/v1/tasks").await.0 == 200);
    assert_eq!(d.starts(), 0);
    d.stop().await;
    assert_eq!(d.starts(), 0);
}

#[tokio::test]
async fn concurrent_callers_share_one_start() {
    let mut d = Daemon::start(&["--health", "--documents"], LONG).await;
    let (a, b, c, e) = tokio::join!(
        d.ask("hello"),
        d.get("/v1/sources"),
        d.get("/v1/documents"),
        d.get("/v1/sources"),
    );
    assert_eq!((a.0, b.0, c.0, e.0), (200, 200, 200, 200), "{a:?} {c:?}");
    assert_eq!(d.starts(), 1);
    let s = d.status().await;
    assert_eq!((s.worker.standby, s.worker.restarts), (false, 0));
    assert_eq!(s.worker.model, "fake-model");
    let pid = d.read_pid("pid");
    d.stop().await;
    assert!(gone(pid));
}

#[tokio::test]
async fn an_idle_worker_is_stopped_despite_polls_and_started_again_when_needed() {
    let mut d = Daemon::start(&["--health"], Duration::from_millis(400)).await;
    assert_eq!(d.ask("hello").await.0, 200);
    let first = d.read_pid("pid");
    // Pings every 50 ms and health polls every 50 ms do not keep it.
    let s = d.wait("stood by", |s| s.worker.standby).await;
    until_gone(first).await;
    assert_eq!(s.worker.state, WorkerState::Up);
    let health = s.health.unwrap();
    assert_eq!(health.worker_process.crashes, 0);
    assert!(health
        .sections
        .database
        .is_none_or(|x| x.stale == Some(true)));
    tokio::time::sleep(Duration::from_millis(300)).await;
    assert_eq!(d.starts(), 1);

    assert_eq!(d.ask("hello").await.0, 200);
    assert_eq!(d.starts(), 2);
    // An intended relaunch is not reported as a restart.
    assert_eq!(d.status().await.worker.restarts, 0);
    d.stop().await;
}

#[tokio::test]
async fn a_call_longer_than_the_idle_period_is_never_cut_off() {
    let mut d = Daemon::start(&[], Duration::from_millis(200)).await;
    let (status, body) = d.ask("slow").await; // 1.5 s inside the worker
    assert_eq!(status, 200, "{body}");
    assert_eq!(d.starts(), 1);
    d.wait("stood by", |s| s.worker.standby).await;
    d.stop().await;
}

#[tokio::test]
async fn evidence_is_read_from_a_worker_that_had_been_stopped() {
    // The evidence time limit (500 ms here) does not have to cover the start.
    let mut d = Daemon::start(&["--evidence", "--grants"], Duration::from_millis(300)).await;
    let (status, body) = d
        .post(
            "/v1/tasks",
            serde_json::json!({"kind": "ask", "question": "cite c1"}),
        )
        .await;
    assert_eq!(status, 202, "{body}");
    let task: serde_json::Value = serde_json::from_str(&body).unwrap();
    d.wait("stood by", |s| s.worker.standby && !s.busy).await;
    let (status, body) = d
        .post(
            "/v1/evidence/get",
            serde_json::json!({"task_id": task["task_id"], "chunk_id": "c1"}),
        )
        .await;
    assert_eq!(status, 200);
    assert!(body.contains("\"outcome\":\"ok\""), "{body}");
    assert_eq!(d.starts(), 2);
    d.stop().await;
}

#[tokio::test]
async fn a_broken_worker_is_started_only_on_demand_and_reported_down() {
    let mut d = Daemon::start(&["--exit-immediately"], LONG).await;
    let (status, body) = d.ask("hello").await;
    assert_eq!(status, 503, "{body}");
    assert!(body.contains("worker_unavailable"), "{body}");
    // After one failure it stands by again, and nothing retries on its own.
    d.wait("stood by", |s| s.worker.standby).await;
    tokio::time::sleep(Duration::from_millis(300)).await;
    assert_eq!(d.starts(), 1);

    for n in 2..=3 {
        assert_eq!(d.ask("hello").await.0, 503);
        assert_eq!(d.starts(), n);
        tokio::time::sleep(Duration::from_millis(150)).await;
    }
    let s = d.status().await;
    assert_eq!(
        (s.worker.state, s.worker.standby),
        (WorkerState::Down, false)
    );
    tokio::time::sleep(Duration::from_millis(300)).await;
    assert_eq!(d.starts(), 3, "no retry without a caller");
    assert_eq!(d.ask("hello").await.0, 503);
    assert_eq!(d.starts(), 4, "a caller still gets an attempt");
    d.stop().await;
}

#[tokio::test]
async fn a_crash_during_a_question_is_not_restarted_until_the_next_one() {
    let mut d = Daemon::start(&[], LONG).await;
    assert_eq!(d.ask("crash").await.0, 502);
    d.wait("stood by", |s| s.worker.standby).await;
    tokio::time::sleep(Duration::from_millis(200)).await;
    assert_eq!(d.starts(), 1);
    assert_eq!(d.ask("hello").await.0, 200);
    assert_eq!(d.status().await.worker.restarts, 1);
    d.stop().await;
}

/// A worker that starts a child and never answers the first ping.
fn stuck(dir: &TempDir) -> Vec<String> {
    // Python rather than a shell script, so that every system runs the same worker.
    let script = dir.path().join("stuck.py");
    std::fs::write(
        &script,
        concat!(
            "import os, subprocess, sys\n",
            "def put(name, pid):\n",
            "    with open(os.path.join(os.path.dirname(__file__), name), 'w') as f: f.write(str(pid))\n",
            "put('pid', os.getpid())\n",
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])\n",
            "put('childpid', child.pid)\n",
            "child.wait()\n",
        ),
    )
    .unwrap();
    vec!["python3".into(), script.display().to_string()]
}

#[tokio::test]
async fn shutdown_during_a_slow_start_leaves_nothing_behind() {
    let dir = tempfile::tempdir().unwrap();
    let cmd = stuck(&dir);
    let mut d = Daemon::start_cmd(dir, cmd, LONG).await;
    // The caller gives up; the start goes on.
    let (status, body) = d
        .post(
            "/v1/tasks",
            serde_json::json!({"kind": "ask", "question": "hello", "deadline_ms": 300}),
        )
        .await;
    assert_eq!(status, 202, "{body}");
    d.wait("timed out", |s| !s.busy).await;
    let s = d.status().await;
    assert_eq!(
        (s.worker.state, s.worker.standby),
        (WorkerState::Starting, false)
    );
    let (worker, child) = (d.read_pid("pid"), d.read_pid("childpid"));
    let began = Instant::now();
    d.stop().await;
    assert!(
        began.elapsed() < Duration::from_secs(8),
        "waited out the start"
    );
    until_gone(worker).await;
    until_gone(child).await;
}

#[tokio::test]
async fn a_question_cancelled_while_the_worker_starts_ends_at_once() {
    let dir = tempfile::tempdir().unwrap();
    let cmd = stuck(&dir);
    let mut d = Daemon::start_cmd(dir, cmd, LONG).await;
    let (_, body) = d
        .post(
            "/v1/tasks",
            serde_json::json!({"kind": "ask", "question": "hello"}),
        )
        .await;
    let task: serde_json::Value = serde_json::from_str(&body).unwrap();
    d.wait("starting", |s| s.worker.state == WorkerState::Starting)
        .await;
    let path: &'static str = Box::leak(
        format!("/v1/tasks/{}/cancel", task["task_id"].as_str().unwrap()).into_boxed_str(),
    );
    assert_eq!(d.post(path, serde_json::json!({})).await.0, 200);
    d.wait("free", |s| !s.busy).await;
    d.stop().await;
}
