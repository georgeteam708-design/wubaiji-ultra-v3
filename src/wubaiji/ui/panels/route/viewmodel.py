"""Pure headless Route Animator ViewModel (ZERO Qt imports)."""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal

import msgspec

from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    ZERO_UNIVERSE_BYTES,
    DmxFrame,
    DmxMixRequest,
)
from wubaiji.domain.enums import DmxLayerId, MixMode, TrackKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipMetadata, ClipTiming, Track

RouteRunMode = Literal["loop", "bounce", "once"]
ROUTE_EASINGS: Final[tuple[str, ...]] = ("Linear", "EaseIn", "EaseOut", "EaseInOut", "Sine")


def apply_route_easing(u: float, name: str) -> float:
    t = max(0.0, min(1.0, float(u)))
    if name == "EaseIn":
        return t * t
    if name == "EaseOut":
        return 1.0 - (1.0 - t) * (1.0 - t)
    if name == "EaseInOut":
        return 2.0 * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 2) / 2.0
    if name == "Sine":
        return 0.5 * (1.0 - math.cos(math.pi * t))
    return t


@dataclass(frozen=True, slots=True)
class RouteNode:
    """Fountain route graph node (optionally bound to a fixture and/or switch)."""

    node_id: str
    x: float
    y: float
    name: str = ""
    fixture_id: str = ""
    is_switch: bool = False
    active_branch: int = 0
    auto_alternate: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "x": self.x,
            "y": self.y,
            "name": self.name,
            "fixture_id": self.fixture_id,
            "is_switch": self.is_switch,
            "active_branch": self.active_branch,
            "auto_alternate": self.auto_alternate,
        }


@dataclass(frozen=True, slots=True)
class RouteEdge:
    """Directed or bidirectional route graph edge between two nodes."""

    edge_id: str
    src_id: str
    dst_id: str
    bidirectional: bool = False
    weight: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "edge_id": self.edge_id,
            "src_id": self.src_id,
            "dst_id": self.dst_id,
            "bidirectional": self.bidirectional,
            "weight": self.weight,
        }


@dataclass(frozen=True, slots=True)
class RouteTrain:
    """Chase train moving across route graph edges with configurable car length & coupling."""

    train_id: str
    name: str
    head_edge_id: str
    head_t: float = 0.0
    direction: int = 1  # +1 forward along edge, -1 backward
    speed: float = 120.0  # world units/sec
    throttle: float = 1.0
    car_count: int = 3
    car_spacing: float = 0.22  # normalized edge-t spacing between cars
    run_mode: RouteRunMode = "loop"
    easing: str = "Linear"
    start_delay_s: float = 0.0
    active: bool = True
    channel_type: str = "dimmer"
    intensity: float = 1.0
    coupled_with: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "train_id": self.train_id,
            "name": self.name,
            "head_edge_id": self.head_edge_id,
            "head_t": self.head_t,
            "direction": self.direction,
            "speed": self.speed,
            "throttle": self.throttle,
            "car_count": self.car_count,
            "car_spacing": self.car_spacing,
            "run_mode": self.run_mode,
            "easing": self.easing,
            "start_delay_s": self.start_delay_s,
            "active": self.active,
            "channel_type": self.channel_type,
            "intensity": self.intensity,
            "coupled_with": list(self.coupled_with),
        }


