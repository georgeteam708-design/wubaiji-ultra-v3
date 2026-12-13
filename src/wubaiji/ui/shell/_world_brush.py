"""Landscape brush toolbar and gesture transaction. Reuse the existing WB3D scene queue."""

from __future__ import annotations

import time
from typing import Any

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QResizeEvent
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from wubaiji.application.landscape import BRUSHES, Cell, LandscapePlan, LandscapeStroke, fixture_cells
from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure.world_environments import focus_world
from wubaiji.infrastructure.world_pick import StageView, read_stage_view
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props


class PlacementLabel(QLabel):
    """Keep a readable single line as the stage narrows, with the complete text on hover."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._full = ""

    def describe(self, text: str) -> None:
        self._full = text
        self.setToolTip(text)
        self.setAccessibleName(text)
        self._fit()

    def _fit(self) -> None:
        self.setText(
            self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, self.contentsRect().width())
        )

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()


class PlacementMenu(QComboBox):
    """Reserve the stylesheet's drop-down area for a consistent, visible indicator."""

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        super().paintEvent(event)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(self.palette().text().color())
            x, y = self.width() - 11, self.height() // 2
            painter.drawLine(x - 3, y - 1, x, y + 2)
            painter.drawLine(x, y + 2, x + 3, y - 1)


