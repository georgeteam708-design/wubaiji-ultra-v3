"""SceneVaultWidget (`效果存储台`) matching v2.0.0 Warm-Ivory numbered slot grid fidelity.

Features:
- Live dispatch master header (`N 个效果 · M 活跃` badge, `总控` 0..100% slider, `长按全释放`)
- `SearchFilterBar` + dynamic category chips (`role="pill"`)
- Inline non-modal drop preferences bar (`duration=4.0s`, `unit="seconds"`, `hold_mode="none"`,
  `fade_in=0.3s`, `fade_out=0.3s`, `live=True`)
- Always-rendered **1..15 numbered Warm-Ivory glass slot cards** (`SLOTS_PER_PAGE = 15`) with
  6px click-vs-drag threshold, 70ms flash release, and `(156, 33)` frosted drag ghost
- Pure PySide6 + QPainter consuming `ui/theme/painting.py` (ZERO inline QSS, ZERO hardcoded hexes)
"""

from __future__ import annotations

import uuid
from typing import Any

from PySide6.QtCore import QMimeData, QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QDrag,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.painting import mono_font, paint_canvas_bed, qcolor, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.common_chrome import BadgeLabel, SearchFilterBar

from .viewmodel import (
    DRAG_GHOST_SIZE_PX,
    FLASH_RELEASE_MS,
    HOLD_MODES,
    SCENE_MIME,
    SLOTS_PER_PAGE,
    Rect2D,
    SceneVaultItem,
    SceneVaultViewModel,
)


def _render_drag_ghost(name: str, dpr: float) -> QPixmap:
    """Render `(156, 33)` HiDPI frosted drag ghost matching `feature_ui_parity_manifest.json`."""
    w, h = DRAG_GHOST_SIZE_PX
    scale = max(1.0, float(dpr))
    pix = QPixmap(round(w * scale), round(h * scale))
    pix.setDevicePixelRatio(scale)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setBrush(qcolor("hold_bg", 224))
    painter.setPen(QPen(qcolor("hold_border"), 1.0))
    painter.drawRoundedRect(QRectF(1.0, 1.0, float(w - 2), float(h - 2)), 7.0, 7.0)
    painter.setFont(ui_font(8.5, bold=True))
    painter.setPen(qcolor("ink"))
    elided = painter.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, w - 20)
    painter.drawText(QRectF(10.0, 0.0, float(w - 20), float(h)), Qt.AlignmentFlag.AlignVCenter, elided)
    painter.end()
    return pix


