//! Deterministic multi-track timeline evaluator with precompiled clip tables, hold-mode
//! consumption & takeover arbitration, 256-frame `LEAD_IN` causality across `rayon`-parallel
//! baking chunks, track `move_in_dry`, directional/grouped fades, light tracking, post-output
//! filters, `EffectProgramV3` / `ClipPostProgram`, and SHA-256 verification.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use sha2::{Digest, Sha256};
use wubaiji_expr::{CompiledClipPost, CompiledEffectV3, ContextValue};

use crate::easing::{apply_transition_strategy, transition_curve_value};
use crate::error::TimelineError;
use crate::filters::{
    ChannelTypeMasks, ClipLightTrackingState, ClipOutputFilterState, LightTrackingFixture,
    apply_clip_light_tracking_scoped, apply_clip_output_filters, apply_light_suppress,
    apply_trajectory_overlay, motor_8bit_to_16bit_pair, motor_force_source_time,
    normalize_move_in_dry_lead_sec,
};
use crate::grouping::{
    GroupAssignment, GroupTimingPlan, TopViewSpatialData, assign_element_groups,
    build_group_timing_plan, evaluate_element_group_gains, evaluate_element_group_gains_opts,
    natural_number, resolve_clip_directions, scalar_clip_fade_gain_dir, sequential_batch_offsets,
};
use crate::kernels::mix_clips_kernel;
use crate::model::{
    ClipDoc, ClipRunMode, FixtureGroupDoc, FixtureInstanceDoc, FixtureProfileDoc, HoldMode,
    ProjectDocumentDoc, TrackDoc,
};

/// DMX channels per universe.
pub const DMX_CHANNELS: usize = 512;
/// Pre-warm lead-in frames per parallel bake chunk (`parallel_render.py::LEAD_IN_FRAMES = 256`).
pub const LEAD_IN_FRAMES: usize = 256;
/// Pre-arrival guard score boost for unarrived directional fade-in channels (`clip_takeover.py`).
pub const PRE_ARRIVAL_BOOST_SCALE: f64 = 1.0e12;
const TRANSITION_BOOST_SCALE: f64 = 1.0e9;
const REWIND_EPS: f64 = 1.0e-6;

/// Target output layer differentiating preview vs live playback semantics (#44/#45).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PlaybackLayer {
    /// Live transport playback (`render_playback_at`) with stateful takeover/consumption & rewind reset.
    ClipPlayback,
    /// Scrub/inspector preview (`render_at`) evaluated cleanly without mutating live playback takeover state.
    ClipPreview,
}

#[derive(Debug, Clone)]
struct CompiledUniverseFrames {
    timestamps: Vec<f64>,
    frames: Vec<[u8; DMX_CHANNELS]>,
    last_change_time: Vec<[f32; DMX_CHANNELS]>,
    anchor: [f32; DMX_CHANNELS],
}

impl CompiledUniverseFrames {
    fn sample_idx(&self, source_t: f64) -> Option<usize> {
        if self.timestamps.is_empty() {
            return None;
        }
        let target = source_t.max(0.0);
        // Exact legacy `playback_engine.py::_compiled_clip_frame_index` nearest-neighbor bisect_left.
        let idx = self.timestamps.partition_point(|&ts| ts < target);
        if idx == 0 {
            return Some(0);
        }
        if idx >= self.timestamps.len() {
            return Some(self.timestamps.len() - 1);
        }
        let prev_t = self.timestamps[idx - 1];
        let next_t = self.timestamps[idx];
        Some(if target - prev_t < next_t - target {
            idx - 1
        } else {
            idx
        })
    }
    fn sample_interp(&self, source_t: f64) -> Option<[u8; DMX_CHANNELS]> {
        let count = self.timestamps.len();
        if count == 0 {
            return None;
        }
        if count == 1 {
            return Some(self.frames[0]);
        }
        let idx = self.timestamps.partition_point(|&ts| ts < source_t);
        if idx == 0 {
            return Some(self.frames[0]);
        }
        if idx >= count {
            return Some(self.frames[count - 1]);
        }
        let t0 = self.timestamps[idx - 1];
        let t1 = self.timestamps[idx];
        if t1 <= t0 + 1.0e-9 {
            return Some(self.frames[idx]);
        }
        let ratio = ((source_t - t0) / (t1 - t0)).clamp(0.0, 1.0) as f32;
        let a = &self.frames[idx - 1];
        let b = &self.frames[idx];
        let mut out = [0u8; DMX_CHANNELS];
        for ch in 0..DMX_CHANNELS {
            let av = f32::from(a[ch]);
            let bv = f32::from(b[ch]);
            let mixed = (av + (bv - av) * ratio).clamp(0.0, 255.0);
            out[ch] = mixed.round_ties_even() as u8;
        }
        Some(out)
    }
}

#[derive(Debug, Clone)]
struct CompiledFixtureSpan {
    start_ch0: usize,
    end_ch0: usize,
    pos: [f64; 2],
    channels: Vec<String>,
}

#[derive(Debug, Clone, Copy)]
struct SeqRemapRow {
    target_start: usize,
    source_start: usize,
    count: usize,
    sample_universe: u16,
    target_group: usize,
    rel_pos: f64,
    phase_source: bool,
}

#[derive(Debug, Clone)]
struct CompiledSeqRemap {
    rows: Vec<SeqRemapRow>,
    remapped_source: bool,
    seed_fallback: bool,
    parallel_motor_phase: bool,
    single: f64,
    step: f64,
    pauses: Vec<f64>,
    batch_count: usize,
    motor_phase_enabled: bool,
    motor_phase_amount: f64,
}

#[derive(Debug, Clone)]
struct CompiledClip {
    clip: ClipDoc,
    track_order: usize,
    folder_chain: Vec<String>,
    track_move_in_dry: bool,
    track_move_in_dry_lead_sec: f64,
    target_universes: Vec<u16>,
    universe_frames: HashMap<u16, CompiledUniverseFrames>,
    universe_masks: HashMap<u16, [bool; DMX_CHANNELS]>,
    base_active_by_uni: HashMap<u16, [bool; DMX_CHANNELS]>,
    rule_active_by_uni: HashMap<u16, [bool; DMX_CHANNELS]>,
    base_order_mask_by_uni: HashMap<u16, [bool; DMX_CHANNELS]>,
    light_mask_by_uni: HashMap<u16, [bool; DMX_CHANNELS]>,
    fade_in_anchor_by_uni: HashMap<u16, [f32; DMX_CHANNELS]>,
    group_plan: GroupTimingPlan,
    delay_lut: Option<[f32; 256]>,
    in_assign_by_uni: HashMap<u16, (Vec<CompiledFixtureSpan>, GroupAssignment)>,
    out_assign_by_uni: HashMap<u16, (Vec<CompiledFixtureSpan>, GroupAssignment)>,
    seq_remap_by_uni: HashMap<u16, CompiledSeqRemap>,
    effect_v3: Option<CompiledEffectV3>,
    post_programs: Vec<CompiledClipPost>,
    recorded_span: f64,
    source_is_cyclic: bool,
    source_is_cyclic_by_uni: HashMap<u16, bool>,
}

#[derive(Debug, Clone, PartialEq, Eq, Hash, PartialOrd, Ord)]
struct DirtyItemSig {
    frame_index: usize,
    frame_shaped: usize,
    hold_extension: bool,
    gain_bits: u64,
    is_in_fade_in: bool,
    is_in_fade_out: bool,
    is_in_seq_in: bool,
    is_in_delay_in: bool,
    is_motor_phase_active: bool,
    light_tracking: bool,
    priority: usize,
}

#[derive(Debug, Clone)]
struct DirtyItemMemo {
    sig: DirtyItemSig,
    data: [f32; DMX_CHANNELS],
    active: [bool; DMX_CHANNELS],
    scores: [f64; DMX_CHANNELS],
    anchor: [f32; DMX_CHANNELS],
}

#[derive(Debug, Clone)]
struct DirtyUniMemo {
    sig_set: BTreeSet<DirtyItemSig>,
    output: ([u8; DMX_CHANNELS], [bool; DMX_CHANNELS]),
}

#[derive(Debug, Clone, Default)]
struct EvalState {
    last_render_time: Option<f64>,
    hold_consumed: HashMap<(String, u16), [bool; DMX_CHANNELS]>,
    takeover_consumed: HashMap<(String, u16), [bool; DMX_CHANNELS]>,
    hold_boundary_latch: HashSet<String>,
    output_filter_state: ClipOutputFilterState,
    light_tracking_state: ClipLightTrackingState,
    last_output_by_uni: HashMap<u16, [u8; DMX_CHANNELS]>,
    dirty_item_memo: HashMap<(usize, u16), DirtyItemMemo>,
    dirty_uni_memo: HashMap<u16, DirtyUniMemo>,
}

impl EvalState {
    fn reset_consumption(&mut self) {
        self.last_render_time = None;
        self.hold_consumed.clear();
        self.takeover_consumed.clear();
        self.hold_boundary_latch.clear();
        self.output_filter_state.clear();
        self.light_tracking_state.clear_all();
        self.last_output_by_uni.clear();
        self.dirty_item_memo.clear();
        self.dirty_uni_memo.clear();
    }
}

struct Candidate {
    clip_idx: usize,
    data: [f32; DMX_CHANNELS],
    active: [bool; DMX_CHANNELS],
    scores: [f64; DMX_CHANNELS],
    anchor: [f32; DMX_CHANNELS],
    folder_chain: Vec<String>,
}

struct HoldRegistryEntry {
    clip_id: String,
    cand_idx: Option<usize>,
    folder_chain: Vec<String>,
}

/// Per-universe DMX output paired with its 512-byte active channel mask (`0` = inactive, `1` = active).
pub type MaskedUniverseFrames = HashMap<u16, ([u8; DMX_CHANNELS], [u8; DMX_CHANNELS])>;

/// Deterministic timeline evaluator ingesting serialized `ProjectDocument` msgpack/JSON and
/// precompiling clip tables for low-latency live ticks and `rayon`-parallel baking.
#[derive(Debug, Clone)]
pub struct TimelineEvaluator {
    doc: ProjectDocumentDoc,
    compiled_clips: Vec<CompiledClip>,
    all_universes: Vec<u16>,
    channel_masks_by_uni: HashMap<u16, ChannelTypeMasks>,
    idle_target_by_uni: HashMap<u16, [f32; DMX_CHANNELS]>,
    lt_fixtures_by_uni: HashMap<u16, Vec<LightTrackingFixture>>,
    light_suppressed: bool,
    modulation_gain: f32,
    sample_rate_hz: f64,
    playback_state: EvalState,
}

impl Default for TimelineEvaluator {
    fn default() -> Self {
        Self::new()
    }
}

impl TimelineEvaluator {
    /// Construct an empty evaluator ready for [`Self::load_document_msgpack`].
    #[must_use]
    pub fn new() -> Self {
        Self {
            doc: ProjectDocumentDoc::default(),
            compiled_clips: Vec::new(),
            all_universes: Vec::new(),
            channel_masks_by_uni: HashMap::new(),
            idle_target_by_uni: HashMap::new(),
            lt_fixtures_by_uni: HashMap::new(),
            light_suppressed: false,
            modulation_gain: 0.5,
            sample_rate_hz: 40.0,
            playback_state: EvalState::default(),
        }
    }

    /// Ingest a serialized `ProjectDocument` msgpack payload (`msgspec.msgpack.encode`) and
    /// precompile all active clip tables.
    pub fn load_document_msgpack(&mut self, payload: &[u8]) -> Result<(), TimelineError> {
        let doc: ProjectDocumentDoc = rmp_serde::from_slice(payload)
            .map_err(|e| TimelineError::InvalidDocument(format!("msgpack decode failed: {e}")))?;
        self.load_document(doc)
    }

    /// Ingest a JSON-encoded `ProjectDocument` and precompile all active clip tables.
    pub fn load_document_json(&mut self, payload: &[u8]) -> Result<(), TimelineError> {
        let doc: ProjectDocumentDoc = serde_json::from_slice(payload)
            .map_err(|e| TimelineError::InvalidDocument(format!("JSON decode failed: {e}")))?;
        self.load_document(doc)
    }

    /// Load an already-deserialized [`ProjectDocumentDoc`] and precompile all lookup tables.
    pub fn load_document(&mut self, doc: ProjectDocumentDoc) -> Result<(), TimelineError> {
        let active_prog = if !doc.metadata.current_program_id.is_empty() {
            doc.programs
                .iter()
                .find(|p| p.id == doc.metadata.current_program_id)
                .or_else(|| doc.programs.first())
        } else {
            doc.programs.first()
        };

        let tracks: &[TrackDoc] = active_prog
            .filter(|p| !p.tracks.is_empty())
            .map_or(doc.tracks.as_slice(), |p| p.tracks.as_slice());

        let light_suppressed = active_prog
            .and_then(|p| p.light_enabled)
            .is_some_and(|enabled| !enabled);

        let profiles_by_id: HashMap<String, &FixtureProfileDoc> = doc
            .fixture_profiles
            .iter()
            .map(|p| (p.id.clone(), p))
            .collect();

        // Build ordered track list and mute/solo/folder hierarchy.
        let ordered_tracks = order_tracks(tracks);
        let track_by_id: HashMap<&str, &TrackDoc> =
            tracks.iter().map(|t| (t.id.as_str(), t)).collect();
        let any_solo = tracks.iter().any(|t| !t.is_folder && t.solo);

        let mut universe_set = BTreeSet::new();
        for fx in &doc.fixtures {
            if fx.universe > 0 {
                universe_set.insert(fx.universe);
            }
        }
        for tr in &ordered_tracks {
            for &u in &tr.universes {
                if u > 0 {
                    universe_set.insert(u);
                }
            }
            for clip in &tr.clips {
                for &u in &clip.clip_universes {
                    if u > 0 {
                        universe_set.insert(u);
                    }
                }
                for f in &clip.frames {
                    if f.universe > 0 {
                        universe_set.insert(f.universe);
                    }
                }
            }
        }

        let mut channel_masks_by_uni = HashMap::new();
        let mut idle_target_by_uni = HashMap::new();
        let mut lt_fixtures_by_uni: HashMap<u16, Vec<LightTrackingFixture>> = HashMap::new();

        for &u in &universe_set {
            let masks = ChannelTypeMasks::from_fixtures(u, &doc.fixtures, &profiles_by_id);
            let mut idle = [0.0f32; DMX_CHANNELS];
            // Exact legacy `network_manager.py::_idle_default_of` parity:
            // motor_x/y -> 128, motor_z -> explicit default or 128, motor_*_fine -> 0,
            // function_* -> explicit default when non-zero (0 sentinel unregistered).
            for fx in &doc.fixtures {
                if fx.universe != u || fx.start_channel == 0 {
                    continue;
                }
                let Some(prof) = profiles_by_id.get(&fx.def_id) else {
                    continue;
                };
                let start = usize::from(fx.start_channel - 1);
                for (off, raw_ch) in prof.channels.iter().enumerate() {
                    let ch = start + off;
                    if ch >= DMX_CHANNELS {
                        break;
                    }
                    let ct = raw_ch.trim().to_ascii_lowercase();
                    match ct.as_str() {
                        "motor_x" | "motor_y" => {
                            idle[ch] = 128.0;
                        }
                        "motor_z" => {
                            let val = prof
                                .function_channel_defaults
                                .get("motor_z")
                                .or_else(|| prof.function_channel_defaults.get(raw_ch))
                                .copied()
                                .unwrap_or(128);
                            idle[ch] = f32::from(val);
                        }
                        "motor_x_fine" | "motor_y_fine" | "motor_z_fine" => {
                            idle[ch] = 0.0;
                        }
                        other if other.starts_with("function_") => {
                            let val = prof
                                .function_channel_defaults
                                .get(other)
                                .or_else(|| prof.function_channel_defaults.get(raw_ch))
                                .copied()
                                .unwrap_or(0);
                            if val != 0 {
                                idle[ch] = f32::from(val);
                            }
                        }
                        _ => {}
                    }
                }
            }
            channel_masks_by_uni.insert(u, masks);
            idle_target_by_uni.insert(u, idle);
        }

        for fx in &doc.fixtures {
            if fx.start_channel == 0 {
                continue;
            }
            let Some(prof) = profiles_by_id.get(&fx.def_id) else {
                continue;
            };
            let start = usize::from(fx.start_channel - 1);
            let mut ltf = LightTrackingFixture {
                fixture_id: fx.id.clone(),
                universe: fx.universe,
                pump_indices: Vec::new(),
                valve_indices: Vec::new(),
                r_indices: Vec::new(),
                g_indices: Vec::new(),
                b_indices: Vec::new(),
                w_indices: Vec::new(),
            };
            for (off, ch) in prof.channels.iter().enumerate() {
                let idx = start + off;
                if idx >= DMX_CHANNELS {
                    break;
                }
                match ch.trim().to_ascii_lowercase().as_str() {
                    "pump" => ltf.pump_indices.push(idx),
                    "valve" => ltf.valve_indices.push(idx),
                    "r" | "red" => ltf.r_indices.push(idx),
                    "g" | "green" => ltf.g_indices.push(idx),
                    "b" | "blue" => ltf.b_indices.push(idx),
                    "w" | "white" => ltf.w_indices.push(idx),
                    _ => {}
                }
            }
            lt_fixtures_by_uni.entry(fx.universe).or_default().push(ltf);
        }

        let spatial = TopViewSpatialData::from_document(&doc);
        let mut expanded_motor_masks_by_uni: HashMap<u16, [bool; DMX_CHANNELS]> = HashMap::new();
        for &u in &universe_set {
            let base_motor = channel_masks_by_uni
                .get(&u)
                .map_or([false; DMX_CHANNELS], |m| m.motor_coarse);
            let expanded =
                expand_motor_pair_mask_for_universe(u, &base_motor, &doc.fixtures, &profiles_by_id);
            expanded_motor_masks_by_uni.insert(u, expanded);
        }

        let mut compiled_clips = Vec::new();
        for (track_order, track) in ordered_tracks.iter().enumerate() {
            if track.is_folder || !track.kind.eq_ignore_ascii_case("dmx") || track.is_audio_mod {
                continue;
            }
            if track_or_ancestor_muted(track, &track_by_id) {
                continue;
            }
            if any_solo && !track_or_ancestor_soloed(track, &track_by_id) {
                continue;
            }
            let folder_chain = build_folder_chain(track, &track_by_id);
            let move_in_dry = track.move_in_dry && track.supports_move_in_dry();
            let move_in_dry_lead = normalize_move_in_dry_lead_sec(track.move_in_dry_lead_sec);

            for clip in &track.clips {
                let compiled = compile_clip(
                    clip,
                    track,
                    track_order,
                    folder_chain.clone(),
                    move_in_dry,
                    move_in_dry_lead,
                    &doc.fixtures,
                    &doc.fixture_groups,
                    &profiles_by_id,
                    &spatial,
                    &expanded_motor_masks_by_uni,
                )?;
                compiled_clips.push(compiled);
            }
        }

        // Strict latest-wins sorting: start_time descending, then track_order descending.
        compiled_clips.sort_by(|a, b| {
            b.clip
                .timing
                .start_time
                .total_cmp(&a.clip.timing.start_time)
                .then_with(|| b.track_order.cmp(&a.track_order))
        });

        // Precompute cross-track fade-in seam anchors (`playback_engine.py::_build_cross_track_fade_in_anchor`).
        let mut fade_anchors: Vec<HashMap<u16, [f32; DMX_CHANNELS]>> =
            vec![HashMap::new(); compiled_clips.len()];
        for (i, cc) in compiled_clips.iter().enumerate() {
            let dirs = resolve_clip_directions(&cc.clip);
            let needs_fade_in = cc.clip.fade.fade_in > 1.0e-4
                || (dirs.fade_in != "none"
                    && (cc.clip.sequential.seq_delay_in > 1.0e-4
                        || cc.group_plan.sequential_enabled));
            if !needs_fade_in {
                continue;
            }
            for &uni in &cc.target_universes {
                let idle = idle_target_by_uni
                    .get(&uni)
                    .copied()
                    .unwrap_or([0.0f32; DMX_CHANNELS]);
                let anchor = compute_cross_track_fade_in_anchor(
                    &compiled_clips,
                    i,
                    uni,
                    &idle,
                    channel_masks_by_uni.get(&uni),
                    light_suppressed,
                );
                fade_anchors[i].insert(uni, anchor);
            }
        }
        for (cc, anchors) in compiled_clips.iter_mut().zip(fade_anchors) {
            cc.fade_in_anchor_by_uni = anchors;
        }

        self.sample_rate_hz =
            if doc.metadata.sample_rate.is_finite() && doc.metadata.sample_rate >= 1.0 {
                doc.metadata.sample_rate
            } else {
                40.0
            };
        self.doc = doc;
        self.compiled_clips = compiled_clips;
        self.all_universes = universe_set.into_iter().collect();
        self.channel_masks_by_uni = channel_masks_by_uni;
        self.idle_target_by_uni = idle_target_by_uni;
        self.lt_fixtures_by_uni = lt_fixtures_by_uni;
        self.light_suppressed = light_suppressed;
        self.playback_state.reset_consumption();
        Ok(())
    }

