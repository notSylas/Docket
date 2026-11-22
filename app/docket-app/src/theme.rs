//! Semantic colors shared by one interface; only these tokens vary by theme.
use eframe::egui::{self, Color32, FontFamily, FontId, Stroke, TextStyle};

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Theme {
    #[default]
    Obsidian,
    Porcelain,
}

#[derive(Clone, Copy)]
pub struct Tokens {
    pub canvas: Color32,
    pub nav: Color32,
    pub surface: Color32,
    pub surface_secondary: Color32,
    pub selection: Color32,
    pub hover: Color32,
    pub pressed: Color32,
    pub text: Color32,
    pub secondary: Color32,
    pub disabled: Color32,
    pub border: Color32,
    pub control: Color32,
    pub accent: Color32,
    pub on_accent: Color32,
    pub accent_hover: Color32,
    pub accent_pressed: Color32,
    pub focus: Color32,
    pub success: Color32,
    pub warning: Color32,
    pub danger: Color32,
    pub info: Color32,
    pub evidence: Color32,
    /// Raised card surface and its hairline border.
    pub card: Color32,
    pub card_border: Color32,
    pub is_dark: bool,
}
fn rgb(hex: u32) -> Color32 {
    Color32::from_rgb((hex >> 16) as u8, (hex >> 8) as u8, hex as u8)
}
impl Theme {
    fn key(self) -> &'static str {
        match self {
            Self::Obsidian => "obsidian",
            Self::Porcelain => "porcelain",
        }
    }
    /// Where the remembered appearance lives: `DOCKET_UI_PREFS`, else the user config directory. Presentation only.
    fn pref_path() -> Option<std::path::PathBuf> {
        if let Some(p) = std::env::var_os("DOCKET_UI_PREFS") {
            return Some(p.into());
        }
        let base = std::env::var_os("XDG_CONFIG_HOME")
            .map(std::path::PathBuf::from)
            .or_else(|| {
                std::env::var_os("HOME").map(|h| std::path::Path::new(&h).join(".config"))
            })?;
        Some(base.join("docket").join("ui-theme"))
    }
    pub fn load_from(path: &std::path::Path) -> Self {
        match std::fs::read_to_string(path).ok().as_deref().map(str::trim) {
            Some("porcelain") => Self::Porcelain,
            _ => Self::Obsidian,
        }
    }
    pub fn save_to(self, path: &std::path::Path) {
        if let Some(dir) = path.parent() {
            let _ = std::fs::create_dir_all(dir);
        }
        let _ = std::fs::write(path, self.key());
    }
    /// The theme the user last chose (Obsidian when nothing valid is stored).
    pub fn load() -> Self {
        Self::pref_path().map_or(Self::Obsidian, |p| Self::load_from(&p))
    }
    /// Remember the user's explicit choice; best effort, never blocks the UI.
    pub fn save(self) {
        // Unit tests drive theme switches through the shell; they must never write the user's real settings.
        if cfg!(test) {
            return;
        }
        if let Some(p) = Self::pref_path() {
            self.save_to(&p);
        }
    }
    pub fn name(self) -> &'static str {
        match self {
            Self::Obsidian => "Obsidian & Silver",
            Self::Porcelain => "Porcelain & Ink",
        }
    }
    pub fn other(self) -> Self {
        match self {
            Self::Obsidian => Self::Porcelain,
            Self::Porcelain => Self::Obsidian,
        }
    }
    pub fn tokens(self) -> Tokens {
        match self {
            Self::Obsidian => Tokens {
                canvas: rgb(0x0f1217),
                nav: rgb(0x0b0e12),
                surface: rgb(0x151a21),
                surface_secondary: rgb(0x1b212a),
                selection: rgb(0x1f2c44),
                hover: rgb(0x222a35),
                pressed: rgb(0x2b3a55),
                text: rgb(0xedf1f7),
                secondary: rgb(0xa9b5c6),
                disabled: rgb(0x8d9bae),
                border: rgb(0x2a313c),
                control: rgb(0x7f90a8),
                accent: rgb(0x8fb0ff),
                on_accent: rgb(0x0c1830),
                accent_hover: rgb(0xa9c2ff),
                accent_pressed: rgb(0x7599f0),
                focus: rgb(0x9ec0ff),
                success: rgb(0x7fd1a8),
                warning: rgb(0xe5c07b),
                danger: rgb(0xf29b9b),
                info: rgb(0x8fb0ff),
                evidence: rgb(0x1b2a45),
                card: rgb(0x181d25),
                card_border: rgb(0x2a313c),
                is_dark: true,
            },
            Self::Porcelain => Tokens {
                canvas: rgb(0xf6f7f9),
                nav: rgb(0xeceff3),
                surface: rgb(0xffffff),
                surface_secondary: rgb(0xeff1f5),
                selection: rgb(0xe4ecff),
                hover: rgb(0xe8ecf3),
                pressed: rgb(0xd8e1f5),
                text: rgb(0x151a22),
                secondary: rgb(0x4b5667),
                disabled: rgb(0x56627a),
                border: rgb(0xdfe3ea),
                control: rgb(0x6b7a90),
                accent: rgb(0x2850c8),
                on_accent: rgb(0xffffff),
                accent_hover: rgb(0x2043a8),
                accent_pressed: rgb(0x1a3787),
                focus: rgb(0x2a5bd7),
                success: rgb(0x23704d),
                warning: rgb(0x7a5410),
                danger: rgb(0xa1323c),
                info: rgb(0x2f5aa8),
                evidence: rgb(0xe8eefc),
                card: rgb(0xffffff),
                card_border: rgb(0xdfe3ea),
                is_dark: false,
            },
        }
    }
    pub fn apply(self, ctx: &egui::Context) {
        let t = self.tokens();
        let mut v = match self {
            Self::Obsidian => egui::Visuals::dark(),
            Self::Porcelain => egui::Visuals::light(),
        };
        v.override_text_color = Some(t.text);
        v.panel_fill = t.canvas;
        v.window_fill = t.surface;
        v.extreme_bg_color = t.surface;
        v.faint_bg_color = t.surface_secondary;
        v.hyperlink_color = t.accent;
        v.selection.bg_fill = t.selection;
        v.selection.stroke = Stroke::new(1.0, t.text);
        v.window_stroke = Stroke::new(1.0, t.border);
        v.window_corner_radius = egui::CornerRadius::same(14);
        v.window_shadow = egui::Shadow {
            offset: [0, 8],
            blur: 24,
            spread: 0,
            color: Color32::from_black_alpha(if t.is_dark { 110 } else { 38 }),
        };
        v.popup_shadow = v.window_shadow;
        v.widgets.noninteractive.bg_fill = t.surface;
        v.widgets.noninteractive.fg_stroke = Stroke::new(1.0, t.secondary);
        v.widgets.noninteractive.bg_stroke = Stroke::new(1.0, t.border);
        v.widgets.inactive.bg_fill = t.surface_secondary;
        v.widgets.inactive.weak_bg_fill = Color32::TRANSPARENT;
        v.widgets.inactive.fg_stroke = Stroke::new(1.0, t.text);
        v.widgets.inactive.bg_stroke = Stroke::new(1.0, t.border);
        v.widgets.hovered.bg_fill = t.hover;
        v.widgets.hovered.weak_bg_fill = t.hover;
        v.widgets.hovered.fg_stroke = Stroke::new(1.0, t.text);
        v.widgets.hovered.bg_stroke = Stroke::new(1.0, t.control);
        v.widgets.active.bg_fill = t.pressed;
        v.widgets.active.weak_bg_fill = t.pressed;
        v.widgets.active.fg_stroke = Stroke::new(1.0, t.text);
        v.widgets.active.bg_stroke = Stroke::new(2.0, t.focus);
        for w in [
            &mut v.widgets.inactive,
            &mut v.widgets.hovered,
            &mut v.widgets.active,
            &mut v.widgets.noninteractive,
        ] {
            w.corner_radius = egui::CornerRadius::same(8);
        }
        ctx.set_visuals(v);
        ctx.global_style_mut(|s| {
            s.text_styles = [
                (
                    TextStyle::Heading,
                    FontId::new(23.0, FontFamily::Proportional),
                ),
                (TextStyle::Body, FontId::new(15.0, FontFamily::Proportional)),
                (
                    TextStyle::Button,
                    FontId::new(14.0, FontFamily::Proportional),
                ),
                (
                    TextStyle::Small,
                    FontId::new(12.0, FontFamily::Proportional),
                ),
                (
                    TextStyle::Monospace,
                    FontId::new(12.0, FontFamily::Monospace),
                ),
            ]
            .into();
            s.spacing.item_spacing = egui::vec2(8.0, 8.0);
            s.spacing.menu_margin = egui::Margin::same(8);
            s.spacing.button_padding = egui::vec2(12.0, 8.0);
            s.spacing.interact_size.y = 36.0;
            s.spacing.window_margin = egui::Margin::same(24);
            s.visuals.interact_cursor = Some(egui::CursorIcon::PointingHand);
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn luminance(c: Color32) -> f64 {
        let channel = |b: u8| {
            let s = f64::from(b) / 255.0;
            if s <= 0.04045 {
                s / 12.92
            } else {
                ((s + 0.055) / 1.055).powf(2.4)
            }
        };
        0.2126 * channel(c.r()) + 0.7152 * channel(c.g()) + 0.0722 * channel(c.b())
    }
    fn ratio(a: Color32, b: Color32) -> f64 {
        let a = luminance(a);
        let b = luminance(b);
        (a.max(b) + 0.05) / (a.min(b) + 0.05)
    }
    #[test]
    fn reading_status_and_focus_tokens_meet_contrast_targets() {
        for theme in [Theme::Obsidian, Theme::Porcelain] {
            let t = theme.tokens();
            for background in [
                t.canvas,
                t.nav,
                t.surface,
                t.surface_secondary,
                t.selection,
                t.evidence,
                t.hover,
                t.pressed,
            ] {
                assert!(ratio(t.text, background) >= 4.5, "{theme:?} reading text");
            }
            for background in [t.canvas, t.nav, t.surface, t.surface_secondary] {
                for fg in [
                    t.secondary,
                    t.disabled,
                    t.accent,
                    t.success,
                    t.warning,
                    t.danger,
                    t.info,
                ] {
                    assert!(
                        ratio(fg, background) >= 4.5,
                        "{theme:?}: {fg:?} on {background:?}"
                    );
                }
                assert!(ratio(t.focus, background) >= 3.0);
                assert!(ratio(t.control, background) >= 3.0);
            }
            for bg in [t.accent, t.accent_hover, t.accent_pressed] {
                assert!(ratio(t.on_accent, bg) >= 4.5);
            }
        }
    }

    fn over(fg: Color32, bg: Color32) -> Color32 {
        let a = f64::from(fg.a()) / 255.0;
        let mix = |f: u8, b: u8| (f64::from(f) * a + f64::from(b) * (1.0 - a)).round() as u8;
        Color32::from_rgb(
            mix(fg.r(), bg.r()),
            mix(fg.g(), bg.g()),
            mix(fg.b(), bg.b()),
        )
    }
    #[test]
    fn status_pills_stay_readable_on_their_tinted_background_and_cards_are_distinct() {
        for theme in [Theme::Obsidian, Theme::Porcelain] {
            let t = theme.tokens();
            for surface in [t.card, t.surface, t.surface_secondary, t.canvas] {
                for color in [t.success, t.warning, t.danger, t.info, t.secondary] {
                    let bg = over(crate::components::tint(color, t), surface);
                    assert!(
                        ratio(color, bg) >= 4.5,
                        "{theme:?}: pill {color:?} on {bg:?}"
                    );
                }
            }
            assert!(
                ratio(t.card_border, t.canvas) >= 1.1,
                "{theme:?}: card edge visible"
            );
            assert_eq!(t.is_dark, theme == Theme::Obsidian);
        }
    }

    #[test]
    fn remembered_theme_round_trips_and_bad_or_missing_files_fall_back() {
        let dir = std::env::temp_dir().join(format!("docket-theme-test-{}", std::process::id()));
        let file = dir.join("nested").join("ui-theme");
        assert_eq!(Theme::load_from(&file), Theme::Obsidian, "missing file");
        Theme::Porcelain.save_to(&file);
        assert_eq!(Theme::load_from(&file), Theme::Porcelain);
        Theme::Obsidian.save_to(&file);
        assert_eq!(Theme::load_from(&file), Theme::Obsidian);
        std::fs::write(&file, "neon\u{0}").unwrap();
        assert_eq!(Theme::load_from(&file), Theme::Obsidian, "unknown value");
        let _ = std::fs::remove_dir_all(&dir);
    }
}
