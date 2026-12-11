//! 15-layer sparse DMX512 mixer engine (`DmxMixerEngine`), QLC+ Grand Master
//! reducer, idle-default policy, and 8-bit logical to 16-bit coarse/fine split.

use std::collections::{BTreeSet, HashMap};
use std::str::FromStr;

use crate::error::DmxError;
use crate::safety::{InterlockState, SafetyInterlockEngine};
use crate::xy_reference::{
    XyReferenceSpec, apply_xy_reference_to_physical, build_xy_reference_map_from_project_json,
};
use crate::{DEFAULT_GRAND_MASTER, DMX_CHANNELS, MOTOR_CENTER_HOME, MOTOR_FINE_HOME};

/// High-level tier in the 15-layer DMX mixing stack.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum DmxLayerCategory {
    /// Absolute baseline layer resolved in ascending priority order.
    Base,
    /// Dynamic modulation / generative layer (direct absolute, audio HTP, or relative offset).
    Shape,
    /// Top-level playback / preview override layer.
    Clip,
}

/// All 15 named DMX mixing layers matching `wubaiji.domain.enums.DmxLayerId`.
#[repr(usize)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum DmxLayerId {
    Fader = 0,
    Programmer = 1,
    Tester = 2,
    Linker = 3,
    Effect = 4,
    EffectAuto = 5,
    Matrix = 6,
    MatrixAudio = 7,
    Audio = 8,
    Joystick = 9,
    ClipTraj = 10,
    MlLab = 11,
    ClipPlayback = 12,
    ClipPreview = 13,
    Timeline = 14,
}

impl DmxLayerId {
    /// Total number of mixing layers.
    pub const COUNT: usize = 15;

    /// Canonical order of all 15 layers matching `ALL_LAYER_ORDER`.
    pub const ALL: [Self; Self::COUNT] = [
        Self::Fader,
        Self::Programmer,
        Self::Tester,
        Self::Linker,
        Self::Effect,
        Self::EffectAuto,
        Self::Matrix,
        Self::MatrixAudio,
        Self::Audio,
        Self::Joystick,
        Self::ClipTraj,
        Self::MlLab,
        Self::ClipPlayback,
        Self::ClipPreview,
        Self::Timeline,
    ];

    /// Ascending LTP priority order for BASE layers (`fader < programmer < tester < linker`).
    pub const BASE: [Self; 4] = [Self::Fader, Self::Programmer, Self::Tester, Self::Linker];

    /// Traversal order for SHAPE layers.
    pub const SHAPE: [Self; 8] = [
        Self::Effect,
        Self::EffectAuto,
        Self::Matrix,
        Self::MatrixAudio,
        Self::Audio,
        Self::Joystick,
        Self::ClipTraj,
        Self::MlLab,
    ];

    /// Canonical declaration list for CLIP layers (`CLIP_LAYER_ORDER`).
    pub const CLIP: [Self; 3] = [Self::ClipPlayback, Self::ClipPreview, Self::Timeline];

    /// Deterministic runtime override application order matching legacy
    /// `NetworkManager._mix_one_universe` and `_mix_universes_batch`
    /// (`clip_preview` overrides `clip_playback`, which overrides legacy `timeline`).
    pub const CLIP_OVERRIDE_ORDER: [Self; 3] =
        [Self::Timeline, Self::ClipPlayback, Self::ClipPreview];

    /// Canonical string identifier matching Python `DmxLayerId.value`.
    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Fader => "fader",
            Self::Programmer => "programmer",
            Self::Tester => "tester",
            Self::Linker => "linker",
            Self::Effect => "effect",
            Self::EffectAuto => "effect_auto",
            Self::Matrix => "matrix",
            Self::MatrixAudio => "matrix_audio",
            Self::Audio => "audio",
            Self::Joystick => "joystick",
            Self::ClipTraj => "clip_traj",
            Self::MlLab => "ml_lab",
            Self::ClipPlayback => "clip_playback",
            Self::ClipPreview => "clip_preview",
            Self::Timeline => "timeline",
        }
    }

    /// Zero-based slot index (`0..15`).
    #[inline]
    #[must_use]
    pub const fn index(self) -> usize {
        self as usize
    }

    /// High-level stack tier (`Base`, `Shape`, or `Clip`).
    #[inline]
    #[must_use]
    pub const fn category(self) -> DmxLayerCategory {
        match self {
            Self::Fader | Self::Programmer | Self::Tester | Self::Linker => DmxLayerCategory::Base,
            Self::Effect
            | Self::EffectAuto
            | Self::Matrix
            | Self::MatrixAudio
            | Self::Audio
            | Self::Joystick
            | Self::ClipTraj
            | Self::MlLab => DmxLayerCategory::Shape,
            Self::ClipPlayback | Self::ClipPreview | Self::Timeline => DmxLayerCategory::Clip,
        }
    }

    /// Returns `true` for shape layers carrying absolute DMX levels rather than anchor offsets.
    #[inline]
    #[must_use]
    pub const fn is_absolute_direct(self) -> bool {
        matches!(
            self,
            Self::Effect
                | Self::EffectAuto
                | Self::Matrix
                | Self::MatrixAudio
                | Self::Audio
                | Self::MlLab
        )
    }

    /// Returns `true` for audio shape layers combined via HTP arbitration.
    #[inline]
    #[must_use]
    pub const fn is_audio_htp(self) -> bool {
        matches!(self, Self::MatrixAudio | Self::Audio)
    }

    /// Returns `true` for BASE and SHAPE layers that advance per-channel editor LTP clocks.
    #[inline]
    #[must_use]
    pub const fn is_editor_layer(self) -> bool {
        !matches!(self.category(), DmxLayerCategory::Clip)
    }
}

impl FromStr for DmxLayerId {
    type Err = DmxError;

