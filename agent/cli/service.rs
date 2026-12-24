//! The requests the terminal client makes of the service.

use std::io::{BufRead, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use docket_proto::client;
use serde_json::{json, Value};

use crate::render;

const TIMEOUT: Duration = Duration::from_secs(600);

fn call(
    socket: &Path,
    method: &str,
    url: &str,
    body: Option<&Value>,
) -> Result<(u16, Value), String> {
    let response = match body {
        Some(b) => client::post_json(socket, url, &b.to_string(), None, TIMEOUT),
        None => client::request(socket, method, url, &[], None, Some(TIMEOUT)),
    }
    .map_err(|e| format!("the service did not answer: {e}"))?;
    let status = response.status;
    let text = response
        .text()
        .map_err(|e| format!("the reply was cut off: {e}"))?;
    let value = serde_json::from_str(&text).unwrap_or(Value::String(text));
    Ok((status, value))
}

/// Unique enough to name one conversation or request of this process.
fn new_id() -> String {
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    format!("{now:x}{:x}", std::process::id())
}

static INTERRUPTED: AtomicBool = AtomicBool::new(false);

extern "C" fn interrupted(_: libc::c_int) {
    INTERRUPTED.store(true, Ordering::SeqCst);
}

fn on_interrupt(handler: libc::sighandler_t) {
    // SAFETY: the handler only stores to an atomic, which is async-signal-safe.
    unsafe { libc::signal(libc::SIGINT, handler) };
}

/// One question. Ctrl-C while waiting cancels this turn's work and still reports what the service says happened.
fn turn(socket: &Path, conversation: &str, utterance: &str) -> Value {
    let request = new_id();
    let body =
        json!({"utterance": utterance, "conversation_id": conversation, "request_id": request});
    let owned: PathBuf = socket.to_path_buf();
    INTERRUPTED.store(false, Ordering::SeqCst);
    on_interrupt(interrupted as extern "C" fn(libc::c_int) as libc::sighandler_t);
    let worker = std::thread::spawn(move || call(&owned, "POST", "/v1/kernel/turns", Some(&body)));
    while !worker.is_finished() {
        std::thread::sleep(Duration::from_millis(100));
        if INTERRUPTED.swap(false, Ordering::SeqCst) {
            let cancel = json!({"scope": "task", "request_id": request});
            if let Err(e) = call(socket, "POST", "/v1/kernel/cancel", Some(&cancel)) {
                eprintln!("docket-cli: could not cancel: {e}");
            }
        }
    }
    on_interrupt(libc::SIG_DFL);
    match worker.join() {
        Ok(Ok((200, reply))) => reply,
        Ok(Ok((_, reply))) => json!({"error": reply}),
        Ok(Err(e)) => json!({"error": e}),
        Err(_) => json!({"error": "the request thread failed"}),
    }
}

pub fn chat(socket: &Path, questions: &[String], as_json: bool) -> Result<(), String> {
    let mut conversation = new_id();
    if !questions.is_empty() {
        for question in questions {
            let reply = turn(socket, &conversation, question);
            if as_json {
                println!("{reply}");
            } else {
                println!("\n> {question}");
                print!("{}", render::reply(&reply));
            }
        }
        return Ok(());
    }
    println!("Experimental read-only kernel. /new conversation, /why last turn, /quit.");
    let mut last = Value::Null;
    let mut lines = std::io::stdin().lock().lines();
    loop {
        print!("\n> ");
        std::io::stdout().flush().map_err(|e| e.to_string())?;
        let Some(Ok(line)) = lines.next() else {
            println!();
            return Ok(());
        };
        match line.trim() {
            "" => {}
            "/quit" => return Ok(()),
            "/new" => (conversation, last) = (new_id(), Value::Null),
            "/why" => println!(
                "{}",
                serde_json::to_string_pretty(&last).unwrap_or_default()
            ),
            question => {
                let reply = turn(socket, &conversation, question);
                print!("{}", render::reply(&reply));
                last = reply.get("turn").cloned().unwrap_or(reply);
            }
        }
    }
}

pub fn status(socket: &Path) -> Result<(), String> {
    let (_, reply) = call(socket, "GET", "/v1/status", None)?;
    let capabilities: Vec<&str> = reply["capabilities"]
        .as_array()
        .ok_or("the service reported no capabilities")?
        .iter()
        .filter_map(Value::as_str)
        .collect();
    println!("capabilities: {}", capabilities.join(", "));
    Ok(())
}

pub fn config(socket: &Path, all: bool) -> Result<(), String> {
    let (status, report) = call(socket, "GET", "/v1/config", None)?;
    if status != 200 {
        return Err(format!(
            "the service could not report its configuration: {report}"
        ));
    }
    println!("{}", render::config(&report, all));
    Ok(())
}

/// Import whatever in these folders the library does not already hold by name.
pub fn import(socket: &Path, folders: &[String]) -> Result<(), String> {
    let deadline = Instant::now() + Duration::from_secs(120);
    let held = loop {
        // The service may still be starting.
        if let Ok((200, reply)) = call(socket, "GET", "/v1/documents", None) {
            break reply;
        }
        if Instant::now() > deadline {
            return Err("the library did not answer".into());
        }
        std::thread::sleep(Duration::from_millis(500));
    };
    let held: Vec<&str> = held["documents"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|d| d["name"].as_str())
        .collect();
    let mut paths = Vec::new();
    for folder in folders {
        let entries = std::fs::read_dir(folder).map_err(|e| format!("{folder}: {e}"))?;
        for entry in entries {
            let path = entry.map_err(|e| format!("{folder}: {e}"))?.path();
            let known = path
                .file_name()
                .and_then(|n| n.to_str())
                .is_some_and(|n| held.contains(&n));
            if path.is_file() && !known {
                let full = path
                    .canonicalize()
                    .map_err(|e| format!("{}: {e}", path.display()))?;
                paths.push(full.to_string_lossy().into_owned());
            }
        }
    }
    if paths.is_empty() {
        return Ok(());
    }
    paths.sort();
    let (status, started) = call(
        socket,
        "POST",
        "/v1/imports",
        Some(&json!({"paths": paths})),
    )?;
    if status >= 300 {
        return Err(started.to_string());
    }
    let id = started["import_id"]
        .as_str()
        .ok_or("the service gave no import id")?;
    let deadline = Instant::now() + TIMEOUT;
    while Instant::now() < deadline {
        let (_, reply) = call(socket, "GET", &format!("/v1/imports/{id}"), None)?;
        let state = reply["state"].as_str().unwrap_or_default();
        if ["succeeded", "partial", "failed", "cancelled"].contains(&state) {
            let (_, library) = call(socket, "GET", "/v1/documents", None)?;
            eprintln!("import {state}; documents: {}", library["total"]);
            return if state == "succeeded" {
                Ok(())
            } else {
                Err(format!("import {state}"))
            };
        }
        std::thread::sleep(Duration::from_millis(500));
    }
    Err("the import did not finish in time".into())
}
