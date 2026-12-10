"""Headless TrajectoryCurveEvaluator & TrajectoryCurveStore extracted from `src/ui/trajectory_curve.py`.

Zero Qt imports, zero IO, zero global mutable singletons.
"""

from __future__ import annotations

import math
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

import msgspec

from wubaiji.domain.effects import CurveMapping, CurvePoint

from .ordering import WING_DIRECTION_LOW_TO_HIGH, build_wing_block_units

CURVE_TYPE_PATH: Final[str] = "path"
CURVE_TYPE_SHAPE: Final[str] = "shape"
CURVE_TYPES: Final[tuple[str, str]] = (CURVE_TYPE_PATH, CURVE_TYPE_SHAPE)

DIR_WHOLE: Final[str] = "whole"
DIR_LTR: Final[str] = "ltr"
DIR_RTL: Final[str] = "rtl"
DIR_FTB: Final[str] = "ftb"
DIR_BTF: Final[str] = "btf"
DIR_CTR: Final[str] = "ctr"
DIR_RTC: Final[str] = "rtc"
DIR_CW: Final[str] = "cw"
DIR_CCW: Final[str] = "ccw"
DIR_ALT: Final[str] = "alt"
SEGMENT_DIRECTIONS: Final[tuple[str, ...]] = (
    DIR_WHOLE,
    DIR_LTR,
    DIR_RTL,
    DIR_FTB,
    DIR_BTF,
    DIR_CTR,
    DIR_RTC,
    DIR_CW,
    DIR_CCW,
    DIR_ALT,
)

SCOPE_PER_SHAPE: Final[str] = "per_shape"
SCOPE_GLOBAL: Final[str] = "global"
SCOPE_FOLLOW: Final[str] = "follow"
SPATIAL_SCOPES: Final[tuple[str, str, str]] = (SCOPE_FOLLOW, SCOPE_PER_SHAPE, SCOPE_GLOBAL)

GROUP_PARALLEL: Final[str] = "parallel"
GROUP_SEQUENTIAL: Final[str] = "sequential"
GROUP_MODES: Final[tuple[str, str]] = (GROUP_PARALLEL, GROUP_SEQUENTIAL)

_MORPH_SWEEP_SPREAD: Final[float] = 0.6
_PATH_REVEAL_SETTLE: Final[float] = 0.9


def _clamp01(v: Any) -> float:
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(fv):
        return 0.0
    return 0.0 if fv < 0.0 else (1.0 if fv > 1.0 else fv)


class TrajectorySegment(msgspec.Struct, frozen=True):
    """Single trajectory segment or boundary morph descriptor."""

    direction: str = DIR_WHOLE
    wings: int = 1
    block: int = 1
    spatial_scope: str = SCOPE_FOLLOW
    groups: int = 1
    group_mode: str = GROUP_PARALLEL
    group_pause: float = 0.0
    group_pauses: tuple[float, ...] = ()
    group_batches: int = 0
    transition: float = 0.0
    wing_mirror: bool = False
    wing_reverse: bool = False

    def effective_batches(self) -> int:
        if self.group_batches <= 0:
            return max(1, self.groups)
        return max(1, min(self.groups, self.group_batches))

    def batch_offsets_seconds(self, per_group: float) -> list[float]:
        bc = self.effective_batches()
        offsets: list[float] = []
        cursor = 0.0
        for b in range(bc):
            offsets.append(cursor)
            cursor += per_group
            if b < bc - 1:
                cursor += self.group_pauses[b] if b < len(self.group_pauses) else self.group_pause
        return offsets

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "direction": self.direction,
            "wings": int(self.wings),
            "block": int(self.block),
            "wing_mirror": bool(self.wing_mirror),
            "wing_reverse": bool(self.wing_reverse),
            "spatial_scope": self.spatial_scope,
            "groups": int(self.groups),
            "group_mode": self.group_mode,
            "group_pause": float(self.group_pause),
            "group_pauses": [float(p) for p in self.group_pauses],
            "group_batches": int(self.group_batches),
            "transition": float(self.transition),
        }

    @classmethod
    def from_legacy_dict(cls, d: Mapping[str, Any] | None) -> TrajectorySegment:
        raw = d or {}
        direction = str(raw.get("direction", DIR_WHOLE))
        scope = str(raw.get("spatial_scope", SCOPE_FOLLOW))
        gmode = str(raw.get("group_mode", GROUP_PARALLEL))
        return cls(
            direction=direction if direction in SEGMENT_DIRECTIONS else DIR_WHOLE,
            wings=max(1, int(raw.get("wings", 1) or 1)),
            block=max(1, int(raw.get("block", 1) or 1)),
            wing_mirror=bool(raw.get("wing_mirror", False)),
            wing_reverse=bool(raw.get("wing_reverse", False)),
            spatial_scope=scope if scope in SPATIAL_SCOPES else SCOPE_FOLLOW,
            groups=max(1, int(raw.get("groups", 1) or 1)),
            group_mode=gmode if gmode in GROUP_MODES else GROUP_PARALLEL,
            group_pause=max(0.0, float(raw.get("group_pause", 0.0) or 0.0)),
            group_pauses=tuple(max(0.0, float(p or 0.0)) for p in (raw.get("group_pauses") or ())),
            group_batches=max(0, int(raw.get("group_batches", 0) or 0)),
            transition=max(0.0, float(raw.get("transition", 0.0) or 0.0)),
        )


