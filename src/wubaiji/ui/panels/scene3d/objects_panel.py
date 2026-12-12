"""Warm-Ivory `Scene3DObjectsPanel` (`三维对象`) matching `v2_construction.png`.

Always populates default scene hierarchy (`场景 / 画质`, `天气与大气`, `默认水面`,
`主摄像机`) plus all patched fixtures, auxiliary components, groups, splines, and visual tracks.
"""

from __future__ import annotations

from typing import Any, override

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.icons import load_tabler_icon
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.common_chrome import SearchFilterBar

from .model_file import ModelFilePrompt
from .viewmodel import OBJECT_FILTER_CATEGORIES, Scene3DViewModel


class Scene3DObjectsPanel(QWidget):
    """3D Scene hierarchy panel (`scene3d_objects`) synced live with `ctx.selection`."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_scene3d_objects")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._vm = Scene3DViewModel(ctx)
        self.destroyed.connect(self._vm.close)
        self._syncing = False

        self._build_ui()
        self._unsub = self._vm.subscribe(self._refresh)
        self._refresh()

    @property
    def view_model(self) -> Scene3DViewModel:
        return self._vm

    @property
    def tree(self) -> QTreeWidget:
        return self._tree

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(5)

        top = QHBoxLayout()
        top.setSpacing(5)
        self._search = SearchFilterBar("搜索对象…", parent=self)
        self._search.text_changed.connect(lambda _t: self._refresh())
        top.addWidget(self._search, 1)

        self._cat_combo = QComboBox(self)
        for key, label in OBJECT_FILTER_CATEGORIES:
            self._cat_combo.addItem(label, key)
        self._cat_combo.currentIndexChanged.connect(lambda _i: self._refresh())
        top.addWidget(self._cat_combo)
        root.addLayout(top)

        actions = QHBoxLayout()
        actions.setSpacing(4)
        for text, icon_name, tip, slot in (
            ("显隐", "eye", "切换所选对象显隐", self._on_toggle_vis),
            ("锁定", "lock", "切换所选对象锁定状态", self._on_toggle_lock),
            ("删除", "trash", "删除所选舞台设备", self._on_delete),
        ):
            btn = QPushButton(text, self)
            btn.setIcon(load_tabler_icon(icon_name, size=13))
            btn.setToolTip(tip)
            set_widget_semantic_props(btn, role="tool", repolish=False)
            btn.clicked.connect(slot)
            actions.addWidget(btn)
        actions.addStretch(1)
        self._summary = QLabel("4 个场景对象", self)
        set_widget_semantic_props(self._summary, role="panel-subtitle", repolish=False)
        actions.addWidget(self._summary)
        root.addLayout(actions)

        self._tree = QTreeWidget(self)
        self._tree.setObjectName("scene3dObjectsTree")
        self._tree.setColumnCount(4)
        self._tree.setHeaderLabels(["对象", "类型", "显隐", "锁定"])
        self._tree.setRootIsDecorated(False)
        self._tree.setAlternatingRowColors(True)
        self._tree.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        header = self._tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self._tree.setColumnWidth(2, 44)
        self._tree.setColumnWidth(3, 44)
        self._tree.itemSelectionChanged.connect(self._on_selection_changed)
        self._tree.itemClicked.connect(self._on_item_clicked)
        root.addWidget(self._tree, 1)
        self._relink = QPushButton("重新链接模型…", self)
        self._relink.setObjectName("scene3dRelinkModel")
        self._relink.setToolTip("更换本地模型文件，保留对象名称、位置和变换")
        self._relink.clicked.connect(self._on_relink)
        set_widget_semantic_props(self._relink, role="tool", repolish=False)
        root.addWidget(self._relink)
        self._model_file = ModelFilePrompt(self._vm, self)
        root.addWidget(self._model_file)

    def _on_relink(self) -> None:
        selected = self._tree.selectedItems()
        if len(selected) == 1 and selected[0].data(0, Qt.ItemDataRole.UserRole + 2):
            self._model_file.choose(replace_id=str(selected[0].data(0, Qt.ItemDataRole.UserRole)))

    def _on_selection_changed(self) -> None:
        if self._syncing:
            return
        selected = self._tree.selectedItems()
        self._relink.setVisible(len(selected) == 1 and bool(selected[0].data(0, Qt.ItemDataRole.UserRole + 2)))
        fixture_ids: list[str] = []
        active_id = ""
        for item in selected:
            kind = item.data(0, Qt.ItemDataRole.UserRole + 1)
            item_id = str(item.data(0, Qt.ItemDataRole.UserRole) or "")
            if not active_id and item_id:
                active_id = item_id
            if kind == "fixture" and item_id:
                fixture_ids.append(item_id)
        if fixture_ids:
            self._vm.select_fixtures(fixture_ids)
        elif active_id:
            self._vm.set_active_item(active_id)

    def _on_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        item_id = str(item.data(0, Qt.ItemDataRole.UserRole) or "")
        if not item_id:
            return
        if column == 2:
            self._vm.toggle_visibility(item_id)
        elif column == 3:
            self._vm.toggle_lock(item_id)

    def _on_toggle_vis(self) -> None:
        for item in self._tree.selectedItems():
            item_id = str(item.data(0, Qt.ItemDataRole.UserRole) or "")
            if item_id:
                self._vm.toggle_visibility(item_id)

    def _on_toggle_lock(self) -> None:
        for item in self._tree.selectedItems():
            item_id = str(item.data(0, Qt.ItemDataRole.UserRole) or "")
            if item_id:
                self._vm.toggle_lock(item_id)

    def _on_delete(self) -> None:
        self._vm.delete_selected_fixtures()

    def _refresh(self) -> None:
        self._model_file.reset()
        self._syncing = True
        try:
            cat = str(self._cat_combo.currentData() or "all")
            rows = self._vm.list_hierarchy_rows(self._search.text(), category=cat)
            self._tree.clear()
            eye_on = load_tabler_icon("eye", size=14)
            eye_off = load_tabler_icon("eye-off", size=14)
            lock_on = load_tabler_icon("lock", size=14)
            lock_off = load_tabler_icon("lock-open", size=14)

            for row in rows:
                node = QTreeWidgetItem(self._tree, [row.label, row.type_label or row.kind, "", ""])
                node.setIcon(0, load_tabler_icon(row.icon_name, size=14))
                node.setIcon(2, eye_on if row.visible else eye_off)
                node.setIcon(3, lock_on if row.locked else lock_off)
                node.setToolTip(0, f"{row.label}\n{row.detail}")
                node.setData(0, Qt.ItemDataRole.UserRole, row.item_id)
                node.setData(0, Qt.ItemDataRole.UserRole + 1, row.kind)
                node.setData(0, Qt.ItemDataRole.UserRole + 2, row.is_model)
                if row.selected:
                    node.setSelected(True)
            self._relink.setVisible(any(row.selected and row.is_model for row in rows))
            self._summary.setText(f"共 {len(rows)} 个三维对象")
        finally:
            self._syncing = False

    @override
    def closeEvent(self, event: object) -> None:
        self._model_file.reset()
        self._unsub()
        self._vm.close()
        super().closeEvent(event)  # type: ignore[arg-type]


__all__ = ["Scene3DObjectsPanel"]
