//! Docket desktop app.
//!
//! GUI toolkit choice (spike): egui/eframe. It is pure Rust, permissively
//! licensed, builds on Linux without extra system toolkits, and an
//! immediate-mode UI over a small state struct is the fastest way to prove the
//! service/worker architecture. iced and slint were considered; slint is
//! GPL/commercial licensed, so it is avoided. All UI code is in `ui.rs` and
//! only talks to `backend.rs` and `model.rs`, so the toolkit can be swapped
//! without touching the protocol or daemon.

/// Presentation and acceptance-run hooks (`DOCKET_APP_*`) exist only in debug builds. In a release
/// build these macros expand to "not set" and the variable names are not compiled in at all.
#[allow(unused_macros)]
macro_rules! hook_var {
    ($name:literal) => {{
        #[cfg(debug_assertions)]
        {
            std::env::var($name)
        }
        #[cfg(not(debug_assertions))]
        {
            Err::<String, std::env::VarError>(std::env::VarError::NotPresent)
        }
    }};
}
#[allow(unused_macros)]
macro_rules! hook_var_os {
    ($name:literal) => {{
        #[cfg(debug_assertions)]
        {
            std::env::var_os($name)
        }
        #[cfg(not(debug_assertions))]
        {
            None::<std::ffi::OsString>
        }
    }};
}

mod alpha;
mod backend;
mod components;
mod evidence;
mod kernel_client;
mod model;
mod settings;
mod shell;
mod status_view;
mod theme;
mod thinking_orb;
mod ui;

/// `DOCKET_APP_SIZE=WIDTHxHEIGHT` overrides the first window size (screenshots and layout checks only).
fn initial_size() -> [f32; 2] {
    hook_var!("DOCKET_APP_SIZE")
        .ok()
        .and_then(|v| {
            let (w, h) = v.split_once('x')?;
            Some([w.parse().ok()?, h.parse().ok()?])
        })
        .unwrap_or([1440.0, 900.0])
}

fn main() -> eframe::Result {
    // SIGTERM, SIGINT and SIGHUP stop the daemon this app started before the process ends.
    if let Err(e) = docket_proto::lifecycle::install_signal_handlers() {
        eprintln!("docket-app: could not install signal handlers: {e}");
    }
    kernel_client::adopt_approval_channel();
    let options = eframe::NativeOptions {
        viewport: eframe::egui::ViewportBuilder::default()
            .with_inner_size(initial_size())
            .with_min_inner_size([640.0, 420.0])
            .with_app_id("docket")
            .with_icon(eframe::icon_data::from_png_bytes(include_bytes!("../../tauri/icons/icon.png")).unwrap_or_default())
            .with_title("Docket"),
        ..Default::default()
    };
    eframe::run_native(
        "Docket",
        options,
        Box::new(|cc| {
            let socket = match backend::socket_path() {
                Ok(s) => s,
                Err(e) => {
                    eprintln!("docket-app: {e}");
                    std::process::exit(2);
                }
            };
            Ok(Box::new(ui::DocketApp::new(cc, socket)))
        }),
    )
}
