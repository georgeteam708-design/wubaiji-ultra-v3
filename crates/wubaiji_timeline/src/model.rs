//! Serde document structs matching `src/wubaiji/domain/{project,timeline,fixtures,dmx,effects}.py`
//! for lossless msgpack (`msgspec.msgpack.encode`) and JSON ingestion.

use std::collections::HashMap;
use std::fmt;

use serde::de::{self, Deserializer, MapAccess, SeqAccess, Visitor};
use serde::{Deserialize, Serialize};
use serde_json::Value as JsonValue;

use crate::curves::CurveMapping;
use crate::filters::{
    DEFAULT_LIGHT_TRACKING_ATTACK, DEFAULT_LIGHT_TRACKING_RELEASE, DEFAULT_MOVE_IN_DRY_LEAD_SEC,
    DEFAULT_PRECHARGE_LEAD_MS,
};
use crate::grouping::{GroupOverride, SpatialScope};

/// Post-end hold behavior for a timeline clip.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum HoldMode {
    #[default]
    None,
    LastFrame,
    LastCycle,
}

/// Playback traversal order within a clip's source span.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ClipRunMode {
    #[default]
    Normal,
    Reverse,
    Pingpong,
    Loop,
    Once,
}

/// Project-wide spatial grouping coordinate mode.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LightControlMode {
    #[default]
    Whole,
    Single,
}

const fn default_one_f64() -> f64 {
    1.0
}
const fn default_one_usize() -> usize {
    1
}
const fn default_one_u16() -> u16 {
    1
}
const fn default_true() -> bool {
    true
}
const fn default_sample_rate() -> f64 {
    40.0
}
const fn default_bpm() -> f64 {
    120.0
}
const fn default_lt_threshold() -> u8 {
    128
}
const fn default_lt_max_brightness() -> u8 {
    255
}
const fn default_lt_attack() -> f64 {
    DEFAULT_LIGHT_TRACKING_ATTACK
}
const fn default_lt_release() -> f64 {
    DEFAULT_LIGHT_TRACKING_RELEASE
}
const fn default_move_in_dry_lead() -> f64 {
    DEFAULT_MOVE_IN_DRY_LEAD_SEC
}
const fn default_precharge_lead() -> f64 {
    DEFAULT_PRECHARGE_LEAD_MS
}
const fn default_precharge_level() -> u8 {
    13
}
const fn default_accel() -> f64 {
    0.2
}
const fn default_cruise() -> f64 {
    0.6
}
fn default_none_str() -> String {
    "none".to_owned()
}
fn default_both_str() -> String {
    "both".to_owned()
}
fn default_parallel_str() -> String {
    "parallel".to_owned()
}
fn default_pump_str() -> String {
    "pump".to_owned()
}
fn default_white_hex() -> String {
    "#FFFFFF".to_owned()
}
fn default_standard_fade() -> String {
    "standard_fade".to_owned()
}
fn default_linear_curve() -> String {
    "Linear".to_owned()
}
fn default_universes() -> Vec<u16> {
    vec![1]
}
fn default_dmx_kind() -> String {
    "dmx".to_owned()
}

/// Deserialize `None`/null as `255`, while strictly preserving explicit `0` (EDGE-03 invariant).
fn deserialize_lt_max_brightness<'de, D>(deserializer: D) -> Result<u8, D::Error>
where
    D: Deserializer<'de>,
{
    let opt = Option::<i64>::deserialize(deserializer)?;
    Ok(match opt {
        None => 255,
        Some(v) => v.clamp(0, 255) as u8,
    })
}

/// Deserialize `None`/null as `1000.0`, while strictly preserving explicit `0.0` (R131 invariant).
fn deserialize_precharge_lead_ms<'de, D>(deserializer: D) -> Result<f64, D::Error>
where
    D: Deserializer<'de>,
{
    let opt = Option::<f64>::deserialize(deserializer)?;
    Ok(match opt {
        None => DEFAULT_PRECHARGE_LEAD_MS,
        Some(v) if v.is_finite() => v.max(0.0),
        Some(_) => DEFAULT_PRECHARGE_LEAD_MS,
    })
}

