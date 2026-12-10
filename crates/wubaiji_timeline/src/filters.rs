//! Live ALC 2.0 light-tracking envelopes, clip post-output filters (`motor_limit_scale`,
//! `motor_speed_limit_dps`, `pump_master_scale`), trapezoidal motor-force profiles, pump precharge
//! scheduler (honoring `0.0ms`), control trajectory overlays, Move-in-Dry pre-positioning, and
//! O(V+E) hydraulic pipe-network pressure-drop solver (`<0.05ms`).

use std::collections::{HashMap, HashSet, VecDeque};

use serde::{Deserialize, Serialize};
use serde_json::Value as JsonValue;

use crate::model::{ClipDoc, ClipLightTrackingConfigDoc, FixtureInstanceDoc, FixtureProfileDoc};

/// Default light-tracking attack time constant in seconds.
pub const DEFAULT_LIGHT_TRACKING_ATTACK: f64 = 0.08;
/// Default light-tracking release time constant in seconds.
pub const DEFAULT_LIGHT_TRACKING_RELEASE: f64 = 0.22;
/// Default track Move-in-Dry lookahead lead time in seconds.
pub const DEFAULT_MOVE_IN_DRY_LEAD_SEC: f64 = 0.6;
/// Minimum clamped Move-in-Dry lookahead lead time in seconds.
pub const MIN_MOVE_IN_DRY_LEAD_SEC: f64 = 0.05;
/// Maximum clamped Move-in-Dry lookahead lead time in seconds.
pub const MAX_MOVE_IN_DRY_LEAD_SEC: f64 = 5.0;
/// Default pump precharge lead time in milliseconds when unset (`None`).
pub const DEFAULT_PRECHARGE_LEAD_MS: f64 = 1000.0;

const RATE_REENTRY_DT: f64 = 0.5;
const FALLBACK_DEG_SPAN: f64 = 360.0;
const RATE_STATE_CAP: usize = 64;
const GRAVITY_BAR_PER_M: f64 = 0.098_066_5;
const EPS: f64 = 1.0e-9;

/// Clamp track `move_in_dry_lead_sec` into `[0.05, 5.0]` with `0.6` default on non-finite values.
#[must_use]
pub fn normalize_move_in_dry_lead_sec(raw: f64) -> f64 {
    if !raw.is_finite() {
        return DEFAULT_MOVE_IN_DRY_LEAD_SEC;
    }
    raw.clamp(MIN_MOVE_IN_DRY_LEAD_SEC, MAX_MOVE_IN_DRY_LEAD_SEC)
}

/// Exact legacy 8-bit logical motor value -> 16-bit `(coarse, fine)` DMX byte pair.
#[must_use]
pub fn motor_8bit_to_16bit_pair(logical_value: f64) -> (u8, u8) {
    let logical = if logical_value.is_finite() {
        logical_value.clamp(0.0, 255.0)
    } else {
        0.0
    };
    let v16: u16 = if logical >= 255.0 {
        65_535
    } else {
        (logical * 256.0).round_ties_even().clamp(0.0, 65_535.0) as u16
    };
    (((v16 >> 8) & 0xFF) as u8, (v16 & 0xFF) as u8)
}

// ---------------------------------------------------------------------------
// 1. Trapezoidal Motor Force Profile (`playback_engine.py:3314-3362`)
// ---------------------------------------------------------------------------

/// Normalized `(accel, cruise, decel)` trapezoidal profile for a clip, or `None` when inactive.
#[must_use]
pub fn motor_force_profile(
    preset: &str,
    accel: f64,
    cruise: f64,
    decel: f64,
) -> Option<(f64, f64, f64)> {
    let low = preset.trim().to_ascii_lowercase();
    if !matches!(
        low.as_str(),
        "gentle" | "soft" | "natural" | "strong" | "blast" | "custom"
    ) {
        return None;
    }
    if !accel.is_finite() || !cruise.is_finite() || !decel.is_finite() {
        return None;
    }
    let a = accel.max(1.0e-6);
    let c = cruise.max(1.0e-6);
    let d = decel.max(1.0e-6);
    let total = a + c + d;
    Some((a / total, c / total, d / total))
}

/// Trapezoidal velocity integral mapping normalized `progress` in `[0, 1]` -> position in `[0, 1]`.
#[must_use]
pub fn trapezoid_position(progress: f64, accel: f64, cruise: f64, decel: f64) -> f64 {
    let p = progress.clamp(0.0, 1.0);
    let peak_speed = 1.0 / (cruise + 0.5 * (accel + decel));
    if p < accel {
        return 0.5 * peak_speed * p * p / accel;
    }
    let accel_dist = 0.5 * peak_speed * accel;
    if p < accel + cruise {
        return accel_dist + peak_speed * (p - accel);
    }
    let elapsed = (p - accel - cruise).clamp(0.0, decel);
    accel_dist + peak_speed * cruise + peak_speed * (elapsed - 0.5 * elapsed * elapsed / decel)
}

/// Remap `source_t` through a clip's trapezoidal `motor_force_*` profile when enabled.
#[must_use]
pub fn motor_force_source_time(clip: &ClipDoc, source_t: f64, source_duration: f64) -> f64 {
    let dur = source_duration.max(0.0);
    let Some((a, c, d)) = motor_force_profile(
        &clip.post.motor_force_preset,
        clip.post.motor_force_accel,
        clip.post.motor_force_cruise,
        clip.post.motor_force_decel,
    ) else {
        return source_t.max(0.0);
    };
    if dur <= 1.0e-6 {
        return source_t.max(0.0);
    }
    let progress = (source_t / dur).clamp(0.0, 1.0);
    let shaped = trapezoid_position(progress, a, c, d) * dur;
    shaped.clamp(0.0, (dur - 1.0e-4).max(0.0))
}

// ---------------------------------------------------------------------------
// 2. Post-Output Filters (`clip_output_filters.py`)
// ---------------------------------------------------------------------------

/// Precomputed per-universe channel classification masks and degree spans.
#[derive(Debug, Clone)]
pub struct ChannelTypeMasks {
    pub pump: [bool; 512],
    pub motor_coarse: [bool; 512],
    pub motor_fine: [bool; 512],
    pub light: [bool; 512],
    pub motor_home: [f32; 512],
    pub coarse_deg_spans: HashMap<String, f64>,
}

impl Default for ChannelTypeMasks {
    fn default() -> Self {
        Self {
            pump: [false; 512],
            motor_coarse: [false; 512],
            motor_fine: [false; 512],
            light: [false; 512],
            motor_home: [128.0; 512],
            coarse_deg_spans: HashMap::new(),
        }
    }
}

