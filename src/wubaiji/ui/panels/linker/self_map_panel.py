"""SelfMapPanel supporting all 12 built-in SelfMap presets."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.enums import ChannelType
from wubaiji.ui.panels.linker.viewmodel import SELFMAP_PRESETS, LinkerViewModel
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props


class SelfMapPanel(QWidget):
    """Channel self-mapping processor UI (12 SelfMap presets)."""

    def __init__(self, vm: LinkerViewModel | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm if vm is not None else LinkerViewModel()
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        bar = QHBoxLayout()
        self._enable_chk = QCheckBox("启用自映射 (SelfMap)", self)
        self._enable_chk.toggled.connect(self._vm.set_selfmap_enabled)
        bar.addWidget(self._enable_chk)

        self._preset_combo = QComboBox(self)
        for p in SELFMAP_PRESETS:
            self._preset_combo.addItem(f"[{p.category}] {p.name}", p.id)
        bar.addWidget(self._preset_combo, 1)

        self._ch_combo = QComboBox(self)
        self._ch_combo.addItems([c.value for c in ChannelType])
        bar.addWidget(self._ch_combo)

        add_btn = QPushButton("添加自映射", self)
        set_widget_semantic_props(add_btn, role="pill", variant="primary", repolish=False)
        add_btn.clicked.connect(self._add_rule)
        bar.addWidget(add_btn)

        del_btn = QPushButton("删除", self)
        set_widget_semantic_props(del_btn, role="pill", repolish=False)
        del_btn.clicked.connect(self._remove_selected)
        bar.addWidget(del_btn)
        root.addLayout(bar)

        self._rule_list = QListWidget(self)
        root.addWidget(self._rule_list, 1)

        self._info = QLabel("支持 12 种通道自映射预设 (Fan / Invert / Sine / Mirror / Gradient / Custom 等)", self)
        set_widget_semantic_props(self._info, role="status_label", repolish=False)
        root.addWidget(self._info)

    def refresh(self) -> None:
        self._enable_chk.blockSignals(True)
        self._enable_chk.setChecked(self._vm.self_map_enabled)
        self._enable_chk.blockSignals(False)

        self._rule_list.clear()
        for rule in self._vm.list_selfmap_rules():
            state = "●" if rule.enabled else "○"
            item = QListWidgetItem(f"{state} [{rule.ch_type}] {rule.name} ({rule.preset_id})")
            item.setData(Qt.ItemDataRole.UserRole, rule.id)
            self._rule_list.addItem(item)

    def _add_rule(self) -> None:
        pid = str(self._preset_combo.currentData() or "selfmap_invert")
        ch = self._ch_combo.currentText() or "dimmer"
        self._vm.add_selfmap_rule(pid, ch_type=ch)
        self.refresh()

    def _remove_selected(self) -> None:
        it = self._rule_list.currentItem()
        if it is not None:
            rid = str(it.data(Qt.ItemDataRole.UserRole) or "")
            if rid and self._vm.remove_selfmap_rule(rid):
                self.refresh()
