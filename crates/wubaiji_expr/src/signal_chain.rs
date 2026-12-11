//! Bounded Modifier Studio signal chain steps for `ClipPostProgram`.
//!
//! Matches `01-源码-worktree/src/core/modifier_graph.py` and
//! `01-源码-worktree/src/engine/modifier_graph_signal.py` exactly, including parameter ranges,
//! default values, and clamping to `[0.0, 1.0]` after each active step.

use std::collections::{BTreeSet, HashMap};

use serde::Deserialize;
use serde_json::Value as JsonValue;

use crate::error::ExprError;
use crate::vm::Value;

/// Maximum number of modifier steps in a single `ClipPostProgram` signal chain.
pub const MAX_SIGNAL_CHAIN_STEPS: usize = 128;

const BANDS: [&str; 3] = ["low", "mid", "high"];

/// Raw serialized Modifier Studio step inside `ClipPostProgram.signal_chain`.
#[derive(Debug, Clone, Deserialize)]
pub struct RawSignalChainStep {
    pub kind: String,
    #[serde(default)]
    pub params: HashMap<String, JsonValue>,
}

/// Validated, normalized Modifier Studio signal chain processor step.
#[derive(Debug, Clone, PartialEq)]
pub enum SignalChainStep {
    ClipSmooth {
        mix: f64,
    },
    ClipPumpPrecharge {
        lead_ms: u32,
    },
    ClipMotorForce {
        gain: f64,
        offset: f64,
    },
    AudioEnvelope {
        band: usize,
        gain: f64,
        mix: f64,
    },
    AudioBandSplit {
        band: usize,
        threshold: f64,
        mix: f64,
    },
    LinkerMap {
        gain: f64,
        mix: f64,
    },
    ModularCurve {
        gain: f64,
    },
    SignalInvert {
        mix: f64,
    },
    SignalGain {
        gain: f64,
        offset: f64,
    },
    SignalLimit {
        lower: f64,
        upper: f64,
    },
    SignalQuantize {
        levels: u32,
        mix: f64,
    },
    WireGain {
        gain: f64,
    },
}

fn read_param(
    params: &HashMap<String, JsonValue>,
    key: &str,
    lower: f64,
    upper: f64,
    integer: bool,
    default: f64,
) -> Result<f64, ExprError> {
    let val = match params.get(key) {
        None => default,
        Some(JsonValue::Number(n)) => n
            .as_f64()
            .ok_or_else(|| ExprError::InvalidProgram(format!("non-finite signal param '{key}'")))?,
        Some(_) => {
            return Err(ExprError::InvalidProgram(format!(
                "signal param '{key}' must be numeric"
            )));
        }
    };
    if !val.is_finite() || val < lower || val > upper {
        return Err(ExprError::InvalidProgram(format!(
            "signal param '{key}' out of range [{lower}, {upper}]"
        )));
    }
    if integer && val.fract() != 0.0 {
        return Err(ExprError::InvalidProgram(format!(
            "signal param '{key}' must be an integer"
        )));
    }
    Ok(val)
}

