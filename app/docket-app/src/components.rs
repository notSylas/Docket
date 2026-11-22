//! Reusable native components built only from theme tokens (cards, pills, search, empty states).
//!
//! Design notes (Astryx-inspired, recreated natively; no Astryx assets or code): a calm neutral canvas, white or
//! lifted card surfaces with a hairline border and a soft shadow, a 4/8-point spacing scale, generous radii,
//! small tinted status badges, and a single accent for primary action and selection.
use crate::theme::Tokens;
use eframe::egui::{self, Color32, RichText};

pub use crate::theme::space;
pub const RADIUS_CARD: u8 = crate::theme::radius::MD;
pub const RADIUS_CONTROL: u8 = crate::theme::radius::SM;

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
            color: t.shadow,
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
    let _ = t; // one alpha for both themes: the lowest that keeps status text above 4.5:1 on every surface
    let a = 14;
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

/// shadcn button variants used by Docket (see `shadcn_egui::components::button`).
#[derive(Clone, Copy)]
pub enum Variant {
    Default,
    Outline,
    Secondary,
    Ghost,
    Destructive,
}
impl From<Variant> for shadcn_egui::components::button::ButtonVariant {
    fn from(v: Variant) -> Self {
        use shadcn_egui::components::button::ButtonVariant as B;
        match v {
            Variant::Default => B::Default,
            Variant::Outline => B::Outline,
            Variant::Secondary => B::Secondary,
            Variant::Ghost => B::Ghost,
            Variant::Destructive => B::Destructive,
        }
    }
}
pub fn button(ui: &mut egui::Ui, label: &str, variant: Variant) -> egui::Response {
    ui.add(shadcn_egui::components::button::Button::new(label).variant(variant))
}
pub fn button_sm(ui: &mut egui::Ui, label: &str, variant: Variant) -> egui::Response {
    ui.add(
        shadcn_egui::components::button::Button::new(label)
            .variant(variant)
            .size(shadcn_egui::components::button::ButtonSize::Sm),
    )
}
pub fn spinner(ui: &mut egui::Ui) {
    ui.add(shadcn_egui::components::spinner::Spinner::new());
}

/// Loading placeholder: calm opacity pulse (no layout shift). Honors a reduced-motion request by holding still.
pub fn skeleton(ui: &mut egui::Ui, lines: usize, t: Tokens) {
    let reduced = ui.style().animation_time <= 0.0; // egui has no OS reduced-motion flag; a zero animation time is the opt-out
    let phase = if reduced {
        0.5
    } else {
        ui.ctx()
            .request_repaint_after(std::time::Duration::from_millis(60));
        (ui.input(|i| i.time) * 1.6).sin() as f32 * 0.5 + 0.5
    };
    let color = t.surface_secondary.gamma_multiply(0.55 + 0.45 * phase);
    for i in 0..lines {
        let w = ui.available_width() * if i + 1 == lines { 0.6 } else { 1.0 };
        let (rect, _) = ui.allocate_exact_size(egui::vec2(w, 12.0), egui::Sense::hover());
        ui.painter().rect_filled(rect, 4, color);
        ui.add_space(space::XS);
    }
}
