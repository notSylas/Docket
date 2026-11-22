//! Keyboard traversal and accessibility-tree checks (automated; not a screen-reader session).
use super::tests::app;
use super::*;
use docket_proto::evidence::{EvidenceOk, EvidenceResponse};
use serde_json::json;

fn key(key: egui::Key, modifiers: egui::Modifiers) -> egui::Event {
    egui::Event::Key {
        key,
        physical_key: None,
        pressed: true,
        repeat: false,
        modifiers,
    }
}

fn pass(
    a: &mut DocketApp,
    ctx: &egui::Context,
    size: [f32; 2],
    events: Vec<egui::Event>,
) -> egui::FullOutput {
    let mut out = ctx.run_ui(
        egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(size[0], size[1]),
            )),
            events,
            ..Default::default()
        },
        |ui| a.render(ui),
    );
    out.textures_delta.clear();
    out
}

fn read_ok() -> EvidenceOk {
    serde_json::from_value(json!({"passage":{"chunk_id":"c","source_id":"s","evidence_version_id":"v","source_display_name":"report.txt","ordinal":1,"heading":"Heading","location":"report.txt > Record 4","text":"region,month,units\nNorth,March,455"},"context_before":[],"context_after":[],"untrusted_content":true,"excerpt_matches_current_text":true,"notice":"n"})).unwrap()
}

fn with_inspector(ctx: &egui::Context) -> DocketApp {
    let mut a = app(ctx);
    a.messages = vec![
        Message::User("Question".into()),
        Message::Answer {
            result: Default::default(),
            wall_s: 1.0,
        },
    ];
    a.input.clear();
    a.open_inspector(
        0,
        0,
        Citation {
            label: "[1]".into(),
            source_display_name: "report.txt".into(),
            excerpt: "Excerpt".into(),
            ..Default::default()
        },
        egui::Id::unique("origin"),
    );
    if let Some(i) = &mut a.inspector {
        i.generation = 0;
        i.state = inspector::Load::Read(Ok(EvidenceResponse::Ok(Box::new(read_ok()))));
    }
    a
}

/// Names of every accessibility node that can take focus; empty names are failures.
fn focusable(out: &egui::FullOutput) -> Vec<(String, String)> {
    let Some(update) = &out.platform_output.accesskit_update else {
        return vec![];
    };
    update
        .nodes
        .iter()
        .filter(|(_, n)| n.supports_action(egui::accesskit::Action::Focus))
        .map(|(_, n)| {
            (
                format!("{:?}", n.role()),
                n.label().or_else(|| n.value()).unwrap_or("").to_string(),
            )
        })
        .collect()
}

#[test]
fn tab_walks_every_control_forward_and_shift_tab_walks_back_in_both_themes_and_widths() {
    for theme in [Theme::Obsidian, Theme::Porcelain] {
        for size in [[1280.0, 860.0], [720.0, 800.0]] {
            let ctx = egui::Context::default();
            theme.apply(&ctx);
            ctx.enable_accesskit();
            let mut a = with_inspector(&ctx);
            a.shell.theme = theme;
            a.shell.destination = Destination::Assistant;
            pass(&mut a, &ctx, size, vec![]);
            pass(&mut a, &ctx, size, vec![]);
            let mut forward = vec![];
            for _ in 0..40 {
                pass(
                    &mut a,
                    &ctx,
                    size,
                    vec![key(egui::Key::Tab, egui::Modifiers::NONE)],
                );
                forward.push(ctx.memory(|m| m.focused()));
            }
            let distinct: std::collections::HashSet<_> = forward.iter().flatten().collect();
            assert!(
                distinct.len() >= 6,
                "{theme:?} {size:?}: Tab reaches only {} controls",
                distinct.len()
            );
            // Tab cycles; it never gets trapped on one control.
            assert!(forward.windows(2).any(|w| w[0] != w[1]));
            let at = ctx.memory(|m| m.focused());
            pass(
                &mut a,
                &ctx,
                size,
                vec![key(egui::Key::Tab, egui::Modifiers::SHIFT)],
            );
            pass(&mut a, &ctx, size, vec![]);
            let back = ctx.memory(|m| m.focused());
            eprintln!("BACK {:?} -> {:?}", at.is_some(), back.is_some());
            assert_ne!(at, back, "{theme:?} {size:?}: Shift+Tab must move focus");
            pass(
                &mut a,
                &ctx,
                size,
                vec![key(egui::Key::Tab, egui::Modifiers::NONE)],
            );
            assert_eq!(
                ctx.memory(|m| m.focused()),
                at,
                "{theme:?} {size:?}: Tab after Shift+Tab returns to the same control"
            );
        }
    }
}

