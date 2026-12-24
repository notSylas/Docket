//! The desktop's backend against the real `docketd` process, a scratch worker and a scripted model server.
//!
//! AUTOMATED, NO MODEL: every model reply here is a scripted string from a loopback server this test starts, and the document
//! worker is the Python fixture in `tests/fixtures/q8_worker.py` (made-up documents). Nothing here is evidence about answer
//! quality from a real model. What it does show is the app's own behaviour: it starts the service with the saved model endpoint,
//! reads the closed answer status, navigates from a citation to its passage, continues a conversation, cancels, and leaves no
//! process behind when it stops.
//!
//! Needs the daemon binary next to the test executable (`cargo build -p docketd`). Without it the test says so and returns;
//! `DOCKET_REQUIRE_E2E=1` turns that into a failure.
use super::*;
use serde_json::{json, Value};
use std::io::{Read, Write};
use std::net::TcpListener;
use std::process::Command;
use std::sync::Mutex;

type Replies = Arc<Mutex<std::collections::VecDeque<(String, Duration)>>>;

/// Answers every chat request with the next scripted text (after its delay). Returns the address.
fn scripted_model(replies: Replies, seen: Arc<Mutex<Vec<Value>>>) -> std::net::SocketAddr {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let addr = listener.local_addr().unwrap();
    std::thread::spawn(move || {
        for stream in listener.incoming() {
            let Ok(mut s) = stream else { continue };
            let (replies, seen) = (replies.clone(), seen.clone());
            std::thread::spawn(move || {
                let mut raw = vec![];
                let body = loop {
                    let mut buf = [0u8; 4096];
                    let n = s.read(&mut buf).unwrap_or(0);
                    if n == 0 {
                        return;
                    }
                    raw.extend_from_slice(&buf[..n]);
                    if let Some(at) = raw.windows(4).position(|w| w == b"\r\n\r\n") {
                        let head = String::from_utf8_lossy(&raw[..at]).to_lowercase();
                        let len: usize = head
                            .lines()
                            .find_map(|l| l.strip_prefix("content-length:"))
                            .and_then(|v| v.trim().parse().ok())
                            .unwrap_or(0);
                        if raw.len() >= at + 4 + len {
                            break serde_json::from_slice::<Value>(&raw[at + 4..at + 4 + len])
                                .unwrap_or(Value::Null);
                        }
                    }
                };
                seen.lock().unwrap().push(body);
                let (text, delay) = replies
                    .lock()
                    .unwrap()
                    .pop_front()
                    .unwrap_or(("unscripted".into(), Duration::ZERO));
                std::thread::sleep(delay);
                let out = json!({"message": {"role": "assistant", "content": text}, "done": true})
                    .to_string();
                let _ = s.write_all(
                    format!(
                        "HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\r\n{out}",
                        out.len()
                    )
                    .as_bytes(),
                );
            });
        }
    });
    addr
}

fn ask_doc(question: &str) -> String {
    json!({"action": "documents.ask", "relation": "new", "arguments": {"question": question}})
        .to_string()
}

/// Processes of this user whose environment names the scratch socket (the daemon and everything it started), not counting this test.
fn processes_of(socket: &str) -> Vec<(u32, String)> {
    let needle = format!("DOCKET_SOCKET={socket}");
    let me = std::process::id();
    let mut found = vec![];
    for entry in std::fs::read_dir("/proc").into_iter().flatten().flatten() {
        let Some(pid) = entry
            .file_name()
            .to_str()
            .and_then(|n| n.parse::<u32>().ok())
        else {
            continue;
        };
        if pid == me {
            continue;
        }
        let Ok(env) = std::fs::read(entry.path().join("environ")) else {
            continue;
        };
        if env.split(|b| *b == 0).any(|kv| kv == needle.as_bytes()) {
            let cmd = std::fs::read(entry.path().join("cmdline"))
                .map(|c| String::from_utf8_lossy(&c).replace('\0', " "))
                .unwrap_or_default();
            // A zombie waiting to be reaped is not a running process.
            let stat = std::fs::read_to_string(entry.path().join("stat")).unwrap_or_default();
            if stat
                .rsplit(") ")
                .next()
                .is_some_and(|rest| rest.starts_with('Z'))
            {
                continue;
            }
            found.push((pid, cmd));
        }
    }
    found
}

