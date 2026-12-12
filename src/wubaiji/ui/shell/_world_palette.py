"""Compact construction tools. The scene host owns placement, imports and document changes."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import Any, Final

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal, Slot
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QPen, QPolygonF, QResizeEvent, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.panels.scene3d.cards import build_device_card_pixmap
from wubaiji.ui.panels.scene3d.catalog import (
    AUXILIARY_BY_KEY,
    FAMILY_LABELS,
    AuxiliaryComponentCard,
    Scene3DDeviceCard,
    load_builtin_device_cards,
)
from wubaiji.ui.panels.scene3d.world_builder import library_profiles
from wubaiji.ui.theme.icons import load_tabler_pixmap
from wubaiji.ui.theme.painting import chamfer_path, paint_canvas_bed, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import BRAND_ORANGE, RHINE_PALETTE

# Compact display copy only. The keys, accessible names and operations come from the scene library.
_TOOLS: Final = (
    ("projector", "投影机", "视频投射"),
    ("wall", "LED 冰屏", "透明屏幕"),
    ("waterscreen_arc", "弧形水幕", "雾化投影"),
    ("fill", "补光点", "虚拟光源"),
    ("scene_model", "场景模型", "导入文件"),
)
_HEADER: Final = 38
_OPEN: Final = 112
_CENTER: Final = Qt.AlignmentFlag.AlignCenter
_LEFT: Final = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
_PAGES: Final = (("stage", "舞台"), ("devices", "设备库"), ("terrain", "地形"))


@dataclass(frozen=True, slots=True)
class _Entry:
    key: str
    label: str
    detail: str
    group: str = ""
    keywords: str = ""
    device: Scene3DDeviceCard | None = None


type _Choice = AuxiliaryComponentCard | _Entry

_BRUSHES: Final = (
    _Entry("brush:land", "地块", "铺设草地"),
    _Entry("brush:water", "水面", "绘制水域"),
    _Entry("brush:house", "房屋", "单栋建筑"),
    _Entry("brush:village", "村庄", "成组建筑"),
    _Entry("brush:bridge", "桥梁", "跨越水面"),
    _Entry("brush:tree", "林木", "种植树木"),
    _Entry("brush:erase", "擦除", "清除地形"),
)


def _devices(ctx: Any) -> tuple[_Entry, ...]:
    """Resolve the same identifiers and profile precedence as WorldBuilder."""
    builtins = {card.card_id: card for card in load_builtin_device_cards()}
    rows: list[_Entry] = []
    seen: set[str] = set()
    if ctx is not None:
        doc = ctx.session.document
        authored = {item.id for item in doc.fixture_profiles}
        for item in library_profiles(doc, getattr(ctx, "effects", None)):
            if not item.id or item.id in seen:
                continue
            seen.add(item.id)
            group = "工程" if item.id in authored else "设备库"
            family = FAMILY_LABELS.get(item.family, item.family)
            device = builtins.get(item.id)
            keywords = f"{item.name} {item.id} {item.family} {family} {group}"
            if device is not None:
                keywords += f" {device.name} {device.family_label} {device.family_id} 内置"
            rows.append(
                _Entry(
                    f"fixture:{item.id}",
                    item.name,
                    f"{group} · {item.effective_channel_count()} 通道",
                    group,
                    keywords.casefold(),
                    device,
                )
            )
    for card in builtins.values():
        if card.card_id not in seen:
            rows.append(
                _Entry(
                    f"fixture:{card.card_id}",
                    card.name,
                    f"{card.family_label} · {card.channel_count} 通道",
                    "内置",
                    f"{card.name} {card.card_id} {card.family_id} {card.family_label} 内置".casefold(),
                    card,
                )
            )
    return tuple(rows)


def _tone(name: str) -> QColor:
    return QColor(RHINE_PALETTE[name])


def _polygon(*points: tuple[int, int]) -> QPolygonF:
    return QPolygonF([QPointF(x, y) for x, y in points])


def _house(p: QPainter, x: int, y: int, scale: float) -> None:
    p.save()
    p.translate(x, y)
    p.scale(scale, scale)
    p.setBrush(_tone("archive_paper"))
    p.drawPolygon(_polygon((2, 11), (10, 1), (19, 11), (19, 23), (2, 23)))
    p.setBrush(_tone("archive_line"))
    p.drawPolygon(_polygon((19, 11), (26, 8), (26, 20), (19, 23)))
    p.setBrush(_tone("rhine_amber"))
    p.drawPolygon(_polygon((10, 1), (18, 0), (28, 9), (19, 12)))
    p.drawLine(0, 13, 10, 1)
    p.setBrush(_tone("archive_amber_text"))
    p.drawRect(8, 15, 5, 8)
    p.setBrush(_tone("archive_amber"))
    p.drawEllipse(QPointF(10, 9), 2, 2)
    p.restore()


def _tree(p: QPainter, x: int, y: int, scale: float) -> None:
    p.save()
    p.translate(x, y)
    p.scale(scale, scale)
    p.setBrush(_tone("archive_amber_text"))
    p.drawRect(7, 16, 3, 10)
    p.setBrush(_tone("rhine_teal"))
    p.drawPolygon(_polygon((8, 0), (15, 10), (12, 10), (17, 20), (0, 20), (5, 10), (2, 10)))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(_tone("rhine_teal").lighter(145))
    p.drawPolygon(_polygon((8, 3), (8, 18), (3, 18), (7, 9), (5, 9)))
    p.restore()


def _brush_symbol(p: QPainter, key: str) -> None:
    """Tiny isometric terrain tiles drawn with the shared ivory palette."""
    ink = _tone("muted_selected")
    outline = QPen(ink, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(outline)
    if key == "erase":
        p.setBrush(_tone("workbench_viewer").lighter(135))
        p.drawPolygon(_polygon((3, 24), (22, 4), (36, 17), (20, 33), (12, 33)))
        p.setBrush(_tone("archive_paper"))
        p.drawPolygon(_polygon((3, 24), (11, 16), (25, 28), (20, 33), (12, 33)))
        p.drawLine(11, 33, 37, 33)
        p.drawLine(30, 29, 33, 29)
        return
    water = key in ("water", "bridge")
    tint = _tone("workbench_topview") if water else _tone("status_ok").lighter(160)
    p.setBrush(tint if water else _tone("archive_amber_text").lighter(140))
    p.drawPolygon(_polygon((2, 24), (20, 15), (38, 24), (38, 29), (20, 38), (2, 29)))
    p.drawLine(20, 32, 20, 38)
    p.setBrush(tint.lighter(154))
    p.drawPolygon(_polygon((2, 24), (20, 14), (38, 24), (20, 33)))
    if key == "land":
        p.setBrush(tint.lighter(145))
        p.drawPolygon(_polygon((5, 19), (5, 15), (20, 7), (33, 14), (33, 19), (18, 26)))
        p.drawPolyline(_polygon((5, 15), (18, 22), (33, 14)))
        p.drawLine(18, 22, 18, 26)
        p.drawPolyline(_polygon((13, 10), (17, 14), (22, 5)))
    elif key == "water":
        p.setBrush(_tone("workbench_topview"))
        p.drawEllipse(QPointF(20, 14), 5.5, 6.0)
        p.drawPolygon(_polygon((14, 13), (20, 2), (26, 13)))
        p.setPen(QPen(_tone("surface"), 1.7))
        p.drawLine(17, 12, 19, 9)
        p.drawArc(QRectF(10, 19, 20, 7), 185 * 16, 170 * 16)
    elif key == "house":
        _house(p, 6, 5, 1.0)
    elif key == "village":
        _house(p, 10, 2, 0.7)
        _house(p, 1, 12, 0.64)
        _house(p, 17, 13, 0.72)
    elif key == "bridge":
        p.setBrush(_tone("archive_amber"))
        p.drawPolygon(_polygon((2, 22), (7, 16), (17, 13), (25, 14), (36, 19), (36, 24), (23, 19), (15, 19), (2, 27)))
        for x, y in ((3, 21), (12, 15), (23, 14), (35, 19)):
            p.drawLine(x, y, x, y - 6)
        p.drawPolyline(_polygon((3, 15), (12, 9), (23, 8), (35, 13)))
    else:
        _tree(p, 20, 5, 0.84)
        _tree(p, 5, 1, 1.1)


def _symbol(p: QPainter, key: str, rect: QRectF, active: bool) -> None:
    """Five miniature elevation diagrams on the same 40-unit grid."""
    p.save()
    p.translate(rect.topLeft())
    p.scale(rect.width() / 40, rect.height() / 40)
    ink = _tone("ink" if active else "muted_selected")
    stroke = QPen(ink, 1.65, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    tint = _tone("selected_strong" if active else "track_bg")
    p.setBrush(tint)
    p.setPen(stroke)
    if key.startswith("brush:"):
        _brush_symbol(p, key.removeprefix("brush:"))
    elif key == "projector":
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(_polygon((23, 17), (39, 7), (39, 33), (23, 23)))
        p.setPen(stroke)
        p.setBrush(_tone("surface"))
        p.drawRoundedRect(QRectF(2, 12, 20, 16), 3, 3)
        p.setBrush(tint)
        p.drawPolygon(_polygon((21, 16), (27, 14), (27, 26), (21, 24)))
        p.drawLine(6, 23, 11, 23)
        p.drawLine(6, 19, 11, 19)
        p.drawLine(6, 30, 8, 30)
        p.drawLine(16, 30, 18, 30)
    elif key == "wall":
        p.drawPolygon(_polygon((4, 10), (36, 5), (36, 35), (4, 30)))
        p.drawLine(4, 20, 36, 20)
        p.drawLine(13, 9, 13, 31)
        p.drawLine(24, 7, 24, 33)
        p.setBrush(_tone("surface"))
        p.drawPolygon(_polygon((24, 7), (36, 5), (36, 20), (24, 20)))
    elif key == "waterscreen_arc":
        p.drawChord(QRectF(2, 7, 36, 44), 0, 180 * 16)
        p.drawLine(20, 29, 20, 12)
        p.drawLine(20, 29, 10, 16)
        p.drawLine(20, 29, 30, 16)
        p.drawLine(12, 33, 28, 33)
    elif key == "fill":
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(_polygon((18, 20), (28, 10), (39, 31), (33, 37)))
        p.setPen(stroke)
        p.setBrush(_tone("surface"))
        p.drawPolygon(_polygon((5, 12), (15, 2), (27, 14), (17, 24)))
        p.drawLine(15, 26, 29, 12)
        p.drawLine(4, 19, 4, 26)
        p.drawLine(4, 26, 14, 26)
        p.drawLine(10, 26, 10, 34)
        p.drawLine(4, 34, 16, 34)
    else:
        p.drawPolygon(_polygon((4, 11), (20, 3), (36, 11), (36, 29), (20, 37), (4, 29)))
        p.setBrush(_tone("surface"))
        p.drawPolygon(_polygon((4, 11), (20, 3), (36, 11), (20, 19)))
        p.drawLine(20, 19, 20, 37)
        p.drawLine(12, 7, 28, 15)
    p.restore()


class _Tool(QAbstractButton):
    def __init__(self, card: _Choice, title: str, detail: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.bind(card, title, detail)

    def bind(self, card: _Choice, title: str, detail: str) -> None:
        self.card = card
        self.detail = detail
        self.setObjectName(f"world_{card.key}")
        self.setAccessibleName(card.label)
        self.setText(title)
        self.setCheckable(card.key != "scene_model")
        if card.key == "scene_model":
            self.setToolTip("选择本地 GLB、glTF、FBX 或 OBJ 文件，工程会保存模型引用。")
        elif card.key.startswith("brush:"):
            self.setToolTip(f"{card.label} · {detail}，右键取消")
        else:
            self.setToolTip(f"{card.label} · {detail}\n点击场景放置，右键取消")
        self.setAccessibleDescription(self.toolTip())
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            active = self.isChecked()
            rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            path = chamfer_path(rect, 5)
            bg = "surface_hover" if self.underMouse() else "surface"
            p.fillPath(path, _tone("selected_soft" if active else bg))
            edge = "border_hover" if self.underMouse() else "hairline"
            p.strokePath(path, QPen(QColor(BRAND_ORANGE), 2) if active else QPen(_tone(edge), 1))
            if active:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(BRAND_ORANGE))
                x = self.width()
                p.drawPolygon(_polygon((x - 19, 1), (x - 6, 1), (x - 1, 6), (x - 1, 19)))
            if self.hasFocus() and not active:
                p.strokePath(chamfer_path(rect.adjusted(3, 3, -3, -3), 3), QPen(_tone("focus_ring"), 1))
            if self.isDown():
                p.translate(0, 1)
            self._draw_content(p, active)

    def _draw_content(self, p: QPainter, active: bool) -> None:
        w, h = self.width(), self.height()
        if isinstance(self.card, _Entry) and self.card.key.startswith("fixture:"):
            self._draw_device(p, self.card, active)
            return
        p.setFont(ui_font(10.5, bold=True))
        tw = p.fontMetrics().horizontalAdvance(self.text())
        p.setPen(_tone("ink"))
        if w < tw + 62 or w < 126:
            _symbol(p, self.card.key, QRectF((w - 28) / 2, 6, 28, 28), active)
            p.setFont(ui_font(9, bold=True))
            title = "导入模型" if self.card.key == "scene_model" else self.text()
            if p.fontMetrics().horizontalAdvance(title) > w - 12:
                title = self.card.badge if isinstance(self.card, AuxiliaryComponentCard) else self.text()
            p.drawText(QRectF(1, 33, w - 2, h - 37), _CENTER, title)
            return
        x = (w - max(tw, 58) - 48) / 2
        _symbol(p, self.card.key, QRectF(x, (h - 36) / 2, 36, 36), active)
        p.drawText(QRectF(x + 48, h / 2 - 21, w - x - 49, 23), _LEFT, self.text())
        p.setFont(ui_font(8.5))
        p.setPen(_tone("accent" if active else "muted"))
        p.drawText(QRectF(x + 48, h / 2 + 2, w - x - 49, 19), _LEFT, self.detail)

    def _draw_device(self, p: QPainter, entry: _Entry, active: bool) -> None:
        w, h = self.width(), self.height()
        if entry.device is not None:
            thumb = build_device_card_pixmap(entry.device, size=84)
        else:
            thumb = load_tabler_pixmap("bulb", size=44, color=_tone("rhine_code").name())
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        side = 45 if entry.device else 30
        p.drawPixmap((56 - side) // 2, (h - side) // 2, side, side, thumb)
        for text, y, title in ((entry.label, h / 2 - 22, True), (entry.detail, h / 2 + 2, False)):
            p.setFont(ui_font(9.5 if title else 8, bold=title))
            p.setPen(_tone("ink" if title else "accent" if active else "muted"))
            label = p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, max(0, w - 66))
            p.drawText(QRectF(56, y, w - 62, 20), _LEFT, label)


class _Header(QAbstractButton):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.current: _Choice | None = None
        self.page = "stage"
        self.setObjectName("world_fold")
        self.setText("收起")
        self.setAccessibleName("收起舞台搭建栏")
        self.setFixedHeight(_HEADER)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def hint(self) -> str:
        if self.current is not None:
            if self.current.key.startswith("brush:"):
                return f"{self.current.label}   ·   右键取消"
            action = "点击场景放置  ·  右键取消"
            if self.width() < 390 and isinstance(self.current, AuxiliaryComponentCard):
                return f"{self.current.badge}  点击场景放置  右键取消"
            return f"{self.current.label}     /     {action}"
        if self.page == "terrain":
            return "选择画笔，编辑舞台周围的地形"
        if self.page == "devices":
            return "滚轮浏览设备"
        return "展开选择组件" if self.isChecked() else "选择组件，再点击场景放置"

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            w = self.width()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(BRAND_ORANGE))
            p.drawPolygon(_polygon((15, 16), (25, 11), (35, 16), (25, 21)))
            p.setPen(QPen(_tone("ink"), 1.7))
            p.drawPolyline(_polygon((15, 21), (25, 26), (35, 21)))
            x = 43
            if self.page == "stage" and w >= (505 if self.current else 390):
                p.setFont(ui_font(10.5, bold=True))
                p.drawText(QRectF(x, 0, 90, _HEADER), _LEFT, "舞台搭建")
                x += 74
                p.setPen(QPen(_tone("border"), 1))
                p.drawLine(x, 12, x, 26)
                x += 16
            p.setFont(ui_font(9.0, bold=self.current is not None))
            p.setPen(_tone("accent" if self.current is not None else "muted"))
            if w >= x + 125:
                hint = p.fontMetrics().elidedText(self.hint(), Qt.TextElideMode.ElideRight, w - x - 80)
                p.drawText(QRectF(x, 0, w - x - 80, _HEADER), _LEFT, hint)
            hot = self.underMouse() or self.hasFocus()
            p.setPen(QPen(_tone("accent" if hot else "muted_selected"), 1.6))
            p.setFont(ui_font(9.0, bold=True))
            p.drawText(QRectF(w - 70, 0, 38, _HEADER), _CENTER, self.text())
            y = -2 if self.isChecked() else 2
            p.drawPolyline(_polygon((w - 28, 19 - y), (w - 23, 19 + y), (w - 18, 19 - y)))


class WorldPalette(QWidget):
    """Raise component requests only. A model request delegates immediately to the file picker."""

    selected = Signal(str)
    cancelled = Signal()
    _document_changed = Signal()

    def __init__(self, parent: QWidget | None = None, *, ctx: Any = None) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._page = "stage"
        self._profiles: object = None
        self._entries: tuple[_Entry, ...] = ()
        self._matches: tuple[_Entry, ...] = ()
        self._first = 0
        self._capacity = 1
        self.setObjectName("world_palette")
        self.setAccessibleName("舞台搭建")
        self.setMinimumWidth(296)
        self.setMaximumWidth(980)
        self.setFixedHeight(_OPEN)
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._header = _Header(self)
        self._header.clicked.connect(self._fold)
        layout.addLayout(self._top_row())
        row = QHBoxLayout()
        row.setContentsMargins(9, 0, 9, 9)
        row.setSpacing(6)
        self._tools: list[_Tool] = []
        for key, title, detail in _TOOLS:
            self._tools.append(self._add_card(row, AUXILIARY_BY_KEY[key], title, detail))
        self._terrain = [self._add_card(row, item, item.label, item.detail) for item in _BRUSHES]
        self._previous = self._arrow(row, -1)
        self._empty = QLabel("没有匹配的设备，请调整筛选条件", self)
        self._empty.setObjectName("world_empty")
        self._empty.setAlignment(_CENTER)
        set_widget_semantic_props(self._empty, role="muted", repolish=False)
        row.addWidget(self._empty, 1)
        # Bind only the current page. A project can have thousands of profiles.
        self._slots = [self._add_card(row, _Entry("", "", ""), "", "") for _ in range(5)]
        self._next = self._arrow(row, 1)
        layout.addLayout(row, 1)
        self._row = row
        self._sync_page()
        if ctx is not None:
            self._document_changed.connect(self._sync_profiles)
            unsubscribe = ctx.session.subscribe_changes(lambda _doc: self._document_changed.emit())
            self.destroyed.connect(unsubscribe)

    @property
    def page(self) -> str:
        return self._page

    def _top_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(10, 0, 0, 0)
        row.setSpacing(0)
        self._tabs = QButtonGroup(self)
        self._pages: dict[str, QToolButton] = {}
        for index, (page, text) in enumerate(_PAGES):
            tab = QToolButton(self)
            tab.setObjectName(f"world_page_{page}")
            tab.setText(text)
            tab.setCheckable(True)
            tab.setChecked(index == 0)
            tab.setFixedWidth(60 if page == "devices" else 49)
            tab.setCursor(Qt.CursorShape.PointingHandCursor)
            tab.setProperty("segment", ("first", "middle", "last")[index])
            set_widget_semantic_props(tab, role="score_segment", repolish=False)
            self._tabs.addButton(tab)
            self._pages[page] = tab
            tab.clicked.connect(partial(self.show_page, page))
            row.addWidget(tab)
        row.addSpacing(9)
        self._origin = QComboBox(self)
        self._origin.setObjectName("world_device_group")
        self._origin.setAccessibleName("设备来源")
        self._origin.setFixedSize(92, 26)
        self._origin.addItem("全部来源 ▾", "")
        self._origin.addItem("当前工程 ▾", "工程")
        self._origin.addItem("已安装 ▾", "设备库")
        self._origin.addItem("内置水型 ▾", "内置")
        self._origin.currentIndexChanged.connect(self._filter)
        row.addWidget(self._origin)
        self._search = QLineEdit(self)
        self._search.setObjectName("world_device_filter")
        self._search.setAccessibleName("搜索设备、水型或编号")
        self._search.setPlaceholderText("搜索设备、水型或编号")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedHeight(26)
        self._search.textChanged.connect(self._filter)
        row.addWidget(self._search)
        self._range = QLabel(self)
        self._range.setObjectName("world_device_range")
        self._range.setAlignment(_CENTER)
        set_widget_semantic_props(self._range, role="muted", repolish=False)
        row.addWidget(self._range)
        row.addWidget(self._header, 1)
        return row

    def _add_card(self, row: QHBoxLayout, item: _Choice, title: str, detail: str) -> _Tool:
        button = _Tool(item, title, detail, self)
        button.clicked.connect(partial(self._choose, button))
        row.addWidget(button, 1)
        return button

    def _arrow(self, row: QHBoxLayout, direction: int) -> QToolButton:
        arrow = QToolButton(self)
        forward = direction > 0
        arrow.setObjectName("world_devices_next" if forward else "world_devices_previous")
        arrow.setAccessibleName("下一组设备" if forward else "上一组设备")
        arrow.setArrowType(Qt.ArrowType.RightArrow if forward else Qt.ArrowType.LeftArrow)
        arrow.setCursor(Qt.CursorShape.PointingHandCursor)
        arrow.setFixedSize(30, 46)
        set_widget_semantic_props(arrow, role="tool", repolish=False)
        arrow.clicked.connect(partial(self._scroll, direction))
        row.addWidget(arrow)
        return arrow

    def show_page(self, page: str) -> None:
        """Switch shelves, cancelling any active gesture before exposing another tool."""
        if page not in self._pages:
            raise ValueError("未知的建造分类")
        if page != self._page:
            self._cancel()
        self._page = self._header.page = page
        self._pages[page].setChecked(True)
        self._header.setChecked(False)
        self._fold(False)
        if page == "devices":
            self._load_devices()

    def _sync_page(self) -> None:
        expanded = not self._header.isChecked()
        for card in self._tools:
            card.setVisible(expanded and self._page == "stage")
        for card in self._terrain:
            card.setVisible(expanded and self._page == "terrain")
        self._sync_devices()
        self._header.update()

    @Slot()
    def _sync_profiles(self) -> None:
        if self._page == "devices" and self._profiles is not self._ctx.session.document.fixture_profiles:
            self._load_devices()

    def _load_devices(self) -> None:
        if self._ctx is not None:
            self._profiles = self._ctx.session.document.fixture_profiles
        self._entries = _devices(self._ctx)
        self._filter()

    @Slot()
    def _filter(self) -> None:
        self._first = 0
        query = self._search.text().casefold().split()
        group = self._origin.currentData()
        # First placement promotes a built-in profile into the project. Keep
        # its original shelf membership and active gesture across promotion.
        self._matches = tuple(
            item
            for item in self._entries
            if (not group or item.group == group or (group == "内置" and item.device is not None))
            and all(k in item.keywords for k in query)
        )
        current = self._header.current
        if current and current.key.startswith("fixture:"):
            index = next((i for i, item in enumerate(self._matches) if item.key == current.key), None)
            if index is None:
                self._cancel()
            else:
                self._first = index // self._capacity * self._capacity
        self._sync_devices()

    def _sync_devices(self) -> None:
        enabled = self._page == "devices" and not self._header.isChecked()
        wide = self.width() >= 570
        self._origin.setVisible(enabled and wide)
        self._search.setVisible(enabled and self.width() >= 420)
        self._search.setFixedWidth(max(114, min(238, self.width() // 4)))
        self._range.setVisible(enabled and wide)
        self._empty.setVisible(enabled and not self._matches)
        self._capacity = max(1, min(len(self._slots), (self.width() - 92) // 163))
        total = len(self._matches)
        self._first = min(self._first, max(0, total - self._capacity))
        last = min(total, self._first + self._capacity)
        self._range.setText(f"   {self._first + 1}–{last} / {total}" if total else "   0 项")
        self._previous.setVisible(enabled and total > self._capacity)
        self._next.setVisible(enabled and total > self._capacity)
        self._previous.setEnabled(self._first > 0)
        self._next.setEnabled(last < total)
        for i, slot in enumerate(self._slots, self._first):
            active = enabled and i < last
            if active:
                item = self._matches[i]
                slot.bind(item, item.label, item.detail)
                slot.setChecked(self._header.current is not None and self._header.current.key == item.key)
            else:
                slot.setObjectName("")
            slot.setVisible(active)

    def _scroll(self, direction: int) -> None:
        # The last group may overlap its predecessor to fill the row. Align
        # navigation to group boundaries so going back restores the same cards.
        target = self._first - 1 if direction < 0 else self._first + self._capacity
        self._first = max(0, target // self._capacity * self._capacity)
        self._sync_devices()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._page == "devices":
            self._sync_devices()

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        delta = event.angleDelta().y() or event.angleDelta().x()
        if self._page == "devices" and delta and not self._header.isChecked():
            self._scroll(-1 if delta > 0 else 1)
            event.accept()
            return
        super().wheelEvent(event)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(880, self.height())

    def _fold(self, folded: bool) -> None:
        self._sync_page()
        self._row.setContentsMargins(9, 0, 9, 0 if folded else 9)
        self.setFixedHeight(_HEADER if folded else _OPEN)
        action = "展开" if folded else "收起"
        self._header.setText(action)
        self._header.setAccessibleName(f"{action}舞台搭建栏")
        self.updateGeometry()

    def _choose(self, tool: _Tool) -> None:
        if self._header.current is not None and self._header.current.key == tool.card.key:
            self._cancel()
            return
        if tool.card.key == "scene_model":
            self._cancel()
        else:
            self.clear_selection()
            tool.setChecked(True)
            self._header.current = tool.card
            self._header.setAccessibleDescription(self._header.hint())
            self._header.update()
        self.selected.emit(tool.card.key)

    def clear_selection(self) -> None:
        """Synchronise after placement, viewport cancellation or tool changes without re-emitting."""
        for tool in (*self._tools, *self._terrain, *self._slots):
            tool.setChecked(False)
        self._header.current = None
        self._header.setAccessibleDescription("")
        self._header.update()

    def _cancel(self) -> None:
        if self._header.current is not None:
            self.clear_selection()
            self.cancelled.emit()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            self._cancel()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            bounds = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            paint_canvas_bed(p, bounds, style="cream")
            p.setPen(QPen(_tone("border"), 1))
            p.drawRect(bounds)
