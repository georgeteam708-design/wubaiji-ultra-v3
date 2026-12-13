"""Warm-Ivory `Scene3DObjectsPanel` (`三维对象`) matching `v2_construction.png`.

Always populates default scene hierarchy (`场景 / 画质`, `天气与大气`, `默认水面`,
`主摄像机`) plus all patched fixtures, auxiliary components, groups, splines, and visual tracks.
"""

from __future__ import annotations

from typing import Any, override

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QSignalBlocker, Qt, Signal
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
from .viewmodel import OBJECT_FILTER_CATEGORIES, Scene3DObjectRow, Scene3DViewModel

_ID = Qt.ItemDataRole.UserRole
_KIND = _ID + 1
_MODEL = _ID + 2
_LOCKED = _ID + 3


def _key(kind: str, item_id: str) -> tuple[str, str]:
    return (kind if kind in ("fixture", "asset") else "other", item_id)


class Scene3DObjectsPanel(QWidget):
    """3D Scene hierarchy panel (`scene3d_objects`) synced live with `ctx.selection`."""

    _normalize_selection = Signal()

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_scene3d_objects")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._vm = Scene3DViewModel(ctx)
        self.destroyed.connect(self._vm.close)
        self._publishing = False
        self._rows: tuple[Scene3DObjectRow, ...] = ()
        self._index: dict[tuple[str, str], int] = {}
        self._eyes = (load_tabler_icon("eye-off", size=14), load_tabler_icon("eye", size=14))
        self._locks = (load_tabler_icon("lock-open", size=14), load_tabler_icon("lock", size=14))

        self._build_ui()
        self._normalize_selection.connect(self._sync_selection, Qt.ConnectionType.QueuedConnection)
        self._unsub = self._vm.subscribe_hierarchy(self._refresh)
        self._unsub_selection = self._vm.subscribe_selection(self._sync_selection)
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
        self._delete = QPushButton("删除", self)
        self._delete.setObjectName("scene3dDeleteFixtures")
        for btn, icon_name, tip, slot in (
            (QPushButton("显隐", self), "eye", "切换所选对象显隐", self._on_toggle_vis),
            (QPushButton("锁定", self), "lock", "切换所选对象锁定状态", self._on_toggle_lock),
            (self._delete, "trash", "删除所选舞台设备", self._on_delete),
        ):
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
        self._tree.setUniformRowHeights(True)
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
        if self._single_model(selected) and not selected[0].data(0, _LOCKED):
            self._model_file.choose(replace_id=str(selected[0].data(0, _ID)))

    def _single_model(self, selected: list[QTreeWidgetItem]) -> bool:
        return (
            len(selected) == 1
            and bool(selected[0].data(0, _MODEL))
            and self._vm.selected_asset_ids() == (selected[0].data(0, _ID),)
        )

    def _can_delete(self, selected: list[QTreeWidgetItem]) -> bool:
        # A search can hide some of the globally selected fixtures.
        ids = self._vm.selected_fixture_ids()
        return (
            bool(ids)
            and not self._vm.selected_asset_ids()
            and len(ids) == len(selected)
            and all(node.data(0, _KIND) == "fixture" and not node.data(0, _LOCKED) for node in selected)
            and set(ids) == {node.data(0, _ID) for node in selected}
        )

    def _actions(self, selected: list[QTreeWidgetItem]) -> None:
        single_model = self._single_model(selected)
        self._relink.setVisible(single_model)
        self._relink.setEnabled(single_model and not selected[0].data(0, _LOCKED))
        self._delete.setEnabled(self._can_delete(selected))

    def _on_selection_changed(self) -> None:
        selected = self._tree.selectedItems()
        keys = [_key(node.data(0, _KIND), node.data(0, _ID)) for node in selected]
        # Non-fixture targets take precedence in a mixed range. Never carry an
        # old device selection into an edit of a model, light or environment.
        kind = next((kind for kind, _ in reversed(keys) if kind != "fixture"), "fixture")
        ids = [key for group, key in keys if group == kind]
        self._publishing = True
        try:
            if not ids or kind == "asset":
                self._vm.select_assets(ids)
            elif kind == "fixture":
                self._vm.select_fixtures(ids)
            else:
                self._vm.set_active_item(ids[0])
        finally:
            self._publishing = False
        self._actions(selected)
        if len(ids) != len(selected) or (kind == "other" and len(ids) > 1):
            # Let Qt finish dispatching the current selection before narrowing it.
            self._normalize_selection.emit()

    def _sync_selection(self) -> None:
        if self._publishing:
            return
        assets = self._vm.selected_asset_ids()
        fixtures = self._vm.selected_fixture_ids()
        kind = "asset" if assets else "fixture" if fixtures else "other"
        ids = assets or fixtures or (self._vm.active_item_id,)
        indices = sorted(self._index[(kind, key)] for key in ids if (kind, key) in self._index)
        # Submit contiguous rows in a single selection update, even for Select All.
        selection = QItemSelection()
        model = self._tree.model()
        start = 0
        for i, row in enumerate(indices):
            if i == 0 or row != indices[i - 1] + 1:
                start = row
            if i + 1 == len(indices) or indices[i + 1] != row + 1:
                selection.select(model.index(start, 0), model.index(row, self._tree.columnCount() - 1))
        with QSignalBlocker(self._tree):
            self._tree.selectionModel().select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self._actions(self._tree.selectedItems())

    def _on_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        item_id = str(item.data(0, _ID) or "")
        if not item_id:
            return
        if column == 2:
            self._vm.toggle_visibility(item_id)
        elif column == 3:
            self._vm.toggle_lock(item_id)

    def _on_toggle_vis(self) -> None:
        self._toggle_selected(lock=False)

    def _on_toggle_lock(self) -> None:
        self._toggle_selected(lock=True)

    def _toggle_selected(self, *, lock: bool) -> None:
        ids = tuple(node.data(0, _ID) for node in self._tree.selectedItems())
        self._vm.toggle_items(ids, lock=lock)

    def _on_delete(self) -> None:
        if self._can_delete(self._tree.selectedItems()):
            self._vm.delete_selected_fixtures()

    def _populate(self, node: QTreeWidgetItem, row: Scene3DObjectRow) -> None:
        node.setText(0, row.label)
        node.setText(1, row.type_label or row.kind)
        node.setIcon(0, load_tabler_icon(row.icon_name, size=14))
        node.setIcon(2, self._eyes[row.visible])
        node.setIcon(3, self._locks[row.locked])
        node.setToolTip(0, f"{row.label}\n{row.detail}")
        node.setData(0, _ID, row.item_id)
        node.setData(0, _KIND, row.kind)
        node.setData(0, _MODEL, row.is_model)
        node.setData(0, _LOCKED, row.locked)

    def _refresh(self) -> None:
        self._model_file.reset()
        cat = str(self._cat_combo.currentData() or "all")
        rows = self._vm.list_hierarchy_rows(self._search.text(), category=cat)
        index = {_key(row.kind, row.item_id): i for i, row in enumerate(rows)}
        with QSignalBlocker(self._tree):
            if index == self._index and len(rows) == len(self._rows):
                # A lock/visibility click must not destroy its own QTreeWidgetItem.
                for i, row in enumerate(rows):
                    if row != self._rows[i]:
                        node = self._tree.topLevelItem(i)
                        if node is not None:
                            self._populate(node, row)
            else:
                scroll = self._tree.verticalScrollBar()
                previous = scroll.value()
                self._tree.clear()
                nodes = [QTreeWidgetItem() for _ in rows]
                for node, row in zip(nodes, rows, strict=True):
                    self._populate(node, row)
                self._tree.addTopLevelItems(nodes)
                if previous:
                    self._tree.doItemsLayout()
                    scroll.setValue(previous)
                self._index = index
                self._summary.setText(f"共 {len(rows)} 个三维对象")
        self._rows = rows
        self._sync_selection()

    @override
    def closeEvent(self, event: object) -> None:
        self._model_file.reset()
        self._unsub()
        self._unsub_selection()
        self._vm.close()
        super().closeEvent(event)  # type: ignore[arg-type]


__all__ = ["Scene3DObjectsPanel"]
