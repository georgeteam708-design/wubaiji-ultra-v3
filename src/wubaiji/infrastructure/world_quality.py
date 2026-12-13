"""Local graphics overrides for the active WB3D stage. No project or device writes."""

from __future__ import annotations

import json
import logging
import struct
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields, replace
from types import MappingProxyType
from typing import Any, Final

import msgspec

from wubaiji.domain.enums import RenderBackendKind
from wubaiji.infrastructure._wb3d_wire import (
    QueryPayloadKind,
    QueryReplyPayloadKind,
    Wb3dWireCodec,
    WirePayloadKind,
)
from wubaiji.ports.services import IRender3DHost

_LOG = logging.getLogger(__name__)
_INSPECT: Final = Wb3dWireCodec.encode_query(QueryPayloadKind.QUERY_INSPECT)
_ERRORS: Final = (OSError, RuntimeError, ValueError, TypeError, LookupError, OverflowError, struct.error)
# engine3d.fbs UpscaleMode. The preview renderer applies SMAA independently of spatial scaling.
_MODES: Final = MappingProxyType({"native": 0, "auto": 1, "fsr1": 4})
_TIERS: Final = MappingProxyType({"performance": 1, "balanced": 2, "quality": 3, "ultra_quality": 4})
RENDER_SCALES: Final = (50, 67, 75, 85, 100)


@dataclass(frozen=True, slots=True)
class WorldQuality:
    """The complete set of user-adjustable stage settings. No hardware-specific promises."""

    aa: str = "native"
    bloom: bool = True
    shadows: bool = True
    ssr: bool = True
    reflection: bool = True
    splash: bool = True
    rain: bool = True
    scale: int = 100

    @property
    def preset(self) -> str:
        # An inactive manual percentage has no bearing on automatic or fixed FSR scaling.
        active = self if self.aa == "native" or self.scale == 100 else replace(self, scale=100)
        return next((name for name, preset in QUALITY_PRESETS.items() if active == preset), "custom")

    def to_dict(self) -> dict[str, str | bool | int]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: object) -> WorldQuality | None:
        """Invalid or incomplete overrides leave the map in control."""
        # Older profiles had all seven graphics fields but no manual scale.
        if not isinstance(data, Mapping) or not all(f.name in data or f.name == "scale" for f in fields(cls)):
            return None
        try:
            settings = msgspec.convert(data, type=cls)
        except msgspec.ValidationError:
            return None
        return settings if settings.aa in _MODES and 50 <= settings.scale <= 100 else None


QUALITY_PRESETS: Final[Mapping[str, WorldQuality]] = MappingProxyType(
    {
        "performance": WorldQuality(
            aa="fsr1", bloom=False, shadows=False, ssr=False, reflection=False, splash=False, rain=False
        ),
        "balanced": WorldQuality(aa="auto", shadows=False, ssr=False),
        "quality": WorldQuality(),
    }
)


@dataclass(frozen=True, slots=True)
class QualitySnapshot:
    """Retain exact restore values, including engine settings outside the three menu choices."""

    quality: WorldQuality
    live_performance: bool
    cad: bool
    mode: str
    scale: float
    sharpness: float
    hdr: bool
    frame_gen: str
    rain_quality: int
    render_size: tuple[int, int] | None = None
    output_size: tuple[int, int] | None = None
    frame_count: int = 0


class _RenderSettings(msgspec.Struct, rename="camel"):
    bloom: bool
    ssr_enabled: bool
    upscale_mode: str
    render_scale: float
    live_performance_mode: bool = False
    fixture_spot_shadow: bool | None = None


class _Profile(msgspec.Struct):
    requested_fg_mode: str
    rcas_sharpness: float
    upscale_mode: str = ""


class _Display(msgspec.Struct):
    active: bool


class _Inspect(msgspec.Struct):
    backend: str
    quality: _RenderSettings
    hdr: _Display
    b390_framegen: _Profile
    view_mode: dict[str, str] = msgspec.field(name="viewMode", default_factory=dict)
    total_frames: int = msgspec.field(name="totalFrames", default=0)
    intel_platform: dict[str, Any] = msgspec.field(name="intelPlatform", default_factory=dict)


def _frame_size(state: _Inspect, name: str) -> tuple[int, int] | None:
    # Before the first frame the upscaler reports placeholder 1x1 targets. The
    # physical viewport and monitor extents are independent of these render targets.
    size = state.intel_platform.get(name)
    if state.total_frames <= 0 or not isinstance(size, list) or len(size) != 2:
        return None
    if not all(type(value) is int and value > 0 for value in size) or size == [1, 1]:
        return None
    return size[0], size[1]


def _inspect(host: IRender3DHost) -> _Inspect | None:
    reply = Wb3dWireCodec.decode_envelope(host.query_fb(_INSPECT))
    if (
        not reply.ok
        or reply.request_id != 1
        or reply.payload_kind != WirePayloadKind.ENGINE_QUERY_REPLY
        or reply.inner_kind != QueryReplyPayloadKind.REPLY_GENERIC_JSON
    ):
        return None
    state = msgspec.json.decode(reply.data["json_utf8"], type=_Inspect)
    return state if state.backend == "native_cpp_dx12" else None


def _available(host: IRender3DHost) -> bool:
    return host.is_ready and host.backend_kind in (RenderBackendKind.DX12_HARDWARE, RenderBackendKind.DX12_WARP)


