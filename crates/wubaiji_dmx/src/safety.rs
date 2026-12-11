//! Six-state hardware safety interlock (`SafetyInterlockEngine`).
//!
//! Runs directly on 512-channel physical universe frames immediately before
//! hardware output filtering with zero heap allocation on the hot path
//! (sub-microsecond typical execution, well within the 10 us budget).
//!
//! State progression (severity ascending):
//! `Disarmed (0)` -> `Armed (1)` -> `Warning (2)` -> `SoftLimit (3)` ->
//! `HardStop (4)` -> `Blackout (5)`.
//!
//! `Blackout (5)` zeroes every output slot and remains latched until an
//! explicit [`SafetyInterlockEngine::reset`] call.

use std::collections::HashMap;

use serde::{Deserialize, Serialize};

use crate::DMX_CHANNELS;
use crate::error::DmxError;

/// Default consecutive violation threshold entering [`InterlockState::Warning`].
pub const DEFAULT_WARNING_THRESHOLD: u32 = 1;
/// Default consecutive violation threshold entering [`InterlockState::SoftLimit`].
pub const DEFAULT_SOFT_LIMIT_THRESHOLD: u32 = 3;
/// Default consecutive violation threshold entering [`InterlockState::HardStop`].
pub const DEFAULT_HARD_STOP_THRESHOLD: u32 = 6;
/// Default fraction of registered rules in [`InterlockState::HardStop`] that latches [`InterlockState::Blackout`].
pub const DEFAULT_BLACKOUT_DEVICE_RATIO: f32 = 0.5;

const fn default_warning_threshold() -> u32 {
    DEFAULT_WARNING_THRESHOLD
}

const fn default_soft_limit_threshold() -> u32 {
    DEFAULT_SOFT_LIMIT_THRESHOLD
}

const fn default_hard_stop_threshold() -> u32 {
    DEFAULT_HARD_STOP_THRESHOLD
}

const fn default_blackout_device_ratio() -> f32 {
    DEFAULT_BLACKOUT_DEVICE_RATIO
}

/// Six-state hardware safety interlock enumeration matching Python `InterlockState`.
#[repr(u8)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum InterlockState {
    /// Interlock bypassed; all DMX frames pass through untouched.
    Disarmed = 0,
    /// Interlock armed and monitoring with no active violations.
    Armed = 1,
    /// Transient violation detected; violating rule slice is clamped to `[min, max]`.
    Warning = 2,
    /// Sustained violation detected; violating rule slice is hard-clamped to `[min, max]`.
    SoftLimit = 3,
    /// Severe violation threshold reached; violating device is latched at `safe_default`.
    HardStop = 4,
    /// Global breaker tripped; all output frames are forced to zero until `reset()`.
    Blackout = 5,
}

impl InterlockState {
    /// Return the wire/FFI numeric representation (`0..=5`).
    #[must_use]
    pub const fn as_u8(self) -> u8 {
        self as u8
    }
}

impl TryFrom<u8> for InterlockState {
    type Error = DmxError;

    fn try_from(value: u8) -> Result<Self, Self::Error> {
        match value {
            0 => Ok(Self::Disarmed),
            1 => Ok(Self::Armed),
            2 => Ok(Self::Warning),
            3 => Ok(Self::SoftLimit),
            4 => Ok(Self::HardStop),
            5 => Ok(Self::Blackout),
            other => Err(DmxError::InvalidArgument(format!(
                "InterlockState out of range 0..=5: {other}"
            ))),
        }
    }
}