class TrajectoryCurveSpec(msgspec.Struct, frozen=True):
    """Immutable trajectory curve specification supporting both `path` and `shape` modes."""

    id: str
    name: str = "轨迹"
    curve_type: str = CURVE_TYPE_PATH
    duration: float = 4.0
    source: str = "manual"
    curve: CurveMapping = msgspec.field(
        default_factory=lambda: CurveMapping(points=(CurvePoint(0.0, 0.0), CurvePoint(1.0, 1.0)))
    )
    cuts: tuple[float, ...] = ()
    segments: tuple[TrajectorySegment, ...] = (TrajectorySegment(),)
    boundaries: tuple[TrajectorySegment, ...] = (TrajectorySegment(), TrajectorySegment())
    targets: tuple[dict[str, Any], ...] = ()
    loop: bool = False
    created_at: float = 0.0

    @classmethod
    def normalize(cls, spec: TrajectoryCurveSpec) -> TrajectoryCurveSpec:
        ctype = spec.curve_type if spec.curve_type in CURVE_TYPES else CURVE_TYPE_PATH
        dur = float(spec.duration) if spec.duration and float(spec.duration) > 0.0 else 4.0
        raw_cuts = sorted(_clamp01(c) for c in spec.cuts if 0.0 < float(c) < 1.0)
        deduped: list[float] = []
        for c in raw_cuts:
            if not deduped or abs(c - deduped[-1]) >= 1e-3:
                deduped.append(c)
        want_seg = len(deduped) + 1
        segs = list(spec.segments[:want_seg])
        while len(segs) < want_seg:
            segs.append(TrajectorySegment())
        want_bnd = len(deduped) + 2
        bnds = list(spec.boundaries[:want_bnd])
        while len(bnds) < want_bnd:
            bnds.append(TrajectorySegment())
        return msgspec.structs.replace(
            spec,
            curve_type=ctype,
            duration=dur,
            cuts=tuple(deduped),
            segments=tuple(segs),
            boundaries=tuple(bnds),
        )

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "curve_type": self.curve_type,
            "duration": float(self.duration),
            "source": self.source,
            "curve": self.curve.to_legacy_dict(),
            "cuts": [float(c) for c in self.cuts],
            "segments": [s.to_legacy_dict() for s in self.segments],
            "boundaries": [b.to_legacy_dict() for b in self.boundaries],
            "targets": [dict(t) for t in self.targets],
            "loop": bool(self.loop),
            "created_at": float(self.created_at),
        }

    @classmethod
    def from_legacy_dict(cls, raw: Mapping[str, Any]) -> TrajectoryCurveSpec:
        curve_raw = raw.get("curve")
        if isinstance(curve_raw, Mapping):
            curve = CurveMapping.from_legacy_dict(dict(curve_raw))
        else:
            pts_raw = raw.get("points") or ()
            pts = tuple(
                CurvePoint(float(p[0]), float(p[1])) for p in pts_raw if isinstance(p, (list, tuple)) and len(p) >= 2
            ) or (CurvePoint(0.0, 0.0), CurvePoint(1.0, 1.0))
            curve = CurveMapping(points=pts, source=str(raw.get("source", "manual") or "manual"))
        segs = tuple(TrajectorySegment.from_legacy_dict(s) for s in (raw.get("segments") or ()))
        bnds = tuple(TrajectorySegment.from_legacy_dict(b) for b in (raw.get("boundaries") or ()))
        targets = tuple(
            {
                "group_id": str(t.get("group_id", "")),
                "channel_types": [str(c) for c in (t.get("channel_types") or ())],
            }
            for t in (raw.get("targets") or ())
            if isinstance(t, Mapping)
        )
        return cls.normalize(
            cls(
                id=str(raw.get("id") or f"traj_{uuid.uuid4().hex[:12]}"),
                name=str(raw.get("name", "轨迹")),
                curve_type=str(raw.get("curve_type", CURVE_TYPE_PATH)),
                duration=float(raw.get("duration", 4.0) or 4.0),
                source=str(raw.get("source", "manual")),
                curve=curve,
                cuts=tuple(float(c) for c in (raw.get("cuts") or ())),
                segments=segs,
                boundaries=bnds,
                targets=targets,
                loop=bool(raw.get("loop", False)),
                created_at=float(raw.get("created_at", 0.0) or 0.0),
            )
        )


