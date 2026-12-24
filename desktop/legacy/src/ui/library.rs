//! Production Library presentation. R2a owns every readiness/count/freshness fact.
use super::*;
use docket_proto::api::SourceInfo;

#[derive(Default)]
pub(super) struct LibraryState {
    pub(super) filter: String,
    /// Browsing details never changes the next question's authorization scope.
    pub(super) selected: Option<String>,
    /// Show the source cards instead of the document list (default: documents when the service supports them).
    pub(super) sources_view: bool,
}

impl DocketApp {
    fn scope_label(&self) -> String {
        match &self.scope {
            None => "All sources".into(),
            Some(_) if self.scope_unavailable() => "Selected source unavailable".into(),
            Some(id) => self
                .src
                .list
                .iter()
                .find(|s| &s.id == id)
                .map(|s| s.display_name.clone())
                .unwrap_or_else(|| "Selected source unavailable".into()),
        }
    }

    pub(super) fn library_scope(&mut self, id: Option<String>, assistant: bool) {
        self.select_scope(id);
        if assistant {
            let ctx = self.backend_context();
            self.shell_command(Command::Assistant, &ctx);
            self.focus_input = true;
        }
    }

    pub(super) fn library(&mut self, ui: &mut egui::Ui) {
        if ui.available_width() < 900.0 || ui.available_height() < 400.0 {
            // One scroll owner keeps even long warnings and selected-source
            // actions reachable at the minimum window size.
            egui::ScrollArea::vertical()
                .id_salt("library-compact-body")
                .show(ui, |ui| self.library_content(ui, true));
        } else {
            self.library_content(ui, false);
        }
    }

    fn library_content(&mut self, ui: &mut egui::Ui, compact: bool) {
        let t = self.shell.theme.tokens();
        ui.horizontal_wrapped(|ui| {
            ui.heading("Library");
            if components::button(ui, "Refresh sources", components::Variant::Outline).clicked() {
                self.backend.refresh_sources();
            }
            if components::button(ui, "Import documents", components::Variant::Outline).clicked() {
                self.shell_command(Command::Import, ui.ctx());
            }
        });
        if self.documents_available {
            ui.horizontal(|ui| {
                if ui
                    .selectable_label(!self.library.sources_view, "Documents")
                    .clicked()
                {
                    self.library.sources_view = false;
                }
                if ui
                    .selectable_label(self.library.sources_view, "Sources")
                    .clicked()
                {
                    self.library.sources_view = true;
                }
            });
            if !self.library.sources_view {
                ui.add_space(8.0);
                self.library_documents(ui, t, compact);
                return;
            }
        }
        if !compact {
            shell::caption(ui, "Your sources, organized for understanding.", t);
        }
        ui.add_space(if compact { 4.0 } else { 12.0 });
        ui.horizontal_wrapped(|ui| {
            if ui
                .selectable_label(self.scope.is_none(), "All sources")
                .clicked()
            {
                self.library_scope(None, false);
            }
            shell::caption(
                ui,
                format!("Next question scope: {}", self.scope_label()),
                t,
            );
            if !compact
                && components::button(ui, "Return to Assistant", components::Variant::Ghost)
                    .clicked()
            {
                let ctx = self.backend_context();
                self.shell_command(Command::Assistant, &ctx);
            }
        });
        if self.scope_unavailable() {
            ui.add(egui::Label::new(RichText::new(SCOPE_UNAVAILABLE).color(t.warning)).wrap());
        }
        if let Some(note) = self.source_message() {
            ui.add(egui::Label::new(RichText::new(note).color(t.secondary)).wrap());
        }
        ui.add_space(12.0);
        if self.confirmed_empty_library() {
            if compact {
                self.library_onboarding(ui, t);
            } else {
                egui::ScrollArea::vertical()
                    .id_salt("library-onboarding")
                    .show(ui, |ui| {
                        ui.set_max_width(ui.available_width().min(720.0));
                        self.library_onboarding(ui, t);
                    });
            }
            return;
        }
        if self.src.list.is_empty() {
            self.library_unavailable(ui, t);
            return;
        }
        let snapshot = self.src.age_ms(self.now_ms()).map(|age| {
            format!(
                "{} sources · snapshot received {}",
                self.src.list.len(),
                status_view::fmt_age(age)
            )
        });
        ui.horizontal_wrapped(|ui| {
            let width =
                (ui.available_width() - 16.0).clamp(120.0, if compact { 210.0 } else { 300.0 });
            ui.add(
                shadcn_egui::components::input::Input::new(&mut self.library.filter)
                    .hint("Find a source…")
                    .max_width(width),
            );
            if !self.library.filter.is_empty()
                && components::button(ui, "Clear filter", components::Variant::Ghost).clicked()
            {
                self.library.filter.clear();
            }
            if compact {
                if let Some(note) = &snapshot {
                    shell::caption(ui, note, t);
                }
            }
        });
        if !compact {
            if let Some(note) = snapshot {
                shell::caption(ui, note, t);
            }
        }
        if !self.view.v2 {
            shell::caption(
                ui,
                "Legacy source details; indexing readiness is not reported.",
                t,
            );
        }
        ui.add_space(12.0);
        // Side-by-side only when the actual content width can support both panes.
        // Narrow windows keep selected details in the same vertical scroll region.
        let wide = !compact;
        if wide {
            let height = ui.available_height();
            ui.columns(2, |columns| {
                columns[0].set_min_height(height);
                egui::ScrollArea::vertical()
                    .id_salt("library-source-list")
                    .show(&mut columns[0], |ui| self.library_rows(ui, t, false));
                egui::ScrollArea::vertical()
                    .id_salt("library-source-detail")
                    .show(&mut columns[1], |ui| self.library_selected_detail(ui, t));
            });
        } else {
            self.library_rows(ui, t, true);
        }
    }