/// Validate and normalize raw `signal_chain` steps (at most [`MAX_SIGNAL_CHAIN_STEPS`]).
pub fn prepare_chain(rows: &[RawSignalChainStep]) -> Result<Vec<SignalChainStep>, ExprError> {
    if rows.len() > MAX_SIGNAL_CHAIN_STEPS {
        return Err(ExprError::BudgetExceeded(format!(
            "signal_chain exceeds {MAX_SIGNAL_CHAIN_STEPS} steps"
        )));
    }
    let mut out = Vec::with_capacity(rows.len());
    for row in rows {
        let p = &row.params;
        let step = match row.kind.as_str() {
            "wire_gain" => {
                let gain = match p.get("gain") {
                    Some(JsonValue::Number(n)) => n.as_f64().unwrap_or(f64::NAN),
                    _ => f64::NAN,
                };
                if !gain.is_finite() || !(0.0..=2.0).contains(&gain) {
                    return Err(ExprError::InvalidProgram(
                        "wire_gain requires finite gain in [0, 2]".to_owned(),
                    ));
                }
                SignalChainStep::WireGain { gain }
            }
            "clip_smooth" => SignalChainStep::ClipSmooth {
                mix: read_param(p, "mix", 0.0, 1.0, false, 1.0)?,
            },
            "clip_pump_precharge" => SignalChainStep::ClipPumpPrecharge {
                lead_ms: read_param(p, "lead_ms", 1.0, 5000.0, true, 200.0)? as u32,
            },
            "clip_motor_force" => SignalChainStep::ClipMotorForce {
                gain: read_param(p, "gain", 0.1, 2.0, false, 1.0)?,
                offset: read_param(p, "offset", -1.0, 1.0, false, 0.0)?,
            },
            "audio_envelope" => SignalChainStep::AudioEnvelope {
                band: read_param(p, "band", 0.0, 2.0, true, 0.0)? as usize,
                gain: read_param(p, "gain", 0.1, 2.0, false, 1.0)?,
                mix: read_param(p, "mix", 0.0, 1.0, false, 1.0)?,
            },
            "audio_band_split" => SignalChainStep::AudioBandSplit {
                band: read_param(p, "band", 0.0, 2.0, true, 0.0)? as usize,
                threshold: read_param(p, "threshold", 0.0, 1.0, false, 0.5)?,
                mix: read_param(p, "mix", 0.0, 1.0, false, 1.0)?,
            },
            "linker_map" => SignalChainStep::LinkerMap {
                gain: read_param(p, "gain", 0.1, 2.0, false, 1.0)?,
                mix: read_param(p, "mix", 0.0, 1.0, false, 1.0)?,
            },
            "modular_curve" => SignalChainStep::ModularCurve {
                gain: read_param(p, "gain", 0.1, 2.0, false, 1.0)?,
            },
            "signal_invert" => SignalChainStep::SignalInvert {
                mix: read_param(p, "mix", 0.0, 1.0, false, 1.0)?,
            },
            "signal_gain" => SignalChainStep::SignalGain {
                gain: read_param(p, "gain", 0.1, 2.0, false, 1.0)?,
                offset: read_param(p, "offset", -1.0, 1.0, false, 0.0)?,
            },
            "signal_limit" => {
                let lower = read_param(p, "lower", 0.0, 1.0, false, 0.0)?;
                let upper = read_param(p, "upper", 0.0, 1.0, false, 1.0)?;
                if lower > upper {
                    return Err(ExprError::InvalidProgram(
                        "signal_limit upper must be >= lower".to_owned(),
                    ));
                }
                SignalChainStep::SignalLimit { lower, upper }
            }
            "signal_quantize" => SignalChainStep::SignalQuantize {
                levels: read_param(p, "levels", 2.0, 256.0, true, 8.0)? as u32,
                mix: read_param(p, "mix", 0.0, 1.0, false, 1.0)?,
            },
            other => {
                return Err(ExprError::InvalidProgram(format!(
                    "unsupported signal_chain processor: {other}"
                )));
            }
        };
        out.push(step);
    }
    Ok(out)
}

/// Collect implicit context variable names required by a prepared signal chain.
pub fn context_fields(steps: &[SignalChainStep], channel: &str) -> BTreeSet<String> {
    let mut fields = BTreeSet::new();
    for step in steps {
        match *step {
            SignalChainStep::AudioEnvelope { band, .. }
            | SignalChainStep::AudioBandSplit { band, .. } => {
                if let Some(name) = BANDS.get(band) {
                    fields.insert((*name).to_owned());
                }
            }
            SignalChainStep::LinkerMap { .. } => {
                fields.insert(format!("ref_{channel}"));
            }
            _ => {}
        }
    }
    fields
}

fn sample_ctx_at(env: &HashMap<String, Value>, key: &str, idx: usize) -> f64 {
    let raw = match env.get(key) {
        Some(Value::Scalar(s)) => *s,
        Some(Value::Vec(v)) => v.get(idx).copied().unwrap_or(0.0),
        None => 0.0,
    };
    if raw.is_finite() { raw } else { 0.0 }
}

