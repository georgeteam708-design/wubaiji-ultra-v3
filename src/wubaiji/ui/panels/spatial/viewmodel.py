"""Pure headless Boat Oarsmen Spatial Choreography ViewModel (ZERO Qt imports)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import msgspec

from wubaiji.domain.dmx import ZERO_UNIVERSE_BYTES, DmxFrame
from wubaiji.domain.enums import TrackKind
from wubaiji.domain.fixtures import FixtureInstance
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
        self._sync_selection_from_ctx()
        self._subscribe_ctx()

    def _subscribe_ctx(self) -> None:
        if self._ctx is None:
            return
        events = getattr(self._ctx, "events", None)
        if events is not None and hasattr(events, "subscribe"):
            events.subscribe("selection.fixtures_changed", lambda _p: self._sync_selection_from_ctx())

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
        for attr in ("selected_fixture_ids", "fixture_ids", "ordered_fixture_ids"):
            val = getattr(sel, attr, None)
            if val is not None:
                ids_obj = val() if callable(val) else val
                break
        if ids_obj is not None:
            self.selected_ids = [str(fid) for fid in ids_obj]
            self._notify()

    def active_fixtures(self) -> list[FixtureInstance]:
        doc = self._document()
        if not self.selected_ids:
            return list(doc.fixtures)
        fmap = {fx.id: fx for fx in doc.fixtures}
        matched = [fmap[fid] for fid in self.selected_ids if fid in fmap]
        return matched if matched else list(doc.fixtures)

    def fixture_base_positions_m(self) -> dict[str, Vec3]:
        """Return `{fixture_id: (x_m, y_m, z_m)}` using world meters or cm/100."""
        out: dict[str, Vec3] = {}
        for fx in self._document().fixtures:
            xm = fx.world_x if (fx.world_x != 0.0 or fx.world_z != 0.0) else fx.pos_x / 100.0
            ym = fx.world_z if (fx.world_x != 0.0 or fx.world_z != 0.0) else fx.pos_y / 100.0
            zm = fx.pos_z / 100.0
            out[fx.id] = (float(xm), float(ym), float(zm))
        return out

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
        kind: FormationKind | None = None,
        *,
        center: tuple[float, float] = (0.0, 0.0),
        radius_m: float | None = None,
        inversion: InversionMode | str | None = None,
        push_live: bool = True,
    ) -> list[SpatialPoseOverride]:
        if kind is not None:
            self.formation_kind = kind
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
        all_fxs = self._document().fixtures
        index_by_id = {fx.id: idx for idx, fx in enumerate(all_fxs)}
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

        target_track = (
            doc.get_track(track_id) if track_id else next((t for t in doc.tracks if t.kind == TrackKind.DMX), None)
        )
        if target_track is None:
            target_track = Track(id=f"trk_{uuid.uuid4().hex[:8]}", name="Spatial Choreography", kind=TrackKind.DMX)
            tracks = (*doc.tracks, target_track)
        else:
            tracks = doc.tracks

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
        new_doc = msgspec.structs.replace(doc, tracks=new_tracks, substores=new_sub)
        session = getattr(self._ctx, "session", None) if self._ctx is not None else None
        if session is not None and hasattr(session, "replace_document"):
            session.replace_document(new_doc, label=f"Bake Spatial {self.formation_kind}", record_undo=True)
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
