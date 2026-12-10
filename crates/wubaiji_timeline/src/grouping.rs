//! Directional fade grouping, wings (`mirror`/`interleave`), per-group overrides,
//! sequential batches & pauses, parallel wing-span compression (R166), and R152/R162 timing.
//!
//! Matches `clip_group_wings.py`, `core/group_selection.py`, `fade_group_overrides.py`, and
//! `playback_engine.py` directional/sequential fade scheduling.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::f64::consts::{PI, TAU};

use serde::{Deserialize, Serialize};
use serde_json::Value as JsonValue;

use crate::easing::{apply_transition_strategy, transition_curve_gains, transition_curve_value};
use crate::model::{ClipDoc, LightControlMode, ProjectDocumentDoc};

/// Minimum window when only latency wing (`seq_delay_in`) is dragged (`_R152_MIN_WINDOW`).
pub const R152_MIN_WINDOW: f64 = 1.0e-4;

/// Per-clip spatial grouping coordinate scope (`domain/enums.py::SpatialScope`).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SpatialScope {
    #[default]
    Follow,
    PerShape,
    Global,
}

impl SpatialScope {
    /// Resolve `Follow` against project-wide `LightControlMode` (`Whole -> Global`, `Single -> PerShape`).
    #[must_use]
    pub const fn resolve(self, mode: LightControlMode) -> Self {
        match self {
            Self::Follow => match mode {
                LightControlMode::Whole => Self::Global,
                LightControlMode::Single => Self::PerShape,
            },
            other => other,
        }
    }
}

/// 1-based group selector spec matching `core/group_selection.py::normalize_group_spec`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct GroupSpec {
    #[serde(default = "default_range_mode")]
    pub mode: String,
    #[serde(default = "default_one")]
    pub start: isize,
    #[serde(default = "default_one")]
    pub end: isize,
    #[serde(default = "default_one")]
    pub take: isize,
    #[serde(default)]
    pub gap: isize,
}

fn default_range_mode() -> String {
    "range".to_owned()
}
const fn default_one() -> isize {
    1
}

impl Default for GroupSpec {
    fn default() -> Self {
        Self {
            mode: default_range_mode(),
            start: 1,
            end: 1,
            take: 1,
            gap: 0,
        }
    }
}

/// Single entry inside `fade_group_direction_overrides`.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct GroupOverride {
    #[serde(default)]
    pub spec: GroupSpec,
    #[serde(default = "default_ltr")]
    pub direction: String,
}

fn default_ltr() -> String {
    "ltr".to_owned()
}

/// Effective normalized fade directions for a clip after honoring `fade_direction_edge`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ResolvedDirection {
    pub fade_in: String,
    pub fade_out: String,
}

/// Canonical direction names accepted by `group_selection.DIRECTION_VALUES`.
const CANONICAL_DIRECTIONS: &[&str] = &[
    "ltr",
    "rtl",
    "ftb",
    "btf",
    "cw",
    "ccw",
    "ctr",
    "rtc",
    "alt",
    "alt_block",
    "random",
    "wave",
    "cascade",
    "rev_cascade",
    "zigzag",
];

/// Normalize legacy direction aliases matching `playback_engine.py::_CLIP_DIRECTION_ALIASES`.
#[must_use]
pub fn normalize_clip_direction(raw: &str) -> String {
    let low = raw.trim().to_ascii_lowercase();
    let mapped = match low.as_str() {
        "" | "none" | "default" => "none",
        "left_to_right" | "diag_tl_br" | "diag_bl_tr" => "ltr",
        "front_to_back" | "front-to-back" | "front_back" | "f2b" => "ftb",
        "right_to_left" | "diag_br_tl" | "diag_tr_bl" | "reverse" => "rtl",
        "back_to_front" | "back-to-front" | "back_front" | "b2f" => "btf",
        "clockwise" => "cw",
        "counterclockwise" | "anti_clockwise" | "anticlockwise" => "ccw",
        "center_out" => "ctr",
        "edge_in" => "rtc",
        other => other,
    };
    mapped.to_owned()
}

/// Resolve independent `fade_in_direction` / `fade_out_direction` with `fade_direction` fallback.
///
/// Exact parity with `playback_engine.py::_get_clip_fade_in_direction` / `_get_clip_fade_out_direction`
/// (which never clear either direction based on legacy `fade_direction_edge`).
#[must_use]
pub fn resolve_clip_directions(clip: &ClipDoc) -> ResolvedDirection {
    let legacy = normalize_clip_direction(&clip.fade.fade_direction);
    let mut in_dir = normalize_clip_direction(&clip.fade.fade_in_direction);
    if in_dir == "none" && legacy != "none" {
        in_dir.clone_from(&legacy);
    }
    let mut out_dir = normalize_clip_direction(&clip.fade.fade_out_direction);
    if out_dir == "none" {
        if legacy != "none" {
            out_dir = legacy;
        } else {
            out_dir.clone_from(&in_dir);
        }
    }
    ResolvedDirection {
        fade_in: in_dir,
        fade_out: out_dir,
    }
}

/// Expand a `GroupSpec` into a sorted set of **1-based** group numbers in `1..=total_groups`.
///
/// Exact parity with `core/group_selection.py::group_indices_for_spec`.
#[must_use]
pub fn group_indices_for_spec(spec: &GroupSpec, total_groups: usize) -> BTreeSet<usize> {
    let mut out = BTreeSet::new();
    if total_groups == 0 {
        return out;
    }
    let mode = spec.mode.trim().to_ascii_lowercase();
    let start = spec.start.max(1) as usize;
    let end = spec.end.max(1) as usize;
    let take = spec.take.max(1) as usize;
    let gap = spec.gap.max(0) as usize;

    match mode.as_str() {
        "odd" => {
            for g in (1..=total_groups).step_by(2) {
                out.insert(g);
            }
        }
        "even" => {
            for g in (2..=total_groups).step_by(2) {
                out.insert(g);
            }
        }
        "stride" => {
            let mut i = start - 1;
            while i < total_groups {
                let hi = (i + take).min(total_groups);
                for idx in i..hi {
                    out.insert(idx + 1);
                }
                i = i.saturating_add(take).saturating_add(gap);
            }
        }
        _ => {
            if end >= start {
                let lo = start.max(1);
                let hi = end.min(total_groups);
                for g in lo..=hi {
                    out.insert(g);
                }
            }
        }
    }
    out
}

/// Resolve `fade_group_direction_overrides` into `{0-based group_idx -> canonical direction}`
/// (later overrides win on conflict, matching `fade_group_overrides.py::overrides_map_for_clip`).
#[must_use]
pub fn overrides_map_for_clip(
    overrides: &[GroupOverride],
    total_groups: usize,
) -> HashMap<usize, String> {
    let mut out = HashMap::new();
    if overrides.is_empty() || total_groups == 0 {
        return out;
    }
    for ov in overrides {
        let dir = normalize_clip_direction(&ov.direction);
        let canonical = if CANONICAL_DIRECTIONS.contains(&dir.as_str()) {
            dir
        } else {
            "ltr".to_owned()
        };
        for g1 in group_indices_for_spec(&ov.spec, total_groups) {
            out.insert(g1 - 1, canonical.clone());
        }
    }
    out
}

/// Split `order` into contiguous wings or round-robin interleaved wings (`clip_group_wings.py`).
#[must_use]
pub fn group_members<T: Copy>(order: &[T], count: usize, group: usize, interleave: bool) -> Vec<T> {
    let gcount = count.max(1);
    if group >= gcount || order.is_empty() {
        return Vec::new();
    }
    if interleave {
        order.iter().skip(group).step_by(gcount).copied().collect()
    } else {
        let width = order.len().div_ceil(gcount);
        let start = group.saturating_mul(width);
        if start >= order.len() {
            Vec::new()
        } else {
            let end = (start + width).min(order.len());
            order[start..end].to_vec()
        }
    }
}

/// Reflect odd wings (`group % 2 == 1`) about their own midpoint, preserving global bounds.
#[must_use]
pub fn mirror_positions(positions: &[f32], group: usize, enabled: bool) -> Vec<f32> {
    if !enabled || group % 2 == 0 || positions.len() < 2 {
        return positions.to_vec();
    }
    let min_v = positions.iter().copied().fold(f32::INFINITY, f32::min);
    let max_v = positions.iter().copied().fold(f32::NEG_INFINITY, f32::max);
    let sum = min_v + max_v;
    positions.iter().map(|&v| sum - v).collect()
}

/// Compute normalized `[0.0, 1.0]` directional positions for `k` ordered elements
/// matching `PlaybackEngine._compute_direction_positions`.
#[must_use]
pub fn compute_direction_positions(direction: &str, k: usize) -> Vec<f32> {
    if k == 0 {
        return Vec::new();
    }
    if k == 1 {
        return vec![0.5];
    }
    let dir = normalize_clip_direction(direction);
    let denom = (k - 1) as f64;
    let lin: Vec<f32> = (0..k).map(|i| ((i as f64) / denom) as f32).collect();

    match dir.as_str() {
        "rtl" | "btf" => lin.into_iter().map(|v| 1.0 - v).collect(),
        "ctr" => lin.into_iter().map(|v| (v - 0.5).abs() * 2.0).collect(),
        "rtc" => lin
            .into_iter()
            .map(|v| 1.0 - (v - 0.5).abs() * 2.0)
            .collect(),
        "alt" => (0..k).map(|i| (i % 2) as f32).collect(),
        "alt_block" => {
            let blk = (k / 4).max(1);
            (0..k).map(|i| ((i / blk) % 2) as f32).collect()
        }
        "random" => {
            // Deterministic Fisher-Yates seeded strictly from `k * 42 + 7` via splitmix64.
            let mut order: Vec<usize> = (0..k).collect();
            let mut state = (k as u64).wrapping_mul(42).wrapping_add(7);
            for i in (1..k).rev() {
                state = state.wrapping_add(0x9E37_79B9_7F4A_7C15);
                let mut z = state;
                z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
                z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
                z ^= z >> 31;
                let j = (z as usize) % (i + 1);
                order.swap(i, j);
            }
            order
                .into_iter()
                .map(|v| (v as f32) / ((k - 1) as f32))
                .collect()
        }
        "wave" => lin
            .into_iter()
            .map(|v| (((f64::from(v) * 2.0 * PI - PI * 0.5).sin() + 1.0) * 0.5) as f32)
            .collect(),
        "cascade" => lin.into_iter().map(|v| v * v).collect(),
        "rev_cascade" => lin
            .into_iter()
            .map(|v| {
                let inv = 1.0 - v;
                1.0 - inv * inv
            })
            .collect(),
        "zigzag" => {
            let quarter = if k >= 4 { k / 4 } else { 1 };
            let q_den = quarter.saturating_sub(1).max(1) as f32;
            let mut zz = Vec::with_capacity(k);
            for i in 0..k {
                let seg = i / quarter;
                let lp = ((i % quarter) as f32) / q_den;
                zz.push(if seg % 2 == 0 { lp } else { 1.0 - lp });
            }
            let mn = zz.iter().copied().fold(f32::INFINITY, f32::min);
            let mx = zz.iter().copied().fold(f32::NEG_INFINITY, f32::max);
            if mx > mn {
                zz.into_iter().map(|v| (v - mn) / (mx - mn)).collect()
            } else {
                vec![0.0; k]
            }
        }
        _ => lin,
    }
}

