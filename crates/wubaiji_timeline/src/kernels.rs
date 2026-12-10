//! High-ROI native compute kernels replacing Cython `_render_kernels.pyx` and hot Python DSP loops:
//! - PKWARE Info-ZIP `zipcrypto_decrypt` / `zipcrypto_keystream` (exact CRC-32 `0xEDB88320` state)
//! - Multi-clip primary+delta `mix_clips_kernel` (exact `_render_kernels.pyx` semantics)
//! - Fast 2D matrix pixel RGBA blend & RGB->luma/channel resample kernel
//! - Fast TrackLinker DSP rule batch evaluation kernel

use std::collections::HashMap;
use std::f64::consts::PI;

use rayon::prelude::*;
use serde::{Deserialize, Serialize};

use crate::error::TimelineError;

/// Parked motor logical read epsilon matching `track_linker_engine.py::MOTOR_PARKED_READ_EPS`.
pub const MOTOR_PARKED_READ_EPS: f64 = 1.0;

// ---------------------------------------------------------------------------
// 1. PKWARE Info-ZIP ZipCrypto (`_render_kernels.pyx:12-48`)
// ---------------------------------------------------------------------------

const fn build_crc32_table() -> [u32; 256] {
    let mut table = [0u32; 256];
    let mut i = 0usize;
    while i < 256 {
        let mut c = i as u32;
        let mut j = 0;
        while j < 8 {
            if (c & 1) != 0 {
                c = (c >> 1) ^ 0xEDB8_8320;
            } else {
                c >>= 1;
            }
            j += 1;
        }
        table[i] = c;
        i += 1;
    }
    table
}

const CRC32_TABLE: [u32; 256] = build_crc32_table();

#[inline]
const fn update_keys(k0: &mut u32, k1: &mut u32, k2: &mut u32, plain: u8) {
    *k0 = (*k0 >> 8) ^ CRC32_TABLE[((*k0 ^ (plain as u32)) & 0xFF) as usize];
    *k1 = k1.wrapping_add(*k0 & 0xFF);
    *k1 = k1.wrapping_mul(134_775_813).wrapping_add(1);
    *k2 = (*k2 >> 8) ^ CRC32_TABLE[((*k2 ^ (*k1 >> 24)) & 0xFF) as usize];
}

#[inline]
const fn decrypt_byte(k2: u32) -> u8 {
    let tmp = (k2 | 2) & 0xFFFF;
    ((tmp.wrapping_mul(tmp ^ 1) >> 8) & 0xFF) as u8
}

/// Derive initial Info-ZIP ZipCrypto internal keys `(k0, k1, k2)` from a raw password byte slice.
#[must_use]
pub fn zipcrypto_keys_from_password(password: &[u8]) -> (u32, u32, u32) {
    let mut k0 = 0x1234_5678u32;
    let mut k1 = 0x2345_6789u32;
    let mut k2 = 0x3456_7890u32;
    for &b in password {
        update_keys(&mut k0, &mut k1, &mut k2, b);
    }
    (k0, k1, k2)
}

/// Decrypt a PKWARE ZipCrypto stream using internal state keys `(k0, k1, k2)`.
///
/// Exact byte-for-byte replacement of `src/engine/native/_render_kernels.pyx::zipcrypto_decrypt`.
#[must_use]
pub fn zipcrypto_decrypt(cipher: &[u8], mut k0: u32, mut k1: u32, mut k2: u32) -> Vec<u8> {
    let mut out = vec![0u8; cipher.len()];
    for (dst, &ci) in out.iter_mut().zip(cipher) {
        let ks = decrypt_byte(k2);
        let p = ci ^ ks;
        *dst = p;
        update_keys(&mut k0, &mut k1, &mut k2, p);
    }
    out
}

/// Encrypt a byte buffer with PKWARE ZipCrypto using internal keys `(k0, k1, k2)`.
#[must_use]
pub fn zipcrypto_encrypt(plain: &[u8], mut k0: u32, mut k1: u32, mut k2: u32) -> Vec<u8> {
    let mut out = vec![0u8; plain.len()];
    for (dst, &p) in out.iter_mut().zip(plain) {
        let ks = decrypt_byte(k2);
        *dst = p ^ ks;
        update_keys(&mut k0, &mut k1, &mut k2, p);
    }
    out
}

