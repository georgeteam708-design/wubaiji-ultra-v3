"""Translate immutable 3D substores into WB3D replacements on a single upload worker."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PureWindowsPath
from typing import Any, Final
from urllib.parse import urlsplit

import msgspec

from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure._wb3d_wire import Wb3dWireCodec
from wubaiji.infrastructure.world_maps import piece_uri, scenery, world_key

type Row = dict[str, Any]
type Rows = tuple[Row, ...]
type Vec = tuple[float, float, float]
_ORIGIN: Final[Vec] = (0.0, 0.0, 0.0)
MAX_VIRTUAL_FILL_POINTS: Final = 8
_FORMATS: Final = frozenset((".glb", ".gltf", ".obj", ".fbx"))
_VISUALS: Final = (
    ("projector", 4, "video-projector"),
    ("waterscreen_arc", 4, "video-projector"),
    ("wall", 4, "video-wall"),
    ("drone", 1, "drone-point"),
    ("laser", 3, "laser-point"),
    ("firework", 2, "firework-point"),
    ("stage_pyro", 2, "firework-point"),
)
_DISPLAYS: Final = tuple(component for component, kind, _ in _VISUALS if kind == 4)
_FULL_SIZE_LIMIT: Final = 64


def _number(value: object, low: float, high: float) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high:
        return float(value)
    raise ValueError("invalid-number")


def _vector(value: object, low: float = -1e6, high: float = 1e6) -> Vec:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("invalid-vector")
    return _number(value[0], low, high), _number(value[1], low, high), _number(value[2], low, high)


def _flag(row: Row, key: str, default: bool = True) -> bool:
    value = row.get(key, default)
    if not isinstance(value, bool):
        raise ValueError("invalid-" + key)
    return value


def _text(value: object, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value or len(value.encode("utf8")) > limit:
        raise ValueError("invalid-text")
    return value


def local_model_path(raw: str, project_file: str | None) -> Path:
    """Resolve once per unique path in a changed model batch. No fallback to the process cwd."""
    source = _text(raw, 32768)
    if source.lower().startswith("file:"):
        parts = urlsplit(source)
        if parts.netloc or parts.query or parts.fragment:
            raise ValueError("invalid-file-uri")
        source = str(Path.from_uri("file:" + source[5:]))
    windows = PureWindowsPath(source)
    if windows.drive.startswith("\\") or ":" in str(windows)[len(windows.drive) :] or "\0" in source:
        raise ValueError("nonlocal-path")
    path = Path(source)
    if path.suffix.lower() not in _FORMATS:
        raise ValueError("unsupported-model")
    if path.is_absolute():
        resolved = path.resolve(strict=True)
    else:
        if not project_file or not Path(project_file).is_absolute() or windows.anchor or ".." in path.parts:
            raise ValueError("unanchored-path")
        base = Path(project_file).parent.resolve(strict=True)
        resolved = (base / path).resolve(strict=True)
        if not resolved.is_relative_to(base):
            raise ValueError("outside-project")
    if not resolved.is_file() or resolved.suffix.lower() not in _FORMATS:
        raise ValueError("invalid-file")
    return resolved


def import_model(
    doc: ProjectDocument, *, source: str, project_file: str | None, identity: str, position: Vec, replace: bool = False
) -> ProjectDocument:
    """Create/relink a reference, preserving existing transform, metadata and selection identity."""
    path = local_model_path(source, project_file)
    key = _text(identity, 128)
    reference = path.as_posix()
    if project_file and Path(project_file).is_absolute():
        base = Path(project_file).parent.resolve(strict=True)
        if path.is_relative_to(base):
            reference = path.relative_to(base).as_posix()
    env = doc.substores.engine3d_state
    assets = list(env.scene_assets)
    indices = [i for i, r in enumerate(assets) if r.get("id") == key]
    if any(r.get("id") == key for r in env.virtual_fill_points) or len(indices) != int(replace):
        raise ValueError("missing-or-duplicate-id")
    entry: Row = {"id": key, "component": "scene_model", "name": path.stem, "position": list(_vector(position))}
    if replace:
        entry = dict(assets[indices[0]])
        if entry.get("component", "scene_model") != "scene_model" or entry.get("locked"):
            raise ValueError("uneditable-model")
        for field in ("file", "path", "url", "file_kind", "sha256", "bytes"):
            entry.pop(field, None)
    entry.update(asset_path=reference, format=path.suffix[1:].lower())
    if replace:
        assets[indices[0]] = entry
    else:
        assets.append(entry)
    env = msgspec.structs.replace(env, scene_assets=tuple(assets))
    return msgspec.structs.replace(doc, substores=msgspec.structs.replace(doc.substores, engine3d_state=env))


def _scale(value: object) -> Vec:
    if isinstance(value, (list, tuple)):
        x, y, z = _vector(value, 1e-4, 1e4)
        if x != y or x != z:
            raise ValueError("nonuniform-scale")
    else:
        x = _number(value, 1e-4, 1e4)
    return x, x, x


def _color(row: Row) -> Vec:
    value = row.get("colorLinear", row.get("color_linear", row.get("color", (1, 1, 1))))
    if isinstance(value, str):
        # Legacy HTML colors are sRGB. Numeric WB3D colors are already linear.
        from wubaiji.infrastructure.codecs.visual_media_codec import _srgb_lin

        value = _srgb_lin(value)
    return _vector(value, 0, 1)


def _project_fills(rows: Rows) -> tuple[Rows, tuple[str, ...]]:
    fills: list[Row] = []
    seen: set[str] = set()
    issues: list[str] = []
    for i, row in enumerate(rows):
        try:
            key = _text(row.get("id"), 128)
            if key in seen:
                raise ValueError("duplicate-id")
            if not _flag(row, "enabled"):
                continue
            if len(fills) >= MAX_VIRTUAL_FILL_POINTS:
                raise ValueError("fill-limit")
            fills.append(
                {
                    "id": key,
                    "position": _vector(row.get("position", _ORIGIN)),
                    "color": _color(row),
                    "intensity": _number(row.get("intensity", 1), 0, 10000),
                    "range_m": _number(row.get("range_m", row.get("rangeMeters", 15)), 0.01, 10000),
                    "enabled": True,
                }
            )
            seen.add(key)
        except (ValueError, OverflowError) as exc:
            issues.append(f"fill[{i}] {exc}")
    return tuple(fills), tuple(issues)


def _model(row: Row, project_file: str | None, cache: dict[str, str | None]) -> Row:
    raw = next((row.get(k) for k in ("asset_path", "file", "path", "url") if row.get(k)), None)
    source = _text(raw, 32768)
    if source not in cache:
        cache[source] = None
        cache[source] = local_model_path(source, project_file).as_uri()
    if cache[source] is None:
        raise ValueError("unresolved-path")
    return {"asset_path": cache[source], "scale": _scale(row.get("scale", 1)), "locked": _flag(row, "locked", False)}


@lru_cache(maxsize=4)
def _calibration_card(*, waterscreen: bool, compact: bool) -> str:
    """Generate a fixed 16:9 alignment target. Never forward project-supplied media or JSON."""
    scale = 1 if compact else 4
    width, height = 32 * scale, 18 * scale
    ink = bytes((12, 28, 48, 255))
    grid = bytes((34, 91, 117, 255))
    edge = bytes((92, 219, 246, 255))
    marker = bytes((255, 159, 64, 255))
    ring = bytes((238, 249, 252, 255))
    pixels = bytearray()
    inner, outer = (11 * scale - 2) ** 2, (11 * scale + 2) ** 2
    for y in range(height):
        for x in range(width):
            # Double coordinates keep the centre between pixels on both axes.
            dx, dy = abs(2 * x + 1 - width), abs(2 * y + 1 - height)
            color = grid if dx % (8 * scale) == 1 or dy % (8 * scale) == 1 else ink
            if dx >= width - 2 or dy >= height - 2:
                color = edge
            if inner <= dx * dx + dy * dy <= outer:
                color = ring
            if (min(dx, dy) == 1 and max(dx, dy) <= 5 * scale) or (y < scale and dx <= 5 * scale):
                color = marker
            pixels.extend(color)
    # msgspec serializes bytes as Base64, matching the native RGBA texture reader.
    payload: Row = {"width": width, "height": height, "rgba_b64": bytes(pixels)}
    if waterscreen:
        payload.update(waterscreen_mask=True, receive_waterscreen=True, receive_ground=False)
    return msgspec.json.encode(payload).decode("ascii")


def _project_assets(rows: Rows, project_file: str | None) -> tuple[Rows, Rows, tuple[str, ...]]:
    models: list[Row] = []
    objects: list[Row] = []
    issues: list[str] = []
    paths: dict[str, str | None] = {}
    seen: set[str] = set()
    roles = {key: (kind, role) for key, kind, role in _VISUALS}
    # The wire stores one texture per display. Bound the full-size previews to ~3 MiB per snapshot.
    compact = len(rows) > _FULL_SIZE_LIMIT and sum(r.get("component") in _DISPLAYS for r in rows) > _FULL_SIZE_LIMIT
    for i, row in enumerate(rows):
        try:
            component = row.get("component", "scene_model")
            if component in ("camera", "camera_switcher"):
                continue
            key = _text(row.get("id"), 128)
            if key in seen:
                raise ValueError("duplicate-id")
            item = {
                "id": key,
                "name": _text(row.get("name") or key, 1024),
                "position": _vector(row.get("position", _ORIGIN)),
                "rotation_deg": _vector(row.get("rotation_deg", _ORIGIN)),
                "visible": _flag(row, "visible"),
            }
            if component == "landscape":
                piece = _text(row.get("piece"), 32)
                asset = "landscape:" + piece
                if asset not in paths:
                    paths[asset] = piece_uri(piece)
                models.append(
                    {**item, "asset_path": paths[asset], "scale": _scale(row.get("scale", 1)), "locked": True}
                )
            elif component == "scene_model":
                models.append({**item, **_model(row, project_file, paths)})
            elif isinstance(component, str) and component in roles:
                kind, role = roles[component]
                if component in _DISPLAYS:
                    item["params_json"] = _calibration_card(waterscreen=component == "waterscreen_arc", compact=compact)
                objects.append({**item, "kind": kind, "role": role, "water_reflection_enabled": False})
            else:
                raise ValueError("unknown-component")
            seen.add(key)
        except OSError:
            issues.append(f"asset[{i}] inaccessible-file")
        except (ValueError, OverflowError, RuntimeError) as exc:
            issues.append(f"asset[{i}] {exc}")
    return tuple(models), tuple(objects), tuple(issues)


@dataclass(frozen=True, slots=True)
class _State:
    token: str
    project: str | None
    world: str
    scene_rows: Rows
    light_rows: Rows
    models: Rows
    visuals: Rows
    fills: Rows
    asset_issues: tuple[str, ...]
    light_issues: tuple[str, ...]


class SceneSnapshotSync:
    """One per host. Serialize with rig uploads, never call from playback or timer ticks."""

    def __init__(self) -> None:
        self._last: _State | None = None

    @property
    def issues(self) -> tuple[str, ...]:
        state = self._last
        return state.asset_issues + state.light_issues if state else ()

    def push(
        self,
        document: ProjectDocument,
        *,
        project_file: str | None,
        token: str,
        command_id: int,
        submit: Callable[[bytes], object],
        configured: bool = False,
        force: bool = False,
    ) -> int:
        """Force on open/rebind/relink. A configure clears native fills only. Never cache failed submits."""
        token = _text(token, 128)
        env = document.substores.engine3d_state
        prev = self._last
        reset = force or prev is None or prev.project != project_file or prev.token != token
        world = world_key(document)
        same_assets = prev is not None and env.scene_assets is prev.scene_rows and world == prev.world
        same_fills = prev is not None and env.virtual_fill_points is prev.light_rows
        if not reset and not configured and same_assets and same_fills:
            return 0
        if prev is not None and not reset and same_assets:
            models, visuals, asset_issues = prev.models, prev.visuals, prev.asset_issues
        else:
            models, visuals, asset_issues = _project_assets(env.scene_assets, project_file)
            if world:
                try:
                    backdrop = scenery(world)
                    if any(m["id"] == backdrop["id"] for m in models):
                        asset_issues += ("world-id-conflict",)
                    else:
                        models = (backdrop, *models)
                except OSError:
                    asset_issues += ("missing-world",)
        if prev is not None and not reset and same_fills:
            fills, light_issues = prev.fills, prev.light_issues
        else:
            fills, light_issues = _project_fills(env.virtual_fill_points)
        assets_changed = reset or prev is None or prev.models != models
        fills_changed = configured or reset or prev is None or prev.fills != fills
        packets: list[bytes] = []
        if assets_changed or fills_changed:
            packets.append(
                Wb3dWireCodec.encode_cmd_set_scene_assets(
                    assets=models if assets_changed else None,
                    virtual_fill_points=fills if fills_changed else None,
                    token=token,
                    command_id=command_id,
                )
            )
        if reset or prev is None or prev.visuals != visuals:
            packets.append(
                Wb3dWireCodec.encode_cmd_set_visual_media(objects=visuals, token=token, command_id=command_id)
            )
        if any(len(b) > 64 * 1024 * 1024 for b in packets):
            raise ValueError("scene-packet-too-large")
        self._last = None
        for packet in packets:
            if submit(packet) is False:
                raise RuntimeError("scene-submit-rejected")
        self._last = _State(
            token,
            project_file,
            world,
            env.scene_assets,
            env.virtual_fill_points,
            models,
            visuals,
            fills,
            asset_issues,
            light_issues,
        )
        return len(packets)
