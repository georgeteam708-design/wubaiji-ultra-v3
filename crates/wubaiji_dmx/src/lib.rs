//! Pure-Rust DMX512 mixing, hardware safety interlock, wire protocol codecs,
//! and precision UDP output pacing for Wubaiji ULTRA.
//!
//! Zero PyO3 dependency so this crate compiles, benchmarks, and tests standalone
//! while matching `docs/architecture/RUST_CORE_SPEC.md` §2.2 cleanly.

pub mod error;
pub mod mixer;
pub mod pacing;
pub mod safety;
pub mod wire;
pub mod xy_reference;

/// Fixed DMX512 slot count per universe.
pub const DMX_CHANNELS: usize = 512;
/// Neutral center home value for bipolar motor coarse axes (`motor_x`, `motor_y`, default `motor_z`).
pub const MOTOR_CENTER_HOME: u8 = 128;
/// Neutral home value for 16-bit motor fine channels (`motor_*_fine`).
pub const MOTOR_FINE_HOME: u8 = 0;
/// Default Grand Master multiplier (`1.0` = unity passthrough).
pub const DEFAULT_GRAND_MASTER: f64 = 1.0;

pub use error::DmxError;
pub use mixer::{
    DmxLayerCategory, DmxLayerId, DmxMixerEngine, apply_grand_master, apply_grand_master_512,
    build_idle_defaults, idle_default_for_channel, motor_8bit_to_16bit_pair,
};
pub use pacing::{OutputPacer, OutputUniverseRoute, PacerStats, RouteProtocol, SntcClockSource};
pub use safety::{
    DEFAULT_BLACKOUT_DEVICE_RATIO, DEFAULT_HARD_STOP_THRESHOLD, DEFAULT_SOFT_LIMIT_THRESHOLD,
    DEFAULT_WARNING_THRESHOLD, InterlockState, SafetyInterlockEngine, SafetyInterlockRule,
};
pub use wire::{
    ARTNET_DMX_HEADER_LEN, ARTNET_DMX_PACKET_LEN, ARTNET_HEADER, ARTNET_MAX_UNIVERSE_1BASED,
    ARTNET_OPCODE_DMX, ARTNET_OPCODE_POLL, ARTNET_OPCODE_POLL_REPLY, ARTNET_OPCODE_TIMECODE,
    ARTNET_POLL_PACKET_LEN, ARTNET_PORT, ARTNET_PROTOCOL_VERSION, SACN_DEFAULT_PRIORITY,
    SACN_DEFAULT_SOURCE_NAME, SACN_DMX_HEADER_LEN, SACN_DMX_PACKET_LEN, SACN_MAX_UNIVERSE,
    SACN_MIN_UNIVERSE, SACN_PORT, SACN_SEQ_STALE_WINDOW, SACN_SEQUENCE_OFFSET,
    SNTC_DEFAULT_SENDER_ID, SNTC_MAGIC, SNTC_PACKET_LEN, SNTC_PORT, SacnPacket, SntcClockState,
    SntcPacket, encode_artnet_dmx, encode_artnet_dmx_into, encode_artnet_dmx_padded,
    encode_artnet_poll, encode_artnet_poll_with, encode_beyond_sntc, encode_beyond_sntc_with,
    encode_sacn_dmx, encode_sacn_dmx_into, encode_sacn_dmx_slice, encode_sntc_clock_frame,
    is_stale_sacn_sequence, next_artnet_sequence, next_sacn_sequence, parse_artnet_dmx,
    parse_beyond_sntc, parse_sacn_dmx, sacn_multicast_ipv4,
};
pub use xy_reference::{
    XyReferenceSpec, apply_xy_reference_to_physical, apply_xy_reference_to_virtual,
    build_xy_reference_map_from_project_json,
};