/// Per-fixture/channel-slice safety constraint profile matching `wubaiji.domain.dmx.SafetyInterlockRule`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SafetyInterlockRule {
    /// Stable rule identifier (optional when deserializing legacy rule payloads).
    #[serde(default)]
    pub rule_id: String,
    /// Human-readable device or constraint name.
    pub name: String,
    /// Universe number this rule monitors.
    pub universe: u32,
    /// 0-based channel offset inside the 512-channel universe.
    pub start_channel: usize,
    /// Number of contiguous channels covered by this rule (`>= 1`).
    pub num_channels: usize,
    /// Per-channel inclusive minimum safe DMX value.
    #[serde(alias = "min")]
    pub min_values: Vec<f32>,
    /// Per-channel inclusive maximum safe DMX value.
    #[serde(alias = "max")]
    pub max_values: Vec<f32>,
    /// Per-channel maximum absolute frame-to-frame delta.
    pub max_change_rate: Vec<f32>,
    /// Per-channel fallback DMX value emitted once the rule reaches [`InterlockState::HardStop`].
    pub safe_default: Vec<f32>,
    /// Consecutive violation count required to enter `Warning` (default `1`).
    #[serde(default = "default_warning_threshold")]
    pub warning_threshold: u32,
    /// Consecutive violation count required to enter `SoftLimit` (default `3`).
    #[serde(default = "default_soft_limit_threshold")]
    pub soft_limit_threshold: u32,
    /// Consecutive violation count required to enter `HardStop` (default `6`).
    #[serde(default = "default_hard_stop_threshold")]
    pub hard_stop_threshold: u32,
    /// Ratio of rules in `HardStop` that latches global `Blackout` (default `0.5`).
    #[serde(default = "default_blackout_device_ratio")]
    pub blackout_device_ratio: f32,
}

impl SafetyInterlockRule {
    /// Construct a rule whose per-channel bounds are uniform across `num_channels`.
    #[allow(clippy::too_many_arguments)]
    pub fn uniform(
        rule_id: impl Into<String>,
        name: impl Into<String>,
        universe: u32,
        start_channel: usize,
        num_channels: usize,
        min_val: f32,
        max_val: f32,
        max_change_rate: f32,
        safe_default_val: f32,
    ) -> Result<Self, DmxError> {
        let rule = Self {
            rule_id: rule_id.into(),
            name: name.into(),
            universe,
            start_channel,
            num_channels,
            min_values: vec![min_val; num_channels],
            max_values: vec![max_val; num_channels],
            max_change_rate: vec![max_change_rate; num_channels],
            safe_default: vec![safe_default_val; num_channels],
            warning_threshold: DEFAULT_WARNING_THRESHOLD,
            soft_limit_threshold: DEFAULT_SOFT_LIMIT_THRESHOLD,
            hard_stop_threshold: DEFAULT_HARD_STOP_THRESHOLD,
            blackout_device_ratio: DEFAULT_BLACKOUT_DEVICE_RATIO,
        };
        rule.validate()?;
        Ok(rule)
    }

    /// Validate slice bounds, vector lengths, finiteness, and monotonic thresholds.
    pub fn validate(&self) -> Result<(), DmxError> {
        let end = self
            .start_channel
            .checked_add(self.num_channels)
            .ok_or_else(|| {
                DmxError::InvalidArgument(format!("rule '{}': channel range overflow", self.name))
            })?;
        if self.num_channels == 0 || end > DMX_CHANNELS {
            return Err(DmxError::InvalidArgument(format!(
                "rule '{}': slice [{}..{}) outside 0..{}",
                self.name, self.start_channel, end, DMX_CHANNELS
            )));
        }
        for (field, values) in [
            ("min_values", &self.min_values),
            ("max_values", &self.max_values),
            ("max_change_rate", &self.max_change_rate),
            ("safe_default", &self.safe_default),
        ] {
            if values.len() != self.num_channels {
                return Err(DmxError::InvalidLength {
                    field,
                    expected: self.num_channels,
                    actual: values.len(),
                });
            }
            if values.iter().any(|v| !v.is_finite()) {
                return Err(DmxError::InvalidArgument(format!(
                    "rule '{}': {field} contains non-finite value",
                    self.name
                )));
            }
        }
        for i in 0..self.num_channels {
            if self.min_values[i] > self.max_values[i] {
                return Err(DmxError::InvalidArgument(format!(
                    "rule '{}': min_values[{i}] ({}) > max_values[{i}] ({})",
                    self.name, self.min_values[i], self.max_values[i]
                )));
            }
            if self.max_change_rate[i] < 0.0 {
                return Err(DmxError::InvalidArgument(format!(
                    "rule '{}': max_change_rate[{i}] must be non-negative",
                    self.name
                )));
            }
        }
        if !self.blackout_device_ratio.is_finite()
            || self.blackout_device_ratio <= 0.0
            || self.blackout_device_ratio > 1.0
        {
            return Err(DmxError::InvalidArgument(format!(
                "rule '{}': blackout_device_ratio must be in (0.0, 1.0], got {}",
                self.name, self.blackout_device_ratio
            )));
        }
        Ok(())
    }
}

