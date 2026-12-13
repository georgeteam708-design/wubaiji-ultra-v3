"""Snapshot a project for local Godot playback without starting a transport or a viewport.

Schema 1 uses right-handed glTF metres and a frame-major stream of water/R/G/B
bytes in fixture order. msgspec emits Base64 for Godot's Marshalls.base64_to_raw.
"""

from __future__ import annotations

import hashlib
import math
import os
from dataclasses import asdict, dataclass
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Final

import msgspec

from wubaiji.application.playback_service import PlaybackService
from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, ZERO_UNIVERSE_BYTES
from wubaiji.domain.project import ProjectDocument

from ._godot_arrangement import arrangement
from ._godot_audio import soundtrack
from ._godot_models import validate_model
from ._godot_motion import Motion
from ._godot_vault import vault
from .godot_cues import revision
from .native_adapters import NativeTimelineBackend
from .scene_rig import build_scene_fixtures
from .scene_snapshot import _number, _project_assets, _project_fills, _vector
from .world_environments import WORLDS
from .world_maps import scenery, world_key

type _Row = dict[str, Any]

_MAX_FRAMES: Final = 108_000
_MAX_SAMPLE_BYTES: Final = 32 * 1024 * 1024
_MAX_INSTANCES: Final = 8192
_MAX_STAGE_BYTES: Final = 100 * 1024 * 1024  # Same cap as the local reader in game/stage.gd.


class StageCapacityError(ValueError):
    """A fixed, user-facing capacity reason. Never include filenames or user content."""


# Two sentinel bytes avoid testing for absent channels on each frame.
_OFF: Final = DMX_CHANNELS_PER_UNIVERSE
_FULL: Final = _OFF + 1
_DARK: Final = ZERO_UNIVERSE_BYTES + b"\x00\xff"
type _Head = tuple[int, int, int, int, int]


def _heads(channels: dict[str, list[int]]) -> tuple[_Head, ...]:
    """Group repeated lamp components by occurrence, matching the WB3D fixture decoder."""
    result = []
    for i in range(max((len(channels.get(code, ())) for code in ("R", "G", "B", "W", "dimmer")), default=0)):

        def select(code: str, default: int, index: int = i) -> int:
            slots = channels.get(code)
            return slots[index] if slots and index < len(slots) else default

        red, green, blue, white = (select(code, _OFF) for code in "RGBW")
        if red == green == blue == white == _OFF:
            white = _FULL  # Dimmer-only head.
        result.append((red, green, blue, white, select("dimmer", _FULL)))
    return tuple(result)


@dataclass(slots=True)
class _Feed:
    universe: int
    pump: tuple[int, ...]
    valve: tuple[int, ...]
    gate: int
    ranges: list[list[int]]
    sources: tuple[int, ...]
    loss: float
    decay: float
    heads: tuple[_Head, ...]
    output: int | None
    pressure: float = 0.0

    def sample(self, data: bytes, feeds: list[_Feed], target: bytearray, start: int) -> None:
        pump = data[self.pump[0]] if len(self.pump) == 1 else max(data[i] for i in self.pump)
        valve = data[self.valve[0]] if len(self.valve) == 1 else max(data[i] for i in self.valve)
        pressure = pump * valve / 255
        if self.sources:
            # Parallel feeds combine pressure without exceeding one full-scale channel.
            remaining = math.prod(1 - feeds[i].pressure / 255 for i in self.sources)
            demand = pressure if self.valve[0] == _FULL else valve
            pressure = max((1 - remaining) * (1 - self.loss) * demand, self.pressure * (1 - self.decay))
        if self.gate >= 0 and not any(lo <= data[self.gate] <= hi for lo, hi in self.ranges):
            pressure = 0
        self.pressure = pressure
        if self.output is None:
            return
        offset = start + self.output
        target[offset] = round(pressure)
        if not self.heads:
            return
        if len(self.heads) == 1:
            r, g, b, w, d = self.heads[0]
            if w == _OFF and d == _FULL:
                target[offset + 1] = data[r]
                target[offset + 2] = data[g]
                target[offset + 3] = data[b]
                return
        for r, g, b, w, d in self.heads:
            for i, ch in enumerate((r, g, b), 1):
                light = ((data[ch] + data[w]) * data[d] + 127) // 255
                target[offset + i] = max(target[offset + i], min(255, light))


@dataclass(frozen=True, slots=True)
class _Rig:
    fixtures: list[_Row]
    devices: list[_Row]
    feeds: list[_Feed]
    order: tuple[int, ...]
    motion: Motion


