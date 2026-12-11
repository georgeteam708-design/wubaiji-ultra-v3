"""Thin typed L3 adapters wrapping `_wubaiji_core` (`dmx`, `timeline`, `expr`, `io`, `dx12`).

Strictly Qt-free, zero global mutable singletons, ZERO JS strings!
Provides:
  - `Wb3dWireCodec`: spec-compliant pure-Python FlatBuffers `"WB3D"` wire encoder/decoder
    matching `native/schemas/engine3d.fbs` (schema_version == 3, all 14 CommandPayload &
    20 QueryPayload variants + replies + batched events).
  - `NativeDmxTransport`: single hardware transmission boundary (`_send_to_hw`) implementing
    `IDmxTransport` with `_wubaiji_core.dmx` / pure-Python wire codec parity.
  - `Dx12Render3DHost`: `IRender3DHost` wrapping `_wubaiji_core.dx12.Dx12SessionBridge`
    with graceful typed headless runtime contract when native PyO3 bridge is absent.
  - `NativeUndoService`: `IUndoService` wrapping `_wubaiji_core.io.PersistentUndoStore`
    with pure-Python structural-sharing fallback.
  - `NativeMixerBackend` & `NativeTimelineBackend`: seamless adapters over
    `_wubaiji_core.{dmx,timeline}` with graceful pure-Python parity fallback.
"""

from __future__ import annotations

import hashlib
import logging
import os
import sys
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

import msgspec

from wubaiji.application.commands import InMemoryUndoService
from wubaiji.application.live_mixer_service import PurePythonMixerBackend
from wubaiji.application.playback_service import (
    SNTC_DEFAULT_SENDER_ID,
    SNTC_STATE_PLAY,
    PurePythonTimelineBackend,
    encode_sntc_packet,
)
from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    ZERO_UNIVERSE_BYTES,
    DmxUniverseFrame,
    OutputUniverseRoute,
    SafetyInterlockRule,
)
from wubaiji.domain.enums import (
    DmxLayerId,
    InterlockState,
    RenderBackendKind,
    Visual3DMode,
)
from wubaiji.domain.project import DocumentSnapshotRef, ProjectDocument, UndoPatch
from wubaiji.ports.registries import IOutputSink, IOutputTransportRegistry, SinkStatus
from wubaiji.ports.services import (
    IClock,
    OfflineRenderFrame,
    OfflineRenderSpec,
    SpatialPoseOverride,
)

from ._wb3d_wire import (
    ENVIRONMENT_ART_KEYS,
    LIGHTING_POLICY_KEYS,
    WB3D_FILE_IDENTIFIER,
    WB3D_SCHEMA_VERSION,
    CommandPayloadKind,
    DecodedWb3dEnvelope,
    EventPayloadKind,
    QueryPayloadKind,
    QueryReplyPayloadKind,
    Wb3dWireCodec,
    WirePayloadKind,
    apply_lighting_source_preset,
    default_environment_state,
    normalize_environment_art,
    normalize_lighting_policy,
)

logger = logging.getLogger(__name__)


# Exact ABI flag constants matching `native/include/wubaiji_abi.h`
WUBAIJI_DMX_FLAG_NONE: Final[int] = 0
WUBAIJI_DMX_FLAG_PLAYING: Final[int] = 1 << 0
WUBAIJI_DMX_FLAG_HAS_AUTHORED_SECONDS: Final[int] = 1 << 1
WUBAIJI_DMX_FLAG_IS_CUT: Final[int] = 1 << 2
WUBAIJI_DMX_FLAG_HOLD_WATERMARK: Final[int] = 1 << 3

WUBAIJI_PIXEL_RGBA8_UNORM: Final[int] = 0
WUBAIJI_PIXEL_RGBA16_FLOAT: Final[int] = 1
WUBAIJI_PIXEL_RGB10A2_PQ: Final[int] = 2

WUBAIJI_OFFLINE_NONE: Final[int] = 0
WUBAIJI_OFFLINE_ADVANCE_HISTORY: Final[int] = 1 << 0
WUBAIJI_OFFLINE_PACK_HDR: Final[int] = 1 << 1
WUBAIJI_OFFLINE_FREEZE_XESS_FG: Final[int] = 1 << 2
WUBAIJI_OFFLINE_RETURN_GENERATED: Final[int] = 1 << 3
WUBAIJI_OFFLINE_SYNC_RENDER_ONLY: Final[int] = 1 << 4


# =============================================================================
# Optional `_wubaiji_core` Submodule Discovery (Zero Hard Crash When Unbuilt)
# =============================================================================


class NativeCoreCapabilities(msgspec.Struct, frozen=True):
    """Runtime probe snapshot reporting active Rust PyO3 submodules."""

    module_loaded: bool = False
    core_version: str = ""
    has_dmx: bool = False
    has_timeline: bool = False
    has_expr: bool = False
    has_io: bool = False
    has_dx12: bool = False


def _load_core_module() -> Any | None:
    try:
        import _wubaiji_core
    except ImportError:
        return None
    return _wubaiji_core


def probe_native_core() -> NativeCoreCapabilities:
    """Inspect currently compiled `_wubaiji_core` PyO3 submodules cleanly."""
    core = _load_core_module()
    if core is None:
        return NativeCoreCapabilities()
    ver_fn = getattr(core, "core_version", None)
    ver = str(ver_fn()) if callable(ver_fn) else ""
    return NativeCoreCapabilities(
        module_loaded=True,
        core_version=ver,
        has_dmx=hasattr(core, "dmx"),
        has_timeline=hasattr(core, "timeline"),
        has_expr=hasattr(core, "expr"),
        has_io=hasattr(core, "io"),
        has_dx12=hasattr(core, "dx12"),
    )


def resolve_engine3d_dll_path(search_roots: Sequence[Path | str] = ()) -> str:
    """Locate `wubaiji_engine3d.dll` dynamically when present on disk (returns `""` if absent)."""
    env_override = os.environ.get("WUBAIJI_ENGINE3D_DLL", "").strip()
    if env_override:
        p = Path(env_override)
        if p.is_file():
            return str(p.resolve())

    candidates: list[Path] = []
    for root in search_roots:
        r = Path(root)
        candidates.extend(
            (
                r / "wubaiji_engine3d.dll",
                r / "bin" / "wubaiji_engine3d.dll",
                r / "_internal" / "wubaiji_engine3d.dll",
            )
        )

    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend(
            (
                exe_dir / "wubaiji_engine3d.dll",
                exe_dir / "_internal" / "wubaiji_engine3d.dll",
                exe_dir / "bin" / "wubaiji_engine3d.dll",
            )
        )

    # Repo root relative to `src/wubaiji/infrastructure/native_adapters.py`
    repo_root = Path(__file__).resolve().parents[3]
    for cfg in ("windows-x64-relwithdebinfo", "windows-x64-release", "windows-x64-debug"):
        candidates.append(repo_root / "build" / "wubaiji_engine3d" / cfg / "bin" / "wubaiji_engine3d.dll")
        candidates.append(repo_root / "build" / "wubaiji_engine3d" / cfg / "wubaiji_engine3d.dll")
    candidates.append(repo_root / "wubaiji_engine3d.dll")

    for cand in candidates:
        if cand.is_file():
            return str(cand.resolve())
    return ""


