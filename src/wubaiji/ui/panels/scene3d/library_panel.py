"""Warm-Ivory `Scene3DLibraryPanel` (`三维组件库`) matching `v2_construction.png`.

Populates real physical fountain/lighting device thumbnail cards from `resources/engine3d/`
plus all 11 3D stage auxiliary component cards with category filters, search, compact shelf
toggle, specs/DMX quick-assign drawer, and click/double-click placement to stage.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, override

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.dialogs import FixtureProfileDialog
from wubaiji.ui.theme.icons import load_tabler_icon
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.common_chrome import BadgeLabel, SearchFilterBar

from .cards import (
    build_component_card_icon,
    build_device_card_icon,
    build_device_card_pixmap,
)
from .catalog import AUX_CATEGORIES, SHELF_CATEGORIES, AuxiliaryComponentCard, Scene3DDeviceCard
from .model_file import ModelFilePrompt
from .viewmodel import Scene3DViewModel
from .world_builder import MAX_UNIVERSE


def _configure_card_grid(view: QListWidget, *, compact: bool) -> None:
    icon_side = 56 if compact else 76
    grid = QSize(88, 96) if compact else QSize(104, 122)
    view.setViewMode(QListView.ViewMode.IconMode)
    view.setIconSize(QSize(icon_side, icon_side))
    view.setGridSize(grid)
    view.setResizeMode(QListView.ResizeMode.Adjust)
    view.setMovement(QListView.Movement.Static)
    view.setWordWrap(True)
    view.setUniformItemSizes(True)
    view.setSpacing(6)
    view.setDragEnabled(True)
    view.setSelectionMode(QListWidget.SelectionMode.SingleSelection)


class Scene3DLibraryPanel(QWidget):
    """3D Component & Fixture Profile Library (`scene3d_library`) matching `v2_construction.png`."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_scene3d_library")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._ctx = ctx
        self.stage_placement: Callable[[str], None] | None = None
        self._vm = Scene3DViewModel(ctx)
        self.destroyed.connect(self._vm.close)
        self._shelf_filter: str = "all"
        self._compact_shelf: bool = False
        self._device_cards: dict[str, Scene3DDeviceCard] = {}
        self._comp_cards: dict[str, AuxiliaryComponentCard] = {}

        self._build_ui()
        self._unsub = self._vm.subscribe_hierarchy(self._refresh)
        self._refresh()

    @property
    def view_model(self) -> Scene3DViewModel:
        return self._vm

    @property
    def device_list(self) -> QListWidget:
        return self._device_list

    @property
    def component_list(self) -> QListWidget:
        return self._component_list

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(5)

        root.addLayout(self._build_top_bar())
        root.addLayout(self._build_shelf_pills())

        self._tabs = QTabWidget(self)
        set_widget_semantic_props(self._tabs, role="subtabs", repolish=False)
        self._tabs.addTab(self._build_devices_tab(), "实体喷泉设备")
        self._tabs.addTab(self._build_components_tab(), "配套组件 (11)")
        root.addWidget(self._tabs, 1)

        self._specs_drawer = self._build_specs_drawer()
        self._specs_drawer.hide()
        root.addWidget(self._specs_drawer)

    def _build_top_bar(self) -> QHBoxLayout:
        top = QHBoxLayout()
        top.setSpacing(5)
        self._search = SearchFilterBar("搜索资产…", show_count_badge=True, parent=self)
        self._search.text_changed.connect(lambda _t: self._refresh())
        top.addWidget(self._search, 1)

        self._shelf_btn = QPushButton("货架", self)
        self._shelf_btn.setCheckable(True)
        self._shelf_btn.setToolTip("切换紧凑货架视图")
        set_widget_semantic_props(self._shelf_btn, role="tool", repolish=False)
        self._shelf_btn.toggled.connect(self._on_compact_toggled)
        top.addWidget(self._shelf_btn)

        self._specs_btn = QPushButton("规格", self)
        self._specs_btn.setCheckable(True)
        self._specs_btn.setIcon(load_tabler_icon("adjustments-horizontal", size=13))
        self._specs_btn.setToolTip("展开设备规格与 DMX 快速配接栏")
        set_widget_semantic_props(self._specs_btn, role="tool", repolish=False)
        self._specs_btn.toggled.connect(self._on_specs_toggled)
        top.addWidget(self._specs_btn)

        place_btn = QPushButton("放入场景", self)
        place_btn.setObjectName("scene3dPlaceSelected")
        set_widget_semantic_props(place_btn, role="pill", variant="primary", repolish=False)
        place_btn.clicked.connect(self._on_spawn_selected)
        top.addWidget(place_btn)

        new_btn = QPushButton("新建…", self)
        set_widget_semantic_props(new_btn, role="tool", repolish=False)
        new_btn.clicked.connect(self._on_new_profile)
        top.addWidget(new_btn)
        return top

    def _build_shelf_pills(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(4)
        self._shelf_group = QButtonGroup(self)
        self._shelf_group.setExclusive(True)
        for key, label in SHELF_CATEGORIES:
            btn = QPushButton(label, self)
            btn.setCheckable(True)
            btn.setChecked(key == "all")
            set_widget_semantic_props(btn, role="pill", active=(key == "all"), repolish=False)
            btn.clicked.connect(lambda _c=False, k=key: self._on_shelf_clicked(k))
            self._shelf_group.addButton(btn)
            row.addWidget(btn)
        row.addStretch(1)
        return row

    def _build_devices_tab(self) -> QWidget:
        page = QWidget(self)
        set_widget_semantic_props(page, role="subpage", repolish=False)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)

        self._device_list = QListWidget(page)
        self._device_list.setObjectName("scene3dDeviceLibraryList")
        _configure_card_grid(self._device_list, compact=False)
        self._device_list.currentItemChanged.connect(self._on_device_selected)
        self._device_list.itemDoubleClicked.connect(lambda _it: self._on_spawn_device())
        lay.addWidget(self._device_list, 1)
        return page

    def _build_components_tab(self) -> QWidget:
        page = QWidget(self)
        set_widget_semantic_props(page, role="subpage", repolish=False)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self._aux_cat_combo = QComboBox(page)
        for key, label in AUX_CATEGORIES:
            self._aux_cat_combo.addItem(label, key)
        self._aux_cat_combo.currentIndexChanged.connect(lambda _i: self._refresh_components())
        bar.addWidget(self._aux_cat_combo)
        bar.addStretch(1)
        hint = QLabel("双击卡片放入三维舞台", page)
        set_widget_semantic_props(hint, role="panel-subtitle", repolish=False)
        bar.addWidget(hint)
        lay.addLayout(bar)

        self._component_list = QListWidget(page)
        self._component_list.setObjectName("scene3dComponentLibraryList")
        _configure_card_grid(self._component_list, compact=False)
        self._component_list.currentItemChanged.connect(self._on_component_selected)
        self._component_list.itemDoubleClicked.connect(self._on_spawn_component)
        lay.addWidget(self._component_list, 1)
        self._model_file = ModelFilePrompt(self._vm, page)
        lay.addWidget(self._model_file)
        return page

    def _build_specs_drawer(self) -> QFrame:
        drawer = QFrame(self)
        set_widget_semantic_props(drawer, role="card", repolish=False)
        lay = QHBoxLayout(drawer)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(8)

        self._preview_thumb = QLabel(drawer)
        self._preview_thumb.setFixedSize(64, 64)
        self._preview_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._preview_thumb)

        info_col = QVBoxLayout()
        info_col.setSpacing(2)
        self._spec_title = QLabel("选择一个设备或组件卡片", drawer)
        set_widget_semantic_props(self._spec_title, role="card-title", repolish=False)
        self._spec_desc = QLabel("", drawer)
        self._spec_desc.setWordWrap(True)
        set_widget_semantic_props(self._spec_desc, role="card-subtitle", repolish=False)
        info_col.addWidget(self._spec_title)
        info_col.addWidget(self._spec_desc)
        lay.addLayout(info_col, 1)

        dmx_row = QHBoxLayout()
        dmx_row.setSpacing(4)
        dmx_row.addWidget(QLabel("宇宙", drawer))
        self._uni_spin = QSpinBox(drawer)
        self._uni_spin.setRange(1, MAX_UNIVERSE)
        self._uni_spin.setValue(1)
        dmx_row.addWidget(self._uni_spin)

        dmx_row.addWidget(QLabel("通道", drawer))
        self._ch_spin = QSpinBox(drawer)
        self._ch_spin.setRange(1, 512)
        self._ch_spin.setValue(1)
        dmx_row.addWidget(self._ch_spin)

        suggest_btn = QPushButton("智能建议", drawer)
        set_widget_semantic_props(suggest_btn, role="tool", repolish=False)
        suggest_btn.clicked.connect(self._on_suggest_dmx)
        dmx_row.addWidget(suggest_btn)

        self._status_badge = BadgeLabel("就绪", variant="info", parent=drawer)
        dmx_row.addWidget(self._status_badge)
        lay.addLayout(dmx_row)
        return drawer

    def _on_shelf_clicked(self, key: str) -> None:
        self._shelf_filter = key
        for btn in self._shelf_group.buttons():
            set_widget_semantic_props(btn, active=btn.isChecked())
        if key in ("camera", "projection"):
            self._tabs.setCurrentIndex(1)
        elif key in ("nozzle", "light"):
            self._tabs.setCurrentIndex(0)
        self._refresh()

    def _on_compact_toggled(self, checked: bool) -> None:
        self._compact_shelf = bool(checked)
        set_widget_semantic_props(self._shelf_btn, active=self._compact_shelf)
        _configure_card_grid(self._device_list, compact=self._compact_shelf)
        _configure_card_grid(self._component_list, compact=self._compact_shelf)
        self._refresh(force_icons=True)

    def _on_specs_toggled(self, checked: bool) -> None:
        set_widget_semantic_props(self._specs_btn, active=bool(checked))
        self._specs_drawer.setVisible(bool(checked))

    def _on_suggest_dmx(self) -> None:
        item = self._device_list.currentItem()
        card = self._device_cards.get(str(item.data(Qt.ItemDataRole.UserRole))) if item is not None else None
        if card is not None:
            self._suggest_address(card)

    def _placement_error(self, message: str) -> None:
        self._specs_btn.setChecked(True)
        self._spec_desc.setText(message)
        self._status_badge.setText("未放置")
        self._status_badge.set_variant("warning")

    def _suggest_address(self, card: Scene3DDeviceCard) -> None:
        try:
            uni, ch = self._vm.suggest_next_dmx_address(card.channel_count, self._uni_spin.value())
        except ValueError as exc:
            self._placement_error(str(exc))
            return
        self._spec_desc.setText(card.description)
        self._status_badge.setText(card.status_badge)
        self._status_badge.set_variant("success" if card.status_badge == "实景" else "info")
        self._uni_spin.setValue(uni)
        self._ch_spin.setValue(ch)

    def _on_device_selected(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if current is None:
            return
        card = self._device_cards.get(str(current.data(Qt.ItemDataRole.UserRole)))
        if card is None:
            return
        self._preview_thumb.setPixmap(build_device_card_pixmap(card, size=60))
        self._spec_title.setText(f"{card.name}  ({card.family_label} · {card.channel_count} CH)")
        self._suggest_address(card)

    def _on_component_selected(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if current is None:
            return
        spec = self._comp_cards.get(str(current.data(Qt.ItemDataRole.UserRole)))
        if spec is None:
            return
        self._spec_title.setText(f"{spec.label}  [{spec.category_label}]")
        self._spec_desc.setText(spec.tooltip)
        self._status_badge.setText(spec.badge)
        self._status_badge.set_variant("info")

    def _on_spawn_selected(self) -> None:
        if self._tabs.currentIndex() == 1:
            self._on_spawn_component()
        else:
            self._on_spawn_device()

    def _on_spawn_device(self) -> None:
        item = self._device_list.currentItem()
        if item is None:
            return
        pid = item.data(Qt.ItemDataRole.UserRole)
        if pid:
            if self.stage_placement is not None and not self._specs_btn.isChecked():
                self.stage_placement("fixture:" + str(pid))
                return
            try:
                self._vm.spawn_fixture_from_profile(
                    str(pid),
                    universe=self._uni_spin.value(),
                    start_channel=self._ch_spin.value() if self._specs_btn.isChecked() else None,
                )
            except ValueError as exc:
                self._placement_error(str(exc))

    def _on_spawn_component(self, item: QListWidgetItem | None = None) -> None:
        item = item if item is not None else self._component_list.currentItem()
        if item is None:
            return
        spec = self._comp_cards.get(str(item.data(Qt.ItemDataRole.UserRole)))
        if spec is None:
            return
        if self.stage_placement is not None:
            self.stage_placement(spec.key)
        elif spec.op == "import_prompt":
            self._model_file.choose()
        else:
            try:
                self._vm.spawn_component_card(spec.key)
            except ValueError as exc:
                self._placement_error(str(exc))

    def _on_new_profile(self) -> None:
        dlg = FixtureProfileDialog(parent=self)
        if dlg.exec():
            self._vm.add_fixture_profile(dlg.build_profile())

    def _refresh(self, *, force_icons: bool = False) -> None:
        self._model_file.reset()
        query = self._search.text()
        cards = self._vm.list_device_cards(query, shelf=self._shelf_filter)
        if force_icons or cards != tuple(self._device_cards.values()):
            self._refresh_devices(cards)
        self._refresh_components(force_icons=force_icons)
        total = len(cards) + self._component_list.count()
        self._search.set_count(total, suffix=" 项")

    def _refresh_devices(self, cards: tuple[Scene3DDeviceCard, ...]) -> None:
        icon_side = 56 if self._compact_shelf else 76
        current = self._device_list.currentItem()
        selected = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        self._device_cards = {c.card_id: c for c in cards}
        self._device_list.blockSignals(True)
        self._device_list.clear()
        for card in cards:
            item = QListWidgetItem(build_device_card_icon(card, size=icon_side), card.name, self._device_list)
            item.setData(Qt.ItemDataRole.UserRole, card.card_id)
            item.setToolTip(f"{card.name} ({card.family_label} · {card.channel_count} CH)\n{card.description}")
            if card.card_id == selected:
                self._device_list.setCurrentItem(item)
        if self._device_list.count() > 0 and self._device_list.currentItem() is None:
            self._device_list.setCurrentRow(0)
        self._device_list.blockSignals(False)

    def _refresh_components(self, *, force_icons: bool = False) -> None:
        query = self._search.text()
        cat = str(self._aux_cat_combo.currentData() or "all")
        icon_side = 56 if self._compact_shelf else 76
        comps = self._vm.list_component_cards(query, category=cat, shelf=self._shelf_filter)
        if not force_icons and comps == tuple(self._comp_cards.values()):
            return
        current = self._component_list.currentItem()
        selected = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        self._comp_cards = {c.key: c for c in comps}

        self._component_list.blockSignals(True)
        self._component_list.clear()
        for spec in comps:
            item = QListWidgetItem(build_component_card_icon(spec, size=icon_side), spec.label, self._component_list)
            item.setData(Qt.ItemDataRole.UserRole, spec.key)
            item.setToolTip(f"{spec.label} ({spec.category_label})\n{spec.tooltip}")
            if spec.key == selected:
                self._component_list.setCurrentItem(item)
        self._component_list.blockSignals(False)

    @override
    def closeEvent(self, event: object) -> None:
        self._model_file.reset()
        self._unsub()
        self._vm.close()
        super().closeEvent(event)  # type: ignore[arg-type]


__all__ = ["Scene3DLibraryPanel"]
