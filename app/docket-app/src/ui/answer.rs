//! Presentation of simple comparison tables; stored answers and citation resolution stay unchanged.
use super::*;

struct AnswerTable<'a> {
    rows: Vec<Vec<&'a str>>,
    align: Vec<egui::Align>,
}

impl<'a> AnswerTable<'a> {
    /// Deliberately small Markdown subset. Ambiguous, escaped or oversized tables
    /// fall back to the original prose, rather than hiding or reinterpreting text.
    fn parse(text: &'a str) -> Option<Self> {
        let lines: Vec<_> = text.lines().collect();
        if !(3..=34).contains(&lines.len()) || text.contains(['\\', '`']) {
            return None;
        }
        let mut rows = Vec::new();
        for line in lines {
            let cells: Vec<_> = line
                .trim()
                .strip_prefix('|')?
                .strip_suffix('|')?
                .split('|')
                .map(str::trim)
                .collect();
            if !(2..=6).contains(&cells.len())
                || rows
                    .first()
                    .is_some_and(|r: &Vec<&str>| r.len() != cells.len())
            {
                return None;
            }
            rows.push(cells);
        }
        let mut align = Vec::new();
        for cell in &rows[1] {
            let rule = cell.strip_prefix(':').unwrap_or(cell);
            let rule = rule.strip_suffix(':').unwrap_or(rule);
            if rule.len() < 3 || !rule.bytes().all(|c| c == b'-') {
                return None;
            }
            align.push(if cell.starts_with(':') && cell.ends_with(':') {
                egui::Align::Center
            } else if cell.ends_with(':') {
                egui::Align::Max
            } else {
                egui::Align::Min
            });
        }
        rows.remove(1);
        Some(Self { rows, align })
    }
}