def resolve_engine3d_resource_root(search_roots: Sequence[Path | str] = ()) -> str:
    """Locate the application root containing `resources/engine3d/atmosphere` (Takram sky & clouds)."""
    env_override = os.environ.get("WUBAIJI_ENGINE3D_RESOURCE_ROOT", "").strip()
    if env_override:
        p = Path(env_override)
        if p.is_dir():
            return str(p.resolve())

    candidates: list[Path] = [Path(root) for root in search_roots]
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend((exe_dir, exe_dir / "_internal"))
    candidates.append(Path(__file__).resolve().parents[3])

    for cand in candidates:
        if (cand / "resources" / "engine3d" / "atmosphere").is_dir():
            return str(cand.resolve())
    for cand in candidates:
        if (cand / "resources" / "engine3d").is_dir():
            return str(cand.resolve())
    return ""


def _resolve_engine3d_runtime_dirs(
    resource_root: str,
    xess_dll_dir: str,
    fsr_dll_dir: str,
) -> tuple[str, str, str]:
    res_root = str(resource_root).strip() or resolve_engine3d_resource_root()
    xess_dir = str(xess_dll_dir).strip()
    fsr_dir = str(fsr_dll_dir).strip()
    if res_root:
        engine_res = Path(res_root) / "resources" / "engine3d"
        if not xess_dir and (engine_res / "xess3").is_dir():
            xess_dir = str((engine_res / "xess3").resolve())
        if not fsr_dir and (engine_res / "fsr3").is_dir():
            fsr_dir = str((engine_res / "fsr3").resolve())
    return res_root, xess_dir, fsr_dir


# =============================================================================
# 1. IDmxTransport Adapter (Single Hardware Output Boundary `_send_to_hw`)
# =============================================================================


