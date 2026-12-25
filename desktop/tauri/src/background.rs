//! Closing the window keeps the assistant: the window is hidden, a tray icon opens it again or quits, and what comes
//! due is announced from here, not from the page, which may be hidden. The tray also shows when the microphone is heard,
//! on every screen and with the window closed.
use crate::{daemon, local, prefs, voice, window, App};
use serde_json::{json, Value};
use std::collections::HashSet;
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tauri::image::Image;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{TrayIcon, TrayIconBuilder};
use tauri::{Manager, WindowEvent, Wry};

/// A notice older than this at start was there to be read before; it is listed under Activity.
const RECENT_MS: u64 = 5 * 60 * 1000;
/// The tray follows the microphone this closely.
const TICK: Duration = Duration::from_millis(500);
/// Ticks between looks for something due.
const NOTICES_EVERY: u32 = 20;
/// Looks in a row without a service after which a hidden window quits: it has nothing left to announce.
const GONE_LOOKS: u32 = 3;

pub fn start(app: &tauri::App) {
    let socket = app.state::<App>().socket.clone();
    // Without a tray icon a hidden window could not be brought back or quit, so closing then closes.
    let tray = match tray(app) {
        Ok(tray) => Some(tray),
        Err(e) => {
            eprintln!("docket: no tray icon, so closing the window quits: {e}");
            None
        }
    };
    let close_hides = tray.is_some();
    watch(app.handle().clone(), socket, tray);
    let Some(window) = app.get_webview_window("main") else { return };
    // the dock and the window switcher read the icon from the window itself
    if let Some(icon) = app.default_window_icon() {
        let _ = window.set_icon(icon.clone());
    }
    if !close_hides {
        return;
    }
    let hidden = window.clone();
    let told = std::sync::atomic::AtomicBool::new(false);
    window.on_window_event(move |event| {
        let WindowEvent::CloseRequested { api, .. } = event else { return };
        api.prevent_close();
        let _ = hidden.hide();
        // A closed window never leaves the microphone on.
        // Only what was confirmed is claimed; a microphone that could not be turned off is said every time.
        let first = !told.swap(true, std::sync::atomic::Ordering::Relaxed);
        std::thread::spawn(move || {
            let off = voice::quiet().is_ok();
            if first || !off {
                let _ = local::notify(closing_words(off).into());
            }
        });
    });
}

fn closing_words(microphone_off: bool) -> &'static str {
    if microphone_off {
        "Still running so reminders reach you. The microphone is off. Open or quit from the icon at the top of the screen."
    } else {
        "Voice could not be turned off: the microphone may still be listening. Open Kivon, or stop the voice program where you started it."
    }
}

/// Bring the window back, from wherever it went.
pub fn show(app: &tauri::AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

pub fn quit(app: &tauri::AppHandle) {
    window::keep();
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let _ = crate::work(|| {
            if voice::quiet().is_err() {
                let _ = local::notify(closing_words(false).into());
            }
            Ok(())
        })
        .await;
        app.exit(0);
    });
}

/// The parts of the tray that change.
struct Tray {
    icon: TrayIcon<Wry>,
    plain: Option<Image<'static>>,
    heard: MenuItem<Wry>,
    mute: MenuItem<Wry>,
}

fn tray(app: &tauri::App) -> tauri::Result<Tray> {
    let heard = MenuItem::with_id(app, "heard", Mic::Off.words(), false, None::<&str>)?;
    let talk = MenuItem::with_id(app, "talk", "Talk to Kivon", true, None::<&str>)?;
    let mute = MenuItem::with_id(app, "mute", "Turn microphone off", false, None::<&str>)?;
    let open = MenuItem::with_id(app, "open", "Open Kivon", true, None::<&str>)?;
    let quit_item = MenuItem::with_id(app, "quit", "Quit Kivon (reminders stop)", true, None::<&str>)?;
    let mut builder = TrayIconBuilder::with_id("kivon")
        .tooltip("Kivon")
        .menu(&Menu::with_items(app, &[&heard, &talk, &mute, &open, &quit_item])?)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "open" => show(app),
            "talk" => {
                show(app);
                voice::talk(app.state::<App>().socket.clone());
            }
            // Stopping the program closes the microphone; one started elsewhere can only be asked to stop listening.
            "mute" => {
                tauri::async_runtime::spawn(async {
                    let _ = crate::work(voice::quiet).await;
                });
            }
            "quit" => quit(app),
            _ => {}
        });
    let plain = app.default_window_icon().map(|i| Image::new_owned(i.rgba().to_vec(), i.width(), i.height()));
    if let Some(icon) = &plain {
        builder = builder.icon(icon.clone());
    }
    let icon = builder.build(app)?;
    Ok(Tray { icon, plain, heard, mute })
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Mic {
    Off,
    /// The voice program is running and takes nothing until asked.
    Ready,
    /// What is said now is being listened to.
    Live,
}