    /// Override session-level light suppression flag (daytime lamp disable).
    pub fn set_light_suppressed(&mut self, suppressed: bool) {
        self.light_suppressed = suppressed;
    }

    /// Reset hold consumption, takeover masks, boundary latch, rate limiter, and light tracking state.
    pub fn reset_consumption(&mut self) {
        self.playback_state.reset_consumption();
    }

    /// List all universe IDs referenced by fixtures or clips in the loaded document.
    #[must_use]
    pub fn universes(&self) -> &[u16] {
        &self.all_universes
    }

    /// Preview evaluation (`clip_preview` layer) at `position_s` without mutating live playback
    /// takeover/consumption state (#44/#45 `render_at` contract).
    pub fn render_at(
        &self,
        position_s: f64,
    ) -> Result<HashMap<u16, [u8; DMX_CHANNELS]>, TimelineError> {
        let mut scratch = EvalState::default();
        self.evaluate_internal(position_s, PlaybackLayer::ClipPreview, &mut scratch)
    }

    /// Preview evaluation returning per-channel active masks (`{universe: (channels_512b, active_mask_512b)}`),
    /// omitting universes with zero active channels.
    pub fn render_at_with_mask(
        &self,
        position_s: f64,
    ) -> Result<MaskedUniverseFrames, TimelineError> {
        let mut scratch = EvalState::default();
        let (_full, masked) =
            self.evaluate_internal_full(position_s, PlaybackLayer::ClipPreview, &mut scratch)?;
        Ok(masked)
    }

    /// Live transport playback evaluation (`clip_playback` layer) maintaining hold/takeover
    /// consumption across forward ticks and automatically resetting consumption on seek/rewind.
    pub fn render_playback_at(
        &mut self,
        position_s: f64,
    ) -> Result<HashMap<u16, [u8; DMX_CHANNELS]>, TimelineError> {
        let mut state = std::mem::take(&mut self.playback_state);
        let res = self.evaluate_internal(position_s, PlaybackLayer::ClipPlayback, &mut state);
        self.playback_state = state;
        res
    }

    /// Live transport playback evaluation returning per-channel active masks
    /// (`{universe: (channels_512b, active_mask_512b)}`), omitting universes with zero active channels.
    pub fn render_playback_at_with_mask(
        &mut self,
        position_s: f64,
    ) -> Result<MaskedUniverseFrames, TimelineError> {
        let mut state = std::mem::take(&mut self.playback_state);
        let res = self
            .evaluate_internal_full(position_s, PlaybackLayer::ClipPlayback, &mut state)
            .map(|(_full, masked)| masked);
        self.playback_state = state;
        res
    }

    /// Spec-aligned deterministic evaluation at `position_s` returning `{universe: 512B}`.
    pub fn evaluate_at(
        &mut self,
        position_s: f64,
    ) -> Result<HashMap<u16, [u8; DMX_CHANNELS]>, TimelineError> {
        self.render_playback_at(position_s)
    }

    /// Spec-aligned deterministic evaluation returning `{universe: (channels_512b, active_mask_512b)}`,
    /// omitting universes with zero active channels (matches `PurePythonTimelineBackend.evaluate_at`).
    pub fn evaluate_at_with_mask(
        &mut self,
        position_s: f64,
    ) -> Result<MaskedUniverseFrames, TimelineError> {
        self.render_playback_at_with_mask(position_s)
    }

    /// Deterministic timeline baking over `[start_s, end_s]` at `sample_rate_hz`,
    /// preserving full-timeline causal state (`hold_consumed`, `takeover_consumed`,
    /// `output_filter_state`, `light_tracking_state`) with exact `evaluate_at(t)` parity.
    ///
    /// Returns `(universe -> N * 512 concatenated bytes, sha256_hex)`.
    pub fn bake_range(
        &self,
        start_s: f64,
        end_s: f64,
        sample_rate_hz: f64,
        universes: Option<&[u16]>,
    ) -> Result<(HashMap<u16, Vec<u8>>, String), TimelineError> {
        if !start_s.is_finite() || !end_s.is_finite() || !sample_rate_hz.is_finite() {
            return Err(TimelineError::InvalidArgument(
                "bake_range parameters must be finite".to_owned(),
            ));
        }
        if sample_rate_hz <= 0.0 || sample_rate_hz > 1000.0 {
            return Err(TimelineError::InvalidArgument(format!(
                "invalid sample_rate_hz: {sample_rate_hz}"
            )));
        }
        if end_s < start_s {
            return Err(TimelineError::InvalidArgument(
                "end_s must be >= start_s".to_owned(),
            ));
        }

        let target_unis: Vec<u16> = match universes {
            Some(list) => {
                let mut set = BTreeSet::new();
                for &u in list {
                    set.insert(u);
                }
                set.into_iter().collect()
            }
            None => self.all_universes.clone(),
        };

        let frame_count = (((end_s - start_s) * sample_rate_hz + 1.0e-9).floor() as usize) + 1;

        let mut buffers: BTreeMap<u16, Vec<u8>> = target_unis
            .iter()
            .map(|&u| (u, Vec::with_capacity(frame_count * DMX_CHANNELS)))
            .collect();

        let mut state = EvalState::default();
        let zeros = [0u8; DMX_CHANNELS];
        for frame_idx in 0..frame_count {
            let t = (start_s + (frame_idx as f64) / sample_rate_hz).min(end_s);
            let out = self.evaluate_internal(t, PlaybackLayer::ClipPlayback, &mut state)?;
            for (&u, buf) in &mut buffers {
                if let Some(arr) = out.get(&u) {
                    buf.extend_from_slice(arr);
                } else {
                    buf.extend_from_slice(&zeros);
                }
            }
        }

        let mut hasher = Sha256::new();
        for (&u, buf) in &buffers {
            hasher.update(u.to_le_bytes());
            hasher.update(buf);
        }
        let digest = hasher.finalize();
        let sha256_hex = hex_lower(&digest);

        let out_map: HashMap<u16, Vec<u8>> = buffers.into_iter().collect();
        Ok((out_map, sha256_hex))
    }

    fn evaluate_internal(
        &self,
        position_s: f64,
        layer: PlaybackLayer,
        state: &mut EvalState,
    ) -> Result<HashMap<u16, [u8; DMX_CHANNELS]>, TimelineError> {
        self.evaluate_internal_full(position_s, layer, state)
            .map(|(full, _masked)| full)
    }

