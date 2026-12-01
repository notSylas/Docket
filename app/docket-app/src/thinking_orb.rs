//! Native dot sphere adapted from Thinking Orbs by Yogesh (MIT).
//! Copyright (c) 2026 Yogesh. Docket-specific integration and transitions follow the repository license.
//! Source: https://github.com/yogesharc/thinking-orbs/blob/main/apps/web/registry/orb/orb-core.ts
//! Fibonacci distribution, projection, depth fade and Working's light ring are
//! adapted here. See ../THIRD_PARTY_NOTICES/ThinkingOrbs-LICENSE for the notice.

use crate::theme::Tokens;
use eframe::egui::{self, Response, Sense, Stroke, Vec2};
use std::{f32::consts::TAU, sync::OnceLock, time::Duration};

const FRAME: Duration = Duration::from_millis(33);
const TRANSITION: f32 = 0.24;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum OrbState {
    #[default]
    Working,
    Searching,
    Generating,
    Completed,
    Stopped,
}

impl OrbState {
    fn animated(self) -> bool {
        !matches!(self, Self::Completed | Self::Stopped)
    }
    fn weights(self) -> [f32; 3] {
        match self {
            Self::Working => [1.0, 0.0, 0.0],
            Self::Searching => [0.0, 1.0, 0.0],
            Self::Generating => [0.0, 0.0, 1.0],
            Self::Completed | Self::Stopped => [0.0; 3],
        }
    }
}

/// One instance per activity. Size is in egui points: 24–32 compact, 64 expanded.
/// Geometry is cached; only visible, animated orbs request a frame (about 30 Hz).
pub struct ThinkingOrb {
    last_time: Option<f64>,
    time: f32,
    yaw: f32,
    weights: [f32; 3],
}

