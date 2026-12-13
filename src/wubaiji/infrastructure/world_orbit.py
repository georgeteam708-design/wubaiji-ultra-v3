"""Temporary orbital backdrop in the existing WB3D session, independent of the project."""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from wubaiji.application.orbit_view import orbit_centers
from wubaiji.domain.enums import RenderBackendKind, Visual3DMode
from wubaiji.infrastructure._wb3d_wire import QueryPayloadKind, Wb3dWireCodec
from wubaiji.infrastructure._wb3d_wire_tables import default_environment_state
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost, resolve_engine3d_resource_root
from wubaiji.infrastructure.world_environments import WORLDS, set_stage_camera
from wubaiji.ports.services import IRender3DHost

_LOG = logging.getLogger(__name__)
_TOKEN: Final = "orbit"
_MODELS: Final = 1 << 5
_OVERLAYS: Final = (
    "showOverlays",
    "showGrid",
    "showGizmos",
    "showGuides",
    "showAxisGizmo",
    "showSelectionOutline",
    "showFrustums",
    "showFrameTiming",
)
_TOOLS: Final = ("select", "move", "rotate", "scale", "place", "cad")
_ERRORS: Final = (ValueError, OSError, RuntimeError, TypeError, LookupError, OverflowError)


def set_orbit_camera(host: IRender3DHost, pose: dict[str, Any]) -> None:
    """Apply an absolute pose to the orbital view. No orbit clock or timer lives here."""
    set_stage_camera(host, pose, token=_TOKEN)


def _assets() -> list[dict[str, Any]]:
    root = resolve_engine3d_resource_root()
    if not root:
        raise FileNotFoundError("缺少星系资源目录")
    folder = Path(root) / "assets/worlds/orbit"
    centers = orbit_centers()
    rows: list[dict[str, Any]] = [{"id": "wbj.orbit/sky", "name": "星轨", "position": (0.0, centers[0][1], 0.0)}]
    entries = (*((world.key, world.name) for world in WORLDS), ("free", "自由存档"))
    for (key, name), center in zip(entries, centers, strict=True):
        yaw = math.degrees(math.atan2(center[0], center[2])) % 360
        rows.append({"id": f"wbj.orbit/{key}", "name": name, "position": center, "rotation_deg": (0.0, yaw, 0.0)})
    for row in rows:
        path = folder / (row["id"].split("/")[-1] + ".glb")
        # Reject missing or truncated packaged models before clearing a running rig.
        with path.open("rb") as stream:
            header = stream.read(12)
        if header[:8] != b"glTF\x02\x00\x00\x00" or int.from_bytes(header[8:], "little") != path.stat().st_size:
            raise ValueError(f"损坏的星系模型 {path.name}")
        row.update(asset_path=path.resolve(strict=True).as_uri(), locked=True, visible=True, scale=(1.0,) * 3)
    return rows


def _inspect(host: IRender3DHost) -> dict[str, Any]:
    raw = host.query_fb(Wb3dWireCodec.encode_query(QueryPayloadKind.QUERY_INSPECT))
    if not raw and host.backend_kind == RenderBackendKind.HEADLESS_NULL:
        return {}
    reply = Wb3dWireCodec.decode_envelope(raw)
    if not reply.ok:
        raise RuntimeError(reply.error_message)
    state = json.loads(reply.data["json_utf8"])
    if not isinstance(state, dict):
        raise ValueError("无法读取原生视口设置")
    return state


def orbit_progress(host: IRender3DHost) -> tuple[int, int, int] | None:
    """Read (pending, failed, loaded) on demand, without draining render events."""
    if not host.is_ready:
        return None
    try:
        assets = _inspect(host)["sceneAssets"]
        counts = assets["loading"], assets["failed"], assets["models"]
        if all(type(value) is int and value >= 0 for value in counts):
            return counts
    except _ERRORS:
        _LOG.debug("星系模型进度暂不可用", exc_info=True)
    return None


def _restore_tools(state: dict[str, Any], category_mask: int | None) -> bytes:
    overlays = state.get("viewportUx", {}).get("overlays", {})
    mask = sum(1 << bit for bit, key in enumerate(_OVERLAYS) if overlays.get(key, bit != 7))
    tool = state.get("tool", {}).get("tool", "select")
    if state.get("viewMode", {}).get("mode") == "cad":
        tool = "cad"
    safe = state.get("safeFrame", {})
    return Wb3dWireCodec.encode_cmd_set_viewport_tools(
        token="main",
        tool=_TOOLS.index(tool) if tool in _TOOLS else 0,
        overlays_mask=mask,
        names_visible=state.get("names", False),
        live_mode=state.get("liveMode", True),
        safe_frame={
            "enabled": safe.get("enabled", False),
            "aspect_ratio": safe.get("targetAspect", 16 / 9),
            "opacity": safe.get("passepartoutAlpha", 0.55),
        },
        category_visibility_mask=category_mask,
    )