/// Compute normalized directional positions from 2D `(x, y)` coordinates when geometry is available.
#[must_use]
pub fn compute_spatial_positions(direction: &str, coords: &[[f64; 2]]) -> Vec<f32> {
    let k = coords.len();
    if k == 0 {
        return Vec::new();
    }
    if k == 1 {
        return vec![0.5];
    }
    let dir = normalize_clip_direction(direction);
    let normalize_f64 = |vals: &[f64]| -> Vec<f32> {
        let mn = vals.iter().copied().fold(f64::INFINITY, f64::min);
        let mx = vals.iter().copied().fold(f64::NEG_INFINITY, f64::max);
        let span = mx - mn;
        if span <= 1.0e-9 {
            return compute_direction_positions(&dir, k);
        }
        vals.iter().map(|&v| ((v - mn) / span) as f32).collect()
    };

    match dir.as_str() {
        "ltr" => {
            let xs: Vec<f64> = coords.iter().map(|c| c[0]).collect();
            normalize_f64(&xs)
        }
        "rtl" => {
            let xs: Vec<f64> = coords.iter().map(|c| -c[0]).collect();
            normalize_f64(&xs)
        }
        "ftb" => {
            let ys: Vec<f64> = coords.iter().map(|c| c[1]).collect();
            normalize_f64(&ys)
        }
        "btf" => {
            let ys: Vec<f64> = coords.iter().map(|c| -c[1]).collect();
            normalize_f64(&ys)
        }
        "ctr" | "rtc" => {
            let cx = coords.iter().map(|c| c[0]).sum::<f64>() / (k as f64);
            let cy = coords.iter().map(|c| c[1]).sum::<f64>() / (k as f64);
            let dists: Vec<f64> = coords
                .iter()
                .map(|c| (c[0] - cx).hypot(c[1] - cy))
                .collect();
            let norm = normalize_f64(&dists);
            if dir == "rtc" {
                norm.into_iter().map(|v| 1.0 - v).collect()
            } else {
                norm
            }
        }
        "cw" | "ccw" => {
            let cx = coords.iter().map(|c| c[0]).sum::<f64>() / (k as f64);
            let cy = coords.iter().map(|c| c[1]).sum::<f64>() / (k as f64);
            let angles: Vec<f64> = coords
                .iter()
                .map(|c| {
                    let mut a = (c[1] - cy).atan2(c[0] - cx);
                    if a < 0.0 {
                        a += 2.0 * PI;
                    }
                    if dir == "ccw" { 2.0 * PI - a } else { a }
                })
                .collect();
            normalize_f64(&angles)
        }
        _ => compute_direction_positions(&dir, k),
    }
}

/// Non-destructive parallel wing compression matching `playback_engine.py::_parallel_wing_fit` (R166).
///
/// When `delay + fade > duration_eff`, scales both proportionally so the sweep finishes within the
/// clip lifetime without mutating the clip configuration.
#[must_use]
pub fn parallel_wing_fit(duration_eff: f64, delay: f64, fade: f64) -> (f64, f64) {
    let dur = duration_eff.max(0.0);
    let d = delay.max(0.0);
    let f = fade.max(0.0);
    let total = d + f;
    if dur <= 1.0e-4 || total <= dur + 1.0e-6 {
        return (d, f);
    }
    let ratio = dur / total.max(1.0e-9);
    (d * ratio, f * ratio)
}

/// R162 two-level sequential latency start offsets across batches and within each group.
///
/// Exact parity with `playback_engine.py::_seq_latency_start`.
#[must_use]
pub fn seq_latency_start(
    group_idx: &[usize],
    group_pos: &[f32],
    group_sizes: &[f32],
    batch_count: usize,
    latency: f64,
) -> Vec<f64> {
    let k = group_idx.len().min(group_pos.len()).min(group_sizes.len());
    if latency <= 1.0e-9 || k == 0 {
        return vec![0.0; k];
    }
    let bc = batch_count.max(1);
    let gmax = group_sizes[..k].iter().copied().fold(1.0f32, f32::max) as f64;
    let nb = group_idx[..k].iter().map(|&gi| gi / bc).max().unwrap_or(0) + 1;
    let mut ranks = Vec::with_capacity(k);
    let mut rmax = 0.0f64;
    for i in 0..k {
        let batch_idx = group_idx[i] % bc;
        let group_ord = group_idx[i] / bc;
        let gs = f64::from(group_sizes[i]);
        let gp = f64::from(group_pos[i]);
        let rank_in = if gs > 1.0 {
            gp * (gs - 1.0).max(1.0)
        } else {
            0.0
        };
        let rank = ((batch_idx * nb + group_ord) as f64) * gmax + rank_in;
        rmax = rmax.max(rank);
        ranks.push(rank);
    }
    if rmax <= 1.0e-9 {
        return vec![0.0; k];
    }
    ranks.into_iter().map(|r| latency * r / rmax).collect()
}

/// Resolved sequential/parallel grouping timing parameters for a clip.
#[derive(Debug, Clone)]
pub struct GroupTimingPlan {
    pub sequential_enabled: bool,
    pub groups: usize,
    pub batch_count: usize,
    pub pauses: Vec<f64>,
    pub single: f64,
    pub step: Option<f64>,
    pub total_span: f64,
}

/// Normalize `fade_group_pauses` to exactly `count` entries using `fallback` for missing items.
#[must_use]
pub fn normalize_group_pauses(raw: &[f64], count: usize, fallback: f64) -> Vec<f64> {
    let fb = fallback.max(0.0);
    (0..count)
        .map(|i| {
            raw.get(i)
                .copied()
                .filter(|v| v.is_finite())
                .map_or(fb, |v| v.max(0.0))
        })
        .collect()
}

/// Compute batch start offsets matching `PlaybackEngine._clip_sequential_offsets`.
#[must_use]
pub fn sequential_batch_offsets(step: f64, pauses: &[f64], batch_count: usize) -> Vec<f64> {
    let bc = batch_count.max(1);
    let st = step.max(0.0);
    let mut offsets = Vec::with_capacity(bc);
    let mut cursor = 0.0;
    for b in 0..bc {
        offsets.push(cursor);
        cursor += st;
        if b + 1 < bc {
            cursor += pauses.get(b).copied().unwrap_or(0.0).max(0.0);
        }
    }
    offsets
}

/// Compute authoritative R152/R159 group timing plan matching `PlaybackEngine._clip_sequential_timing_detail`.
#[must_use]
pub fn build_group_timing_plan(clip: &ClipDoc) -> GroupTimingPlan {
    let groups = clip.sequential.fade_groups.max(1);
    let batch_count = if clip.sequential.fade_group_sequence_batches == 0 {
        groups
    } else {
        clip.sequential.fade_group_sequence_batches.clamp(1, groups)
    };
    let mut pauses = normalize_group_pauses(
        &clip.sequential.fade_group_pauses,
        batch_count.saturating_sub(1),
        clip.sequential.fade_group_pause,
    );
    let stored_single = clip.sequential.fade_group_single_duration.max(0.0);
    let seq_in = clip.sequential.seq_delay_in.max(0.0);
    let fade_in = clip.fade.fade_in.max(0.0);
    let dirs = resolve_clip_directions(clip);
    let dir_set = dirs.fade_in != "none";
    let mode = clip
        .sequential
        .fade_group_sequence_mode
        .trim()
        .to_ascii_lowercase();
    let wing_set = stored_single > 1.0e-4
        || seq_in > 1.0e-4
        || (mode == "sequential" && fade_in > 1.0e-4 && dir_set);
    let enabled = mode == "sequential" && groups > 1 && wing_set;

    let mut single = stored_single;
    let mut step = None;

    if enabled {
        let transitional = if dir_set { fade_in } else { 0.0 };
        let wing_total = if seq_in + transitional > 1.0e-4 {
            seq_in + transitional
        } else {
            seq_in
        };
        if wing_total > 1.0e-4 {
            let mut window = if transitional > 1.0e-4 {
                transitional
            } else {
                R152_MIN_WINDOW
            };
            let pause_total: f64 = pauses.iter().copied().sum();
            let mut st = if batch_count > 1 {
                (seq_in - pause_total).max(0.0) / ((batch_count - 1) as f64)
            } else {
                0.0
            };
            let total = if batch_count > 1 {
                st * ((batch_count - 1) as f64) + pause_total + window
            } else {
                window
            };
            let dur = clip.timing.duration.max(0.0);
            if dur > 1.0e-4 && total > dur + 1.0e-6 {
                let scale = dur / total.max(1.0e-9);
                window = (window * scale).max(R152_MIN_WINDOW);
                st = (st * scale).max(0.0);
                for p in &mut pauses {
                    *p = (*p * scale).max(0.0);
                }
            }
            single = window;
            step = Some(st);
        } else {
            let dur = clip.timing.duration.max(0.0);
            let pause_total: f64 = pauses.iter().copied().sum();
            let stored_span = (single * (batch_count as f64) + pause_total).max(0.0);
            if dur > 1.0e-4 && stored_span > 1.0e-6 && (stored_span - dur).abs() > 1.0e-6 {
                let scale = dur / stored_span;
                single = (single * scale).max(0.001);
                for p in &mut pauses {
                    *p = (*p * scale).max(0.0);
                }
            }
        }
    }

    let eff_step = step.unwrap_or(single);
    let pause_sum: f64 = pauses.iter().copied().sum();
    let total_span = if enabled {
        (eff_step * (batch_count.saturating_sub(1) as f64) + single + pause_sum).max(0.0)
    } else {
        0.0
    };

    GroupTimingPlan {
        sequential_enabled: enabled,
        groups,
        batch_count,
        pauses,
        single,
        step,
        total_span,
    }
}

/// Group assignment `(group_idx, group_pos, group_size)` per fixture/channel element.
#[derive(Debug, Clone)]
pub struct GroupAssignment {
    pub group_idx: Vec<usize>,
    pub group_pos: Vec<f32>,
    pub group_size: Vec<f32>,
    pub group_count: usize,
}

fn compute_spatial_positions_in_scope(
    direction: &str,
    member_indices: &[usize],
    scope_coords: &[[f64; 2]],
) -> Vec<f32> {
    let mlen = member_indices.len();
    if mlen == 0 {
        return Vec::new();
    }
    if mlen == 1 {
        return vec![0.5];
    }
    let dir = normalize_clip_direction(direction);
    let scope = if scope_coords.is_empty() {
        return compute_direction_positions(&dir, mlen);
    } else {
        scope_coords
    };

    let min_x = scope.iter().map(|c| c[0]).fold(f64::INFINITY, f64::min);
    let max_x = scope.iter().map(|c| c[0]).fold(f64::NEG_INFINITY, f64::max);
    let min_y = scope.iter().map(|c| c[1]).fold(f64::INFINITY, f64::min);
    let max_y = scope.iter().map(|c| c[1]).fold(f64::NEG_INFINITY, f64::max);
    let span_x = max_x - min_x;
    let span_y = max_y - min_y;

    let rank_to_unit = |rank_vals: &[f64], tie_axis: Option<usize>| -> Vec<f32> {
        let mut ord: Vec<usize> = (0..mlen).collect();
        ord.sort_by(|&a, &b| {
            rank_vals[a]
                .total_cmp(&rank_vals[b])
                .then_with(|| match tie_axis {
                    Some(ax) => {
                        scope[member_indices[a]][ax].total_cmp(&scope[member_indices[b]][ax])
                    }
                    None => std::cmp::Ordering::Equal,
                })
                .then_with(|| a.cmp(&b))
        });
        let denom = (mlen.saturating_sub(1)).max(1) as f32;
        let mut out = vec![0.0f32; mlen];
        for (rank, idx) in ord.into_iter().enumerate() {
            out[idx] = (rank as f32) / denom;
        }
        out
    };

    match dir.as_str() {
        "ltr" | "rtl" | "ftb" | "btf" => {
            let use_y = matches!(dir.as_str(), "ftb" | "btf");
            let primary_span = if use_y { span_y } else { span_x };
            let fallback_span = if use_y { span_x } else { span_y };
            let (axis_idx, lo, span) = if primary_span > 1.0e-6 {
                if use_y {
                    (1usize, min_y, primary_span)
                } else {
                    (0usize, min_x, primary_span)
                }
            } else if fallback_span > 1.0e-6 {
                if use_y {
                    (0usize, min_x, fallback_span)
                } else {
                    (1usize, min_y, fallback_span)
                }
            } else {
                let ax = usize::from(use_y);
                let vals = vec![0.5; mlen];
                return rank_to_unit(&vals, Some(if ax == 1 { 0 } else { 1 }));
            };
            let mut rank_vals: Vec<f64> = member_indices
                .iter()
                .map(|&idx| (scope[idx][axis_idx] - lo) / span)
                .collect();
            if matches!(dir.as_str(), "rtl" | "btf") {
                for v in &mut rank_vals {
                    *v = 1.0 - *v;
                }
            }
            let tie_ax = if axis_idx == 1 { 0 } else { 1 };
            rank_to_unit(&rank_vals, Some(tie_ax))
        }
        "ctr" | "rtc" => {
            let use_x = span_x >= span_y;
            let (axis_idx, lo, hi, span) = if use_x {
                (0usize, min_x, max_x, span_x)
            } else {
                (1usize, min_y, max_y, span_y)
            };
            if span <= 1.0e-6 {
                return vec![0.5; mlen];
            }
            let center = (lo + hi) * 0.5;
            let max_dist = scope
                .iter()
                .map(|c| (c[axis_idx] - center).abs())
                .fold(0.0f64, f64::max);
            if max_dist <= 1.0e-6 {
                return vec![0.5; mlen];
            }
            let rank_vals: Vec<f64> = member_indices
                .iter()
                .map(|&idx| {
                    let dist = (scope[idx][axis_idx] - center).abs() / max_dist;
                    if dir == "ctr" { dist } else { 1.0 - dist }
                })
                .collect();
            rank_to_unit(&rank_vals, None)
        }
        "cw" | "ccw" => {
            let cx = scope.iter().map(|c| c[0]).sum::<f64>() / (scope.len() as f64);
            let cy = scope.iter().map(|c| c[1]).sum::<f64>() / (scope.len() as f64);
            let tau = 2.0 * PI;
            let raw_angles: Vec<f64> = member_indices
                .iter()
                .map(|&idx| {
                    (scope[idx][1] - cy)
                        .atan2(scope[idx][0] - cx)
                        .rem_euclid(tau)
                })
                .collect();
            let start_theta = raw_angles[0];
            let deltas: Vec<f64> = raw_angles
                .iter()
                .map(|&theta| {
                    if dir == "cw" {
                        (theta - start_theta).rem_euclid(tau)
                    } else {
                        (start_theta - theta).rem_euclid(tau)
                    }
                })
                .collect();
            let radii: Vec<f64> = member_indices
                .iter()
                .map(|&idx| (scope[idx][0] - cx).hypot(scope[idx][1] - cy))
                .collect();
            // Exact legacy `playback_engine.py:7685`: lexsort by `(deltas, -radii, idx)`.
            let mut ord: Vec<usize> = (0..mlen).collect();
            ord.sort_by(|&a, &b| {
                deltas[a]
                    .total_cmp(&deltas[b])
                    .then_with(|| radii[b].total_cmp(&radii[a]))
                    .then_with(|| a.cmp(&b))
            });
            let denom = (mlen - 1).max(1) as f32;
            let mut out = vec![0.0f32; mlen];
            for (rank, idx) in ord.into_iter().enumerate() {
                out[idx] = (rank as f32) / denom;
            }
            out
        }
        _ => compute_direction_positions(&dir, mlen),
    }
}