impl Default for ThinkingOrb {
    fn default() -> Self {
        Self {
            last_time: None,
            time: 0.0,
            yaw: 0.0,
            weights: OrbState::Working.weights(),
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
struct Dot {
    position: Vec2,
    radius: f32,
    opacity: f32,
}

fn sphere(count: usize) -> Vec<[f32; 3]> {
    let golden = std::f32::consts::PI * (3.0 - 5.0_f32.sqrt());
    (0..count)
        .map(|i| {
            let y = 1.0 - 2.0 * (i as f32 + 0.5) / count as f32;
            let r = (1.0 - y * y).sqrt();
            let angle = i as f32 * golden;
            [r * angle.cos(), y, r * angle.sin()]
        })
        .collect()
}

fn points(large: bool) -> &'static [[f32; 3]] {
    static COMPACT: OnceLock<Vec<[f32; 3]>> = OnceLock::new();
    static LARGE: OnceLock<Vec<[f32; 3]>> = OnceLock::new();
    if large {
        LARGE.get_or_init(|| sphere(256))
    } else {
        COMPACT.get_or_init(|| sphere(112))
    }
}

fn ease(x: f32) -> f32 {
    (1.0 - (std::f32::consts::PI * x).cos()) * 0.5
}

fn dots(size: f32, time: f32, yaw: f32, weights: [f32; 3]) -> Vec<Dot> {
    let (sy, cy) = yaw.sin_cos();
    let (st, ct) = 20.0_f32.to_radians().sin_cos();
    let radius_scale = (size / 64.0).powf(0.6) * 0.72;
    let u = time.rem_euclid(1.7);
    let ring_at = 1.3 - 2.6 * ease((u / 1.2).min(1.0));
    // Reference's Working ring: tipped 30°, rolled 10° in view space.
    let (roll, tip) = (10.0_f32.to_radians(), 30.0_f32.to_radians());
    let axis = [-roll.sin() * tip.cos(), roll.cos() * tip.cos(), tip.sin()];
    // Searching lens eases between resting spots, with a pause at each one.
    let spot = |k: f32| {
        let phi = k * 2.45;
        let theta = (25.0 + 12.0 * (k * 1.7).sin()).to_radians();
        [
            theta.sin() * phi.cos(),
            theta.sin() * phi.sin(),
            theta.cos(),
        ]
    };
    let k = (time / 1.8).floor();
    let a = spot(k);
    let b = spot(k + 1.0);
    let blend = ease(((time / 1.8).fract() / 0.4).min(1.0));
    let mut lens = std::array::from_fn::<_, 3, _>(|i| a[i] + (b[i] - a[i]) * blend);
    let length = lens.iter().map(|x| x * x).sum::<f32>().sqrt();
    lens.iter_mut().for_each(|x| *x /= length);
    points(size > 32.0)
        .iter()
        .map(|[x, y, z]| {
            let z1 = -x * sy + z * cy;
            let mut vx = x * cy + z * sy;
            let mut vy = y * ct - z1 * st;
            let vz = y * st + z1 * ct;
            let depth = (vz + 1.0) * 0.5;
            let mut radius = (0.5 + 1.4 * depth) * radius_scale;
            let mut opacity = ((depth - 0.3) / 0.7).max(0.0);
            let q = vx * axis[0] + vy * axis[1] + vz * axis[2];
            let glow = if u < 1.2 {
                (-((q - ring_at) / 0.2).powi(2)).exp()
            } else {
                0.0
            };
            let passed = ((q - ring_at) / 0.2).clamp(0.0, 1.0)
                * if u < 1.2 {
                    1.0
                } else {
                    (1.0 - (u - 1.2) / 0.5).max(0.0)
                };
            vx *= 1.0 - 0.08 * passed * weights[0];
            vy *= 1.0 - 0.08 * passed * weights[0];
            radius *= 1.0 + (0.6 * glow - 0.15 * passed) * weights[0];
            opacity += (1.0 - opacity) * glow * weights[0];

            let angle = (vx * lens[0] + vy * lens[1] + vz * lens[2])
                .clamp(-1.0, 1.0)
                .acos();
            let lens_light = if angle < 0.6 {
                (1.0 - (angle / 0.6).powi(2)).powi(2)
            } else {
                0.0
            };
            radius *= 1.0 + lens_light * weights[1];
            opacity *= 1.0 - 0.45 * (1.0 - lens_light) * weights[1];
            opacity += (1.0 - opacity) * lens_light * weights[1];

            // Generating: a soft wave across the near face. Presentation only; no
            // token rate or progress is inferred from its movement.
            let wave = (vy * 3.0 - time * 4.0).sin().max(0.0).powi(4) * vz.max(0.0);
            radius *= 1.0 + 0.45 * wave * weights[2];
            opacity += (1.0 - opacity) * wave * weights[2];
            Dot {
                position: egui::vec2(vx, -vy) * (size * 0.4),
                radius: radius.max(0.45),
                opacity: opacity.clamp(0.0, 1.0),
            }
        })
        .collect()
}

impl ThinkingOrb {
    pub fn reset(&mut self) {
        *self = Self::default();
    }

    fn tick(&mut self, now: f64, state: OrbState, reduced_motion: bool) {
        let dt = self
            .last_time
            .map_or(0.0, |last| (now - last).clamp(0.0, 0.1) as f32);
        self.last_time = Some(now);
        if reduced_motion || !state.animated() {
            return;
        }
        self.time += dt;
        let target = state.weights();
        for (w, target) in self.weights.iter_mut().zip(target) {
            *w += (target - *w) * (dt / TRANSITION).min(1.0);
        }
        let period = 3.0 * self.weights[0] + 13.0 * self.weights[1] + 6.5 * self.weights[2];
        self.yaw = (self.yaw + dt * TAU / period.max(3.0)).rem_euclid(TAU);
    }

    pub fn show(
        &mut self,
        ui: &mut egui::Ui,
        state: OrbState,
        size: f32,
        t: Tokens,
        reduced_motion: bool,
    ) -> Response {
        let size = if size.is_finite() {
            size.clamp(24.0, 64.0)
        } else {
            28.0
        };
        let (rect, response) = ui.allocate_exact_size(egui::vec2(size, size), Sense::hover());
        if !ui.is_rect_visible(rect) {
            self.last_time = None;
            return response;
        }
        self.tick(ui.input(|i| i.time), state, reduced_motion);
        let (time, yaw, weights) = if reduced_motion {
            (0.0, 0.4, state.weights())
        } else {
            (self.time, self.yaw, self.weights)
        };
        let color = match state {
            OrbState::Completed => t.success,
            OrbState::Stopped => t.secondary,
            _ => t.accent,
        };
        let painter = ui.painter_at(rect);
        for dot in dots(size, time, yaw, weights) {
            if dot.opacity > 0.015 {
                painter.circle_filled(
                    rect.center() + dot.position,
                    dot.radius,
                    color.gamma_multiply(dot.opacity),
                );
            }
        }
        if state == OrbState::Completed {
            let c = rect.center();
            painter.line_segment(
                [c + Vec2::new(-4.0, 0.0), c + Vec2::new(-1.0, 3.0)],
                Stroke::new(1.8, t.success),
            );
            painter.line_segment(
                [c + Vec2::new(-1.0, 3.0), c + Vec2::new(5.0, -4.0)],
                Stroke::new(1.8, t.success),
            );
        }
        if state.animated() && !reduced_motion {
            ui.ctx().request_repaint_after(FRAME);
        }
        response
    }
}

fn motion_path() -> Option<std::path::PathBuf> {
    if let Some(p) = std::env::var_os("DOCKET_MOTION_PREFS") {
        return Some(p.into());
    }
    let base = std::env::var_os("XDG_CONFIG_HOME")
        .map(std::path::PathBuf::from)
        .or_else(|| std::env::var_os("HOME").map(|h| std::path::Path::new(&h).join(".config")))?;
    Some(base.join("docket/ui-reduced-motion"))
}

pub fn load_reduced_motion() -> bool {
    motion_path()
        .and_then(|p| std::fs::read_to_string(p).ok())
        .is_some_and(|s| s.trim() == "true")
}

pub fn save_reduced_motion(value: bool) {
    if cfg!(test) {
        return;
    }
    if let Some(path) = motion_path() {
        if let Some(parent) = path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let _ = std::fs::write(path, value.to_string());
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::theme::Theme;
    use eframe::egui::Pos2;

    #[test]
    fn geometry_is_bounded_finite_and_reads_at_all_supported_sizes() {
        for size in [24.0, 28.0, 32.0, 64.0] {
            for state in [OrbState::Working, OrbState::Searching, OrbState::Generating] {
                for time in [0.0, 0.6, 1.2, 1.7, 5.3, 3600.0] {
                    let cloud = dots(size, time, time.rem_euclid(TAU), state.weights());
                    assert_eq!(cloud.len(), if size > 32.0 { 256 } else { 112 });
                    let mut visible = 0;
                    for dot in cloud {
                        assert!(dot.position.is_finite() && dot.radius.is_finite());
                        assert!(dot.position.length() + dot.radius <= size * 0.5);
                        assert!((0.0..=1.0).contains(&dot.opacity));
                        visible += usize::from(dot.opacity > 0.1);
                    }
                    assert!(visible > 20, "{state:?} must read as a sphere at {size}");
                }
            }
        }
    }

    #[test]
    fn phase_transitions_are_continuous_and_long_frame_gaps_are_capped() {
        let mut orb = ThinkingOrb::default();
        orb.tick(0.0, OrbState::Working, false);
        orb.tick(1.0, OrbState::Working, false);
        assert!((orb.time - 0.1).abs() < 0.001);
        let before = orb.weights;
        orb.tick(1.033, OrbState::Searching, false);
        assert!(orb.weights[0] < before[0] && orb.weights[0] > 0.8);
        assert!(orb.weights[1] > 0.0 && orb.weights[1] < 0.2);
        let angle = orb.yaw;
        orb.tick(3600.0, OrbState::Generating, false);
        assert!(orb.yaw - angle < 0.22);
        let clock = (orb.time, orb.yaw, orb.weights);
        orb.tick(3601.0, OrbState::Completed, false);
        orb.tick(3602.0, OrbState::Stopped, false);
        orb.tick(3603.0, OrbState::Working, true);
        assert_eq!(clock, (orb.time, orb.yaw, orb.weights));
        orb.reset();
        assert_eq!(orb.time, 0.0);
        assert_eq!(orb.last_time, None);
    }

    fn frame(
        ctx: &egui::Context,
        orb: &mut ThinkingOrb,
        state: OrbState,
        size: f32,
        reduced: bool,
        theme: Theme,
        time: f64,
    ) -> egui::FullOutput {
        let mut output = ctx.run_ui(
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    Pos2::ZERO,
                    egui::vec2(300.0, 200.0),
                )),
                time: Some(time),
                ..Default::default()
            },
            |ui| {
                let response = orb.show(ui, state, size, theme.tokens(), reduced);
                assert_eq!(response.rect.size(), Vec2::splat(size));
            },
        );
        output.textures_delta.clear();
        output
    }

