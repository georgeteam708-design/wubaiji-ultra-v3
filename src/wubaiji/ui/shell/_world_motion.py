"""Short, interruptible entrances for the actual controls mounted above the DX12 viewport."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, QPoint
from PySide6.QtWidgets import QWidget

from wubaiji.ui.theme.motion import critically_damped_spring_step, shared_motion_clock, should_freeze_ui_motion


@dataclass(slots=True)
class _Travel:
    destination: QPoint
    offset: QPoint
    omega: float
    remaining: float = 1.0
    speed: float = 0.0


class StageMotion(QObject):
    """Move native siblings without resizing the swap chain or rasterising copies of panels."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._travel: dict[QWidget, _Travel] = {}
        self._moving: QWidget | None = None
        self._token: int | None = None

    def enter(self, panel: QWidget, dx: int = 0, dy: int = 0, *, omega: float = 30.0) -> None:
        if panel in self._travel:
            self._finish(panel)
        if panel.isHidden() or should_freeze_ui_motion() or not (dx or dy):
            return
        travel = _Travel(panel.pos(), QPoint(dx, dy), omega)
        self._travel[panel] = travel
        panel.installEventFilter(self)
        self._move(panel, travel.destination + travel.offset)
        if self._token is None:
            self._token = shared_motion_clock().register(self._step)

    def _move(self, panel: QWidget, point: QPoint) -> None:
        if panel.pos() == point:
            return
        self._moving = panel
        try:
            panel.move(point)
        finally:
            self._moving = None

    def _step(self, dt: float) -> None:
        if should_freeze_ui_motion():
            self.finish()
            return
        for panel, travel in tuple(self._travel.items()):
            travel.remaining, travel.speed, settled = critically_damped_spring_step(
                travel.remaining, travel.speed, 0, dt, omega=travel.omega
            )
            offset = travel.offset * travel.remaining
            if settled or offset.isNull():
                self._finish(panel)
            else:
                self._move(panel, travel.destination + offset)

    def _finish(self, panel: QWidget, *, restore: bool = True) -> None:
        travel = self._travel.pop(panel, None)
        if travel is None:
            return
        panel.removeEventFilter(self)
        if restore:
            panel.move(travel.destination)
        if not self._travel and self._token is not None:
            shared_motion_clock().unregister(self._token)
            self._token = None

    def finish(self) -> None:
        for panel in tuple(self._travel):
            self._finish(panel)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if isinstance(watched, QWidget) and watched is not self._moving:
            if event.type() == QEvent.Type.Move:
                # An external layout pass owns the new geometry.
                self._finish(watched, restore=False)
            elif event.type() in (QEvent.Type.Hide, QEvent.Type.WindowDeactivate):
                self._finish(watched)
        return False
