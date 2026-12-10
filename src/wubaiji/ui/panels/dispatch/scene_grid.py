"""Warm-Ivory numbered scene slot deck (1..15+ slots) with flash/latch/solo and drag-to-timeline."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, override

from PySide6.QtCore import QMimeData, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QContextMenuEvent,
    QDrag,
    QEnterEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.painting import qcolor, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets import BadgeLabel

from .viewmodel import TRIGGER_MODES, DispatchSceneItem

SCENE_MIME_TYPE: str = "application/x-wubaiji-scene"
_MIN_VISIBLE_SLOTS: int = 15
_PAGE_CAPACITY: int = 35
_GRID_COLS: int = 5


class _NumberedSceneSlotTile(QWidget):
    """Warm-Ivory Rhine Lab glass slot card (`1..15+`) supporting empty-slot create, flash/latch, and drag."""

    pressed = Signal(str)
    released = Signal(str)
    empty_clicked = Signal(int)
    delete_requested = Signal(str)

    def __init__(
        self,
        slot_number: int,
        item: DispatchSceneItem | None,
        drag_payload_fn: Callable[[str], dict[str, Any] | None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._slot_number = slot_number
        self._item = item
        self._drag_payload_fn = drag_payload_fn
        self._drag_start: QPoint | None = None
        self._hovered = False
        self.setMinimumSize(58, 58)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if item is not None:
            tip = (
                f"#{slot_number} {item.name} ({item.trigger_mode.upper()} · {item.solo_group})"
                "\n左键触发 / 拖拽至时间线 / 右键菜单"
            )
            self.setToolTip(tip)
        else:
            self.setToolTip(f"空槽位 #{slot_number} — 点击在此创建场景")

    @override
    def enterEvent(self, event: QEnterEvent) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    @override
    def leaveEvent(self, event: object) -> None:
        self._hovered = False
        self.update()

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._item is not None:
                self._drag_start = event.pos()
                self.pressed.emit(self._item.scene_id)
            else:
                self.empty_clicked.emit(self._slot_number)
            event.accept()
            return
        super().mousePressEvent(event)

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if (
            self._item is not None
            and self._drag_start is not None
            and (event.buttons() & Qt.MouseButton.LeftButton)
            and (event.pos() - self._drag_start).manhattanLength() >= 12
        ):
            payload = self._drag_payload_fn(self._item.scene_id)
            if payload is not None:
                drag = QDrag(self)
                mime = QMimeData()
                mime.setData(SCENE_MIME_TYPE, json.dumps(payload, ensure_ascii=False).encode("utf-8"))
                mime.setText(str(payload.get("name") or self._item.scene_id))
                drag.setMimeData(mime)
                drag.exec(Qt.DropAction.CopyAction)
                self._drag_start = None
                return
        super().mouseMoveEvent(event)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._item is not None and event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = None
            self.released.emit(self._item.scene_id)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    @override
    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        if self._item is None:
            return
        menu = QMenu(self)
        del_act = menu.addAction(f"删除场景「{self._item.name}」")
        chosen = menu.exec(event.globalPos())
        if chosen == del_act:
            self.delete_requested.emit(self._item.scene_id)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        _ = event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(1.0, 1.0, max(4.0, self.width() - 2.0), max(4.0, self.height() - 2.0))
        item = self._item
        is_active = bool(item is not None and item.active)

        grad = QLinearGradient(r.left(), r.top(), r.left(), r.bottom())
        if is_active:
            grad.setColorAt(0.0, qcolor("selected_soft"))
            grad.setColorAt(1.0, qcolor("selected_strong"))
        elif self._hovered:
            grad.setColorAt(0.0, qcolor("surface_elevated"))
            grad.setColorAt(1.0, qcolor("surface_hover"))
        else:
            grad.setColorAt(0.0, qcolor("surface_elevated"))
            grad.setColorAt(1.0, qcolor("panel"))

        border_key = "brand_orange" if is_active else ("border_hover" if self._hovered else "glass_card_border")
        p.setBrush(grad)
        p.setPen(QPen(qcolor(border_key), 1.5 if is_active else 1.0))
        p.drawRoundedRect(r, 7.0, 7.0)

        # Top glass rim
        p.setPen(QPen(qcolor("rim_top", 180), 1.0))
        p.drawLine(QPointF(r.left() + 6.0, r.top() + 1.0), QPointF(r.right() - 6.0, r.top() + 1.0))

        # Slot index in top-left (always visible on fresh project 1..15+)
        p.setFont(ui_font(8.0, bold=is_active))
        p.setPen(qcolor("brand_orange_ink" if is_active else "disabled"))
        p.drawText(
            r.adjusted(6.0, 4.0, -6.0, -4.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            str(self._slot_number),
        )

        if item is None:
            if self._hovered:
                p.setFont(ui_font(12.0, bold=False))
                p.setPen(qcolor("muted", 160))
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, "+")
            p.end()
            return

        # Left color accent bar
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qcolor(item.color))
        p.drawRoundedRect(QRectF(r.left() + 3.0, r.top() + 18.0, 3.0, max(8.0, r.height() - 24.0)), 1.5, 1.5)

        # Trigger mode badge in top-right
        p.setFont(ui_font(7.5, bold=True))
        p.setPen(qcolor("brand_orange_ink" if is_active else "muted"))
        p.drawText(
            r.adjusted(6.0, 4.0, -6.0, -4.0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
            "ON" if is_active else item.trigger_mode.upper(),
        )

        # Scene name
        p.setFont(ui_font(9.0, bold=True))
        p.setPen(qcolor("ink"))
        name_rect = r.adjusted(10.0, 20.0, -6.0, -6.0)
        elided = p.fontMetrics().elidedText(item.name, Qt.TextElideMode.ElideRight, max(16, int(name_rect.width())))
        p.drawText(name_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)
        p.end()


class SceneGridWidget(QWidget):
    """Warm-Ivory Dispatch SceneVault deck (`1..15` numbered glass slots, group strip, page switch)."""

    add_scene_requested = Signal(str, str)  # name, trigger_mode
    scene_pressed = Signal(str)
    scene_released = Signal(str)
    scene_deleted = Signal(str)
    release_all_requested = Signal()

    def __init__(
        self,
        drag_payload_fn: Callable[[str], dict[str, Any] | None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._drag_payload_fn = drag_payload_fn
        self._all_scenes: tuple[DispatchSceneItem, ...] = ()
        self._active_group: str = "全部"
        self._page_index: int = 0
        self._grid_cols: int = 3
        self._group_btns: dict[str, QPushButton] = {}
        set_widget_semantic_props(self, role="scene-grid", repolish=False)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # Header row: 场景存储 count + page switcher
        head = QHBoxLayout()
        head.setSpacing(6)
        self._store_title = QLabel("场景存储 0/15 条", self)
        set_widget_semantic_props(self._store_title, role="zone-header", repolish=False)
        head.addWidget(self._store_title)

        self._prev_page_btn = QPushButton("◀", self)
        set_widget_semantic_props(self._prev_page_btn, role="pill", repolish=False)
        self._prev_page_btn.setFixedWidth(26)
        self._prev_page_btn.clicked.connect(lambda: self._set_page(self._page_index - 1))
        head.addWidget(self._prev_page_btn)

        self._page_badge = BadgeLabel("1", parent=self)
        head.addWidget(self._page_badge)

        self._next_page_btn = QPushButton("▶", self)
        set_widget_semantic_props(self._next_page_btn, role="pill", repolish=False)
        self._next_page_btn.setFixedWidth(26)
        self._next_page_btn.clicked.connect(lambda: self._set_page(self._page_index + 1))
        head.addWidget(self._next_page_btn)
        head.addStretch(1)
        root.addLayout(head)

        # Category / solo-group pill strip
        self._group_strip = QHBoxLayout()
        self._group_strip.setSpacing(4)
        root.addLayout(self._group_strip)

        # Quick add / trigger mode bar: 2 compact rows so inputs & buttons never crush
        bar_col = QVBoxLayout()
        bar_col.setSpacing(4)

        bar_inputs = QHBoxLayout()
        bar_inputs.setSpacing(4)
        self._name_edit = QLineEdit(self)
        self._name_edit.setPlaceholderText("新建场景名...")
        self._name_edit.setMinimumWidth(80)
        bar_inputs.addWidget(self._name_edit, 1)

        self._mode_combo = QComboBox(self)
        self._mode_combo.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        for m in TRIGGER_MODES:
            self._mode_combo.addItem(m.upper(), m)
        bar_inputs.addWidget(self._mode_combo)
        bar_col.addLayout(bar_inputs)

        bar_actions = QHBoxLayout()
        bar_actions.setSpacing(4)
        add_btn = QPushButton("新建场景", self)
        add_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        set_widget_semantic_props(add_btn, role="pill", variant="primary", repolish=False)
        add_btn.clicked.connect(self._on_add)
        bar_actions.addWidget(add_btn)

        rel_btn = QPushButton("全部释放", self)
        rel_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        set_widget_semantic_props(rel_btn, role="pill", variant="danger", repolish=False)
        rel_btn.clicked.connect(self.release_all_requested.emit)
        bar_actions.addWidget(rel_btn)
        bar_actions.addStretch(1)
        bar_col.addLayout(bar_actions)
        root.addLayout(bar_col)

        # Warm-Ivory numbered slot deck (1..15+ visible even on fresh project)
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._grid_host = QWidget(self._scroll)
        set_widget_semantic_props(self._grid_host, role="panel", repolish=False)
        self._grid = QGridLayout(self._grid_host)
        self._grid.setContentsMargins(4, 4, 4, 4)
        self._grid.setSpacing(6)
        self._scroll.setWidget(self._grid_host)
        root.addWidget(self._scroll, 1)

        # Bottom v2 blend-pad strip
        footer = QHBoxLayout()
        footer.setSpacing(6)
        blend_badge = BadgeLabel("4角场景混合板", parent=self)
        footer.addWidget(blend_badge)
        footer.addStretch(1)
        capture_btn = QPushButton("捕获为新场景", self)
        capture_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        set_widget_semantic_props(capture_btn, role="pill", repolish=False)
        capture_btn.clicked.connect(self._on_add)
        footer.addWidget(capture_btn)
        root.addLayout(footer)

    def _on_add(self) -> None:
        name = self._name_edit.text().strip()
        mode = str(self._mode_combo.currentData() or "latch")
        self.add_scene_requested.emit(name, mode)
        self._name_edit.clear()

    def _on_empty_slot_clicked(self, slot_num: int) -> None:
        mode = str(self._mode_combo.currentData() or "latch")
        name = self._name_edit.text().strip() or f"场景 {slot_num}"
        self.add_scene_requested.emit(name, mode)
        self._name_edit.clear()

    def _set_page(self, page: int) -> None:
        self._page_index = max(0, page)
        self._rebuild_grid()

    def _set_group_filter(self, group: str) -> None:
        self._active_group = group
        self._page_index = 0
        self._rebuild_grid()

    def set_scenes(self, scenes: tuple[DispatchSceneItem, ...]) -> None:
        self._all_scenes = scenes
        self._rebuild_group_strip()
        self._rebuild_grid()

    def _rebuild_group_strip(self) -> None:
        while self._group_strip.count():
            item = self._group_strip.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.deleteLater()
        self._group_btns.clear()

        groups = ["全部"]
        for s in self._all_scenes:
            if s.solo_group and s.solo_group not in groups:
                groups.append(s.solo_group)
        if self._active_group not in groups:
            self._active_group = "全部"

        for grp in groups:
            btn = QPushButton(grp, self)
            btn.setCheckable(True)
            btn.setChecked(grp == self._active_group)
            set_widget_semantic_props(btn, role="pill", active=(grp == self._active_group), repolish=False)
            btn.clicked.connect(lambda _=False, g=grp: self._set_group_filter(g))
            self._group_btns[grp] = btn
            self._group_strip.addWidget(btn)
        self._group_strip.addStretch(1)

    def _target_columns(self) -> int:
        vp = self._scroll.viewport()
        w = vp.width() if vp is not None and vp.width() > 0 else self.width()
        if w < 420:
            return 3
        if w < 540:
            return 4
        return _GRID_COLS

    @override
    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        cols = self._target_columns()
        if cols != self._grid_cols:
            self._grid_cols = cols
            self._rebuild_grid()

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        cols = self._target_columns()
        if cols != self._grid_cols:
            self._grid_cols = cols
            self._rebuild_grid()

    def _rebuild_grid(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.deleteLater()

        cols = max(1, self._grid_cols)
        filtered = tuple(
            s for s in self._all_scenes if self._active_group == "全部" or s.solo_group == self._active_group
        )
        total_slots = max(_MIN_VISIBLE_SLOTS, ((len(filtered) + cols - 1) // cols) * cols)
        max_page = max(0, (total_slots - 1) // _PAGE_CAPACITY)
        self._page_index = min(self._page_index, max_page)
        start = self._page_index * _PAGE_CAPACITY
        page_count = max(_MIN_VISIBLE_SLOTS, min(_PAGE_CAPACITY, total_slots - start))

        active_count = sum(1 for s in filtered if s.active)
        self._store_title.setText(f"场景存储 {active_count}/{len(filtered)} 条")
        self._page_badge.setText(str(self._page_index + 1))
        self._prev_page_btn.setEnabled(self._page_index > 0)
        self._next_page_btn.setEnabled(self._page_index < max_page)

        for local_idx in range(page_count):
            global_idx = start + local_idx
            scene = filtered[global_idx] if global_idx < len(filtered) else None
            tile = _NumberedSceneSlotTile(global_idx + 1, scene, self._drag_payload_fn, self._grid_host)
            tile.pressed.connect(self.scene_pressed.emit)
            tile.released.connect(self.scene_released.emit)
            tile.empty_clicked.connect(self._on_empty_slot_clicked)
            tile.delete_requested.connect(self.scene_deleted.emit)
            self._grid.addWidget(tile, local_idx // cols, local_idx % cols)
        self._grid.setRowStretch((page_count + cols - 1) // cols, 1)