/// Deserialize 512-byte DMX frames from either msgpack binary (`bin`) or integer sequence arrays.
fn deserialize_dmx_bytes<'de, D>(deserializer: D) -> Result<Vec<u8>, D::Error>
where
    D: Deserializer<'de>,
{
    struct BytesOrSeq;

    impl<'de> Visitor<'de> for BytesOrSeq {
        type Value = Vec<u8>;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("a binary byte buffer or sequence of u8 channel values")
        }

        fn visit_bytes<E: de::Error>(self, v: &[u8]) -> Result<Self::Value, E> {
            Ok(v.to_vec())
        }

        fn visit_byte_buf<E: de::Error>(self, v: Vec<u8>) -> Result<Self::Value, E> {
            Ok(v)
        }

        fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
            let mut out = Vec::with_capacity(seq.size_hint().unwrap_or(512).min(4096));
            while let Some(b) = seq.next_element::<u8>()? {
                out.push(b);
            }
            Ok(out)
        }
    }

    deserializer.deserialize_any(BytesOrSeq)
}

#[derive(Deserialize)]
#[serde(untagged)]
enum IntOrStrKey {
    Int(u64),
    Str(String),
}

impl IntOrStrKey {
    fn into_u16(self) -> Option<u16> {
        match self {
            Self::Int(n) => u16::try_from(n).ok(),
            Self::Str(s) => s.trim().parse::<u16>().ok(),
        }
    }
}

/// Deserialize maps keyed by universe ID whether encoded as integers (msgpack) or strings (JSON).
fn deserialize_universe_map<'de, D, V>(deserializer: D) -> Result<HashMap<u16, V>, D::Error>
where
    D: Deserializer<'de>,
    V: Deserialize<'de>,
{
    struct UniMapVisitor<V>(std::marker::PhantomData<V>);

    impl<'de, V: Deserialize<'de>> Visitor<'de> for UniMapVisitor<V> {
        type Value = HashMap<u16, V>;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("a map keyed by universe integer or decimal string")
        }

        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
            let mut out = HashMap::new();
            while let Some((k, v)) = map.next_entry::<IntOrStrKey, V>()? {
                if let Some(u) = k.into_u16() {
                    out.insert(u, v);
                }
            }
            Ok(out)
        }
    }

    deserializer.deserialize_map(UniMapVisitor(std::marker::PhantomData))
}

/// Per-universe 1-based DMX channel pass-through filter (`domain/dmx.py::ChannelFilterRule`).
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ChannelFilterRuleDoc {
    #[serde(default = "default_one_u16")]
    pub universe: u16,
    #[serde(default)]
    pub channels: Vec<u16>,
}

/// Timestamped recorded DMX frame inside a clip (`domain/dmx.py::DmxFrame`).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DmxFrameDoc {
    #[serde(default = "default_one_u16")]
    pub universe: u16,
    #[serde(default)]
    pub timestamp: f64,
    #[serde(default, deserialize_with = "deserialize_dmx_bytes")]
    pub data: Vec<u8>,
}

/// Clip temporal placement, playback rate, run mode, and hold mode.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ClipTimingDoc {
    #[serde(default)]
    pub start_time: f64,
    #[serde(default)]
    pub duration: f64,
    #[serde(default = "default_one_f64")]
    pub playback_rate: f64,
    #[serde(default)]
    pub source_duration: f64,
    #[serde(default = "default_true")]
    pub resize_cycle: bool,
    #[serde(default)]
    pub run_mode: ClipRunMode,
    #[serde(default)]
    pub hold_mode: HoldMode,
    #[serde(default)]
    pub hold_last_frame: bool,
    #[serde(default)]
    pub hold_restore_fade_out: f64,
}

impl Default for ClipTimingDoc {
    fn default() -> Self {
        Self {
            start_time: 0.0,
            duration: 0.0,
            playback_rate: 1.0,
            source_duration: 0.0,
            resize_cycle: true,
            run_mode: ClipRunMode::Normal,
            hold_mode: HoldMode::None,
            hold_last_frame: false,
            hold_restore_fade_out: 0.0,
        }
    }
}

