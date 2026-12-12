"""Plan reversible landscape strokes on a flat-top hex lattice in stage metres.

Only generated landscape entries belong to this layer. Fixture patching, imported
geometry and the native water simulation stay independent of a brush gesture.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final, cast

import msgspec

from wubaiji.application.world_layout import WorldPoint
from wubaiji.domain.fixtures import resolve_fixture_position_m
from wubaiji.domain.project import ProjectDocument

type Cell = tuple[int, int]
type Row = dict[str, Any]
type Slot = tuple[str, Cell]

BRUSHES: Final = (
    ("land", "地块"),
    ("water", "水面"),
    ("house", "房屋"),
    ("village", "村庄"),
    ("bridge", "桥梁"),
    ("tree", "林木"),
    ("erase", "擦除"),
)
MODELS: Final = frozenset(("land", "water", "house", "tower", "tree", "bridge"))
MAX_TILES: Final = 768
MAX_STROKE: Final = 96
_RADIUS: Final = 3.0
_ROOT: Final = math.sqrt(3)
_NEIGHBORS: Final = ((1, 0), (0, 1), (-1, 1), (-1, 0), (0, -1), (1, -1))
_BASE: Final = 0.45 * _RADIUS
_COMPONENT: Final = "landscape"


def _round_cell(q: float, r: float) -> Cell:
    x, z, y = round(q), round(r), round(-q - r)
    dx, dz, dy = abs(q - x), abs(r - z), abs(-q - r - y)
    if dx > dz and dx > dy:
        x = -y - z
    elif dz > dy:
        z = -x - y
    return x, z


def cell_at(point: WorldPoint) -> Cell:
    x, y, z = point
    if not all(math.isfinite(v) and abs(v) < 999900 for v in (x, y, z)):
        raise ValueError("地形坐标超出范围")
    return _round_cell(2 * x / (3 * _RADIUS), (z / _ROOT - x / 3) / _RADIUS)


def center(cell: Cell, plane: float) -> WorldPoint:
    q, r = cell
    return (1.5 * _RADIUS * q, plane, _ROOT * _RADIUS * (r + 0.5 * q))


def _line(a: Cell, b: Cell) -> tuple[Cell, ...]:
    x, z = a
    dx, dz = b[0] - x, b[1] - z
    steps = max(abs(dx), abs(dz), abs(dx + dz), 1)
    if steps >= MAX_STROKE:
        raise ValueError(f"笔迹过长，请分段绘制，每笔最多 {MAX_STROKE} 格")
    return tuple(_round_cell(x + dx * i / steps, z + dz * i / steps) for i in range(1, steps + 1))


def _disk(origin: Cell, radius: int) -> tuple[Cell, ...]:
    return tuple(
        (origin[0] + q, origin[1] + r)
        for q in range(-radius, radius + 1)
        for r in range(max(-radius, -radius - q), min(radius, radius - q) + 1)
    )


def _id(layer: str, cell: Cell) -> str:
    return f"wbj.tile/{layer}/{cell[0]}/{cell[1]}"


def _row(kind: str, layer: str, cell: Cell, pos: WorldPoint, scale: float, yaw: float = 0.0) -> Row:
    label = "钟塔" if kind == "tower" else dict(BRUSHES)[kind]
    return {
        "component": _COMPONENT,
        "id": _id(layer, cell),
        "name": f"{label} · {cell[0]}, {cell[1]}",
        "piece": kind,
        "tile": list(cell),
        "layer": layer,
        "position": list(pos),
        "scale": scale,
        "rotation_deg": [0.0, yaw, 0.0],
        "locked": True,
    }


def _read_cell(raw: object) -> Cell | None:
    if isinstance(raw, (list, tuple)):
        values = cast("Sequence[object]", raw)
        if len(values) == 2 and all(type(v) is int and abs(v) < 1_000_000 for v in values):
            return cast("int", values[0]), cast("int", values[1])
    return None


def _slot(row: Row) -> Slot | None:
    if row.get("component") != _COMPONENT:
        return None
    cell = _read_cell(row.get("tile"))
    layer = row.get("layer")
    if cell is None or layer not in ("base", "building", "span") or row.get("id") != _id(layer, cell):
        return None
    return layer, cell


@dataclass(frozen=True, slots=True)
class LandscapePlan:
    source: ProjectDocument
    result: ProjectDocument
    changes: int
    points: tuple[WorldPoint, ...]
    label: str


def fixture_cells(doc: ProjectDocument) -> frozenset[Cell]:
    positions = doc.substores.engine3d_state.owned_positions
    cells: set[Cell] = set()
    for fixture in doc.fixtures:
        try:
            cells.add(cell_at(resolve_fixture_position_m(fixture, positions)))
        except (TypeError, ValueError, OverflowError):
            continue
    return frozenset(cells)


class LandscapeStroke:
    """One immutable source and a bounded set of sampled cells, independent of input rate."""

    def __init__(
        self,
        doc: ProjectDocument,
        kind: str,
        plane: float,
        *,
        radius: int = 0,
        level: int = 0,
        yaw: int = 0,
        reserve: float = 0.0,
        occupied: frozenset[Cell] = frozenset(),
    ) -> None:
        if (
            kind not in dict(BRUSHES)
            or not 0 <= reserve <= 1000
            or radius not in (0, 1, 2)
            or level not in (0, 1, 2)
            or yaw not in range(0, 360, 60)
        ):
            raise ValueError("不支持的地形画笔设置")
        cell_at((0, plane, 0))
        self.source = doc
        self.kind = kind
        self.plane = plane
        self.reserve = reserve
        self.occupied = occupied
        self.radius = radius if kind in ("land", "water", "erase", "tree") else 0
        self.level = level
        self.yaw = yaw
        self._existing: dict[Slot, Row] = {}
        self._other: list[Row] = []
        for row in doc.substores.engine3d_state.scene_assets:
            slot = _slot(row)
            if slot is None:
                self._other.append(row)
            elif slot in self._existing:
                raise ValueError("地形格冲突，请先检查场景组件")
            else:
                self._existing[slot] = row
        self._cells: dict[Cell, None] = {}
        self._first: Cell | None = None
        self._last: Cell | None = None
        self._tiles: dict[Slot, Row] = {}

    def sample(self, point: WorldPoint) -> bool:
        cell = cell_at(point)
        if cell == self._last:
            return False
        if self._first is None:
            self._first = cell
        if self.kind == "bridge":
            self._cells = dict.fromkeys((self._first, *_line(self._first, cell)))
        else:
            cells = self._cells.copy()
            for c in _line(self._last or cell, cell):
                if self.kind == "village" and any(abs(x - c[0]) <= 2 and abs(z - c[1]) <= 2 for x, z in cells):
                    continue
                cells.update(dict.fromkeys(_disk(c, self.radius)))
                if len(cells) * (7 if self.kind == "village" else 1) > MAX_STROKE:
                    raise ValueError(f"请分段绘制，每笔最多 {MAX_STROKE} 格")
            self._cells = cells
        self._last = cell
        return True

    def _protected(self, cell: Cell) -> bool:
        if self.kind == "erase":
            return False
        if cell in self.occupied:
            return True
        x, _, z = center(cell, self.plane)
        return self.reserve > 0 and math.hypot(x, z) < self.reserve + _RADIUS

    def _ground(self, cell: Cell, kind: str = "land", *, replace: bool = False) -> float:
        slot = ("base", cell)
        old = self._tiles.get(slot)
        if not replace and old and old.get("piece") == "land":
            return float(old["position"][1]) + _BASE
        sink = 0.0 if kind == "water" else self.level * 0.6
        pos = center(cell, self.plane + sink)
        self._tiles[slot] = _row(kind, "base", cell, pos, _RADIUS)
        return pos[1] + _BASE

    def _building(self, c: Cell, kind: str, angle: float) -> None:
        ground = self._ground(c)
        pos = center(c, ground)
        variation = ((c[0] * 37 + c[1] * 17) % 11) / 10
        scale = (0.75 + 0.47 * variation) if kind == "tree" else 0.93 + 0.07 * variation
        self._tiles["building", c] = _row(kind, "building", c, pos, scale, angle)

    def _village(self, cell: Cell) -> None:
        self._building(cell, "tower", self.yaw)
        for i, (dq, dr) in enumerate(_NEIGHBORS):
            c = cell[0] + dq, cell[1] + dr
            if self._protected(c):
                continue
            x, _, z = center((dq, dr), 0)
            angle = math.degrees(math.atan2(-x, -z))
            kind = "tree" if (i - self.yaw // 60) % 3 == 1 else "house"
            self._building(c, kind, angle)

    def _bridge(self) -> None:
        a, b = self._first, self._last
        if a is None or b is None or a == b:
            raise ValueError("从一岸拖到另一岸")
        if any(self._protected(c) for c in self._cells):
            raise ValueError("桥梁穿过留白区或设备，请调整两岸")
        if b < a:
            a, b = b, a
        x, _, z = center(a, self.plane)
        tx, _, tz = center(b, self.plane)
        span = math.hypot(tx - x, tz - z)
        if span > 28 or span < 7:
            raise ValueError("桥梁跨度需在 7 至 28 米之间")
        y = self._ground(a)
        if not math.isclose(self._ground(b), y, abs_tol=1e-4):
            raise ValueError("请在同一高度的两岸架桥")
        scale = span / 10
        pos = ((x + tx) / 2, y - 0.45 * scale, (z + tz) / 2)
        angle = math.degrees(math.atan2(z - tz, tx - x))
        row = _row("bridge", "span", a, pos, scale, angle)
        row["end"] = list(b)
        self._tiles["span", a] = row

    def _remove_spans(self) -> None:
        for slot, row in self._existing.items():
            if slot[0] != "span":
                continue
            end = _read_cell(row.get("end"))
            if not end:
                continue
            cells = (slot[1], *_line(slot[1], end)) if self.kind == "erase" else (slot[1], end)
            if self.kind == "land" and all(
                c not in self._cells or self._existing.get(("base", c)) == self._tiles.get(("base", c)) for c in cells
            ):
                continue
            if any(c in self._cells and not self._protected(c) for c in cells):
                self._tiles.pop(slot, None)

    def _paint(self, c: Cell) -> None:
        building = ("building", c)
        if self.kind == "erase":
            self._tiles.pop(("base", c), None)
            self._tiles.pop(building, None)
        elif self.kind == "water":
            self._ground(c, "water", replace=True)
            self._tiles.pop(building, None)
        elif self.kind == "land":
            height = self._ground(c, replace=True)
            if old := self._tiles.get(building):
                self._tiles[building] = {**old, "position": list(center(c, height))}
        elif self.kind == "village":
            self._village(c)
        else:
            self._building(c, self.kind, self.yaw)

    def plan(self) -> LandscapePlan:
        self._tiles = self._existing.copy()
        if self.kind == "bridge":
            self._bridge()
        else:
            for c in self._cells:
                if not self._protected(c):
                    self._paint(c)
            if self.kind in ("land", "water", "erase"):
                self._remove_spans()
        if len(self._tiles) > MAX_TILES and len(self._tiles) > len(self._existing):
            raise ValueError(f"已达 {MAX_TILES} 个地形组件预算，请缩小范围或擦除部分地形")
        changes = sum(self._tiles.get(k) != self._existing.get(k) for k in self._tiles.keys() | self._existing.keys())
        result = self.source
        if changes:
            env = self.source.substores.engine3d_state
            assets = (*self._other, *self._tiles.values())
            updated = msgspec.structs.replace(env, scene_assets=assets)
            stores = msgspec.structs.replace(self.source.substores, engine3d_state=updated)
            result = msgspec.structs.replace(self.source, substores=stores)
        pts = tuple(center(c, self.plane) for c in self._cells if not self._protected(c))
        return LandscapePlan(self.source, result, changes, pts, "地形画笔 · " + dict(BRUSHES)[self.kind])
