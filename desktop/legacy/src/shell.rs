//! Presentation-only workspace shell. No transport, evidence or simulated state.
use crate::theme::{Theme, Tokens};
use eframe::egui::{self, RichText};

pub const NAV_WIDTH: f32 = 216.0;
pub const GUTTER: i8 = 24;
/// Reading column cap (about 80 characters at the reading size) for conversation and answers.
pub const READING_WIDTH: f32 = 680.0;

#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
pub enum Destination {
    #[default]
    Assistant,
    Library,
    Import,
    Setup,
    Tasks,
    Memory,
    Home,
}
impl Destination {
    pub fn name(self) -> &'static str {
        match self {
            Self::Assistant => "Assistant",
            Self::Library => "Library",
            Self::Import => "Import",
            Self::Setup => "Setup",
            Self::Tasks => "Tasks",
            Self::Memory => "Memory",
            Self::Home => "Home",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Command {
    Assistant,
    Library,
    Import,
    Setup,
    Tasks,
    Memory,
    FocusQuestion,
    Theme,
    Home,
    Settings,
    Stop,
}
impl Command {
    fn label(self) -> &'static str {
        match self {
            Self::Assistant => "Go to Assistant",
            Self::Library => "Go to Library",
            Self::Import => "Import documents",
            Self::Setup => "Check setup",
            Self::Tasks => "Go to Tasks",
            Self::Memory => "Go to Memory",
            Self::Home => "Go to Home",
            Self::FocusQuestion => "Focus question",
            Self::Theme => "Switch theme",
            Self::Settings => "Appearance settings",
            Self::Stop => "Stop current question",
        }
    }
    fn hint(self) -> &'static str {
        match self {
            Self::Assistant => "Ctrl 1",
            Self::Library => "Ctrl 2",
            Self::Import => "Ctrl 3",
            Self::Setup => "Ctrl 4",
            Self::Tasks => "Ctrl 5",
            Self::Memory => "Ctrl 6",
            Self::Home => "Ctrl 0",
            Self::FocusQuestion => "Assistant",
            Self::Theme => "Ctrl Shift T",
            Self::Settings => "Appearance",
            Self::Stop => "Ctrl Shift X",
        }
    }
}

