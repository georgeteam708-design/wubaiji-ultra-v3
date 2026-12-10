"""L0 Pure Domain typed sub-document structs replacing all 33 untyped `setattr` bags.

Verified 1-to-1 against `01-源码-worktree/src/core/immer_undo_store.py::_RESTORE_STORES` (33 keys).
Every typed sub-document preserves unknown forward-compatible fields in `extra` so zero
project data is ever dropped when loading or saving legacy `.dmxt` v1/v2/v3 showfiles.
"""

from __future__ import annotations

from typing import Any, Final

import msgspec

from .effects import CurveMapping
from .enums import Visual3DMode

# Exact 33-key manifest copied verbatim from legacy `immer_undo_store.py::_RESTORE_STORES`
LEGACY_SUBSTORE_KEYS: Final[tuple[str, ...]] = (
    "fixture_defs",
    "fixture_groups",
    "logical_devices",
    "splines",
    "markers",
    "loop",
    "input_filter",
    "output_filter",
    "audio_path",
    "audio_clip_state",
    "audio_modulation_state",
    "audio_bridge_state",
    "audio_driver_state",
    "engine3d_state",
    "topview_state",
    "effect_browser_state",
    "processor_state",
    "clip_studio_state",
    "matrix_slideshow_state",
    "route_order_state",
    "delay_function_presets",
    "clip_postprocess_profiles",
    "programmer_cues_data",
    "param_envelopes_data",
    "custom_effects_data",
    "baked_arrangement_data",
    "trajectory_curves_data",
    "route_animator_state",
    "dispatch_state",
    "programmer_state",
    "modifier_studio_state",
    "spatial_layout_state",
    "effect_ai_programs",
)


# =============================================================================
# Geometry / Spline & Camera Rig Sub-Documents
# =============================================================================


