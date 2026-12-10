"""L0 Pure Domain enumerations and single-source constants.

Zero Qt imports, zero IO, zero runtime singletons.
Preserves 100% parity with legacy channel codes, 15 DMX mixing layers,
3 visual 3D modes, 6-state hardware safety interlock, and unified track kinds.
"""

from __future__ import annotations

from enum import Enum, IntEnum, StrEnum
from typing import Final

import msgspec

# =============================================================================
# Channel Types & Capabilities
# =============================================================================


class ChannelType(StrEnum):
    """Canonical DMX channel types preserving all 14 legacy codes + v3 program channels."""

    DIMMER = "dimmer"
    RED = "R"
    GREEN = "G"
    BLUE = "B"
    WHITE = "W"
    VALVE = "valve"
    MOTOR_X = "motor_x"
    MOTOR_Y = "motor_y"
    MOTOR_Z = "motor_z"
    MOTOR_X_FINE = "motor_x_fine"
    MOTOR_Y_FINE = "motor_y_fine"
    MOTOR_Z_FINE = "motor_z_fine"
    PUMP = "pump"
    PLACEHOLDER = "placeholder"
    # Extended v3 effect/clip-post channels (present in legacy PROGRAM_CHANNELS)
    FOG = "fog"
    LASER = "laser"

    def label(self) -> str:
        """Return localized display label matching legacy UI/processing tables."""
        return CHANNEL_LABELS.get(self.value, self.value)

    @property
    def is_motor_coarse(self) -> bool:
        return self.value in MOTOR_FINE_CHANNELS

    @property
    def is_motor_fine(self) -> bool:
        return self.value in MOTOR_FINE_TO_COARSE

    @property
    def is_motor(self) -> bool:
        return self.is_motor_coarse or self.is_motor_fine

    @property
    def is_light_output(self) -> bool:
        return self.value.lower() in LIGHT_OUTPUT_CHANNEL_TYPES

    @property
    def is_bipolar(self) -> bool:
        return self.value in BIPOLAR_POSITION_CHANNELS

    @property
    def fine_pair(self) -> ChannelType | None:
        fine = MOTOR_FINE_CHANNELS.get(self.value)
        return ChannelType(fine) if fine is not None else None

    @property
    def coarse_pair(self) -> ChannelType | None:
        coarse = MOTOR_FINE_TO_COARSE.get(self.value)
        return ChannelType(coarse) if coarse is not None else None

    @property
    def neutral_value(self) -> int:
        return MOTOR_CENTER_HOME if self.is_bipolar else 0


class ChannelCapability(StrEnum):
    """Extensible fixture channel capability tags for profile-driven tooling."""

    INTENSITY = "intensity"
    COLOR_RGB = "color_rgb"
    COLOR_WHITE = "color_white"
    HYDRAULIC_PUMP = "hydraulic_pump"
    HYDRAULIC_VALVE = "hydraulic_valve"
    MOTOR_PAN = "motor_pan"
    MOTOR_TILT = "motor_tilt"
    MOTOR_YAW = "motor_yaw"
    MOTOR_LIFT = "motor_lift"
    FINE_16BIT = "fine_16bit"
    FUNCTION_MODE = "function_mode"
    FOG = "fog"
    LASER = "laser"
    FIREWORK_VISUAL = "firework_visual"
    DRONE_VISUAL = "drone_visual"
    CUSTOM = "custom"


LEGACY_CHANNEL_CODES: Final[tuple[str, ...]] = (
    "dimmer",
    "R",
    "G",
    "B",
    "W",
    "valve",
    "motor_x",
    "motor_y",
    "motor_z",
    "motor_x_fine",
    "motor_y_fine",
    "motor_z_fine",
    "pump",
    "placeholder",
)

PROGRAM_CHANNEL_CODES: Final[tuple[str, ...]] = (
    "dimmer",
    "R",
    "G",
    "B",
    "W",
    "motor_x",
    "motor_y",
    "motor_z",
    "pump",
    "valve",
    "fog",
    "laser",
)

