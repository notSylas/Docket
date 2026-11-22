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
    #[cfg_attr(not(test), allow(dead_code))] // palette fields guarded by the contrast tests
    pub on_accent: Color32,
    #[cfg_attr(not(test), allow(dead_code))] // palette fields guarded by the contrast tests
    pub accent_hover: Color32,
    #[cfg_attr(not(test), allow(dead_code))] // palette fields guarded by the contrast tests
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
    #[cfg_attr(not(test), allow(dead_code))]
    // checked by tests; widgets read the palette, not the mode
    pub is_dark: bool,
    /// MediFlow `bg.raised`: dialogs, menus, composer.
    pub raised: Color32,
    /// MediFlow `border.strong`: separators that must be seen.
    pub border_strong: Color32,
    /// Filled destructive controls (white text on it is contrast-tested); `danger` is the text color.
    pub danger_fill: Color32,
    pub shadow: Color32,
    pub scrim: Color32,
}

/// Named spacing scale (points).
#[allow(dead_code)] // a named scale: members exist for use as screens adopt them
pub mod space {
    pub const XS: f32 = 4.0;
    pub const SM: f32 = 8.0;
    pub const MD: f32 = 12.0;
    pub const LG: f32 = 16.0;
    pub const XL: f32 = 24.0;
}
/// Named radius scale (points), after MediFlow `radius {sm 8, md 12, lg 16}`.
#[allow(dead_code)] // a named scale: members exist for use as screens adopt them
pub mod radius {
    pub const SM: u8 = 8;
    pub const MD: u8 = 12;
    pub const LG: u8 = 16;
}
/// Named type scale (points). One family, weights by role; reading text is larger than UI text.
#[allow(dead_code)] // a named scale: members exist for use as screens adopt them
pub mod ty {
    pub const CAPTION: f32 = 12.0;
    pub const LABEL: f32 = 13.0;
    pub const UI: f32 = 14.0;
    pub const BODY: f32 = 15.0;
    pub const READING: f32 = 16.0;
    pub const TITLE: f32 = 20.0;
    pub const HEADING: f32 = 24.0;
}