/// Assign `k` elements into `groups` wings honoring `mirror`, `interleave`, optional spatial
/// coordinates, and per-group direction overrides.
#[must_use]
pub fn assign_element_groups(
    clip: &ClipDoc,
    direction: &str,
    k: usize,
    coords: Option<&[[f64; 2]]>,
) -> GroupAssignment {
    if k == 0 {
        return GroupAssignment {
            group_idx: Vec::new(),
            group_pos: Vec::new(),
            group_size: Vec::new(),
            group_count: 1,
        };
    }
    let count = clip.sequential.fade_groups.max(1).min(k);
    let mirror = clip.sequential.fade_group_mirror;
    let interleave = clip.sequential.fade_group_interleave;

    let all_idx: Vec<usize> = (0..k).collect();
    let base_pos = match coords {
        Some(pts) if pts.len() == k => compute_spatial_positions_in_scope(direction, &all_idx, pts),
        _ => compute_direction_positions(direction, k),
    };

    // Primary order sorted by base direction position (stable preserves fixture index).
    let mut order: Vec<usize> = (0..k).collect();
    if !clip.sequential.fade_group_skip_base_order {
        order.sort_by(|&a, &b| {
            base_pos[a]
                .partial_cmp(&base_pos[b])
                .unwrap_or(std::cmp::Ordering::Equal)
                .then_with(|| a.cmp(&b))
        });
    }

    let overrides = overrides_map_for_clip(&clip.sequential.fade_group_direction_overrides, count);

    let mut group_idx = vec![0usize; k];
    let mut group_pos = vec![0.0f32; k];
    let mut group_size = vec![1.0f32; k];

    for g in 0..count {
        let members = group_members(&order, count, g, interleave);
        let mlen = members.len();
        if mlen == 0 {
            continue;
        }
        let g_dir = overrides.get(&g).map(String::as_str).unwrap_or(direction);

        let local_pos: Vec<f32> = if let Some(pts) = coords.filter(|c| c.len() == k) {
            let raw = compute_spatial_positions_in_scope(g_dir, &members, pts);
            mirror_positions(&raw, g, mirror)
        } else {
            let raw = if overrides.contains_key(&g) {
                compute_direction_positions(g_dir, mlen)
            } else {
                let mut seq = members.clone();
                seq.sort_by(|&a, &b| {
                    base_pos[a]
                        .partial_cmp(&base_pos[b])
                        .unwrap_or(std::cmp::Ordering::Equal)
                });
                let denom = (mlen.saturating_sub(1)).max(1) as f32;
                let mut phases = vec![0.0f32; mlen];
                for (rank, &elem) in seq.iter().enumerate() {
                    if let Some(pos_in_members) = members.iter().position(|&m| m == elem) {
                        phases[pos_in_members] = (rank as f32) / denom;
                    }
                }
                phases
            };
            mirror_positions(&raw, g, mirror)
        };

        for (slot, &elem) in members.iter().enumerate() {
            group_idx[elem] = g;
            group_pos[elem] = local_pos[slot];
            group_size[elem] = mlen as f32;
        }
    }

    GroupAssignment {
        group_idx,
        group_pos,
        group_size,
        group_count: count,
    }
}

/// Evaluate per-element fade gains across both fade-in and fade-out windows for a clip
/// (`fade_in_scale` / `fade_out_scale` support per-channel-type ratios).
#[allow(clippy::too_many_arguments)]
#[must_use]
pub fn evaluate_element_group_gains(
    clip: &ClipDoc,
    plan: &GroupTimingPlan,
    in_assign: &GroupAssignment,
    out_assign: &GroupAssignment,
    local_t: f64,
    fade_in_scale: f64,
    fade_out_scale: f64,
    ease_lut: Option<&[f32; 256]>,
) -> Vec<f32> {
    evaluate_element_group_gains_opts(
        clip,
        plan,
        in_assign,
        out_assign,
        local_t,
        fade_in_scale,
        fade_out_scale,
        ease_lut,
        false,
    )
}

/// Evaluate per-element fade gains with optional R158 `no_delay_stagger` mode for motor channels.
#[allow(clippy::too_many_arguments)]
#[must_use]
pub fn evaluate_element_group_gains_opts(
    clip: &ClipDoc,
    plan: &GroupTimingPlan,
    in_assign: &GroupAssignment,
    out_assign: &GroupAssignment,
    local_t: f64,
    fade_in_scale: f64,
    fade_out_scale: f64,
    ease_lut: Option<&[f32; 256]>,
    no_delay_stagger: bool,
) -> Vec<f32> {
    let k = in_assign.group_idx.len();
    if k == 0 {
        return Vec::new();
    }
    let dur = clip.timing.duration.max(0.0);
    if dur <= 0.0 {
        return vec![1.0f32; k];
    }
    let dirs = resolve_clip_directions(clip);
    let fade_in_raw = clip.fade.fade_in.max(0.0).min(dur);
    let fade_out_raw = clip.fade.fade_out.max(0.0).min(dur);
    let eff_fade_in = (fade_in_raw * fade_in_scale.max(0.0)).max(0.0);
    let eff_fade_out = (fade_out_raw * fade_out_scale.max(0.0)).max(0.0);
    let seq_delay_in_raw = clip.sequential.seq_delay_in.max(0.0).min(dur);
    let seq_delay_out_raw = clip.sequential.seq_delay_out.max(0.0).min(dur);
    let seq_delay_in = if no_delay_stagger && !plan.sequential_enabled {
        0.0
    } else {
        seq_delay_in_raw
    };
    let seq_delay_out = if no_delay_stagger && !plan.sequential_enabled {
        0.0
    } else {
        seq_delay_out_raw
    };
    let trans_enabled = !clip.post.transitions_optimized.trim().is_empty();

    let curve_in = if clip.fade.transition_curve_in.trim().is_empty() {
        clip.fade.transition_curve.as_str()
    } else {
        clip.fade.transition_curve_in.as_str()
    };
    let curve_out = if clip.fade.transition_curve_out.trim().is_empty() {
        clip.fade.transition_curve.as_str()
    } else {
        clip.fade.transition_curve_out.as_str()
    };
    let strat_in = if clip.fade.transition_strategy_in.trim().is_empty() {
        clip.fade.transition_strategy.as_str()
    } else {
        clip.fade.transition_strategy_in.as_str()
    };
    let strat_out = if clip.fade.transition_strategy_out.trim().is_empty() {
        clip.fade.transition_strategy.as_str()
    } else {
        clip.fade.transition_strategy_out.as_str()
    };

    // Exact legacy `playback_engine.py:9082-9101` window checks (based on unscaled fade_in/out).
    let is_fading_in = dirs.fade_in != "none"
        && ((fade_in_raw > 1.0e-4 && local_t < fade_in_raw)
            || (seq_delay_in_raw > 1.0e-4 && local_t < seq_delay_in_raw + fade_in_raw)
            || (plan.sequential_enabled && local_t < plan.total_span.max(1.0e-4)));
    let is_fading_out = dirs.fade_out != "none"
        && ((fade_out_raw > 1.0e-4 && local_t > dur - fade_out_raw)
            || (seq_delay_out_raw > 1.0e-4 && local_t > dur - (seq_delay_out_raw + fade_out_raw)));

    if !is_fading_in && !is_fading_out {
        let g = scalar_clip_fade_gain_dir(clip, local_t, true, true) as f32;
        return vec![g; k];
    }

    let mut gains = vec![1.0f32; k];

    if plan.sequential_enabled {
        // Exact legacy `playback_engine.py::_compute_sequential_fixture_gains` (8529-8593).
        let (st, per_group) = if let Some(plan_step) = plan.step {
            let eff_st = if no_delay_stagger { 0.0 } else { plan_step };
            (eff_st, plan.single.max(1.0e-6))
        } else {
            let pg = plan.single.max(1.0e-6);
            (pg, pg)
        };
        let pauses_eff = &plan.pauses;
        let offsets = sequential_batch_offsets(st, pauses_eff, plan.batch_count);
        let in_covered = is_fading_in;
        let out_covered = is_fading_out && (fade_out_raw > 1.0e-4 || seq_delay_out_raw > 1.0e-4);
        let global_gain =
            scalar_clip_fade_gain_dir(clip, local_t, !in_covered, !out_covered) as f32;

        if is_fading_in {
            let win = (per_group * fade_in_scale.max(0.0)).max(1.0e-6);
            let t_starts: Vec<f64> = if st > 1.0e-9 {
                let latency = offsets
                    .last()
                    .copied()
                    .unwrap_or(st * (plan.batch_count.saturating_sub(1) as f64));
                seq_latency_start(
                    &in_assign.group_idx,
                    &in_assign.group_pos,
                    &in_assign.group_size,
                    plan.batch_count,
                    latency,
                )
            } else {
                in_assign
                    .group_idx
                    .iter()
                    .map(|&gi| offsets[gi % plan.batch_count])
                    .collect()
            };
            let tt: Vec<f32> = (0..k)
                .map(|i| (((local_t - t_starts[i]) / win.max(1.0e-6)).clamp(0.0, 1.0)) as f32)
                .collect();
            let shaped =
                transition_curve_gains(curve_in, &tt, trans_enabled, strat_in, true, ease_lut);
            for i in 0..k {
                let g = if local_t < t_starts[i] {
                    0.0
                } else if local_t >= t_starts[i] + win {
                    1.0
                } else {
                    shaped[i]
                };
                gains[i] = gains[i].min(g);
            }
        }

        if out_covered {
            let out_target = if seq_delay_out_raw > 1.0e-4 {
                seq_delay_out_raw
            } else {
                fade_out_raw
            };
            let pause_sum: f64 = pauses_eff.iter().copied().sum();
            let out_span =
                (st * (plan.batch_count.saturating_sub(1) as f64) + per_group + pause_sum)
                    .max(1.0e-6);
            let out_scale = (out_target / out_span).max(1.0e-6);
            let out_per_group = (per_group * out_scale).max(1.0e-6);
            let mut t_starts = Vec::with_capacity(k);
            let mut wins = Vec::with_capacity(k);
            for i in 0..k {
                let bi = out_assign.group_idx[i] % plan.batch_count;
                let w = ((out_per_group * fade_out_scale.max(0.0))
                    / f64::from(out_assign.group_size[i]).max(1.0))
                .max(1.0e-6);
                let rel_s = offsets[bi] * out_scale
                    + f64::from(out_assign.group_pos[i]) * (out_per_group - w).max(0.0);
                t_starts.push((dur - out_target) + rel_s);
                wins.push(w);
            }
            let tt: Vec<f32> = (0..k)
                .map(|i| {
                    (((t_starts[i] + wins[i] - local_t) / wins[i].max(1.0e-6)).clamp(0.0, 1.0))
                        as f32
                })
                .collect();
            let shaped =
                transition_curve_gains(curve_out, &tt, trans_enabled, strat_out, false, ease_lut);
            for i in 0..k {
                let g = if local_t >= t_starts[i] + wins[i] {
                    0.0
                } else if local_t < t_starts[i] {
                    1.0
                } else {
                    shaped[i]
                };
                gains[i] = gains[i].min(g);
            }
        }

        if (global_gain - 1.0).abs() > 1.0e-7 {
            for g in &mut gains {
                *g *= global_gain;
            }
        }
        return gains;
    }

    // Parallel fixture gains (`playback_engine.py::_compute_parallel_fixture_gains` 8595-8628).
    if is_fading_in && (eff_fade_in > 1.0e-4 || seq_delay_in > 1.0e-4) {
        let (t_starts, wins): (Vec<f64>, Vec<f64>) = if seq_delay_in > 1.0e-4 {
            let (fit_delay, fit_fade) = parallel_wing_fit(dur, seq_delay_in, eff_fade_in);
            let win = fit_fade.max(1.0e-6);
            let starts = in_assign
                .group_pos
                .iter()
                .map(|&p| f64::from(p) * fit_delay)
                .collect();
            (starts, vec![win; k])
        } else {
            let mut starts = Vec::with_capacity(k);
            let mut ws = Vec::with_capacity(k);
            for i in 0..k {
                let w = eff_fade_in / f64::from(in_assign.group_size[i]).max(1.0);
                let s = f64::from(in_assign.group_pos[i]) * (eff_fade_in - w).max(0.0);
                starts.push(s);
                ws.push(w);
            }
            (starts, ws)
        };
        let tt: Vec<f32> = (0..k)
            .map(|i| (((local_t - t_starts[i]) / wins[i].max(1.0e-6)).clamp(0.0, 1.0)) as f32)
            .collect();
        let shaped = transition_curve_gains(curve_in, &tt, trans_enabled, strat_in, true, ease_lut);
        for i in 0..k {
            let g = if local_t < t_starts[i] {
                0.0
            } else if local_t >= t_starts[i] + wins[i] {
                1.0
            } else {
                shaped[i]
            };
            gains[i] = gains[i].min(g);
        }
    }

    if is_fading_out && (eff_fade_out > 1.0e-4 || seq_delay_out > 1.0e-4) {
        let (t_starts, wins): (Vec<f64>, Vec<f64>) = if seq_delay_out > 1.0e-4 {
            let (fit_delay, fit_fade) = parallel_wing_fit(dur, seq_delay_out, eff_fade_out);
            let region = fit_delay + fit_fade;
            let win = fit_fade.max(1.0e-6);
            let starts = out_assign
                .group_pos
                .iter()
                .map(|&p| (dur - region) + f64::from(p) * fit_delay)
                .collect();
            (starts, vec![win; k])
        } else {
            let mut starts = Vec::with_capacity(k);
            let mut ws = Vec::with_capacity(k);
            for i in 0..k {
                let w = eff_fade_out / f64::from(out_assign.group_size[i]).max(1.0);
                let s = (dur - eff_fade_out)
                    + f64::from(out_assign.group_pos[i]) * (eff_fade_out - w).max(0.0);
                starts.push(s);
                ws.push(w);
            }
            (starts, ws)
        };
        let tt: Vec<f32> = (0..k)
            .map(|i| {
                (((t_starts[i] + wins[i] - local_t) / wins[i].max(1.0e-6)).clamp(0.0, 1.0)) as f32
            })
            .collect();
        let shaped =
            transition_curve_gains(curve_out, &tt, trans_enabled, strat_out, false, ease_lut);
        for i in 0..k {
            let g = if local_t >= t_starts[i] + wins[i] {
                0.0
            } else if local_t < t_starts[i] {
                1.0
            } else {
                shaped[i]
            };
            gains[i] = gains[i].min(g);
        }
    }

    gains
}

