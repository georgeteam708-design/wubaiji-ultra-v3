"""HiDPI Warm-Ivory QPainter freehand audio modulation curve drawing panel."""

from __future__ import annotations

import math
from typing import Any, override

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.audio import AUDIO_MOD_SOURCE_KEYS
from wubaiji.ui.panels.audio.viewmodel import AudioModDrawViewModel
from wubaiji.ui.theme.painting import paint_floating_pill, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import (
    BRAND_ORANGE,
    BRAND_ORANGE_INK,
    BRAND_ORANGE_SELECTED,
    CANVAS_PAPER_TOKENS,
    RHINE_PALETTE,
)
from wubaiji.ui.widgets.canvas_base import PanZoomCanvasWidget


def _preset_curve_samples(kind: str, count: int = 25) -> list[tuple[float, float]]:
    """Generate normalized `(x, y)` samples for FL-style modulation curve presets."""
    pts: list[tuple[float, float]] = []
    for i in range(count):
        x = i / max(1, count - 1)
        if kind == "s_curve":
            y = 0.5 - 0.5 * math.cos(math.pi * x)
        elif kind == "step":
            y = 0.0 if x < 0.25 else (0.5 if x < 0.65 else 1.0)
        elif kind == "pulse":
            y = math.exp(-(((x - 0.5) / 0.18) ** 2))
        elif kind == "wave":
            y = 0.5 + 0.42 * math.sin(2.0 * math.pi * 2.0 * x)
        else:
            y = x**0.85
        pts.append((x, max(0.0, min(1.0, y))))
    return pts