#[derive(Debug, Clone)]
struct RuleSlot {
    rule: SafetyInterlockRule,
    state: InterlockState,
    violations: u32,
    last_values: Vec<f32>,
    has_last: bool,
    warning_threshold: u32,
    soft_limit_threshold: u32,
    hard_stop_threshold: u32,
}

impl RuleSlot {
    fn new(rule: SafetyInterlockRule, armed: bool) -> Self {
        let len = rule.num_channels;
        let warning_threshold = rule.warning_threshold.max(1);
        let soft_limit_threshold = rule.soft_limit_threshold.max(warning_threshold);
        let hard_stop_threshold = rule.hard_stop_threshold.max(soft_limit_threshold);
        Self {
            rule,
            state: if armed {
                InterlockState::Armed
            } else {
                InterlockState::Disarmed
            },
            violations: 0,
            last_values: vec![0.0; len],
            has_last: false,
            warning_threshold,
            soft_limit_threshold,
            hard_stop_threshold,
        }
    }

    fn reset(&mut self, armed: bool) {
        self.state = if armed {
            InterlockState::Armed
        } else {
            InterlockState::Disarmed
        };
        self.violations = 0;
        self.has_last = false;
    }
}

/// Six-state hardware safety interlock operating on per-universe 512-byte frames.
#[derive(Debug, Clone)]
pub struct SafetyInterlockEngine {
    slots: Vec<RuleSlot>,
    by_universe: HashMap<u32, Vec<usize>>,
    global_state: InterlockState,
    warning_threshold: u32,
    soft_limit_threshold: u32,
    hard_stop_threshold: u32,
    blackout_device_ratio: f32,
    revision: u64,
}

impl Default for SafetyInterlockEngine {
    fn default() -> Self {
        Self::new()
    }
}

impl SafetyInterlockEngine {
    /// Create a new interlock engine in [`InterlockState::Disarmed`] with default thresholds.
    #[must_use]
    pub fn new() -> Self {
        Self {
            slots: Vec::new(),
            by_universe: HashMap::new(),
            global_state: InterlockState::Disarmed,
            warning_threshold: DEFAULT_WARNING_THRESHOLD,
            soft_limit_threshold: DEFAULT_SOFT_LIMIT_THRESHOLD,
            hard_stop_threshold: DEFAULT_HARD_STOP_THRESHOLD,
            blackout_device_ratio: DEFAULT_BLACKOUT_DEVICE_RATIO,
            revision: 0,
        }
    }

    /// Monotonic configuration/state revision incremented on every control mutation or blackout latch.
    #[must_use]
    pub const fn revision(&self) -> u64 {
        self.revision
    }

    /// Replace all registered constraint rules from a validated slice.
    ///
    /// If the engine is currently in [`InterlockState::Blackout`], the blackout latch
    /// is preserved until [`Self::reset`] is explicitly invoked.
    pub fn set_rules(&mut self, rules: Vec<SafetyInterlockRule>) -> Result<(), DmxError> {
        for rule in &rules {
            rule.validate()?;
        }
        let armed = self.global_state >= InterlockState::Armed;
        let mut slots = Vec::with_capacity(rules.len());
        let mut by_universe: HashMap<u32, Vec<usize>> = HashMap::new();
        let mut effective_ratio = DEFAULT_BLACKOUT_DEVICE_RATIO;
        let mut saw_custom_ratio = false;

        for (idx, rule) in rules.into_iter().enumerate() {
            if (rule.blackout_device_ratio - DEFAULT_BLACKOUT_DEVICE_RATIO).abs() > f32::EPSILON {
                effective_ratio = if saw_custom_ratio {
                    effective_ratio.min(rule.blackout_device_ratio)
                } else {
                    saw_custom_ratio = true;
                    rule.blackout_device_ratio
                };
            }
            by_universe.entry(rule.universe).or_default().push(idx);
            slots.push(RuleSlot::new(rule, armed));
        }

        self.slots = slots;
        self.by_universe = by_universe;
        self.blackout_device_ratio = effective_ratio.clamp(0.1, 1.0);
        if self.global_state != InterlockState::Disarmed
            && self.global_state != InterlockState::Blackout
        {
            self.global_state = InterlockState::Armed;
        }
        self.revision = self.revision.wrapping_add(1);
        Ok(())
    }