impl ChannelTypeMasks {
    /// Build channel classification masks and median motor degree spans for `universe`.
    #[must_use]
    pub fn from_fixtures(
        universe: u16,
        fixtures: &[FixtureInstanceDoc],
        profiles_by_id: &HashMap<String, &FixtureProfileDoc>,
    ) -> Self {
        let mut masks = Self::default();
        let mut span_buckets: HashMap<String, Vec<f64>> = HashMap::new();

        for fx in fixtures {
            if fx.universe != universe || fx.start_channel == 0 {
                continue;
            }
            let Some(prof) = profiles_by_id.get(&fx.def_id) else {
                continue;
            };
            let start = usize::from(fx.start_channel - 1);
            for (off, raw_ch) in prof.channels.iter().enumerate() {
                let addr = start + off;
                if addr >= 512 {
                    break;
                }
                let ct = raw_ch.trim().to_ascii_lowercase();
                if ct == "pump" {
                    masks.pump[addr] = true;
                } else if matches!(ct.as_str(), "motor_x" | "motor_y" | "motor_z") {
                    masks.motor_coarse[addr] = true;
                    masks.motor_home[addr] = if ct == "motor_z" { 0.0 } else { 128.0 };
                } else if matches!(
                    ct.as_str(),
                    "motor_x_fine" | "motor_y_fine" | "motor_z_fine"
                ) {
                    masks.motor_fine[addr] = true;
                } else if matches!(
                    ct.as_str(),
                    "r" | "g"
                        | "b"
                        | "w"
                        | "red"
                        | "green"
                        | "blue"
                        | "white"
                        | "dimmer"
                        | "intensity"
                ) {
                    masks.light[addr] = true;
                }
            }
            for ct in ["motor_x", "motor_y", "motor_z"] {
                if let Some(&[lo, hi]) = prof.motor_ranges.get(ct) {
                    let span = (hi - lo).abs();
                    if span.is_finite() && span > 1.0 {
                        span_buckets.entry(ct.to_owned()).or_default().push(span);
                    }
                }
            }
        }

        for ct in ["motor_x", "motor_y", "motor_z"] {
            let median =
                span_buckets
                    .get_mut(ct)
                    .filter(|v| !v.is_empty())
                    .map_or(FALLBACK_DEG_SPAN, |v| {
                        v.sort_by(f64::total_cmp);
                        let mid = v.len() / 2;
                        if v.len() % 2 == 0 {
                            0.5 * (v[mid - 1] + v[mid])
                        } else {
                            v[mid]
                        }
                    });
            masks.coarse_deg_spans.insert(ct.to_owned(), median);
        }
        masks
    }

    fn max_step_per_addr(&self, dps: f64, dt: f64) -> [f32; 512] {
        let mut step = [0.0f32; 512];
        let mut coarse_step = 0.0f32;
        let mut fine_step = 0.0f32;
        for ct in ["motor_x", "motor_y", "motor_z"] {
            let span = self
                .coarse_deg_spans
                .get(ct)
                .copied()
                .unwrap_or(FALLBACK_DEG_SPAN)
                .max(1.0);
            let per_deg = 255.0 / span;
            coarse_step = coarse_step.max((dps * per_deg * dt) as f32);
            fine_step = fine_step.max((dps * per_deg * dt / 256.0) as f32);
        }
        for i in 0..512 {
            if self.motor_coarse[i] {
                step[i] = coarse_step;
            }
            if self.motor_fine[i] {
                step[i] = step[i].max(fine_step);
            }
        }
        step
    }
}

/// Stateful per-`(clip_id, universe, dps_key)` motor rate-limiter history.
#[derive(Debug, Clone, Default)]
pub struct ClipOutputFilterState {
    rate_history: HashMap<(String, u16, i64), ([f32; 512], f64)>,
}

impl ClipOutputFilterState {
    /// Clear all stored rate-limiter state (called on seek/rewind/reset).
    pub fn clear(&mut self) {
        self.rate_history.clear();
    }

    /// Clear stored state for one clip.
    pub fn clear_clip(&mut self, clip_id: &str) {
        self.rate_history.retain(|(cid, _, _), _| cid != clip_id);
    }
}

/// Apply `pump_master_scale`, `motor_limit_scale`, and `motor_speed_limit_dps` in exact legacy order.
pub fn apply_clip_output_filters(
    clip: &ClipDoc,
    universe: u16,
    data: &mut [f32; 512],
    masks: &ChannelTypeMasks,
    local_t: f64,
    state: &mut ClipOutputFilterState,
) {
    let scale_m = clip.post.motor_limit_scale.clamp(0.0, 1.0);
    let dps = clip.post.motor_speed_limit_dps.max(0.0);
    let scale_p = clip.post.pump_master_scale.clamp(0.0, 1.0);

    if scale_m >= 1.0 - 1.0e-6 && dps <= 1.0e-6 && scale_p >= 1.0 - 1.0e-6 {
        return;
    }

    if scale_p < 1.0 - 1.0e-6 {
        let sp = scale_p as f32;
        for i in 0..512 {
            if masks.pump[i] {
                data[i] *= sp;
            }
        }
    }

    if scale_m < 1.0 - 1.0e-6 {
        let sm = scale_m as f32;
        for i in 0..512 {
            if masks.motor_coarse[i] {
                let home = masks.motor_home[i];
                data[i] = home + (data[i] - home) * sm;
            }
            if masks.motor_fine[i] {
                data[i] *= sm;
            }
        }
    }

    if dps > 1.0e-6 {
        if state.rate_history.len() > RATE_STATE_CAP {
            state.rate_history.clear();
        }
        let dps_key = (dps * 10_000.0).round() as i64;
        let key = (clip.id.clone(), universe, dps_key);
        let dt = state
            .rate_history
            .get(&key)
            .map_or(f64::INFINITY, |(_, prev_t)| local_t - *prev_t);
        if !dt.is_finite() || dt <= 1.0e-9 || dt > RATE_REENTRY_DT {
            state.rate_history.insert(key, (*data, local_t));
        } else {
            let last = state.rate_history[&key].0;
            let step = masks.max_step_per_addr(dps, dt);
            for i in 0..512 {
                if masks.motor_coarse[i] || masks.motor_fine[i] {
                    data[i] = data[i].clamp(last[i] - step[i], last[i] + step[i]);
                }
            }
            state.rate_history.insert(key, (*data, local_t));
        }
    } else {
        state.clear_clip(&clip.id);
    }
}

/// Zero all light channels in-place when global/program light suppression is active.
pub fn apply_light_suppress(data: &mut [f32; 512], masks: &ChannelTypeMasks, suppressed: bool) {
    if !suppressed {
        return;
    }
    for i in 0..512 {
        if masks.light[i] {
            data[i] = 0.0;
        }
    }
}

