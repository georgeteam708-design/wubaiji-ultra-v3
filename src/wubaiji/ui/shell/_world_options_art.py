"""Compare original in-game captures without creating another renderer or simulating effects."""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QImage, QImageReader, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPen, QShowEvent
from PySide6.QtWidgets import QWidget

from wubaiji.ui.theme.icons import resolve_repo_root
from wubaiji.ui.theme.painting import ui_font

from ._world_home import tone

_KEY = Qt.Key
_ADJUST = (_KEY.Key_Left, _KEY.Key_Right, _KEY.Key_Home, _KEY.Key_End, _KEY.Key_Space)
_CENTER = Qt.AlignmentFlag.AlignCenter


@dataclass(frozen=True, slots=True)
class _Capture:
    image: QImage
    size: QSize


def _read(name: str, crop: bool, limit: QSize) -> _Capture | None:
    if not name or Path(name).name != name or Path(name).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        return None
    path = resolve_repo_root() / "assets" / "worlds" / "previews" / name
    reader = QImageReader(str(path))
    size = reader.size()
    if size.isEmpty():
        return None
    if size.width() > limit.width() or size.height() > limit.height():
        if crop:
            # Symmetric margins preserve the original center for odd-sized sources at fractional DPI.
            dx = max(0, (size.width() - limit.width()) // 2)
            dy = max(0, (size.height() - limit.height()) // 2)
            reader.setClipRect(QRect(dx, dy, size.width() - 2 * dx, size.height() - 2 * dy))
        else:
            reader.setScaledSize(size.scaled(limit, Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        return None
    image.setDevicePixelRatio(1.0)
    return _Capture(image, size)


class Preview(QWidget):
    """A draggable wipe over two real pictures, or one static example when only one is available."""

    changed = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("worldOptions_preview")
        self.setAccessibleName("舞台截图对比")
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        self._names = ("", "")
        self._labels = ("", "")
        self._crop = False
        self._pending = False
        self._split = 0.5
        self._frames: dict[str, _Capture] = {}

    @property
    def loaded(self) -> bool:
        return bool(self._names[0]) and all(name in self._frames for name in self._names if name)

    @property
    def comparing(self) -> bool:
        return len(self._frames) == 2

    @property
    def split(self) -> float:
        return self._split

    @property
    def size_text(self) -> str:
        sizes = [f"{frame.size.width()} × {frame.size.height()}" for frame in self._frames.values()]
        return " / ".join(dict.fromkeys(sizes))

    @property
    def pixel_zoom(self) -> int:
        """Use an integer magnifier for small original crops, never interpolate their pixels."""
        if not self._crop or not self._frames:
            return 1
        image = next(iter(self._frames.values())).image
        available = self.size() * self.devicePixelRatioF()
        return max(1, ceil(available.width() / image.width()), ceil(available.height() / image.height()))

    @property
    def status_text(self) -> str:
        if self._pending:
            return "尚未载入"
        if self.comparing:
            return "双图对比"
        if not self._frames:
            return "截图不可用" if any(self._names) else ""
        if not self.loaded:
            return "仅左图可用" if self._names[0] in self._frames else "仅右图可用"
        return "固定示例"

    def set_labels(self, left: str, right: str = "") -> None:
        if self._labels != (left, right):
            self._labels = (left, right)
            self._describe()
            self.update()

    def _describe(self) -> None:
        self.setAccessibleDescription(" ".join(filter(None, (*self._labels, self.status_text, self.size_text))))

    def set_images(
        self, left: str, right: str = "", *, crop: bool = False, labels: tuple[str, str] | None = None
    ) -> None:
        if labels is not None:
            self.set_labels(*labels)
        if self._names == (left, right) and self._crop == crop:
            return
        self._names = (left, right)
        self._split = 0.5
        if crop != self._crop:
            self._frames.clear()
        self._crop = crop
        self._pending = True
        if self.isVisible():
            self._load()
        else:
            self._frames.clear()

    def _load(self) -> None:
        # Reuse either side when switching presets. Keep only the visible pair.
        limit = (self.size() * self.devicePixelRatioF()).expandedTo(QSize(1280, 720))
        frames: dict[str, _Capture] = {}
        for name in dict.fromkeys(self._names):
            frame = self._frames.get(name) or _read(name, self._crop, limit)
            if frame is not None:
                frames[name] = frame
        self._frames = frames
        self._pending = False
        policy = Qt.FocusPolicy.StrongFocus if self.comparing else Qt.FocusPolicy.NoFocus
        if self.focusPolicy() != policy:
            self.setFocusPolicy(policy)
        self.setCursor(Qt.CursorShape.SplitHCursor if self.comparing else Qt.CursorShape.ArrowCursor)
        self._describe()
        self.update()
        self.changed.emit()

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        if self._pending or not self.loaded:
            self._load()

    def _adjust(self, value: float) -> None:
        value = min(1.0, max(0.0, value))
        if value != self._split:
            self._split = value
            self.update()

    def event(self, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.ShortcutOverride
            and isinstance(event, QKeyEvent)
            and event.key() in _ADJUST
            and self.comparing
        ):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if not self.comparing or event.key() not in _ADJUST:
            super().keyPressEvent(event)
            return
        positions = {
            _KEY.Key_Left: self._split - 0.05,
            _KEY.Key_Right: self._split + 0.05,
            _KEY.Key_Home: 0.0,
            _KEY.Key_End: 1.0,
            _KEY.Key_Space: 0.5,
        }
        self._adjust(positions[_KEY(event.key())])
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.comparing and event.button() == Qt.MouseButton.LeftButton:
            self._adjust(event.position().x() / max(1, self.width()))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.comparing and event.buttons() & Qt.MouseButton.LeftButton:
            self._adjust(event.position().x() / max(1, self.width()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def _draw(self, p: QPainter, image: QImage) -> None:
        dpr = self.devicePixelRatioF()
        available = self.size() * dpr
        if self._crop:
            shown = image.size() * self.pixel_zoom
            source = QRectF(image.rect())
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        else:
            shown = image.size().scaled(available, Qt.AspectRatioMode.KeepAspectRatio)
            source = QRectF(image.rect())
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        dx = (available.width() - shown.width()) // 2
        dy = (available.height() - shown.height()) // 2
        p.drawImage(QRectF(dx / dpr, dy / dpr, shown.width() / dpr, shown.height() / dpr), image, source)

    def _label(self, p: QPainter, text: str, right: bool, visible: int) -> None:
        if not text:
            return
        p.setFont(ui_font(8.5, bold=True))
        metrics = p.fontMetrics()
        text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(1, self.width() // 2 - 22))
        width = metrics.horizontalAdvance(text) + 12
        if width + 7 > visible:
            return
        box = QRectF(self.width() - width - 5 if right else 5, 5, width, metrics.height() + 4)
        bg = tone("ink")
        bg.setAlpha(195)
        p.fillRect(box, bg)
        p.setPen(tone("surface"))
        p.drawText(box, _CENTER, text)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        if not self._frames:
            return
        with QPainter(self) as p:
            p.fillRect(self.rect(), tone("panel"))
            x = round(self.width() * self._split)
            for index, name in enumerate(self._names):
                frame = self._frames.get(name)
                if frame is None:
                    continue
                p.save()
                if self.comparing:
                    p.setClipRect(
                        QRect(0, 0, x, self.height()) if index == 0 else QRect(x, 0, self.width() - x, self.height())
                    )
                self._draw(p, frame.image)
                p.restore()
                if not self.comparing:
                    self._label(p, self._labels[index], False, self.width())
                    return
            self._label(p, self._labels[0], False, x)
            self._label(p, self._labels[1], True, self.width() - x)
            self._divider(p, x)

    def _divider(self, p: QPainter, x: int) -> None:
        color = tone("surface")
        p.fillRect(x - 1, 0, 2, self.height(), color)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(color)
        p.setPen(QPen(tone("focus_ring" if self.hasFocus() else "border"), 1.5))
        p.translate(max(11, min(x, self.width() - 11)), self.height() // 2)
        p.drawEllipse(QPointF(0, 0), 10, 10)
        p.setPen(QPen(tone("accent"), 1.5))
        for sign in (-1, 1):
            p.drawLine(2 * sign, -3, 5 * sign, 0)
            p.drawLine(2 * sign, 3, 5 * sign, 0)