MOTOR_FINE_CHANNELS: Final[dict[str, str]] = {
    "motor_x": "motor_x_fine",
    "motor_y": "motor_y_fine",
    "motor_z": "motor_z_fine",
}

MOTOR_FINE_TO_COARSE: Final[dict[str, str]] = {fine: coarse for coarse, fine in MOTOR_FINE_CHANNELS.items()}

CH_COLOR_ALIASES: Final[dict[str, str]] = {
    "red": "r",
    "green": "g",
    "blue": "b",
    "white": "w",
    "intensity": "dimmer",
}

CHANNEL_LABELS: Final[dict[str, str]] = {
    "dimmer": "亮度 Dimmer",
    "R": "红 R",
    "G": "绿 G",
    "B": "蓝 B",
    "W": "白 W",
    "valve": "阀 Valve",
    "motor_x": "电机 X",
    "motor_y": "电机 Y",
    "motor_z": "电机 Z",
    "motor_x_fine": "电机 X Fine",
    "motor_y_fine": "电机 Y Fine",
    "motor_z_fine": "电机 Z Fine",
    "pump": "泵 Pump",
    "fog": "雾量 Fog",
    "laser": "激光强度 Laser",
    "placeholder": "占位 (无功能)",
}

LIGHT_OUTPUT_CHANNEL_TYPES: Final[frozenset[str]] = frozenset(
    {"r", "g", "b", "w", "dimmer"} | set(CH_COLOR_ALIASES.keys())
)
PUMP_CHANNEL_TYPES: Final[frozenset[str]] = frozenset({"pump"})
BIPOLAR_POSITION_CHANNELS: Final[frozenset[str]] = frozenset({"motor_x", "motor_y", "motor_z", "pan", "tilt"})
ABSOLUTE_HOME_MOTOR_CHANNELS: Final[frozenset[str]] = frozenset({"motor_z"})
MOTOR_CENTER_HOME: Final[int] = 128
MOTOR_FINE_HOME: Final[int] = 0

CANVAS_UNITS_PER_CM: Final[float] = 1.0
Y_AXIS_SIGN: Final[float] = -1.0
DEFAULT_IMPORT_SCALE: Final[float] = 0.4


# =============================================================================
# Timeline & Playback Enums
# =============================================================================


class InterpolationMode(StrEnum):
    """Curve / frame interpolation mode."""

    LINEAR = "linear"
    EASE_IN = "ease_in"
    EASE_OUT = "ease_out"
    STEP = "step"


class HoldMode(StrEnum):
    """Clip post-end hold semantics."""

    NONE = "none"
    LAST_FRAME = "last_frame"
    LAST_CYCLE = "last_cycle"


class ClipRunMode(StrEnum):
    """Clip playback traversal order."""

    NORMAL = "normal"
    REVERSE = "reverse"
    PINGPONG = "pingpong"
    LOOP = "loop"
    ONCE = "once"


class PlaybackState(StrEnum):
    """Transport playback state."""

    IDLE = "idle"
    PLAYING = "playing"
    PAUSED = "paused"


class RecordState(StrEnum):
    """DMX input / live-output recorder state."""

    IDLE = "idle"
    RECORDING = "recording"
    PAUSED = "paused"


class LightControlMode(StrEnum):
    """Project-wide spatial fixture grouping control mode."""

    WHOLE = "whole"
    SINGLE = "single"


class SpatialScope(StrEnum):
    """Per-clip spatial grouping scope."""

    FOLLOW = "follow"
    PER_SHAPE = "per_shape"
    GLOBAL = "global"


# =============================================================================
# DMX Mixing Modes & All 15 Named DMX Layers
# =============================================================================