class _SceneTileGrid(QWidget):
    """HiDPI QPainter 1..15 numbered Warm-Ivory slot grid with 6px click-vs-drag & 70ms flash."""

    def __init__(self, vm: SceneVaultViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self._slot_rects: list[tuple[int, SceneVaultItem | None, QRectF]] = []
        self._flash_timers: dict[str, QTimer] = {}
        self.setMinimumHeight(210)
        self.setMouseTracking(True)
        set_widget_semantic_props(self, role="scene-grid", repolish=False)
        self._unsub = vm.subscribe(self.update)

    def closeEvent(self, event: object) -> None:  # noqa: N802
        self._unsub()
        for timer in self._flash_timers.values():
            timer.stop()
        self._flash_timers.clear()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _compute_layout(self) -> list[tuple[int, SceneVaultItem | None, QRectF]]:
        slots = self._vm.slot_entries()
        w = max(200.0, float(self.width()))
        h = max(180.0, float(self.height()))
        pad = 6.0
        cols = 5 if w >= 560.0 else 3
        rows = (len(slots) + cols - 1) // cols
        cell_w = max(72.0, (w - pad * (cols + 1)) / cols)
        cell_h = max(44.0, min(68.0, (h - pad * (rows + 1)) / max(1, rows)))

        out: list[tuple[int, SceneVaultItem | None, QRectF]] = []
        for idx, (slot_num, scene) in enumerate(slots):
            col = idx % cols
            row = idx // cols
            rx = pad + col * (cell_w + pad)
            ry = pad + row * (cell_h + pad)
            out.append((slot_num, scene, QRectF(rx, ry, cell_w, cell_h)))
        self._slot_rects = out
        return out

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position()
        for _num, scene, rect in self._compute_layout():
            if scene is not None and rect.contains(pos):
                r2d = Rect2D(rect.x(), rect.y(), rect.width(), rect.height())
                self._vm.pointer_press(scene.scene_id, pos.x(), pos.y(), r2d)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        held = bool(event.buttons() & Qt.MouseButton.LeftButton)
        outcome = self._vm.pointer_move(pos.x(), pos.y(), left_button_held=held)
        if outcome.action == "start_drag" and outcome.scene_id:
            scene = self._vm.get_scene(outcome.scene_id)
            if scene is not None:
                self._launch_drag(scene)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            outcome = self._vm.pointer_release(pos.x(), pos.y())
            if outcome.action == "flash_press" and outcome.scene_id:
                self._start_flash_timer(outcome.scene_id)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _start_flash_timer(self, scene_id: str) -> None:
        timer = self._flash_timers.get(scene_id)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda sid=scene_id: self._finish_flash(sid))
            self._flash_timers[scene_id] = timer
        timer.start(FLASH_RELEASE_MS)

    def _finish_flash(self, scene_id: str) -> None:
        self._flash_timers.pop(scene_id, None)
        self._vm.on_flash_timeout(scene_id)

    def _launch_drag(self, scene: SceneVaultItem) -> None:
        mime = QMimeData()
        mime.setData(SCENE_MIME, scene.scene_id.encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(_render_drag_ghost(scene.name, self.devicePixelRatioF()))
        drag.setHotSpot(QPoint(10, 10))
        drag.exec(Qt.DropAction.CopyAction)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        paint_canvas_bed(painter, QRectF(self.rect()), style="paper", top_rim=False)

        active_ids = self._vm.active_scene_ids
        flashing_ids = self._vm.flashing_scene_ids
        for slot_num, scene, rect in self._compute_layout():
            if scene is None:
                self._paint_empty_slot(painter, slot_num, rect)
            else:
                is_active = scene.scene_id in active_ids or scene.scene_id in flashing_ids
                self._paint_filled_slot(painter, slot_num, scene, rect, active=is_active)
        painter.end()

    @staticmethod
    def _paint_empty_slot(painter: QPainter, slot_num: int, rect: QRectF) -> None:
        painter.setBrush(qcolor("panel", 232))
        painter.setPen(QPen(qcolor("hairline"), 1.0, Qt.PenStyle.DashLine))
        painter.drawRoundedRect(rect, 7.0, 7.0)

        badge_rect = QRectF(rect.left() + 6.0, rect.top() + 5.0, 20.0, 15.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor("input"))
        painter.drawRoundedRect(badge_rect, 4.0, 4.0)
        painter.setFont(mono_font(7, bold=True))
        painter.setPen(qcolor("muted"))
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, f"{slot_num:02d}")

        painter.setFont(ui_font(8.0))
        painter.setPen(qcolor("disabled"))
        painter.drawText(
            rect.adjusted(6.0, 20.0, -6.0, -4.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "空槽位 · 拖入或保存",
        )

    @staticmethod
    def _paint_filled_slot(
        painter: QPainter,
        slot_num: int,
        scene: SceneVaultItem,
        rect: QRectF,
        *,
        active: bool,
    ) -> None:
        painter.setBrush(qcolor("selected_soft" if active else "surface"))
        painter.setPen(QPen(qcolor("accent" if active else "pill_border"), 1.8 if active else 1.0))
        painter.drawRoundedRect(rect, 7.0, 7.0)

        # Left color accent rail + top glass specular rim
        painter.fillRect(QRectF(rect.left() + 1.0, rect.top() + 5.0, 3.5, rect.height() - 10.0), QColor(scene.color))
        painter.setPen(QPen(qcolor("glass_top", 180), 1.0))
        painter.drawLine(QPointF(rect.left() + 8.0, rect.top() + 1.0), QPointF(rect.right() - 8.0, rect.top() + 1.0))

        # Slot index chip
        badge_rect = QRectF(rect.right() - 25.0, rect.top() + 5.0, 20.0, 14.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor("accent" if active else "badge_bg"))
        painter.drawRoundedRect(badge_rect, 4.0, 4.0)
        painter.setFont(mono_font(7, bold=True))
        painter.setPen(qcolor("glass_top" if active else "muted"))
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, f"{slot_num:02d}")

        painter.setFont(ui_font(8.5, bold=active))
        painter.setPen(qcolor("ink"))
        elided = painter.fontMetrics().elidedText(
            scene.name,
            Qt.TextElideMode.ElideRight,
            max(24, int(rect.width() - 38)),
        )
        painter.drawText(rect.adjusted(10.0, 4.0, -28.0, -18.0), Qt.AlignmentFlag.AlignVCenter, elided)

        painter.setFont(ui_font(7.5))
        painter.setPen(qcolor("muted"))
        mode_tag = "点触 70ms" if scene.trigger_mode == "flash" else scene.category
        painter.drawText(rect.adjusted(10.0, 24.0, -8.0, -4.0), Qt.AlignmentFlag.AlignVCenter, mode_tag)