class NativeDmxTransport:
    """Single hardware DMX transmission boundary implementing `IDmxTransport`.

    Enforces that every outgoing hardware frame routes strictly through private
    `_send_to_hw(universe, data)` to configured `IOutputSink` instances created
    via `IOutputTransportRegistry` (or injected sinks).
    """

    def __init__(
        self,
        *,
        registry: IOutputTransportRegistry | None = None,
        sinks: Mapping[int, Sequence[IOutputSink]] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._registry = registry
        self._routes: tuple[OutputUniverseRoute, ...] = ()
        self._sinks_by_universe: dict[int, list[IOutputSink]] = {}
        self._all_sinks: list[IOutputSink] = []
        self._last_sent: dict[int, bytes] = {}
        self._closed = False
        if sinks:
            for uni, sink_seq in sinks.items():
                bucket = self._sinks_by_universe.setdefault(int(uni), [])
                for sink in sink_seq:
                    bucket.append(sink)
                    if sink not in self._all_sinks:
                        self._all_sinks.append(sink)

    def _close_sinks_locked(self) -> None:
        for sink in self._all_sinks:
            try:
                sink.close()
            except Exception:
                logger.exception("Error closing DMX output sink %r", sink)
        self._all_sinks.clear()
        self._sinks_by_universe.clear()

    def configure_routes(self, routes: Sequence[OutputUniverseRoute]) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("NativeDmxTransport is closed")
            self._close_sinks_locked()
            self._routes = tuple(routes)
            if self._registry is None:
                return
            supported = set(self._registry.supported_protocols())
            for route in self._routes:
                if not route.enabled:
                    continue
                if route.protocol not in supported:
                    logger.debug(
                        "No output sink factory registered for protocol %r (universe=%s); keeping route inactive",
                        route.protocol,
                        route.universe,
                    )
                    continue
                sink = self._registry.create_sink(route)
                self._sinks_by_universe.setdefault(route.universe, []).append(sink)
                self._all_sinks.append(sink)

    def _send_to_hw(self, universe: int, data: bytes) -> int:
        """Authoritative single hardware send boundary inside `NativeDmxTransport`."""
        if self._closed:
            raise RuntimeError("NativeDmxTransport is closed")
        if len(data) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError(f"Expected {DMX_CHANNELS_PER_UNIVERSE} DMX bytes, got {len(data)}")
        with self._lock:
            targets = list(self._sinks_by_universe.get(universe, ()))
            if not targets and 0 in self._sinks_by_universe:
                targets = list(self._sinks_by_universe[0])
            self._last_sent[universe] = data
        sent = 0
        for sink in targets:
            sink.send_dmx(universe, data)
            sent += 1
        return sent

    def send_frame(self, frame: DmxUniverseFrame) -> None:
        self._send_to_hw(frame.universe, frame.channels)

    def send_batch(self, frames: Sequence[DmxUniverseFrame]) -> int:
        total = 0
        for frame in frames:
            total += self._send_to_hw(frame.universe, frame.channels)
        return total

    def send_keepalive(self, universes: Sequence[int]) -> int:
        total = 0
        for uni in universes:
            with self._lock:
                payload = self._last_sent.get(int(uni), ZERO_UNIVERSE_BYTES)
            total += self._send_to_hw(int(uni), payload)
        return total

    def get_statuses(self) -> tuple[SinkStatus, ...]:
        with self._lock:
            sinks = list(self._all_sinks)
        return tuple(sink.get_status() for sink in sinks)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._close_sinks_locked()

    @staticmethod
    def encode_sntc_clock(
        seconds: float,
        fps: float = 25.0,
        *,
        state: int = SNTC_STATE_PLAY,
        sender_id: bytes = SNTC_DEFAULT_SENDER_ID,
    ) -> bytes:
        """Encode 16B SNTC UDP 8405 packet via `_wubaiji_core.dmx` when available, else pure Python."""
        core = _load_core_module()
        if (
            core is not None
            and hasattr(core, "dmx")
            and state == SNTC_STATE_PLAY
            and sender_id == SNTC_DEFAULT_SENDER_ID
        ):
            fn = getattr(core.dmx, "encode_beyond_sntc", None)
            if callable(fn):
                return bytes(cast("bytes", fn(float(seconds), float(fps))))
        return encode_sntc_packet(seconds, fps, state=state, sender_id=sender_id)


# =============================================================================
# 2. IRender3DHost Adapter (Wrapping `_wubaiji_core.dx12.Dx12SessionBridge` + WB3D)
# =============================================================================


class Dx12Render3DHost:
    """`IRender3DHost` wrapping `_wubaiji_core.dx12.Dx12SessionBridge` with `"WB3D"` FlatBuffers.

    Zero JS strings! When `_wubaiji_core.dx12` is not yet built or `dll_path` is omitted,
    operates cleanly in typed headless contract mode so Phase 3 UI/services wire immediately.
    """

    def __init__(
        self,
        *,
        dll_path: str | None = "",
        bridge: Any | None = None,
        hwnd: int = 0,
        notify_hwnd: int = 0,
        notify_msg_id: int = 0,
        width: int = 1280,
        height: int = 720,
        dpi_scale: float = 1.0,
        prefer_warp: bool = False,
        enable_debug_layer: bool = False,
        headless: bool = False,
        hdr_swapchain: bool = False,
        resource_root: str = "",
        xess_dll_dir: str = "",
        fsr_dll_dir: str = "",
        scene_token: str = "main",
        eager_bridge: bool = True,
    ) -> None:
        self._lock = threading.RLock()
        self._dll_path = resolve_engine3d_dll_path() if dll_path is None else str(dll_path)
        self._scene_token = scene_token
        self._bridge: Any | None = bridge
        self._closed: bool = False
        self._visual_mode: Visual3DMode = Visual3DMode.FANTASY_AAA
        self._soft_kuwahara: bool = False
        self._env_state: dict[str, Any] = default_environment_state()
        self._command_seq: int = 0
        self._viewport: tuple[int, int, float, bool] = (width, height, dpi_scale, not headless)
        self._prefer_warp: bool = bool(prefer_warp)
        self._enable_debug_layer: bool = bool(enable_debug_layer)
        self._hdr_swapchain: bool = bool(hdr_swapchain)
        res_root, xess_dir, fsr_dir = _resolve_engine3d_runtime_dirs(resource_root, xess_dll_dir, fsr_dll_dir)
        self._resource_root: str = res_root
        self._xess_dll_dir: str = xess_dir
        self._fsr_dll_dir: str = fsr_dir

        if self._bridge is None and self._dll_path and eager_bridge:
            self._open_bridge(
                hwnd=hwnd,
                notify_hwnd=notify_hwnd,
                notify_msg_id=notify_msg_id,
                width=width,
                height=height,
                dpi_scale=dpi_scale,
                prefer_warp=prefer_warp,
                enable_debug_layer=enable_debug_layer,
                headless=headless,
                hdr_swapchain=hdr_swapchain,
                resource_root=self._resource_root,
                xess_dll_dir=self._xess_dll_dir,
                fsr_dll_dir=self._fsr_dll_dir,
            )

        if self._bridge is not None:
            self._backend_kind = RenderBackendKind.DX12_WARP if prefer_warp else RenderBackendKind.DX12_HARDWARE
        else:
            self._backend_kind = RenderBackendKind.HEADLESS_NULL

    def _open_bridge(
        self,
        *,
        hwnd: int = 0,
        notify_hwnd: int = 0,
        notify_msg_id: int = 0,
        width: int = 1280,
        height: int = 720,
        dpi_scale: float = 1.0,
        prefer_warp: bool = False,
        enable_debug_layer: bool = False,
        headless: bool = False,
        hdr_swapchain: bool = False,
        resource_root: str = "",
        xess_dll_dir: str = "",
        fsr_dll_dir: str = "",
    ) -> bool:
        if not self._dll_path:
            return False
        core = _load_core_module()
        dx12_mod = getattr(core, "dx12", None) if core is not None else None
        bridge_cls = getattr(dx12_mod, "Dx12SessionBridge", None) if dx12_mod is not None else None
        if bridge_cls is None:
            return False
        res_root, xess_dir, fsr_dir = _resolve_engine3d_runtime_dirs(resource_root, xess_dll_dir, fsr_dll_dir)
        self._resource_root = res_root
        self._xess_dll_dir = xess_dir
        self._fsr_dll_dir = fsr_dir
        bridge = bridge_cls(
            self._dll_path,
            hwnd=hwnd,
            notify_hwnd=notify_hwnd,
            notify_msg_id=notify_msg_id,
            width=width,
            height=height,
            dpi_scale=dpi_scale,
            prefer_warp=prefer_warp,
            enable_debug_layer=enable_debug_layer,
            headless=headless,
            hdr_swapchain=hdr_swapchain,
            resource_root=res_root,
            xess_dll_dir=xess_dir,
            fsr_dll_dir=fsr_dir,
        )
        self._bridge = bridge
        self._backend_kind = RenderBackendKind.DX12_WARP if prefer_warp else RenderBackendKind.DX12_HARDWARE
        # Push v2-parity initial environment (`cloud_cover=0.45`, `clouds_enabled=True`) on frame 0
        bridge.submit_command_fb(self._encode_env_locked(instant=True))
        return True

    def activate_native_bridge(
        self,
        *,
        hwnd: int = 0,
        width: int = 1280,
        height: int = 720,
        dpi_scale: float = 1.0,
        headless: bool = False,
        prefer_warp: bool | None = None,
    ) -> bool:
        """Lazily attach `_wubaiji_core.dx12.Dx12SessionBridge` to the resolved DLL & optional Win32 HWND."""
        with self._lock:
            if self._closed:
                return False
            if self._bridge is not None:
                return True
            if not self._dll_path:
                self._dll_path = resolve_engine3d_dll_path()
            if not self._dll_path:
                return False
            warp = self._prefer_warp if prefer_warp is None else bool(prefer_warp)
            return self._open_bridge(
                hwnd=hwnd,
                width=width,
                height=height,
                dpi_scale=dpi_scale,
                prefer_warp=warp,
                enable_debug_layer=self._enable_debug_layer,
                headless=headless,
                hdr_swapchain=self._hdr_swapchain,
                resource_root=self._resource_root,
                xess_dll_dir=self._xess_dll_dir,
                fsr_dll_dir=self._fsr_dll_dir,
            )

    @property
    def dll_path(self) -> str:
        return self._dll_path

    @property
    def has_native_dll(self) -> bool:
        return bool(self._dll_path) and Path(self._dll_path).is_file()

    @property
    def backend_kind(self) -> RenderBackendKind:
        return self._backend_kind

    @property
    def is_ready(self) -> bool:
        with self._lock:
            return not self._closed

    @property
    def visual_mode(self) -> Visual3DMode:
        with self._lock:
            return self._visual_mode

    @property
    def soft_kuwahara(self) -> bool:
        with self._lock:
            return self._soft_kuwahara

    @property
    def environment_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                **self._env_state,
                "art": dict(self._env_state["art"]),
                "lighting_policy": dict(self._env_state["lighting_policy"]),
            }

    def _encode_env_locked(self, *, instant: bool = False) -> bytes:
        self._command_seq += 1
        st = self._env_state
        return Wb3dWireCodec.encode_cmd_set_environment(
            visual_mode=st["visual_mode"],
            soft_kuwahara=st["soft_kuwahara"],
            hdr_preview=st["hdr_preview"],
            solar_hour=st["solar_hour"],
            day_length_seconds=st["day_length_seconds"],
            azimuth_radians=st["azimuth_radians"],
            sunlight_scale=st["sunlight_scale"],
            water_body_color=st["water_body_color"],
            cloud_cover=st["cloud_cover"],
            fog_extinction=st["fog_extinction"],
            rain_mm_h=st["rain_mm_h"],
            wind_xz=st["wind_xz"],
            snow_density=st["snow_density"],
            wetness=st["wetness"],
            gust_amplitude=st["gust_amplitude"],
            gust_period_seconds=st["gust_period_seconds"],
            atmosphere_enabled=st["atmosphere_enabled"],
            rain_enabled=st["rain_enabled"],
            water_y=st["water_y"],
            contact_splash=st["contact_splash"],
            wind_enabled=st["wind_enabled"],
            water_enabled=st["water_enabled"],
            reflection_enabled=st["reflection_enabled"],
            rain_quality=st["rain_quality"],
            clouds_enabled=st["clouds_enabled"],
            device_overlay=st["device_overlay"],
            art=st["art"],
            lighting_policy=st["lighting_policy"],
            instant=instant,
            token=self._scene_token,
            command_id=self._command_seq,
        )

    def configure_viewport(
        self,
        physical_width: int,
        physical_height: int,
        dpi_scale: float,
        *,
        visible: bool,
    ) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("Dx12Render3DHost is closed")
            self._viewport = (int(physical_width), int(physical_height), float(dpi_scale), bool(visible))
            bridge = self._bridge
        if bridge is not None:
            bridge.configure_viewport(int(physical_width), int(physical_height), float(dpi_scale), bool(visible))

    def set_visual_mode(
        self,
        mode: Visual3DMode,
        *,
        soft_kuwahara: bool = False,
        instant: bool = False,
    ) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("Dx12Render3DHost is closed")
            self._visual_mode = mode
            self._soft_kuwahara = bool(soft_kuwahara)
            self._env_state["visual_mode"] = mode
            self._env_state["soft_kuwahara"] = bool(soft_kuwahara)
            fb = self._encode_env_locked(instant=instant)
        self.submit_command_fb(fb)

    def set_environment_state(
        self,
        *,
        instant: bool = False,
        art: Mapping[str, Any] | None = None,
        lighting_policy: Mapping[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Update stored 3D environment / Look v2 / lighting state and push full `CmdSetEnvironment`."""
        with self._lock:
            if self._closed:
                raise RuntimeError("Dx12Render3DHost is closed")
            art_next = dict(self._env_state["art"])
            lp_next = dict(self._env_state["lighting_policy"])
            for key, value in kwargs.items():
                if value is None:
                    continue
                if key == "visual_mode":
                    self._visual_mode = Visual3DMode(int(value))
                    self._env_state["visual_mode"] = self._visual_mode
                elif key == "soft_kuwahara":
                    self._soft_kuwahara = bool(value)
                    self._env_state["soft_kuwahara"] = self._soft_kuwahara
                elif key == "water_reflection":
                    self._env_state["reflection_enabled"] = bool(value)
                elif key == "lighting_source":
                    apply_lighting_source_preset(lp_next, str(value))
                elif key in ENVIRONMENT_ART_KEYS:
                    art_next[key] = value
                elif key in LIGHTING_POLICY_KEYS:
                    lp_next[key] = value
                elif key in self._env_state:
                    self._env_state[key] = value
            if art is not None:
                art_next.update({k: v for k, v in art.items() if v is not None})
            if lighting_policy is not None:
                lp_next.update({k: v for k, v in lighting_policy.items() if v is not None})
            self._env_state["art"] = normalize_environment_art(art_next)
            self._env_state["lighting_policy"] = normalize_lighting_policy(lp_next)
            fb = self._encode_env_locked(instant=instant)
        self.submit_command_fb(fb)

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
    ) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("Dx12Render3DHost is closed")
            bridge = self._bridge
        if bridge is None:
            return
        flags = WUBAIJI_DMX_FLAG_NONE
        if playing:
            flags |= WUBAIJI_DMX_FLAG_PLAYING
        if authored_seconds is not None:
            flags |= WUBAIJI_DMX_FLAG_HAS_AUTHORED_SECONDS
        if is_cut:
            flags |= WUBAIJI_DMX_FLAG_IS_CUT
        if not frames:
            flags |= WUBAIJI_DMX_FLAG_HOLD_WATERMARK
        # ABI v3 `WubaijiDmxUniverseFrame.universe_id` is 0-based (1-based universe - 1)
        packed = [(max(0, int(f.universe) - 1), int(f.revision), f.channels) for f in frames]
        bridge.push_dmx_universes(
            scene_token,
            int(tick),
            int(sequence),
            1,
            0,
            0,
            float(seconds),
            float(authored_seconds if authored_seconds is not None else seconds),
            flags,
            packed,
        )

    def publish_programme_clock(
        self,
        scene_token: str,
        programme_id: str,
        revision: int,
        position_us: int,
        *,
        playing: bool,
    ) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("Dx12Render3DHost is closed")
            bridge = self._bridge
        if bridge is not None:
            safe_token = scene_token or self._scene_token or "main"
            safe_prog = programme_id or "default"
            safe_rev = max(1, int(revision))
            try:
                bridge.publish_programme_clock(
                    safe_token,
                    safe_prog,
                    safe_rev,
                    int(position_us),
                    bool(playing),
                )
            except RuntimeError:
                logger.debug(
                    "Ignoring publish_programme_clock before 3D scene configure (token=%s, prog=%s)",
                    safe_token,
                    safe_prog,
                )

    def push_spatial_poses(self, poses: Sequence[SpatialPoseOverride]) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("Dx12Render3DHost is closed")
            bridge = self._bridge
        if bridge is not None:
            raw = [(int(p.fixture_index), float(p.x), float(p.y), float(p.z), float(p.yaw_rad)) for p in poses]
            bridge.push_spatial_poses(raw)

    def push_input(
        self,
        *,
        kind: int,
        modifiers: int = 0,
        button_or_pressed: int = -1,
        buttons_or_repeat: int = 0,
        x: float = 0.0,
        y: float = 0.0,
        delta_x: float = 0.0,
        delta_y: float = 0.0,
        text_or_key: str = "",
    ) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("Dx12Render3DHost is closed")
            bridge = self._bridge
        if bridge is not None:
            bridge.push_input(
                int(kind),
                int(modifiers),
                int(button_or_pressed),
                int(buttons_or_repeat),
                float(x),
                float(y),
                float(delta_x),
                float(delta_y),
                str(text_or_key),
            )

    def submit_command_fb(self, fb_bytes: bytes) -> None:
        if not Wb3dWireCodec.has_wb3d_identifier(fb_bytes):
            raise ValueError("Command payload must be a valid 'WB3D' FlatBuffer")
        with self._lock:
            if self._closed:
                raise RuntimeError("Dx12Render3DHost is closed")
            bridge = self._bridge
        if bridge is not None:
            bridge.submit_command_fb(fb_bytes)

    def query_fb(self, req_fb_bytes: bytes) -> bytes:
        if not Wb3dWireCodec.has_wb3d_identifier(req_fb_bytes):
            raise ValueError("Query payload must be a valid 'WB3D' FlatBuffer")
        with self._lock:
            if self._closed:
                raise RuntimeError("Dx12Render3DHost is closed")
            bridge = self._bridge
        if bridge is not None:
            return bytes(bridge.query_fb(req_fb_bytes))
        decoded = Wb3dWireCodec.decode_envelope(req_fb_bytes)
        return Wb3dWireCodec.encode_reply_generic_json(
            '{"backend":"headless_null","ok":true}',
            query_id=decoded.request_id,
            ok=True,
        )

    def query_stateless_fb(self, req_fb_bytes: bytes) -> bytes:
        """Invoke stateless CPU-only `wubaiji_dx12_query_fb(NULL, ...)` via `_wubaiji_core.dx12`."""
        if not Wb3dWireCodec.has_wb3d_identifier(req_fb_bytes):
            raise ValueError("Query payload must be a valid 'WB3D' FlatBuffer")
        core = _load_core_module()
        dx12_mod = getattr(core, "dx12", None) if core is not None else None
        fn = getattr(dx12_mod, "query_dx12_stateless_fb", None) if dx12_mod is not None else None
        if callable(fn) and self._dll_path:
            return bytes(cast("bytes", fn(self._dll_path, req_fb_bytes)))
        return self.query_fb(req_fb_bytes)

    def poll_events_fb(self) -> bytes | None:
        with self._lock:
            if self._closed:
                return None
            bridge = self._bridge
        if bridge is None:
            return None
        raw = bridge.poll_events_fb()
        return bytes(raw) if raw else None

    def render_offline_frame(
        self,
        spec: OfflineRenderSpec,
        frames: Sequence[DmxUniverseFrame] = (),
    ) -> OfflineRenderFrame:
        with self._lock:
            if self._closed:
                raise RuntimeError("Dx12Render3DHost is closed")
            bridge = self._bridge
            mode = self._visual_mode
        if bridge is not None:
            px_fmt = (
                WUBAIJI_PIXEL_RGBA16_FLOAT
                if spec.pixel_format == "rgba16f"
                else (WUBAIJI_PIXEL_RGB10A2_PQ if spec.pixel_format == "rgb10a2_pq" else WUBAIJI_PIXEL_RGBA8_UNORM)
            )
            flags = WUBAIJI_OFFLINE_NONE
            if spec.advance_history:
                flags |= WUBAIJI_OFFLINE_ADVANCE_HISTORY
            if spec.pixel_format == "rgb10a2_pq":
                flags |= WUBAIJI_OFFLINE_PACK_HDR
            if spec.freeze_xess_fg:
                flags |= WUBAIJI_OFFLINE_FREEZE_XESS_FG
            packed = [(max(0, int(f.universe) - 1), int(f.revision), f.channels) for f in frames]
            pixels, stride, digest_32 = bridge.render_offline_frame(
                spec.width,
                spec.height,
                px_fmt,
                flags,
                spec.frame_index,
                spec.show_seconds,
                spec.authored_seconds,
                spec.hdr_white_nits,
                spec.hdr_peak_nits,
                packed,
            )
            px_bytes = bytes(pixels)
            expected_bpp = 8 if spec.pixel_format == "rgba16f" else 4
            if spec.pixel_format == "rgb10a2_pq" and int(stride) >= spec.width * 8:
                raise RuntimeError(
                    f"ABI pixel-format mismatch: rgb10a2_pq expects 4 BPP (row {spec.width * 4}B), got stride {stride}"
                )
            if int(stride) < spec.width * expected_bpp or len(px_bytes) < int(stride) * spec.height:
                raise RuntimeError(
                    f"Offline frame buffer mismatch for {spec.pixel_format}: stride={stride}, len={len(px_bytes)}"
                )
            sha_hex = bytes(digest_32).hex() if len(digest_32) == 32 else hashlib.sha256(px_bytes).hexdigest()
            return OfflineRenderFrame(
                width=spec.width,
                height=spec.height,
                stride_bytes=int(stride),
                pixel_format=spec.pixel_format,
                pixels=px_bytes,
                sha256_hex=sha_hex,
            )

        # Deterministic headless fallback pixel buffer
        bpp = 8 if spec.pixel_format == "rgba16f" else 4
        stride = spec.width * bpp
        seed = hashlib.sha256(f"{spec.frame_index}:{spec.show_seconds:.6f}:{int(mode)}:{len(frames)}".encode()).digest()
        row = (seed * ((stride // len(seed)) + 1))[:stride]
        px_bytes = row * spec.height
        return OfflineRenderFrame(
            width=spec.width,
            height=spec.height,
            stride_bytes=stride,
            pixel_format=spec.pixel_format,
            pixels=px_bytes,
            sha256_hex=hashlib.sha256(px_bytes).hexdigest(),
        )

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            bridge = self._bridge
            self._bridge = None
        if bridge is not None:
            bridge.close()


# =============================================================================
# 3. IUndoService Adapter (Wrapping `_wubaiji_core.io.PersistentUndoStore`)
# =============================================================================


class NativeUndoService:
    """`IUndoService` wrapping `_wubaiji_core.io.PersistentUndoStore` with pure-Python fallback."""

    def __init__(
        self,
        *,
        max_depth: int = 256,
        clock: IClock | None = None,
        native_store: Any | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._max_depth = max(2, int(max_depth))
        self._clock = clock
        self._store: Any | None = native_store
        if self._store is None:
            core = _load_core_module()
            io_mod = getattr(core, "io", None) if core is not None else None
            store_cls = getattr(io_mod, "PersistentUndoStore", None) if io_mod is not None else None
            if store_cls is not None:
                self._store = store_cls(self._max_depth)

        self._fallback = InMemoryUndoService(max_depth=self._max_depth, clock=clock)
        self._refs: list[DocumentSnapshotRef] = []
        self._doc_cache: dict[str, ProjectDocument] = {}
        self._cursor: int = -1

    @property
    def uses_native_backend(self) -> bool:
        return self._store is not None

    def _now_us(self) -> int:
        return self._clock.monotonic_us() if self._clock is not None else 0

    def capture(self, document: ProjectDocument, *, label: str = "") -> DocumentSnapshotRef:
        if self._store is None:
            return self._fallback.capture(document, label=label)
        encoded = msgspec.msgpack.encode(document)
        with self._lock:
            snap_id = str(self._store.capture_msgpack(encoded, label)) or uuid.uuid4().hex
            if self._cursor < len(self._refs) - 1:
                for evicted in self._refs[self._cursor + 1 :]:
                    self._doc_cache.pop(evicted.snapshot_id, None)
                del self._refs[self._cursor + 1 :]
            parent_rev = self._refs[self._cursor].revision if self._cursor >= 0 else None
            ref = DocumentSnapshotRef(
                snapshot_id=snap_id,
                revision=document.revision,
                parent_revision=parent_rev,
                timestamp_us=self._now_us(),
                label=label,
                patch_rev=document.patch_rev,
            )
            self._refs.append(ref)
            self._doc_cache[snap_id] = document
            if len(self._refs) > self._max_depth:
                overflow = len(self._refs) - self._max_depth
                for evicted in self._refs[:overflow]:
                    self._doc_cache.pop(evicted.snapshot_id, None)
                del self._refs[:overflow]
            self._cursor = len(self._refs) - 1
            return ref

    def push_patch(self, document: ProjectDocument, patch: UndoPatch) -> DocumentSnapshotRef:
        return self.capture(document, label=patch.label or f"patch:{patch.scope}")

    def can_undo(self) -> bool:
        if self._store is None:
            return self._fallback.can_undo()
        with self._lock:
            return self._cursor > 0

    def can_redo(self) -> bool:
        if self._store is None:
            return self._fallback.can_redo()
        with self._lock:
            return 0 <= self._cursor < len(self._refs) - 1

    def undo(self, current: ProjectDocument) -> tuple[ProjectDocument, DocumentSnapshotRef] | None:
        if self._store is None:
            return self._fallback.undo(current)
        with self._lock:
            step = self._store.undo()
            if step is None:
                return None
            snap_id, payload = step
            snap_key = str(snap_id)
            if self._cursor > 0:
                self._cursor -= 1
                ref = self._refs[self._cursor]
                cached = self._doc_cache.get(ref.snapshot_id) or self._doc_cache.get(snap_key)
                if cached is not None:
                    return cached, ref
                doc = msgspec.msgpack.decode(bytes(payload), type=ProjectDocument)
                self._doc_cache[snap_key] = doc
                return doc, ref
            doc = self._doc_cache.get(snap_key)
            if doc is None:
                doc = msgspec.msgpack.decode(bytes(payload), type=ProjectDocument)
                self._doc_cache[snap_key] = doc
            ref = DocumentSnapshotRef(
                snapshot_id=snap_key,
                revision=doc.revision,
                timestamp_us=self._now_us(),
                patch_rev=doc.patch_rev,
            )
            return doc, ref

    def redo(self, current: ProjectDocument) -> tuple[ProjectDocument, DocumentSnapshotRef] | None:
        if self._store is None:
            return self._fallback.redo(current)
        with self._lock:
            step = self._store.redo()
            if step is None:
                return None
            snap_id, payload = step
            snap_key = str(snap_id)
            if 0 <= self._cursor < len(self._refs) - 1:
                self._cursor += 1
                ref = self._refs[self._cursor]
                cached = self._doc_cache.get(ref.snapshot_id) or self._doc_cache.get(snap_key)
                if cached is not None:
                    return cached, ref
                doc = msgspec.msgpack.decode(bytes(payload), type=ProjectDocument)
                self._doc_cache[snap_key] = doc
                return doc, ref
            doc = self._doc_cache.get(snap_key)
            if doc is None:
                doc = msgspec.msgpack.decode(bytes(payload), type=ProjectDocument)
                self._doc_cache[snap_key] = doc
            ref = DocumentSnapshotRef(
                snapshot_id=snap_key,
                revision=doc.revision,
                timestamp_us=self._now_us(),
                patch_rev=doc.patch_rev,
            )
            return doc, ref

    def history(self) -> tuple[DocumentSnapshotRef, ...]:
        if self._store is None:
            return self._fallback.history()
        with self._lock:
            return tuple(self._refs)

    def clear(self) -> None:
        if self._store is None:
            self._fallback.clear()
            return
        with self._lock:
            self._store.clear()
            self._refs.clear()
            self._doc_cache.clear()
            self._cursor = -1


# =============================================================================
# 4. NativeMixerBackend & NativeTimelineBackend (`_wubaiji_core.{dmx,timeline}`)
# =============================================================================


class NativeMixerBackend:
    """`IMixerBackend` delegating to `_wubaiji_core.dmx.{DmxMixerEngine,SafetyInterlockEngine}` with fallback."""

    def __init__(
        self,
        *,
        native_mixer: Any | None = None,
        native_safety: Any | None = None,
    ) -> None:
        self._native_mixer = native_mixer
        self._native_safety = native_safety
        if self._native_mixer is None or self._native_safety is None:
            core = _load_core_module()
            dmx_mod = getattr(core, "dmx", None) if core is not None else None
            if dmx_mod is not None:
                mixer_cls = getattr(dmx_mod, "DmxMixerEngine", None)
                safety_cls = getattr(dmx_mod, "SafetyInterlockEngine", None)
                if self._native_mixer is None and mixer_cls is not None:
                    self._native_mixer = mixer_cls()
                if self._native_safety is None and safety_cls is not None:
                    self._native_safety = safety_cls()
        self._fallback = PurePythonMixerBackend()
        self._virtual_cache: dict[int, bytes] = {}
        self._physical_cache: dict[int, bytes] = {}
        self._known_unis: set[int] = set()

    @property
    def uses_native_backend(self) -> bool:
        return self._native_mixer is not None and self._native_safety is not None

    def set_idle_defaults(self, universe: int, values: bytes, mask: bytes) -> None:
        self._known_unis.add(universe)
        if self._native_mixer is not None and self._native_safety is not None:
            self._native_mixer.set_idle_defaults(universe, values, mask)
        else:
            self._fallback.set_idle_defaults(universe, values, mask)

    def set_xy_reference(self, universe: int, offsets: bytes, mask: bytes) -> None:
        self._known_unis.add(universe)
        if self._native_mixer is not None and self._native_safety is not None:
            self._native_mixer.set_xy_reference(universe, offsets, mask)
        else:
            self._fallback.set_xy_reference(universe, offsets, mask)

    def set_output_filter(self, universe: int, allow_mask: bytes | None) -> None:
        self._known_unis.add(universe)
        if self._native_mixer is not None and self._native_safety is not None:
            self._native_mixer.set_output_filter(universe, allow_mask)
        else:
            self._fallback.set_output_filter(universe, allow_mask)

    def set_grand_master(self, gain: float) -> None:
        if self._native_mixer is not None and self._native_safety is not None:
            self._native_mixer.set_grand_master(float(gain))
        else:
            self._fallback.set_grand_master(gain)

    def grand_master(self) -> float:
        if self._native_mixer is not None and self._native_safety is not None:
            return float(self._native_mixer.grand_master())
        return self._fallback.grand_master()

    def submit_layer(
        self,
        layer: DmxLayerId,
        universe: int,
        channels: bytes,
        active_mask: bytes,
        *,
        gain: float = 1.0,
        anchor: bytes | None = None,
    ) -> None:
        self._known_unis.add(universe)
        if self._native_mixer is not None and self._native_safety is not None:
            self._native_mixer.submit_layer(layer.value, universe, channels, active_mask, float(gain), anchor)
        else:
            self._fallback.submit_layer(layer, universe, channels, active_mask, gain=gain, anchor=anchor)

    def notify_clip_takeover(self, universe: int, active_mask: bytes) -> None:
        self._known_unis.add(universe)
        if self._native_mixer is not None and self._native_safety is not None:
            if hasattr(self._native_mixer, "notify_clip_takeover"):
                self._native_mixer.notify_clip_takeover(universe, active_mask)
        else:
            self._fallback.notify_clip_takeover(universe, active_mask)

    def clear_layer(self, layer: DmxLayerId, universe: int | None = None) -> None:
        if self._native_mixer is not None and self._native_safety is not None:
            self._native_mixer.clear_layer(layer.value, universe)
        else:
            self._fallback.clear_layer(layer, universe)

    def release_all(self) -> None:
        if self._native_mixer is not None and self._native_safety is not None:
            self._native_mixer.release_all()
        else:
            self._fallback.release_all()

    def _mark_native_dirty(self) -> None:
        if self._native_mixer is None:
            return
        if hasattr(self._native_mixer, "mark_all_known_dirty"):
            self._native_mixer.mark_all_known_dirty()
        if hasattr(self._native_mixer, "mark_dirty"):
            for uni in self._known_unis:
                self._native_mixer.mark_dirty(int(uni))

    def set_interlock_rules(self, rules: Sequence[SafetyInterlockRule]) -> None:
        if self._native_mixer is not None and self._native_safety is not None:
            self._native_safety.set_rules(msgspec.json.encode(list(rules)))
            self._mark_native_dirty()
        else:
            self._fallback.set_interlock_rules(rules)

    def arm_interlock(self) -> None:
        if self._native_mixer is not None and self._native_safety is not None:
            self._native_safety.arm()
            self._mark_native_dirty()
        else:
            self._fallback.arm_interlock()

    def disarm_interlock(self) -> None:
        if self._native_mixer is not None and self._native_safety is not None:
            self._native_safety.disarm()
            self._mark_native_dirty()
        else:
            self._fallback.disarm_interlock()

    def trigger_blackout(self) -> None:
        if self._native_mixer is not None and self._native_safety is not None:
            self._native_safety.trigger_blackout()
            self._mark_native_dirty()
        else:
            self._fallback.trigger_blackout()

    def reset_interlock(self) -> None:
        if self._native_mixer is not None and self._native_safety is not None:
            self._native_safety.reset()
            self._mark_native_dirty()
        else:
            self._fallback.reset_interlock()

    def interlock_state(self) -> InterlockState:
        if self._native_mixer is not None and self._native_safety is not None:
            return InterlockState(int(self._native_safety.state()))
        return self._fallback.interlock_state()

    def mix_universe(self, universe: int) -> tuple[bytes, bytes]:
        if self._native_mixer is None or self._native_safety is None:
            return self._fallback.mix_universe(universe)
        self._known_unis.add(universe)
        if hasattr(self._native_mixer, "mix_universe_with_interlock"):
            virtual_b, physical_b = self._native_mixer.mix_universe_with_interlock(
                universe,
                self._native_safety,
                False,
            )
            vb, pb = bytes(virtual_b), bytes(physical_b)
        else:
            virtual_b, physical_b = self._native_mixer.mix_universe(universe)
            vb = bytes(virtual_b)
            pb = bytes(self._native_safety.process(universe, bytes(physical_b)))
        self._virtual_cache[universe] = vb
        self._physical_cache[universe] = pb
        return vb, pb

    def mix_dirty_batch(self, universes: Sequence[int] | None = None) -> list[tuple[int, bytes, bool]]:
        if self._native_mixer is None or self._native_safety is None:
            return self._fallback.mix_dirty_batch(universes)
        uni_list = sorted({int(u) for u in universes}) if universes is not None else None
        if hasattr(self._native_mixer, "mix_dirty_batch_with_interlock"):
            raw_batch = self._native_mixer.mix_dirty_batch_with_interlock(self._native_safety, uni_list)
            out: list[tuple[int, bytes, bool]] = []
            for uni_raw, phys_b, changed in raw_batch:
                uni = int(uni_raw)
                pb = bytes(phys_b)
                self._known_unis.add(uni)
                self._physical_cache[uni] = pb
                v_snap = (
                    self._native_mixer.virtual_snapshot(uni)
                    if hasattr(self._native_mixer, "virtual_snapshot")
                    else None
                )
                if v_snap is not None:
                    self._virtual_cache[uni] = bytes(v_snap)
                out.append((uni, pb, bool(changed)))
            return out
        if uni_list is not None:
            return [(uni, self.mix_universe(uni)[1], True) for uni in uni_list]
        raw_batch = self._native_mixer.mix_dirty_batch()
        out = []
        for uni_raw, phys_b, changed in raw_batch:
            uni = int(uni_raw)
            safe_b = bytes(self._native_safety.process(uni, bytes(phys_b)))
            self._physical_cache[uni] = safe_b
            v_snap = (
                self._native_mixer.virtual_snapshot(uni) if hasattr(self._native_mixer, "virtual_snapshot") else None
            )
            if v_snap is not None:
                self._virtual_cache[uni] = bytes(v_snap)
            out.append((uni, safe_b, bool(changed)))
        return out

    def virtual_snapshot(self, universe: int) -> bytes | None:
        if self._native_mixer is None or self._native_safety is None:
            return self._fallback.virtual_snapshot(universe)
        cached = self._virtual_cache.get(universe)
        if cached is not None:
            return cached
        if hasattr(self._native_mixer, "virtual_snapshot"):
            raw = self._native_mixer.virtual_snapshot(universe)
            if raw is not None:
                vb = bytes(raw)
                self._virtual_cache[universe] = vb
                return vb
        return None

    def physical_snapshot(self, universe: int) -> bytes | None:
        if self._native_mixer is None or self._native_safety is None:
            return self._fallback.physical_snapshot(universe)
        cached = self._physical_cache.get(universe)
        if cached is not None:
            return cached
        if hasattr(self._native_mixer, "physical_snapshot"):
            raw = self._native_mixer.physical_snapshot(universe)
            if raw is not None:
                pb = bytes(raw)
                self._physical_cache[universe] = pb
                return pb
        return None

    def channel_owners(self, universe: int) -> list[list[DmxLayerId]]:
        if self._native_mixer is None or self._native_safety is None:
            return self._fallback.channel_owners(universe)
        raw = cast("list[list[str]]", self._native_mixer.channel_owners(universe))
        return [[DmxLayerId(name) for name in ch] for ch in raw]

    def known_universes(self) -> tuple[int, ...]:
        if self._native_mixer is None or self._native_safety is None:
            return self._fallback.known_universes()
        unis = set(self._known_unis)
        if hasattr(self._native_mixer, "known_universes"):
            unis.update(int(u) for u in self._native_mixer.known_universes())
        return tuple(sorted(unis))


class NativeTimelineBackend:
    """`ITimelineEvalBackend` delegating to `_wubaiji_core.timeline.TimelineEvaluator` with fallback."""

    def __init__(self, *, native_evaluator: Any | None = None) -> None:
        self._evaluator = native_evaluator
        if self._evaluator is None:
            core = _load_core_module()
            tl_mod = getattr(core, "timeline", None) if core is not None else None
            eval_cls = getattr(tl_mod, "TimelineEvaluator", None) if tl_mod is not None else None
            if eval_cls is not None:
                self._evaluator = eval_cls()
        self._fallback = PurePythonTimelineBackend()
        self._last_doc: ProjectDocument | None = None

    @property
    def uses_native_backend(self) -> bool:
        return self._evaluator is not None

    def load_document(self, document: ProjectDocument) -> None:
        prev = self._last_doc
        if (
            prev is not None
            and prev.programs is document.programs
            and prev.tracks is document.tracks
            and prev.fixtures is document.fixtures
            and prev.fixture_profiles is document.fixture_profiles
            and prev.fixture_groups is document.fixture_groups
            and prev.logical_devices is document.logical_devices
            and prev.markers is document.markers
            and prev.loop == document.loop
            and prev.metadata.current_program_id == document.metadata.current_program_id
            and prev.metadata.bpm == document.metadata.bpm
        ):
            self._last_doc = document
            return
        self._last_doc = document
        if self._evaluator is not None:
            self._evaluator.load_document_msgpack(msgspec.msgpack.encode(document))
        else:
            self._fallback.load_document(document)

    def reset_consumption(self) -> None:
        if self._evaluator is not None:
            self._evaluator.reset_consumption()
        else:
            self._fallback.reset_consumption()

    def evaluate_at(self, position_s: float) -> dict[int, tuple[bytes, bytes]]:
        if self._evaluator is None:
            return self._fallback.evaluate_at(position_s)
        if hasattr(self._evaluator, "evaluate_at_with_mask"):
            raw_masked = cast(
                "dict[int, tuple[bytes, bytes]]", self._evaluator.evaluate_at_with_mask(float(position_s))
            )
            return {int(uni): (bytes(buf), bytes(mask)) for uni, (buf, mask) in raw_masked.items()}
        raw = cast("dict[int, bytes]", self._evaluator.evaluate_at(float(position_s)))
        full_mask = bytes([1]) * DMX_CHANNELS_PER_UNIVERSE
        return {int(uni): (bytes(buf), full_mask) for uni, buf in raw.items()}

    def bake_range(
        self,
        start_s: float,
        end_s: float,
        sample_rate_hz: float,
        universes: Sequence[int] | None = None,
    ) -> tuple[dict[int, tuple[bytes, ...]], str]:
        if self._evaluator is None:
            return self._fallback.bake_range(start_s, end_s, sample_rate_hz, universes)
        uni_list = [int(u) for u in universes] if universes else None
        concat_map, sha_hex = self._evaluator.bake_range(float(start_s), float(end_s), float(sample_rate_hz), uni_list)
        step = DMX_CHANNELS_PER_UNIVERSE
        frames_by_uni: dict[int, tuple[bytes, ...]] = {}
        for uni, blob in cast("dict[int, bytes]", concat_map).items():
            raw_b = blob if isinstance(blob, bytes) else bytes(blob)
            frames_by_uni[int(uni)] = tuple(raw_b[i : i + step] for i in range(0, len(raw_b), step))
        return frames_by_uni, str(sha_hex)


@dataclass(frozen=True, slots=True)
class NativeRuntimeAdapters:
    """Bundle of L3 runtime adapters ready for direct injection into `create_application_context`."""

    capabilities: NativeCoreCapabilities
    dmx_transport: NativeDmxTransport
    render_host: Dx12Render3DHost
    undo_service: NativeUndoService
    mixer_backend: NativeMixerBackend
    timeline_backend: NativeTimelineBackend
    bake_backend_factory: Callable[[], NativeTimelineBackend]


def create_native_runtime_adapters(
    *,
    output_registry: IOutputTransportRegistry | None = None,
    dx12_dll_path: str | None = None,
    prefer_warp: bool = False,
    headless_3d: bool = True,
    eager_dx12: bool | None = None,
    max_undo_depth: int = 256,
    clock: IClock | None = None,
) -> NativeRuntimeAdapters:
    """Create all L3 native adapters cleanly with zero global mutable state."""
    should_eager = bool(dx12_dll_path) if eager_dx12 is None else bool(eager_dx12)
    return NativeRuntimeAdapters(
        capabilities=probe_native_core(),
        dmx_transport=NativeDmxTransport(registry=output_registry),
        render_host=Dx12Render3DHost(
            dll_path=dx12_dll_path,
            prefer_warp=prefer_warp,
            headless=headless_3d,
            eager_bridge=should_eager,
        ),
        undo_service=NativeUndoService(max_depth=max_undo_depth, clock=clock),
        mixer_backend=NativeMixerBackend(),
        timeline_backend=NativeTimelineBackend(),
        bake_backend_factory=NativeTimelineBackend,
    )


__all__ = [
    "WB3D_FILE_IDENTIFIER",
    "WB3D_SCHEMA_VERSION",
    "WUBAIJI_DMX_FLAG_HAS_AUTHORED_SECONDS",
    "WUBAIJI_DMX_FLAG_HOLD_WATERMARK",
    "WUBAIJI_DMX_FLAG_IS_CUT",
    "WUBAIJI_DMX_FLAG_NONE",
    "WUBAIJI_DMX_FLAG_PLAYING",
    "WUBAIJI_OFFLINE_ADVANCE_HISTORY",
    "WUBAIJI_OFFLINE_FREEZE_XESS_FG",
    "WUBAIJI_OFFLINE_NONE",
    "WUBAIJI_OFFLINE_PACK_HDR",
    "WUBAIJI_OFFLINE_RETURN_GENERATED",
    "WUBAIJI_OFFLINE_SYNC_RENDER_ONLY",
    "WUBAIJI_PIXEL_RGB10A2_PQ",
    "WUBAIJI_PIXEL_RGBA8_UNORM",
    "WUBAIJI_PIXEL_RGBA16_FLOAT",
    "CommandPayloadKind",
    "DecodedWb3dEnvelope",
    "Dx12Render3DHost",
    "EventPayloadKind",
    "NativeCoreCapabilities",
    "NativeDmxTransport",
    "NativeMixerBackend",
    "NativeRuntimeAdapters",
    "NativeTimelineBackend",
    "NativeUndoService",
    "QueryPayloadKind",
    "QueryReplyPayloadKind",
    "Wb3dWireCodec",
    "WirePayloadKind",
    "create_native_runtime_adapters",
    "probe_native_core",
    "resolve_engine3d_dll_path",
    "resolve_engine3d_resource_root",
]
