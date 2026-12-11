"""Headless RouteRunnerEngine (graph topology, train/car/switch kinematics, coupling, coverage)."""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

import numpy as np

_SWITCH_TYPES: Final[frozenset[str]] = frozenset({"split", "merge", "uncouple", "couple"})
_TRAIN_MODES: Final[frozenset[str]] = frozenset(
    {
        "loop_forward",
        "loop_reverse",
        "bounce",
        "one_way_forward",
        "one_way_reverse",
    }
)
_PROJ_CHUNK: Final[int] = 128


def _ease_linear(t: float) -> float:
    return t


def _ease_in_cubic(t: float) -> float:
    return t * t * t


def _ease_out_cubic(t: float) -> float:
    u = 1.0 - t
    return 1.0 - u * u * u


def _ease_in_out_cubic(t: float) -> float:
    return 4.0 * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def _ease_sine(t: float) -> float:
    return 0.5 * (1.0 - math.cos(math.pi * t))


_EASINGS: Final[dict[str, Callable[[float], float]]] = {
    "Linear": _ease_linear,
    "EaseIn": lambda t: t * t,
    "EaseOut": lambda t: 1.0 - (1.0 - t) * (1.0 - t),
    "EaseInOut": lambda t: 2.0 * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 2) / 2.0,
    "InCubic": _ease_in_cubic,
    "OutCubic": _ease_out_cubic,
    "InOutCubic": _ease_in_out_cubic,
    "Sine": _ease_sine,
}


def easing_value(name: str, u: float) -> float:
    t = max(0.0, min(1.0, float(u)))
    fn = _EASINGS.get(name, _ease_linear)
    return float(fn(t))


def _polyline_cumlen(path: Sequence[tuple[float, float]]) -> list[float]:
    n = len(path)
    if n == 0:
        return [0.0]
    if n <= 128:
        cum = [0.0]
        for i in range(1, n):
            dx = path[i][0] - path[i - 1][0]
            dy = path[i][1] - path[i - 1][1]
            cum.append(cum[-1] + math.hypot(dx, dy))
        return cum
    arr = np.asarray(path, dtype=np.float64)
    diffs = np.diff(arr, axis=0)
    return [0.0, *np.cumsum(np.hypot(diffs[:, 0], diffs[:, 1])).tolist()]


def _seg_index(cum: Sequence[float], s: float) -> int:
    i = bisect_left(cum, s) - 1
    if i < 0:
        return 0
    last = max(0, len(cum) - 2)
    return min(i, last)


def _point_at_arclen(s: float, path: Sequence[tuple[float, float]], cum: Sequence[float]) -> tuple[float, float]:
    if not path:
        return (0.0, 0.0)
    if len(path) == 1 or cum[-1] <= 0.0:
        return path[0]
    s_clamped = max(0.0, min(s, cum[-1]))
    i = _seg_index(cum, s_clamped)
    seg = cum[i + 1] - cum[i]
    t = (s_clamped - cum[i]) / seg if seg > 1e-9 else 0.0
    ax, ay = path[i]
    bx, by = path[i + 1]
    return (ax + (bx - ax) * t, ay + (by - ay) * t)


def _tangent_angle(s: float, path: Sequence[tuple[float, float]], cum: Sequence[float]) -> float:
    if len(path) < 2 or cum[-1] <= 0.0:
        return 0.0
    s_clamped = max(0.0, min(s, cum[-1]))
    i = _seg_index(cum, s_clamped)
    dx = path[i + 1][0] - path[i][0]
    dy = path[i + 1][1] - path[i][1]
    return math.atan2(dy, dx) if math.hypot(dx, dy) > 1e-12 else 0.0


def _wrap_spans(lo: float, hi: float, length: float, closed: bool) -> list[tuple[float, float]]:
    if length <= 0.0:
        return []
    if not closed:
        a, b = max(0.0, lo), min(length, hi)
        return [(a, b)] if b > a else []
    span_len = hi - lo
    if span_len >= length:
        return [(0.0, length)]
    a = lo % length
    b = hi % length
    if a <= b:
        return [(a, b)] if b > a else []
    return [(a, length), (0.0, b)]


@dataclass
class FrameResult:
    """Single simulation tick output from `RouteRunnerEngine.tick(dt)`."""

    nose_s: list[float] = field(default_factory=list)
    car_positions: list[list[tuple[float, float]]] = field(default_factory=list)
    car_angles: list[list[float]] = field(default_factory=list)
    coverage: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.uint8))
    coverage_radius_list: list[list[float]] = field(default_factory=list)
    active_mask: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))
    coverage_strength: dict[str, float] = field(default_factory=dict)
    active_ordered_ids: list[str] = field(default_factory=list)
    train_ids: list[str] = field(default_factory=list)


@dataclass
class _Car:
    edge_id: str
    s: float = 0.0
    direction: int = 1
    radius: float = 0.0
    car_length: float = 0.0


