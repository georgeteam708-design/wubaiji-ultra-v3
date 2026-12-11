"""Headless Bezier curve editing helpers and ParameterLanesViewModel (zero Qt)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import msgspec

from wubaiji.application.commands import (
    find_clip_in_tracks,
    get_document_tracks,
    with_document_tracks,
)
from wubaiji.domain.effects import CurveMapping, CurvePoint
from wubaiji.ui.theme.tokens import clamp01

from ._vm_types import (
    _active_doc,
    _commit_doc,
)

# ── 3. BEYOND-Style Expandable Bezier / ARM Parameter Lanes Math ─────────────


def shape_curve_segment(curve: CurveMapping, segment_index: int, mode: str, *, tension: float = 0.33) -> CurveMapping:
    """Return a new immutable `CurveMapping` shaping segment `[idx, idx+1]`."""
    pts = list(curve.points)
    if not (0 <= segment_index < len(pts) - 1):
        return curve
    left, right = pts[segment_index], pts[segment_index + 1]
    if mode == "linear":
        pts[segment_index] = msgspec.structs.replace(left, c2x=None, c2y=None)
        pts[segment_index + 1] = msgspec.structs.replace(right, c1x=None, c1y=None)
    elif mode == "step":
        span = right.x - left.x
        pts[segment_index] = msgspec.structs.replace(left, c2x=left.x + span * 0.999, c2y=left.y)
        pts[segment_index + 1] = msgspec.structs.replace(right, c1x=right.x, c1y=left.y)
    elif mode == "exponential":
        span = right.x - left.x
        pts[segment_index] = msgspec.structs.replace(left, c2x=left.x + span * 0.65, c2y=left.y)
        pts[segment_index + 1] = msgspec.structs.replace(right, c1x=right.x - span * 0.08, c1y=right.y)
    else:  # "smooth"
        span = right.x - left.x
        t = max(0.05, min(0.49, float(tension)))
        pts[segment_index] = msgspec.structs.replace(left, c2x=left.x + span * t, c2y=left.y)
        pts[segment_index + 1] = msgspec.structs.replace(right, c1x=right.x - span * t, c1y=right.y)
    return msgspec.structs.replace(curve, points=tuple(pts))


def add_curve_point(curve: CurveMapping, x: float, y: float) -> tuple[CurveMapping, int]:
    """Insert a new keyframe `(x, y)` in `[0, 1]` sorted order."""
    nx, ny = clamp01(x), clamp01(y)
    pts = list(curve.points)
    insert_idx = next((i for i, p in enumerate(pts) if p.x > nx), len(pts))
    pts.insert(insert_idx, CurvePoint(nx, ny))
    return (msgspec.structs.replace(curve, points=tuple(pts)), insert_idx)


def move_curve_point(curve: CurveMapping, index: int, x: float, y: float, *, eps: float = 0.001) -> CurveMapping:
    """Move keyframe `index` clamping endpoints to `x=0`/`x=1` and interior keys between neighbors."""
    pts = list(curve.points)
    if not (0 <= index < len(pts)):
        return curve
    pt = pts[index]
    if index == 0:
        nx = 0.0
    elif index == len(pts) - 1:
        nx = 1.0
    else:
        nx = min(pts[index + 1].x - eps, max(pts[index - 1].x + eps, clamp01(x)))
    ny = clamp01(y)
    dx, dy = nx - pt.x, ny - pt.y
    pts[index] = CurvePoint(
        x=nx,
        y=ny,
        c1x=None if pt.c1x is None else clamp01(pt.c1x + dx),
        c1y=None if pt.c1y is None else clamp01(pt.c1y + dy),
        c2x=None if pt.c2x is None else clamp01(pt.c2x + dx),
        c2y=None if pt.c2y is None else clamp01(pt.c2y + dy),
    )
    return msgspec.structs.replace(curve, points=tuple(pts))


def move_bezier_handle(curve: CurveMapping, index: int, handle: str, x: float, y: float) -> CurveMapping:
    """Move cubic Bezier handle `c1` or `c2` while enforcing monotonic X ordering."""
    pts = list(curve.points)
    if not (0 <= index < len(pts)) or handle not in ("c1", "c2"):
        return curve
    pt = pts[index]
    if handle == "c1" and index > 0:
        prev = pts[index - 1]
        lo = prev.c2x if prev.c2x is not None else prev.x
        hi = pt.x
        pts[index] = msgspec.structs.replace(pt, c1x=min(hi, max(lo, clamp01(x))), c1y=clamp01(y))
    elif handle == "c2" and index + 1 < len(pts):
        nxt = pts[index + 1]
        lo = pt.x
        hi = nxt.c1x if nxt.c1x is not None else nxt.x
        pts[index] = msgspec.structs.replace(pt, c2x=min(hi, max(lo, clamp01(x))), c2y=clamp01(y))
    return msgspec.structs.replace(curve, points=tuple(pts))


def delete_curve_point(curve: CurveMapping, index: int) -> CurveMapping:
    """Delete an interior keyframe (endpoints 0 and N-1 are protected)."""
    pts = list(curve.points)
    if index <= 0 or index >= len(pts) - 1:
        return curve
    pts.pop(index)
    return msgspec.structs.replace(curve, points=tuple(pts))


def fit_recorded_take(samples: Sequence[tuple[float, float]], duration_s: float) -> CurveMapping:
    """Fit a recorded 40Hz ARM automation take into a compact normalized `[0, 1]` CurveMapping."""
    dur = max(0.001, float(duration_s))
    if not samples:
        return CurveMapping(points=(CurvePoint(0.0, 0.5), CurvePoint(1.0, 0.5)))
    ordered = sorted((clamp01(t / dur), clamp01(v)) for t, v in samples)
    # Deduplicate & decimate collinear intermediate points within tolerance 0.015
    dedup: list[tuple[float, float]] = [ordered[0]]
    for x, y in ordered[1:]:
        if x - dedup[-1][0] < 1e-4:
            dedup[-1] = (x, y)
        else:
            dedup.append((x, y))
    if dedup[0][0] > 0.0:
        dedup.insert(0, (0.0, dedup[0][1]))
    if dedup[-1][0] < 1.0:
        dedup.append((1.0, dedup[-1][1]))
    kept: list[tuple[float, float]] = [dedup[0]]
    for idx in range(1, len(dedup) - 1):
        px, py = kept[-1]
        cx, cy = dedup[idx]
        nx, ny = dedup[idx + 1]
        frac = (cx - px) / max(1e-6, nx - px)
        interp = py + frac * (ny - py)
        if abs(cy - interp) >= 0.015:
            kept.append((cx, cy))
    kept.append(dedup[-1])
    return CurveMapping(points=tuple(CurvePoint(x, y) for x, y in kept))


@dataclass(frozen=True)
class ParameterLaneRow:
    """One expandable BEYOND-style Bezier parameter row."""

    key: str
    label: str
    curve: CurveMapping
    armed: bool
    live_value: float
    min_value: float = 0.0
    max_value: float = 1.0


class ParameterLanesViewModel:
    """Headless ViewModel managing BEYOND-style Bezier curves & ARM take recording."""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self._clip_id: str = ""
        self._armed_keys: set[str] = set()
        self._live_values: dict[str, float] = {}
        self._recording_samples: dict[str, list[tuple[float, float]]] | None = None
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        session = getattr(self.ctx, "session", None)
        if session is not None and hasattr(session, "subscribe_changes"):
            unsub = session.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def _on_session_changed(self, doc: Any) -> None:
        if self._clip_id:
            _, clip = find_clip_in_tracks(get_document_tracks(doc), self._clip_id)
            if clip is None:
                self._clip_id = ""
                self._armed_keys.clear()
                self._recording_samples = None
        self._notify()

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    @property
    def active_clip_id(self) -> str:
        return self._clip_id

    @property
    def is_open(self) -> bool:
        return bool(self._clip_id)

    @property
    def is_recording_take(self) -> bool:
        return self._recording_samples is not None

    def open_for_clip(self, clip_id: str) -> bool:
        _, clip = find_clip_in_tracks(get_document_tracks(_active_doc(self.ctx)), clip_id)
        if clip is None:
            return False
        self._clip_id = clip.id
        self._notify()
        return True

    def toggle_for_clip(self, clip_id: str) -> bool:
        if self._clip_id == clip_id:
            self.close()
            return False
        return self.open_for_clip(clip_id)

    def close(self) -> None:
        if self._recording_samples is not None:
            self.finish_take()
        self._clip_id = ""
        self._armed_keys.clear()
        self._notify()

    def rows(self) -> tuple[ParameterLaneRow, ...]:
        if not self._clip_id:
            return ()
        _, clip = find_clip_in_tracks(get_document_tracks(_active_doc(self.ctx)), self._clip_id)
        if clip is None:
            return ()
        out: list[ParameterLaneRow] = []
        seen: set[str] = set()
        if clip.effect.effect_program_v3 is not None:
            for macro in clip.effect.effect_program_v3.macros:
                seen.add(macro.key)
                lo, hi = macro.min_value, macro.max_value
                raw = clip.effect.macro_values.get(macro.key, macro.default_value)
                norm = clamp01((raw - lo) / (hi - lo)) if hi > lo else 0.5
                curve = clip.effect.macro_envelopes.get(
                    macro.key, CurveMapping(points=(CurvePoint(0.0, norm), CurvePoint(1.0, norm)))
                )
                out.append(
                    ParameterLaneRow(
                        key=macro.key,
                        label=macro.label or macro.key,
                        curve=curve,
                        armed=macro.key in self._armed_keys,
                        live_value=self._live_values.get(macro.key, norm),
                        min_value=lo,
                        max_value=hi,
                    )
                )
        for key, curve in clip.effect.macro_envelopes.items():
            if key in seen or key.startswith("post:"):
                continue
            seen.add(key)
            val = self._live_values.get(key, curve.evaluate(0.0))
            out.append(
                ParameterLaneRow(
                    key=key,
                    label=key,
                    curve=curve,
                    armed=key in self._armed_keys,
                    live_value=clamp01(val),
                )
            )
        for idx, post in enumerate(clip.post.post_process_programs):
            for pkey, pval in post.parameters.items():
                full_key = f"post:{idx}:{pkey}"
                norm = clamp01(pval if 0.0 <= pval <= 1.0 else 0.5)
                curve = clip.effect.macro_envelopes.get(
                    full_key, CurveMapping(points=(CurvePoint(0.0, norm), CurvePoint(1.0, norm)))
                )
                out.append(
                    ParameterLaneRow(
                        key=full_key,
                        label=f"{post.name} · {pkey}",
                        curve=curve,
                        armed=full_key in self._armed_keys,
                        live_value=self._live_values.get(full_key, norm),
                    )
                )
        return tuple(out)

    def commit_curve(self, key: str, curve: CurveMapping) -> bool:
        doc = _active_doc(self.ctx)
        tracks = get_document_tracks(doc)
        track, clip = find_clip_in_tracks(tracks, self._clip_id)
        if track is None or clip is None:
            return False
        new_envs = {**clip.effect.macro_envelopes, key: curve}
        new_clip = msgspec.structs.replace(clip, effect=msgspec.structs.replace(clip.effect, macro_envelopes=new_envs))
        updated = [
            msgspec.structs.replace(tr, clips=tuple(new_clip if c.id == clip.id else c for c in tr.clips))
            if tr.id == track.id
            else tr
            for tr in tracks
        ]
        _commit_doc(self.ctx, with_document_tracks(doc, updated), label=f"编辑参数曲线: {key}")
        self._notify()
        return True

    def toggle_arm(self, key: str) -> bool:
        if key in self._armed_keys:
            self._armed_keys.remove(key)
            armed = False
        else:
            self._armed_keys.add(key)
            armed = True
        self._notify()
        return armed

    def set_live_value(self, key: str, normalized: float) -> None:
        self._live_values[key] = clamp01(normalized)
        self._notify()

    def begin_take(self) -> bool:
        if not self._clip_id or not self._armed_keys or self._recording_samples is not None:
            return False
        self._recording_samples = {k: [] for k in self._armed_keys}
        self._notify()
        return True

    def record_sample(self, clip_local_time_s: float, key: str, normalized: float) -> bool:
        if self._recording_samples is None or key not in self._recording_samples:
            return False
        val = clamp01(normalized)
        self._live_values[key] = val
        self._recording_samples[key].append((max(0.0, float(clip_local_time_s)), val))
        return True

    def finish_take(self) -> dict[str, CurveMapping]:
        if self._recording_samples is None:
            return {}
        raw_samples = self._recording_samples
        self._recording_samples = None
        doc = _active_doc(self.ctx)
        tracks = get_document_tracks(doc)
        track, clip = find_clip_in_tracks(tracks, self._clip_id)
        if track is None or clip is None:
            self._notify()
            return {}
        fitted: dict[str, CurveMapping] = {}
        for key, samples in raw_samples.items():
            if samples:
                fitted[key] = fit_recorded_take(samples, clip.duration)
        if fitted:
            new_envs = {**clip.effect.macro_envelopes, **fitted}
            new_clip = msgspec.structs.replace(
                clip, effect=msgspec.structs.replace(clip.effect, macro_envelopes=new_envs)
            )
            updated = [
                msgspec.structs.replace(tr, clips=tuple(new_clip if c.id == clip.id else c for c in tr.clips))
                if tr.id == track.id
                else tr
                for tr in tracks
            ]
            _commit_doc(self.ctx, with_document_tracks(doc, updated), label="录制参数自动化")
        self._notify()
        return fitted
