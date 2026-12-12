"""Pure headless ViewModel for HiDPI QPainter freehand audio modulation curve drawing.

STRICTLY ZERO PySide6 / Qt imports.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import msgspec

from wubaiji.domain.audio import AUDIO_MOD_SOURCE_KEYS
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import AudioModulationDoc


@dataclass(frozen=True, slots=True)
class CurveSamplePoint:
    x: float  # normalized 0.0 .. 1.0
    y: float  # normalized 0.0 .. 1.0


def simplify_curve_points(points: Sequence[CurveSamplePoint], epsilon: float = 0.015) -> tuple[CurveSamplePoint, ...]:
    """Pure-Python Ramer-Douglas-Peucker simplification for freehand modulation curves."""
    n = len(points)
    if n <= 2:
        return tuple(points)

    p0 = points[0]
    p1 = points[-1]
    dx = p1.x - p0.x
    dy = p1.y - p0.y
    seg_len = math.hypot(dx, dy)

    max_dist = -1.0
    max_idx = 0
    for i in range(1, n - 1):
        pt = points[i]
        if seg_len <= 1e-9:
            dist = math.hypot(pt.x - p0.x, pt.y - p0.y)
        else:
            dist = abs(dy * pt.x - dx * pt.y + p1.x * p0.y - p1.y * p0.x) / seg_len
        if dist > max_dist:
            max_dist = dist
            max_idx = i

    if max_dist > epsilon:
        left = simplify_curve_points(points[: max_idx + 1], epsilon)
        right = simplify_curve_points(points[max_idx:], epsilon)
        return (*left[:-1], *right)
    return (p0, p1)


class AudioModDrawViewModel:
    """Headless ViewModel for HiDPI QPainter freehand audio modulation curve drawing."""

    def __init__(self, session: Any = None) -> None:
        self._session = session
        self._source_key: str = "energy"
        self._target_channel: str = "dimmer"
        self._strokes: list[tuple[CurveSamplePoint, ...]] = []
        self._redo_stack: list[tuple[CurveSamplePoint, ...]] = []
        self._active_stroke: list[CurveSamplePoint] = []
        self._dirty: bool = False
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._in_self_commit: bool = False
        self._load_from_session()
        if self._session is not None and hasattr(self._session, "subscribe_changes"):
            unsub = self._session.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def _notify(self) -> None:
        for fn in list(self._listeners):
            fn()

    def _load_from_session(self) -> None:
        self._strokes.clear()
        self._redo_stack.clear()
        self._active_stroke.clear()
        self._dirty = False
        if self._session is None or not hasattr(self._session, "document"):
            return
        doc: ProjectDocument = self._session.document
        key = f"{self._source_key}->{self._target_channel}"
        raw_pts = doc.substores.audio_modulation_state.envelopes.get(key)
        if isinstance(raw_pts, Sequence) and raw_pts:
            pts = tuple(
                CurveSamplePoint(max(0.0, min(1.0, float(p[0]))), max(0.0, min(1.0, float(p[1]))))
                for p in raw_pts
                if isinstance(p, Sequence) and len(p) >= 2
            )
            if pts:
                self._strokes.append(pts)

    def _on_session_changed(self, _doc: ProjectDocument) -> None:
        if self._in_self_commit:
            return
        self._load_from_session()
        self._notify()

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()

    @property
    def source_key(self) -> str:
        return self._source_key

    def set_source_key(self, key: str) -> None:
        if key in AUDIO_MOD_SOURCE_KEYS:
            self._source_key = key

    @property
    def target_channel(self) -> str:
        return self._target_channel

    def set_target_channel(self, ch: str) -> None:
        self._target_channel = ch.strip() or "dimmer"

    @property
    def strokes(self) -> tuple[tuple[CurveSamplePoint, ...], ...]:
        return tuple(self._strokes)

    @property
    def active_stroke(self) -> tuple[CurveSamplePoint, ...]:
        return tuple(self._active_stroke)

    @property
    def can_undo(self) -> bool:
        return len(self._strokes) > 0

    @property
    def can_redo(self) -> bool:
        return len(self._redo_stack) > 0

    @property
    def dirty(self) -> bool:
        return self._dirty

    def begin_stroke(self, norm_x: float, norm_y: float) -> None:
        self._active_stroke = [CurveSamplePoint(max(0.0, min(1.0, norm_x)), max(0.0, min(1.0, norm_y)))]

    def extend_stroke(self, norm_x: float, norm_y: float) -> None:
        if not self._active_stroke:
            self.begin_stroke(norm_x, norm_y)
            return
        self._active_stroke.append(CurveSamplePoint(max(0.0, min(1.0, norm_x)), max(0.0, min(1.0, norm_y))))

    def end_stroke(self, *, simplify_epsilon: float = 0.012) -> tuple[CurveSamplePoint, ...]:
        if not self._active_stroke:
            return ()
        sorted_pts = sorted(self._active_stroke, key=lambda p: p.x)
        simplified = simplify_curve_points(sorted_pts, epsilon=simplify_epsilon)
        self._strokes.append(simplified)
        self._redo_stack.clear()
        self._active_stroke.clear()
        self._dirty = True
        return simplified

    def undo(self) -> bool:
        if not self._strokes:
            return False
        self._redo_stack.append(self._strokes.pop())
        self._dirty = True
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        self._strokes.append(self._redo_stack.pop())
        self._dirty = True
        return True

    def clear(self) -> None:
        self._strokes.clear()
        self._redo_stack.clear()
        self._active_stroke.clear()
        self._dirty = True

    def sample_curve(self, x: float) -> float:
        """Evaluate latest curve stroke at normalized x in [0, 1]."""
        if not self._strokes:
            return max(0.0, min(1.0, x))
        pts = self._strokes[-1]
        if len(pts) == 1:
            return pts[0].y
        cx = max(0.0, min(1.0, x))
        if cx <= pts[0].x:
            return pts[0].y
        if cx >= pts[-1].x:
            return pts[-1].y
        for a, b in itertools.pairwise(pts):
            if a.x <= cx <= b.x:
                span = b.x - a.x
                t = 0.0 if span <= 1e-9 else (cx - a.x) / span
                return a.y + (b.y - a.y) * t
        return pts[-1].y

    def commit_to_document(self) -> AudioModulationDoc | None:
        if self._session is None or not hasattr(self._session, "document"):
            self._dirty = False
            return None
        doc: ProjectDocument = self._session.document
        curve_payload = [[round(pt.x, 4), round(pt.y, 4)] for pt in (self._strokes[-1] if self._strokes else ())]
        new_env = dict(doc.substores.audio_modulation_state.envelopes)
        new_env[f"{self._source_key}->{self._target_channel}"] = curve_payload
        new_mod = msgspec.structs.replace(doc.substores.audio_modulation_state, enabled=True, envelopes=new_env)
        new_sub = msgspec.structs.replace(doc.substores, audio_modulation_state=new_mod)
        new_doc = msgspec.structs.replace(doc, substores=new_sub)
        self._in_self_commit = True
        try:
            self._session.replace_document(new_doc, label="保存手绘音频调制曲线", record_undo=True)
        finally:
            self._in_self_commit = False
        self._dirty = False
        return new_mod


__all__ = [
    "AudioModDrawViewModel",
    "CurveSamplePoint",
    "simplify_curve_points",
]