/// Generate `len` bytes of raw Info-ZIP ZipCrypto keystream from internal keys `(k0, k1, k2)`
/// (equivalent to decrypting `len` zero ciphertext bytes with `_ZipCrypto.decrypt(bytes(len))`).
#[must_use]
pub fn zipcrypto_keystream(len: usize, k0: u32, k1: u32, k2: u32) -> Vec<u8> {
    let zeros = vec![0u8; len];
    zipcrypto_decrypt(&zeros, k0, k1, k2)
}

// ---------------------------------------------------------------------------
// 2. Multi-Clip Primary+Delta Mixer (`_render_kernels.pyx:53-143`)
// ---------------------------------------------------------------------------

/// Native Rust replacement for `src/engine/native/_render_kernels.pyx::mix_clips_kernel`.
///
/// `vals`, `acts`, and `anchors` are row-major flattened `[n_layers * n_channels]` arrays.
pub fn mix_clips_kernel(
    vals: &[f32],
    acts: &[u8],
    anchors: &[f32],
    n_layers: usize,
    n_channels: usize,
    mod_gain: f32,
) -> Result<(Vec<u8>, Vec<u8>), TimelineError> {
    let expected = n_layers.checked_mul(n_channels).ok_or_else(|| {
        TimelineError::InvalidArgument("mix_clips_kernel dimension overflow".to_owned())
    })?;
    if vals.len() != expected || acts.len() != expected || anchors.len() != expected {
        return Err(TimelineError::InvalidArgument(format!(
            "mix_clips_kernel shape mismatch: expected {expected} elements ({n_layers}x{n_channels}), got vals={} acts={} anchors={}",
            vals.len(),
            acts.len(),
            anchors.len()
        )));
    }

    let mut out = vec![0u8; n_channels];
    let mut act_any = vec![0u8; n_channels];

    let mix_one = |c: usize| -> (u8, u8) {
        let mut pidx: Option<usize> = None;
        let mut best_abs = -1.0f32;
        let mut sum_delta = 0.0f32;
        let mut sum_active = 0.0f32;
        let mut cnt_active = 0.0f32;
        let mut any_a = 0u8;

        for l in 0..n_layers {
            let off = l * n_channels + c;
            let d = if acts[off] != 0 {
                any_a = 1;
                sum_active += vals[off];
                cnt_active += 1.0;
                vals[off] - anchors[off]
            } else {
                0.0
            };
            sum_delta += d;
            let ad = d.abs();
            if ad > best_abs {
                best_abs = ad;
                pidx = Some(l);
            }
        }

        let mut res = if let Some(pl) = pidx.filter(|&pl| acts[pl * n_channels + c] != 0) {
            let poff = pl * n_channels + c;
            let primary_delta = vals[poff] - anchors[poff];
            let others = (sum_delta - primary_delta) * mod_gain;
            vals[poff] + others
        } else if any_a != 0 {
            if cnt_active > 0.0 {
                sum_active / cnt_active
            } else {
                0.0
            }
        } else {
            0.0
        };
        if res.is_nan() || res < 0.0 {
            res = 0.0;
        } else if res > 255.0 {
            res = 255.0;
        }
        (res as u8, any_a)
    };

    if n_channels >= 1024 {
        out.par_iter_mut()
            .zip(act_any.par_iter_mut())
            .enumerate()
            .for_each(|(c, (o, a))| {
                let (v, act) = mix_one(c);
                *o = v;
                *a = act;
            });
    } else {
        for c in 0..n_channels {
            let (v, act) = mix_one(c);
            out[c] = v;
            act_any[c] = act;
        }
    }

    Ok((out, act_any))
}

// ---------------------------------------------------------------------------
// 3. Fast 2D Matrix Pixel Blend & Resample Kernel (`matrix_pixel_engine.py`)
// ---------------------------------------------------------------------------

/// Blend operator for 2D RGBA pixel matrix compositing.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MatrixBlendMode {
    Replace,
    Alpha,
    Add,
    Multiply,
    Screen,
    Max,
    Min,
}