fn mix(a: Color32, b: Color32, t: f32) -> Color32 {
    let m = |x: u8, y: u8| (f32::from(x) * (1.0 - t) + f32::from(y) * t).round() as u8;
    Color32::from_rgb(m(a.r(), b.r()), m(a.g(), b.g()), m(a.b(), b.b()))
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
            Self::Obsidian => {
                // MediFlow audit 2.7 dark values; derived steps are mixes of those values only.
                let (canvas, surface, raised) = (rgb(0x14161c), rgb(0x1e2129), rgb(0x262a35));
                let accent = rgb(0x6b97ff);
                Tokens {
                    canvas,
                    nav: canvas,
                    surface,
                    surface_secondary: raised,
                    // selection/pressed tints kept light enough for accent text (checked by test)
                    selection: mix(surface, accent, 0.14),
                    hover: mix(surface, raised, 0.6),
                    pressed: mix(raised, accent, 0.05),
                    text: rgb(0xffffff),
                    secondary: rgb(0xa9afbd),
                    // audit tertiary #8E8D8D measures 4.33:1 on raised (< 4.5); lightened to #9A9999
                    disabled: rgb(0x9a9999),
                    border: rgb(0x2b2f3a),
                    control: rgb(0x7c8396),
                    accent,
                    on_accent: rgb(0x0b0c10),
                    accent_hover: mix(accent, rgb(0xffffff), 0.18),
                    accent_pressed: mix(accent, rgb(0x000000), 0.12),
                    focus: accent,
                    success: rgb(0x45d67f),
                    warning: rgb(0xf0b84a),
                    danger: rgb(0xff6369),
                    info: accent,
                    evidence: mix(surface, accent, 0.12),
                    card: surface,
                    card_border: rgb(0x2b2f3a),
                    is_dark: true,
                    raised,
                    border_strong: rgb(0x3a3f4d),
                    danger_fill: rgb(0xc4262c),
                    shadow: Color32::from_black_alpha(110),
                    scrim: Color32::from_black_alpha(171),
                }
            }
            Self::Porcelain => {
                // MediFlow audit 2.7 light values. `raised` is white in the audit, so the secondary surface is
                // a mix of canvas and border to keep a visible hierarchy.
                let (canvas, surface, border) = (rgb(0xf4f6fb), rgb(0xffffff), rgb(0xe6e9f2));
                let accent = rgb(0x1f5fff);
                Tokens {
                    canvas,
                    nav: canvas,
                    surface,
                    surface_secondary: mix(canvas, border, 0.25),
                    selection: mix(surface, accent, 0.06),
                    hover: mix(canvas, border, 0.25),
                    pressed: mix(canvas, border, 0.32),
                    text: rgb(0x10131a),
                    secondary: rgb(0x5b6478),
                    disabled: rgb(0x6b6969),
                    border,
                    control: rgb(0x6b7488),
                    accent,
                    on_accent: rgb(0xffffff),
                    accent_hover: mix(accent, rgb(0x000000), 0.12),
                    accent_pressed: mix(accent, rgb(0x000000), 0.24),
                    focus: accent,
                    // audit #0A8F3F measures 4.19:1 on white (< 4.5) as text; darkened to #087A35
                    success: rgb(0x087a35),
                    warning: rgb(0x8a5a00),
                    // audit #D61E24 is 4.52:1 on the secondary surface and fails on its own tint; darkened 10%
                    danger: mix(rgb(0xd61e24), rgb(0x000000), 0.10),
                    info: mix(accent, rgb(0x000000), 0.12),
                    evidence: mix(surface, accent, 0.07),
                    card: surface,
                    card_border: border,
                    is_dark: false,
                    raised: surface,
                    border_strong: rgb(0xcbcbcb),
                    danger_fill: rgb(0xd2281b),
                    shadow: Color32::from_black_alpha(26),
                    scrim: Color32::from_black_alpha(173),
                }
            }
        }
    }
    /// shadcn-egui palette built from Docket's tokens, so every `shadcn_egui` component draws in the same colors.
    fn shadcn_palette(self) -> shadcn_egui::Palette {
        let t = self.tokens();
        let mut p = match self {
            Self::Obsidian => shadcn_egui::Palette::dark(),
            Self::Porcelain => shadcn_egui::Palette::light(),
        };
        p.background = t.canvas;
        p.foreground = t.text;
        p.card = t.card;
        p.card_foreground = t.text;
        p.popover = t.raised;
        p.popover_foreground = t.text;
        p.primary = t.accent;
        p.primary_foreground = t.on_accent;
        p.secondary = t.surface_secondary;
        p.secondary_foreground = t.text;
        p.muted = t.surface_secondary;
        p.muted_foreground = t.secondary;
        p.accent = t.hover;
        p.accent_foreground = t.text;
        p.destructive = t.danger_fill;
        p.destructive_foreground = Color32::WHITE;
        p.border = t.border;
        p.input = t.border_strong;
        p.ring = t.focus;
        p
    }
    pub fn apply(self, ctx: &egui::Context) {
        let mut shadcn = shadcn_egui::Preset::default().theme();
        shadcn.light = Self::Porcelain.shadcn_palette();
        shadcn.dark = Self::Obsidian.shadcn_palette();
        shadcn.apply(ctx);
        ctx.set_theme(match self {
            Self::Obsidian => egui::Theme::Dark,
            Self::Porcelain => egui::Theme::Light,
        });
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
        v.selection.stroke = Stroke::new(2.0, t.focus);
        v.window_stroke = Stroke::new(1.0, t.border);
        v.window_corner_radius = egui::CornerRadius::same(14);
        v.window_shadow = egui::Shadow {
            offset: [0, 8],
            blur: 24,
            spread: 0,
            color: t.shadow,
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

    #[test]
    fn interactive_states_keep_text_accent_and_focus_ring_distinguishable() {
        let mut failures = vec![];
        for theme in [Theme::Obsidian, Theme::Porcelain] {
            let t = theme.tokens();
            let states = [
                ("hover", t.hover),
                ("pressed", t.pressed),
                ("selected", t.selection),
                ("evidence", t.evidence),
                ("card", t.card),
                ("raised", t.raised),
            ];
            for (name, bg) in states {
                for (what, fg, min) in [
                    ("secondary", t.secondary, 4.5),
                    ("accent", t.accent, 4.5),
                    ("focus ring", t.focus, 3.0),
                ] {
                    let r = ratio(fg, bg);
                    if r < min {
                        failures.push(format!("{theme:?}: {what} on {name} = {r:.2} (< {min})"));
                    }
                }
            }
            // Disabled text is exempt from WCAG, but must stay legible on every surface.
            for bg in [t.canvas, t.surface, t.raised, t.card] {
                if ratio(t.disabled, bg) < 3.0 {
                    failures.push(format!("{theme:?}: disabled on {bg:?}"));
                }
            }
        }
        assert!(failures.is_empty(), "{failures:#?}");
    }

    fn over(fg: Color32, bg: Color32) -> Color32 {
        let a = f64::from(fg.a()) / 255.0;
        // egui colors are premultiplied: source-over is fg + bg * (1 - alpha)
        let mix = |f: u8, b: u8| (f64::from(f) + f64::from(b) * (1.0 - a)).round().min(255.0) as u8;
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

    #[test]
    fn filled_destructive_and_primary_controls_keep_readable_labels() {
        for theme in [Theme::Obsidian, Theme::Porcelain] {
            let t = theme.tokens();
            assert!(
                ratio(Color32::WHITE, t.danger_fill) >= 4.5,
                "{theme:?}: white on destructive fill"
            );
            assert!(
                ratio(t.on_accent, t.accent) >= 4.5,
                "{theme:?}: primary label"
            );
            for surface in [t.canvas, t.surface, t.raised, t.surface_secondary] {
                assert!(ratio(t.danger, surface) >= 4.5, "{theme:?}: danger text");
            }
            assert!(
                ratio(t.border_strong, t.surface) >= 1.2,
                "{theme:?}: strong border visible"
            );
        }
    }
}