// ---------------------------------------------------------------------------
// 3. Clip Light Tracking Attack/Release Envelope (`playback_engine.py:5147`)
// ---------------------------------------------------------------------------

/// Parse `#RRGGBB` hex string into `(r, g, b, is_white)` matching `clip_light_tracking_scope.py::lt_color_params`.
#[must_use]
pub fn parse_hex_color(raw: &str) -> (u8, u8, u8, bool) {
    let trimmed = raw.trim();
    let hex = trimmed.strip_prefix('#').unwrap_or(trimmed);
    let upper = hex.to_ascii_uppercase();
    let is_white = upper.is_empty() || upper == "FFFFFF" || upper.len() != 6;
    if upper.len() != 6 {
        return (255, 255, 255, true);
    }
    let r = u8::from_str_radix(&upper[0..2], 16).unwrap_or(255);
    let g = u8::from_str_radix(&upper[2..4], 16).unwrap_or(255);
    let b = u8::from_str_radix(&upper[4..6], 16).unwrap_or(255);
    (r, g, b, is_white)
}

/// Precomputed source/RGBW channel indices for one fixture on one universe.
#[derive(Debug, Clone)]
pub struct LightTrackingFixture {
    pub fixture_id: String,
    pub universe: u16,
    pub pump_indices: Vec<usize>,
    pub valve_indices: Vec<usize>,
    pub r_indices: Vec<usize>,
    pub g_indices: Vec<usize>,
    pub b_indices: Vec<usize>,
    pub w_indices: Vec<usize>,
}

/// Persistent clip light-tracking envelope & color memory (`_light_tracking_state/time/color_cache`).
#[derive(Debug, Clone, Default)]
pub struct ClipLightTrackingState {
    pub levels: HashMap<String, f64>,
    pub times: HashMap<String, f64>,
    pub color_cache: HashMap<String, (u8, u8, u8)>,
}

impl ClipLightTrackingState {
    /// Reset envelope/source state on LT gap (retaining color cache just like `light_tracking_scope.py`).
    pub fn reset_on_gap(&mut self) {
        self.levels.clear();
        self.times.clear();
    }

    /// Clear all state including color cache (called on full reset/seek).
    pub fn clear_all(&mut self) {
        self.levels.clear();
        self.times.clear();
        self.color_cache.clear();
    }
}

/// Apply clip light-tracking attack/release envelope (`pump`/`valve` -> RGBW).
///
/// Strictly honors `cfg.max_brightness == 0` (lights stay off at `0`, never coerced to `255`).
pub fn apply_clip_light_tracking(
    cfg: &ClipLightTrackingConfigDoc,
    universe: u16,
    raw: &mut [u8; 512],
    active_source_mask: &[bool; 512],
    fixtures: &[LightTrackingFixture],
    local_t: f64,
    state: &mut ClipLightTrackingState,
) -> bool {
    let all_owned = [true; 512];
    apply_clip_light_tracking_scoped(
        cfg,
        universe,
        raw,
        active_source_mask,
        &all_owned,
        None,
        fixtures,
        local_t,
        state,
    )
}

/// Apply clip light-tracking restricted strictly to `target_mask` (`clip_light_tracking_scope.py`),
/// with optional `live_color_fallback` frame matching legacy `NetworkManager.compute_universe_now`.
#[allow(clippy::too_many_arguments)]
pub fn apply_clip_light_tracking_scoped(
    cfg: &ClipLightTrackingConfigDoc,
    universe: u16,
    raw: &mut [u8; 512],
    active_source_mask: &[bool; 512],
    target_mask: &[bool; 512],
    live_color_fallback: Option<&[u8; 512]>,
    fixtures: &[LightTrackingFixture],
    local_t: f64,
    state: &mut ClipLightTrackingState,
) -> bool {
    if !cfg.enabled || !target_mask.iter().any(|&v| v) {
        return false;
    }
    let source = if cfg.source.trim().eq_ignore_ascii_case("valve") {
        "valve"
    } else {
        "pump"
    };
    let threshold = cfg.threshold;
    let attack = cfg.attack.max(0.01);
    let release = cfg.release.max(0.01);
    let max_brightness = cfg.max_brightness;
    let (cr, cg, cb, color_is_white) = parse_hex_color(&cfg.color);

    let mut out = *raw;
    let mut found_source = false;

    for fx in fixtures {
        if fx.universe != universe {
            continue;
        }
        let src_indices = if source == "valve" {
            &fx.valve_indices
        } else {
            &fx.pump_indices
        };
        if src_indices.is_empty() {
            continue;
        }
        let r_idx: Vec<usize> = fx
            .r_indices
            .iter()
            .copied()
            .filter(|&i| i < 512 && target_mask[i])
            .collect();
        let g_idx: Vec<usize> = fx
            .g_indices
            .iter()
            .copied()
            .filter(|&i| i < 512 && target_mask[i])
            .collect();
        let b_idx: Vec<usize> = fx
            .b_indices
            .iter()
            .copied()
            .filter(|&i| i < 512 && target_mask[i])
            .collect();
        let w_idx: Vec<usize> = fx
            .w_indices
            .iter()
            .copied()
            .filter(|&i| i < 512 && target_mask[i])
            .collect();
        if r_idx.is_empty() && g_idx.is_empty() && b_idx.is_empty() && w_idx.is_empty() {
            continue;
        }

        let fixture_key = format!("lt:{universe}:{}", fx.fixture_id);
        let color_key = format!("{fixture_key}:color");
        let source_key = format!("{fixture_key}:{source}");
        let level_key = format!("{fixture_key}:level:{source}");

        let raw_r = r_idx.first().map_or(0, |&i| raw[i]);
        let raw_g = g_idx.first().map_or(0, |&i| raw[i]);
        let raw_b = b_idx.first().map_or(0, |&i| raw[i]);
        let raw_w = w_idx.first().map_or(0, |&i| raw[i]);
        if raw_r != 0 || raw_g != 0 || raw_b != 0 {
            state
                .color_cache
                .insert(color_key.clone(), (raw_r, raw_g, raw_b));
        } else if raw_w != 0 {
            state
                .color_cache
                .insert(color_key.clone(), (raw_w, raw_w, raw_w));
        }

        found_source = true;
        let mut source_level = src_indices
            .iter()
            .filter(|&&i| i < 512)
            .map(|&i| raw[i])
            .max()
            .unwrap_or(0);
        let source_is_active = src_indices
            .iter()
            .any(|&i| i < 512 && active_source_mask[i]);
        if source_level > 0 {
            state
                .levels
                .insert(source_key.clone(), f64::from(source_level) / 255.0);
            state.times.insert(source_key.clone(), local_t);
        } else if source_is_active {
            state.levels.insert(source_key.clone(), 0.0);
            state.times.insert(source_key.clone(), local_t);
        } else if let Some(&cached_lvl) = state.levels.get(&source_key) {
            source_level = (cached_lvl * 255.0).round_ties_even().clamp(0.0, 255.0) as u8;
        }

        let target = if source_level >= threshold {
            f64::from(max_brightness) / 255.0
        } else {
            0.0
        };

        let (use_r, use_g, use_b) = if !color_is_white {
            state.color_cache.insert(color_key, (cr, cg, cb));
            (cr, cg, cb)
        } else {
            if !state.color_cache.contains_key(&color_key) {
                let mut sampled = (255u8, 255u8, 255u8);
                if let Some(nm_arr) = live_color_fallback {
                    let sr = r_idx.first().map_or(255, |&i| nm_arr[i]);
                    let sg = g_idx.first().map_or(255, |&i| nm_arr[i]);
                    let sb = b_idx.first().map_or(255, |&i| nm_arr[i]);
                    if sr != 0 || sg != 0 || sb != 0 {
                        sampled = (sr, sg, sb);
                    } else if let Some(&wi) = w_idx.first() {
                        let sw = nm_arr[wi];
                        sampled = (sw, sw, sw);
                    }
                }
                state.color_cache.insert(color_key.clone(), sampled);
            }
            *state
                .color_cache
                .get(&color_key)
                .unwrap_or(&(255, 255, 255))
        };

        let prev = state.levels.get(&level_key).copied().unwrap_or(target);
        let last_t = state.times.get(&level_key).copied().unwrap_or(local_t);
        let dt = (local_t - last_t).clamp(0.001, 0.25);
        let tau = if target > prev { attack } else { release };
        let alpha = (dt / tau.max(0.001)).min(1.0);
        let current = prev + (target - prev) * alpha;
        state.levels.insert(level_key.clone(), current);
        state.times.insert(level_key, local_t);

        let w_target = use_r.max(use_g).max(use_b);
        let write_ch = |indices: &[usize], base: u8, buf: &mut [u8; 512]| {
            let v = (f64::from(base) * current)
                .round_ties_even()
                .clamp(0.0, 255.0) as u8;
            for &idx in indices {
                buf[idx] = v;
            }
        };
        write_ch(&r_idx, use_r, &mut out);
        write_ch(&g_idx, use_g, &mut out);
        write_ch(&b_idx, use_b, &mut out);
        write_ch(&w_idx, w_target, &mut out);
    }

    if found_source {
        *raw = out;
    }
    found_source
}

