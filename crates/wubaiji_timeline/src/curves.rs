//! Bit-exact 32-subdivision monotonic cubic Bezier curve evaluation and pure-Rust replacements
//! for the 3 legacy Numba `@njit` kernels (`rdp`, `catmull_rom`, and `motor_path::_slew_clamp`).

use std::collections::HashMap;

use serde::{Deserialize, Serialize};

use crate::error::TimelineError;

/// Fixed Bezier subdivision count matching legacy `models._eval_segment` bit-for-bit.
pub const BEZIER_SUBDIV: usize = 32;

const GEOM_EPS: f64 = 1.0e-12;

/// Single 2D transfer curve control point with optional monotonic cubic Bezier handles.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct CurvePoint {
    pub x: f64,
    pub y: f64,
    #[serde(default)]
    pub c1x: Option<f64>,
    #[serde(default)]
    pub c1y: Option<f64>,
    #[serde(default)]
    pub c2x: Option<f64>,
    #[serde(default)]
    pub c2y: Option<f64>,
}

impl CurvePoint {
    /// Construct a linear curve point with no Bezier handles.
    #[must_use]
    pub const fn linear(x: f64, y: f64) -> Self {
        Self {
            x,
            y,
            c1x: None,
            c1y: None,
            c2x: None,
            c2y: None,
        }
    }
}

/// XY transfer / delay easing curve matching `domain/effects.py::CurveMapping`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CurveMapping {
    #[serde(default = "default_curve_points")]
    pub points: Vec<CurvePoint>,
    #[serde(default = "default_manual_source")]
    pub source: String,
    #[serde(default)]
    pub expression: String,
    #[serde(default)]
    pub expression_parameters: HashMap<String, f64>,
}

fn default_curve_points() -> Vec<CurvePoint> {
    vec![
        CurvePoint::linear(0.0, 0.0),
        CurvePoint::linear(255.0, 255.0),
    ]
}

fn default_manual_source() -> String {
    "manual".to_owned()
}

impl Default for CurveMapping {
    fn default() -> Self {
        Self {
            points: default_curve_points(),
            source: default_manual_source(),
            expression: String::new(),
            expression_parameters: HashMap::new(),
        }
    }
}

impl CurveMapping {
    /// Evaluate this mapping at scalar coordinate `x`.
    #[must_use]
    pub fn evaluate(&self, x: f64) -> f64 {
        evaluate_curve_scalar(&self.points, x)
    }

    /// Build a 256-entry normalized `[0.0, 1.0]` delay ease lookup table matching
    /// `PlaybackEngine._seq_delay_ease_lut`.
    #[must_use]
    pub fn to_unit_lut_256(&self) -> [f32; 256] {
        let mut lut = [0.0f32; 256];
        for (i, slot) in lut.iter_mut().enumerate() {
            let y = evaluate_curve_scalar(&self.points, i as f64) as f32;
            *slot = if y.is_finite() {
                (y / 255.0).clamp(0.0, 1.0)
            } else {
                0.0
            };
        }
        lut
    }
}

#[inline]
fn bezier_coord(t: f64, p0: f64, p1: f64, p2: f64, p3: f64) -> f64 {
    let u = 1.0 - t;
    u * u * u * p0 + 3.0 * u * u * t * p1 + 3.0 * u * t * t * p2 + t * t * t * p3
}

#[inline]
fn mono_ctrl_x(x0: f64, c2x: f64, c1x: f64, x1: f64) -> (f64, f64) {
    let (lo, hi) = if x0 <= x1 { (x0, x1) } else { (x1, x0) };
    let a = c2x.max(lo).min(hi);
    let b = c1x.max(a).min(hi);
    (a, b)
}