class TrajectoryCurveEvaluator:
    """Stateless pure evaluator for `TrajectoryCurveSpec` (`path` and `shape` modes)."""

    @staticmethod
    def segment_bounds(spec: TrajectoryCurveSpec) -> list[tuple[float, float]]:
        edges = [0.0, *spec.cuts, 1.0]
        return [(edges[i], edges[i + 1]) for i in range(len(edges) - 1)]

    @staticmethod
    def phase_at(spec: TrajectoryCurveSpec, t: float) -> float:
        dur = float(spec.duration) if spec.duration and float(spec.duration) > 0.0 else 4.0
        tf = float(t) if math.isfinite(float(t)) else 0.0
        return _clamp01((tf % dur) / dur if spec.loop else tf / dur)

    @classmethod
    def value_at(cls, spec: TrajectoryCurveSpec, t: float) -> float:
        return _clamp01(spec.curve.evaluate(cls.phase_at(spec, t)))

    @classmethod
    def segment_progress_at(cls, spec: TrajectoryCurveSpec, t: float) -> tuple[int, TrajectorySegment, float]:
        phase = cls.phase_at(spec, t)
        bounds = cls.segment_bounds(spec)
        for i, (s, e) in enumerate(bounds):
            if (s <= phase < e) or (i == len(bounds) - 1 and phase >= s):
                f = (phase - s) / (e - s) if e > s else 1.0
                seg = spec.segments[i] if i < len(spec.segments) else TrajectorySegment()
                return i, seg, _clamp01(f)
        return 0, spec.segments[0] if spec.segments else TrajectorySegment(), 0.0

    @staticmethod
    def _batch_partition(n_units: int, batch_count: int) -> tuple[list[int], int]:
        bc = max(1, min(int(batch_count), max(1, n_units)))
        step = -(-n_units // bc) if n_units > 0 else 1
        return [min(bc - 1, i // step) for i in range(n_units)], bc

    @staticmethod
    def _sort_by_direction(
        ids: Sequence[str],
        direction: str,
        positions: Mapping[str, tuple[float, float]] | None = None,
    ) -> list[str]:
        items = list(ids)
        if direction in (DIR_WHOLE, DIR_LTR) or not items:
            return items
        if direction == DIR_RTL:
            return list(reversed(items))
        pos = positions or {}
        n = len(items)

        def _xy(fid: str) -> tuple[float, float]:
            p = pos.get(str(fid))
            return (float(p[0]), float(p[1])) if p is not None else (0.0, 0.0)

        if direction == DIR_FTB:
            return sorted(items, key=lambda fid: (_xy(fid)[1], _xy(fid)[0]))
        if direction == DIR_BTF:
            return sorted(items, key=lambda fid: (-_xy(fid)[1], _xy(fid)[0]))
        if direction in (DIR_CTR, DIR_RTC):
            xs = [_xy(fid)[0] for fid in items]
            mid = sum(xs) / n
            return sorted(
                items, key=lambda fid: -abs(_xy(fid)[0] - mid) if direction == DIR_RTC else abs(_xy(fid)[0] - mid)
            )
        if direction in (DIR_CW, DIR_CCW):
            cx = sum(_xy(fid)[0] for fid in items) / n
            cy = sum(_xy(fid)[1] for fid in items) / n
            return sorted(
                items,
                key=lambda fid: math.atan2(_xy(fid)[1] - cy, _xy(fid)[0] - cx) % math.tau,
                reverse=(direction == DIR_CCW),
            )
        if direction == DIR_ALT:
            return items[0::2] + items[1::2]
        return items

    @staticmethod
    def _segment_units(ids: Sequence[str], seg: TrajectorySegment) -> list[list[str]]:
        return build_wing_block_units(
            list(ids),
            wings=seg.wings,
            block_size=seg.block,
            direction=WING_DIRECTION_LOW_TO_HIGH,
            mirror=seg.wing_mirror,
            reverse=seg.wing_reverse,
        )

    @classmethod
    def reached_fixture_ids(
        cls,
        ids_left_to_right: Sequence[str],
        seg: TrajectorySegment,
        f: float,
        seg_dur: float | None = None,
        positions: Mapping[str, tuple[float, float]] | None = None,
    ) -> list[str]:
        ids = [str(x) for x in ids_left_to_right if str(x)]
        if not ids:
            return []
        if seg.direction == DIR_WHOLE:
            return ids
        ordered = cls._sort_by_direction(ids, seg.direction, positions)
        units = cls._segment_units(ordered, seg)
        if not units:
            return ids
        n = len(units)
        f_eff = min(1.0, _clamp01(f) / _PATH_REVEAL_SETTLE) if _PATH_REVEAL_SETTLE > 1e-6 else 1.0
        batch_of, bc = cls._batch_partition(n, seg.effective_batches())
        batch_units: dict[int, list[int]] = {}
        for ui, b in enumerate(batch_of):
            batch_units.setdefault(b, []).append(ui)
        reached: list[str] = []

        def _emit(uidxs: list[int], local_f: float) -> None:
            m = len(uidxs)
            for li, ui in enumerate(uidxs):
                p = (float(li) / float(m - 1)) if m > 1 else 0.0
                if p <= local_f + 1e-6:
                    reached.extend(str(x) for x in units[ui])

        if seg.group_mode == GROUP_SEQUENTIAL and bc > 1:
            if f_eff >= 1.0 - 1e-9:
                return [str(x) for u in units for x in u]
            sd = float(seg_dur) if (seg_dur and seg_dur > 0) else 1.0
            pauses_sum = sum(
                seg.group_pauses[b] if b < len(seg.group_pauses) else seg.group_pause for b in range(bc - 1)
            )
            per_group = max(0.0, (sd - pauses_sum) / bc)
            offsets = seg.batch_offsets_seconds(per_group)
            elapsed = f_eff * sd
            for b, uidxs in batch_units.items():
                off = offsets[b] if b < len(offsets) else 0.0
                if elapsed + 1e-9 < off:
                    continue
                local_f = min(1.0, (elapsed - off) / per_group) if per_group > 1e-9 else 1.0
                _emit(uidxs, local_f)
        else:
            for uidxs in batch_units.values():
                _emit(uidxs, f_eff)
        return reached

    @classmethod
    def shape_boundary_windows(cls, spec: TrajectoryCurveSpec) -> list[dict[str, Any]]:
        dur = float(spec.duration) if spec.duration and float(spec.duration) > 0.0 else 4.0
        edges = [0.0, *spec.cuts, 1.0]
        n_seg = len(edges) - 1
        bnds = spec.boundaries
        seg_dur = [(edges[i + 1] - edges[i]) * dur for i in range(n_seg)]
        reach = [0.0] * (n_seg + 1)
        for b in range(n_seg + 1):
            bseg = bnds[b] if b < len(bnds) else TrajectorySegment()
            tau = max(0.0, float(bseg.transition))
            reach[b] = tau if (b == 0 or b == n_seg) else tau / 2.0
        for _ in range(64):
            worst = 1.0
            for i in range(n_seg):
                used = reach[i] + reach[i + 1]
                if used > seg_dur[i] + 1e-12 and used > 1e-12:
                    worst = min(worst, seg_dur[i] / used)
            if worst >= 1.0 - 1e-12:
                break
            reach = [r * worst for r in reach]
        out: list[dict[str, Any]] = []
        if reach[0] > 1e-9:
            out.append({"kind": "start", "idx": 0, "t0": 0.0, "t1": reach[0], "bseg": bnds[0]})
        for i in range(1, n_seg):
            if reach[i] > 1e-9:
                bt = edges[i] * dur
                out.append({"kind": "internal", "idx": i, "t0": bt - reach[i], "t1": bt + reach[i], "bseg": bnds[i]})
        if n_seg >= 1 and reach[n_seg] > 1e-9:
            out.append({"kind": "end", "idx": n_seg, "t0": dur - reach[n_seg], "t1": dur, "bseg": bnds[n_seg]})
        return out

    @classmethod
    def _shape_segment_field(
        cls,
        spec: TrajectoryCurveSpec,
        seg_idx: int,
        gid: str,
        resolve_group_segments: Callable[[str, str], list[list[str]]],
    ) -> dict[str, float]:
        bounds = cls.segment_bounds(spec)
        if not 0 <= seg_idx < len(bounds):
            return {}
        s, e = bounds[seg_idx]
        seg = spec.segments[seg_idx] if seg_idx < len(spec.segments) else TrajectorySegment()
        field: dict[str, float] = {}
        for raw_ids in resolve_group_segments(gid, seg.spatial_scope) or ():
            ids = [str(x) for x in raw_ids if str(x)]
            if not ids:
                continue
            units = cls._segment_units(ids, seg) or [[x] for x in ids]
            n = len(units)
            for j, unit in enumerate(units):
                p = (float(j) / float(n - 1)) if n > 1 else 0.0
                v = _clamp01(spec.curve.evaluate(_clamp01(s + p * (e - s))))
                for fid in unit:
                    field[str(fid)] = v
        return field

    @classmethod
    def _morph_alpha_for_subgroup(
        cls,
        ids: Sequence[str],
        bseg: TrajectorySegment,
        f: float,
        window_dur: float,
        positions: Mapping[str, tuple[float, float]] | None = None,
    ) -> dict[str, float]:
        clean_ids = [str(x) for x in ids if str(x)]
        if not clean_ids:
            return {}
        f = _clamp01(f)
        ordered = cls._sort_by_direction(clean_ids, bseg.direction, positions)
        units = cls._segment_units(ordered, bseg) or [[x] for x in clean_ids]
        n = len(units)
        sweep = 0.0 if bseg.direction == DIR_WHOLE else _MORPH_SWEEP_SPREAD
        ramp = max(1e-6, 1.0 - sweep)

        def _unit_alpha(li: int, m: int, local_f: float) -> float:
            p = (float(li) / float(m - 1)) if m > 1 else 0.0
            return _clamp01((local_f - p * sweep) / ramp)

        batch_of, bc = cls._batch_partition(n, bseg.effective_batches())
        batch_units: dict[int, list[int]] = {}
        for ui, b in enumerate(batch_of):
            batch_units.setdefault(b, []).append(ui)
        out: dict[str, float] = {}
        if bseg.group_mode == GROUP_SEQUENTIAL and bc > 1:
            if f >= 1.0 - 1e-9:
                return dict.fromkeys(clean_ids, 1.0)
            wd = float(window_dur) if window_dur > 0 else 1.0
            pauses_sum = sum(
                bseg.group_pauses[b] if b < len(bseg.group_pauses) else bseg.group_pause for b in range(bc - 1)
            )
            per_group = max(0.0, (wd - pauses_sum) / bc)
            offsets = bseg.batch_offsets_seconds(per_group)
            elapsed = f * wd
            for b, uidxs in batch_units.items():
                off = offsets[b] if b < len(offsets) else 0.0
                if elapsed + 1e-9 < off:
                    local_f = 0.0
                elif per_group > 1e-9:
                    local_f = _clamp01((elapsed - off) / per_group)
                else:
                    local_f = 1.0
                m = len(uidxs)
                for li, ui in enumerate(uidxs):
                    a = _unit_alpha(li, m, local_f)
                    for fid in units[ui]:
                        out[str(fid)] = a
        else:
            for uidxs in batch_units.values():
                m = len(uidxs)
                for li, ui in enumerate(uidxs):
                    a = _unit_alpha(li, m, f)
                    for fid in units[ui]:
                        out[str(fid)] = a
        for fid in clean_ids:
            out.setdefault(fid, f)
        return out

    @classmethod
    def evaluate(
        cls,
        spec: TrajectoryCurveSpec,
        t: float,
        resolve_group_segments: Callable[[str, str], list[list[str]]],
        positions: Mapping[str, tuple[float, float]] | None = None,
        resolve_default: Callable[[str, str], float] | None = None,
    ) -> dict[str, dict[str, int]]:
        """Evaluate trajectory curve at time `t`, returning `{fixture_id: {channel: 0..255}}`."""
        norm_spec = TrajectoryCurveSpec.normalize(spec)
        if norm_spec.curve_type == CURVE_TYPE_SHAPE:
            return cls._evaluate_shape(norm_spec, t, resolve_group_segments, positions, resolve_default)
        return cls._evaluate_path(norm_spec, t, resolve_group_segments, positions)

    @classmethod
    def _evaluate_path(
        cls,
        spec: TrajectoryCurveSpec,
        t: float,
        resolve_group_segments: Callable[[str, str], list[list[str]]],
        positions: Mapping[str, tuple[float, float]] | None,
    ) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        val255 = round(cls.value_at(spec, t) * 255.0)
        seg_i, seg, f = cls.segment_progress_at(spec, t)
        bounds = cls.segment_bounds(spec)
        s, e = bounds[seg_i] if seg_i < len(bounds) else (0.0, 1.0)
        seg_dur = (e - s) * float(spec.duration)
        for target in spec.targets:
            gid = str(target.get("group_id", "") or "")
            chans = [str(c) for c in (target.get("channel_types") or ()) if str(c)]
            if not gid or not chans:
                continue
            for ids in resolve_group_segments(gid, seg.spatial_scope) or ():
                for fid in cls.reached_fixture_ids(ids, seg, f, seg_dur, positions):
                    slot = out.setdefault(str(fid), {})
                    for ch in chans:
                        slot[ch] = val255
        return out

    @classmethod
    def _evaluate_shape(
        cls,
        spec: TrajectoryCurveSpec,
        t: float,
        resolve_group_segments: Callable[[str, str], list[list[str]]],
        positions: Mapping[str, tuple[float, float]] | None,
        resolve_default: Callable[[str, str], float] | None,
    ) -> dict[str, dict[str, int]]:
        dur = float(spec.duration) if spec.duration and float(spec.duration) > 0.0 else 4.0
        t_eff = (float(t) % dur) if spec.loop else max(0.0, min(dur, float(t)))
        active = next(
            (
                w
                for w in cls.shape_boundary_windows(spec)
                if w["t0"] - 1e-9 <= t_eff <= w["t1"] + 1e-9 and w["t1"] > w["t0"]
            ),
            None,
        )
        out: dict[str, dict[str, int]] = {}
        targets = [
            (str(tg.get("group_id", "") or ""), [str(c) for c in (tg.get("channel_types") or ()) if str(c)])
            for tg in spec.targets
        ]
        targets = [(g, c) for g, c in targets if g and c]
        if active is None:
            bounds = cls.segment_bounds(spec)
            seg_idx = 0
            for i, (s, e) in enumerate(bounds):
                if (s * dur <= t_eff < e * dur) or (i == len(bounds) - 1 and t_eff >= s * dur):
                    seg_idx = i
                    break
            for gid, chans in targets:
                field = cls._shape_segment_field(spec, seg_idx, gid, resolve_group_segments)
                for fid, v in field.items():
                    val255 = round(_clamp01(v) * 255.0)
                    slot = out.setdefault(str(fid), {})
                    for ch in chans:
                        slot[ch] = val255
            return out

        kind = active["kind"]
        bidx = int(active["idx"])
        bseg: TrajectorySegment = active["bseg"]
        w_dur = max(1e-6, float(active["t1"]) - float(active["t0"]))
        f = _clamp01((t_eff - float(active["t0"])) / w_dur)
        for gid, chans in targets:
            alpha_map: dict[str, float] = {}
            for ids in resolve_group_segments(gid, bseg.spatial_scope) or ():
                alpha_map.update(cls._morph_alpha_for_subgroup(ids, bseg, f, w_dur, positions))
            from_field = (
                None if kind == "start" else cls._shape_segment_field(spec, bidx - 1, gid, resolve_group_segments)
            )
            to_field = (
                None
                if kind == "end"
                else cls._shape_segment_field(spec, 0 if kind == "start" else bidx, gid, resolve_group_segments)
            )
            fids = set(alpha_map) | set(from_field or ()) | set(to_field or ())
            for fid in fids:
                a = alpha_map.get(fid, f)
                slot = out.setdefault(str(fid), {})
                for ch in chans:
                    fv = (
                        from_field.get(fid, 0.0)
                        if from_field is not None
                        else _clamp01(resolve_default(fid, ch) if resolve_default is not None else 0.0)
                    )
                    tv = (
                        to_field.get(fid, 0.0)
                        if to_field is not None
                        else _clamp01(resolve_default(fid, ch) if resolve_default is not None else 0.0)
                    )
                    slot[ch] = round(_clamp01(fv + (tv - fv) * a) * 255.0)
        return out


class TrajectoryCurveStore:
    """Instance-owned trajectory curve repository (zero global mutable singleton)."""

    def __init__(self) -> None:
        self._curves: dict[str, TrajectoryCurveSpec] = {}

    def add(self, traj: TrajectoryCurveSpec) -> TrajectoryCurveSpec:
        norm = TrajectoryCurveSpec.normalize(traj)
        self._curves[norm.id] = norm
        return norm

    def create(
        self,
        name: str = "轨迹",
        duration: float = 4.0,
        source: str = "manual",
        curve_type: str = CURVE_TYPE_PATH,
    ) -> TrajectoryCurveSpec:
        spec = TrajectoryCurveSpec(
            id=f"traj_{uuid.uuid4().hex[:12]}",
            name=name,
            duration=duration,
            source=source,
            curve_type=curve_type,
            created_at=time.time(),
        )
        return self.add(spec)

    def remove(self, traj_id: str) -> None:
        self._curves.pop(traj_id, None)

    def get(self, traj_id: str) -> TrajectoryCurveSpec | None:
        return self._curves.get(traj_id)

    def all(self) -> list[TrajectoryCurveSpec]:
        return sorted(self._curves.values(), key=lambda c: c.created_at)

    def to_legacy_dict(self) -> dict[str, Any]:
        return {"version": 1, "curves": [c.to_legacy_dict() for c in self.all()]}

    def from_legacy_dict(self, raw: Mapping[str, Any] | None) -> None:
        self._curves.clear()
        for row in (raw or {}).get("curves") or ():
            if isinstance(row, Mapping):
                spec = TrajectoryCurveSpec.from_legacy_dict(row)
                self._curves[spec.id] = spec


__all__ = [
    "CURVE_TYPES",
    "CURVE_TYPE_PATH",
    "CURVE_TYPE_SHAPE",
    "DIR_ALT",
    "DIR_BTF",
    "DIR_CCW",
    "DIR_CTR",
    "DIR_CW",
    "DIR_FTB",
    "DIR_LTR",
    "DIR_RTC",
    "DIR_RTL",
    "DIR_WHOLE",
    "GROUP_MODES",
    "GROUP_PARALLEL",
    "GROUP_SEQUENTIAL",
    "SCOPE_FOLLOW",
    "SCOPE_GLOBAL",
    "SCOPE_PER_SHAPE",
    "SEGMENT_DIRECTIONS",
    "SPATIAL_SCOPES",
    "TrajectoryCurveEvaluator",
    "TrajectoryCurveSpec",
    "TrajectoryCurveStore",
    "TrajectorySegment",
]
