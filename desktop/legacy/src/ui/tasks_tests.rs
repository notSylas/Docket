//! The Tasks view shows the service's reply and nothing else.
use super::tests::{app, draw};
use super::*;
use crate::kernel_client::WorkTask;
use serde_json::json;

fn task(state: &str, extra: serde_json::Value) -> WorkTask {
    let mut v = json!({"id": format!("w-{state}"), "number": 2, "title": "Project check", "goal": "Check the Orchard figures", "state": state,
        "status": format!("status of {state}"), "created_ms": 1_000_000, "updated_ms": 2_000_000, "can": {"cancel": false, "pause": false, "resume": false},
        "steps": [{"id": "s1", "title": "Find the project", "state": "done", "note": "Found Orchard."}, {"id": "s2", "title": "Compare the figures", "state": "pending", "note": ""}]});
    for (k, x) in extra.as_object().unwrap() {
        v[k] = x.clone();
    }
    WorkTask::read(&v)
}

/// An app on the kernel path with these tasks, on the Tasks view with the first one open.
fn showing(ctx: &egui::Context, list: Vec<WorkTask>) -> DocketApp {
    let mut a = app(ctx);
    a.actions = Some(vec![]);
    a.shell.destination = Destination::Tasks;
    a.tasks.selected = list.first().map(|t| t.id.clone());
    a.apply_work(Ok((list, None)), false);
    a
}

fn frame(a: &mut DocketApp, ctx: &egui::Context) -> String {
    draw(a, ctx, [1280.0, 1200.0], vec![]);
    draw(a, ctx, [1280.0, 1200.0], vec![])
}

#[test]
fn the_view_and_its_entry_exist_only_on_the_kernel_path() {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    a.shell.destination = Destination::Tasks;
    assert!(!frame(&mut a, &ctx).contains("Tasks"));
    assert_eq!(a.shell.destination, Destination::Assistant);
    a.actions = Some(vec![]);
    assert!(frame(&mut a, &ctx).contains("Tasks"));
    a.shell.destination = Destination::Tasks;
    assert!(frame(&mut a, &ctx).contains("No tasks yet"));
}

#[test]
fn a_task_shows_its_steps_result_sources_and_history_without_controls() {
    let ctx = egui::Context::default();
    let mut a = showing(
        &ctx,
        vec![task(
            "completed",
            json!({"result": "Both figures agree.", "evidence": ["lease.md"]}),
        )],
    );
    let text = frame(&mut a, &ctx);
    for shown in [
        "Project check",
        "Check the Orchard figures",
        "status of completed",
        "Completed steps",
        "Found Orchard.",
        "Pending steps",
        "Compare the figures",
        "Both figures agree.",
        "lease.md",
        "Created ",
        "Last updated ",
    ] {
        assert!(text.contains(shown), "{shown}: {text}");
    }
    for absent in [
        "Cancel task",
        "Pause",
        "Resume",
        "Review in Actions",
        "waiting",
        "%",
    ] {
        assert!(
            !text.split("Service:").next().unwrap().contains(absent),
            "{absent}: {text}"
        );
    }
}

#[test]
fn buttons_follow_what_the_service_allows_and_the_entry_marks_waiting_tasks() {
    let ctx = egui::Context::default();
    let asking = task(
        "waiting_clarification",
        json!({"question": {"choices": ["Orchard North", "Orchard South"]}, "can": {"cancel": true, "pause": false, "resume": false}}),
    );
    let mut a = showing(&ctx, vec![asking]);
    let text = frame(&mut a, &ctx);
    for shown in ["Orchard North", "Orchard South", "Cancel task", "1 waiting"] {
        assert!(text.contains(shown), "{shown}: {text}");
    }
    assert!(
        !text.contains("Pause") && !text.contains("Resume") && !text.contains("Review in Actions"),
        "{text}"
    );
    a.apply_work(Ok((vec![task("paused", json!({"error": "Stopped by a restart.", "can": {"cancel": true, "pause": false, "resume": true}}))], Some("I've paused it.".into()))), true);
    a.tasks.selected = Some("w-paused".into());
    let text = frame(&mut a, &ctx);
    assert!(
        text.contains("Resume")
            && text.contains("Stopped by a restart.")
            && text.contains("I've paused it.")
            && !text.contains("1 waiting"),
        "{text}"
    );
}

#[test]
fn approval_is_only_a_way_to_the_actions_panel() {
    let ctx = egui::Context::default();
    let mut a = showing(
        &ctx,
        vec![task(
            "waiting_approval",
            json!({"action": {"id": "act-1", "tool": "t", "target": "reports/a.md", "state": "awaiting_approval", "report": "Nothing has changed."}}),
        )],
    );
    let text = frame(&mut a, &ctx);
    assert!(
        text.contains("reports/a.md")
            && text.contains("Review in Actions")
            && text.contains("1 waiting"),
        "{text}"
    );
    assert!(
        !text.contains("Approve") && !text.contains("Reject"),
        "{text}"
    );
    // Click it where it was drawn.
    let at = draw_positions(&mut a, &ctx, "Review in Actions");
    let press = |pressed| egui::Event::PointerButton {
        pos: at,
        button: egui::PointerButton::Primary,
        pressed,
        modifiers: Default::default(),
    };
    draw(
        &mut a,
        &ctx,
        [1280.0, 1200.0],
        vec![egui::Event::PointerMoved(at), press(true)],
    );
    draw(&mut a, &ctx, [1280.0, 1200.0], vec![press(false)]);
    assert!(a.actions_open && a.shell.destination == Destination::Assistant);
    assert!(a.deciding.is_empty());
}

fn draw_positions(a: &mut DocketApp, ctx: &egui::Context, label: &str) -> egui::Pos2 {
    fn find(shape: &egui::epaint::Shape, label: &str) -> Option<egui::Pos2> {
        match shape {
            egui::epaint::Shape::Text(t) if t.galley.job.text == label => {
                Some(t.galley.rect.translate(t.pos.to_vec2()).center())
            }
            egui::epaint::Shape::Vec(v) => v.iter().find_map(|s| find(s, label)),
            _ => None,
        }
    }
    let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1280.0, 1200.0));
    let mut out = ctx.run_ui(
        egui::RawInput {
            screen_rect: Some(screen),
            ..Default::default()
        },
        |ui| a.render(ui),
    );
    out.textures_delta.clear();
    out.shapes
        .iter()
        .find_map(|s| find(&s.shape, label))
        .expect("button drawn")
}

#[test]
fn a_failed_read_keeps_the_last_reply_and_says_so() {
    let ctx = egui::Context::default();
    let mut a = showing(&ctx, vec![task("running", json!({}))]);
    a.apply_work(Err("Could not reach the assistant.".into()), false);
    let text = frame(&mut a, &ctx);
    assert!(
        text.contains("out of date") && text.contains("Project check"),
        "{text}"
    );
}
