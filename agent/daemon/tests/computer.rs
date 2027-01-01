//! Computer control through the kernel: a real daemon, the real approval route and journal, and a simulated application
//! (the crate's mock). No display, no input device, no model. What actually received input is read from the simulation.

use docket_computer_control::mock::{Mutation, Trigger};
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
const FORM: &str = "org.test.form";

struct World {
    sock: PathBuf,
    _dir: TempDir,
    fixture: Fixture,
    _stop: oneshot::Sender<()>,
}

impl World {
    async fn start(computer: bool) -> World {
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
            computer: computer.then(|| ComputerConfig {
                provider: Arc::new(fixture.clone()),
            }),
            interpret: false,
            cognition: false,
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

    async fn select(&self, window: &str) {
        let (code, v) = self
            .http(
                "POST",
                "/v1/kernel/computer/window",
                Some(json!({"app_id": window_app(window), "window_id": window})),
            )
            .await;
        assert_eq!(code, 200, "{v}");
    }

    async fn propose(&self, steps: Value) -> (u16, Value) {
        self.http(
            "POST",
            "/v1/kernel/computer/propose",
            Some(json!({"steps": steps})),
        )
        .await
    }

    async fn approve(&self, action: &Value) -> (u16, Value) {
        let id = action["id"].as_str().unwrap();
        self.http(
            "POST",
            &format!("/v1/kernel/actions/{id}/approve"),
            Some(json!({"digest": action["digest"]})),
        )
        .await
    }

    /// The record once it is no longer executing.
    async fn settled(&self, id: &str) -> Value {
        let t0 = Instant::now();
        loop {
            let list = self.http("GET", "/v1/kernel/actions", None).await.1;
            let r = list["actions"]
                .as_array()
                .unwrap()
                .iter()
                .find(|a| a["id"] == id)
                .cloned()
                .unwrap();
            if !matches!(r["state"].as_str(), Some("executing" | "verifying")) {
                return r;
            }
            assert!(t0.elapsed() < T, "still executing: {r}");
            tokio::time::sleep(Duration::from_millis(30)).await;
        }
    }
}

fn window_app(window: &str) -> &'static str {
    if window == "win-other" {
        "org.test.other"
    } else {
        FORM
    }
}

fn typed(node: &str, text: &str, expect_text: &str) -> Value {
    json!({"action": {"kind": "type_text", "node": node, "text": text}, "expect": {"expect": "text_equals", "node_id": node, "text": expect_text}})
}
fn focus(node: &str) -> Value {
    json!({"action": {"kind": "focus", "node": node}, "expect": {"expect": "focused", "node_id": node}})
}

#[tokio::test(flavor = "multi_thread")]
async fn it_is_off_by_default_and_nothing_exists_without_a_selected_window() {
    let off = World::start(false).await;
    assert_eq!(
        off.http("GET", "/v1/kernel/computer", None).await.1["enabled"],
        false
    );
    assert_eq!(off.propose(json!([focus("f-name")])).await.0, 404);
    assert_eq!(
        off.http(
            "POST",
            "/v1/kernel/computer/window",
            Some(json!({"app_id": FORM, "window_id": "win-form"}))
        )
        .await
        .0,
        404
    );
    let tools = off
        .http("GET", "/v1/kernel/tools", None)
        .await
        .1
        .to_string();
    assert!(
        !tools.contains("computer.act"),
        "a planner is never offered it"
    );

    let on = World::start(true).await;
    let (code, v) = on.propose(json!([focus("f-name")])).await;
    assert_eq!(code, 422, "{v}");
    assert!(v["error"]["message"]
        .as_str()
        .unwrap()
        .contains("No window is selected"));
    assert!(on.fixture.inputs().is_empty());
    // Listing windows is the person's choice list; it names windows, not their contents.
    let windows = on.http("GET", "/v1/kernel/computer/windows", None).await.1;
    assert_eq!(windows["windows"].as_array().unwrap().len(), 2);
    assert!(!windows.to_string().contains("Password"));
}

