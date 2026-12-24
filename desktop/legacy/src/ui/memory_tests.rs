//! The Memory view shows the service's reply, and forgetting takes two presses.
use super::tests::{app, draw};
use super::*;
use serde_json::json;

fn frame(a: &mut DocketApp, ctx: &egui::Context) -> String {
    draw(a, ctx, [1280.0, 1200.0], vec![]);
    draw(a, ctx, [1280.0, 1200.0], vec![])
}

fn state() -> serde_json::Value {
    json!({"enabled": true,
        "proposals": [{"id": "p1", "preview": "Save this to memory? Orion review: Friday"}],
        "records": [{"id": "m1", "statement": "Atlas testing deadline: January 20", "value": "January 20", "category": "prospective", "provenance": "you told me", "observed_ms": 1_000_000,
            "validity": "active", "current": true, "sensitivity": "project", "replaces": "Atlas testing deadline: January 15"}],
        "jobs": [{"id": "j1", "say": "Reminder: gauges", "state": "active", "open": true, "last_ms": 0, "last_outcome": ""}],
        "notices": [{"id": "n1", "text": "Reminder: valves", "at_ms": 2_000_000}]})
}

#[test]
fn memory_shows_proposals_provenance_and_history_and_tasks_show_what_is_scheduled() {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    assert!(
        !frame(&mut a, &ctx).contains("Memory"),
        "only on the kernel path"
    );
    a.actions = Some(vec![]);
    a.apply_memory(Ok(state()), false);
    a.shell.destination = Destination::Memory;
    let text = frame(&mut a, &ctx);
    for shown in [
        "Save this to memory? Orion review: Friday",
        "Accept",
        "Discard",
        "Atlas testing deadline: January 20",
        "you told me",
        "January 15",
        "Correct",
        "Forget",
    ] {
        assert!(text.contains(shown), "{shown}: {text}");
    }
    assert!(!text.contains("Confirm forget"));
    a.memory.confirming = Some("m1".into());
    assert!(frame(&mut a, &ctx).contains("Confirm forget"));
    a.memory.search = "zephyr".into();
    assert!(frame(&mut a, &ctx).contains("Nothing matches."));
    a.shell.destination = Destination::Tasks;
    let text = frame(&mut a, &ctx);
    for shown in [
        "Reminder: valves",
        "Dismiss",
        "Snooze 1 hour",
        "Reminder: gauges",
        "Pause",
        "Cancel",
    ] {
        assert!(text.contains(shown), "{shown}: {text}");
    }
}
