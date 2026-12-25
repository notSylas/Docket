//! The window itself: a size that fits the screen and is remembered, text that can be made larger, and a right-click menu
//! with only what suits an application (copy and paste, not "reload").
use crate::prefs;
use serde_json::{json, Value};
use std::sync::Mutex;
use tauri::{LogicalPosition, LogicalSize, Manager, WebviewWindow};

const WIDTH: f64 = 1440.0;
const HEIGHT: f64 = 900.0;
pub const MIN: (f64, f64) = (640.0, 520.0);

/// Where the window is now, if it has moved since that was last written down.
static MOVED: Mutex<Option<Value>> = Mutex::new(None);

/// A screen, in the units the window is sized in.
#[derive(Clone, Copy)]
struct Screen {
    x: f64,
    y: f64,
    width: f64,
    height: f64,
}

/// The size and place to open at. A saved place is used only while a screen still shows the window's title bar.
fn place(saved: &Value, screens: &[Screen]) -> ((f64, f64), Option<(f64, f64)>) {
    let first = screens.first().copied().unwrap_or(Screen { x: 0.0, y: 0.0, width: WIDTH, height: HEIGHT });
    let at = saved["x"].as_f64().zip(saved["y"].as_f64());
    let home = at.and_then(|(x, y)| screens.iter().copied().find(|s| x >= s.x && x < s.x + s.width - 100.0 && y >= s.y && y < s.y + s.height - 100.0));
    let room = home.unwrap_or(first);
    let fit = |wanted: Option<f64>, usual: f64, room: f64, least: f64| wanted.unwrap_or(usual.min(room * 0.92)).min(room).max(least);
    let size = (fit(saved["width"].as_f64(), WIDTH, room.width, MIN.0), fit(saved["height"].as_f64(), HEIGHT, room.height, MIN.1));
    (size, home.and(at))
}

pub fn restore(window: &WebviewWindow) {
    let screens: Vec<Screen> = window
        .available_monitors()
        .unwrap_or_default()
        .iter()
        .map(|m| {
            let scale = m.scale_factor();
            let (at, size) = (m.position().to_logical::<f64>(scale), m.size().to_logical::<f64>(scale));
            Screen { x: at.x, y: at.y, width: size.width, height: size.height }
        })
        .collect();
    let saved = prefs::noted("window");
    let ((width, height), at) = place(&saved, &screens);
    if !screens.is_empty() {
        let _ = window.set_size(LogicalSize::new(width, height));
    }
    if let Some((x, y)) = at {
        let _ = window.set_position(LogicalPosition::new(x, y));
    }
    if saved["maximized"] == json!(true) {
        let _ = window.maximize();
    }
    let _ = window.set_zoom(prefs::settings()["zoom"].as_f64().unwrap_or(1.0));
}

/// Note where the window is. The size and place of a maximized window are not kept, so that un-maximizing still works.
pub fn moved(window: &WebviewWindow) {
    if window.is_minimized().unwrap_or(false) || !window.is_visible().unwrap_or(false) {
        return;
    }
    let Ok(scale) = window.scale_factor() else { return };
    let mut held = MOVED.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
    let mut now = held.clone().unwrap_or_else(|| prefs::noted("window"));
    if !now.is_object() {
        now = json!({});
    }
    let maximized = window.is_maximized().unwrap_or(false);
    now["maximized"] = json!(maximized);
    if !maximized {
        if let Ok(size) = window.inner_size() {
            let size = size.to_logical::<f64>(scale);
            (now["width"], now["height"]) = (json!(size.width), json!(size.height));
        }
        if let Ok(at) = window.outer_position() {
            let at = at.to_logical::<f64>(scale);
            (now["x"], now["y"]) = (json!(at.x), json!(at.y));
        }
    }
    *held = Some(now);
}

/// Write down the last place noted. Dragging a window reports it many times a second, so this is done now and then.
pub fn keep() {
    if let Some(now) = MOVED.lock().unwrap_or_else(std::sync::PoisonError::into_inner).take() {
        prefs::note("window", now);
    }
}

