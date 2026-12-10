//! Deterministic timeline evaluation, Bezier curves, Numba-free geometry kernels, post-output
//! filters, live ALC 2.0 / hydraulic network solvers, and native DMX compute kernels for
//! Wubaiji ULTRA.

pub mod curves;
pub mod easing;
pub mod error;
pub mod evaluator;
pub mod filters;
pub mod grouping;
pub mod kernels;
pub mod model;

pub use curves::{
    BEZIER_SUBDIV, CurveMapping, CurvePoint, catmull_rom_2d, catmull_rom_kernel, catmull_rom_vec3,
    evaluate_curve_batch, evaluate_curve_batch_bytes, evaluate_curve_scalar, motor_slew_clamp,
    rdp_keep_mask, rdp_reduce_vertical, rdp_simplify, rdp_simplify_closed,
};
pub use easing::{
    apply_transition_strategy, easing_lut, easing_names, easing_value, transition_curve_gains,
    transition_curve_value,
};
pub use error::TimelineError;
pub use evaluator::{
    DMX_CHANNELS, LEAD_IN_FRAMES, PRE_ARRIVAL_BOOST_SCALE, PlaybackLayer, TimelineEvaluator,
};
pub use filters::{
    AlcFixtureTarget, ChannelTypeMasks, ClipLightTrackingState, ClipOutputFilterState, CueWindow,
    DEFAULT_LIGHT_TRACKING_ATTACK, DEFAULT_LIGHT_TRACKING_RELEASE, DEFAULT_MOVE_IN_DRY_LEAD_SEC,
    DEFAULT_PRECHARGE_LEAD_MS, DryPrepositionCommand, HydraulicEdge, HydraulicNode,
    HydraulicNodeKind, HydraulicPipeSolver, HydraulicTopology, JetTelemetry, LightTargetSpec,
    LightTrackingFixture, LiveAlcEvaluator, MAX_MOVE_IN_DRY_LEAD_SEC, MIN_MOVE_IN_DRY_LEAD_SEC,
    MoveInDryConfig, MoveInDryEvaluator, NozzleHydraulicState, PrechargeEvent, PrechargeScheduler,
    apply_clip_light_tracking, apply_clip_output_filters, apply_light_suppress,
    apply_trajectory_overlay, motor_8bit_to_16bit_pair, motor_force_profile,
    motor_force_source_time, normalize_move_in_dry_lead_sec, parse_hex_color, trapezoid_position,
};
pub use grouping::{
    GroupOverride, GroupSpec, GroupTimingPlan, ResolvedDirection, SpatialScope,
    compute_direction_positions, group_indices_for_spec, group_members, mirror_positions,
    normalize_clip_direction, overrides_map_for_clip, parallel_wing_fit, seq_latency_start,
};
pub use kernels::{
    LinkPresetKind, LinkRuleSpec, MatrixBlendMode, MatrixSampleChannel, blend_matrix_rgba,
    eval_linker_preset, eval_linker_rule_batch, mix_clips_kernel, normalize_parked_motor_read,
    resample_matrix_rgb_to_luma, zipcrypto_decrypt, zipcrypto_encrypt,
    zipcrypto_keys_from_password, zipcrypto_keystream,
};
pub use model::{
    ChannelFilterRuleDoc, ClipAudioModRefDoc, ClipDoc, ClipEffectRefDoc, ClipFadeConfigDoc,
    ClipLightTrackingConfigDoc, ClipMetadataDoc, ClipPostConfigDoc, ClipRunMode,
    ClipSequentialConfigDoc, ClipTimingDoc, DmxFrameDoc, FixtureGroupDoc, FixtureInstanceDoc,
    FixtureProfileDoc, HoldMode, LightControlMode, ProjectDocumentDoc, ProjectMetadataDoc,
    ProjectSubstoresDoc, TimelineProgramDoc, TrackDoc,
};
