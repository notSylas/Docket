//! First-run readiness: is the local service up, is Ollama reachable, are the two
//! models Docket needs installed, and what can Docket do right now. Facts come from
//! the service's own health report; nothing here downloads or changes anything.
use super::*;
use docket_proto::api::{StatusResponse, WorkerState};
use docket_proto::status::Tri;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum CheckState {
    Ok,
    Missing,
    /// Cannot be determined right now (not reported yet, or it depends on something that is missing).
    Unknown,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub(super) struct Item {
    pub label: String,
    pub state: CheckState,
    pub detail: String,
    /// What the user can do (plain words).
    pub fix: Option<String>,
    /// A command the user can copy and run themselves.
    pub command: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub(super) struct Readiness {
    pub items: Vec<Item>,
    /// `None` = the service did not report enough to decide (older service): do not block.
    pub can_import: Option<bool>,
    pub can_ask: Option<bool>,
    pub headline: String,
}

impl Readiness {
    pub fn blocking(&self) -> bool {
        self.items.iter().any(|i| i.state == CheckState::Missing)
    }
    pub fn import_blocked_reason(&self) -> Option<String> {
        (self.can_import == Some(false)).then(|| {
            "Importing needs the local service, the document worker, Ollama and the search model. Open Setup to see what is missing."
                .to_string()
        })
    }
}

fn item(label: impl Into<String>, state: CheckState, detail: impl Into<String>) -> Item {
    Item {
        label: label.into(),
        state,
        detail: detail.into(),
        fix: None,
        command: None,
    }
}

/// Decide readiness from the last status snapshot. Pure: easy to test, no side effects.
pub(super) fn assess(service_up: Option<bool>, snap: Option<&StatusResponse>) -> Readiness {
    let snap = snap.filter(|_| service_up == Some(true));
    let mut items = vec![];

    let mut svc = if service_up == Some(true) {
        item("Local service", CheckState::Ok, "Running.")
    } else if service_up.is_none() {
        item(
            "Local service",
            CheckState::Unknown,
            "Connecting to the local service.",
        )
    } else {
        item(
            "Local service",
            CheckState::Missing,
            "Docket's local service is not reachable.",
        )
    };
    if service_up == Some(false) {
        svc.fix = Some(
            "Restart Docket. If it keeps happening, run `docket doctor` in a terminal.".into(),
        );
    }
    items.push(svc);

    let worker = snap.map(|s| s.worker.state);
    let mut w = match worker {
        Some(WorkerState::Up) => item("Document worker", CheckState::Ok, "Running."),
        Some(WorkerState::Starting) => item(
            "Document worker",
            CheckState::Unknown,
            "Starting. This can take a few seconds.",
        ),
        Some(WorkerState::Down) => item("Document worker", CheckState::Missing, "Not running."),
        None => item(
            "Document worker",
            CheckState::Unknown,
            "No report from the service yet.",
        ),
    };
    if worker == Some(WorkerState::Down) {
        w.fix = Some("Restart Docket. The service restarts the worker automatically; if it stays down, run `docket doctor`.".into());
    }
    items.push(w);

    let models = snap
        .and_then(|s| s.health.as_ref())
        .and_then(|h| h.sections.models.as_ref());
    let stale = models.is_some_and(|m| {
        m.stale != Some(false)
            || m.age_ms.is_none_or(|age| {
                snap.and_then(|s| s.health.as_ref())
                    .is_none_or(|h| age > h.stale_after_ms)
            })
    });
    let data = models.map(|m| &m.data);
    let ollama_tri = match (data, stale) {
        (Some(d), false) => d.ollama,
        _ => Tri::Unknown,
    };
    let mut o = match ollama_tri {
        Tri::Yes => item("Ollama", CheckState::Ok, "Reachable on this computer."),
        Tri::No => item("Ollama", CheckState::Missing, "Not reachable. Docket uses Ollama running on this computer to read, search and answer."),
        Tri::Unknown => item(
            "Ollama",
            CheckState::Unknown,
            if stale { "The last check is out of date." } else { "Not checked yet." },
        ),
    };
    if ollama_tri == Tri::No {
        o.fix = Some("Install Ollama from https://ollama.com/download, start it, then choose Re-check. Docket never installs or downloads it for you.".into());
        o.command = Some("ollama serve".into());
    }
    items.push(o);

    let model_item = |label: &str,
                      state: Option<&docket_proto::status::ModelState>,
                      purpose: &str| {
        let name = state.map(|m| m.name.clone()).unwrap_or_default();
        let shown = if name.is_empty() {
            label.to_string()
        } else {
            format!("{label}: {name}")
        };
        let installed = if stale || ollama_tri != Tri::Yes {
            Tri::Unknown
        } else {
            state.map_or(Tri::Unknown, |m| m.installed)
        };
        let mut it = match installed {
            Tri::Yes => item(shown, CheckState::Ok, format!("Installed ({purpose}).")),
            Tri::No => item(
                shown,
                CheckState::Missing,
                format!("Not installed. Needed {purpose}."),
            ),
            Tri::Unknown => item(
                shown,
                CheckState::Unknown,
                "Cannot be checked until Ollama is reachable.",
            ),
        };
        if installed == Tri::No && !name.is_empty() {
            it.fix = Some("Download it once with the command below, then choose Re-check. It is a large download, so Docket will not start it for you.".into());
            it.command = Some(format!("ollama pull {name}"));
        }
        it
    };
    items.push(model_item(
        "Search model",
        data.map(|d| &d.embed),
        "to read and search documents",
    ));
    items.push(model_item(
        "Answer model",
        data.map(|d| &d.answer),
        "to write answers",
    ));

    let ok = |i: usize| items[i].state == CheckState::Ok;
    let known = |i: usize| items[i].state != CheckState::Unknown;
    // service(0) worker(1) ollama(2) search(3) answer(4)
    let (can_import, can_ask) = if service_up == Some(false) || worker == Some(WorkerState::Down) {
        (Some(false), Some(false))
    } else if data.is_none() || stale {
        // The service did not report health: do not block anything.
        (None, None)
    } else {
        let base = ok(0) && ok(1) && ok(2);
        let import = if !base
            && (items[0].state == CheckState::Missing
                || items[1].state == CheckState::Missing
                || items[2].state == CheckState::Missing)
        {
            Some(false)
        } else if base && known(3) {
            Some(ok(3))
        } else {
            None
        };
        let ask = match import {
            Some(true) if known(4) => Some(ok(4)),
            Some(false) => Some(false),
            _ => None,
        };
        (import, ask)
    };
    let headline = match (can_import, can_ask) {
        (Some(true), Some(true)) => {
            "Ready: you can import documents and ask questions.".to_string()
        }
        (Some(true), Some(false)) => {
            "You can import and search documents, but writing answers needs the answer model."
                .to_string()
        }
        (Some(false), _) => {
            "Setup needed: Docket cannot import or analyze documents yet.".to_string()
        }
        _ => "Docket is still checking what is available.".to_string(),
    };
    Readiness {
        items,
        can_import,
        can_ask,
        headline,
    }
}

fn tone(state: CheckState, t: Tokens) -> (&'static str, Color32) {
    match state {
        CheckState::Ok => ("Ready", t.success),
        CheckState::Missing => ("Action needed", t.danger),
        CheckState::Unknown => ("Checking", t.secondary),
    }
}

impl DocketApp {
    pub(super) fn readiness(&self) -> Readiness {
        let snapshot = self.status.snapshot(self.now_ms());
        let service_up = if self.status.is_connecting() {
            None
        } else {
            Some(self.conn.service_up && snapshot.is_some())
        };
        assess(service_up, snapshot.as_ref())
    }

    /// A short banner on Assistant, Import and Library while something blocks use.
    pub(super) fn setup_banner(&mut self, ui: &mut egui::Ui, t: Tokens) {
        let r = self.readiness();
        if !r.blocking() {
            return;
        }
        shadcn_egui::components::alert::Alert::new()
            .variant(shadcn_egui::components::alert::AlertVariant::Destructive)
            .icon(shadcn_egui::icons::lucide::TRIANGLE_ALERT)
            .title(r.headline.clone())
            .description(
                r.items
                    .iter()
                    .filter(|i| i.state == CheckState::Missing)
                    .map(|i| i.label.clone())
                    .collect::<Vec<_>>()
                    .join(" · "),
            )
            .show(ui, |_| {});
        if components::button(ui, "Open Setup", components::Variant::Outline).clicked() {
            self.shell_command(Command::Setup, ui.ctx());
        }
        ui.add_space(components::space::MD);
        let _ = t;
    }

    /// The model endpoint: where the service finds Ollama (or a compatible server on this computer).
    fn endpoint_card(&mut self, ui: &mut egui::Ui, t: Tokens) {
        components::card(t).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.label(RichText::new("Model endpoint").strong());
            shell::caption(
                ui,
                format!(
                    "Where Docket finds Ollama, as host:port on this computer. Empty means {}. It applies the next time Docket starts its own service; a service that is already running keeps the address it started with.",
                    crate::settings::DEFAULT_ENDPOINT
                ),
                t,
            );
            ui.horizontal(|ui| {
                ui.add(
                    egui::TextEdit::singleline(&mut self.endpoint_edit)
                        .id_salt("model-endpoint")
                        .hint_text(crate::settings::DEFAULT_ENDPOINT)
                        .desired_width(260.0),
                );
                if components::button(ui, "Save endpoint", components::Variant::Outline).clicked() {
                    self.save_endpoint();
                }
            });
            if let Some((ok, note)) = &self.settings_note {
                ui.add(egui::Label::new(RichText::new(note.as_str()).small().color(if *ok { t.success } else { t.danger })).wrap());
            }
        });
    }

    pub(super) fn save_endpoint(&mut self) {
        let text = self.endpoint_edit.trim().to_string();
        let candidate = crate::settings::Settings {
            model_endpoint: (!text.is_empty()).then(|| text.clone()),
        };
        if !text.is_empty() {
            if let Err(e) = crate::settings::parse_endpoint(&text) {
                self.settings_note = Some((false, e));
                return;
            }
        }
        self.settings_note = Some(match crate::settings::path() {
            None => (false, "There is no settings folder to save to.".into()),
            Some(file) => match crate::settings::save(&file, &candidate) {
                Ok(()) => {
                    self.settings = candidate;
                    (
                        true,
                        "Saved. It applies the next time Docket starts its own service.".into(),
                    )
                }
                Err(e) => (false, e),
            },
        });
    }

    pub(super) fn setup_view(&mut self, ui: &mut egui::Ui) {
        let t = self.shell.theme.tokens();
        let r = self.readiness();
        egui::ScrollArea::vertical()
            .id_salt("setup-scroll")
            .auto_shrink([false, false])
            .show(ui, |ui| {
                ui.set_max_width(ui.available_width().min(960.0));
                ui.heading("Setup");
                shell::caption(
                    ui,
                    "What Docket needs on this computer, and what it can do right now. Nothing is downloaded or changed for you.",
                    t,
                );
                ui.add_space(components::space::MD);
                components::card(t).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.label(RichText::new(&r.headline).strong());
                    let yes_no = |v: Option<bool>| match v {
                        Some(true) => "yes",
                        Some(false) => "no",
                        None => "not known yet",
                    };
                    shell::caption(ui, format!("Import and analyze documents: {}", yes_no(r.can_import)), t);
                    shell::caption(ui, format!("Ask questions: {}", yes_no(r.can_ask)), t);
                    if components::button(ui, "Re-check", components::Variant::Outline).clicked() {
                        self.backend.refresh_status();
                    }
                });
                ui.add_space(components::space::MD);
                for it in &r.items {
                    let (label, color) = tone(it.state, t);
                    components::card(t).show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.horizontal_wrapped(|ui| {
                            components::pill(ui, label, color, t);
                            ui.label(RichText::new(&it.label).strong());
                        });
                        shell::caption(ui, it.detail.clone(), t);
                        if let Some(fix) = &it.fix {
                            ui.add(egui::Label::new(RichText::new(fix).size(13.0)).wrap());
                        }
                        if let Some(cmd) = &it.command {
                            ui.horizontal_wrapped(|ui| {
                                ui.label(RichText::new(cmd).monospace());
                                if components::button_sm(ui, &format!("Copy command for {}", it.label), components::Variant::Outline).clicked() {
                                    ui.ctx().copy_text(cmd.clone());
                                }
                            });
                        }
                    });
                    ui.add_space(components::space::XS);
                }
                ui.add_space(components::space::MD);
                self.endpoint_card(ui, t);
                ui.add_space(components::space::MD);
                shell::caption(
                    ui,
                    "Still stuck? Run `docket doctor` in a terminal for a full local check. Your documents never leave this computer.",
                    t,
                );
            });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn snap(worker: &str, models: serde_json::Value) -> StatusResponse {
        let mut v = json!({"service":"ok","version":"0.1.0","busy":false,
            "worker":{"state":worker,"restarts":0,"model":"m","chunks":0},"capabilities":["status.v2"]});
        if !models.is_null() {
            v["health"] = json!({"v":1,"worker_process":{"state":"up","restarts":0,"crashes":0,"since_ms":0,"checked_at_ms":0,"responsiveness":"responsive"},
                "models": models, "database":{"state":"ok","code":"ok","age_ms":0,"stale":false,"readable":"yes","at_head":"yes"},
                "refresh_interval_ms":15000,"stale_after_ms":45000,"refresh_skipped_busy":0});
        }
        serde_json::from_value(v).unwrap()
    }
    fn models(ollama: &str, answer: &str, embed: &str, stale: bool) -> serde_json::Value {
        json!({"state":"ok","code":"ok","age_ms":0,"stale":stale,"ollama":ollama,
            "answer":{"name":"qwen3:14b","installed":answer,"reachable":"yes","resident":"no"},
            "embed":{"name":"qwen3-embedding:0.6b","installed":embed,"reachable":"yes","resident":"no"}})
    }
    fn state(r: &Readiness, label: &str) -> CheckState {
        r.items
            .iter()
            .find(|i| i.label.starts_with(label))
            .unwrap()
            .state
    }

    #[test]
    fn everything_installed_is_ready_for_import_and_questions() {
        let r = assess(
            Some(true),
            Some(&snap("up", models("yes", "yes", "yes", false))),
        );
        assert_eq!((r.can_import, r.can_ask), (Some(true), Some(true)));
        assert!(!r.blocking() && r.headline.starts_with("Ready"));
    }

    #[test]
    fn missing_ollama_blocks_everything_and_says_what_to_do_without_offering_a_download() {
        let r = assess(
            Some(true),
            Some(&snap("up", models("no", "unknown", "unknown", false))),
        );
        assert_eq!((r.can_import, r.can_ask), (Some(false), Some(false)));
        let o = r.items.iter().find(|i| i.label == "Ollama").unwrap();
        assert_eq!(o.state, CheckState::Missing);
        assert!(o.fix.as_deref().unwrap().contains("ollama.com/download"));
        assert_eq!(
            state(&r, "Search model"),
            CheckState::Unknown,
            "models cannot be judged without Ollama"
        );
        assert!(r.import_blocked_reason().is_some());
    }

    #[test]
    fn a_missing_model_names_the_exact_model_and_command() {
        let r = assess(
            Some(true),
            Some(&snap("up", models("yes", "no", "yes", false))),
        );
        assert_eq!(
            (r.can_import, r.can_ask),
            (Some(true), Some(false)),
            "search works, answers need the answer model"
        );
        let a = r
            .items
            .iter()
            .find(|i| i.label.starts_with("Answer model"))
            .unwrap();
        assert_eq!(a.label, "Answer model: qwen3:14b");
        assert_eq!(a.command.as_deref(), Some("ollama pull qwen3:14b"));
        let r = assess(
            Some(true),
            Some(&snap("up", models("yes", "yes", "no", false))),
        );
        assert_eq!((r.can_import, r.can_ask), (Some(false), Some(false)));
        let e = r
            .items
            .iter()
            .find(|i| i.label.starts_with("Search model"))
            .unwrap();
        assert_eq!(
            e.command.as_deref(),
            Some("ollama pull qwen3-embedding:0.6b")
        );
    }

    #[test]
    fn service_or_worker_down_blocks_and_starting_does_not_cry_wolf() {
        assert_eq!(
            assess(Some(false), None).can_import,
            Some(false),
            "a disconnected service cannot accept an import"
        );
        assert!(assess(Some(false), None).blocking());
        let down = assess(
            Some(true),
            Some(&snap("down", models("yes", "yes", "yes", false))),
        );
        assert_eq!(down.can_import, Some(false));
        assert!(down.blocking());
        let starting = assess(
            Some(true),
            Some(&snap("starting", models("yes", "yes", "yes", false))),
        );
        assert!(!starting.blocking(), "a starting worker is not an error");
        assert_eq!(starting.can_import, None);
    }

    #[test]
    fn stale_or_absent_health_never_blocks_and_never_claims_models_are_missing() {
        for s in [
            snap("up", json!(null)),
            snap("up", models("no", "no", "no", true)),
        ] {
            let r = assess(Some(true), Some(&s));
            assert_eq!((r.can_import, r.can_ask), (None, None));
            assert!(
                r.items.iter().all(|i| i.state != CheckState::Missing),
                "{r:?}"
            );
        }
    }

    #[test]
    fn connecting_service_is_unknown_and_does_not_show_an_action_banner() {
        let r = assess(None, None);
        assert_eq!(r.can_import, None);
        assert!(!r.blocking());
        assert_eq!(state(&r, "Local service"), CheckState::Unknown);
    }

    #[test]
    fn setup_cards_are_reachable_by_scrolling_at_normal_window_heights() {
        use crate::ui::tests::{app, draw};
        for size in [[1280.0, 800.0], [720.0, 640.0]] {
            let ctx = egui::Context::default();
            let mut a = app(&ctx);
            a.status
                .apply(Ok(snap("up", models("yes", "no", "no", false))), 0);
            a.shell.destination = Destination::Setup;
            let mut text = draw(&mut a, &ctx, size, vec![]);
            text.push_str(&draw(&mut a, &ctx, size, vec![]));
            assert!(text.contains("Re-check"));
            for _ in 0..20 {
                text.push_str(&draw(
                    &mut a,
                    &ctx,
                    size,
                    vec![
                        egui::Event::PointerMoved(egui::pos2(size[0] * 0.7, size[1] * 0.7)),
                        egui::Event::MouseWheel {
                            unit: egui::MouseWheelUnit::Point,
                            phase: egui::TouchPhase::Move,
                            source: egui::MouseWheelSource::Unknown,
                            delta: egui::vec2(0.0, -100.0),
                            modifiers: egui::Modifiers::NONE,
                        },
                    ],
                ));
            }
            for want in [
                "Local service",
                "Document worker",
                "Ollama",
                "Search model: qwen3-embedding:0.6b",
                "Answer model: qwen3:14b",
                "ollama pull qwen3:14b",
                "ollama pull qwen3-embedding:0.6b",
            ] {
                assert!(text.contains(want), "{size:?}: {want}: {text}");
            }
        }
    }

    #[test]
    fn retained_health_expires_and_disconnected_service_hides_old_model_facts() {
        let s = snap("up", models("yes", "no", "yes", false));
        let mut status = StatusModel::default();
        status.apply(Ok(s.clone()), 0);
        assert!(status.snapshot(10_001).is_none());
        status.apply(Err(crate::status_view::FetchError::Unreachable), 1);
        assert!(status.snapshot(1).is_none());
        let r = assess(Some(false), Some(&s));
        assert_eq!(r.can_import, Some(false));
        assert_eq!(state(&r, "Answer model"), CheckState::Unknown);
        let mut s = s;
        s.health
            .as_mut()
            .unwrap()
            .sections
            .models
            .as_mut()
            .unwrap()
            .age_ms = Some(44_000);
        status.apply(Ok(s), 0);
        let s = status.snapshot(2_000).unwrap();
        let r = assess(Some(true), Some(&s));
        assert_eq!(r.can_import, None);
        assert!(!r.blocking());
    }

    #[test]
    fn setup_screen_and_banner_render_in_both_themes_and_widths() {
        use crate::ui::tests::{app, draw};
        for theme in [Theme::Obsidian, Theme::Porcelain] {
            for size in [[1280.0, 1500.0], [720.0, 1700.0]] {
                let ctx = egui::Context::default();
                theme.apply(&ctx);
                let mut a = app(&ctx);
                a.shell.theme = theme;
                a.status
                    .apply(Ok(snap("up", models("yes", "yes", "no", false))), 1);
                a.shell.destination = Destination::Setup;
                let t = draw(&mut a, &ctx, size, vec![]);
                let text = format!("{t}{}", draw(&mut a, &ctx, size, vec![]));
                for want in [
                    "Setup",
                    "Search model: qwen3-embedding:0.6b",
                    "ollama pull qwen3-embedding:0.6b",
                    "Copy command",
                    "Re-check",
                    "Ask questions: no",
                ] {
                    assert!(text.contains(want), "{theme:?} {size:?}: {want}: {text}");
                }
                a.status
                    .apply(Ok(snap("up", models("no", "unknown", "unknown", false))), 2);
                a.shell.destination = Destination::Import;
                a.import_available = true;
                let t = draw(&mut a, &ctx, size, vec![]);
                let text = format!("{t}{}", draw(&mut a, &ctx, size, vec![]));
                assert!(
                    text.contains("Setup needed") && text.contains("Open Setup"),
                    "{text}"
                );
            }
        }
    }

    #[test]
    fn import_is_refused_with_a_reason_while_setup_blocks_it() {
        use crate::ui::tests::app;
        let ctx = egui::Context::default();
        let mut a = app(&ctx);
        a.import_available = true;
        a.status
            .apply(Ok(snap("up", models("no", "unknown", "unknown", false))), 1);
        a.import_start_selected(vec![PathBuf::from("/x/a.txt")]);
        assert!(
            a.import.stage == import::Stage::Choose,
            "no request is sent while setup blocks importing"
        );
    }
}
