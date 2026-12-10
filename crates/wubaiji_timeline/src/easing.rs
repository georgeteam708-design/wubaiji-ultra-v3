//! Complete Qt-compatible easing curve vocabulary (41 presets), the 5 frozen legacy transition
//! curve formulas, and F14 transition strategy modifiers.
//!
//! Matches `01-源码-worktree/src/engine/route_animator/easing.py` and
//! `PlaybackEngine._clip_transition_gain(s)`.

use std::f64::consts::PI;

/// Canonical ordering of all 41 easing curve names matching `route_animator/easing.py`.
const EASING_NAMES: &[&str] = &[
    "Linear",
    "InQuad",
    "OutQuad",
    "InOutQuad",
    "OutInQuad",
    "InCubic",
    "OutCubic",
    "InOutCubic",
    "OutInCubic",
    "InQuart",
    "OutQuart",
    "InOutQuart",
    "OutInQuart",
    "InQuint",
    "OutQuint",
    "InOutQuint",
    "OutInQuint",
    "InSine",
    "OutSine",
    "InOutSine",
    "OutInSine",
    "InExpo",
    "OutExpo",
    "InOutExpo",
    "OutInExpo",
    "InCirc",
    "OutCirc",
    "InOutCirc",
    "OutInCirc",
    "InElastic",
    "OutElastic",
    "InOutElastic",
    "OutInElastic",
    "InBack",
    "OutBack",
    "InOutBack",
    "OutInBack",
    "InBounce",
    "OutBounce",
    "InOutBounce",
    "OutInBounce",
];

/// Return all 41 canonical `QEasingCurve`-compatible preset names.
#[must_use]
pub fn easing_names() -> &'static [&'static str] {
    EASING_NAMES
}

#[inline]
fn clamp01(t: f64) -> f64 {
    if !t.is_finite() || t <= 0.0 {
        0.0
    } else if t >= 1.0 {
        1.0
    } else {
        t
    }
}

fn in_quad(t: f64) -> f64 {
    t * t
}
fn out_quad(t: f64) -> f64 {
    let inv = 1.0 - t;
    1.0 - inv * inv
}
fn in_cubic(t: f64) -> f64 {
    t * t * t
}
fn out_cubic(t: f64) -> f64 {
    let inv = 1.0 - t;
    1.0 - inv * inv * inv
}
fn in_quart(t: f64) -> f64 {
    let t2 = t * t;
    t2 * t2
}
fn out_quart(t: f64) -> f64 {
    let inv = 1.0 - t;
    let i2 = inv * inv;
    1.0 - i2 * i2
}
fn in_quint(t: f64) -> f64 {
    t.powi(5)
}
fn out_quint(t: f64) -> f64 {
    1.0 - (1.0 - t).powi(5)
}
fn in_sine(t: f64) -> f64 {
    1.0 - (t * PI * 0.5).cos()
}
fn out_sine(t: f64) -> f64 {
    (t * PI * 0.5).sin()
}
fn in_expo(t: f64) -> f64 {
    if t <= 0.0 {
        0.0
    } else if t >= 1.0 {
        1.0
    } else {
        2.0f64.powf(10.0 * t - 10.0)
    }
}
fn out_expo(t: f64) -> f64 {
    if t <= 0.0 {
        0.0
    } else if t >= 1.0 {
        1.0
    } else {
        1.0 - 2.0f64.powf(-10.0 * t)
    }
}
fn in_circ(t: f64) -> f64 {
    1.0 - (1.0 - t * t).max(0.0).sqrt()
}
fn out_circ(t: f64) -> f64 {
    let u = t - 1.0;
    (1.0 - u * u).max(0.0).sqrt()
}
fn in_elastic(t: f64) -> f64 {
    if t <= 0.0 {
        return 0.0;
    }
    if t >= 1.0 {
        return 1.0;
    }
    let p = 0.3;
    let s = p / 4.0;
    let u = t - 1.0;
    -(2.0f64.powf(10.0 * u)) * ((u - s) * (2.0 * PI) / p).sin()
}
fn out_elastic(t: f64) -> f64 {
    if t <= 0.0 {
        return 0.0;
    }
    if t >= 1.0 {
        return 1.0;
    }
    let p = 0.3;
    let s = p / 4.0;
    2.0f64.powf(-10.0 * t) * ((t - s) * (-2.0 * PI / p)).sin() + 1.0
}
fn in_back(t: f64) -> f64 {
    let s = 1.70158;
    t * t * ((s + 1.0) * t - s)
}
fn out_back(t: f64) -> f64 {
    let s = 1.70158;
    let u = t - 1.0;
    u * u * ((s + 1.0) * u + s) + 1.0
}
fn out_bounce(mut t: f64) -> f64 {
    if t < 1.0 / 2.75 {
        7.5625 * t * t
    } else if t < 2.0 / 2.75 {
        t -= 1.5 / 2.75;
        7.5625 * t * t + 0.75
    } else if t < 2.5 / 2.75 {
        t -= 2.25 / 2.75;
        7.5625 * t * t + 0.9375
    } else {
        t -= 2.625 / 2.75;
        7.5625 * t * t + 0.984375
    }
}
fn in_bounce(t: f64) -> f64 {
    1.0 - out_bounce(1.0 - t)
}
fn in_out(t: f64, f_in: fn(f64) -> f64, f_out: fn(f64) -> f64) -> f64 {
    if t < 0.5 {
        0.5 * f_in(t * 2.0)
    } else {
        0.5 + 0.5 * f_out((t - 0.5) * 2.0)
    }
}
fn out_in(t: f64, f_out: fn(f64) -> f64, f_in: fn(f64) -> f64) -> f64 {
    if t < 0.5 {
        0.5 * f_out(t * 2.0)
    } else {
        0.5 + 0.5 * f_in((t - 0.5) * 2.0)
    }
}

