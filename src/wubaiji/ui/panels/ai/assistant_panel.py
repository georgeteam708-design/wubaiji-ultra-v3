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
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.panels.ai.connection_widget import AIConnectionWidget
from wubaiji.ui.panels.ai.viewmodel import AIViewModel
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props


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

        self._tabs = QTabWidget(self)
        self._tabs.setObjectName("aiWorkspace")
        self._tabs.setAccessibleName("助手工作区")
        set_widget_semantic_props(self._tabs, role="subtabs", repolish=False)
        self._conversation = QStackedWidget(self._tabs)
        self._welcome_card = self._start_page()
        self._conversation.addWidget(self._welcome_card)
        self._chat_log = QPlainTextEdit(self._conversation)
        self._chat_log.setReadOnly(True)
        self._chat_log.setAccessibleName("助手对话记录")
        self._conversation.addWidget(self._chat_log)
        self._tabs.addTab(self._conversation, "对话")
        self._tabs.addTab(self._audit_page(), "操作记录")

        # The model form can be taller than a collapsed stage sheet. Only the
        # form scrolls, so switching pages never displaces the shared composer.
        settings = QScrollArea(self._tabs)
        settings.setWidgetResizable(True)
        settings.setFrameShape(QFrame.Shape.NoFrame)
        self._connection = AIConnectionWidget(self._vm, settings)
        settings.setWidget(self._connection)
        self._tabs.addTab(settings, "模型连接")
        self._connection.provider_changed.connect(self._display_provider)
        self._display_provider(self._vm.selected_provider_id)
        root.addWidget(self._tabs, 1)
        root.addLayout(self._composer())

    def _display_provider(self, provider_id: str) -> None:
        option = next((p for p in self._vm.list_providers() if p.provider_id == provider_id), None)
        caption = "请选择模型"
        if option:
            status = "可用" if option.available else "未就绪"
            caption = f"{option.display_name} · {status}"
        self._provider_label.setText(caption)
        self._provider_label.setToolTip(caption)
        self._tabs.setTabToolTip(2, caption)

    def _start_page(self) -> QFrame:
        page = QFrame(self._conversation)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)
        layout.addStretch()
        heading = QLabel("从当前选区开始", page)
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        set_widget_semantic_props(heading, role="card-title", repolish=False)
        layout.addWidget(heading)
        self._provider_label = QLabel(page)
        self._provider_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._provider_label.setTextFormat(Qt.TextFormat.PlainText)
        self._provider_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        set_widget_semantic_props(self._provider_label, role="muted", repolish=False)
        layout.addWidget(self._provider_label)
        chips = QHBoxLayout()
        chips.addStretch()
        for label, prompt, mode in (
            ("核对选中设备", "核对当前选中设备的通道配置与空闲地址", "layout_refine"),
            ("优化淡入淡出", "将当前选区 Clip 淡入淡出平滑至 0.4s", "clip_post_refine"),
            ("创作喷泉律动", "创作一段水柱随主拍递增涟漪效果", "effect_v3_create"),
        ):
            chip = QPushButton(label, page)
            chip.setToolTip(prompt)
            set_widget_semantic_props(chip, role="pill", repolish=False)
            chip.clicked.connect(lambda _c=False, p=prompt, m=mode: self._apply_starter(p, m))
            chips.addWidget(chip)
        chips.addStretch()
        layout.addLayout(chips)
        layout.addStretch()
        return page

    def _audit_page(self) -> QWidget:
        page = QWidget(self._tabs)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 6, 6, 6)
        self._audit_list = QListWidget(page)
        self._audit_list.setAccessibleName("助手操作记录")
        self._audit_empty = QLabel("暂无操作记录", page)
        self._audit_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        set_widget_semantic_props(self._audit_empty, role="muted", repolish=False)
        layout.addWidget(self._audit_empty, 1)
        self._audit_list.hide()
        layout.addWidget(self._audit_list, 1)
        rollback = QPushButton("撤销选中操作", page)
        set_widget_semantic_props(rollback, role="pill", repolish=False)
        rollback.setEnabled(False)
        self._audit_list.currentRowChanged.connect(lambda row: rollback.setEnabled(row >= 0))
        rollback.clicked.connect(self._rollback_selected)
        layout.addWidget(rollback, 0, Qt.AlignmentFlag.AlignRight)
        return page

    def _composer(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self._mode_combo = QComboBox(self)
        self._mode_combo.setAccessibleName("助手任务")
        self._mode_combo.addItem("生成效果", "effect_v3_create")
        self._mode_combo.addItem("选区精调", "clip_post_refine")
        self._mode_combo.addItem("布局辅助", "layout_refine")
        row.addWidget(self._mode_combo)

        self._prompt_edit = QLineEdit(self)
        self._prompt_edit.setAccessibleName("助手指令")
        self._prompt_edit.setPlaceholderText("描述局部灯水效果或通道微调需求…")
        self._prompt_edit.returnPressed.connect(self._send_prompt)
        row.addWidget(self._prompt_edit, 1)

        send = QPushButton("执行", self)
        set_widget_semantic_props(send, role="pill", variant="primary", repolish=False)
        send.clicked.connect(self._send_prompt)
        row.addWidget(send)
        return row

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
        self._tabs.setCurrentWidget(self._conversation)
        self._refresh_views()
        self._prompt_edit.setFocus()

    def _rollback_selected(self) -> None:
        it = self._audit_list.currentItem()
        if it is None:
            return
        eid = str(it.data(Qt.ItemDataRole.UserRole) or "")
        if eid and self._vm.rollback_audit_entry(eid):
            self._refresh_views()

    def _refresh_views(self) -> None:
        self._conversation.setCurrentWidget(self._chat_log if self._vm.messages else self._welcome_card)
        lines = [f"[{m.role}] {m.text}" for m in self._vm.messages]
        self._chat_log.setPlainText("\n".join(lines))

        self._chat_log.verticalScrollBar().setValue(self._chat_log.verticalScrollBar().maximum())
        self._audit_list.clear()
        self._audit_empty.setVisible(not self._vm.audits)
        self._audit_list.setVisible(bool(self._vm.audits))
        for audit in self._vm.audits:
            rb = " [已回滚]" if audit.rolled_back else ""
            item = QListWidgetItem(
                f"{audit.decision.outcome.value.upper()} · {audit.tool_name}{rb} — {audit.decision.reason}"
            )
            item.setData(Qt.ItemDataRole.UserRole, audit.entry_id)
            self._audit_list.addItem(item)