/// Scalar clip fade envelope supporting selective in/out evaluation (`_sequential_global_gain`).
#[must_use]
pub fn scalar_clip_fade_gain_dir(
    clip: &ClipDoc,
    local_t: f64,
    include_in: bool,
    include_out: bool,
) -> f64 {
    let dur = clip.timing.duration.max(0.0);
    if dur <= 0.0 || (!include_in && !include_out) {
        return 1.0;
    }
    let fi = clip.fade.fade_in.max(0.0).min(dur);
    let fo = clip.fade.fade_out.max(0.0).min(dur);
    let enabled = !clip.post.transitions_optimized.trim().is_empty();

    let eval_edge = |progress: f64, is_in: bool| -> f64 {
        let p = progress.clamp(0.0, 1.0);
        if !enabled {
            return p * p * (3.0 - 2.0 * p);
        }
        let curve = if is_in {
            if clip.fade.transition_curve_in.trim().is_empty() {
                clip.fade.transition_curve.as_str()
            } else {
                clip.fade.transition_curve_in.as_str()
            }
        } else if clip.fade.transition_curve_out.trim().is_empty() {
            clip.fade.transition_curve.as_str()
        } else {
            clip.fade.transition_curve_out.as_str()
        };
        let strategy = if is_in {
            if clip.fade.transition_strategy_in.trim().is_empty() {
                clip.fade.transition_strategy.as_str()
            } else {
                clip.fade.transition_strategy_in.as_str()
            }
        } else if clip.fade.transition_strategy_out.trim().is_empty() {
            clip.fade.transition_strategy.as_str()
        } else {
            clip.fade.transition_strategy_out.as_str()
        };
        let g = transition_curve_value(curve, p);
        apply_transition_strategy(g, p, strategy, is_in)
    };

    let mut gain = 1.0f64;
    if include_in && fi > 1.0e-6 && local_t < fi {
        gain = gain.min(eval_edge(local_t / fi, true));
    }
    if include_out && fo > 1.0e-6 && local_t > dur - fo {
        gain = gain.min(eval_edge((dur - local_t) / fo, false));
    }
    gain
}

// ---------------------------------------------------------------------------
// Exact TopView Spatial Geometry, Circle Fitting, Hidden Coordinate Layer,
// and Shape-Aware Grouping (`playback_engine.py:7170-8528`).
// ---------------------------------------------------------------------------

/// Extract the trailing natural integer from a name/id matching `playback_engine.py::_natural_number`.
#[must_use]
pub fn natural_number(text: &str) -> i64 {
    let mut last_run: Option<&str> = None;
    let bytes = text.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i].is_ascii_digit() {
            let start = i;
            while i < bytes.len() && bytes[i].is_ascii_digit() {
                i += 1;
            }
            last_run = Some(&text[start..i]);
        } else {
            i += 1;
        }
    }
    last_run
        .and_then(|s| s.parse::<i64>().ok())
        .unwrap_or(1_000_000_000)
}

#[inline]
fn wrap_tau(angle: f64) -> f64 {
    let r = angle.rem_euclid(TAU);
    if !r.is_finite() || r >= TAU || r < 0.0 {
        0.0
    } else {
        r
    }
}

fn json_as_f64(val: Option<&JsonValue>) -> Option<f64> {
    match val {
        Some(JsonValue::Number(n)) => n.as_f64().filter(|v| v.is_finite()),
        Some(JsonValue::String(s)) => s.trim().parse::<f64>().ok().filter(|v| v.is_finite()),
        _ => None,
    }
}

/// Circle or ellipse CAD shape / pattern matrix extracted from a TopView page.
#[derive(Debug, Clone)]
pub struct TopViewCircleShape {
    pub cx: f64,
    pub cy: f64,
    pub rx: f64,
    pub ry: f64,
    pub angle: f64,
}

#[derive(Debug, Clone)]
struct TopViewPageData {
    visible_fixture_ids: Option<HashSet<String>>,
    fixtures: HashMap<String, (Option<f64>, Option<f64>)>,
    circle_shapes: Vec<TopViewCircleShape>,
}

impl TopViewPageData {
    fn page_fixture_ids(&self) -> HashSet<String> {
        match &self.visible_fixture_ids {
            Some(set) => set.clone(),
            None => self.fixtures.keys().cloned().collect(),
        }
    }

    fn has_any_wanted(&self, wanted: &HashSet<&str>) -> bool {
        if wanted.is_empty() {
            return true;
        }
        match &self.visible_fixture_ids {
            Some(set) => set.iter().any(|id| wanted.contains(id.as_str())),
            None => self.fixtures.keys().any(|id| wanted.contains(id.as_str())),
        }
    }
}

/// Pre-parsed project TopView layout, CAD circle/ellipse shapes, and unit/package clusters.
#[derive(Debug, Clone, Default)]
pub struct TopViewSpatialData {
    pages: Vec<TopViewPageData>,
    active_page: usize,
    fixture_pos_by_id: HashMap<String, [f64; 2]>,
    unit_clusters_members: Vec<Vec<String>>,
    light_control_mode: LightControlMode,
}

impl TopViewSpatialData {
    /// Parse TopView pages, fixture fallback coordinates, and logical unit/package clusters.
    #[must_use]
    pub fn from_document(doc: &ProjectDocumentDoc) -> Self {
        let mut fixture_pos_by_id = HashMap::with_capacity(doc.fixtures.len());
        for fx in &doc.fixtures {
            if !fx.id.is_empty() {
                let x = if fx.pos_x.is_finite() { fx.pos_x } else { 0.0 };
                let y = if fx.pos_y.is_finite() { fx.pos_y } else { 0.0 };
                fixture_pos_by_id.insert(fx.id.clone(), [x, y]);
            }
        }

        let mut unit_clusters_members = Vec::new();
        for ld in &doc.logical_devices {
            let Some(obj) = ld.as_object() else {
                continue;
            };
            let kind = obj.get("kind").and_then(JsonValue::as_str).unwrap_or("");
            if kind != "unit" && kind != "package" {
                continue;
            }
            if let Some(arr) = obj.get("member_fixture_ids").and_then(JsonValue::as_array) {
                let members: Vec<String> = arr
                    .iter()
                    .filter_map(JsonValue::as_str)
                    .filter(|s| !s.is_empty())
                    .map(ToOwned::to_owned)
                    .collect();
                if members.len() >= 3 {
                    unit_clusters_members.push(members);
                }
            }
        }

        let mut pages = Vec::new();
        let mut active_page = 0usize;

        if let Some(state_obj) = doc.effective_topview_state().and_then(JsonValue::as_object) {
            let extra = state_obj.get("extra").and_then(JsonValue::as_object);
            let ap_val = state_obj
                .get("active_page")
                .filter(|v| !v.is_null())
                .or_else(|| {
                    extra
                        .and_then(|ex| ex.get("active_page"))
                        .filter(|v| !v.is_null())
                });
            active_page = ap_val
                .and_then(JsonValue::as_i64)
                .map_or(0, |v| v.max(0) as usize);

            let raw_pages = state_obj
                .get("pages")
                .and_then(JsonValue::as_array)
                .or_else(|| {
                    extra
                        .and_then(|ex| ex.get("pages"))
                        .and_then(JsonValue::as_array)
                });

            if let Some(page_arr) = raw_pages {
                for raw_page in page_arr {
                    let Some(page_obj) = raw_page.as_object() else {
                        continue;
                    };
                    let visible_fixture_ids = if page_obj.contains_key("visible_fixture_ids") {
                        let mut set = HashSet::new();
                        if let Some(arr) = page_obj
                            .get("visible_fixture_ids")
                            .and_then(JsonValue::as_array)
                        {
                            for v in arr {
                                if let Some(s) = v.as_str()
                                    && !s.is_empty()
                                {
                                    set.insert(s.to_owned());
                                }
                            }
                        }
                        Some(set)
                    } else {
                        None
                    };

                    let mut fixtures = HashMap::new();
                    if let Some(fmap) = page_obj.get("fixtures").and_then(JsonValue::as_object) {
                        for (fid, fval) in fmap {
                            if fid.is_empty() {
                                continue;
                            }
                            let Some(fobj) = fval.as_object() else {
                                continue;
                            };
                            let ox = json_as_f64(fobj.get("x"))
                                .or_else(|| json_as_f64(fobj.get("pos_x")));
                            let oy = json_as_f64(fobj.get("y"))
                                .or_else(|| json_as_f64(fobj.get("pos_y")));
                            fixtures.insert(fid.clone(), (ox, oy));
                        }
                    }

                    let mut circle_shapes = Vec::new();
                    for key in ["cad_shapes", "pattern_matrices"] {
                        if let Some(arr) = page_obj.get(key).and_then(JsonValue::as_array) {
                            for sh in arr {
                                let Some(sh_obj) = sh.as_object() else {
                                    continue;
                                };
                                let typ =
                                    sh_obj.get("type").and_then(JsonValue::as_str).unwrap_or("");
                                if typ != "circle" && typ != "ellipse" {
                                    continue;
                                }
                                let rx = json_as_f64(sh_obj.get("rx"))
                                    .filter(|&v| v != 0.0)
                                    .unwrap_or(80.0)
                                    .abs();
                                let ry = json_as_f64(sh_obj.get("ry"))
                                    .filter(|&v| v != 0.0)
                                    .unwrap_or(rx)
                                    .abs();
                                if rx < 1.0 || ry < 1.0 {
                                    continue;
                                }
                                let cx = json_as_f64(sh_obj.get("cx")).unwrap_or(0.0);
                                let cy = json_as_f64(sh_obj.get("cy")).unwrap_or(0.0);
                                let angle = if typ == "ellipse" {
                                    json_as_f64(sh_obj.get("angle")).unwrap_or(0.0)
                                } else {
                                    0.0
                                };
                                circle_shapes.push(TopViewCircleShape {
                                    cx,
                                    cy,
                                    rx,
                                    ry,
                                    angle,
                                });
                            }
                        }
                    }

                    pages.push(TopViewPageData {
                        visible_fixture_ids,
                        fixtures,
                        circle_shapes,
                    });
                }
            }
        }

        Self {
            pages,
            active_page,
            fixture_pos_by_id,
            unit_clusters_members,
            light_control_mode: doc.metadata.light_control_mode,
        }
    }