    /// Deserialize a JSON array of [`SafetyInterlockRule`] and replace all rules atomically.
    pub fn set_rules_json(&mut self, rules_json: &[u8]) -> Result<(), DmxError> {
        let rules: Vec<SafetyInterlockRule> = serde_json::from_slice(rules_json)?;
        self.set_rules(rules)
    }

    /// Append a single validated rule and return its slot index.
    pub fn add_rule(&mut self, rule: SafetyInterlockRule) -> Result<usize, DmxError> {
        rule.validate()?;
        let armed = self.global_state >= InterlockState::Armed;
        let idx = self.slots.len();
        self.by_universe.entry(rule.universe).or_default().push(idx);
        self.slots.push(RuleSlot::new(rule, armed));
        self.revision = self.revision.wrapping_add(1);
        Ok(idx)
    }

    /// Update global thresholds and propagate them to currently loaded rule slots.
    pub fn set_thresholds(
        &mut self,
        warning: Option<u32>,
        soft_limit: Option<u32>,
        hard_stop: Option<u32>,
        blackout_device_ratio: Option<f32>,
    ) -> Result<(), DmxError> {
        if let Some(ratio) = blackout_device_ratio {
            if !ratio.is_finite() || ratio <= 0.0 || ratio > 1.0 {
                return Err(DmxError::InvalidArgument(format!(
                    "blackout_device_ratio must be in (0.0, 1.0], got {ratio}"
                )));
            }
            self.blackout_device_ratio = ratio.clamp(0.1, 1.0);
        }
        if let Some(w) = warning {
            self.warning_threshold = w.max(1);
        }
        if let Some(s) = soft_limit {
            self.soft_limit_threshold = s.max(1);
        }
        if let Some(h) = hard_stop {
            self.hard_stop_threshold = h.max(1);
        }
        let w = self.warning_threshold;
        let s = self.soft_limit_threshold.max(w);
        let h = self.hard_stop_threshold.max(s);
        for slot in &mut self.slots {
            slot.warning_threshold = w;
            slot.soft_limit_threshold = s;
            slot.hard_stop_threshold = h;
        }
        self.revision = self.revision.wrapping_add(1);
        Ok(())
    }

    /// Number of currently registered rules.
    #[must_use]
    pub fn rule_count(&self) -> usize {
        self.slots.len()
    }

    /// Arm the interlock engine.
    ///
    /// A latched [`InterlockState::Blackout`] cannot be cleared by `arm()`; call [`Self::reset`].
    pub fn arm(&mut self) {
        if self.global_state == InterlockState::Blackout {
            return;
        }
        self.global_state = InterlockState::Armed;
        for slot in &mut self.slots {
            if slot.state == InterlockState::Disarmed {
                slot.state = InterlockState::Armed;
            }
        }
        self.revision = self.revision.wrapping_add(1);
    }

    /// Disarm the interlock engine and clear transient monitoring state.
    ///
    /// A latched [`InterlockState::Blackout`] stays latched until explicit [`Self::reset`].
    pub fn disarm(&mut self) {
        if self.global_state == InterlockState::Blackout {
            return;
        }
        self.global_state = InterlockState::Disarmed;
        for slot in &mut self.slots {
            slot.reset(false);
        }
        self.revision = self.revision.wrapping_add(1);
    }

    /// Force an immediate latched global blackout (all output frames forced to 0).
    pub fn trigger_blackout(&mut self) {
        self.global_state = InterlockState::Blackout;
        self.revision = self.revision.wrapping_add(1);
    }

    /// Explicitly release a latched blackout and reset all violation counters/states to `Armed`.
    ///
    /// No-op when currently [`InterlockState::Disarmed`].
    pub fn reset(&mut self) {
        if self.global_state == InterlockState::Disarmed {
            return;
        }
        self.global_state = InterlockState::Armed;
        for slot in &mut self.slots {
            slot.reset(true);
        }
        self.revision = self.revision.wrapping_add(1);
    }