class LandscapeBar(QWidget):
    requested = Signal(object)
    sketch = Signal(object)
    dismissed = Signal()

    def __init__(self, ctx: Any, surface: QWidget, driver: Any, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("worldLandscape")
        self._ctx, self._surface, self._driver = ctx, surface, driver
        self._stroke: LandscapeStroke | None = None
        self._view: StageView | None = None
        self._plan: LandscapePlan | None = None
        self._preview = False
        self._last = 0.0
        self._kind = ""
        self._fixtures: Any = None
        self._positions: Any = None
        self._occupied: frozenset[Cell] = frozenset()
        self._drag = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self._top, self._bottom = top, bottom = QHBoxLayout(), QHBoxLayout()
        root.addLayout(top)
        root.addLayout(bottom)
        self._title = QLabel(self)
        set_widget_semantic_props(self._title, role="card_title", repolish=False)
        top.addWidget(self._title)
        self._radius = self._menu(top, "radius", "笔宽", ("单格", "七格", "十九格"))
        self._level = self._menu(top, "level", "地势", ("岸边", "台地", "高台"))
        self._angle = self._menu(top, "angle", "朝向", tuple(f"{v}°" for v in range(0, 360, 60)))
        self._reserve = self._menu(top, "reserve", "留白", ("关闭", "12 m", "24 m", "40 m"))
        self._reserve.setCurrentIndex(1)
        self._reserve.setToolTip("池区留白半径，以舞台原点为中心。关闭后仍会避开设备所在格。")
        top.addStretch()
        self._auto = QCheckBox("松开落笔", self)
        self._auto.setObjectName("brushAuto")
        self._auto.setChecked(True)
        self._auto.setToolTip("关闭后可在三维中预览，再按 Enter 确认")
        top.addWidget(self._auto)
        self._close = close = self._button("退出", "exit")
        close.clicked.connect(self.dismissed.emit)
        top.addWidget(close)
        self._hint = PlacementLabel(self)
        set_widget_semantic_props(self._hint, role="muted", repolish=False)
        self._hint.setObjectName("brushHint")
        bottom.addWidget(self._hint, 1)
        self._camera = camera = self._button("俯看", "camera")
        camera.setToolTip("俯看中心池区，方便勾画岸线")
        camera.clicked.connect(self._overlook)
        bottom.addWidget(camera)
        self._reset = self._button("重画", "reset")
        self._reset.clicked.connect(self.reset)
        bottom.addWidget(self._reset)
        self._apply = self._button("确认落笔", "apply")
        self._apply.clicked.connect(self._confirm)
        bottom.addWidget(self._apply)
        for option in (self._radius, self._angle, self._level, self._reserve):
            option.currentIndexChanged.connect(self.reset)
        self.hide()

    def _overlook(self) -> None:
        try:
            focus_world(self._ctx.render3d, construction=True)
        except (RuntimeError, ValueError, OSError, AttributeError):
            self._message("舞台视口尚未就绪")

    def _button(self, text: str, key: str) -> QPushButton:
        button = QPushButton(text, self)
        button.setObjectName("brush_" + key)
        button.setFixedSize(90 if key == "apply" else 60, 31)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if key == "apply":
            set_widget_semantic_props(button, variant="primary", repolish=False)
        else:
            set_widget_semantic_props(button, role="tool", repolish=False)
        return button

    def _menu(self, layout: QHBoxLayout, key: str, title: str, labels: tuple[str, ...]) -> QComboBox:
        box = PlacementMenu(self)
        box.setObjectName("brush_" + key)
        box.setAccessibleName(title)
        for label in labels:
            box.addItem(title + " " + label, label)
        box.setFixedHeight(31)
        layout.addWidget(box)
        return box

    def _message(self, text: str) -> None:
        self._hint.describe(text)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit_row(event.size().width())

    def _fit_row(self, width: int) -> None:
        compact = width < 478
        tiny = width < 338
        self._top.setSpacing(2 if tiny else 4)
        self._bottom.setSpacing(3 if compact else 6)
        self._title.setVisible(not compact)
        if tiny and self._top.indexOf(self._auto) >= 0:
            self._top.removeWidget(self._auto)
            self._bottom.insertWidget(1, self._auto)
        elif not tiny and self._bottom.indexOf(self._auto) >= 0:
            self._bottom.removeWidget(self._auto)
            self._top.insertWidget(self._top.indexOf(self._close), self._auto)
        self._auto.setText("自动" if compact else "松开落笔")
        self._auto.setAccessibleName("松开落笔")
        self._close.setFixedWidth(42 if compact else 48)
        self._camera.setFixedWidth(42 if compact else 56)
        self._reset.setFixedWidth(42 if compact else 56)
        self._apply.setText("落笔" if compact else "确认落笔")
        self._apply.setFixedWidth(60 if compact else 86)
        for box in (self._radius, self._level, self._angle, self._reserve):
            box.setFixedWidth(69 if compact else 94 if width < 530 else 108)
            for i in range(box.count()):
                prefix = "" if compact else box.accessibleName() + " "
                box.setItemText(i, prefix + box.itemData(i))
            if box is not self._reserve:
                box.setToolTip(box.accessibleName())

    def start(self, kind: str) -> None:
        self._kind = kind
        self._title.setText(dict(BRUSHES)[kind])
        self._angle.setVisible(kind in ("village", "house"))
        self._radius.setVisible(kind in ("tree", "land", "water", "erase"))
        self._level.setVisible(kind in ("land", "tree", "village", "house"))
        self._reserve.setVisible(kind != "erase")
        self._fit_row(self.width())
        self.reset()
        self.show()

    def _sync(self, doc: ProjectDocument | None) -> None:
        if self._driver is not None:
            self._driver.sync_scene(document=doc)

    def reset(self) -> None:
        self._drag = False
        self._stroke = self._view = self._plan = None
        self._last = 0.0
        if self._preview:
            self._preview = False
            self._sync(None)
        self.sketch.emit(())
        self._apply.setEnabled(False)
        self._reset.setEnabled(False)
        hints = {
            "bridge": "从一岸拖向另一岸 · 跨度 7–28 m",
            "erase": "仅擦除画笔景物 · 保留设备与导入模型",
            "water": "拖出景观水面 · 会替换经过的地块与建筑",
            "village": "点击生成环塔聚落 · 拖动铺开村庄",
        }
        self._message(hints.get(self._kind, "在水面上拖动 · 避开设备和池区留白"))

    def end(self) -> None:
        self.reset()
        self.hide()
        self._fixtures = self._positions = None
        self._occupied = frozenset()

    def _begin(self) -> None:
        self.reset()
        self._view = read_stage_view(self._ctx.render3d)
        if not self._view:
            raise ValueError("请等待三维视口就绪")
        doc = self._ctx.session.document
        env = doc.substores.engine3d_state
        if self._fixtures is not doc.fixtures or self._positions is not env.owned_positions:
            self._occupied = fixture_cells(doc)
            self._fixtures, self._positions = doc.fixtures, env.owned_positions
        self._stroke = LandscapeStroke(
            doc,
            self._kind,
            self._view.environment.water_y,
            radius=self._radius.currentIndex(),
            level=0 if self._level.isHidden() else self._level.currentIndex(),
            yaw=self._angle.currentIndex() * 60,
            reserve=(0, 12, 24, 40)[self._reserve.currentIndex()],
            occupied=self._occupied,
        )
        self._drag = True

    def _project(self, event: QMouseEvent, *, release: bool) -> None:
        if not self._drag or self._stroke is None or self._view is None:
            return
        view, surface = self._view, self._surface
        pos = event.position()
        point = view.project(pos.x(), pos.y(), surface.width(), surface.height(), allow_dry=True)
        if point is None:
            raise ValueError("请在场景地面范围内落笔")
        changed = self._stroke.sample(point)
        if not changed and not release:
            return
        plan = self._stroke.plan()
        self._plan = plan
        self.sketch.emit(plan.points)
        self._apply.setEnabled(bool(plan.changes))
        self._reset.setEnabled(True)
        if not plan.points:
            self._message("设备或池区留白内 · 可调整留白半径")
        elif not plan.changes:
            self._message("所选区域没有变化")
        else:
            self._message(f"{len(plan.points)} 格 · {plan.changes} 项变化 · Ctrl+Z 撤销整笔")
        if release:
            self._drag = False
            if self._auto.isChecked():
                self._confirm()
                return
        now = time.monotonic()
        if release or (now - self._last >= 0.09 and not getattr(self._driver, "scene_pending", False)):
            self._sync(plan.result)
            self._last = now
            self._preview = True

    def _confirm(self) -> None:
        if self._plan is not None and self._plan.changes:
            self.requested.emit(self._plan)
        else:
            if self._preview:
                self._preview = False
                self._sync(None)

    def accepted(self) -> None:
        self._preview = False
        self.reset()

    def handle(self, event: QEvent) -> bool:
        kind = event.type()
        if kind in (QEvent.Type.Hide, QEvent.Type.WindowDeactivate, QEvent.Type.Resize, QEvent.Type.Wheel):
            if self._drag:
                self.reset()
            return False
        if isinstance(event, QKeyEvent) and kind == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._confirm()
                return True
            if event.key() == Qt.Key.Key_Escape:
                self.dismissed.emit()
                return True
        if not isinstance(event, QMouseEvent):
            return False
        if event.button() == Qt.MouseButton.RightButton and kind == QEvent.Type.MouseButtonPress:
            self.dismissed.emit()
            return True
        if kind == QEvent.Type.MouseMove:
            if not self._drag:
                return False
        elif event.button() != Qt.MouseButton.LeftButton:
            return False
        try:
            if kind == QEvent.Type.MouseButtonPress:
                self._surface.setFocus(Qt.FocusReason.MouseFocusReason)
                self._begin()
            self._project(event, release=kind == QEvent.Type.MouseButtonRelease)
        except (TypeError, ValueError, IndexError, OverflowError) as exc:
            if self._kind != "bridge" or kind == QEvent.Type.MouseButtonRelease:
                self.reset()
            else:
                self._plan = None
                if self._preview:
                    self._preview = False
                    self._sync(None)
            self._message(str(exc))
            self._apply.setEnabled(False)
        return True
