"""Keyboard and pointer controls for the stage options sheet."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QEnterEvent, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QAbstractButton, QWidget

from wubaiji.ui.theme.icons import load_tabler_icon
from wubaiji.ui.theme.motion import should_freeze_ui_motion
from wubaiji.ui.theme.painting import chamfer_path, mono_font, ui_font
from wubaiji.ui.theme.tokens import BRAND_ORANGE, RHINE_PALETTE

from ._world_home import Key, tone

_CENTER = Qt.AlignmentFlag.AlignCenter
_LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


@dataclass(frozen=True, slots=True)
class Option:
    key: str
    title: str
    icon: str
    help: str
    choices: tuple[tuple[Any, str], ...] = ((False, "关闭"), (True, "开启"))


def _focus(p: QPainter, bounds: QRectF) -> None:
    p.strokePath(chamfer_path(bounds.adjusted(3, 3, -3, -3), 4), QPen(tone("focus_ring"), 1, Qt.PenStyle.DashLine))


class OptionKey(Key):
    """Reuse the home screen's button semantics, hover clock and icon cache."""

    def __init__(self, key: str, text: str, icon: str, parent: QWidget, action: Callable[[], Any]) -> None:
        super().__init__(text, icon, parent, action)
        self.setObjectName("worldOptions_" + key)
        self.setMinimumHeight(0)
        self.setMaximumHeight(80)
        self.primary = key == "apply"
        self.tab = key.startswith("tab_")
        self.setCheckable(self.tab)
        self._duration = self._hover.duration()

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802
        self._hover.setDuration(0 if should_freeze_ui_motion() else self._duration)
        super().enterEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            box = QRectF(self.rect())
            face = chamfer_path(box.adjusted(0.5, 0.5, -0.5, -0.5), 6)
            checked = self.isChecked()
            if self.primary:
                p.fillPath(face, QColor(BRAND_ORANGE))
            elif checked:
                p.fillPath(face, tone("selected_soft"))
            elif not self.tab:
                p.fillPath(face, tone("surface"))
                p.strokePath(face, QPen(tone("border"), 1))
            p.setOpacity(0.6 if self.isDown() else 0.38 * float(self._hover.currentValue() or 0))
            p.fillPath(face, tone("selected_strong"))
            p.setOpacity(1)
            if checked:
                p.fillRect(6, self.height() - 3, self.width() - 12, 3, tone("accent"))
            p.setFont(ui_font(10 if self.width() >= 134 else 9, bold=True))
            p.setPen(tone("ink" if checked or self.primary else "muted_selected"))
            width = p.fontMetrics().horizontalAdvance(self.text())
            gap = 24 if not self.glyph.isNull() and self.width() >= width + 34 else 0
            if gap:
                self.glyph.paint(p, QRect((self.width() - width - gap) // 2, (self.height() - 18) // 2, 18, 18))
            p.drawText(box.adjusted(gap, 0, 0, 0), _CENTER, self.text())
            if self.hasFocus():
                _focus(p, box)


class OptionRow(QAbstractButton):
    """One tab stop per setting. The same segments handle direct picks and keyboard steps."""

    selected = Signal(object)
    inspected = Signal()

    def __init__(self, spec: Option, parent: QWidget) -> None:
        super().__init__(parent)
        self.spec = spec
        self.setObjectName("worldOptions_" + spec.key)
        self.setText(spec.title)
        self.setAccessibleDescription(spec.help)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._icon = load_tabler_icon(spec.icon, size=22, color=RHINE_PALETTE["muted_selected"])
        self._drag = False
        self._picked: int | None = None
        self.value: Any = None
        self.label = ""
        self.changed = False
        self.clicked.connect(self._activate)

    def sync(self, value: Any, changed: bool) -> None:
        if self.label and self.value == value and self.changed == changed:
            return
        self.changed = changed
        self.value = value
        self.label = dict(self.spec.choices).get(value, "自定义") if self.spec.choices else f"{value}%"
        if self.spec.key == "scale":
            self.label = f"{value}%" if isinstance(value, int) else str(value)
        self.setAccessibleName(f"{self.spec.title}，{self.label}")
        self.update()

    def _activate(self) -> None:
        if self._picked is None:
            self.step(1)
        else:
            self.selected.emit(self.spec.choices[self._picked][0])

    def step(self, delta: int, *, edge: bool = False) -> None:
        if not self.spec.choices:
            volume = 0 if delta < 0 else 100
            self.selected.emit(volume if edge else max(0, min(100, self.value + delta * 5)))
            return
        keys = tuple(key for key, _ in self.spec.choices)
        index = 0 if delta < 0 else len(keys) - 1
        if not edge:
            origin = keys.index(self.value) if self.value in keys else (-1 if delta > 0 else 0)
            index = (origin + delta) % len(keys)
        self.selected.emit(keys[index])

    def _field(self) -> QRectF:
        wide = self.width() >= 465
        width = round(self.width() * (0.54 if wide else 0.55))
        if self.spec.key == "scale":
            width = self.width() - (170 if wide else 132)
        if len(self.spec.choices) == 2:
            width = int(width * 0.73)
        height = min(40, max(30, self.height() - 22))
        return QRectF(self.width() - width - (18 if wide else 10), (self.height() - height) / 2, width, height)

    def _track(self) -> QRectF:
        box = self._field()
        return QRectF(box.left() + 6, box.center().y() - 3, box.width() - 64, 6)

    def _slide(self, x: float) -> None:
        track = self._track()
        percent = round((x - track.x()) * 100 / max(1.0, track.width()))
        self.selected.emit(max(0, min(100, percent)))

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self._drag = not self.spec.choices and event.position().x() >= self._field().left()
            if self._drag:
                self._slide(event.position().x())
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag and event.buttons() & Qt.MouseButton.LeftButton:
            self._slide(event.position().x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag and event.button() == Qt.MouseButton.LeftButton:
            self._drag = False
            self._slide(event.position().x())
            event.accept()
            return
        box = self._field()
        x = event.position().x() - box.x()
        if self.spec.choices and 0 <= x < box.width():
            self._picked = int(x * len(self.spec.choices) / box.width())
        super().mouseReleaseEvent(event)
        self._picked = None

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802
        self.inspected.emit()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            box = QRectF(self.rect())
            focus = self.hasFocus()
            face = chamfer_path(box.adjusted(0.5, 0.5, -0.5, -0.5), 7)
            p.fillPath(face, tone("surface_hover" if self.underMouse() or focus else "surface"))
            p.strokePath(face, QPen(tone("focus_ring" if focus else "hairline"), 1.5 if focus else 1))
            if focus:
                p.fillRect(1, 9, 3, self.height() - 18, QColor(BRAND_ORANGE))
            self._paint_label(p)
            if self.spec.choices:
                self._segments(p)
            else:
                self._volume(p)

    def _paint_label(self, p: QPainter) -> None:
        wide = self.width() >= 465
        icon = 21 if wide else 18
        x = 18 if wide else 12
        self._icon.paint(p, QRect(x, (self.height() - icon) // 2, icon, icon))
        x += icon + (12 if wide else 8)
        width = self._field().left() - x - 4
        y = self.height() / 2
        p.setFont(ui_font(11 if wide else 9.5, bold=True))
        p.setPen(tone("ink"))
        title = self.spec.title
        if self.spec.key == "preset" and self.value == "custom":
            title = "自定义"
        if self.spec.key == "scale" and self.value not in dict(self.spec.choices):
            title = f"比例 {self.label}"
        p.drawText(QRectF(x, y - 14, width, 28), _LEFT, title)
        if self.changed:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(tone("accent"))
            p.drawEllipse(QPointF(x + p.fontMetrics().horizontalAdvance(title) + 8, y), 2.5, 2.5)

    def _segments(self, p: QPainter) -> None:
        box = self._field()
        p.fillPath(chamfer_path(box, 5), tone("input"))
        unit = box.width() / len(self.spec.choices)
        p.setFont(ui_font(9.5 if unit >= 82 else 8.5, bold=True))
        for index, (key, label) in enumerate(self.spec.choices):
            part = QRectF(box.x() + unit * index, box.top(), unit, box.height())
            if key == self.value:
                p.fillPath(chamfer_path(part.adjusted(1.5, 1.5, -1.5, -1.5), 4), tone("accent"))
            p.setPen(tone("accent_fg" if key == self.value else "muted_selected"))
            p.drawText(part, _CENTER, label)

    def _volume(self, p: QPainter) -> None:
        track = self._track()
        fill = track.width() * self.value / 100
        p.fillRect(track, tone("track_bg"))
        p.fillRect(QRectF(track.x(), track.y(), fill, track.height()), tone("accent"))
        knob = QRectF(track.x() + fill - 5, track.center().y() - 10, 10, 20)
        p.fillPath(chamfer_path(knob, 3), tone("accent"))
        p.setFont(mono_font(10, bold=True))
        p.setPen(tone("accent"))
        p.drawText(self._field(), _RIGHT, self.label)
