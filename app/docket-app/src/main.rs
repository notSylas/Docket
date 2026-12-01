//! Docket desktop app.
//!
//! GUI toolkit choice (spike): egui/eframe. It is pure Rust, permissively
//! licensed, builds on Linux without extra system toolkits, and an
//! immediate-mode UI over a small state struct is the fastest way to prove the
//! service/worker architecture. iced and slint were considered; slint is
//! GPL/commercial licensed, so it is avoided. All UI code is in `ui.rs` and
//! only talks to `backend.rs` and `model.rs`, so the toolkit can be swapped
//! without touching the protocol or daemon.

mod backend;
mod demo;
mod model;
mod shell;
mod theme;
mod ui;

fn main() -> eframe::Result {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.iter().any(|a| a == "--help" || a == "-h") {
        println!("Docket UI prototype\n  --demo             Simulated, in-memory content. No daemon or library access.\n  --theme <name>     obsidian (default) or porcelain.\nNormal mode preserves the existing daemon connection and launch behavior.");
        return Ok(());
    }
    let demo = args.iter().any(|a| a == "--demo");
    let theme = if args
        .windows(2)
        .any(|a| a[0] == "--theme" && a[1] == "porcelain")
    {
        theme::Theme::Porcelain
    } else {
        theme::Theme::Obsidian
    };
    let options = eframe::NativeOptions {
        viewport: eframe::egui::ViewportBuilder::default()
            .with_inner_size([1440.0, 900.0])
            .with_min_inner_size([640.0, 420.0])
            .with_app_id("docket-ui-prototype")
            .with_title(if demo {
                "Docket — UI prototype · simulated"
            } else {
                "Docket"
            }),
        ..Default::default()
    };
    eframe::run_native(
        "Docket",
        options,
        Box::new(|cc| {
            let socket = if demo {
                None
            } else {
                Some(match backend::socket_path() {
                    Ok(s) => s,
                    Err(e) => {
                        eprintln!("docket-app: {e}");
                        std::process::exit(2);
                    }
                })
            };
            Ok(Box::new(ui::DocketApp::new(cc, socket, theme)))
        }),
    )
}
