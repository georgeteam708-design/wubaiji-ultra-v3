"""TopView compact Warm-Ivory toolbar widget (zero clipping, grouped menus)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QSpinBox,
    QToolButton,
    QWidget,
)

from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from .viewmodel import AlignMode, PointLayoutShape, PointLayoutSpec, SelectionTool, TopViewViewModel


class TopViewToolbar(QWidget):
    """Compact non-clipping tool ribbon for TopView selection, alignment, snap & planar layout."""

    def __init__(self, vm: TopViewViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.vm = vm
        self.setObjectName("topViewToolbar")
        set_widget_semantic_props(self, role="toolbar", repolish=False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(4)

        self._tool_group = QButtonGroup(self)
        self._tool_group.setExclusive(True)
        self._tool_buttons: dict[SelectionTool, QPushButton] = {}
        tools: tuple[tuple[SelectionTool, str], ...] = (
            ("select", "选择"),
            ("box", "框选"),
            ("lasso", "套索"),
            ("ring", "环形"),
            ("line", "线选"),
            ("spiral", "螺旋"),
            ("point_layout", "布点"),
        )
        for tool_id, label in tools:
            btn = QPushButton(label, self)
            btn.setCheckable(True)
            set_widget_semantic_props(btn, role="tool", repolish=False)
            btn.setChecked(tool_id == vm.tool)
            btn.clicked.connect(lambda _chk=False, t=tool_id: self._set_tool(t))  # type: ignore[arg-type]
            self._tool_group.addButton(btn)
            self._tool_buttons[tool_id] = btn
            layout.addWidget(btn)

        # Grouped Align / Distribute / Mirror / Calibrate menu button (prevents right-edge clip!)
        align_btn = QToolButton(self)
        align_btn.setText("排布与对齐")
        align_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        set_widget_semantic_props(align_btn, role="tool", repolish=False)
        align_menu = QMenu(align_btn)
        align_actions: tuple[tuple[AlignMode, str], ...] = (
            ("left", "左对齐"),
            ("center_x", "水平居中"),
            ("right", "右对齐"),
            ("top", "顶对齐"),
            ("center_y", "垂直居中"),
            ("bottom", "底对齐"),
        )
        for mode, label in align_actions:
            act = align_menu.addAction(label)
            act.triggered.connect(lambda _chk=False, m=mode: self._align(m))  # type: ignore[arg-type]
        align_menu.addSeparator()
        align_menu.addAction("水平分布").triggered.connect(lambda: self.vm.distribute_fixtures("x"))
        align_menu.addAction("垂直分布").triggered.connect(lambda: self.vm.distribute_fixtures("y"))
        align_menu.addAction("水平镜像").triggered.connect(lambda: self.vm.mirror_fixtures("x"))
        align_menu.addAction("垂直镜像").triggered.connect(lambda: self.vm.mirror_fixtures("y"))
        align_menu.addSeparator()
        align_menu.addAction("2D→3D 标定").triggered.connect(self.vm.calibrate_2d_to_3d)
        align_btn.setMenu(align_menu)
        layout.addWidget(align_btn)

        # Point layout shape + count + apply
        self._layout_shape = QComboBox(self)
        for shape in ("line", "arc", "circle", "grid", "polyline", "polygon"):
            self._layout_shape.addItem(shape, shape)
        self._layout_shape.currentIndexChanged.connect(self._sync_point_layout_shape)
        layout.addWidget(self._layout_shape)

        self._layout_count = QSpinBox(self)
        self._layout_count.setRange(1, 256)
        self._layout_count.setValue(vm.point_layout_spec.count)
        self._layout_count.valueChanged.connect(self._sync_point_layout_count)
        layout.addWidget(self._layout_count)

        btn_apply_layout = QPushButton("应用", self)
        set_widget_semantic_props(btn_apply_layout, role="pill", repolish=False)
        btn_apply_layout.clicked.connect(self.vm.commit_point_layout)
        layout.addWidget(btn_apply_layout)

        # Snap / Wings / Fit
        self._btn_snap = QPushButton("吸附", self)
        self._btn_snap.setCheckable(True)
        set_widget_semantic_props(self._btn_snap, role="tool", repolish=False)
        self._btn_snap.setChecked(vm.snap_enabled)
        self._btn_snap.toggled.connect(self._toggle_snap)
        layout.addWidget(self._btn_snap)

        self._btn_wings = QPushButton("翼组", self)
        self._btn_wings.setCheckable(True)
        set_widget_semantic_props(self._btn_wings, role="tool", repolish=False)
        self._btn_wings.setChecked(vm.wing_bands_visible)
        self._btn_wings.toggled.connect(self._toggle_wings)
        layout.addWidget(self._btn_wings)

        btn_fit = QPushButton("适配", self)
        set_widget_semantic_props(btn_fit, role="pill", repolish=False)
        btn_fit.clicked.connect(self.vm.fit_to_fixtures)
        layout.addWidget(btn_fit)

        layout.addStretch(1)

    def _set_tool(self, tool_id: SelectionTool) -> None:
        self.vm.tool = tool_id

    def set_active_tool(self, tool_id: SelectionTool) -> None:
        """Select `tool_id` on both toolbar buttons and `TopViewViewModel`."""
        self.vm.tool = tool_id
        btn = self._tool_buttons.get(tool_id)
        if btn is not None and not btn.isChecked():
            btn.blockSignals(True)
            btn.setChecked(True)
            btn.blockSignals(False)

    def _align(self, mode: AlignMode) -> None:
        self.vm.align_fixtures(mode)

    def _sync_point_layout_shape(self) -> None:
        shape = str(self._layout_shape.currentData() or "line")
        spec = self.vm.point_layout_spec
        typed_shape: PointLayoutShape = shape  # type: ignore[assignment]
        self.vm.point_layout_spec = PointLayoutSpec(
            shape=typed_shape,
            start=spec.start,
            end=spec.end,
            count=spec.count,
            rows=spec.rows,
            radius=spec.radius,
            start_angle_deg=spec.start_angle_deg,
            sweep_deg=spec.sweep_deg,
            sides=spec.sides,
            polyline_points=spec.polyline_points,
        )

    def _sync_point_layout_count(self, value: int) -> None:
        spec = self.vm.point_layout_spec
        self.vm.point_layout_spec = PointLayoutSpec(
            shape=spec.shape,
            start=spec.start,
            end=spec.end,
            count=int(value),
            rows=spec.rows,
            radius=spec.radius,
            start_angle_deg=spec.start_angle_deg,
            sweep_deg=spec.sweep_deg,
            sides=spec.sides,
            polyline_points=spec.polyline_points,
        )

    def _toggle_snap(self, checked: bool) -> None:
        self.vm.snap_enabled = bool(checked)

    def _toggle_wings(self, checked: bool) -> None:
        self.vm.wing_bands_visible = bool(checked)
        if checked and self.vm.wing_count < 2:
            self.vm.wing_count = 2
        self.vm.set_selection(self.vm.selected_ids)


__all__ = ["TopViewToolbar"]