// ---------------------------------------------------------------------------
// 4. Live ALC 2.0 Optical Jet-Apex Tracker (`hydraulics/live_alc.py`)
// ---------------------------------------------------------------------------

/// Live runtime telemetry of one water nozzle's jet stream.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct JetTelemetry {
    pub nozzle_id: String,
    pub base_pos: [f64; 3],
    pub height_m: f64,
    pub tilt_deg: f64,
    pub azimuth_deg: f64,
    pub active_ratio: f64,
}

impl JetTelemetry {
    /// Compute the 3D aim point along the active water jet column.
    #[must_use]
    pub fn tracked_point(&self, height_ratio: f64) -> [f64; 3] {
        let h = self.height_m.max(0.0) * height_ratio.clamp(0.0, 1.0);
        let tilt_rad = self.tilt_deg.clamp(-85.0, 85.0).to_radians();
        let az_rad = self.azimuth_deg.to_radians();
        let horiz = h * tilt_rad.sin();
        let vert = h * tilt_rad.cos();
        [
            self.base_pos[0] + horiz * az_rad.cos(),
            self.base_pos[1] + horiz * az_rad.sin(),
            self.base_pos[2] + vert,
        ]
    }
}

/// Pairing specification binding one light fixture to a nozzle for Live ALC 2.0.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LightTargetSpec {
    pub light_id: String,
    pub nozzle_id: String,
    pub light_pos: [f64; 3],
    pub track_height_ratio: f64,
    pub min_dimmer: f64,
    pub max_dimmer: f64,
    pub attack_s: f64,
    pub release_s: f64,
    pub pan_range_deg: f64,
    pub tilt_range_deg: f64,
    pub min_active_height_m: f64,
}

/// Evaluated live optical pan/tilt/dimmer DMX targets for one light fixture.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AlcFixtureTarget {
    pub light_id: String,
    pub nozzle_id: String,
    pub aim_point: [f64; 3],
    pub pan_deg: f64,
    pub tilt_deg: f64,
    pub dimmer: f64,
    pub pan_dmx_16: u16,
    pub tilt_dmx_16: u16,
    pub dimmer_dmx: u8,
}

fn angle_to_16bit(angle_deg: f64, span_deg: f64) -> u16 {
    let half = (span_deg * 0.5).max(1.0);
    let norm = ((angle_deg + half) / (2.0 * half)).clamp(0.0, 1.0);
    (norm * 65_535.0).round_ties_even().clamp(0.0, 65_535.0) as u16
}

fn look_at_pan_tilt(origin: [f64; 3], target: [f64; 3]) -> (f64, f64) {
    let dx = target[0] - origin[0];
    let dy = target[1] - origin[1];
    let dz = target[2] - origin[2];
    let horiz = dx.hypot(dy);
    if horiz <= EPS && dz.abs() <= EPS {
        return (0.0, 0.0);
    }
    let pan_deg = dy.atan2(dx).to_degrees();
    let tilt_deg = if dz >= 0.0 {
        horiz.atan2(dz.max(EPS)).to_degrees()
    } else {
        90.0
    };
    (pan_deg, tilt_deg)
}

/// Stateful Live ALC 2.0 evaluator matching `hydraulics/live_alc.py::LiveAlcEvaluator`.
#[derive(Debug, Clone)]
pub struct LiveAlcEvaluator {
    specs: Vec<LightTargetSpec>,
    dimmer_state: HashMap<String, f64>,
    pan_state: HashMap<String, f64>,
    tilt_state: HashMap<String, f64>,
}

impl LiveAlcEvaluator {
    /// Construct a new Live ALC 2.0 evaluator from pairing specs.
    #[must_use]
    pub fn new(specs: Vec<LightTargetSpec>) -> Self {
        let mut dimmer_state = HashMap::with_capacity(specs.len());
        let mut pan_state = HashMap::with_capacity(specs.len());
        let mut tilt_state = HashMap::with_capacity(specs.len());
        for s in &specs {
            dimmer_state.insert(s.light_id.clone(), s.min_dimmer);
            pan_state.insert(s.light_id.clone(), 0.0);
            tilt_state.insert(s.light_id.clone(), 0.0);
        }
        Self {
            specs,
            dimmer_state,
            pan_state,
            tilt_state,
        }
    }

