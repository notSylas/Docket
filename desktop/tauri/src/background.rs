//! Closing the window keeps the assistant: the window is hidden, a tray icon opens it again or quits, and what comes
//! due is announced from here, not from the page, which may be hidden.
use crate::{daemon, local, voice, App};
use std::collections::HashSet;
use std::path::PathBuf;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{Manager, WindowEvent};

/// A notice older than this at start was there to be read before; it is listed under Activity.
const RECENT_MS: u64 = 5 * 60 * 1000;

pub fn start(app: &tauri::App) {
    watch(app.state::<App>().socket.clone());
    // Without a tray icon a hidden window could not be brought back or quit, so closing then closes.
    if let Err(e) = tray(app) {
        eprintln!("docket: no tray icon, so closing the window quits: {e}");
        return;
    }
    let Some(window) = app.get_webview_window("main") else { return };
    let hidden = window.clone();
    let told = std::sync::atomic::AtomicBool::new(false);
    window.on_window_event(move |event| {
        let WindowEvent::CloseRequested { api, .. } = event else { return };
        api.prevent_close();
        let _ = hidden.hide();
        // A closed window never leaves the microphone on.
        tauri::async_runtime::spawn(async { let _ = voice::voice_stop().await; });
        if !told.swap(true, std::sync::atomic::Ordering::Relaxed) {
            let _ = local::notify("Still running so reminders reach you. The microphone is off. Open or quit from the icon at the top of the screen.".into());
        }
    });
}

fn tray(app: &tauri::App) -> tauri::Result<()> {
    let open = MenuItem::with_id(app, "open", "Open Kivon", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit Kivon (reminders stop)", true, None::<&str>)?;
    let mut tray = TrayIconBuilder::with_id("kivon")
        .tooltip("Kivon")
        .menu(&Menu::with_items(app, &[&open, &quit])?)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "open" => {
                if let Some(w) = app.get_webview_window("main") {
                    let _ = w.show();
                    let _ = w.set_focus();
                }
            }
            "quit" => {
                crate::window::keep();
                let app = app.clone();
                tauri::async_runtime::spawn(async move {
                    let _ = voice::voice_stop().await;
                    app.exit(0);
                });
            }
            _ => {}
        });
    if let Some(icon) = app.default_window_icon() {
        tray = tray.icon(icon.clone());
    }
    tray.build(app)?;
    Ok(())
}

fn watch(socket: PathBuf) {
    let started = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.as_millis() as u64);
    std::thread::spawn(move || {
        let mut seen = HashSet::new();
        loop {
            if let Ok(memory) = daemon::call(&socket, "GET", "/v1/kernel/memory?session_id=local", None) {
                for n in memory["notices"].as_array().into_iter().flatten() {
                    let (Some(id), Some(text)) = (n["id"].as_str(), n["text"].as_str()) else { continue };
                    if seen.insert(id.to_string()) && n["at_ms"].as_u64().unwrap_or(started) + RECENT_MS >= started {
                        let _ = local::notify(text.to_string()); // it stays listed under Activity either way
                    }
                }
            }
            crate::window::keep();
            std::thread::sleep(Duration::from_secs(10));
        }
    });
}
