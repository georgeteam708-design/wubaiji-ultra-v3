"""SettingsDialog bound to ISettingsStore / AppSettings + legacy QSettings one-click import."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.enums import UiMode
from wubaiji.infrastructure.config.legacy_qsettings_migrator import (
    migrate_from_legacy_qsettings,
    migrate_into_store,
)
from wubaiji.infrastructure.config.settings import DEFAULT_SHORTCUTS, AppSettingsStore


class SettingsDialog(QDialog):
    """Unified preferences dialog bound cleanly to `ISettingsStore` / `AppSettings`."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._store = getattr(ctx, "settings", None)
        self.setObjectName("application_settings")
        self.setWindowTitle("应用程序设置")
        self.setMinimumSize(580, 460)
        self._build_ui()
        self._load_values()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        tabs = QTabWidget(self)
        tabs.addTab(self._build_appearance_tab(tabs), "界面与 DPI")
        tabs.addTab(self._build_audio_ai_tab(tabs), "音频与 AI 路径")
        tabs.addTab(self._build_shortcuts_tab(tabs), "快捷键")
        tabs.addTab(self._build_backup_tab(tabs), "备份与迁移")
        root.addWidget(tabs, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _build_appearance_tab(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        form = QFormLayout(page)

        self._ui_mode = QComboBox(page)
        self._ui_mode.addItem("传统模式 (Classic)", UiMode.CLASSIC.value)
        self._ui_mode.addItem("极简模式 (Minimal Studio)", UiMode.MINIMAL.value)
        form.addRow("默认工作区模式:", self._ui_mode)

        self._theme = QComboBox(page)
        self._theme.addItems(["rhine_dark", "editor_ivory", "blender_dark"])
        form.addRow("主题配色:", self._theme)

        self._dpi_scale = QDoubleSpinBox(page)
        self._dpi_scale.setRange(0.0, 400.0)
        self._dpi_scale.setSingleStep(25.0)
        self._dpi_scale.setSpecialValueText("自动跟随系统 DPI")
        form.addRow("界面缩放 (%):", self._dpi_scale)

        self._notif_chk = QCheckBox("启用状态栏通知提示", page)
        form.addRow(self._notif_chk)

        self._sound_chk = QCheckBox("模式切换与舞台操作音效（默认关闭）", page)
        form.addRow(self._sound_chk)
        return page

    def _build_audio_ai_tab(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        form = QFormLayout(page)

        self._audio_dev = QLineEdit(page)
        form.addRow("默认音频设备:", self._audio_dev)

        self._sample_rate = QSpinBox(page)
        self._sample_rate.setRange(8000, 384000)
        self._sample_rate.setValue(48000)
        form.addRow("采样率 (Hz):", self._sample_rate)

        self._ai_home = QLineEdit(page)
        self._ai_home.setPlaceholderText("留空按 WUBAIJI_AI_EFFECT_HOME -> ai-effect-lab.json 自动解析")
        form.addRow("外部 AI 模型根目录:", self._ai_home)
        return page

    def _build_shortcuts_tab(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        self._shortcut_table = QTableWidget(0, 2, page)
        self._shortcut_table.setHorizontalHeaderLabels(["动作", "快捷键"])
        self._populate_shortcut_table(DEFAULT_SHORTCUTS)
        lay.addWidget(self._shortcut_table, 1)
        return page

    def _populate_shortcut_table(self, shortcuts_map: Mapping[str, str]) -> None:
        rows = list(shortcuts_map.items())
        self._shortcut_table.setRowCount(len(rows))
        for row, (action, key) in enumerate(rows):
            act_item = QTableWidgetItem(str(action))
            act_item.setFlags(act_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            key_item = QTableWidgetItem(str(key))
            self._shortcut_table.setItem(row, 0, act_item)
            self._shortcut_table.setItem(row, 1, key_item)

    def _build_backup_tab(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        form = QFormLayout(page)

        self._backup_enabled = QCheckBox("启用工程保存自动备份", page)
        form.addRow(self._backup_enabled)

        self._max_backups = QSpinBox(page)
        self._max_backups.setRange(1, 200)
        self._max_backups.setValue(10)
        form.addRow("最大保留份数:", self._max_backups)

        self._autosave_chk = QCheckBox("启用定时自动保存", page)
        form.addRow(self._autosave_chk)

        self._autosave_min = QSpinBox(page)
        self._autosave_min.setRange(1, 240)
        self._autosave_min.setValue(5)
        form.addRow("自动保存间隔 (分钟):", self._autosave_min)

        mig_row = QHBoxLayout()
        import_btn = QPushButton("从旧版 QSettings 注册表/INI 一键导入", page)
        import_btn.clicked.connect(self._import_legacy_qsettings)
        mig_row.addWidget(import_btn)
        self._mig_status = QLabel("未执行", page)
        mig_row.addWidget(self._mig_status, 1)
        form.addRow("旧版配置迁移:", mig_row)
        return page

    def _get(self, key: str, default: Any) -> Any:
        if self._store is not None and hasattr(self._store, "get"):
            return self._store.get(key, default)
        return default

    def _load_values(self) -> None:
        raw_mode = self._get("ui_mode", UiMode.CLASSIC)
        mode_val = raw_mode.value if isinstance(raw_mode, UiMode) else str(raw_mode)
        idx = self._ui_mode.findData(mode_val)
        if idx >= 0:
            self._ui_mode.setCurrentIndex(idx)

        self._theme.setCurrentText(str(self._get("theme", "rhine_dark")))
        self._dpi_scale.setValue(float(self._get("interface_scale_percent", 0.0) or 0.0))
        self._notif_chk.setChecked(bool(self._get("ui_notifications_enabled", True)))
        self._sound_chk.setChecked(bool(self._get("ui_mode_transition_sound", False)))

        self._audio_dev.setText(str(self._get("audio_device", "")))
        self._sample_rate.setValue(int(self._get("audio_sample_rate", 48000) or 48000))
        self._ai_home.setText(str(self._get("ai_effect_home", "")))

        self._backup_enabled.setChecked(bool(self._get("backup_policy.enabled", True)))
        self._max_backups.setValue(int(self._get("backup_policy.max_backups", 10) or 10))
        self._autosave_chk.setChecked(bool(self._get("backup_policy.autosave_enabled", False)))
        self._autosave_min.setValue(int(self._get("backup_policy.autosave_interval_min", 5) or 5))

        merged_sc = dict(DEFAULT_SHORTCUTS)
        raw_sc = self._get("shortcuts", {})
        if isinstance(raw_sc, Mapping):
            for key, val in raw_sc.items():
                k = str(key).strip()
                if k and isinstance(val, str) and val.strip():
                    merged_sc[k] = val.strip()
        self._populate_shortcut_table(merged_sc)

    def _import_legacy_qsettings(self) -> None:
        if isinstance(self._store, AppSettingsStore):
            report = migrate_into_store(self._store, force=True)
        else:
            report = migrate_from_legacy_qsettings()
            if self._store is not None and hasattr(self._store, "set") and report.migrated_keys:
                dumped = report.settings.model_dump(mode="python")
                for key, val in dumped.items():
                    if key != "extra":
                        self._store.set(key, val)
        self._mig_status.setText(f"完成 ({len(report.migrated_keys)} 项 · 来源: {report.source_kind})")
        self._load_values()

    def _persist_to_store(self) -> None:
        if self._store is not None and hasattr(self._store, "set"):
            self._store.set("ui_mode", str(self._ui_mode.currentData() or UiMode.CLASSIC.value))
            self._store.set("theme", self._theme.currentText())
            self._store.set("interface_scale_percent", self._dpi_scale.value())
            self._store.set("ui_notifications_enabled", self._notif_chk.isChecked())
            self._store.set("ui_mode_transition_sound", self._sound_chk.isChecked())
            self._store.set("audio_device", self._audio_dev.text().strip())
            self._store.set("audio_sample_rate", self._sample_rate.value())
            self._store.set("ai_effect_home", self._ai_home.text().strip())
            self._store.set("backup_policy.enabled", self._backup_enabled.isChecked())
            self._store.set("backup_policy.max_backups", self._max_backups.value())
            self._store.set("backup_policy.autosave_enabled", self._autosave_chk.isChecked())
            self._store.set("backup_policy.autosave_interval_min", self._autosave_min.value())
            shortcuts_out: dict[str, str] = {}
            for row in range(self._shortcut_table.rowCount()):
                act_item = self._shortcut_table.item(row, 0)
                key_item = self._shortcut_table.item(row, 1)
                if act_item is None or key_item is None:
                    continue
                act_name = act_item.text().strip()
                key_text = key_item.text().strip()
                if act_name and key_text:
                    shortcuts_out[act_name] = key_text
            self._store.set("shortcuts", shortcuts_out)
            if hasattr(self._store, "flush"):
                self._store.flush()

    def accept(self) -> None:
        self._persist_to_store()
        super().accept()

    def _save_and_accept(self) -> None:
        self.accept()
