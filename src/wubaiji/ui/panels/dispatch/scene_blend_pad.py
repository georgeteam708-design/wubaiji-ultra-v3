"""Interactive 4-Corner Scene Look Blend Pad (`4角场景混合板`) for DispatchPanel.

Pure PySide6 (ZERO PyQt6, ZERO inline `.setStyleSheet()`, ZERO hardcoded `#RRGGBB` literals).
Supports smooth 2D XY bilinear interpolation across 2..4 corners (`tl`, `tr`, `bl`, `br`),
drag-and-drop scene assignment from `SceneGridWidget`, live `LiveMixerService` preview,
and 1-click capture as a new persisted Scene Card.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, Final, override

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QVBoxLayout, QWidget

from wubaiji.ui.theme.painting import mono_font, paint_grid_lines, qcolor, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from .scene_grid import SCENE_MIME_TYPE
from .viewmodel import (
    CORNER_KEYS,
    CORNER_LABELS,
    bilinear_corner_weights,
    blend_scene_corners,
)

_CORNER_ACCENT_TOKENS: Final[dict[str, str]] = {
    "tl": "score_prog_accent",
    "tr": "score_disp_accent",
    "bl": "score_fx_accent",
    "br": "brand_orange",
}

_CORNER_ANCHORS: Final[dict[str, tuple[float, float]]] = {
    "tl": (0.0, 0.0),
    "tr": (1.0, 0.0),
    "bl": (0.0, 1.0),
    "br": (1.0, 1.0),
}


def _scene_display_name(scene: Any) -> str:
    if isinstance(scene, Mapping):
        return str(scene.get("name") or scene.get("id") or scene.get("scene_id") or "场景")
    return str(getattr(scene, "name", None) or getattr(scene, "scene_id", None) or getattr(scene, "id", "场景"))


class _BlendPadCanvas(QWidget):
    """Interactive Warm-Ivory 2D XY bilinear puck pad for 4-corner scene blending."""

    puck_moved = Signal(float, float)
    scene_dropped = Signal(str, dict)  # corner_slot, payload_dict

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("dispatchBlendPadCanvas")
        self.setMinimumSize(180, 136)
        self.setMaximumHeight(164)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._nx: float = 0.5
        self._ny: float = 0.5
        self._dragging: bool = False
        self._corner_titles: dict[str, str] = {}
        self._weights: dict[str, float] = bilinear_corner_weights(0.5, 0.5)

    @property
    def puck_position(self) -> tuple[float, float]:
        return (self._nx, self._ny)

    def set_corner_titles(self, titles: Mapping[str, str], weights: Mapping[str, float] | None = None) -> None:
        self._corner_titles = {str(k): str(v) for k, v in titles.items() if k in CORNER_KEYS}
        if weights is not None:
            self._weights = {str(k): float(v) for k, v in weights.items() if k in CORNER_KEYS}
        else:
            occupied = set(self._corner_titles.keys()) or set(CORNER_KEYS)
            self._weights = bilinear_corner_weights(self._nx, self._ny, occupied=occupied)
        self.update()

    def set_puck(self, nx: float, ny: float, *, emit: bool = False) -> None:
        self._nx = max(0.0, min(1.0, float(nx)))
        self._ny = max(0.0, min(1.0, float(ny)))
        occupied = set(self._corner_titles.keys()) or set(CORNER_KEYS)
        self._weights = bilinear_corner_weights(self._nx, self._ny, occupied=occupied)
        self.update()
        if emit:
            self.puck_moved.emit(self._nx, self._ny)

    def _pad_rect(self) -> QRectF:
        return QRectF(14.0, 14.0, max(16.0, float(self.width()) - 28.0), max(16.0, float(self.height()) - 28.0))

    def _apply_pos(self, pos: QPointF) -> None:
        pad = self._pad_rect()
        nx = (pos.x() - pad.left()) / max(1.0, pad.width())
        ny = (pos.y() - pad.top()) / max(1.0, pad.height())
        self.set_puck(nx, ny, emit=True)

    def _slot_for_pos(self, pos: QPointF) -> str:
        right = pos.x() >= self.width() * 0.5
        bottom = pos.y() >= self.height() * 0.5
        if not bottom:
            return "tr" if right else "tl"
        return "br" if right else "bl"

    @override
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        mime = event.mimeData()
        if mime is not None and mime.hasFormat(SCENE_MIME_TYPE):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    @override
    def dropEvent(self, event: QDropEvent) -> None:
        mime = event.mimeData()
        if mime is None or not mime.hasFormat(SCENE_MIME_TYPE):
            super().dropEvent(event)
            return
        raw_bytes = bytes(mime.data(SCENE_MIME_TYPE).data())
        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if isinstance(payload, dict):
            slot = self._slot_for_pos(event.position())
            self.scene_dropped.emit(slot, payload)
            event.acceptProposedAction()

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._apply_pos(event.position())
            event.accept()
            return
        super().mousePressEvent(event)

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self._apply_pos(event.position())
            event.accept()
            return
        super().mouseMoveEvent(event)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    @override
    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            outer = QRectF(2.0, 2.0, max(8.0, float(self.width()) - 4.0), max(8.0, float(self.height()) - 4.0))
            grad = QLinearGradient(outer.topLeft(), outer.bottomLeft())
            grad.setColorAt(0.0, qcolor("surface_elevated"))
            grad.setColorAt(1.0, qcolor("input"))
            painter.setPen(QPen(qcolor("pill_border"), 1.2))
            painter.setBrush(QBrush(grad))
            painter.drawRoundedRect(outer, 8.0, 8.0)

            pad = self._pad_rect()
            self._paint_corner_washes(painter, outer)
            paint_grid_lines(painter, pad, subdivisions=4, center_cross=True)
            self._paint_tethers(painter, pad)
            self._paint_corner_badges(painter, outer)
            self._paint_puck(painter, pad)
        finally:
            painter.end()

    def _paint_corner_washes(self, painter: QPainter, outer: QRectF) -> None:
        radius = max(outer.width(), outer.height()) * 0.55
        painter.setPen(Qt.PenStyle.NoPen)
        for key, (ax, ay) in _CORNER_ANCHORS.items():
            w = float(self._weights.get(key, 0.0))
            if w <= 0.02:
                continue
            center = QPointF(outer.left() + ax * outer.width(), outer.top() + ay * outer.height())
            col = qcolor(_CORNER_ACCENT_TOKENS[key])
            c_in = QColor(col)
            c_in.setAlpha(round(22 + 56 * w))
            c_out = QColor(col)
            c_out.setAlpha(0)
            rad = QRadialGradient(center, radius)
            rad.setColorAt(0.0, c_in)
            rad.setColorAt(1.0, c_out)
            painter.setBrush(QBrush(rad))
            painter.drawRoundedRect(outer.adjusted(1.0, 1.0, -1.0, -1.0), 7.0, 7.0)

    def _paint_tethers(self, painter: QPainter, pad: QRectF) -> None:
        puck = QPointF(pad.left() + self._nx * pad.width(), pad.top() + self._ny * pad.height())
        for key, (ax, ay) in _CORNER_ANCHORS.items():
            w = float(self._weights.get(key, 0.0))
            if w <= 0.02:
                continue
            anchor = QPointF(pad.left() + ax * pad.width(), pad.top() + ay * pad.height())
            col = qcolor(_CORNER_ACCENT_TOKENS[key])
            col.setAlpha(round(45 + 150 * w))
            painter.setPen(QPen(col, 1.0 + 1.4 * w, Qt.PenStyle.DashLine))
            painter.drawLine(anchor, puck)

    def _paint_corner_badges(self, painter: QPainter, outer: QRectF) -> None:
        font = ui_font(7.5, bold=True)
        painter.setFont(font)
        half_w = max(56.0, outer.width() * 0.44)
        spots = {
            "tl": (QRectF(outer.left() + 6.0, outer.top() + 5.0, half_w, 16.0), Qt.AlignmentFlag.AlignLeft),
            "tr": (QRectF(outer.right() - half_w - 6.0, outer.top() + 5.0, half_w, 16.0), Qt.AlignmentFlag.AlignRight),
            "bl": (QRectF(outer.left() + 6.0, outer.bottom() - 21.0, half_w, 16.0), Qt.AlignmentFlag.AlignLeft),
            "br": (
                QRectF(outer.right() - half_w - 6.0, outer.bottom() - 21.0, half_w, 16.0),
                Qt.AlignmentFlag.AlignRight,
            ),
        }
        for key, (box, align) in spots.items():
            title = self._corner_titles.get(key) or CORNER_LABELS[key]
            active = key in self._corner_titles
            pct = round(float(self._weights.get(key, 0.0)) * 100.0)
            text = f"{title[:8]} {pct}%" if active or self._weights else title[:9]
            painter.setPen(qcolor(_CORNER_ACCENT_TOKENS[key]) if active else qcolor("muted"))
            painter.drawText(box, int(align | Qt.AlignmentFlag.AlignVCenter), text)

    def _paint_puck(self, painter: QPainter, pad: QRectF) -> None:
        px = pad.left() + self._nx * pad.width()
        py = pad.top() + self._ny * pad.height()
        center = QPointF(px, py)

        halo = qcolor("brand_orange", 58)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(center, 12.0, 12.0)

        painter.setBrush(qcolor("brand_orange"))
        painter.setPen(QPen(qcolor("rim_top"), 1.8))
        painter.drawEllipse(center, 6.8, 6.8)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor("score_map_core"))
        painter.drawEllipse(center, 2.2, 2.2)

        coord_txt = f"X {round(self._nx * 100)}% · Y {round(self._ny * 100)}%"
        painter.setFont(mono_font(7, bold=True))
        fm = painter.fontMetrics()
        pw = float(fm.horizontalAdvance(coord_txt)) + 10.0
        pill_x = max(pad.left(), min(pad.right() - pw, px - pw * 0.5))
        pill_y = py - 24.0 if py > pad.top() + 26.0 else py + 12.0
        pill = QRectF(pill_x, pill_y, pw, 15.0)
        painter.setBrush(qcolor("pill_bg", 232))
        painter.setPen(QPen(qcolor("pill_border"), 1.0))
        painter.drawRoundedRect(pill, 5.0, 5.0)
        painter.setPen(qcolor("ink"))
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, coord_txt)


class SceneLookBlendPad(QFrame):
    """Collapsible 4-corner Scene Look Blend Pad + 1-click capture as new Scene Card."""

    blend_preview_changed = Signal(dict)
    capture_blend_requested = Signal(dict)
    expanded_changed = Signal(bool)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        scenes_provider: Callable[[], Sequence[Any]] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("dispatchSceneBlendPad")
        set_widget_semantic_props(self, role="blend_pad", repolish=False)
        self._scenes_provider = scenes_provider
        self._corners: dict[str, Any] = {}
        self._last_blend: dict[str, Any] = {}
        self._corner_btns: dict[str, QPushButton] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(4)

        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(4)

        self.toggle_btn = QPushButton("4角场景混合板 ▾", self)
        self.toggle_btn.setObjectName("dispatchBlendPadToggleBtn")
        self.toggle_btn.setCheckable(True)
        self.toggle_btn.setChecked(False)
        self.toggle_btn.setFixedHeight(22)
        set_widget_semantic_props(self.toggle_btn, role="pill", repolish=False)
        self.toggle_btn.toggled.connect(self.set_expanded)

        self.capture_btn = QPushButton("捕获混合为新场景卡", self)
        self.capture_btn.setObjectName("dispatchBlendPadCaptureBtn")
        self.capture_btn.setFixedHeight(22)
        set_widget_semantic_props(self.capture_btn, role="pill", repolish=False)
        self.capture_btn.clicked.connect(self.capture_current_blend)

        hdr.addWidget(self.toggle_btn)
        hdr.addStretch(1)
        hdr.addWidget(self.capture_btn)
        root.addLayout(hdr)

        self._body = QWidget(self)
        self._body.setObjectName("dispatchBlendPadBody")
        body_lay = QVBoxLayout(self._body)
        body_lay.setContentsMargins(0, 2, 0, 0)
        body_lay.setSpacing(4)

        slot_row = QHBoxLayout()
        slot_row.setContentsMargins(0, 0, 0, 0)
        slot_row.setSpacing(4)
        for key in CORNER_KEYS:
            btn = QPushButton(CORNER_LABELS[key], self._body)
            btn.setObjectName(f"dispatchBlendCorner_{key}")
            set_widget_semantic_props(btn, role="blend_corner", active=False, repolish=False)
            btn.clicked.connect(lambda _=False, k=key: self._pick_corner_scene(k))
            self._corner_btns[key] = btn
            slot_row.addWidget(btn, 1)
        body_lay.addLayout(slot_row)

        self.canvas = _BlendPadCanvas(self._body)
        self.canvas.puck_moved.connect(self._recompute_blend)
        self.canvas.scene_dropped.connect(self._on_scene_dropped)
        body_lay.addWidget(self.canvas)

        self._summary = QLabel("拖入或点击角标分配 2~4 张场景卡进行实时 2D 混合预览", self._body)
        set_widget_semantic_props(self._summary, role="panel-subtitle", repolish=False)
        body_lay.addWidget(self._summary)

        self._body.hide()
        root.addWidget(self._body)

    def is_expanded(self) -> bool:
        return self._body.isVisible()

    def set_expanded(self, expanded: bool) -> None:
        want = bool(expanded)
        self._body.setVisible(want)
        self.toggle_btn.setText("4角场景混合板 ▴" if want else "4角场景混合板 ▾")
        if self.toggle_btn.isChecked() != want:
            self.toggle_btn.blockSignals(True)
            self.toggle_btn.setChecked(want)
            self.toggle_btn.blockSignals(False)
        set_widget_semantic_props(self.toggle_btn, active=want)
        self.expanded_changed.emit(want)

    def assign_corner(self, slot: str, scene: Any) -> bool:
        """Assign a Dispatch/spatial scene into one of the 4 pad corners (`tl`/`tr`/`bl`/`br`)."""
        key = str(slot or "").strip().lower()
        if key not in CORNER_KEYS:
            return False
        if scene is None:
            self._corners.pop(key, None)
        else:
            self._corners[key] = scene
        self._sync_corner_chrome()
        nx, ny = self.canvas.puck_position
        self._recompute_blend(nx, ny)
        return True

    def assign_scenes_auto(self, scenes: Sequence[Any]) -> int:
        """Populate empty corner slots from `scenes` (up to 4 corners); return assigned count."""
        count = 0
        for slot, scene in zip(CORNER_KEYS, scenes, strict=False):
            if slot not in self._corners:
                self._corners[slot] = scene
                count += 1
        if count:
            self._sync_corner_chrome()
            nx, ny = self.canvas.puck_position
            self._recompute_blend(nx, ny)
        return count

    def clear_corners(self) -> None:
        self._corners.clear()
        self._sync_corner_chrome()
        nx, ny = self.canvas.puck_position
        self._recompute_blend(nx, ny)

    def prune_deleted_scenes(self, valid_scene_ids: Iterable[str]) -> bool:
        """Drop any assigned corner whose scene_id no longer exists; return True if modified."""
        valid = {str(sid) for sid in valid_scene_ids if sid}
        removed = False
        for slot, scene in list(self._corners.items()):
            sid = (
                str(scene.get("scene_id") or scene.get("id") or "")
                if isinstance(scene, Mapping)
                else str(getattr(scene, "scene_id", "") or getattr(scene, "id", ""))
            )
            if sid and sid not in valid:
                self._corners.pop(slot, None)
                removed = True
        if not removed:
            return False
        self._sync_corner_chrome()
        if not self._corners:
            self._last_blend = {}
            self._summary.setText("未放入场景卡（拖入或点击上方角标分配）")
        elif self.is_expanded():
            nx, ny = self.canvas.puck_position
            self._recompute_blend(nx, ny)
        else:
            nx, ny = self.canvas.puck_position
            self._last_blend = blend_scene_corners(self._corners, nx, ny)
        return True

    def corners(self) -> dict[str, Any]:
        return dict(self._corners)

    def scrub_puck(self, nx: float, ny: float) -> dict[str, Any]:
        """Programmatically move the 2D puck to `(nx, ny)` in `[0, 1]^2` and recompute blend."""
        self.canvas.set_puck(nx, ny, emit=False)
        return self._recompute_blend(nx, ny)

    def last_blend(self) -> dict[str, Any]:
        return dict(self._last_blend)

    def capture_current_blend(self) -> dict[str, Any]:
        """Emit `capture_blend_requested` with the current blended scene payload."""
        nx, ny = self.canvas.puck_position
        payload = dict(self._last_blend) if self._last_blend else self._recompute_blend(nx, ny)
        self.capture_blend_requested.emit(payload)
        return payload

    def _on_scene_dropped(self, slot: str, payload: dict[str, Any]) -> None:
        self.assign_corner(slot, payload)

    def _pick_corner_scene(self, slot: str) -> None:
        scenes = list(self._scenes_provider()) if self._scenes_provider is not None else []
        btn = self._corner_btns.get(slot)
        if btn is None:
            return
        menu = QMenu(self)
        if scenes:
            for sc in scenes:
                act = menu.addAction(_scene_display_name(sc))
                act.triggered.connect(lambda _=False, s=slot, item=sc: self.assign_corner(s, item))
            menu.addSeparator()
        clear_act = menu.addAction(f"清空 {CORNER_LABELS[slot]}")
        clear_act.triggered.connect(lambda _=False, s=slot: self.assign_corner(s, None))
        menu.exec(btn.mapToGlobal(btn.rect().bottomLeft()))

    def _sync_corner_chrome(self) -> None:
        titles = {k: _scene_display_name(s) for k, s in self._corners.items() if s is not None}
        for key, btn in self._corner_btns.items():
            assigned = key in titles
            btn.setText(f"{CORNER_LABELS[key]}: {titles[key][:6]}" if assigned else CORNER_LABELS[key])
            set_widget_semantic_props(btn, active=assigned)
        self.canvas.set_corner_titles(titles)

    def _recompute_blend(self, nx: float, ny: float) -> dict[str, Any]:
        result = blend_scene_corners(self._corners, nx, ny)
        self._last_blend = result
        titles = {k: _scene_display_name(s) for k, s in self._corners.items() if s is not None}
        self.canvas.set_corner_titles(titles, result.get("weights"))
        weights = result.get("weights") or {}
        parts = [f"{CORNER_LABELS[k]}:{round(float(w) * 100)}%" for k, w in weights.items()]
        self._summary.setText(" · ".join(parts) if parts else "未放入场景卡（拖入或点击上方角标分配）")
        self.blend_preview_changed.emit(result)
        return result


__all__ = [
    "CORNER_KEYS",
    "CORNER_LABELS",
    "SceneLookBlendPad",
    "bilinear_corner_weights",
    "blend_scene_corners",
]
