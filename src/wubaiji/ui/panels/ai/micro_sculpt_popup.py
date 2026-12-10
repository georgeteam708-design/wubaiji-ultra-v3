"""<1.5s inline floating MicroSculptPopup overlay (Enter commit Undo / Esc instant revert)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.panels.ai.viewmodel import AIViewModel
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props


class MicroSculptPopup(QFrame):
    """Floating inline overlay for selected fixtures/clips (Enter commits Undo, Esc reverts)."""

    committed = Signal(str)
    reverted = Signal()

    def __init__(self, vm: AIViewModel | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self._vm = vm if vm is not None else AIViewModel()
        self.setObjectName("micro_sculpt_popup")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        set_widget_semantic_props(self, role="card", repolish=False)
        self.setFixedWidth(420)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        self._header = QLabel("AI 选区微调 · Enter 提交 Undo / Esc 秒级还原", self)
        set_widget_semantic_props(self._header, role="card-title", repolish=False)
        root.addWidget(self._header)

        row = QHBoxLayout()
        self._input = QLineEdit(self)
        self._input.setPlaceholderText("例如: 压低峰值 20% 并加强蓝色淡出…")
        self._input.textChanged.connect(self._on_text_changed)
        row.addWidget(self._input, 1)

        commit_btn = QPushButton("应用 (Enter)", self)
        set_widget_semantic_props(commit_btn, role="pill", variant="primary", repolish=False)
        commit_btn.clicked.connect(self.commit_and_close)
        row.addWidget(commit_btn)

        cancel_btn = QPushButton("还原 (Esc)", self)
        set_widget_semantic_props(cancel_btn, role="pill", repolish=False)
        cancel_btn.clicked.connect(self.cancel_and_close)
        row.addWidget(cancel_btn)
        root.addLayout(row)

    def open_for_selection(self, fixture_ids: Sequence[str] = (), clip_id: str = "") -> None:
        self._vm.begin_micro_sculpt(fixture_ids, clip_id)
        self._header.setText(f"AI 选区微调 ({len(fixture_ids)} 台设备) · Enter 提交 / Esc 还原")
        self._input.clear()
        self.show()
        self._input.setFocus()

    def _on_text_changed(self, text: str) -> None:
        if text.strip():
            self._vm.preview_micro_sculpt(text)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.commit_and_close()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_and_close()
            return
        super().keyPressEvent(event)

    def commit_and_close(self) -> None:
        prompt = self._input.text().strip()
        self._vm.commit_micro_sculpt()
        self.hide()
        self.committed.emit(prompt)

    def cancel_and_close(self) -> None:
        self._vm.cancel_micro_sculpt()
        self.hide()
        self.reverted.emit()


def create_micro_sculpt_popup(ctx: Any = None, parent: QWidget | None = None) -> MicroSculptPopup:
    vm = AIViewModel(
        ai_registry=getattr(ctx, "ai_registry", None),
        ai_service=getattr(ctx, "ai", None),
        session=getattr(ctx, "session", None),
        undo=getattr(ctx, "undo", None),
        settings=getattr(ctx, "settings", None),
    )
    return MicroSculptPopup(vm, parent)
