"""Shared preset headings for the catalog and the parameter inspector."""

from __future__ import annotations

from typing import override

from PySide6.QtCore import Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

from wubaiji.ui.widgets import ChamferCard


class PresetCard(ChamferCard):
    """Keep imported names and descriptions from resizing a dock or splitter."""

    def __init__(self, parent: QWidget, *, accent_color: str) -> None:
        super().__init__(parent=parent, accent_color=accent_color)
        self._heading = ("", "")
        for label in (self._title_label, self._subtitle_label):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def set_details(self, name: str, description: str, badge: str) -> None:
        if self._heading == (name, description) and self._badge == badge:
            return
        self._heading = name, description
        self.set_badge(badge)
        self._title_label.setToolTip(name)
        self._subtitle_label.setToolTip(description)
        self._fit_heading()

    def _fit_heading(self) -> None:
        width = max(60, self.width() - self._badge_label.sizeHint().width() - 32)
        title, detail = self._heading
        self.set_title(
            self._title_label.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, width),
            self._subtitle_label.fontMetrics().elidedText(
                detail.replace("\n", " "), Qt.TextElideMode.ElideRight, width
            ),
        )

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit_heading()