#[inline]
fn eval_curve_segment(p0: CurvePoint, p1: CurvePoint, x: f64) -> f64 {
    let (x0, y0) = (p0.x, p0.y);
    let (x1, y1) = (p1.x, p1.y);
    let has_out = p0.c2x.is_some() || p0.c2y.is_some();
    let has_in = p1.c1x.is_some() || p1.c1y.is_some();
    if !has_out && !has_in {
        let t = if x1 != x0 { (x - x0) / (x1 - x0) } else { 0.0 };
        return y0 + t * (y1 - y0);
    }
    let raw_c2x = p0.c2x.unwrap_or(x0);
    let c2y = p0.c2y.unwrap_or(y0);
    let raw_c1x = p1.c1x.unwrap_or(x1);
    let c1y = p1.c1y.unwrap_or(y1);
    let (c2x, c1x) = mono_ctrl_x(x0, raw_c2x, raw_c1x, x1);

    let mut seg_x = [0.0f64; BEZIER_SUBDIV + 1];
    let mut seg_y = [0.0f64; BEZIER_SUBDIV + 1];
    for k in 0..=BEZIER_SUBDIV {
        let tk = (k as f64) / (BEZIER_SUBDIV as f64);
        seg_x[k] = bezier_coord(tk, x0, c2x, c1x, x1);
        seg_y[k] = bezier_coord(tk, y0, c2y, c1y, y1);
    }
    for k in 0..BEZIER_SUBDIV {
        let xk = seg_x[k];
        let xk1 = seg_x[k + 1];
        if xk <= x && x <= xk1 {
            let frac = if xk1 != xk {
                (x - xk) / (xk1 - xk)
            } else {
                0.0
            };
            return seg_y[k] + frac * (seg_y[k + 1] - seg_y[k]);
        }
    }
    seg_y[BEZIER_SUBDIV]
}

/// Bit-exact 32-subdivision monotonic cubic Bezier / linear scalar curve evaluation matching
/// `src/wubaiji/domain/effects.py::CurveMapping.evaluate`.
#[must_use]
pub fn evaluate_curve_scalar(points: &[CurvePoint], x: f64) -> f64 {
    let Some(first) = points.first() else {
        return 0.0;
    };
    let last = points[points.len() - 1];
    if x <= first.x {
        return first.y;
    }
    if x >= last.x {
        return last.y;
    }
    for win in points.windows(2) {
        let (p0, p1) = (win[0], win[1]);
        if p0.x <= x && x <= p1.x {
            return eval_curve_segment(p0, p1, x);
        }
    }
    0.0
}

/// Batch `f64` curve evaluation across `xs`.
#[must_use]
pub fn evaluate_curve_batch(points: &[CurvePoint], xs: &[f64]) -> Vec<f64> {
    let mut out = Vec::with_capacity(xs.len());
    for &x in xs {
        out.push(evaluate_curve_scalar(points, x));
    }
    out
}

/// Batch little-endian `f64` byte-buffer curve evaluation for zero-overhead FFI / PyO3 calls.
pub fn evaluate_curve_batch_bytes(
    points: &[CurvePoint],
    xs_le_bytes: &[u8],
) -> Result<Vec<u8>, TimelineError> {
    if xs_le_bytes.len() % 8 != 0 {
        return Err(TimelineError::InvalidArgument(format!(
            "xs byte length {} is not a multiple of 8",
            xs_le_bytes.len()
        )));
    }
    let mut out = Vec::with_capacity(xs_le_bytes.len());
    for chunk in xs_le_bytes.chunks_exact(8) {
        let x = f64::from_le_bytes([
            chunk[0], chunk[1], chunk[2], chunk[3], chunk[4], chunk[5], chunk[6], chunk[7],
        ]);
        out.extend_from_slice(&evaluate_curve_scalar(points, x).to_le_bytes());
    }
    Ok(out)
}

// ---------------------------------------------------------------------------
// Native Rust replacements for the 3 legacy Numba @njit loops
// ---------------------------------------------------------------------------

#[inline]
#[allow(clippy::too_many_arguments)]
fn rdp_seg_far(
    xs: &[f64],
    ys: &[f64],
    ax: f64,
    ay: f64,
    dx: f64,
    dy: f64,
    seg2: f64,
    start: usize,
    end: usize,
) -> (f64, usize) {
    let mut dmax = -1.0f64;
    let mut didx = start;
    for j in (start + 1)..end {
        let mx = xs[j];
        let my = ys[j];
        let dd = if seg2 <= GEOM_EPS {
            (mx - ax).hypot(my - ay)
        } else {
            let t = (((mx - ax) * dx + (my - ay) * dy) / seg2).clamp(0.0, 1.0);
            ((mx - ax) - t * dx).hypot((my - ay) - t * dy)
        };
        if dd > dmax {
            dmax = dd;
            didx = j;
        }
    }
    (dmax, didx)
}