    /// Reset all smoothed envelope states to their defaults.
    pub fn reset(&mut self) {
        for s in &self.specs {
            self.dimmer_state.insert(s.light_id.clone(), s.min_dimmer);
            self.pan_state.insert(s.light_id.clone(), 0.0);
            self.tilt_state.insert(s.light_id.clone(), 0.0);
        }
    }

    fn smooth(prev: f64, target: f64, tau: f64, dt: f64) -> f64 {
        if tau <= 1.0e-4 || dt <= 0.0 {
            return target;
        }
        let alpha = 1.0 - (-dt / tau).exp();
        prev + (target - prev) * alpha
    }

    /// Evaluate all paired lights for one tick (`dt` in seconds).
    pub fn evaluate(
        &mut self,
        jets: &HashMap<String, JetTelemetry>,
        dt: f64,
    ) -> HashMap<String, AlcFixtureTarget> {
        let step = dt.max(0.0);
        let mut out = HashMap::with_capacity(self.specs.len());
        for spec in &self.specs {
            let (aim, raw_dim, raw_pan, raw_tilt) = match jets.get(&spec.nozzle_id) {
                Some(jet) if jet.height_m >= spec.min_active_height_m => {
                    let aim = jet.tracked_point(spec.track_height_ratio);
                    let (rp, rt) = look_at_pan_tilt(spec.light_pos, aim);
                    let span = (spec.max_dimmer - spec.min_dimmer).max(0.0);
                    let rd = spec.min_dimmer + span * jet.active_ratio.clamp(0.0, 1.0);
                    (aim, rd, rp, rt)
                }
                _ => (
                    spec.light_pos,
                    spec.min_dimmer,
                    self.pan_state.get(&spec.light_id).copied().unwrap_or(0.0),
                    self.tilt_state.get(&spec.light_id).copied().unwrap_or(0.0),
                ),
            };
            let prev_dim = self
                .dimmer_state
                .get(&spec.light_id)
                .copied()
                .unwrap_or(spec.min_dimmer);
            let tau = if raw_dim >= prev_dim {
                spec.attack_s
            } else {
                spec.release_s
            };
            let dim = Self::smooth(prev_dim, raw_dim, tau, step).clamp(0.0, 1.0);
            let pan = Self::smooth(
                self.pan_state
                    .get(&spec.light_id)
                    .copied()
                    .unwrap_or(raw_pan),
                raw_pan,
                spec.attack_s,
                step,
            );
            let tilt = Self::smooth(
                self.tilt_state
                    .get(&spec.light_id)
                    .copied()
                    .unwrap_or(raw_tilt),
                raw_tilt,
                spec.attack_s,
                step,
            );
            self.dimmer_state.insert(spec.light_id.clone(), dim);
            self.pan_state.insert(spec.light_id.clone(), pan);
            self.tilt_state.insert(spec.light_id.clone(), tilt);
            out.insert(
                spec.light_id.clone(),
                AlcFixtureTarget {
                    light_id: spec.light_id.clone(),
                    nozzle_id: spec.nozzle_id.clone(),
                    aim_point: aim,
                    pan_deg: pan,
                    tilt_deg: tilt,
                    dimmer: dim,
                    pan_dmx_16: angle_to_16bit(pan, spec.pan_range_deg),
                    tilt_dmx_16: angle_to_16bit(tilt, spec.tilt_range_deg),
                    dimmer_dmx: (dim * 255.0).round_ties_even().clamp(0.0, 255.0) as u8,
                },
            );
        }
        out
    }
}

// ---------------------------------------------------------------------------
// 5. Move-in-Dry Lookahead Evaluator (`hydraulics/move_in_dry.py`)
// ---------------------------------------------------------------------------

/// Upcoming or active timeline cue segment for one fountain nozzle.
#[derive(Debug, Clone, PartialEq)]
pub struct CueWindow {
    pub start_s: f64,
    pub end_s: f64,
    pub pump_level: f64,
    pub valve_level: f64,
    pub target_angles: HashMap<String, f64>,
}

impl CueWindow {
    #[must_use]
    pub fn is_wet(&self, threshold: f64) -> bool {
        self.pump_level > threshold && self.valve_level > threshold
    }
}

/// Tuning parameters for Move-in-Dry lookahead pre-positioning.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct MoveInDryConfig {
    pub lookahead_s: f64,
    pub settle_margin_s: f64,
    pub dry_threshold: f64,
    pub max_slew_per_s: f64,
}

impl Default for MoveInDryConfig {
    fn default() -> Self {
        Self {
            lookahead_s: 1.5,
            settle_margin_s: 0.15,
            dry_threshold: 0.02,
            max_slew_per_s: 1.5,
        }
    }
}

/// Evaluated Move-in-Dry command for a single fixture.
#[derive(Debug, Clone, PartialEq)]
pub struct DryPrepositionCommand {
    pub fixture_id: String,
    pub active: bool,
    pub axis_targets: HashMap<String, f64>,
    pub time_to_wet_s: f64,
}

/// Lookahead pre-positioning evaluator matching `hydraulics/move_in_dry.py`.
#[derive(Debug, Clone, Default)]
pub struct MoveInDryEvaluator {
    pub config: MoveInDryConfig,
}

impl MoveInDryEvaluator {
    #[must_use]
    pub const fn new(config: MoveInDryConfig) -> Self {
        Self { config }
    }

    #[must_use]
    pub fn evaluate(
        &self,
        time_s: f64,
        fixture_cues: &HashMap<String, Vec<CueWindow>>,
        current_angles: &HashMap<String, HashMap<String, f64>>,
        dt: f64,
    ) -> HashMap<String, DryPrepositionCommand> {
        let step = dt.max(1.0e-4);
        let thr = self.config.dry_threshold;
        let horizon = time_s + self.config.lookahead_s.max(0.0);
        let mut out = HashMap::with_capacity(fixture_cues.len());

        for (fid, cues) in fixture_cues {
            if cues
                .iter()
                .any(|c| c.start_s <= time_s && time_s <= c.end_s && c.is_wet(thr))
            {
                out.insert(
                    fid.clone(),
                    DryPrepositionCommand {
                        fixture_id: fid.clone(),
                        active: false,
                        axis_targets: HashMap::new(),
                        time_to_wet_s: 0.0,
                    },
                );
                continue;
            }
            let next_wet = cues
                .iter()
                .filter(|c| time_s < c.start_s && c.start_s <= horizon && c.is_wet(thr))
                .min_by(|a, b| a.start_s.total_cmp(&b.start_s));
            let Some(nxt) = next_wet.filter(|c| !c.target_angles.is_empty()) else {
                out.insert(
                    fid.clone(),
                    DryPrepositionCommand {
                        fixture_id: fid.clone(),
                        active: false,
                        axis_targets: HashMap::new(),
                        time_to_wet_s: -1.0,
                    },
                );
                continue;
            };
            let time_left = (nxt.start_s - time_s).max(0.0);
            let effective_left = (time_left - self.config.settle_margin_s.max(0.0)).max(0.0);
            let cur_map = current_angles.get(fid);
            let mut targets = HashMap::with_capacity(nxt.target_angles.len());
            if effective_left <= 1.0e-4 {
                for (axis, &dst) in &nxt.target_angles {
                    targets.insert(axis.clone(), dst);
                }
            } else {
                let max_step = (self.config.max_slew_per_s * step).max(1.0e-4);
                let frac = (step / effective_left).min(1.0);
                for (axis, &dst) in &nxt.target_angles {
                    let cur = cur_map.and_then(|m| m.get(axis).copied()).unwrap_or(dst);
                    let delta = ((dst - cur) * frac).clamp(-max_step, max_step);
                    targets.insert(axis.clone(), cur + delta);
                }
            }
            out.insert(
                fid.clone(),
                DryPrepositionCommand {
                    fixture_id: fid.clone(),
                    active: true,
                    axis_targets: targets,
                    time_to_wet_s: time_left,
                },
            );
        }
        out
    }
}

