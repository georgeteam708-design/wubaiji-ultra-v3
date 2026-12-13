"""One-shot inspector gesture on the existing stage surface, with one commit on release."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import msgspec
from PySide6.QtCore import QEvent, QObject, QPointF, Qt
from PySide6.QtGui import QCursor, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QWidget

from wubaiji.infrastructure.world_ghost import WorldGhost
from wubaiji.infrastructure.world_pick import Point, StageView, read_stage_view

_LEFT = Qt.MouseButton.LeftButton
_RIGHT = Qt.MouseButton.RightButton


class StageMove(QObject):
    """Intercept input only while armed. Keep the scene camera and project intact during preview."""

    def __init__(
        self,
        parent: QWidget,
        host: Any,
        preview: Callable[[Point, float | None], None],
        finish: Callable[[bool, str], None],
    ) -> None:
        super().__init__(parent)
        self._host = host
        self._ghost = WorldGhost(host)
        self._preview = preview
        self._finish = finish
        self._surface: QWidget | None = None
        self._view: StageView | None = None
        self._drag: QPointF | None = None
        self._mode = ""
        self._start: Point = (0, 0, 0)
        self._yaw: float | None = None
        self._cursor: QCursor | None = None

    @property
    def active(self) -> bool:
        return self._surface is not None

    def begin(self, surface: QWidget, start: Point, yaw: float | None) -> None:
        self._surface = surface
        self._start, self._yaw = start, yaw
        self._cursor = surface.cursor() if surface.testAttribute(Qt.WidgetAttribute.WA_SetCursor) else None
        surface.setCursor(Qt.CursorShape.CrossCursor)
        surface.installEventFilter(self)
        surface.destroyed.connect(self._destroyed)
        surface.setFocus(Qt.FocusReason.OtherFocusReason)

    def _destroyed(self) -> None:
        self._detached()
        self._finish(False, "")

    def _detached(self) -> None:
        self._surface = None
        self._drag = None
        self._view = None
        self._ghost.clear()

    def stop(self, *, commit: bool = False, message: str = "") -> None:
        if self._surface is None:
            return
        self._surface.removeEventFilter(self)
        self._surface.destroyed.disconnect(self._destroyed)
        if self._cursor is None:
            self._surface.unsetCursor()
        else:
            self._surface.setCursor(self._cursor)
        self._detached()
        self._finish(commit, message)

    def _press(self, event: QMouseEvent) -> None:
        self._drag = event.position()
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._mode = "height"
        elif event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._mode = "yaw"
        else:
            self._mode = "plane"
            view = read_stage_view(self._host)
            if view is not None:
                # Project through the selected anchor's own horizontal plane, including dry stages.
                plane = msgspec.structs.replace(view.environment, water_y=self._start[1])
                self._view = msgspec.structs.replace(view, environment=plane)
        self._sample(event.position())

    def _sample(self, pos: QPointF) -> bool:
        surface = self._surface
        if surface is None or self._drag is None or not surface.rect().contains(pos.toPoint()):
            self._ghost.clear()
            return False
        x, y, z = self._start
        yaw = self._yaw
        if self._mode == "height":
            y += (self._drag.y() - pos.y()) * 0.01
        elif self._mode == "yaw":
            if yaw is None:
                return False
            yaw += pos.x() - self._drag.x()
        elif self._view is not None:
            # StageView needs consistent units. Both the pointer and the rectangle are logical pixels.
            point = self._view.project(pos.x(), pos.y(), surface.width(), surface.height(), allow_dry=True)
            if point is None:
                self._ghost.clear()
                return False
            x, y, z = point
        else:
            return False
        if max(abs(x), abs(y), abs(z), abs(yaw or 0)) > 1e6:
            self._ghost.clear()
            return False
        self._preview((x, y, z), yaw)
        if self._mode != "yaw":
            self._ghost.queue_points(((x, y, z),))
            self._ghost.flush()
        return True

    def _release(self, event: QMouseEvent) -> None:
        if event.button() != _LEFT or self._drag is None:
            self.stop()
        elif self._sample(event.position()):
            self.stop(commit=True)
        elif self._mode == "yaw" and self._yaw is None:
            self.stop(message="补光点仅支持平移和升降。")
        else:
            self.stop(message="未找到有效落点，请在舞台内操作，或调整视角后重试。")

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is not self._surface:
            return False
        kind = event.type()
        if kind in (QEvent.Type.Hide, QEvent.Type.WindowDeactivate, QEvent.Type.Resize):
            self.stop()
            return False
        if isinstance(event, QKeyEvent) and event.key() == Qt.Key.Key_Escape:
            if kind == QEvent.Type.KeyPress:
                self.stop()
            event.accept()
            return True
        if kind == QEvent.Type.Wheel and self._drag is not None:
            return True
        if not isinstance(event, QMouseEvent):
            return False
        if kind == QEvent.Type.MouseMove and self._drag is not None:
            self._sample(event.position())
            return True
        if event.button() not in (_LEFT, _RIGHT):
            return False
        if kind == QEvent.Type.MouseButtonPress:
            if event.button() == _LEFT:
                self._press(event)
            else:
                # The left button can be released before the cancelling right button.
                self._drag = None
                self._ghost.clear()
        elif kind == QEvent.Type.MouseButtonRelease:
            self._release(event)
        return True