class SplineSpec(msgspec.Struct, frozen=True):
    """DEPENCE world-coordinate arc/polyline spline used for tangent synchronization."""

    id: str = ""
    name: str = ""
    points: tuple[tuple[float, float, float], ...] = ()
    closed: bool = False
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class CameraRigDoc(msgspec.Struct, frozen=True):
    """Persisted 3D viewport camera pose, bookmarks, and export/IMAG rig settings."""

    eye: tuple[float, float, float] = (0.0, 8.0, 24.0)
    target: tuple[float, float, float] = (0.0, 1.5, 0.0)
    up: tuple[float, float, float] = (0.0, 1.0, 0.0)
    fov_deg: float = 45.0
    ortho: bool = False
    bookmarks: dict[str, dict[str, Any]] = msgspec.field(default_factory=dict[str, dict[str, Any]])
    export_camera: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class Environment3DDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `engine3d_state` (3D presentation, art, lighting, scene assets)."""

    visual_mode: Visual3DMode = Visual3DMode.FANTASY_AAA
    soft_kuwahara: bool = False
    solar_hour: float = 10.5
    water_y: float = -0.02
    hdr_preview: bool = True
    camera_rig: CameraRigDoc = msgspec.field(default_factory=CameraRigDoc)
    owned_positions: dict[str, tuple[float, float, float]] = msgspec.field(
        default_factory=dict[str, tuple[float, float, float]]
    )
    owned_orientations: dict[str, tuple[float, float, float]] = msgspec.field(
        default_factory=dict[str, tuple[float, float, float]]
    )
    scene_assets: tuple[dict[str, Any], ...] = ()
    virtual_fill_points: tuple[dict[str, Any], ...] = ()
    environment_art: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    lighting_policy: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


# =============================================================================
# Audio Sub-Documents (keys 10..13)
# =============================================================================


class AudioClipStateDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `audio_clip_state`."""

    start_time: float = 0.0
    fade_in: float = 0.0
    fade_out: float = 0.0
    gain_db: float = 0.0
    muted: bool = False
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class AudioModulationDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `audio_modulation_state`."""

    enabled: bool = False
    scope_track_id: str = ""
    processors: tuple[dict[str, Any], ...] = ()
    envelopes: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    presets: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class AudioBridgeDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `audio_bridge_state` (Music-to-Effect bridge config)."""

    enabled: bool = False
    active_profile: str = ""
    mappings: tuple[dict[str, Any], ...] = ()
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class AudioDriverDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `audio_driver_state` (Programmer audio driver settings)."""

    enabled: bool = False
    source_band: str = "energy"
    sensitivity: float = 1.0
    smoothing: float = 0.25
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


# =============================================================================
# Authoring, Processing, Dispatch, Programmer & Spatial Sub-Documents
# =============================================================================


class TopViewDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `topview_state` (multi-page CAD shapes, matrices, selection)."""

    active_page_id: str = ""
    pages: tuple[dict[str, Any], ...] = ()
    shapes: tuple[dict[str, Any], ...] = ()
    matrices: tuple[dict[str, Any], ...] = ()
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class EffectBrowserDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `effect_browser_state`."""

    favorites: tuple[str, ...] = ()
    recent_ids: tuple[str, ...] = ()
    active_category: str = ""
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class SelfMapDoc(msgspec.Struct, frozen=True):
    """Typed self-mapping rule table (channel-to-channel mirror/remap inside processor)."""

    enabled: bool = False
    rules: tuple[dict[str, Any], ...] = ()
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class TrackLinkerDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `processor_state` (Track Linker rules + Self-Map engine)."""

    enabled: bool = True
    links: tuple[dict[str, Any], ...] = ()
    self_map: SelfMapDoc = msgspec.field(default_factory=SelfMapDoc)
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class ClipStudioDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `clip_studio_state` (R172 card-canvas sheets)."""

    sheets: tuple[dict[str, Any], ...] = ()
    active_sheet: str = ""
    view_mode: str = "single"  # single | grid
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class MatrixSlideshowDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `matrix_slideshow_state` (2D pixel matrix & slideshow bank)."""

    slides: tuple[dict[str, Any], ...] = ()
    active_slide_id: str = ""
    audio_mode: str = "none"
    fps: float = 40.0
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class RouteGraphDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `route_order_state` (multi-layer running-order sheets)."""

    sheets: tuple[dict[str, Any], ...] = ()
    active_sheet_id: str = ""
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class DelayPresetsDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `delay_function_presets` (`{preset_name: CurveMapping}`)."""

    presets: dict[str, CurveMapping] = msgspec.field(default_factory=dict[str, CurveMapping])
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class PostProcessProfilesDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `clip_postprocess_profiles` (R111 reusable post-process library)."""

    profiles: dict[str, dict[str, Any]] = msgspec.field(default_factory=dict[str, dict[str, Any]])
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class CueStoreDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `programmer_cues_data` (Programmer CUE bank)."""

    cues: tuple[dict[str, Any], ...] = ()
    active_cue_id: str = ""
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class EnvelopeStoreDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `param_envelopes_data` (generic parameter envelopes + bindings)."""

    envelopes: tuple[dict[str, Any], ...] = ()
    bindings: tuple[dict[str, Any], ...] = ()
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class CustomEffectsDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `custom_effects_data` (user custom & WGSL/ISF effect specs)."""

    effects: tuple[dict[str, Any], ...] = ()
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class BakedArrangementDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `baked_arrangement_data` (auto-choreography audio-bound bake)."""

    audio_sha256: str = ""
    sections: tuple[dict[str, Any], ...] = ()
    cues: tuple[dict[str, Any], ...] = ()
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class TrajectoryStoreDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `trajectory_curves_data` (Programmer 2D/3D trajectory library)."""

    curves: tuple[dict[str, Any], ...] = ()
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class RouteAnimatorDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `route_animator_state` (named route animation programs)."""

    programs: tuple[dict[str, Any], ...] = ()
    active_program_id: str = ""
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class EffectCacheDoc(msgspec.Struct, frozen=True):
    """Dispatch desk traceable effect-cache snapshot table."""

    entries: tuple[dict[str, Any], ...] = ()
    active_ids: tuple[str, ...] = ()
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class DispatchDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `dispatch_state` (EffectCache + SceneGrid + ChaseRunner)."""

    effect_cache: EffectCacheDoc = msgspec.field(default_factory=EffectCacheDoc)
    scene_grid: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    trigger_keys: dict[str, str] = msgspec.field(default_factory=dict[str, str])
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class JoystickBindDoc(msgspec.Struct, frozen=True):
    """Typed joystick/gamepad axis-to-channel mapping."""

    enabled: bool = False
    device_name: str = ""
    axis_bindings: dict[str, dict[str, Any]] = msgspec.field(default_factory=dict[str, dict[str, Any]])
    deadzone: float = 0.08
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class ProgrammerDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `programmer_state` (strip mode/base/target, scope, joystick)."""

    strip_mode: str = "absolute"
    fixture_scope: tuple[str, ...] = ()
    joystick: JoystickBindDoc = msgspec.field(default_factory=JoystickBindDoc)
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class ModifierStudioDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `modifier_studio_state` (modifier signal-chain workshop)."""

    graphs: tuple[dict[str, Any], ...] = ()
    active_graph_id: str = ""
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class SpatialMotionDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `spatial_layout_state` (metric spatial authority + Boat Oarsmen)."""

    version: int = 1
    revision: int = 0
    axis_basis: str = "x-right-y-up-z-forward"
    frames: dict[str, dict[str, Any]] = msgspec.field(default_factory=dict[str, dict[str, Any]])
    primary: dict[str, dict[str, Any]] = msgspec.field(default_factory=dict[str, dict[str, Any]])
    projection: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    generated_next_slots: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    motion_rails: tuple[dict[str, Any], ...] = ()
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class EffectAiProgramsDoc(msgspec.Struct, frozen=True):
    """Typed replacement for `effect_ai_programs` (saved AI effect programs & drafts)."""

    programs: dict[str, dict[str, Any]] = msgspec.field(default_factory=dict[str, dict[str, Any]])
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


# =============================================================================
# Aggregate Container for All 24 Auxiliary Sub-Stores (9 others are top-level
# first-class fields on ProjectDocument, completing all 33 `_RESTORE_STORES`)
# =============================================================================


class ProjectSubstores(msgspec.Struct, frozen=True):
    """All 24 typed auxiliary sub-document stores attached to a ProjectDocument.

    Combined with the 9 first-class root fields on `ProjectDocument`
    (`fixture_defs`/`fixture_profiles`, `fixture_groups`, `logical_devices`,
    `splines`, `markers`, `loop`, `input_filter`, `output_filter`, `audio_path`),
    this accounts for 33/33 legacy `_RESTORE_STORES` keys with zero untyped `setattr` bags.
    """

    audio_clip_state: AudioClipStateDoc = msgspec.field(default_factory=AudioClipStateDoc)
    audio_modulation_state: AudioModulationDoc = msgspec.field(default_factory=AudioModulationDoc)
    audio_bridge_state: AudioBridgeDoc = msgspec.field(default_factory=AudioBridgeDoc)
    audio_driver_state: AudioDriverDoc = msgspec.field(default_factory=AudioDriverDoc)
    engine3d_state: Environment3DDoc = msgspec.field(default_factory=Environment3DDoc)
    topview_state: TopViewDoc = msgspec.field(default_factory=TopViewDoc)
    effect_browser_state: EffectBrowserDoc = msgspec.field(default_factory=EffectBrowserDoc)
    processor_state: TrackLinkerDoc = msgspec.field(default_factory=TrackLinkerDoc)
    clip_studio_state: ClipStudioDoc = msgspec.field(default_factory=ClipStudioDoc)
    matrix_slideshow_state: MatrixSlideshowDoc = msgspec.field(default_factory=MatrixSlideshowDoc)
    route_order_state: RouteGraphDoc = msgspec.field(default_factory=RouteGraphDoc)
    delay_function_presets: DelayPresetsDoc = msgspec.field(default_factory=DelayPresetsDoc)
    clip_postprocess_profiles: PostProcessProfilesDoc = msgspec.field(default_factory=PostProcessProfilesDoc)
    programmer_cues_data: CueStoreDoc = msgspec.field(default_factory=CueStoreDoc)
    param_envelopes_data: EnvelopeStoreDoc = msgspec.field(default_factory=EnvelopeStoreDoc)
    custom_effects_data: CustomEffectsDoc = msgspec.field(default_factory=CustomEffectsDoc)
    baked_arrangement_data: BakedArrangementDoc = msgspec.field(default_factory=BakedArrangementDoc)
    trajectory_curves_data: TrajectoryStoreDoc = msgspec.field(default_factory=TrajectoryStoreDoc)
    route_animator_state: RouteAnimatorDoc = msgspec.field(default_factory=RouteAnimatorDoc)
    dispatch_state: DispatchDoc = msgspec.field(default_factory=DispatchDoc)
    programmer_state: ProgrammerDoc = msgspec.field(default_factory=ProgrammerDoc)
    modifier_studio_state: ModifierStudioDoc = msgspec.field(default_factory=ModifierStudioDoc)
    spatial_layout_state: SpatialMotionDoc = msgspec.field(default_factory=SpatialMotionDoc)
    effect_ai_programs: EffectAiProgramsDoc = msgspec.field(default_factory=EffectAiProgramsDoc)


__all__ = [
    "LEGACY_SUBSTORE_KEYS",
    "AudioBridgeDoc",
    "AudioClipStateDoc",
    "AudioDriverDoc",
    "AudioModulationDoc",
    "BakedArrangementDoc",
    "CameraRigDoc",
    "ClipStudioDoc",
    "CueStoreDoc",
    "CustomEffectsDoc",
    "DelayPresetsDoc",
    "DispatchDoc",
    "EffectAiProgramsDoc",
    "EffectBrowserDoc",
    "EffectCacheDoc",
    "EnvelopeStoreDoc",
    "Environment3DDoc",
    "JoystickBindDoc",
    "MatrixSlideshowDoc",
    "ModifierStudioDoc",
    "PostProcessProfilesDoc",
    "ProgrammerDoc",
    "ProjectSubstores",
    "RouteAnimatorDoc",
    "RouteGraphDoc",
    "SelfMapDoc",
    "SpatialMotionDoc",
    "SplineSpec",
    "TopViewDoc",
    "TrackLinkerDoc",
    "TrajectoryStoreDoc",
]