// ---------------------------------------------------------------------------
// 6. Pump Precharge Scheduler (`pump_precharge.py`) — honors `0.0ms` (R131)
// ---------------------------------------------------------------------------

/// Single scheduled pump precharge event.
#[derive(Debug, Clone, PartialEq)]
pub struct PrechargeEvent {
    pub clip_id: String,
    pub universe: u16,
    pub channel_0based: usize,
    pub level: u8,
    pub trigger_position: f64,
    pub clip_start: f64,
    pub fired: bool,
    pub cancelled: bool,
}

/// Pump precharge scheduler matching `pump_precharge.py::PrechargeScheduler`.
///
/// Strictly honors `precharge_lead_ms == 0.0`: when `lead_ms == 0.0`, `trigger_position == clip_start`,
/// so the trigger window `[trigger_position, clip_start)` is empty and no premature precharge fires.
#[derive(Debug, Clone, Default)]
pub struct PrechargeScheduler {
    pending: Vec<PrechargeEvent>,
    scheduled_clip_ids: HashSet<String>,
}

impl PrechargeScheduler {
    #[must_use]
    pub fn new() -> Self {
        Self::default()
    }

    /// Register a precharge-enabled clip with its `(universe, channel_1based)` pump channels.
    pub fn register(&mut self, clip: &ClipDoc, pump_channels: &[(u16, u16)]) {
        if clip.id.is_empty()
            || !clip.post.precharge_enabled
            || self.scheduled_clip_ids.contains(&clip.id)
        {
            return;
        }
        let lead_s = (clip.post.precharge_lead_ms.max(0.0)) / 1000.0;
        let clip_start = clip.timing.start_time;
        let trigger_position = (clip_start - lead_s).max(0.0);
        let level = clip.post.precharge_level;

        for &(universe, ch_1based) in pump_channels {
            let ch0 = usize::from(ch_1based.saturating_sub(1)).min(511);
            self.pending.push(PrechargeEvent {
                clip_id: clip.id.clone(),
                universe,
                channel_0based: ch0,
                level,
                trigger_position,
                clip_start,
                fired: false,
                cancelled: false,
            });
        }
        self.scheduled_clip_ids.insert(clip.id.clone());
    }

    /// Check and fire due precharge events strictly inside `[trigger_position, clip_start)`.
    /// Returns `(universe, channel_0based, level)` tuples fired on this tick.
    pub fn tick(&mut self, current_position: f64) -> Vec<(u16, usize, u8)> {
        let now = current_position.max(0.0);
        let mut fired_now = Vec::new();
        for ev in &mut self.pending {
            if ev.fired || ev.cancelled {
                continue;
            }
            if ev.trigger_position <= now && now < ev.clip_start {
                ev.fired = true;
                fired_now.push((ev.universe, ev.channel_0based, ev.level));
            }
        }
        self.pending
            .retain(|ev| !(ev.fired && now >= ev.clip_start));
        fired_now
    }

    /// Cancel unfired precharge events for `clip_id`.
    pub fn unregister(&mut self, clip_id: &str) {
        for ev in &mut self.pending {
            if ev.clip_id == clip_id && !ev.fired {
                ev.cancelled = true;
            }
        }
        self.scheduled_clip_ids.remove(clip_id);
    }

    /// Clear all pending and scheduled events.
    pub fn reset(&mut self) {
        self.pending.clear();
        self.scheduled_clip_ids.clear();
    }

    #[must_use]
    pub fn pending_count(&self) -> usize {
        self.pending
            .iter()
            .filter(|e| !e.fired && !e.cancelled)
            .count()
    }
}

// ---------------------------------------------------------------------------
// 7. Control Trajectory Overlay (`clip_trajectory_overlay.py`)
// ---------------------------------------------------------------------------

fn sample_trajectory_points(points: &[(f64, JsonValue)], t: f64) -> Option<f64> {
    if points.is_empty() {
        return None;
    }
    let val_of = |v: &JsonValue| -> Option<f64> { v.as_f64().filter(|x| x.is_finite()) };
    if points.len() == 1 || t <= points[0].0 {
        return val_of(&points[0].1);
    }
    let last = points.len() - 1;
    if t >= points[last].0 {
        return val_of(&points[last].1);
    }
    for win in points.windows(2) {
        let (t0, ref v0) = win[0];
        let (t1, ref v1) = win[1];
        if t0 <= t && t <= t1 {
            let a = val_of(v0)?;
            let b = val_of(v1)?;
            let span = t1 - t0;
            let frac = if span > 1.0e-9 { (t - t0) / span } else { 0.0 };
            return Some(a + (b - a) * frac);
        }
    }
    val_of(&points[last].1)
}

