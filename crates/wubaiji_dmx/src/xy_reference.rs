//! Pure-Rust TopView XY sync-reference 2D motor rotation & Z-axis baseline transform.
//!
//! Exact bit-for-bit parity with legacy `src/engine/xy_reference.py`:
//! - `build_xy_reference_map_from_project_json` parses `topview_state.xy_reference_by_fixture`,
//!   `xy_reference_global_angle_deg`, `z_angle_deg`, `fixture_defs`, and `fixtures`.
//! - `apply_xy_reference_to_physical` / `apply_xy_reference_to_virtual` apply exact 8-bit/16-bit
//!   logical motor rotation (`round_ties_even`), `< 1.0` radius + zero-frame idle protection,
//!   `uniform_world`, `x_only_align`, and `_reachable_z_equivalent` Z-axis baseline mapping.

use std::collections::HashMap;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::DMX_CHANNELS;
use crate::error::DmxError;

const LOGICAL_CENTER: f64 = 128.0;
const DEFAULT_Z_MIN_DEG: f64 = -180.0;
const DEFAULT_Z_MAX_DEG: f64 = 180.0;

/// Single fixture XY/Z sync-reference descriptor matching legacy `XYReference`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct XyReferenceSpec {
    pub fixture_id: String,
    pub universe: u32,
    pub x_addr: usize,
    pub y_addr: usize,
    #[serde(default)]
    pub x_fine_addr: Option<usize>,
    #[serde(default)]
    pub y_fine_addr: Option<usize>,
    #[serde(default)]
    pub angle_deg: f64,
    #[serde(default)]
    pub base_angle_deg: f64,
    #[serde(default = "default_one")]
    pub y_axis_sign: f64,
    #[serde(default)]
    pub z_addr: Option<usize>,
    #[serde(default)]
    pub z_fine_addr: Option<usize>,
    #[serde(default = "default_z_min")]
    pub z_min_deg: f64,
    #[serde(default = "default_z_max")]
    pub z_max_deg: f64,
    #[serde(default)]
    pub z_angle_deg: f64,
    #[serde(default)]
    pub uniform_world: bool,
    #[serde(skip)]
    cos_rad: Option<f64>,
    #[serde(skip)]
    sin_rad: Option<f64>,
}

const fn default_one() -> f64 {
    1.0
}
const fn default_z_min() -> f64 {
    DEFAULT_Z_MIN_DEG
}
const fn default_z_max() -> f64 {
    DEFAULT_Z_MAX_DEG
}

impl XyReferenceSpec {
    /// Precompute static `(cos_rad, sin_rad)` trig cache matching legacy `build_xy_reference_map`.
    pub fn precompute(&mut self) {
        if self.base_angle_deg.is_finite() && self.angle_deg.is_finite() {
            let rad = if self.uniform_world {
                (self.base_angle_deg - self.angle_deg).to_radians()
            } else {
                self.angle_deg.to_radians()
            };
            self.cos_rad = Some(rad.cos());
            self.sin_rad = Some(rad.sin());
        } else {
            self.cos_rad = None;
            self.sin_rad = None;
        }
    }
}

fn normalize_channel_key(raw: &str) -> String {
    let key = raw.trim().to_ascii_lowercase().replace(['-', ' '], "_");
    match key.as_str() {
        "pan" | "x" | "x_axis" | "axis_x" | "motor_pan" | "pan_coarse" | "motor_x_coarse" => {
            "motor_x".to_owned()
        }
        "tilt" | "y" | "y_axis" | "axis_y" | "motor_tilt" | "tilt_coarse" | "motor_y_coarse" => {
            "motor_y".to_owned()
        }
        "pan_fine" | "motor_pan_fine" | "motor_x_fine" => "motor_x_fine".to_owned(),
        "tilt_fine" | "motor_tilt_fine" | "motor_y_fine" => "motor_y_fine".to_owned(),
        "yaw" | "rotation" | "z" | "z_axis" | "motor_yaw" | "motor_z_coarse" => {
            "motor_z".to_owned()
        }
        "yaw_fine" | "rotation_fine" | "z_fine" | "motor_yaw_fine" | "motor_z_fine" => {
            "motor_z_fine".to_owned()
        }
        _ => key,
    }
}

