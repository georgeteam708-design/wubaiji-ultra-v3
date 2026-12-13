"""An event-driven placement strip above the stage catalogue."""

from __future__ import annotations

import math
import time
from functools import partial
from itertools import pairwise
from typing import Any, Final

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import (
    QColor,
    QCursor,
    QIcon,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QDoubleSpinBox,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from wubaiji.application.landscape import LandscapePlan
from wubaiji.application.world_layout import WorldPoint, layout_points, parse_layout_points
from wubaiji.application.world_spacing import spaced_layout_points
from wubaiji.application.world_stroke import MAX_STROKE_ANCHORS, stroke_points
from wubaiji.infrastructure.world_ghost import WorldGhost
from wubaiji.infrastructure.world_pick import StageView, read_stage_view, world_position
from wubaiji.ui.panels.scene3d.catalog import AUXILIARY_BY_KEY, load_builtin_device_cards
from wubaiji.ui.panels.scene3d.world_builder import MAX_BATCH, WorldBuilder, library_profiles
from wubaiji.ui.theme.icons import load_tabler_icon
from wubaiji.ui.theme.painting import paint_canvas_bed, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import BRAND_ORANGE
from wubaiji.ui.theme.tokens import RHINE_PALETTE as P

from ._world_brush import LandscapeBar, PlacementLabel, PlacementMenu
from ._world_stroke import StrokeGesture

type Points = tuple[WorldPoint, ...]
_MODES: Final = (
    ("free", "自由", ("左键连续放置",)),
    ("stroke", "随绘", ("按住拖绘或逐点单击", "松开后继续加点，确认放置")),
    ("line", "直线", ("选择起点", "选择终点")),
    ("ring", "圆环", ("选择圆心", "选择环上起点")),
    ("arc", "圆弧", ("选择起点", "选择弧上经过点", "选择终点")),
    ("curve", "曲线", ("选择起点", "选择岸线经过点", "选择终点")),
    ("mirror", "镜像", ("选择原点位", "选择镜像轴 X")),
    ("points", "坐标", ()),
)
_ARRAY: Final = ("line", "ring", "arc", "curve", "stroke")
_MODE_ICONS: Final = (
    "crosshair",
    "pencil",
    "line",
    "circle-dashed",
    "circle-half",
    "vector-bezier",
    "flip-horizontal",
    "table",
)
_LEFT = Qt.MouseButton.LeftButton
_RIGHT = Qt.MouseButton.RightButton
_MIDDLE = Qt.MouseButton.MiddleButton


class _ArrayTools(QWidget):
    """A transparent layout container over the enclosing stage card."""


class _Sketch(QWidget):
    """Small, uniformly scaled X/Z plan of the current draft only."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(104, 76)
        self.setAccessibleName("布置俯视预览")
        self.setToolTip("俯视预览 · X 向右，Z 向下")
        self._mode = ""
        self._points: Points = ()
        self._label = ""

    def label(self, name: str) -> None:
        self._label = name
        self.setToolTip(f"{name} · 俯视预览 · X 向右，Z 向下")
        self.update()

    def draw_plan(self, mode: str, points: Points) -> None:
        self._mode, self._points = mode, points
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            paint_canvas_bed(p, rect)
            p.setPen(QPen(QColor(P["hairline"]), 1.0, Qt.PenStyle.DotLine))
            for x in range(7, self.width(), 15):
                p.drawLine(x, 1, x, self.height() - 1)
            for y in range(8, self.height(), 15):
                p.drawLine(1, y, self.width() - 1, y)
            if self._label:
                p.setPen(QColor(P["muted_selected"]))
                p.setFont(ui_font(8.5, bold=True))
                text = p.fontMetrics().elidedText(self._label, Qt.TextElideMode.ElideRight, self.width() - 8)
                p.drawText(QRectF(0, 0, self.width(), 19), Qt.AlignmentFlag.AlignCenter, text)
                rect.adjust(0, 17, 0, 0)
            if not self._points:
                p.setPen(QColor(P["muted"]))
                p.setFont(ui_font(8.5, bold=True))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "俯视预览")
                return
            self._paint_points(p, rect)

    def _paint_points(self, p: QPainter, rect: QRectF) -> None:
        xs = [a[0] for a in self._points]
        zs = [a[2] for a in self._points]
        dx, dz = max(xs) - min(xs), max(zs) - min(zs)
        scale = 1.0 / max(dx / (rect.width() - 18), dz / (rect.height() - 18), 1e-9)
        cx, cz = min(xs) + dx / 2, min(zs) + dz / 2
        pts = [rect.center() + QPointF((x - cx) * scale, (z - cz) * scale) for x, _, z in self._points]
        if self._mode == "mirror":
            p.setPen(QPen(QColor(P["muted"]), 1.2, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(rect.center().x(), 6), QPointF(rect.center().x(), rect.bottom() - 6))
        if self._mode in _ARRAY and len(pts) > 1:
            p.setPen(QPen(QColor(P["muted_selected"]), 1.25))
            p.drawPolyline(QPolygonF([*pts, pts[0]] if self._mode == "ring" else pts))
        radius = 2.75 if len(pts) < 20 else 1.5
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(P["accent"]))
        for dot in pts[1:]:
            p.drawEllipse(dot, radius, radius)
        p.setBrush(QColor(BRAND_ORANGE))
        p.setPen(QPen(QColor(P["surface"]), 1.25))
        p.drawEllipse(pts[0], 4, 4)


class WorldBuild(QWidget):
    """Own a temporary placement gesture. Only confirmed points enter the project."""

    cancelled = Signal()
    dismissed = Signal()
    notice = Signal(str)
    placed = Signal()
    _changed = Signal()

    def __init__(self, ctx: Any, surface: QWidget, parent: QWidget, *, driver: Any = None) -> None:
        super().__init__(parent)
        self.setObjectName("worldBuild")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        set_widget_semantic_props(self, role="card", repolish=False)
        self.setMaximumWidth(750)
        self.setFixedHeight(94)
        self.resize(750, 94)
        self.hide()
        self._ctx, self._surface = ctx, surface
        self._ghost = WorldGhost(ctx.render3d)
        self._trailing_move = QTimer(self)
        self._trailing_move.setSingleShot(True)
        self._trailing_move.timeout.connect(self._flush_ghost)
        self.destroyed.connect(self._ghost.clear)
        self._builder: WorldBuilder | None = None
        self._source = None
        self._writing = False
        self._component = ""
        self._mode = "free"
        self._anchors: Points = ()
        self._draft: Points = ()
        self._view: StageView | None = None
        self._view_until = 0.0
        self._previous_cursor: QCursor | None = None
        self._captured: set[Qt.MouseButton] = set()
        self._stroke = StrokeGesture()
        self._brush = LandscapeBar(ctx, surface, driver, self)
        self._brush.dismissed.connect(self.dismiss)
        self._brush.sketch.connect(lambda points: self._sketch.draw_plan("", points))
        self._brush.requested.connect(self._commit_landscape)
        self._create_controls()
        self._changed.connect(self._check_source)
        unsubscribe = ctx.session.subscribe_changes(lambda _doc: self._changed.emit())
        self.destroyed.connect(unsubscribe)
        surface.installEventFilter(self)

    @property
    def active(self) -> bool:
        return self._builder is not None

    @property
    def mode(self) -> str:
        return self._mode

    def _button(self, key: str, text: str) -> QPushButton:
        button = QPushButton(text, self)
        button.setObjectName(f"worldBuild_{key}")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFixedHeight(30)
        set_widget_semantic_props(button, role="tool", repolish=False)
        return button

    def _create_controls(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(9, 7, 9, 7)
        root.setSpacing(10)
        self._sketch = _Sketch(self)
        root.addWidget(self._sketch)
        root.addWidget(self._brush, 1)
        self._array_box = _ArrayTools(self)
        rows = QVBoxLayout(self._array_box)
        rows.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._array_box, 1)
        self._top, self._bottom = top, bottom = QHBoxLayout(), QHBoxLayout()
        rows.addLayout(top)
        rows.addLayout(bottom)
        top.setSpacing(4)
        bottom.setSpacing(6)
        self._title = PlacementLabel(self)
        set_widget_semantic_props(self._title, role="card_title", repolish=False)
        self._title.setFont(ui_font(9.5, bold=True))
        top.addWidget(self._title, 1)
        self._compact_modes = PlacementMenu(self)
        self._compact_modes.setObjectName("worldBuild_mode")
        self._compact_modes.setAccessibleName("布置方式")
        self._compact_modes.setFixedSize(84, 30)
        top.addWidget(self._compact_modes)
        self._group = QButtonGroup(self)
        self._buttons: dict[str, QPushButton] = {}
        self._steps: dict[str, tuple[str, ...]] = {}
        for mode, label, steps in _MODES:
            button = self._button(mode, label)
            button.setCheckable(True)
            button.setToolTip(" → ".join(steps) or "粘贴坐标，每行一个位置")
            button.clicked.connect(partial(self._set_mode, mode))
            self._buttons[mode] = button
            self._steps[mode] = steps
            self._group.addButton(button)
            top.addWidget(button)
        self._icons = {
            mode: load_tabler_icon(icon, color=P["muted_selected"])
            for (mode, _, _), icon in zip(_MODES, _MODE_ICONS, strict=True)
        }
        for mode, label, _ in _MODES:
            self._compact_modes.addItem(self._icons[mode], label, mode)
        self._compact_modes.activated.connect(lambda index: self._set_mode(self._compact_modes.itemData(index)))
        self._grid = PlacementMenu(self)
        self._grid.setObjectName("worldBuild_grid")
        self._grid.setAccessibleName("控制点网格吸附")
        self._grid.setToolTip("只吸附控制点的 X、Z 坐标，高度与阵列间距不受限")
        self._grid.addItem("不吸附", 0.0)
        for step in (0.1, 0.25, 0.5, 1.0, 5.0):
            self._grid.addItem(f"{step:g} m", step)
        self._grid.setFixedSize(90, 30)
        top.addWidget(self._grid)
        leave = self._button("cancel", "退出")
        leave.setToolTip("退出放置 · 右键或 Esc")
        leave.clicked.connect(self.dismiss)
        top.addWidget(leave)

        self._measure = PlacementMenu(self)
        self._measure.setObjectName("worldBuild_measure")
        self._measure.setAccessibleName("阵列分布方式")
        self._measure.addItems(("数量", "间距"))
        self._measure.setToolTip("按数量均分，或按目标间距估算数量并贴合整条路径")
        self._measure.setFixedSize(63, 32)
        bottom.addWidget(self._measure)
        self._count = QSpinBox(self)
        self._count.setObjectName("worldBuild_count")
        self._count.setAccessibleName("阵列数量")
        self._count.setRange(2, MAX_BATCH)
        self._count.setValue(8)
        self._count.setSuffix(" 个")
        self._count.setFixedSize(82, 32)
        bottom.addWidget(self._count)
        self._pitch = QDoubleSpinBox(self)
        self._pitch.setObjectName("worldBuild_spacing")
        self._pitch.setAccessibleName("目标间距（米）")
        self._pitch.setToolTip("目标沿线间距，实际相邻直线距离会随曲率和端点变化")
        self._pitch.setRange(0.01, 9999.99)
        self._pitch.setSingleStep(0.1)
        self._pitch.setValue(1.0)
        self._pitch.setSuffix(" m")
        self._pitch.setFixedSize(98, 32)
        bottom.addWidget(self._pitch)
        self._height = QDoubleSpinBox(self)
        self._height.setObjectName("worldBuild_height")
        self._height.setAccessibleName("随绘相对高度（米）")
        self._height.setToolTip("相对水面 · 米 · 正值升高，负值降低")
        self._height.setRange(-999.99, 999.99)
        self._height.setSingleStep(0.1)
        self._height.setKeyboardTracking(False)
        self._height.setPrefix("高 ")
        self._height.setFixedHeight(32)
        bottom.addWidget(self._height)
        self._height.valueChanged.connect(self._refresh)
        self._back = self._button("back", "退点")
        self._back.setToolTip("移除最后一个控制点 · 退格")
        self._back_icon = load_tabler_icon("arrow-back-up", color=P["muted_selected"])
        self._back.clicked.connect(self._step_back)
        bottom.addWidget(self._back)
        self._reverse = self._button("reverse", "反向")
        self._reverse.setCheckable(True)
        self._reverse.setToolTip("反向编号与配接 · 圆环保留起点")
        bottom.addWidget(self._reverse)
        self._coords = QPlainTextEdit(self)
        self._coords.setObjectName("worldBuild_coordinates")
        self._coords.setAccessibleName("手动输入米制坐标")
        self._coords.setPlaceholderText("输入 X Z 或 X Y Z，换行或分号分隔")
        self._coords.setToolTip("单位为米 · 两列使用水面高度 · 可直接粘贴表格")
        self._coords.setTabChangesFocus(True)
        self._coords.setFixedHeight(36)
        self._coords.setMinimumWidth(0)
        bottom.addWidget(self._coords, 3)
        self._hint = PlacementLabel(self)
        set_widget_semantic_props(self._hint, role="muted", repolish=False)
        self._hint.setObjectName("worldBuild_hint")
        bottom.addWidget(self._hint, 2)
        self._reset = self._button("reset", "重选")
        self._reset.setToolTip("清空草稿并重新选点")
        self._reverse_icon = load_tabler_icon("arrows-exchange", color=P["muted_selected"])
        self._reset_icon = load_tabler_icon("rotate-2", color=P["muted_selected"])
        self._reset.clicked.connect(self._clear)
        bottom.addWidget(self._reset)
        self._apply = QPushButton(self)
        self._apply.setObjectName("worldBuild_apply")
        self._apply.setFixedSize(106, 32)
        self._apply.setCursor(Qt.CursorShape.PointingHandCursor)
        set_widget_semantic_props(self._apply, variant="primary", repolish=False)
        self._apply.clicked.connect(self._commit)
        bottom.addWidget(self._apply)
        self._measure.currentIndexChanged.connect(self._update_measure)
        self._pitch.valueChanged.connect(self._refresh)
        self._reverse.clicked.connect(self._refresh)
        self._count.valueChanged.connect(self._refresh)
        self._grid.currentIndexChanged.connect(self._refresh)
        self._coords.textChanged.connect(self._refresh)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit_row(event.size().width())

    def _fit_row(self, w: int) -> None:
        self._sketch.setVisible(w >= 636)
        narrow = w < 525
        tiny = w < 398
        stroke = self._mode == "stroke"
        self._compact_modes.setVisible(narrow)
        self._compact_modes.setCurrentIndex(self._compact_modes.findData(self._mode))
        small_picker = stroke and tiny
        icons = w >= 748
        self._compact_modes.setFixedWidth(63 if small_picker else 84)
        self._grid.setFixedWidth(76 if narrow or icons else 90)
        self._top.setSpacing(2 if tiny else 3 if narrow or icons else 4)
        self._bottom.setSpacing(2 if tiny else 3 if stroke else 4 if narrow else 6)
        for i, (mode, label, _) in enumerate(_MODES):
            button = self._buttons[mode]
            button.setAccessibleName(label)
            button.setVisible(not narrow)
            button.setIcon(self._icons[mode] if icons else QIcon())
            if self._compact_modes.itemIcon(i).isNull() != small_picker:
                self._compact_modes.setItemIcon(i, QIcon() if small_picker else self._icons[mode])
        compact_array = narrow and self._mode in _ARRAY
        self._title.setVisible(not stroke and (w < 525 or 592 <= w < 636) and (not compact_array or w >= 414))
        self._hint.setVisible(not stroke or w >= 379)
        self._fit_stroke(w, stroke)
        if compact_array and self._top.indexOf(self._hint) == -1:
            self._bottom.removeWidget(self._hint)
            self._top.insertWidget(1, self._hint, 1)
        elif not compact_array and self._bottom.indexOf(self._hint) == -1:
            self._top.removeWidget(self._hint)
            self._bottom.insertWidget(self._bottom.indexOf(self._reset), self._hint, 2)
        compact = tiny or (stroke and w < 720)
        for button, title, icon in (
            (self._back, "退点", self._back_icon),
            (self._reverse, "反向", self._reverse_icon),
            (self._reset, "重选", self._reset_icon),
        ):
            button.setAccessibleName(title)
            button.setText("" if compact else title)
            button.setIcon(icon if compact else QIcon())
            button.setFixedWidth(30 if compact else 46)
        self._pitch.setSuffix("" if tiny else " m")
        self._pitch.setFixedWidth(82 if tiny else 102)
        self._count.setFixedWidth(70 if tiny else 82)
        self._apply.setFixedWidth(55 if stroke and tiny else 61 if tiny else 92 if narrow or stroke else 106)
        self._label_apply()

    def _fit_stroke(self, w: int, stroke: bool) -> None:
        self._height.setVisible(stroke)
        self._back.setVisible(stroke)
        self._height.setFixedWidth(88 if w < 398 else 98)
        self._height.setSuffix(" m" if w >= 720 else "")
        if stroke and w < 525:
            if self._top.indexOf(self._height) == -1:
                self._bottom.removeWidget(self._height)
                self._top.insertWidget(self._top.indexOf(self._grid), self._height)
        elif self._bottom.indexOf(self._height) == -1:
            self._top.removeWidget(self._height)
            self._bottom.insertWidget(self._bottom.indexOf(self._back), self._height)
        self._reset.setVisible(self._mode != "free" and (not stroke or w >= 320))

    def _label_apply(self) -> None:
        text = f"放置 {len(self._draft)} 个" if self._draft else "确认放置"
        tip = self._hint.toolTip() + " · " if self._mode == "stroke" else ""
        self._apply.setToolTip(tip + text + " · 回车")
        self._apply.setText("放置" if self.width() < 398 else text)

    @Slot()
    def _update_measure(self) -> None:
        array = self._mode in _ARRAY
        spacing = self._measure.currentIndex() == 1
        self._count.setVisible(array and not spacing)
        self._pitch.setVisible(array and spacing)
        self._refresh()

    def begin(self, component: str) -> None:
        self._stroke.stop()
        if not self.active:
            if self._surface.testAttribute(Qt.WidgetAttribute.WA_SetCursor):
                self._previous_cursor = self._surface.cursor()
            self._surface.setCursor(Qt.CursorShape.CrossCursor)
        self._clear_ghost()
        self._brush.end()
        self._source = self._ctx.session.document
        self._builder = WorldBuilder(self._ctx)
        self._component = component
        self._view_until = 0.0
        landscape = component.startswith("brush:")
        self._array_box.setVisible(not landscape)
        if landscape:
            self._mode = "brush"
            self._draft = self._anchors = ()
            self._sketch.label("")
            self._brush.start(component.removeprefix("brush:"))
        else:
            self._title.describe(self._component_name())
            self._compact_modes.setToolTip(f"{self._title.toolTip()} · 选择布置方式")
            self._sketch.label(self._title.toolTip())
            self._set_mode("free")
        self.show()
        self.raise_()

    def _component_name(self) -> str:
        aux = AUXILIARY_BY_KEY.get(self._component)
        if aux:
            return aux.label
        key = self._component.removeprefix("fixture:")
        for profile in library_profiles(self._ctx.session.document, getattr(self._ctx, "effects", None)):
            if profile.id == key:
                return profile.name
        return next((card.name for card in load_builtin_device_cards() if card.card_id == key), key)

    @Slot()
    def dismiss(self) -> None:
        if self.active:
            self.cancel()
            self.dismissed.emit()

    @Slot()
    def cancel(self) -> None:
        if not self.active:
            return
        self._stroke.stop()
        self._clear_ghost()
        self._brush.end()
        self._builder = self._source = self._view = None
        self._component = ""
        self._anchors = self._draft = ()
        self._coords.clear()
        if self._previous_cursor is None:
            self._surface.unsetCursor()
        else:
            self._surface.setCursor(self._previous_cursor)
            self._previous_cursor = None
        self.hide()
        self.cancelled.emit()

    @Slot()
    def _check_source(self) -> None:
        if self.active and not self._writing and self._source is not self._ctx.session.document:
            self.cancel()
            self.notice.emit("工程已变化，请重新选择组件。")

    def _commit_landscape(self, plan: LandscapePlan) -> None:
        self._check_source()
        if self._writing or self._builder is None or plan.source is not self._source or not plan.changes:
            return
        self._writing = True
        try:
            self._source = self._ctx.session.replace_document(plan.result, label=plan.label, record_undo=True)
            self._brush.accepted()
        finally:
            self._writing = False
        self.placed.emit()
        self.notice.emit(f"{plan.label} · {plan.changes} 项变化 · Ctrl+Z 可整笔撤销")

    def _set_mode(self, mode: str) -> None:
        self._stroke.stop()
        self._mode = mode
        self._buttons[mode].setChecked(True)
        self._anchors = ()
        self._measure.setVisible(mode in _ARRAY)
        self._reverse.setVisible(mode in _ARRAY)
        self._reverse.setChecked(False)
        if mode in _ARRAY:
            self._count.setMinimum(2 if mode in ("line", "stroke") else 3)
        self._coords.setVisible(mode == "points")
        self._reset.setVisible(mode != "free")
        self._apply.setVisible(mode != "free")
        self._coords.clear()
        self._fit_row(self.width())
        self._update_measure()
        if mode == "points":
            self._coords.setFocus()

    @Slot()
    def _clear(self) -> None:
        self._stroke.stop()
        self._anchors = ()
        self._coords.clear()
        self._refresh()

    def _message(self, text: str) -> None:
        self._hint.describe(text)

    def _plan(self, anchors: Points) -> Points:
        grid = float(self._grid.currentData())
        if self._mode == "points":
            height = self._ctx.session.document.substores.engine3d_state.water_y
            points = parse_layout_points(self._coords.toPlainText(), height=height, grid=grid)
        else:
            mode = self._mode if self._ready(anchors) else "points"
            if self._mode == "stroke":
                offset = self._height.value()
                anchors = tuple((x, y + offset, z) for x, y, z in anchors)
            if mode == "stroke":
                by_gap = self._measure.currentIndex() == 1
                points = stroke_points(
                    anchors,
                    count=None if by_gap else self._count.value(),
                    spacing=self._pitch.value() if by_gap else None,
                    grid=grid,
                    limit=MAX_BATCH,
                )
            elif mode in _ARRAY and self._measure.currentIndex() == 1:
                points = spaced_layout_points(mode, anchors, spacing=self._pitch.value(), grid=grid, limit=MAX_BATCH)
            else:
                points = layout_points(mode, anchors, count=self._count.value(), grid=grid)
            if mode in _ARRAY and self._reverse.isChecked():
                points = (points[0], *points[:0:-1]) if mode == "ring" else points[::-1]
        if len(points) > MAX_BATCH:
            raise ValueError(f"一次最多放置 {MAX_BATCH} 个对象")
        if any(abs(v) > 1e6 for point in points for v in point):
            raise ValueError("坐标超出可放置范围")
        return points

    def _ready(self, anchors: Points) -> bool:
        return len(anchors) >= 2 if self._mode == "stroke" else len(anchors) == len(self._steps[self._mode])

    def _dimensions(self, points: Points) -> str:
        if self._mode not in _ARRAY:
            return f"预览 {len(points)} 个点"
        gaps = [math.dist(a, b) for a, b in pairwise(points)]
        if self._mode == "ring":
            gaps.append(math.dist(points[-1], points[0]))
        low, high = min(gaps), max(gaps)
        label = f"{low:.2f}" if round(low, 2) == round(high, 2) else f"{low:.2f}–{high:.2f}"
        return f"邻距 {label} m"

    @Slot()
    def _refresh(self) -> None:
        if not self.active or self._mode == "brush":
            return
        steps = self._steps[self._mode]
        ready = self._ready(self._anchors)
        self._back.setEnabled(bool(self._anchors))
        self._draft = ()
        points: Points = ()
        try:
            if self._anchors or self._mode == "points":
                points = self._plan(self._anchors)
            if ready:
                if not self._stroke.drawing:
                    self._draft = points
                if self._mode == "stroke":
                    self._message(f"{len(self._anchors)} 点")
                    self._hint.setToolTip(
                        f"{len(self._anchors)} 个控制点 · {self._dimensions(points)} · 单击或拖绘追加"
                    )
                else:
                    self._message(self._dimensions(points))
                    if self._mode != "points":
                        self._hint.setToolTip(f"{self._hint.toolTip()} · 单击调整末点 · 退格回上一步 · 回车放置")
            else:
                i = len(self._anchors)
                self._message(f"{i + 1}/{len(steps)}  {steps[i]}  ·  退格上一步" if i else steps[0])
        except ValueError as exc:
            self._message(str(exc))
        self._show_points(points)
        self._sketch.draw_plan(self._mode if ready else "", points)
        self._apply.setEnabled(bool(self._draft))
        self._label_apply()

    @Slot()
    def _commit(self) -> None:
        self._check_source()
        if self._builder is None or not self._draft or self._writing:
            return
        self._writing = True
        try:
            ids = self._builder.place(self._component, self._draft)
            self._source = self._ctx.session.document
        except (ValueError, RuntimeError) as exc:
            self._message(str(exc))
            self.notice.emit(str(exc))
            return
        finally:
            self._writing = False
        self._clear()
        self.placed.emit()
        self.notice.emit(f"已放置 {self._title.toolTip()} × {len(ids)} · Ctrl+Z 可撤销")

    def _pick(self, event: QMouseEvent, *, click: bool) -> WorldPoint | None:
        dpr = max(1.0, self._surface.devicePixelRatioF())
        width, height = round(self._surface.width() * dpr), round(self._surface.height() * dpr)
        pos = event.position() * dpr
        if click:
            return world_position(self._ctx.render3d, pos.x(), pos.y(), width, height)
        now = time.monotonic()
        if now >= self._view_until:
            self._view = read_stage_view(self._ctx.render3d)
            self._view_until = now + 0.15
        return self._view.project(pos.x(), pos.y(), width, height) if self._view else None

    @Slot()
    def _flush_ghost(self) -> None:
        delay = self._ghost.flush()
        if delay:
            self._trailing_move.start(delay)

    def _clear_ghost(self) -> None:
        self._trailing_move.stop()
        self._ghost.clear()

    def _show_points(self, points: Points) -> None:
        if not points:
            self._clear_ghost()
            return
        self._ghost.queue_points(points)
        if not self._trailing_move.isActive():
            self._flush_ghost()

    def _hover(self, event: QMouseEvent, anchors: Points, points: Points) -> None:
        if self._mode == "free" and not self._grid.currentData() and self._ghost.supports_outline(self._component):
            pos = event.position()
            self._ghost.queue(self._component, pos.x(), pos.y())
            if not self._trailing_move.isActive():
                self._flush_ghost()
        else:
            self._show_points(points)
        steps = self._steps[self._mode]
        ready = len(anchors) == len(steps)
        self._sketch.draw_plan(self._mode if ready else "", points)
        step = steps[len(self._anchors)]
        if ready and self._mode in _ARRAY:
            self._message(f"{step} · {len(points)} 个 · {self._dimensions(points)}")
        else:
            x, y, z = points[-1] if self._mode != "mirror" else anchors[-1]
            self._message(f"{step}   ·   X {x:.2f}   Y {y:.2f}   Z {z:.2f} m")

    def _pointer_error(self, text: str) -> None:
        # Never leave an invisible, older draft armed after a rejected adjustment.
        if self._draft:
            self._anchors = self._anchors[:-1]
        self._refresh()
        self._message(text)

    def _pointer(self, event: QMouseEvent, *, click: bool) -> None:
        self._check_source()
        if not self.active or self._mode == "points":
            return
        steps = self._steps[self._mode]
        if not click and len(self._anchors) == len(steps):
            return
        point = self._pick(event, click=click)
        if point is None:
            self._pointer_error("请指向可见水面，或切换到坐标录入")
            return
        anchors = (*self._anchors[: len(steps) - 1], point)
        try:
            points = self._plan(anchors)
        except ValueError as exc:
            self._pointer_error(str(exc))
            return
        if click:
            if self._mode == "free":
                self._draft = points
                self._commit()
            else:
                self._anchors = anchors
                self._refresh()
            return
        self._hover(event, anchors, points)

    def _trace(self, event: QMouseEvent) -> None:
        self._check_source()
        if not self.active:
            return
        press = event.type() == QEvent.Type.MouseButtonPress
        final = event.type() == QEvent.Type.MouseButtonRelease
        if press:
            self._stroke.start(read_stage_view(self._ctx.render3d), self._surface)
        point = self._stroke.sample(event.position(), final=final)
        if final:
            self._stroke.stop()
        if press and point is None:
            self._stroke.stop()
            self._message("请在可见水面起笔")
            return
        if point is not None and (not self._anchors or self._anchors[-1] != point):
            if len(self._anchors) >= MAX_STROKE_ANCHORS:
                self._stroke.stop()
                self._refresh()
                self._message(f"最多 {MAX_STROKE_ANCHORS} 个控制点")
                return
            self._anchors = (*self._anchors, point)
        if final or (point is not None and self._stroke.preview_due()):
            self._refresh()

    @Slot()
    def _step_back(self) -> None:
        self._stroke.stop()
        self._anchors = self._anchors[:-1]
        self._refresh()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if self.active and self._mode != "brush" and self._stage_key(event.key()):
            event.accept()
            return
        if self.active and self._mode == "brush" and self._brush.handle(event):
            event.accept()
            return
        super().keyPressEvent(event)

    def _stage_key(self, key: int) -> bool:
        if key == Qt.Key.Key_Escape:
            self.dismiss()
        elif key == Qt.Key.Key_Backspace and self._anchors:
            self._step_back()
        elif key == Qt.Key.Key_Delete and self._mode == "stroke":
            self._clear()
        elif key in (Qt.Key.Key_Enter, Qt.Key.Key_Return) and self._draft:
            self._commit()
        else:
            return False
        return True

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is not self._surface:
            return False
        kind = event.type()
        if self.active and self._mode == "brush":
            return self._brush.handle(event)
        if isinstance(event, QMouseEvent) and kind == QEvent.Type.MouseButtonRelease:
            if event.button() in self._captured:
                self._captured.discard(event.button())
                if event.button() == _LEFT and self._stroke.drawing:
                    self._trace(event)
                return True
            self._view_until = 0.0
        if not self.active:
            return False
        if self._stroke.drawing and kind in (
            QEvent.Type.Wheel,
            QEvent.Type.Resize,
            QEvent.Type.Hide,
            QEvent.Type.WindowDeactivate,
        ):
            self._stroke.stop()
            self._refresh()
        if kind in (
            QEvent.Type.Wheel,
            QEvent.Type.Resize,
            QEvent.Type.KeyPress,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.Leave,
            QEvent.Type.Hide,
            QEvent.Type.WindowDeactivate,
        ):
            if kind in (QEvent.Type.Hide, QEvent.Type.WindowDeactivate):
                self._clear_ghost()
            elif not self._draft and kind != QEvent.Type.MouseButtonPress:
                self._refresh()
            self._view_until = 0.0
        elif kind in (QEvent.Type.Show, QEvent.Type.WindowActivate) and (self._anchors or self._mode == "points"):
            self._refresh()
        if not self.isVisible():
            return False
        if isinstance(event, QKeyEvent) and kind == QEvent.Type.KeyPress:
            return self._stage_key(event.key())
        return self._surface_mouse(event) if isinstance(event, QMouseEvent) else False

    def _surface_mouse(self, event: QMouseEvent) -> bool:
        kind = event.type()
        if event.buttons() & _MIDDLE:
            if self._stroke.drawing:
                self._stroke.stop()
                self._refresh()
            return False
        if kind == QEvent.Type.MouseMove:
            if self._mode != "stroke":
                self._pointer(event, click=False)
            elif self._stroke.drawing and event.buttons() & _LEFT:
                self._trace(event)
            return True
        if kind not in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            return False
        if event.button() not in (_LEFT, _RIGHT):
            return False
        self._captured.add(event.button())
        if event.button() == _RIGHT:
            self.dismiss()
        elif kind == QEvent.Type.MouseButtonPress:
            self._surface.setFocus(Qt.FocusReason.MouseFocusReason)
            if self._mode == "stroke":
                self._trace(event)
            else:
                self._pointer(event, click=True)
        return True