/// Channel extraction selector matching `matrix_pixel_engine.py::screen_channel`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MatrixSampleChannel {
    Luminance,
    Red,
    Green,
    Blue,
    Saturation,
}

/// Composite `src` RGBA8 over `dst` RGBA8 in-place (`width * height * 4` bytes).
pub fn blend_matrix_rgba(
    dst: &mut [u8],
    src: &[u8],
    width: usize,
    height: usize,
    mode: MatrixBlendMode,
    opacity: f32,
) -> Result<(), TimelineError> {
    let expected = width
        .checked_mul(height)
        .and_then(|px| px.checked_mul(4))
        .ok_or_else(|| TimelineError::InvalidArgument("matrix dimensions overflow".to_owned()))?;
    if dst.len() != expected || src.len() != expected {
        return Err(TimelineError::InvalidArgument(format!(
            "RGBA buffer size mismatch: expected {expected}, got dst={} src={}",
            dst.len(),
            src.len()
        )));
    }
    let op = opacity.clamp(0.0, 1.0);
    if op <= 0.0 {
        return Ok(());
    }

    let blend_chunk = |(d, s): (&mut [u8], &[u8])| {
        let sa = (f32::from(s[3]) / 255.0) * op;
        for c in 0..3 {
            let dv = f32::from(d[c]) / 255.0;
            let sv = f32::from(s[c]) / 255.0;
            let blended = match mode {
                MatrixBlendMode::Replace => sv,
                MatrixBlendMode::Alpha => dv + (sv - dv) * sa,
                MatrixBlendMode::Add => (dv + sv * sa).min(1.0),
                MatrixBlendMode::Multiply => dv * (1.0 - sa + sv * sa),
                MatrixBlendMode::Screen => {
                    let scr = 1.0 - (1.0 - dv) * (1.0 - sv);
                    dv + (scr - dv) * sa
                }
                MatrixBlendMode::Max => dv.max(sv * sa),
                MatrixBlendMode::Min => dv.min(sv * sa + dv * (1.0 - sa)),
            };
            d[c] = (blended.clamp(0.0, 1.0) * 255.0).round() as u8;
        }
        let da = f32::from(d[3]) / 255.0;
        let out_a = match mode {
            MatrixBlendMode::Replace => sa,
            _ => sa + da * (1.0 - sa),
        };
        d[3] = (out_a.clamp(0.0, 1.0) * 255.0).round() as u8;
    };

    if expected >= 16_384 {
        dst.par_chunks_exact_mut(4)
            .zip(src.par_chunks_exact(4))
            .for_each(blend_chunk);
    } else {
        dst.chunks_exact_mut(4)
            .zip(src.chunks_exact(4))
            .for_each(blend_chunk);
    }
    Ok(())
}