class MixMode(StrEnum):
    """DMX channel arbitration / blending mode."""

    LTP = "ltp"  # Latest Takes Precedence
    HTP = "htp"  # Highest Takes Precedence
    DIRECT = "direct"  # Absolute direct DMX write (no base relativization)
    RELATIVE = "relative"  # Shape offset: base + (value - anchor) * gain
    OVERRIDE = "override"  # Top-level clip/preview override


class DmxLayerCategory(StrEnum):
    """High-level mixing stack tier matching legacy BASE / SHAPE / CLIP split."""

    BASE = "base"
    SHAPE = "shape"
    CLIP = "clip"


class DmxLayerId(StrEnum):
    """All 15 named DMX mixing layers in exact ascending priority order (0..14)."""

    # BASE layers (0..3): absolute baseline values, LTP ordered
    FADER = "fader"
    PROGRAMMER = "programmer"
    TESTER = "tester"
    LINKER = "linker"

    # SHAPE layers (4..11): dynamic modulation / generative layers
    EFFECT = "effect"
    EFFECT_AUTO = "effect_auto"
    MATRIX = "matrix"
    MATRIX_AUDIO = "matrix_audio"
    AUDIO = "audio"
    JOYSTICK = "joystick"
    CLIP_TRAJ = "clip_traj"
    ML_LAB = "ml_lab"

    # CLIP layers (12..14): timeline playback & preview override layers
    CLIP_PLAYBACK = "clip_playback"
    CLIP_PREVIEW = "clip_preview"
    TIMELINE = "timeline"


class DmxLayerSpec(msgspec.Struct, frozen=True):
    """Immutable metadata for a single DMX mixing layer."""

    layer_id: DmxLayerId
    priority: int
    category: DmxLayerCategory
    default_mix_mode: MixMode
    is_absolute_direct: bool = False
    is_audio_htp: bool = False
    is_static_editor: bool = False
    is_editor_ltp: bool = False


DMX_LAYER_SPECS: Final[dict[DmxLayerId, DmxLayerSpec]] = {
    DmxLayerId.FADER: DmxLayerSpec(
        DmxLayerId.FADER,
        0,
        DmxLayerCategory.BASE,
        MixMode.LTP,
        is_static_editor=True,
        is_editor_ltp=True,
    ),
    DmxLayerId.PROGRAMMER: DmxLayerSpec(
        DmxLayerId.PROGRAMMER,
        1,
        DmxLayerCategory.BASE,
        MixMode.LTP,
        is_static_editor=True,
        is_editor_ltp=True,
    ),
    DmxLayerId.TESTER: DmxLayerSpec(
        DmxLayerId.TESTER,
        2,
        DmxLayerCategory.BASE,
        MixMode.LTP,
        is_static_editor=True,
        is_editor_ltp=True,
    ),
    DmxLayerId.LINKER: DmxLayerSpec(
        DmxLayerId.LINKER,
        3,
        DmxLayerCategory.BASE,
        MixMode.LTP,
        is_editor_ltp=True,
    ),
    DmxLayerId.EFFECT: DmxLayerSpec(
        DmxLayerId.EFFECT,
        4,
        DmxLayerCategory.SHAPE,
        MixMode.DIRECT,
        is_absolute_direct=True,
    ),
    DmxLayerId.EFFECT_AUTO: DmxLayerSpec(
        DmxLayerId.EFFECT_AUTO,
        5,
        DmxLayerCategory.SHAPE,
        MixMode.DIRECT,
        is_absolute_direct=True,
    ),
    DmxLayerId.MATRIX: DmxLayerSpec(
        DmxLayerId.MATRIX,
        6,
        DmxLayerCategory.SHAPE,
        MixMode.DIRECT,
        is_absolute_direct=True,
    ),
    DmxLayerId.MATRIX_AUDIO: DmxLayerSpec(
        DmxLayerId.MATRIX_AUDIO,
        7,
        DmxLayerCategory.SHAPE,
        MixMode.HTP,
        is_absolute_direct=True,
        is_audio_htp=True,
    ),
    DmxLayerId.AUDIO: DmxLayerSpec(
        DmxLayerId.AUDIO,
        8,
        DmxLayerCategory.SHAPE,
        MixMode.HTP,
        is_absolute_direct=True,
        is_audio_htp=True,
    ),
    DmxLayerId.JOYSTICK: DmxLayerSpec(
        DmxLayerId.JOYSTICK,
        9,
        DmxLayerCategory.SHAPE,
        MixMode.RELATIVE,
    ),
    DmxLayerId.CLIP_TRAJ: DmxLayerSpec(
        DmxLayerId.CLIP_TRAJ,
        10,
        DmxLayerCategory.SHAPE,
        MixMode.RELATIVE,
    ),
    DmxLayerId.ML_LAB: DmxLayerSpec(
        DmxLayerId.ML_LAB,
        11,
        DmxLayerCategory.SHAPE,
        MixMode.DIRECT,
        is_absolute_direct=True,
    ),
    DmxLayerId.CLIP_PLAYBACK: DmxLayerSpec(
        DmxLayerId.CLIP_PLAYBACK,
        12,
        DmxLayerCategory.CLIP,
        MixMode.OVERRIDE,
    ),
    DmxLayerId.CLIP_PREVIEW: DmxLayerSpec(
        DmxLayerId.CLIP_PREVIEW,
        13,
        DmxLayerCategory.CLIP,
        MixMode.OVERRIDE,
    ),
    DmxLayerId.TIMELINE: DmxLayerSpec(
        DmxLayerId.TIMELINE,
        14,
        DmxLayerCategory.CLIP,
        MixMode.OVERRIDE,
    ),
}

