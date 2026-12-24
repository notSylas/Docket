use super::tests::{app, draw};
use super::*;
use docket_proto::api::{SourceInfo, StatusResponse};
use serde_json::json;
use std::time::Duration;

fn source(id: &str, readiness: &str) -> SourceInfo {
    serde_json::from_value(json!({"id":id,"display_name":format!("Contracts {id}"),"path":"/private/DO_NOT_RENDER","status":"active","files":4,"readiness":readiness})).unwrap()
}
fn online(a: &mut DocketApp, worker: &str) {
    let s: StatusResponse=serde_json::from_value(json!({"service":"ok","version":"fixture","busy":false,"worker":{"state":worker,"restarts":0,"model":"fixture","chunks":3}})).unwrap();
    a.apply_event(Event::Status(Ok(s)), a.now_ms());
}
fn text(a: &mut DocketApp, ctx: &egui::Context, size: [f32; 2]) -> String {
    a.shell.destination = Destination::Library;
    draw(a, ctx, size, vec![]);
    draw(a, ctx, size, vec![])
}
#[test]
fn onboarding_requires_fresh_positive_empty_snapshot_and_available_worker() {
    for theme in [Theme::Obsidian, Theme::Porcelain] {
        let ctx = egui::Context::default();
        let mut a = app(&ctx);
        a.shell.theme = theme;
        theme.apply(&ctx);
        online(&mut a, "up");
        a.select_scope(None);
        a.src = SourcesState::default();
        assert!(text(&mut a, &ctx, [800.0, 600.0]).contains("Checking your library"));
        a.apply_event(Event::Sources(Err("SECRET".into())), a.now_ms());
        assert!(!text(&mut a, &ctx, [800.0, 600.0]).contains("Your library is empty"));
        a.apply_event(Event::Sources(Ok(vec![])), a.now_ms());
        assert!(a.confirmed_empty_library());
        let out = text(&mut a, &ctx, [1440.0, 900.0]);
        assert!(out.contains("Your library is empty"));
        assert!(out.contains("Add your first documents"));
        assert!(!out.contains("Explore sample"));
        assert!(!out.contains("SECRET"));
        online(&mut a, "down");
        assert!(!a.confirmed_empty_library());
        assert!(!text(&mut a, &ctx, [800.0, 600.0]).contains("Your library is empty"));
        online(&mut a, "up");
        a.apply_event(Event::Sources(Err("SECRET".into())), a.now_ms());
        assert!(!a.confirmed_empty_library());
        assert!(text(&mut a, &ctx, [800.0, 600.0]).contains("Could not refresh"));
        a.apply_event(Event::Sources(Ok(vec![])), 0);
        a.epoch = Instant::now() - Duration::from_secs(31);
        online(&mut a, "up");
        assert!(!a.confirmed_empty_library());
    }
}
#[test]
fn browsing_filters_themes_and_navigation_never_select_or_widen_scope() {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    online(&mut a, "up");
    a.apply_event(
        Event::Sources(Ok(vec![source("a", "unknown"), source("b", "partial")])),
        a.now_ms(),
    );
    a.select_scope(Some("a".into()));
    a.library.selected = Some("b".into());
    let draft = a.input.clone();
    a.library.filter = "no match".into();
    assert!(text(&mut a, &ctx, [640.0, 420.0]).contains("No matching sources"));
    a.shell_command(Command::Theme, &ctx);
    a.shell_command(Command::Assistant, &ctx);
    assert_eq!(a.scope.as_deref(), Some("a"));
    assert_eq!(a.input, draft);
    a.library.filter.clear();
    a.apply_event(Event::Sources(Ok(vec![source("b", "partial")])), a.now_ms());
    let out = text(&mut a, &ctx, [1440.0, 900.0]);
    assert!(out.contains("Selected source unavailable"));
    assert!(!a.can_ask());
    assert_eq!(a.scope.as_deref(), Some("a"));
    assert!(!out.contains("DO_NOT_RENDER"));
}
#[test]
fn explicit_library_scope_during_active_ask_preserves_submission_and_next_draft() {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    online(&mut a, "up");
    a.apply_event(
        Event::Sources(Ok(vec![source("a", "unknown"), source("b", "indexing")])),
        a.now_ms(),
    );
    a.library_scope(Some("a".into()), false);
    let idx = a.messages.len();
    assert!(a.begin_question().is_some());
    a.input = "Next\nmultiline draft".into();
    a.library_scope(Some("b".into()), true);
    assert!(a.asking.is_some());
    assert_eq!(a.scope.as_deref(), Some("b"));
    assert_eq!(a.submitted_scopes[&idx].source_id.as_deref(), Some("a"));
    assert_eq!(a.input, "Next\nmultiline draft");
    a.library_scope(None, false);
    assert_eq!(a.submitted_scopes[&idx].source_id.as_deref(), Some("a"));
}
#[test]
fn last_good_rows_survive_failed_refresh_and_inactive_source_never_becomes_ready() {
    for theme in [Theme::Obsidian, Theme::Porcelain] {
        let ctx = egui::Context::default();
        let mut a = app(&ctx);
        online(&mut a, "up");
        a.shell.theme = theme;
        for readiness in ["unknown", "indexing", "partial", "failed", "empty"] {
            a.apply_event(Event::Sources(Ok(vec![source("a", readiness)])), 0);
            a.library.selected = Some("a".into());
            a.apply_event(Event::Sources(Err("SECRET".into())), 0);
            let out = text(&mut a, &ctx, [1440.0, 900.0]);
            assert!(out.contains("Could not refresh"));
            assert!(
                out.matches("Last reported").count() >= 2,
                "Both the row and selected details must disclose stale readiness: {out}"
            );
            assert!(!out.contains("SECRET"));
        }
        let mut s = source("a", "ready");
        s.status = "revoked".into();
        a.apply_event(Event::Sources(Ok(vec![s])), 0);
        a.select_scope(Some("a".into()));
        assert!(!a.can_ask());
        assert!(text(&mut a, &ctx, [800.0, 600.0]).contains("unavailable for scoped questions"));
    }
}
#[test]
fn library_navigation_invalidates_inspector_without_losing_answer_or_draft() {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    online(&mut a, "up");
    let citation = Citation {
        label: "[1]".into(),
        chunk_id: "internal".into(),
        source_display_name: "report.txt".into(),
        excerpt: "Cached text".into(),
        source_id: None,
        evidence_version_id: None,
        resolved_chunk_id: None,
        note: None,
    };
    a.open_inspector(0, 0, citation, egui::Id::unique("origin"));
    let draft = a.input.clone();
    let count = a.messages.len();
    a.shell_command(Command::Library, &ctx);
    assert!(a.inspector.is_none());
    for theme in [Theme::Obsidian, Theme::Porcelain] {
        a.shell.theme = theme;
        for size in [[1440.0, 900.0], [800.0, 600.0], [640.0, 420.0]] {
            let out = text(&mut a, &ctx, size);
            assert!(out.contains("Library"));
            assert!(out.contains("All sources"));
        }
    }
    a.shell_command(Command::Assistant, &ctx);
    assert_eq!(a.input, draft);
    assert_eq!(a.messages.len(), count);
}