/// Resample an RGB8 image (`src_w x src_h x 3`) onto a `(dst_w x dst_h)` normalized `[0.0, 1.0]`
/// matrix with channel extraction, contrast, brightness boost, and gamma correction.
#[allow(clippy::too_many_arguments)]
pub fn resample_matrix_rgb_to_luma(
    src_rgb: &[u8],
    src_w: usize,
    src_h: usize,
    dst_w: usize,
    dst_h: usize,
    channel: MatrixSampleChannel,
    gamma: f32,
    contrast: f32,
    brightness_boost: f32,
    bilinear: bool,
) -> Result<Vec<f32>, TimelineError> {
    let expected = src_w
        .checked_mul(src_h)
        .and_then(|px| px.checked_mul(3))
        .ok_or_else(|| TimelineError::InvalidArgument("source image dims overflow".to_owned()))?;
    if src_w == 0 || src_h == 0 || dst_w == 0 || dst_h == 0 {
        return Err(TimelineError::InvalidArgument(
            "source and destination matrix dimensions must be non-zero".to_owned(),
        ));
    }
    if src_rgb.len() != expected {
        return Err(TimelineError::InvalidArgument(format!(
            "RGB buffer size mismatch: expected {expected}, got {}",
            src_rgb.len()
        )));
    }
    let out_len = dst_w.checked_mul(dst_h).ok_or_else(|| {
        TimelineError::InvalidArgument("destination matrix dims overflow".to_owned())
    })?;

    let sample_px = |x: usize, y: usize| -> [f32; 3] {
        let off = (y * src_w + x) * 3;
        [
            f32::from(src_rgb[off]) / 255.0,
            f32::from(src_rgb[off + 1]) / 255.0,
            f32::from(src_rgb[off + 2]) / 255.0,
        ]
    };
    let g = if gamma.is_finite() && gamma > 1.0e-4 {
        gamma
    } else {
        1.0
    };
    let con = if contrast.is_finite() { contrast } else { 1.0 };
    let bri = if brightness_boost.is_finite() {
        brightness_boost
    } else {
        1.0
    };

    let mut out = vec![0.0f32; out_len];
    for dy in 0..dst_h {
        let fy = if dst_h == 1 {
            0.0
        } else {
            ((dy as f32) + 0.5) * (src_h as f32) / (dst_h as f32) - 0.5
        }
        .clamp(0.0, (src_h - 1) as f32);
        let y0 = fy.floor() as usize;
        let y1 = (y0 + 1).min(src_h - 1);
        let wy = fy - (y0 as f32);

        for dx in 0..dst_w {
            let fx = if dst_w == 1 {
                0.0
            } else {
                ((dx as f32) + 0.5) * (src_w as f32) / (dst_w as f32) - 0.5
            }
            .clamp(0.0, (src_w - 1) as f32);

            let rgb = if bilinear {
                let x0 = fx.floor() as usize;
                let x1 = (x0 + 1).min(src_w - 1);
                let wx = fx - (x0 as f32);
                let c00 = sample_px(x0, y0);
                let c10 = sample_px(x1, y0);
                let c01 = sample_px(x0, y1);
                let c11 = sample_px(x1, y1);
                let mut acc = [0.0f32; 3];
                for c in 0..3 {
                    let top = c00[c] + (c10[c] - c00[c]) * wx;
                    let bot = c01[c] + (c11[c] - c01[c]) * wx;
                    acc[c] = top + (bot - top) * wy;
                }
                acc
            } else {
                sample_px(fx.round() as usize, fy.round() as usize)
            };

            let raw = match channel {
                MatrixSampleChannel::Luminance => {
                    0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
                }
                MatrixSampleChannel::Red => rgb[0],
                MatrixSampleChannel::Green => rgb[1],
                MatrixSampleChannel::Blue => rgb[2],
                MatrixSampleChannel::Saturation => {
                    let mx = rgb[0].max(rgb[1]).max(rgb[2]);
                    let mn = rgb[0].min(rgb[1]).min(rgb[2]);
                    if mx > 1.0e-6 { (mx - mn) / mx } else { 0.0 }
                }
            };
            let adj = (((raw - 0.5) * con + 0.5) * bri).clamp(0.0, 1.0);
            out[dy * dst_w + dx] = if (g - 1.0).abs() > 1.0e-5 {
                adj.powf(g)
            } else {
                adj
            };
        }
    }
    Ok(out)
}

// ---------------------------------------------------------------------------
// 4. TrackLinker DSP Rule Batch Kernel (`processing/track_linker_engine.py`)
// ---------------------------------------------------------------------------

/// Normalize parked motor readings (`[0.0, 1.0)`) to neutral `128.0` matching
/// `track_linker_engine.py::_normalize_parked_motor_read`.
#[must_use]
pub fn normalize_parked_motor_read(val: f64) -> f64 {
    if (0.0..MOTOR_PARKED_READ_EPS).contains(&val) {
        128.0
    } else {
        val
    }
}

/// Built-in TrackLinker DSP transfer curve presets (`track_linker_engine.py`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LinkPresetKind {
    MotorPumpCosine,
    MotorPumpLinear,
    MotorPumpStep,
    MotorPumpGaussian,
    MotorValveLinear,
    MotorValveCosine,
    PumpDimmerLinear,
    PumpDimmerSqrt,
    PumpDimmerPower,
    MotorColorHue,
    IntensityPumpThreshold,
    Passthrough,
    Invert,
    ClampRange,
    MotorXyToPump,
    SineModulate,
    MotorPumpBidir,
    MotorPumpBidirNeg,
    VarioPumpLinear,
    VarioPumpCurve,
    MotorColorWhiten,
    PumpLightTrack,
    PumpLightTrackLinear,
    PumpLightTrackStep,
    PumpLightTrackPulse,
    ThresholdMap,
    CenterScaleMap,
    MirrorMap,
    DeviationMap,
    HomeDrive,
}

