//! Docket's KIVON window: presentation only. The daemon decides everything; this process carries named requests to it.
mod approval;
mod background;
mod daemon;
mod dialog;
mod endpoint;
mod hotkey;
mod local;
mod mail;
mod model;
mod prefs;
mod remove;
mod single;
mod voice;
mod window;
#[cfg(feature = "shots")]
mod shots;

use approval::{Choice, Gate};
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::mpsc;
use std::time::{Duration, Instant};
use tauri::{Manager, State};

struct App {
    socket: PathBuf,
    gate: Gate,
}

/// Run blocking socket work off the window's thread.
async fn work<T: Send + 'static>(f: impl FnOnce() -> Result<T, String> + Send + 'static) -> Result<T, String> {
    tauri::async_runtime::spawn_blocking(f).await.map_err(|_| "the request failed".to_string())?
}

async fn request(app: State<'_, App>, method: &'static str, path: String, body: Option<Value>) -> Result<Value, String> {
    let socket = app.socket.clone();
    work(move || daemon::call(&socket, method, &path, body.as_ref())).await
}

#[tauri::command]
async fn status(app: State<'_, App>) -> Result<Value, String> {
    let socket = app.socket.clone();
    work(move || {
        let about = daemon::call(&socket, "GET", "/v1/kernel/about?session_id=local", None);
        let status = daemon::call(&socket, "GET", "/v1/status", None).ok();
        Ok(json!({"ready": about.is_ok(), "problem": about.as_ref().err(), "about": about.as_ref().ok(), "status": status, "approvals": approval::available()}))
    })
    .await
}

/// `about`: only the conversations that hold these words.
#[tauri::command]
async fn conversations(app: State<'_, App>, about: Option<String>) -> Result<Value, String> {
    request(app, "GET", conversations_path(about.as_deref())?, None).await
}

/// The words travel percent-encoded, so that nothing in them can add to the request line.
fn conversations_path(about: Option<&str>) -> Result<String, String> {
    let mut path = String::from("/v1/kernel/conversations");
    let Some(words) = about.map(str::trim).filter(|w| !w.is_empty()) else {
        return Ok(path);
    };
    if words.len() > 200 {
        return Err("Search for fewer words.".into());
    }
    path.push_str("?q=");
    for byte in words.bytes() {
        if byte.is_ascii_alphanumeric() {
            path.push(byte as char);
        } else {
            path.push_str(&format!("%{byte:02X}"));
        }
    }
    Ok(path)
}

#[tauri::command]
async fn conversation_open(app: State<'_, App>, id: String) -> Result<Value, String> {
    let id = daemon::id(&id)?.to_string();
    let socket = app.socket.clone();
    work(move || {
        daemon::call(&socket, "POST", &format!("/v1/kernel/conversations/{id}/select"), None)?;
        daemon::call(&socket, "GET", &format!("/v1/kernel/conversations/{id}"), None)
    })
    .await
}

/// A conversation's turns without making it the current one, for a list's preview.
#[tauri::command]
async fn conversation_read(app: State<'_, App>, id: String) -> Result<Value, String> {
    let id = daemon::id(&id)?.to_string();
    request(app, "GET", format!("/v1/kernel/conversations/{id}"), None).await
}

#[tauri::command]
async fn conversation_new(app: State<'_, App>) -> Result<Value, String> {
    request(app, "POST", "/v1/kernel/conversations".into(), None).await
}

#[tauri::command]
async fn conversation_delete(app: State<'_, App>, id: String) -> Result<Value, String> {
    let path = format!("/v1/kernel/conversations/{}", daemon::id(&id)?);
    request(app, "DELETE", path, None).await
}

#[tauri::command]
async fn ask(app: State<'_, App>, text: String, conversation: Option<String>, request_id: String, documents: Vec<String>, source: Option<String>, on_event: tauri::ipc::Channel<Value>) -> Result<(), String> {
    let body = daemon::turn_body(&text, conversation.as_deref(), &request_id, &documents, source.as_deref())?;
    let socket = app.socket.clone();
    work(move || {
        daemon::turn(&socket, &body, |event| {
            let _ = on_event.send(event);
        })
    })
    .await
}

#[tauri::command]
async fn cancel(app: State<'_, App>, request_id: String) -> Result<Value, String> {
    let body = json!({"scope": "task", "request_id": daemon::id(&request_id)?});
    request(app, "POST", "/v1/kernel/cancel".into(), Some(body)).await
}