def snapshot_quality(host: IRender3DHost | None, fallback: WorldQuality | None = None) -> QualitySnapshot | None:
    """Read once on entering the options, or once after a new map has finished loading."""
    if host is None or not _available(host):
        return None
    try:
        state = _inspect(host)
        env = getattr(host, "environment_state", None)
        if state is None or not isinstance(env, Mapping):
            return None
        render, profile = state.quality, state.b390_framegen
        mode = profile.upscale_mode or render.upscale_mode
        if mode == "auto_drs":
            mode = "auto"
        if mode not in _MODES and mode not in _TIERS:
            return None
        # The current ABI exposes a shadow draw flag, which can be false for an empty
        # stage. Only the last requested setting is a reliable fallback for this switch.
        shadows = render.fixture_spot_shadow
        rain = int(env.get("rain_quality", 1))
        cad = state.view_mode.get("mode") == "cad"
        # CAD renders at full size regardless of the saved manual scale. A mode
        # change is acknowledged before the first corresponding frame arrives.
        scale = render.render_scale
        if mode == "native" and fallback and fallback.aa == mode and scale == 1.0 and (cad or not state.total_frames):
            scale = fallback.scale / 100.0
        quality = WorldQuality(
            aa=mode if mode in _MODES else "auto",
            bloom=render.bloom,
            shadows=(fallback or WorldQuality()).shadows if shadows is None else shadows,
            ssr=render.ssr_enabled,
            reflection=bool(env.get("reflection_enabled", True)),
            splash=bool(env.get("contact_splash", True)),
            rain=rain > 0,
            scale=round(100 * scale) if mode == "native" else 100,
        )
        return QualitySnapshot(
            quality=quality,
            live_performance=render.live_performance_mode,
            cad=cad,
            mode=mode,
            scale=scale,
            sharpness=profile.rcas_sharpness,
            hdr=state.hdr.active,
            frame_gen=profile.requested_fg_mode,
            rain_quality=rain,
            render_size=_frame_size(state, "renderResolution"),
            output_size=_frame_size(state, "outputResolution"),
            frame_count=state.total_frames,
        )
    except _ERRORS:
        _LOG.debug("Cannot inspect WB3D stage quality", exc_info=True)
        return None


def _command(quality: WorldQuality, snapshot: QualitySnapshot, *, restoring: bool) -> bytes:
    # CmdSetQuality also writes HDR, sharpening and frame generation. Preserve the
    # requested mode even if the current device is running its fallback path.
    mode = snapshot.mode if restoring else quality.aa
    # Only Native reads manual_scale_. AutoDrs owns its scale and Fsr1 uses 77%.
    scale = snapshot.scale if restoring else quality.scale / 100.0
    profile = {
        "bloom": quality.bloom,
        "fixtureSpotShadow": quality.shadows,
        "ssrEnabled": quality.ssr,
        "fg_mode": snapshot.frame_gen,
    }
    return Wb3dWireCodec.encode_cmd_set_quality(
        {
            "upscale_mode": 2 if mode in _TIERS else _MODES[mode],
            "xess_quality": _TIERS.get(mode, 2),
            "render_scale": scale if mode == "native" else 1.0,
            "hdr_display_enabled": snapshot.hdr,
            "rcas_sharpness": snapshot.sharpness,
            "frame_gen_enabled": snapshot.frame_gen != "off",
            "b390_profile_json": json.dumps(profile, separators=(",", ":")),
        },
        token="main",
    )


def _environment(host: IRender3DHost, quality: WorldQuality, rain: int) -> None:
    patch = {"reflection_enabled": quality.reflection, "contact_splash": quality.splash, "rain_quality": rain}
    current = getattr(host, "environment_state", {})
    if any(current.get(key) != value for key, value in patch.items()):
        host.set_environment_state(instant=True, **patch)


def restore_quality(host: IRender3DHost | None, snapshot: QualitySnapshot | None) -> bool:
    """Undo just the quality override. Keep live weather, selection and playback state."""
    if host is None or snapshot is None or not _available(host):
        return False
    restored = True
    try:
        host.submit_command_fb(_command(snapshot.quality, snapshot, restoring=True))
    except _ERRORS:
        _LOG.warning("Could not restore WB3D quality", exc_info=True)
        restored = False
    try:
        _environment(host, snapshot.quality, snapshot.rain_quality)
    except _ERRORS:
        _LOG.warning("Could not restore WB3D water and precipitation quality", exc_info=True)
        restored = False
    return restored


def apply_quality(host: IRender3DHost | None, quality: WorldQuality, snapshot: QualitySnapshot | None = None) -> bool:
    """Apply to the stage only. Reuse the opening snapshot while previewing multiple edits."""
    if host is None or not _available(host) or quality.aa not in _MODES:
        return False
    if quality.aa == "native" and not 50 <= quality.scale <= 100:
        return False
    baseline = snapshot or snapshot_quality(host)
    if baseline is None:
        return False
    try:
        host.submit_command_fb(_command(quality, baseline, restoring=False))
        _environment(host, quality, int(quality.rain))
    except _ERRORS:
        _LOG.warning("Failed to apply WB3D stage quality, restoring previous settings", exc_info=True)
        restore_quality(host, baseline)
        return False
    return True
