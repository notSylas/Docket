//! Test builds only (`--features shots`): run a script in the real window against the real daemon, save pictures of this
//! window and its dialog, and answer the dialog. None of this exists in the build the launcher makes.
use gtk::prelude::*;

#[tauri::command]
pub fn shot(window: tauri::WebviewWindow, name: String, note: String) {
    use webkit2gtk::{SnapshotOptions, SnapshotRegion, WebViewExt};
    println!("kivon-shot {name} {note}");
    if name == "done" {
        window.app_handle().exit(0);
        return;
    }
    if note != "null" {
        return;
    }
    let Ok(out) = std::env::var("KIVON_SHOTS") else { return };
    if name.is_empty() || !name.chars().all(|c| c.is_ascii_alphanumeric() || c == '-') {
        return;
    }
    let path = format!("{out}/{name}.png");
    let _ = window.with_webview(move |p| {
        p.inner().snapshot(SnapshotRegion::Visible, SnapshotOptions::NONE, None::<&webkit2gtk::gio::Cancellable>, move |r| {
            if let (Ok(surface), Ok(mut file)) = (r, std::fs::File::create(&path)) {
                let _ = surface.write_to_png(&mut file);
            }
        });
    });
}

use tauri::Manager;

pub fn prepare<'a, R: tauri::Runtime, M: tauri::Manager<R>>(window: tauri::WebviewWindowBuilder<'a, R, M>) -> tauri::WebviewWindowBuilder<'a, R, M> {
    let size = std::env::var("KIVON_SIZE").ok().and_then(|v| v.split_once('x').and_then(|(w, h)| Some((w.parse::<f64>().ok()?, h.parse::<f64>().ok()?))));
    let window = match size {
        Some((w, h)) => window.inner_size(w, h),
        None => window,
    };
    match std::env::var("KIVON_SCRIPT").ok().and_then(|p| std::fs::read_to_string(p).ok()) {
        Some(script) => window.initialization_script(script),
        None => window,
    }
}

/// `KIVON_CONFIRM=approve|reject|early|close`: answer the dialog after picturing it. `early` presses Approve at once.
pub fn dialog(dialog: &gtk::Dialog) {
    // A comma-separated list, one answer per dialog opened; `wait` leaves the dialog alone.
    static OPENED: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
    let Ok(plan) = std::env::var("KIVON_CONFIRM") else { return };
    let turn = OPENED.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
    let Some(how) = plan.split(',').nth(turn).map(String::from) else { return };
    println!("kivon-dialog opened {how}");
    let dialog = dialog.clone();
    let after = std::time::Duration::from_millis(if how == "early" { 100 } else { 1800 });
    gtk::glib::timeout_add_local_once(after, move || {
        let button = |r| dialog.widget_for_response(r);
        if let Ok(out) = std::env::var("KIVON_SHOTS") {
            let (w, h) = (dialog.allocated_width(), dialog.allocated_height());
            if let Ok(surface) = cairo::ImageSurface::create(cairo::Format::ARgb32, w, h) {
                if let Ok(cr) = cairo::Context::new(&surface) {
                    dialog.draw(&cr);
                    if let Ok(mut file) = std::fs::File::create(format!("{out}/native-dialog-{turn}.png")) {
                        let _ = surface.write_to_png(&mut file);
                    }
                }
            }
        }
        if how == "wait" {
            return;
        }
        let response = match how.as_str() {
            "approve" | "early" => gtk::ResponseType::Accept,
            "reject" => gtk::ResponseType::Reject,
            _ => gtk::ResponseType::Close,
        };
        // Through the button itself, so an insensitive one does nothing, as for a person.
        match button(response) {
            Some(b) => {
                let armed = b.is_sensitive();
                println!("kivon-dialog {how} armed={armed}");
                if armed {
                    b.activate();
                }
            }
            None => dialog.response(response),
        }
        if how == "early" {
            let dialog = dialog.clone();
            gtk::glib::timeout_add_local_once(std::time::Duration::from_millis(1500), move || dialog.response(gtk::ResponseType::Close));
        }
    });
}
