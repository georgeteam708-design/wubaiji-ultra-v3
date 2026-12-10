"""L1 Application & Infrastructure Service Protocol Contracts.

STRICTLY ZERO Qt imports, ZERO IO, ZERO singletons.
All L2 Application use-cases and L4 UI ViewModels depend exclusively on these
pure `typing.Protocol` interfaces, enabling headless Tier-1 unit testing with fakes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol, TypeVar, runtime_checkable

import msgspec

from wubaiji.domain.ai import (
    AIModeRequest,
    AIPlanProposal,
    LocalModelManifest,
    McpToolInvocation,
    PolicyDecision,
)
from wubaiji.domain.audio import AudioFeatures, BeatGrid, MusicStructureEvent
from wubaiji.domain.dmx import (
    DmxMixRequest,
    DmxUniverseFrame,
    SafetyInterlockRule,
    TimecodeFrame,
)
from wubaiji.domain.enums import (
    DmxLayerId,
    InterlockState,
    PlaybackState,
    RenderBackendKind,
    Visual3DMode,
)
from wubaiji.domain.project import DocumentSnapshotRef, ProjectDocument, UndoPatch

TEvent = TypeVar("TEvent")
UnsubscribeFn = Callable[[], None]


# =============================================================================
# Core Cross-Cutting Infrastructure Ports
# =============================================================================


@runtime_checkable
class IClock(Protocol):
    """Monotonic & wall-clock time source (injectable for deterministic testing)."""

    def monotonic_s(self) -> float: ...

    def monotonic_us(self) -> int: ...

    def wall_timestamp_s(self) -> float: ...


@runtime_checkable
class IEventBus(Protocol):
    """Typed in-process pub/sub bus replacing Qt signal/slot spaghetti across core layers."""

    def publish(self, topic: str, payload: Any) -> None: ...

    def subscribe(self, topic: str, handler: Callable[[Any], None]) -> UnsubscribeFn: ...

    def subscriber_count(self, topic: str) -> int: ...


@runtime_checkable
class ISettingsStore(Protocol):
    """Typed persistent user/application preferences store (backed by pydantic-settings / JSON)."""

    def get(self, key: str, default: Any = None) -> Any: ...

    def set(self, key: str, value: Any) -> None: ...

    def delete(self, key: str) -> None: ...

    def all_keys(self) -> tuple[str, ...]: ...

    def flush(self) -> None: ...


# =============================================================================
# Document Session & Persistent Structural-Sharing Undo Ports
# =============================================================================


@runtime_checkable
class IUndoService(Protocol):
    """O(changed) persistent structural-sharing undo/redo stack (Rust/Immer backed)."""

    def capture(self, document: ProjectDocument, *, label: str = "") -> DocumentSnapshotRef: ...

    def push_patch(self, document: ProjectDocument, patch: UndoPatch) -> DocumentSnapshotRef: ...

    def can_undo(self) -> bool: ...

    def can_redo(self) -> bool: ...

    def undo(self, current: ProjectDocument) -> tuple[ProjectDocument, DocumentSnapshotRef] | None: ...

    def redo(self, current: ProjectDocument) -> tuple[ProjectDocument, DocumentSnapshotRef] | None: ...

    def history(self) -> tuple[DocumentSnapshotRef, ...]: ...

    def clear(self) -> None: ...


@runtime_checkable
class IProjectSession(Protocol):
    """Single authoritative owner of the active immutable ProjectDocument."""

    @property
    def document(self) -> ProjectDocument: ...

    @property
    def file_path(self) -> str | None: ...

    @property
    def is_dirty(self) -> bool: ...

    def replace_document(
        self,
        document: ProjectDocument,
        *,
        label: str = "",
        record_undo: bool = True,
        bump_patch_rev: bool = False,
    ) -> ProjectDocument: ...

    def mark_saved(self, file_path: str) -> None: ...

    def subscribe_changes(self, handler: Callable[[ProjectDocument], None]) -> UnsubscribeFn: ...


# =============================================================================
# Live 15-Layer DMX Mixer, Playback & Deterministic Bake Ports
# =============================================================================


@runtime_checkable
class ILiveMixerService(Protocol):
    """15-layer DMX mixer + Grand Master + 6-state SafetyInterlock + single hardware flush."""

    def submit_layer(self, request: DmxMixRequest) -> None: ...

    def clear_layer(self, layer: DmxLayerId, universe: int | None = None) -> None: ...

    def release_all(self) -> None: ...

    def set_grand_master(self, gain: float) -> None: ...

    def grand_master(self) -> float: ...

    def set_interlock_rules(self, rules: Sequence[SafetyInterlockRule]) -> None: ...

    def arm_interlock(self) -> None: ...

    def disarm_interlock(self) -> None: ...

    def trigger_blackout(self, reason: str = "") -> None: ...

    def reset_interlock(self) -> None: ...

    @property
    def interlock_state(self) -> InterlockState: ...

    def mix_universe(self, universe: int) -> DmxUniverseFrame:
        """Compute virtual mixed 512B frame without transmitting to hardware."""
        ...

    def flush_to_hardware(self, universes: Sequence[int] | None = None) -> int:
        """Mix dirty universes, apply GM + SafetyInterlock + output filter, and transmit."""
        ...

    def snapshot_universe(self, universe: int) -> DmxUniverseFrame | None: ...


class PlaybackTelemetry(msgspec.Struct, frozen=True):
    """Immutable transport & timing telemetry snapshot."""

    state: PlaybackState = PlaybackState.IDLE
    position_s: float = 0.0
    authored_s: float = 0.0
    duration_s: float = 0.0
    tick_index: int = 0
    sequence: int = 0
    timecode: TimecodeFrame | None = None
    loop_enabled: bool = False


@runtime_checkable
class IPlaybackService(Protocol):
    """Timeline evaluator supporting hold_mode, LEAD_IN, move-in-dry, light-tracking & motor paths."""

    def load_project(self, document: ProjectDocument) -> None: ...

    def play(self, *, start_time_s: float | None = None) -> None: ...

    def pause(self) -> None: ...

    def stop(self) -> None: ...

    def seek(self, position_s: float) -> None: ...

    def evaluate_at(self, position_s: float) -> dict[int, DmxUniverseFrame]:
        """Pure deterministic evaluation at `position_s` returning `{universe: DmxUniverseFrame}`."""
        ...

    def step_tick(self, dt_s: float) -> dict[int, DmxUniverseFrame]: ...

    def telemetry(self) -> PlaybackTelemetry: ...


class BakeRequest(msgspec.Struct, frozen=True):
    """Deterministic offline timeline / arrangement bake configuration."""

    program_id: str = ""
    start_s: float = 0.0
    end_s: float = 0.0
    sample_rate_hz: float = 40.0
    universes: tuple[int, ...] = ()
    apply_grand_master: bool = False
    apply_safety_interlock: bool = False


class BakeResult(msgspec.Struct, frozen=True):
    """Deterministic offline bake output summary & frame hash."""

    frame_count: int
    universes: tuple[int, ...]
    duration_s: float
    sample_rate_hz: float
    sha256_hex: str
    frames_by_universe: dict[int, tuple[bytes, ...]] = msgspec.field(default_factory=dict[int, tuple[bytes, ...]])


@runtime_checkable
class IBakeService(Protocol):
    """Deterministic offline timeline & auto-choreography baker."""

    def bake(
        self,
        document: ProjectDocument,
        request: BakeRequest,
        *,
        on_progress: Callable[[float], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> BakeResult: ...


# =============================================================================
# 3D DX12 Engine Host Port (Typed Binary C ABI + FlatBuffers — Zero JS Strings)
# =============================================================================


class SpatialPoseOverride(msgspec.Struct, frozen=True):
    """Non-invasive 120Hz Boat Oarsmen world pose override matching `WubaijiSpatialPose`."""

    fixture_index: int
    x: float
    y: float
    z: float
    yaw_rad: float = 0.0


class OfflineRenderSpec(msgspec.Struct, frozen=True):
    """Deterministic broadcast-grade offline 3D frame render parameters."""

    width: int = 1920
    height: int = 1080
    pixel_format: str = "rgba8"  # rgba8 | rgba16f | rgb10a2_pq
    frame_index: int = 0
    show_seconds: float = 0.0
    authored_seconds: float = 0.0
    hdr_white_nits: float = 203.0
    hdr_peak_nits: float = 1000.0
    freeze_xess_fg: bool = True
    advance_history: bool = True


class OfflineRenderFrame(msgspec.Struct, frozen=True):
    """Readback pixel buffer and SHA-256 digest from `IRender3DHost.render_offline_frame`."""

    width: int
    height: int
    stride_bytes: int
    pixel_format: str
    pixels: bytes
    sha256_hex: str


@runtime_checkable
class IRender3DHost(Protocol):
    """Typed boundary over native C++20 DX12 engine (`wubaiji_abi.h` + `engine3d.fbs`)."""

    @property
    def backend_kind(self) -> RenderBackendKind: ...

    @property
    def is_ready(self) -> bool: ...

    def configure_viewport(
        self,
        physical_width: int,
        physical_height: int,
        dpi_scale: float,
        *,
        visible: bool,
    ) -> None: ...

    def set_visual_mode(self, mode: Visual3DMode, *, soft_kuwahara: bool = False, instant: bool = False) -> None: ...

    def set_environment_state(
        self,
        *,
        instant: bool = False,
        art: Mapping[str, Any] | None = None,
        lighting_policy: Mapping[str, Any] | None = None,
        **kwargs: Any,
    ) -> None: ...

    def push_dmx_universes(
        self,
        scene_token: str,
        frames: Sequence[DmxUniverseFrame],
        *,
        tick: int,
        sequence: int,
        seconds: float,
        authored_seconds: float | None = None,
        playing: bool = False,
        is_cut: bool = False,
    ) -> None: ...

    def publish_programme_clock(
        self,
        scene_token: str,
        programme_id: str,
        revision: int,
        position_us: int,
        *,
        playing: bool,
    ) -> None: ...

    def push_spatial_poses(self, poses: Sequence[SpatialPoseOverride]) -> None: ...

    def submit_command_fb(self, fb_bytes: bytes) -> None: ...

    def query_fb(self, req_fb_bytes: bytes) -> bytes: ...

    def poll_events_fb(self) -> bytes | None: ...

    def render_offline_frame(
        self,
        spec: OfflineRenderSpec,
        frames: Sequence[DmxUniverseFrame] = (),
    ) -> OfflineRenderFrame: ...

    def close(self) -> None: ...


# =============================================================================
# Audio Engine & AI Service Ports
# =============================================================================


@runtime_checkable
class IAudioEngine(Protocol):
    """Low-latency WASAPI/PyAV audio playback & deterministic offline MIR analyzer."""

    def load_file(self, path: str) -> float:
        """Load audio file and return total duration in seconds."""
        ...

    def play(self, start_time_s: float = 0.0) -> None: ...

    def pause(self) -> None: ...

    def stop(self) -> None: ...

    def seek(self, position_s: float) -> None: ...

    def position_s(self) -> float: ...

    def is_playing(self) -> bool: ...

    def extract_features(self, path: str, *, use_neural: bool = True) -> AudioFeatures: ...

    def beat_grid(self) -> BeatGrid | None: ...

    def current_structure_event(self) -> MusicStructureEvent | None: ...

    def close(self) -> None: ...


@runtime_checkable
class IAIService(Protocol):
    """High-level AI orchestrator enforcing policy checks, mode routing, and FastMCP dispatch."""

    def evaluate_policy(self, action: str, arguments: Mapping[str, Any]) -> PolicyDecision: ...

    def run_mode(
        self,
        request: AIModeRequest,
        document: ProjectDocument,
        *,
        provider_id: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AIPlanProposal: ...

    def invoke_mcp_tool(self, invocation: McpToolInvocation, document: ProjectDocument) -> Mapping[str, Any]: ...

    def list_local_models(self) -> tuple[LocalModelManifest, ...]: ...

    def active_local_model(self) -> LocalModelManifest | None: ...


__all__ = [
    "BakeRequest",
    "BakeResult",
    "IAIService",
    "IAudioEngine",
    "IBakeService",
    "IClock",
    "IEventBus",
    "ILiveMixerService",
    "IPlaybackService",
    "IProjectSession",
    "IRender3DHost",
    "ISettingsStore",
    "IUndoService",
    "OfflineRenderFrame",
    "OfflineRenderSpec",
    "PlaybackTelemetry",
    "SpatialPoseOverride",
    "UnsubscribeFn",
]