#[test]
fn every_focusable_control_has_an_accessible_name() {
    let mut unnamed = vec![];
    let mut count = 0;
    for theme in [Theme::Obsidian, Theme::Porcelain] {
        let ctx = egui::Context::default();
        theme.apply(&ctx);
        ctx.enable_accesskit();
        let mut a = with_inspector(&ctx);
        a.shell.theme = theme;
        pass(&mut a, &ctx, [1280.0, 860.0], vec![]);
        let out = pass(&mut a, &ctx, [1280.0, 860.0], vec![]);
        for (role, name) in focusable(&out) {
            count += 1;
            if name.trim().is_empty() {
                unnamed.push(role);
            }
        }
    }
    assert!(count >= 10, "accessibility tree was not produced: {count}");
    assert!(
        unnamed.is_empty(),
        "focusable nodes without a name: {unnamed:?}"
    );
}

#[test]
fn escape_closes_the_inspector_and_returns_to_the_answer_without_touching_the_draft() {
    let ctx = egui::Context::default();
    Theme::Obsidian.apply(&ctx);
    let mut a = with_inspector(&ctx);
    a.input = "Draft stays".into();
    pass(&mut a, &ctx, [1280.0, 860.0], vec![]);
    assert!(a.inspector.is_some());
    pass(
        &mut a,
        &ctx,
        [1280.0, 860.0],
        vec![key(egui::Key::Escape, egui::Modifiers::NONE)],
    );
    assert!(a.inspector.is_none(), "Escape closes the inspector");
    assert_eq!(a.input, "Draft stays");
    assert_eq!(a.messages.len(), 2, "the answer is still there");
}

#[test]
fn enter_and_space_activate_the_focused_close_button() {
    for activation in [egui::Key::Space, egui::Key::Enter] {
        let ctx = egui::Context::default();
        Theme::Obsidian.apply(&ctx);
        let mut a = with_inspector(&ctx);
        let size = [1280.0, 860.0];
        pass(&mut a, &ctx, size, vec![]);
        let mut closed_at = None;
        for step in 0..40 {
            pass(
                &mut a,
                &ctx,
                size,
                vec![key(egui::Key::Tab, egui::Modifiers::NONE)],
            );
            pass(&mut a, &ctx, size, vec![]);
            // Only keys on a focused button can close it; the composer is skipped
            // because Space and Enter there type text.
            let on_text = ctx.memory(|m| m.focused()) == Some(egui::Id::unique("question-input"));
            if on_text {
                continue;
            }
            pass(
                &mut a,
                &ctx,
                size,
                vec![key(activation, egui::Modifiers::NONE)],
            );
            pass(&mut a, &ctx, size, vec![]);
            if a.inspector.is_none() {
                closed_at = Some(step);
                break;
            }
        }
        assert!(closed_at.is_some(), "{activation:?} never activated Close");
    }
}

#[test]
fn refusal_sentence_is_shown_once_and_nav_has_no_placeholder_destinations() {
    let ctx = egui::Context::default();
    Theme::Obsidian.apply(&ctx);
    let mut a = app(&ctx);
    a.messages = vec![
        Message::User("Q".into()),
        Message::Answer {
            result: AskResult {
                answer: "I don't know based on the available evidence.".into(),
                abstained: true,
                ..Default::default()
            },
            wall_s: 1.0,
        },
    ];
    let text = super::tests::draw(&mut a, &ctx, [1280.0, 860.0], vec![]);
    let text = super::tests::draw(&mut a, &ctx, [1280.0, 860.0], vec![]).max(text);
    assert_eq!(
        text.matches("I don't know based on the available evidence.")
            .count(),
        1,
        "{text}"
    );
    for word in ["Planned", "Knowledge", "Investigations", "Activity"] {
        assert!(!text.contains(word), "{word} must not appear: {text}");
    }
}