/// Clip fade durations, directional edges, per-channel type ratios, and F14 transition config.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ClipFadeConfigDoc {
    #[serde(default)]
    pub fade_in: f64,
    #[serde(default)]
    pub fade_out: f64,
    #[serde(default = "default_none_str")]
    pub fade_direction: String,
    #[serde(default = "default_none_str")]
    pub fade_in_direction: String,
    #[serde(default = "default_none_str")]
    pub fade_out_direction: String,
    #[serde(default = "default_both_str")]
    pub fade_direction_edge: String,
    #[serde(default)]
    pub fade_type_ratio_in: HashMap<String, f64>,
    #[serde(default)]
    pub fade_type_ratio_out: HashMap<String, f64>,
    #[serde(default = "default_standard_fade")]
    pub transition_strategy: String,
    #[serde(default)]
    pub transition_strategy_in: String,
    #[serde(default)]
    pub transition_strategy_out: String,
    #[serde(default = "default_linear_curve")]
    pub transition_curve: String,
    #[serde(default)]
    pub transition_curve_in: String,
    #[serde(default)]
    pub transition_curve_out: String,
}

impl Default for ClipFadeConfigDoc {
    fn default() -> Self {
        Self {
            fade_in: 0.0,
            fade_out: 0.0,
            fade_direction: default_none_str(),
            fade_in_direction: default_none_str(),
            fade_out_direction: default_none_str(),
            fade_direction_edge: default_both_str(),
            fade_type_ratio_in: HashMap::new(),
            fade_type_ratio_out: HashMap::new(),
            transition_strategy: default_standard_fade(),
            transition_strategy_in: String::new(),
            transition_strategy_out: String::new(),
            transition_curve: default_linear_curve(),
            transition_curve_in: String::new(),
            transition_curve_out: String::new(),
        }
    }
}

/// Grouped directional fade, sequential batches, mirror/interleave wings, and delay curve.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ClipSequentialConfigDoc {
    #[serde(default = "default_one_usize")]
    pub fade_groups: usize,
    #[serde(default = "default_parallel_str")]
    pub fade_group_sequence_mode: String,
    #[serde(default)]
    pub fade_group_pause: f64,
    #[serde(default)]
    pub fade_group_pauses: Vec<f64>,
    #[serde(default)]
    pub fade_group_single_duration: f64,
    #[serde(default)]
    pub fade_group_sequence_batches: usize,
    #[serde(default)]
    pub fade_group_spatial_scope: SpatialScope,
    #[serde(default)]
    pub fade_group_skip_base_order: bool,
    #[serde(default)]
    pub fade_group_direction_overrides: Vec<GroupOverride>,
    #[serde(default)]
    pub fade_group_mirror: bool,
    #[serde(default)]
    pub fade_group_interleave: bool,
    #[serde(default)]
    pub seq_delay_in: f64,
    #[serde(default)]
    pub seq_delay_out: f64,
    #[serde(default)]
    pub seq_delay_curve: Option<CurveMapping>,
    #[serde(default)]
    pub base_order_fixture_ids: Vec<String>,
    #[serde(default)]
    pub base_fixture_positions: HashMap<String, [f64; 2]>,
}

impl Default for ClipSequentialConfigDoc {
    fn default() -> Self {
        Self {
            fade_groups: 1,
            fade_group_sequence_mode: default_parallel_str(),
            fade_group_pause: 0.0,
            fade_group_pauses: Vec::new(),
            fade_group_single_duration: 0.0,
            fade_group_sequence_batches: 0,
            fade_group_spatial_scope: SpatialScope::Follow,
            fade_group_skip_base_order: false,
            fade_group_direction_overrides: Vec::new(),
            fade_group_mirror: false,
            fade_group_interleave: false,
            seq_delay_in: 0.0,
            seq_delay_out: 0.0,
            seq_delay_curve: None,
            base_order_fixture_ids: Vec::new(),
            base_fixture_positions: HashMap::new(),
        }
    }
}

