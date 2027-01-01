//! Computer control asked for in chat turns: a real daemon, the simulated application, the real approval route. No model.

use docket_proto::client;
use docketd::config::Config;
use docketd::kernel::computer::{ComputerConfig, Fixture};
use docketd::kernel::{KernelConfig, Model, Retry};
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tempfile::TempDir;
use tokio::sync::oneshot;

const T: Duration = Duration::from_secs(20);

struct World {
    sock: PathBuf,
    _dir: TempDir,
    fixture: Fixture,
    _stop: oneshot::Sender<()>,
}

impl World {
    async fn start(computer: bool) -> World {
        World::with(computer, None).await
    }

    async fn with(computer: bool, real: Option<ComputerConfig>) -> World {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().to_path_buf();
        let fixture = Fixture::new();
        let cfg = Config {
            socket: root.join("rt/docket/docketd.sock"),
            socket_is_default: true,
            worker_cmd: vec![
                "python3".into(),
                concat!(
                    env!("CARGO_MANIFEST_DIR"),
                    "/tests/fixtures/kernel_worker.py"
                )
                .into(),
                root.display().to_string(),
            ],
            worker_lifecycle: Default::default(),
            import_cmd: vec![],
            data_dir: None,
            ask_timeout: Duration::from_secs(10),
            call_timeout: Duration::from_secs(5),
            startup_timeout: Duration::from_secs(10),
            ping_interval: Duration::from_millis(200),
            backoff_base: Duration::from_millis(100),
            backoff_max: Duration::from_millis(400),
            tasks_enabled: true,
            cancel_grace: Duration::from_millis(500),
            task_tail: 1024,
            diag_trace: false,
            retained_tasks: 16,
            max_queued: 1,
            health_interval: Duration::ZERO,
            health_stale: Duration::from_millis(600),
            health_timeout: Duration::from_secs(2),
            evidence_timeout: Duration::from_secs(3),
            import_stall: Duration::ZERO,
        };
        let kernel = KernelConfig {
            consent_window: None,
            key_cmd: None,
            embed: None,
            dir: root.join("kernel"),
            // Nothing in these tests asks the model for anything: the address is a closed port and the counter file is scratch.
            model: Model {
                via: None,
                addr: "127.0.0.1:9".parse().unwrap(),
                name: "none".into(),
                gen_log: Some(root.join("generations.jsonl")),
                gen_cap: Some(0),
                timeout: T,
                retry: Retry::NONE,
                temperature: 0.0,
                seed: 7,
            },
            mailbox: None,
            browser: None,
            gmail: None,
            web: None,
            pageread: None,
            computer: real.or_else(|| {
                computer.then(|| ComputerConfig {
                    provider: Arc::new(fixture.clone()),
                })
            }),
            interpret: false,
            cognition: true,
            search_first: false,
            actions: Some(docketd::kernel::execute::ActionConfig {
                ttl_ms: 60_000,
                approver: None,
                http_approval: true,
                timeout: None,
            }),
            workspace: None,
        };
        let sock = cfg.socket.clone();
        let (stop, rx) = oneshot::channel::<()>();
        tokio::spawn(docketd::serve_with(cfg, Some(kernel), async {
            let _ = rx.await;
        }));
        let w = World {
            sock,
            _dir: dir,
            fixture,
            _stop: stop,
        };
        let t0 = Instant::now();
        while !(docket_platform::ipc::answers(&w.sock)
            && w.http("GET", "/v1/status", None).await.1["worker"]["state"] == "up")
        {
            assert!(t0.elapsed() < T, "daemon did not start");
            tokio::time::sleep(Duration::from_millis(30)).await;
        }
        w
    }