#[derive(Default)]
pub struct Shell {
    pub theme: Theme,
    pub reduced_motion: bool,
    pub destination: Destination,
    /// What the header shows after the destination name (set by the app each frame).
    pub trail: String,
    /// Set by the app when it has tasks to show (kernel path): how many of them are waiting for the user.
    pub tasks: Option<usize>,
    /// Set on the same path: how many memory proposals wait for a decision.
    pub memory: Option<usize>,
    /// Shown only against the kernel, like Tasks and Memory.
    pub home: bool,
    palette_open: bool,
    settings_open: bool,
    query: String,
    index: usize,
    focus_palette: bool,
    return_focus: Option<egui::Id>,
}
impl Shell {
    pub fn compact(width: f32) -> bool {
        width < 900.0
    }
    pub fn modal_open(&self) -> bool {
        self.palette_open || self.settings_open
    }
    fn close(&mut self, ctx: &egui::Context) {
        self.palette_open = false;
        self.settings_open = false;
        if let Some(id) = self.return_focus.take() {
            ctx.memory_mut(|m| m.request_focus(id));
        }
    }
    fn open(&mut self, ctx: &egui::Context, palette: bool) {
        if !self.modal_open() {
            self.return_focus = ctx.memory(|m| m.focused());
        }
        self.palette_open = palette;
        self.settings_open = !palette;
        if palette {
            self.query.clear();
            self.index = 0;
            self.focus_palette = true;
        }
    }
    pub fn apply(&mut self, cmd: Command, ctx: &egui::Context) {
        self.close(ctx);
        match cmd {
            Command::Assistant | Command::FocusQuestion => {
                self.destination = Destination::Assistant
            }
            Command::Library => self.destination = Destination::Library,
            Command::Import => self.destination = Destination::Import,
            Command::Setup => self.destination = Destination::Setup,
            Command::Tasks => self.destination = Destination::Tasks,
            Command::Memory => self.destination = Destination::Memory,
            Command::Home => self.destination = Destination::Home,
            Command::Theme => {
                self.theme = self.theme.other();
                self.theme.save();
                self.theme.apply(ctx);
            }
            Command::Settings => self.open(ctx, false),
            Command::Stop => {}
        }
    }
    pub fn shortcuts(&mut self, ctx: &egui::Context, can_stop: bool) -> Option<Command> {
        if ctx.input_mut(|i| i.consume_key(egui::Modifiers::CTRL, egui::Key::K)) {
            if self.palette_open {
                self.close(ctx);
            } else {
                self.open(ctx, true);
            }
            return None;
        }
        if self.modal_open() {
            if ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Escape)) {
                self.close(ctx);
            }
            return None;
        }
        for (key, modifiers, cmd) in [
            (egui::Key::Num1, egui::Modifiers::CTRL, Command::Assistant),
            (egui::Key::Num2, egui::Modifiers::CTRL, Command::Library),
            (egui::Key::Num3, egui::Modifiers::CTRL, Command::Import),
            (egui::Key::Num4, egui::Modifiers::CTRL, Command::Setup),
            (egui::Key::Num5, egui::Modifiers::CTRL, Command::Tasks),
            (egui::Key::Num6, egui::Modifiers::CTRL, Command::Memory),
            (egui::Key::Num0, egui::Modifiers::CTRL, Command::Home),
            (
                egui::Key::T,
                egui::Modifiers::CTRL | egui::Modifiers::SHIFT,
                Command::Theme,
            ),
            (
                egui::Key::X,
                egui::Modifiers::CTRL | egui::Modifiers::SHIFT,
                Command::Stop,
            ),
        ] {
            if (cmd != Command::Stop || can_stop)
                && (cmd != Command::Tasks || self.tasks.is_some())
                && (cmd != Command::Memory || self.memory.is_some())
                && (cmd != Command::Home || self.home)
                && ctx.input_mut(|i| i.consume_key(modifiers, key))
            {
                return Some(cmd);
            }
        }
        None
    }
    pub fn navigation(&mut self, ui: &mut egui::Ui) -> Option<Command> {
        let t = self.theme.tokens();
        let mut command = None;
        egui::ScrollArea::vertical().show(ui, |ui| {
            // Navigation rows are quiet: selection and hover carry state, not a border on every row.
            ui.visuals_mut().widgets.inactive.bg_stroke = egui::Stroke::NONE;
            ui.visuals_mut().widgets.inactive.weak_bg_fill = egui::Color32::TRANSPARENT;
            ui.add_space(8.0);
            ui.horizontal(|ui| {
                let (r, _) = ui.allocate_exact_size(egui::vec2(30.0, 32.0), egui::Sense::hover());
                ui.painter()
                    .rect_filled(r.shrink(1.0), 7, t.surface_secondary);
                icon(ui.painter(), r.center(), Icon::Document, t.accent);
                ui.label(RichText::new("Docket").size(22.0).strong());
            });
            ui.add_space(28.0);
            if row_button(ui, "Commands", "Ctrl K", false, Icon::Search, t).clicked() {
                self.open(ui.ctx(), true);
            }
            ui.add_space(16.0);
            if self.home
                && row_button(
                    ui,
                    "Home",
                    "",
                    self.destination == Destination::Home,
                    Icon::Check,
                    t,
                )
                .clicked()
            {
                command = Some(Command::Home);
            }
            for (dest, glyph, cmd) in [
                (Destination::Assistant, Icon::Assistant, Command::Assistant),
                (Destination::Library, Icon::Library, Command::Library),
                (Destination::Import, Icon::Upload, Command::Import),
                (Destination::Setup, Icon::Check, Command::Setup),
            ] {
                if row_button(ui, dest.name(), "", self.destination == dest, glyph, t).clicked() {
                    command = Some(cmd);
                }
            }
            if let Some(waiting) = self.tasks {
                let note = if waiting > 0 {
                    format!("{waiting} waiting")
                } else {
                    String::new()
                };
                if row_button(
                    ui,
                    "Tasks",
                    &note,
                    self.destination == Destination::Tasks,
                    Icon::Tasks,
                    t,
                )
                .clicked()
                {
                    command = Some(Command::Tasks);
                }
            }
            if let Some(waiting) = self.memory {
                let note = if waiting > 0 {
                    format!("{waiting} waiting")
                } else {
                    String::new()
                };
                if row_button(
                    ui,
                    "Memory",
                    &note,
                    self.destination == Destination::Memory,
                    Icon::Library,
                    t,
                )
                .clicked()
                {
                    command = Some(Command::Memory);
                }
            }
            ui.add_space(24.0);
            if row_button(ui, "Settings", "", self.settings_open, Icon::Settings, t).clicked() {
                command = Some(Command::Settings);
            }
            caption(ui, "Local workspace", t);
        });
        command
    }
    pub fn header(&mut self, ui: &mut egui::Ui, compact: bool) -> Option<Command> {
        let t = self.theme.tokens();
        let mut command = None;
        ui.horizontal_wrapped(|ui| {
            if compact {
                if self.home
                    && ui
                        .selectable_label(self.destination == Destination::Home, "Home")
                        .clicked()
                {
                    command = Some(Command::Home);
                }
                for (dest, cmd) in [
                    (Destination::Assistant, Command::Assistant),
                    (Destination::Library, Command::Library),
                    (Destination::Import, Command::Import),
                    (Destination::Setup, Command::Setup),
                ] {
                    if ui
                        .selectable_label(self.destination == dest, dest.name())
                        .clicked()
                    {
                        command = Some(cmd);
                    }
                }
                if let Some(waiting) = self.tasks {
                    let label = if waiting > 0 {
                        format!("Tasks ({waiting} waiting)")
                    } else {
                        "Tasks".to_string()
                    };
                    if ui
                        .selectable_label(self.destination == Destination::Tasks, label)
                        .clicked()
                    {
                        command = Some(Command::Tasks);
                    }
                }
                if let Some(waiting) = self.memory {
                    let label = if waiting > 0 {
                        format!("Memory ({waiting} waiting)")
                    } else {
                        "Memory".to_string()
                    };
                    if ui
                        .selectable_label(self.destination == Destination::Memory, label)
                        .clicked()
                    {
                        command = Some(Command::Memory);
                    }
                }
                if crate::components::button(ui, "Commands", crate::components::Variant::Outline)
                    .on_hover_text("Ctrl K")
                    .clicked()
                {
                    self.open(ui.ctx(), true);
                }
                if crate::components::button(ui, "Settings", crate::components::Variant::Outline)
                    .clicked()
                {
                    command = Some(Command::Settings);
                }
            } else {
                ui.label(RichText::new(self.destination.name()).strong());
                caption(ui, format!("/  {}", self.trail), t);
            }
        });
        command
    }
    fn commands(can_stop: bool, tasks: bool, query: &str) -> Vec<Command> {
        let mut commands = vec![
            Command::Assistant,
            Command::Library,
            Command::Import,
            Command::Setup,
            Command::FocusQuestion,
            Command::Theme,
            Command::Settings,
        ];
        if can_stop {
            commands.push(Command::Stop);
        }
        if tasks {
            commands.push(Command::Tasks);
            commands.push(Command::Memory);
            commands.push(Command::Home);
        }
        let query = query.trim().to_lowercase();
        commands.retain(|c| c.label().to_lowercase().contains(&query));
        commands
    }
    pub fn dialogs(&mut self, ctx: &egui::Context, can_stop: bool) -> Option<Command> {
        let t = self.theme.tokens();
        let mut execute = None;
        if self.palette_open {
            let modal = egui::Modal::new(egui::Id::unique("command-palette"))
                .backdrop_color(t.scrim)
                .frame(modal_frame(t))
                .show(ctx, |ui| {
                    ui.set_width((ctx.content_rect().width() - 96.0).min(540.0));
                    ui.heading("Find a command");
                    let edit = ui.add_sized(
                        [ui.available_width(), 38.0],
                        egui::TextEdit::singleline(&mut self.query)
                            .id(egui::Id::unique("palette-input"))
                            .hint_text("Search commands…")
                            .frame(input_frame(t)),
                    );
                    if self.focus_palette {
                        edit.request_focus();
                        self.focus_palette = false;
                    }
                    if edit.changed() {
                        self.index = 0;
                    }
                    let commands = Self::commands(can_stop, self.tasks.is_some(), &self.query);
                    if !commands.is_empty() {
                        if ctx.input_mut(|i| {
                            i.consume_key(egui::Modifiers::NONE, egui::Key::ArrowDown)
                        }) {
                            self.index = (self.index + 1) % commands.len();
                        }
                        if ctx
                            .input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::ArrowUp))
                        {
                            self.index = (self.index + commands.len() - 1) % commands.len();
                        }
                        self.index = self.index.min(commands.len() - 1);
                        if ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Enter))
                        {
                            execute = commands.get(self.index).copied();
                        }
                    }
                    egui::ScrollArea::vertical()
                        .max_height((ctx.content_rect().height() - 230.0).clamp(100.0, 400.0))
                        .show(ui, |ui| {
                            for (index, command) in commands.iter().enumerate() {
                                let response = ui.add_sized(
                                    [ui.available_width(), 38.0],
                                    egui::Button::new(command.label())
                                        .right_text(
                                            RichText::new(command.hint())
                                                .size(12.0)
                                                .color(t.secondary),
                                        )
                                        .selected(self.index == index),
                                );
                                if response.clicked() {
                                    execute = Some(*command);
                                }
                                if index == self.index {
                                    response.scroll_to_me(Some(egui::Align::Center));
                                }
                            }
                            if commands.is_empty() {
                                ui.label("No matching commands.");
                            }
                        });
                    ui.separator();
                    caption(ui, "Up/Down Select    Enter Open    Esc Close", t);
                });
            if modal.should_close() || execute.is_some() {
                self.close(ctx);
            }
        } else if self.settings_open {
            let modal = egui::Modal::new(egui::Id::unique("appearance-settings"))
                .backdrop_color(t.scrim)
                .frame(modal_frame(t)).show(ctx, |ui| {
                    ui.set_width((ctx.content_rect().width() - 96.0).min(500.0));
                    ui.heading("Settings");
                    egui::ScrollArea::vertical().max_height((ctx.content_rect().height() - 180.0).max(100.0)).show(ui, |ui| {
                        caption(ui, "Appearance", t);
                        for theme in [Theme::Obsidian, Theme::Porcelain] {
                            if ui.add_sized([ui.available_width(), 48.0], egui::Button::new(theme.name())
                                .right_text(if self.theme == theme { "Selected" } else { "" }).selected(self.theme == theme)).clicked() {
                                self.theme = theme; theme.save(); theme.apply(ctx);
                            }
                        }
                        ui.add_space(12.0);
                        caption(ui, "Your choice is remembered on this computer and used the next time Docket opens.", t);
                        ui.separator();
                        if ui.checkbox(&mut self.reduced_motion, "Reduce motion").changed() {
                            crate::thinking_orb::save_reduced_motion(self.reduced_motion);
                        }
                        caption(ui, "Use a static Assistant activity indicator.", t);
                        ui.separator();
                        caption(ui, "Ctrl K · Commands\nCtrl 1 / Ctrl 2 · Assistant / Library\nCtrl Shift T · Switch theme\nCtrl Shift X · Stop (when supported)\nEnter · New line\nCtrl Enter · Ask from composer\nEsc · Close dialog", t);
                    });
                    if crate::components::button(ui, "Done", crate::components::Variant::Default).clicked() { self.close(ctx); }
                });
            if modal.should_close() {
                self.close(ctx);
            }
        }
        execute
    }
}

