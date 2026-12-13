"""Physical hit targets and a bounded spring for the five reusable device buttons."""

from __future__ import annotations

from PySide6.QtCore import QRect, QRectF, Qt, Signal
from PySide6.QtGui import QHideEvent, QRegion, QResizeEvent, QWheelEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

from wubaiji.ui.theme.motion import critically_damped_spring_step, shared_motion_clock, should_freeze_ui_motion
from wubaiji.ui.theme.painting import chamfer_path

from ._world_palette_controls import ToolButton


def plate(rect: QRect, cut: int = 6) -> QRegion:
    if rect.isEmpty():
        return QRegion()
    return QRegion(chamfer_path(QRectF(rect), cut).toFillPolygon().toPolygon())


class DeviceRail(QWidget):
    """Move only live buttons. The stationary arrows and filters never share the moving area."""

    moved = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("worldDeviceRail")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._cards: list[ToolButton] = []
        self._token: int | None = None
        self._offset = self._velocity = 0.0
        self._shift = 0
        self._rest = QRegion()
        self._amount = self._threshold = self._stamp = 0
        self.destroyed.connect(lambda _object=None: self._stop())

    def show_cards(self, cards: list[ToolButton]) -> None:
        if cards != self._cards:
            self._cards = cards
            self.reset()
            self._arrange(rebuild=True)
        self.setVisible(bool(cards))

    def wheel_steps(self, event: QWheelEvent) -> int:
        """Accumulate fine input in its native units. Qt already applies natural scrolling."""
        phase = event.phase()
        if phase in (Qt.ScrollPhase.ScrollBegin, Qt.ScrollPhase.ScrollEnd):
            self._amount = 0
        if not self._cards or self.held():
            return 0
        delta = event.pixelDelta()
        threshold = max(1, self.height())
        if delta.isNull():
            delta = event.angleDelta()
            threshold = 120
        amount = -(delta.y() if abs(delta.y()) >= abs(delta.x()) else delta.x())
        if not amount:
            return 0
        stamp = event.timestamp()
        if threshold != self._threshold or self._amount * amount < 0 or stamp - self._stamp > 300:
            self._amount = 0
        self._stamp, self._threshold = stamp, threshold
        direction = 1 if amount > 0 else -1
        pages, remainder = divmod(abs(self._amount + amount), threshold)
        self._amount = remainder * direction
        return pages * direction

    def held(self) -> bool:
        return any(card.isDown() for card in self._cards)

    def clear_wheel(self) -> None:
        self._amount = 0

    def _stop(self) -> None:
        if self._token is not None:
            shared_motion_clock().unregister(self._token)
            self._token = None

    def reset(self) -> None:
        self.clear_wheel()
        self._stop()
        self._velocity = 0.0
        if self._offset:
            self._offset = 0.0
            self._arrange()

    def hold(self) -> None:
        # A press locks the exact button under the pointer until release.
        self.clear_wheel()
        self._stop()

    def release(self) -> None:
        if not self._offset or self.held():
            return
        if not self.isVisible() or should_freeze_ui_motion():
            self.reset()
        elif self._token is None:
            self._token = shared_motion_clock().register(self._step)

    def slide(self, pages: int) -> None:
        if not self._cards or not self.isVisible() or should_freeze_ui_motion():
            self._stop()
            self._velocity = self._offset = 0.0
            self._arrange()
            return
        # Add momentum without queuing a transition per detent or moving a card off the rail.
        direction = 1 if pages > 0 else -1
        carry = max(0.0, direction * self._offset)
        self._velocity = self._velocity * 0.55 if carry else 0.0
        self._offset = direction * min(42.0, 26 * abs(pages) + carry * 0.65)
        self._arrange()
        self.release()

    def _step(self, dt: float) -> None:
        self._offset, self._velocity, settled = critically_damped_spring_step(
            self._offset, self._velocity, 0, dt, omega=33, settle_eps=0.35
        )
        if settled or should_freeze_ui_motion():
            self._stop()
            self._velocity = self._offset = 0.0
        self._arrange()

    def visible_slots(self) -> QRegion:
        return self._rest.translated(self.x() + self._shift, self.y()).intersected(self.geometry())

    def _arrange(self, *, rebuild: bool = False) -> None:
        count = len(self._cards)
        offset = round(self._offset)
        if not count or (not rebuild and self._shift == offset):
            return
        self._shift = offset
        if rebuild:
            self._rest = QRegion()
        pitch = (self.width() + 5) / count
        for i, card in enumerate(self._cards):
            start = round(i * pitch) + offset
            end = round((i + 1) * pitch) + offset - 5
            card.place_in_rail(start, end, self.width(), self.height())
            if rebuild:
                self._rest |= plate(QRect(start - offset, 0, end - start, self.height()))
        self.moved.emit()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        self.reset()
        self._arrange(rebuild=True)
        super().resizeEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        self.reset()
        super().hideEvent(event)