/// The documents ticked in a conversation, so that a spoken question keeps to them too. The daemon checks each one.
#[tauri::command]
async fn conversation_scope(app: State<'_, App>, id: String, documents: Vec<String>) -> Result<Value, String> {
    if documents.len() > 50 {
        return Err("Too many documents chosen.".into());
    }
    let documents = documents.iter().map(|d| daemon::id(d)).collect::<Result<Vec<_>, _>>()?;
    let path = format!("/v1/kernel/conversations/{}/scope", daemon::id(&id)?);
    request(app, "POST", path, Some(json!({"documents": documents}))).await
}

#[tauri::command]
async fn evidence(app: State<'_, App>, task_id: String, chunk_id: String) -> Result<Value, String> {
    let body = json!({"task_id": daemon::id(&task_id)?, "chunk_id": daemon::id(&chunk_id)?, "before": 1, "after": 1});
    request(app, "POST", "/v1/evidence/get".into(), Some(body)).await
}

#[tauri::command]
async fn documents(app: State<'_, App>, offset: Option<u32>) -> Result<Value, String> {
    request(app, "GET", format!("/v1/documents?limit=200&offset={}", offset.unwrap_or(0)), None).await
}

#[tauri::command]
async fn activity(app: State<'_, App>) -> Result<Value, String> {
    let socket = app.socket.clone();
    work(move || {
        let get = |path: &str| daemon::call(&socket, "GET", path, None);
        Ok(json!({"memory": get("/v1/kernel/memory?session_id=local")?, "work": get("/v1/kernel/work?session_id=local")?, "actions": get("/v1/kernel/actions")?}))
    })
    .await
}

#[tauri::command]
async fn work_cancel(app: State<'_, App>, id: String) -> Result<Value, String> {
    let path = format!("/v1/kernel/work/{}/cancel?session_id=local", daemon::id(&id)?);
    request(app, "POST", path, None).await
}

#[tauri::command]
async fn notice_dismiss(app: State<'_, App>, id: String) -> Result<Value, String> {
    let path = format!("/v1/kernel/memory/dismiss/{}?session_id=local", daemon::id(&id)?);
    request(app, "POST", path, None).await
}

#[tauri::command]
async fn action_reject(app: State<'_, App>, id: String) -> Result<Value, String> {
    let path = format!("/v1/kernel/actions/{}/reject", daemon::id(&id)?);
    request(app, "POST", path, None).await
}

#[tauri::command]
async fn consent_discard(app: State<'_, App>, id: String) -> Result<Value, String> {
    let path = format!("/v1/kernel/memory/reject/{}?session_id=local", daemon::id(&id)?);
    request(app, "POST", path, None).await
}

/// The same confirmation for something to be remembered, forgotten or scheduled.
#[tauri::command]
async fn consent_review(handle: tauri::AppHandle, app: State<'_, App>, id: String) -> Result<Value, String> {
    confirm(handle, app, id, approval::proposal).await
}

/// The installed models as the service reports them, beside what is saved for its next start. A service that does not
/// answer is a sentence, not a failure: the saved choice can still be shown.
#[tauri::command]
async fn models(app: State<'_, App>) -> Result<Value, String> {
    let saved = endpoint::file().map(|f| model::saved(&f));
    let restart = model::restart_mark().is_some();
    Ok(match request(app, "GET", "/v1/models".into(), None).await {
        Ok(service) => json!({"saved": saved, "service": service, "problem": null, "restart": restart}),
        Err(problem) => json!({"saved": saved, "service": null, "problem": problem, "restart": restart}),
    })
}

/// This window's own settings. The page names a setting and a value; each is checked before it is kept.
#[tauri::command]
fn shell_settings() -> Value {
    let mut out = prefs::settings();
    out["voices"] = json!(prefs::VOICES);
    out
}

#[tauri::command]
async fn shell_settings_save(handle: tauri::AppHandle, app: State<'_, App>, changes: serde_json::Map<String, Value>) -> Result<Value, String> {
    prefs::save(&changes)?;
    window::apply_zoom(&handle);
    let socket = app.socket.clone();
    if ["voice", "speed", "volume", "diagnostic_log"].iter().any(|k| changes.contains_key(*k)) {
        work(move || voice::restart(&socket)).await?;
    } else if let Some(speak) = changes.get("speak_replies").and_then(Value::as_bool) {
        let _ = local::voice_command(if speak { "speak on" } else { "speak off" }.into()); // only if it is running
    }
    Ok(shell_settings())
}