impl DocketApp {
    #[allow(clippy::too_many_arguments)]
    pub(super) fn answer_paragraph(
        &mut self,
        ui: &mut egui::Ui,
        idx: usize,
        pi: usize,
        paragraph: &str,
        result: &AskResult,
        order: &[usize],
        t: Tokens,
    ) {
        let mut segment_offset = 0;
        if let Some(table) = AnswerTable::parse(paragraph) {
            // Table rows use their text height, not the app-wide button row height.
            let saved_interact_height = ui.spacing().interact_size.y;
            let saved_row_gap = ui.spacing().item_spacing.y;
            ui.spacing_mut().interact_size.y = 0.0;
            ui.spacing_mut().item_spacing.y = 0.0;
            let width = ui.available_width();
            let gap = 16.0;
            let cell_width =
                (width - gap * (table.align.len() - 1) as f32) / table.align.len() as f32;
            for (row_index, row) in table.rows.iter().enumerate() {
                ui.horizontal_top(|ui| {
                    ui.spacing_mut().item_spacing.x = gap;
                    for (column, text) in row.iter().enumerate() {
                        ui.allocate_ui_with_layout(
                            egui::vec2(cell_width, 0.0),
                            egui::Layout::top_down(table.align[column]),
                            |ui| {
                                ui.set_width(cell_width);
                                // Use the same citation controls and global numbering inside cells.
                                self.answer_text(
                                    ui,
                                    idx,
                                    pi,
                                    &mut segment_offset,
                                    text,
                                    result,
                                    order,
                                    t,
                                    if row_index == 0 { 12.0 } else { 14.0 },
                                    table.align[column],
                                    row_index == 0,
                                );
                            },
                        );
                    }
                });
                ui.add_space(10.0);
                if row_index + 1 < table.rows.len() {
                    let (r, _) =
                        ui.allocate_exact_size(egui::vec2(width, 1.0), egui::Sense::hover());
                    ui.painter().line_segment(
                        [r.left_center(), r.right_center()],
                        egui::Stroke::new(1.0, if row_index == 0 { t.control } else { t.border }),
                    );
                    ui.add_space(10.0);
                }
            }
            ui.spacing_mut().interact_size.y = saved_interact_height;
            ui.spacing_mut().item_spacing.y = saved_row_gap;
        } else {
            self.answer_text(
                ui,
                idx,
                pi,
                &mut segment_offset,
                paragraph,
                result,
                order,
                t,
                16.0,
                egui::Align::Min,
                false,
            );
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn answer_text(
        &mut self,
        ui: &mut egui::Ui,
        idx: usize,
        pi: usize,
        segment_offset: &mut usize,
        text: &str,
        result: &AskResult,
        order: &[usize],
        t: Tokens,
        size: f32,
        align: egui::Align,
        header: bool,
    ) {
        let (segments, local_order) = model::layout(text, &result.citations);
        // A non-interactive cell can use the column's full alignment. A wrapping
        // inline flow is reserved for prose and cells with citation controls.
        if align != egui::Align::Min && segments.iter().all(|s| matches!(s, Segment::Text(_))) {
            ui.add(
                egui::Label::new(
                    RichText::new(text)
                        .size(size)
                        .line_height(Some(22.0))
                        .color(if header { t.secondary } else { t.text }),
                )
                .selectable(true)
                .wrap()
                .halign(align),
            );
            *segment_offset += segments.len();
            return;
        }
        ui.horizontal_wrapped(|ui| {
            ui.spacing_mut().item_spacing = egui::vec2(4.0, 2.0);
            ui.spacing_mut().interact_size.y = 24.0;
            for (si, segment) in segments.iter().enumerate() {
                match segment {
                    Segment::Text(text) => {
                        let label = egui::Label::new(
                            RichText::new(*text)
                                .size(size)
                                .line_height(Some(if size == 16.0 { 28.0 } else { 22.0 }))
                                .color(if header { t.secondary } else { t.text }),
                        )
                        .selectable(true)
                        .wrap()
                        .halign(align);
                        ui.add(label);
                    }
                    Segment::Cite(n) => {
                        let ci = local_order[*n];
                        let n = order.iter().position(|i| *i == ci).unwrap_or(*n);
                        ui.push_id(*segment_offset + si, |ui| {
                            self.citation_control(
                                ui,
                                idx,
                                n,
                                &result.citations[ci],
                                Some((pi, *segment_offset + si)),
                                t,
                            );
                        });
                    }
                }
            }
        });
        *segment_offset += segments.len();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn comparison_table_keeps_values_and_citation_labels_verbatim() {
        let text = "| Agreement | Rent |\n| :--- | ---: |\n| Lease A | $3,275 [a#1] |\n| Lease B | $4,100 [b#2] |";
        let t = AnswerTable::parse(text).unwrap();
        assert_eq!(t.rows[1], ["Lease A", "$3,275 [a#1]"]);
        assert_eq!(t.rows[2], ["Lease B", "$4,100 [b#2]"]);
        assert_eq!(t.align, [egui::Align::Min, egui::Align::Max]);
    }
    #[test]
    fn uncertain_tables_remain_prose_without_dropping_text() {
        for text in [
            "ordinary | prose",
            "| A | B |\n| ::--- | --- |\n| x | y |",
            "| A | B |\n| --- | --- |\n| missing |",
            "| A | B |\n| --- | --- |\n| escaped\\|pipe | B |",
            "| A | B |\n| -- | --- |\n| x | y |",
        ] {
            assert!(AnswerTable::parse(text).is_none(), "{text}");
        }
    }
}

#[cfg(test)]
mod visual_tests {
    use super::*;
    use crate::ui::tests::app;

    #[test]
    fn comparison_cells_wrap_and_numeric_columns_align_without_changing_the_result() {
        for theme in [Theme::Porcelain, Theme::Obsidian] {
            for width in [400.0, 680.0] {
                let ctx = egui::Context::default();
                theme.apply(&ctx);
                let mut a = app(&ctx);
                a.shell.theme = theme;
                let result = AskResult {
                    answer: "| Agreement | Monthly rent | Notice |\n| :--- | ---: | ---: |\n| Lease A | $3,275 | 60 days |\n| Lease B | $4,100 | 30 days |".into(),
                    ..Default::default()
                };
                let original = result.clone();
                for _ in 0..3 {
                    let mut out = ctx.run_ui(
                        egui::RawInput {
                            screen_rect: Some(egui::Rect::from_min_size(
                                egui::Pos2::ZERO,
                                egui::vec2(width + 32.0, 600.0),
                            )),
                            ..Default::default()
                        },
                        |ui| {
                            egui::CentralPanel::default().show(ui, |ui| {
                                ui.set_width(width);
                                a.answer_card(ui, 0, &result, 1.0);
                            });
                        },
                    );
                    out.textures_delta.clear();
                    fn texts(
                        shape: &egui::epaint::Shape,
                        clip: egui::Rect,
                        found: &mut Vec<(String, egui::Rect)>,
                    ) {
                        match shape {
                            egui::epaint::Shape::Text(t) => {
                                let r = t.galley.rect.translate(t.pos.to_vec2());
                                assert!(
                                    clip.expand(0.5).contains_rect(r),
                                    "clipped answer text: {} {r:?} {clip:?}",
                                    t.galley.job.text
                                );
                                found.push((t.galley.job.text.clone(), r));
                            }
                            egui::epaint::Shape::Vec(v) => {
                                for s in v {
                                    texts(s, clip, found);
                                }
                            }
                            _ => {}
                        }
                    }
                    let mut found = vec![];
                    for s in &out.shapes {
                        texts(&s.shape, s.clip_rect, &mut found);
                    }
                    for expected in [
                        "Agreement",
                        "Monthly rent",
                        "Notice",
                        "$3,275",
                        "$4,100",
                        "60 days",
                        "30 days",
                    ] {
                        assert!(
                            found.iter().any(|(s, _)| s == expected),
                            "missing {expected}: {found:?}"
                        );
                    }
                    let rect = |label: &str| found.iter().find(|(s, _)| s == label).unwrap().1;
                    assert!((rect("$3,275").right() - rect("$4,100").right()).abs() < 1.0);
                    assert!((rect("60 days").right() - rect("30 days").right()).abs() < 1.0);
                    assert!((rect("Monthly rent").right() - rect("$4,100").right()).abs() < 1.0);
                    assert!((rect("Notice").right() - rect("30 days").right()).abs() < 1.0);
                    assert!(
                        rect("$4,100").top() - rect("$3,275").top() < 58.0,
                        "table rows should be easy to scan"
                    );
                    assert!(!found.iter().any(|(s, _)| s.contains("---:")));
                    out.textures_delta.clear();
                }
                assert_eq!(
                    result, original,
                    "formatting must not change stored text or metadata"
                );
                assert_eq!(DocketApp::copy_answer(&result), original.answer);
            }
        }
    }
}