    fn evaluate_internal_full(
        &self,
        position_s: f64,
        layer: PlaybackLayer,
        state: &mut EvalState,
    ) -> Result<(HashMap<u16, [u8; DMX_CHANNELS]>, MaskedUniverseFrames), TimelineError> {
        let now = if position_s.is_finite() {
            position_s.max(0.0)
        } else {
            0.0
        };

        // Rewind detection resets consumption & stateful filters cleanly.
        if layer == PlaybackLayer::ClipPlayback
            && let Some(prev) = state.last_render_time
            && now + REWIND_EPS < prev
        {
            state.reset_consumption();
        }
        let base_interval = (1.0 / self.sample_rate_hz).clamp(0.005, 0.08);
        let frame_dt = match state.last_render_time {
            Some(prev) => {
                let delta = now - prev;
                if (1.0e-4..=0.2).contains(&delta) {
                    base_interval.max(delta).clamp(0.005, 0.08)
                } else {
                    base_interval
                }
            }
            None => base_interval,
        };
        state.last_render_time = Some(now);

        // Identify active author-window clips and hold-extended clips at `now`
        // matching `playback_engine.py::_indexed_active_clip_items` (lines 2345-2499).
        // Tuple: `(clip_idx, is_hold_sample, is_real_hold)`.
        let mut active_indices: Vec<(usize, bool, bool)> = Vec::new();
        let mut hold_candidates: Vec<(f64, usize, usize)> = Vec::new();
        let mut any_lt_active = false;
        let mut active_clip_refs: Vec<&ClipDoc> = Vec::new();

        for (idx, cc) in self.compiled_clips.iter().enumerate() {
            let start = cc.clip.timing.start_time;
            let dur = cc.clip.timing.duration.max(0.0);
            if dur <= 0.0 || now < start {
                continue;
            }
            let end = start + dur;
            let hold_mode = cc.clip.effective_hold_mode();
            if now < end {
                // Boundary latch matches `render_timing_math.py::_local_python`
                let enter = (dur * 0.25).min((frame_dt * 1.35).max(1.0e-4));
                let exit = (dur * 0.25).min((frame_dt * 1.75).max(1.0e-4));
                let local = now - start;
                let latch_key = format!("{}::{}", cc.clip.id, cc.track_order);
                let latched = state.hold_boundary_latch.contains(&latch_key);
                let hold_seam = hold_mode != HoldMode::None
                    && local >= dur - (if latched { exit } else { enter });
                if hold_mode != HoldMode::None {
                    if hold_seam {
                        state.hold_boundary_latch.insert(latch_key);
                    } else if local < dur - exit {
                        state.hold_boundary_latch.remove(&latch_key);
                    }
                }
                if !hold_seam && hold_mode != HoldMode::None {
                    // Re-entering author window clears hold consumption for this clip (`playback_engine.py:4557`).
                    state.hold_consumed.retain(|(cid, _), _| cid != &cc.clip.id);
                }
                if cc.clip.light_tracking.enabled {
                    any_lt_active = true;
                }
                active_clip_refs.push(&cc.clip);
                active_indices.push((idx, hold_seam, false));
            } else if hold_mode != HoldMode::None {
                hold_candidates.push((end, cc.track_order, idx));
            }
        }

        // Exact legacy hold admission shadowing (`playback_engine.py:2427-2499`):
        // scan past hold clips from latest end_time backwards, admitting only holds
        // that expose at least one channel not already covered by a later hold.
        if !hold_candidates.is_empty() {
            hold_candidates.sort_by(|a, b| a.0.total_cmp(&b.0).then_with(|| a.1.cmp(&b.1)));
            let mut covered: HashMap<u16, [bool; DMX_CHANNELS]> = HashMap::new();
            for &(_, _, idx) in hold_candidates.iter().rev() {
                let cc = &self.compiled_clips[idx];
                let mut useful = false;
                for &uni in &cc.target_universes {
                    let Some(eff_mask) = cc.universe_masks.get(&uni) else {
                        continue;
                    };
                    if !eff_mask.iter().any(|&v| v) {
                        continue;
                    }
                    let cov = covered.entry(uni).or_insert([false; DMX_CHANNELS]);
                    let mut exposes = false;
                    for ch in 0..DMX_CHANNELS {
                        if eff_mask[ch] && !cov[ch] {
                            exposes = true;
                        }
                    }
                    if exposes {
                        useful = true;
                        for ch in 0..DMX_CHANNELS {
                            cov[ch] |= eff_mask[ch];
                        }
                    }
                }
                if useful {
                    if cc.clip.light_tracking.enabled {
                        any_lt_active = true;
                    }
                    active_indices.push((idx, true, true));
                }
            }
        }

        // Strict latest-wins priority order matching `_ClipSortKey` (`start DESC, track_order DESC`).
        active_indices.sort_by(|&(a, _, _), &(b, _, _)| {
            let ca = &self.compiled_clips[a];
            let cb = &self.compiled_clips[b];
            cb.clip
                .timing
                .start_time
                .total_cmp(&ca.clip.timing.start_time)
                .then_with(|| cb.track_order.cmp(&ca.track_order))
        });

        // Light-tracking gap reset (`light_tracking_scope.py`).
        if !any_lt_active {
            state.light_tracking_state.reset_on_gap();
        }

        let mut outputs: HashMap<u16, ([u8; DMX_CHANNELS], [bool; DMX_CHANNELS])> = HashMap::new();
        let mut per_uni_candidates: HashMap<u16, Vec<Candidate>> = HashMap::new();
        let mut hold_registry_by_uni: HashMap<u16, Vec<HoldRegistryEntry>> = HashMap::new();
        let mut uni_sig_sets: HashMap<u16, BTreeSet<DirtyItemSig>> = HashMap::new();
        let mut uni_total: HashMap<u16, usize> = HashMap::new();
        let mut uni_hit: HashMap<u16, usize> = HashMap::new();
        let total_priority = active_indices.len();

        for (active_pos, &(clip_idx, is_hold, is_real_hold)) in active_indices.iter().enumerate() {
            let cc = &self.compiled_clips[clip_idx];
            let start = cc.clip.timing.start_time;
            let dur = cc.clip.timing.duration.max(0.0);
            let rate = cc.clip.timing.playback_rate.max(0.001);
            let src_dur = if cc.clip.timing.source_duration > 0.0 {
                cc.clip.timing.source_duration
            } else {
                dur * rate
            };
            let local_t = if is_real_hold {
                dur
            } else if is_hold {
                (dur - 1.0e-4).max(0.0)
            } else {
                (now - start).clamp(0.0, dur)
            };

            let (mut source_t, run_active) = if is_real_hold {
                let elapsed = (now - (start + dur)).max(0.0);
                let st = match cc.clip.effective_hold_mode() {
                    HoldMode::LastCycle => {
                        let raw = (src_dur - 1.0e-4 + elapsed * rate).max(0.0);
                        auto_hold_cycle_time(cc, raw)
                    }
                    _ => (src_dur - 1.0e-4).max(0.0),
                };
                (st, true)
            } else if is_hold {
                ((src_dur - 1.0e-4).max(0.0), true)
            } else {
                let seq_raw_t = compute_sequential_source_time(cc, local_t, src_dur);
                let (st, active_run) = compute_run_mode_source_time(cc, seq_raw_t, src_dur);
                if !active_run && cc.clip.effective_hold_mode() == HoldMode::None {
                    (st, false)
                } else {
                    let final_st = match cc.clip.effective_hold_mode() {
                        HoldMode::LastCycle => auto_hold_cycle_time(cc, st),
                        _ => st.min((src_dur - 1.0e-4).max(0.0)),
                    };
                    (final_st, true)
                }
            };
            if !run_active {
                continue;
            }
            let unshaped_source_t = source_t;
            source_t = motor_force_source_time(&cc.clip, source_t, src_dur);

            // Exact `render_timing_math.py::clip_windows` + `playback_engine.py::_clip_has_directional_fade`
            let dirs = resolve_clip_directions(&cc.clip);
            let fi_raw = cc.clip.fade.fade_in.max(0.0);
            let fo_raw = cc.clip.fade.fade_out.max(0.0);
            let din_raw = cc.clip.sequential.seq_delay_in.max(0.0);
            let dout_raw = cc.clip.sequential.seq_delay_out.max(0.0);
            let is_in_fade_in = !is_hold && fi_raw > 1.0e-4 && local_t < fi_raw;
            let is_in_fade_out = !is_hold
                && dur > 0.0
                && ((fo_raw > 1.0e-4 && local_t > dur - fo_raw)
                    || (dout_raw > 1.0e-4
                        && dirs.fade_out != "none"
                        && local_t > dur - (fo_raw + dout_raw)));
            let is_in_seq_in = !is_hold
                && dirs.fade_in != "none"
                && cc.group_plan.sequential_enabled
                && local_t < cc.group_plan.total_span.max(1.0e-4);
            let is_in_delay_in = !is_hold
                && dirs.fade_in != "none"
                && din_raw > 1.0e-4
                && local_t < fi_raw + din_raw;
            let is_in_directional_in = is_in_fade_in || is_in_seq_in || is_in_delay_in;
            let is_in_transit = is_in_fade_in || is_in_fade_out || is_in_seq_in || is_in_delay_in;
            let motor_phase_amount = clip_motor_phase_amount(&cc.clip);
            let is_motor_phase_active = !is_hold
                && !cc.group_plan.sequential_enabled
                && motor_phase_amount > 1.0e-6
                && dirs.fade_in != "none";
            let clip_has_directional_fade = (dirs.fade_in != "none"
                && (fi_raw > 1.0e-6 || cc.group_plan.sequential_enabled || din_raw > 1.0e-6))
                || (dirs.fade_out != "none" && (fo_raw > 1.0e-6 || dout_raw > 1.0e-6));

            let item_gain = if is_hold {
                1.0
            } else if cc.clip.effective_hold_mode() == HoldMode::None && fi_raw > dur + 1.0e-9 {
                scalar_long_fade_in_gain(&cc.clip, local_t)
            } else {
                scalar_clip_fade_gain(&cc.clip, local_t)
            };
            let fast_ok = !is_in_fade_in
                && !is_in_fade_out
                && !is_in_seq_in
                && !is_in_delay_in
                && !is_motor_phase_active
                && !cc.clip.light_tracking.enabled
                && cc.clip.post.motor_speed_limit_dps <= 1.0e-6
                && cc.effect_v3.is_none()
                && cc.post_programs.is_empty();

            let priority_usize = total_priority.saturating_sub(active_pos);
            let priority = priority_usize as f64;
            let tie = priority * 1.0e9 + (cc.track_order as f64 + 1.0) * 1.0e-3 + start * 1.0e-4;

            for &uni in &cc.target_universes {
                let Some(base_active) = cc.base_active_by_uni.get(&uni).copied() else {
                    continue;
                };
                let unshaped_idx = cc
                    .universe_frames
                    .get(&uni)
                    .and_then(|uf| uf.sample_idx(unshaped_source_t));
                let shaped_idx = cc
                    .universe_frames
                    .get(&uni)
                    .and_then(|uf| uf.sample_idx(source_t));
                if cc.effect_v3.is_none() && cc.post_programs.is_empty() && unshaped_idx.is_none() {
                    continue;
                }
                let norm_gain = if item_gain == 0.0 { 0.0 } else { item_gain };
                let sig_item = DirtyItemSig {
                    frame_index: unshaped_idx.unwrap_or(usize::MAX),
                    frame_shaped: shaped_idx.unwrap_or(unshaped_idx.unwrap_or(usize::MAX)),
                    hold_extension: is_hold,
                    gain_bits: norm_gain.to_bits(),
                    is_in_fade_in,
                    is_in_fade_out,
                    is_in_seq_in,
                    is_in_delay_in,
                    is_motor_phase_active,
                    light_tracking: cc.clip.light_tracking.enabled,
                    priority: priority_usize,
                };
                uni_sig_sets
                    .entry(uni)
                    .or_default()
                    .insert(sig_item.clone());
                *uni_total.entry(uni).or_insert(0) += 1;

                // Exact legacy `_dirty_render_item_memo` hit path (`playback_engine.py:4615-4650`).
                if cc.effect_v3.is_none()
                    && cc.post_programs.is_empty()
                    && let Some(memo) = state.dirty_item_memo.get(&(clip_idx, uni))
                    && memo.sig == sig_item
                {
                    *uni_hit.entry(uni).or_insert(0) += 1;
                    let mut active = memo.active;
                    if is_real_hold
                        && let Some(consumed) = state.hold_consumed.get(&(cc.clip.id.clone(), uni))
                    {
                        for ch in 0..DMX_CHANNELS {
                            if consumed[ch] {
                                active[ch] = false;
                            }
                        }
                    }
                    if let Some(consumed) = state.takeover_consumed.get(&(cc.clip.id.clone(), uni))
                    {
                        for ch in 0..DMX_CHANNELS {
                            if consumed[ch] {
                                active[ch] = false;
                            }
                        }
                    }
                    if !active.iter().any(|&a| a) {
                        continue;
                    }
                    let cands_vec = per_uni_candidates.entry(uni).or_default();
                    let cand_idx = cands_vec.len();
                    cands_vec.push(Candidate {
                        clip_idx,
                        data: memo.data,
                        active,
                        scores: memo.scores,
                        anchor: memo.anchor,
                        folder_chain: cc.folder_chain.clone(),
                    });
                    if is_real_hold {
                        hold_registry_by_uni
                            .entry(uni)
                            .or_default()
                            .push(HoldRegistryEntry {
                                clip_id: cc.clip.id.clone(),
                                cand_idx: Some(cand_idx),
                                folder_chain: cc.folder_chain.clone(),
                            });
                    }
                    continue;
                }
                let (mut raw_u8, anchor, _) =
                    self.sample_clip_universe(cc, uni, source_t, is_hold, &base_active);

                // Live EffectProgramV3 channel synthesis overlay
                if let Some(ref v3) = cc.effect_v3 {
                    self.apply_effect_v3(cc, v3, uni, source_t, &mut raw_u8)?;
                }

                // Exact legacy `_clip_sequential_remapped_source_frame` (sequential group replay
                // and parallel motor transition phase offset).
                let mut sequential_source_remapped = false;
                if is_in_seq_in || is_motor_phase_active {
                    let (remapped, did_remap) = render_sequential_remapped_source_frame(
                        cc, uni, local_t, source_t, src_dur, &raw_u8,
                    );
                    raw_u8 = remapped;
                    sequential_source_remapped = did_remap;
                }

                // Clip light tracking (honoring `light_tracking_target_mask` and `max_brightness == 0`)
                if cc.clip.light_tracking.enabled
                    && let Some(lt_fxs) = self.lt_fixtures_by_uni.get(&uni)
                {
                    let light_mask = cc
                        .light_mask_by_uni
                        .get(&uni)
                        .copied()
                        .unwrap_or([false; DMX_CHANNELS]);
                    let zero_fb = [0u8; DMX_CHANNELS];
                    let live_fb = state.last_output_by_uni.get(&uni).unwrap_or(&zero_fb);
                    apply_clip_light_tracking_scoped(
                        &cc.clip.light_tracking,
                        uni,
                        &mut raw_u8,
                        &base_active,
                        &light_mask,
                        Some(live_fb),
                        lt_fxs,
                        local_t,
                        &mut state.light_tracking_state,
                    );
                }

                // ClipPostProgram bounded post-processing
                if !cc.post_programs.is_empty() {
                    self.apply_post_programs(cc, uni, source_t, &mut raw_u8)?;
                }

                // Save content raw prior to fades for R173 `transition_boost_mask`
                let raw_for_boost = raw_u8;

                // Transfer CurveMapping
                let mut data_f32 = [0.0f32; DMX_CHANNELS];
                if let Some(ref curve) = cc.clip.post.curve {
                    for ch in 0..DMX_CHANNELS {
                        data_f32[ch] = if base_active[ch] {
                            curve.evaluate(f64::from(raw_u8[ch])).clamp(0.0, 255.0) as f32
                        } else {
                            f32::from(raw_u8[ch])
                        };
                    }
                } else {
                    for ch in 0..DMX_CHANNELS {
                        data_f32[ch] = f32::from(raw_u8[ch]);
                    }
                }

                let idle_target = self
                    .idle_target_by_uni
                    .get(&uni)
                    .copied()
                    .unwrap_or([0.0; DMX_CHANNELS]);
                let fade_in_anchor = cc
                    .fade_in_anchor_by_uni
                    .get(&uni)
                    .copied()
                    .unwrap_or(idle_target);

                // Fade / directional grouping evaluation
                let dir_arrived = self.apply_clip_fades(
                    cc,
                    uni,
                    local_t,
                    src_dur,
                    is_hold,
                    clip_has_directional_fade,
                    is_in_fade_in,
                    is_in_fade_out,
                    is_in_directional_in,
                    sequential_source_remapped,
                    &idle_target,
                    &fade_in_anchor,
                    &mut data_f32,
                );

                // Post-output filters (`pump_master_scale`, `motor_limit_scale`, `motor_speed_limit_dps`)
                if let Some(masks) = self.channel_masks_by_uni.get(&uni) {
                    apply_clip_output_filters(
                        &cc.clip,
                        uni,
                        &mut data_f32,
                        masks,
                        local_t,
                        &mut state.output_filter_state,
                    );
                    apply_light_suppress(&mut data_f32, masks, self.light_suppressed);
                }

                for val in &mut data_f32 {
                    *val = val.clamp(0.0, 255.0);
                }
                let data_f32_unquant = data_f32;
                // Legacy `playback_engine.py:4784`: candidate values truncate to u8 before mixing.
                for val in &mut data_f32 {
                    *val = f32::from(*val as u8);
                }

                // Exact legacy `_clip_active_mask_for_rendered_raw` (computed AFTER sequential remap
                // and light tracking, matching `playback_engine.py:4786-4817`).
                let mut active = active_mask_for_rendered_raw(
                    cc,
                    uni,
                    &raw_u8,
                    &base_active,
                    Some(source_t),
                    is_hold,
                );
                if cc.clip.light_tracking.enabled
                    && let Some(lm) = cc.light_mask_by_uni.get(&uni)
                {
                    for ch in 0..DMX_CHANNELS {
                        active[ch] |= lm[ch];
                    }
                }
                if let Some(rule_act) = cc.rule_active_by_uni.get(&uni) {
                    for ch in 0..DMX_CHANNELS {
                        active[ch] &= rule_act[ch];
                    }
                }
                if is_real_hold
                    && let Some(consumed) = state.hold_consumed.get(&(cc.clip.id.clone(), uni))
                {
                    for ch in 0..DMX_CHANNELS {
                        if consumed[ch] {
                            active[ch] = false;
                        }
                    }
                }
                if let Some(consumed) = state.takeover_consumed.get(&(cc.clip.id.clone(), uni)) {
                    for ch in 0..DMX_CHANNELS {
                        if consumed[ch] {
                            active[ch] = false;
                        }
                    }
                }
                // Exact legacy `playback_engine.py:4816`: skip BEFORE `_hold_consume_registry`!
                if !active.iter().any(|&a| a) {
                    continue;
                }
                let (_, _, mut scores) =
                    self.sample_clip_universe(cc, uni, source_t, is_hold, &active);

                // Base priority tie + transition & pre-arrival boost arbitration (`playback_engine.py:4825`, `clip_takeover.py`)
                for ch in 0..DMX_CHANNELS {
                    if active[ch] {
                        scores[ch] += tie;
                    }
                }
                if !is_hold && is_in_transit {
                    let boost = (total_priority as f64 + 1.0) * TRANSITION_BOOST_SCALE;
                    let ramp_in = if clip_has_directional_fade {
                        is_in_directional_in && !is_in_fade_out
                    } else {
                        is_in_fade_in
                    };
                    for ch in 0..DMX_CHANNELS {
                        if !active[ch] {
                            continue;
                        }
                        let v = data_f32_unquant[ch];
                        let d = idle_target[ch];
                        let mut static_default = v.floor() == d;
                        if ramp_in
                            && d > 0.0
                            && (v - d).abs() > 1.0e-6
                            && (f32::from(raw_for_boost[ch]) - d).abs() > 1.0
                        {
                            static_default = false;
                        }
                        if !static_default {
                            scores[ch] += boost;
                        }
                    }
                }
                if is_in_directional_in && let Some(arrived) = dir_arrived {
                    let pre_boost = (total_priority as f64 + 1.0) * PRE_ARRIVAL_BOOST_SCALE;
                    for ch in 0..DMX_CHANNELS {
                        if active[ch] && !arrived[ch] {
                            scores[ch] += pre_boost;
                        }
                    }
                }

                if fast_ok {
                    if state.dirty_item_memo.len() > 8192 {
                        state.dirty_item_memo.clear();
                    }
                    state.dirty_item_memo.insert(
                        (clip_idx, uni),
                        DirtyItemMemo {
                            sig: sig_item,
                            data: data_f32,
                            active,
                            scores,
                            anchor,
                        },
                    );
                }

                let cands_vec = per_uni_candidates.entry(uni).or_default();
                let cand_idx = cands_vec.len();
                cands_vec.push(Candidate {
                    clip_idx,
                    data: data_f32,
                    active,
                    scores,
                    anchor,
                    folder_chain: cc.folder_chain.clone(),
                });
                if is_real_hold {
                    hold_registry_by_uni
                        .entry(uni)
                        .or_default()
                        .push(HoldRegistryEntry {
                            clip_id: cc.clip.id.clone(),
                            cand_idx: Some(cand_idx),
                            folder_chain: cc.folder_chain.clone(),
                        });
                }
            }
        }

        // Pass 1: Global hold consumption accounting (`playback_engine.py:4873-4899`).
        // Newly marked hold consumption invalidates both item & universe render memos;
        // release when same-level peers leave intentionally does NOT invalidate memos.
        if Self::apply_hold_consumption_pass(&per_uni_candidates, &hold_registry_by_uni, state) {
            state.dirty_item_memo.clear();
            state.dirty_uni_memo.clear();
        }

        // Pass 2: Static universe skip check (`playback_engine.py:4901-4910`).
        let mut skip_unis: HashSet<u16> = HashSet::new();
        for (&uni, &count) in &uni_total {
            if count > 0
                && uni_hit.get(&uni).copied().unwrap_or(0) == count
                && let Some(prev) = state.dirty_uni_memo.get(&uni)
                && let Some(sigs) = uni_sig_sets.get(&uni)
                && prev.sig_set == *sigs
            {
                skip_unis.insert(uni);
            }
        }

        // Pass 3: Arbitrate & mix non-skipped universes + same-level takeover consumption.
        let mut takeover_added = false;
        let mut computed_unis: Vec<u16> = Vec::new();
        for (&uni, cands) in &per_uni_candidates {
            if skip_unis.contains(&uni) {
                continue;
            }
            let ((frame, act), added) = self.resolve_universe_candidates(uni, cands, state);
            if added {
                takeover_added = true;
            }
            outputs.insert(uni, (frame, act));
            computed_unis.push(uni);
        }
        for &uni in &skip_unis {
            if let Some(prev) = state.dirty_uni_memo.get(&uni) {
                outputs.insert(uni, prev.output);
            }
        }
        if takeover_added {
            state.dirty_item_memo.clear();
            state.dirty_uni_memo.clear();
        } else {
            for uni in computed_unis {
                if let Some(&out) = outputs.get(&uni) {
                    state.dirty_uni_memo.insert(
                        uni,
                        DirtyUniMemo {
                            sig_set: uni_sig_sets.remove(&uni).unwrap_or_default(),
                            output: out,
                        },
                    );
                }
            }
        }

        // Track-level Move-in-Dry lookahead pre-positioning (dry motor channels only).
        self.apply_track_move_in_dry(now, &mut outputs);

        // Precharge lookahead window `[start - lead_s, start)` honoring `0.0ms` (R131).
        self.apply_precharge_windows(now, &mut outputs);

        // Live trajectory overlays.
        if active_clip_refs
            .iter()
            .any(|clip| !clip.metadata.trajectories.is_empty())
        {
            let fixtures_by_id: HashMap<String, (&FixtureInstanceDoc, &FixtureProfileDoc)> = {
                let prof_map: HashMap<&str, &FixtureProfileDoc> = self
                    .doc
                    .fixture_profiles
                    .iter()
                    .map(|p| (p.id.as_str(), p))
                    .collect();
                self.doc
                    .fixtures
                    .iter()
                    .filter_map(|fx| {
                        prof_map
                            .get(fx.def_id.as_str())
                            .map(|&prof| (fx.id.clone(), (fx, prof)))
                    })
                    .collect()
            };
            apply_trajectory_overlay(&active_clip_refs, now, &fixtures_by_id, &mut outputs);
        }

        // Per-channel active masks omitting universes with zero active channels.
        let mut masked_out: HashMap<u16, ([u8; DMX_CHANNELS], [u8; DMX_CHANNELS])> =
            HashMap::with_capacity(outputs.len());
        for (&u, (vals, act)) in &outputs {
            let mut frame = [0u8; DMX_CHANNELS];
            let mut mask = [0u8; DMX_CHANNELS];
            let mut any_active = false;
            for ch in 0..DMX_CHANNELS {
                if act[ch] {
                    frame[ch] = vals[ch];
                    mask[ch] = 1;
                    any_active = true;
                }
            }
            if any_active {
                masked_out.insert(u, (frame, mask));
            }
        }

        // Final universe map with idle defaults filled on inactive channels for known universes.
        let mut final_out = HashMap::with_capacity(self.all_universes.len().max(outputs.len()));
        for &u in &self.all_universes {
            let mut frame = [0u8; DMX_CHANNELS];
            if let Some(idle) = self.idle_target_by_uni.get(&u) {
                for ch in 0..DMX_CHANNELS {
                    frame[ch] = idle[ch].clamp(0.0, 255.0) as u8;
                }
            }
            if let Some((vals, act)) = outputs.get(&u) {
                for ch in 0..DMX_CHANNELS {
                    if act[ch] {
                        frame[ch] = vals[ch];
                    }
                }
            }
            final_out.insert(u, frame);
        }
        for (u, (vals, _)) in outputs {
            final_out.entry(u).or_insert(vals);
        }
        if layer == PlaybackLayer::ClipPlayback {
            state.last_output_by_uni.clone_from(&final_out);
        }
        Ok((final_out, masked_out))
    }

    fn sample_clip_universe(
        &self,
        cc: &CompiledClip,
        uni: u16,
        source_t: f64,
        is_hold: bool,
        active: &[bool; DMX_CHANNELS],
    ) -> ([u8; DMX_CHANNELS], [f32; DMX_CHANNELS], [f64; DMX_CHANNELS]) {
        let mut scores = [f64::NEG_INFINITY; DMX_CHANNELS];
        let start = cc.clip.timing.start_time;
        let rate = cc.clip.timing.playback_rate.max(1.0e-6);
        let hold_cap = start + cc.clip.timing.duration.max(0.0);

        let Some(uf) = cc.universe_frames.get(&uni) else {
            for ch in 0..DMX_CHANNELS {
                if active[ch] {
                    scores[ch] = if is_hold { start.min(hold_cap) } else { start };
                }
            }
            return ([0u8; DMX_CHANNELS], [0.0f32; DMX_CHANNELS], scores);
        };

        let Some(idx) = uf.sample_idx(source_t) else {
            for ch in 0..DMX_CHANNELS {
                if active[ch] {
                    scores[ch] = if is_hold { start.min(hold_cap) } else { start };
                }
            }
            return ([0u8; DMX_CHANNELS], uf.anchor, scores);
        };

        let raw = uf.frames[idx];
        let change_ts = uf.last_change_time[idx];
        for ch in 0..DMX_CHANNELS {
            if active[ch] {
                let mut s = start + f64::from(change_ts[ch]) / rate;
                if is_hold {
                    s = s.min(hold_cap);
                }
                scores[ch] = s;
            }
        }
        (raw, uf.anchor, scores)
    }

