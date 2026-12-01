//! Small reusable shell primitives; all sizes are logical points.
use crate::theme::Tokens;
use eframe::egui::{self, RichText};

pub const GUTTER: i8 = 24;
pub const NAV_WIDTH: f32 = 216.0;
pub const INSPECTOR_WIDTH: f32 = 384.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Destination {
    Assistant,
    Library,
}

impl Destination {
    pub fn name(self) -> &'static str {
        match self {
            Self::Assistant => "Assistant",
            Self::Library => "Library",
        }
    }
}

#[derive(Debug, Clone, Copy)]
pub struct Layout {
    pub navigation: bool,
    pub inspector_side: bool,
}

impl Layout {
    pub fn for_width(width: f32) -> Self {
        Self {
            navigation: width >= 900.0,
            inspector_side: width >= 1220.0,
        }
    }
}

pub fn caption(ui: &mut egui::Ui, text: impl Into<String>, t: Tokens) {
    ui.label(RichText::new(text.into()).size(13.0).color(t.secondary));
}

pub fn section(ui: &mut egui::Ui, title: &str, t: Tokens) {
    ui.label(RichText::new(title).size(12.0).strong().color(t.secondary));
}

pub fn primary(ui: &mut egui::Ui, title: &str, enabled: bool, t: Tokens) -> egui::Response {
    ui.scope(|ui| {
        let v = ui.visuals_mut();
        v.widgets.inactive.weak_bg_fill = t.accent;
        v.widgets.inactive.bg_fill = t.accent;
        v.widgets.hovered.weak_bg_fill = t.accent_hover;
        v.widgets.hovered.bg_fill = t.accent_hover;
        v.widgets.active.weak_bg_fill = t.accent_pressed;
        v.widgets.active.bg_fill = t.accent_pressed;
        ui.add_enabled(
            enabled,
            egui::Button::new(RichText::new(title).color(t.on_accent)),
        )
    })
    .inner
}

pub fn notice(ui: &mut egui::Ui, title: &str, detail: &str, t: Tokens) {
    egui::Frame::new()
        .inner_margin(16)
        .fill(t.surface_secondary)
        .corner_radius(6)
        .show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.label(RichText::new(title).strong());
            caption(ui, detail, t);
        });
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn narrow_windows_never_squeeze_an_inspector_beside_the_answer() {
        for width in [640.0, 720.0, 1040.0, 1219.0] {
            assert!(!Layout::for_width(width).inspector_side);
        }
        assert!(!Layout::for_width(640.0).navigation);
        assert!(Layout::for_width(1440.0).inspector_side);
    }
}

#[derive(Clone, Copy)]
pub enum Icon {
    Assistant,
    Library,
    Search,
    Settings,
    Document,
}

/// Small geometric icon set painted in logical points; no platform glyph fallback.
pub fn icon(p: &egui::Painter, center: egui::Pos2, icon: Icon, color: egui::Color32) {
    let r = egui::Rect::from_center_size(center, egui::vec2(16.0, 16.0));
    let stroke = egui::Stroke::new(1.35, color);
    match icon {
        Icon::Search => {
            p.circle_stroke(center - egui::vec2(2.0, 2.0), 5.0, stroke);
            p.line_segment([center + egui::vec2(2.0, 2.0), r.right_bottom()], stroke);
        }
        Icon::Assistant => {
            p.rect_stroke(
                r.shrink2(egui::vec2(0.0, 2.0)),
                3,
                stroke,
                egui::StrokeKind::Inside,
            );
            p.line_segment(
                [r.left_bottom(), r.left_bottom() - egui::vec2(-4.0, 4.0)],
                stroke,
            );
            p.line_segment(
                [
                    center - egui::vec2(4.0, 1.0),
                    center + egui::vec2(4.0, -1.0),
                ],
                stroke,
            );
        }
        Icon::Library => {
            for x in [-5.0, 0.0, 5.0] {
                p.line_segment(
                    [center + egui::vec2(x, -6.0), center + egui::vec2(x, 6.0)],
                    stroke,
                );
            }
            p.line_segment([r.left_bottom(), r.right_bottom()], stroke);
        }
        Icon::Settings => {
            p.circle_stroke(center, 6.0, stroke);
            p.circle_stroke(center, 2.0, stroke);
            for d in [egui::vec2(0.0, 8.0), egui::vec2(8.0, 0.0)] {
                p.line_segment([center - d, center + d], stroke);
            }
        }
        Icon::Document => {
            p.rect_stroke(
                r.shrink2(egui::vec2(2.0, 0.0)),
                2,
                stroke,
                egui::StrokeKind::Inside,
            );
            for y in [-3.0, 1.0, 5.0] {
                p.line_segment(
                    [center + egui::vec2(-3.0, y), center + egui::vec2(3.0, y)],
                    stroke,
                );
            }
        }
    }
}

