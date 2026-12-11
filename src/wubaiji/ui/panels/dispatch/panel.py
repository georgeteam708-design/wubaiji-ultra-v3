"""DispatchPanel view with Warm-Ivory dotted monitoring field, 1..15 numbered slots, and ChaseRunner."""

from __future__ import annotations

from typing import Any, override

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSlider,
    QSplitter,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.theme.painting import paint_canvas_bed, paint_floating_pill, qcolor, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets import SimplePanelRegistration

from .chase_panel import ChaseRunnerPanel
from .scene_blend_pad import SceneLookBlendPad
from .scene_grid import SceneGridWidget
from .viewmodel import DispatchViewModel, EffectStateProjection, EffectStateProjectionRow

_EMPTY_INDEX = QModelIndex()

DISPATCH_PANEL_DESCRIPTOR = PanelDescriptor(
    panel_id="dispatch",
    title="调度台",
    icon_name="broadcast",
    default_dock_zone="right",
    shortcut="Ctrl+4",
    supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
    workspace_presets=("oarsmen", "minimal_studio"),
    closable=True,
    singleton=True,
    order=40,
)


class _MonitorEmptyField(QWidget):
    """Warm-Ivory dotted monitoring field matching `v2_dispatch.png` when no active effects are running."""

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        _ = event
        p = QPainter(self)
        rect = QRectF(self.rect())
        paint_canvas_bed(p, rect, style="monitor", top_rim=True)

        # Subtle architectural dot pattern
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qcolor("dot_base", 90))
        step = 24
        for y in range(16, self.height(), step):
            for x in range(16, self.width(), step):
                p.drawEllipse(QPointF(float(x), float(y)), 1.0, 1.0)

        # Centered floating Warm-Ivory status pill: "● 暂无活动效果"
        pw, ph = min(168.0, max(110.0, self.width() - 24.0)), 34.0
        px = (self.width() - pw) * 0.5
        py = max(24.0, min(self.height() * 0.16, self.height() - ph - 12.0))
        pill = QRectF(px, py, pw, ph)
        paint_floating_pill(p, pill, radius=10.0)
        p.setBrush(qcolor("brand_orange"))
        p.drawEllipse(QPointF(pill.left() + 18.0, pill.center().y()), 3.5, 3.5)
        p.setFont(ui_font(9.0, bold=False))
        p.setPen(qcolor("muted"))
        p.drawText(pill.adjusted(26.0, 0.0, -10.0, 0.0), Qt.AlignmentFlag.AlignCenter, "暂无活动效果")
        p.end()


class _ProjectionTableModel(QAbstractTableModel):
    """Read-only Qt table model presenting `EffectStateProjection` rows."""

    _HEADERS = ("设备", "域/址", "通道", "值", "%", "来源")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: tuple[EffectStateProjectionRow, ...] = ()

    def set_projection(self, projection: EffectStateProjection) -> None:
        self.beginResetModel()
        self._rows = projection.rows
        self.endResetModel()

    @override
    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = _EMPTY_INDEX) -> int:
        return 0 if parent.isValid() else len(self._rows)

    @override
    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = _EMPTY_INDEX) -> int:
        return 0 if parent.isValid() else len(self._HEADERS)

    @override
    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if (
            role == Qt.ItemDataRole.DisplayRole
            and orientation == Qt.Orientation.Horizontal
            and 0 <= section < len(self._HEADERS)
        ):
            return self._HEADERS[section]
        return None

    @override
    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        row = self._rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            values = (
                row.fixture_name,
                f"U{row.universe}.{row.dmx_address:03d}",
                row.channel_code,
                str(row.value),
                f"{row.percent:.1f}%",
                row.source_layer,
            )
            return values[index.column()] if 0 <= index.column() < len(values) else None
        return None