class AudioModDrawCanvas(PanZoomCanvasWidget):
    """Warm-Ivory dotted parchment freehand curve canvas inheriting `PanZoomCanvasWidget`."""

    def __init__(self, vm: AudioModDrawViewModel, parent: QWidget | None = None) -> None:
        super().__init__(
            bed_style="topview",
            grid_mode="dots",
            grid_step_world=0.125,
            major_every=4,
            initial_zoom=260.0,
            min_zoom=80.0,
            max_zoom=1200.0,
            y_up=True,
            show_grid=True,
            show_axes=False,
            parent=parent,
        )
        self._vm = vm
        self._drawing = False
        self._user_navigated = False
        self.setMinimumSize(320, 220)

    def fit_unit_canvas(self) -> None:
        self._user_navigated = False
        self.fit_world_bounds(-0.04, -0.04, 1.04, 1.04, padding_px=24.0)

    @override
    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        if not self._user_navigated:
            self.fit_world_bounds(-0.04, -0.04, 1.04, 1.04, padding_px=24.0)

    def _to_norm(self, pos: QPointF) -> tuple[float, float]:
        wx, wy = self.screen_to_world(pos.x(), pos.y())
        return max(0.0, min(1.0, wx)), max(0.0, min(1.0, wy))

    def _to_px(self, nx: float, ny: float) -> QPointF:
        return self.world_to_screen(nx, ny)

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not (event.modifiers() & Qt.KeyboardModifier.AltModifier):
            self._drawing = True
            nx, ny = self._to_norm(event.position())
            self._vm.begin_stroke(nx, ny)
            self.update()
            event.accept()
            return
        self._user_navigated = True
        super().mousePressEvent(event)

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drawing:
            nx, ny = self._to_norm(event.position())
            self._vm.extend_stroke(nx, ny)
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drawing:
            self._drawing = False
            self._vm.end_stroke()
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    @override
    def wheelEvent(self, event: Any) -> None:
        self._user_navigated = True
        super().wheelEvent(event)

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Home:
            self.fit_unit_canvas()
            event.accept()
            return
        super().keyPressEvent(event)

    def _paint_empty_hint(self, painter: QPainter, plot_rect: QRectF) -> None:
        painter.setFont(ui_font(11.0, bold=True))
        painter.setPen(QColor(CANVAS_PAPER_TOKENS["ink"]))
        painter.drawText(
            plot_rect.adjusted(12.0, -18.0, -12.0, 0.0),
            Qt.AlignmentFlag.AlignCenter,
            "空调制图：左键拖绘音频响应曲线，或点击上方 FL 曲线预设",
        )
        painter.setFont(ui_font(9.0))
        painter.setPen(QColor(CANVAS_PAPER_TOKENS["muted"]))
        painter.drawText(
            plot_rect.adjusted(12.0, 26.0, -12.0, 0.0),
            Qt.AlignmentFlag.AlignCenter,
            "横轴 = 音频特征输入 (0..1) · 纵轴 = 目标通道映射量 (0..1)",
        )

    def _paint_stroke(
        self,
        painter: QPainter,
        stroke: tuple[Any, ...],
        plot_rect: QRectF,
        *,
        is_latest: bool,
    ) -> None:
        pts = [self._to_px(pt.x, pt.y) for pt in stroke]
        if is_latest and len(pts) >= 2:
            fill_path = QPainterPath(QPointF(pts[0].x(), plot_rect.bottom()))
            for pt in pts:
                fill_path.lineTo(pt)
            fill_path.lineTo(QPointF(pts[-1].x(), plot_rect.bottom()))
            fill_path.closeSubpath()
            fill_col = QColor(BRAND_ORANGE_SELECTED)
            fill_col.setAlpha(65)
            painter.fillPath(fill_path, fill_col)

        color = QColor(BRAND_ORANGE_INK if is_latest else CANVAS_PAPER_TOKENS["muted"])
        painter.setPen(QPen(color, 2.2 if is_latest else 1.25))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath(pts[0])
        for pt in pts[1:]:
            path.lineTo(pt)
        painter.drawPath(path)

        if is_latest:
            painter.setPen(QPen(QColor(BRAND_ORANGE_INK), 1.4))
            painter.setBrush(QColor(RHINE_PALETTE["surface"]))
            for pt in pts:
                painter.drawEllipse(pt, 3.5, 3.5)

    @override
    def paint_content(self, painter: QPainter, rect: QRectF) -> None:
        _ = rect
        plot_rect = QRectF(self._to_px(0.0, 1.0), self._to_px(1.0, 0.0)).normalized()

        painter.setPen(QPen(QColor(CANVAS_PAPER_TOKENS["border"]), 1.0, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(plot_rect)

        if not self._vm.strokes and not self._vm.active_stroke:
            self._paint_empty_hint(painter, plot_rect)

        last_idx = len(self._vm.strokes) - 1
        for idx, stroke in enumerate(self._vm.strokes):
            if stroke:
                self._paint_stroke(painter, stroke, plot_rect, is_latest=(idx == last_idx))

        active = self._vm.active_stroke
        if active:
            painter.setPen(QPen(QColor(BRAND_ORANGE), 2.2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath(self._to_px(active[0].x, active[0].y))
            for pt in active[1:]:
                path.lineTo(self._to_px(pt.x, pt.y))
            painter.drawPath(path)

    @override
    def paint_overlay(self, painter: QPainter, rect: QRectF) -> None:
        pill_rect = QRectF(10.0, rect.bottom() - 32.0, min(330.0, rect.width() - 20.0), 22.0)
        paint_floating_pill(painter, pill_rect, radius=11.0, fill_alpha=235)
        painter.setFont(ui_font(8.0))
        painter.setPen(QColor(CANVAS_PAPER_TOKENS["muted"]))
        pct = max(10, round(self.zoom / 2.6))
        painter.drawText(
            pill_rect.adjusted(10.0, 0.0, -10.0, 0.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            f"{pct}%  滚轮=缩放 · 中/右键拖=平移 · Home=全览",
        )


class AudioModDrawPanel(QWidget):
    """Warm-Ivory HiDPI QPainter freehand modulation curve editor."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = AudioModDrawViewModel(session=getattr(ctx, "session", None))
        self.setObjectName("workspace_audio_mod_draw")
        self.setWindowTitle("音频调制 Draw")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._build_ui()
        self._unsub = self._vm.subscribe(self._canvas.update)

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self._unsub()
        self._vm.dispose()
        super().closeEvent(event)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        bar.addWidget(QLabel("音频特征:", self))
        self._src_combo = QComboBox(self)
        self._src_combo.addItems(list(AUDIO_MOD_SOURCE_KEYS))
        self._src_combo.currentTextChanged.connect(self._vm.set_source_key)
        bar.addWidget(self._src_combo)

        bar.addWidget(QLabel("目标通道:", self))
        self._target_edit = QLineEdit("dimmer", self)
        self._target_edit.textChanged.connect(self._vm.set_target_channel)
        bar.addWidget(self._target_edit)

        presets = (
            ("单曲线", "single"),
            ("S型", "s_curve"),
            ("阶跃", "step"),
            ("脉动", "pulse"),
            ("波浪", "wave"),
        )
        for label, key in presets:
            preset_btn = QPushButton(label, self)
            set_widget_semantic_props(preset_btn, role="pill", repolish=False)
            preset_btn.clicked.connect(lambda _checked=False, k=key: self._apply_preset(k))
            bar.addWidget(preset_btn)

        bar.addStretch(1)
        for text, slot, primary in (
            ("全览", self._fit_view, False),
            ("撤销", self._undo, False),
            ("重做", self._redo, False),
            ("清空", self._clear, False),
            ("应用曲线", self._apply, True),
        ):
            btn = QPushButton(text, self)
            set_widget_semantic_props(
                btn,
                role="pill",
                variant="primary" if primary else None,
                repolish=False,
            )
            btn.clicked.connect(slot)
            bar.addWidget(btn)
        root.addLayout(bar)

        self._canvas = AudioModDrawCanvas(self._vm, self)
        root.addWidget(self._canvas, 1)

    def _apply_preset(self, kind: str) -> None:
        pts = _preset_curve_samples(kind)
        self._vm.begin_stroke(*pts[0])
        for nx, ny in pts[1:]:
            self._vm.extend_stroke(nx, ny)
        self._vm.end_stroke(simplify_epsilon=0.005)
        self._canvas.update()

    def _fit_view(self) -> None:
        self._canvas.fit_unit_canvas()

    def _undo(self) -> None:
        if self._vm.undo():
            self._canvas.update()

    def _redo(self) -> None:
        if self._vm.redo():
            self._canvas.update()

    def _clear(self) -> None:
        self._vm.clear()
        self._canvas.update()

    def _apply(self) -> None:
        self._vm.commit_to_document()
