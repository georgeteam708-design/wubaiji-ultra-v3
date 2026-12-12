"""Pure headless Boat Oarsmen Spatial Choreography ViewModel (ZERO Qt imports)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, cast

import msgspec

from wubaiji.application.commands import get_document_tracks, with_document_tracks
from wubaiji.domain.dmx import ZERO_UNIVERSE_BYTES, DmxFrame
from wubaiji.domain.enums import TrackKind
from wubaiji.domain.fixtures import FixtureInstance, resolve_fixture_position_m
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipMetadata, ClipTiming, Track
from wubaiji.plugins.engines.spatial_motion import (
    FORMATION_GENERATORS,
    INVERSION_MODES,
    QUALITY_PRESETS,
    TRANSITION_STYLES,
    FormationKind,
    InversionMode,
    SecondOrderDynamics,
    TransitionStyle,
    Vec3,
    apply_inversion,
    assign_anti_crossing,
    generate_butterfly,
    generate_circle_formation,
    generate_formation,
    generate_line,
    generate_matrix,
    generate_polygon,
    generate_rose_curve,
    generate_star,
    sample_polyline_at,
    sample_svg_path,
    sample_text_outline,
)
from wubaiji.ports.services import SpatialPoseOverride


@dataclass(frozen=True, slots=True)
class MotionRail:
    """User-authored polyline path rail in stage meters."""

    rail_id: str
    name: str
    points: tuple[Vec3, ...] = ()
    closed: bool = False
    duration_s: float = 8.0
    loop: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "rail_id": self.rail_id,
            "name": self.name,
            "points": [list(p) for p in self.points],
            "closed": self.closed,
            "duration_s": self.duration_s,
            "loop": self.loop,
        }


def sample_polyline(points: Sequence[Vec3], u: float, *, closed: bool = False) -> Vec3:
    """Delegate polyline sampling to canonical `spatial_motion.sample_polyline_at`."""
    pos, _ = sample_polyline_at(points, u, closed=closed)
    return pos


@dataclass(frozen=True, slots=True)
class _FixtureLayout:
    fixtures: tuple[FixtureInstance, ...]
    owned: Mapping[str, Vec3]
    indices: Mapping[str, int]
    positions: Mapping[str, Vec3]

    def matches(self, doc: ProjectDocument) -> bool:
        return self.fixtures is doc.fixtures and self.owned is doc.substores.engine3d_state.owned_positions


class SpatialChoreographyViewModel:
    """Headless ViewModel for Boat Oarsmen 2D/3D spatial choreography stage."""

    def __init__(self, ctx: Any = None) -> None:
        self._ctx = ctx
        self.formation_kind: FormationKind = "circle_formation"
        self.inversion_mode: InversionMode | str = "rigid"
        self.transition_style: TransitionStyle | str = "arc"
        self.quality_preset: str = "aerial"
        self.radius_m: float = 6.0
        self.rows: int = 2
        self.sides: int = 5
        self.petals: int = 5
        self.svg_d: str = "M -4 -4 L 4 -4 L 4 4 L -4 4 Z"
        self.text_outline: str = "WBJ"
        self.playing: bool = False
        self.live_push_enabled: bool = True
        self.playhead_s: float = 0.0
        self.duration_s: float = 8.0
        self.inspector_open: bool = False  # Collapsed by default => >=92% stage viewport footprint!
        self.selected_ids: list[str] = []
        self.rails: list[MotionRail] = []
        self.active_rail_id: str = ""
        self.ghost_targets: list[Vec3] = []
        self.assignment_rays: list[tuple[Vec3, Vec3]] = []
        self.live_poses: dict[str, Vec3] = {}
        aerial_cfg = QUALITY_PRESETS["aerial"]
        self.spring_f: float = aerial_cfg["f"]
        self.spring_zeta: float = aerial_cfg["zeta"]
        self.spring_r: float = aerial_cfg["r"]
        self.dynamics = SecondOrderDynamics.from_preset((), "aerial")
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._in_self_commit: bool = False
        self._layout: _FixtureLayout | None = None
        self._load_from_session()
        self._sync_selection_from_ctx()
        self._subscribe_ctx()

    def _subscribe_ctx(self) -> None:
        if self._ctx is None:
            return
        session = getattr(self._ctx, "session", None)
        if session is not None and hasattr(session, "subscribe_changes"):
            unsub = session.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)
        sel = getattr(self._ctx, "selection", None)
        if sel is not None and hasattr(sel, "subscribe"):
            unsub = sel.subscribe(lambda _s: self._sync_selection_from_ctx())
            if callable(unsub):
                self._unsubs.append(unsub)
        events = getattr(self._ctx, "events", None)
        if events is not None and hasattr(events, "subscribe"):
            unsub = events.subscribe("selection.fixtures_changed", lambda _p: self._sync_selection_from_ctx())
            if callable(unsub):
                self._unsubs.append(unsub)

    def _load_from_session(self) -> None:
        st = self._document().substores.spatial_layout_state
        self.rails = [
            MotionRail(
                rail_id=str(r.get("rail_id") or f"rail_{uuid.uuid4().hex[:6]}"),
                name=str(r.get("name") or "Motion Rail"),
                points=tuple((float(p[0]), float(p[1]), float(p[2])) for p in (r.get("points") or ()) if len(p) >= 3),
                closed=bool(r.get("closed", False)),
                duration_s=max(0.2, float(r.get("duration_s", 8.0))),
                loop=bool(r.get("loop", True)),
            )
            for r in st.motion_rails
            if isinstance(r, dict)
        ]
        self.active_rail_id = self.rails[-1].rail_id if self.rails else ""
        fk = st.extra.get("formation_kind")
        self.formation_kind = (
            cast("FormationKind", fk) if isinstance(fk, str) and fk in FORMATION_GENERATORS else "circle_formation"
        )
        inv = st.extra.get("inversion_mode")
        self.inversion_mode = str(inv) if isinstance(inv, str) and inv in INVERSION_MODES else "rigid"
        qp = st.extra.get("quality_preset")
        self.quality_preset = str(qp) if isinstance(qp, str) and qp in QUALITY_PRESETS else "aerial"
        ts = st.extra.get("transition_style")
        self.transition_style = str(ts) if isinstance(ts, str) and ts in TRANSITION_STYLES else "arc"
        self.ghost_targets = []
        self.assignment_rays = []
        self.live_poses = {}

    def _on_session_changed(self, _doc: ProjectDocument) -> None:
        if self._layout is not None and not self._layout.matches(_doc):
            self._layout = None
            self.dynamics.reset(())
        if self._in_self_commit:
            return
        self._load_from_session()
        self._sync_selection_from_ctx()
        self._notify()

    def dispose(self) -> None:
        self._layout = None
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()

    def add_listener(self, fn: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(fn)

        def _unsub() -> None:
            if fn in self._listeners:
                self._listeners.remove(fn)

        return _unsub

    def _notify(self) -> None:
        for fn in list(self._listeners):
            fn()

    def _document(self) -> ProjectDocument:
        session = getattr(self._ctx, "session", None) if self._ctx is not None else None
        if session is not None and hasattr(session, "document"):
            return session.document
        return ProjectDocument()

    def _sync_selection_from_ctx(self) -> None:
        sel = getattr(self._ctx, "selection", None) if self._ctx is not None else None
        if sel is None:
            return
        ids_obj: Any = None
        for attr in ("fixture_ids", "selected_fixture_ids", "ordered_fixture_ids"):
            val = getattr(sel, attr, None)
            if val is not None:
                ids_obj = val() if callable(val) else val
                break
        if ids_obj is not None:
            self.selected_ids = [str(fid) for fid in ids_obj]
            self._notify()

    def _fixture_layout(self) -> _FixtureLayout:
        """Reuse the fixture index and coordinates across playback, painting and baking."""
        doc = self._document()
        if self._layout is not None and self._layout.matches(doc):
            return self._layout
        owned = doc.substores.engine3d_state.owned_positions
        indices: dict[str, int] = {}
        out: dict[str, Vec3] = {}
        for i, fx in enumerate(doc.fixtures):
            indices[fx.id] = i
            x, height, depth = resolve_fixture_position_m(fx, owned)
            out[fx.id] = (x, depth, height)
        self._layout = _FixtureLayout(doc.fixtures, owned, MappingProxyType(indices), MappingProxyType(out))
        return self._layout

    def active_fixtures(self) -> list[FixtureInstance]:
        layout = self._fixture_layout()
        matched = [layout.fixtures[layout.indices[fid]] for fid in self.selected_ids if fid in layout.indices]
        return matched if matched else list(layout.fixtures)

    def fixture_base_positions_m(self) -> Mapping[str, Vec3]:
        """Map the Y-up 3D scene to spatial layout's (X, depth, height) in metres."""
        return self._fixture_layout().positions

    @staticmethod
    def viewport_ratio(total_w: float, total_h: float, *, inspector_w: float = 0.0, toolbar_h: float = 34.0) -> float:
        """Compute stage canvas area ratio; >=0.92 in oarsmen layout when inspector collapsed."""
        area = max(1.0, float(total_w) * float(total_h))
        stage_w = max(0.0, float(total_w) - float(inspector_w))
        stage_h = max(0.0, float(total_h) - float(toolbar_h))
        return (stage_w * stage_h) / area

    # ── Quality & Dynamics ──────────────────────────────────────────────────

    def set_quality_preset(self, preset: str) -> dict[str, float]:
        cfg = QUALITY_PRESETS.get(preset, QUALITY_PRESETS["aerial"])
        self.quality_preset = preset if preset in QUALITY_PRESETS else "aerial"
        self.set_dynamics_params(f=cfg["f"], zeta=cfg["zeta"], r=cfg["r"])
        return dict(cfg)

    def set_dynamics_params(self, *, f: float, zeta: float, r: float) -> None:
        self.spring_f = max(0.05, float(f))
        self.spring_zeta = max(0.05, float(zeta))
        self.spring_r = float(r)
        self.dynamics.set_params(f=self.spring_f, zeta=self.spring_zeta, r=self.spring_r)
        self._notify()

    # ── Formation Generation & Live Push ────────────────────────────────────

    def apply_formation(
        self,
        kind: FormationKind | str | None = None,
        *,
        center: tuple[float, float] = (0.0, 0.0),
        radius_m: float | None = None,
        inversion: InversionMode | str | None = None,
        push_live: bool = True,
    ) -> list[SpatialPoseOverride]:
        if isinstance(kind, str):
            if kind not in FORMATION_GENERATORS:
                raise KeyError(f"Unknown formation generator: {kind!r}")
            self.formation_kind = cast("FormationKind", kind)
        elif kind is not None and not isinstance(kind, bool):
            raise TypeError(f"Formation kind must be a string, got {type(kind).__name__}")
        if radius_m is not None:
            self.radius_m = max(0.2, float(radius_m))
        if inversion is not None:
            self.inversion_mode = inversion
        fxs = self.active_fixtures()
        if not fxs:
            self.ghost_targets = []
            self.assignment_rays = []
            self.live_poses = {}
            self._notify()
            return []
        base_map = self.fixture_base_positions_m()
        sources = [base_map[fx.id] for fx in fxs]
        raw_targets = generate_formation(
            self.formation_kind,
            len(fxs),
            center=center,
            radius=self.radius_m,
            rows=self.rows,
            sides=self.sides,
            petals=self.petals,
            svg_d=self.svg_d,
            text=self.text_outline,
        )
        inv_targets = apply_inversion(raw_targets, self.inversion_mode)
        order = assign_anti_crossing(sources, inv_targets)
        ordered_targets = [inv_targets[j] for j in order]
        self.ghost_targets = list(ordered_targets)
        self.assignment_rays = list(zip(sources, ordered_targets, strict=True))
        self.dynamics.reset(sources)
        self.live_poses = {fx.id: ordered_targets[i] for i, fx in enumerate(fxs)}
        poses = self._build_pose_overrides(fxs, ordered_targets)
        if push_live and self.live_push_enabled:
            self.push_poses_to_render3d(poses)
        self._notify()
        return poses

    # ── Rail / Path Authoring ───────────────────────────────────────────────

    def add_rail(
        self,
        points: Sequence[Vec3],
        *,
        name: str = "Motion Rail",
        closed: bool = False,
        duration_s: float = 8.0,
    ) -> MotionRail:
        rail = MotionRail(
            rail_id=f"rail_{uuid.uuid4().hex[:8]}",
            name=name,
            points=tuple((float(p[0]), float(p[1]), float(p[2])) for p in points),
            closed=closed,
            duration_s=max(0.2, float(duration_s)),
        )
        self.rails.append(rail)
        self.active_rail_id = rail.rail_id
        self._notify()
        return rail

    def active_rail(self) -> MotionRail | None:
        return next((r for r in self.rails if r.rail_id == self.active_rail_id), None)

    def step(self, dt_s: float) -> list[SpatialPoseOverride]:
        """Advance playback & spring dynamics by `dt_s` and push poses to `ctx.render3d`."""
        fxs = self.active_fixtures()
        if not fxs:
            return []
        dur = max(0.2, float(self.duration_s))
        self.playhead_s = (self.playhead_s + max(0.0, float(dt_s))) % dur
        u = self.playhead_s / dur
        rail = self.active_rail()
        if rail is not None and len(rail.points) >= 2:
            targets: list[Vec3] = []
            for i in range(len(fxs)):
                lag = (i / max(1, len(fxs))) * 0.25
                rail_u = (u - lag) % 1.0 if rail.loop else max(0.0, u - lag)
                targets.append(sample_polyline(rail.points, rail_u, closed=rail.closed))
        elif self.ghost_targets and len(self.ghost_targets) == len(fxs):
            targets = list(self.ghost_targets)
        else:
            base_map = self.fixture_base_positions_m()
            targets = [base_map[fx.id] for fx in fxs]

        arr = self.dynamics.update(dt_s, targets)
        current: list[Vec3] = [(float(row[0]), float(row[1]), float(row[2])) for row in arr]
        self.live_poses = {fx.id: current[i] for i, fx in enumerate(fxs)}
        poses = self._build_pose_overrides(fxs, current)
        if self.live_push_enabled:
            self.push_poses_to_render3d(poses)
        self._notify()
        return poses

    def _build_pose_overrides(
        self,
        fxs: Sequence[FixtureInstance],
        positions_m: Sequence[Vec3],
    ) -> list[SpatialPoseOverride]:
        index_by_id = self._fixture_layout().indices
        poses: list[SpatialPoseOverride] = []
        for fx, pos in zip(fxs, positions_m, strict=True):
            idx = index_by_id.get(fx.id, 0)
            poses.append(SpatialPoseOverride(fixture_index=idx, x=pos[0], y=pos[2], z=pos[1], yaw_rad=0.0))
        return poses

    def push_poses_to_render3d(self, poses: Sequence[SpatialPoseOverride]) -> None:
        render3d = getattr(self._ctx, "render3d", None) if self._ctx is not None else None
        if render3d is not None and hasattr(render3d, "push_spatial_poses"):
            render3d.push_spatial_poses(poses)

    # ── Bake to Timeline ────────────────────────────────────────────────────

    def bake_to_timeline(
        self,
        *,
        start_time_s: float = 0.0,
        duration_s: float | None = None,
        sample_rate_hz: float = 40.0,
        track_id: str = "",
    ) -> Clip | None:
        """Bake spatial choreography poses into a Timeline Clip + persist `spatial_layout_state`."""
        fxs = self.active_fixtures()
        if not fxs:
            return None
        dur = max(0.2, float(duration_s if duration_s is not None else self.duration_s))
        rate = max(1.0, float(sample_rate_hz))
        n_frames = max(2, round(dur * rate))
        doc = self._document()

        saved_playhead = self.playhead_s
        self.playhead_s = 0.0
        frames: list[DmxFrame] = []
        traj_x: list[tuple[float, float]] = []
        traj_y: list[tuple[float, float]] = []
        dt = dur / float(n_frames - 1)
        for step_idx in range(n_frames):
            t_local = step_idx * dt
            poses = self.step(dt if step_idx > 0 else 0.0)
            if poses:
                traj_x.append((t_local, sum(p.x for p in poses) / len(poses)))
                traj_y.append((t_local, sum(p.z for p in poses) / len(poses)))
            buf = bytearray(ZERO_UNIVERSE_BYTES)
            for fx in fxs:
                pos = self.live_poses.get(fx.id, (0.0, 0.0, 0.0))
                ch0 = max(0, min(511, fx.start_channel - 1))
                buf[ch0] = max(0, min(255, round(128.0 + pos[0] * 10.0)))
                if ch0 + 1 < 512:
                    buf[ch0 + 1] = max(0, min(255, round(128.0 + pos[1] * 10.0)))
            frames.append(DmxFrame(universe=fxs[0].universe, timestamp=t_local, data=bytes(buf)))
        self.playhead_s = saved_playhead

        existing_tracks = get_document_tracks(doc)
        target_track = (
            next((t for t in existing_tracks if t.id == track_id), None)
            if track_id
            else next((t for t in existing_tracks if t.kind == TrackKind.DMX), None)
        )
        if target_track is None:
            target_track = Track(id=f"trk_{uuid.uuid4().hex[:8]}", name="Spatial Choreography", kind=TrackKind.DMX)
            tracks = (*existing_tracks, target_track)
        else:
            tracks = existing_tracks

        clip = Clip(
            id=f"clip_{uuid.uuid4().hex[:8]}",
            track_id=target_track.id,
            frames=tuple(frames),
            clip_universes=tuple(sorted({fx.universe for fx in fxs})),
            timing=ClipTiming(start_time=float(start_time_s), duration=dur, source_duration=dur),
            metadata=ClipMetadata(
                label=f"Spatial:{self.formation_kind}",
                trajectories={"spatial_x_m": tuple(traj_x), "spatial_z_m": tuple(traj_y)},
            ),
        )
        new_tracks = tuple(
            msgspec.structs.replace(t, clips=(*t.clips, clip)) if t.id == target_track.id else t for t in tracks
        )
        spatial_doc = msgspec.structs.replace(
            doc.substores.spatial_layout_state,
            revision=doc.substores.spatial_layout_state.revision + 1,
            motion_rails=tuple(r.to_dict() for r in self.rails),
            extra={
                **doc.substores.spatial_layout_state.extra,
                "formation_kind": self.formation_kind,
                "inversion_mode": str(self.inversion_mode),
                "quality_preset": self.quality_preset,
                "transition_style": str(self.transition_style),
            },
        )
        new_sub = msgspec.structs.replace(doc.substores, spatial_layout_state=spatial_doc)
        new_doc = msgspec.structs.replace(with_document_tracks(doc, new_tracks), substores=new_sub)
        session = getattr(self._ctx, "session", None) if self._ctx is not None else None
        if session is not None and hasattr(session, "replace_document"):
            self._in_self_commit = True
            try:
                session.replace_document(new_doc, label=f"Bake Spatial {self.formation_kind}", record_undo=True)
            finally:
                self._in_self_commit = False
        self._notify()
        return clip


__all__ = [
    "FORMATION_GENERATORS",
    "INVERSION_MODES",
    "QUALITY_PRESETS",
    "TRANSITION_STYLES",
    "FormationKind",
    "InversionMode",
    "MotionRail",
    "SecondOrderDynamics",
    "SpatialChoreographyViewModel",
    "TransitionStyle",
    "Vec3",
    "apply_inversion",
    "assign_anti_crossing",
    "generate_butterfly",
    "generate_circle_formation",
    "generate_formation",
    "generate_line",
    "generate_matrix",
    "generate_polygon",
    "generate_rose_curve",
    "generate_star",
    "sample_polyline",
    "sample_svg_path",
    "sample_text_outline",
]
