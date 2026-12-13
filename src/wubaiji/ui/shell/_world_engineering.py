"""Read-only stage HUD. StageWorld owns the tick, tool routing and native stacking."""

from __future__ import annotations

from functools import partial
from html import escape
from math import isfinite
from typing import TYPE_CHECKING

from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFont, QKeyEvent, QPainter, QPaintEvent, QPen, QRegion, QResizeEvent, QShowEvent
from PySide6.QtWidgets import QWidget

from wubaiji.ui.theme.icons import load_tabler_icon
from wubaiji.ui.theme.motion import should_freeze_ui_motion
from wubaiji.ui.theme.painting import chamfer_path, mono_font, qcolor, ui_font
from wubaiji.ui.theme.tokens import RHINE_PALETTE

from ._builtin_registry_specs import PANEL_SPECS_BY_ID
from ._world_engineering_data import EngineeringData, EngineeringSnapshot
from ._world_home import Key
from ._world_hud import _plate
from ._world_hud_icons import paint_hud_icon
from ._world_palette_icons import paint_tool_icon

if TYPE_CHECKING:
    from wubaiji.application.context import ApplicationContext

_LEFT = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
_RIGHT = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
_CENTER = Qt.AlignmentFlag.AlignCenter
_TOOLS = (
    ("scene3d_objects", "对象", "选择舞台设备"),
    ("scene3d_properties", "属性", "调整位置与旋转"),
    ("topview", "俯视", "查看平面布局"),
    ("patch", "配接", "分配设备地址"),
    ("fixture_groups", "设备组", "管理设备分组"),
    ("programmer", "编程器", "编辑通道与效果"),
    ("timeline", "时间线", "编排轨道与片段"),
    ("monitor", "监视", "查看输出通道"),
)


def _text(p: QPainter, rect: QRectF, text: str, font: QFont, ink: str = "ink", align: Qt.AlignmentFlag = _LEFT) -> None:
    p.setFont(font)
    p.setPen(qcolor(ink))
    line = text.replace("\n", " ").replace("\r", " ")
    label = p.fontMetrics().elidedText(line, Qt.TextElideMode.ElideMiddle, int(rect.width()))
    p.drawText(rect, align, label)


def _status(s: EngineeringSnapshot) -> str:
    return "已修改" if s.dirty else "已保存" if s.has_path else "未保存"


def _position(value: float) -> str:
    return f"{value:z.3f} m" if isfinite(value) else "—"


def _summary(s: EngineeringSnapshot) -> str:
    lines = [
        f"{s.project_name} · {_status(s)}",
        f"设备 {s.fixture_count} · 设备组 {s.group_count} · 配接域 {s.universe_count}",
        f"输出配置 {s.protocol} · {s.output_count} 域",
    ]
    if s.position_m is not None:
        first = " · 首台" if s.selected_count > 1 else ""
        lines.extend(
            (
                f"已选 {s.selected_count} 台{first} · {s.fixture_name}",
                f"型号 {s.model or '未指定'} · {s.address}",
                "    ".join(f"{axis} {_position(v)}" for axis, v in zip("XYZ", s.position_m, strict=True)),
            )
        )
    else:
        lines.append("未选中设备")
    return "\n".join(lines)


class _ToolKey(Key):
    def __init__(self, strip: EngineeringStrip, index: int) -> None:
        pid, label, detail = _TOOLS[index]
        spec = PANEL_SPECS_BY_ID[pid]
        super().__init__(label, "", strip, partial(strip.tool_requested.emit, pid))
        self.glyph = load_tabler_icon(spec.icon_name, size=24)
        self.strip = strip
        self.index = index
        self.detail = detail
        self.setObjectName("worldEngineering_" + pid)
        self.setAccessibleName(spec.title)
        self.setAccessibleDescription(detail)
        self.setToolTip(f"{spec.title} · {detail}")
        self.setMinimumHeight(0)
        self.setMaximumHeight(100)
        if should_freeze_ui_motion():
            self._hover.setDuration(0)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.modifiers() == Qt.KeyboardModifier.NoModifier and self.strip.step(self.index, event.key()):
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
            r = QRectF(self.rect()).adjusted(1, 1, -1, -2)
            face = chamfer_path(r, 5)
            p.fillPath(face.translated(0, 1), qcolor("card_shadow"))
            p.fillPath(face, qcolor("surface"))
            hot = float(self._hover.currentValue() or 0)
            focused = self.hasFocus()
            if hot or focused or self.isDown():
                strength = 180 if self.isDown() else 110 if focused else round(90 * hot)
                p.fillPath(face, qcolor("selected_strong", strength))
            edge = "focus_ring" if focused else "border_hover" if hot else "hairline"
            p.strokePath(face, QPen(qcolor(edge), 2 if focused else 1))
            if self.isDown():
                p.translate(0, 1)
            self._caption(p, r)

    def _caption(self, p: QPainter, r: QRectF) -> None:
        wide = self.strip.columns == 1
        stacked = not wide and self.strip.row_height >= 56
        size = 24 if stacked or wide else 19
        font = ui_font(10 if stacked or wide else 9.5, bold=True)
        p.setFont(font)
        x = (r.width() - p.fontMetrics().horizontalAdvance(self.text()) - size - 5) / 2
        x = 12 if wide else r.center().x() - size / 2 if stacked else x + 1
        y = r.center().y() - size / 2 - (10 if stacked else 0)
        icon = QRectF(x, y, size, size)
        self.glyph.paint(p, icon.toRect())
        if wide:
            area = r.adjusted(46, 0, -6, 0)
            if self.strip.row_height >= 52:
                _text(p, area.translated(0, 10), self.detail, ui_font(8.5), "muted")
                area.translate(0, -9)
            _text(p, area, self.text(), font)
        elif stacked:
            _text(p, r.translated(0, 13), self.text(), font, align=_CENTER)
        else:
            _text(p, r.adjusted(size + 5, 0, 0, 0), self.text(), font, align=_CENTER)


