"""In-engine map picker and compact controls for the stage workspace."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QIcon, QKeyEvent, QPainter, QPaintEvent, QPen, QPixmap
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from wubaiji.infrastructure.world_environments import WORLDS
from wubaiji.ui.theme.icons import load_tabler_icon, resolve_repo_root
from wubaiji.ui.theme.painting import mono_font, ui_font
from wubaiji.ui.theme.tokens import RHINE_PALETTE

_CENTER = Qt.AlignmentFlag.AlignCenter
_LEFT = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft


def tone(key: str) -> QColor:
    return QColor(RHINE_PALETTE[key])


def raised(widget: QWidget) -> None:
    # D3D12 owns a native child HWND. Overlapping interactive surfaces must be siblings above it.
    widget.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
    widget.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation, True)
    widget.raise_()


class Surface(QWidget):
    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), tone("panel"))
            painter.setPen(tone("hairline"))
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))


class Key(QAbstractButton):
    """Keyboard accessible action with a short hover transition and a persistent active state."""

    def __init__(
        self, text: str, icon: str, parent: QWidget, action: Callable[[], Any], *, primary: bool = False
    ) -> None:
        super().__init__(parent)
        self.setText(text)
        self.setAccessibleName(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(38)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.primary = primary
        self.glyph = (
            load_tabler_icon(icon, size=18, color=RHINE_PALETTE["accent_fg" if primary else "ink"]) if icon else QIcon()
        )
        self.clicked.connect(action)
        self._hover = QVariantAnimation(self)
        self._hover.setDuration(135)
        self._hover.setStartValue(0.0)
        self._hover.setEndValue(1.0)
        self._hover.valueChanged.connect(lambda _v: self.update())

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(33 + len(self.text()) * 15, 38)

    def enterEvent(self, event: Any) -> None:  # noqa: N802
        self._hover.setDirection(QVariantAnimation.Direction.Forward)
        self._hover.start()
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:  # noqa: N802
        self._hover.setDirection(QVariantAnimation.Direction.Backward)
        self._hover.start()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            rect = self.rect()
            p.fillRect(rect, tone("accent" if self.primary else "selected_soft" if self.isChecked() else "surface"))
            p.setOpacity(float(self._hover.currentValue() or 0) * 0.65)
            p.fillRect(rect, tone("accent_pressed" if self.primary else "selected_soft"))
            p.setOpacity(1.0)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(tone("accent_fg" if self.primary else "ink"))
            p.setFont(ui_font(10 if self.height() > 42 else 9, bold=True))
            width = p.fontMetrics().horizontalAdvance(self.text())
            icon = 22 if not self.glyph.isNull() and self.width() > width + 25 else 0
            if icon:
                self.glyph.paint(p, QRect((rect.width() - width - icon) // 2, (rect.height() - 18) // 2, 18, 18))
            p.drawText(rect.adjusted(icon, 0, 0, 0), _CENTER, self.text())
            if self.isChecked() or self.isDown():
                p.fillRect(0, self.height() - 3, self.width(), 3, tone("selected_strong" if self.primary else "accent"))
            if self.hasFocus():
                p.setPen(QPen(tone("accent_fg" if self.primary else "focus_ring"), 1, Qt.PenStyle.DashLine))
                p.drawRect(rect.adjusted(3, 3, -4, -4))


def _planet_icons() -> dict[str, QPixmap]:
    """Decode each sprite atlas once per launcher and retain only small card images."""
    root = resolve_repo_root() / "assets" / "worlds"
    icons: dict[str, QPixmap] = {}
    for filename, keys in (("planets.png", ("tide", "cloud", "aurora")), ("frontiers.png", ("forest", "ember"))):
        atlas = QPixmap(str(root / filename))
        if atlas.isNull():
            continue
        width = atlas.width() // len(keys)
        for i, key in enumerate(keys):
            sprite = atlas.copy(i * width, 0, width, atlas.height())
            icons[key] = sprite.scaled(
                280, 280, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
    return icons


class _MapCard(QAbstractButton):
    def __init__(self, key: str, name: str, subtitle: str, parent: QWidget, icon: QPixmap) -> None:
        super().__init__(parent)
        self.key = key
        self.setObjectName(f"map_{key or 'free'}")
        self.setText(name)
        self.setToolTip(subtitle)
        self.setAccessibleName(f"{name} · {subtitle}")
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.photo = icon
        self._hover = QVariantAnimation(self)
        self._hover.setDuration(145)
        self._hover.setStartValue(0.0)
        self._hover.setEndValue(1.0)
        self._hover.valueChanged.connect(lambda _: self.update())

    def enterEvent(self, event: Any) -> None:  # noqa: N802
        self._hover.setDirection(QVariantAnimation.Direction.Forward)
        self._hover.start()
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:  # noqa: N802
        self._hover.setDirection(QVariantAnimation.Direction.Backward)
        self._hover.start()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
            r = self.rect()
            a = r.adjusted(1, 1, -1, -54)
            p.fillRect(r, tone("selected_soft" if self.isChecked() else "surface"))
            if not self.photo.isNull():
                dial = min(a.width(), a.height())
                cx, cy = a.center().x() + 0.5, a.center().y() + 0.5
                p.setPen(QPen(tone("hairline"), 1))
                p.drawEllipse(QPointF(cx, cy), dial * 0.46, dial * 0.46)
                p.drawLine(3, round(cy), r.width() - 3, round(cy))
                diameter = dial * (0.96 if self.isChecked() else 0.85 + 0.09 * float(self._hover.currentValue() or 0.0))
                height = diameter * self.photo.height() / self.photo.width()
                p.drawPixmap(
                    QRectF(cx - diameter / 2, cy - height / 2, diameter, height), self.photo, QRectF(self.photo.rect())
                )
            else:
                p.fillRect(a, tone("input"))
                p.setPen(QPen(tone("hairline"), 1))
                p.setClipRect(a)
                for i in range(-a.height(), a.width() + a.height(), 18):
                    for d in (1, -1):
                        p.drawLine(i, 0, i + d * a.height(), a.height())
                p.setClipping(False)
                p.setPen(QPen(tone("muted"), 2))
                c = QPointF(a.center())
                p.drawEllipse(c, 16, 16)
                p.drawLine(c + QPointF(-8, 0), c + QPointF(8, 0))
                p.drawLine(c + QPointF(0, -8), c + QPointF(0, 8))
            p.setFont(ui_font(11 if r.width() >= 94 else 9, bold=True))
            p.setPen(tone("ink"))
            p.drawText(2, r.height() - 51, r.width() - 4, 25, _CENTER, self.text())
            p.setFont(ui_font(8))
            p.setPen(tone("muted"))
            p.drawText(2, r.height() - 28, r.width() - 4, 21, _CENTER, self.toolTip())
            if self.isChecked() or self.hasFocus() or self.underMouse():
                p.setPen(QPen(tone("accent"), 3 if self.isChecked() else 1))
                p.drawRect(r.adjusted(1, 1, -2, -2))
            if self.isChecked():
                p.fillRect(r.width() - 26, 0, 26, 23, tone("accent"))
                p.setPen(QPen(tone("accent_fg"), 2))
                p.drawLine(r.width() - 19, 11, r.width() - 14, 16)
                p.drawLine(r.width() - 14, 16, r.width() - 7, 6)


class WorldHome(Surface):
    chosen = Signal(str)
    preview = Signal(str)
    workbench = Signal()
    open_project = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("worldHome")
        self.key = ""
        self.title = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(21, 66, 21, 18)
        layout.setSpacing(12)
        row = QHBoxLayout()
        row.setSpacing(9)
        layout.addLayout(row, 1)
        self.cards = []
        icons = _planet_icons()
        for key, name, detail in [*((w.key, w.name, w.subtitle) for w in WORLDS), ("", "自由存档", "自建场景")]:
            card = _MapCard(key, name, detail, self, icons.get(key, QPixmap()))
            card.clicked.connect(lambda _, k=key: self.select(k))
            self.cards.append(card)
            row.addWidget(card, 1)
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        layout.addLayout(bottom)
        self.start = Key("进入舞台世界", "player-play", self, lambda: self.chosen.emit(self.key), primary=True)
        self.start.setObjectName("startWorld")
        self.engineering = Key("工程工作台", "adjustments", self, self.workbench.emit)
        self.engineering.setObjectName("startEngineering")
        self.open = Key("打开工程", "folder-open", self, self.open_project.emit)
        for widget, weight in ((self.open, 3), (self.engineering, 4), (self.start, 6)):
            widget.setFixedHeight(46)
            bottom.addWidget(widget, weight)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            index = next((i for i, card in enumerate(self.cards) if card.key == self.key), 0)
            delta = 1 if event.key() == Qt.Key.Key_Right else -1
            card = self.cards[(index + delta) % len(self.cards)]
            card.setFocus()
            self.select(card.key)
            event.accept()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.start.click()
            event.accept()
        else:
            super().keyPressEvent(event)

    def select(self, key: str, *, notify: bool = True) -> None:
        self.key = key
        for card in self.cards:
            card.setChecked(card.key == key)
        if notify:
            self.preview.emit(key)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        super().paintEvent(event)
        with QPainter(self) as p:
            p.fillRect(0, 0, 6, 51, tone("accent"))
            p.setPen(tone("ink"))
            p.setFont(ui_font(19, bold=True))
            p.drawText(20, 5, 180, 50, _LEFT, "雾白纪")
            p.setPen(tone("accent"))
            p.setFont(mono_font(10, bold=True))
            p.drawText(115, 10, 94, 43, _LEFT, "ULTRA")
            p.setPen(tone("muted"))
            p.setFont(ui_font(9))
            text = p.fontMetrics().elidedText(self.title, Qt.TextElideMode.ElideMiddle, max(1, self.width() - 235))
            p.drawText(
                self.rect().adjusted(205, 0, -22, 56 - self.height()),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                text,
            )