/// Overlay live clip control trajectories onto `{universe: ([u8; 512], [bool; 512])}`.
///
/// Supports trajectory keys formatted as `"<universe>:<channel_1based>"` (direct address) or
/// `"<fixture_id>:<channel_code>"` (resolved via fixture patch).
pub fn apply_trajectory_overlay(
    clips: &[&ClipDoc],
    position_s: f64,
    fixtures_by_id: &HashMap<String, (&FixtureInstanceDoc, &FixtureProfileDoc)>,
    outputs: &mut HashMap<u16, ([u8; 512], [bool; 512])>,
) {
    let mut combined: HashMap<(u16, usize), u8> = HashMap::new();
    for clip in clips {
        if clip.metadata.trajectories.is_empty() {
            continue;
        }
        let start = clip.timing.start_time;
        let dur = clip.timing.duration;
        if dur <= 0.0 || position_s < start || position_s >= start + dur {
            continue;
        }
        let rate = clip.timing.playback_rate.max(0.001);
        let src_dur = if clip.timing.source_duration > 0.0 {
            clip.timing.source_duration.max(0.05)
        } else {
            dur.max(0.05)
        };
        let src_t = ((position_s - start) * rate).rem_euclid(src_dur);

        for (key, samples) in &clip.metadata.trajectories {
            let Some(raw_val) = sample_trajectory_points(samples, src_t) else {
                continue;
            };
            let byte_val = raw_val.round_ties_even().clamp(0.0, 255.0) as u8;
            let Some((lhs, rhs)) = key.split_once(':') else {
                continue;
            };
            if let (Ok(uni), Ok(ch1)) = (lhs.parse::<u16>(), rhs.parse::<u16>()) {
                if (1..=512).contains(&ch1) {
                    let entry = combined.entry((uni, usize::from(ch1 - 1))).or_insert(0);
                    *entry = entry.saturating_add(byte_val);
                }
            } else if let Some(&(fx, prof)) = fixtures_by_id.get(lhs) {
                let target_code = rhs.trim().to_ascii_lowercase();
                for (off, ch_code) in prof.channels.iter().enumerate() {
                    if ch_code.trim().to_ascii_lowercase() == target_code && fx.start_channel >= 1 {
                        let addr = usize::from(fx.start_channel - 1) + off;
                        if addr < 512 {
                            let entry = combined.entry((fx.universe, addr)).or_insert(0);
                            *entry = entry.saturating_add(byte_val);
                        }
                    }
                }
            }
        }
    }

    for ((uni, addr), val) in combined {
        let (frame, active) = outputs
            .entry(uni)
            .or_insert_with(|| ([0u8; 512], [false; 512]));
        frame[addr] = val;
        active[addr] = true;
    }
}

// ---------------------------------------------------------------------------
// 8. O(V+E) Hydraulic Pipe/Manifold Pressure-Drop Solver (`pipe_network.py`)
// ---------------------------------------------------------------------------

/// Node classification in a fountain hydraulic network.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum HydraulicNodeKind {
    Pump,
    Manifold,
    Valve,
    Nozzle,
}

/// Single element in a fountain hydraulic network.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct HydraulicNode {
    pub node_id: String,
    pub kind: HydraulicNodeKind,
    pub rated_pressure_bar: f64,
    pub flow_cv: f64,
    pub check_valve_lag_s: f64,
    pub decay_lag_s: f64,
    pub max_height_m: f64,
    pub pump_impedance: f64,
}

impl HydraulicNode {
    /// Construct a node with standard physical defaults matching `pipe_network.py`.
    #[must_use]
    pub fn new(node_id: impl Into<String>, kind: HydraulicNodeKind) -> Self {
        Self {
            node_id: node_id.into(),
            kind,
            rated_pressure_bar: 4.0,
            flow_cv: 1.0,
            check_valve_lag_s: 0.12,
            decay_lag_s: 0.28,
            max_height_m: 12.0,
            pump_impedance: 0.08,
        }
    }
}

/// Directed pipe segment carrying water from `source_id` to `target_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct HydraulicEdge {
    pub source_id: String,
    pub target_id: String,
    pub resistance: f64,
    pub elevation_m: f64,
    pub length_m: f64,
}

/// Solved per-node pressure, flow rate, and water jet height for the current tick.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NozzleHydraulicState {
    pub node_id: String,
    pub pressure_bar: f64,
    pub flow_rate: f64,
    pub effective_height_m: f64,
    pub active_ratio: f64,
}

#[derive(Debug, Clone, Copy)]
struct DenseEdge {
    other: usize,
    resistance: f64,
    elevation_m: f64,
}

/// Immutable dense-indexed hydraulic DAG with precomputed O(V+E) topological traversal.
#[derive(Debug, Clone)]
pub struct HydraulicTopology {
    nodes: Vec<HydraulicNode>,
    id_to_idx: HashMap<String, usize>,
    out_edges: Vec<Vec<DenseEdge>>,
    in_edges: Vec<Vec<DenseEdge>>,
    topo_order: Vec<usize>,
    reverse_order: Vec<usize>,
}

impl HydraulicTopology {
    /// Build a precomputed topological index over `nodes` and `edges`.
    #[must_use]
    pub fn new(nodes: Vec<HydraulicNode>, edges: &[HydraulicEdge]) -> Self {
        let mut dedup_nodes = Vec::with_capacity(nodes.len());
        let mut id_to_idx = HashMap::with_capacity(nodes.len());
        for node in nodes {
            if let Some(&existing) = id_to_idx.get(&node.node_id) {
                dedup_nodes[existing] = node;
            } else {
                let idx = dedup_nodes.len();
                id_to_idx.insert(node.node_id.clone(), idx);
                dedup_nodes.push(node);
            }
        }
        let n = dedup_nodes.len();
        let mut out_edges = vec![Vec::new(); n];
        let mut in_edges = vec![Vec::new(); n];
        for e in edges {
            if let (Some(&s), Some(&t)) = (id_to_idx.get(&e.source_id), id_to_idx.get(&e.target_id))
                && s != t
            {
                out_edges[s].push(DenseEdge {
                    other: t,
                    resistance: e.resistance.max(0.0),
                    elevation_m: e.elevation_m,
                });
                in_edges[t].push(DenseEdge {
                    other: s,
                    resistance: e.resistance.max(0.0),
                    elevation_m: e.elevation_m,
                });
            }
        }

        // Deterministic Kahn's topological sort matching `pipe_network.py::_compute_topo_order`.
        let mut indeg: Vec<usize> = in_edges.iter().map(Vec::len).collect();
        let mut zero_ids: Vec<usize> = (0..n).filter(|&i| indeg[i] == 0).collect();
        zero_ids.sort_by(|&a, &b| dedup_nodes[a].node_id.cmp(&dedup_nodes[b].node_id));
        let mut queue = VecDeque::from(zero_ids);
        let mut topo_order = Vec::with_capacity(n);
        let mut visited = vec![false; n];
        while let Some(cur) = queue.pop_front() {
            visited[cur] = true;
            topo_order.push(cur);
            for edge in &out_edges[cur] {
                indeg[edge.other] -= 1;
                if indeg[edge.other] == 0 {
                    queue.push_back(edge.other);
                }
            }
        }
        if topo_order.len() < n {
            let mut rest: Vec<usize> = (0..n).filter(|&i| !visited[i]).collect();
            rest.sort_by(|&a, &b| dedup_nodes[a].node_id.cmp(&dedup_nodes[b].node_id));
            topo_order.extend(rest);
        }
        let mut reverse_order = topo_order.clone();
        reverse_order.reverse();

        Self {
            nodes: dedup_nodes,
            id_to_idx,
            out_edges,
            in_edges,
            topo_order,
            reverse_order,
        }
    }

