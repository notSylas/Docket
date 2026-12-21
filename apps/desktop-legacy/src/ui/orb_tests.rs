//! Native Assistant activity: use the existing event boundary, never a backend.
use super::tests::{app, draw};
use super::*;
use std::time::Duration;

fn frame(a: &mut DocketApp, ctx: &egui::Context, time: f64) -> egui::FullOutput {
    let mut out = ctx.run_ui(
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(720.0, 720.0),
            )),
            time: Some(time),
            ..Default::default()
        },
        |ui| a.render(ui),
    );
    out.textures_delta.clear();
    out
}

fn texts(output: &egui::FullOutput) -> Vec<(String, egui::Rect)> {
    fn walk(shape: &egui::Shape, clip: egui::Rect, out: &mut Vec<(String, egui::Rect)>) {
        match shape {
            egui::Shape::Text(t) => {
                let rect = t.galley.rect.translate(t.pos.to_vec2());
                if clip.expand(0.5).contains_rect(rect) {
                    out.push((t.galley.job.text.clone(), rect));
                }
            }
            egui::Shape::Vec(v) => {
                for shape in v {
                    walk(shape, clip, out);
                }
            }
            _ => {}
        }
    }
    let mut text = Vec::new();
    for shape in &output.shapes {
        walk(&shape.shape, shape.clip_rect, &mut text);
    }
    text
}

#[test]
fn orb_maps_only_reported_events_and_resets_to_working_for_the_next_question() {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    a.begin_question().unwrap();
    assert_eq!(
        assistant_activity(a.activity_phase, false),
        (OrbState::Working, "Working…")
    );
    for (phase, state) in [
        (Phase::Retrieving, OrbState::Searching),
        (Phase::Reading, OrbState::Working),
        (Phase::Answering, OrbState::Generating),
        (Phase::Validating, OrbState::Working),
        (Phase::Done, OrbState::Completed),
    ] {
        a.apply_event(Event::Phase(phase), 0);
        assert_eq!(assistant_activity(a.activity_phase, false).0, state);
        let label = draw(&mut a, &ctx, [720.0, 720.0], vec![]);
        assert!(label.contains(phase.label()), "{label}");
    }
    a.apply_event(Event::Answer(Box::default(), 0.2), 0);
    a.input = "Next question".into();
    a.begin_question().unwrap();
    assert_eq!(a.activity_phase, None);
    assert_eq!(
        assistant_activity(a.activity_phase, false).0,
        OrbState::Working
    );
}

#[test]
fn orb_stop_completion_failure_and_reduced_motion_remove_animation_repaints() {
    for theme in [Theme::Obsidian, Theme::Porcelain] {
        for end in ["stop", "done", "answer", "cancelled", "failed", "reduced"] {
            let ctx = egui::Context::default();
            theme.apply(&ctx);
            let mut a = app(&ctx);
            a.shell.theme = theme;
            a.begin_question().unwrap();
            a.apply_event(Event::Phase(Phase::Answering), 0);
            let mut delay = Duration::MAX;
            for i in 0..5 {
                delay = frame(&mut a, &ctx, f64::from(i) * 0.1).viewport_output
                    [&egui::ViewportId::ROOT]
                    .repaint_delay;
            }
            assert!(delay <= Duration::from_millis(33));
            match end {
                "stop" => a.stop(),
                "done" => a.apply_event(Event::Phase(Phase::Done), 0),
                "answer" => a.apply_event(Event::Answer(Box::default(), 0.2), 0),
                "cancelled" => a.apply_event(Event::Cancelled, 0),
                "failed" => a.apply_event(Event::AskFailed("Fixture failure".into()), 0),
                "reduced" => a.shell.reduced_motion = true,
                _ => unreachable!(),
            }
            for i in 5..10 {
                delay = frame(&mut a, &ctx, f64::from(i) * 0.1).viewport_output
                    [&egui::ViewportId::ROOT]
                    .repaint_delay;
            }
            // Existing status freshness still refreshes at 1 Hz; the orb does not.
            assert!(
                delay >= Duration::from_millis(500),
                "{theme:?} {end}: {delay:?}"
            );
        }
    }
}

#[test]
fn orb_phase_changes_do_not_move_conversation_or_stop_at_720_in_both_themes() {
    for theme in [Theme::Obsidian, Theme::Porcelain] {
        let ctx = egui::Context::default();
        theme.apply(&ctx);
        let mut a = app(&ctx);
        a.shell.theme = theme;
        a.begin_question().unwrap();
        let mut baseline = None;
        for (i, phase) in [
            None,
            Some(Phase::Retrieving),
            Some(Phase::Reading),
            Some(Phase::Answering),
            Some(Phase::Validating),
            Some(Phase::Done),
        ]
        .into_iter()
        .enumerate()
        {
            if let Some(phase) = phase {
                a.apply_event(Event::Phase(phase), 0);
            }
            for settle in 0..3 {
                frame(&mut a, &ctx, i as f64 + f64::from(settle) * 0.1);
            }
            let out = frame(&mut a, &ctx, i as f64 + 0.3);
            let text = texts(&out);
            let stop = text
                .iter()
                .find(|(s, _)| s == "Stop · Ctrl Shift X")
                .expect("Stop stays visible")
                .1;
            let user = text
                .iter()
                .find(|(s, _)| s == "Keep my conversation")
                .expect("conversation stays visible")
                .1;
            let activity = text
                .iter()
                .find(|(s, _)| s.starts_with(assistant_activity(phase, false).1))
                .expect("activity label stays visible")
                .1;
            let positions = (stop, user, activity.top());
            if let Some(baseline) = baseline {
                assert_eq!(positions, baseline, "{theme:?} {phase:?}");
            } else {
                baseline = Some(positions);
            }
        }
        a.stop();
        let text = draw(&mut a, &ctx, [720.0, 720.0], vec![]);
        assert!(text.contains("Stopping…"));
        assert_eq!(
            assistant_activity(a.activity_phase, true).0,
            OrbState::Stopped
        );
    }
}

#[test]
fn orb_reduce_motion_setting_is_visible_and_can_be_toggled_without_touching_the_question() {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    a.shell.apply(Command::Settings, &ctx);
    for i in 0..3 {
        frame(&mut a, &ctx, f64::from(i) * 0.1);
    }
    let out = frame(&mut a, &ctx, 0.4);
    let text = texts(&out);
    let checkbox = text
        .iter()
        .find(|(s, _)| s == "Reduce motion")
        .expect("named motion preference")
        .1;
    let pos = checkbox.center();
    let events = vec![
        egui::Event::PointerMoved(pos),
        egui::Event::PointerButton {
            pos,
            button: egui::PointerButton::Primary,
            pressed: true,
            modifiers: Default::default(),
        },
        egui::Event::PointerButton {
            pos,
            button: egui::PointerButton::Primary,
            pressed: false,
            modifiers: Default::default(),
        },
    ];
    draw(&mut a, &ctx, [720.0, 720.0], events);
    assert!(a.shell.reduced_motion);
    assert_eq!(a.input, "Keep my draft");
    assert!(a.asking.is_none());
}