fn wait_until(what: &str, limit: Duration, mut done: impl FnMut() -> bool) {
    let t0 = Instant::now();
    while !done() {
        assert!(t0.elapsed() < limit, "timed out waiting for {what}");
        std::thread::sleep(Duration::from_millis(40));
    }
}

/// Events of one question, in order, until it ends (answer, cancel or failure).
fn run_to_end(rx: &Receiver<Event>, limit: Duration) -> Vec<Event> {
    let t0 = Instant::now();
    let mut out = vec![];
    while t0.elapsed() < limit {
        let Ok(ev) = rx.recv_timeout(Duration::from_millis(100)) else {
            continue;
        };
        let end = matches!(
            ev,
            Event::Answer(..) | Event::Cancelled | Event::AskFailed(_)
        );
        out.push(ev);
        if end {
            return out;
        }
    }
    panic!("the question did not end within {limit:?}");
}

fn answer_of(events: &[Event]) -> &AskResult {
    events
        .iter()
        .find_map(|e| {
            if let Event::Answer(r, _) = e {
                Some(&**r)
            } else {
                None
            }
        })
        .expect("an answer event")
}

#[test]
fn the_desktop_backend_drives_the_real_daemon_and_leaves_nothing_running() {
    let exe = std::env::current_exe().unwrap();
    // Cargo's build folder layout differs between versions, so search upwards from the test executable.
    // `cargo test` here does not rebuild the daemon, so a build from before the isolation guard may be lying in the folder:
    // it would ignore the guard, so it is not run.
    let daemon = exe
        .ancestors()
        .map(|d| d.join("docketd"))
        .find(|p| p.is_file())
        .filter(|p| {
            std::fs::read(p).is_ok_and(|bytes| bytes.windows(15).any(|w| w == b"DOCKET_ISOLATED"))
        });
    let python = Command::new("python3").arg("--version").output().is_ok();
    let Some(daemon) = daemon.filter(|_| python) else {
        assert!(
            std::env::var_os("DOCKET_REQUIRE_E2E").is_none(),
            "docketd or python3 is missing"
        );
        eprintln!(
            "SKIPPED: build the daemon first (cargo build -p docketd) and have python3 on PATH"
        );
        return;
    };
    let scratch = std::env::temp_dir().join(format!("docket-q8-e2e-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&scratch);
    std::fs::create_dir_all(scratch.join("state")).unwrap();
    let socket = scratch.join("d.sock");
    let socket_text = socket.display().to_string();

    // A scripted model on an ephemeral loopback port; the app is told about it only through its saved settings.
    let replies: Replies = Default::default();
    let seen: Arc<Mutex<Vec<Value>>> = Default::default();
    let model = scripted_model(replies.clone(), seen.clone());
    let settings_file = scratch.join("app-settings.json");
    crate::settings::save(
        &settings_file,
        &crate::settings::Settings {
            model_endpoint: Some(format!("localhost:{}", model.port())),
        },
    )
    .unwrap();

    let worker = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/q8_worker.py");
    // The daemon inherits these. Everything it may write is inside the scratch folder.
    for (k, v) in [
        ("DOCKET_SOCKET", socket_text.clone()),
        ("DOCKETD_BIN", daemon.display().to_string()),
        ("DOCKET_APP_SETTINGS", settings_file.display().to_string()),
        (
            "DOCKET_WORKER_CMD",
            format!("python3 {worker} {}", scratch.join("state").display()),
        ),
        (
            "DOCKET_DATA_DIR",
            scratch.join("data").display().to_string(),
        ),
        ("DOCKET_ISOLATED", "1".into()),
        ("DOCKET_KERNEL", "on".into()),
        (
            "DOCKET_KERNEL_DIR",
            scratch.join("kernel").display().to_string(),
        ),
        ("DOCKET_KERNEL_MODEL", "scripted".into()),
        ("DOCKET_HEALTH_INTERVAL_MS", "0".into()),
        ("DOCKET_CANCEL_GRACE_MS", "500".into()),
        ("DOCKET_SHARED_DAEMON", "0".into()),
        (
            "ALPHA_GEN_LOG",
            scratch.join("generations.jsonl").display().to_string(),
        ),
    ] {
        std::env::set_var(k, v);
    }
    std::env::remove_var("DOCKET_KERNEL_CLIENT");

    let mut backend = Backend::new(socket.clone(), eframe::egui::Context::default());
    backend.start();
    wait_until("the daemon to answer", Duration::from_secs(20), || {
        fetch_status(&socket).is_ok_and(|s| s.worker.state == docket_proto::api::WorkerState::Up)
    });
    let status = fetch_status(&socket).unwrap();
    assert!(
        status.has_capability("kernel.v1"),
        "the service advertises the kernel, which is what switches the app to it"
    );
    assert!(
        docket_proto::lifecycle::owns_daemon(),
        "the app started it, so it owns it"
    );
    let running = processes_of(&socket_text);
    assert!(
        running.iter().any(|(_, c)| c.contains("docketd")),
        "daemon is running: {running:?}"
    );
    assert!(
        running.iter().any(|(_, c)| c.contains("q8_worker.py")),
        "worker is running: {running:?}"
    );

    let ask = |backend: &Backend, text: &str| {
        replies
            .lock()
            .unwrap()
            .push_back((ask_doc(text), Duration::ZERO));
        backend.ask_kernel(text.into(), None, vec![]);
        run_to_end(&backend.rx, Duration::from_secs(20))
    };

    // 1. A complete answer: the status is the runtime's, the sentence is the worker's.
    let ev = ask(&backend, "What is the rent? [outcome=complete]");
    let r = answer_of(&ev);
    assert_eq!(r.answer_outcome.as_deref(), Some("complete"));
    assert!(
        r.answer.contains("42,000") && r.citations.len() == 1,
        "{r:?}"
    );
    assert_eq!(
        crate::status_view::outcome_view(r).heading,
        "Library response"
    );
    assert!(
        ev.iter()
            .any(|e| matches!(e, Event::KernelStep(name, _) if name == "phase"))
            || ev.iter().any(|e| matches!(e, Event::Phase(_))),
        "progress was streamed before the result"
    );
    let task = ev.iter().find_map(|e| {
        if let Event::TaskStarted(id) = e {
            id.strip_prefix("kernel:").is_none().then(|| id.clone())
        } else {
            None
        }
    });
    let citation = r.citations[0].clone();

    // 2. Evidence navigation: from the citation to the source passage, through the daemon's grant check.
    let task = task.expect("the daemon's task id comes with the answer");
    let read = crate::evidence::fetch(
        &socket,
        &docket_proto::evidence::EvidenceRequest {
            task_id: task.clone(),
            chunk_id: citation.chunk_id.clone(),
            before: Some(1),
            after: Some(1),
        },
    );
    match read {
        Ok(docket_proto::evidence::EvidenceResponse::Ok(ok)) => {
            assert_eq!(ok.passage.text, "The rent is 42,000 rupees a month.");
            assert_eq!((ok.context_before.len(), ok.context_after.len()), (1, 1));
        }
        other => panic!("the cited passage was not read: {other:?}"),
    }
    // A passage that was not cited by this answer is refused, not guessed.
    let other = crate::evidence::fetch(
        &socket,
        &docket_proto::evidence::EvidenceRequest {
            task_id: task.clone(),
            chunk_id: "c_not_cited".into(),
            before: None,
            after: None,
        },
    );
    assert!(
        !matches!(other, Ok(docket_proto::evidence::EvidenceResponse::Ok(_))),
        "{other:?}"
    );
    // The source changed after the answer: the passage is reported as superseded, never shown as current.
    std::fs::write(scratch.join("state/gone_v_lease"), "").unwrap();
    let gone = crate::evidence::fetch(
        &socket,
        &docket_proto::evidence::EvidenceRequest {
            task_id: task,
            chunk_id: citation.chunk_id,
            before: None,
            after: None,
        },
    );
    assert_eq!(
        gone,
        Ok(docket_proto::evidence::EvidenceResponse::Superseded)
    );

    // 3. Every other closed outcome reaches the app unchanged, and none is a complete response.
    for (marker, outcome, heading, abstained) in [
        ("[outcome=partial]", "partial", "Partial answer", false),
        (
            "[outcome=clarification_required]",
            "clarification_required",
            "Needs clarification",
            false,
        ),
        (
            "[outcome=insufficient_evidence]",
            "insufficient_evidence",
            "Insufficient evidence",
            true,
        ),
        (
            "[outcome=unsupported_operation]",
            "unsupported_operation",
            "Not supported",
            true,
        ),
    ] {
        let ev = ask(&backend, &format!("What is the rent? {marker}"));
        let r = answer_of(&ev);
        assert_eq!(r.answer_outcome.as_deref(), Some(outcome), "{r:?}");
        assert_eq!(r.abstained, abstained, "{outcome}");
        assert_eq!(
            crate::status_view::outcome_view(r).heading,
            heading,
            "{outcome}"
        );
    }
    // A question the library cannot answer: a refusal, with no figure.
    let ev = ask(&backend, "What is the airspeed of a swallow?");
    let r = answer_of(&ev);
    assert!(
        r.abstained && r.answer_outcome.as_deref() == Some("insufficient_evidence"),
        "{r:?}"
    );

    // 4. Follow-up: the same conversation continues, with both turns in the one record.
    let conversations =
        crate::kernel_client::conversations(&socket, None, Duration::from_secs(5)).unwrap();
    let current = conversations["current"]
        .as_str()
        .expect("one current conversation")
        .to_string();
    assert_eq!(
        conversations["conversations"].as_array().map(Vec::len),
        Some(1),
        "all of the above was one conversation: {conversations}"
    );
    crate::kernel_client::show(Some(current.clone()));
    let ev = ask(&backend, "What is the deposit? [outcome=complete]");
    assert_eq!(answer_of(&ev).answer_outcome.as_deref(), Some("complete"));
    let after = crate::kernel_client::conversations(&socket, None, Duration::from_secs(5)).unwrap();
    assert_eq!(
        after["current"].as_str(),
        Some(current.as_str()),
        "the follow-up stayed in the conversation it was asked in"
    );
    crate::kernel_client::show(None);

    // 5. Cancellation: the model call is slow; Stop reaches the daemon and the app is told it was cancelled, quickly.
    replies.lock().unwrap().push_back((
        ask_doc("What is the rent? [outcome=complete]"),
        Duration::from_secs(8),
    ));
    backend.ask_kernel("What is the rent?".into(), None, vec![]);
    let started = Instant::now();
    let mut stand_in = None;
    wait_until(
        "the question to be registered",
        Duration::from_secs(10),
        || {
            while let Ok(ev) = backend.rx.try_recv() {
                if let Event::TaskStarted(id) = ev {
                    stand_in = Some(id);
                }
            }
            stand_in.is_some()
                && !seen.lock().unwrap().is_empty()
                && seen.lock().unwrap().len() >= 7
        },
    );
    backend.cancel(stand_in.unwrap());
    let ev = run_to_end(&backend.rx, Duration::from_secs(6));
    assert!(
        matches!(ev.last(), Some(Event::Cancelled)),
        "stopped, not answered: {}",
        ev.len()
    );
    assert!(
        started.elapsed() < Duration::from_secs(6),
        "the slow model call was abandoned, not waited for"
    );
    // The worker was not asked a cancelled question.
    let asked = std::fs::read_to_string(scratch.join("state/requests.jsonl"))
        .unwrap()
        .lines()
        .filter(|l| l.contains("query.ask"))
        .count();
    assert_eq!(
        asked, 7,
        "six answered questions plus the follow-up; the cancelled one never reached the worker"
    );

    // 6. The service was started with the saved endpoint (every model call went to the scripted server at that port).
    assert!(seen.lock().unwrap().len() >= 7);

    // 7. Lifecycle: dropping the backend stops the daemon and the worker; nothing is left, not even the socket.
    drop(backend);
    wait_until(
        "the daemon and worker to exit",
        Duration::from_secs(10),
        || processes_of(&socket_text).is_empty(),
    );
    assert!(!docket_proto::lifecycle::owns_daemon());
    assert!(
        processes_of(&socket_text).is_empty(),
        "{:?}",
        processes_of(&socket_text)
    );
    assert!(
        fetch_status(&socket).is_err(),
        "nothing answers on the scratch socket any more"
    );
    let _ = std::fs::remove_dir_all(&scratch);
}