    fn apply_effect_v3(
        &self,
        cc: &CompiledClip,
        v3: &CompiledEffectV3,
        uni: u16,
        source_t: f64,
        raw_u8: &mut [u8; DMX_CHANNELS],
    ) -> Result<(), TimelineError> {
        let Some((spans, _)) = cc.in_assign_by_uni.get(&uni) else {
            return Ok(());
        };
        let n = spans.len();
        if n == 0 {
            return Ok(());
        }
        let eff_t = source_t + cc.clip.effect.effect_source_offset;
        let span_dur = if cc.clip.effect.effect_source_span > 0.0 {
            cc.clip.effect.effect_source_span
        } else if cc.clip.timing.source_duration > 0.0 {
            cc.clip.timing.source_duration
        } else {
            cc.clip.timing.duration.max(1.0e-9)
        };
        let phase = (eff_t / span_dur.max(1.0e-9)).clamp(0.0, 1.0);

        let mut ctx = HashMap::new();
        ctx.insert("t".to_owned(), ContextValue::Scalar(eff_t));
        ctx.insert("n".to_owned(), ContextValue::Scalar(n as f64));
        ctx.insert("fps".to_owned(), ContextValue::Scalar(self.sample_rate_hz));
        ctx.insert(
            "i".to_owned(),
            ContextValue::Vector((0..n).map(|i| i as f64).collect()),
        );
        let denom = (n.saturating_sub(1)).max(1) as f64;
        ctx.insert(
            "u".to_owned(),
            ContextValue::Vector((0..n).map(|i| (i as f64) / denom).collect()),
        );
        ctx.insert(
            "x".to_owned(),
            ContextValue::Vector(spans.iter().map(|s| s.pos[0]).collect()),
        );
        ctx.insert(
            "y".to_owned(),
            ContextValue::Vector(spans.iter().map(|s| s.pos[1]).collect()),
        );
        for m in v3.macros() {
            let base_val = cc
                .clip
                .effect
                .macro_values
                .get(&m.key)
                .copied()
                .unwrap_or(m.default)
                .clamp(m.min_val, m.max_val);
            let final_val = if let Some(env) = cc.clip.effect.macro_envelopes.get(&m.key) {
                let norm = env.evaluate(phase).clamp(0.0, 1.0);
                m.min_val + (m.max_val - m.min_val) * norm
            } else {
                base_val
            };
            ctx.insert(m.key.clone(), ContextValue::Scalar(final_val));
        }

        let evaluated = v3.evaluate(n, &ctx)?;
        for (row, sp) in spans.iter().enumerate() {
            for (off, ch_code) in sp.channels.iter().enumerate() {
                let addr = sp.start_ch0 + off;
                if addr >= DMX_CHANNELS {
                    break;
                }
                if let Some(vals) = evaluated.get(ch_code) {
                    raw_u8[addr] = vals[row];
                } else if let Some(coarse) = ch_code.strip_suffix("_fine")
                    && let Some(vals) = evaluated.get(coarse)
                {
                    let (_, fine) = motor_8bit_to_16bit_pair(f64::from(vals[row]));
                    raw_u8[addr] = fine;
                }
            }
        }
        Ok(())
    }

