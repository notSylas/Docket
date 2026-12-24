//! Home shows the service's own account of what is on, and says plainly when nothing is encrypted.
use super::tests::{app, draw};
use super::*;
use serde_json::json;

fn frame(a: &mut DocketApp, ctx: &egui::Context) -> String {
    draw(a, ctx, [1280.0, 1400.0], vec![]);
    draw(a, ctx, [1280.0, 1400.0], vec![])
}

#[test]
fn home_shows_capabilities_as_the_service_reports_them_and_discloses_storage() {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    assert!(
        !frame(&mut a, &ctx).contains("Home"),
        "only on the kernel path"
    );
    a.actions = Some(vec![]);
    let dir = std::env::temp_dir().join(format!("docket-home-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    let about = |encrypted: bool| {
        json!({"data_dir": dir, "encrypted": encrypted, "memory_enabled": true, "saved": 2, "model": "qwen4",
        "capabilities": [{"name": "Email", "state": "simulated", "note": "A made-up mailbox."}, {"name": "Browser", "state": "off", "note": "Not started."}],
        "never": ["send real email"]})
    };
    a.apply_about(Ok(about(false)));
    assert_eq!(
        a.shell.destination,
        Destination::Home,
        "first time on this folder"
    );
    let text = frame(&mut a, &ctx);
    for shown in [
        "Getting started",
        "Test data",
        "A made-up mailbox.",
        "Off",
        "Docket does not: send real email.",
        "Stored without encryption",
        "2 saved entries",
    ] {
        assert!(text.contains(shown), "{shown}: {text}");
    }
    a.apply_about(Ok(about(true)));
    let text = frame(&mut a, &ctx);
    assert!(
        text.contains("are encrypted") && !text.contains("Stored without encryption"),
        "{text}"
    );
    // Later starts stay where the user is.
    let mut again = app(&ctx);
    again.actions = Some(vec![]);
    again.apply_about(Ok(about(false)));
    assert_eq!(again.shell.destination, Destination::Assistant);
    let _ = std::fs::remove_dir_all(&dir);
}