    /// Number of nodes in the topology.
    #[must_use]
    pub fn node_count(&self) -> usize {
        self.nodes.len()
    }

    /// Look up dense index for `node_id`.
    #[must_use]
    pub fn index_of(&self, node_id: &str) -> Option<usize> {
        self.id_to_idx.get(node_id).copied()
    }
}

/// Fast zero-allocation-per-tick O(V+E) hydraulic solver matching `pipe_network.py`.
#[derive(Debug, Clone)]
pub struct HydraulicPipeSolver {
    topology: HydraulicTopology,
    lagged_pressure: Vec<f64>,
    demand_buf: Vec<f64>,
    raw_p_buf: Vec<f64>,
}

impl HydraulicPipeSolver {
    #[must_use]
    pub fn new(topology: HydraulicTopology) -> Self {
        let n = topology.node_count();
        Self {
            topology,
            lagged_pressure: vec![0.0; n],
            demand_buf: vec![0.0; n],
            raw_p_buf: vec![0.0; n],
        }
    }

    /// Access the underlying immutable topology.
    #[must_use]
    pub const fn topology(&self) -> &HydraulicTopology {
        &self.topology
    }

    /// Reset all check-valve lagged pressures to zero.
    pub fn reset(&mut self) {
        self.lagged_pressure.fill(0.0);
    }

    /// Ultra-fast dense-slice O(V+E) solve avoiding `HashMap` lookups in hot loops (`<0.05ms`).
    ///
    /// Writes `(pressure_bar, flow_rate, effective_height_m, active_ratio)` per node index into `out`.
    pub fn solve_dense(
        &mut self,
        pump_cmds: &[f64],
        valve_openings: &[f64],
        dt: f64,
        out: &mut [(f64, f64, f64, f64)],
    ) {
        let n = self.topology.nodes.len();
        let step = dt.max(0.0);

        // Reverse topological pass: downstream hydraulic demand.
        for &idx in &self.topology.reverse_order {
            let node = &self.topology.nodes[idx];
            let opening = valve_openings
                .get(idx)
                .copied()
                .unwrap_or(1.0)
                .clamp(0.0, 1.0);
            let children = &self.topology.out_edges[idx];
            if children.is_empty() {
                self.demand_buf[idx] = node.flow_cv.max(0.0) * opening;
            } else {
                let mut child_sum = 0.0;
                for edge in children {
                    let g_child = self.demand_buf[edge.other];
                    if g_child > EPS {
                        child_sum += g_child / (1.0 + edge.resistance * g_child);
                    }
                }
                if node.kind == HydraulicNodeKind::Valve {
                    child_sum *= opening;
                }
                self.demand_buf[idx] = child_sum;
            }
        }

        // Forward topological pass: pressure drop, elevation head, check-valve lag, jet height.
        for &idx in &self.topology.topo_order {
            let node = &self.topology.nodes[idx];
            let p_in = if node.kind == HydraulicNodeKind::Pump {
                let cmd = pump_cmds.get(idx).copied().unwrap_or(0.0).clamp(0.0, 1.0);
                let g_down = self.demand_buf[idx];
                let drop_factor = 1.0 / (1.0 + node.pump_impedance.max(0.0) * g_down);
                node.rated_pressure_bar * cmd * drop_factor
            } else {
                let mut best_p = 0.0f64;
                let g_target = self.demand_buf[idx];
                for edge in &self.topology.in_edges[idx] {
                    let p_src = self.raw_p_buf[edge.other];
                    if p_src <= EPS {
                        continue;
                    }
                    let friction = edge.resistance * g_target * p_src.sqrt();
                    let elev = edge.elevation_m * GRAVITY_BAR_PER_M;
                    best_p = best_p.max((p_src - friction - elev).max(0.0));
                }
                best_p
            };

            let opening = valve_openings
                .get(idx)
                .copied()
                .unwrap_or(1.0)
                .clamp(0.0, 1.0);
            let p_target = match node.kind {
                HydraulicNodeKind::Valve | HydraulicNodeKind::Nozzle => p_in * opening,
                HydraulicNodeKind::Pump | HydraulicNodeKind::Manifold => p_in,
            };

            let prev = self.lagged_pressure[idx];
            let tau = if p_target >= prev {
                node.check_valve_lag_s
            } else {
                node.decay_lag_s
            };
            let p_eff = if tau <= 1.0e-4 || step <= 0.0 {
                p_target.max(0.0)
            } else {
                let alpha = 1.0 - (-step / tau).exp();
                (prev + (p_target - prev) * alpha).max(0.0)
            };
            self.lagged_pressure[idx] = p_eff;
            self.raw_p_buf[idx] = p_eff;

            let flow = self.demand_buf[idx] * p_eff.max(0.0).sqrt();
            let ref_p = node.rated_pressure_bar.max(0.1);
            let ratio = (p_eff.max(0.0) / ref_p).sqrt().clamp(0.0, 1.0);
            let height = if node.kind == HydraulicNodeKind::Nozzle {
                node.max_height_m * ratio
            } else {
                0.0
            };
            if idx < out.len() {
                out[idx] = (p_eff, flow, height, ratio);
            }
        }
        let _ = n;
    }

    /// Named-map wrapper around [`Self::solve_dense`] matching `pipe_network.py::HydraulicPipeSolver.solve`.
    pub fn solve(
        &mut self,
        pump_cmds: &HashMap<String, f64>,
        valve_openings: &HashMap<String, f64>,
        dt: f64,
    ) -> HashMap<String, NozzleHydraulicState> {
        let n = self.topology.node_count();
        let mut p_vec = vec![0.0; n];
        let mut v_vec = vec![1.0; n];
        for (k, &v) in pump_cmds {
            if let Some(idx) = self.topology.index_of(k) {
                p_vec[idx] = v;
            }
        }
        for (k, &v) in valve_openings {
            if let Some(idx) = self.topology.index_of(k) {
                v_vec[idx] = v;
            }
        }
        let mut dense = vec![(0.0, 0.0, 0.0, 0.0); n];
        self.solve_dense(&p_vec, &v_vec, dt, &mut dense);
        let mut out = HashMap::with_capacity(n);
        for (idx, &(pressure_bar, flow_rate, effective_height_m, active_ratio)) in
            dense.iter().enumerate()
        {
            let nid = self.topology.nodes[idx].node_id.clone();
            out.insert(
                nid.clone(),
                NozzleHydraulicState {
                    node_id: nid,
                    pressure_bar,
                    flow_rate,
                    effective_height_m,
                    active_ratio,
                },
            );
        }
        out
    }
}