fn eval_easing_lower(lower: &str, t: f64) -> Option<f64> {
    let v = match lower {
        "linear" => t,
        "inquad" => in_quad(t),
        "outquad" => out_quad(t),
        "inoutquad" => in_out(t, in_quad, out_quad),
        "outinquad" => out_in(t, out_quad, in_quad),
        "incubic" => in_cubic(t),
        "outcubic" => out_cubic(t),
        "inoutcubic" => in_out(t, in_cubic, out_cubic),
        "outincubic" => out_in(t, out_cubic, in_cubic),
        "inquart" => in_quart(t),
        "outquart" => out_quart(t),
        "inoutquart" => in_out(t, in_quart, out_quart),
        "outinquart" => out_in(t, out_quart, in_quart),
        "inquint" => in_quint(t),
        "outquint" => out_quint(t),
        "inoutquint" => in_out(t, in_quint, out_quint),
        "outinquint" => out_in(t, out_quint, in_quint),
        "insine" => in_sine(t),
        "outsine" => out_sine(t),
        "inoutsine" => in_out(t, in_sine, out_sine),
        "outinsine" => out_in(t, out_sine, in_sine),
        "inexpo" => in_expo(t),
        "outexpo" => out_expo(t),
        "inoutexpo" => in_out(t, in_expo, out_expo),
        "outinexpo" => out_in(t, out_expo, in_expo),
        "incirc" => in_circ(t),
        "outcirc" => out_circ(t),
        "inoutcirc" => in_out(t, in_circ, out_circ),
        "outincirc" => out_in(t, out_circ, in_circ),
        "inelastic" => in_elastic(t),
        "outelastic" => out_elastic(t),
        "inoutelastic" => in_out(t, in_elastic, out_elastic),
        "outinelastic" => out_in(t, out_elastic, in_elastic),
        "inback" => in_back(t),
        "outback" => out_back(t),
        "inoutback" => in_out(t, in_back, out_back),
        "outinback" => out_in(t, out_back, in_back),
        "inbounce" => in_bounce(t),
        "outbounce" => out_bounce(t),
        "inoutbounce" => in_out(t, in_bounce, out_bounce),
        "outinbounce" => out_in(t, out_bounce, in_bounce),
        _ => return None,
    };
    Some(v)
}

/// Evaluate a named easing curve (case-insensitive; Back/Elastic preserve natural overshoot;
/// unknown names fall back to linear).
#[must_use]
pub fn easing_value(name: &str, t: f64) -> f64 {
    let clamped = clamp01(t);
    let low = name.trim().to_ascii_lowercase();
    eval_easing_lower(&low, clamped).unwrap_or(clamped)
}