    fn apply_post_programs(
        &self,
        cc: &CompiledClip,
        uni: u16,
        source_t: f64,
        raw_u8: &mut [u8; DMX_CHANNELS],
    ) -> Result<(), TimelineError> {
        let Some((spans, _)) = cc.in_assign_by_uni.get(&uni) else {
            return Ok(());
        };
        let n = spans.len();
        if n == 0 {
            return Ok(());
        }
        let denom = (n.saturating_sub(1)).max(1) as f64;
        for prog in &cc.post_programs {
            if !prog.enabled() {
                continue;
            }
            let mut ctx = HashMap::new();
            ctx.insert("t".to_owned(), ContextValue::Scalar(source_t));
            ctx.insert("n".to_owned(), ContextValue::Scalar(n as f64));
            ctx.insert(
                "i".to_owned(),
                ContextValue::Vector((0..n).map(|i| i as f64).collect()),
            );
            ctx.insert(
                "u".to_owned(),
                ContextValue::Vector((0..n).map(|i| (i as f64) / denom).collect()),
            );
            for ch_name in wubaiji_expr::PROGRAM_CHANNEL_CODES {
                if prog.referenced_fields().iter().any(|f| f == ch_name) {
                    let mut vec = vec![0.0; n];
                    for (row, sp) in spans.iter().enumerate() {
                        for (off, code) in sp.channels.iter().enumerate() {
                            if code.eq_ignore_ascii_case(ch_name)
                                && sp.start_ch0 + off < DMX_CHANNELS
                            {
                                vec[row] = f64::from(raw_u8[sp.start_ch0 + off]);
                                break;
                            }
                        }
                    }
                    ctx.insert((*ch_name).to_owned(), ContextValue::Vector(vec));
                }
            }
            let out = prog.evaluate(n, &ctx)?;
            for (row, sp) in spans.iter().enumerate() {
                for (off, code) in sp.channels.iter().enumerate() {
                    let addr = sp.start_ch0 + off;
                    if addr >= DMX_CHANNELS {
                        break;
                    }
                    if let Some(vals) = out.get(code) {
                        raw_u8[addr] = vals[row];
                    }
                }
            }
        }
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    fn apply_clip_fades(
        &self,
        cc: &CompiledClip,
        uni: u16,
        local_t: f64,
        src_dur: f64,
        is_hold: bool,
        clip_has_directional_fade: bool,
        is_in_fade_in: bool,
        is_in_fade_out: bool,
        is_in_directional_in: bool,
        sequential_source_remapped: bool,
        idle_target: &[f32; DMX_CHANNELS],
        fade_in_anchor: &[f32; DMX_CHANNELS],
        data_f32: &mut [f32; DMX_CHANNELS],
    ) -> Option<[bool; DMX_CHANNELS]> {
        if is_hold {
            return None;
        }
        let dur = cc.clip.timing.duration.max(0.0);
        if dur <= 0.0 {
            return None;
        }

        if clip_has_directional_fade {
            let mut ch_gains = [1.0f32; DMX_CHANNELS];
            let mut has_spans = false;
            if let (Some((spans, in_assign)), Some((_, out_assign))) = (
                cc.in_assign_by_uni.get(&uni),
                cc.out_assign_by_uni.get(&uni),
            ) && !spans.is_empty()
            {
                has_spans = true;
                let default_gains = evaluate_element_group_gains(
                    &cc.clip,
                    &cc.group_plan,
                    in_assign,
                    out_assign,
                    local_t,
                    1.0,
                    1.0,
                    cc.delay_lut.as_ref(),
                );
                let has_ratios = cc
                    .clip
                    .fade
                    .fade_type_ratio_in
                    .values()
                    .any(|&v| (v - 1.0).abs() > 1.0e-3)
                    || cc
                        .clip
                        .fade
                        .fade_type_ratio_out
                        .values()
                        .any(|&v| (v - 1.0).abs() > 1.0e-3);
                if !has_ratios {
                    for (i, sp) in spans.iter().enumerate() {
                        let g_def = default_gains[i];
                        let hi = sp.end_ch0.min(DMX_CHANNELS);
                        if sp.start_ch0 < hi {
                            ch_gains[sp.start_ch0..hi].fill(g_def);
                        }
                    }
                    // R158 (`playback_engine.py::_apply_motor_no_stagger_gains`):
                    // Coarse motor channels only (`_build_motor_channel_mask`), when cyclic dynamic
                    // clip has neither `motor_transition_phase_enabled` nor motor force profile.
                    let motor_no_delay = !cc.clip.post.motor_transition_phase_enabled
                        && cc.clip.post.motor_force_preset.trim().is_empty()
                        && cc.source_is_cyclic;
                    if motor_no_delay && let Some(masks) = self.channel_masks_by_uni.get(&uni) {
                        let nostag_gains = evaluate_element_group_gains_opts(
                            &cc.clip,
                            &cc.group_plan,
                            in_assign,
                            out_assign,
                            local_t,
                            1.0,
                            1.0,
                            cc.delay_lut.as_ref(),
                            true,
                        );
                        for (i, sp) in spans.iter().enumerate() {
                            let g_m = nostag_gains[i];
                            let hi = sp.end_ch0.min(DMX_CHANNELS);
                            for ch in sp.start_ch0..hi {
                                if masks.motor_coarse[ch] {
                                    ch_gains[ch] = g_m;
                                }
                            }
                        }
                    }
                } else {
                    let mut ratio_cache: HashMap<String, Vec<f32>> = HashMap::new();
                    for (i, sp) in spans.iter().enumerate() {
                        let g_def = default_gains[i];
                        for (off, ch_code) in sp.channels.iter().enumerate() {
                            let ch = sp.start_ch0 + off;
                            if ch >= DMX_CHANNELS {
                                break;
                            }
                            let norm_ct = normalize_ratio_channel_type(ch_code);
                            let ri = cc
                                .clip
                                .fade
                                .fade_type_ratio_in
                                .get(&norm_ct)
                                .copied()
                                .unwrap_or(1.0);
                            let ro = cc
                                .clip
                                .fade
                                .fade_type_ratio_out
                                .get(&norm_ct)
                                .copied()
                                .unwrap_or(1.0);
                            if (ri - 1.0).abs() <= 1.0e-3 && (ro - 1.0).abs() <= 1.0e-3 {
                                ch_gains[ch] = g_def;
                            } else {
                                let typed_gains = ratio_cache.entry(norm_ct).or_insert_with(|| {
                                    evaluate_element_group_gains(
                                        &cc.clip,
                                        &cc.group_plan,
                                        in_assign,
                                        out_assign,
                                        local_t,
                                        ri,
                                        ro,
                                        cc.delay_lut.as_ref(),
                                    )
                                });
                                ch_gains[ch] = typed_gains[i];
                            }
                        }
                    }
                }
            }
            if !has_spans {
                let g = scalar_clip_fade_gain(&cc.clip, local_t) as f32;
                ch_gains.fill(g);
            }

            let mut arr = [false; DMX_CHANNELS];
            for ch in 0..DMX_CHANNELS {
                arr[ch] = ch_gains[ch] > 1.0e-6;
            }

            if is_in_fade_out {
                for ch in 0..DMX_CHANNELS {
                    let base = idle_target[ch];
                    data_f32[ch] = base + ch_gains[ch] * (data_f32[ch] - base);
                }
            } else if is_in_directional_in {
                for ch in 0..DMX_CHANNELS {
                    let base = fade_in_anchor[ch];
                    data_f32[ch] = base + ch_gains[ch] * (data_f32[ch] - base);
                }
                if !sequential_source_remapped
                    && cc.group_plan.sequential_enabled
                    && let Some(completed_mask) =
                        completed_sequential_channel_mask(cc, uni, local_t)
                    && let Some(uf) = cc.universe_frames.get(&uni)
                    && let Some(end_idx) = uf.sample_idx((src_dur - 1.0e-4).max(0.0))
                {
                    let end_raw = &uf.frames[end_idx];
                    for ch in 0..DMX_CHANNELS {
                        if completed_mask[ch] {
                            let base = fade_in_anchor[ch];
                            data_f32[ch] = base + ch_gains[ch] * (f32::from(end_raw[ch]) - base);
                        }
                    }
                }
            } else {
                for ch in 0..DMX_CHANNELS {
                    data_f32[ch] *= ch_gains[ch];
                }
            }
            return Some(arr);
        }

        let g = if cc.clip.effective_hold_mode() == HoldMode::None
            && cc.clip.fade.fade_in > dur + 1.0e-9
        {
            scalar_long_fade_in_gain(&cc.clip, local_t) as f32
        } else {
            scalar_clip_fade_gain(&cc.clip, local_t) as f32
        };
        if is_in_fade_in {
            for ch in 0..DMX_CHANNELS {
                let base = fade_in_anchor[ch];
                data_f32[ch] = base + g * (data_f32[ch] - base);
            }
        } else if is_in_fade_out {
            for ch in 0..DMX_CHANNELS {
                let base = idle_target[ch];
                data_f32[ch] = base + g * (data_f32[ch] - base);
            }
        } else if (g - 1.0).abs() > 1.0e-7 {
            for val in data_f32.iter_mut() {
                *val *= g;
            }
        }
        None
    }

    fn apply_hold_consumption_pass(
        per_uni_candidates: &HashMap<u16, Vec<Candidate>>,
        hold_registry_by_uni: &HashMap<u16, Vec<HoldRegistryEntry>>,
        state: &mut EvalState,
    ) -> bool {
        let mut any_new = false;
        for (&uni, hold_entries) in hold_registry_by_uni {
            let Some(cands) = per_uni_candidates.get(&uni) else {
                continue;
            };
            if cands.is_empty() {
                continue;
            }
            let mut best = [f64::NEG_INFINITY; DMX_CHANNELS];
            for cand in cands {
                for ch in 0..DMX_CHANNELS {
                    if cand.active[ch] && cand.scores[ch].is_finite() && cand.scores[ch] > best[ch]
                    {
                        best[ch] = cand.scores[ch];
                    }
                }
            }
            for entry in hold_entries {
                let same_level_others: Vec<usize> = cands
                    .iter()
                    .enumerate()
                    .filter(|&(j, other)| {
                        entry.cand_idx != Some(j) && other.folder_chain == entry.folder_chain
                    })
                    .map(|(j, _)| j)
                    .collect();
                let key = (entry.clip_id.clone(), uni);
                if same_level_others.is_empty() {
                    state.hold_consumed.remove(&key);
                } else if let Some(idx) = entry.cand_idx {
                    let cand = &cands[idx];
                    let mut lost = [false; DMX_CHANNELS];
                    let mut any_lost = false;
                    for ch in 0..DMX_CHANNELS {
                        if !cand.active[ch] {
                            continue;
                        }
                        let cand_wins =
                            cand.scores[ch].is_finite() && cand.scores[ch] >= best[ch] - 1.0e-12;
                        if cand_wins {
                            continue;
                        }
                        let beaten_by_same_level = same_level_others.iter().any(|&j| {
                            let o = &cands[j];
                            o.active[ch]
                                && o.scores[ch].is_finite()
                                && o.scores[ch] >= best[ch] - 1.0e-12
                        });
                        if beaten_by_same_level {
                            lost[ch] = true;
                            any_lost = true;
                        }
                    }
                    if any_lost {
                        let mask_entry = state
                            .hold_consumed
                            .entry(key)
                            .or_insert([false; DMX_CHANNELS]);
                        for ch in 0..DMX_CHANNELS {
                            if lost[ch] && !mask_entry[ch] {
                                any_new = true;
                            }
                            mask_entry[ch] |= lost[ch];
                        }
                    }
                }
            }
        }
        any_new
    }

    fn resolve_universe_candidates(
        &self,
        uni: u16,
        cands: &[Candidate],
        state: &mut EvalState,
    ) -> (([u8; DMX_CHANNELS], [bool; DMX_CHANNELS]), bool) {
        if cands.is_empty() {
            return (([0u8; DMX_CHANNELS], [false; DMX_CHANNELS]), false);
        }

        // Compute per-channel best score across all active candidates.
        let mut best = [f64::NEG_INFINITY; DMX_CHANNELS];
        for cand in cands {
            for ch in 0..DMX_CHANNELS {
                if cand.active[ch] && cand.scores[ch].is_finite() && cand.scores[ch] > best[ch] {
                    best[ch] = cand.scores[ch];
                }
            }
        }

        // Same-level takeover consumption (`playback_engine.py:4922-4953`).
        let mut takeover_added = false;
        if cands.len() > 1 {
            let mut winner_idx = [-1isize; DMX_CHANNELS];
            for ch in 0..DMX_CHANNELS {
                if !best[ch].is_finite() {
                    continue;
                }
                for (j, cand) in cands.iter().enumerate() {
                    if cand.active[ch]
                        && cand.scores[ch].is_finite()
                        && cand.scores[ch] >= best[ch] - 1.0e-12
                    {
                        winner_idx[ch] = j as isize;
                        break;
                    }
                }
            }
            for (i, cand) in cands.iter().enumerate() {
                let mut consumed_delta = [false; DMX_CHANNELS];
                let mut any_consumed = false;
                for ch in 0..DMX_CHANNELS {
                    let w = winner_idx[ch];
                    if !cand.active[ch] || w < 0 || w as usize == i {
                        continue;
                    }
                    let winner = &cands[w as usize];
                    // Same folder_chain -> non-restorable takeover; cross-level -> restorable.
                    if cand.folder_chain != winner.folder_chain {
                        continue;
                    }
                    if (winner.data[ch] as u8) != (cand.data[ch] as u8) {
                        consumed_delta[ch] = true;
                        any_consumed = true;
                    }
                }
                if any_consumed {
                    let cc = &self.compiled_clips[cand.clip_idx];
                    let entry = state
                        .takeover_consumed
                        .entry((cc.clip.id.clone(), uni))
                        .or_insert([false; DMX_CHANNELS]);
                    for ch in 0..DMX_CHANNELS {
                        if consumed_delta[ch] && !entry[ch] {
                            takeover_added = true;
                        }
                        entry[ch] |= consumed_delta[ch];
                    }
                }
            }
        }

        if cands.len() == 1 {
            let mut out = [0u8; DMX_CHANNELS];
            for ch in 0..DMX_CHANNELS {
                out[ch] = cands[0].data[ch].clamp(0.0, 255.0) as u8;
            }
            return ((out, cands[0].active), takeover_added);
        }

        // Collect winning candidates per channel (tie -> blend with mix_clips_kernel).
        let n = cands.len();
        let mut vals = vec![0.0f32; n * DMX_CHANNELS];
        let mut acts = vec![0u8; n * DMX_CHANNELS];
        let mut anchors = vec![0.0f32; n * DMX_CHANNELS];
        for (l, cand) in cands.iter().enumerate() {
            let row = l * DMX_CHANNELS;
            for ch in 0..DMX_CHANNELS {
                vals[row + ch] = cand.data[ch];
                anchors[row + ch] = cand.anchor[ch];
                let wins = cand.active[ch]
                    && cand.scores[ch].is_finite()
                    && cand.scores[ch] >= best[ch] - 1.0e-12;
                acts[row + ch] = u8::from(wins);
            }
        }
        let (mixed, act_u8) = mix_clips_kernel(
            &vals,
            &acts,
            &anchors,
            n,
            DMX_CHANNELS,
            self.modulation_gain,
        )
        .unwrap_or_else(|_| (vec![0u8; DMX_CHANNELS], vec![0u8; DMX_CHANNELS]));
        let mut out = [0u8; DMX_CHANNELS];
        let mut act = [false; DMX_CHANNELS];
        out.copy_from_slice(&mixed);
        for ch in 0..DMX_CHANNELS {
            act[ch] = act_u8[ch] != 0;
        }
        ((out, act), takeover_added)
    }

    fn apply_track_move_in_dry(
        &self,
        now: f64,
        outputs: &mut HashMap<u16, ([u8; DMX_CHANNELS], [bool; DMX_CHANNELS])>,
    ) {
        // Iterate earliest upcoming clip first (`compiled_clips` is sorted by `start_time` descending).
        for cc in self.compiled_clips.iter().rev() {
            if !cc.track_move_in_dry {
                continue;
            }
            let start = cc.clip.timing.start_time;
            let lead = cc.track_move_in_dry_lead_sec;
            if now >= start || now < start - lead {
                continue;
            }
            let frac = ((now - (start - lead)) / lead.max(1.0e-4)).clamp(0.0, 1.0) as f32;
            for &uni in &cc.target_universes {
                let Some(masks) = self.channel_masks_by_uni.get(&uni) else {
                    continue;
                };
                let Some(uf) = cc.universe_frames.get(&uni) else {
                    continue;
                };
                let Some(first_frame) = uf.frames.first() else {
                    continue;
                };
                let idle = self
                    .idle_target_by_uni
                    .get(&uni)
                    .copied()
                    .unwrap_or([0.0; DMX_CHANNELS]);
                let (buf, act) = outputs
                    .entry(uni)
                    .or_insert_with(|| ([0u8; DMX_CHANNELS], [false; DMX_CHANNELS]));
                for ch in 0..DMX_CHANNELS {
                    // Move-in-dry ONLY pre-positions dry inactive motor channels; never opens pumps/valves.
                    if (masks.motor_coarse[ch] || masks.motor_fine[ch]) && !act[ch] {
                        let start_val = idle[ch];
                        let dst_val = f32::from(first_frame[ch]);
                        let ramped = start_val + (dst_val - start_val) * frac;
                        buf[ch] = ramped.round_ties_even().clamp(0.0, 255.0) as u8;
                        act[ch] = true;
                    }
                }
            }
        }
    }

    fn apply_precharge_windows(
        &self,
        now: f64,
        outputs: &mut HashMap<u16, ([u8; DMX_CHANNELS], [bool; DMX_CHANNELS])>,
    ) {
        // Earliest upcoming clip precharge window takes priority.
        for cc in self.compiled_clips.iter().rev() {
            if !cc.clip.post.precharge_enabled {
                continue;
            }
            // R131 invariant: 0.0ms is valid => trigger == start => empty [trigger, start) window!
            let lead_s = cc.clip.post.precharge_lead_ms.max(0.0) / 1000.0;
            let start = cc.clip.timing.start_time;
            let trigger = (start - lead_s).max(0.0);
            if !(trigger <= now && now < start) {
                continue;
            }
            let level = cc.clip.post.precharge_level;
            for &uni in &cc.target_universes {
                let Some(masks) = self.channel_masks_by_uni.get(&uni) else {
                    continue;
                };
                let clip_mask = cc
                    .universe_masks
                    .get(&uni)
                    .copied()
                    .unwrap_or([true; DMX_CHANNELS]);
                let (buf, act) = outputs
                    .entry(uni)
                    .or_insert_with(|| ([0u8; DMX_CHANNELS], [false; DMX_CHANNELS]));
                for ch in 0..DMX_CHANNELS {
                    if masks.pump[ch] && clip_mask[ch] && !act[ch] {
                        buf[ch] = level;
                        act[ch] = true;
                    }
                }
            }
        }
    }
}

fn hex_lower(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut s = String::with_capacity(bytes.len() * 2);
    for &b in bytes {
        s.push(HEX[(b >> 4) as usize] as char);
        s.push(HEX[(b & 0x0F) as usize] as char);
    }
    s
}

fn normalize_ratio_channel_type(ch_type: &str) -> String {
    let low = ch_type.trim().to_ascii_lowercase();
    low.strip_suffix("_fine").unwrap_or(&low).to_owned()
}

fn scalar_clip_fade_gain(clip: &ClipDoc, local_t: f64) -> f64 {
    scalar_clip_fade_gain_dir(clip, local_t, true, true)
}

fn scalar_long_fade_in_gain(clip: &ClipDoc, local_t: f64) -> f64 {
    let fi = clip.fade.fade_in.max(0.0);
    if fi <= 1.0e-6 {
        return 1.0;
    }
    let p = (local_t / fi).clamp(0.0, 1.0);
    if clip.post.transitions_optimized.trim().is_empty() {
        return p * p * (3.0 - 2.0 * p);
    }
    let curve = if clip.fade.transition_curve_in.trim().is_empty() {
        clip.fade.transition_curve.as_str()
    } else {
        clip.fade.transition_curve_in.as_str()
    };
    let strategy = if clip.fade.transition_strategy_in.trim().is_empty() {
        clip.fade.transition_strategy.as_str()
    } else {
        clip.fade.transition_strategy_in.as_str()
    };
    let g = transition_curve_value(curve, p);
    apply_transition_strategy(g, p, strategy, true)
}

fn clip_motor_force_enabled(clip: &ClipDoc) -> bool {
    matches!(
        clip.post
            .motor_force_preset
            .trim()
            .to_ascii_lowercase()
            .as_str(),
        "gentle" | "soft" | "natural" | "strong" | "blast" | "custom"
    )
}

fn clip_motor_phase_amount(clip: &ClipDoc) -> f64 {
    let manual = if clip.post.motor_transition_phase_enabled {
        clip.post.motor_transition_phase_amount.max(0.0)
    } else {
        0.0
    };
    let force = if clip_motor_force_enabled(clip) {
        clip.post.motor_force_phase_amount.max(0.0)
    } else {
        0.0
    };
    (manual + force).min(10.0)
}

fn motor_phase_fraction(clip: &ClipDoc, amount: f64) -> f64 {
    let seq_in = clip.sequential.seq_delay_in.max(0.0);
    let dir_raw = clip.fade.fade_in_direction.trim().to_ascii_lowercase();
    let fade_in = if dir_raw.is_empty() || dir_raw == "none" {
        0.0
    } else {
        clip.fade.fade_in.max(0.0)
    };
    let total = seq_in + fade_in;
    if total > 1.0e-6 {
        (seq_in / total).clamp(0.0, 1.0)
    } else {
        let amt = amount.max(0.0);
        if amt > 0.0 { amt / (1.0 + amt) } else { 0.0 }
    }
}

fn expand_motor_pair_mask_for_universe(
    universe: u16,
    base_mask: &[bool; DMX_CHANNELS],
    fixtures: &[FixtureInstanceDoc],
    profiles_by_id: &HashMap<String, &FixtureProfileDoc>,
) -> [bool; DMX_CHANNELS] {
    let mut expanded = *base_mask;
    if !expanded.iter().any(|&v| v) {
        return expanded;
    }
    for fx in fixtures {
        if fx.universe != universe || fx.start_channel == 0 {
            continue;
        }
        let Some(prof) = profiles_by_id.get(&fx.def_id) else {
            continue;
        };
        let start = usize::from(fx.start_channel - 1);
        let mut by_type: HashMap<&str, Vec<usize>> = HashMap::new();
        let mut fine_pairs: HashMap<&str, Vec<&str>> = HashMap::new();
        for (off, ch) in prof.channels.iter().enumerate() {
            let idx = start + off;
            if idx < DMX_CHANNELS {
                by_type.entry(ch.as_str()).or_default().push(idx);
            }
            if let Some(coarse) = ch.strip_suffix("_fine")
                && !coarse.is_empty()
            {
                fine_pairs.entry(coarse).or_default().push(ch.as_str());
            }
        }
        for (coarse_ty, fine_list) in fine_pairs {
            let mut pair: Vec<usize> = by_type.get(coarse_ty).cloned().unwrap_or_default();
            for fine_ty in fine_list {
                if let Some(v) = by_type.get(fine_ty) {
                    pair.extend_from_slice(v);
                }
            }
            if pair.iter().any(|&idx| expanded[idx]) {
                for idx in pair {
                    expanded[idx] = true;
                }
            }
        }
    }
    expanded
}

fn fixture_channel_span(
    fx: &FixtureInstanceDoc,
    profiles_by_id: &HashMap<String, &FixtureProfileDoc>,
    ordered_u_fixtures: Option<&[&FixtureInstanceDoc]>,
    index: Option<usize>,
) -> (usize, usize) {
    if fx.start_channel == 0 {
        return (0, 0);
    }
    let start = usize::from(fx.start_channel - 1);
    if start >= DMX_CHANNELS {
        return (start, start);
    }
    let mut ch_count = 0usize;
    if let Some(prof) = profiles_by_id.get(&fx.def_id) {
        ch_count = prof.channel_count;
        if ch_count == 0 {
            ch_count = prof.channels.len();
        }
    }
    if ch_count == 0
        && let (Some(list), Some(idx)) = (ordered_u_fixtures, index)
        && idx + 1 < list.len()
    {
        let next_start = usize::from(list[idx + 1].start_channel.saturating_sub(1));
        ch_count = next_start.saturating_sub(start).max(1);
    }
    if ch_count == 0 {
        ch_count = 1;
    }
    (start, (start + ch_count).min(DMX_CHANNELS))
}

fn auto_hold_cycle_time(cc: &CompiledClip, local_t: f64) -> f64 {
    let mut first_ts = f64::INFINITY;
    let mut last_ts = f64::NEG_INFINITY;
    let mut count = 0usize;
    for uf in cc.universe_frames.values() {
        if let (Some(&f), Some(&l)) = (uf.timestamps.first(), uf.timestamps.last()) {
            first_ts = first_ts.min(f);
            last_ts = last_ts.max(l);
            count += uf.timestamps.len();
        }
    }
    let t = local_t.max(0.0);
    if count <= 1 || !first_ts.is_finite() || !last_ts.is_finite() {
        return t;
    }
    let period = last_ts - first_ts;
    if period <= 1.0e-6 || t <= last_ts {
        return t;
    }
    first_ts + (t - first_ts).rem_euclid(period)
}

fn active_mask_for_rendered_raw(
    cc: &CompiledClip,
    uni: u16,
    raw: &[u8; DMX_CHANNELS],
    base_active: &[bool; DMX_CHANNELS],
    source_t: Option<f64>,
    hold_extension: bool,
) -> [bool; DMX_CHANNELS] {
    if !cc.group_plan.sequential_enabled {
        let Some(src_t) = source_t else {
            return *base_active;
        };
        if hold_extension {
            return *base_active;
        }
        let Some(uf) = cc.universe_frames.get(&uni) else {
            return *base_active;
        };
        let n_fr = uf.frames.len();
        if n_fr <= 1 {
            return *base_active;
        }
        let t_cur = src_t.max(0.0);
        let idx = uf
            .timestamps
            .partition_point(|&ts| ts <= t_cur + 1.0e-9)
            .saturating_sub(1)
            .min(n_fr - 1);
        let mut active = *base_active;
        for ch in 0..DMX_CHANNELS {
            if !active[ch] {
                continue;
            }
            let cur_v = raw[ch];
            let changed_prev = idx > 0 && cur_v != uf.frames[idx - 1][ch];
            let changed_next = idx + 1 < n_fr && cur_v != uf.frames[idx + 1][ch];
            active[ch] = cur_v > 0 || changed_prev || changed_next;
        }
        return active;
    }

    let mut mask = *base_active;
    let mut raw_mask = [false; DMX_CHANNELS];
    for ch in 0..DMX_CHANNELS {
        raw_mask[ch] = raw[ch] > 0;
    }
    if let Some(bom) = cc.base_order_mask_by_uni.get(&uni) {
        for ch in 0..DMX_CHANNELS {
            mask[ch] &= bom[ch];
            raw_mask[ch] &= bom[ch];
        }
    }
    for ch in 0..DMX_CHANNELS {
        mask[ch] |= raw_mask[ch];
    }
    mask
}

fn sequential_active_batch(
    local_t: f64,
    single: f64,
    pauses: &[f64],
    batch_count: usize,
    step: Option<f64>,
) -> (usize, f64, bool) {
    let single = single.max(0.0);
    let st = step.unwrap_or(single);
    let bc = batch_count.max(1);
    let lt = local_t.max(0.0);
    let offsets = sequential_batch_offsets(st, pauses, bc);
    for (batch, &start) in offsets.iter().enumerate() {
        if lt <= start + single + 1.0e-9 {
            return (batch, (lt - start).clamp(0.0, single), false);
        }
        if batch + 1 < bc && lt < offsets[batch + 1] - 1.0e-9 {
            return (batch, single, true);
        }
    }
    (bc - 1, single, false)
}

fn completed_sequential_batch_index(cc: &CompiledClip, local_t: f64) -> isize {
    if !cc.group_plan.sequential_enabled {
        return -1;
    }
    let plan = &cc.group_plan;
    let (batch, group_t, _) = sequential_active_batch(
        local_t,
        plan.single,
        &plan.pauses,
        plan.batch_count,
        plan.step,
    );
    if group_t >= plan.single - 1.0e-6 {
        batch as isize
    } else {
        (batch as isize) - 1
    }
}

fn completed_sequential_channel_mask(
    cc: &CompiledClip,
    uni: u16,
    local_t: f64,
) -> Option<[bool; DMX_CHANNELS]> {
    let completed_batch = completed_sequential_batch_index(cc, local_t);
    if completed_batch < 0 {
        return None;
    }
    let (spans, in_assign) = cc.in_assign_by_uni.get(&uni)?;
    if spans.is_empty() {
        return None;
    }
    let bc = cc.group_plan.batch_count.max(1);
    let mut mask = [false; DMX_CHANNELS];
    let mut any = false;
    for (i, sp) in spans.iter().enumerate() {
        if ((in_assign.group_idx[i] % bc) as isize) > completed_batch {
            continue;
        }
        let hi = sp.end_ch0.min(DMX_CHANNELS);
        if sp.start_ch0 < hi {
            mask[sp.start_ch0..hi].fill(true);
            any = true;
        }
    }
    if any { Some(mask) } else { None }
}

fn render_sequential_remapped_source_frame(
    cc: &CompiledClip,
    uni: u16,
    local_t: f64,
    source_t: f64,
    source_duration: f64,
    fallback_raw: &[u8; DMX_CHANNELS],
) -> ([u8; DMX_CHANNELS], bool) {
    let Some(remap) = cc.seq_remap_by_uni.get(&uni) else {
        return (*fallback_raw, false);
    };
    if remap.rows.is_empty() {
        return (*fallback_raw, false);
    }
    let local_now = local_t.max(0.0);
    let batch_starts = sequential_batch_offsets(remap.step, &remap.pauses, remap.batch_count);
    let end_source_t = (source_duration - 1.0e-4).max(0.0);
    let dyn_remap = cc
        .source_is_cyclic_by_uni
        .get(&uni)
        .copied()
        .unwrap_or(false);
    let mut frame_cache: HashMap<(i64, u16, bool), Option<[u8; DMX_CHANNELS]>> = HashMap::new();
    let mut out = if remap.seed_fallback {
        *fallback_raw
    } else {
        [0u8; DMX_CHANNELS]
    };

    for row in &remap.rows {
        let target_batch = row.target_group % remap.batch_count;
        let motor_no_delay = row.phase_source && remap.motor_phase_amount <= 1.0e-6 && dyn_remap;
        let batch_start = if motor_no_delay {
            0.0
        } else {
            batch_starts[target_batch]
        };
        if local_now < batch_start - 1.0e-9 {
            continue;
        }
        let group_t = local_now - batch_start;
        let sample_t = if motor_no_delay {
            let sd = source_duration.max(1.0e-6);
            if dyn_remap {
                local_now.rem_euclid(sd)
            } else {
                local_now.min(end_source_t)
            }
        } else if group_t >= remap.single && !dyn_remap {
            end_source_t
        } else {
            let mut st = if row.phase_source
                && remap.motor_phase_enabled
                && remap.single > 1.0e-6
                && source_duration > 1.0e-6
            {
                let phase_span = source_duration.max(0.0)
                    * motor_phase_fraction(&cc.clip, remap.motor_phase_amount);
                let phase_scale = if remap.parallel_motor_phase {
                    1.0
                } else {
                    1.0 - (group_t / remap.single.max(1.0e-6)).clamp(0.0, 1.0)
                };
                let phase_offset = row.rel_pos * phase_span * phase_scale;
                let shaped = motor_force_source_time(
                    &cc.clip,
                    source_t.max(0.0) + phase_offset,
                    source_duration,
                );
                shaped.clamp(0.0, end_source_t)
            } else {
                source_t.max(0.0)
            };
            if dyn_remap && group_t >= remap.single {
                if source_duration > 1.0e-6 {
                    st = (source_t.max(0.0) + (group_t - remap.single)).rem_euclid(source_duration);
                } else {
                    st = source_t.max(0.0);
                }
            }
            st
        };

        let clamped_t = sample_t.clamp(0.0, end_source_t);
        let interpolate = row.phase_source && remap.motor_phase_amount > 1.0e-6;
        let cache_key = (
            (clamped_t * 10_000.0).round_ties_even() as i64,
            row.sample_universe,
            interpolate,
        );
        let sampled = *frame_cache.entry(cache_key).or_insert_with(|| {
            let uf = cc.universe_frames.get(&row.sample_universe)?;
            if interpolate {
                uf.sample_interp(clamped_t)
            } else {
                uf.sample_idx(clamped_t).map(|idx| uf.frames[idx])
            }
        });
        let Some(src_raw) = sampled else {
            continue;
        };
        let end_t = (row.target_start + row.count).min(DMX_CHANNELS);
        let end_s = (row.source_start + row.count).min(DMX_CHANNELS);
        let n = end_t
            .saturating_sub(row.target_start)
            .min(end_s.saturating_sub(row.source_start));
        out[row.target_start..row.target_start + n]
            .copy_from_slice(&src_raw[row.source_start..row.source_start + n]);
    }
    (out, remap.remapped_source)
}

fn clip_extends_past_source(cc: &CompiledClip) -> bool {
    let dur = cc.clip.timing.duration.max(0.0);
    let rate = cc.clip.timing.playback_rate.max(0.001);
    let needed = dur * rate;
    let decl_src = cc.clip.timing.source_duration.max(0.0);
    if decl_src > 1.0e-6 {
        needed > decl_src + 1.0e-6
    } else if cc.recorded_span > 1.0e-6 {
        // Legacy `_UNSET_SOURCE_TAIL_TOL = 0.05` (`playback_engine.py:10485`).
        needed > cc.recorded_span + 0.05
    } else {
        false
    }
}

fn compute_run_mode_source_time(
    cc: &CompiledClip,
    source_t: f64,
    source_duration: f64,
) -> (f64, bool) {
    let t = source_t.max(0.0);
    let dur = source_duration.max(0.0);
    let end_t = (dur - 1.0e-4).max(0.0);
    if dur <= 1.0e-6 {
        return (0.0, true);
    }
    match cc.clip.timing.run_mode {
        ClipRunMode::Normal => {
            // R173 (`playback_engine.py::_normal_cycle_time`): only cycle when clip truly extends past source!
            if cc.clip.timing.resize_cycle
                && clip_extends_past_source(cc)
                && cc.recorded_span > 1.0e-6
                && t > cc.recorded_span
            {
                (t.rem_euclid(cc.recorded_span), true)
            } else {
                (t.min(end_t), true)
            }
        }
        ClipRunMode::Loop => (t.rem_euclid(dur), true),
        ClipRunMode::Reverse => {
            let span = if cc.clip.timing.resize_cycle && cc.recorded_span > 1.0e-6 {
                cc.recorded_span
            } else {
                dur
            };
            let cyc = t.rem_euclid(span);
            ((span - cyc).clamp(0.0, end_t), true)
        }
        ClipRunMode::Pingpong => {
            let span = if cc.clip.timing.resize_cycle && cc.recorded_span > 1.0e-6 {
                cc.recorded_span
            } else {
                dur
            };
            let period = (2.0 * span).max(1.0e-6);
            let pos = t.rem_euclid(period);
            let mapped = if pos <= span { pos } else { period - pos };
            (mapped.clamp(0.0, end_t), true)
        }
        ClipRunMode::Once => {
            let active = cc.recorded_span <= 1.0e-6 || t <= cc.recorded_span + 1.0e-9;
            let cap = if cc.recorded_span > 0.0 {
                end_t.min(cc.recorded_span)
            } else {
                end_t
            };
            (t.min(cap), active)
        }
    }
}

fn order_tracks(tracks: &[TrackDoc]) -> Vec<&TrackDoc> {
    let mut by_parent: HashMap<&str, Vec<&TrackDoc>> = HashMap::new();
    for tr in tracks {
        by_parent.entry(tr.parent_id.as_str()).or_default().push(tr);
    }
    let mut ordered = Vec::with_capacity(tracks.len());
    let mut seen: HashSet<*const TrackDoc> = HashSet::with_capacity(tracks.len());
    fn walk<'a>(
        parent_id: &str,
        by_parent: &HashMap<&str, Vec<&'a TrackDoc>>,
        ordered: &mut Vec<&'a TrackDoc>,
        seen: &mut HashSet<*const TrackDoc>,
    ) {
        if let Some(children) = by_parent.get(parent_id) {
            for &tr in children {
                if seen.insert(std::ptr::from_ref(tr)) {
                    ordered.push(tr);
                    if tr.is_folder {
                        walk(tr.id.as_str(), by_parent, ordered, seen);
                    }
                }
            }
        }
    }
    walk("", &by_parent, &mut ordered, &mut seen);
    for tr in tracks {
        if seen.insert(std::ptr::from_ref(tr)) {
            ordered.push(tr);
        }
    }
    ordered
}