/// Single TrackLinker rule specification for batch DSP evaluation.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LinkRuleSpec {
    pub preset: LinkPresetKind,
    #[serde(default)]
    pub params: HashMap<String, f64>,
    #[serde(default)]
    pub normalize_parked_motor: bool,
}

fn param(p: &HashMap<String, f64>, key: &str, default: f64) -> f64 {
    p.get(key)
        .copied()
        .filter(|v| v.is_finite())
        .unwrap_or(default)
}

fn xy_deviation(src: f64, aux: Option<f64>, p: &HashMap<String, f64>) -> f64 {
    let cx = param(p, "center_x", param(p, "center", 128.0));
    let cy = param(p, "center_y", param(p, "center", 128.0));
    match aux {
        None => (src - cx).abs(),
        Some(y) => (src - cx).hypot(y - cy),
    }
}

/// Evaluate one TrackLinker DSP preset transfer function matching `track_linker_engine.py`.
#[must_use]
pub fn eval_linker_preset(
    preset: LinkPresetKind,
    src: f64,
    aux: Option<f64>,
    p: &HashMap<String, f64>,
) -> f64 {
    match preset {
        LinkPresetKind::MotorPumpCosine => {
            let cutoff = param(p, "cutoff", 64.0).max(1.0);
            let max_pump = param(p, "max_pump", 255.0);
            let dev = xy_deviation(src, aux, p);
            if dev >= cutoff {
                0.0
            } else {
                let c = ((dev / cutoff) * PI * 0.5).cos();
                max_pump * c * c
            }
        }
        LinkPresetKind::MotorPumpLinear => {
            let cutoff = param(p, "cutoff", 64.0).max(1.0);
            let max_pump = param(p, "max_pump", 255.0);
            let dev = xy_deviation(src, aux, p);
            if dev >= cutoff {
                0.0
            } else {
                max_pump * (1.0 - dev / cutoff)
            }
        }
        LinkPresetKind::MotorPumpStep => {
            let cutoff = param(p, "cutoff", 64.0).max(1.0);
            let max_pump = param(p, "max_pump", 255.0);
            if xy_deviation(src, aux, p) < cutoff {
                max_pump
            } else {
                0.0
            }
        }
        LinkPresetKind::MotorPumpGaussian => {
            let sigma = param(p, "sigma", 40.0).max(1.0);
            let max_pump = param(p, "max_pump", 255.0);
            let dev = xy_deviation(src, aux, p);
            max_pump * (-(dev * dev) / (2.0 * sigma * sigma)).exp()
        }
        LinkPresetKind::MotorValveLinear => {
            let center = param(p, "center", 128.0);
            let scale = param(p, "scale", 2.0);
            let invert = param(p, "invert", 0.0);
            let base = param(p, "base", 128.0);
            let res = base + (src - center) * scale;
            if invert > 0.5 { 255.0 - res } else { res }
        }
        LinkPresetKind::MotorValveCosine => {
            let cutoff = param(p, "cutoff", 64.0).max(1.0);
            let max_val = param(p, "max_val", 255.0);
            let center = param(p, "center", 128.0);
            let dev = (src - center).abs();
            if dev >= cutoff {
                0.0
            } else {
                let c = ((dev / cutoff) * PI * 0.5).cos();
                max_val * c * c
            }
        }
        LinkPresetKind::PumpDimmerLinear | LinkPresetKind::Passthrough => {
            src * param(p, "scale", 1.0) + param(p, "offset", 0.0)
        }
        LinkPresetKind::PumpDimmerSqrt => {
            (src / 255.0).max(0.0).sqrt() * 255.0 * param(p, "scale", 1.0)
        }
        LinkPresetKind::PumpDimmerPower => {
            let gamma = param(p, "gamma", 2.0).max(0.01);
            (src / 255.0).max(0.0).powf(gamma) * 255.0
        }
        LinkPresetKind::MotorColorHue => {
            let phase = param(p, "phase", 0.0);
            let scale = param(p, "scale", 1.0);
            let center = param(p, "center", 128.0);
            let angle = (src - center) * scale + phase;
            ((angle.to_radians().sin() + 1.0) * 0.5) * 255.0
        }
        LinkPresetKind::IntensityPumpThreshold => {
            let threshold = param(p, "threshold", 128.0);
            let max_pump = param(p, "max_pump", 255.0);
            if src < threshold {
                0.0
            } else {
                (src - threshold) / (255.0 - threshold).max(1.0) * max_pump
            }
        }
        LinkPresetKind::Invert => 255.0 - src,
        LinkPresetKind::ClampRange => src.clamp(param(p, "lo", 0.0), param(p, "hi", 255.0)),
        LinkPresetKind::MotorXyToPump => {
            let cutoff = param(p, "cutoff", std::f64::consts::SQRT_2 * 127.0).max(1.0);
            let max_pump = param(p, "max_pump", 255.0);
            let dev = xy_deviation(src, aux, p);
            if dev >= cutoff {
                0.0
            } else {
                max_pump * (1.0 - dev / cutoff)
            }
        }
        LinkPresetKind::SineModulate => {
            let freq = param(p, "freq", 1.0);
            let depth = param(p, "depth", 64.0);
            let center = param(p, "center", 128.0);
            center + depth * ((src / 255.0) * 2.0 * PI * freq).sin()
        }
        LinkPresetKind::MotorPumpBidir => {
            let center = param(p, "center", 128.0);
            let cutoff = param(p, "cutoff", 64.0).max(1.0);
            let max_pump = param(p, "max_pump", 255.0);
            let dev = src - center;
            if dev <= 0.0 {
                0.0
            } else if dev >= cutoff {
                max_pump
            } else {
                let c = ((1.0 - dev / cutoff) * PI * 0.5).cos();
                max_pump * c * c
            }
        }
        LinkPresetKind::MotorPumpBidirNeg => {
            let center = param(p, "center", 128.0);
            let cutoff = param(p, "cutoff", 64.0).max(1.0);
            let max_pump = param(p, "max_pump", 255.0);
            let dev = center - src;
            if dev <= 0.0 {
                0.0
            } else if dev >= cutoff {
                max_pump
            } else {
                let c = ((1.0 - dev / cutoff) * PI * 0.5).cos();
                max_pump * c * c
            }
        }
        LinkPresetKind::VarioPumpLinear | LinkPresetKind::VarioPumpCurve => {
            let src_min = param(p, "src_min", 0.0);
            let src_max = param(p, "src_max", 255.0);
            let out_max = param(p, "pump_max", 255.0);
            let out_min = param(p, "pump_min", 0.0);
            let raw_span = src_max - src_min;
            let span = if raw_span.abs() < 1.0e-6 {
                1.0
            } else {
                raw_span
            };
            let t = ((src - src_min) / span).clamp(0.0, 1.0);
            let invert = param(p, "invert", 0.0) >= 0.5;
            let mut u = if invert { t } else { 1.0 - t };
            if preset == LinkPresetKind::VarioPumpCurve {
                let g = param(p, "gamma", 1.0);
                if g > 0.0 && (g - 1.0).abs() > 1.0e-9 {
                    u = u.powf(g);
                }
            }
            out_min + (out_max - out_min) * u
        }
        LinkPresetKind::MotorColorWhiten => {
            let center = param(p, "center", 128.0);
            let span = param(p, "span", 128.0).max(1.0);
            let t = ((src - center).abs() / span).clamp(0.0, 1.0);
            if param(p, "invert", 0.0) >= 0.5 {
                1.0 - t
            } else {
                t
            }
        }
        LinkPresetKind::PumpLightTrack => {
            let threshold = param(p, "threshold", 30.0);
            let smooth = param(p, "smooth", 20.0);
            let gain = param(p, "gain", 1.0);
            if src <= threshold {
                0.0
            } else if smooth <= 0.0 {
                gain.min(1.0)
            } else {
                let t = ((src - threshold) / smooth).min(1.0);
                let s = t * t * (3.0 - 2.0 * t);
                (s * gain).min(1.0)
            }
        }
        LinkPresetKind::PumpLightTrackLinear => {
            let threshold = param(p, "threshold", 30.0);
            let max_pump = param(p, "max_pump", 255.0);
            let gain = param(p, "gain", 1.0);
            if src <= threshold {
                0.0
            } else {
                let t = ((src - threshold) / (max_pump - threshold).max(1.0)).min(1.0);
                (t * gain).min(1.0)
            }
        }
        LinkPresetKind::PumpLightTrackStep => {
            let threshold = param(p, "threshold", 30.0);
            let gain = param(p, "gain", 1.0);
            if src > threshold { gain.min(1.0) } else { 0.0 }
        }
        LinkPresetKind::PumpLightTrackPulse => {
            let center = param(p, "center", 200.0);
            let width = param(p, "width", 40.0).max(1.0e-6);
            let gain = param(p, "gain", 1.0);
            let dev = (src - center).abs();
            if dev >= width {
                0.0
            } else {
                let t = 1.0 - dev / width;
                let s = t * t * (3.0 - 2.0 * t);
                (s * gain).min(1.0)
            }
        }
        LinkPresetKind::ThresholdMap => {
            let threshold = param(p, "threshold", 30.0);
            let maxv = param(p, "max", 255.0);
            if src <= threshold {
                0.0
            } else {
                maxv * ((src - threshold) / (255.0 - threshold).max(1.0)).min(1.0)
            }
        }
        LinkPresetKind::CenterScaleMap => {
            let center = param(p, "center", 128.0);
            center + (src - center) * param(p, "scale", 1.0)
        }
        LinkPresetKind::MirrorMap => {
            let center = param(p, "center", 128.0);
            if (center - 128.0).abs() > 1.0e-9 {
                (255.0 - src) * center / 128.0
            } else {
                255.0 - src
            }
        }
        LinkPresetKind::DeviationMap => {
            let center = param(p, "center", 128.0);
            let cutoff = param(p, "cutoff", 64.0).max(1.0);
            let maxv = param(p, "max", 255.0);
            let dev = (src - center).abs();
            if dev >= cutoff {
                0.0
            } else {
                maxv * (1.0 - dev / cutoff)
            }
        }
        LinkPresetKind::HomeDrive => {
            let threshold = param(p, "threshold", 60.0);
            let center = param(p, "center", 128.0);
            let max_speed = param(p, "max_speed", 255.0);
            if src <= threshold {
                center
            } else {
                center + max_speed * ((src - threshold) / (255.0 - threshold).max(1.0)).min(1.0)
            }
        }
    }
}

