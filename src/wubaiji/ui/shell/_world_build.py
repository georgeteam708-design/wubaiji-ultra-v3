"""An event-driven placement strip above the stage catalogue."""

from __future__ import annotations

import time
from functools import partial
from typing import Any, Final

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QCursor, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPen, QPolygonF
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from wubaiji.application.landscape import LandscapePlan
from wubaiji.application.world_layout import WorldPoint, layout_points, parse_layout_points
from wubaiji.infrastructure.world_ghost import WorldGhost
from wubaiji.infrastructure.world_pick import StageView, read_stage_view, world_position
from wubaiji.ui.panels.scene3d.catalog import AUXILIARY_BY_KEY, load_builtin_device_cards
from wubaiji.ui.panels.scene3d.world_builder import MAX_BATCH, WorldBuilder, library_profiles
from wubaiji.ui.theme.painting import paint_canvas_bed, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import BRAND_ORANGE
from wubaiji.ui.theme.tokens import RHINE_PALETTE as P

from ._world_brush import LandscapeBar

type Points = tuple[WorldPoint, ...]
_MODES: Final = (
    ("free", "自由", ("左键连续放置",)),
    ("line", "直线", ("选择起点", "选择终点")),
    ("ring", "圆环", ("选择圆心", "选择环上起点")),
    ("arc", "圆弧", ("选择起点", "选择弧上经过点", "选择终点")),
    ("mirror", "镜像", ("选择原点位", "选择镜像轴 X")),
    ("points", "坐标", ()),
)
_LEFT = Qt.MouseButton.LeftButton
_RIGHT = Qt.MouseButton.RightButton
_MIDDLE = Qt.MouseButton.MiddleButton