    /// Resolve a clip's effective `SpatialScope` (`Follow` -> project `light_control_mode`).
    #[must_use]
    pub const fn resolve_scope(&self, clip: &ClipDoc) -> SpatialScope {
        clip.sequential
            .fade_group_spatial_scope
            .resolve(self.light_control_mode)
    }

    /// Exact parity with `playback_engine.py::_clip_has_complete_spatial_snapshot`.
    fn clip_has_complete_spatial_snapshot(clip: &ClipDoc, ordered_ids: &[String]) -> bool {
        if ordered_ids.is_empty() || clip.sequential.base_fixture_positions.is_empty() {
            return false;
        }
        ordered_ids.iter().all(|fid| {
            clip.sequential
                .base_fixture_positions
                .get(fid)
                .is_some_and(|p| p[0].is_finite() && p[1].is_finite())
        })
    }

    /// Exact parity with `playback_engine.py::_topview_fixture_positions_for_ids`.
    #[must_use]
    pub fn fixture_positions_for_ids(
        &self,
        ordered_ids: &[String],
        clip: Option<&ClipDoc>,
        use_clip_snapshot: bool,
    ) -> HashMap<String, [f64; 2]> {
        if ordered_ids.is_empty() {
            return HashMap::new();
        }
        if use_clip_snapshot
            && let Some(c) = clip
            && !c.sequential.base_fixture_positions.is_empty()
        {
            let mut snap = HashMap::with_capacity(ordered_ids.len());
            let mut complete = true;
            for fid in ordered_ids {
                if let Some(&p) = c.sequential.base_fixture_positions.get(fid)
                    && p[0].is_finite()
                    && p[1].is_finite()
                {
                    snap.insert(fid.clone(), p);
                } else {
                    complete = false;
                    break;
                }
            }
            if complete && !snap.is_empty() {
                return snap;
            }
        }

        let mut positions: HashMap<String, [f64; 2]> = HashMap::with_capacity(ordered_ids.len());
        for fid in ordered_ids {
            if let Some(&p) = self.fixture_pos_by_id.get(fid) {
                positions.insert(fid.clone(), p);
            }
        }
        if !self.pages.is_empty() && !positions.is_empty() {
            let mut page_order: Vec<usize> = (0..self.pages.len())
                .filter(|&i| i != self.active_page)
                .collect();
            if self.active_page < self.pages.len() {
                page_order.push(self.active_page);
            }
            for idx in page_order {
                let page = &self.pages[idx];
                let page_ids = page.page_fixture_ids();
                if page_ids.is_empty() {
                    continue;
                }
                for (fid, &(ox, oy)) in &page.fixtures {
                    if !page_ids.contains(fid) {
                        continue;
                    }
                    if let Some(cur) = positions.get_mut(fid) {
                        if let Some(x) = ox {
                            cur[0] = x;
                        }
                        if let Some(y) = oy {
                            cur[1] = y;
                        }
                    }
                }
            }
        }
        positions
    }

    /// Exact parity with `playback_engine.py::_topview_circle_shapes_for_ids`.
    fn circle_shapes_for_ids(&self, ids: &[String]) -> Vec<&TopViewCircleShape> {
        let wanted: HashSet<&str> = ids.iter().map(String::as_str).collect();
        let mut out = Vec::new();
        for page in &self.pages {
            if !page.has_any_wanted(&wanted) {
                continue;
            }
            for sh in &page.circle_shapes {
                out.push(sh);
            }
        }
        out
    }

    /// Exact parity with `playback_engine.py::_circle_shape_metric_for_fixture`.
    fn circle_shape_metric(shape: &TopViewCircleShape, pos: [f64; 2]) -> (f64, f64) {
        let rx = shape.rx.max(1.0);
        let ry = shape.ry.max(1.0);
        let mut dx = pos[0] - shape.cx;
        let mut dy = pos[1] - shape.cy;
        if shape.angle.abs() > 0.001 {
            let rad = (-shape.angle).to_radians();
            let (sin_a, cos_a) = rad.sin_cos();
            let rx_p = dx * cos_a - dy * sin_a;
            let ry_p = dx * sin_a + dy * cos_a;
            dx = rx_p;
            dy = ry_p;
        }
        let norm = (dx / rx).hypot(dy / ry);
        let edge_error = (norm - 1.0).abs() * ((rx + ry) * 0.5);
        let theta = wrap_tau((dy / ry).atan2(dx / rx));
        (edge_error, theta)
    }

    /// 3x3 Gauss-Jordan algebraic least-squares circle fit (`playback_engine.py:7419-7468`).
    fn fit_circle_gauss_jordan(pts: &[[f64; 2]]) -> Option<(f64, f64, f64, f64)> {
        if pts.len() < 3 {
            return None;
        }
        let mut sx = 0.0;
        let mut sy = 0.0;
        let mut sx2 = 0.0;
        let mut sy2 = 0.0;
        let mut sxy = 0.0;
        let mut sx3 = 0.0;
        let mut sy3 = 0.0;
        let mut sx2y = 0.0;
        let mut sxy2 = 0.0;
        for &[x, y] in pts {
            let x2 = x * x;
            let y2 = y * y;
            sx += x;
            sy += y;
            sx2 += x2;
            sy2 += y2;
            sxy += x * y;
            sx3 += x2 * x;
            sy3 += y2 * y;
            sx2y += x2 * y;
            sxy2 += x * y2;
        }
        let n = pts.len() as f64;
        let mut mat = [
            [sx2, sxy, sx, -(sx3 + sxy2)],
            [sxy, sy2, sy, -(sx2y + sy3)],
            [sx, sy, n, -(sx2 + sy2)],
        ];
        for col in 0..3 {
            let mut pivot = col;
            let mut best_abs = mat[col][col].abs();
            for (r, row) in mat.iter().enumerate().skip(col + 1) {
                let v = row[col].abs();
                if v > best_abs {
                    best_abs = v;
                    pivot = r;
                }
            }
            if best_abs < 1.0e-9 {
                return None;
            }
            if pivot != col {
                mat.swap(col, pivot);
            }
            let div = mat[col][col];
            for item in mat[col].iter_mut().skip(col) {
                *item /= div;
            }
            for r in 0..3 {
                if r == col {
                    continue;
                }
                let factor = mat[r][col];
                if factor.abs() <= 1.0e-12 {
                    continue;
                }
                let pivot_row = mat[col];
                for j in col..4 {
                    mat[r][j] -= factor * pivot_row[j];
                }
            }
        }
        let d = mat[0][3];
        let e = mat[1][3];
        let f = mat[2][3];
        let cx = -d * 0.5;
        let cy = -e * 0.5;
        let r2 = cx * cx + cy * cy - f;
        if r2 <= 1.0 || !r2.is_finite() {
            return None;
        }
        let radius = r2.sqrt();
        let sum_sq: f64 = pts
            .iter()
            .map(|&[x, y]| {
                let err = ((x - cx).hypot(y - cy) - radius).abs();
                err * err
            })
            .sum();
        let rms = (sum_sq / (pts.len().max(1) as f64)).sqrt();
        Some((cx, cy, radius, rms))
    }

    /// Exact parity with `playback_engine.py::_fit_circle_reference_for_ids`.
    fn fit_circle_reference_for_ids(
        &self,
        ids: &[String],
        positions: &HashMap<String, [f64; 2]>,
        prefer_shapes: bool,
        allow_bbox_fallback: bool,
    ) -> Option<TopViewCircleShape> {
        let valid_ids: Vec<&String> = ids
            .iter()
            .filter(|id| positions.contains_key(*id))
            .collect();
        if valid_ids.len() < 3 {
            return None;
        }
        if prefer_shapes {
            let owned_valid: Vec<String> = valid_ids.iter().map(|s| (*s).clone()).collect();
            let mut best_shape: Option<TopViewCircleShape> = None;
            let mut best_count: isize = -1;
            let mut best_neg_err: f64 = -999_999_999.0;
            let min_hits = ((valid_ids.len() as f64) * 0.45).ceil() as usize;
            let min_hits = min_hits.max(3);
            for shape in self.circle_shapes_for_ids(&owned_valid) {
                let radius = (shape.rx + shape.ry) * 0.5;
                let tol = (radius * 0.22).max(24.0);
                let mut err_sum = 0.0;
                let mut err_cnt = 0usize;
                for fid in &valid_ids {
                    let (err, _) = Self::circle_shape_metric(shape, positions[*fid]);
                    if err <= tol {
                        err_sum += err;
                        err_cnt += 1;
                    }
                }
                if err_cnt < min_hits {
                    continue;
                }
                let avg_err = err_sum / (err_cnt.max(1) as f64);
                let cnt_i = err_cnt as isize;
                let neg_err = -avg_err;
                if cnt_i > best_count || (cnt_i == best_count && neg_err > best_neg_err) {
                    best_count = cnt_i;
                    best_neg_err = neg_err;
                    best_shape = Some(shape.clone());
                }
            }
            if best_shape.is_some() {
                return best_shape;
            }
        }

        let pts: Vec<[f64; 2]> = valid_ids.iter().map(|fid| positions[*fid]).collect();
        if let Some((cx, cy, radius, rms)) = Self::fit_circle_gauss_jordan(&pts)
            && rms <= (radius * 0.22).max(24.0)
        {
            return Some(TopViewCircleShape {
                cx,
                cy,
                rx: radius,
                ry: radius,
                angle: 0.0,
            });
        }
        if !allow_bbox_fallback {
            return None;
        }
        let min_x = pts.iter().map(|p| p[0]).fold(f64::INFINITY, f64::min);
        let max_x = pts.iter().map(|p| p[0]).fold(f64::NEG_INFINITY, f64::max);
        let min_y = pts.iter().map(|p| p[1]).fold(f64::INFINITY, f64::min);
        let max_y = pts.iter().map(|p| p[1]).fold(f64::NEG_INFINITY, f64::max);
        Some(TopViewCircleShape {
            cx: (min_x + max_x) * 0.5,
            cy: (min_y + max_y) * 0.5,
            rx: ((max_x - min_x) * 0.5).max(1.0),
            ry: ((max_y - min_y) * 0.5).max(1.0),
            angle: 0.0,
        })
    }

    fn axis_cluster_count(values: &[f64]) -> usize {
        if values.is_empty() {
            return 0;
        }
        let mut vals = values.to_vec();
        vals.sort_by(f64::total_cmp);
        let span = vals[vals.len() - 1] - vals[0];
        let tol = (span * 0.025).max(1.0e-6);
        let mut count = 1usize;
        let mut prev = vals[0];
        for &v in &vals[1..] {
            if (v - prev).abs() > tol {
                count += 1;
                prev = v;
            }
        }
        count
    }

    fn matrix_like_points(coords: &[[f64; 2]]) -> bool {
        if coords.len() < 4 {
            return false;
        }
        let xs: Vec<f64> = coords.iter().map(|c| c[0]).collect();
        let ys: Vec<f64> = coords.iter().map(|c| c[1]).collect();
        let xc = Self::axis_cluster_count(&xs);
        let yc = Self::axis_cluster_count(&ys);
        if xc < 3 || yc < 3 {
            return false;
        }
        (coords.len() as f64) / ((xc * yc).max(1) as f64) >= 0.80
    }