@dataclass
class _Edge:
    edge_id: str
    points: list[tuple[float, float]]
    fixture_ids: tuple[str, ...] | None = None
    cum: list[float] = field(default_factory=list)
    length: float = 0.0
    closed: bool = False
    end_node: str | None = None
    start_node: str | None = None
    lap_count: int = 1
    proj_s: np.ndarray | None = None
    proj_d: np.ndarray | None = None
    s_order: np.ndarray | None = None
    s_sorted: np.ndarray | None = None
    d_sorted: np.ndarray | None = None

    def __post_init__(self) -> None:
        self.points = [(float(p[0]), float(p[1])) for p in self.points]
        self.cum = _polyline_cumlen(self.points)
        self.length = self.cum[-1] if self.cum else 0.0
        self.closed = len(self.points) >= 3 and self.points[0] == self.points[-1]


@dataclass
class _Node:
    node_id: str
    type: str
    in_edges: list[str] = field(default_factory=list)
    out_edges: list[str] = field(default_factory=list)
    params: dict[str, Any] = field(default_factory=dict)
    _arrival: list[str] = field(default_factory=list)
    _held_train: str | None = None
    _route_cache: dict[str, str | None] = field(default_factory=dict)


class _Train:
    def __init__(
        self,
        train_id: str,
        car_count: int,
        car_length: float,
        radius: float,
        base_speed: float,
        color: str = "#FF8800",
    ) -> None:
        self.train_id = str(train_id)
        self.base_speed = float(base_speed)
        self.throttle = 1.0
        self.throttle_target = 1.0
        self.ramp_sec = 0.0
        self.ramp_from = 1.0
        self.ramp_elapsed = 0.0
        self.ramp_easing = "OutCubic"
        self.start_delay = 0.0
        self.loop_span: tuple[float, float] | None = None
        self.loop_span_edge: str | None = None
        self.color = color
        self.car_count = max(0, car_count)
        self.car_length = float(car_length)
        self.chain_length = float(car_length)
        self.chain_lengths: list[float] | None = None
        self.radius = float(radius)
        self.mode = "loop_forward"
        self.dir_sign = 1.0
        self.ended = False
        self.skip_gaps = False
        self._attracted = False
        self.cars: list[_Car] = []
        self.trail: list[str] = []
        self.held_node: str | None = None
        self._home_edge_id: str | None = None
        self._nose_s = 0.0

    @property
    def nose_s(self) -> float:
        return self.cars[0].s if self.cars else self._nose_s

    @nose_s.setter
    def nose_s(self, v: float) -> None:
        self._nose_s = float(v)
        if not self.cars:
            return
        head = self.cars[0]
        self.trail = [head.edge_id]
        head.s = float(v)
        for j in range(1, len(self.cars)):
            c = self.cars[j]
            c.edge_id = head.edge_id
            c.s = float(v) - self.chain_back(j)

    def chain_back(self, j: int) -> float:
        if self.chain_lengths and len(self.chain_lengths) >= j:
            return sum(self.chain_lengths[:j])
        return j * self.chain_length