    fn from_str(s: &str) -> Result<Self, Self::Err> {
        match s {
            "fader" => Ok(Self::Fader),
            "programmer" => Ok(Self::Programmer),
            "tester" => Ok(Self::Tester),
            "linker" => Ok(Self::Linker),
            "effect" => Ok(Self::Effect),
            "effect_auto" => Ok(Self::EffectAuto),
            "matrix" => Ok(Self::Matrix),
            "matrix_audio" => Ok(Self::MatrixAudio),
            "audio" => Ok(Self::Audio),
            "joystick" => Ok(Self::Joystick),
            "clip_traj" => Ok(Self::ClipTraj),
            "ml_lab" => Ok(Self::MlLab),
            "clip_playback" => Ok(Self::ClipPlayback),
            "clip_preview" => Ok(Self::ClipPreview),
            "timeline" => Ok(Self::Timeline),
            other => Err(DmxError::InvalidLayer(other.to_owned())),
        }
    }
}

/// Apply QLC+ `Reduce` Grand Master scaling to a fixed 512-byte DMX frame.
///
/// Formula: `floor(v * gain + 0.5)` clamped to `0..=255`.
/// Non-finite, negative, or `>= 1.0` gains return the input unchanged (zero-distortion passthrough).
#[must_use]
pub fn apply_grand_master_512(frame: &[u8; DMX_CHANNELS], gain: f64) -> [u8; DMX_CHANNELS] {
    if !gain.is_finite() || !(0.0..1.0).contains(&gain) {
        return *frame;
    }
    if gain == 0.0 {
        return [0u8; DMX_CHANNELS];
    }
    let mut out = [0u8; DMX_CHANNELS];
    for (dst, &src) in out.iter_mut().zip(frame.iter()) {
        *dst = (f64::from(src) * gain + 0.5).floor().clamp(0.0, 255.0) as u8;
    }
    out
}

/// Apply QLC+ `Reduce` Grand Master scaling to an arbitrary-length DMX slice.
///
/// Exact parity with `src/network/grand_master.py` and `RUST_CORE_SPEC.md` §2.2.
#[must_use]
pub fn apply_grand_master(frame: &[u8], gain: f64) -> Vec<u8> {
    if !gain.is_finite() || !(0.0..1.0).contains(&gain) {
        return frame.to_vec();
    }
    if gain == 0.0 {
        return vec![0u8; frame.len()];
    }
    frame
        .iter()
        .map(|&v| (f64::from(v) * gain + 0.5).floor().clamp(0.0, 255.0) as u8)
        .collect()
}

/// Map a logical `0.0..=255.0` motor position into a `(coarse, fine)` 16-bit byte pair.
///
/// Exact parity with `src/core/dmx_channel_values.py::motor_8bit_to_16bit_pair`:
/// - Non-finite inputs return `(0, 0)`.
/// - Values `>= 255.0` saturate to `(255, 255)` (`65535`).
/// - Otherwise `round_ties_even(clamp(v, 0.0, 255.0) * 256.0)` is split high/low.
#[must_use]
pub fn motor_8bit_to_16bit_pair(logical_value: f64) -> (u8, u8) {
    if !logical_value.is_finite() {
        return (0, 0);
    }
    let logical = logical_value.clamp(0.0, 255.0);
    let v16 = if logical >= 255.0 {
        u16::MAX
    } else {
        (logical * 256.0).round_ties_even().clamp(0.0, 65_535.0) as u16
    };
    (((v16 >> 8) & 0xFF) as u8, (v16 & 0xFF) as u8)
}

/// Compute the registered idle default for a fixture channel code.
///
/// Exact parity with legacy `NetworkManager._idle_default_of`:
/// - `motor_x` / `motor_y` -> `Some(128)`
/// - `motor_z` -> `Some(explicit_default.unwrap_or(128))` (preserves explicit `0` for lifts)
/// - `motor_x_fine` / `motor_y_fine` / `motor_z_fine` -> `Some(0)`
/// - `function_*` -> `None` when default is absent or `0` (metadata sentinel, not registered);
///   `Some(v)` when non-zero
/// - All other channels -> `None` (unregistered)
#[must_use]
pub fn idle_default_for_channel(channel_type: &str, explicit_default: Option<u8>) -> Option<u8> {
    match channel_type {
        "motor_x" | "motor_y" => Some(MOTOR_CENTER_HOME),
        "motor_z" => Some(explicit_default.unwrap_or(MOTOR_CENTER_HOME)),
        "motor_x_fine" | "motor_y_fine" | "motor_z_fine" => Some(MOTOR_FINE_HOME),
        other if other.starts_with("function_") => explicit_default.filter(|&v| v != 0),
        _ => None,
    }
}

/// Build `(values, mask)` 512-byte idle-default buffers from `(channel_0based, channel_type, explicit_default)` specs.
#[must_use]
pub fn build_idle_defaults(
    specs: &[(usize, &str, Option<u8>)],
) -> ([u8; DMX_CHANNELS], [u8; DMX_CHANNELS]) {
    let mut values = [0u8; DMX_CHANNELS];
    let mut mask = [0u8; DMX_CHANNELS];
    for &(addr, ch_type, explicit) in specs {
        if addr < DMX_CHANNELS
            && let Some(val) = idle_default_for_channel(ch_type, explicit)
        {
            values[addr] = val;
            mask[addr] = 1;
        }
    }
    (values, mask)
}

#[derive(Debug, Clone)]
struct LayerBuffer {
    channels: [u8; DMX_CHANNELS],
    active: [bool; DMX_CHANNELS],
    any_active: bool,
    gain: f32,
    anchor: Option<[f32; DMX_CHANNELS]>,
}