/// Native replacement for `route_animator/track_smooth_numba.py::_rdp_keep_kernel`.
///
/// Preserves the exact LIFO stack traversal order and first-maximum tie-breaking (`dd > dmax`).
pub fn rdp_keep_mask(xs: &[f64], ys: &[f64], eps: f64) -> Result<Vec<bool>, TimelineError> {
    if xs.len() != ys.len() {
        return Err(TimelineError::InvalidArgument(format!(
            "rdp_keep_mask length mismatch: xs={} ys={}",
            xs.len(),
            ys.len()
        )));
    }
    let n = xs.len();
    if n == 0 {
        return Ok(Vec::new());
    }
    if n < 3 || eps <= 0.0 || !eps.is_finite() {
        return Ok(vec![true; n]);
    }
    let mut keep = vec![false; n];
    keep[0] = true;
    keep[n - 1] = true;
    let mut stack = Vec::with_capacity(n.min(1024) + 2);
    stack.push((0usize, n - 1));
    while let Some((start, end)) = stack.pop() {
        if end <= start + 1 {
            continue;
        }
        let ax = xs[start];
        let ay = ys[start];
        let dx = xs[end] - ax;
        let dy = ys[end] - ay;
        let seg2 = dx * dx + dy * dy;
        let (dmax, didx) = rdp_seg_far(xs, ys, ax, ay, dx, dy, seg2, start, end);
        if dmax > eps {
            keep[didx] = true;
            stack.push((start, didx));
            stack.push((didx, end));
        }
    }
    Ok(keep)
}

/// Open-chain Euclidean Ramer-Douglas-Peucker simplification matching `track_smooth.rdp`.
#[must_use]
pub fn rdp_simplify(pts: &[[f64; 2]], eps: f64) -> Vec<[f64; 2]> {
    if pts.len() < 3 || eps <= 0.0 || !eps.is_finite() {
        return pts.to_vec();
    }
    let xs: Vec<f64> = pts.iter().map(|p| p[0]).collect();
    let ys: Vec<f64> = pts.iter().map(|p| p[1]).collect();
    let Ok(keep) = rdp_keep_mask(&xs, &ys, eps) else {
        return pts.to_vec();
    };
    pts.iter()
        .zip(keep)
        .filter_map(|(&p, k)| k.then_some(p))
        .collect()
}

/// Closed-loop RDP matching `track_smooth.rdp_closed`: breaks at the vertex farthest from centroid.
#[must_use]
pub fn rdp_simplify_closed(pts: &[[f64; 2]], eps: f64) -> Vec<[f64; 2]> {
    if pts.len() < 3 {
        return pts.to_vec();
    }
    let first = pts[0];
    let last = pts[pts.len() - 1];
    let loop_slice = if (last[0] - first[0]).hypot(last[1] - first[1]) < 1.0e-9 {
        &pts[..pts.len() - 1]
    } else {
        pts
    };
    if loop_slice.len() < 3 {
        return loop_slice.to_vec();
    }
    let inv_n = 1.0 / (loop_slice.len() as f64);
    let cx: f64 = loop_slice.iter().map(|p| p[0]).sum::<f64>() * inv_n;
    let cy: f64 = loop_slice.iter().map(|p| p[1]).sum::<f64>() * inv_n;
    let mut far = 0usize;
    let mut far_d = -1.0f64;
    for (i, p) in loop_slice.iter().enumerate() {
        let d = (p[0] - cx) * (p[0] - cx) + (p[1] - cy) * (p[1] - cy);
        if d > far_d {
            far_d = d;
            far = i;
        }
    }
    let mut rotated = Vec::with_capacity(loop_slice.len());
    rotated.extend_from_slice(&loop_slice[far..]);
    rotated.extend_from_slice(&loop_slice[..far]);
    rdp_simplify(&rotated, eps)
}