fn channel_key_from_value(val: &Value) -> String {
    if let Some(s) = val.as_str() {
        return normalize_channel_key(s);
    }
    if let Some(obj) = val.as_object() {
        for field in ["value", "ch_type", "type"] {
            if let Some(s) = obj.get(field).and_then(Value::as_str) {
                return normalize_channel_key(s);
            }
        }
    }
    String::new()
}

fn value_as_f64(val: Option<&Value>, default: f64) -> f64 {
    match val {
        Some(Value::Number(n)) => n.as_f64().unwrap_or(default),
        Some(Value::String(s)) => s.trim().parse::<f64>().unwrap_or(default),
        Some(Value::Bool(b)) => {
            if *b {
                1.0
            } else {
                0.0
            }
        }
        _ => default,
    }
}

fn value_as_i64(val: Option<&Value>, default: i64) -> i64 {
    match val {
        Some(Value::Number(n)) => n
            .as_i64()
            .or_else(|| n.as_f64().map(|f| f as i64))
            .unwrap_or(default),
        Some(Value::String(s)) => s.trim().parse::<i64>().unwrap_or(default),
        _ => default,
    }
}

fn is_sync_mode(val: Option<&Value>) -> bool {
    let Some(s) = val.and_then(Value::as_str) else {
        return false;
    };
    matches!(
        s.trim().to_ascii_lowercase().as_str(),
        "sync" | "synced" | "synchronized" | "sync_mode"
    )
}

