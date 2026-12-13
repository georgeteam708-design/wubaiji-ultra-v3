"""Capture local pointer samples on a single, stable view of the stage plane."""

from __future__ import annotations

import time

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QWidget

from wubaiji.application.world_layout import WorldPoint
from wubaiji.infrastructure.world_pick import StageView


class StrokeGesture:
    """One drag. Another press can add controls from a different camera pose."""

    def __init__(self) -> None:
        self._view: StageView | None = None
        self._last: QPointF | None = None
        self._refresh_after = 0.0

    @property
    def drawing(self) -> bool:
        return self._view is not None

    def start(self, view: StageView | None, surface: QWidget) -> None:
        self._view = view
        self._scale = max(1.0, surface.devicePixelRatioF())
        self._width = round(surface.width() * self._scale)
        self._height = round(surface.height() * self._scale)
        self._last = None
        self._refresh_after = 0.0

    def stop(self) -> None:
        self._view = None
        self._last = None

    def sample(self, pos: QPointF, *, final: bool) -> WorldPoint | None:
        if self._view is None:
            return None
        if self._last is not None:
            delta = pos - self._last
            # Reject click jitter while still using the release point of a drag.
            if delta.x() ** 2 + delta.y() ** 2 < (4 if final else 25):
                return None
        point = self._view.project(pos.x() * self._scale, pos.y() * self._scale, self._width, self._height)
        if point is not None:
            self._last = QPointF(pos)
        return point

    def preview_due(self) -> bool:
        now = time.monotonic()
        if now < self._refresh_after:
            return False
        self._refresh_after = now + 1 / 30
        return True