BASE_LAYER_ORDER: Final[tuple[DmxLayerId, ...]] = (
    DmxLayerId.FADER,
    DmxLayerId.PROGRAMMER,
    DmxLayerId.TESTER,
    DmxLayerId.LINKER,
)

SHAPE_LAYER_ORDER: Final[tuple[DmxLayerId, ...]] = (
    DmxLayerId.EFFECT,
    DmxLayerId.EFFECT_AUTO,
    DmxLayerId.MATRIX,
    DmxLayerId.MATRIX_AUDIO,
    DmxLayerId.AUDIO,
    DmxLayerId.JOYSTICK,
    DmxLayerId.CLIP_TRAJ,
    DmxLayerId.ML_LAB,
)

CLIP_LAYER_ORDER: Final[tuple[DmxLayerId, ...]] = (
    DmxLayerId.CLIP_PLAYBACK,
    DmxLayerId.CLIP_PREVIEW,
    DmxLayerId.TIMELINE,
)

ALL_LAYER_ORDER: Final[tuple[DmxLayerId, ...]] = (
    *BASE_LAYER_ORDER,
    *SHAPE_LAYER_ORDER,
    *CLIP_LAYER_ORDER,
)


# =============================================================================
# Protocol, Safety, UI, Track & Rendering Enums
# =============================================================================


class DmxProtocol(StrEnum):
    """Supported hardware output / synchronization protocols."""

    ARTNET = "Art-Net"
    SACN = "sACN"
    BEYOND_SNTC = "BEYOND-SNTC"


class InterlockState(IntEnum):
    """Six-state hardware safety interlock state machine (severity ascending)."""

    DISARMED = 0
    ARMED = 1
    WARNING = 2
    SOFT_LIMIT = 3
    HARD_STOP = 4
    BLACKOUT = 5


class TimecodeRate(IntEnum):
    """Art-Net 4 ArtTimeCode Type field values (0..3)."""

    FPS_24 = 0
    FPS_25 = 1
    FPS_29_97_DF = 2
    FPS_30 = 3


class UiMode(StrEnum):
    """Top-level workbench UI presentation mode."""

    CLASSIC = "classic"
    MINIMAL = "minimal"


