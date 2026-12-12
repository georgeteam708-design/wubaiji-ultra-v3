"""Warm-Ivory AIAssistantPanel: welcome card, chat, FastMCP PolicyGate audit, & Undo."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.panels.ai.connection_widget import AIConnectionWidget
from wubaiji.ui.panels.ai.viewmodel import AIViewModel
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.common_chrome import EmptyStateBanner


class AIAssistantPanel(QWidget):
    """Unified Warm-Ivory AI authoring assistant with FastMCP PolicyGate & Undo rollback."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._vm = AIViewModel(
            ai_registry=getattr(ctx, "ai_registry", None),
            ai_service=getattr(ctx, "ai", None),
            session=getattr(ctx, "session", None),
            undo=getattr(ctx, "undo", None),
            settings=getattr(ctx, "settings", None),
            selection=getattr(ctx, "selection", None),
            mixer=getattr(ctx, "mixer", None),
        )
        self.setObjectName("workspace_ai_chat")
        self.setWindowTitle("AI 助手")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._build_ui()

    @property
    def view_model(self) -> AIViewModel:
        return self._vm

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self._vm.dispose()
        super().closeEvent(event)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        self._connection = AIConnectionWidget(self._vm, self)
        root.addWidget(self._connection)

        self._welcome_card = QFrame(self)
        set_widget_semantic_props(self._welcome_card, role="card", repolish=False)
        wlay = QVBoxLayout(self._welcome_card)
        wlay.setContentsMargins(8, 8, 8, 8)
        wlay.setSpacing(6)
        self._welcome_banner = EmptyStateBanner(
            "雾白纪 AI 创作助手",
            "选择下方快捷指令，或输入局部灯水效果生成 / Clip 精调需求",
            icon_name="message-chatbot",
            icon_size=28,
            parent=self._welcome_card,
        )
        wlay.addWidget(self._welcome_banner)
        chips = QHBoxLayout()
        for label, prompt, mode in (
            ("核对选中设备", "核对当前选中设备的通道配置与空闲地址", "layout_refine"),
            ("优化淡入淡出", "将当前选区 Clip 淡入淡出平滑至 0.4s", "clip_post_refine"),
            ("创作喷泉律动", "创作一段水柱随主拍递增涟漪效果", "effect_v3_create"),
        ):
            chip = QPushButton(label, self._welcome_card)
            set_widget_semantic_props(chip, role="pill", repolish=False)
            chip.clicked.connect(lambda _c=False, p=prompt, m=mode: self._apply_starter(p, m))
            chips.addWidget(chip)
        wlay.addLayout(chips)
        root.addWidget(self._welcome_card)

        splitter = QSplitter(Qt.Orientation.Vertical, self)
        self._chat_log = QPlainTextEdit(splitter)
        self._chat_log.setReadOnly(True)
        self._chat_log.setPlaceholderText("输入局部效果生成、Clip 后处理精调或工具指令…")
        splitter.addWidget(self._chat_log)

        audit_box = QWidget(splitter)
        set_widget_semantic_props(audit_box, role="inspector", repolish=False)
        audit_lay = QVBoxLayout(audit_box)
        audit_lay.setContentsMargins(6, 6, 6, 6)
        audit_bar = QHBoxLayout()
        hdr = QLabel("FastMCP PolicyGate 审计与回滚:", audit_box)
        set_widget_semantic_props(hdr, role="zone-header", repolish=False)
        audit_bar.addWidget(hdr, 1)
        rollback_btn = QPushButton("撤销选中操作 (Undo)", audit_box)
        set_widget_semantic_props(rollback_btn, role="pill", repolish=False)
        rollback_btn.clicked.connect(self._rollback_selected)
        audit_bar.addWidget(rollback_btn)
        audit_lay.addLayout(audit_bar)

        self._audit_list = QListWidget(audit_box)
        audit_lay.addWidget(self._audit_list, 1)
        splitter.addWidget(audit_box)
        splitter.setSizes([240, 140])
        root.addWidget(splitter, 1)

        input_bar = QHBoxLayout()
        self._mode_combo = QComboBox(self)
        self._mode_combo.addItem("生成效果 (effect_v3_create)", "effect_v3_create")
        self._mode_combo.addItem("选区精调 (clip_post_refine)", "clip_post_refine")
        self._mode_combo.addItem("布局辅助 (layout_refine)", "layout_refine")
        input_bar.addWidget(self._mode_combo)

        self._prompt_edit = QLineEdit(self)
        self._prompt_edit.setPlaceholderText("描述局部灯水效果或通道微调需求…")
        self._prompt_edit.returnPressed.connect(self._send_prompt)
        input_bar.addWidget(self._prompt_edit, 1)

        send_btn = QPushButton("执行", self)
        set_widget_semantic_props(send_btn, role="pill", variant="primary", repolish=False)
        send_btn.clicked.connect(self._send_prompt)
        input_bar.addWidget(send_btn)
        root.addLayout(input_bar)

    def _apply_starter(self, prompt: str, mode_id: str) -> None:
        idx = self._mode_combo.findData(mode_id)
        if idx >= 0:
            self._mode_combo.setCurrentIndex(idx)
        self._prompt_edit.setText(prompt)
        self._send_prompt()

    def _read_live_selection(self) -> tuple[tuple[str, ...], str, str]:
        sel = getattr(self._ctx, "selection", None)
        if sel is None:
            return (), "", ""
        fids = tuple(str(x) for x in (getattr(sel, "fixture_ids", None) or ()))
        cids = tuple(str(x) for x in (getattr(sel, "clip_ids", None) or ()))
        tids = tuple(str(x) for x in (getattr(sel, "track_ids", None) or ()))
        return fids, (cids[0] if cids else ""), (tids[0] if tids else "")

    def _send_prompt(self) -> None:
        text = self._prompt_edit.text().strip()
        if not text:
            return
        self._prompt_edit.clear()
        mode_id = str(self._mode_combo.currentData() or "effect_v3_create")
        fixture_ids, clip_id, track_id = self._read_live_selection()
        self._vm.submit_prompt(
            text,
            mode_id=mode_id,
            target_fixture_ids=fixture_ids,
            target_clip_id=clip_id,
            target_track_id=track_id,
        )
        self._refresh_views()

    def _rollback_selected(self) -> None:
        it = self._audit_list.currentItem()
        if it is None:
            return
        eid = str(it.data(Qt.ItemDataRole.UserRole) or "")
        if eid and self._vm.rollback_audit_entry(eid):
            self._refresh_views()

    def _refresh_views(self) -> None:
        self._welcome_card.setVisible(len(self._vm.messages) == 0)
        lines = [f"[{m.role}] {m.text}" for m in self._vm.messages]
        self._chat_log.setPlainText("\n".join(lines))

        self._audit_list.clear()
        for audit in self._vm.audits:
            rb = " [已回滚]" if audit.rolled_back else ""
            item = QListWidgetItem(
                f"{audit.decision.outcome.value.upper()} · {audit.tool_name}{rb} — {audit.decision.reason}"
            )
            item.setData(Qt.ItemDataRole.UserRole, audit.entry_id)
            self._audit_list.addItem(item)