/// Build per-universe `XyReferenceSpec` map directly from a `.dmxt` project JSON payload.
///
/// Exact parity with legacy `src/engine/xy_reference.py::build_xy_reference_map`.
pub fn build_xy_reference_map_from_project_json(
    project_json: &[u8],
) -> Result<HashMap<u32, Vec<XyReferenceSpec>>, DmxError> {
    let root: Value = serde_json::from_slice(project_json)?;
    let state = root
        .get("topview_state")
        .filter(|v| !v.is_null())
        .or_else(|| {
            root.get("substores")
                .and_then(|s| s.get("topview_state"))
                .filter(|v| !v.is_null())
        })
        .or_else(|| {
            root.get("metadata")
                .and_then(|m| m.get("topview_state"))
                .filter(|v| !v.is_null())
        });
    let Some(state_obj) = state.and_then(Value::as_object) else {
        return Ok(HashMap::new());
    };
    let state_extra = state_obj.get("extra").and_then(Value::as_object);
    let get_state_field = |key: &str| -> Option<&Value> {
        state_obj.get(key).filter(|v| !v.is_null()).or_else(|| {
            state_extra
                .and_then(|ex| ex.get(key))
                .filter(|v| !v.is_null())
        })
    };
    let Some(raw_refs) = get_state_field("xy_reference_by_fixture").and_then(Value::as_object)
    else {
        return Ok(HashMap::new());
    };
    if raw_refs.is_empty() {
        return Ok(HashMap::new());
    }

    let global_adjust_deg = value_as_f64(get_state_field("xy_reference_global_angle_deg"), 0.0);
    let global_z_angle = get_state_field("z_angle_deg");

    let defs_arr = root
        .get("fixture_defs")
        .or_else(|| root.get("fixture_profiles"))
        .and_then(Value::as_array);
    let mut defs_by_id: HashMap<&str, &Value> = HashMap::new();
    if let Some(arr) = defs_arr {
        for fd in arr {
            if let Some(id) = fd.get("id").and_then(Value::as_str)
                && !id.is_empty()
            {
                defs_by_id.insert(id, fd);
            }
        }
    }

    let Some(fixtures) = root.get("fixtures").and_then(Value::as_array) else {
        return Ok(HashMap::new());
    };

    let mut by_universe: HashMap<u32, Vec<XyReferenceSpec>> = HashMap::new();
    for fi in fixtures {
        let Some(fid) = fi.get("id").and_then(Value::as_str) else {
            continue;
        };
        if fid.is_empty() {
            continue;
        }
        let Some(cfg) = raw_refs.get(fid).and_then(Value::as_object) else {
            continue;
        };
        if !is_sync_mode(cfg.get("mode")) {
            continue;
        }
        let def_id = fi.get("def_id").and_then(Value::as_str).unwrap_or("");
        let fd = defs_by_id.get(def_id).copied();
        let mut offsets: HashMap<String, usize> = HashMap::new();
        if let Some(channels) = fd.and_then(|d| d.get("channels")).and_then(Value::as_array) {
            for (idx, ch_val) in channels.iter().enumerate() {
                let key = channel_key_from_value(ch_val);
                if !key.is_empty() {
                    offsets.entry(key).or_insert(idx);
                }
            }
        }

        let Some(&x_off) = offsets.get("motor_x") else {
            continue;
        };
        let has_y = offsets.contains_key("motor_y");
        let x_only = !has_y
            && cfg
                .get("x_only_align")
                .and_then(Value::as_bool)
                .unwrap_or(false);
        if !has_y && !x_only {
            continue;
        }

        let uni_i = value_as_i64(fi.get("universe"), 1);
        if uni_i <= 0 {
            continue;
        }
        let uni = uni_i as u32;
        let start_i = value_as_i64(fi.get("start_channel"), 1) - 1;
        if start_i < 0 {
            continue;
        }
        let start = start_i as usize;
        let x_addr = start + x_off;
        let y_addr = if x_only {
            x_addr
        } else {
            start + offsets["motor_y"]
        };
        if x_addr >= DMX_CHANNELS || y_addr >= DMX_CHANNELS {
            continue;
        }

        let x_fine_addr = offsets
            .get("motor_x_fine")
            .map(|&off| start + off)
            .filter(|&a| a < DMX_CHANNELS);
        let y_fine_addr = if x_only {
            x_fine_addr
        } else {
            offsets
                .get("motor_y_fine")
                .map(|&off| start + off)
                .filter(|&a| a < DMX_CHANNELS)
        };

        let z_addr = offsets
            .get("motor_z")
            .map(|&off| start + off)
            .filter(|&a| a < DMX_CHANNELS);
        let z_fine_addr = if z_addr.is_some() {
            offsets
                .get("motor_z_fine")
                .map(|&off| start + off)
                .filter(|&a| a < DMX_CHANNELS)
        } else {
            None
        };

        let mut z_min_deg = DEFAULT_Z_MIN_DEG;
        let mut z_max_deg = DEFAULT_Z_MAX_DEG;
        if z_addr.is_some()
            && let Some(rng) = fd
                .and_then(|d| d.get("motor_ranges"))
                .and_then(|mr| mr.get("motor_z"))
                .and_then(Value::as_array)
            && rng.len() >= 2
        {
            let lo = value_as_f64(rng.first(), DEFAULT_Z_MIN_DEG);
            let hi = value_as_f64(rng.get(1), DEFAULT_Z_MAX_DEG);
            if hi > lo {
                z_min_deg = lo;
                z_max_deg = hi;
            }
        }

        let z_angle_deg = value_as_f64(global_z_angle.or_else(|| cfg.get("z_angle_deg")), 0.0)
            + global_adjust_deg;

        let uniform_world = cfg
            .get("uniform_world_angle")
            .and_then(Value::as_bool)
            .unwrap_or(false)
            && (z_addr.is_some() || x_only);

        let (base_angle_deg, angle_deg) = if cfg.contains_key("physical_angle_deg")
            || cfg.contains_key("compensation_angle_deg")
        {
            let base = value_as_f64(
                cfg.get("physical_angle_deg")
                    .or_else(|| cfg.get("compensation_angle_deg")),
                0.0,
            );
            let ang = (if uniform_world { 0.0 } else { base })
                + value_as_f64(cfg.get("angle_offset_deg"), 0.0)
                + global_adjust_deg;
            (base, ang)
        } else if cfg.contains_key("base_angle_deg") || cfg.contains_key("angle") {
            let base = value_as_f64(cfg.get("base_angle_deg").or_else(|| cfg.get("angle")), 0.0);
            let ang = (if uniform_world { 0.0 } else { base })
                + value_as_f64(cfg.get("angle_offset_deg"), 0.0)
                + global_adjust_deg;
            (base, ang)
        } else if cfg.contains_key("angle_deg") {
            let base = value_as_f64(cfg.get("angle_deg"), 0.0);
            (base, base)
        } else if cfg.contains_key("angle_offset_deg") {
            (
                0.0,
                value_as_f64(cfg.get("angle_offset_deg"), 0.0) + global_adjust_deg,
            )
        } else {
            (0.0, global_adjust_deg)
        };

        let y_axis_sign = if value_as_f64(cfg.get("y_axis_sign"), 1.0) < 0.0 {
            -1.0
        } else {
            1.0
        };

        let mut spec = XyReferenceSpec {
            fixture_id: fid.to_owned(),
            universe: uni,
            x_addr,
            y_addr,
            x_fine_addr,
            y_fine_addr,
            angle_deg,
            base_angle_deg,
            y_axis_sign,
            z_addr,
            z_fine_addr,
            z_min_deg,
            z_max_deg,
            z_angle_deg,
            uniform_world,
            cos_rad: None,
            sin_rad: None,
        };
        spec.precompute();
        by_universe.entry(uni).or_default().push(spec);
    }

    Ok(by_universe)
}