    fn library_onboarding(&mut self, ui: &mut egui::Ui, t: Tokens) {
        ui.add_space(16.0);
        ui.heading("Your library is empty");
        shell::prose(ui, "Make room for what you know.", t);
        shell::caption(
            ui,
            "No sources were returned by the latest successful library refresh.",
            t,
        );
        ui.add_space(20.0);
        for (number, title, note) in [
            (
                "1",
                "Connect a source",
                "Choose a folder using Docket's local command line.",
            ),
            (
                "2",
                "Prepare your library",
                "Index locally, then return here to review reported readiness.",
            ),
            (
                "3",
                "Ask, then inspect",
                "Choose your question's scope and follow its citations to stored passages.",
            ),
        ] {
            ui.horizontal(|ui| {
                ui.label(RichText::new(number).color(t.accent).size(20.0));
                ui.vertical(|ui| {
                    ui.label(RichText::new(title).strong());
                    shell::caption(ui, note, t);
                });
            });
            ui.add_space(12.0);
        }
        components::card(t).show(ui, |ui| {
            ui.label(RichText::new("Add your first documents").strong());
            shell::caption(ui, "Choose files on this computer. Docket indexes them locally and your originals are never changed.", t);
            ui.add_space(8.0);
            if shell::primary(ui, "Import documents", self.import_available, t).clicked() {
                self.shell_command(Command::Import, ui.ctx());
            }
            if !self.import_available {
                shell::caption(ui, "Importing needs the local service to be running and up to date.", t);
            }
        });
    }

    fn library_unavailable(&self, ui: &mut egui::Ui, t: Tokens) {
        let (title, note) = if self.service_unavailable() {
            ("Library status unavailable", "Connect to the local service before checking your library. An empty library has not been confirmed.")
        } else if self.conn.worker != Some(WorkerState::Up) {
            ("Library worker unavailable", "Wait for the answering process to become available, then refresh. This is not an empty-library confirmation.")
        } else if self.src.is_old(self.now_ms()) {
            ("Library refresh needed", "The current source list could not be confirmed. Refresh to check again; no first-run state is inferred.")
        } else {
            ("Checking your library", "Waiting for the first successful source snapshot. No sources have been reported yet.")
        };
        ui.add_space(16.0);
        ui.heading(title);
        shell::prose(ui, note, t);
    }

