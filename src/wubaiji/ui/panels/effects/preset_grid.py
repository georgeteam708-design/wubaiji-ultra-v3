"""Virtualized QListView + QPainter Living Atlas delegate for browsing 1,060+ EffectPresets."""

from __future__ import annotations

import hashlib
from typing import Any, override

from PySide6.QtCore import (
    QAbstractListModel,
    QItemSelectionModel,
    QModelIndex,
    QPersistentModelIndex,
    QRectF,
    QSignalBlocker,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import QLinearGradient, QPainter, QPen, QResizeEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QListView,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.effects import EffectPresetMeta
from wubaiji.ui.theme.painting import chamfer_path, qcolor, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets import EmptyStateBanner, SearchFilterBar

from .preset_card import PresetCard
from .viewmodel import FAVORITES_CATEGORY

_EMPTY_INDEX = QModelIndex()
_CARD_HEIGHT = 88
_MIN_COLUMN_WIDTH = 186
_WAVE_BAR_COUNT = 12
_WAVE_COLOR_PAIRS: tuple[tuple[str, str], ...] = (
    ("score_fire_a", "score_fire_b"),
    ("score_wave_a", "score_wave_b"),
    ("score_aurora_a", "score_aurora_b"),
    ("score_chase_a", "warm_amber"),
)


class _PresetListModel(QAbstractListModel):
    """Virtual model holding `EffectPresetMeta` items for 120Hz scrolling across 1,060+ presets."""

    ROLE_META = Qt.ItemDataRole.UserRole + 1
    ROLE_FAV = Qt.ItemDataRole.UserRole + 2

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: tuple[EffectPresetMeta, ...] = ()
        self._rows: dict[str, int] = {}
        self._favorites: set[str] = set()

    def set_data(self, items: tuple[EffectPresetMeta, ...], favorites: set[str]) -> None:
        if items == self._items:
            changed = self._favorites ^ favorites
            if changed:
                self._favorites = set(favorites)
                for preset_id in changed:
                    index = self.index_for(preset_id)
                    if index.isValid():
                        self.dataChanged.emit(index, index, [self.ROLE_FAV])
            return
        self.beginResetModel()
        self._items = items
        self._rows = {meta.preset_id: row for row, meta in enumerate(items)}
        self._favorites = set(favorites)
        self.endResetModel()

    def index_for(self, preset_id: str) -> QModelIndex:
        row = self._rows.get(preset_id)
        return self.index(row, 0) if row is not None else _EMPTY_INDEX

    @override
    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = _EMPTY_INDEX) -> int:
        if parent.isValid():
            return 0
        return len(self._items)

    @override
    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None
        meta = self._items[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return meta.name
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{meta.name}\n{meta.description or meta.category}"
        if role == self.ROLE_META:
            return meta
        if role == self.ROLE_FAV:
            return meta.preset_id in self._favorites
        return None


class _PresetView(QListView):
    """Fit whole columns while preserving an on-screen selection across dock resizes."""

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        index = self.currentIndex()
        previous = event.oldSize()
        visible = False
        if index.isValid() and previous.isValid() and self.selectionModel().isSelected(index):
            old_rect = self.visualRect(index)
            visible = old_rect.bottom() >= 0 and old_rect.top() < previous.height()
        super().resizeEvent(event)
        # The viewport excludes visible scrollbars. Leave a small gutter as Qt
        # can wrap the last icon when its grid cell lands exactly on the edge.
        width = max(1, self.viewport().width() - 6)
        columns = max(1, width // _MIN_COLUMN_WIDTH)
        cell = QSize(width // columns, _CARD_HEIGHT + 4)
        if self.gridSize() != cell:
            self.setGridSize(cell)
        if visible and not self.viewport().rect().contains(self.visualRect(index)):
            self.scrollTo(index, QListView.ScrollHint.EnsureVisible)


class _PresetCardDelegate(QStyledItemDelegate):
    """QPainter Warm-Ivory Living Atlas card delegate for `PresetListModel`."""

    @override
    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex) -> QSize:
        view = option.widget
        width = view.gridSize().width() if isinstance(view, QListView) else -1
        return QSize(width - 4 if width > 4 else 228, _CARD_HEIGHT)

    @override
    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        meta: EffectPresetMeta | None = index.data(_PresetListModel.ROLE_META)
        if meta is None:
            return
        is_fav = bool(index.data(_PresetListModel.ROLE_FAV))
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        r = QRectF(option.rect).adjusted(3.0, 3.0, -3.0, -3.0)
        path = chamfer_path(r, 7.0)

        bg_key = "selected_soft" if selected else ("surface_hover" if hovered else "surface")
        border_key = "brand_orange" if selected else ("border_hover" if hovered else "border")
        painter.fillPath(path, qcolor(bg_key))

        # Left accent rail
        painter.save()
        painter.setClipPath(path)
        painter.fillRect(
            QRectF(r.left(), r.top(), 3.0, r.height()),
            qcolor("brand_orange" if selected else "rhine_teal"),
        )
        painter.restore()

        painter.setPen(QPen(qcolor(border_key), 1.4 if selected else 1.0))
        painter.drawPath(path)

        # Left icon well
        well = QRectF(r.left() + 10.0, r.top() + 12.0, 34.0, 34.0)
        painter.setPen(QPen(qcolor("hairline"), 1.0))
        painter.setBrush(qcolor("panel"))
        painter.drawRoundedRect(well, 7.0, 7.0)
        painter.setFont(ui_font(8.5, bold=True))
        painter.setPen(qcolor("brand_orange_ink" if selected else "rhine_code"))
        glyph = (meta.channels[0][:3] if meta.channels else "FX").upper()
        painter.drawText(well, Qt.AlignmentFlag.AlignCenter, glyph)

        # On narrow cards keep the title legible by stacking the number below the channel.
        compact = r.width() < 240
        badge_rect = (
            QRectF(r.left() + 5.0, r.top() + 52.0, 44.0, 16.0)
            if compact
            else QRectF(r.right() - 62.0, r.top() + 7.0, 54.0, 16.0)
        )
        painter.setPen(QPen(qcolor("badge_border"), 0.8))
        painter.setBrush(qcolor("badge_bg"))
        painter.drawRoundedRect(badge_rect, 4.0, 4.0)
        painter.setFont(ui_font(7.0, bold=False))
        painter.setPen(qcolor("badge_fg"))
        short_badge = painter.fontMetrics().elidedText(
            f"FX-{index.row() + 1:02d}",
            Qt.TextElideMode.ElideRight,
            int(badge_rect.width() - 6.0),
        )
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, short_badge)

        # Title & description
        painter.setFont(ui_font(9.5, bold=True))
        painter.setPen(qcolor("ink"))
        title_rect = QRectF(well.right() + 8.0, r.top() + 7.0, r.width() - (60.0 if compact else 118.0), 18.0)
        painter.drawText(
            title_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            painter.fontMetrics().elidedText(meta.name, Qt.TextElideMode.ElideRight, int(title_rect.width())),
        )

        painter.setFont(ui_font(7.5, bold=False))
        painter.setPen(qcolor("muted"))
        desc_rect = QRectF(well.right() + 8.0, r.top() + 25.0, r.width() - 66.0, 15.0)
        desc_text = meta.description or f"{meta.category} · {'/'.join(meta.channels[:3])}"
        painter.drawText(
            desc_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            painter.fontMetrics().elidedText(desc_text, Qt.TextElideMode.ElideRight, int(desc_rect.width())),
        )

        # Living Atlas multi-bar preview strip (deterministic per preset_id)
        strip = QRectF(well.right() + 8.0, r.bottom() - 34.0, max(40.0, r.width() - 68.0), 11.0)
        self._paint_wave_strip(painter, strip, meta.preset_id)

        # Bottom category pill + favorite star
        cat_rect = QRectF(well.right() + 8.0, r.bottom() - 19.0, max(40.0, r.width() - 90.0), 14.0)
        painter.setFont(ui_font(7.0, bold=False))
        painter.setPen(qcolor("muted"))
        category = f"{meta.category} · {'/'.join(meta.channels[:2])}"
        painter.drawText(
            cat_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            painter.fontMetrics().elidedText(category, Qt.TextElideMode.ElideRight, int(cat_rect.width())),
        )

        painter.setFont(ui_font(10.0, bold=is_fav))
        painter.setPen(qcolor("brand_orange" if is_fav else "disabled"))
        painter.drawText(
            QRectF(r.right() - 24.0, r.bottom() - 21.0, 18.0, 16.0),
            Qt.AlignmentFlag.AlignCenter,
            "★" if is_fav else "☆",
        )
        painter.restore()

    @staticmethod
    def _paint_wave_strip(painter: QPainter, strip: QRectF, preset_id: str) -> None:
        digest = hashlib.blake2b(preset_id.encode("utf-8"), digest_size=16).digest()
        c_a, c_b = _WAVE_COLOR_PAIRS[digest[0] % len(_WAVE_COLOR_PAIRS)]
        grad = QLinearGradient(strip.left(), strip.top(), strip.right(), strip.bottom())
        grad.setColorAt(0.0, qcolor(c_a, 220))
        grad.setColorAt(1.0, qcolor(c_b, 230))
        col_w = strip.width() / float(_WAVE_BAR_COUNT)
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        for i in range(_WAVE_BAR_COUNT):
            amp = 0.25 + 0.75 * (digest[i % len(digest)] / 255.0)
            bar_h = max(2.5, strip.height() * amp)
            x = strip.left() + i * col_w + 1.0
            painter.drawRoundedRect(
                QRectF(x, strip.bottom() - bar_h, max(2.0, col_w - 2.0), bar_h),
                1.5,
                1.5,
            )
        painter.restore()


class PresetGridWidget(QWidget):
    """Category pill filter, Rhine Archive dossier banner, and 120Hz Living Atlas preset grid."""

    search_changed = Signal(str, str)  # query, category
    preset_selected = Signal(str)  # preset_id
    favorite_toggled = Signal(str)  # preset_id

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        set_widget_semantic_props(self, role="preset-grid", repolish=False)
        self._current_preset_id = ""
        self._active_category = ""
        self._categories: dict[str, int] | None = None
        self._pill_btns: dict[str, QPushButton] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # Search + subcategory combo + favorites toggle
        bar = QHBoxLayout()
        bar.setSpacing(4)
        self._search_bar = SearchFilterBar(
            "搜索预设",
            show_count_badge=True,
            parent=self,
        )
        self._search_bar.line_edit.setToolTip("按名称、编号、分类、描述或标签搜索")
        self._search_bar.text_changed.connect(self._emit_filter)
        bar.addWidget(self._search_bar, 1)

        self._cat_combo = QComboBox(self)
        self._cat_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cat_combo.setMinimumContentsLength(5)
        self._cat_combo.currentIndexChanged.connect(self._on_category_changed)
        bar.addWidget(self._cat_combo)

        self._fav_chk = QCheckBox("仅收藏", self)
        self._fav_chk.toggled.connect(self._emit_filter)
        bar.addWidget(self._fav_chk)

        self._star_btn = QPushButton("加入收藏", self)
        self._star_btn.setEnabled(False)
        set_widget_semantic_props(self._star_btn, role="pill", repolish=False)
        self._star_btn.clicked.connect(self._toggle_current_favorite)
        bar.addWidget(self._star_btn)
        root.addLayout(bar)

        # Horizontal category pill filter strip matching `v2_effect_browser.png`
        self._pill_scroll = QScrollArea(self)
        self._pill_scroll.setWidgetResizable(True)
        self._pill_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._pill_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._pill_host = QWidget(self._pill_scroll)
        self._pill_row = QHBoxLayout(self._pill_host)
        self._pill_row.setContentsMargins(2, 2, 2, 2)
        self._pill_row.setSpacing(4)
        self._pill_scroll.setWidget(self._pill_host)
        root.addWidget(self._pill_scroll)

        # Rhine Archive compact dossier card for the active preset
        self._dossier = PresetCard(self, accent_color="rhine_amber")
        root.addWidget(self._dossier)

        # Preset grid <-> EmptyStateBanner stack
        self._stack = QStackedWidget(self)
        # The centered empty banner should not dictate the minimum height of a populated dock.
        self._stack.setMinimumHeight(104)
        self._empty_banner = EmptyStateBanner(
            "未找到匹配的预设效果",
            "请调整关键词或切换分类筛选标签。",
            icon_name="sparkles",
            parent=self._stack,
        )
        self._stack.addWidget(self._empty_banner)

        self._model = _PresetListModel(self)
        self._view = _PresetView(self._stack)
        self._view.setModel(self._model)
        self._view.setItemDelegate(_PresetCardDelegate(self._view))
        self._view.setViewMode(QListView.ViewMode.IconMode)
        self._view.setResizeMode(QListView.ResizeMode.Adjust)
        self._view.setMovement(QListView.Movement.Static)
        self._view.setUniformItemSizes(True)
        self._view.setMouseTracking(True)
        self._view.clicked.connect(self._on_clicked)
        self._stack.addWidget(self._view)
        root.addWidget(self._stack, 1)

    def set_catalog(
        self,
        presets: tuple[EffectPresetMeta, ...],
        categories: dict[str, int],
        favorites: tuple[str, ...],
        active_category: str,
        selected_id: str,
    ) -> None:
        if categories != self._categories:
            if self._categories is None or self._categories.keys() != categories.keys():
                self._rebuild_category_pills(categories)
            with QSignalBlocker(self._cat_combo):
                self._cat_combo.clear()
                self._cat_combo.addItem("全部分类", "")
                for cat, cnt in sorted(categories.items()):
                    self._cat_combo.addItem(f"{cat} ({cnt})", cat)
            self._categories = categories.copy()
            self._sync_category(active_category)
        elif active_category != self._active_category:
            self._sync_category(active_category)

        self._model.set_data(presets, set(favorites))
        self._search_bar.set_count(len(presets), suffix=" 项")
        self._stack.setCurrentIndex(1 if presets else 0)
        self._current_preset_id = selected_id
        index = self._model.index_for(selected_id)
        selection = self._view.selectionModel()
        if index.isValid():
            if selection.currentIndex() != index or not selection.isSelected(index):
                selection.setCurrentIndex(index, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        elif selection.hasSelection() or selection.currentIndex().isValid():
            selection.clear()
        sel_meta = index.data(_PresetListModel.ROLE_META) if index.isValid() else None
        self._star_btn.setEnabled(sel_meta is not None)
        self._star_btn.setText("取消收藏" if selected_id in favorites else "加入收藏")
        if sel_meta is not None:
            self._dossier.set_details(
                sel_meta.name,
                f"{sel_meta.preset_id} — {sel_meta.description or sel_meta.category}",
                sel_meta.category,
            )
        else:
            self._dossier.set_details(
                "效果预设库",
                "选择下方预设，查看通道和参数",
                f"{len(categories)} 个分类",
            )

    def _rebuild_category_pills(self, categories: dict[str, int]) -> None:
        while self._pill_row.count():
            item = self._pill_row.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.hide()
                w.deleteLater()
        self._pill_btns.clear()

        entries: list[tuple[str, str]] = [("全部", ""), ("★ 收藏", FAVORITES_CATEGORY)]
        for cat in sorted(categories):
            entries.append((cat, cat))

        for label, cat_val in entries:
            btn = QPushButton(label, self._pill_host)
            btn.setCheckable(True)
            btn.setAutoExclusive(True)
            set_widget_semantic_props(btn, role="pill", repolish=False)
            btn.clicked.connect(lambda _=False, cv=cat_val: self._on_pill_clicked(cv))
            self._pill_btns[cat_val] = btn
            self._pill_row.addWidget(btn)
        self._pill_row.addStretch(1)
        self._pill_host.ensurePolished()
        bar_height = self._pill_scroll.horizontalScrollBar().sizeHint().height()
        self._pill_scroll.setFixedHeight(self._pill_row.sizeHint().height() + bar_height)

    def _sync_category(self, cat_val: str) -> None:
        self._active_category = cat_val
        with QSignalBlocker(self._fav_chk), QSignalBlocker(self._cat_combo):
            self._fav_chk.setChecked(cat_val == FAVORITES_CATEGORY)
            self._cat_combo.setCurrentIndex(max(0, self._cat_combo.findData(cat_val)))
        button = self._pill_btns.get(cat_val, self._pill_btns[""])
        button.setChecked(True)
        self._pill_scroll.ensureWidgetVisible(button, 8, 0)

    def _on_category_changed(self) -> None:
        self._on_pill_clicked(str(self._cat_combo.currentData() or ""))

    def _on_pill_clicked(self, cat_val: str) -> None:
        if cat_val == self._active_category:
            return
        self._sync_category(cat_val)
        self.search_changed.emit(self._search_bar.text(), cat_val)

    def _emit_filter(self) -> None:
        cat = FAVORITES_CATEGORY if self._fav_chk.isChecked() else str(self._cat_combo.currentData() or "")
        self.search_changed.emit(self._search_bar.text(), cat)

    def _on_clicked(self, index: QModelIndex) -> None:
        meta: EffectPresetMeta | None = index.data(_PresetListModel.ROLE_META)
        if meta is not None:
            self._current_preset_id = meta.preset_id
            self.preset_selected.emit(meta.preset_id)

    def _toggle_current_favorite(self) -> None:
        if self._current_preset_id:
            self.favorite_toggled.emit(self._current_preset_id)