/// Open the native confirmation for one pending action and return what came of it.
#[tauri::command]
async fn action_review(handle: tauri::AppHandle, app: State<'_, App>, id: String) -> Result<Value, String> {
    confirm(handle, app, id, approval::pending).await
}

type Read = fn(&std::path::Path, &str) -> Result<approval::Proposal, String>;

async fn confirm(handle: tauri::AppHandle, app: State<'_, App>, id: String, read: Read) -> Result<Value, String> {
    if !approval::available() {
        return Err("This window cannot approve: the service did not open it. Start it with ./docket.".into());
    }
    let pause = app.gate.enter(Instant::now())?;
    let socket = app.socket.clone();
    let out = work(move || {
        std::thread::sleep(pause);
        review(&handle, &socket, &id, read)
    })
    .await;
    app.gate.leave(Instant::now());
    out
}

fn review(handle: &tauri::AppHandle, socket: &std::path::Path, id: &str, read: Read) -> Result<Value, String> {
    let shown = read(socket, id)?;
    let (tx, rx) = mpsc::channel();
    let (open, proposal) = (handle.clone(), shown.clone());
    handle
        .run_on_main_thread(move || {
            let parent = open.get_webview_window("main").and_then(|w| w.gtk_window().ok());
            let _dialog = dialog::show(parent.as_ref(), &proposal, tx);
            #[cfg(feature = "shots")]
            shots::dialog(&_dialog);
        })
        .map_err(|_| "the confirmation could not be opened".to_string())?;
    // Watch the action while the dialog is open: a correction, expiry or cancellation withdraws it.
    let choice = loop {
        match rx.recv_timeout(Duration::from_secs(1)) {
            Ok(choice) => break choice,
            Err(mpsc::RecvTimeoutError::Disconnected) => break Choice::Close,
            Err(mpsc::RecvTimeoutError::Timeout) => {
                if !approval::unchanged(socket, &shown) {
                    let _ = handle.run_on_main_thread(|| {
                        use gtk::prelude::*;
                        for window in gtk::Window::list_toplevels() {
                            if let Ok(d) = window.downcast::<gtk::Dialog>() {
                                d.response(gtk::ResponseType::Close);
                            }
                        }
                    });
                    return Err("The proposal is no longer what was shown, so the confirmation was withdrawn.".into());
                }
            }
        }
    };
    approval::settle(socket, &shown, choice)
}

fn socket_path() -> PathBuf {
    std::env::var_os("DOCKET_SOCKET")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(std::env::var_os("XDG_RUNTIME_DIR").unwrap_or_else(|| "/tmp".into())).join("docket/docketd.sock"))
}

/// The window shows its own bundled page and nothing else.
fn local(url: &tauri::Url) -> bool {
    url.scheme() == "tauri" && url.host_str() == Some("localhost")
}

const SYSTEM_LIBS: &str = "/usr/lib/x86_64-linux-gnu";

/// AMD's add-on Mesa build in /opt/amdgpu corrupted the heap of WebKit's web process as it exited (see
/// research/renaissance-p2a/GRAPHICS_STABILITY.md). Where both builds are installed, this window and the processes
/// it starts use the distribution's. The setting is per process; KIVON_UI_GL=vendor keeps the machine's default.
fn prefer_system_graphics() {
    use std::os::unix::process::CommandExt;
    let current = std::env::var("LD_LIBRARY_PATH").unwrap_or_default();
    let both = std::path::Path::new("/opt/amdgpu/lib/x86_64-linux-gnu").is_dir()
        && std::path::Path::new(SYSTEM_LIBS).join("libEGL_mesa.so.0").exists();
    if !both || current.split(':').next() == Some(SYSTEM_LIBS) || std::env::var("KIVON_UI_GL").as_deref() == Ok("vendor") {
        return;
    }
    let path = if current.is_empty() { SYSTEM_LIBS.to_string() } else { format!("{SYSTEM_LIBS}:{current}") };
    // The loader reads the variable at start, so the process is started again. Inherited descriptors stay open.
    if let Ok(exe) = std::env::current_exe() {
        let error = std::process::Command::new(exe).args(std::env::args_os().skip(1)).env("LD_LIBRARY_PATH", path).exec();
        eprintln!("docket: could not switch graphics libraries: {error}");
    }
}