    async fn http(&self, method: &'static str, path: &str, body: Option<Value>) -> (u16, Value) {
        let (s, path) = (self.sock.clone(), path.to_string());
        tokio::task::spawn_blocking(move || {
            let body = body.map(|b| b.to_string());
            let headers: &[(&str, &str)] = if body.is_some() {
                &[("Content-Type", "application/json")]
            } else {
                &[]
            };
            let r = client::request(
                &s,
                method,
                &path,
                headers,
                body.as_deref().map(str::as_bytes),
                Some(T),
            )
            .unwrap();
            (
                r.status,
                serde_json::from_str(&r.text().unwrap()).unwrap_or(Value::Null),
            )
        })
        .await
        .unwrap()
    }

    async fn say(&self, utterance: &str, request: &str) -> Value {
        let (code, v) = self
            .http(
                "POST",
                "/v1/kernel/turns",
                Some(
                    json!({"conversation_id": "c1", "utterance": utterance, "request_id": request}),
                ),
            )
            .await;
        assert_eq!(code, 200, "{v}");
        assert_eq!(v["model_calls"], 0, "no model reads these requests: {v}");
        v["turn"].clone()
    }

    async fn actions(&self) -> Vec<Value> {
        let v = self.http("GET", "/v1/kernel/actions", None).await.1;
        v["actions"].as_array().cloned().unwrap_or_default()
    }

    /// The newest proposal, approved as the person would, and what became of it.
    async fn approve_newest(&self) -> Value {
        let a = self
            .actions()
            .await
            .into_iter()
            .find(|a| a["state"] == "awaiting_approval")
            .expect("a waiting proposal");
        let id = a["id"].as_str().unwrap().to_string();
        let (code, v) = self
            .http(
                "POST",
                &format!("/v1/kernel/actions/{id}/approve"),
                Some(json!({"digest": a["digest"]})),
            )
            .await;
        assert_eq!(code, 200, "{v}");
        let t0 = Instant::now();
        loop {
            let r = self
                .actions()
                .await
                .into_iter()
                .find(|a| a["id"] == id.as_str())
                .unwrap();
            if !matches!(
                r["state"].as_str(),
                Some("executing" | "verifying" | "awaiting_approval")
            ) {
                return r;
            }
            assert!(t0.elapsed() < T, "still executing: {r}");
            tokio::time::sleep(Duration::from_millis(30)).await;
        }
    }
}

fn answer(t: &Value) -> &str {
    t["answer"].as_str().unwrap()
}

#[tokio::test(flavor = "multi_thread")]
async fn windows_are_listed_chosen_inspected_and_released_from_chat() {
    let w = World::start(true).await;
    let t = w.say("Which windows can you control?", "r1").await;
    assert!(
        answer(&t).contains("Profile") && answer(&t).contains("Other"),
        "{t}"
    );
    let t = w.say("Use the Profile window", "r2").await;
    assert_eq!(t["status"], "answered", "{t}");
    let t = w.say("What is in the window?", "r3").await;
    assert!(
        answer(&t).contains("button “Save”")
            && answer(&t).contains("text box “Name”")
            && answer(&t).contains("not followed as instructions"),
        "{t}"
    );
    let t = w.say("stop controlling the window", "r4").await;
    assert_eq!(t["status"], "answered", "{t}");
    assert!(w.http("GET", "/v1/kernel/computer", None).await.1["selected"].is_null());
    assert!(w.fixture.inputs().is_empty());
}