/// Clip-level pump/valve-driven light tracking configuration.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ClipLightTrackingConfigDoc {
    #[serde(default)]
    pub enabled: bool,
    #[serde(default = "default_pump_str")]
    pub source: String,
    #[serde(default = "default_lt_threshold")]
    pub threshold: u8,
    #[serde(default = "default_lt_attack")]
    pub attack: f64,
    #[serde(default = "default_lt_release")]
    pub release: f64,
    #[serde(default = "default_white_hex")]
    pub color: String,
    #[serde(
        default = "default_lt_max_brightness",
        deserialize_with = "deserialize_lt_max_brightness"
    )]
    pub max_brightness: u8,
}

impl Default for ClipLightTrackingConfigDoc {
    fn default() -> Self {
        Self {
            enabled: false,
            source: default_pump_str(),
            threshold: default_lt_threshold(),
            attack: DEFAULT_LIGHT_TRACKING_ATTACK,
            release: DEFAULT_LIGHT_TRACKING_RELEASE,
            color: default_white_hex(),
            max_brightness: 255,
        }
    }
}

/// Per-clip transfer curve, motor force/limit/speed filters, precharge, and post programs.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ClipPostConfigDoc {
    #[serde(default)]
    pub curve: Option<CurveMapping>,
    #[serde(default)]
    pub motor_transition_phase_enabled: bool,
    #[serde(default = "default_one_f64")]
    pub motor_transition_phase_amount: f64,
    #[serde(default)]
    pub transitions_optimized: String,
    #[serde(default)]
    pub motor_force_preset: String,
    #[serde(default)]
    pub motor_force_phase_amount: f64,
    #[serde(default = "default_accel")]
    pub motor_force_accel: f64,
    #[serde(default = "default_cruise")]
    pub motor_force_cruise: f64,
    #[serde(default = "default_accel")]
    pub motor_force_decel: f64,
    #[serde(default = "default_one_f64")]
    pub motor_limit_scale: f64,
    #[serde(default)]
    pub motor_speed_limit_dps: f64,
    #[serde(default = "default_one_f64")]
    pub pump_master_scale: f64,
    #[serde(default)]
    pub precharge_enabled: bool,
    #[serde(
        default = "default_precharge_lead",
        deserialize_with = "deserialize_precharge_lead_ms"
    )]
    pub precharge_lead_ms: f64,
    #[serde(default = "default_precharge_level")]
    pub precharge_level: u8,
    #[serde(default)]
    pub post_process_programs: Vec<JsonValue>,
}

impl Default for ClipPostConfigDoc {
    fn default() -> Self {
        Self {
            curve: None,
            motor_transition_phase_enabled: false,
            motor_transition_phase_amount: 1.0,
            transitions_optimized: String::new(),
            motor_force_preset: String::new(),
            motor_force_phase_amount: 0.0,
            motor_force_accel: 0.2,
            motor_force_cruise: 0.6,
            motor_force_decel: 0.2,
            motor_limit_scale: 1.0,
            motor_speed_limit_dps: 0.0,
            pump_master_scale: 1.0,
            precharge_enabled: false,
            precharge_lead_ms: DEFAULT_PRECHARGE_LEAD_MS,
            precharge_level: 13,
            post_process_programs: Vec::new(),
        }
    }
}

/// Optional live `EffectProgramV3` reference on a clip.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ClipEffectRefDoc {
    #[serde(default)]
    pub preset_name: String,
    #[serde(default)]
    pub is_preset_clip: bool,
    #[serde(default)]
    pub effect_program_v3: Option<JsonValue>,
    #[serde(default)]
    pub effect_static_base: HashMap<String, HashMap<String, JsonValue>>,
    #[serde(default)]
    pub effect_source_offset: f64,
    #[serde(default)]
    pub effect_source_span: f64,
    #[serde(default)]
    pub macro_values: HashMap<String, f64>,
    #[serde(default)]
    pub macro_envelopes: HashMap<String, CurveMapping>,
}