/// Evaluate a batch of TrackLinker rules over parallel `(src, optional aux)` input readings.
pub fn eval_linker_rule_batch(
    rules: &[LinkRuleSpec],
    src_values: &[f64],
    aux_values: &[Option<f64>],
) -> Result<Vec<f64>, TimelineError> {
    if rules.len() != src_values.len()
        || (!aux_values.is_empty() && aux_values.len() != rules.len())
    {
        return Err(TimelineError::InvalidArgument(format!(
            "eval_linker_rule_batch length mismatch: rules={} src={} aux={}",
            rules.len(),
            src_values.len(),
            aux_values.len()
        )));
    }
    let eval_one = |i: usize| -> f64 {
        let rule = &rules[i];
        let mut s = src_values[i];
        let mut a = aux_values.get(i).copied().flatten();
        if rule.normalize_parked_motor {
            s = normalize_parked_motor_read(s);
            a = a.map(normalize_parked_motor_read);
        }
        let raw = eval_linker_preset(rule.preset, s, a, &rule.params);
        if matches!(
            rule.preset,
            LinkPresetKind::MotorColorWhiten
                | LinkPresetKind::PumpLightTrack
                | LinkPresetKind::PumpLightTrackLinear
                | LinkPresetKind::PumpLightTrackStep
                | LinkPresetKind::PumpLightTrackPulse
        ) {
            raw.clamp(0.0, 1.0)
        } else {
            raw.clamp(0.0, 255.0)
        }
    };

    if rules.len() >= 512 {
        Ok((0..rules.len()).into_par_iter().map(eval_one).collect())
    } else {
        Ok((0..rules.len()).map(eval_one).collect())
    }
}
