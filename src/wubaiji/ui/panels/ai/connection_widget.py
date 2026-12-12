"""Pluggable AI provider connection widget (Qwen4 Vulkan / DeepSeek / custom OpenAI-compatible)."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.infrastructure.ai.providers import AIProviderError
from wubaiji.ui.panels.ai.viewmodel import AIViewModel
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props


class AIConnectionWidget(QWidget):
    """Provider selector bound to `ctx.ai_registry` with zero binary hardcoding."""

    provider_changed = Signal(str)

    def __init__(self, vm: AIViewModel | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm if vm is not None else AIViewModel()
        set_widget_semantic_props(self, role="ai-bar", repolish=False)
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        form = QFormLayout()

        self._provider_combo = QComboBox(self)
        self._provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        form.addRow("AI 提供方:", self._provider_combo)

        self._ctx_combo = QComboBox(self)
        self._ctx_combo.addItem("8K 上下文 · q8_0 KV", 8192)
        self._ctx_combo.addItem("16K 上下文 · q8_0 KV", 16384)
        self._ctx_combo.currentIndexChanged.connect(self._on_local_opts_changed)
        form.addRow("KV 缓存上下文:", self._ctx_combo)

        toggles = QHBoxLayout()
        self._fa_chk = QCheckBox("FlashAttn", self)
        self._fa_chk.setChecked(self._vm.flash_attn)
        self._fa_chk.toggled.connect(self._on_local_opts_changed)
        toggles.addWidget(self._fa_chk)

        self._mtp_chk = QCheckBox("MTP 多词预测", self)
        self._mtp_chk.setChecked(self._vm.mtp_enabled)
        self._mtp_chk.toggled.connect(self._on_local_opts_changed)
        toggles.addWidget(self._mtp_chk)

        locate_btn = QPushButton("定位外部模型包…", self)
        set_widget_semantic_props(locate_btn, role="pill", repolish=False)
        locate_btn.clicked.connect(self._browse_bundle)
        toggles.addWidget(locate_btn)
        form.addRow("本地 Vulkan 特性:", toggles)

        self._endpoint_edit = QLineEdit(self)
        self._endpoint_edit.setPlaceholderText("https://api.example.com/v1 或 http://127.0.0.1:8080/v1")
        form.addRow("自定义端点 URL:", self._endpoint_edit)

        self._model_edit = QLineEdit(self)
        self._model_edit.setPlaceholderText("模型 ID（如 deepseek-chat / qwen4-35b-a3b）")
        form.addRow("模型标识:", self._model_edit)

        self._key_edit = QLineEdit(self)
        self._key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_edit.setPlaceholderText("API Key（本地回环可留空）")
        form.addRow("API Key:", self._key_edit)

        save_custom = QPushButton("应用自定义 OpenAI 兼容端点", self)
        set_widget_semantic_props(save_custom, role="pill", repolish=False)
        save_custom.clicked.connect(self._apply_custom)
        form.addRow(save_custom)
        root.addLayout(form)

        self._bundle_status = QLabel("", self)
        self._bundle_status.setWordWrap(True)
        set_widget_semantic_props(self._bundle_status, role="status_label", repolish=False)
        root.addWidget(self._bundle_status)

    def refresh(self) -> None:
        self._provider_combo.blockSignals(True)
        self._provider_combo.clear()
        for opt in self._vm.list_providers():
            badge = "可用" if opt.available else "未就绪"
            self._provider_combo.addItem(f"{opt.display_name} [{badge}]", opt.provider_id)
        idx = self._provider_combo.findData(self._vm.selected_provider_id)
        if idx >= 0:
            self._provider_combo.setCurrentIndex(idx)
        self._provider_combo.blockSignals(False)

        ep, model = self._vm.custom_endpoint
        self._endpoint_edit.setText(ep)
        self._model_edit.setText(model)
        self._bundle_status.setText(self._vm.bundle_status.summary)

    def _on_provider_changed(self) -> None:
        pid = str(self._provider_combo.currentData() or "")
        if pid:
            self._vm.select_provider(pid)
            self.provider_changed.emit(pid)

    def _on_local_opts_changed(self) -> None:
        tokens = int(self._ctx_combo.currentData() or 8192)
        self._vm.set_context_tokens(tokens)
        self._vm.set_flash_attn(self._fa_chk.isChecked())
        self._vm.set_mtp_enabled(self._mtp_chk.isChecked())
        self._bundle_status.setText(self._vm.bundle_status.summary)

    def _browse_bundle(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择外部 AI 模型包目录 (ai_effect_lab)")
        if folder:
            status = self._vm.refresh_bundle_status(custom_home=folder)
            self._bundle_status.setText(status.summary)

    def _apply_custom(self) -> None:
        try:
            opt = self._vm.configure_custom_endpoint(
                self._endpoint_edit.text(),
                self._model_edit.text(),
                self._key_edit.text(),
            )
        except (AIProviderError, ValueError) as exc:
            self._bundle_status.setText(f"自定义端点配置无效: {exc}")
            return
        self.refresh()
        self.provider_changed.emit(opt.provider_id)