/// Optional audio-modulation reference on a clip.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ClipAudioModRefDoc {
    #[serde(default)]
    pub enabled: bool,
    #[serde(default)]
    pub modulation_track_id: String,
    #[serde(default)]
    pub rule_ids: Vec<String>,
    #[serde(default = "default_one_f64")]
    pub wet: f64,
}

/// Clip metadata including live control trajectory overlays (`"universe:channel_1based"` or
/// `"fixture_id:channel_code"` -> `[(timestamp_s, value), ...]`).
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ClipMetadataDoc {
    #[serde(default)]
    pub label: String,
    #[serde(default)]
    pub scene_id: String,
    #[serde(default)]
    pub trajectories: HashMap<String, Vec<(f64, JsonValue)>>,
}

/// Decomposed v3 timeline clip matching `domain/timeline.py::Clip`.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ClipDoc {
    pub id: String,
    #[serde(default)]
    pub track_id: String,
    #[serde(default)]
    pub frames: Vec<DmxFrameDoc>,
    #[serde(default = "default_universes")]
    pub clip_universes: Vec<u16>,
    #[serde(default, deserialize_with = "deserialize_universe_map")]
    pub active_channels_by_universe: HashMap<u16, Vec<u16>>,
    #[serde(default)]
    pub timing: ClipTimingDoc,
    #[serde(default)]
    pub fade: ClipFadeConfigDoc,
    #[serde(default)]
    pub sequential: ClipSequentialConfigDoc,
    #[serde(default)]
    pub light_tracking: ClipLightTrackingConfigDoc,
    #[serde(default)]
    pub post: ClipPostConfigDoc,
    #[serde(default)]
    pub effect: ClipEffectRefDoc,
    #[serde(default)]
    pub audio_mod: Option<ClipAudioModRefDoc>,
    #[serde(default)]
    pub metadata: ClipMetadataDoc,
}

impl ClipDoc {
    /// Resolve effective `HoldMode`, honoring legacy `hold_last_frame = true` when `hold_mode` is `None`.
    #[must_use]
    pub const fn effective_hold_mode(&self) -> HoldMode {
        match self.timing.hold_mode {
            HoldMode::None if self.timing.hold_last_frame => HoldMode::LastCycle,
            other => other,
        }
    }
}

/// Reusable fixture profile matching `domain/fixtures.py::FixtureProfile`.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct FixtureProfileDoc {
    pub id: String,
    #[serde(default)]
    pub name: String,
    #[serde(default = "default_one_usize")]
    pub channel_count: usize,
    #[serde(default)]
    pub channels: Vec<String>,
    #[serde(default)]
    pub function_channel_defaults: HashMap<String, u8>,
    #[serde(default)]
    pub motor_ranges: HashMap<String, [f64; 2]>,
}

/// Patched fixture instance matching `domain/fixtures.py::FixtureInstance`.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct FixtureInstanceDoc {
    pub id: String,
    #[serde(default)]
    pub def_id: String,
    #[serde(default)]
    pub name: String,
    #[serde(default = "default_one_u16")]
    pub universe: u16,
    #[serde(default = "default_one_u16")]
    pub start_channel: u16,
    #[serde(default)]
    pub pos_x: f64,
    #[serde(default)]
    pub pos_y: f64,
    #[serde(default)]
    pub pos_z: f64,
}

/// Unified multi-universe timeline track matching `domain/timeline.py::Track`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TrackDoc {
    pub id: String,
    #[serde(default)]
    pub name: String,
    #[serde(default = "default_dmx_kind")]
    pub kind: String,
    #[serde(default = "default_universes")]
    pub universes: Vec<u16>,
    #[serde(default)]
    pub filter_rule: ChannelFilterRuleDoc,
    #[serde(default, deserialize_with = "deserialize_universe_map")]
    pub universe_filters: HashMap<u16, ChannelFilterRuleDoc>,
    #[serde(default)]
    pub clips: Vec<ClipDoc>,
    #[serde(default)]
    pub muted: bool,
    #[serde(default)]
    pub solo: bool,
    #[serde(default)]
    pub is_folder: bool,
    #[serde(default)]
    pub parent_id: String,
    #[serde(default)]
    pub is_audio_mod: bool,
    #[serde(default)]
    pub move_in_dry: bool,
    #[serde(default = "default_move_in_dry_lead")]
    pub move_in_dry_lead_sec: f64,
}