def _feed(row: _Row, spec: _Row, water: _Row, output: int | None) -> _Feed:
    channels: dict[str, list[int]] = {}
    for high, _fine, kind in spec["channels"]:
        # Motion decodes the fine channels for motor axes separately.
        channels.setdefault(kind, []).append(high)
    valve = tuple(channels.get(water.get("valve", "valve"), [_FULL]))
    pump = tuple(channels.get(water.get("pump", "pump"), [_OFF if valve[0] == _FULL else _FULL]))
    gate = channels.get(water["gate"], [_OFF])[-1] if water.get("gate") else -1
    return _Feed(
        row["universe"],
        pump,
        valve,
        gate,
        water.get("open", []),
        (),
        _number(row.get("pipe_loss", 0), 0, 1),
        _number(row.get("check_valve_decay", 0), 0, 1),
        _heads(channels),
        output,
    )


def _rig(document: ProjectDocument) -> _Rig:
    motion = Motion()
    rows = build_scene_fixtures(document)
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("设备编号重复")
    devices: list[_Row] = []
    fixtures: list[_Row] = []
    feeds: list[_Feed] = []
    by_id: dict[str, int] = {}
    upstream: list[tuple[str, ...]] = []
    for row in rows:
        spec = msgspec.json.decode(row["spec_json"])
        water = spec.get("water", {})
        has_pump = any(c[2] == "pump" for c in spec["channels"])
        role = water.get("role", "pump" if has_pump else "none")
        metadata = {
            "id": row["id"],
            "name": row["name"],
            "position": _vector(row["anchor"]),
            "rotation_deg": _vector(row["rotation_deg"]),
            "family": row["family"],
            "role": role,
            "device_library_id": row["device_library_id"],
        }
        if "lamp_mount" in row:
            metadata["lamp_mount"] = row["lamp_mount"]
        if role == "airburst":
            # Match the native rig decoder. Absence keeps legacy playback,
            # while an explicit zero refill means the next shot need not wait.
            if "shot" in water:
                metadata["shot_seconds"] = max(1e-5, _number(water["shot"], 0, 1e6))
            if "refill" in water:
                metadata["refill_seconds"] = _number(water["refill"], 0, 1e6)
        output = None
        if role not in ("pump", "none"):
            output = 4 * len(fixtures)
            metadata.update(
                {
                    "max_height_m": _number(water.get("height", 3.0), 0, 1e6),
                    "nozzle_radius_m": _number(water.get("nozzle_radius_m", 0.04), 0, 1e6),
                    "nozzle_radius_authored": bool(row.get("nozzle_radius_authored", False)),
                }
            )
            fixtures.append(metadata)
        else:
            devices.append(metadata)
        feed = _feed(row, spec, water, output)
        motion.add(metadata, row["universe"], spec, feed.heads, nozzle=output is not None)
        if water or has_pump:
            by_id[row["id"]] = len(feeds)
            feeds.append(feed)
            upstream.append(tuple(row.get("water_input_ids", ())))
    graph = TopologicalSorter[int]()
    for index, feed in enumerate(feeds):
        try:
            feed.sources = tuple(by_id[key] for key in upstream[index])
        except KeyError as exc:
            raise ValueError("喷泉的上游设备缺失") from exc
        graph.add(index, *feed.sources)
    try:
        order = tuple(graph.static_order())
    except CycleError as exc:
        raise ValueError("供水连接形成循环") from exc
    return _Rig(fixtures, devices, feeds, order, motion)