fn track_or_ancestor_muted(track: &TrackDoc, by_id: &HashMap<&str, &TrackDoc>) -> bool {
    if track.muted {
        return true;
    }
    let mut seen = HashSet::new();
    let mut cur = track.parent_id.as_str();
    while !cur.is_empty() && seen.insert(cur) {
        let Some(&parent) = by_id.get(cur) else {
            break;
        };
        if parent.muted {
            return true;
        }
        cur = parent.parent_id.as_str();
    }
    false
}

fn track_or_ancestor_soloed(track: &TrackDoc, by_id: &HashMap<&str, &TrackDoc>) -> bool {
    if track.solo {
        return true;
    }
    let mut seen = HashSet::new();
    let mut cur = track.parent_id.as_str();
    while !cur.is_empty() && seen.insert(cur) {
        let Some(&parent) = by_id.get(cur) else {
            break;
        };
        if parent.solo {
            return true;
        }
        cur = parent.parent_id.as_str();
    }
    false
}

fn build_folder_chain(track: &TrackDoc, by_id: &HashMap<&str, &TrackDoc>) -> Vec<String> {
    let mut chain = Vec::new();
    let mut seen = HashSet::new();
    let mut cur = track.parent_id.as_str();
    while !cur.is_empty() && seen.insert(cur) {
        chain.push(cur.to_owned());
        let Some(&parent) = by_id.get(cur) else {
            break;
        };
        cur = parent.parent_id.as_str();
    }
    chain.reverse();
    chain
}

fn unique_nonempty_ids(raw: &[String]) -> Vec<String> {
    let mut out = Vec::with_capacity(raw.len());
    let mut seen = HashSet::new();
    for s in raw {
        if !s.is_empty() && seen.insert(s.as_str()) {
            out.push(s.clone());
        }
    }
    out
}

fn compute_base_order_channel_mask(
    clip: &ClipDoc,
    uni: u16,
    fx_by_id: &HashMap<&str, &FixtureInstanceDoc>,
    profiles_by_id: &HashMap<String, &FixtureProfileDoc>,
) -> Option<[bool; DMX_CHANNELS]> {
    let fids = unique_nonempty_ids(&clip.sequential.base_order_fixture_ids);
    if fids.is_empty() {
        return None;
    }
    let mut mask = [false; DMX_CHANNELS];
    let mut any = false;
    for fid in &fids {
        let Some(&fx) = fx_by_id.get(fid.as_str()) else {
            continue;
        };
        if fx.universe != uni {
            continue;
        }
        let (start, end) = fixture_channel_span(fx, profiles_by_id, None, None);
        if start < end && end <= DMX_CHANNELS {
            mask[start..end].fill(true);
            any = true;
        }
    }
    if any { Some(mask) } else { None }
}

fn compute_used_fixture_ids_for_order(
    frame_universes: &HashSet<u16>,
    all_fixtures: &[&FixtureInstanceDoc],
    profiles_by_id: &HashMap<String, &FixtureProfileDoc>,
    universe_masks: &HashMap<u16, [bool; DMX_CHANNELS]>,
) -> HashSet<String> {
    let mut by_uni: HashMap<u16, Vec<&FixtureInstanceDoc>> = HashMap::new();
    for &fx in all_fixtures {
        if !frame_universes.is_empty() && !frame_universes.contains(&fx.universe) {
            continue;
        }
        by_uni.entry(fx.universe).or_default().push(fx);
    }
    let mut used = HashSet::new();
    for (u, mut u_fxs) in by_uni {
        let Some(active) = universe_masks.get(&u) else {
            continue;
        };
        if !active.iter().any(|&v| v) {
            continue;
        }
        u_fxs.sort_by_key(|f| f.start_channel);
        for (idx, &fx) in u_fxs.iter().enumerate() {
            if fx.id.is_empty() {
                continue;
            }
            let (s, e) = fixture_channel_span(fx, profiles_by_id, Some(&u_fxs), Some(idx));
            if s < e && e <= DMX_CHANNELS && active[s..e].iter().any(|&v| v) {
                used.insert(fx.id.clone());
            }
        }
    }
    used
}

fn compute_clip_base_order_fixture_ids(
    clip: &ClipDoc,
    frame_universes: &HashSet<u16>,
    all_fixtures: &[&FixtureInstanceDoc],
    fixture_groups: &[FixtureGroupDoc],
    profiles_by_id: &HashMap<String, &FixtureProfileDoc>,
    universe_masks: &HashMap<u16, [bool; DMX_CHANNELS]>,
) -> Vec<String> {
    let valid_ids: HashSet<&str> = all_fixtures
        .iter()
        .filter(|f| !f.id.is_empty())
        .map(|f| f.id.as_str())
        .collect();
    let clip_order: Vec<String> = unique_nonempty_ids(&clip.sequential.base_order_fixture_ids)
        .into_iter()
        .filter(|fid| valid_ids.contains(fid.as_str()))
        .collect();
    if !clip_order.is_empty() {
        return clip_order;
    }
    if all_fixtures.is_empty() {
        return Vec::new();
    }
    let used_ids = compute_used_fixture_ids_for_order(
        frame_universes,
        all_fixtures,
        profiles_by_id,
        universe_masks,
    );
    if used_ids.is_empty() {
        return Vec::new();
    }
    let mut group_order = Vec::new();
    let mut group_seen = HashSet::new();
    for g in fixture_groups {
        let src = if !g.base_order_fixture_ids.is_empty() {
            &g.base_order_fixture_ids
        } else {
            &g.fixture_ids
        };
        for fid in src {
            if used_ids.contains(fid) && group_seen.insert(fid.as_str()) {
                group_order.push(fid.clone());
            }
        }
    }
    if !group_order.is_empty() {
        return group_order;
    }
    let mut sorted_fxs: Vec<&FixtureInstanceDoc> = all_fixtures
        .iter()
        .copied()
        .filter(|f| used_ids.contains(&f.id))
        .collect();
    sorted_fxs.sort_by(|a, b| {
        natural_number(&a.name)
            .cmp(&natural_number(&b.name))
            .then_with(|| natural_number(&a.id).cmp(&natural_number(&b.id)))
            .then_with(|| a.universe.cmp(&b.universe))
            .then_with(|| a.start_channel.cmp(&b.start_channel))
            .then_with(|| a.id.cmp(&b.id))
    });
    let mut out = Vec::with_capacity(sorted_fxs.len());
    let mut seen = HashSet::new();
    for fx in sorted_fxs {
        if !fx.id.is_empty() && seen.insert(fx.id.as_str()) {
            out.push(fx.id.clone());
        }
    }
    out
}

fn compute_clip_global_fixture_order(
    clip: &ClipDoc,
    frame_universes: &HashSet<u16>,
    fixtures: &[FixtureInstanceDoc],
    fixture_groups: &[FixtureGroupDoc],
    profiles_by_id: &HashMap<String, &FixtureProfileDoc>,
    base_active_by_uni: &HashMap<u16, [bool; DMX_CHANNELS]>,
    universe_masks: &HashMap<u16, [bool; DMX_CHANNELS]>,
) -> Vec<String> {
    let filtered_fxs: Vec<&FixtureInstanceDoc> = fixtures
        .iter()
        .filter(|fx| frame_universes.is_empty() || frame_universes.contains(&fx.universe))
        .collect();
    let fx_by_id: HashMap<&str, &FixtureInstanceDoc> = filtered_fxs
        .iter()
        .filter(|f| !f.id.is_empty())
        .map(|&f| (f.id.as_str(), f))
        .collect();
    let raw_base_order = compute_clip_base_order_fixture_ids(
        clip,
        frame_universes,
        &filtered_fxs,
        fixture_groups,
        profiles_by_id,
        universe_masks,
    );
    if !raw_base_order.is_empty() {
        let mut ordered = Vec::with_capacity(raw_base_order.len());
        let mut seen = HashSet::new();
        for fid in raw_base_order {
            if fx_by_id.contains_key(fid.as_str()) && seen.insert(fid.clone()) {
                ordered.push(fid);
            }
        }
        return ordered;
    }

    // Fallback: fixtures touching base_active (else all filtered_fxs), sorted by natural key.
    let mut by_uni: HashMap<u16, Vec<&FixtureInstanceDoc>> = HashMap::new();
    for &fx in &filtered_fxs {
        by_uni.entry(fx.universe).or_default().push(fx);
    }
    for list in by_uni.values_mut() {
        list.sort_by_key(|f| f.start_channel);
    }
    let mut clip_fxs: Vec<&FixtureInstanceDoc> = Vec::new();
    for &fx in &filtered_fxs {
        let Some(active) = base_active_by_uni.get(&fx.universe) else {
            continue;
        };
        let u_list = &by_uni[&fx.universe];
        let idx = u_list.iter().position(|&f| std::ptr::eq(f, fx));
        let (s, e) = fixture_channel_span(fx, profiles_by_id, Some(u_list), idx);
        if s < e && e <= DMX_CHANNELS && active[s..e].iter().any(|&v| v) {
            clip_fxs.push(fx);
        }
    }
    if clip_fxs.is_empty() {
        clip_fxs = filtered_fxs;
    }
    clip_fxs.sort_by(|a, b| {
        natural_number(&a.name)
            .cmp(&natural_number(&b.name))
            .then_with(|| natural_number(&a.id).cmp(&natural_number(&b.id)))
            .then_with(|| a.universe.cmp(&b.universe))
            .then_with(|| a.start_channel.cmp(&b.start_channel))
    });
    let mut ordered = Vec::with_capacity(clip_fxs.len());
    let mut seen = HashSet::new();
    for fx in clip_fxs {
        if !fx.id.is_empty() && seen.insert(fx.id.as_str()) {
            ordered.push(fx.id.clone());
        }
    }
    ordered
}

fn compute_light_tracking_target_mask(
    clip: &ClipDoc,
    universe_frames: &HashMap<u16, CompiledUniverseFrames>,
    fixtures: &[FixtureInstanceDoc],
    profiles_by_id: &HashMap<String, &FixtureProfileDoc>,
) -> HashMap<u16, [bool; DMX_CHANNELS]> {
    let mut out: HashMap<u16, [bool; DMX_CHANNELS]> = HashMap::new();
    if !clip.light_tracking.enabled {
        return out;
    }
    let source = if clip
        .light_tracking
        .source
        .trim()
        .eq_ignore_ascii_case("valve")
    {
        "valve"
    } else {
        "pump"
    };

    // Build owned_masks matching `clip_light_tracking_scope.py::_owned_masks`:
    // explicit active_channels_by_universe[u] (even if empty), else any frame > 0 (no base_order/512 fallback).
    let mut domains: BTreeSet<u16> = BTreeSet::new();
    for &u in universe_frames.keys() {
        domains.insert(u);
    }
    for &u in clip.active_channels_by_universe.keys() {
        domains.insert(u);
    }
    let mut owned_by_uni: HashMap<u16, [bool; DMX_CHANNELS]> = HashMap::new();
    for &u in &domains {
        let mut mask = [false; DMX_CHANNELS];
        if let Some(explicit) = clip.active_channels_by_universe.get(&u) {
            for &ch1 in explicit {
                if (1..=512).contains(&ch1) {
                    mask[usize::from(ch1 - 1)] = true;
                }
            }
        } else if let Some(uf) = universe_frames.get(&u) {
            for fr in &uf.frames {
                for ch in 0..DMX_CHANNELS {
                    if fr[ch] > 0 {
                        mask[ch] = true;
                    }
                }
            }
        }
        if mask.iter().any(|&v| v) {
            owned_by_uni.insert(u, mask);
        }
    }

    for fx in fixtures {
        let Some(owned) = owned_by_uni.get(&fx.universe) else {
            continue;
        };
        if fx.start_channel == 0 {
            continue;
        }
        let Some(prof) = profiles_by_id.get(&fx.def_id) else {
            continue;
        };
        let start = usize::from(fx.start_channel - 1);
        let mut is_owned = false;
        let mut has_source = false;
        let mut lights = Vec::new();
        for (off, ch) in prof.channels.iter().enumerate() {
            let idx = start + off;
            if idx >= DMX_CHANNELS {
                break;
            }
            if owned[idx] {
                is_owned = true;
            }
            let norm = ch.trim().to_ascii_lowercase();
            if norm == source {
                has_source = true;
            } else if matches!(
                norm.as_str(),
                "r" | "red" | "g" | "green" | "b" | "blue" | "w" | "white"
            ) {
                lights.push(idx);
            }
        }
        if is_owned && has_source && !lights.is_empty() {
            let entry = out.entry(fx.universe).or_insert([false; DMX_CHANNELS]);
            for idx in lights {
                entry[idx] = true;
            }
        }
    }
    out
}