impl LayerBuffer {
    fn from_parts(
        channels: [u8; DMX_CHANNELS],
        active_mask: &[u8; DMX_CHANNELS],
        gain: f32,
        anchor: Option<&[u8; DMX_CHANNELS]>,
    ) -> Self {
        let mut active = [false; DMX_CHANNELS];
        let mut any_active = false;
        for (dst, &src) in active.iter_mut().zip(active_mask.iter()) {
            let is_on = src != 0;
            *dst = is_on;
            any_active |= is_on;
        }
        let anchor_f = anchor.map(|src| {
            let mut buf = [0.0f32; DMX_CHANNELS];
            for (dst, &b) in buf.iter_mut().zip(src.iter()) {
                *dst = f32::from(b);
            }
            buf
        });
        Self {
            channels,
            active,
            any_active,
            gain,
            anchor: anchor_f,
        }
    }
}

#[derive(Debug, Clone)]
struct MaskFrame {
    values: [u8; DMX_CHANNELS],
    active: [bool; DMX_CHANNELS],
    any_active: bool,
}

enum SafetyPass<'a> {
    None,
    Mutate(&'a mut SafetyInterlockEngine),
    Preview(&'a SafetyInterlockEngine),
}

impl MaskFrame {
    fn new(values: [u8; DMX_CHANNELS], mask: &[u8; DMX_CHANNELS]) -> Self {
        let mut active = [false; DMX_CHANNELS];
        let mut any_active = false;
        for (dst, &src) in active.iter_mut().zip(mask.iter()) {
            let is_on = src != 0;
            *dst = is_on;
            any_active |= is_on;
        }
        Self {
            values,
            active,
            any_active,
        }
    }
}

/// Pure-Rust 15-layer sparse DMX512 mixer matching `RUST_CORE_SPEC.md` §2.2
/// and `NetworkManager._mix_one_universe` (`direct` blend mode).
#[derive(Debug, Clone)]
pub struct DmxMixerEngine {
    layers: [HashMap<u32, LayerBuffer>; DmxLayerId::COUNT],
    layer_gains: [f32; DmxLayerId::COUNT],
    idle_defaults: HashMap<u32, MaskFrame>,
    xy_reference: HashMap<u32, MaskFrame>,
    xy_reference_specs: HashMap<u32, Vec<XyReferenceSpec>>,
    xy_reference_clip_freeze: bool,
    direct_anchors: HashMap<u32, [f32; DMX_CHANNELS]>,
    output_filters: HashMap<u32, [bool; DMX_CHANNELS]>,
    ltp_clock: u64,
    ltp_layer_time: [HashMap<u32, [u64; DMX_CHANNELS]>; DmxLayerId::COUNT],
    ltp_editor_time: HashMap<u32, [u64; DMX_CHANNELS]>,
    ltp_clip_time: HashMap<u32, [u64; DMX_CHANNELS]>,
    shape_gain: f32,
    grand_master: f64,
    dirty_universes: BTreeSet<u32>,
    virtual_snapshots: HashMap<u32, [u8; DMX_CHANNELS]>,
    physical_snapshots: HashMap<u32, [u8; DMX_CHANNELS]>,
    last_sent_snapshots: HashMap<u32, [u8; DMX_CHANNELS]>,
}

impl Default for DmxMixerEngine {
    fn default() -> Self {
        Self::new()
    }
}

impl DmxMixerEngine {
    /// Construct an empty mixer with `grand_master = 1.0` and `shape_gain = 1.0`.
    #[must_use]
    pub fn new() -> Self {
        Self {
            layers: std::array::from_fn(|_| HashMap::new()),
            layer_gains: [1.0; DmxLayerId::COUNT],
            idle_defaults: HashMap::new(),
            xy_reference: HashMap::new(),
            xy_reference_specs: HashMap::new(),
            xy_reference_clip_freeze: true,
            direct_anchors: HashMap::new(),
            output_filters: HashMap::new(),
            ltp_clock: 0,
            ltp_layer_time: std::array::from_fn(|_| HashMap::new()),
            ltp_editor_time: HashMap::new(),
            ltp_clip_time: HashMap::new(),
            shape_gain: 1.0,
            grand_master: DEFAULT_GRAND_MASTER,
            dirty_universes: BTreeSet::new(),
            virtual_snapshots: HashMap::new(),
            physical_snapshots: HashMap::new(),
            last_sent_snapshots: HashMap::new(),
        }
    }

    /// Set sparse per-channel idle baseline defaults for `universe`.
    ///
    /// Idle defaults apply only on channels where no authored `BASE`, `SHAPE`, or `CLIP`
    /// layer is active. Marks `universe` dirty.
    pub fn set_idle_defaults(
        &mut self,
        universe: u32,
        values: &[u8; DMX_CHANNELS],
        mask: &[u8; DMX_CHANNELS],
    ) {
        let frame = MaskFrame::new(*values, mask);
        if frame.any_active {
            self.idle_defaults.insert(universe, frame);
        } else {
            self.idle_defaults.remove(&universe);
        }
        self.dirty_universes.insert(universe);
    }

    /// Configure per-channel signed byte offsets (`offsets[i] as i8`) applied when mapping
    /// virtual frames to physical output frames on channels where `mask[i] != 0` and no clip
    /// layer owns the channel (protecting pre-recorded physical clip frames from double shifts).
    pub fn set_xy_reference(
        &mut self,
        universe: u32,
        offsets: &[u8; DMX_CHANNELS],
        mask: &[u8; DMX_CHANNELS],
    ) {
        let frame = MaskFrame::new(*offsets, mask);
        if frame.any_active {
            self.xy_reference.insert(universe, frame);
        } else {
            self.xy_reference.remove(&universe);
        }
        self.dirty_universes.insert(universe);
    }

    /// Parse full TopView XY/Z sync-reference specs (`xy_reference_by_fixture`, `z_angle_deg`,
    /// `fixture_defs`, `fixtures`) directly from a `.dmxt` project JSON payload.
    pub fn set_xy_reference_from_project_json(
        &mut self,
        project_json: &[u8],
    ) -> Result<usize, DmxError> {
        let map = build_xy_reference_map_from_project_json(project_json)?;
        let count: usize = map.values().map(Vec::len).sum();
        let old_unis: Vec<u32> = self.xy_reference_specs.keys().copied().collect();
        self.dirty_universes.extend(old_unis);
        self.dirty_universes.extend(map.keys().copied());
        self.xy_reference_specs = map;
        Ok(count)
    }

    /// Control whether active clip-owned channels bypass the forward XY reference rotation
    /// (`true` = live playback freeze; `false` = compute/recording snapshot forward transform).
    pub fn set_xy_reference_clip_freeze(&mut self, clip_freeze: bool) {
        if self.xy_reference_clip_freeze != clip_freeze {
            self.xy_reference_clip_freeze = clip_freeze;
            self.mark_all_known_dirty();
        }
    }

    /// Configure the per-universe default neutral anchor used by relative shape layers when
    /// `submit_layer` passes `anchor = None` (default is `128.0` for all 512 channels).
    pub fn set_direct_anchor(&mut self, universe: u32, anchor: &[u8; DMX_CHANNELS]) {
        let mut buf = [0.0f32; DMX_CHANNELS];
        for (dst, &b) in buf.iter_mut().zip(anchor.iter()) {
            *dst = f32::from(b);
        }
        self.direct_anchors.insert(universe, buf);
        self.dirty_universes.insert(universe);
    }

    /// Set or clear (`None` = pass-all) the per-universe hardware output pass-through mask.
    ///
    /// Channels where `allow_mask[i] == 0` are forced to `0` on the physical frame after
    /// Grand Master and SafetyInterlock without mutating the pre-GM virtual snapshot.
    pub fn set_output_filter(&mut self, universe: u32, allow_mask: Option<&[u8; DMX_CHANNELS]>) {
        match allow_mask {
            None => {
                self.output_filters.remove(&universe);
            }
            Some(raw) => {
                let mut mask = [false; DMX_CHANNELS];
                for (dst, &src) in mask.iter_mut().zip(raw.iter()) {
                    *dst = src != 0;
                }
                self.output_filters.insert(universe, mask);
            }
        }
        self.dirty_universes.insert(universe);
    }

    /// Set the global Grand Master gain (`0.0..=1.0`). Non-finite inputs are ignored.
    /// Marks all known universes dirty when the gain changes.
    pub fn set_grand_master(&mut self, gain: f64) {
        if !gain.is_finite() {
            return;
        }
        let clamped = gain.clamp(0.0, 1.0);
        if (clamped - self.grand_master).abs() == 0.0 {
            return;
        }
        self.grand_master = clamped;
        self.mark_all_known_dirty();
    }

    /// Return the current Grand Master gain (`0.0..=1.0`).
    #[must_use]
    pub const fn grand_master(&self) -> f64 {
        self.grand_master
    }

    /// Set the global relative-shape modulation gain (clamped to `0.0..=4.0`).
    pub fn set_shape_gain(&mut self, gain: f32) {
        if !gain.is_finite() {
            return;
        }
        let clamped = gain.clamp(0.0, 4.0);
        if (clamped - self.shape_gain).abs() == 0.0 {
            return;
        }
        self.shape_gain = clamped;
        self.mark_all_known_dirty();
    }

    /// Return the current global relative-shape modulation gain.
    #[must_use]
    pub const fn shape_gain(&self) -> f32 {
        self.shape_gain
    }

    /// Set an additional layer-level fade gain (`0.0..=1.0`, ignored for clip layers on mix).
    pub fn set_layer_gain(&mut self, layer: DmxLayerId, gain: f32) {
        if !gain.is_finite() {
            return;
        }
        let clamped = gain.clamp(0.0, 1.0);
        let slot = &mut self.layer_gains[layer.index()];
        if (clamped - *slot).abs() == 0.0 {
            return;
        }
        *slot = clamped;
        let unis: Vec<u32> = self.layers[layer.index()].keys().copied().collect();
        self.dirty_universes.extend(unis);
    }

    /// Submit a sparse 512-byte layer frame for `universe`.
    ///
    /// Explicitly writing value `0` with `active_mask[i] != 0` retains ownership of channel `i`,
    /// distinct from `active_mask[i] == 0` (inactive).
    pub fn submit_layer(
        &mut self,
        layer: DmxLayerId,
        universe: u32,
        channels: &[u8; DMX_CHANNELS],
        active_mask: &[u8; DMX_CHANNELS],
        gain: f32,
        anchor: Option<&[u8; DMX_CHANNELS]>,
    ) -> Result<(), DmxError> {
        if !gain.is_finite() || gain < 0.0 {
            return Err(DmxError::InvalidArgument(format!(
                "layer gain must be finite and non-negative, got {gain}"
            )));
        }
        let clamped_gain =
            if layer.category() == DmxLayerCategory::Shape && !layer.is_absolute_direct() {
                gain.clamp(0.0, 4.0)
            } else {
                gain.clamp(0.0, 1.0)
            };
        let buf = LayerBuffer::from_parts(*channels, active_mask, clamped_gain, anchor);
        if layer.is_editor_layer() && buf.any_active {
            self.ltp_clock = self.ltp_clock.saturating_add(1);
            let tick = self.ltp_clock;
            let layer_t = self.ltp_layer_time[layer.index()]
                .entry(universe)
                .or_insert([0u64; DMX_CHANNELS]);
            let editor_t = self
                .ltp_editor_time
                .entry(universe)
                .or_insert([0u64; DMX_CHANNELS]);
            for i in 0..DMX_CHANNELS {
                if buf.active[i] {
                    layer_t[i] = tick;
                    editor_t[i] = tick;
                }
            }
        }
        self.layers[layer.index()].insert(universe, buf);
        self.dirty_universes.insert(universe);
        Ok(())
    }

    /// String-and-slice convenience wrapper around [`Self::submit_layer`] validating exact 512-byte buffers.
    pub fn submit_layer_str(
        &mut self,
        layer_id: &str,
        universe: u32,
        channels: &[u8],
        active_mask: &[u8],
        gain: f32,
        anchor: Option<&[u8]>,
    ) -> Result<(), DmxError> {
        let layer = DmxLayerId::from_str(layer_id)?;
        let ch: &[u8; DMX_CHANNELS] = channels.try_into().map_err(|_| DmxError::InvalidLength {
            field: "channels",
            expected: DMX_CHANNELS,
            actual: channels.len(),
        })?;
        let mask: &[u8; DMX_CHANNELS] =
            active_mask
                .try_into()
                .map_err(|_| DmxError::InvalidLength {
                    field: "active_mask",
                    expected: DMX_CHANNELS,
                    actual: active_mask.len(),
                })?;
        let anc: Option<&[u8; DMX_CHANNELS]> = match anchor {
            None => None,
            Some(bytes) => Some(bytes.try_into().map_err(|_| DmxError::InvalidLength {
                field: "anchor",
                expected: DMX_CHANNELS,
                actual: bytes.len(),
            })?),
        };
        self.submit_layer(layer, universe, ch, mask, gain, anc)
    }

    /// Record a one-shot clip LTP takeover timestamp on active channels (play start / seek drop).
    ///
    /// Once recorded for a universe, subsequent editor layer writes (`BASE`/`SHAPE`) with a
    /// higher logical timestamp automatically reclaim control of the edited channels.
    pub fn notify_clip_takeover(&mut self, universe: u32, active_mask: &[u8; DMX_CHANNELS]) {
        let mut touched = false;
        self.ltp_clock = self.ltp_clock.saturating_add(1);
        let tick = self.ltp_clock;
        let clip_t = self
            .ltp_clip_time
            .entry(universe)
            .or_insert([0u64; DMX_CHANNELS]);
        for (dst, &src) in clip_t.iter_mut().zip(active_mask.iter()) {
            if src != 0 {
                *dst = tick;
                touched = true;
            }
        }
        if touched {
            self.dirty_universes.insert(universe);
        }
    }

    /// Clear `layer` on a single `universe`, or across all universes when `universe` is `None`.
    pub fn clear_layer(&mut self, layer: DmxLayerId, universe: Option<u32>) {
        let affected: Vec<u32> = match universe {
            Some(u) => {
                self.layers[layer.index()].remove(&u);
                vec![u]
            }
            None => self.layers[layer.index()].drain().map(|(u, _)| u).collect(),
        };
        for &u in &affected {
            if layer.is_editor_layer() {
                self.ltp_layer_time[layer.index()].remove(&u);
                self.rebuild_editor_ltp(u);
            } else {
                self.prune_clip_ltp(u);
            }
            self.dirty_universes.insert(u);
        }
    }

    /// Release all 15 layer buffers and LTP clocks while preserving idle defaults,
    /// XY references, output filters, and the Grand Master setting.
    pub fn release_all(&mut self) {
        let known = self.known_universes();
        for map in &mut self.layers {
            map.clear();
        }
        for map in &mut self.ltp_layer_time {
            map.clear();
        }
        self.ltp_editor_time.clear();
        self.ltp_clip_time.clear();
        self.dirty_universes.extend(known);
    }

    /// Clear cached last-sent baselines so the next [`Self::mix_dirty_batch`] treats all dirty
    /// universes as changed (prevents silence after stopping and restarting output transport).
    pub fn reset_sent_baseline(&mut self) {
        self.last_sent_snapshots.clear();
        self.mark_all_known_dirty();
    }

    /// Sorted list of all universes referenced by active layers, defaults, filters, or snapshots.
    #[must_use]
    pub fn known_universes(&self) -> Vec<u32> {
        let mut set = BTreeSet::new();
        for map in &self.layers {
            set.extend(map.keys().copied());
        }
        set.extend(self.idle_defaults.keys().copied());
        set.extend(self.xy_reference.keys().copied());
        set.extend(self.output_filters.keys().copied());
        set.extend(self.virtual_snapshots.keys().copied());
        set.extend(self.physical_snapshots.keys().copied());
        set.into_iter().collect()
    }

    /// Last captured pre-GM / pre-filter virtual snapshot for `universe`, if mixed.
    #[must_use]
    pub fn virtual_snapshot(&self, universe: u32) -> Option<[u8; DMX_CHANNELS]> {
        self.virtual_snapshots.get(&universe).copied()
    }

    /// Last captured post-GM / post-interlock / post-filter physical snapshot for `universe`.
    #[must_use]
    pub fn physical_snapshot(&self, universe: u32) -> Option<[u8; DMX_CHANNELS]> {
        self.physical_snapshots.get(&universe).copied()
    }

    /// Mix `universe` and return `(virtual_pre_gm_512b, physical_post_gm_filter_512b)`.
    /// Does not clear `dirty_universes`.
    pub fn mix_universe(&mut self, universe: u32) -> ([u8; DMX_CHANNELS], [u8; DMX_CHANNELS]) {
        self.mix_universe_inner(universe, SafetyPass::None)
    }

    /// Mix `universe`, running `Grand Master -> SafetyInterlock -> Output Filter` in strict order,
    /// and return `(virtual_pre_gm_512b, physical_512b)`. Does not clear `dirty_universes`.
    pub fn mix_universe_with_interlock(
        &mut self,
        universe: u32,
        safety: &mut SafetyInterlockEngine,
    ) -> ([u8; DMX_CHANNELS], [u8; DMX_CHANNELS]) {
        self.mix_universe_inner(universe, SafetyPass::Mutate(safety))
    }

    /// Mix `universe` through `Grand Master -> SafetyInterlock::preview -> Output Filter` without
    /// mutating stateful interlock violation counters or clearing `dirty_universes`.
    pub fn preview_universe_with_interlock(
        &mut self,
        universe: u32,
        safety: &SafetyInterlockEngine,
    ) -> ([u8; DMX_CHANNELS], [u8; DMX_CHANNELS]) {
        self.mix_universe_inner(universe, SafetyPass::Preview(safety))
    }

    /// Drain all dirty universes in ascending order, returning `(universe, physical_512b, changed_since_last_send)`.
    pub fn mix_dirty_batch(&mut self) -> Vec<(u32, [u8; DMX_CHANNELS], bool)> {
        self.mix_dirty_batch_inner(None)
    }

    /// Drain all dirty universes through `Grand Master -> SafetyInterlock -> Output Filter`,
    /// returning `(universe, physical_512b, changed_since_last_send)`.
    pub fn mix_dirty_batch_with_interlock(
        &mut self,
        safety: &mut SafetyInterlockEngine,
    ) -> Vec<(u32, [u8; DMX_CHANNELS], bool)> {
        self.mix_dirty_batch_inner(Some(safety))
    }

    /// Mix an explicit set of `universes` through `Grand Master -> SafetyInterlock -> Output Filter`,
    /// consuming dirty flags only for those universes and updating sent baselines.
    pub fn mix_universes_with_interlock(
        &mut self,
        universes: &[u32],
        safety: &mut SafetyInterlockEngine,
    ) -> Vec<(u32, [u8; DMX_CHANNELS], bool)> {
        let targets: Vec<u32> = universes
            .iter()
            .copied()
            .collect::<BTreeSet<u32>>()
            .into_iter()
            .collect();
        for &u in &targets {
            self.dirty_universes.remove(&u);
        }
        self.mix_targets_with_interlock(targets, Some(safety))
    }

    /// Return, for each channel `0..512`, the list of layers with `active[ch] == true`
    /// in ascending [`DmxLayerId::ALL`] order. Unregistered idle defaults are not listed.
    #[must_use]
    pub fn channel_owners(&self, universe: u32) -> Vec<Vec<DmxLayerId>> {
        let mut owners = vec![Vec::new(); DMX_CHANNELS];
        for layer in DmxLayerId::ALL {
            let Some(buf) = self.layers[layer.index()].get(&universe) else {
                continue;
            };
            if !buf.any_active {
                continue;
            }
            for (ch_owners, &is_active) in owners.iter_mut().zip(buf.active.iter()) {
                if is_active {
                    ch_owners.push(layer);
                }
            }
        }
        owners
    }

    /// Mark a universe dirty explicitly so it is emitted on the next `mix_dirty_batch`.
    pub fn mark_dirty(&mut self, universe: u32) {
        self.dirty_universes.insert(universe);
    }

    /// Mark all known universes dirty.
    pub fn mark_all_known_dirty(&mut self) {
        let known = self.known_universes();
        self.dirty_universes.extend(known);
    }

    fn mix_dirty_batch_inner(
        &mut self,
        safety: Option<&mut SafetyInterlockEngine>,
    ) -> Vec<(u32, [u8; DMX_CHANNELS], bool)> {
        let dirty: Vec<u32> = std::mem::take(&mut self.dirty_universes)
            .into_iter()
            .collect();
        self.mix_targets_with_interlock(dirty, safety)
    }

    fn mix_targets_with_interlock(
        &mut self,
        targets: Vec<u32>,
        mut safety: Option<&mut SafetyInterlockEngine>,
    ) -> Vec<(u32, [u8; DMX_CHANNELS], bool)> {
        let prev_state = safety.as_deref().map(SafetyInterlockEngine::state);
        let mut results = Vec::with_capacity(targets.len());
        for universe in targets {
            let pass = match safety.as_deref_mut() {
                Some(eng) => SafetyPass::Mutate(eng),
                None => SafetyPass::None,
            };
            let (_virtual_frame, physical) = self.mix_universe_inner(universe, pass);
            let changed = self
                .last_sent_snapshots
                .get(&universe)
                .is_none_or(|prev| prev != &physical);
            if changed {
                self.last_sent_snapshots.insert(universe, physical);
            }
            results.push((universe, physical, changed));
        }

        // If SafetyInterlock transitioned into latched BLACKOUT during this batch,
        // immediately black out all known universes (including earlier universes in this
        // batch and universes that were not dirty yet).
        if let Some(interlock) = safety
            && interlock.state() == InterlockState::Blackout
            && prev_state != Some(InterlockState::Blackout)
        {
            let known = self.known_universes();
            for universe in known {
                self.dirty_universes.remove(&universe);
                let (_virtual_frame, physical) =
                    self.mix_universe_inner(universe, SafetyPass::Mutate(interlock));
                let changed = self
                    .last_sent_snapshots
                    .get(&universe)
                    .is_none_or(|prev| prev != &physical);
                if changed {
                    self.last_sent_snapshots.insert(universe, physical);
                }
                if let Some(existing) = results.iter_mut().find(|(u, _, _)| *u == universe) {
                    existing.1 = physical;
                    existing.2 = existing.2 || changed;
                } else {
                    results.push((universe, physical, changed));
                }
            }
            results.sort_by_key(|(u, _, _)| *u);
        }
        results
    }

    fn mix_universe_inner(
        &mut self,
        universe: u32,
        safety: SafetyPass<'_>,
    ) -> ([u8; DMX_CHANNELS], [u8; DMX_CHANNELS]) {
        let (virtual_frame, clip_win) = self.compute_virtual_mix(universe);
        let physical = self.apply_physical_pipeline(universe, &virtual_frame, &clip_win, safety);
        self.virtual_snapshots.insert(universe, virtual_frame);
        self.physical_snapshots.insert(universe, physical);
        (virtual_frame, physical)
    }

    fn apply_physical_pipeline(
        &self,
        universe: u32,
        virtual_frame: &[u8; DMX_CHANNELS],
        clip_win: &[bool; DMX_CHANNELS],
        safety: SafetyPass<'_>,
    ) -> [u8; DMX_CHANNELS] {
        let mut frame = *virtual_frame;
        if let Some(specs) = self.xy_reference_specs.get(&universe)
            && !specs.is_empty()
        {
            let rotated = apply_xy_reference_to_physical(&frame, specs);
            if self.xy_reference_clip_freeze {
                let any_clip_win = clip_win.iter().any(|&w| w);
                if any_clip_win {
                    let mut merged = rotated;
                    for i in 0..DMX_CHANNELS {
                        if clip_win[i] {
                            merged[i] = frame[i];
                        }
                    }
                    frame = merged;
                } else {
                    frame = rotated;
                }
            } else {
                frame = rotated;
            }
        }
        if let Some(xy) = self.xy_reference.get(&universe)
            && xy.any_active
        {
            for i in 0..DMX_CHANNELS {
                if xy.active[i] && (!self.xy_reference_clip_freeze || !clip_win[i]) {
                    let delta = i16::from(xy.values[i] as i8);
                    frame[i] = (i16::from(frame[i]) + delta).clamp(0, 255) as u8;
                }
            }
        }
        // Strict spec order: Grand Master -> SafetyInterlock -> Output Filter.
        frame = apply_grand_master_512(&frame, self.grand_master);
        match safety {
            SafetyPass::None => {}
            SafetyPass::Mutate(interlock) => {
                frame = interlock.process(universe, &frame);
            }
            SafetyPass::Preview(interlock) => {
                frame = interlock.preview(universe, &frame);
            }
        }
        if let Some(allow) = self.output_filters.get(&universe) {
            for i in 0..DMX_CHANNELS {
                if !allow[i] {
                    frame[i] = 0;
                }
            }
        }
        frame
    }

    fn compute_virtual_mix(&self, universe: u32) -> ([u8; DMX_CHANNELS], [bool; DMX_CHANNELS]) {
        let mut base_val = [0.0f32; DMX_CHANNELS];
        let mut base_active = [false; DMX_CHANNELS];
        let mut default_mask = [false; DMX_CHANNELS];
        let mut has_defaults = false;

        if let Some(defaults) = self.idle_defaults.get(&universe)
            && defaults.any_active
        {
            has_defaults = true;
            for i in 0..DMX_CHANNELS {
                if defaults.active[i] {
                    base_val[i] = f32::from(defaults.values[i]);
                    base_active[i] = true;
                    default_mask[i] = true;
                }
            }
        }

        // Stage 1: BASE layers in ascending LTP priority (fader < programmer < tester < linker).
        let mut base_time: [i128; DMX_CHANNELS] = [-1; DMX_CHANNELS];
        let mut base_layer_active = [false; DMX_CHANNELS];
        for layer in DmxLayerId::BASE {
            let Some(buf) = self.layers[layer.index()].get(&universe) else {
                continue;
            };
            if !buf.any_active {
                continue;
            }
            let eff_gain = effective_attenuation(buf.gain, self.layer_gains[layer.index()]);
            let layer_t = self.ltp_layer_time[layer.index()].get(&universe);
            for i in 0..DMX_CHANNELS {
                if !buf.active[i] {
                    continue;
                }
                base_val[i] = scale_channel(buf.channels[i], eff_gain);
                base_active[i] = true;
                base_layer_active[i] = true;
                let t = layer_t.map_or(0, |arr| i128::from(arr[i]));
                if t > base_time[i] {
                    base_time[i] = t;
                }
            }
        }

        // Idle defaults step aside as soon as any authored SHAPE or CLIP layer claims the channel.
        if has_defaults {
            let mut non_default_active = base_layer_active;
            for &layer in DmxLayerId::SHAPE
                .iter()
                .chain(DmxLayerId::CLIP_OVERRIDE_ORDER.iter())
            {
                if let Some(buf) = self.layers[layer.index()].get(&universe)
                    && buf.any_active
                {
                    for i in 0..DMX_CHANNELS {
                        non_default_active[i] |= buf.active[i];
                    }
                }
            }
            for i in 0..DMX_CHANNELS {
                if default_mask[i] && non_default_active[i] && !base_layer_active[i] {
                    base_active[i] = false;
                }
            }
        }

        let linker_active = self.layers[DmxLayerId::Linker.index()]
            .get(&universe)
            .filter(|b| b.any_active)
            .map(|b| &b.active);

        // Stage 2: SHAPE layers (direct absolute, audio HTP, relative offset).
        let mut shape_offset = [0.0f32; DMX_CHANNELS];
        let mut shape_raw = [0.0f32; DMX_CHANNELS];
        let mut shape_active = [false; DMX_CHANNELS];
        let mut n_layers_per_ch = [0u32; DMX_CHANNELS];
        let mut direct_absolute = [false; DMX_CHANNELS];
        let mut direct_abs_value = [0.0f32; DMX_CHANNELS];
        let mut direct_abs_time: [i128; DMX_CHANNELS] = [-1; DMX_CHANNELS];
        let mut audio_htp_active = [false; DMX_CHANNELS];
        let mut audio_htp_value = [0.0f32; DMX_CHANNELS];
        let mut audio_htp_time: [i128; DMX_CHANNELS] = [-1; DMX_CHANNELS];
        let mut any_audio_htp = false;
        let uni_anchor = self.direct_anchors.get(&universe);

        for layer in DmxLayerId::SHAPE {
            let Some(buf) = self.layers[layer.index()].get(&universe) else {
                continue;
            };
            if !buf.any_active {
                continue;
            }
            let is_direct_abs = layer.is_absolute_direct();
            let is_audio_htp = layer.is_audio_htp();
            let atten_gain = effective_attenuation(buf.gain, self.layer_gains[layer.index()]);
            let rel_gain = buf.gain * self.layer_gains[layer.index()] * self.shape_gain;
            let anchor_ref = buf.anchor.as_ref().or(uni_anchor);
            let layer_t = self.ltp_layer_time[layer.index()].get(&universe);

            for i in 0..DMX_CHANNELS {
                if !buf.active[i] {
                    continue;
                }
                let shape_f = if is_direct_abs {
                    scale_channel(buf.channels[i], atten_gain)
                } else {
                    f32::from(buf.channels[i])
                };
                if is_direct_abs {
                    let t = layer_t.map_or(0, |arr| i128::from(arr[i]));
                    if is_audio_htp {
                        any_audio_htp = true;
                        audio_htp_active[i] = true;
                        if shape_f >= audio_htp_value[i] {
                            audio_htp_value[i] = shape_f;
                            if t > audio_htp_time[i] {
                                audio_htp_time[i] = t;
                            }
                        }
                    } else {
                        direct_absolute[i] = true;
                        if t >= direct_abs_time[i] {
                            direct_abs_time[i] = t;
                            direct_abs_value[i] = shape_f;
                        }
                    }
                } else {
                    let anchor_v = anchor_ref.map_or(f32::from(MOTOR_CENTER_HOME), |a| a[i]);
                    shape_offset[i] += (shape_f - anchor_v) * rel_gain;
                }
                n_layers_per_ch[i] += 1;
                shape_active[i] = true;
                if shape_f > shape_raw[i] {
                    shape_raw[i] = shape_f;
                }
            }
        }

        if any_audio_htp {
            for i in 0..DMX_CHANNELS {
                if !audio_htp_active[i] {
                    continue;
                }
                direct_absolute[i] = true;
                if audio_htp_time[i] >= direct_abs_time[i] {
                    direct_abs_time[i] = audio_htp_time[i];
                    direct_abs_value[i] = audio_htp_value[i];
                }
                if audio_htp_value[i] > shape_raw[i] {
                    shape_raw[i] = audio_htp_value[i];
                }
            }
        }

        for i in 0..DMX_CHANNELS {
            if n_layers_per_ch[i] > 1 {
                shape_offset[i] /= n_layers_per_ch[i] as f32;
            }
        }

        // Stage 3: Combine BASE + SHAPE.
        let mut out = [0.0f32; DMX_CHANNELS];
        for i in 0..DMX_CHANNELS {
            match (base_active[i], shape_active[i]) {
                (true, false) => out[i] = base_val[i],
                (false, true) => {
                    out[i] = if direct_absolute[i] {
                        direct_abs_value[i] + shape_offset[i]
                    } else {
                        shape_raw[i]
                    };
                }
                (true, true) => {
                    if linker_active.is_some_and(|la| la[i]) {
                        // Linker acts as an authoritative BASE override immune to shape offsets.
                        out[i] = base_val[i];
                    } else if direct_absolute[i] && direct_abs_time[i] >= base_time[i] {
                        out[i] = direct_abs_value[i] + shape_offset[i];
                    } else {
                        out[i] = base_val[i] + shape_offset[i];
                    }
                }
                (false, false) => {}
            }
        }

        // Stage 4: CLIP layers override active channels (blocked by active linker; per-channel LTP
        // applies once clip takeover has been recorded alongside editor timestamps).
        let editor_t = self.ltp_editor_time.get(&universe);
        let clip_t = self.ltp_clip_time.get(&universe);
        let mut clip_win = [false; DMX_CHANNELS];
        for layer in DmxLayerId::CLIP_OVERRIDE_ORDER {
            let Some(buf) = self.layers[layer.index()].get(&universe) else {
                continue;
            };
            if !buf.any_active {
                continue;
            }
            for i in 0..DMX_CHANNELS {
                if !buf.active[i] || linker_active.is_some_and(|la| la[i]) {
                    continue;
                }
                let allowed = match (editor_t, clip_t) {
                    (Some(et), Some(ct)) => ct[i] >= et[i],
                    _ => true,
                };
                if allowed {
                    out[i] = f32::from(buf.channels[i]);
                    clip_win[i] = true;
                }
            }
        }

        let mut quantized = [0u8; DMX_CHANNELS];
        for (dst, &src) in quantized.iter_mut().zip(out.iter()) {
            *dst = src.clamp(0.0, 255.0) as u8;
        }
        (quantized, clip_win)
    }

    fn rebuild_editor_ltp(&mut self, universe: u32) {
        let mut combined = [0u64; DMX_CHANNELS];
        let mut any = false;
        for &layer in DmxLayerId::BASE.iter().chain(DmxLayerId::SHAPE.iter()) {
            if let Some(lt) = self.ltp_layer_time[layer.index()].get(&universe) {
                for (dst, &src) in combined.iter_mut().zip(lt.iter()) {
                    if src > *dst {
                        *dst = src;
                        any = true;
                    }
                }
            }
        }
        if any {
            self.ltp_editor_time.insert(universe, combined);
        } else {
            self.ltp_editor_time.remove(&universe);
        }
    }

    fn prune_clip_ltp(&mut self, universe: u32) {
        let Some(clip_t) = self.ltp_clip_time.get_mut(&universe) else {
            return;
        };
        let mut remaining = [false; DMX_CHANNELS];
        for layer in DmxLayerId::CLIP_OVERRIDE_ORDER {
            if let Some(buf) = self.layers[layer.index()].get(&universe)
                && buf.any_active
            {
                for (dst, &src) in remaining.iter_mut().zip(buf.active.iter()) {
                    *dst |= src;
                }
            }
        }
        let mut any = false;
        for (ts, &keep) in clip_t.iter_mut().zip(remaining.iter()) {
            if !keep {
                *ts = 0;
            } else if *ts > 0 {
                any = true;
            }
        }
        if !any {
            self.ltp_clip_time.remove(&universe);
        }
    }
}

#[inline]
fn effective_attenuation(submit_gain: f32, layer_gain: f32) -> f32 {
    (submit_gain * layer_gain).clamp(0.0, 1.0)
}

#[inline]
fn scale_channel(value: u8, gain: f32) -> f32 {
    let v = f32::from(value);
    if gain >= 1.0 { v } else { v * gain }
}