    #[test]
    fn repaint_is_bounded_and_static_completed_stopped_and_clipped_orbs_do_not_schedule_it() {
        for theme in [Theme::Obsidian, Theme::Porcelain] {
            for (state, reduced, animate) in [
                (OrbState::Working, false, true),
                (OrbState::Searching, false, true),
                (OrbState::Generating, false, true),
                (OrbState::Working, true, false),
                (OrbState::Completed, false, false),
                (OrbState::Stopped, false, false),
            ] {
                let ctx = egui::Context::default();
                theme.apply(&ctx);
                let mut orb = ThinkingOrb::default();
                let mut delay = Duration::ZERO;
                for i in 0..5 {
                    let out = frame(
                        &ctx,
                        &mut orb,
                        state,
                        28.0,
                        reduced,
                        theme,
                        f64::from(i) * 0.1,
                    );
                    delay = out.viewport_output[&egui::ViewportId::ROOT].repaint_delay;
                }
                if animate {
                    assert!(delay > Duration::ZERO && delay <= FRAME);
                } else {
                    assert_eq!(delay, Duration::MAX, "{state:?}, reduced={reduced}");
                }
            }
            let ctx = egui::Context::default();
            let mut orb = ThinkingOrb::default();
            let mut delay = Duration::ZERO;
            for _ in 0..5 {
                let mut out = ctx.run_ui(Default::default(), |ui| {
                    ui.set_clip_rect(egui::Rect::NOTHING);
                    orb.show(ui, OrbState::Working, 28.0, theme.tokens(), false);
                });
                out.textures_delta.clear();
                delay = out.viewport_output[&egui::ViewportId::ROOT].repaint_delay;
            }
            assert_eq!(delay, Duration::MAX);
        }
    }

    #[test]
    fn reduced_motion_draws_the_same_static_picture_and_size_over_time() {
        for theme in [Theme::Obsidian, Theme::Porcelain] {
            for size in [24.0, 28.0, 32.0, 64.0] {
                let ctx = egui::Context::default();
                let mut orb = ThinkingOrb::default();
                frame(&ctx, &mut orb, OrbState::Working, size, true, theme, 0.0);
                let a = frame(&ctx, &mut orb, OrbState::Working, size, true, theme, 0.1);
                let b = frame(&ctx, &mut orb, OrbState::Working, size, true, theme, 10.0);
                assert_eq!(format!("{:?}", a.shapes), format!("{:?}", b.shapes));
            }
        }
    }
}