    fn matrix_ring_value(x: f64, y: f64, cx: f64, cy: f64, span_x: f64, span_y: f64) -> f64 {
        let nx = (x - cx).abs() / (span_x * 0.5).max(1.0e-6);
        let ny = (y - cy).abs() / (span_y * 0.5).max(1.0e-6);
        nx.max(ny)
    }

    /// Exact parity with `playback_engine.py::_circle_slot_order_for_virtual_positions`.
    fn circle_slot_order_for_virtual_positions(
        &self,
        base_order: &[String],
        actual: &HashMap<String, [f64; 2]>,
        prefer_shapes: bool,
    ) -> Vec<String> {
        let filtered: Vec<String> = base_order
            .iter()
            .filter(|fid| actual.contains_key(*fid))
            .cloned()
            .collect();
        if filtered.len() <= 1 {
            return filtered;
        }
        let coords: Vec<[f64; 2]> = filtered.iter().map(|fid| actual[fid]).collect();
        let rank: HashMap<&str, usize> = filtered
            .iter()
            .enumerate()
            .map(|(i, s)| (s.as_str(), i))
            .collect();
        if Self::matrix_like_points(&coords) {
            let mut out = filtered.clone();
            out.sort_by(|a, b| {
                let pa = actual[a];
                let pb = actual[b];
                pa[1]
                    .total_cmp(&pb[1])
                    .then_with(|| pa[0].total_cmp(&pb[0]))
                    .then_with(|| rank[a.as_str()].cmp(&rank[b.as_str()]))
            });
            return out;
        }
        let reference = self.fit_circle_reference_for_ids(&filtered, actual, prefer_shapes, false);
        if let Some(ref_shape) = reference {
            let (_, start_theta) = Self::circle_shape_metric(&ref_shape, actual[&filtered[0]]);
            let mut out = filtered.clone();
            out.sort_by(|a, b| {
                let (ea, ta) = Self::circle_shape_metric(&ref_shape, actual[a]);
                let (eb, tb) = Self::circle_shape_metric(&ref_shape, actual[b]);
                let da = wrap_tau(ta - start_theta);
                let db = wrap_tau(tb - start_theta);
                da.total_cmp(&db)
                    .then_with(|| ea.total_cmp(&eb))
                    .then_with(|| rank[a.as_str()].cmp(&rank[b.as_str()]))
            });
            return out;
        }
        let n = filtered.len() as f64;
        let cx = coords.iter().map(|c| c[0]).sum::<f64>() / n;
        let cy = coords.iter().map(|c| c[1]).sum::<f64>() / n;
        if coords
            .iter()
            .all(|c| (c[0] - cx).abs() <= 1.0e-6 && (c[1] - cy).abs() <= 1.0e-6)
        {
            return filtered;
        }
        let start_theta =
            wrap_tau((actual[&filtered[0]][1] - cy).atan2(actual[&filtered[0]][0] - cx));
        let mut out = filtered.clone();
        out.sort_by(|a, b| {
            let pa = actual[a];
            let pb = actual[b];
            let da = wrap_tau((pa[1] - cy).atan2(pa[0] - cx) - start_theta);
            let db = wrap_tau((pb[1] - cy).atan2(pb[0] - cx) - start_theta);
            let ra = (pa[0] - cx).hypot(pa[1] - cy);
            let rb = (pb[0] - cx).hypot(pb[1] - cy);
            da.total_cmp(&db)
                .then_with(|| rb.total_cmp(&ra))
                .then_with(|| rank[a.as_str()].cmp(&rank[b.as_str()]))
        });
        out
    }

    /// Exact parity with `playback_engine.py::_virtual_topview_fixture_positions_for_ids`.
    fn virtual_positions_for_ids(
        &self,
        ordered_ids: &[String],
        clip: &ClipDoc,
        scope_ids: &[String],
        slot_mode: &str,
        resolved_base_order: &[String],
    ) -> HashMap<String, [f64; 2]> {
        if ordered_ids.is_empty() {
            return HashMap::new();
        }
        let scope = if scope_ids.is_empty() {
            ordered_ids
        } else {
            scope_ids
        };
        let mut all_ids = Vec::with_capacity(scope.len() + ordered_ids.len());
        let mut seen = HashSet::new();
        for fid in scope.iter().chain(ordered_ids.iter()) {
            if !fid.is_empty() && seen.insert(fid.as_str()) {
                all_ids.push(fid.clone());
            }
        }
        let actual = self.fixture_positions_for_ids(&all_ids, Some(clip), true);
        if ordered_ids.iter().any(|fid| !actual.contains_key(fid)) {
            return HashMap::new();
        }
        let subset_actual = || -> HashMap<String, [f64; 2]> {
            ordered_ids
                .iter()
                .filter_map(|fid| actual.get(fid).map(|&p| (fid.clone(), p)))
                .collect()
        };
        if clip.sequential.fade_group_skip_base_order {
            return subset_actual();
        }
        let has_explicit = !clip.sequential.base_order_fixture_ids.is_empty()
            || resolved_base_order
                .iter()
                .any(|fid| actual.contains_key(fid));
        if !has_explicit {
            return subset_actual();
        }

        let mut base_order = Vec::with_capacity(all_ids.len());
        let mut seen_bo = HashSet::new();
        for fid in scope.iter().chain(ordered_ids.iter()) {
            if actual.contains_key(fid) && seen_bo.insert(fid.as_str()) {
                base_order.push(fid.clone());
            }
        }
        if base_order.len() <= 1 {
            return subset_actual();
        }
        let base_rank: HashMap<&str, usize> = base_order
            .iter()
            .enumerate()
            .map(|(i, fid)| (fid.as_str(), i))
            .collect();

        let slot_order = if slot_mode.eq_ignore_ascii_case("circle") {
            let prefer_shapes = !Self::clip_has_complete_spatial_snapshot(clip, &all_ids);
            self.circle_slot_order_for_virtual_positions(&base_order, &actual, prefer_shapes)
        } else {
            let mut so = base_order.clone();
            so.sort_by(|a, b| {
                let pa = actual[a];
                let pb = actual[b];
                pa[0]
                    .total_cmp(&pb[0])
                    .then_with(|| pa[1].total_cmp(&pb[1]))
                    .then_with(|| base_rank[a.as_str()].cmp(&base_rank[b.as_str()]))
            });
            so
        };
        if slot_order.len() != base_order.len() {
            return subset_actual();
        }
        let virtual_all: HashMap<&str, [f64; 2]> = base_order
            .iter()
            .zip(slot_order.iter())
            .map(|(fid, slot_fid)| (fid.as_str(), actual[slot_fid]))
            .collect();
        ordered_ids
            .iter()
            .filter_map(|fid| virtual_all.get(fid.as_str()).map(|&p| (fid.clone(), p)))
            .collect()
    }

    /// Exact parity with `playback_engine.py::_linear_direction_positions_for_fixture_ids`.
    fn linear_direction_positions(
        &self,
        ids: &[String],
        direction: &str,
        clip: &ClipDoc,
        scope_ids: &[String],
        resolved_base_order: &[String],
    ) -> Option<Vec<f32>> {
        let dir = normalize_clip_direction(direction);
        if !matches!(dir.as_str(), "ltr" | "rtl" | "ftb" | "btf" | "ctr" | "rtc") {
            return None;
        }
        if ids.is_empty() {
            return Some(Vec::new());
        }
        if ids.len() == 1 {
            return Some(vec![0.5]);
        }
        let scope = if scope_ids.is_empty() { ids } else { scope_ids };
        let mut all_ids = Vec::with_capacity(scope.len() + ids.len());
        let mut seen = HashSet::new();
        for fid in scope.iter().chain(ids.iter()) {
            if !fid.is_empty() && seen.insert(fid.as_str()) {
                all_ids.push(fid.clone());
            }
        }
        let positions =
            self.virtual_positions_for_ids(&all_ids, clip, scope, "linear", resolved_base_order);
        if ids.iter().any(|fid| !positions.contains_key(fid)) {
            return None;
        }
        let scope_with_pos: Vec<&String> = {
            let s: Vec<&String> = scope
                .iter()
                .filter(|fid| positions.contains_key(*fid))
                .collect();
            if s.is_empty() {
                ids.iter().collect()
            } else {
                s
            }
        };
        let min_x = scope_with_pos
            .iter()
            .map(|fid| positions[*fid][0])
            .fold(f64::INFINITY, f64::min);
        let max_x = scope_with_pos
            .iter()
            .map(|fid| positions[*fid][0])
            .fold(f64::NEG_INFINITY, f64::max);
        let min_y = scope_with_pos
            .iter()
            .map(|fid| positions[*fid][1])
            .fold(f64::INFINITY, f64::min);
        let max_y = scope_with_pos
            .iter()
            .map(|fid| positions[*fid][1])
            .fold(f64::NEG_INFINITY, f64::max);
        let span_x = max_x - min_x;
        let span_y = max_y - min_y;

        let n = ids.len();
        let denom = (n - 1).max(1) as f64;
        if matches!(dir.as_str(), "ltr" | "rtl" | "ftb" | "btf") {
            let use_y = matches!(dir.as_str(), "ftb" | "btf");
            let primary_span = if use_y { span_y } else { span_x };
            let fallback_span = if use_y { span_x } else { span_y };
            let (axis_index, mut rank_values): (usize, Vec<f64>) = if primary_span > 1.0e-6 {
                let ax = usize::from(use_y);
                let lo = if use_y { min_y } else { min_x };
                (
                    ax,
                    ids.iter()
                        .map(|fid| (positions[fid][ax] - lo) / primary_span)
                        .collect(),
                )
            } else if fallback_span > 1.0e-6 {
                let ax = usize::from(!use_y);
                let lo = if use_y { min_x } else { min_y };
                (
                    ax,
                    ids.iter()
                        .map(|fid| (positions[fid][ax] - lo) / fallback_span)
                        .collect(),
                )
            } else {
                (usize::from(use_y), vec![0.5; n])
            };
            if matches!(dir.as_str(), "rtl" | "btf") {
                for v in &mut rank_values {
                    *v = 1.0 - *v;
                }
            }
            let tie_axis = if axis_index == 1 { 0 } else { 1 };
            let mut order: Vec<usize> = (0..n).collect();
            order.sort_by(|&a, &b| {
                rank_values[a]
                    .total_cmp(&rank_values[b])
                    .then_with(|| {
                        positions[&ids[a]][tie_axis].total_cmp(&positions[&ids[b]][tie_axis])
                    })
                    .then_with(|| a.cmp(&b))
            });
            let mut vals = vec![0.0f32; n];
            for (rank, idx) in order.into_iter().enumerate() {
                vals[idx] = ((rank as f64) / denom) as f32;
            }
            return Some(vals);
        }

        // ctr / rtc
        let use_x = span_x >= span_y;
        let ax = usize::from(!use_x);
        let (lo, hi, span) = if use_x {
            (min_x, max_x, span_x)
        } else {
            (min_y, max_y, span_y)
        };
        if span <= 1.0e-6 {
            return Some(vec![0.5; n]);
        }
        let center = (lo + hi) * 0.5;
        let max_dist = scope_with_pos
            .iter()
            .map(|fid| (positions[*fid][ax] - center).abs())
            .fold(0.0f64, f64::max);
        if max_dist <= 1.0e-6 {
            return Some(vec![0.5; n]);
        }
        let rank_values: Vec<f64> = ids
            .iter()
            .map(|fid| {
                let dist = (positions[fid][ax] - center).abs() / max_dist;
                if dir == "ctr" { dist } else { 1.0 - dist }
            })
            .collect();
        let mut order: Vec<usize> = (0..n).collect();
        order.sort_by(|&a, &b| {
            rank_values[a]
                .total_cmp(&rank_values[b])
                .then_with(|| a.cmp(&b))
        });
        let mut vals = vec![0.0f32; n];
        for (rank, idx) in order.into_iter().enumerate() {
            vals[idx] = ((rank as f64) / denom) as f32;
        }
        Some(vals)
    }