#[inline]
fn read_axis_logical(
    data: &[u8; DMX_CHANNELS],
    coarse_addr: usize,
    fine_addr: Option<usize>,
) -> f64 {
    let coarse = usize::from(data[coarse_addr]);
    match fine_addr {
        None => coarse as f64,
        Some(fa) => {
            let fine = usize::from(data[fa]);
            (((coarse << 8) + fine) as f64) / 256.0
        }
    }
}

#[inline]
fn logical_to_16bit_pair(value: f64) -> (u8, u8) {
    let logical = value.clamp(0.0, 255.0);
    let v16 = if logical >= 255.0 {
        u16::MAX
    } else {
        (logical * 256.0).round_ties_even().clamp(0.0, 65_535.0) as u16
    };
    (((v16 >> 8) & 0xFF) as u8, (v16 & 0xFF) as u8)
}

#[inline]
fn write_axis_logical(
    data: &mut [u8; DMX_CHANNELS],
    coarse_addr: usize,
    fine_addr: Option<usize>,
    value: f64,
) {
    let logical = value.clamp(0.0, 255.0);
    match fine_addr {
        None => {
            data[coarse_addr] = logical.round_ties_even().clamp(0.0, 255.0) as u8;
        }
        Some(fa) => {
            let (coarse, fine) = logical_to_16bit_pair(logical);
            data[coarse_addr] = coarse;
            data[fa] = fine;
        }
    }
}

fn reachable_z_equivalent(angle: f64, base: f64, minimum: f64, maximum: f64) -> f64 {
    if !(-180.0..=180.0).contains(&base) {
        return angle;
    }
    if !(angle.is_finite() && minimum.is_finite() && maximum.is_finite()) || minimum > maximum {
        return angle;
    }
    if (minimum..=maximum).contains(&angle) {
        return angle;
    }
    let first = ((minimum - angle) / 360.0).ceil();
    let last = ((maximum - angle) / 360.0).floor();
    if first <= last {
        angle + 360.0 * first.max(last.min(0.0))
    } else {
        angle
    }
}

