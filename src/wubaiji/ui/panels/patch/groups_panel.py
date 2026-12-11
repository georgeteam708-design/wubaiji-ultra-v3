"""Thin PySide6 panel for Fixture Groups and Logical/Composite Device management."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.panels.patch.viewmodel import FixtureGroupViewModel
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props


class FixtureGroupPanel(QWidget):
    """Fixture group & composite/logical device organizer panel."""

    group_selected = Signal(str, tuple)

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = FixtureGroupViewModel(
            session=getattr(ctx, "session", None),
            selection=getattr(ctx, "selection", None),
        )
        self.setObjectName("workspace_fixture_groups")
        self.setWindowTitle("设备组")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._build_ui()
        self._unsub = self._vm.subscribe(self.refresh)
        self.refresh()

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self._unsub()
        self._vm.dispose()
        super().closeEvent(event)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        bar = QHBoxLayout()
        hdr = QLabel("设备组与组合设备", self)
        set_widget_semantic_props(hdr, role="zone-header", repolish=False)
        bar.addWidget(hdr)
        bar.addStretch(1)
        add_btn = QPushButton("+ 新建组", self)
        set_widget_semantic_props(add_btn, role="pill", variant="primary", repolish=False)
        add_btn.clicked.connect(self._create_group)
        bar.addWidget(add_btn)

        rename_btn = QPushButton("重命名", self)
        set_widget_semantic_props(rename_btn, role="pill", repolish=False)
        rename_btn.clicked.connect(self._rename_group)
        bar.addWidget(rename_btn)

        del_btn = QPushButton("删除组", self)
        set_widget_semantic_props(del_btn, role="pill", repolish=False)
        del_btn.clicked.connect(self._delete_group)
        bar.addWidget(del_btn)
        root.addLayout(bar)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self._group_list = QListWidget(splitter)
        self._group_list.currentItemChanged.connect(self._on_group_changed)
        splitter.addWidget(self._group_list)

        right = QWidget(splitter)
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.addWidget(QLabel("成员设备", right))
        self._member_list = QListWidget(right)
        self._member_list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        right_lay.addWidget(self._member_list, 1)

        logical_bar = QHBoxLayout()
        self._logical_kind = QComboBox(right)
        self._logical_kind.addItems(["composite", "package", "unit"])
        logical_bar.addWidget(self._logical_kind)

        mk_logical_btn = QPushButton("封装逻辑设备", right)
        set_widget_semantic_props(mk_logical_btn, role="pill", repolish=False)
        mk_logical_btn.clicked.connect(self._create_logical_device)
        logical_bar.addWidget(mk_logical_btn)
        right_lay.addLayout(logical_bar)

        self._logical_list = QListWidget(right)
        self._logical_list.setMaximumHeight(120)
        right_lay.addWidget(self._logical_list)
        splitter.addWidget(right)
        splitter.setSizes([200, 320])
        root.addWidget(splitter, 1)

    def refresh(self) -> None:
        self._group_list.clear()
        all_item = QListWidgetItem(f"全部设备 ({len(self._vm.list_fixtures())})")
        all_item.setData(Qt.ItemDataRole.UserRole, "")
        self._group_list.addItem(all_item)
        for grp in self._vm.list_groups():
            item = QListWidgetItem(f"{grp.name} ({len(grp.fixture_ids)})")
            item.setData(Qt.ItemDataRole.UserRole, grp.id)
            self._group_list.addItem(item)

        self._logical_list.clear()
        for dev in self._vm.list_logical_devices():
            item = QListWidgetItem(f"[{dev.kind}/{dev.control_mode}] {dev.name} ({len(dev.member_fixture_ids)})")
            item.setData(Qt.ItemDataRole.UserRole, dev.id)
            self._logical_list.addItem(item)
        self._refresh_members()

    def _refresh_members(self) -> None:
        self._member_list.clear()
        gid = self._vm.active_group_id
        fixtures_by_id = {f.id: f for f in self._vm.list_fixtures()}
        if not gid:
            target_ids = tuple(fixtures_by_id.keys())
        else:
            grp = next((g for g in self._vm.list_groups() if g.id == gid), None)
            target_ids = grp.fixture_ids if grp is not None else ()
        for fid in target_ids:
            fx = fixtures_by_id.get(fid)
            label = f"{fx.name} (U{fx.universe}.CH{fx.start_channel})" if fx is not None else fid
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, fid)
            self._member_list.addItem(it)

    def _on_group_changed(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if current is None:
            return
        gid = str(current.data(Qt.ItemDataRole.UserRole) or "")
        fids = self._vm.select_group(gid)
        self._refresh_members()
        self.group_selected.emit(gid, fids)

    def _create_group(self) -> None:
        name, ok = QInputDialog.getText(self, "新建设备组", "组名称:")
        if not ok or not name.strip():
            return
        selected = [
            str(it.data(Qt.ItemDataRole.UserRole))
            for it in self._member_list.selectedItems()
            if it.data(Qt.ItemDataRole.UserRole)
        ]
        self._vm.create_group(name, selected)
        self.refresh()

    def _rename_group(self) -> None:
        gid = self._vm.active_group_id
        if not gid:
            return
        name, ok = QInputDialog.getText(self, "重命名设备组", "新名称:")
        if ok and name.strip() and self._vm.rename_group(gid, name):
            self.refresh()

    def _delete_group(self) -> None:
        gid = self._vm.active_group_id
        if gid and self._vm.delete_group(gid):
            self.refresh()

    def _create_logical_device(self) -> None:
        selected = [
            str(it.data(Qt.ItemDataRole.UserRole))
            for it in self._member_list.selectedItems()
            if it.data(Qt.ItemDataRole.UserRole)
        ]
        if not selected:
            return
        name, ok = QInputDialog.getText(self, "封装逻辑设备", "逻辑设备名称:")
        if ok and name.strip():
            self._vm.create_logical_device(name, selected, kind=self._logical_kind.currentText())
            self.refresh()
