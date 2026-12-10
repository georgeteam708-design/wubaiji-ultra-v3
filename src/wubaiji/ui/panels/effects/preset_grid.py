"""Virtualized QListView + QPainter Living Atlas delegate for browsing 1,060+ EffectPresets."""

from __future__ import annotations

import hashlib
from typing import Any, override

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPersistentModelIndex, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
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
from wubaiji.ui.widgets import BadgeLabel, ChamferCard, EmptyStateBanner, SearchFilterBar

from .viewmodel import FAVORITES_CATEGORY

_EMPTY_INDEX = QModelIndex()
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
        self._favorites: set[str] = set()

    def set_data(self, items: tuple[EffectPresetMeta, ...], favorites: set[str]) -> None:
        self.beginResetModel()
        self._items = items
        self._favorites = set(favorites)
        self.endResetModel()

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
        if role == self.ROLE_META:
            return meta
        if role == self.ROLE_FAV:
            return meta.preset_id in self._favorites
        return None


class _PresetCardDelegate(QStyledItemDelegate):
    """QPainter Warm-Ivory Living Atlas card delegate for `PresetListModel`."""

    @override
    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex) -> QSize:
        _ = (option, index)
        return QSize(228, 88)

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

        # Top-right FX badge
        badge_rect = QRectF(r.right() - 62.0, r.top() + 7.0, 54.0, 16.0)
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
        title_rect = QRectF(well.right() + 8.0, r.top() + 7.0, r.width() - 118.0, 18.0)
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
        painter.drawText(
            cat_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"{meta.category} · {'/'.join(meta.channels[:2])}",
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
        self._pill_btns: dict[str, QPushButton] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # Search + subcategory combo + favorites toggle
        bar = QHBoxLayout()
        bar.setSpacing(4)
        self._search_bar = SearchFilterBar(
            "搜索 1,060 预设 (名称/分类/标签)...",
            show_count_badge=True,
            parent=self,
        )
        self._search_bar.text_changed.connect(self._emit_filter)
        bar.addWidget(self._search_bar, 1)

        self._cat_combo = QComboBox(self)
        self._cat_combo.currentIndexChanged.connect(self._emit_filter)
        bar.addWidget(self._cat_combo)

        self._fav_chk = QCheckBox("★ 收藏", self)
        self._fav_chk.toggled.connect(self._emit_filter)
        bar.addWidget(self._fav_chk)

        self._star_btn = QPushButton("收藏切换", self)
        set_widget_semantic_props(self._star_btn, role="pill", repolish=False)
        self._star_btn.clicked.connect(self._toggle_current_favorite)
        bar.addWidget(self._star_btn)
        root.addLayout(bar)

        # Horizontal category pill filter strip matching `v2_effect_browser.png`
        pill_scroll = QScrollArea(self)
        pill_scroll.setWidgetResizable(True)
        pill_scroll.setFixedHeight(32)
        pill_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._pill_host = QWidget(pill_scroll)
        self._pill_row = QHBoxLayout(self._pill_host)
        self._pill_row.setContentsMargins(2, 2, 2, 2)
        self._pill_row.setSpacing(4)
        pill_scroll.setWidget(self._pill_host)
        root.addWidget(pill_scroll)

        # Rhine Archive compact dossier card for the active preset
        self._dossier = ChamferCard(
            "EFFECT DATABASE",
            subtitle="从下方目录选择预设以查看档案与实时预览",
            badge="RHINE ARCHIVE",
            accent_color="rhine_amber",
            parent=self,
        )
        root.addWidget(self._dossier)

        # Preset grid <-> EmptyStateBanner stack
        self._stack = QStackedWidget(self)
        self._empty_banner = EmptyStateBanner(
            "未找到匹配的预设效果",
            "请调整关键词或切换分类筛选标签。",
            icon_name="sparkles",
            parent=self._stack,
        )
        self._stack.addWidget(self._empty_banner)

        self._model = _PresetListModel(self)
        self._view = QListView(self._stack)
        self._view.setModel(self._model)
        self._view.setItemDelegate(_PresetCardDelegate(self._view))
        self._view.setViewMode(QListView.ViewMode.IconMode)
        self._view.setResizeMode(QListView.ResizeMode.Adjust)
        self._view.setMovement(QListView.Movement.Static)
        self._view.setUniformItemSizes(True)
        self._view.setSpacing(4)
        self._view.setMouseTracking(True)
        self._view.clicked.connect(self._on_clicked)
        self._stack.addWidget(self._view)
        root.addWidget(self._stack, 1)

        self._footer_badge = QLabel("", self)
        set_widget_semantic_props(self._footer_badge, role="status", repolish=False)
        self._footer_badge.setVisible(False)
        _ = BadgeLabel

    def set_catalog(
        self,
        presets: tuple[EffectPresetMeta, ...],
        categories: dict[str, int],
        favorites: tuple[str, ...],
        active_category: str,
        selected_id: str,
    ) -> None:
        self._active_category = active_category
        self._cat_combo.blockSignals(True)
        self._cat_combo.clear()
        total = sum(categories.values())
        self._cat_combo.addItem(f"全部分类 ({total})", "")
        for cat, cnt in sorted(categories.items()):
            self._cat_combo.addItem(f"{cat} ({cnt})", cat)
        if active_category and active_category != FAVORITES_CATEGORY:
            idx = self._cat_combo.findData(active_category)
            if idx >= 0:
                self._cat_combo.setCurrentIndex(idx)
        self._cat_combo.blockSignals(False)

        self._fav_chk.blockSignals(True)
        self._fav_chk.setChecked(active_category == FAVORITES_CATEGORY)
        self._fav_chk.blockSignals(False)

        self._rebuild_category_pills(categories, active_category)
        self._model.set_data(presets, set(favorites))
        self._search_bar.set_count(len(presets), suffix=" 预设")
        self._stack.setCurrentIndex(1 if presets else 0)
        self._current_preset_id = selected_id

        sel_meta = next((p for p in presets if p.preset_id == selected_id), None)
        if sel_meta is not None:
            self._dossier.set_title(
                sel_meta.name,
                f"{sel_meta.preset_id} — {sel_meta.description or sel_meta.category}",
            )
            self._dossier.set_badge(sel_meta.category)
        else:
            self._dossier.set_title(
                f"EFFECT DATABASE ({len(presets)} 项)",
                "选择下方卡片查看效果波形与通道绑定",
            )
            self._dossier.set_badge("RHINE ARCHIVE")

    def _rebuild_category_pills(self, categories: dict[str, int], active_category: str) -> None:
        while self._pill_row.count():
            item = self._pill_row.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.deleteLater()
        self._pill_btns.clear()

        entries: list[tuple[str, str]] = [("全部", ""), ("★ 收藏", FAVORITES_CATEGORY)]
        for cat in sorted(categories.keys())[:10]:
            entries.append((cat, cat))

        for label, cat_val in entries:
            btn = QPushButton(label, self._pill_host)
            btn.setCheckable(True)
            is_act = active_category == cat_val
            btn.setChecked(is_act)
            set_widget_semantic_props(btn, role="pill", active=is_act, repolish=False)
            btn.clicked.connect(lambda _=False, cv=cat_val: self._on_pill_clicked(cv))
            self._pill_btns[cat_val] = btn
            self._pill_row.addWidget(btn)
        self._pill_row.addStretch(1)

    def _on_pill_clicked(self, cat_val: str) -> None:
        self._fav_chk.blockSignals(True)
        self._fav_chk.setChecked(cat_val == FAVORITES_CATEGORY)
        self._fav_chk.blockSignals(False)
        if cat_val and cat_val != FAVORITES_CATEGORY:
            idx = self._cat_combo.findData(cat_val)
            if idx >= 0:
                self._cat_combo.blockSignals(True)
                self._cat_combo.setCurrentIndex(idx)
                self._cat_combo.blockSignals(False)
        elif not cat_val:
            self._cat_combo.blockSignals(True)
            self._cat_combo.setCurrentIndex(0)
            self._cat_combo.blockSignals(False)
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