class RouteRunnerEngine:
    """Headless multi-track chase graph simulator (zero Qt, zero C-extension requirement)."""

    _TRAIL_CAP: Final[int] = 64

    def __init__(self, *, couple_attract_radius: float = 45.0) -> None:
        self._edges: dict[str, _Edge] = {}
        self._nodes: dict[str, _Node] = {}
        self._trains: dict[str, _Train] = {}
        self._device_ids: list[str] = []
        self._id_to_index: dict[str, int] = {}
        self._device_pos: np.ndarray = np.zeros((0, 2), dtype=np.float64)
        self._coverage: np.ndarray = np.zeros(0, dtype=np.uint8)
        self._coverage_work: np.ndarray = np.zeros(0, dtype=np.float64)
        self._order_work: np.ndarray = np.zeros(0, dtype=np.float64)
        self._owner_map: np.ndarray | None = None
        self._edge_index: dict[str, int] = {}
        self._gap_cache: dict[tuple[str, float], list[tuple[float, float]]] = {}
        self._active_ordered_ids: list[str] = []
        self._couple_attract: float = float(couple_attract_radius)

    def set_device_positions(self, positions: Mapping[str, Any]) -> None:
        ids: list[str] = []
        coords: list[tuple[float, float]] = []
        for fid, raw in positions.items():
            ids.append(str(fid))
            if isinstance(raw, Mapping):
                coords.append(
                    (
                        float(raw.get("pos_x", raw.get("x", 0.0)) or 0.0),
                        float(raw.get("pos_y", raw.get("y", 0.0)) or 0.0),
                    )
                )
            elif isinstance(raw, (tuple, list)) and len(raw) >= 2:
                coords.append((float(raw[0]), float(raw[1])))
            else:
                coords.append((0.0, 0.0))
        self._device_ids = ids
        self._id_to_index = {fid: i for i, fid in enumerate(ids)}
        self._device_pos = np.asarray(coords, dtype=np.float64) if coords else np.zeros((0, 2), dtype=np.float64)
        self._coverage = np.zeros(len(ids), dtype=np.uint8)
        for edge in self._edges.values():
            edge.proj_s = None
            edge.proj_d = None
        self._owner_map = None
        self._gap_cache.clear()

    def add_track(
        self,
        track_id: str,
        points: Sequence[tuple[float, float]],
        lap_count: int = 1,
        *,
        fixture_ids: Sequence[str] | None = None,
    ) -> str:
        eid = str(track_id)
        pts = [(float(p[0]), float(p[1])) for p in points]
        edge = _Edge(
            eid,
            pts,
            fixture_ids=tuple(str(f) for f in fixture_ids) if fixture_ids is not None else None,
            lap_count=max(1, lap_count),
        )
        self._edges[eid] = edge
        self._owner_map = None
        self._gap_cache.clear()
        return eid

    def add_train(
        self,
        train_id: str,
        *,
        car_count: int = 1,
        car_length: float = 30.0,
        radius: float = 35.0,
        speed: float = 100.0,
        color: str = "#FF8800",
        track_id: str | None = None,
        s0: float = 0.0,
    ) -> str:
        tid = str(train_id)
        tr = _Train(tid, car_count=car_count, car_length=car_length, radius=radius, base_speed=speed, color=color)
        self._trains[tid] = tr
        if track_id is not None:
            self.attach_train_to_track(tid, track_id, s0=s0)
        return tid

    def attach_train_to_track(self, train_id: str, track_id: str, s0: float = 0.0) -> None:
        tr = self._trains.get(str(train_id))
        eid = str(track_id)
        edge = self._edges.get(eid)
        if tr is None or edge is None:
            return
        tr._home_edge_id = eid
        tr.trail = [eid]
        tr.cars = [
            _Car(edge_id=eid, s=float(s0) - tr.chain_back(j), direction=1, radius=tr.radius, car_length=tr.car_length)
            for j in range(max(1, tr.car_count))
        ]
        self._place_cars(tr)

    def remove_train(self, train_id: str) -> None:
        tid = str(train_id)
        self._trains.pop(tid, None)
        for node in self._nodes.values():
            node._route_cache.pop(tid, None)
            if tid in node._arrival:
                node._arrival.remove(tid)

    def set_throttle(
        self,
        train_id: str,
        throttle: float,
        ramp_sec: float | None = None,
        easing: str | None = None,
    ) -> None:
        tr = self._trains.get(str(train_id))
        if tr is None:
            return
        target = max(0.0, min(1.0, float(throttle)))
        if easing:
            tr.ramp_easing = str(easing)
        if ramp_sec is not None:
            tr.ramp_sec = max(0.0, float(ramp_sec))
        if tr.ramp_sec <= 0.0 or abs(target - tr.throttle) < 1e-12:
            tr.throttle = target
            tr.throttle_target = target
            tr.ramp_from = target
            tr.ramp_elapsed = 0.0
            return
        tr.throttle_target = target
        tr.ramp_from = float(tr.throttle)
        tr.ramp_elapsed = 0.0

    def set_train_start_delay(self, train_id: str, delay_sec: float) -> None:
        tr = self._trains.get(str(train_id))
        if tr is not None:
            tr.start_delay = max(0.0, float(delay_sec))

    def set_train_mode(self, train_id: str, mode: str) -> None:
        tr = self._trains.get(str(train_id))
        if tr is None or mode not in _TRAIN_MODES:
            return
        tr.mode = mode
        tr.dir_sign = -1.0 if mode in {"loop_reverse", "one_way_reverse"} else 1.0
        tr.ended = False

    def set_train_skip_gaps(self, train_id: str, skip: bool) -> None:
        tr = self._trains.get(str(train_id))
        if tr is not None:
            tr.skip_gaps = bool(skip)

    def set_chain_length(self, train_id: str, chain_idx: int, length: float) -> None:
        tr = self._trains.get(str(train_id))
        if tr is None or len(tr.cars) <= 1:
            return
        if tr.chain_lengths is None:
            tr.chain_lengths = [tr.chain_length] * (len(tr.cars) - 1)
        if 0 <= chain_idx < len(tr.chain_lengths):
            tr.chain_lengths[chain_idx] = max(0.0, float(length))
            self._place_cars(tr)

    def set_chain_length_all(self, train_id: str, length: float) -> None:
        tr = self._trains.get(str(train_id))
        if tr is None:
            return
        tr.chain_length = max(0.0, float(length))
        tr.chain_lengths = None
        self._place_cars(tr)

    def set_train_loop_span(self, train_id: str, s0: float, s1: float) -> bool:
        tr = self._trains.get(str(train_id))
        if tr is None or not tr.cars:
            return False
        eid = tr.loop_span_edge or tr.cars[0].edge_id
        edge = self._edges.get(eid)
        if edge is None or edge.length <= 0.0:
            return False
        spans = _wrap_spans(float(s0), float(s1), edge.length, False)
        if not spans or spans[0][1] - spans[0][0] <= 1e-9:
            self.clear_train_loop_span(train_id)
            return False
        tr.loop_span = spans[0]
        tr.loop_span_edge = edge.edge_id
        tr.ended = False
        return True

    def clear_train_loop_span(self, train_id: str) -> None:
        tr = self._trains.get(str(train_id))
        if tr is not None:
            tr.loop_span = None
            tr.loop_span_edge = None

    def detach_train_cars(self, train_id: str, car_index: int) -> str | None:
        tr = self._trains.get(str(train_id))
        if tr is None or not (0 < car_index < len(tr.cars)):
            return None
        cnt = 0
        new_id = f"{tr.train_id}#detach#{car_index}#{cnt}"
        while new_id in self._trains:
            cnt += 1
            new_id = f"{tr.train_id}#detach#{car_index}#{cnt}"
        orig_chains = tr.chain_lengths
        rear_cars = tr.cars[car_index:]
        tr.cars = tr.cars[:car_index]
        tr.car_count = car_index
        if orig_chains is not None:
            tr.chain_lengths = list(orig_chains[: max(0, car_index - 1)])
        rear = _Train(new_id, len(rear_cars), tr.car_length, tr.radius, tr.base_speed, tr.color)
        rear.throttle = tr.throttle
        rear.throttle_target = tr.throttle_target
        rear.ramp_sec = tr.ramp_sec
        rear.ramp_from = tr.ramp_from
        rear.ramp_elapsed = tr.ramp_elapsed
        rear.ramp_easing = tr.ramp_easing
        rear.start_delay = tr.start_delay
        rear.chain_length = tr.chain_length
        if orig_chains is not None:
            rear.chain_lengths = list(orig_chains[car_index:])
        rear.mode = tr.mode
        rear.dir_sign = tr.dir_sign
        rear.skip_gaps = tr.skip_gaps
        rear.cars = rear_cars
        rear_head_edge = rear_cars[0].edge_id
        rear.trail = tr.trail[tr.trail.index(rear_head_edge) :] if rear_head_edge in tr.trail else [rear_head_edge]
        rear._home_edge_id = tr._home_edge_id
        self._trains[new_id] = rear
        return new_id

    def merge_trains(self, front_id: str, rear_id: str) -> bool:
        front = self._trains.get(str(front_id))
        rear = self._trains.get(str(rear_id))
        if front is None or rear is None or front is rear or not front.cars or not rear.cars:
            return False
        n_front = len(front.cars)
        tail = front.cars[-1]
        rear.cars[0].edge_id = tail.edge_id
        rear.cars[0].s = tail.s - front.chain_length
        front.cars.extend(rear.cars)
        front.car_count = len(front.cars)
        f_links = (
            list(front.chain_lengths) if front.chain_lengths is not None else [front.chain_length] * max(0, n_front - 1)
        )
        r_links = (
            list(rear.chain_lengths)
            if rear.chain_lengths is not None
            else [rear.chain_length] * max(0, len(rear.cars) - 1)
        )
        front.chain_lengths = [*f_links, front.chain_length, *r_links]
        for eid in rear.trail:
            if eid not in front.trail:
                front.trail.append(eid)
        front.ended = False
        front.held_node = None
        front._attracted = False
        self._place_cars(front)
        self._trains.pop(rear.train_id, None)
        for node in self._nodes.values():
            node._route_cache.pop(rear.train_id, None)
            if rear.train_id in node._arrival:
                node._arrival.remove(rear.train_id)
        return True

    def _split_edge_at(self, edge: _Edge, s: float, node_id: str, out_edge_id: str) -> None:
        pt = _point_at_arclen(s, edge.points, edge.cum)
        idx = _seg_index(edge.cum, s)
        head_pts = [*edge.points[: idx + 1], pt]
        tail_pts = [pt, *edge.points[idx + 1 :]]
        orig_end = edge.end_node
        edge.points = head_pts
        edge.cum = _polyline_cumlen(head_pts)
        edge.length = edge.cum[-1]
        edge.closed = False
        edge.end_node = node_id
        edge.proj_s = None
        edge.proj_d = None

        out_edge = _Edge(out_edge_id, tail_pts, fixture_ids=edge.fixture_ids)
        out_edge.start_node = node_id
        out_edge.end_node = orig_end
        self._edges[out_edge_id] = out_edge
        if orig_end is not None and orig_end in self._nodes:
            end_node = self._nodes[orig_end]
            end_node.in_edges = [out_edge_id if eid == edge.edge_id else eid for eid in end_node.in_edges]
        for tr in self._trains.values():
            for c in tr.cars:
                if c.edge_id == edge.edge_id and c.s > s:
                    c.edge_id = out_edge_id
                    c.s -= s
        self._owner_map = None
        self._gap_cache.clear()

    def add_switch(
        self,
        node_id: str,
        switch_type: str,
        track_id: str,
        s: float,
        branch_params: Mapping[str, Any] | None = None,
    ) -> str | None:
        ntype = str(switch_type)
        if ntype not in _SWITCH_TYPES:
            raise ValueError(f"Unknown switch type: {ntype!r}")
        edge = self._edges.get(str(track_id))
        if edge is None or edge.length <= 0.0 or not (0.0 < s < edge.length):
            return None
        nid = str(node_id)
        node = _Node(nid, ntype, params=dict(branch_params or {}))
        main_out_id = f"{track_id}#out#{nid}"
        self._split_edge_at(edge, float(s), nid, main_out_id)
        in_edge_id = str(track_id)
        raw_branch = node.params.get("branch", node.params.get("branches"))
        if isinstance(raw_branch, (list, tuple)):
            cands = [str(b) for b in raw_branch]
        elif raw_branch is not None:
            cands = [str(raw_branch)]
        else:
            cands = []
        branch_ids = [b for b in cands if b in self._edges and b != in_edge_id]
        if ntype in {"split", "uncouple"}:
            node.in_edges = [in_edge_id]
            node.out_edges = [main_out_id, *branch_ids]
            for b in branch_ids:
                self._edges[b].start_node = nid
        else:
            node.in_edges = [in_edge_id, *branch_ids]
            for b in branch_ids:
                self._edges[b].end_node = nid
            node.out_edges = [main_out_id]
        self._nodes[nid] = node
        return nid

    def add_node_branch(self, node_id: str, track_id: str) -> bool:
        node = self._nodes.get(str(node_id))
        edge = self._edges.get(str(track_id))
        if node is None or edge is None:
            return False
        if node.type in {"split", "uncouple"}:
            if str(track_id) not in node.out_edges:
                node.out_edges.append(str(track_id))
            edge.start_node = node.node_id
        else:
            if str(track_id) not in node.in_edges:
                node.in_edges.append(str(track_id))
            edge.end_node = node.node_id
        self._owner_map = None
        self._gap_cache.clear()
        return True

    def set_switch_direction(self, node_id: str, direction: int) -> None:
        node = self._nodes.get(str(node_id))
        if node is not None and node.out_edges:
            node.params["direction"] = direction % len(node.out_edges)

    def stack_switch(self, node_id: str, switch_type: str) -> bool:
        node = self._nodes.get(str(node_id))
        if node is None or switch_type not in _SWITCH_TYPES or switch_type == node.type:
            return False
        stacked = node.params.setdefault("stacked", [])
        if switch_type not in stacked:
            stacked.append(switch_type)
        return True

    def _node_effects(self, node: _Node) -> set[str]:
        return {node.type, *node.params.get("stacked", ())}

    def _advance_throttle_ramp(self, tr: _Train, dt: float) -> None:
        if tr.ramp_sec <= 0.0 or abs(tr.throttle_target - tr.throttle) < 1e-12 or dt <= 0.0:
            return
        tr.ramp_elapsed = min(tr.ramp_sec, tr.ramp_elapsed + dt)
        eased = easing_value(tr.ramp_easing, tr.ramp_elapsed / tr.ramp_sec)
        tr.throttle = max(0.0, min(1.0, tr.ramp_from + (tr.throttle_target - tr.ramp_from) * eased))
        if tr.ramp_elapsed >= tr.ramp_sec:
            tr.throttle = tr.throttle_target

    def _step_loop_span(self, tr: _Train, step: float) -> bool:
        span = tr.loop_span
        if not span or not tr.cars:
            return False
        eid = tr.loop_span_edge or tr.cars[0].edge_id
        edge = self._edges.get(eid)
        head = tr.cars[0]
        if edge is None or edge.length <= 0.0 or head.edge_id != edge.edge_id:
            return False
        s0, s1 = span
        span_len = s1 - s0
        if span_len <= 1e-9:
            return False
        target = head.s + step
        if s0 <= target <= s1:
            head.s = target
        elif tr.mode in {"one_way_forward", "one_way_reverse"}:
            tr.ended = True
            head.s = s1 if target > s1 else s0
        elif target > s1:
            head.s = s0 + (target - s0) % span_len
        else:
            head.s = s1 - (s0 - target) % span_len
        self._place_cars(tr)
        for c in tr.cars:
            if c.edge_id == eid and (c.s < s0 or c.s > s1):
                c.s = s0 + (c.s - s0) % span_len
        return True

    def _edge_gaps(self, edge: _Edge, radius: float) -> list[tuple[float, float]]:
        key = (edge.edge_id, float(radius))
        if key in self._gap_cache:
            return self._gap_cache[key]
        self._edge_projection(edge)
        s = edge.proj_s
        d = edge.proj_d
        if s is None or d is None or s.shape[0] == 0:
            self._gap_cache[key] = []
            return []
        spans = sorted(
            (max(0.0, si - radius), min(edge.length, si + radius))
            for si, di in zip(s.tolist(), d.tolist(), strict=True)
            if di <= radius
        )
        if not spans:
            gaps = [(0.0, edge.length)]
        else:
            merged: list[list[float]] = [list(spans[0])]
            for lo, hi in spans[1:]:
                if lo <= merged[-1][1]:
                    merged[-1][1] = max(merged[-1][1], hi)
                else:
                    merged.append([lo, hi])
            gaps = []
            cur = 0.0
            for lo, hi in merged:
                if lo > cur:
                    gaps.append((cur, lo))
                cur = max(cur, hi)
            if cur < edge.length:
                gaps.append((cur, edge.length))
        self._gap_cache[key] = gaps
        return gaps

    def get_track_gaps(self, track_id: str, radius: float) -> list[tuple[float, float]]:
        edge = self._edges.get(str(track_id))
        if edge is None or edge.length <= 0.0 or radius <= 0.0:
            return []
        return list(self._edge_gaps(edge, float(radius)))

    def _walk_back(self, tr: _Train, back: float) -> tuple[str, float]:
        idx = 0
        s = tr.cars[0].s - back
        while s < 0.0 and idx + 1 < len(tr.trail):
            idx += 1
            prev = self._edges.get(tr.trail[idx])
            if prev is None or prev.length <= 0.0:
                break
            s += prev.length
        return (tr.trail[idx] if tr.trail else tr.cars[0].edge_id, s)

    def _place_cars(self, tr: _Train) -> None:
        if not tr.cars:
            return
        for j in range(1, len(tr.cars)):
            eid, s = self._walk_back(tr, tr.chain_back(j))
            tr.cars[j].edge_id = eid
            tr.cars[j].s = s

    def _trim_trail(self, tr: _Train) -> None:
        need = tr.chain_back(max(0, len(tr.cars) - 1)) + tr.car_length
        acc = tr.cars[0].s
        keep = 1
        while acc < need and keep < len(tr.trail):
            e = self._edges.get(tr.trail[keep])
            if e is None:
                break
            acc += e.length
            keep += 1
        del tr.trail[keep:]
        del tr.trail[self._TRAIL_CAP :]

    def _spawn_rear_split(self, node: _Node, tr: _Train, rear_out: str, added: dict[str, _Train]) -> None:
        n = len(tr.cars)
        k = max(1, n // 2)
        if k >= n:
            return
        rear_cars = tr.cars[k:]
        tr.cars = tr.cars[:k]
        tr.car_count = k
        rear_id = f"{tr.train_id}#uncouple#{node.node_id}"
        cnt = 0
        while rear_id in self._trains or rear_id in added:
            cnt += 1
            rear_id = f"{tr.train_id}#uncouple#{node.node_id}#{cnt}"
        rear = _Train(rear_id, len(rear_cars), tr.car_length, tr.radius, tr.base_speed, tr.color)
        rear.throttle = tr.throttle
        rear.chain_length = tr.chain_length
        rear.mode = tr.mode
        rear.dir_sign = tr.dir_sign
        rear.skip_gaps = tr.skip_gaps
        rear.cars = rear_cars
        rear.trail = [rear_out]
        rear._home_edge_id = tr._home_edge_id
        for j, c in enumerate(rear_cars):
            c.edge_id = rear_out
            c.s = -rear.chain_back(j)
        added[rear_id] = rear
        node._route_cache[rear_id] = rear_out

    def _route_head(self, tr: _Train, head: _Car, edge: _Edge, added: dict[str, _Train]) -> str | None:
        node = self._nodes.get(edge.end_node) if edge.end_node is not None else None
        if node is None:
            return edge.edge_id
        if node.type == "split":
            if not node.out_edges:
                return None
            idx = int(node.params.get("direction", 0)) % len(node.out_edges)
            if "uncouple" in self._node_effects(node) and tr.train_id not in node._route_cache and len(tr.cars) > 1:
                other = (1 - idx) if len(node.out_edges) == 2 else (idx + 1) % len(node.out_edges)
                self._spawn_rear_split(node, tr, node.out_edges[other], added)
                node._route_cache[tr.train_id] = node.out_edges[idx]
            return node.out_edges[idx]
        if node.type == "merge":
            if tr.train_id in node._arrival:
                node._arrival.remove(tr.train_id)
            node._arrival.append(tr.train_id)
            return node.out_edges[0] if node.out_edges else edge.edge_id
        if node.type == "uncouple":
            cached = node._route_cache.get(tr.train_id)
            if cached is not None:
                return cached
            main_out = node.out_edges[0] if node.out_edges else edge.edge_id
            rear_out = node.out_edges[1] if len(node.out_edges) >= 2 else main_out
            self._spawn_rear_split(node, tr, rear_out, added)
            node._route_cache[tr.train_id] = main_out
            return main_out
        if node.type == "couple":
            cached = node._route_cache.get(tr.train_id)
            if cached is not None:
                return cached if cached in self._edges else (node.out_edges[0] if node.out_edges else edge.edge_id)
            tr.held_node = node.node_id
            head.s = edge.length
            return None
        return node.out_edges[0] if node.out_edges else edge.edge_id

    def _couple_pull(self) -> None:
        for node in self._nodes.values():
            if node.type != "couple" or not node.out_edges:
                continue
            held = [tr for tr in self._trains.values() if tr.held_node == node.node_id]
            if len(held) < 2:
                continue
            front, rear = held[0], held[1]
            out_eid = node.out_edges[0]
            if self.merge_trains(front.train_id, rear.train_id):
                front.held_node = None
                front.cars[0].edge_id = out_eid
                front.cars[0].s = 0.0
                front.trail = [out_eid]
                self._place_cars(front)
                node._route_cache[front.train_id] = out_eid

    def _advance_train_forward(self, tr: _Train, head: _Car, added: dict[str, _Train]) -> None:
        while tr.held_node is None:
            edge = self._edges.get(head.edge_id)
            if edge is None or edge.length <= 0.0 or head.s < edge.length:
                break
            over = head.s - edge.length
            if edge.end_node is None:
                if tr.mode in {"loop_forward", "loop_reverse"}:
                    s_node = self._nodes.get(edge.start_node) if edge.start_node else None
                    if s_node is not None and s_node.in_edges:
                        back_id = s_node.in_edges[0]
                        back = self._edges.get(back_id)
                        if back is not None and back.length > 0.0:
                            head.edge_id = back_id
                            head.s = over
                            tr.trail.insert(0, back_id)
                            self._trim_trail(tr)
                            continue
                    head.s = over % edge.length
                    continue
                if tr.mode == "bounce":
                    tr.dir_sign = -1.0
                    head.s = edge.length
                    break
                tr.ended = True
                head.s = edge.length
                break
            out = self._route_head(tr, head, edge, added)
            if out is None:
                break
            head.edge_id = out
            head.s = over
            if not tr.trail or tr.trail[0] != out:
                tr.trail.insert(0, out)
            self._trim_trail(tr)

    def _advance_train_backward(self, tr: _Train, head: _Car) -> None:
        while True:
            edge = self._edges.get(head.edge_id)
            if edge is None or edge.length <= 0.0 or head.s >= 0.0:
                break
            if edge.closed:
                head.s += edge.length
                continue
            if len(tr.trail) > 1:
                prev = self._edges.get(tr.trail[1])
                if prev is None or prev.length <= 0.0:
                    break
                head.s += prev.length
                head.edge_id = prev.edge_id
                tr.trail.pop(0)
                continue
            if tr.mode in {"loop_forward", "loop_reverse"}:
                head.s += edge.length
                continue
            if tr.mode == "bounce":
                tr.dir_sign = 1.0
                head.s = 0.0
                break
            tr.ended = True
            head.s = 0.0
            break

    def _skip_train_gaps(self, tr: _Train) -> None:
        forward = tr.dir_sign >= 0.0
        for c in tr.cars:
            edge = self._edges.get(c.edge_id)
            if edge is not None and edge.length > 0.0:
                for a, b in self._edge_gaps(edge, tr.radius):
                    if a <= c.s <= b:
                        c.s = b if forward else a
                        break

    def _advance_train(self, tr: _Train, step: float, added: dict[str, _Train]) -> None:
        head = tr.cars[0]
        head.s += step
        if step >= 0.0:
            self._advance_train_forward(tr, head, added)
        else:
            self._advance_train_backward(tr, head)
        if tr.skip_gaps:
            self._skip_train_gaps(tr)
        self._place_cars(tr)

    def _edge_projection(self, edge: _Edge) -> None:
        if edge.proj_s is not None:
            return
        n = len(self._device_ids)
        if n == 0 or len(edge.points) < 2 or edge.length <= 0.0:
            edge.proj_s = np.zeros(n, dtype=np.float64)
            edge.proj_d = np.full(n, np.inf, dtype=np.float64)
            edge.s_order = np.arange(n)
            edge.s_sorted = edge.proj_s.copy()
            edge.d_sorted = edge.proj_d.copy()
            return
        px = self._device_pos[:, 0]
        py = self._device_pos[:, 1]
        best_s = np.zeros(n, dtype=np.float64)
        best_d2 = np.full(n, np.inf, dtype=np.float64)
        pts = np.asarray(edge.points, dtype=np.float64)
        cum_arr = np.asarray(edge.cum, dtype=np.float64)
        n_seg = len(edge.points) - 1
        dev_idx = np.arange(n)
        for start in range(0, n_seg, _PROJ_CHUNK):
            i_end = min(start + _PROJ_CHUNK, n_seg)
            a = pts[start:i_end]
            b = pts[start + 1 : i_end + 1]
            dx = b[:, 0] - a[:, 0]
            dy = b[:, 1] - a[:, 1]
            seg2 = dx * dx + dy * dy
            safe = np.where(seg2 == 0.0, 1.0, seg2)
            t = ((px[None, :] - a[:, 0, None]) * dx[:, None] + (py[None, :] - a[:, 1, None]) * dy[:, None]) / safe[
                :, None
            ]
            t = np.clip(t, 0.0, 1.0)
            qx = a[:, 0, None] + t * dx[:, None]
            qy = a[:, 1, None] + t * dy[:, None]
            d2 = (px[None, :] - qx) ** 2 + (py[None, :] - qy) ** 2
            s_off = cum_arr[start:i_end, None] + t * np.sqrt(seg2)[:, None]
            k = np.argmin(d2, axis=0)
            chunk_d2 = d2[k, dev_idx]
            chunk_s = s_off[k, dev_idx]
            better = chunk_d2 < best_d2
            best_d2 = np.where(better, chunk_d2, best_d2)
            best_s = np.where(better, chunk_s, best_s)
        if edge.fixture_ids is not None:
            allowed = np.zeros(n, dtype=bool)
            for fid in edge.fixture_ids:
                if fid in self._id_to_index:
                    allowed[self._id_to_index[fid]] = True
            best_d2[~allowed] = np.inf
        edge.proj_s = best_s
        edge.proj_d = np.sqrt(best_d2)
        edge.s_order = np.argsort(best_s, kind="stable")
        edge.s_sorted = best_s[edge.s_order]
        edge.d_sorted = edge.proj_d[edge.s_order]

    def _rebuild_owner_map(self) -> None:
        n = len(self._device_ids)
        eids = [e for e, edge in self._edges.items() if edge.length > 0.0]
        if n == 0 or not eids:
            self._owner_map = None
            self._edge_index = {}
            return
        self._edge_index = {eid: i for i, eid in enumerate(eids)}
        best_d = np.full(n, np.inf, dtype=np.float64)
        owner = np.full(n, -1, dtype=np.int32)
        for eid in eids:
            e = self._edges[eid]
            self._edge_projection(e)
            assert e.proj_d is not None
            better = e.proj_d < best_d
            best_d = np.where(better, e.proj_d, best_d)
            owner = np.where(better, self._edge_index[eid], owner)
        self._owner_map = owner

    def _compute_coverage(self) -> tuple[np.ndarray, dict[str, float], np.ndarray]:
        n = len(self._device_ids)
        if self._coverage_work.shape[0] != n:
            self._coverage_work = np.zeros(n, dtype=np.float64)
            self._order_work = np.full(n, np.inf, dtype=np.float64)
        out = self._coverage_work
        order_s = self._order_work
        out.fill(0.0)
        order_s.fill(np.inf)
        if self._owner_map is None:
            self._rebuild_owner_map()
        owner_map = self._owner_map
        for tr in self._trains.values():
            for car in tr.cars:
                edge = self._edges.get(car.edge_id)
                if edge is None or edge.length <= 0.0 or car.radius <= 0.0 or car.car_length <= 0.0:
                    continue
                self._edge_projection(edge)
                if edge.s_sorted is None or edge.d_sorted is None or edge.s_order is None or edge.s_sorted.size == 0:
                    continue
                edge_idx = self._edge_index.get(edge.edge_id, -1) if owner_map is not None else -1
                car_s = car.s % edge.length if edge.closed else car.s
                r2 = car.radius * car.radius
                for lo_eff, hi_eff in _wrap_spans(car.s - car.radius, car.s + car.radius, edge.length, edge.closed):
                    lo_idx = int(np.searchsorted(edge.s_sorted, lo_eff, side="left"))
                    hi_idx = int(np.searchsorted(edge.s_sorted, hi_eff, side="right"))
                    if hi_idx <= lo_idx:
                        continue
                    s_sel = edge.s_sorted[lo_idx:hi_idx]
                    d_sel = edge.d_sorted[lo_idx:hi_idx]
                    idx_sel = edge.s_order[lo_idx:hi_idx]
                    s_diff = np.abs(s_sel - car_s)
                    if edge.closed:
                        s_diff = np.minimum(s_diff, edge.length - s_diff)
                    within = (s_diff * s_diff + d_sel * d_sel) <= r2
                    if owner_map is not None:
                        within &= owner_map[idx_sel] == edge_idx
                    if not np.any(within):
                        continue
                    s_hit = s_sel[within]
                    idx_hit = idx_sel[within]
                    prev_order = order_s[idx_hit]
                    order_s[idx_hit] = np.where(~np.isfinite(prev_order), s_hit, prev_order)
                    dist_hit = np.sqrt(s_diff[within] ** 2 + d_sel[within] ** 2)
                    val = np.maximum(255.0 * (1.0 - dist_hit / car.radius), 1.0)
                    out[idx_hit] = np.maximum(out[idx_hit], val)
        cov = out.astype(np.uint8)
        nz = np.flatnonzero(cov > 0)
        strength = {self._device_ids[i]: float(cov[i]) / 255.0 for i in nz.tolist()}
        return cov, strength, order_s

    def tick(self, dt: float) -> FrameResult:
        """Advance all trains by `dt` seconds and rasterize fixture coverage."""
        self._couple_pull()
        added: dict[str, _Train] = {}
        dt_f = max(0.0, float(dt))
        for tr in self._trains.values():
            if not tr.cars or tr.held_node is not None:
                continue
            self._advance_throttle_ramp(tr, dt_f)
            if tr.start_delay > 0.0:
                if dt_f <= tr.start_delay:
                    tr.start_delay -= dt_f
                    continue
                eff_dt = dt_f - tr.start_delay
                tr.start_delay = 0.0
            else:
                eff_dt = dt_f
            if tr.ended:
                continue
            step = tr.base_speed * tr.throttle * tr.dir_sign * eff_dt
            if not self._step_loop_span(tr, step):
                self._advance_train(tr, step, added)
        self._trains.update(added)

        coverage, strength, order_s = self._compute_coverage()
        self._coverage = coverage
        active_idx = np.flatnonzero(coverage >= 1)
        ordered = sorted(active_idx.tolist(), key=lambda i: (float(order_s[i]), i))
        self._active_ordered_ids = [self._device_ids[i] for i in ordered]

        nose_s: list[float] = []
        car_positions: list[list[tuple[float, float]]] = []
        car_angles: list[list[float]] = []
        rad_list: list[list[float]] = []
        train_ids: list[str] = []
        for tr in self._trains.values():
            nose_s.append(tr.nose_s)
            train_ids.append(tr.train_id)
            pos_row: list[tuple[float, float]] = []
            ang_row: list[float] = []
            rad_row: list[float] = []
            for c in tr.cars:
                e = self._edges.get(c.edge_id)
                if e is not None and e.length > 0.0:
                    pos_row.append(_point_at_arclen(c.s, e.points, e.cum))
                    ang_row.append(_tangent_angle(c.s, e.points, e.cum))
                else:
                    pos_row.append((0.0, 0.0))
                    ang_row.append(0.0)
                rad_row.append(c.radius)
            car_positions.append(pos_row)
            car_angles.append(ang_row)
            rad_list.append(rad_row)
        return FrameResult(
            nose_s=nose_s,
            car_positions=car_positions,
            car_angles=car_angles,
            coverage=coverage,
            coverage_radius_list=rad_list,
            active_mask=coverage >= 1,
            coverage_strength=strength,
            active_ordered_ids=list(self._active_ordered_ids),
            train_ids=train_ids,
        )


__all__: Final[list[str]] = [
    "FrameResult",
    "RouteRunnerEngine",
    "easing_value",
]
