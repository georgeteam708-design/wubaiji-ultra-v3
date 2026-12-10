"""Warm-Ivory `MODIFIER_CANVAS_TOKENS` signal-chain graph canvas & ordered stack for Modifier Studio."""

from __future__ import annotations

import math
from typing import override

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QMouseEvent, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.painting import paint_canvas_bed, paint_floating_pill, qcolor, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import MODIFIER_CANVAS_TOKENS
from wubaiji.ui.widgets import ChamferCard, EmptyStateBanner

from .viewmodel import (
    MODIFIER_DOMAINS,
    MODIFIER_NODE_CATALOG,
    ModifierNodeState,
)


class _SignalGraphCanvas(QWidget):
    """Warm-Ivory `MODIFIER_CANVAS_TOKENS` signal-chain node graph matching `v2_modifier_studio.png`."""

    node_clicked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._nodes: tuple[ModifierNodeState, ...] = ()
        self._selected_id: str = ""
        self._hit_rects: list[tuple[str, QRectF]] = []
        self.setMinimumHeight(156)
        self.setMouseTracking(True)

    def set_graph(self, nodes: tuple[ModifierNodeState, ...], selected_id: str) -> None:
        self._nodes = nodes
        self._selected_id = selected_id
        self.update()

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            for nid, rect in self._hit_rects:
                if rect.contains(pos):
                    self.node_clicked.emit(nid)
                    event.accept()
                    return
        super().mousePressEvent(event)

    def _paint_grid(self, p: QPainter, rect: QRectF) -> None:
        minor_pen = QPen(qcolor(MODIFIER_CANVAS_TOKENS["grid_minor"]), 1.0)
        major_pen = QPen(qcolor(MODIFIER_CANVAS_TOKENS["grid_major"]), 1.0)
        step = 18
        for idx, x in enumerate(range(0, int(rect.width()), step)):
            p.setPen(major_pen if idx % 4 == 0 else minor_pen)
            p.drawLine(QPointF(float(x), rect.top()), QPointF(float(x), rect.bottom()))
        for idx, y in enumerate(range(0, int(rect.height()), step)):
            p.setPen(major_pen if idx % 4 == 0 else minor_pen)
            p.drawLine(QPointF(rect.left(), float(y)), QPointF(rect.right(), float(y)))

    def _paint_node_box(
        self,
        p: QPainter,
        rect: QRectF,
        title: str,
        subtitle: str,
        *,
        header_token: str,
        selected: bool,
        bypassed: bool,
    ) -> None:
        p.save()
        # Soft drop shadow
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qcolor("shadow_soft", 24))
        p.drawRoundedRect(rect.translated(0.0, 2.5), 6.0, 6.0)

        # Paper body
        paper_col = qcolor(MODIFIER_CANVAS_TOKENS["node_paper"] if not bypassed else "panel")
        p.setBrush(paper_col)
        border_col = qcolor(MODIFIER_CANVAS_TOKENS["amber"] if selected else "border")
        p.setPen(QPen(border_col, 2.0 if selected else 1.0))
        p.drawRoundedRect(rect, 6.0, 6.0)

        # Header band
        hdr = QRectF(rect.left() + 1.0, rect.top() + 1.0, rect.width() - 2.0, 22.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qcolor(header_token))
        p.drawRoundedRect(hdr, 5.0, 5.0)
        p.drawRect(QRectF(hdr.left(), hdr.center().y(), hdr.width(), hdr.height() * 0.5))

        p.setFont(ui_font(8.5, bold=True))
        p.setPen(qcolor(MODIFIER_CANVAS_TOKENS["ink"]))
        p.drawText(
            hdr.adjusted(8.0, 0.0, -6.0, 0.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            p.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, max(20, int(hdr.width() - 14.0))),
        )

        p.setFont(ui_font(7.5, bold=False))
        p.setPen(qcolor("muted"))
        body = rect.adjusted(8.0, 24.0, -8.0, -4.0)
        p.drawText(
            body,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            p.fontMetrics().elidedText(subtitle, Qt.TextElideMode.ElideRight, max(20, int(body.width()))),
        )
        p.restore()

    def _paint_wire(self, p: QPainter, start: QPointF, end: QPointF, *, active: bool) -> None:
        p.save()
        dx = max(24.0, abs(end.x() - start.x()) * 0.45)
        path = QPainterPath(start)
        path.cubicTo(QPointF(start.x() + dx, start.y()), QPointF(end.x() - dx, end.y()), end)
        col = qcolor(MODIFIER_CANVAS_TOKENS["amber"] if active else MODIFIER_CANVAS_TOKENS["wire"])
        p.setPen(QPen(col, 1.8 if active else 1.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        # Midpoint direction chevron
        mid = path.pointAtPercent(0.55)
        ahead = path.pointAtPercent(0.58)
        vx, vy = ahead.x() - mid.x(), ahead.y() - mid.y()
        mag = math.hypot(vx, vy)
        if mag > 1e-4:
            ux, uy = vx / mag, vy / mag
            nx, ny = -uy, ux
            tri = QPainterPath(QPointF(mid.x() + ux * 4.5, mid.y() + uy * 4.5))
            tri.lineTo(QPointF(mid.x() - ux * 3.0 + nx * 2.8, mid.y() - uy * 3.0 + ny * 2.8))
            tri.lineTo(QPointF(mid.x() - ux * 3.0 - nx * 2.8, mid.y() - uy * 3.0 - ny * 2.8))
            tri.closeSubpath()
            p.fillPath(tri, col)

        # Port circles
        p.setPen(QPen(qcolor("border"), 1.2))
        p.setBrush(qcolor("surface_elevated"))
        p.drawEllipse(start, 4.0, 4.0)
        p.drawEllipse(end, 4.0, 4.0)
        p.restore()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        _ = event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect())
        paint_canvas_bed(p, rect, style="modifier", top_rim=True)
        self._paint_grid(p, rect)

        # Floating status pill
        pill = QRectF(10.0, 8.0, 178.0, 26.0)
        paint_floating_pill(p, pill, radius=8.0)
        p.setFont(ui_font(8.0, bold=True))
        p.setPen(qcolor(MODIFIER_CANVAS_TOKENS["ink"]))
        total_nodes = len(self._nodes) + 2
        p.drawText(pill, Qt.AlignmentFlag.AlignCenter, f"信号路由 · {total_nodes} 个节点 · {total_nodes - 1} 条连线")

        # Layout: Input -> [active chain nodes...] -> Output
        chain_items: list[tuple[str, str, str, str, bool, bool]] = [
            ("__input__", "信号输入", "标量 0 – 1", "score_fx_pill", False, False),
        ]
        for node in self._nodes:
            sub = "已旁通" if not node.enabled else ("独奏" if node.solo else node.domain)
            chain_items.append(
                (
                    node.node_id,
                    node.title,
                    sub,
                    "score_route_pill" if node.enabled else "input",
                    node.node_id == self._selected_id,
                    not node.enabled,
                )
            )
        chain_items.append(("__output__", "信号输出", "标量 0 – 1", "hold_bg", False, False))

        n = len(chain_items)
        margin_x = 18.0
        gap_x = 24.0
        usable_w = max(120.0, rect.width() - margin_x * 2.0 - gap_x * max(1, n - 1))
        card_w = max(86.0, min(142.0, usable_w / max(1, n)))
        card_h = 66.0
        total_w = n * card_w + (n - 1) * gap_x
        start_x = max(margin_x, (rect.width() - total_w) * 0.5)
        cy = max(44.0, (rect.height() - card_h) * 0.5 + 10.0)

        rects: list[QRectF] = []
        self._hit_rects.clear()
        for idx, (nid, title, sub, hdr_tok, sel, byp) in enumerate(chain_items):
            r = QRectF(start_x + idx * (card_w + gap_x), cy, card_w, card_h)
            rects.append(r)
            if not nid.startswith("__"):
                self._hit_rects.append((nid, r))
            self._paint_node_box(p, r, title, sub, header_token=hdr_tok, selected=sel, bypassed=byp)

        for idx in range(len(rects) - 1):
            a, b = rects[idx], rects[idx + 1]
            self._paint_wire(
                p,
                QPointF(a.right(), a.center().y()),
                QPointF(b.left(), b.center().y()),
                active=(chain_items[idx][4] or chain_items[idx + 1][4]),
            )
        p.end()


class ModifierChainView(QWidget):
    """Thin view displaying the 5-domain node palette, Warm-Ivory graph canvas, and ordered stack."""

    domain_selected = Signal(str)
    add_node_requested = Signal(str)
    node_selected = Signal(str)
    bypass_toggled = Signal(str, bool)
    solo_toggled = Signal(str, bool)
    move_requested = Signal(str, int)
    remove_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        set_widget_semantic_props(self, role="chain-view", repolish=False)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # 5 domain filter tabs
        domain_row = QHBoxLayout()
        domain_row.setSpacing(4)
        self._domain_btns: dict[str, QPushButton] = {}
        for dom_id, label in MODIFIER_DOMAINS:
            btn = QPushButton(label, self)
            btn.setCheckable(True)
            set_widget_semantic_props(btn, role="pill", active=(dom_id == "all"), repolish=False)
            btn.clicked.connect(lambda _=False, d=dom_id: self.domain_selected.emit(d))
            self._domain_btns[dom_id] = btn
            domain_row.addWidget(btn)
        domain_row.addStretch(1)
        root.addLayout(domain_row)

        # Palette grid for adding any of the 11 node kinds
        self._palette_host = QWidget(self)
        self._palette_grid = QGridLayout(self._palette_host)
        self._palette_grid.setContentsMargins(0, 0, 0, 0)
        self._palette_grid.setSpacing(4)
        root.addWidget(self._palette_host)

        # Center splitter: Warm-Ivory Signal Graph Canvas + Ordered Stack
        center_split = QSplitter(Qt.Orientation.Vertical, self)
        self._graph_canvas = _SignalGraphCanvas(center_split)
        self._graph_canvas.node_clicked.connect(self.node_selected.emit)
        center_split.addWidget(self._graph_canvas)

        self._stack_switch = QStackedWidget(center_split)
        self._empty_banner = EmptyStateBanner(
            "尚未添加修改器",
            "从上方修改器库点击节点添加到信号链，点击信号路由图节点即可检查参数。",
            icon_name="git-merge",
            parent=self._stack_switch,
        )
        self._stack_switch.addWidget(self._empty_banner)

        scroll = QScrollArea(self._stack_switch)
        scroll.setWidgetResizable(True)
        self._stack_host = QWidget(scroll)
        self._stack_layout = QVBoxLayout(self._stack_host)
        self._stack_layout.setContentsMargins(2, 2, 2, 2)
        self._stack_layout.setSpacing(6)
        scroll.setWidget(self._stack_host)
        self._stack_switch.addWidget(scroll)

        center_split.addWidget(self._stack_switch)
        center_split.setSizes([185, 220])
        root.addWidget(center_split, 1)

    def set_state(
        self,
        domain: str,
        nodes: tuple[ModifierNodeState, ...],
        selected_id: str,
    ) -> None:
        for dom_id, btn in self._domain_btns.items():
            btn.blockSignals(True)
            is_act = dom_id == domain
            btn.setChecked(is_act)
            set_widget_semantic_props(btn, active=is_act)
            btn.blockSignals(False)

        self._graph_canvas.set_graph(nodes, selected_id)
        self._stack_switch.setCurrentIndex(1 if nodes else 0)

        while self._palette_grid.count():
            item = self._palette_grid.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.deleteLater()

        specs = [s for s in MODIFIER_NODE_CATALOG if domain == "all" or s.domain == domain]
        cols = 3
        for idx, spec in enumerate(specs):
            btn = QPushButton(f"+ {spec.title}", self._palette_host)
            set_widget_semantic_props(btn, role="pill", repolish=False)
            btn.clicked.connect(lambda _=False, k=spec.kind: self.add_node_requested.emit(k))
            self._palette_grid.addWidget(btn, idx // cols, idx % cols)

        while self._stack_layout.count():
            item = self._stack_layout.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.deleteLater()

        for idx, node in enumerate(nodes):
            card = ChamferCard(
                f"{idx + 1}. {node.title}",
                subtitle=f"{node.domain} · {node.kind}",
                badge="SOLO" if node.solo else ("BYPASS" if not node.enabled else "ON"),
                accent_color="rhine_teal" if node.enabled else "disabled",
                clickable=True,
                parent=self._stack_host,
            )
            card.set_active(node.node_id == selected_id)
            card.clicked.connect(lambda nid=node.node_id: self.node_selected.emit(nid))

            ctrl = QHBoxLayout()
            ctrl.setSpacing(4)

            byp = QPushButton("旁路" if node.enabled else "启用", card)
            byp.setCheckable(True)
            byp.setChecked(not node.enabled)
            set_widget_semantic_props(byp, role="pill", active=(not node.enabled), repolish=False)
            byp.toggled.connect(lambda chk, nid=node.node_id: self.bypass_toggled.emit(nid, chk))
            ctrl.addWidget(byp)

            solo = QPushButton("独奏", card)
            solo.setCheckable(True)
            solo.setChecked(node.solo)
            set_widget_semantic_props(solo, role="pill", active=node.solo, repolish=False)
            solo.toggled.connect(lambda chk, nid=node.node_id: self.solo_toggled.emit(nid, chk))
            ctrl.addWidget(solo)

            up = QPushButton("↑", card)
            set_widget_semantic_props(up, role="pill", repolish=False)
            up.clicked.connect(lambda _=False, nid=node.node_id: self.move_requested.emit(nid, -1))
            ctrl.addWidget(up)

            down = QPushButton("↓", card)
            set_widget_semantic_props(down, role="pill", repolish=False)
            down.clicked.connect(lambda _=False, nid=node.node_id: self.move_requested.emit(nid, 1))
            ctrl.addWidget(down)

            rem = QPushButton("删", card)
            set_widget_semantic_props(rem, role="pill", variant="danger", repolish=False)
            rem.clicked.connect(lambda _=False, nid=node.node_id: self.remove_requested.emit(nid))
            ctrl.addWidget(rem)

            card.content_layout().addLayout(ctrl)
            self._stack_layout.addWidget(card)

        self._stack_layout.addStretch(1)
