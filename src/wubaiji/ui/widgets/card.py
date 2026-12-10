"""Rhine Lab chamfered dossier card widget (`ChamferCard`)."""

from __future__ import annotations

from typing import override

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QEnterEvent, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from wubaiji.ui.theme.painting import chamfer_path, qcolor
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import ACCENT_RAIL_WIDTH_PX, RHINE_CHAMFER_PX


class ChamferCard(QWidget):
    """Reusable Rhine Lab chamfered-corner container card with optional accent rail & badge."""

    clicked = Signal()

    def __init__(
        self,
        title: str = "",
        *,
        subtitle: str = "",
        badge: str = "",
        accent_color: str = "accent",
        chamfer_px: int = RHINE_CHAMFER_PX,
        clickable: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._title = title
        self._subtitle = subtitle
        self._badge = badge
        self._accent_color = accent_color
        self._chamfer_px = max(2, int(chamfer_px))
        self._clickable = clickable
        self._hovered = False
        self._active = False

        set_widget_semantic_props(self, role="card", variant="dossier", active=False, repolish=False)
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(6)

        self._header_widget = QWidget(self)
        header_row = QHBoxLayout(self._header_widget)
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(6)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(1)
        self._title_label = QLabel(title, self._header_widget)
        set_widget_semantic_props(self._title_label, role="card-title", repolish=False)
        title_col.addWidget(self._title_label)

        self._subtitle_label = QLabel(subtitle, self._header_widget)
        set_widget_semantic_props(self._subtitle_label, role="card-subtitle", repolish=False)
        self._subtitle_label.setVisible(bool(subtitle))
        title_col.addWidget(self._subtitle_label)
        header_row.addLayout(title_col, 1)

        self._badge_label = QLabel(badge, self._header_widget)
        set_widget_semantic_props(self._badge_label, role="badge", repolish=False)
        self._badge_label.setVisible(bool(badge))
        header_row.addWidget(self._badge_label, 0, Qt.AlignmentFlag.AlignTop)

        self._header_widget.setVisible(bool(title or subtitle or badge))
        root.addWidget(self._header_widget)

        self._body_layout = QVBoxLayout()
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(6)
        root.addLayout(self._body_layout, 1)

    def content_layout(self) -> QVBoxLayout:
        """Return the inner body layout for embedding child controls."""
        return self._body_layout

    def set_title(self, title: str, subtitle: str | None = None) -> None:
        self._title = title
        self._title_label.setText(title)
        if subtitle is not None:
            self._subtitle = subtitle
            self._subtitle_label.setText(subtitle)
            self._subtitle_label.setVisible(bool(subtitle))
        self._header_widget.setVisible(bool(self._title or self._subtitle or self._badge))

    def set_badge(self, badge: str) -> None:
        self._badge = badge
        self._badge_label.setText(badge)
        self._badge_label.setVisible(bool(badge))
        self._header_widget.setVisible(bool(self._title or self._subtitle or self._badge))

    def set_accent_color(self, color: str) -> None:
        self._accent_color = color
        self.update()

    def set_active(self, active: bool) -> None:
        if self._active == bool(active):
            return
        self._active = bool(active)
        set_widget_semantic_props(self, active=self._active)

    def is_active(self) -> bool:
        return self._active

    @override
    def enterEvent(self, event: QEnterEvent) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    @override
    def leaveEvent(self, event: object) -> None:
        self._hovered = False
        self.update()

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._clickable and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        _ = event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        bounds = QRectF(1.0, 1.0, max(2.0, self.width() - 2.0), max(2.0, self.height() - 2.0))
        path = chamfer_path(bounds, float(self._chamfer_px))

        # Subtle bottom drop shadow
        shadow_rect = bounds.translated(0.0, 1.0)
        painter.fillPath(chamfer_path(shadow_rect, float(self._chamfer_px)), qcolor("card_shadow", 55))

        fill_key = "surface_hover" if (self._hovered and self._clickable) else "surface"
        if self._active:
            fill_key = "selected_soft"
        painter.fillPath(path, qcolor(fill_key))

        # Left accent rail clipped to chamfer shape
        painter.save()
        painter.setClipPath(path)
        rail_col: QColor = qcolor(self._accent_color)
        if self._active:
            rail_col = qcolor("accent_bright")
        painter.fillRect(
            QRectF(bounds.left(), bounds.top(), float(ACCENT_RAIL_WIDTH_PX), bounds.height()),
            rail_col,
        )
        painter.restore()

        border_col = qcolor("accent_bright" if self._active else ("border_hover" if self._hovered else "border"))
        painter.setPen(QPen(border_col, 1.25 if self._active else 1.0))
        painter.drawPath(path)
        painter.end()