    /// Current global interlock state (`0..=5`).
    ///
    /// Matches legacy `SafetyInterlock.state` and the Golden Twin Oracle: remains
    /// [`InterlockState::Armed`] while individual devices enter `Warning`, `SoftLimit`,
    /// or `HardStop` below `blackout_device_ratio`, then transitions directly to and
    /// latches [`InterlockState::Blackout`] until explicit [`Self::reset`].
    /// Inspect per-device states via [`Self::device_state`] or [`Self::max_device_state`].
    #[must_use]
    pub const fn state(&self) -> InterlockState {
        self.global_state
    }

    /// Return the highest severity state across global and per-rule device states (`0..=5`).
    #[must_use]
    pub fn max_device_state(&self) -> InterlockState {
        let mut highest = self.global_state;
        for slot in &self.slots {
            if slot.state > highest {
                highest = slot.state;
            }
        }
        highest
    }

    /// Returns `true` when the engine is armed (any state `>= Armed`, including `Blackout`).
    #[must_use]
    pub const fn is_armed(&self) -> bool {
        self.global_state.as_u8() >= InterlockState::Armed.as_u8()
    }

    /// Inspect the current state of an individual rule slot, if present.
    #[must_use]
    pub fn device_state(&self, index: usize) -> Option<InterlockState> {
        self.slots.get(index).map(|slot| slot.state)
    }

    /// Evaluate all rules bound to `universe` on a fixed 512-byte DMX frame.
    ///
    /// Allocation-free on every code path.
    pub fn process(&mut self, universe: u32, frame: &[u8; DMX_CHANNELS]) -> [u8; DMX_CHANNELS] {
        match self.global_state {
            InterlockState::Disarmed => return *frame,
            InterlockState::Blackout => return [0u8; DMX_CHANNELS],
            InterlockState::Armed
            | InterlockState::Warning
            | InterlockState::SoftLimit
            | InterlockState::HardStop => {}
        }

        let Some(indices) = self.by_universe.get(&universe) else {
            return *frame;
        };
        if indices.is_empty() {
            return *frame;
        }

        let mut out = *frame;
        let mut any_hard_stop = false;

        for &idx in indices {
            let slot = &mut self.slots[idx];
            if slot.state == InterlockState::Disarmed {
                continue;
            }
            let start = slot.rule.start_channel;
            let len = slot.rule.num_channels;
            let slice = &mut out[start..start + len];

            let mut has_violation = false;
            for i in 0..len {
                let v = f32::from(slice[i]);
                if v < slot.rule.min_values[i] || v > slot.rule.max_values[i] {
                    has_violation = true;
                    break;
                }
                if slot.has_last && (v - slot.last_values[i]).abs() > slot.rule.max_change_rate[i] {
                    has_violation = true;
                    break;
                }
            }

            if has_violation {
                slot.violations = slot.violations.saturating_add(1);
                let count = slot.violations;
                // Exact legacy `safety_interlock.py:333-351` & Golden Twin Oracle parity:
                // stepping sequentially ARMED -> WARNING (1) -> SOFT_LIMIT (3) enters
                // HARD_STOP at `count >= hard_stop_threshold + 3` (default 9).
                match slot.state {
                    InterlockState::Armed => {
                        if count >= slot.hard_stop_threshold {
                            slot.state = InterlockState::HardStop;
                        } else if count >= slot.soft_limit_threshold {
                            slot.state = InterlockState::SoftLimit;
                        } else if count >= slot.warning_threshold {
                            slot.state = InterlockState::Warning;
                        }
                    }
                    InterlockState::Warning => {
                        if count >= slot.hard_stop_threshold {
                            slot.state = InterlockState::HardStop;
                        } else if count >= slot.soft_limit_threshold {
                            slot.state = InterlockState::SoftLimit;
                        }
                    }
                    InterlockState::SoftLimit => {
                        if count >= slot.hard_stop_threshold.saturating_add(3) {
                            slot.state = InterlockState::HardStop;
                        }
                    }
                    InterlockState::Disarmed
                    | InterlockState::HardStop
                    | InterlockState::Blackout => {}
                }
            } else if slot.violations > 0 {
                slot.violations -= 1;
            } else if matches!(
                slot.state,
                InterlockState::Warning | InterlockState::SoftLimit
            ) {
                slot.state = InterlockState::Armed;
            }

            match slot.state {
                InterlockState::HardStop | InterlockState::Blackout => {
                    for i in 0..len {
                        let safe = slot.rule.safe_default[i];
                        slot.last_values[i] = safe;
                        slice[i] = round_clamp_u8(safe);
                    }
                    any_hard_stop = true;
                }
                InterlockState::Warning | InterlockState::SoftLimit => {
                    for i in 0..len {
                        let clamped = f32::from(slice[i])
                            .clamp(slot.rule.min_values[i], slot.rule.max_values[i]);
                        slot.last_values[i] = clamped;
                        slice[i] = round_clamp_u8(clamped);
                    }
                }
                InterlockState::Armed | InterlockState::Disarmed => {
                    for i in 0..len {
                        slot.last_values[i] = f32::from(slice[i]);
                    }
                }
            }
            slot.has_last = true;
        }

        if any_hard_stop && !self.slots.is_empty() {
            let hard_stop_count = self
                .slots
                .iter()
                .filter(|slot| slot.state >= InterlockState::HardStop)
                .count();
            let ratio = (hard_stop_count as f32) / (self.slots.len() as f32);
            if ratio >= self.blackout_device_ratio {
                self.global_state = InterlockState::Blackout;
                self.revision = self.revision.wrapping_add(1);
                return [0u8; DMX_CHANNELS];
            }
        }

        out
    }