class RouteAnimatorViewModel:
    """Headless ViewModel for Fountain Route Graph Editing, Train Simulation, Coverage & Bake."""

    def __init__(self, ctx: Any = None) -> None:
        self._ctx = ctx
        self.nodes: dict[str, RouteNode] = {}
        self.edges: dict[str, RouteEdge] = {}
        self.trains: dict[str, RouteTrain] = {}
        self.selected_node_id: str = ""
        self.selected_train_id: str = ""
        self.coverage_radius: float = 45.0
        self.coverage_by_fixture: dict[str, float] = {}
        self.car_positions: dict[str, list[tuple[float, float]]] = {}
        self.output_layer: DmxLayerId = DmxLayerId.EFFECT
        self.live_output_enabled: bool = False
        self.playing: bool = False
        self.sim_time_s: float = 0.0
        self._listeners: list[Callable[[], None]] = []
        self.auto_build_from_fixtures()

    def add_listener(self, fn: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(fn)

        def _unsub() -> None:
            if fn in self._listeners:
                self._listeners.remove(fn)

        return _unsub

    def _notify(self) -> None:
        for fn in list(self._listeners):
            fn()

    def document(self) -> ProjectDocument:
        session = getattr(self._ctx, "session", None) if self._ctx is not None else None
        if session is not None and hasattr(session, "document"):
            return session.document
        return ProjectDocument()

    def _document(self) -> ProjectDocument:
        return self.document()

    # ── Graph Editor (Nodes, Edges, Switches) ───────────────────────────────

    def add_node(
        self,
        x: float,
        y: float,
        *,
        name: str = "",
        fixture_id: str = "",
        is_switch: bool = False,
        node_id: str | None = None,
    ) -> RouteNode:
        nid = node_id or f"n_{uuid.uuid4().hex[:8]}"
        node = RouteNode(
            node_id=nid,
            x=float(x),
            y=float(y),
            name=name or f"N{len(self.nodes) + 1}",
            fixture_id=fixture_id,
            is_switch=is_switch,
        )
        self.nodes[nid] = node
        self.selected_node_id = nid
        self._refresh_switch_flags()
        self._notify()
        return node

    def move_node(self, node_id: str, x: float, y: float) -> None:
        node = self.nodes.get(node_id)
        if node is None:
            return
        self.nodes[node_id] = RouteNode(
            node_id=node.node_id,
            x=float(x),
            y=float(y),
            name=node.name,
            fixture_id=node.fixture_id,
            is_switch=node.is_switch,
            active_branch=node.active_branch,
            auto_alternate=node.auto_alternate,
        )
        self._recompute_cars_and_coverage()
        self._notify()

    def remove_node(self, node_id: str) -> None:
        if node_id not in self.nodes:
            return
        del self.nodes[node_id]
        to_del = [eid for eid, e in self.edges.items() if e.src_id == node_id or e.dst_id == node_id]
        for eid in to_del:
            del self.edges[eid]
        self._refresh_switch_flags()
        self._recompute_cars_and_coverage()
        self._notify()

    def add_edge(
        self,
        src_id: str,
        dst_id: str,
        *,
        bidirectional: bool = False,
        weight: float = 1.0,
        edge_id: str | None = None,
    ) -> RouteEdge | None:
        if src_id not in self.nodes or dst_id not in self.nodes or src_id == dst_id:
            return None
        eid = edge_id or f"e_{uuid.uuid4().hex[:8]}"
        edge = RouteEdge(edge_id=eid, src_id=src_id, dst_id=dst_id, bidirectional=bidirectional, weight=float(weight))
        self.edges[eid] = edge
        self._refresh_switch_flags()
        self._notify()
        return edge

    def remove_edge(self, edge_id: str) -> None:
        if edge_id in self.edges:
            del self.edges[edge_id]
            self._refresh_switch_flags()
            self._notify()

    def outgoing_edges(self, node_id: str) -> list[RouteEdge]:
        return [e for e in self.edges.values() if e.src_id == node_id or (e.bidirectional and e.dst_id == node_id)]

    def _refresh_switch_flags(self) -> None:
        for nid, node in list(self.nodes.items()):
            out = self.outgoing_edges(nid)
            is_sw = len(out) >= 2
            if is_sw != node.is_switch:
                self.nodes[nid] = RouteNode(
                    node_id=node.node_id,
                    x=node.x,
                    y=node.y,
                    name=node.name,
                    fixture_id=node.fixture_id,
                    is_switch=is_sw,
                    active_branch=node.active_branch % max(1, len(out)),
                    auto_alternate=node.auto_alternate,
                )

    def toggle_switch(self, node_id: str, *, branch_index: int | None = None) -> int:
        node = self.nodes.get(node_id)
        if node is None:
            return 0
        out = self.outgoing_edges(node_id)
        if not out:
            return 0
        nxt = (node.active_branch + 1) % len(out) if branch_index is None else int(branch_index) % len(out)
        self.nodes[node_id] = RouteNode(
            node_id=node.node_id,
            x=node.x,
            y=node.y,
            name=node.name,
            fixture_id=node.fixture_id,
            is_switch=len(out) >= 2,
            active_branch=nxt,
            auto_alternate=node.auto_alternate,
        )
        self._notify()
        return nxt

    def auto_build_from_fixtures(self, *, closed: bool = True) -> None:
        """Build a clean connected route graph from the project's current fixtures."""
        self.nodes.clear()
        self.edges.clear()
        fxs = list(self._document().fixtures)
        if not fxs:
            return
        node_ids: list[str] = []
        for idx, fx in enumerate(fxs):
            nid = f"n_{idx + 1}"
            self.nodes[nid] = RouteNode(node_id=nid, x=fx.pos_x, y=fx.pos_y, name=fx.name, fixture_id=fx.id)
            node_ids.append(nid)
        for i in range(len(node_ids) - 1):
            eid = f"e_{i + 1}"
            self.edges[eid] = RouteEdge(edge_id=eid, src_id=node_ids[i], dst_id=node_ids[i + 1])
        if closed and len(node_ids) >= 3:
            eid = f"e_{len(node_ids)}"
            self.edges[eid] = RouteEdge(edge_id=eid, src_id=node_ids[-1], dst_id=node_ids[0])
        self._refresh_switch_flags()
        self._recompute_cars_and_coverage()
        self._notify()

    # ── Train / Car Configuration & Coupling ────────────────────────────────

    def spawn_train(
        self,
        *,
        name: str = "",
        edge_id: str | None = None,
        speed: float = 120.0,
        car_count: int = 3,
        car_spacing: float = 0.22,
        run_mode: RouteRunMode = "loop",
        easing: str = "Linear",
    ) -> RouteTrain | None:
        eid = edge_id or (next(iter(self.edges.keys()), ""))
        if not eid or eid not in self.edges:
            return None
        tid = f"train_{uuid.uuid4().hex[:8]}"
        train = RouteTrain(
            train_id=tid,
            name=name or f"Train {len(self.trains) + 1}",
            head_edge_id=eid,
            speed=float(speed),
            car_count=max(1, int(car_count)),
            car_spacing=max(0.02, float(car_spacing)),
            run_mode=run_mode,
            easing=easing if easing in ROUTE_EASINGS else "Linear",
        )
        self.trains[tid] = train
        self.selected_train_id = tid
        self._recompute_cars_and_coverage()
        self._notify()
        return train

    def remove_train(self, train_id: str) -> None:
        if train_id in self.trains:
            del self.trains[train_id]
            self.car_positions.pop(train_id, None)
            self._recompute_cars_and_coverage()
            self._notify()

    def configure_train(
        self,
        train_id: str,
        *,
        speed: float | None = None,
        throttle: float | None = None,
        car_count: int | None = None,
        car_spacing: float | None = None,
        run_mode: RouteRunMode | None = None,
        easing: str | None = None,
        channel_type: str | None = None,
    ) -> RouteTrain | None:
        tr = self.trains.get(train_id)
        if tr is None:
            return None
        updated = RouteTrain(
            train_id=tr.train_id,
            name=tr.name,
            head_edge_id=tr.head_edge_id,
            head_t=tr.head_t,
            direction=tr.direction,
            speed=tr.speed if speed is None else float(speed),
            throttle=tr.throttle if throttle is None else max(0.0, min(4.0, float(throttle))),
            car_count=tr.car_count if car_count is None else max(1, int(car_count)),
            car_spacing=tr.car_spacing if car_spacing is None else max(0.02, float(car_spacing)),
            run_mode=tr.run_mode if run_mode is None else run_mode,
            easing=tr.easing if easing is None else (easing if easing in ROUTE_EASINGS else tr.easing),
            start_delay_s=tr.start_delay_s,
            active=tr.active,
            channel_type=tr.channel_type if channel_type is None else channel_type,
            intensity=tr.intensity,
            coupled_with=tr.coupled_with,
        )
        self.trains[train_id] = updated
        self._recompute_cars_and_coverage()
        self._notify()
        return updated

    def couple_trains(self, leader_id: str, follower_id: str) -> RouteTrain | None:
        """Couple `follower_id` onto `leader_id`, summing car lengths and removing follower."""
        leader = self.trains.get(leader_id)
        follower = self.trains.get(follower_id)
        if leader is None or follower is None or leader_id == follower_id:
            return None
        merged = RouteTrain(
            train_id=leader.train_id,
            name=leader.name,
            head_edge_id=leader.head_edge_id,
            head_t=leader.head_t,
            direction=leader.direction,
            speed=leader.speed,
            throttle=leader.throttle,
            car_count=leader.car_count + follower.car_count,
            car_spacing=leader.car_spacing,
            run_mode=leader.run_mode,
            easing=leader.easing,
            start_delay_s=leader.start_delay_s,
            active=leader.active,
            channel_type=leader.channel_type,
            intensity=leader.intensity,
            coupled_with=(*leader.coupled_with, follower_id),
        )
        self.trains[leader_id] = merged
        del self.trains[follower_id]
        self.car_positions.pop(follower_id, None)
        self._recompute_cars_and_coverage()
        self._notify()
        return merged

    def uncouple_train(self, train_id: str, split_keep_cars: int) -> tuple[RouteTrain, RouteTrain] | None:
        """Uncouple a train into `(front_train, rear_train)`."""
        tr = self.trains.get(train_id)
        if tr is None or tr.car_count < 2:
            return None
        keep = max(1, min(tr.car_count - 1, int(split_keep_cars)))
        rear_count = tr.car_count - keep
        front = self.configure_train(train_id, car_count=keep)
        assert front is not None
        rear_id = f"train_{uuid.uuid4().hex[:8]}"
        rear = RouteTrain(
            train_id=rear_id,
            name=f"{tr.name} Rear",
            head_edge_id=tr.head_edge_id,
            head_t=max(0.0, tr.head_t - keep * tr.car_spacing),
            direction=tr.direction,
            speed=tr.speed,
            throttle=tr.throttle,
            car_count=rear_count,
            car_spacing=tr.car_spacing,
            run_mode=tr.run_mode,
            easing=tr.easing,
            start_delay_s=tr.start_delay_s,
            active=tr.active,
            channel_type=tr.channel_type,
            intensity=tr.intensity,
        )
        self.trains[rear_id] = rear
        self._recompute_cars_and_coverage()
        self._notify()
        return front, rear

    # ── Live Chase Simulation Stepping & Coverage ───────────────────────────

    def _edge_length(self, edge: RouteEdge) -> float:
        a = self.nodes.get(edge.src_id)
        b = self.nodes.get(edge.dst_id)
        if a is None or b is None:
            return 1.0
        return max(1.0, math.hypot(b.x - a.x, b.y - a.y))

    def _next_edge_from_node(self, node_id: str, prev_edge_id: str) -> RouteEdge | None:
        node = self.nodes.get(node_id)
        out = self.outgoing_edges(node_id)
        if not out:
            return None
        if node is not None and node.is_switch:
            chosen = out[node.active_branch % len(out)]
            if node.auto_alternate:
                self.toggle_switch(node_id)
            return chosen
        for e in out:
            if e.edge_id != prev_edge_id:
                return e
        return out[0]

    def step(self, dt_s: float) -> dict[str, float]:
        """Advance all active trains by `dt_s`, update coverage preview & live mixer."""
        dt = max(0.0, float(dt_s))
        self.sim_time_s += dt
        for tid, tr in list(self.trains.items()):
            if not tr.active or tr.head_edge_id not in self.edges:
                continue
            if self.sim_time_s < tr.start_delay_s:
                continue
            edge = self.edges[tr.head_edge_id]
            length = self._edge_length(edge)
            delta_t = ((tr.speed * tr.throttle * dt) / length) * tr.direction
            new_t = tr.head_t + delta_t
            new_edge_id = tr.head_edge_id
            new_dir = tr.direction
            still_active = True

            if new_t > 1.0 or new_t < 0.0:
                arrival_node = edge.dst_id if new_t > 1.0 else edge.src_id
                nxt = self._next_edge_from_node(arrival_node, edge.edge_id)
                if nxt is not None and tr.run_mode != "bounce":
                    overflow = (new_t - 1.0) if new_t > 1.0 else -new_t
                    new_edge_id = nxt.edge_id
                    if nxt.src_id == arrival_node:
                        new_dir = 1
                        new_t = max(0.0, min(1.0, overflow))
                    else:
                        new_dir = -1
                        new_t = max(0.0, min(1.0, 1.0 - overflow))
                elif tr.run_mode == "bounce":
                    new_dir = -tr.direction
                    new_t = max(0.0, min(1.0, 2.0 - new_t if new_t > 1.0 else -new_t))
                elif tr.run_mode == "once":
                    new_t = max(0.0, min(1.0, new_t))
                    still_active = False
                else:  # loop on single edge
                    new_t = new_t % 1.0

            self.trains[tid] = RouteTrain(
                train_id=tr.train_id,
                name=tr.name,
                head_edge_id=new_edge_id,
                head_t=new_t,
                direction=new_dir,
                speed=tr.speed,
                throttle=tr.throttle,
                car_count=tr.car_count,
                car_spacing=tr.car_spacing,
                run_mode=tr.run_mode,
                easing=tr.easing,
                start_delay_s=tr.start_delay_s,
                active=still_active,
                channel_type=tr.channel_type,
                intensity=tr.intensity,
                coupled_with=tr.coupled_with,
            )

        self._recompute_cars_and_coverage()
        if self.live_output_enabled:
            self.push_to_mixer()
        self._notify()
        return dict(self.coverage_by_fixture)

    def _recompute_cars_and_coverage(self) -> None:
        self.car_positions.clear()
        for tid, tr in self.trains.items():
            edge = self.edges.get(tr.head_edge_id)
            if edge is None:
                continue
            a = self.nodes.get(edge.src_id)
            b = self.nodes.get(edge.dst_id)
            if a is None or b is None:
                continue
            cars: list[tuple[float, float]] = []
            for c_idx in range(tr.car_count):
                raw_t = tr.head_t - c_idx * tr.car_spacing * tr.direction
                t_clamped = raw_t % 1.0 if tr.run_mode == "loop" else max(0.0, min(1.0, raw_t))
                u = apply_route_easing(t_clamped, tr.easing)
                cars.append((a.x + (b.x - a.x) * u, a.y + (b.y - a.y) * u))
            self.car_positions[tid] = cars

        # Compute fixture coverage preview from proximity to cars
        rad = max(5.0, float(self.coverage_radius))
        cov: dict[str, float] = {}
        for fx in self._document().fixtures:
            best = 0.0
            for tid, cars in self.car_positions.items():
                tr = self.trains[tid]
                for cx, cy in cars:
                    d = math.hypot(fx.pos_x - cx, fx.pos_y - cy)
                    if d <= rad:
                        val = (1.0 - d / rad) * tr.intensity
                        if val > best:
                            best = val
            cov[fx.id] = max(0.0, min(1.0, best))
        self.coverage_by_fixture = cov

    # ── Output Routing via ctx.mixer ────────────────────────────────────────

    def set_output_layer(self, layer: DmxLayerId) -> None:
        if self.live_output_enabled and layer != self.output_layer:
            self.clear_mixer_layer(self.output_layer)
        self.output_layer = layer
        if self.live_output_enabled:
            self.push_to_mixer()
        self._notify()

    def set_live_output(self, enabled: bool) -> None:
        self.live_output_enabled = bool(enabled)
        if not self.live_output_enabled:
            self.clear_mixer_layer(self.output_layer)
        else:
            self.push_to_mixer()
        self._notify()

    def clear_mixer_layer(self, layer: DmxLayerId | None = None) -> None:
        mixer = getattr(self._ctx, "mixer", None) if self._ctx is not None else None
        if mixer is not None and hasattr(mixer, "clear_layer"):
            mixer.clear_layer(layer or self.output_layer)

    def push_to_mixer(self) -> None:
        mixer = getattr(self._ctx, "mixer", None) if self._ctx is not None else None
        if mixer is None or not hasattr(mixer, "submit_layer"):
            return
        doc = self._document()
        profiles = {p.id: p for p in doc.fixture_profiles}
        by_uni_ch: dict[int, bytearray] = {}
        by_uni_mask: dict[int, bytearray] = {}
        for fx in doc.fixtures:
            lvl = self.coverage_by_fixture.get(fx.id, 0.0)
            addr = fx.start_channel - 1 + self._channel_offset(fx.def_id, profiles)
            if not 0 <= addr < DMX_CHANNELS_PER_UNIVERSE:
                continue
            buf = by_uni_ch.setdefault(fx.universe, bytearray(ZERO_UNIVERSE_BYTES))
            mask = by_uni_mask.setdefault(fx.universe, bytearray(DMX_CHANNELS_PER_UNIVERSE))
            buf[addr] = max(0, min(255, round(lvl * 255.0)))
            mask[addr] = 1
        for uni, buf in by_uni_ch.items():
            mixer.submit_layer(
                DmxMixRequest(
                    layer=self.output_layer,
                    universe=uni,
                    channels=bytes(buf),
                    active_mask=bytes(by_uni_mask[uni]),
                    mix_mode=MixMode.DIRECT,
                    source_id="route_animator",
                )
            )

    def _channel_offset(self, def_id: str, profiles: Mapping[str, Any]) -> int:
        prof = profiles.get(def_id)
        if prof is not None and getattr(prof, "channels", None):
            for idx, ch in enumerate(prof.channels):
                if ch.lower() == "dimmer":
                    return idx
        return 0

    # ── Bake to Timeline ────────────────────────────────────────────────────

    def bake_to_timeline(
        self,
        *,
        start_time_s: float = 0.0,
        duration_s: float = 4.0,
        sample_rate_hz: float = 40.0,
        track_id: str = "",
    ) -> Clip | None:
        doc = self._document()
        if not doc.fixtures:
            return None
        profiles = {p.id: p for p in doc.fixture_profiles}
        dur = max(0.2, float(duration_s))
        rate = max(1.0, float(sample_rate_hz))
        n_frames = max(2, round(dur * rate))
        dt = dur / float(n_frames - 1)
        primary_uni = doc.fixtures[0].universe
        was_live = self.live_output_enabled
        self.live_output_enabled = False
        frames: list[DmxFrame] = []
        for idx in range(n_frames):
            cov = self.step(dt if idx > 0 else 0.0)
            buf = bytearray(ZERO_UNIVERSE_BYTES)
            for fx in doc.fixtures:
                if fx.universe != primary_uni:
                    continue
                addr = fx.start_channel - 1 + self._channel_offset(fx.def_id, profiles)
                if 0 <= addr < DMX_CHANNELS_PER_UNIVERSE:
                    buf[addr] = max(0, min(255, round(cov.get(fx.id, 0.0) * 255.0)))
            frames.append(DmxFrame(universe=primary_uni, timestamp=idx * dt, data=bytes(buf)))
        self.live_output_enabled = was_live

        target_track = (
            doc.get_track(track_id) if track_id else next((t for t in doc.tracks if t.kind == TrackKind.DMX), None)
        )
        if target_track is None:
            target_track = Track(id=f"trk_{uuid.uuid4().hex[:8]}", name="Route Chase", kind=TrackKind.DMX)
            tracks = (*doc.tracks, target_track)
        else:
            tracks = doc.tracks

        clip = Clip(
            id=f"clip_{uuid.uuid4().hex[:8]}",
            track_id=target_track.id,
            frames=tuple(frames),
            clip_universes=(primary_uni,),
            timing=ClipTiming(start_time=float(start_time_s), duration=dur, source_duration=dur),
            metadata=ClipMetadata(label=f"Route:{len(self.trains)} trains"),
        )
        new_tracks = tuple(
            msgspec.structs.replace(t, clips=(*t.clips, clip)) if t.id == target_track.id else t for t in tracks
        )
        prog_dict = {
            "id": "route_main",
            "nodes": [n.to_dict() for n in self.nodes.values()],
            "edges": [e.to_dict() for e in self.edges.values()],
            "trains": [t.to_dict() for t in self.trains.values()],
        }
        ra_doc = msgspec.structs.replace(
            doc.substores.route_animator_state,
            programs=(prog_dict,),
            active_program_id="route_main",
        )
        new_sub = msgspec.structs.replace(doc.substores, route_animator_state=ra_doc)
        new_doc = msgspec.structs.replace(doc, tracks=new_tracks, substores=new_sub)
        session = getattr(self._ctx, "session", None) if self._ctx is not None else None
        if session is not None and hasattr(session, "replace_document"):
            session.replace_document(new_doc, label="Bake Route Animator chase", record_undo=True)
        self._notify()
        return clip


__all__ = [
    "ROUTE_EASINGS",
    "RouteAnimatorViewModel",
    "RouteEdge",
    "RouteNode",
    "RouteRunMode",
    "RouteTrain",
    "apply_route_easing",
]