    fn library_rows(&mut self, ui: &mut egui::Ui, t: Tokens, inline: bool) {
        let query = self.library.filter.to_lowercase();
        let sources: Vec<_> = self
            .src
            .list
            .iter()
            .filter(|s| s.display_name.to_lowercase().contains(&query))
            .cloned()
            .collect();
        if sources.is_empty() {
            components::empty_state(
                ui,
                "No matching sources",
                "Try a different name or clear the filter. Your question scope is unchanged.",
                t,
            );
            return;
        }
        for source in sources {
            ui.push_id(("library-source", &source.id), |ui| {
                let selected = self.library.selected.as_deref() == Some(&source.id);
                let old = self.src.is_old(self.now_ms()) || self.service_unavailable();
                let sv = status_view::source_view(&source, self.view.v2);
                let scoped = self.scope.as_deref() == Some(&source.id);
                let tone = if old {
                    t.secondary
                } else {
                    tone_color(sv.tone, t)
                };
                let frame = components::card_selected(t, selected).show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    ui.horizontal(|ui| {
                        ui.add(
                            egui::Label::new(
                                RichText::new(&source.display_name).size(16.0).strong(),
                            )
                            .wrap(),
                        );
                        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                            components::pill(
                                ui,
                                &if old {
                                    format!("Last reported: {}", sv.readiness)
                                } else {
                                    sv.readiness.clone()
                                },
                                tone,
                                t,
                            );
                        });
                    });
                    if scoped {
                        ui.add_space(components::space::XS);
                        components::chip(
                            ui,
                            if self.scope_unavailable() {
                                "Selected scope · unavailable"
                            } else {
                                "Next question scope"
                            },
                            t,
                        );
                    }
                    if let Some(line) = sv.counts_line.as_ref().or(sv.legacy_detail.as_ref()) {
                        ui.add_space(components::space::XS);
                        shell::caption(ui, line, t);
                    }
                    for anomaly in &sv.anomalies {
                        ui.add(egui::Label::new(RichText::new(anomaly).color(t.warning)).wrap());
                    }
                    if inline && selected {
                        ui.add_space(components::space::SM);
                        egui::Frame::new()
                            .fill(t.surface)
                            .inner_margin(12)
                            .corner_radius(components::RADIUS_CONTROL)
                            .show(ui, |ui| self.library_detail(ui, &source, t));
                    }
                });
                let click = ui
                    .interact(
                        frame.response.rect,
                        frame.response.id.with("select"),
                        egui::Sense::click(),
                    )
                    .on_hover_cursor(egui::CursorIcon::PointingHand);
                if click.clicked() {
                    self.library.selected = Some(source.id.clone());
                }
                ui.add_space(components::space::SM);
            });
        }
    }

    fn library_selected_detail(&mut self, ui: &mut egui::Ui, t: Tokens) {
        let selected = self
            .library
            .selected
            .as_ref()
            .and_then(|id| self.src.list.iter().find(|s| &s.id == id))
            .cloned();
        if let Some(source) = selected {
            components::card(t).show(ui, |ui| {
                ui.set_width(ui.available_width());
                self.library_detail(ui, &source, t)
            });
        } else if self.library.selected.is_some() {
            ui.heading("Source unavailable");
            shell::caption(ui, "This source is no longer in the reported library. Choose another source to inspect. Your question scope has not been widened.", t);
        } else {
            components::card(t).show(ui, |ui| {
                ui.set_width(ui.available_width());
                ui.heading("Source details");
                shell::caption(
                    ui,
                    "Select a source to review readiness and choose it for your next question.",
                    t,
                );
                ui.add_space(components::space::MD);
                components::section_label(ui, "WHAT YOU CAN DO HERE", t);
                for line in [
                    "Check that a source is Ready before asking about it.",
                    "Use a source for your next question, or ask about it directly.",
                    "Refresh sources to see changes made with the Docket command line.",
                ] {
                    shell::caption(ui, format!("•  {line}"), t);
                }
            });
        }
    }

    fn library_detail(&mut self, ui: &mut egui::Ui, source: &SourceInfo, t: Tokens) {
        ui.add(egui::Label::new(RichText::new(&source.display_name).size(22.0).strong()).wrap());
        let sv = status_view::source_view(source, self.view.v2);
        let old = self.src.is_old(self.now_ms()) || self.service_unavailable();
        source_details(ui, &sv, old, t);
        ui.add_space(12.0);
        let active = source.status == "active";
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled(active, egui::Button::new("Use for next question"))
                .clicked()
            {
                self.library_scope(Some(source.id.clone()), false);
            }
            if shell::primary(ui, "Ask about this source", active, t).clicked() {
                self.library_scope(Some(source.id.clone()), true);
            }
        });
        shell::caption(
            ui,
            if active {
                "Choosing a scope affects only your next question. No question is submitted here."
            } else {
                "This source is unavailable for scoped questions. Choose another source or explicitly select All sources."
            },
            t,
        );
        if old {
            shell::caption(
                ui,
                "These are last-reported details; refresh to check current availability.",
                t,
            );
        }
        ui.add_space(12.0);
        egui::CollapsingHeader::new("Readiness and accounting details")
            .id_salt(("source-accounting", &source.id))
            .show(ui, |ui| {
                for line in &sv.tooltip {
                    ui.add(egui::Label::new(line).wrap());
                }
                if sv.tooltip.is_empty() {
                    shell::caption(ui, "No additional accounting details were reported.", t);
                }
            });
    }
}