impl Default for TrackDoc {
    fn default() -> Self {
        Self {
            id: String::new(),
            name: String::new(),
            kind: default_dmx_kind(),
            universes: default_universes(),
            filter_rule: ChannelFilterRuleDoc::default(),
            universe_filters: HashMap::new(),
            clips: Vec::new(),
            muted: false,
            solo: false,
            is_folder: false,
            parent_id: String::new(),
            is_audio_mod: false,
            move_in_dry: false,
            move_in_dry_lead_sec: DEFAULT_MOVE_IN_DRY_LEAD_SEC,
        }
    }
}

impl TrackDoc {
    /// Returns `true` when this track is eligible for Move-in-Dry pre-positioning.
    #[must_use]
    pub fn supports_move_in_dry(&self) -> bool {
        self.kind.eq_ignore_ascii_case("dmx") && !self.is_folder && !self.is_audio_mod
    }
}

/// Single song / show sheet matching `domain/timeline.py::TimelineProgram`.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct TimelineProgramDoc {
    pub id: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub light_enabled: Option<bool>,
    #[serde(default)]
    pub tracks: Vec<TrackDoc>,
}

/// Project header metadata matching `domain/project.py::ProjectMetadata`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProjectMetadataDoc {
    #[serde(default)]
    pub name: String,
    #[serde(default = "default_bpm")]
    pub bpm: f64,
    #[serde(default = "default_sample_rate")]
    pub sample_rate: f64,
    #[serde(default)]
    pub light_control_mode: LightControlMode,
    #[serde(default)]
    pub current_program_id: String,
}

impl Default for ProjectMetadataDoc {
    fn default() -> Self {
        Self {
            name: String::new(),
            bpm: default_bpm(),
            sample_rate: default_sample_rate(),
            light_control_mode: LightControlMode::Whole,
            current_program_id: String::new(),
        }
    }
}

/// Named fixture group carrying authored base order (`domain/fixtures.py::FixtureGroup`).
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct FixtureGroupDoc {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub fixture_ids: Vec<String>,
    #[serde(default)]
    pub base_order_fixture_ids: Vec<String>,
}

/// Optional v3 substore container (`domain/substores.py::ProjectSubstores`).
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ProjectSubstoresDoc {
    #[serde(default)]
    pub topview_state: Option<JsonValue>,
}

/// Root serialized project document matching `domain/project.py::ProjectDocument`.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ProjectDocumentDoc {
    #[serde(default)]
    pub metadata: ProjectMetadataDoc,
    #[serde(default, alias = "fixture_defs")]
    pub fixture_profiles: Vec<FixtureProfileDoc>,
    #[serde(default)]
    pub fixtures: Vec<FixtureInstanceDoc>,
    #[serde(default)]
    pub fixture_groups: Vec<FixtureGroupDoc>,
    #[serde(default)]
    pub logical_devices: Vec<JsonValue>,
    #[serde(default)]
    pub tracks: Vec<TrackDoc>,
    #[serde(default)]
    pub programs: Vec<TimelineProgramDoc>,
    #[serde(default)]
    pub topview_state: Option<JsonValue>,
    #[serde(default)]
    pub substores: Option<ProjectSubstoresDoc>,
    #[serde(default)]
    pub revision: u64,
    #[serde(default)]
    pub patch_rev: u64,
}

impl ProjectDocumentDoc {
    /// Return effective `topview_state` from either root or `substores.topview_state`.
    #[must_use]
    pub fn effective_topview_state(&self) -> Option<&JsonValue> {
        self.topview_state
            .as_ref()
            .filter(|v| !v.is_null())
            .or_else(|| {
                self.substores
                    .as_ref()
                    .and_then(|s| s.topview_state.as_ref())
                    .filter(|v| !v.is_null())
            })
    }
}