class _Sketch(QWidget):
    """Small, uniformly scaled X/Z plan of the current draft only."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(104, 76)
        self.setAccessibleName("布置俯视预览")
        self.setToolTip("俯视预览 · X 向右，Z 向下")
        self._mode = ""
        self._points: Points = ()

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
        if self._mode in ("ring", "line", "arc") and len(pts) > 1:
            p.setPen(QPen(QColor(P["muted_selected"]), 1.25))
            p.drawPolyline(QPolygonF([*pts, pts[0]] if self._mode == "ring" else pts))
        radius = 2.75 if len(pts) < 20 else 1.5
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(P["rhine_teal"]))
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
        self._array_box = QWidget(self)
        rows = QVBoxLayout(self._array_box)
        rows.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._array_box, 1)
        top, bottom = QHBoxLayout(), QHBoxLayout()
        rows.addLayout(top)
        rows.addLayout(bottom)
        top.setSpacing(4)
        bottom.setSpacing(6)
        self._title = QLabel(self)
        set_widget_semantic_props(self._title, role="card_title", repolish=False)
        self._title.setTextFormat(Qt.TextFormat.PlainText)
        self._title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._title.setFont(ui_font(9.5, bold=True))
        top.addWidget(self._title, 1)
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
        self._grid = QComboBox(self)
        self._grid.setObjectName("worldBuild_grid")
        self._grid.setAccessibleName("控制点网格吸附")
        self._grid.setToolTip("只吸附控制点的 X、Z 坐标，高度与阵列间距不受限")
        self._grid.addItem("不吸附 ▾", 0.0)
        for step in (0.1, 0.25, 0.5, 1.0, 5.0):
            self._grid.addItem(f"{step:g} m ▾", step)
        self._grid.setFixedSize(90, 30)
        top.addWidget(self._grid)
        leave = self._button("cancel", "退出")
        leave.setToolTip("退出放置 · 右键或 Esc")
        leave.clicked.connect(self.dismiss)
        top.addWidget(leave)

        self._count = QSpinBox(self)
        self._count.setObjectName("worldBuild_count")
        self._count.setAccessibleName("阵列数量")
        self._count.setRange(2, MAX_BATCH)
        self._count.setValue(8)
        self._count.setSuffix(" 个")
        self._count.setFixedSize(82, 32)
        bottom.addWidget(self._count)
        self._coords = QPlainTextEdit(self)
        self._coords.setObjectName("worldBuild_coordinates")
        self._coords.setAccessibleName("手动输入米制坐标")
        self._coords.setPlaceholderText("输入 X Z 或 X Y Z，换行或分号分隔")
        self._coords.setToolTip("单位为米 · 两列使用水面高度 · 可直接粘贴表格")
        self._coords.setTabChangesFocus(True)
        self._coords.setFixedHeight(36)
        self._coords.setMinimumWidth(0)
        bottom.addWidget(self._coords, 3)
        self._hint = QLabel(self)
        set_widget_semantic_props(self._hint, role="muted", repolish=False)
        self._hint.setObjectName("worldBuild_hint")
        self._hint.setTextFormat(Qt.TextFormat.PlainText)
        self._hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bottom.addWidget(self._hint, 2)
        self._reset = self._button("reset", "重选")
        self._reset.clicked.connect(self._clear)
        bottom.addWidget(self._reset)
        self._apply = QPushButton(self)
        self._apply.setObjectName("worldBuild_apply")
        self._apply.setFixedSize(106, 32)
        self._apply.setCursor(Qt.CursorShape.PointingHandCursor)
        set_widget_semantic_props(self._apply, variant="primary", repolish=False)
        self._apply.clicked.connect(self._commit)
        bottom.addWidget(self._apply)
        self._count.valueChanged.connect(self._refresh)
        self._grid.currentIndexChanged.connect(self._refresh)
        self._coords.textChanged.connect(self._refresh)

    def begin(self, component: str) -> None:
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
            self._brush.start(component.removeprefix("brush:"))
        else:
            self._title.setText(self._component_name())
            self._title.setToolTip(self._title.text())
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
        self._mode = mode
        self._buttons[mode].setChecked(True)
        self._count.setVisible(mode in ("line", "ring", "arc"))
        self._count.setMinimum(2 if mode == "line" else 3)
        self._coords.setVisible(mode == "points")
        self._reset.setVisible(mode != "free")
        self._apply.setVisible(mode != "free")
        self._clear()
        if mode == "points":
            self._coords.setFocus()

    @Slot()
    def _clear(self) -> None:
        self._anchors = ()
        self._coords.clear()
        self._refresh()

    def _message(self, text: str) -> None:
        self._hint.setText(text)
        self._hint.setToolTip(text)

    def _plan(self, anchors: Points) -> Points:
        grid = float(self._grid.currentData())
        if self._mode == "points":
            height = self._ctx.session.document.substores.engine3d_state.water_y
            points = parse_layout_points(self._coords.toPlainText(), height=height, grid=grid)
        else:
            mode = self._mode if len(anchors) == len(self._steps[self._mode]) else "points"
            points = layout_points(mode, anchors, count=self._count.value(), grid=grid)
        if len(points) > MAX_BATCH:
            raise ValueError(f"一次最多放置 {MAX_BATCH} 个对象")
        if any(abs(v) > 1e6 for point in points for v in point):
            raise ValueError("坐标超出可放置范围")
        return points

    @Slot()
    def _refresh(self) -> None:
        if not self.active:
            return
        self._clear_ghost()
        steps = self._steps[self._mode]
        ready = len(self._anchors) == len(steps)
        self._draft = ()
        points: Points = ()
        try:
            if self._anchors or self._mode == "points":
                points = self._plan(self._anchors)
            if ready:
                self._draft = points
                self._message(f"预览 {len(points)} 个点" + ("" if self._mode == "points" else " · 单击可调整末点"))
            else:
                self._message(f"{steps[len(self._anchors)]}   ·   右键或 Esc 退出")
        except ValueError as exc:
            self._message(str(exc))
        self._sketch.draw_plan(self._mode if ready else "", points)
        self._apply.setEnabled(bool(self._draft))
        self._apply.setText(f"放置 {len(self._draft)} 个" if self._draft else "确认放置")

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
        self.notice.emit(f"已放置 {self._title.text()} × {len(ids)} · Ctrl+Z 可撤销")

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

    def _pointer(self, event: QMouseEvent, *, click: bool) -> None:
        self._check_source()
        if not self.active or self._mode == "points":
            return
        steps = self._steps[self._mode]
        if not click and len(self._anchors) == len(steps):
            return
        point = self._pick(event, click=click)
        if point is None:
            self._clear_ghost()
            self._message("请指向可见水面，或切换到坐标录入")
            return
        anchors = (*self._anchors[: len(steps) - 1], point)
        try:
            points = self._plan(anchors)
        except ValueError as exc:
            self._clear_ghost()
            self._message(str(exc))
            return
        if click:
            if self._mode == "free":
                self._draft = points
                self._commit()
            else:
                self._anchors = anchors
                self._refresh()
            return
        # Native reprojection follows the cursor, not snapped or array positions.
        if self._mode == "free" and not self._grid.currentData():
            pos = event.position()
            self._ghost.queue(self._component, pos.x(), pos.y())
            if not self._trailing_move.isActive():
                self._flush_ghost()
        self._sketch.draw_plan(self._mode if len(anchors) == len(steps) else "", points)
        x, y, z = layout_points("free", (point,), count=1, grid=self._grid.currentData())[0]
        self._message(f"{steps[len(self._anchors)]}   ·   X {x:.2f}   Y {y:.2f}   Z {z:.2f} m")

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is not self._surface:
            return False
        kind = event.type()
        if self.active and self._mode == "brush":
            return self._brush.handle(event)
        if isinstance(event, QMouseEvent) and kind == QEvent.Type.MouseButtonRelease:
            if event.button() in self._captured:
                self._captured.discard(event.button())
                return True
            self._view_until = 0.0
        if not self.active:
            return False
        if kind in (
            QEvent.Type.Wheel,
            QEvent.Type.Resize,
            QEvent.Type.KeyPress,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.Leave,
            QEvent.Type.Hide,
            QEvent.Type.WindowDeactivate,
        ):
            self._clear_ghost()
            self._view_until = 0.0
        if not self.isVisible():
            return False
        if isinstance(event, QKeyEvent) and kind == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.dismiss()
                return True
            if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return) and self._draft:
                self._commit()
                return True
        if not isinstance(event, QMouseEvent) or event.buttons() & _MIDDLE:
            return False
        if kind == QEvent.Type.MouseMove:
            self._pointer(event, click=False)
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
            self._pointer(event, click=True)
        return True