impl Mic {
    fn of(state: &Value) -> Mic {
        if state["running"] != json!(true) {
            return Mic::Off;
        }
        if matches!(state["state"].as_str(), Some("disabled")) || state["mode"] == json!("off") {
            return Mic::Off;
        }
        // A level is published only while what is captured is listened to; wake and continuous modes always listen.
        let live = state["level_db"].is_number() || state["state"] == json!("activated") || matches!(state["mode"].as_str(), Some("wake" | "continuous"));
        if live { Mic::Live } else { Mic::Ready }
    }

    fn words(self) -> &'static str {
        match self {
            Mic::Off => "Microphone: off",
            Mic::Ready => "Microphone: not listening",
            Mic::Live => "Microphone: LISTENING",
        }
    }
}

/// The icon with a red dot in its lower right corner.
fn dotted(rgba: &[u8], width: u32, height: u32) -> Vec<u8> {
    let mut out = rgba.to_vec();
    let radius = f64::from(width.min(height)) * 0.27;
    let (cx, cy) = (f64::from(width) - radius, f64::from(height) - radius);
    for (i, pixel) in out.chunks_exact_mut(4).enumerate() {
        let (x, y) = ((i as u32 % width.max(1)) as f64 + 0.5, (i as u32 / width.max(1)) as f64 + 0.5);
        if (x - cx).hypot(y - cy) <= radius {
            pixel.copy_from_slice(&[0xe5, 0x39, 0x35, 0xff]);
        }
    }
    out
}

fn draw(tray: &Tray, mic: Mic) {
    let _ = tray.heard.set_text(mic.words());
    let _ = tray.mute.set_enabled(mic != Mic::Off);
    // The words beside the icon are what Linux shows where other systems show a tooltip.
    let _ = tray.icon.set_title((mic == Mic::Live).then_some("Listening"));
    if let Some(plain) = &tray.plain {
        let icon = if mic == Mic::Live { Image::new_owned(dotted(plain.rgba(), plain.width(), plain.height()), plain.width(), plain.height()) } else { plain.clone() };
        let _ = tray.icon.set_icon(Some(icon));
    }
}

/// A short sound with a reminder, from the desktop's own sound theme.
fn chime() {
    let Some(program) = ["/usr/bin/canberra-gtk-play", "/bin/canberra-gtk-play"].into_iter().find(|p| Path::new(p).is_file()) else { return };
    if let Ok(mut child) = std::process::Command::new(program).args(["-i", "message-new-instant", "-d", "Kivon reminder"]).spawn() {
        std::thread::spawn(move || child.wait());
    }
}

fn watch(app: tauri::AppHandle, socket: PathBuf, tray: Option<Tray>) {
    let started = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.as_millis() as u64);
    std::thread::spawn(move || {
        let (mut seen, mut shown, mut tick) = (HashSet::new(), Mic::Off, 0u32);
        let mut gone = 0;
        loop {
            if let Some(tray) = &tray {
                let mic = Mic::of(&local::current_state());
                if mic != shown {
                    draw(tray, mic);
                    shown = mic;
                }
            }
            if tick % NOTICES_EVERY == 0 {
                window::keep();
                gone = if UnixStream::connect(&socket).is_ok() { 0 } else { gone + 1 };
                let hidden = app.get_webview_window("main").and_then(|w| w.is_visible().ok()) == Some(false);
                if gone >= GONE_LOOKS && hidden {
                    quit(&app);
                    return;
                }
                if let Ok(memory) = daemon::call(&socket, "GET", "/v1/kernel/memory?session_id=local", None) {
                    let mut due = false;
                    for n in memory["notices"].as_array().into_iter().flatten() {
                        let (Some(id), Some(text)) = (n["id"].as_str(), n["text"].as_str()) else { continue };
                        if seen.insert(id.to_string()) && n["at_ms"].as_u64().unwrap_or(started) + RECENT_MS >= started {
                            due = true;
                            let _ = local::notify(text.to_string()); // it stays listed under Activity either way
                        }
                    }
                    if due && prefs::settings()["notify_sound"] == json!(true) {
                        chime();
                    }
                }
            }
            tick = tick.wrapping_add(1);
            std::thread::sleep(TICK);
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_tray_says_live_whenever_speech_would_be_heard() {
        let at = |v: Value| Mic::of(&v);
        assert_eq!(at(json!({"running": false})), Mic::Off);
        assert_eq!(at(json!({"running": true, "state": "standby", "mode": "ptt"})), Mic::Ready);
        assert_eq!(at(json!({"running": true, "state": "standby", "mode": "ptt", "level_db": -40})), Mic::Live);
        assert_eq!(at(json!({"running": true, "state": "activated", "mode": "ptt"})), Mic::Live);
        assert_eq!(at(json!({"running": true, "state": "standby", "mode": "wake"})), Mic::Live);
        assert_eq!(at(json!({"running": true, "state": "disabled", "mode": "wake"})), Mic::Off);
    }

    #[test]
    fn the_dot_marks_one_corner_and_leaves_the_rest() {
        let out = dotted(&[0u8; 16 * 16 * 4], 16, 16);
        assert_eq!(&out[..4], [0, 0, 0, 0]);
        let near_corner = (12 * 16 + 12) * 4;
        assert_eq!(&out[near_corner..near_corner + 4], [0xe5, 0x39, 0x35, 0xff]);
    }
}