/// Vertical-deviation RDP matching `ui/trajectory_reduce.py::reduce_recorded_samples`.
#[must_use]
pub fn rdp_reduce_vertical(samples: &[[f64; 2]], eps: f64) -> Vec<[f64; 2]> {
    let n = samples.len();
    if n < 3 || eps <= 0.0 || !eps.is_finite() {
        return samples.to_vec();
    }
    let mut keep = vec![false; n];
    keep[0] = true;
    keep[n - 1] = true;
    let mut stack = vec![(0usize, n - 1)];
    while let Some((start, end)) = stack.pop() {
        if end <= start + 1 {
            continue;
        }
        let [ax, ay] = samples[start];
        let [bx, by] = samples[end];
        let span = bx - ax;
        let mut dmax = -1.0f64;
        let mut didx = start;
        for (j, &[mx, my]) in samples.iter().enumerate().take(end).skip(start + 1) {
            let d = if span <= GEOM_EPS {
                (my - ay).abs()
            } else {
                let chord = ay + (by - ay) * (mx - ax) / span;
                (my - chord).abs()
            };
            if d > dmax {
                dmax = d;
                didx = j;
            }
        }
        if dmax > eps {
            keep[didx] = true;
            stack.push((start, didx));
            stack.push((didx, end));
        }
    }
    samples
        .iter()
        .zip(keep)
        .filter_map(|(&p, k)| k.then_some(p))
        .collect()
}

#[inline]
fn cr_lerp_2d(a: [f64; 2], b: [f64; 2], ta: f64, tb: f64, t: f64) -> [f64; 2] {
    let span = tb - ta;
    if span.abs() < GEOM_EPS {
        return a;
    }
    let u = (t - ta) / span;
    [a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u]
}

/// Native replacement for `route_animator/track_smooth_numba.py::_catmull_rom_kernel`.
///
/// Performs the exact 3-level Barry-Goldman affine lerp arithmetic in strict IEEE-754 order.
pub fn catmull_rom_kernel(
    pcoords: &[[[f64; 2]; 4]],
    tparams: &[[f64; 4]],
    per_seg: usize,
) -> Result<Vec<[f64; 2]>, TimelineError> {
    if pcoords.len() != tparams.len() {
        return Err(TimelineError::InvalidArgument(format!(
            "catmull_rom_kernel length mismatch: pcoords={} tparams={}",
            pcoords.len(),
            tparams.len()
        )));
    }
    if per_seg == 0 {
        return Ok(Vec::new());
    }
    let total = pcoords.len().checked_mul(per_seg).ok_or_else(|| {
        TimelineError::InvalidArgument("catmull_rom_kernel size overflow".to_owned())
    })?;
    let mut out = Vec::with_capacity(total);
    let denom = per_seg as f64;
    for (seg, ts) in pcoords.iter().zip(tparams) {
        let [p0, p1, p2, p3] = *seg;
        let [t0, t1, t2, t3] = *ts;
        for j in 0..per_seg {
            let t = t1 + (t2 - t1) * (j as f64) / denom;
            let a1 = cr_lerp_2d(p0, p1, t0, t1, t);
            let a2 = cr_lerp_2d(p1, p2, t1, t2, t);
            let a3 = cr_lerp_2d(p2, p3, t2, t3, t);
            let b1 = cr_lerp_2d(a1, a2, t0, t2, t);
            let b2 = cr_lerp_2d(a2, a3, t1, t3, t);
            out.push(cr_lerp_2d(b1, b2, t1, t2, t));
        }
    }
    Ok(out)
}

/// Centripetal Catmull-Rom (`alpha = 0.5`) 2D polyline densification matching `track_smooth.catmull_rom`.
#[must_use]
pub fn catmull_rom_2d(ctrl: &[[f64; 2]], per_seg: usize, closed: bool) -> Vec<[f64; 2]> {
    let n = ctrl.len();
    if n < 2 {
        return ctrl.to_vec();
    }
    let steps = per_seg.max(1);
    let m = if closed { n } else { n - 1 };
    let mut pcoords = Vec::with_capacity(m);
    let mut tparams = Vec::with_capacity(m);
    for i in 0..m {
        let (p0, p1, p2, p3) = if closed {
            (
                ctrl[(i + n - 1) % n],
                ctrl[i],
                ctrl[(i + 1) % n],
                ctrl[(i + 2) % n],
            )
        } else {
            (
                if i > 0 { ctrl[i - 1] } else { ctrl[0] },
                ctrl[i],
                ctrl[i + 1],
                if i + 2 < n { ctrl[i + 2] } else { ctrl[n - 1] },
            )
        };
        let d01 = (p1[0] - p0[0]).hypot(p1[1] - p0[1]).max(GEOM_EPS);
        let d12 = (p2[0] - p1[0]).hypot(p2[1] - p1[1]).max(GEOM_EPS);
        let d23 = (p3[0] - p2[0]).hypot(p3[1] - p2[1]).max(GEOM_EPS);
        let t0 = 0.0;
        let t1 = t0 + d01.sqrt();
        let t2 = t1 + d12.sqrt();
        let t3 = t2 + d23.sqrt();
        pcoords.push([p0, p1, p2, p3]);
        tparams.push([t0, t1, t2, t3]);
    }
    catmull_rom_kernel(&pcoords, &tparams, steps).unwrap_or_default()
}