    /// Exact parity with `playback_engine.py::_circle_direction_positions_for_fixture_ids`.
    fn circle_direction_positions(
        &self,
        ids: &[String],
        direction: &str,
        clip: &ClipDoc,
        scope_ids: &[String],
        start_theta_opt: Option<f64>,
    ) -> Option<Vec<f32>> {
        let dir = normalize_clip_direction(direction);
        if dir != "cw" && dir != "ccw" {
            return None;
        }
        if ids.is_empty() {
            return Some(Vec::new());
        }
        if ids.len() == 1 {
            return Some(vec![0.5]);
        }
        let scope = if scope_ids.is_empty() { ids } else { scope_ids };
        let mut all_ids = Vec::with_capacity(scope.len() + ids.len());
        let mut seen = HashSet::new();
        for fid in scope.iter().chain(ids.iter()) {
            if !fid.is_empty() && seen.insert(fid.as_str()) {
                all_ids.push(fid.clone());
            }
        }
        let positions = self.fixture_positions_for_ids(&all_ids, Some(clip), true);
        if ids.iter().any(|fid| !positions.contains_key(fid)) {
            return None;
        }
        let scope_with_pos: Vec<String> = {
            let s: Vec<String> = scope
                .iter()
                .filter(|fid| positions.contains_key(*fid))
                .cloned()
                .collect();
            if s.is_empty() { ids.to_vec() } else { s }
        };
        let scope_coords: Vec<[f64; 2]> = scope_with_pos.iter().map(|fid| positions[fid]).collect();
        if Self::matrix_like_points(&scope_coords) {
            return None;
        }
        let fit_ids: &[String] = if scope_with_pos.len() >= 3 {
            &scope_with_pos
        } else {
            ids
        };
        let prefer_shapes =
            scope == ids && !Self::clip_has_complete_spatial_snapshot(clip, &all_ids);
        let reference =
            self.fit_circle_reference_for_ids(fit_ids, &positions, prefer_shapes, false)?;

        let raw_angles: Vec<f64> = ids
            .iter()
            .map(|fid| Self::circle_shape_metric(&reference, positions[fid]).1)
            .collect();
        let start_theta = match start_theta_opt {
            Some(st) => wrap_tau(st),
            None => raw_angles[0],
        };
        let deltas: Vec<f64> = raw_angles
            .iter()
            .map(|&theta| {
                if dir == "cw" {
                    wrap_tau(theta - start_theta)
                } else {
                    wrap_tau(start_theta - theta)
                }
            })
            .collect();
        let n = ids.len();
        let mut order: Vec<usize> = (0..n).collect();
        order.sort_by(|&a, &b| deltas[a].total_cmp(&deltas[b]).then_with(|| a.cmp(&b)));
        let denom = (n - 1).max(1) as f64;
        let mut pos = vec![0.0f32; n];
        for (rank, idx) in order.into_iter().enumerate() {
            pos[idx] = ((rank as f64) / denom) as f32;
        }
        Some(pos)
    }

    /// Exact parity with `_angle_direction_positions_from_virtual_coords` and
    /// `_centroid_angle_direction_positions_for_fixture_ids` (`playback_engine.py:7577-7690`).
    fn centroid_angle_direction_positions(
        &self,
        ids: &[String],
        direction: &str,
        clip: &ClipDoc,
        scope_ids: &[String],
        reject_collapsed: bool,
    ) -> Option<Vec<f32>> {
        let dir = normalize_clip_direction(direction);
        if dir != "cw" && dir != "ccw" {
            return None;
        }
        if ids.is_empty() {
            return Some(Vec::new());
        }
        if ids.len() == 1 {
            return Some(vec![0.5]);
        }
        let scope = if scope_ids.is_empty() { ids } else { scope_ids };
        let mut all_ids = Vec::with_capacity(scope.len() + ids.len());
        let mut seen = HashSet::new();
        for fid in scope.iter().chain(ids.iter()) {
            if !fid.is_empty() && seen.insert(fid.as_str()) {
                all_ids.push(fid.clone());
            }
        }
        let positions = self.fixture_positions_for_ids(&all_ids, Some(clip), true);
        if ids.iter().any(|fid| !positions.contains_key(fid)) {
            return None;
        }
        let scope_with_pos: Vec<&String> = {
            let s: Vec<&String> = scope
                .iter()
                .filter(|fid| positions.contains_key(*fid))
                .collect();
            if s.is_empty() {
                ids.iter().collect()
            } else {
                s
            }
        };
        if scope_with_pos.len() < 2 {
            return None;
        }
        let sn = scope_with_pos.len() as f64;
        let cx = scope_with_pos
            .iter()
            .map(|fid| positions[*fid][0])
            .sum::<f64>()
            / sn;
        let cy = scope_with_pos
            .iter()
            .map(|fid| positions[*fid][1])
            .sum::<f64>()
            / sn;
        if reject_collapsed
            && ids.iter().all(|fid| {
                (positions[fid][0] - cx).abs() <= 1.0e-6 && (positions[fid][1] - cy).abs() <= 1.0e-6
            })
        {
            return None;
        }
        let raw_angles: Vec<f64> = ids
            .iter()
            .map(|fid| wrap_tau((positions[fid][1] - cy).atan2(positions[fid][0] - cx)))
            .collect();
        let start_theta = raw_angles[0];
        let deltas: Vec<f64> = raw_angles
            .iter()
            .map(|&theta| {
                if dir == "cw" {
                    wrap_tau(theta - start_theta)
                } else {
                    wrap_tau(start_theta - theta)
                }
            })
            .collect();
        let radii: Vec<f64> = ids
            .iter()
            .map(|fid| (positions[fid][0] - cx).hypot(positions[fid][1] - cy))
            .collect();
        let coords: Vec<[f64; 2]> = ids.iter().map(|fid| positions[fid]).collect();
        let n = ids.len();
        let mut order: Vec<usize> = (0..n).collect();
        if Self::matrix_like_points(&coords) {
            let min_x = coords.iter().map(|c| c[0]).fold(f64::INFINITY, f64::min);
            let max_x = coords
                .iter()
                .map(|c| c[0])
                .fold(f64::NEG_INFINITY, f64::max);
            let min_y = coords.iter().map(|c| c[1]).fold(f64::INFINITY, f64::min);
            let max_y = coords
                .iter()
                .map(|c| c[1])
                .fold(f64::NEG_INFINITY, f64::max);
            let span_x = max_x - min_x;
            let span_y = max_y - min_y;
            let rings: Vec<f64> = coords
                .iter()
                .map(|c| Self::matrix_ring_value(c[0], c[1], cx, cy, span_x, span_y))
                .collect();
            // np.lexsort((idx, deltas, -rings)): primary -rings, secondary deltas, tie idx
            order.sort_by(|&a, &b| {
                rings[b]
                    .total_cmp(&rings[a])
                    .then_with(|| deltas[a].total_cmp(&deltas[b]))
                    .then_with(|| a.cmp(&b))
            });
        } else {
            // np.lexsort((idx, -radii, deltas)): primary deltas, secondary -radii, tie idx
            order.sort_by(|&a, &b| {
                deltas[a]
                    .total_cmp(&deltas[b])
                    .then_with(|| radii[b].total_cmp(&radii[a]))
                    .then_with(|| a.cmp(&b))
            });
        }
        let denom = (n - 1).max(1) as f64;
        let mut pos = vec![0.0f32; n];
        for (rank, idx) in order.into_iter().enumerate() {
            pos[idx] = ((rank as f64) / denom) as f32;
        }
        Some(pos)
    }

    /// Exact parity with `playback_engine.py::_pattern_direction_positions_for_fixture_ids`.
    fn pattern_direction_positions(
        &self,
        ids: &[String],
        direction: &str,
        clip: &ClipDoc,
    ) -> Option<Vec<f32>> {
        let dir = normalize_clip_direction(direction);
        if matches!(
            dir.as_str(),
            "none" | "" | "ltr" | "rtl" | "ftb" | "btf" | "ctr" | "rtc" | "cw" | "ccw"
        ) {
            return None;
        }
        if ids.is_empty() {
            return Some(Vec::new());
        }
        if ids.len() == 1 {
            return Some(vec![0.5]);
        }
        let n = ids.len();
        let order: Vec<usize> = if clip.sequential.fade_group_skip_base_order {
            let positions = self.fixture_positions_for_ids(ids, Some(clip), true);
            if ids.iter().any(|fid| !positions.contains_key(fid)) {
                return None;
            }
            let mut ord: Vec<usize> = (0..n).collect();
            ord.sort_by(|&a, &b| {
                positions[&ids[a]][0]
                    .total_cmp(&positions[&ids[b]][0])
                    .then_with(|| positions[&ids[a]][1].total_cmp(&positions[&ids[b]][1]))
                    .then_with(|| ids[a].cmp(&ids[b]))
            });
            ord
        } else {
            (0..n).collect()
        };
        let ranked = compute_direction_positions(&dir, n);
        let mut values = vec![0.0f32; n];
        for (rank, idx) in order.into_iter().enumerate() {
            values[idx] = ranked[rank];
        }
        Some(values)
    }

    /// Exact parity with `playback_engine.py::_direction_positions_for_fixture_ids`.
    #[must_use]
    pub fn direction_positions_for_fixture_ids(
        &self,
        ids: &[String],
        direction: &str,
        clip: &ClipDoc,
        scope_ids: &[String],
        start_theta: Option<f64>,
        resolved_base_order: &[String],
    ) -> Vec<f32> {
        let dir = normalize_clip_direction(direction);
        if dir == "cw" || dir == "ccw" {
            if let Some(p) =
                self.circle_direction_positions(ids, &dir, clip, scope_ids, start_theta)
                && p.len() == ids.len()
            {
                return p;
            }
            if let Some(p) =
                self.centroid_angle_direction_positions(ids, &dir, clip, scope_ids, true)
                && p.len() == ids.len()
            {
                return p;
            }
            if let Some(p) =
                self.centroid_angle_direction_positions(ids, &dir, clip, scope_ids, false)
                && p.len() == ids.len()
            {
                return p;
            }
            if dir == "ccw" {
                return compute_direction_positions("rtl", ids.len());
            }
            return compute_direction_positions("ltr", ids.len());
        }
        if let Some(p) =
            self.linear_direction_positions(ids, &dir, clip, scope_ids, resolved_base_order)
            && p.len() == ids.len()
        {
            return p;
        }
        if let Some(p) = self.pattern_direction_positions(ids, &dir, clip)
            && p.len() == ids.len()
        {
            return p;
        }
        compute_direction_positions(&dir, ids.len())
    }

    /// Exact parity with `playback_engine.py::_order_fixture_ids_for_direction`.
    #[must_use]
    pub fn order_fixture_ids_for_direction(
        &self,
        ids: &[String],
        direction: &str,
        clip: &ClipDoc,
        scope_ids: &[String],
        start_theta: Option<f64>,
        resolved_base_order: &[String],
    ) -> Vec<String> {
        if ids.len() <= 1 {
            return ids.to_vec();
        }
        let dir = normalize_clip_direction(direction);
        if dir == "none" || dir.is_empty() {
            return ids.to_vec();
        }
        let positions = self.direction_positions_for_fixture_ids(
            ids,
            &dir,
            clip,
            scope_ids,
            start_theta,
            resolved_base_order,
        );
        let mut order: Vec<usize> = (0..ids.len()).collect();
        order.sort_by(|&a, &b| {
            let pa = positions.get(a).copied().map_or(1.0, f64::from);
            let pb = positions.get(b).copied().map_or(1.0, f64::from);
            pa.total_cmp(&pb).then_with(|| a.cmp(&b))
        });
        order.into_iter().map(|i| ids[i].clone()).collect()
    }

    /// Exact parity with `playback_engine.py::_infer_order_circle_segments`.
    fn infer_order_circle_segments(
        ordered_ids: &[String],
        positions: &HashMap<String, [f64; 2]>,
    ) -> Vec<Vec<String>> {
        let ids: Vec<&String> = ordered_ids
            .iter()
            .filter(|fid| positions.contains_key(*fid))
            .collect();
        if ids.len() < 10 {
            return Vec::new();
        }
        let min_x = ids
            .iter()
            .map(|f| positions[*f][0])
            .fold(f64::INFINITY, f64::min);
        let max_x = ids
            .iter()
            .map(|f| positions[*f][0])
            .fold(f64::NEG_INFINITY, f64::max);
        let min_y = ids
            .iter()
            .map(|f| positions[*f][1])
            .fold(f64::INFINITY, f64::min);
        let max_y = ids
            .iter()
            .map(|f| positions[*f][1])
            .fold(f64::NEG_INFINITY, f64::max);
        let span = (max_x - min_x).max(max_y - min_y).max(1.0);
        let tolerance = (span * 0.035).max(18.0);
        let min_items = if ids.len() < 24 { 5 } else { 6 };

        let fit_ids = |list: &[String]| -> Option<(f64, f64, f64, f64)> {
            let pts: Vec<[f64; 2]> = list
                .iter()
                .filter_map(|f| positions.get(f).copied())
                .collect();
            Self::fit_circle_gauss_jordan(&pts)
        };

        let mut clusters: Vec<Vec<String>> = Vec::new();
        let mut current: Vec<String> = Vec::new();
        for fid in ids {
            let mut candidate = current.clone();
            candidate.push(fid.clone());
            let fit = fit_ids(&candidate);
            if !current.is_empty()
                && candidate.len() >= min_items
                && let Some((_, _, radius, rms)) = fit
                && rms > tolerance.max(radius * 0.10)
            {
                if current.len() >= min_items {
                    clusters.push(current);
                }
                current = vec![fid.clone()];
            } else {
                current = candidate;
            }
        }
        if current.len() >= min_items {
            clusters.push(current);
        }
        if clusters.len() <= 1 {
            Vec::new()
        } else {
            clusters
        }
    }

