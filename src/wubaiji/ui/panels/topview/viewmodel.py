"""Pure headless TopView ViewModel (ZERO Qt imports)."""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, Literal

import msgspec

from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE
from wubaiji.domain.fixtures import FixtureGroup, FixtureInstance, FixtureProfile, resolve_fixture_position_m
from wubaiji.domain.project import ProjectDocument
from wubaiji.ui.theme.tokens import GROUP_SWATCH_PALETTE as WING_PALETTE

from ._geometry import (
    GRID_BASE_STEP,
    MAX_VIEW_SCALE,
    MIN_VIEW_SCALE,
    AlignMode,
    Camera2D,
    DistributeAxis,
    FixtureTelemetry,
    FloorplanOverlay,
    MirrorAxis,
    PointLayoutShape,
    PointLayoutSpec,
    SelectionTool,
    _point_to_segment_distance,
    generate_point_layout,
    grid_step_for,
    point_in_polygon,
    snap_to_step,
)


class TopViewViewModel:
    """Headless TopView ViewModel managing camera, selection, geometry edits, telemetry, and floorplan."""

    def __init__(self, ctx: Any = None) -> None:
        self._ctx = ctx
        self.camera = Camera2D()
        self.tool: SelectionTool = "select"
        self.snap_enabled: bool = True
        self.crosshair_enabled: bool = True
        self.telemetry_enabled: bool = True
        self.wing_count: int = 1
        self.wing_bands_visible: bool = False
        self.show_order_badges: bool = True
        self.selected_ids: list[str] = []
        self.active_group_id: str = ""
        self.floorplan = FloorplanOverlay()
        self.telemetry: dict[str, FixtureTelemetry] = {}
        self.point_layout_spec = PointLayoutSpec()
        self.point_layout_preview: list[tuple[float, float]] = []
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._in_self_commit: bool = False
        self._sync_from_document()
        self._sync_from_selection_store()
        self._subscribe_ctx()

    # ── Context & Subscription Helpers ──────────────────────────────────────

    def _subscribe_ctx(self) -> None:
        if self._ctx is None:
            return
        session = getattr(self._ctx, "session", None)
        if session is not None and hasattr(session, "subscribe_changes"):
            unsub = session.subscribe_changes(lambda _doc: self._on_document_changed())
            if callable(unsub):
                self._unsubs.append(unsub)
        sel = getattr(self._ctx, "selection", None)
        if sel is not None and hasattr(sel, "subscribe"):
            unsub = sel.subscribe(lambda _s: self._sync_from_selection_store())
            if callable(unsub):
                self._unsubs.append(unsub)
        events = getattr(self._ctx, "events", None)
        if events is not None and hasattr(events, "subscribe"):
            unsub = events.subscribe("selection.fixtures_changed", lambda _p: self._sync_from_selection_store())
            if callable(unsub):
                self._unsubs.append(unsub)

    def dispose(self) -> None:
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

    def _commit_document(self, new_doc: ProjectDocument, *, label: str, bump_patch: bool = False) -> ProjectDocument:
        session = getattr(self._ctx, "session", None) if self._ctx is not None else None
        if session is not None and hasattr(session, "replace_document"):
            self._in_self_commit = True
            try:
                committed = session.replace_document(new_doc, label=label, record_undo=True, bump_patch_rev=bump_patch)
            finally:
                self._in_self_commit = False
        else:
            committed = new_doc
        self._notify()
        return committed

    def _on_document_changed(self) -> None:
        if self._in_self_commit:
            return
        self._sync_from_document()
        self._notify()

    def _sync_from_document(self) -> None:
        doc = self._document()
        fp_raw = doc.substores.topview_state.extra.get("floorplan")
        if isinstance(fp_raw, Mapping):
            self.floorplan = FloorplanOverlay.from_dict(fp_raw)
        else:
            self.floorplan = FloorplanOverlay()

    def _sync_from_selection_store(self) -> None:
        sel = getattr(self._ctx, "selection", None) if self._ctx is not None else None
        if sel is None:
            return
        ids: Any = None
        for attr in ("fixture_ids", "selected_fixture_ids", "ordered_fixture_ids"):
            val = getattr(sel, attr, None)
            if val is not None:
                ids = val() if callable(val) else val
                break
        if ids is not None:
            new_ids = [str(fid) for fid in ids]
            if new_ids != self.selected_ids:
                self.selected_ids = new_ids
                self._notify()

    def _push_selection_store(self) -> None:
        if self._ctx is None:
            return
        sel = getattr(self._ctx, "selection", None)
        ordered = tuple(self.selected_ids)
        if sel is not None:
            for method_name in ("set_fixtures", "set_fixture_selection", "set_selected_fixtures"):
                fn = getattr(sel, method_name, None)
                if callable(fn):
                    fn(ordered)
                    break
            else:
                if hasattr(sel, "selected_fixture_ids"):
                    sel.selected_fixture_ids = ordered
        events = getattr(self._ctx, "events", None)
        if events is not None and hasattr(events, "publish"):
            events.publish("selection.fixtures_changed", {"fixture_ids": ordered, "source": "topview"})

    # ── Fixture Access & Geometry ───────────────────────────────────────────

    def fixtures(self) -> tuple[FixtureInstance, ...]:
        return self._document().fixtures

    def fixture_map(self) -> dict[str, FixtureInstance]:
        return {fx.id: fx for fx in self.fixtures()}

    def fixture_positions(self) -> dict[str, tuple[float, float]]:
        return {fx.id: (float(fx.pos_x), float(fx.pos_y)) for fx in self.fixtures()}

    def order_index(self, fixture_id: str) -> int | None:
        try:
            return self.selected_ids.index(fixture_id) + 1
        except ValueError:
            return None

    def wing_band_for_index(self, zero_based_idx: int) -> tuple[int, str]:
        """Return `(wing_index, hex_color)` using symmetric wing partitioning."""
        total = max(1, len(self.selected_ids) or len(self.fixtures()))
        wings = max(1, int(self.wing_count))
        if wings == 1:
            return 0, WING_PALETTE[0]
        half_wings = (wings + 1) // 2
        mirror_pos = min(zero_based_idx, max(0, total - 1 - zero_based_idx))
        wing_idx = min(wings - 1, (mirror_pos * half_wings) // max(1, (total + 1) // 2))
        return wing_idx, WING_PALETTE[wing_idx % len(WING_PALETTE)]

    def fit_to_fixtures(self) -> None:
        fxs = self.fixtures()
        if not fxs:
            self.camera.fit_to_bounds(-300.0, -200.0, 300.0, 200.0)
            self._notify()
            return
        xs = [fx.pos_x for fx in fxs]
        ys = [fx.pos_y for fx in fxs]
        self.camera.fit_to_bounds(min(xs), min(ys), max(xs), max(ys))
        self._notify()

    def snap_point(self, wx: float, wy: float, *, override_snap: bool | None = None) -> tuple[float, float]:
        use_snap = self.snap_enabled if override_snap is None else override_snap
        if not use_snap:
            return (float(wx), float(wy))
        step = grid_step_for(self.camera.scale)
        return (snap_to_step(wx, step), snap_to_step(wy, step))

    # ── Ordered Selection Tools ─────────────────────────────────────────────

    def set_selection(self, fixture_ids: Iterable[str], *, additive: bool = False) -> list[str]:
        valid = set(self.fixture_map())
        incoming = [fid for fid in fixture_ids if fid in valid]
        if additive:
            seen = set(self.selected_ids)
            out = list(self.selected_ids)
            for fid in incoming:
                if fid not in seen:
                    seen.add(fid)
                    out.append(fid)
        else:
            seen = set()
            out = []
            for fid in incoming:
                if fid not in seen:
                    seen.add(fid)
                    out.append(fid)
        self.selected_ids = out
        self._push_selection_store()
        self._notify()
        return list(self.selected_ids)

    def clear_selection(self) -> None:
        self.selected_ids = []
        self._push_selection_store()
        self._notify()

    def hit_test(self, wx: float, wy: float, *, radius_world: float | None = None) -> str | None:
        tol = radius_world if radius_world is not None else max(8.0, 14.0 / max(MIN_VIEW_SCALE, self.camera.scale))
        best_id: str | None = None
        best_d = tol
        for fx in self.fixtures():
            d = math.hypot(fx.pos_x - wx, fx.pos_y - wy)
            if d <= best_d:
                best_d = d
                best_id = fx.id
        return best_id

    def click_select(
        self,
        wx: float,
        wy: float,
        *,
        radius_world: float | None = None,
        additive: bool = False,
        toggle: bool = False,
    ) -> list[str]:
        hit = self.hit_test(wx, wy, radius_world=radius_world)
        if hit is None:
            if not additive and not toggle:
                self.clear_selection()
            return list(self.selected_ids)
        if toggle:
            if hit in self.selected_ids:
                nxt = [fid for fid in self.selected_ids if fid != hit]
                return self.set_selection(nxt, additive=False)
            return self.set_selection([hit], additive=True)
        return self.set_selection([hit], additive=additive)

    def box_select(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        *,
        additive: bool = False,
        sort_order: Literal["row_major", "x", "y"] = "row_major",
    ) -> list[str]:
        lo_x, hi_x = min(x0, x1), max(x0, x1)
        lo_y, hi_y = min(y0, y1), max(y0, y1)
        hits = [fx for fx in self.fixtures() if lo_x <= fx.pos_x <= hi_x and lo_y <= fx.pos_y <= hi_y]
        if sort_order == "x":
            hits.sort(key=lambda f: (f.pos_x, f.pos_y, f.id))
        elif sort_order == "y":
            hits.sort(key=lambda f: (f.pos_y, f.pos_x, f.id))
        else:
            hits.sort(key=lambda f: (round(f.pos_y / 10.0), f.pos_x, f.id))
        return self.set_selection([f.id for f in hits], additive=additive)

    def lasso_select(self, polygon_world: Sequence[tuple[float, float]], *, additive: bool = False) -> list[str]:
        if len(polygon_world) < 3:
            return list(self.selected_ids)
        hits = [fx for fx in self.fixtures() if point_in_polygon(fx.pos_x, fx.pos_y, polygon_world)]
        hits.sort(key=lambda f: (f.pos_x, f.pos_y, f.id))
        return self.set_selection([f.id for f in hits], additive=additive)

    def ring_select(
        self,
        cx: float,
        cy: float,
        inner_r: float,
        outer_r: float,
        *,
        clockwise: bool = True,
        start_angle_deg: float = -90.0,
        additive: bool = False,
    ) -> list[str]:
        r_lo, r_hi = min(inner_r, outer_r), max(inner_r, outer_r)
        a0 = math.radians(start_angle_deg)
        scored: list[tuple[float, float, str]] = []
        for fx in self.fixtures():
            dx, dy = fx.pos_x - cx, fx.pos_y - cy
            dist = math.hypot(dx, dy)
            if r_lo <= dist <= r_hi:
                ang = (math.atan2(dy, dx) - a0) % (2.0 * math.pi)
                if not clockwise:
                    ang = (2.0 * math.pi - ang) % (2.0 * math.pi)
                scored.append((ang, dist, fx.id))
        scored.sort()
        return self.set_selection([row[2] for row in scored], additive=additive)

    def line_select(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        *,
        half_width: float = 25.0,
        additive: bool = False,
    ) -> list[str]:
        scored: list[tuple[float, float, str]] = []
        for fx in self.fixtures():
            dist, t = _point_to_segment_distance(fx.pos_x, fx.pos_y, x0, y0, x1, y1)
            if dist <= half_width:
                scored.append((t, dist, fx.id))
        scored.sort()
        return self.set_selection([row[2] for row in scored], additive=additive)

    def spiral_select(
        self,
        cx: float,
        cy: float,
        max_r: float,
        *,
        turns: float = 2.0,
        clockwise: bool = True,
        additive: bool = False,
    ) -> list[str]:
        """Select fixtures inside `max_r` ordered along an outward Archimedean spiral."""
        r_limit = max(1.0, float(max_r))
        turn_count = max(0.25, float(turns))
        scored: list[tuple[float, str]] = []
        for fx in self.fixtures():
            dx, dy = fx.pos_x - cx, fx.pos_y - cy
            dist = math.hypot(dx, dy)
            if dist <= r_limit:
                ang = math.atan2(dy, dx) % (2.0 * math.pi)
                if not clockwise:
                    ang = (2.0 * math.pi - ang) % (2.0 * math.pi)
                r_norm = dist / r_limit
                spiral_key = r_norm * turn_count + (ang / (2.0 * math.pi)) * 0.25
                scored.append((spiral_key, fx.id))
        scored.sort()
        return self.set_selection([row[1] for row in scored], additive=additive)

    # ── Coordinate Edits, Align, Distribute, Mirror, 2D->3D Calibrate ───────

    def _selected_fixtures(self) -> list[FixtureInstance]:
        fmap = self.fixture_map()
        return [fmap[fid] for fid in self.selected_ids if fid in fmap]

    def move_fixtures(
        self,
        dx: float,
        dy: float,
        *,
        fixture_ids: Sequence[str] | None = None,
        snap: bool | None = None,
        label: str = "Move TopView fixtures",
    ) -> ProjectDocument:
        targets = set(fixture_ids) if fixture_ids is not None else set(self.selected_ids)
        if not targets:
            return self._document()
        doc = self._document()
        updated: list[FixtureInstance] = []
        for fx in doc.fixtures:
            if fx.id in targets:
                nx, ny = self.snap_point(fx.pos_x + dx, fx.pos_y + dy, override_snap=snap)
                updated.append(msgspec.structs.replace(fx, pos_x=nx, pos_y=ny))
            else:
                updated.append(fx)
        return self._commit_document(msgspec.structs.replace(doc, fixtures=tuple(updated)), label=label)

    def set_fixture_coordinates(
        self,
        fixture_id: str,
        pos_x: float,
        pos_y: float,
        *,
        pos_z: float | None = None,
        rot_y: float | None = None,
    ) -> ProjectDocument:
        doc = self._document()
        updated: list[FixtureInstance] = []
        for fx in doc.fixtures:
            if fx.id == fixture_id:
                updated.append(
                    msgspec.structs.replace(
                        fx,
                        pos_x=float(pos_x),
                        pos_y=float(pos_y),
                        pos_z=fx.pos_z if pos_z is None else float(pos_z),
                        rot_y=fx.rot_y if rot_y is None else float(rot_y),
                    )
                )
            else:
                updated.append(fx)
        return self._commit_document(
            msgspec.structs.replace(doc, fixtures=tuple(updated)),
            label=f"Edit fixture {fixture_id} coordinates",
        )

    def align_fixtures(self, mode: AlignMode) -> ProjectDocument:
        sel = self._selected_fixtures()
        if len(sel) < 2:
            return self._document()
        xs = [f.pos_x for f in sel]
        ys = [f.pos_y for f in sel]
        target_x = {"left": min(xs), "right": max(xs), "center_x": 0.5 * (min(xs) + max(xs))}.get(mode)
        target_y = {"top": min(ys), "bottom": max(ys), "center_y": 0.5 * (min(ys) + max(ys))}.get(mode)
        sel_set = {f.id for f in sel}
        doc = self._document()
        updated = tuple(
            msgspec.structs.replace(
                fx,
                pos_x=target_x if (fx.id in sel_set and target_x is not None) else fx.pos_x,
                pos_y=target_y if (fx.id in sel_set and target_y is not None) else fx.pos_y,
            )
            for fx in doc.fixtures
        )
        return self._commit_document(msgspec.structs.replace(doc, fixtures=updated), label=f"Align {mode}")

    def distribute_fixtures(self, axis: DistributeAxis) -> ProjectDocument:
        sel = self._selected_fixtures()
        if len(sel) < 3:
            return self._document()
        ordered = sorted(sel, key=lambda f: f.pos_x if axis == "x" else f.pos_y)
        start = ordered[0].pos_x if axis == "x" else ordered[0].pos_y
        end = ordered[-1].pos_x if axis == "x" else ordered[-1].pos_y
        span = end - start
        new_coords: dict[str, float] = {fx.id: start + span * (i / (len(ordered) - 1)) for i, fx in enumerate(ordered)}
        doc = self._document()
        updated = tuple(
            msgspec.structs.replace(
                fx,
                pos_x=new_coords[fx.id] if (axis == "x" and fx.id in new_coords) else fx.pos_x,
                pos_y=new_coords[fx.id] if (axis == "y" and fx.id in new_coords) else fx.pos_y,
            )
            for fx in doc.fixtures
        )
        return self._commit_document(msgspec.structs.replace(doc, fixtures=updated), label=f"Distribute {axis}")

    def mirror_fixtures(self, axis: MirrorAxis, *, pivot: float | None = None) -> ProjectDocument:
        sel = self._selected_fixtures()
        if not sel:
            return self._document()
        if pivot is None:
            vals = [f.pos_x if axis == "x" else f.pos_y for f in sel]
            pivot_val = 0.5 * (min(vals) + max(vals))
        else:
            pivot_val = float(pivot)
        sel_set = {f.id for f in sel}
        doc = self._document()
        updated = tuple(
            msgspec.structs.replace(
                fx,
                pos_x=(2.0 * pivot_val - fx.pos_x) if (axis == "x" and fx.id in sel_set) else fx.pos_x,
                pos_y=(2.0 * pivot_val - fx.pos_y) if (axis == "y" and fx.id in sel_set) else fx.pos_y,
            )
            for fx in doc.fixtures
        )
        return self._commit_document(msgspec.structs.replace(doc, fixtures=updated), label=f"Mirror {axis}")

    def calibrate_2d_to_3d(
        self,
        *,
        scale_cm_per_m: float = 100.0,
        offset_x_m: float = 0.0,
        offset_z_m: float = 0.0,
        flip_y: bool = False,
        yaw_offset_deg: float = 0.0,
        only_selected: bool = False,
    ) -> ProjectDocument:
        """Project TopView into the XZ plane in metres, preserving authored scene heights."""
        doc = self._document()
        if not doc.fixtures or (only_selected and not self.selected_ids):
            return doc
        env = doc.substores.engine3d_state
        owned = dict(env.owned_positions)
        scale = max(1e-3, float(scale_cm_per_m))
        sel_set = set(self.selected_ids) if only_selected else None
        sign_y = -1.0 if flip_y else 1.0
        updated: list[FixtureInstance] = []
        for fx in doc.fixtures:
            if sel_set is not None and fx.id not in sel_set:
                updated.append(fx)
                continue
            wx = (fx.pos_x / scale) + offset_x_m
            wz = (sign_y * fx.pos_y / scale) + offset_z_m
            # Retain the original calibration fields for v3 callers. The explicit
            # metre triplet distinguishes these from legacy centimetre fields.
            owned[fx.id] = (wx, resolve_fixture_position_m(fx, env.owned_positions)[1], wz)
            updated.append(
                msgspec.structs.replace(
                    fx,
                    world_x=wx,
                    world_z=wz,
                    rot_y=(fx.rot_y + yaw_offset_deg) % 360.0,
                )
            )
        new_env = msgspec.structs.replace(env, owned_positions=owned)
        new_sub = msgspec.structs.replace(doc.substores, engine3d_state=new_env)
        return self._commit_document(
            msgspec.structs.replace(doc, fixtures=tuple(updated), substores=new_sub),
            label="Calibrate 2D TopView -> 3D World",
        )

    # ── Floorplan Overlay Transform ─────────────────────────────────────────

    def set_floorplan_transform(self, overlay: FloorplanOverlay) -> ProjectDocument:
        self.floorplan = overlay
        doc = self._document()
        tv = doc.substores.topview_state
        extra = dict(tv.extra)
        extra["floorplan"] = overlay.to_dict()
        new_tv = msgspec.structs.replace(tv, extra=extra)
        new_sub = msgspec.structs.replace(doc.substores, topview_state=new_tv)
        return self._commit_document(msgspec.structs.replace(doc, substores=new_sub), label="Update TopView floorplan")

    # ── Autogroup & Ring Ordering ───────────────────────────────────────────

    def order_ring(
        self,
        *,
        center: tuple[float, float] | None = None,
        clockwise: bool = True,
        start_angle_deg: float = -90.0,
    ) -> list[str]:
        sel = self._selected_fixtures() or list(self.fixtures())
        if not sel:
            return []
        if center is None:
            cx = sum(f.pos_x for f in sel) / len(sel)
            cy = sum(f.pos_y for f in sel) / len(sel)
        else:
            cx, cy = center
        a0 = math.radians(start_angle_deg)
        rows: list[tuple[float, float, str]] = []
        for fx in sel:
            ang = (math.atan2(fx.pos_y - cy, fx.pos_x - cx) - a0) % (2.0 * math.pi)
            if not clockwise:
                ang = (2.0 * math.pi - ang) % (2.0 * math.pi)
            rows.append((ang, math.hypot(fx.pos_x - cx, fx.pos_y - cy), fx.id))
        rows.sort()
        return self.set_selection([r[2] for r in rows], additive=False)

    def autogroup_by_distance(self, max_gap_cm: float = 120.0, *, name_prefix: str = "AutoGroup") -> list[FixtureGroup]:
        """Cluster fixtures into spatial FixtureGroups via single-linkage Euclidean distance."""
        fxs = list(self._selected_fixtures() or self.fixtures())
        if not fxs:
            return []
        threshold = max(1.0, float(max_gap_cm))
        visited: set[str] = set()
        clusters: list[list[FixtureInstance]] = []
        for seed in fxs:
            if seed.id in visited:
                continue
            queue = [seed]
            visited.add(seed.id)
            cluster: list[FixtureInstance] = []
            while queue:
                cur = queue.pop(0)
                cluster.append(cur)
                for cand in fxs:
                    if cand.id not in visited:
                        d_gap = math.hypot(cand.pos_x - cur.pos_x, cand.pos_y - cur.pos_y)
                        if d_gap <= threshold:
                            visited.add(cand.id)
                            queue.append(cand)
            cluster.sort(key=lambda f: (f.pos_x, f.pos_y, f.id))
            clusters.append(cluster)

        new_groups = [
            FixtureGroup(
                id=f"autogroup_{uuid.uuid4().hex[:8]}",
                name=f"{name_prefix} {idx + 1}",
                color=WING_PALETTE[idx % len(WING_PALETTE)],
                fixture_ids=tuple(f.id for f in cl),
                base_order_fixture_ids=tuple(f.id for f in cl),
            )
            for idx, cl in enumerate(clusters)
        ]
        doc = self._document()
        merged = doc.fixture_groups + tuple(new_groups)
        self._commit_document(msgspec.structs.replace(doc, fixture_groups=merged), label="Autogroup TopView fixtures")
        return new_groups

    # ── Point Layout Planar Drawing Tool ────────────────────────────────────

    def update_point_layout_preview(self, spec: PointLayoutSpec) -> list[tuple[float, float]]:
        self.point_layout_spec = spec
        pts = generate_point_layout(spec)
        self.point_layout_preview = [self.snap_point(x, y) for x, y in pts]
        self._notify()
        return list(self.point_layout_preview)

    def commit_point_layout(self, *, assign_to_selected: bool = True, def_id: str = "dimmer_1ch") -> ProjectDocument:
        pts = self.point_layout_preview or generate_point_layout(self.point_layout_spec)
        if not pts:
            return self._document()
        doc = self._document()
        if assign_to_selected and self.selected_ids:
            pos_by_id = {fid: pts[i % len(pts)] for i, fid in enumerate(self.selected_ids)}
            updated = tuple(
                msgspec.structs.replace(fx, pos_x=pos_by_id[fx.id][0], pos_y=pos_by_id[fx.id][1])
                if fx.id in pos_by_id
                else fx
                for fx in doc.fixtures
            )
            self.point_layout_preview = []
            return self._commit_document(
                msgspec.structs.replace(doc, fixtures=updated),
                label="Apply planar point layout",
            )
        # Append new FixtureInstances
        next_ch = 1
        max_uni = 1
        for fx in doc.fixtures:
            if fx.universe > max_uni:
                max_uni = fx.universe
                next_ch = 1
            if fx.universe == max_uni:
                next_ch = max(next_ch, fx.start_channel + 1)
        created: list[FixtureInstance] = []
        for idx, (x, y) in enumerate(pts):
            if next_ch > DMX_CHANNELS_PER_UNIVERSE:
                max_uni += 1
                next_ch = 1
            created.append(
                FixtureInstance(
                    id=f"fx_{uuid.uuid4().hex[:8]}",
                    def_id=def_id,
                    name=f"Point {idx + 1}",
                    universe=max_uni,
                    start_channel=next_ch,
                    pos_x=x,
                    pos_y=y,
                )
            )
            next_ch += 1
        self.point_layout_preview = []
        return self._commit_document(
            msgspec.structs.replace(doc, fixtures=doc.fixtures + tuple(created)),
            label="Create fixtures from planar point layout",
            bump_patch=True,
        )

    # ── Live DMX Intensity Telemetry Projection ─────────────────────────────

    def refresh_telemetry(self) -> dict[str, FixtureTelemetry]:
        mixer = getattr(self._ctx, "mixer", None) if self._ctx is not None else None
        if mixer is None or not self.telemetry_enabled:
            self.telemetry = {}
            return self.telemetry
        doc = self._document()
        profiles: dict[str, FixtureProfile] = {p.id: p for p in doc.fixture_profiles}
        universes = {fx.universe for fx in doc.fixtures}
        frames: dict[int, bytes] = {}
        for uni in universes:
            snap = mixer.snapshot_universe(uni) if hasattr(mixer, "snapshot_universe") else None
            if snap is None and hasattr(mixer, "mix_universe"):
                snap = mixer.mix_universe(uni)
            if snap is not None:
                frames[uni] = snap.channels
        out: dict[str, FixtureTelemetry] = {}
        for fx in doc.fixtures:
            buf = frames.get(fx.universe)
            if buf is None:
                out[fx.id] = FixtureTelemetry(fixture_id=fx.id)
                continue
            prof = profiles.get(fx.def_id)
            channels = prof.channels if prof is not None and prof.channels else ("dimmer",)
            base = max(0, fx.start_channel - 1)
            dim = 0.0
            hyd = 0.0
            r, g, b = 255, 255, 255
            has_rgb = False
            for off, code in enumerate(channels):
                idx = base + off
                if idx >= DMX_CHANNELS_PER_UNIVERSE:
                    break
                val = buf[idx]
                low = code.lower()
                if low == "dimmer":
                    dim = val / 255.0
                elif low in ("pump", "valve"):
                    hyd = max(hyd, val / 255.0)
                elif low in ("r", "red"):
                    r = val
                    has_rgb = True
                elif low in ("g", "green"):
                    g = val
                    has_rgb = True
                elif low in ("b", "blue"):
                    b = val
                    has_rgb = True
            if has_rgb and dim == 0.0:
                dim = max(r, g, b) / 255.0
            intensity = max(dim, hyd)
            out[fx.id] = FixtureTelemetry(
                fixture_id=fx.id,
                intensity=intensity,
                rgb=(r, g, b),
                hydraulic_level=hyd,
                active=intensity > 0.01,
            )
        self.telemetry = out
        self._notify()
        return out


__all__ = [
    "GRID_BASE_STEP",
    "MAX_VIEW_SCALE",
    "MIN_VIEW_SCALE",
    "WING_PALETTE",
    "AlignMode",
    "Camera2D",
    "DistributeAxis",
    "FixtureTelemetry",
    "FloorplanOverlay",
    "MirrorAxis",
    "PointLayoutShape",
    "PointLayoutSpec",
    "SelectionTool",
    "TopViewViewModel",
    "generate_point_layout",
    "grid_step_for",
    "point_in_polygon",
    "snap_to_step",
]
