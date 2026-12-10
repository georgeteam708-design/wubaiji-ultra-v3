"""Vertical-precision AI effect_program/v3 prompt bar calling `ctx.ai` (NO full-song auto-choreo)."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget


class AIEffectBar(QWidget):
    """Compact vertical-precision AI prompt bar for synthesizing single `effect_program/v3` specs."""

    generate_requested = Signal(str)
    save_custom_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "ai-bar")

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(4)
        self._prompt_edit = QLineEdit(self)
        self._prompt_edit.setPlaceholderText("垂直精准 AI 效果生成 (effect_program/v3，单效果/单段落)...")
        self._prompt_edit.returnPressed.connect(self._on_submit)
        row.addWidget(self._prompt_edit, 1)

        gen_btn = QPushButton("AI 生成 V3", self)
        gen_btn.setProperty("role", "pill")
        gen_btn.setProperty("variant", "primary")
        gen_btn.clicked.connect(self._on_submit)
        row.addWidget(gen_btn)

        self._save_btn = QPushButton("存为自定义预设", self)
        self._save_btn.setProperty("role", "pill")
        self._save_btn.setEnabled(False)
        self._save_btn.clicked.connect(self.save_custom_requested.emit)
        row.addWidget(self._save_btn)
        root.addLayout(row)

        self._status = QLabel("", self)
        self._status.setProperty("role", "status")
        self._status.setVisible(False)
        root.addWidget(self._status)

    def _on_submit(self) -> None:
        text = self._prompt_edit.text().strip()
        if text:
            self.generate_requested.emit(text)

    def set_status(self, message: str, *, has_program: bool = False) -> None:
        self._save_btn.setEnabled(has_program)
        self._status.setText(message)
        self._status.setVisible(bool(message))