    /// Exact parity with `playback_engine.py::_shape_aware_order_segments_for_fade`.
    #[must_use]
    pub fn shape_aware_order_segments_for_fade(
        &self,
        ordered_ids: &[String],
        clip: &ClipDoc,
    ) -> Vec<Vec<String>> {
        if ordered_ids.len() < 6 {
            return Vec::new();
        }
        let positions = self.fixture_positions_for_ids(ordered_ids, Some(clip), true);
        if positions.len() < 6 {
            return Vec::new();
        }
        let scope = self.resolve_scope(clip);
        let mut unit_clusters: Vec<Vec<String>> = Vec::new();
        let mut assigned: HashSet<String> = HashSet::new();
        if scope == SpatialScope::PerShape {
            for members in &self.unit_clusters_members {
                let present: Vec<String> = members
                    .iter()
                    .filter(|m| positions.contains_key(*m))
                    .cloned()
                    .collect();
                if present.len() < 3 {
                    continue;
                }
                for m in &present {
                    assigned.insert(m.clone());
                }
                unit_clusters.push(present);
            }
        }

        let shapes = self.circle_shapes_for_ids(ordered_ids);
        let mut clusters: Vec<Vec<String>> = unit_clusters.clone();
        if !shapes.is_empty() {
            let multi_shape = shapes.len() > 1;
            let mut by_shape: Vec<Vec<String>> = vec![Vec::new(); shapes.len()];
            for fid in ordered_ids {
                if !positions.contains_key(fid) || assigned.contains(fid) {
                    continue;
                }
                let mut best_idx: Option<usize> = None;
                let mut best_err = 999_999_999.0f64;
                for (si, shape) in shapes.iter().enumerate() {
                    let (err, _) = Self::circle_shape_metric(shape, positions[fid]);
                    if err < best_err {
                        best_err = err;
                        best_idx = Some(si);
                    }
                }
                if let Some(si) = best_idx {
                    let shape = shapes[si];
                    let radius = (shape.rx + shape.ry) * 0.5;
                    let limit = if multi_shape {
                        (radius * 0.15).max(16.0)
                    } else {
                        (radius * 0.22).max(24.0)
                    };
                    if best_err <= limit {
                        by_shape[si].push(fid.clone());
                        assigned.insert(fid.clone());
                    }
                }
            }
            for items in by_shape {
                if items.len() >= 3 {
                    clusters.push(items);
                }
            }
        }

        if clusters.len() <= 1 && unit_clusters.is_empty() {
            clusters = Self::infer_order_circle_segments(ordered_ids, &positions);
        }
        if clusters.len() <= 1 {
            return Vec::new();
        }

        let ordered_rank: HashMap<&str, usize> = ordered_ids
            .iter()
            .enumerate()
            .map(|(i, fid)| (fid.as_str(), i))
            .collect();
        for cluster in &mut clusters {
            cluster.retain(|fid| ordered_rank.contains_key(fid.as_str()));
            cluster.sort_by_key(|fid| ordered_rank[fid.as_str()]);
        }
        clusters.retain(|c| c.len() >= 2);
        if clusters.len() <= 1 {
            return Vec::new();
        }
        clusters.sort_by_key(|c| {
            c.iter()
                .map(|fid| {
                    ordered_rank
                        .get(fid.as_str())
                        .copied()
                        .unwrap_or(usize::MAX)
                })
                .min()
                .unwrap_or(usize::MAX)
        });

        let mut cluster_by_first: HashMap<usize, Vec<String>> = HashMap::new();
        for c in clusters {
            let first = c
                .iter()
                .map(|fid| {
                    ordered_rank
                        .get(fid.as_str())
                        .copied()
                        .unwrap_or(usize::MAX)
                })
                .min()
                .unwrap_or(usize::MAX);
            cluster_by_first.insert(first, c);
        }

        let mut segmented: Vec<Vec<String>> = Vec::new();
        let mut used: HashSet<String> = HashSet::new();
        for (i, fid) in ordered_ids.iter().enumerate() {
            if let Some(c) = cluster_by_first.get(&i) {
                let items: Vec<String> =
                    c.iter().filter(|id| !used.contains(*id)).cloned().collect();
                if !items.is_empty() {
                    for id in &items {
                        used.insert(id.clone());
                    }
                    segmented.push(items);
                }
                continue;
            }
            if !used.contains(fid) {
                used.insert(fid.clone());
                segmented.push(vec![fid.clone()]);
            }
        }
        for fid in ordered_ids {
            if !used.contains(fid) {
                used.insert(fid.clone());
                segmented.push(vec![fid.clone()]);
            }
        }
        segmented
    }

    /// Exact parity with `playback_engine.py::_direction_unified_anchor_theta`.
    fn direction_unified_anchor_theta(
        &self,
        first_segment: &[String],
        ordered_ids: &[String],
        clip: &ClipDoc,
    ) -> Option<f64> {
        if first_segment.len() < 3 {
            return None;
        }
        let positions = self.fixture_positions_for_ids(first_segment, Some(clip), true);
        if first_segment.iter().any(|fid| !positions.contains_key(fid)) {
            return None;
        }
        let scope_coords: Vec<[f64; 2]> = first_segment.iter().map(|fid| positions[fid]).collect();
        if Self::matrix_like_points(&scope_coords) {
            return None;
        }
        let prefer_shapes = !Self::clip_has_complete_spatial_snapshot(clip, first_segment);
        let reference =
            self.fit_circle_reference_for_ids(first_segment, &positions, prefer_shapes, false)?;
        let anchor_set: HashSet<&str> = first_segment.iter().map(String::as_str).collect();
        let anchor_fid = ordered_ids
            .first()
            .filter(|fid| anchor_set.contains(fid.as_str()))
            .unwrap_or(&first_segment[0]);
        let (_, theta) = Self::circle_shape_metric(&reference, positions[anchor_fid]);
        Some(theta)
    }

    /// Exact parity with `playback_engine.py::_sequential_fixture_group_data` (8385-8527).
    #[must_use]
    pub fn assign_fixture_groups_spatial(
        &self,
        clip: &ClipDoc,
        local_fixture_ids: &[String],
        ordered_ids: &[String],
        direction: &str,
        group_count: usize,
        resolved_base_order: &[String],
    ) -> GroupAssignment {
        let k = local_fixture_ids.len();
        let total = ordered_ids.len();
        let dir = normalize_clip_direction(direction);
        if total == 0 || k == 0 {
            return assign_element_groups(clip, &dir, k, None);
        }
        let gc = group_count.max(1).min(total.max(1));
        let overrides = overrides_map_for_clip(&clip.sequential.fade_group_direction_overrides, gc);
        let mirror = clip.sequential.fade_group_mirror;
        let interleave = clip.sequential.fade_group_interleave;
        let scope = self.resolve_scope(clip);

        let segments: Vec<Vec<String>> = if scope == SpatialScope::Global {
            vec![ordered_ids.to_vec()]
        } else {
            let segs = self.shape_aware_order_segments_for_fade(ordered_ids, clip);
            if segs.is_empty() {
                vec![ordered_ids.to_vec()]
            } else {
                segs
            }
        };

        let anchor_theta = if scope != SpatialScope::Global && segments.len() > 1 {
            self.direction_unified_anchor_theta(&segments[0], ordered_ids, clip)
        } else {
            None
        };

        let group_shares: Vec<usize> = if scope == SpatialScope::Global || segments.len() <= 1 {
            vec![gc]
        } else if gc < segments.len() {
            vec![1; segments.len()]
        } else {
            let base_share = gc / segments.len();
            let rem = gc % segments.len();
            (0..segments.len())
                .map(|si| base_share + usize::from(si < rem))
                .collect()
        };

        let ordered_set: HashSet<&str> = ordered_ids.iter().map(String::as_str).collect();
        let mut meta: HashMap<String, (usize, f32, usize)> = HashMap::with_capacity(total);
        let mut group_start = 0usize;

        for (si, segment) in segments.iter().enumerate() {
            let ids_in_seg: Vec<String> = segment
                .iter()
                .filter(|fid| ordered_set.contains(fid.as_str()))
                .cloned()
                .collect();
            if ids_in_seg.is_empty() {
                continue;
            }
            let scope_ids: &[String] = if scope == SpatialScope::Global {
                ordered_ids
            } else {
                &ids_in_seg
            };
            let ordered_seg = self.order_fixture_ids_for_direction(
                &ids_in_seg,
                &dir,
                clip,
                scope_ids,
                anchor_theta,
                resolved_base_order,
            );
            let local_gc = group_shares[si].min(ordered_seg.len()).max(1);
            let seg_indices: Vec<usize> = (0..ordered_seg.len()).collect();
            for gi in 0..local_gc {
                let member_idx = group_members(&seg_indices, local_gc, gi, interleave);
                if member_idx.is_empty() {
                    continue;
                }
                let member_ids: Vec<String> = member_idx
                    .into_iter()
                    .map(|idx| ordered_seg[idx].clone())
                    .collect();
                let g_global = group_start + gi;
                let g_dir = overrides.get(&g_global).map(String::as_str).unwrap_or(&dir);
                let mut pos = self.direction_positions_for_fixture_ids(
                    &member_ids,
                    g_dir,
                    clip,
                    scope_ids,
                    None,
                    resolved_base_order,
                );
                pos = mirror_positions(&pos, g_global, mirror);
                let mlen = member_ids.len();
                for (rank, fid) in member_ids.into_iter().enumerate() {
                    meta.insert(fid, (g_global, pos[rank], mlen));
                }
            }
            group_start += group_shares[si];
        }

        let mut group_idx = Vec::with_capacity(k);
        let mut group_pos = Vec::with_capacity(k);
        let mut group_size = Vec::with_capacity(k);
        for fid in local_fixture_ids {
            let Some(&(g, p, sz)) = meta.get(fid) else {
                return assign_element_groups(clip, &dir, k, None);
            };
            group_idx.push(g);
            group_pos.push(p);
            group_size.push(sz.max(1) as f32);
        }
        GroupAssignment {
            group_idx,
            group_pos,
            group_size,
            group_count: gc,
        }
    }

    /// Compute global `source_order` and per-fixture `source_order_by_id` for sequential remapping
    /// (`playback_engine.py:4022-4054`).
    #[must_use]
    pub fn compute_sequential_source_order(
        &self,
        clip: &ClipDoc,
        ordered_ids: &[String],
        direction: &str,
        valid_ids: &HashSet<&str>,
        resolved_base_order: &[String],
    ) -> (Vec<String>, HashMap<String, Vec<String>>) {
        let scope = self.resolve_scope(clip);
        let order_segments: Vec<Vec<String>> = if scope == SpatialScope::Global {
            vec![ordered_ids.to_vec()]
        } else {
            let segs = self.shape_aware_order_segments_for_fade(ordered_ids, clip);
            if segs.is_empty() {
                vec![ordered_ids.to_vec()]
            } else {
                segs
            }
        };
        let mut source_order = Vec::new();
        let mut source_order_by_id: HashMap<String, Vec<String>> = HashMap::new();
        for segment in &order_segments {
            let seg_ids: Vec<String> = segment
                .iter()
                .filter(|fid| valid_ids.contains(fid.as_str()))
                .cloned()
                .collect();
            if seg_ids.is_empty() {
                continue;
            }
            let scope_ids: &[String] = if scope == SpatialScope::Global {
                ordered_ids
            } else {
                &seg_ids
            };
            let seg_order: Vec<String> = self
                .order_fixture_ids_for_direction(
                    &seg_ids,
                    direction,
                    clip,
                    scope_ids,
                    None,
                    resolved_base_order,
                )
                .into_iter()
                .filter(|fid| valid_ids.contains(fid.as_str()))
                .collect();
            if seg_order.is_empty() {
                continue;
            }
            source_order.extend(seg_order.iter().cloned());
            for fid in seg_ids {
                source_order_by_id.insert(fid, seg_order.clone());
            }
        }
        (source_order, source_order_by_id)
    }
}