pub fn caption(ui: &mut egui::Ui, text: impl Into<String>, t: Tokens) {
    ui.label(RichText::new(text.into()).size(13.0).color(t.secondary));
}

pub fn primary(ui: &mut egui::Ui, title: &str, enabled: bool, t: Tokens) -> egui::Response {
    if enabled {
        return ui.add(shadcn_egui::components::button::Button::new(title));
    }
    // A disabled primary action stays legible: quiet outline in the secondary text
    // color (4.5:1 or better) instead of a faded accent fill. It cannot be activated.
    let response = ui.add(
        egui::Button::new(RichText::new(title).color(t.secondary))
            .fill(t.surface_secondary)
            .stroke(egui::Stroke::new(1.0, t.border))
            .corner_radius(crate::theme::radius::MD)
            .sense(egui::Sense::hover()),
    );
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, false, title));
    response
}

#[derive(Clone, Copy)]
pub enum Icon {
    Assistant,
    Library,
    Search,
    Settings,
    Document,
    Upload,
    Check,
    Tasks,
}

/// Lucide icons (via shadcn-egui), painted at 16 points.
pub fn icon(p: &egui::Painter, center: egui::Pos2, icon: Icon, color: egui::Color32) {
    use shadcn_egui::icons::lucide;
    let r = egui::Rect::from_center_size(center, egui::vec2(16.0, 16.0));
    let glyph = match icon {
        Icon::Search => lucide::SEARCH,
        Icon::Assistant => lucide::MESSAGE_SQUARE,
        Icon::Library => lucide::LIBRARY,
        Icon::Settings => lucide::SETTINGS,
        Icon::Document => lucide::FILE_TEXT,
        Icon::Upload => lucide::FILE_UP,
        Icon::Check => lucide::CIRCLE_CHECK,
        Icon::Tasks => lucide::LIST_CHECKS,
    };
    shadcn_egui::components::icon::paint_icon(p, r, &glyph, color, 2.0);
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

/// Inputs have an essential boundary; quiet action controls do not.
pub fn input_frame(t: Tokens) -> egui::Frame {
    egui::Frame::new()
        .fill(t.surface)
        .stroke(egui::Stroke::new(1.0, t.control))
        .corner_radius(6)
        .inner_margin(egui::Margin::symmetric(12, 8))
}

pub fn modal_frame(t: Tokens) -> egui::Frame {
    egui::Frame::new()
        .fill(t.surface)
        .stroke(egui::Stroke::new(1.0, t.border))
        .corner_radius(10)
        .inner_margin(24)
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

/// A comfortable passage measure; the text stays selectable and is never interpreted as markup.
pub fn passage_text(ui: &mut egui::Ui, text: &str, t: Tokens) {
    ui.add(
        egui::Label::new(
            RichText::new(text)
                .size(16.0)
                .line_height(Some(30.0))
                .color(t.text),
        )
        .selectable(true)
        .wrap(),
    );
}

pub fn citation_link(
    ui: &mut egui::Ui,
    number: usize,
    title: &str,
    selected: bool,
    current: bool,
    t: Tokens,
) -> egui::Response {
    let state = if !current {
        " · Cached excerpt"
    } else if selected {
        " · Viewing"
    } else {
        ""
    };
    let label = format!("      [{number}] {title}{state}");
    let width = (ui
        .painter()
        .layout_no_wrap(label.clone(), egui::FontId::proportional(13.0), t.accent)
        .size()
        .x
        + 24.0)
        .min(ui.available_width());
    let response = ui.add_sized(
        [width, 34.0],
        egui::Button::new(RichText::new(label).size(13.0).color(t.accent))
            .fill(if selected {
                t.surface
            } else {
                t.surface_secondary
            })
            .stroke(egui::Stroke::new(
                1.0,
                if selected {
                    t.accent
                } else {
                    egui::Color32::TRANSPARENT
                },
            ))
            .selected(selected)
            .wrap(),
    );
    icon(
        ui.painter(),
        response.rect.left_center() + egui::vec2(20.0, 0.0),
        Icon::Document,
        if current { t.accent } else { t.secondary },
    );
    // The quiet resting border above replaces egui's own focus stroke.
    if response.has_focus() {
        ui.painter().rect_stroke(
            response.rect,
            ui.visuals().widgets.active.corner_radius,
            egui::Stroke::new(2.0, t.focus),
            egui::StrokeKind::Outside,
        );
    }
    response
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

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn a_focused_source_chip_draws_a_focus_ring_in_both_themes() {
        for theme in [
            crate::theme::Theme::Porcelain,
            crate::theme::Theme::Obsidian,
        ] {
            for selected in [false, true] {
                let ctx = egui::Context::default();
                theme.apply(&ctx);
                let t = theme.tokens();
                let mut ringed = Vec::new();
                for focus in [false, true] {
                    let mut chip = egui::Rect::NOTHING;
                    let mut out = None;
                    for _ in 0..3 {
                        let mut frame = ctx.run_ui(Default::default(), |ui| {
                            let r = citation_link(ui, 1, "lease.md", selected, true, t);
                            if focus {
                                r.request_focus();
                            }
                            chip = r.rect;
                        });
                        frame.textures_delta.clear();
                        out = Some(frame);
                    }
                    ringed.push(out.unwrap().shapes.iter().any(|s| {
                        matches!(&s.shape, egui::Shape::Rect(r)
                            if r.stroke.color == t.focus
                                && r.stroke.width >= 2.0
                                && r.rect.expand(2.0).contains_rect(chip))
                    }));
                }
                assert_eq!(ringed, [false, true], "{theme:?} selected={selected}");
            }
        }
    }

    #[test]
    fn commands_only_offer_stop_when_supported_and_filter_locally() {
        assert!(!Shell::commands(false, false, "").contains(&Command::Stop));
        assert_eq!(Shell::commands(true, false, "stop"), vec![Command::Stop]);
        assert_eq!(
            Shell::commands(false, false, " THEME "),
            vec![Command::Theme]
        );
        assert!(Shell::commands(true, false, "demo").is_empty());
        assert!(Shell::compact(640.0) && Shell::compact(800.0));
        assert!(!Shell::compact(900.0) && !Shell::compact(1440.0));
    }
    #[test]
    fn appearance_and_modal_transitions_preserve_destination_and_focus_origin() {
        let ctx = egui::Context::default();
        let mut shell = Shell::default();
        let origin = egui::Id::unique("origin");
        ctx.memory_mut(|m| m.request_focus(origin));
        shell.destination = Destination::Library;
        shell.open(&ctx, true);
        assert_eq!(shell.return_focus, Some(origin));
        shell.open(&ctx, false);
        assert!(!shell.palette_open && shell.settings_open);
        shell.apply(Command::Theme, &ctx);
        assert_eq!(shell.theme, Theme::Porcelain);
        assert_eq!(shell.destination, Destination::Library);
        assert!(!shell.modal_open());
        assert_eq!(ctx.memory(|m| m.focused()), Some(origin));
    }
}