/// Execute normalized `signal_chain` steps over normalized `[0.0, 1.0]` fixture samples.
pub fn run_chain(
    samples: &[f64],
    steps: &[SignalChainStep],
    channel: &str,
    env: &HashMap<String, Value>,
) -> Vec<f64> {
    let mut value: Vec<f64> = samples
        .iter()
        .map(|&v| {
            if v.is_finite() {
                v.clamp(0.0, 1.0)
            } else {
                0.0
            }
        })
        .collect();
    let ref_key = format!("ref_{channel}");
    for step in steps {
        let raw_wet = match *step {
            SignalChainStep::ClipSmooth { mix }
            | SignalChainStep::AudioEnvelope { mix, .. }
            | SignalChainStep::AudioBandSplit { mix, .. }
            | SignalChainStep::LinkerMap { mix, .. }
            | SignalChainStep::SignalInvert { mix }
            | SignalChainStep::SignalQuantize { mix, .. } => mix,
            SignalChainStep::ClipPumpPrecharge { .. }
            | SignalChainStep::ClipMotorForce { .. }
            | SignalChainStep::ModularCurve { .. }
            | SignalChainStep::SignalGain { .. }
            | SignalChainStep::SignalLimit { .. }
            | SignalChainStep::WireGain { .. } => 1.0,
        };
        if !raw_wet.is_finite() || raw_wet <= 0.0 {
            continue;
        }
        let wet = raw_wet.clamp(0.0, 1.0);
        for (idx, slot) in value.iter_mut().enumerate() {
            let v = if slot.is_finite() {
                slot.clamp(0.0, 1.0)
            } else {
                0.0
            };
            let mapped = match *step {
                SignalChainStep::ClipMotorForce { gain, offset }
                | SignalChainStep::SignalGain { gain, offset } => v * gain + offset,
                SignalChainStep::WireGain { gain } => {
                    if gain.is_finite() {
                        v * gain
                    } else {
                        0.0
                    }
                }
                SignalChainStep::ClipSmooth { .. } => v * v * (3.0 - 2.0 * v),
                SignalChainStep::ModularCurve { gain } => {
                    if gain.is_finite() && gain > 0.0 {
                        v.powf(1.0 / gain)
                    } else {
                        0.0
                    }
                }
                SignalChainStep::SignalInvert { .. } => 1.0 - v,
                SignalChainStep::SignalLimit { lower, upper } => {
                    if lower.is_finite() && upper.is_finite() && lower <= upper {
                        v.clamp(lower, upper)
                    } else {
                        v
                    }
                }
                SignalChainStep::SignalQuantize { levels, .. } => {
                    if levels <= 1 {
                        v
                    } else {
                        let denom = f64::from(levels - 1);
                        (v * denom).round_ties_even() / denom
                    }
                }
                SignalChainStep::LinkerMap { gain, .. } => {
                    sample_ctx_at(env, &ref_key, idx) * gain / 255.0
                }
                SignalChainStep::AudioEnvelope { band, gain, .. } => BANDS
                    .get(band)
                    .map_or(0.0, |name| sample_ctx_at(env, name, idx) * gain),
                SignalChainStep::AudioBandSplit {
                    band, threshold, ..
                } => {
                    let level = BANDS
                        .get(band)
                        .map_or(0.0, |name| sample_ctx_at(env, name, idx));
                    if level >= threshold { v } else { 0.0 }
                }
                SignalChainStep::ClipPumpPrecharge { .. } => v,
            };
            let clamped = if mapped.is_finite() {
                mapped.clamp(0.0, 1.0)
            } else if mapped.is_nan() {
                0.0
            } else if mapped.is_sign_positive() {
                1.0
            } else {
                0.0
            };
            let blended = if wet == 1.0 {
                clamped
            } else {
                v + (clamped - v) * wet
            };
            *slot = if blended.is_finite() {
                blended.clamp(0.0, 1.0)
            } else {
                0.0
            };
        }
    }
    value
}