/// Evaluate a scalar timeline transition curve (`linear`, `easein`, `easeout`, `easeinout`,
/// `bezier`, or any of the 41 `QEasingCurve` names), matching `easing.transition_curve_value`.
#[must_use]
pub fn transition_curve_value(name: &str, t: f64) -> f64 {
    let x = clamp01(t);
    let low = name.trim().to_ascii_lowercase();
    match low.as_str() {
        "easein" => clamp01(in_quad(x)),
        "easeout" => clamp01(out_quad(x)),
        "easeinout" => clamp01(x * x * (3.0 - 2.0 * x)),
        "bezier" => {
            let inv = 1.0 - x;
            clamp01(0.3 * inv * inv * x + 3.0 * inv * x * x + x * x * x)
        }
        _ => eval_easing_lower(&low, x).unwrap_or(x),
    }
}

/// Build an evenly sampled lookup table of length `size.max(2)`.
#[must_use]
pub fn easing_lut(name: &str, size: usize) -> Vec<f64> {
    let n = size.max(2);
    let denom = (n - 1) as f64;
    (0..n)
        .map(|i| transition_curve_value(name, (i as f64) / denom))
        .collect()
}

/// Evaluate array transition gains matching `PlaybackEngine._clip_transition_gains` (5 legacy
/// closed-form formulas + 1024-entry LUT for easing library names).
#[must_use]
pub fn transition_curve_gains(
    name: &str,
    tt: &[f32],
    enabled: bool,
    strategy: &str,
    fade_in: bool,
    ease_lut: Option<&[f32; 256]>,
) -> Vec<f32> {
    let mut out = Vec::with_capacity(tt.len());
    if !enabled {
        for &raw in tt {
            let t = raw.clamp(0.0, 1.0);
            let g = match ease_lut {
                None => t * t * (3.0 - 2.0 * t),
                Some(lut) => {
                    let idx = ((t * 255.0) as isize).clamp(0, 255) as usize;
                    lut[idx]
                }
            };
            out.push(g);
        }
        return out;
    }

    let low = name.trim().to_ascii_lowercase();
    let lib_lut: Option<Vec<f64>> = if !matches!(
        low.as_str(),
        "" | "linear" | "easein" | "easeout" | "easeinout" | "bezier"
    ) && eval_easing_lower(&low, 0.5).is_some()
    {
        Some(easing_lut(&low, 1024))
    } else {
        None
    };

    for &raw in tt {
        let t = raw.clamp(0.0, 1.0);
        let base = match low.as_str() {
            "easein" => t * t,
            "easeout" => {
                let inv = 1.0 - t;
                1.0 - inv * inv
            }
            "easeinout" => t * t * (3.0 - 2.0 * t),
            "bezier" => {
                let inv = 1.0 - t;
                0.3 * inv * inv * t + 3.0 * inv * t * t + t * t * t
            }
            _ => match &lib_lut {
                Some(lut) => {
                    let idx = ((f64::from(t) * 1023.0).round_ties_even() as isize).clamp(0, 1023)
                        as usize;
                    lut[idx] as f32
                }
                None => t,
            },
        };
        let shaped = apply_transition_strategy(f64::from(base), f64::from(t), strategy, fade_in);
        out.push(shaped.clamp(0.0, 1.0) as f32);
    }
    out
}

/// Apply one of the 7 F14 transition strategy modifiers matching
/// `PlaybackEngine._clip_transition_gain`.
#[must_use]
pub fn apply_transition_strategy(gain: f64, progress: f64, strategy: &str, fade_in: bool) -> f64 {
    let out = match strategy.trim().to_ascii_lowercase().as_str() {
        "immediate" => 1.0,
        "decelerate" if !fade_in => gain.max(0.0).sqrt(),
        "hold_decay" if !fade_in => {
            if progress >= 0.6 {
                1.0
            } else {
                (progress / 0.6).clamp(0.0, 1.0)
            }
        }
        "step_down" => {
            let scaled = gain * 4.0;
            if fade_in {
                scaled.floor() / 4.0
            } else {
                scaled.ceil() / 4.0
            }
        }
        "smooth_ease" => gain * gain * gain * (gain * (gain * 6.0 - 15.0) + 10.0),
        "delay_then_cut" if !fade_in => 1.0,
        _ => gain,
    };
    out.clamp(0.0, 1.0)
}
