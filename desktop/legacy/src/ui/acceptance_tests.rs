//! C6 presentation regressions, exercised with real typed status data.
use super::tests::app;
use super::*;

#[test]
fn stale_status_controls_keep_full_height_in_both_themes() {
    for theme in [Theme::Obsidian, Theme::Porcelain] {
        let ctx = egui::Context::default();
        theme.apply(&ctx);
        let mut a = app(&ctx);
        a.shell.theme = theme;
        let st = serde_json::from_str(include_str!("fixtures/status-c6.json")).unwrap();
        a.apply_event(Event::Status(Ok(st)), 0);
        a.apply_event(Event::Status(Err(status_view::FetchError::Unreachable)), 0);
        a.open_inspector(
            0,
            0,
            Citation {
                label: "[1]".into(),
                source_display_name: "terms.txt".into(),
                excerpt: "Historical excerpt".into(),
                ..Default::default()
            },
            egui::Id::unique("origin"),
        );
        for size in [
            [640.0, 420.0],
            [800.0, 600.0],
            [1440.0, 900.0],
            [1920.0, 1080.0],
            [2560.0, 1440.0],
        ] {
            for _ in 0..3 {
                let mut out = ctx.run_ui(
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(size[0], size[1]),
                        )),
                        ..Default::default()
                    },
                    |ui| a.render(ui),
                );
                out.textures_delta.clear();
                fn find(shape: &egui::epaint::Shape, clip: egui::Rect, rows: &mut Vec<f32>) {
                    match shape {
                        egui::epaint::Shape::Text(t)
                            if ["Service:", "Worker:", "Model:", "Index:", "Database:"]
                                .iter()
                                .any(|p| {
                                    t.galley
                                        .job
                                        .text
                                        .trim_start_matches("\u{2022} ")
                                        .starts_with(p)
                                }) =>
                        {
                            let rect = t.galley.rect.translate(t.pos.to_vec2());
                            rows.push(rect.top());
                            assert!(
                                clip.top() - 0.5 <= rect.top()
                                    && rect.bottom() <= clip.bottom() + 0.5,
                                "status text {:?}: rect {rect:?}, clip {clip:?}",
                                t.galley.job.text
                            );
                        }
                        egui::epaint::Shape::Vec(v) => {
                            for s in v {
                                find(s, clip, rows)
                            }
                        }
                        _ => {}
                    }
                }
                let mut rows = vec![];
                for s in &out.shapes {
                    find(&s.shape, s.clip_rect, &mut rows)
                }
                assert!(!rows.is_empty(), "status controls must be painted");
                assert_eq!(
                    rows.len(),
                    5,
                    "Every operational fact must remain painted at {size:?}"
                );
            }
        }
    }
}

#[test]
fn status_scroll_viewport_never_outgrows_a_short_footer() {
    let ctx = egui::Context::default();
    let a = app(&ctx);
    let mut out = ctx.run_ui(egui::RawInput::default(), |ui| {
        ui.set_height(34.0);
        let before = ui.max_rect();
        let output = a.status_scroll(ui);
        assert!(
            output.inner_rect.bottom() <= before.bottom() + 0.5,
            "footer viewport {:?} exceeds {:?}",
            output.inner_rect,
            before
        );
    });
    out.textures_delta.clear();
}

fn key(key: egui::Key, modifiers: egui::Modifiers) -> egui::Event {
    egui::Event::Key {
        key,
        physical_key: None,
        pressed: true,
        repeat: false,
        modifiers,
    }
}
#[test]
fn palette_enter_and_arrow_navigation_work_with_search_focus() {
    use super::tests::draw;
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    let draft = a.input.clone();
    draw(
        &mut a,
        &ctx,
        [1440.0, 900.0],
        vec![key(egui::Key::K, egui::Modifiers::CTRL)],
    );
    draw(
        &mut a,
        &ctx,
        [1440.0, 900.0],
        vec![egui::Event::Text("focus".into())],
    );
    draw(
        &mut a,
        &ctx,
        [1440.0, 900.0],
        vec![key(egui::Key::Enter, egui::Modifiers::NONE)],
    );
    assert!(
        !a.shell.modal_open(),
        "Enter must activate the command from the search field"
    );
    assert!(a.asking.is_none());
    assert_eq!(a.input, draft);
    draw(
        &mut a,
        &ctx,
        [1440.0, 900.0],
        vec![key(egui::Key::K, egui::Modifiers::CTRL)],
    );
    draw(
        &mut a,
        &ctx,
        [1440.0, 900.0],
        vec![key(egui::Key::ArrowDown, egui::Modifiers::NONE)],
    );
    draw(
        &mut a,
        &ctx,
        [1440.0, 900.0],
        vec![key(egui::Key::Enter, egui::Modifiers::NONE)],
    );
    assert!(!a.shell.modal_open());
    assert_eq!(a.shell.destination, Destination::Library);
    assert!(a.asking.is_none());
    assert_eq!(a.input, draft);
}

#[test]
fn the_workspace_panel_draws_the_grant_files_and_applications_without_a_window() {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    a.workspace = Some(crate::kernel_client::WorkspaceView::read(
        &serde_json::json!({"enabled": true, "revoked": false, "operations": ["read", "write"],
        "files": [{"path": "reports/fixture-report.md", "size": 3, "dir": false}], "apps": [{"name": "Text viewer", "types": ["md"]}],
        "open": [{"id": "act-1", "app": "viewer", "path": "reports/fixture-report.md", "state": "running"}]}),
    ));
    a.script.open_workspace = true;
    let mut painted = String::new();
    for _ in 0..3 {
        let mut out = ctx.run_ui(egui::RawInput::default(), |ui| {
            let t = a.shell.theme.tokens();
            a.workspace_menu(ui, t);
        });
        painted = format!("{:?}", out.shapes);
        out.textures_delta.clear();
    }
    for expected in [
        "Allowed: read, write",
        "Revoke",
        "reports/fixture-report.md",
        "Text viewer",
        "Close",
    ] {
        assert!(painted.contains(expected), "{expected}");
    }
}