class EngineeringStrip(QWidget):
    """One project plate, one selection plate and the stage's existing production tools."""

    tool_requested = Signal(str)

    def __init__(self, ctx: ApplicationContext, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("worldEngineering")
        self.setAccessibleName("工程控制栏")
        self.setFixedWidth(196)
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        self._data = EngineeringData(ctx)
        self._state: EngineeringSnapshot | None = None
        self.columns = 2
        self.row_height = 0
        self._tools_icon = load_tabler_icon("tools", size=22, color=RHINE_PALETTE["accent"])
        self._keys = tuple(_ToolKey(self, i) for i in range(len(_TOOLS)))
        self._project = QRect()
        self._selection = QRect()
        self._tools = QRect()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(196, 624)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        # Avoid indexing the patch while the stage is in play mode or showing the map.
        self.refresh()
        super().showEvent(event)

    def refresh(self) -> None:
        """Called from the existing stage snapshot. Idle calls schedule no paint."""
        state = self._data.snapshot()
        if state is self._state:
            return
        self._state = state
        summary = _summary(state)
        self.setAccessibleDescription(summary)
        self.setToolTip("<qt>" + escape(summary).replace("\n", "<br>") + "</qt>")
        self.update(self._project.united(self._selection))

    def step(self, index: int, key: int) -> bool:
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            offset = -1 if key == Qt.Key.Key_Left else 1
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            offset = -self.columns if key == Qt.Key.Key_Up else self.columns
        else:
            return False
        self._keys[(index + offset) % len(self._keys)].setFocus(Qt.FocusReason.TabFocusReason)
        return True

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        # Preserve all eight hit targets even at 400 px. A tall rail has room for named rows.
        h, w = self.height(), self.width()
        extra = max(0, h - 400)
        gap = min(10, 4 + extra // 50)
        self._project = QRect(0, 0, w, 112 + min(78, extra // 5))
        self._selection = QRect(0, self._project.height() + gap, w, 136 + min(130, extra // 3))
        top = self._selection.bottom() + 1 + gap
        self._tools = QRect(0, top, w, h - top)
        self.columns = 1 if self._tools.height() >= 376 else 2
        rows = len(self._keys) // self.columns
        grid = self._tools.adjusted(6, self._heading_height(), -6, -5)
        self.row_height = grid.height() // rows
        for index, key in enumerate(self._keys):
            row, col = divmod(index, self.columns)
            width = grid.width() // self.columns
            y = row * grid.height() // rows
            height = (row + 1) * grid.height() // rows - y
            key.setGeometry(grid.x() + col * width + 1, grid.y() + y, width - 2, height)
        mask = QRegion()
        for rect in (self._project, self._selection, self._tools):
            mask |= QRegion(chamfer_path(QRectF(rect), 9).toFillPolygon().toPolygon())
        self.setMask(mask)

    def _heading_height(self) -> int:
        return 33 if self._tools.height() >= 190 else 5

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            for rect, draw in (
                (self._project, self._draw_project),
                (self._selection, self._draw_selection),
                (self._tools, self._draw_tools),
            ):
                if event.rect().intersects(rect):
                    p.save()
                    p.translate(rect.topLeft())
                    box = QRectF(0, 0, rect.width(), rect.height())
                    _plate(p, box)
                    draw(p, box)
                    p.restore()

    def _draw_project(self, p: QPainter, r: QRectF) -> None:
        s = self._state
        if s is None:
            return
        extra = r.height() - 112
        head = QRectF(3, 3, r.width() - 6, 28 + extra * 0.22)
        p.fillPath(chamfer_path(head, 7), qcolor("ink"))
        paint_hud_icon(p, "file", QRectF(10, head.center().y() - 11, 22, 22), inverse=True)
        _text(p, head.adjusted(34, 0, -64, 0), "工程控制", ui_font(10, bold=True), "accent_fg")
        ink = "archive_amber" if s.dirty or not s.has_path else "glass_rim"
        _text(p, head.adjusted(105, 0, -10, 0), _status(s), ui_font(9, bold=True), ink, _RIGHT)
        name = QRectF(11, head.bottom(), r.width() - 22, 24 + extra * 0.27)
        _text(p, name, s.project_name or "未命名工程", ui_font(10.5, bold=True))
        stats = QRectF(7, name.bottom(), r.width() - 14, 34 + extra * 0.3)
        p.fillPath(chamfer_path(stats, 5), qcolor("input"))
        for i, (label, value) in enumerate(
            (("设备", s.fixture_count), ("设备组", s.group_count), ("配接域", s.universe_count))
        ):
            cell = QRectF(stats.x() + i * stats.width() / 3, stats.y(), stats.width() / 3, stats.height())
            if i:
                p.fillRect(QRectF(cell.x(), cell.y() + 6, 1, cell.height() - 12), qcolor("border"))
            _text(p, cell.translated(0, -7), str(value), mono_font(11, bold=True), "ink", _CENTER)
            _text(p, cell.translated(0, 8), label, ui_font(8.5), "muted_selected", _CENTER)
        line = QRectF(11, stats.bottom(), r.width() - 22, r.height() - stats.bottom() - 3)
        _text(p, line, "输出配置", ui_font(8.5), "muted")
        _text(p, line.adjusted(51, 0, 0, 0), f"{s.protocol} · {s.output_count} 域", ui_font(9, bold=True), align=_RIGHT)

    def _draw_selection(self, p: QPainter, r: QRectF) -> None:
        s = self._state
        if s is None:
            return
        extra = r.height() - 136
        head = QRectF(10, 3, r.width() - 20, 24 + extra * 0.16)
        paint_tool_icon(p, "devices", QRectF(9, head.center().y() - 10, 20, 20), True)
        if s.position_m is None:
            _text(p, head.adjusted(24, 0, 0, 0), "当前选择", ui_font(10, bold=True))
            self._draw_empty(p, r.adjusted(7, head.bottom(), -7, -7), empty=not s.fixture_count)
            return
        # Keep every address digit, even with five-digit universes and large selections.
        address = s.address if len(s.address) <= 10 else s.address.replace(" ", "")
        count = f"已选 {s.selected_count} 台" if s.selected_count < 1000 else f"已选 {s.selected_count}"
        _text(p, head.adjusted(23, 0, -82, 0), count, ui_font(9, bold=True), "accent")
        _text(p, head.adjusted(98, 0, 0, 0), address, mono_font(9, bold=True), "muted_selected", _RIGHT)
        name = QRectF(11, head.bottom(), r.width() - 22, 22 + extra * 0.17)
        prefix = "首台 · " if s.selected_count > 1 else ""
        _text(p, name, prefix + s.fixture_name, ui_font(10.5, bold=True))
        model = QRectF(11, name.bottom(), name.width(), 19 + extra * 0.1)
        _text(p, model, "型号  " + (s.model or "未指定"), ui_font(9), "muted")
        coords = QRectF(7, model.bottom() + 3, r.width() - 14, r.height() - model.bottom() - 10)
        p.fillPath(chamfer_path(coords, 5), qcolor("input"))
        for i, value in enumerate(s.position_m):
            height = coords.height() / 3
            row = QRectF(16, coords.y() + height * i, r.width() - 32, height)
            _text(p, row, "XYZ"[i], mono_font(10, bold=True), "accent")
            _text(p, row.adjusted(16, 0, 0, 0), _position(value), mono_font(10, bold=True), align=_RIGHT)

    def _draw_empty(self, p: QPainter, area: QRectF, *, empty: bool) -> None:
        p.fillPath(chamfer_path(area, 6), qcolor("input"))
        center = area.center()
        size = min(58, area.height() * 0.35)
        paint_hud_icon(p, "packages", QRectF(center.x() - size / 2, center.y() - size / 2 - 20, size, size))
        label = "暂无设备" if empty else "未选中设备"
        detail = "从设备库放置第一台设备" if empty else "在「对象」中选择设备"
        _text(p, area.translated(0, size / 2 - 6), label, ui_font(10, bold=True), align=_CENTER)
        _text(p, area.translated(0, size / 2 + 15), detail, ui_font(9), "muted", _CENTER)

    def _draw_tools(self, p: QPainter, r: QRectF) -> None:
        height = self._heading_height()
        if height > 5:
            self._tools_icon.paint(p, QRect(10, 6, 22, 22))
            _text(p, QRectF(36, 1, r.width() - 45, height), "常用工具", ui_font(10, bold=True))