/// The next zoom level for a key, or none if the key is not about zoom.
fn zoomed(key: gtk::gdk::keys::Key, now: f64) -> Option<f64> {
    use gtk::gdk::keys::constants as k;
    let next = match key {
        k::plus | k::equal | k::KP_Add => now + 0.1,
        k::minus | k::KP_Subtract => now - 0.1,
        k::_0 | k::KP_0 => 1.0,
        _ => return None,
    };
    Some((next.clamp(0.7, 2.0) * 10.0).round() / 10.0)
}

fn zoom_keys(window: &WebviewWindow) {
    use gtk::prelude::*;
    let Ok(gtk_window) = window.gtk_window() else { return };
    let page = window.clone();
    gtk_window.connect_key_press_event(move |_, event| {
        let held = event.state();
        if !held.contains(gtk::gdk::ModifierType::CONTROL_MASK) || held.contains(gtk::gdk::ModifierType::MOD1_MASK) {
            return gtk::glib::Propagation::Proceed;
        }
        let Some(next) = zoomed(event.keyval(), prefs::settings()["zoom"].as_f64().unwrap_or(1.0)) else {
            return gtk::glib::Propagation::Proceed;
        };
        if page.set_zoom(next).is_ok() {
            let mut change = serde_json::Map::new();
            change.insert("zoom".into(), json!(next));
            let _ = prefs::save(&change);
        }
        gtk::glib::Propagation::Stop
    });
}

fn plain_menu(window: &WebviewWindow) {
    use webkit2gtk::{ContextMenuAction as A, ContextMenuExt, ContextMenuItemExt, WebViewExt};
    let _ = window.with_webview(|page| {
        page.inner().connect_context_menu(|_, menu, _, _| {
            for item in menu.items() {
                let kept = matches!(item.stock_action(), A::Copy | A::Cut | A::Paste | A::PasteAsPlainText | A::Delete | A::SelectAll | A::CopyLinkToClipboard) || item.is_separator();
                if !kept {
                    menu.remove(&item);
                }
            }
            // With nothing left to offer, no menu is shown at all.
            menu.items().iter().all(ContextMenuItemExt::is_separator)
        });
    });
}

pub fn prepare(window: &WebviewWindow) {
    restore(window);
    zoom_keys(window);
    plain_menu(window);
}

/// Set the size of text and everything else from the settings.
pub fn apply_zoom(handle: &tauri::AppHandle) {
    if let Some(window) = handle.get_webview_window("main") {
        let _ = window.set_zoom(prefs::settings()["zoom"].as_f64().unwrap_or(1.0));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const LAPTOP: Screen = Screen { x: 0.0, y: 0.0, width: 1280.0, height: 720.0 };

    #[test]
    fn the_window_fits_the_screen_and_a_lost_position_is_forgotten() {
        let ((w, h), at) = place(&Value::Null, &[LAPTOP]);
        assert!(w <= 1280.0 && h <= 720.0 && at.is_none());
        let saved = json!({"width": 900, "height": 600, "x": 100, "y": 50});
        assert_eq!(place(&saved, &[LAPTOP]), ((900.0, 600.0), Some((100.0, 50.0))));
        // It was on a second screen that is gone.
        let gone = json!({"width": 3000, "height": 2000, "x": 2500, "y": 50});
        assert_eq!(place(&gone, &[LAPTOP]), ((1280.0, 720.0), None));
    }

    #[test]
    fn zoom_stays_within_bounds() {
        use gtk::gdk::keys::constants as k;
        assert_eq!(zoomed(k::plus, 1.0), Some(1.1));
        assert_eq!(zoomed(k::minus, 0.7), Some(0.7));
        assert_eq!(zoomed(k::_0, 1.6), Some(1.0));
        assert_eq!(zoomed(k::a, 1.0), None);
    }
}