#[tokio::test(flavor = "multi_thread")]
async fn an_approved_batch_reaches_only_the_selected_window_and_is_verified() {
    let w = World::start(true).await;
    w.select("win-form").await;
    let view = w.http("GET", "/v1/kernel/computer/view", None).await.1;
    assert!(
        view.to_string().contains("f-name") && !view.to_string().contains("o-save"),
        "only the selected window's tree"
    );

    let (code, p) = w
        .propose(json!([focus("f-name"), typed("f-name", "Ada", "Ada")]))
        .await;
    assert_eq!(code, 200, "{p}");
    let action = p["action"].clone();
    assert_eq!(action["state"], "awaiting_approval");
    assert!(
        action["preview"]
            .to_string()
            .contains("type “Ada” into the textfield “Name”")
            || action["preview"].to_string().contains("Ada"),
        "{action}"
    );
    assert!(w.fixture.inputs().is_empty(), "a proposal sends nothing");
    assert_eq!(w.fixture.node("f-name").unwrap().value, None);

    // The digest binds the steps: any other digest is refused and nothing is sent.
    let (code, _) = w
        .http(
            "POST",
            &format!(
                "/v1/kernel/actions/{}/approve",
                action["id"].as_str().unwrap()
            ),
            Some(json!({"digest": "0".repeat(64)})),
        )
        .await;
    assert_ne!(code, 200);
    assert!(w.fixture.inputs().is_empty());

    assert_eq!(w.approve(&action).await.0, 200);
    let done = w.settled(action["id"].as_str().unwrap()).await;
    assert_eq!(done["state"], "succeeded", "{done}");
    assert_eq!(
        w.fixture.node("f-name").unwrap().value.as_deref(),
        Some("Ada")
    );
    let log = w.fixture.inputs();
    assert_eq!(log.len(), 2);
    assert!(
        log.iter()
            .all(|i| i.node_id == "f-name" && i.app_id == FORM),
        "every input landed on the named field: {log:?}"
    );

    // Single use: the same approval cannot repeat the typing.
    assert_ne!(w.approve(&action).await.0, 200);
    assert_eq!(w.fixture.inputs().len(), 2);
    assert_eq!(
        w.fixture.node("f-name").unwrap().value.as_deref(),
        Some("Ada")
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_bad_batch_is_refused_whole_before_anything_is_proposed() {
    let w = World::start(true).await;
    w.select("win-form").await;
    let refused = |v: Value, needle: &str| {
        let m = v["error"]["message"]
            .as_str()
            .unwrap_or_default()
            .to_string();
        assert!(m.contains(needle), "wanted {needle:?} in {m:?}");
    };
    // Another window of another application.
    let (code, v) = w.propose(json!([{"action": {"kind": "click", "node": "o-save"}, "expect": {"expect": "focused", "node_id": "o-save"}}])).await;
    assert_eq!(code, 422);
    refused(v, "not in the selected window");
    // A secret field, a control character, a field of another gesture, an unknown field, an unknown key, a long scroll, too many steps.
    let secret = w
        .propose(json!([typed("f-pass", "hunter2", "hunter2")]))
        .await;
    assert_eq!(secret.0, 422, "{}", secret.1);
    refused(secret.1, "SecretField");
    refused(
        w.propose(json!([typed("f-name", "a\nb", "a\nb")])).await.1,
        "ControlCharacter",
    );
    refused(w.propose(json!([{"action": {"kind": "click", "node": "b-save", "text": "x"}, "expect": {"expect": "focused", "node_id": "b-save"}}])).await.1, "does not belong to click");
    refused(w.propose(json!([{"action": {"kind": "click", "node": "b-save"}, "expect": {"expect": "focused", "node_id": "b-save"}, "approve": true}])).await.1, "unknown step field");
    refused(w.propose(json!([{"action": {"kind": "key", "node": "f-name", "key": "f13"}, "expect": {"expect": "focused", "node_id": "f-name"}}])).await.1, "KeyNotAllowed");
    refused(w.propose(json!([{"action": {"kind": "scroll", "node": "l-items", "dy": 40}, "expect": {"expect": "focused", "node_id": "l-items"}}])).await.1, "scroll beyond");
    refused(
        w.propose(json!((0..9).map(|_| focus("f-name")).collect::<Vec<_>>()))
            .await
            .1,
        "at most 8",
    );
    // No declared result: refused, because a step whose effect is never checked is not allowed.
    refused(
        w.propose(json!([{"action": {"kind": "click", "node": "b-save"}}]))
            .await
            .1,
        "ExpectationMissing",
    );
    // One bad step condemns the batch, and no action was recorded for any of them.
    let (_, list) = w.http("GET", "/v1/kernel/actions", None).await;
    assert!(list["actions"].as_array().unwrap().is_empty(), "{list}");
    assert!(w.fixture.inputs().is_empty());
}

#[tokio::test(flavor = "multi_thread")]
async fn a_window_that_changed_after_the_preview_is_not_operated() {
    let w = World::start(true).await;
    w.select("win-form").await;
    let action = w
        .propose(json!([focus("f-name"), typed("f-name", "Ada", "Ada")]))
        .await
        .1["action"]
        .clone();
    // Between the preview and the approval the user's window changes (a field is renamed).
    w.fixture.with(|m| {
        m.apply(&Mutation::Rename {
            id: "f-name".into(),
            name: "Nickname".into(),
        })
    });
    assert_eq!(w.approve(&action).await.0, 200);
    let done = w.settled(action["id"].as_str().unwrap()).await;
    assert_eq!(done["state"], "invalidated", "{done}");
    assert!(
        done["report"]
            .as_str()
            .unwrap()
            .contains("Nothing was changed"),
        "{done}"
    );
    assert!(
        w.fixture.inputs().is_empty(),
        "no input was sent into a window that no longer matched the preview"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_target_that_stops_matching_mid_batch_stops_the_batch_and_the_result_says_so() {
    let w = World::start(true).await;
    w.select("win-form").await;
    // After the first input the checkbox is disabled: the second step must not be sent.
    w.fixture.with(|m| {
        m.schedule(
            Trigger::AfterInputs(1),
            Mutation::SetEnabled {
                id: "f-agree".into(),
                on: false,
            },
        )
    });
    let steps = json!([focus("f-name"), {"action": {"kind": "click", "node": "f-agree"}, "expect": {"expect": "checked", "node_id": "f-agree", "value": true}}]);
    let action = w.propose(steps).await.1["action"].clone();
    assert_eq!(w.approve(&action).await.0, 200);
    let done = w.settled(action["id"].as_str().unwrap()).await;
    assert_eq!(
        done["state"], "outcome_unknown",
        "input was already sent, so it is not reported as not done: {done}"
    );
    assert!(
        done["report"]
            .as_str()
            .unwrap()
            .contains("can't yet confirm"),
        "{done}"
    );
    let log = w.fixture.inputs();
    assert_eq!(log.len(), 1, "only the first step was delivered: {log:?}");
    assert!(!w.fixture.node("f-agree").unwrap().checked);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_declared_result_that_never_appears_is_not_reported_as_success() {
    let w = World::start(true).await;
    w.select("win-form").await;
    let action = w
        .propose(json!([focus("f-name"), typed("f-name", "Ada", "Grace")]))
        .await
        .1["action"]
        .clone();
    assert_eq!(w.approve(&action).await.0, 200);
    let done = w.settled(action["id"].as_str().unwrap()).await;
    assert_eq!(done["state"], "outcome_unknown", "{done}");
    assert_ne!(done["state"], "succeeded");
}

#[tokio::test(flavor = "multi_thread")]
async fn withdrawing_the_window_voids_what_waits_and_blocks_new_proposals() {
    let w = World::start(true).await;
    w.select("win-form").await;
    let action = w.propose(json!([focus("f-name")])).await.1["action"].clone();
    let (code, v) = w.http("DELETE", "/v1/kernel/computer/window", None).await;
    assert_eq!(
        (code, v["revoked"].clone(), v["stopped"].clone()),
        (200, json!(true), json!(1))
    );
    // Approving now changes nothing: the permission is gone.
    let (code, _) = w.approve(&action).await;
    assert_ne!(code, 200);
    assert!(w.fixture.inputs().is_empty());
    assert_eq!(
        w.propose(json!([focus("f-name")])).await.0,
        422,
        "no window is selected any more"
    );
    // Selecting the other application's window gives no authority over the form window.
    w.select("win-other").await;
    let (code, v) = w.propose(json!([focus("f-name")])).await;
    assert_eq!(code, 422, "{v}");
    assert!(w.fixture.inputs().is_empty());
}
