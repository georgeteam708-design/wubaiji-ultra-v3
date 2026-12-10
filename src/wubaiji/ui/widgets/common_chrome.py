"""Shared commercial UI chrome primitives for panels (`SimplePanelRegistration`, `SearchFilterBar`, etc.).

Eliminates copy-pasted `_XxxPanelRegistration` boilerplate across 20 panels and unifies
search boxes, empty-state banners, and status badges using semantic QSS properties
(ZERO inline `setStyleSheet()`, ZERO hardcoded `#RRGGBB` literals).
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.shell.registry import SimplePanelRegistration, register_simple_panel
from wubaiji.ui.theme.icons import load_tabler_icon, load_tabler_pixmap
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props


class BadgeLabel(QLabel):
    """Semantic Warm-Ivory pill badge supporting `default | info | success | warning | danger`."""

    def __init__(
        self,
        text: str = "",
        *,
        variant: str = "default",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self._variant = str(variant or "default")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        set_widget_semantic_props(
            self,
            role="badge",
            variant=None if self._variant == "default" else self._variant,
            repolish=False,
        )

    @property
    def variant(self) -> str:
        return self._variant

    def set_variant(self, variant: str) -> None:
        norm = str(variant or "default")
        self._variant = norm
        set_widget_semantic_props(
            self,
            role="badge",
            variant="" if norm == "default" else norm,
            repolish=True,
        )


class SearchFilterBar(QWidget):
    """Reusable compact search & filter input with leading search icon, clear button & count badge."""

    text_changed = Signal(str)
    search_submitted = Signal(str)

    def __init__(
        self,
        placeholder: str = "搜索…",
        *,
        show_count_badge: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        set_widget_semantic_props(self, role="search-bar", density="compact", repolish=False)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self._line_edit = QLineEdit(self)
        self._line_edit.setPlaceholderText(placeholder)
        self._line_edit.setClearButtonEnabled(True)
        search_icon = load_tabler_icon("search", size=14)
        if not search_icon.isNull():
            self._line_edit.addAction(search_icon, QLineEdit.ActionPosition.LeadingPosition)
        self._line_edit.textChanged.connect(self.text_changed.emit)
        self._line_edit.returnPressed.connect(lambda: self.search_submitted.emit(self._line_edit.text()))
        layout.addWidget(self._line_edit, 1)

        self._count_badge = BadgeLabel("0", parent=self)
        self._count_badge.setVisible(bool(show_count_badge))
        layout.addWidget(self._count_badge)

    @property
    def line_edit(self) -> QLineEdit:
        return self._line_edit

    @property
    def count_badge(self) -> BadgeLabel:
        return self._count_badge

    def text(self) -> str:
        return self._line_edit.text()

    def set_text(self, value: str) -> None:
        self._line_edit.setText(str(value))

    def set_placeholder(self, text: str) -> None:
        self._line_edit.setPlaceholderText(str(text))

    def set_count(self, count: int, *, suffix: str = "") -> None:
        self._count_badge.setText(f"{int(count)}{suffix}")
        self._count_badge.setVisible(True)

    def clear(self) -> None:
        self._line_edit.clear()


class EmptyStateBanner(QFrame):
    """Centered Warm-Ivory empty-state card with Tabler icon, title, hint, and optional action."""

    action_clicked = Signal()

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        *,
        icon_name: str = "info-circle",
        icon_size: int = 32,
        action_text: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        set_widget_semantic_props(self, role="empty-state", repolish=False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 18, 16, 18)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._icon_label = QLabel(self)
        self._icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pix = load_tabler_pixmap(icon_name, size=icon_size)
        if not pix.isNull():
            self._icon_label.setPixmap(pix)
        else:
            self._icon_label.hide()
        layout.addWidget(self._icon_label)

        self._title_label = QLabel(title, self)
        self._title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        set_widget_semantic_props(self._title_label, role="card-title", repolish=False)
        layout.addWidget(self._title_label)

        self._subtitle_label = QLabel(subtitle, self)
        self._subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._subtitle_label.setWordWrap(True)
        set_widget_semantic_props(self._subtitle_label, role="panel-subtitle", repolish=False)
        self._subtitle_label.setVisible(bool(subtitle))
        layout.addWidget(self._subtitle_label)

        self._action_btn = QPushButton(action_text, self)
        set_widget_semantic_props(self._action_btn, role="pill", variant="primary", repolish=False)
        self._action_btn.setVisible(bool(action_text))
        self._action_btn.clicked.connect(self.action_clicked.emit)
        layout.addWidget(self._action_btn, 0, Qt.AlignmentFlag.AlignCenter)

    def set_message(self, title: str, subtitle: str | None = None) -> None:
        self._title_label.setText(title)
        if subtitle is not None:
            self._subtitle_label.setText(subtitle)
            self._subtitle_label.setVisible(bool(subtitle))

    def set_action_text(self, text: str) -> None:
        self._action_btn.setText(text)
        self._action_btn.setVisible(bool(text))


__all__ = [
    "BadgeLabel",
    "EmptyStateBanner",
    "SearchFilterBar",
    "SimplePanelRegistration",
    "register_simple_panel",
]