#[test]
fn modern_readiness_uses_r2a_labels_without_fabricated_counts_or_actions() {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    let status = serde_json::from_value(json!({"service":"ok","version":"fixture","busy":false,"capabilities":["status.v2"],"worker":{"state":"up","restarts":0,"model":"fixture","chunks":3},"health":{"v":1,"worker_process":{"state":"up","restarts":0,"crashes":0,"since_ms":0,"checked_at_ms":0,"responsiveness":"responsive"},"refresh_interval_ms":15000,"stale_after_ms":45000,"refresh_skipped_busy":0}})).unwrap();
    a.apply_event(Event::Status(Ok(status)), 0);
    for (readiness, label) in [
        ("unknown", "unknown"),
        ("indexing", "Indexing"),
        ("partial", "Partly ready"),
        ("failed", "Failed"),
        ("empty", "Empty, nothing to index"),
    ] {
        a.apply_event(Event::Sources(Ok(vec![source("a", readiness)])), a.now_ms());
        a.library.selected = Some("a".into());
        let out = text(&mut a, &ctx, [1440.0, 900.0]);
        assert!(out.contains(label), "{label}: {out}");
        assert!(!out.contains("PRIVATE_PATH"));
        assert!(!out.contains("ready 0"));
        for unsupported in [
            "Add folder",
            "Remove source",
            "Reindex",
            "View sample passage",
            "% complete",
        ] {
            assert!(!out.contains(unsupported));
        }
    }
    a.src = SourcesState::default();
    a.apply_event(
        Event::Status(Err(status_view::FetchError::Unreachable)),
        a.now_ms(),
    );
    let out = text(&mut a, &ctx, [800.0, 600.0]);
    assert!(out.contains("Library status unavailable"));
    assert!(!out.contains("Your library is empty"));
}

#[test]
fn composer_scope_choices_list_only_active_sources_and_track_the_current_scope() {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    let mut revoked = source("c", "ready");
    revoked.status = "revoked".into();
    a.apply_event(
        Event::Sources(Ok(vec![
            source("a", "ready"),
            source("b", "ready"),
            revoked,
        ])),
        a.now_ms(),
    );
    let (labels, ids, current) = a.scope_options();
    assert_eq!(labels, ["All sources", "Contracts a", "Contracts b"]);
    assert_eq!(ids, [None, Some("a".into()), Some("b".into())]);
    assert_eq!(current, 0, "no scope selected means All sources");
    a.select_scope(Some("b".into()));
    assert_eq!(a.scope_options().2, 2);
    // A revoked source is never offered, and never silently becomes "All sources".
    a.select_scope(Some("c".into()));
    assert!(a.scope_unavailable());
}

#[test]
fn choosing_a_scope_in_the_composer_never_submits_and_keeps_library_browsing_separate() {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    online(&mut a, "up");
    a.apply_event(Event::Sources(Ok(vec![source("a", "ready")])), a.now_ms());
    a.library.selected = Some("a".into());
    let (before, asking) = (a.messages.len(), a.asking.is_some());
    a.select_scope(Some("a".into()));
    assert!(
        a.asking.is_some() == asking && a.messages.len() == before,
        "selecting a scope sends nothing"
    );
    a.select_scope(None);
    assert_eq!(
        a.library.selected.as_deref(),
        Some("a"),
        "browsing selection is independent"
    );
    assert!(a.asking.is_some() == asking && a.messages.len() == before);
}