class Visual3DMode(IntEnum):
    """Native DX12 3D viewport visual rendering style (100% parity)."""

    FANTASY_AAA = 0  # Mode 0: PBR fantasy photorealistic
    STYLIZED_2D_GRAPHIC = 1  # Mode 1: Inked 2D graphic silhouette & watercolor
    ANIME_GENSHIN = 2  # Mode 2: Petalwake + painted-valley + optional Soft Kuwahara


class TrackKind(StrEnum):
    """Unified timeline track classification (replaces legacy string-prefix hacks)."""

    DMX = "dmx"
    AUDIO = "audio"
    AUDIO_MOD = "audio_mod"
    FOLDER = "folder"
    DRONE = "drone"
    FIREWORK = "firework"
    VIDEO = "video"
    LASER_PREVIEW = "laser_preview"
    CAMERA = "camera"
    CAMERA_SWITCHER = "camera_switcher"
    CUSTOM = "custom"


class RenderBackendKind(StrEnum):
    """3D viewport rendering backend selection."""

    DX12_HARDWARE = "dx12_hardware"
    DX12_WARP = "dx12_warp"
    HEADLESS_NULL = "headless_null"


class PolicyOutcome(StrEnum):
    """AI / MCP safety policy evaluation verdict."""

    ALLOW = "allow"
    REQUIRE_CONFIRMATION = "require_confirmation"
    DENY = "deny"


class MotorForcePreset(StrEnum):
    """Trapezoidal velocity curve presets for motor force optimization."""

    NONE = ""
    GENTLE = "gentle"
    SOFT = "soft"
    NATURAL = "natural"
    STRONG = "strong"
    BLAST = "blast"


MOTOR_FORCE_PROFILES: Final[dict[str, dict[str, float]]] = {
    "gentle": {"phase_amt": 0.15, "accel": 0.30, "cruise": 0.50, "decel": 0.20},
    "soft": {"phase_amt": 0.30, "accel": 0.25, "cruise": 0.50, "decel": 0.25},
    "natural": {"phase_amt": 0.60, "accel": 0.20, "cruise": 0.60, "decel": 0.20},
    "strong": {"phase_amt": 1.00, "accel": 0.15, "cruise": 0.70, "decel": 0.15},
    "blast": {"phase_amt": 2.00, "accel": 0.10, "cruise": 0.80, "decel": 0.10},
}


# Re-export Enum for callers inspecting enum hierarchy
__all__ = [
    "ABSOLUTE_HOME_MOTOR_CHANNELS",
    "ALL_LAYER_ORDER",
    "BASE_LAYER_ORDER",
    "BIPOLAR_POSITION_CHANNELS",
    "CANVAS_UNITS_PER_CM",
    "CHANNEL_LABELS",
    "CH_COLOR_ALIASES",
    "CLIP_LAYER_ORDER",
    "DEFAULT_IMPORT_SCALE",
    "DMX_LAYER_SPECS",
    "LEGACY_CHANNEL_CODES",
    "LIGHT_OUTPUT_CHANNEL_TYPES",
    "MOTOR_CENTER_HOME",
    "MOTOR_FINE_CHANNELS",
    "MOTOR_FINE_HOME",
    "MOTOR_FINE_TO_COARSE",
    "MOTOR_FORCE_PROFILES",
    "PROGRAM_CHANNEL_CODES",
    "PUMP_CHANNEL_TYPES",
    "SHAPE_LAYER_ORDER",
    "Y_AXIS_SIGN",
    "ChannelCapability",
    "ChannelType",
    "ClipRunMode",
    "DmxLayerCategory",
    "DmxLayerId",
    "DmxLayerSpec",
    "DmxProtocol",
    "Enum",
    "HoldMode",
    "InterlockState",
    "InterpolationMode",
    "LightControlMode",
    "MixMode",
    "MotorForcePreset",
    "PlaybackState",
    "PolicyOutcome",
    "RecordState",
    "RenderBackendKind",
    "SpatialScope",
    "TimecodeRate",
    "TrackKind",
    "UiMode",
    "Visual3DMode",
]