class DispatchPanel(QWidget):
    """Thin PySide6 view for Live Console Dispatch matching `v2_dispatch.png`."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_dispatch")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._vm = DispatchViewModel(ctx)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Top control bar: active count, grand master slider, release-all button
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)
        self._summary_top = QLabel("0 个效果 · 0 活跃", self)
        self._summary_top.setMinimumWidth(0)
        set_widget_semantic_props(self._summary_top, role="panel-subtitle", repolish=False)
        top_bar.addWidget(self._summary_top)

        top_bar.addWidget(QLabel("总控", self))
        self._gm_slider = QSlider(Qt.Orientation.Horizontal, self)
        self._gm_slider.setRange(0, 100)
        self._gm_slider.setFixedWidth(84)
        self._gm_slider.setValue(self._vm.grand_master_percent())
        self._gm_slider.valueChanged.connect(self._on_gm_changed)
        top_bar.addWidget(self._gm_slider)

        self._gm_label = QLabel(f"{self._gm_slider.value()}%", self)
        set_widget_semantic_props(self._gm_label, role="readout", repolish=False)
        top_bar.addWidget(self._gm_label)

        release_all_btn = QPushButton("长按全释放", self)
        set_widget_semantic_props(release_all_btn, role="pill", repolish=False)
        release_all_btn.clicked.connect(self._vm.release_all_scenes)
        top_bar.addWidget(release_all_btn)
        top_bar.addStretch(1)
        root.addLayout(top_bar)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)

        # Left: Read-only EffectStateProjection monitor (dotted empty field <-> table)
        left = QWidget(splitter)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(4)
        self._mon_header = QLabel("实时状态投影 (只读)", left)
        self._mon_header.setWordWrap(True)
        self._mon_header.setMinimumWidth(0)
        set_widget_semantic_props(self._mon_header, role="zone-header", repolish=False)
        lv.addWidget(self._mon_header)

        self._mon_stack = QStackedWidget(left)
        self._empty_field = _MonitorEmptyField(self._mon_stack)
        self._mon_stack.addWidget(self._empty_field)

        self._table_model = _ProjectionTableModel(self._mon_stack)
        self._table = QTableView(self._mon_stack)
        self._table.setModel(self._table_model)
        set_widget_semantic_props(self._table, role="dispatch-table", repolish=False)
        self._table.setAlternatingRowColors(True)
        self._table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        hh = self._table.horizontalHeader()
        if hh is not None:
            hh.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        vh = self._table.verticalHeader()
        if vh is not None:
            vh.setVisible(False)
            vh.setDefaultSectionSize(22)
        self._mon_stack.addWidget(self._table)
        lv.addWidget(self._mon_stack, 1)
        splitter.addWidget(left)

        # Right: Numbered 1..15+ SceneGrid + ChaseRunner
        right = QWidget(splitter)
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(6)

        self._scene_grid = SceneGridWidget(self._vm.build_drag_payload, right)
        self._scene_grid.add_scene_requested.connect(
            lambda name, mode: self._vm.add_scene(name, trigger_mode=mode, capture_live=True)
        )
        self._scene_grid.scene_pressed.connect(self._vm.press_scene)
        self._scene_grid.scene_released.connect(self._vm.release_scene)
        self._scene_grid.scene_deleted.connect(self._vm.delete_scene)
        self._scene_grid.release_all_requested.connect(self._vm.release_all_scenes)
        self._scene_grid.assign_blend_corner.connect(self._on_assign_blend_corner)
        rv.addWidget(self._scene_grid, 1)

        self._blend_pad = SceneLookBlendPad(right, scenes_provider=self._vm.scenes)
        self._blend_pad.blend_preview_changed.connect(self._vm.apply_blend_preview)
        self._blend_pad.capture_blend_requested.connect(self._on_capture_blend)
        self._blend_pad.expanded_changed.connect(self._on_blend_pad_expanded)
        rv.addWidget(self._blend_pad)

        self._chase_panel = ChaseRunnerPanel(right)
        self._chase_panel.bpm_changed.connect(lambda b: self._vm.set_chase_params(bpm=b))
        self._chase_panel.direction_changed.connect(lambda d: self._vm.set_chase_params(direction=d))
        self._chase_panel.crossfade_changed.connect(lambda x: self._vm.set_chase_params(crossfade=x))
        self._chase_panel.tap_clicked.connect(self._vm.tap_tempo)
        self._chase_panel.start_clicked.connect(self._start_chase)
        self._chase_panel.stop_clicked.connect(self._stop_chase)
        self._chase_panel.step_clicked.connect(self._vm.advance_chase_step)
        rv.addWidget(self._chase_panel)

        splitter.addWidget(right)
        splitter.setSizes([240, 440])
        root.addWidget(splitter, 1)

        self._footer_status = QLabel("已保存 0 条 · 活跃 0 条", self)
        self._footer_status.setMinimumWidth(0)
        set_widget_semantic_props(self._footer_status, role="status", repolish=False)
        root.addWidget(self._footer_status)

        self._chase_timer = QTimer(self)
        self._chase_timer.timeout.connect(self._vm.advance_chase_step)

        self._unsub = self._vm.subscribe(self._refresh)
        self._refresh()

    @property
    def view_model(self) -> DispatchViewModel:
        return self._vm

    @property
    def blend_pad(self) -> SceneLookBlendPad:
        return self._blend_pad

    def set_blend_pad_expanded(self, expanded: bool) -> None:
        """Expand or collapse the interactive 4-Corner Scene Blend Pad."""
        self._blend_pad.set_expanded(expanded)

    def _on_blend_pad_expanded(self, expanded: bool) -> None:
        if not expanded:
            self._vm.clear_blend_preview()
            return
        if not self._blend_pad.corners():
            scenes = self._vm.scenes()
            if scenes:
                self._blend_pad.assign_scenes_auto(scenes[:4])

    def _on_assign_blend_corner(self, slot: str, scene_id: str) -> None:
        item = self._vm.get_scene(scene_id)
        if item is not None:
            self._blend_pad.assign_corner(slot, item)
            if not self._blend_pad.is_expanded():
                self._blend_pad.set_expanded(True)

    def _on_capture_blend(self, payload: dict[str, Any]) -> None:
        self._vm.capture_blend_as_scene(payload)

    @override
    def closeEvent(self, event: object) -> None:
        self._chase_timer.stop()
        self._unsub()
        self._vm.dispose()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _on_gm_changed(self, value: int) -> None:
        self._gm_label.setText(f"{value}%")
        self._vm.set_grand_master_percent(value)

    def _start_chase(self) -> None:
        if self._vm.start_chase():
            interval_ms = max(50, round((60.0 / max(20.0, self._vm.chase().bpm)) * 1000.0))
            self._chase_timer.start(interval_ms)

    def _stop_chase(self) -> None:
        self._chase_timer.stop()
        self._vm.stop_chase()

    def _refresh(self) -> None:
        proj = self._vm.projection()
        scenes = self._vm.scenes()
        pruned = self._blend_pad.prune_deleted_scenes({s.scene_id for s in scenes})
        if pruned and (not self._blend_pad.corners() or not self._blend_pad.is_expanded()):
            self._vm.clear_blend_preview()
        active_scenes = sum(1 for s in scenes if s.active)
        self._summary_top.setText(f"{len(scenes)} 个效果 · {active_scenes} 活跃")
        self._mon_header.setText(
            f"实时状态投影 (只读) · {proj.total_active_channels} 通道活跃 · {len(proj.active_scene_ids)} 场景"
        )
        self._table_model.set_projection(proj)
        self._mon_stack.setCurrentIndex(1 if proj.rows else 0)
        self._scene_grid.set_scenes(scenes)
        self._footer_status.setText(
            f"已保存 {len(scenes)} 条 · 活跃 {active_scenes} 条 · 监控通道 {proj.total_active_channels}"
        )
        chase = self._vm.chase()
        self._chase_panel.sync_state(chase)
        if not chase.running or not scenes:
            if self._chase_timer.isActive():
                self._chase_timer.stop()
        elif self._chase_timer.isActive():
            want_ms = max(50, round((60.0 / max(20.0, chase.bpm)) * 1000.0))
            if self._chase_timer.interval() != want_ms:
                self._chase_timer.setInterval(want_ms)


def register_panels(registry: Any, ctx: Any) -> None:
    """Register the `dispatch` panel into an `IWorkspaceRegistry` / factory registry."""
    entry = SimplePanelRegistration(
        DISPATCH_PANEL_DESCRIPTOR,
        ctx,
        vm_factory=lambda _svc: DispatchViewModel(ctx),
        widget_factory=lambda c, p=None: DispatchPanel(ctx=c, parent=p),
    )
    if hasattr(registry, "register_panel"):
        registry.register_panel(entry)
    elif hasattr(registry, "register"):
        registry.register(entry)
    if hasattr(registry, "register_factory"):
        registry.register_factory("dispatch", entry.create_widget)