#[allow(clippy::too_many_arguments)]
fn compile_clip(
    clip: &ClipDoc,
    track: &TrackDoc,
    track_order: usize,
    folder_chain: Vec<String>,
    track_move_in_dry: bool,
    track_move_in_dry_lead_sec: f64,
    fixtures: &[FixtureInstanceDoc],
    fixture_groups: &[FixtureGroupDoc],
    profiles_by_id: &HashMap<String, &FixtureProfileDoc>,
    spatial: &TopViewSpatialData,
    expanded_motor_masks_by_uni: &HashMap<u16, [bool; DMX_CHANNELS]>,
) -> Result<CompiledClip, TimelineError> {
    // Exact legacy `_target_universes_for_clip` (`playback_engine.py:2183-2196`):
    // explicit `clip_universes` takes strict precedence over frame/track universes.
    let mut uni_set = BTreeSet::new();
    for &u in &clip.clip_universes {
        if u > 0 {
            uni_set.insert(u);
        }
    }
    let mut frame_universes: HashSet<u16> = HashSet::new();
    for f in &clip.frames {
        if f.universe > 0 {
            frame_universes.insert(f.universe);
        }
    }
    if uni_set.is_empty() {
        for &u in &frame_universes {
            uni_set.insert(u);
        }
    }
    if uni_set.is_empty() {
        for &u in &track.universes {
            if u > 0 {
                uni_set.insert(u);
            }
        }
    }
    if uni_set.is_empty() {
        for &u in clip.active_channels_by_universe.keys() {
            if u > 0 {
                uni_set.insert(u);
            }
        }
    }
    if uni_set.is_empty() {
        uni_set.insert(1);
    }
    let mut compile_uni_set = uni_set.clone();
    for &u in &frame_universes {
        compile_uni_set.insert(u);
    }

    let fx_by_id: HashMap<&str, &FixtureInstanceDoc> = fixtures
        .iter()
        .filter(|f| !f.id.is_empty())
        .map(|f| (f.id.as_str(), f))
        .collect();

    let mut raw_by_uni: HashMap<u16, Vec<(f64, [u8; DMX_CHANNELS])>> = HashMap::new();
    let mut recorded_span = 0.0f64;
    for f in &clip.frames {
        let ts = if f.timestamp.is_finite() {
            f.timestamp.max(0.0)
        } else {
            0.0
        };
        recorded_span = recorded_span.max(ts);
        let mut arr = [0u8; DMX_CHANNELS];
        let copy_n = f.data.len().min(DMX_CHANNELS);
        arr[..copy_n].copy_from_slice(&f.data[..copy_n]);
        raw_by_uni.entry(f.universe).or_default().push((ts, arr));
    }

    let mut universe_frames = HashMap::new();
    let mut universe_masks = HashMap::new();
    let mut base_active_by_uni = HashMap::new();
    let mut rule_active_by_uni = HashMap::new();
    let mut base_order_mask_by_uni = HashMap::new();

    for &uni in &compile_uni_set {
        let mut rows = raw_by_uni.remove(&uni).unwrap_or_default();
        let base_order_mask = compute_base_order_channel_mask(clip, uni, &fx_by_id, profiles_by_id);
        if let Some(bom) = base_order_mask {
            base_order_mask_by_uni.insert(uni, bom);
        }

        // Exact legacy `playback_engine.py::_clip_channel_active_mask` (6220-6285).
        let mut base_mask = [false; DMX_CHANNELS];
        let mut used_explicit = false;
        if let Some(explicit) = clip.active_channels_by_universe.get(&uni)
            && !explicit.is_empty()
        {
            for &ch1 in explicit {
                if (1..=512).contains(&ch1) {
                    base_mask[usize::from(ch1 - 1)] = true;
                }
            }
            used_explicit = base_mask.iter().any(|&v| v);
        }
        if !used_explicit {
            let mut prev: Option<&[u8; DMX_CHANNELS]> = None;
            for (_, arr) in &rows {
                if let Some(p) = prev {
                    for ch in 0..DMX_CHANNELS {
                        if arr[ch] != p[ch] {
                            base_mask[ch] = true;
                        }
                    }
                } else {
                    for ch in 0..DMX_CHANNELS {
                        if arr[ch] > 0 {
                            base_mask[ch] = true;
                        }
                    }
                }
                prev = Some(arr);
            }
            if let Some(bom) = base_order_mask {
                for ch in 0..DMX_CHANNELS {
                    base_mask[ch] &= bom[ch];
                }
            }
            if !base_mask.iter().any(|&v| v) {
                if let Some(bom) = base_order_mask
                    && bom.iter().any(|&v| v)
                {
                    base_mask = bom;
                } else if clip.effect.effect_program_v3.is_some()
                    || !clip.post.post_process_programs.is_empty()
                {
                    for fx in fixtures {
                        if fx.universe == uni && fx.start_channel >= 1 {
                            let (s, e) = fixture_channel_span(fx, profiles_by_id, None, None);
                            if s < e && e <= DMX_CHANNELS {
                                base_mask[s..e].fill(true);
                            }
                        }
                    }
                    if !base_mask.iter().any(|&v| v) {
                        base_mask = [true; DMX_CHANNELS];
                    }
                } else {
                    base_mask = [true; DMX_CHANNELS];
                }
            }
        }

        // Track filter rule for universe (expanded with 16-bit motor pairs matching `playback_engine.py:6412`).
        let rule = track
            .universe_filters
            .get(&uni)
            .unwrap_or(&track.filter_rule);
        let mut eff_mask = base_mask;
        if !rule.channels.is_empty() {
            let mut tr_mask = [false; DMX_CHANNELS];
            for &ch1 in &rule.channels {
                if (1..=512).contains(&ch1) {
                    tr_mask[usize::from(ch1 - 1)] = true;
                }
            }
            if tr_mask.iter().any(|&v| v) {
                let expanded_tr =
                    expand_motor_pair_mask_for_universe(uni, &tr_mask, fixtures, profiles_by_id);
                rule_active_by_uni.insert(uni, expanded_tr);
                for ch in 0..DMX_CHANNELS {
                    eff_mask[ch] &= expanded_tr[ch];
                }
            }
        }

        rows.sort_by(|a, b| a.0.total_cmp(&b.0));

        let n = rows.len();
        let mut timestamps: Vec<f64> = Vec::with_capacity(n);
        let mut frames: Vec<[u8; DMX_CHANNELS]> = Vec::with_capacity(n);
        let mut last_change_time: Vec<[f32; DMX_CHANNELS]> = Vec::with_capacity(n);
        let mut min_buf = [255u8; DMX_CHANNELS];
        let mut max_buf = [0u8; DMX_CHANNELS];
        let mut cur_last_ts = [0.0f32; DMX_CHANNELS];

        for (i, (ts, arr)) in rows.into_iter().enumerate() {
            timestamps.push(ts);
            let ts_f32 = ts as f32;
            for ch in 0..DMX_CHANNELS {
                if arr[ch] < min_buf[ch] {
                    min_buf[ch] = arr[ch];
                }
                if arr[ch] > max_buf[ch] {
                    max_buf[ch] = arr[ch];
                }
                if i == 0 {
                    if base_mask[ch] {
                        cur_last_ts[ch] = ts_f32;
                    }
                } else if base_mask[ch] && arr[ch] != frames[i - 1][ch] {
                    cur_last_ts[ch] = ts_f32;
                }
            }
            frames.push(arr);
            last_change_time.push(cur_last_ts);
        }

        let mut anchor = [0.0f32; DMX_CHANNELS];
        if n > 0 {
            for ch in 0..DMX_CHANNELS {
                if base_mask[ch] {
                    anchor[ch] = 0.5 * (f32::from(max_buf[ch]) + f32::from(min_buf[ch]));
                }
            }
        }

        base_active_by_uni.insert(uni, base_mask);
        universe_masks.insert(uni, eff_mask);
        universe_frames.insert(
            uni,
            CompiledUniverseFrames {
                timestamps,
                frames,
                last_change_time,
                anchor,
            },
        );
    }

    let light_mask_by_uni =
        compute_light_tracking_target_mask(clip, &universe_frames, fixtures, profiles_by_id);

    let group_plan = build_group_timing_plan(clip);
    let delay_lut = clip
        .sequential
        .seq_delay_curve
        .as_ref()
        .map(|c| c.to_unit_lut_256());

    let dirs = resolve_clip_directions(clip);
    let all_fx_refs: Vec<&FixtureInstanceDoc> = fixtures.iter().collect();
    let raw_base_order_all = compute_clip_base_order_fixture_ids(
        clip,
        &frame_universes,
        &all_fx_refs,
        fixture_groups,
        profiles_by_id,
        &universe_masks,
    );
    let global_ordered_ids = compute_clip_global_fixture_order(
        clip,
        &frame_universes,
        fixtures,
        fixture_groups,
        profiles_by_id,
        &base_active_by_uni,
        &universe_masks,
    );
    let base_rank_all: HashMap<&str, usize> = raw_base_order_all
        .iter()
        .enumerate()
        .map(|(i, fid)| (fid.as_str(), i))
        .collect();
    let global_positions = spatial.fixture_positions_for_ids(&global_ordered_ids, Some(clip), true);

    let mut in_assign_by_uni = HashMap::new();
    let mut out_assign_by_uni = HashMap::new();
    let mut sorted_fids_by_uni: HashMap<u16, Vec<String>> = HashMap::new();
    let mut spans_tuple_by_uni: HashMap<u16, Vec<(usize, usize)>> = HashMap::new();

    for &uni in &uni_set {
        // Exact `_clip_ordered_fixtures_for_fade` (`playback_engine.py:6939-7015`).
        let mut u_fxs: Vec<&FixtureInstanceDoc> = fixtures
            .iter()
            .filter(|f| f.universe == uni && f.start_channel >= 1)
            .collect();
        u_fxs.sort_by(|a, b| {
            let ra = base_rank_all
                .get(a.id.as_str())
                .copied()
                .unwrap_or(usize::MAX);
            let rb = base_rank_all
                .get(b.id.as_str())
                .copied()
                .unwrap_or(usize::MAX);
            ra.cmp(&rb)
                .then_with(|| a.start_channel.cmp(&b.start_channel))
        });

        let selected_fxs: Vec<&FixtureInstanceDoc> = if !base_rank_all.is_empty() {
            u_fxs
                .into_iter()
                .filter(|f| base_rank_all.contains_key(f.id.as_str()))
                .collect()
        } else {
            let use_mask = universe_masks
                .get(&uni)
                .copied()
                .unwrap_or([false; DMX_CHANNELS]);
            let any_on = use_mask.iter().any(|&v| v);
            let all_on = use_mask.iter().all(|&v| v);
            if !any_on || all_on {
                u_fxs
            } else {
                let mut filtered = Vec::new();
                for (i, &fx) in u_fxs.iter().enumerate() {
                    let (s, e) = fixture_channel_span(fx, profiles_by_id, Some(&u_fxs), Some(i));
                    if s < e && e <= DMX_CHANNELS && use_mask[s..e].iter().any(|&v| v) {
                        filtered.push(fx);
                    }
                }
                if filtered.is_empty() { u_fxs } else { filtered }
            }
        };

        let mut spans: Vec<CompiledFixtureSpan> = Vec::with_capacity(selected_fxs.len());
        let mut local_fids: Vec<String> = Vec::with_capacity(selected_fxs.len());
        let mut raw_spans: Vec<(usize, usize)> = Vec::with_capacity(selected_fxs.len());
        for (i, &fx) in selected_fxs.iter().enumerate() {
            let (s, e) = fixture_channel_span(fx, profiles_by_id, Some(&selected_fxs), Some(i));
            let pos = global_positions
                .get(&fx.id)
                .copied()
                .unwrap_or([fx.pos_x, fx.pos_y]);
            let channels = profiles_by_id
                .get(&fx.def_id)
                .map(|p| p.channels.clone())
                .unwrap_or_default();
            spans.push(CompiledFixtureSpan {
                start_ch0: s,
                end_ch0: e,
                pos,
                channels,
            });
            local_fids.push(fx.id.clone());
            raw_spans.push((s, e));
        }

        let in_assign = if !local_fids.is_empty() && !global_ordered_ids.is_empty() {
            spatial.assign_fixture_groups_spatial(
                clip,
                &local_fids,
                &global_ordered_ids,
                &dirs.fade_in,
                group_plan.groups,
                &raw_base_order_all,
            )
        } else {
            assign_element_groups(clip, &dirs.fade_in, spans.len(), None)
        };
        let out_assign = if !local_fids.is_empty() && !global_ordered_ids.is_empty() {
            spatial.assign_fixture_groups_spatial(
                clip,
                &local_fids,
                &global_ordered_ids,
                &dirs.fade_out,
                group_plan.groups,
                &raw_base_order_all,
            )
        } else {
            assign_element_groups(clip, &dirs.fade_out, spans.len(), None)
        };

        sorted_fids_by_uni.insert(uni, local_fids);
        spans_tuple_by_uni.insert(uni, raw_spans);
        in_assign_by_uni.insert(uni, (spans.clone(), in_assign));
        out_assign_by_uni.insert(uni, (spans, out_assign));
    }

    // Per-universe source classification (`_sequential_source_is_cyclic`, `_is_global_transition`, `_time_variation`).
    let mut source_is_cyclic_by_uni: HashMap<u16, bool> = HashMap::new();
    for (&uni, uf) in &universe_frames {
        source_is_cyclic_by_uni.insert(uni, compute_source_is_cyclic(uf));
    }
    let primary_uni = clip
        .clip_universes
        .first()
        .copied()
        .or_else(|| uni_set.iter().next().copied())
        .unwrap_or(1);
    let source_is_cyclic = source_is_cyclic_by_uni
        .get(&primary_uni)
        .copied()
        .unwrap_or(false);

    // Precompile sequential remapping / parallel motor transition phase copy maps
    // matching `playback_engine.py::_clip_sequential_remapped_source_frame` (3764-4229).
    let mut seq_remap_by_uni: HashMap<u16, CompiledSeqRemap> = HashMap::new();
    let motor_force_on = clip_motor_force_enabled(clip);
    let motor_phase_enabled = clip.post.motor_transition_phase_enabled || motor_force_on;
    let motor_phase_amount = clip_motor_phase_amount(clip);
    let dur_clip = clip.timing.duration.max(0.0);
    let is_seq_remap_eligible = group_plan.sequential_enabled && dirs.fade_in != "none";
    let is_parallel_motor_eligible = !group_plan.sequential_enabled
        && motor_phase_enabled
        && motor_phase_amount > 1.0e-6
        && dirs.fade_in != "none"
        && dur_clip > 1.0e-4;

    if is_seq_remap_eligible || is_parallel_motor_eligible {
        let parallel_motor_phase = is_parallel_motor_eligible;
        let motor_phase_only = parallel_motor_phase;
        let remap_single = if parallel_motor_phase {
            dur_clip
        } else {
            group_plan.single
        };
        let remap_step = if parallel_motor_phase {
            0.0
        } else {
            group_plan.step.unwrap_or(group_plan.single)
        };
        let remap_pauses = if parallel_motor_phase {
            Vec::new()
        } else {
            group_plan.pauses.clone()
        };
        let remap_batch_count = if parallel_motor_phase {
            1
        } else {
            group_plan.batch_count.max(1)
        };

        let valid_remap_fxs: Vec<&FixtureInstanceDoc> = fixtures
            .iter()
            .filter(|f| frame_universes.is_empty() || frame_universes.contains(&f.universe))
            .collect();
        let valid_remap_ids: HashSet<&str> = valid_remap_fxs
            .iter()
            .filter(|f| !f.id.is_empty())
            .map(|f| f.id.as_str())
            .collect();
        let ordered_remap_ids: Vec<String> = global_ordered_ids
            .iter()
            .filter(|fid| valid_remap_ids.contains(fid.as_str()))
            .cloned()
            .collect();

        if !ordered_remap_ids.is_empty() {
            let (source_order, source_order_by_id) = spatial.compute_sequential_source_order(
                clip,
                &ordered_remap_ids,
                &dirs.fade_in,
                &valid_remap_ids,
                &raw_base_order_all,
            );
            if !source_order.is_empty() {
                // Build span_by_id and source_universe_by_id across all valid_remap_fxs.
                let mut by_u: HashMap<u16, Vec<&FixtureInstanceDoc>> = HashMap::new();
                for &fx in &valid_remap_fxs {
                    by_u.entry(fx.universe).or_default().push(fx);
                }
                let mut span_by_id: HashMap<&str, (usize, usize)> = HashMap::new();
                let mut src_uni_by_id: HashMap<&str, u16> = HashMap::new();
                for (u, mut list) in by_u {
                    list.sort_by_key(|f| f.start_channel);
                    for (idx, &fx) in list.iter().enumerate() {
                        if !fx.id.is_empty() {
                            span_by_id.insert(
                                fx.id.as_str(),
                                fixture_channel_span(fx, profiles_by_id, Some(&list), Some(idx)),
                            );
                            src_uni_by_id.insert(fx.id.as_str(), u);
                        }
                    }
                }

                let split_motor_rows = dirs.fade_in != "none";
                let empty_mask = [false; DMX_CHANNELS];

                for &uni in &uni_set {
                    if !frame_universes.is_empty() && !frame_universes.contains(&uni) {
                        continue;
                    }
                    let Some(uf) = universe_frames.get(&uni) else {
                        continue;
                    };
                    let Some(local_fids) = sorted_fids_by_uni.get(&uni) else {
                        continue;
                    };
                    let Some(target_spans) = spans_tuple_by_uni.get(&uni) else {
                        continue;
                    };
                    if local_fids.is_empty() {
                        continue;
                    }
                    let has_spatial = compute_source_has_spatial_variation(uf, target_spans);
                    let is_glob_trans = compute_source_is_global_transition(uf);
                    let has_time_var = compute_source_has_time_variation(uf);
                    if !has_spatial || is_glob_trans || !has_time_var {
                        continue;
                    }
                    let Some((_, in_assign)) = in_assign_by_uni.get(&uni) else {
                        continue;
                    };
                    let tgt_motor_mask =
                        expanded_motor_masks_by_uni.get(&uni).unwrap_or(&empty_mask);

                    let mut copy_rows: Vec<SeqRemapRow> = Vec::new();
                    for (idx, (target_id, &(target_start, target_end))) in
                        local_fids.iter().zip(target_spans.iter()).enumerate()
                    {
                        if !(target_start < target_end && target_end <= DMX_CHANNELS) {
                            continue;
                        }
                        let rel_pos = f64::from(in_assign.group_pos[idx]).clamp(0.0, 1.0);
                        let local_src_order = source_order_by_id
                            .get(target_id)
                            .filter(|v| !v.is_empty())
                            .unwrap_or(&source_order);
                        if local_src_order.is_empty() {
                            continue;
                        }
                        let max_src_rank = local_src_order.len().saturating_sub(1);
                        let src_rank = ((rel_pos * (max_src_rank as f64)).round_ties_even()
                            as isize)
                            .clamp(0, max_src_rank as isize)
                            as usize;
                        let src_id = local_src_order[src_rank].as_str();
                        let Some(&(source_start, source_end)) = span_by_id.get(src_id) else {
                            continue;
                        };
                        if !(source_start < source_end && source_end <= DMX_CHANNELS) {
                            continue;
                        }
                        let count = (target_end - target_start).min(source_end - source_start);
                        if count == 0 {
                            continue;
                        }
                        let sample_uni = src_uni_by_id.get(src_id).copied().unwrap_or(uni);
                        let tgt_group = in_assign.group_idx[idx];
                        let raw_rel_pos = f64::from(in_assign.group_pos[idx]);

                        if motor_phase_enabled || split_motor_rows {
                            let src_motor_mask = expanded_motor_masks_by_uni
                                .get(&sample_uni)
                                .unwrap_or(&empty_mask);
                            let mut any_motor = false;
                            let mut motor_valid = Vec::with_capacity(count);
                            for off in 0..count {
                                let is_m = tgt_motor_mask[target_start + off]
                                    && src_motor_mask[source_start + off];
                                any_motor |= is_m;
                                motor_valid.push(is_m);
                            }
                            if !any_motor {
                                if !motor_phase_only {
                                    copy_rows.push(SeqRemapRow {
                                        target_start,
                                        source_start,
                                        count,
                                        sample_universe: sample_uni,
                                        target_group: tgt_group,
                                        rel_pos: raw_rel_pos,
                                        phase_source: false,
                                    });
                                }
                            } else {
                                if !motor_phase_only {
                                    emit_remap_runs(
                                        &mut copy_rows,
                                        &motor_valid,
                                        false,
                                        target_start,
                                        source_start,
                                        sample_uni,
                                        tgt_group,
                                        raw_rel_pos,
                                    );
                                }
                                emit_remap_runs(
                                    &mut copy_rows,
                                    &motor_valid,
                                    true,
                                    target_start,
                                    source_start,
                                    sample_uni,
                                    tgt_group,
                                    raw_rel_pos,
                                );
                            }
                        } else {
                            copy_rows.push(SeqRemapRow {
                                target_start,
                                source_start,
                                count,
                                sample_universe: sample_uni,
                                target_group: tgt_group,
                                rel_pos: raw_rel_pos,
                                phase_source: false,
                            });
                        }
                    }

                    if !copy_rows.is_empty() {
                        seq_remap_by_uni.insert(
                            uni,
                            CompiledSeqRemap {
                                rows: copy_rows,
                                remapped_source: has_spatial && !motor_phase_only,
                                seed_fallback: motor_phase_enabled
                                    && (!has_spatial || motor_phase_only),
                                parallel_motor_phase,
                                single: remap_single,
                                step: remap_step,
                                pauses: remap_pauses.clone(),
                                batch_count: remap_batch_count,
                                motor_phase_enabled,
                                motor_phase_amount,
                            },
                        );
                    }
                }
            }
        }
    }

    let effect_v3 = if let Some(ref val) = clip.effect.effect_program_v3 {
        let raw = serde_json::to_vec(val).map_err(|e| {
            TimelineError::InvalidDocument(format!("effect_program_v3 serialize: {e}"))
        })?;
        Some(CompiledEffectV3::compile(&raw)?)
    } else {
        None
    };

    let mut post_programs = Vec::with_capacity(clip.post.post_process_programs.len());
    for raw_val in &clip.post.post_process_programs {
        let raw = serde_json::to_vec(raw_val)
            .map_err(|e| TimelineError::InvalidDocument(format!("post_program serialize: {e}")))?;
        post_programs.push(CompiledClipPost::compile(&raw)?);
    }

    Ok(CompiledClip {
        clip: clip.clone(),
        track_order,
        folder_chain,
        track_move_in_dry,
        track_move_in_dry_lead_sec,
        target_universes: uni_set.into_iter().collect(),
        universe_frames,
        universe_masks,
        base_active_by_uni,
        rule_active_by_uni,
        base_order_mask_by_uni,
        light_mask_by_uni,
        fade_in_anchor_by_uni: HashMap::new(),
        group_plan,
        delay_lut,
        in_assign_by_uni,
        out_assign_by_uni,
        seq_remap_by_uni,
        effect_v3,
        post_programs,
        recorded_span,
        source_is_cyclic,
        source_is_cyclic_by_uni,
    })
}