fn main() {
    prefer_system_graphics(); // before anything else: the approval channel is adopted by the process that stays
    approval::adopt();
    let listener = single::hand_over(&socket_path()); // exits here if a window is already open
    let builder = tauri::Builder::default().manage(App { socket: socket_path(), gate: Gate::default() });
    #[cfg(not(feature = "shots"))]
    let builder = builder.invoke_handler(tauri::generate_handler![
        status, conversations, conversation_open, conversation_read, conversation_new, conversation_delete, conversation_scope, ask, cancel, evidence, documents, activity,
        work_cancel, notice_dismiss, action_reject, action_review, consent_review, consent_discard, endpoint::endpoint, endpoint::endpoint_save, endpoint::lookup, models, model::model_save, model::restart,
        local::import_choose, local::import_folder, local::drop_watch, local::library_info, local::library_open, shell_settings, shell_settings_save, remove::document_remove, local::import_status, local::import_cancel, local::voice_state, local::voice_command, voice::voice_diagnose, voice::voice_devices_save, voice::voice_scope, voice::voice_start, voice::voice_stop, voice::voice_test, voice::voice_test_stop, local::readiness, mail::mail_status, mail::mail_connect, mail::mail_cancel, mail::mail_disconnect
    ]);
    #[cfg(feature = "shots")]
    let builder = builder.invoke_handler(tauri::generate_handler![
        status, conversations, conversation_open, conversation_read, conversation_new, conversation_delete, conversation_scope, ask, cancel, evidence, documents, activity,
        work_cancel, notice_dismiss, action_reject, action_review, consent_review, consent_discard, endpoint::endpoint, endpoint::endpoint_save, endpoint::lookup, models, model::model_save, model::restart,
        local::import_choose, local::import_folder, local::drop_watch, local::library_info, local::library_open, shell_settings, shell_settings_save, remove::document_remove, local::import_status, local::import_cancel, local::voice_state, local::voice_command, voice::voice_diagnose, voice::voice_devices_save, voice::voice_scope, voice::voice_start, voice::voice_stop, voice::voice_test, voice::voice_test_stop, local::readiness, mail::mail_status, mail::mail_connect, mail::mail_cancel, mail::mail_disconnect, shots::shot
    ]);
    builder
        .setup(move |app| {
            let window = tauri::WebviewWindowBuilder::new(app, "main", tauri::WebviewUrl::App("index.html".into()))
                .title("Kivon")
                .inner_size(1440.0, 900.0)
                .min_inner_size(window::MIN.0, window::MIN.1)
                .on_navigation(local)
                .on_new_window(|_, _| tauri::webview::NewWindowResponse::Deny);
            #[cfg(feature = "shots")]
            let window = shots::prepare(window);
            let built = window.build()?;
            window::prepare(&built);
            let socket = app.state::<App>().socket.clone();
            let watched = built.clone();
            built.on_window_event(move |event| match event {
                tauri::WindowEvent::DragDrop(drop) => local::dragged(&socket, drop),
                tauri::WindowEvent::Resized(_) | tauri::WindowEvent::Moved(_) => window::moved(&watched),
                tauri::WindowEvent::CloseRequested { .. } | tauri::WindowEvent::Destroyed => window::keep(),
                _ => {}
            });
            background::start(app);
            voice::start_with_window(app.state::<App>().socket.clone());
            if let Some(listener) = listener {
                single::listen(app.handle().clone(), listener);
            }
            if single::wanted() == single::Ask::Talk {
                voice::talk(app.state::<App>().socket.clone());
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("the window could not be opened");
}

#[cfg(test)]
mod tests {
    #[test]
    fn only_the_bundled_page_may_be_shown() {
        assert!(super::local(&"tauri://localhost/index.html".parse().unwrap()));
        for bad in ["https://example.test/", "http://localhost/", "file:///etc/passwd", "data:text/html,x", "tauri://evil/"] {
            assert!(!super::local(&bad.parse().unwrap()), "{bad}");
        }
    }

    #[test]
    fn searched_words_cannot_add_to_the_request() {
        assert_eq!(super::conversations_path(None).unwrap(), "/v1/kernel/conversations");
        assert_eq!(super::conversations_path(Some("  ")).unwrap(), "/v1/kernel/conversations");
        assert_eq!(super::conversations_path(Some("a b&c\r\n")).unwrap(), "/v1/kernel/conversations?q=a%20b%26c");
        assert!(super::conversations_path(Some(&"x".repeat(201))).is_err());
    }
}