pub fn row_button(
    ui: &mut egui::Ui,
    label: &str,
    trailing: &str,
    selected: bool,
    glyph: Icon,
    t: Tokens,
) -> egui::Response {
    let response = ui.add_sized(
        [ui.available_width(), 38.0],
        egui::Button::new(format!("      {label}"))
            .right_text(RichText::new(trailing).size(11.0).color(t.secondary))
            .selected(selected),
    );
    icon(
        ui.painter(),
        response.rect.left_center() + egui::vec2(18.0, 0.0),
        glyph,
        if ui.is_enabled() {
            t.secondary
        } else {
            t.disabled
        },
    );
    if selected {
        let r = response.rect;
        ui.painter().line_segment(
            [
                r.left_top() + egui::vec2(1.0, 10.0),
                r.left_bottom() + egui::vec2(1.0, -10.0),
            ],
            egui::Stroke::new(2.0, t.accent),
        );
    }
    response
}

pub fn prose(ui: &mut egui::Ui, text: &str, t: Tokens) {
    let mut job = egui::text::LayoutJob::default();
    job.append(
        text,
        0.0,
        egui::TextFormat {
            font_id: egui::FontId::proportional(16.0),
            color: t.text,
            line_height: Some(25.0),
            ..Default::default()
        },
    );
    ui.add(egui::Label::new(job).selectable(true).wrap());
}

pub fn status(ui: &mut egui::Ui, text: &str, color: egui::Color32) {
    ui.horizontal(|ui| {
        let (r, _) = ui.allocate_exact_size(egui::vec2(8.0, 16.0), egui::Sense::hover());
        ui.painter().circle_filled(r.center(), 2.5, color);
        ui.label(RichText::new(text).size(12.0).color(color));
    });
}

/// Inputs have an essential boundary; quiet action controls do not.
pub fn input_frame(t: Tokens) -> egui::Frame {
    egui::Frame::new()
        .fill(t.surface)
        .stroke(egui::Stroke::new(1.0, t.control))
        .corner_radius(6)
        .inner_margin(egui::Margin::symmetric(12, 8))
}

/// Planned destinations are readable labels, not actionable buttons.
pub fn planned_row(ui: &mut egui::Ui, label: &str, glyph: Icon, t: Tokens) {
    let (rect, response) =
        ui.allocate_exact_size(egui::vec2(ui.available_width(), 38.0), egui::Sense::hover());
    response.widget_info(|| {
        egui::WidgetInfo::labeled(egui::Role::Label, true, format!("{label} (planned)"))
    });
    icon(
        ui.painter(),
        rect.left_center() + egui::vec2(18.0, 0.0),
        glyph,
        t.disabled,
    );
    ui.painter().text(
        rect.left_center() + egui::vec2(32.0, 0.0),
        egui::Align2::LEFT_CENTER,
        label,
        egui::FontId::proportional(14.0),
        t.disabled,
    );
    response.on_hover_text("Planned destination");
}

pub fn modal_frame(t: Tokens) -> egui::Frame {
    egui::Frame::new()
        .fill(t.surface)
        .stroke(egui::Stroke::new(1.0, t.border))
        .corner_radius(10)
        .inner_margin(24)
}

pub fn scope_choice(
    ui: &mut egui::Ui,
    value: &mut Option<String>,
    choice: Option<String>,
    label: &str,
    t: Tokens,
) {
    ui.scope(|ui| {
        ui.visuals_mut().widgets.inactive.bg_stroke = egui::Stroke::new(1.0, t.control);
        ui.radio_value(value, choice, label);
    });
}

/// Evidence controls have a persistent surface and an explicit action label.
pub fn citation_link(
    ui: &mut egui::Ui,
    number: usize,
    title: &str,
    selected: bool,
    t: Tokens,
) -> egui::Response {
    ui.scope(|ui| {
        ui.visuals_mut().widgets.inactive.weak_bg_fill = t.surface_secondary;
        ui.add_sized(
            [ui.available_width(), 42.0],
            egui::Button::new(RichText::new(format!("[{number}]  {title}")).color(t.accent))
                .right_text(
                    RichText::new(if selected {
                        "Viewing passage"
                    } else {
                        "Open passage"
                    })
                    .size(12.0)
                    .color(t.accent),
                )
                .selected(selected)
                .wrap(),
        )
    })
    .inner
}

pub fn response_heading(ui: &mut egui::Ui, status: &str, t: Tokens) {
    ui.horizontal(|ui| {
        let (r, _) = ui.allocate_exact_size(egui::vec2(26.0, 26.0), egui::Sense::hover());
        ui.painter().rect_filled(r, 6, t.selection);
        icon(ui.painter(), r.center(), Icon::Assistant, t.accent);
        ui.label(RichText::new("Docket").size(16.0).strong());
        caption(ui, status, t);
    });
}