    /// Read-only interlock preview without advancing violation counters, states, or `last_values`.
    ///
    /// Used by non-hardware inspection paths (`mix_universe`) so UI monitors never trip
    /// stateful interlock counters while still accurately reflecting blackout, hard-stop,
    /// and clamping constraints.
    #[must_use]
    pub fn preview(&self, universe: u32, frame: &[u8; DMX_CHANNELS]) -> [u8; DMX_CHANNELS] {
        match self.global_state {
            InterlockState::Disarmed => return *frame,
            InterlockState::Blackout => return [0u8; DMX_CHANNELS],
            InterlockState::Armed
            | InterlockState::Warning
            | InterlockState::SoftLimit
            | InterlockState::HardStop => {}
        }

        let Some(indices) = self.by_universe.get(&universe) else {
            return *frame;
        };
        if indices.is_empty() {
            return *frame;
        }

        let mut out = *frame;
        for &idx in indices {
            let slot = &self.slots[idx];
            if slot.state == InterlockState::Disarmed {
                continue;
            }
            let start = slot.rule.start_channel;
            let len = slot.rule.num_channels;
            let slice = &mut out[start..start + len];
            match slot.state {
                InterlockState::HardStop | InterlockState::Blackout => {
                    for i in 0..len {
                        slice[i] = round_clamp_u8(slot.rule.safe_default[i]);
                    }
                }
                InterlockState::Warning | InterlockState::SoftLimit => {
                    for i in 0..len {
                        let clamped = f32::from(slice[i])
                            .clamp(slot.rule.min_values[i], slot.rule.max_values[i]);
                        slice[i] = round_clamp_u8(clamped);
                    }
                }
                InterlockState::Armed => {
                    if slot.warning_threshold <= 1 {
                        let mut has_violation = false;
                        for i in 0..len {
                            let v = f32::from(slice[i]);
                            if v < slot.rule.min_values[i] || v > slot.rule.max_values[i] {
                                has_violation = true;
                                break;
                            }
                            if slot.has_last
                                && (v - slot.last_values[i]).abs() > slot.rule.max_change_rate[i]
                            {
                                has_violation = true;
                                break;
                            }
                        }
                        if has_violation {
                            for i in 0..len {
                                let clamped = f32::from(slice[i])
                                    .clamp(slot.rule.min_values[i], slot.rule.max_values[i]);
                                slice[i] = round_clamp_u8(clamped);
                            }
                        }
                    }
                }
                InterlockState::Disarmed => {}
            }
        }
        out
    }

    /// Slice-accepting wrapper around [`Self::process`] verifying exact 512-byte length.
    pub fn process_slice(
        &mut self,
        universe: u32,
        frame: &[u8],
    ) -> Result<[u8; DMX_CHANNELS], DmxError> {
        let arr: &[u8; DMX_CHANNELS] = frame.try_into().map_err(|_| DmxError::InvalidLength {
            field: "frame",
            expected: DMX_CHANNELS,
            actual: frame.len(),
        })?;
        Ok(self.process(universe, arr))
    }
}

#[inline]
fn round_clamp_u8(v: f32) -> u8 {
    v.round_ties_even().clamp(0.0, 255.0) as u8
}