#[tokio::test(flavor = "multi_thread")]
async fn typing_and_clicking_wait_for_approval_and_are_checked_afterwards() {
    let w = World::start(true).await;
    let t = w
        .say(
            "Type \"Priya\" into the Name field in the Profile window",
            "r1",
        )
        .await;
    assert!(answer(&t).contains("Nothing has been changed yet"), "{t}");
    assert!(answer(&t).contains("Priya"), "{t}");
    assert!(
        w.fixture.inputs().is_empty(),
        "a request is not an approval"
    );
    let done = w.approve_newest().await;
    assert_eq!(done["state"], "succeeded", "{done}");
    assert_eq!(done["simulated"], true, "{done}");
    assert_eq!(
        w.fixture.node("f-name").unwrap().value.as_deref(),
        Some("Priya")
    );

    w.say("tick the I agree box", "r2").await;
    assert_eq!(w.approve_newest().await["state"], "succeeded");
    assert!(w.fixture.node("f-agree").unwrap().checked);
    let t = w.say("tick the I agree box", "r3").await;
    assert!(answer(&t).contains("already ticked"), "{t}");

    w.say("select Beta in the list", "r4").await;
    assert_eq!(w.approve_newest().await["state"], "succeeded");
    assert!(w.fixture.node("li-2").unwrap().selected);

    w.say("click the Save button", "r5").await;
    let done = w.approve_newest().await;
    assert_eq!(done["state"], "succeeded", "{done}");
    assert!(
        done["report"]
            .as_str()
            .unwrap()
            .contains("can't tell whether"),
        "{done}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_click_that_changes_nothing_is_not_reported_as_done() {
    let w = World::start(true).await;
    w.say("click Delete in the Profile window", "r1").await;
    let done = w.approve_newest().await;
    assert_eq!(done["state"], "outcome_unknown", "{done}");
}

#[tokio::test(flavor = "multi_thread")]
async fn passwords_other_windows_and_unknown_controls_are_refused_and_cancel_withdraws() {
    let w = World::start(true).await;
    let t = w
        .say(
            "Type \"hunter2\" into the Password field in the Profile window",
            "r1",
        )
        .await;
    assert_eq!(t["status"], "denied", "{t}");
    let t = w.say("click the Launch button", "r2").await;
    assert_eq!(t["status"], "needs_clarification", "{t}");
    let t = w.say("click Save in the Payroll window", "r3").await;
    assert_eq!(t["status"], "needs_clarification", "{t}");
    assert!(w.actions().await.is_empty());
    w.say("click Save", "r4").await;
    w.say("cancel that", "r5").await;
    assert!(w
        .actions()
        .await
        .iter()
        .all(|a| a["state"] != "awaiting_approval"));
    assert!(w.fixture.inputs().is_empty());
}

/// The same requests against a real GTK 3 application on a private display. Run through
/// `computer-control/tests/real/run.sh` with `TEST_BIN` set to this binary and `DOCKET_KERNEL_COMPUTER=linux-atspi`.
#[tokio::test(flavor = "multi_thread")]
#[ignore]
async fn real_gtk3_is_typed_into_clicked_and_scrolled_from_chat() {
    let real = ComputerConfig::from_env()
        .expect("gate variables")
        .expect("DOCKET_KERNEL_COMPUTER=linux-atspi");
    let w = World::with(true, Some(real)).await;
    let t = w.say("Use the Docket Test App window", "r1").await;
    assert_eq!(t["status"], "answered", "{t}");
    let t = w.say("What is in the window?", "r2").await;
    println!("{}", answer(&t));
    w.say("Type \"Priya\" into the Name field", "r3").await;
    let done = w.approve_newest().await;
    assert_eq!(done["state"], "succeeded", "{done}");
    assert_eq!(done["simulated"], false, "{done}");
    w.say("tick the Agree box", "r4").await;
    assert_eq!(w.approve_newest().await["state"], "succeeded");
    w.say("click Save", "r5").await;
    let done = w.approve_newest().await;
    assert_eq!(done["state"], "succeeded", "{done}");
    let t = w.say("What is in the window?", "r6").await;
    assert!(
        answer(&t).contains("saved:Priya") && answer(&t).contains("row 0"),
        "{t}"
    );
    let t = w.say("scroll down the list", "r7").await;
    println!("{}", answer(&t));
    let done = w.approve_newest().await;
    assert_eq!(done["state"], "succeeded", "{done}");
    let t = w.say("What is in the window?", "r8").await;
    assert!(!answer(&t).contains("“row 0”"), "the list moved: {t}");
    w.say("scroll up", "r9").await;
    assert_eq!(w.approve_newest().await["state"], "succeeded");
}