/// Barry-Goldman centripetal Catmull-Rom 3D interpolation matching `camera_spline_eval._catmull_rom_vec3`.
#[must_use]
pub fn catmull_rom_vec3(
    p0: [f64; 3],
    p1: [f64; 3],
    p2: [f64; 3],
    p3: [f64; 3],
    u: f64,
    alpha: f64,
) -> [f64; 3] {
    if u <= 0.0 {
        return p1;
    }
    if u >= 1.0 {
        return p2;
    }
    let dist3 = |a: [f64; 3], b: [f64; 3]| {
        let dx = b[0] - a[0];
        let dy = b[1] - a[1];
        let dz = b[2] - a[2];
        (dx * dx + dy * dy + dz * dz).sqrt()
    };
    let phantom = |near: [f64; 3], far: [f64; 3]| {
        [
            2.0 * near[0] - far[0],
            2.0 * near[1] - far[1],
            2.0 * near[2] - far[2],
        ]
    };
    let lerp3 = |a: [f64; 3], b: [f64; 3], f: f64| {
        [
            a[0] + (b[0] - a[0]) * f,
            a[1] + (b[1] - a[1]) * f,
            a[2] + (b[2] - a[2]) * f,
        ]
    };
    let d12 = dist3(p1, p2);
    if d12 < 1.0e-9 {
        return p1;
    }
    let q0 = if dist3(p0, p1) < 1.0e-9 {
        phantom(p1, p2)
    } else {
        p0
    };
    let q3 = if dist3(p2, p3) < 1.0e-9 {
        phantom(p2, p1)
    } else {
        p3
    };
    let exp = alpha.clamp(0.0, 1.0);
    let t0 = 0.0;
    let t1 = dist3(q0, p1).powf(exp).max(1.0e-6);
    let t2 = t1 + d12.powf(exp).max(1.0e-6);
    let t3 = t2 + dist3(p2, q3).powf(exp).max(1.0e-6);
    let t = t1 + u * (t2 - t1);
    let a1 = lerp3(q0, p1, (t - t0) / (t1 - t0));
    let a2 = lerp3(p1, p2, (t - t1) / (t2 - t1));
    let a3 = lerp3(p2, q3, (t - t2) / (t3 - t2));
    let b1 = lerp3(a1, a2, (t - t0) / (t2 - t0));
    let b2 = lerp3(a2, a3, (t - t1) / (t3 - t1));
    lerp3(b1, b2, (t - t1) / (t2 - t1))
}

/// Native replacement for `auto_arrange/motor_path.py::_slew_clamp_kernel`.
///
/// Caps frame-to-frame Euclidean step distance `(dx, dy)` to `<= max_step`.
pub fn motor_slew_clamp(
    x: &[f64],
    y: &[f64],
    max_step: f64,
) -> Result<(Vec<f64>, Vec<f64>), TimelineError> {
    if x.len() != y.len() {
        return Err(TimelineError::InvalidArgument(format!(
            "motor_slew_clamp length mismatch: x={} y={}",
            x.len(),
            y.len()
        )));
    }
    let n = x.len();
    if n == 0 {
        return Ok((Vec::new(), Vec::new()));
    }
    let mut ox = vec![0.0f64; n];
    let mut oy = vec![0.0f64; n];
    ox[0] = x[0];
    oy[0] = y[0];
    for i in 1..n {
        let mut dx = x[i] - ox[i - 1];
        let mut dy = y[i] - oy[i - 1];
        let dist = dx.hypot(dy);
        if dist > max_step && dist > GEOM_EPS {
            let scale = max_step / dist;
            dx *= scale;
            dy *= scale;
        }
        ox[i] = ox[i - 1] + dx;
        oy[i] = oy[i - 1] + dy;
    }
    Ok((ox, oy))
}