@dataclass(frozen=True, slots=True)
class OrbitLighting:
    """Camera-relative moonlight in orbit only. Angles are in radians."""

    visual_mode: Visual3DMode = Visual3DMode.ANIME_GENSHIN
    solar_hour: float = 21.75
    sunlight_scale: float = 4.5
    # At 21:45 WB3D's lunar arc adds 0.802 radians, placing the key 20° from +X.
    azimuth_radians: float = -0.453

    def encode_environment(self) -> bytes:
        return Wb3dWireCodec.encode_cmd_set_environment(
            token=_TOKEN,
            instant=True,
            visual_mode=self.visual_mode,
            solar_hour=self.solar_hour,
            sunlight_scale=self.sunlight_scale,
            azimuth_radians=self.azimuth_radians,
            water_enabled=False,
            reflection_enabled=False,
            contact_splash=False,
            clouds_enabled=False,
            cloud_cover=0.0,
            rain_enabled=False,
            device_overlay=False,
            art={
                "sky": True,
                "stars": True,
                "moon": False,
                "aurora": False,
                "weather": False,
                "ocean": False,
                "aerial": False,
            },
        )


def _orbit_packets(rows: list[dict[str, Any]], category_mask: int | None, lighting: OrbitLighting) -> tuple[bytes, ...]:
    # A token change clears device simulations, live effects, selection, point layout,
    # library ghosts and visual media. Hide the user's guide data without deleting it.
    return (
        Wb3dWireCodec.encode_cmd_configure_scene(token=_TOKEN, show_idle=False),
        Wb3dWireCodec.encode_cmd_set_viewport_tools(
            token=_TOKEN,
            tool=0,
            cancel_tool=True,
            overlays_mask=0,
            names_visible=False,
            clear_hover_preview=True,
            live_mode=True,
            safe_frame={"enabled": False},
            category_visibility_mask=_MODELS if category_mask is not None else None,
        ),
        lighting.encode_environment(),
        # SceneAssetManager queues new geometry from an unordered map. Submit the
        # sky first so its decode starts first. The full snapshot reuses its entry.
        Wb3dWireCodec.encode_cmd_set_scene_assets(token=_TOKEN, assets=rows[:1]),
        Wb3dWireCodec.encode_cmd_set_scene_assets(token=_TOKEN, assets=rows, virtual_fill_points=()),
    )


def _projection(state: dict[str, Any]) -> tuple[bytes, bytes] | None:
    # WB3D's orthographic override survives a perspective pose. An export camera
    # locked to the viewport would otherwise record the orbit while it rotates.
    ux = state.get("viewportUx", {})
    ortho = bool(ux.get("orthoOverride"))
    locked = bool(ux.get("exportCameraView") and ux.get("lockCameraToView"))
    if not ortho and not locked:
        return None
    return (
        Wb3dWireCodec.encode_cmd_set_camera(token=_TOKEN, toggle_ortho=ortho, lock_to_view=False if locked else None),
        Wb3dWireCodec.encode_cmd_set_camera(
            token="main",
            toggle_ortho=ortho,
            pose=state["camera"] if locked else None,
            lock_to_view=True if locked else None,
        ),
    )


class OrbitScene:
    """Enter after suspending scene uploads. Resume a forced project sync after leave()."""

    def __init__(
        self, host: IRender3DHost, *, category_mask: int | None = None, lighting: OrbitLighting = OrbitLighting()
    ) -> None:
        self._host = host
        self._category_mask = category_mask
        self._lighting = lighting
        self._restore: tuple[bytes, ...] = ()
        self._active = False

    @property
    def active(self) -> bool:
        return self._active

    def set_camera(self, pose: dict[str, Any]) -> None:
        """The native shader tracks the camera. Reapplying the environment would reset temporal history."""
        if not self._active:
            return
        yaw = float(pose.get("yaw", pose.get("yaw_radians", 0.0)))
        if not math.isfinite(yaw):
            raise ValueError("星系相机方向必须为有限值")
        set_orbit_camera(self._host, pose)

    def enter(self) -> bool:
        if self._active:
            return True
        host = self._host
        if not host.is_ready or (
            isinstance(host, Dx12Render3DHost) and host.backend_kind == RenderBackendKind.HEADLESS_NULL
        ):
            return False
        if self._restore and not self.leave():
            return False
        try:
            packets = _orbit_packets(_assets(), self._category_mask, self._lighting)
            # Raw commands keep the project-facing environment cache untouched.
            env = getattr(host, "environment_state", None) or default_environment_state()
            state = _inspect(host)
            projection = _projection(state)
            self._restore = (
                Wb3dWireCodec.encode_cmd_configure_scene(token="main", show_idle=False),
                Wb3dWireCodec.encode_cmd_set_environment(token="main", instant=True, **env),
                _restore_tools(state, self._category_mask),
            )
            for packet in packets:
                host.submit_command_fb(packet)
            if projection:
                host.submit_command_fb(projection[0])
                self._restore += (projection[1],)
            self._active = True
            return True
        except _ERRORS:
            _LOG.warning("星系预览初始化失败", exc_info=True)
            self.leave()
            return False

    def leave(self) -> bool:
        self._active = False
        if not self._restore:
            return True
        pending = []
        for packet in self._restore:
            try:
                self._host.submit_command_fb(packet)
            except _ERRORS:
                _LOG.warning("星系预览退出时无法恢复视口", exc_info=True)
                pending.append(packet)
        # Retrying disposal must never replay a successful projection toggle.
        self._restore = tuple(pending)
        return not pending
