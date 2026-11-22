//! Reusable native components built only from theme tokens (cards, pills, search, empty states).
//!
//! Design notes (Astryx-inspired, recreated natively; no Astryx assets or code): a calm neutral canvas, white or
//! lifted card surfaces with a hairline border and a soft shadow, a 4/8-point spacing scale, generous radii,
//! small tinted status badges, and a single accent for primary action and selection.
use crate::theme::Tokens;
use eframe::egui::{self, Color32, RichText};

/// 4-point spacing scale.
pub mod space {
    pub const XS: f32 = 4.0;
    pub const SM: f32 = 8.0;
    pub const MD: f32 = 12.0;
    pub const LG: f32 = 16.0;
}
pub const RADIUS_CARD: u8 = 12;
pub const RADIUS_CONTROL: u8 = 8;

/// A raised surface: fill, hairline border, soft shadow.
pub fn card(t: Tokens) -> egui::Frame {
    egui::Frame::new()
        .fill(t.card)
        .stroke(egui::Stroke::new(1.0, t.card_border))
        .corner_radius(RADIUS_CARD)
        .inner_margin(space::LG as i8)
        .shadow(egui::Shadow {
            offset: [0, 1],
            blur: 6,
            spread: 0,
            color: Color32::from_black_alpha(if t.is_dark { 70 } else { 18 }),
        })
}

/// A card that shows it is the current selection (accent border, selection fill).
pub fn card_selected(t: Tokens, selected: bool) -> egui::Frame {
    let frame = card(t);
    if selected {
        frame
            .fill(t.selection)
            .stroke(egui::Stroke::new(1.5, t.accent))
    } else {
        frame
    }
}

/// Tinted background for a status color; contrast of `color` text on it is checked in tests.
pub fn tint(color: Color32, t: Tokens) -> Color32 {
    let a = if t.is_dark { 36 } else { 14 };
    Color32::from_rgba_unmultiplied(color.r(), color.g(), color.b(), a)
}

/// Small rounded status badge with a leading dot. Text stays readable without color (the label carries meaning).
pub fn pill(ui: &mut egui::Ui, text: &str, color: Color32, t: Tokens) -> egui::Response {
    egui::Frame::new()
        .fill(tint(color, t))
        .corner_radius(255)
        .inner_margin(egui::Margin::symmetric(10, 3))
        .show(ui, |ui| {
            ui.spacing_mut().item_spacing.x = 6.0;
            ui.horizontal(|ui| {
                let (rect, _) = ui.allocate_exact_size(egui::vec2(8.0, 8.0), egui::Sense::hover());
                ui.painter().circle_filled(rect.center(), 3.5, color);
                ui.label(RichText::new(text).size(12.0).color(color));
            });
        })
        .response
}

/// Neutral outlined chip (counts, metadata).
pub fn chip(ui: &mut egui::Ui, text: &str, t: Tokens) {
    egui::Frame::new()
        .fill(t.surface_secondary)
        .corner_radius(RADIUS_CONTROL)
        .inner_margin(egui::Margin::symmetric(8, 2))
        .show(ui, |ui| {
            ui.label(RichText::new(text).size(12.0).color(t.secondary));
        });
}

/// Small upper-case style section label.
pub fn section_label(ui: &mut egui::Ui, text: &str, t: Tokens) {
    ui.label(RichText::new(text).size(12.0).strong().color(t.secondary));
}

/// Search field with a painted magnifier. Returns the text edit response.
pub fn search_field(
    ui: &mut egui::Ui,
    text: &mut String,
    hint: &str,
    width: f32,
    t: Tokens,
) -> egui::Response {
    let inner = egui::Frame::new()
        .fill(t.surface)
        .stroke(egui::Stroke::new(1.0, t.card_border))
        .corner_radius(RADIUS_CONTROL)
        .inner_margin(egui::Margin::symmetric(10, 4))
        .show(ui, |ui| {
            ui.horizontal(|ui| {
                let (rect, _) =
                    ui.allocate_exact_size(egui::vec2(16.0, 16.0), egui::Sense::hover());
                let c = rect.center() - egui::vec2(1.5, 1.5);
                ui.painter()
                    .circle_stroke(c, 5.0, egui::Stroke::new(1.5, t.control));
                ui.painter().line_segment(
                    [c + egui::vec2(3.6, 3.6), c + egui::vec2(7.0, 7.0)],
                    egui::Stroke::new(1.5, t.control),
                );
                ui.add(
                    egui::TextEdit::singleline(text)
                        .hint_text(hint)
                        .desired_width((width - 56.0).max(80.0))
                        .frame(egui::Frame::NONE),
                )
            })
            .inner
        });
    inner.inner
}

/// Centered, calm empty state inside a card.
pub fn empty_state(ui: &mut egui::Ui, title: &str, body: &str, t: Tokens) {
    card(t).show(ui, |ui| {
        ui.set_width(ui.available_width());
        ui.vertical_centered(|ui| {
            ui.add_space(space::MD);
            ui.label(RichText::new(title).size(18.0).strong());
            ui.add_space(space::XS);
            ui.add(egui::Label::new(RichText::new(body).color(t.secondary)).wrap());
            ui.add_space(space::MD);
        });
    });
}