#[allow(clippy::too_many_arguments)]
fn emit_remap_runs(
    copy_rows: &mut Vec<SeqRemapRow>,
    motor_valid: &[bool],
    phase_value: bool,
    target_start: usize,
    source_start: usize,
    sample_universe: u16,
    target_group: usize,
    rel_pos: f64,
) {
    let mut run_start: Option<usize> = None;
    for (off, &is_m) in motor_valid.iter().enumerate() {
        let keep = if phase_value { is_m } else { !is_m };
        if keep && run_start.is_none() {
            run_start = Some(off);
        } else if !keep && let Some(rs) = run_start {
            let run_len = off - rs;
            if run_len > 0 {
                copy_rows.push(SeqRemapRow {
                    target_start: target_start + rs,
                    source_start: source_start + rs,
                    count: run_len,
                    sample_universe,
                    target_group,
                    rel_pos,
                    phase_source: phase_value,
                });
            }
            run_start = None;
        }
    }
    if let Some(rs) = run_start {
        let run_len = motor_valid.len() - rs;
        if run_len > 0 {
            copy_rows.push(SeqRemapRow {
                target_start: target_start + rs,
                source_start: source_start + rs,
                count: run_len,
                sample_universe,
                target_group,
                rel_pos,
                phase_source: phase_value,
            });
        }
    }
}

fn seq_sampled_indices(n: usize, max_samples: usize) -> Vec<usize> {
    if n < 2 {
        return Vec::new();
    }
    let step = (n / max_samples.max(2)).max(1);
    let mut idxs: Vec<usize> = (0..n).step_by(step).collect();
    if idxs.last().copied() != Some(n - 1) {
        idxs.push(n - 1);
    }
    idxs
}

/// Exact parity with `playback_engine.py::_movement_oscillation` (10660-10674).
fn movement_oscillation(uf: &CompiledUniverseFrames, sample_indices: &[usize]) -> f64 {
    if sample_indices.len() < 2 {
        return 0.0;
    }
    let mut counts: Vec<usize> = Vec::new();
    for ch in 0..DMX_CHANNELS {
        let mut lo = 255u8;
        let mut hi = 0u8;
        for &fi in sample_indices {
            let v = uf.frames[fi][ch];
            if v < lo {
                lo = v;
            }
            if v > hi {
                hi = v;
            }
        }
        if hi == lo {
            continue;
        }
        let mid = (i32::from(hi) + i32::from(lo)) / 2;
        let mut prev_above = i32::from(uf.frames[sample_indices[0]][ch]) > mid;
        let mut crossings = 0usize;
        for &fi in &sample_indices[1..] {
            let above = i32::from(uf.frames[fi][ch]) > mid;
            if above != prev_above {
                crossings += 1;
                prev_above = above;
            }
        }
        counts.push(crossings);
        if counts.len() >= 48 {
            break;
        }
    }
    if counts.is_empty() {
        0.0
    } else {
        (counts.iter().sum::<usize>() as f64) / (counts.len() as f64)
    }
}

/// Exact parity with `playback_engine.py::_movement_span_fraction` (10618-10634).
fn movement_span_fraction(uf: &CompiledUniverseFrames, sample_indices: &[usize]) -> f64 {
    if sample_indices.len() < 2 {
        return 0.0;
    }
    let t_first = uf.timestamps[sample_indices[0]];
    let t_last = uf.timestamps[sample_indices[sample_indices.len() - 1]];
    let total = t_last - t_first;
    if total <= 1.0e-6 {
        return 0.0;
    }
    let mut widest = 0.0f64;
    for ch in 0..DMX_CHANNELS {
        let mut lo = 255u8;
        let mut hi = 0u8;
        for &fi in sample_indices {
            let v = uf.frames[fi][ch];
            if v < lo {
                lo = v;
            }
            if v > hi {
                hi = v;
            }
        }
        if hi == lo {
            continue;
        }
        let mut first_d: Option<usize> = None;
        let mut last_d: Option<usize> = None;
        for i in 0..(sample_indices.len() - 1) {
            if uf.frames[sample_indices[i + 1]][ch] != uf.frames[sample_indices[i]][ch] {
                if first_d.is_none() {
                    first_d = Some(i);
                }
                last_d = Some(i);
            }
        }
        if let (Some(fd), Some(ld)) = (first_d, last_d) {
            let span = uf.timestamps[sample_indices[ld + 1]] - uf.timestamps[sample_indices[fd]];
            if span > widest {
                widest = span;
            }
        }
    }
    widest / total
}

/// Detect reciprocating cyclic source content (`playback_engine.py::_sequential_source_is_cyclic`).
fn compute_source_is_cyclic(uf: &CompiledUniverseFrames) -> bool {
    let idxs = seq_sampled_indices(uf.frames.len(), 64);
    if idxs.len() < 2 {
        return false;
    }
    movement_oscillation(uf, &idxs) > 2.5
}

/// Detect single global transition (`playback_engine.py::_sequential_source_is_global_transition`).
fn compute_source_is_global_transition(uf: &CompiledUniverseFrames) -> bool {
    let idxs = seq_sampled_indices(uf.frames.len(), 64);
    if idxs.len() < 2 {
        return false;
    }
    movement_span_fraction(uf, &idxs) >= 0.8 && movement_oscillation(uf, &idxs) <= 2.5
}

/// Detect any time variation (`playback_engine.py::_sequential_source_time_variation`).
fn compute_source_has_time_variation(uf: &CompiledUniverseFrames) -> bool {
    let idxs = seq_sampled_indices(uf.frames.len(), 64);
    if idxs.len() < 2 {
        return false;
    }
    for ch in 0..DMX_CHANNELS {
        let first = uf.frames[idxs[0]][ch];
        if idxs[1..].iter().any(|&fi| uf.frames[fi][ch] != first) {
            return true;
        }
    }
    false
}

/// Detect spatial mean variation across fixture spans (`playback_engine.py::_clip_source_has_spatial_variation`).
fn compute_source_has_spatial_variation(
    uf: &CompiledUniverseFrames,
    spans: &[(usize, usize)],
) -> bool {
    let valid_spans: Vec<(usize, usize)> = spans
        .iter()
        .copied()
        .filter(|&(s, e)| s < e && e <= DMX_CHANNELS)
        .collect();
    if valid_spans.len() < 2 || uf.frames.len() <= 1 {
        return false;
    }
    let idxs = seq_sampled_indices(uf.frames.len(), 24);
    for fi in idxs {
        let raw = &uf.frames[fi];
        let mut min_v = f64::INFINITY;
        let mut max_v = f64::NEG_INFINITY;
        for &(s, e) in &valid_spans {
            let sum: u64 = raw[s..e].iter().map(|&b| u64::from(b)).sum();
            let mean = (sum as f64) / ((e - s).max(1) as f64);
            if mean < min_v {
                min_v = mean;
            }
            if mean > max_v {
                max_v = mean;
            }
        }
        if min_v != max_v {
            return true;
        }
    }
    false
}

fn sequential_has_wing(clip: &ClipDoc) -> bool {
    if clip.sequential.seq_delay_in > 1.0e-4 {
        return true;
    }
    let dir_raw = clip.fade.fade_in_direction.trim().to_ascii_lowercase();
    if dir_raw.is_empty() || dir_raw == "none" {
        return false;
    }
    clip.fade.fade_in > 1.0e-4
}

fn recorded_last_ts(cc: &CompiledClip) -> Option<f64> {
    let mut first_ts = f64::INFINITY;
    let mut last_ts = f64::NEG_INFINITY;
    let mut count = 0usize;
    for uf in cc.universe_frames.values() {
        if let (Some(&f), Some(&l)) = (uf.timestamps.first(), uf.timestamps.last()) {
            first_ts = first_ts.min(f);
            last_ts = last_ts.max(l);
            count += uf.timestamps.len();
        }
    }
    if count > 1 && last_ts - first_ts > 1.0e-6 {
        Some(last_ts)
    } else {
        None
    }
}

/// Map `local_t` to `source_t` for sequential-mode clips (`playback_engine.py::_clip_sequential_source_time`).
fn compute_sequential_source_time(cc: &CompiledClip, local_t: f64, source_duration: f64) -> f64 {
    let rate = cc.clip.timing.playback_rate.max(0.001);
    if !cc.group_plan.sequential_enabled {
        return (local_t * rate).max(0.0);
    }
    let plan = &cc.group_plan;
    let span = plan.total_span;
    let wing = sequential_has_wing(&cc.clip);
    let raw_cap = (source_duration - 1.0e-4).max(0.0);
    let motor_no_delay =
        !cc.clip.post.motor_transition_phase_enabled && !clip_motor_force_enabled(&cc.clip);
    if wing && motor_no_delay && cc.source_is_cyclic {
        let sdl = source_duration.max(1.0e-6);
        return (local_t.rem_euclid(sdl)).min((sdl - 1.0e-4).max(0.0));
    }
    let mut cap = raw_cap;
    if wing {
        if let Some(last_ts) = recorded_last_ts(cc) {
            cap = cap.min(last_ts).max(0.0);
        }
        if span > 1.0e-6 && local_t >= span {
            if cc.source_is_cyclic {
                let sdl = source_duration.max(1.0e-6);
                return (local_t.rem_euclid(sdl)).min((sdl - 1.0e-4).max(0.0));
            }
            return cap;
        }
    }
    let folded_t = if cc.clip.timing.resize_cycle && span > 1.0e-6 && local_t > span {
        local_t.rem_euclid(span)
    } else {
        local_t.max(0.0)
    };
    let (_, active_t_raw, _) = sequential_active_batch(
        folded_t,
        plan.single,
        &plan.pauses,
        plan.batch_count,
        plan.step,
    );
    let active_t = active_t_raw.clamp(0.0, plan.single);
    let st = if plan.single > 1.0e-6 && source_duration > 1.0e-6 {
        (active_t / plan.single) * source_duration
    } else {
        active_t * rate
    };
    st.clamp(0.0, cap)
}

/// Precompute cross-track fade-in anchor matching `playback_engine.py::_build_cross_track_fade_in_anchor`.
fn compute_cross_track_fade_in_anchor(
    compiled_clips: &[CompiledClip],
    clip_idx: usize,
    uni: u16,
    idle_target: &[f32; DMX_CHANNELS],
    channel_masks: Option<&ChannelTypeMasks>,
    light_suppressed: bool,
) -> [f32; DMX_CHANNELS] {
    let target_cc = &compiled_clips[clip_idx];
    let clip_start = target_cc.clip.timing.start_time;
    let seam_tol = 1.0e-6;
    let mut anchor = *idle_target;
    let mut best_scores = [f64::NEG_INFINITY; DMX_CHANNELS];
    let mut filter_scratch = ClipOutputFilterState::default();

    for (j, cand) in compiled_clips.iter().enumerate() {
        if j == clip_idx || !cand.target_universes.contains(&uni) {
            continue;
        }
        let c_start = cand.clip.timing.start_time;
        let c_dur = cand.clip.timing.duration.max(0.0);
        if c_dur <= 0.0 || c_start >= clip_start - 1.0e-9 {
            continue;
        }
        let c_end = c_start + c_dur;
        let hold_mode = cand.clip.effective_hold_mode();
        let overlaps = c_start <= clip_start && clip_start <= c_end + seam_tol;
        let hold_into_gap = hold_mode != HoldMode::None && clip_start - c_end >= -seam_tol;
        if !overlaps && !hold_into_gap {
            continue;
        }
        let Some(base_active) = cand.base_active_by_uni.get(&uni) else {
            continue;
        };
        let Some(uf) = cand.universe_frames.get(&uni) else {
            continue;
        };

        let local_t = (clip_start - c_start).max(0.0);
        let hold_ext = hold_mode != HoldMode::None && local_t >= c_dur;
        if local_t > c_dur + 0.08 && !hold_ext {
            continue;
        }
        let rate = cand.clip.timing.playback_rate.max(0.001);
        let src_dur = if cand.clip.timing.source_duration > 0.0 {
            cand.clip.timing.source_duration
        } else {
            c_dur * rate
        };
        let sample_local_t = local_t.min((c_dur - 1.0e-4).max(0.0));
        let seq_raw_t = compute_sequential_source_time(cand, sample_local_t, src_dur);
        let (mut source_t, run_active) = compute_run_mode_source_time(cand, seq_raw_t, src_dur);
        if !run_active && hold_mode == HoldMode::None {
            continue;
        }
        if hold_ext {
            let hold_elapsed = (local_t - c_dur).max(0.0);
            source_t = match hold_mode {
                HoldMode::LastCycle => {
                    let raw = (src_dur - 1.0e-4 + hold_elapsed * rate).max(0.0);
                    auto_hold_cycle_time(cand, raw)
                }
                _ => (src_dur - 1.0e-4).max(0.0),
            };
        } else {
            source_t = source_t.min((src_dur - 1.0e-4).max(0.0));
        }
        source_t = motor_force_source_time(&cand.clip, source_t, src_dur);
        let Some(frame_idx) = uf.sample_idx(source_t) else {
            continue;
        };
        let raw_u8 = uf.frames[frame_idx];

        let mut data_f32 = [0.0f32; DMX_CHANNELS];
        if let Some(ref curve) = cand.clip.post.curve {
            for ch in 0..DMX_CHANNELS {
                data_f32[ch] = if base_active[ch] {
                    curve.evaluate(f64::from(raw_u8[ch])).clamp(0.0, 255.0) as f32
                } else {
                    f32::from(raw_u8[ch])
                };
            }
        } else {
            for ch in 0..DMX_CHANNELS {
                data_f32[ch] = f32::from(raw_u8[ch]);
            }
        }

        // Legacy `_sample_transition_clip_output(..., ignore_fade_out=True)`:
        // apply fade-in gain only when sampling inside predecessor's non-hold, non-fade-out window.
        let fade_local_t = local_t.min(c_dur);
        let dirs = resolve_clip_directions(&cand.clip);
        let fi = cand.clip.fade.fade_in.max(0.0);
        let fo = cand.clip.fade.fade_out.max(0.0);
        let din = cand.clip.sequential.seq_delay_in.max(0.0);
        let dout = cand.clip.sequential.seq_delay_out.max(0.0);
        let out_region = fo + if dirs.fade_out != "none" { dout } else { 0.0 };
        let is_fade_out_win = !hold_ext && out_region > 1.0e-4 && fade_local_t > c_dur - out_region;
        if !hold_ext && !is_fade_out_win {
            let has_dir = (dirs.fade_in != "none"
                && (fi > 1.0e-6 || cand.group_plan.sequential_enabled || din > 1.0e-6))
                || (dirs.fade_out != "none" && (fo > 1.0e-6 || dout > 1.0e-6));
            if has_dir {
                if let (Some((spans, in_assign)), Some((_, out_assign))) = (
                    cand.in_assign_by_uni.get(&uni),
                    cand.out_assign_by_uni.get(&uni),
                ) && !spans.is_empty()
                {
                    let default_gains = evaluate_element_group_gains(
                        &cand.clip,
                        &cand.group_plan,
                        in_assign,
                        out_assign,
                        fade_local_t,
                        1.0,
                        1.0,
                        cand.delay_lut.as_ref(),
                    );
                    let mut ch_gains = [1.0f32; DMX_CHANNELS];
                    for (si, sp) in spans.iter().enumerate() {
                        let g = default_gains[si];
                        let hi = sp.end_ch0.min(DMX_CHANNELS);
                        if sp.start_ch0 < hi {
                            ch_gains[sp.start_ch0..hi].fill(g);
                        }
                    }
                    let motor_no_delay = !cand.clip.post.motor_transition_phase_enabled
                        && !clip_motor_force_enabled(&cand.clip)
                        && cand.source_is_cyclic;
                    if motor_no_delay && let Some(masks) = channel_masks {
                        let nostag_gains = evaluate_element_group_gains_opts(
                            &cand.clip,
                            &cand.group_plan,
                            in_assign,
                            out_assign,
                            fade_local_t,
                            1.0,
                            1.0,
                            cand.delay_lut.as_ref(),
                            true,
                        );
                        for (si, sp) in spans.iter().enumerate() {
                            let g_m = nostag_gains[si];
                            let hi = sp.end_ch0.min(DMX_CHANNELS);
                            for ch in sp.start_ch0..hi {
                                if masks.motor_coarse[ch] {
                                    ch_gains[ch] = g_m;
                                }
                            }
                        }
                    }
                    for ch in 0..DMX_CHANNELS {
                        data_f32[ch] *= ch_gains[ch];
                    }
                } else {
                    let g = scalar_clip_fade_gain(&cand.clip, fade_local_t) as f32;
                    for val in &mut data_f32 {
                        *val *= g;
                    }
                }
            } else {
                let g = scalar_clip_fade_gain(&cand.clip, fade_local_t) as f32;
                for val in &mut data_f32 {
                    *val *= g;
                }
            }
        }
        if let Some(masks) = channel_masks {
            apply_clip_output_filters(
                &cand.clip,
                uni,
                &mut data_f32,
                masks,
                fade_local_t,
                &mut filter_scratch,
            );
            apply_light_suppress(&mut data_f32, masks, light_suppressed);
        }
        let mut data_u8 = [0u8; DMX_CHANNELS];
        for ch in 0..DMX_CHANNELS {
            data_f32[ch] = data_f32[ch].clamp(0.0, 255.0);
            data_u8[ch] = data_f32[ch] as u8;
        }

        // Exact `_clip_active_mask_for_rendered_raw` on predecessor sample
        // (`playback_engine.py:10011-10027`, `recorded_channel_masks.py:154-165`):
        // `transition_source_mask_time` returns `None` when no explicit `recorded_channel_masks`
        // exist for `uni`, preserving the full `base_active` union (including authored zeros).
        let mut prev_active =
            active_mask_for_rendered_raw(cand, uni, &data_u8, base_active, None, hold_ext);
        if cand.clip.light_tracking.enabled
            && let Some(lm) = cand.light_mask_by_uni.get(&uni)
        {
            for ch in 0..DMX_CHANNELS {
                prev_active[ch] |= lm[ch];
            }
        }
        if let Some(rule_act) = cand.rule_active_by_uni.get(&uni) {
            for ch in 0..DMX_CHANNELS {
                prev_active[ch] &= rule_act[ch];
            }
        }
        if !prev_active.iter().any(|&a| a) {
            continue;
        }

        // Score using `prepare(1, source_duration)` and `prepare(3, c_start, track_order)`
        // and `transition_math.py::update_anchor` (`>= best - 1e-12`).
        let score_src_t = (src_dur - 1.0e-4).max(0.0);
        let score_idx = uf.sample_idx(score_src_t).unwrap_or(frame_idx);
        let change_ts = uf.last_change_time[score_idx];
        let tie = c_start * 1.0e6 + (cand.track_order as f64 + 1.0) * 1.0e-3;
        for ch in 0..DMX_CHANNELS {
            if !prev_active[ch] {
                continue;
            }
            let mut sc = c_start + f64::from(change_ts[ch]) / rate;
            if hold_mode != HoldMode::None {
                sc = sc.min(c_end);
            }
            sc += tie;
            if sc >= best_scores[ch] - 1.0e-12 {
                best_scores[ch] = sc;
                anchor[ch] = data_f32[ch];
            }
        }
    }

    anchor
}