#[test]
fn import_screen_controls_are_named_and_reachable_by_tab() {
    let dir = std::env::temp_dir().join(format!("docket-kb-import-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(dir.join("sub")).unwrap();
    std::fs::write(dir.join("a.txt"), "x").unwrap();
    std::fs::write(dir.join("b.pdf"), "x").unwrap();
    for theme in [Theme::Obsidian, Theme::Porcelain] {
        for size in [[1280.0, 860.0], [720.0, 800.0]] {
            let ctx = egui::Context::default();
            theme.apply(&ctx);
            ctx.enable_accesskit();
            let mut a = app(&ctx);
            a.shell.theme = theme;
            a.shell.destination = Destination::Import;
            a.import_available = true;
            a.import.go(dir.clone());
            pass(&mut a, &ctx, size, vec![]);
            let out = pass(&mut a, &ctx, size, vec![]);
            let named = focusable(&out);
            assert!(named.len() >= 6, "{theme:?} {size:?}: {named:?}");
            assert!(
                named.iter().all(|(_, n)| !n.trim().is_empty()),
                "{theme:?} {size:?}: unnamed control in {named:?}"
            );
            let mut stops = std::collections::HashSet::new();
            for _ in 0..30 {
                pass(
                    &mut a,
                    &ctx,
                    size,
                    vec![key(egui::Key::Tab, egui::Modifiers::NONE)],
                );
                pass(&mut a, &ctx, size, vec![]);
                if let Some(id) = ctx.memory(|m| m.focused()) {
                    stops.insert(id);
                }
            }
            assert!(
                stops.len() >= 6,
                "{theme:?} {size:?}: Tab reached {}",
                stops.len()
            );
        }
    }
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn library_documents_and_selection_controls_are_named_and_reachable_by_tab() {
    use docket_proto::documents::DocumentsResponse;
    let docs: Vec<docket_proto::documents::DocumentInfo> = (0..4)
        .map(|i| {
            serde_json::from_value(
                json!({"document_id": format!("d{i}"), "name": format!("file{i}.txt"),
                "source_id": "s", "source_name": "Imported", "status": "ready", "chunks": 1}),
            )
            .unwrap()
        })
        .collect();
    for theme in [Theme::Obsidian, Theme::Porcelain] {
        for size in [[1280.0, 860.0], [720.0, 800.0]] {
            let ctx = egui::Context::default();
            theme.apply(&ctx);
            ctx.enable_accesskit();
            let mut a = app(&ctx);
            a.shell.theme = theme;
            a.documents_available = true;
            a.apply_event(
                crate::backend::Event::Documents(Ok(DocumentsResponse {
                    total: 4,
                    library_total: 4,
                    has_more: false,
                    documents: docs.clone(),
                })),
                10,
            );
            a.docs.toggle("d0");
            a.docs.toggle("d1");
            for dest in [Destination::Library, Destination::Assistant] {
                a.shell.destination = dest;
                pass(&mut a, &ctx, size, vec![]);
                let out = pass(&mut a, &ctx, size, vec![]);
                let named = focusable(&out);
                assert!(named.len() >= 6, "{theme:?} {size:?} {dest:?}: {named:?}");
                assert!(
                    named.iter().all(|(_, n)| !n.trim().is_empty()),
                    "{theme:?} {size:?} {dest:?}: unnamed control in {named:?}"
                );
                let mut stops = std::collections::HashSet::new();
                for _ in 0..40 {
                    pass(
                        &mut a,
                        &ctx,
                        size,
                        vec![key(egui::Key::Tab, egui::Modifiers::NONE)],
                    );
                    pass(&mut a, &ctx, size, vec![]);
                    if let Some(id) = ctx.memory(|m| m.focused()) {
                        stops.insert(id);
                    }
                }
                assert!(
                    stops.len() >= 6,
                    "{theme:?} {size:?} {dest:?}: Tab reached {}",
                    stops.len()
                );
            }
        }
    }
}

#[test]
fn comparison_completeness_notes_name_the_documents_and_stay_quiet_when_verified() {
    use docket_proto::api::{Completeness, CompletenessDoc};
    let render = |status: &str, docs: Vec<(&str, &str)>| {
        let ctx = egui::Context::default();
        Theme::Obsidian.apply(&ctx);
        let mut a = app(&ctx);
        a.messages = vec![
            Message::User("Compare".into()),
            Message::Answer {
                result: AskResult {
                    answer: "B is higher.".into(),
                    completeness: Some(Box::new(Completeness {
                        status: status.into(),
                        documents: docs
                            .into_iter()
                            .map(|(n, s)| CompletenessDoc {
                                name: n.into(),
                                status: s.into(),
                            })
                            .collect(),
                    })),
                    ..Default::default()
                },
                wall_s: 1.0,
            },
        ];
        let t = super::tests::draw(&mut a, &ctx, [1280.0, 860.0], vec![]);
        format!(
            "{t}{}",
            super::tests::draw(&mut a, &ctx, [1280.0, 860.0], vec![])
        )
    };
    let inc = render(
        "incomplete",
        vec![("lease-a.txt", "incomplete"), ("lease-b.txt", "complete")],
    );
    assert!(
        inc.contains("may be incomplete") && inc.contains("Check lease-a.txt."),
        "{inc}"
    );
    assert!(render("unverified", vec![]).contains("could not be verified"));
    let ok = render("verified", vec![("lease-a.txt", "complete")]);
    assert!(
        !ok.contains("incomplete") && !ok.contains("could not be verified"),
        "{ok}"
    );
}

#[test]
fn closing_a_real_citation_restores_its_focus_and_tab_keeps_the_selected_documents() {
    for (open_size, size) in [
        ([1280.0, 1000.0], [1280.0, 1000.0]),
        ([720.0, 1000.0], [720.0, 1000.0]),
        ([1280.0, 1000.0], [720.0, 1000.0]),
        ([720.0, 1000.0], [1280.0, 1000.0]),
    ] {
        let ctx = egui::Context::default();
        ctx.enable_accesskit();
        let mut a = app(&ctx);
        a.input = "Draft stays".into();
        a.messages = vec![Message::Answer {
            result: AskResult {
                answer: "Two contracts.".into(),
                citations: vec![
                    Citation {
                        label: "[1]".into(),
                        source_display_name: "first.txt".into(),
                        ..Default::default()
                    },
                    Citation {
                        label: "[2]".into(),
                        source_display_name: "second.txt".into(),
                        ..Default::default()
                    },
                ],
                ..Default::default()
            },
            wall_s: 1.0,
        }];
        a.docs.selected = vec!["first".into(), "second".into()];
        for id in a.docs.selected.clone() {
            a.docs
                .sel_status
                .insert(id, Some(docket_proto::documents::DocumentStatus::Ready));
        }
        pass(&mut a, &ctx, open_size, vec![]);
        let out = pass(&mut a, &ctx, open_size, vec![]);
        let update = out.platform_output.accesskit_update.unwrap();
        let bounds = update
            .nodes
            .iter()
            .find_map(|(_, node)| {
                (node.role() == egui::accesskit::Role::Button
                    && node.label().is_some_and(|n| n.contains("first.txt")))
                .then(|| node.bounds())
                .flatten()
            })
            .expect("first real citation button");
        let pos = egui::pos2(
            ((bounds.x0 + bounds.x1) / 2.0) as f32,
            ((bounds.y0 + bounds.y1) / 2.0) as f32,
        );
        for pressed in [true, false] {
            pass(
                &mut a,
                &ctx,
                open_size,
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        modifiers: egui::Modifiers::NONE,
                    },
                ],
            );
        }
        let origin = a
            .inspector
            .as_ref()
            .expect("citation opens Inspector")
            .origin;
        pass(&mut a, &ctx, open_size, vec![]);
        pass(&mut a, &ctx, size, vec![]);
        pass(&mut a, &ctx, size, vec![]);
        pass(
            &mut a,
            &ctx,
            size,
            vec![key(egui::Key::Escape, egui::Modifiers::NONE)],
        );
        pass(&mut a, &ctx, size, vec![]);
        assert!(a.inspector.is_none());
        assert_eq!(
            ctx.memory(|m| m.focused()),
            Some(origin),
            "{size:?}: return to the citation even when it was absent from the Inspector layout"
        );
        pass(
            &mut a,
            &ctx,
            size,
            vec![key(egui::Key::Tab, egui::Modifiers::NONE)],
        );
        pass(
            &mut a,
            &ctx,
            size,
            vec![key(egui::Key::Enter, egui::Modifiers::NONE)],
        );
        pass(&mut a, &ctx, size, vec![]);
        assert_eq!(
            a.inspector
                .as_ref()
                .map(|i| i.citation.source_display_name.as_str()),
            Some("second.txt"),
            "{size:?}: Tab/Enter opens the next citation"
        );
        assert_eq!(a.docs.selected, ["first", "second"]);
        assert_eq!(a.input, "Draft stays");
    }
}