fn apply_z_output(out: &mut [u8; DMX_CHANNELS], spec: &XyReferenceSpec, to_virtual: bool) {
    if to_virtual {
        return;
    }
    let Some(z_addr) = spec.z_addr else {
        return;
    };
    let z_cur = read_axis_logical(out, z_addr, spec.z_fine_addr);
    if (z_cur - LOGICAL_CENTER).abs() < 1.0e-9 || (z_cur as i64) == 0 {
        let raw_motor_angle = spec.z_angle_deg - spec.base_angle_deg;
        let motor_angle = reachable_z_equivalent(
            raw_motor_angle,
            spec.base_angle_deg,
            spec.z_min_deg,
            spec.z_max_deg,
        );
        let span = (spec.z_max_deg - spec.z_min_deg).max(1.0e-9);
        let logical = (((motor_angle - spec.z_min_deg) / span) * 255.0).clamp(0.0, 255.0);
        write_axis_logical(out, z_addr, spec.z_fine_addr, logical);
    }
}

fn apply_xy_reference_rotation(
    frame: &[u8; DMX_CHANNELS],
    refs: &[XyReferenceSpec],
    to_virtual: bool,
) -> [u8; DMX_CHANNELS] {
    if refs.is_empty() {
        return *frame;
    }
    let mut out = *frame;
    for spec in refs {
        if spec.x_addr >= DMX_CHANNELS || spec.y_addr >= DMX_CHANNELS {
            continue;
        }
        let x = read_axis_logical(&out, spec.x_addr, spec.x_fine_addr);
        let y = if spec.x_addr == spec.y_addr {
            LOGICAL_CENTER
        } else {
            read_axis_logical(&out, spec.y_addr, spec.y_fine_addr)
        };
        let dx = x - LOGICAL_CENTER;
        let dy = y - LOGICAL_CENTER;

        let (c, s) = match (spec.cos_rad, spec.sin_rad) {
            (Some(c), Some(s)) => (c, s),
            _ => {
                if !(spec.base_angle_deg.is_finite() && spec.angle_deg.is_finite()) {
                    continue;
                }
                let rad = if spec.uniform_world {
                    (spec.base_angle_deg - spec.angle_deg).to_radians()
                } else {
                    spec.angle_deg.to_radians()
                };
                (rad.cos(), rad.sin())
            }
        };
        let y_sign = if spec.y_axis_sign < 0.0 { -1.0 } else { 1.0 };

        let is_zero_frame = (x as i64) == 0 && ((y as i64) == 0 || spec.x_addr == spec.y_addr);
        if dx.hypot(dy) < 1.0 || is_zero_frame {
            if !to_virtual {
                write_axis_logical(&mut out, spec.x_addr, spec.x_fine_addr, LOGICAL_CENTER);
                if spec.x_addr != spec.y_addr {
                    write_axis_logical(&mut out, spec.y_addr, spec.y_fine_addr, LOGICAL_CENTER);
                }
                apply_z_output(&mut out, spec, to_virtual);
            }
            continue;
        }

        let (next_x, next_y) = if to_virtual {
            (dx * c - dy * y_sign * s, dx * s + dy * y_sign * c)
        } else {
            (dx * c + dy * s, y_sign * (-dx * s + dy * c))
        };
        write_axis_logical(
            &mut out,
            spec.x_addr,
            spec.x_fine_addr,
            LOGICAL_CENTER + next_x,
        );
        if spec.x_addr != spec.y_addr {
            write_axis_logical(
                &mut out,
                spec.y_addr,
                spec.y_fine_addr,
                LOGICAL_CENTER + next_y,
            );
        }
        apply_z_output(&mut out, spec, to_virtual);
    }
    out
}

/// Map virtual TopView XY axes + Z baseline to physical DMX slots (`clip_freeze = false` transform).
#[must_use]
pub fn apply_xy_reference_to_physical(
    frame: &[u8; DMX_CHANNELS],
    refs: &[XyReferenceSpec],
) -> [u8; DMX_CHANNELS] {
    apply_xy_reference_rotation(frame, refs, false)
}

/// Map physical DMX motor axes back to TopView virtual XY axes.
#[must_use]
pub fn apply_xy_reference_to_virtual(
    frame: &[u8; DMX_CHANNELS],
    refs: &[XyReferenceSpec],
) -> [u8; DMX_CHANNELS] {
    apply_xy_reference_rotation(frame, refs, true)
}