def _show(document: ProjectDocument, fps: int | None, start_s: float, duration_s: float | None) -> _Row:
    rig = _rig(document)
    length = PlaybackService.compute_duration(document)
    if not math.isfinite(start_s) or not 0 <= start_s <= length or (start_s == length and length > 0):
        raise ValueError("起点超出节目范围")
    if duration_s is not None and (not math.isfinite(duration_s) or duration_s <= 0):
        raise ValueError("片段时长必须大于零")
    duration = length - start_s if duration_s is None else min(duration_s, length - start_s)
    stride = 4 * len(rig.fixtures)
    widths = (stride, *rig.motion.strides)
    limit = min(_MAX_FRAMES, _MAX_SAMPLE_BYTES // max(1, *widths), (48 << 20) // max(1, sum(widths)))
    if fps is None:
        fps = next((rate for rate in range(30, 4, -1) if not any(widths) or duration <= limit / rate), 0)
        if not fps:
            raise StageCapacityError("最低采样率 5 帧/秒仍超出预算，请缩短当前节目或拆分工程后重试")
    if any(widths) and duration > limit / fps:
        raise StageCapacityError("节目超出 108000 帧或采样预算，请降低采样率或缩短节目")
    count = max(1, min(limit, math.ceil(duration * fps))) if any(widths) else 1
    samples = bytearray(stride * count)
    streams, writer = rig.motion.prepare(count)
    if any(widths):
        playback = PlaybackService(backend=NativeTimelineBackend())
        playback.load_project(document)
        for frame in range(count):
            values = playback.evaluate_at(start_s + frame / fps)
            packets = {u: packet.channels + b"\x00\xff" for u, packet in values.items()}
            start = frame * stride
            for index in rig.order:
                feed = rig.feeds[index]
                feed.sample(packets.get(feed.universe, _DARK), rig.feeds, samples, start)
            if writer:
                writer.append(frame, packets, _DARK, frame == count - 1)
    for i, fixture in enumerate(rig.fixtures):
        fixture["active"] = any(samples[4 * i :: stride])
    return {
        "fixtures": rig.fixtures,
        "devices": rig.devices,
        "duration": duration,
        "start_s": start_s,
        "fps": fps,
        "frame_count": count,
        "samples": samples,
        **streams,
    }


def _stage(document: ProjectDocument, project_file: str | None) -> _Row:
    env = document.substores.engine3d_state
    if max(len(document.fixtures), len(env.scene_assets), len(env.virtual_fill_points)) > _MAX_INSTANCES:
        raise StageCapacityError("单类场景对象超过 8192 个，请拆分场景后重试")
    visible = tuple(row for row in env.scene_assets if row.get("visible") is not False)
    models, visuals, errors = _project_assets(visible, project_file)
    fills, lights = _project_fills(env.virtual_fill_points)
    if errors or lights:
        raise ValueError("场景对象缺失或无效 · " + (errors or lights)[0])
    worlds = [{**asdict(world), "path": Path.from_uri(scenery(world.key)["asset_path"]).as_posix()} for world in WORLDS]
    instances = []
    checked: set[Path] = set()
    for model in models:
        path = Path.from_uri(model.pop("asset_path"))
        if path not in checked:
            validate_model(path)
            checked.add(path)
        instances.append({**model, "path": path.as_posix()})
    name = document.metadata.name.strip()
    if project_file and name.casefold() in ("", "untitled project", "untitled", "未命名", "未命名工程", "未命名项目"):
        name = Path(project_file).stem
    return {
        "schema": 1,
        "name": name,
        "revision": revision(document),
        "arrangement": arrangement(document),
        "vault": vault(document),
        # A named project survives edits and fresh exports to a temporary stage.
        "sandbox_id": hashlib.sha256(os.fsencode(os.path.normcase(Path(project_file).resolve()))).hexdigest()
        if project_file
        else "",
        "markers": document.markers,
        "loop": document.loop,
        **soundtrack(document, project_file),
        "world": world_key(document),
        "water_y": _number(env.water_y, -1e6, 1e6),
        "worlds": worlds,
        "models": instances,
        "fills": fills,
        "visuals": [{k: v for k, v in row.items() if k != "params_json"} for row in visuals],
    }


def _write(
    document: ProjectDocument,
    destination: Path,
    fps: int | None,
    project_file: str | None,
    start_s: float,
    duration_s: float | None,
) -> Path:
    if destination.suffix.lower() != ".json":
        raise ValueError("预览文件必须为 JSON")
    stage = _stage(document, project_file)
    stage.update(_show(document, fps, start_s, duration_s))
    payload = msgspec.json.encode(stage)
    if len(payload) > _MAX_STAGE_BYTES:
        raise StageCapacityError("预览文件超过 100 MiB，请缩短当前节目或拆分场景后重试")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, delete_on_close=False) as tmp:
        tmp.write(payload)
        tmp.close()
        Path(tmp.name).replace(destination)
    return destination


def export_stage(
    document: ProjectDocument,
    destination: Path,
    *,
    fps: int = 30,
    project_file: str | None = None,
    start_s: float = 0.0,
    duration_s: float | None = None,
) -> Path:
    """Atomically replace a local preview at an explicit frame rate. Never edit the DMXT."""
    if type(fps) is not int or not 1 <= fps <= 120:
        raise ValueError("采样率应为 1 至 120 的整数")
    return _write(document, destination, fps, project_file, start_s, duration_s)


def export_preview(
    document: ProjectDocument,
    destination: Path,
    *,
    project_file: str | None = None,
    start_s: float = 0.0,
    duration_s: float | None = None,
) -> Path:
    """Choose the highest integer preview rate within the 5 to 30 Hz budget."""
    return _write(document, destination, None, project_file, start_s, duration_s)