class SceneVaultWidget(QWidget):
    """Minimal Mode `效果存储台` widget with live master bar, search, chips, inline drop bar & 1..15 slot grid."""

    def __init__(
        self,
        ctx: Any,
        *,
        view_model: SceneVaultViewModel | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("minimalSceneVault")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._owns_vm = view_model is None
        self._vm = view_model if view_model is not None else SceneVaultViewModel(ctx)
        self._build_ui()
        self._unsub = self._vm.subscribe(self._sync_ui)
        self._sync_ui()

    @property
    def view_model(self) -> SceneVaultViewModel:
        return self._vm

    def closeEvent(self, event: object) -> None:  # noqa: N802
        self._unsub()
        if self._owns_vm:
            self._vm.dispose()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        root.addWidget(self._build_live_header())

        self._search = SearchFilterBar("搜索存储台效果或分类…", show_count_badge=True, parent=self)
        self._search.text_changed.connect(self._vm.set_search_query)
        root.addWidget(self._search)

        self._chips_host = QWidget(self)
        self._chips_layout = QHBoxLayout(self._chips_host)
        self._chips_layout.setContentsMargins(0, 0, 0, 0)
        self._chips_layout.setSpacing(4)
        root.addWidget(self._chips_host)

        root.addWidget(self._build_drop_options_card())
        root.addWidget(self._build_page_bar())

        self._grid = _SceneTileGrid(self._vm, self)
        root.addWidget(self._grid, 1)

        root.addWidget(self._build_footer())

    def _build_live_header(self) -> QWidget:
        bar = QWidget(self)
        set_widget_semantic_props(bar, role="panel_header", density="compact", repolish=False)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(6)

        self._summary_badge = BadgeLabel("0 个效果 · 0 活跃", variant="info", parent=bar)
        lay.addWidget(self._summary_badge)

        master_lbl = QLabel("总控", bar)
        set_widget_semantic_props(master_lbl, role="muted", repolish=False)
        lay.addWidget(master_lbl)

        self._master_slider = QSlider(Qt.Orientation.Horizontal, bar)
        self._master_slider.setRange(0, 100)
        self._master_slider.setValue(self._vm.master_level)
        self._master_slider.valueChanged.connect(self._vm.set_master_level)
        lay.addWidget(self._master_slider, 1)

        self._master_readout = QLabel(f"{self._vm.master_level}%", bar)
        self._master_readout.setMinimumWidth(38)
        self._master_readout.setFont(mono_font(8, bold=True))
        set_widget_semantic_props(self._master_readout, role="readout", repolish=False)
        lay.addWidget(self._master_readout)

        rel_btn = QPushButton("全释放", bar)
        rel_btn.setToolTip("立即释放所有活跃的存储台效果预览")
        set_widget_semantic_props(rel_btn, role="pill", variant="danger", repolish=False)
        rel_btn.clicked.connect(self._vm.release_all)
        lay.addWidget(rel_btn)
        return bar

    def _build_drop_options_card(self) -> QWidget:
        opts_box = QWidget(self)
        set_widget_semantic_props(opts_box, role="card", density="compact", repolish=False)
        form = QGridLayout(opts_box)
        form.setContentsMargins(6, 5, 6, 5)
        form.setHorizontalSpacing(4)
        form.setVerticalSpacing(4)

        opts = self._vm.options
        self._duration = QDoubleSpinBox(opts_box)
        self._duration.setDecimals(2)
        self._duration.setRange(0.025, 120.0)
        self._duration.setSingleStep(0.1)
        self._duration.setMinimumWidth(68)
        self._duration.setValue(opts.duration)
        self._duration.setAccessibleName("默认时长")
        self._duration.valueChanged.connect(lambda v: self._vm.update_options(duration=v))

        self._unit = QComboBox(opts_box)
        self._unit.addItem("秒", "seconds")
        self._unit.addItem("拍", "beats")
        self._unit.setMinimumWidth(48)
        self._unit.setAccessibleName("时长单位")
        self._unit.currentIndexChanged.connect(lambda _: self._vm.update_options(unit=str(self._unit.currentData())))

        self._hold = QComboBox(opts_box)
        for label, value in HOLD_MODES:
            self._hold.addItem(label, value)
        self._hold.setMinimumWidth(68)
        self._hold.setAccessibleName("保持模式")
        self._hold.currentIndexChanged.connect(
            lambda _: self._vm.update_options(hold_mode=str(self._hold.currentData()))
        )

        self._fade_in = QDoubleSpinBox(opts_box)
        self._fade_in.setDecimals(2)
        self._fade_in.setRange(0.0, 120.0)
        self._fade_in.setSingleStep(0.1)
        self._fade_in.setSuffix(" s")
        self._fade_in.setMinimumWidth(72)
        self._fade_in.setValue(opts.fade_in)
        self._fade_in.setAccessibleName("淡入秒数")
        self._fade_in.valueChanged.connect(lambda v: self._vm.update_options(fade_in=v))

        self._fade_out = QDoubleSpinBox(opts_box)
        self._fade_out.setDecimals(2)
        self._fade_out.setRange(0.0, 120.0)
        self._fade_out.setSingleStep(0.1)
        self._fade_out.setSuffix(" s")
        self._fade_out.setMinimumWidth(72)
        self._fade_out.setValue(opts.fade_out)
        self._fade_out.setAccessibleName("淡出秒数")
        self._fade_out.valueChanged.connect(lambda v: self._vm.update_options(fade_out=v))

        self._live = QCheckBox("活体参数化", opts_box)
        self._live.setChecked(opts.live)
        self._live.toggled.connect(lambda checked: self._vm.update_options(live=checked))

        dur_lbl = QLabel("投递时长", opts_box)
        set_widget_semantic_props(dur_lbl, role="muted", repolish=False)
        fade_lbl = QLabel("淡入 / 出", opts_box)
        set_widget_semantic_props(fade_lbl, role="muted", repolish=False)
        hold_lbl = QLabel("保持模式", opts_box)
        set_widget_semantic_props(hold_lbl, role="muted", repolish=False)

        form.addWidget(dur_lbl, 0, 0)
        form.addWidget(self._duration, 0, 1)
        form.addWidget(self._unit, 0, 2)
        form.addWidget(fade_lbl, 1, 0)
        form.addWidget(self._fade_in, 1, 1)
        form.addWidget(self._fade_out, 1, 2)
        form.addWidget(hold_lbl, 2, 0)
        form.addWidget(self._hold, 2, 1)
        form.addWidget(self._live, 2, 2)
        return opts_box

    def _build_page_bar(self) -> QWidget:
        bar = QWidget(self)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(2, 0, 2, 0)
        lay.setSpacing(4)

        self._slot_count_lbl = QLabel(f"场景存储 0/{SLOTS_PER_PAGE} 槽位", bar)
        set_widget_semantic_props(self._slot_count_lbl, role="card-title", repolish=False)
        lay.addWidget(self._slot_count_lbl, 1)

        prev_btn = QPushButton("<", bar)
        prev_btn.setFixedWidth(26)
        set_widget_semantic_props(prev_btn, role="pill", density="compact", repolish=False)
        prev_btn.clicked.connect(lambda: self._vm.set_page_index(max(0, self._vm.page_index - 1)))
        lay.addWidget(prev_btn)

        self._page_badge = BadgeLabel("1", parent=bar)
        lay.addWidget(self._page_badge)

        next_btn = QPushButton(">", bar)
        next_btn.setFixedWidth(26)
        set_widget_semantic_props(next_btn, role="pill", density="compact", repolish=False)
        next_btn.clicked.connect(lambda: self._vm.set_page_index(self._vm.page_index + 1))
        lay.addWidget(next_btn)
        return bar

    def _build_footer(self) -> QWidget:
        foot = QWidget(self)
        set_widget_semantic_props(foot, role="panel_header", density="compact", repolish=False)
        col = QVBoxLayout(foot)
        col.setContentsMargins(6, 4, 6, 4)
        col.setSpacing(4)

        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        mix_badge = BadgeLabel("4 角场景混合板", parent=foot)
        mix_badge.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        top_row.addWidget(mix_badge)
        top_row.addStretch(1)

        capture_btn = QPushButton("捕获当前为新场景", foot)
        capture_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        set_widget_semantic_props(capture_btn, role="pill", variant="primary", repolish=False)
        capture_btn.clicked.connect(self._capture_new_scene)
        top_row.addWidget(capture_btn)
        col.addLayout(top_row)

        self._footer_hint = QLabel("拖动槽位卡片直接投递到时间线", foot)
        self._footer_hint.setWordWrap(True)
        self._footer_hint.setMinimumWidth(0)
        set_widget_semantic_props(self._footer_hint, role="muted", repolish=False)
        col.addWidget(self._footer_hint)
        return foot

    def _capture_new_scene(self) -> None:
        idx = len(self._vm.all_scenes()) + 1
        item = SceneVaultItem(
            scene_id=f"vault_{uuid.uuid4().hex[:8]}",
            name=f"混合场景 {idx:02d}",
            category="场景",
            trigger_mode="latch",
        )
        self._vm.register_scene(item)
        self._footer_hint.setText(f"已捕获「{item.name}」到存储台")

    def _sync_ui(self) -> None:
        opts = self._vm.options
        self._fade_out.setEnabled(opts.fade_out_editable)
        self._fade_out.setToolTip(
            "淡出（秒）" if opts.fade_out_editable else "保持期间不淡出。选择「不保持」可恢复淡出。"
        )

        total = len(self._vm.all_scenes())
        filtered = len(self._vm.filtered_scenes())
        active_n = len(self._vm.active_scene_ids) + len(self._vm.flashing_scene_ids)
        self._summary_badge.setText(f"{total} 个效果 · {active_n} 活跃")
        self._search.set_count(filtered, suffix=" 项")
        self._slot_count_lbl.setText(f"场景存储 {filtered}/{SLOTS_PER_PAGE} 槽位")
        self._page_badge.setText(str(self._vm.page_index + 1))

        self._master_slider.blockSignals(True)
        self._master_slider.setValue(self._vm.master_level)
        self._master_slider.blockSignals(False)
        self._master_readout.setText(f"{self._vm.master_level}%")

        self._rebuild_category_chips()

    def _rebuild_category_chips(self) -> None:
        while self._chips_layout.count():
            item = self._chips_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()

        all_active = not self._vm.active_category
        all_btn = QPushButton("全部", self._chips_host)
        all_btn.setCheckable(True)
        all_btn.setChecked(all_active)
        set_widget_semantic_props(all_btn, role="pill", density="compact", active=all_active, repolish=False)
        all_btn.clicked.connect(lambda: self._vm.set_active_category(""))
        self._chips_layout.addWidget(all_btn)

        for cat in self._vm.categories():
            is_act = self._vm.active_category == cat
            btn = QPushButton(cat, self._chips_host)
            btn.setCheckable(True)
            btn.setChecked(is_act)
            set_widget_semantic_props(btn, role="pill", density="compact", active=is_act, repolish=False)
            btn.clicked.connect(lambda _=False, c=cat: self._vm.set_active_category(c))
            self._chips_layout.addWidget(btn)
        self._chips_layout.addStretch(1)


__all__ = ["SceneVaultWidget"]
