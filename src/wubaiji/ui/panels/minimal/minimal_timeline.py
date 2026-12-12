"""MinimalTimelinePanel (`极简时间线`) matching v2.0.0 Warm-Ivory interactive studio fidelity.

Combines transport & tool strip, Warm-Ivory ruler, polymorphic track headers with FL LEDs,
pen-draw `"制作效果"` placeholders, 120ms 8-sector Liquid Glass radial wheel (`minimalTimelineWheel`),
SceneVault `SCENE_MIME` drop targets, post-capsule actions, and expandable inline Bezier/ARM lanes.

Backed by the EXACT same `ctx.session` / `ctx.playback` / `ctx.selection` truth as Classic Mode.
Pure PySide6 + QPainter (ZERO inline QSS, ZERO hardcoded hexes, ZERO QGraphicsView, ZERO sibling imports).
"""

from __future__ import annotations

import json
import math
from typing import Any

from PySide6.QtCore import QMimeData, QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QHideEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.enums import TrackKind
from wubaiji.domain.timeline import Clip, Track
from wubaiji.plugins.tracks.builtin_tracks import BUILTIN_TRACK_KINDS, BuiltinTrackPlugin
from wubaiji.ui.theme.icons import load_toolbar_icon
from wubaiji.ui.theme.painting import (
    mono_font,
    paint_canvas_bed,
    paint_floating_pill,
    qcolor,
    ui_font,
)
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.common_chrome import BadgeLabel

from ._minimal_chrome import (
    HEADER_WIDTH_PX,
    ROW_HEIGHT_PX,
    RULER_HEIGHT_PX,
    MinimalRulerWidget,
    MinimalTrackHeaderWidget,
    ruler_step_s,
)
from .parameter_lanes import ParameterLanesWidget
from .radial_menu import RadialWheelWidget
from .viewmodel import (
    PLACEHOLDER_LABEL,
    PRESS_HOLD_OPEN_MS,
    SCENE_MIME,
    MinimalTimelineViewModel,
    SceneVaultViewModel,
)

_DISPATCH_SCENE_MIME = "application/x-wubaiji-scene"


def _extract_minimal_scene_id(mime: QMimeData | None) -> str:
    if mime is None:
        return ""
    if mime.hasFormat(SCENE_MIME):
        raw = bytes(mime.data(SCENE_MIME).data()).decode("utf-8", errors="ignore").strip()
        if raw.startswith("{"):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return str(parsed.get("scene_id") or parsed.get("id") or "").strip()
            except ValueError:
                return ""
        return raw
    if mime.hasFormat(_DISPATCH_SCENE_MIME):
        raw = bytes(mime.data(_DISPATCH_SCENE_MIME).data()).decode("utf-8", errors="ignore").strip()
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return str(parsed.get("scene_id") or parsed.get("id") or "").strip()
        except ValueError:
            return raw
    return ""


class _MinimalCanvas(QWidget):
    """HiDPI QPainter Warm-Ivory canvas for Minimal Timeline gestures, pen-draw, drop preview & radial wheel."""

    def __init__(self, vm: MinimalTimelineViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self._wheel = RadialWheelWidget(vm.radial, self)
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.setInterval(PRESS_HOLD_OPEN_MS)
        self._hold_timer.timeout.connect(self._on_press_hold_open)

        self._right_clip: Clip | None = None
        self._right_origin: QPointF | None = None
        self._brush_track_id: str | None = None
        self._brush_start_s: float = 0.0
        self._brush_end_s: float = 0.0

        self.setObjectName("minimalTimelineCanvas")
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._unsub = vm.subscribe(self.update)

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        self._hold_timer.stop()
        self._right_clip = None
        self._right_origin = None
        self._brush_track_id = None
        self._vm.radial.close()
        self._wheel.close_overlay()
        super().hideEvent(event)

    def closeEvent(self, event: object) -> None:  # noqa: N802
        self._hold_timer.stop()
        self._unsub()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _px_to_time(self, x_px: float) -> float:
        return max(0.0, (x_px + self._vm.scroll_x_px) / max(4.0, self._vm.px_per_sec))

    def _time_to_px(self, time_s: float) -> float:
        return time_s * self._vm.px_per_sec - self._vm.scroll_x_px

    def _track_at_y(self, y_px: float) -> Track | None:
        idx = int(y_px // ROW_HEIGHT_PX)
        tracks = self._vm.tracks
        return tracks[idx] if 0 <= idx < len(tracks) else None

    def _hit_clip(self, pos: QPointF) -> tuple[Track, Clip, QRectF] | None:
        tracks = self._vm.tracks
        idx = int(pos.y() // ROW_HEIGHT_PX)
        if not (0 <= idx < len(tracks)):
            return None
        tr = tracks[idx]
        y0 = float(idx * ROW_HEIGHT_PX)
        for clip in reversed(tr.clips):
            x0 = self._time_to_px(clip.start_time)
            x1 = self._time_to_px(clip.end_time)
            rect = QRectF(x0, y0 + 5.0, max(12.0, x1 - x0), float(ROW_HEIGHT_PX - 10))
            if rect.contains(pos):
                return (tr, clip, rect)
        return None

    # ── Mouse, Wheel & Keyboard Interactions ─────────────────────────────────

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        hit = self._hit_clip(pos)

        if event.button() == Qt.MouseButton.RightButton and hit is not None:
            _track, clip, _rect = hit
            self._right_clip = clip
            self._right_origin = pos
            self._hold_timer.start()
            event.accept()
            return

        if event.button() == Qt.MouseButton.LeftButton:
            if hit is not None:
                shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                self._handle_left_clip_press(hit[1], hit[2], pos, shift=shift)
                event.accept()
                return
            if self._try_begin_pen_draw(pos, bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)):
                event.accept()
                return
            self._vm.scrub_to(self._px_to_time(pos.x()))
            event.accept()
            return

        super().mousePressEvent(event)

    def _handle_left_clip_press(self, clip: Clip, rect: QRectF, pos: QPointF, *, shift: bool = False) -> None:
        if clip.post.post_process_programs and pos.x() >= rect.right() - 34.0 and pos.y() <= rect.top() + 18.0:
            if shift:
                self._open_post_capsule_context_menu(clip, self.mapToGlobal(pos.toPoint()))
            else:
                self._vm.handle_post_capsule_action(clip.id, "toggle", program_index=0)
            return
        has_lanes = bool(
            clip.effect.effect_program_v3 or clip.post.post_process_programs or clip.effect.macro_envelopes
        )
        if pos.y() >= rect.bottom() - 9.0 and has_lanes:
            self._vm.parameter_lanes.toggle_for_clip(clip.id)
            return
        self._vm._select_clip(clip.id)
        self.update()

    def _open_post_capsule_context_menu(self, clip: Clip, global_pos: QPoint) -> None:
        menu = QMenu(self)
        act_toggle = menu.addAction("切换启用状态")
        act_compile = menu.addAction("编译校验后处理")
        act_lanes = menu.addAction("展开参数轨")
        menu.addSeparator()
        act_remove = menu.addAction("移除后处理")
        chosen = menu.exec(global_pos)
        if chosen is act_toggle:
            self._vm.handle_post_capsule_action(clip.id, "toggle", program_index=0)
        elif chosen is act_compile:
            self._vm.handle_post_capsule_action(clip.id, "compile", program_index=0)
        elif chosen is act_lanes:
            self._vm.handle_post_capsule_action(clip.id, "menu", program_index=0)
        elif chosen is act_remove:
            self._vm.handle_post_capsule_action(clip.id, "remove", program_index=0)

    def _try_begin_pen_draw(self, pos: QPointF, alt_modifier: bool) -> bool:
        track = self._track_at_y(pos.y())
        if track is None or track.kind != TrackKind.DMX or not self._vm.can_pen_draw(alt_modifier=alt_modifier):
            return False
        t = self._px_to_time(pos.x())
        self._brush_track_id = track.id
        self._brush_start_s = t
        self._brush_end_s = t
        self.update()
        return True

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        if self._right_clip is not None and self._right_origin is not None:
            if not self._vm.radial.is_open:
                dx = pos.x() - self._right_origin.x()
                dy = pos.y() - self._right_origin.y()
                if (dx * dx + dy * dy) >= 18.0 * 18.0:
                    self._on_press_hold_open()
            if self._vm.radial.is_open:
                self._vm.radial.move_pointer(pos.x(), pos.y())
                self._wheel.sync_overlay(self._right_origin)
            event.accept()
            return

        if self._brush_track_id is not None:
            self._brush_end_s = self._px_to_time(pos.x())
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton and self._right_clip is not None:
            self._hold_timer.stop()
            clip = self._right_clip
            self._right_clip = None
            self._right_origin = None
            if self._vm.radial.is_open:
                was_subring, hit = self._vm.radial.commit_and_close()
                self._wheel.close_overlay()
                if hit is not None and hit.sector is not None and not hit.in_dead_zone:
                    self._vm.execute_radial_action(
                        clip.id,
                        hit.sector.action_id,
                        is_direction=was_subring,
                        measured_rate=hit.measured_rate,
                        measured_group_count=hit.measured_group_count,
                    )
            event.accept()
            return

        if event.button() == Qt.MouseButton.LeftButton and self._brush_track_id is not None:
            tid = self._brush_track_id
            s0, s1 = self._brush_start_s, self._brush_end_s
            self._brush_track_id = None
            self._vm.create_placeholder(tid, s0, s1)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        delta_y = event.angleDelta().y()
        if self._vm.radial.is_open and self._right_clip is not None and delta_y != 0:
            self._vm.radial.scroll_group_count(delta_y, current_clip_groups=self._right_clip.sequential.fade_groups)
            if self._right_origin is not None:
                self._wheel.sync_overlay(self._right_origin)
            event.accept()
            return
        if delta_y != 0:
            factor = 1.15 if delta_y > 0 else (1.0 / 1.15)
            self._vm.px_per_sec = max(8.0, min(600.0, self._vm.px_per_sec * factor))
            self._vm._notify()
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if not self._vm.radial.is_open:
            super().keyPressEvent(event)
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._right_clip is not None:
            clip = self._right_clip
            was_subring, hit = self._vm.radial.commit_and_close()
            self._wheel.close_overlay()
            self._right_clip = None
            self._right_origin = None
            if hit is not None and hit.sector is not None:
                self._vm.execute_radial_action(clip.id, hit.sector.action_id, is_direction=was_subring)
            event.accept()
            return
        key_map: dict[int, str] = {
            int(Qt.Key.Key_Up): "up",
            int(Qt.Key.Key_Right): "right",
            int(Qt.Key.Key_Down): "down",
            int(Qt.Key.Key_Left): "left",
            int(Qt.Key.Key_Tab): "tab",
            int(Qt.Key.Key_Backtab): "backtab",
            int(Qt.Key.Key_Escape): "escape",
        }
        mapped = key_map.get(event.key())
        if mapped is not None:
            self._vm.radial.navigate_key(mapped)
            if not self._vm.radial.is_open:
                self._wheel.close_overlay()
            elif self._right_origin is not None:
                self._wheel.sync_overlay(self._right_origin)
            event.accept()
            return
        super().keyPressEvent(event)

    def _on_press_hold_open(self) -> None:
        if self._right_clip is None or self._right_origin is None:
            return
        checked_act = "tracking" if self._right_clip.light_tracking.enabled else ""
        checked_dir = (
            self._right_clip.fade.fade_in_direction
            if self._right_clip.fade.fade_in_direction == self._right_clip.fade.fade_out_direction
            else ""
        )
        self._vm.radial.open_primary(
            self._right_clip.id,
            self._right_origin.x(),
            self._right_origin.y(),
            checked_action=checked_act,
            checked_direction=checked_dir,
        )
        self._wheel.sync_overlay(self._right_origin)

    # ── SceneVault Drag-and-Drop Target (`SCENE_MIME`) ───────────────────────

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if _extract_minimal_scene_id(event.mimeData()):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        scene_id = _extract_minimal_scene_id(event.mimeData())
        if not scene_id:
            return
        pos = event.position()
        track = self._track_at_y(pos.y())
        if track is not None and track.kind == TrackKind.DMX:
            self._vm.preview_scene_drop(scene_id, track.id, self._px_to_time(pos.x()))
            event.acceptProposedAction()
        else:
            self._vm.clear_drop_preview()
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # noqa: N802
        self._vm.clear_drop_preview()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        scene_id = _extract_minimal_scene_id(event.mimeData())
        if not scene_id:
            return
        pos = event.position()
        track = self._track_at_y(pos.y())
        if track is not None and track.kind == TrackKind.DMX:
            clip = self._vm.drop_scene(scene_id, track.id, self._px_to_time(pos.x()))
            if clip is not None:
                event.acceptProposedAction()
                return
        event.ignore()

    # ── HiDPI Warm-Ivory QPainter Rendering ──────────────────────────────────

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        paint_canvas_bed(painter, QRectF(0.0, 0.0, w, h), style="paper", top_rim=False)

        self._paint_tracks(painter, w)
        self._paint_vertical_grid(painter, w, h)
        self._paint_clips(painter)
        self._paint_drag_overlays(painter)
        self._paint_playhead(painter, w, h)
        if not self._vm.tracks:
            self._paint_empty_hint(painter, w, h)
        painter.end()

    def _paint_tracks(self, painter: QPainter, w: float) -> None:
        for idx, _track in enumerate(self._vm.tracks):
            y0 = float(idx * ROW_HEIGHT_PX)
            painter.fillRect(
                QRectF(0.0, y0, w, float(ROW_HEIGHT_PX)),
                qcolor("lane_even" if idx % 2 == 0 else "lane_odd"),
            )
            painter.setPen(QPen(qcolor("lane_grid"), 1.0))
            painter.drawLine(QPointF(0.0, y0 + ROW_HEIGHT_PX - 0.5), QPointF(w, y0 + ROW_HEIGHT_PX - 0.5))

    def _paint_vertical_grid(self, painter: QPainter, w: float, h: float) -> None:
        step = ruler_step_s(self._vm.px_per_sec)
        t_start = max(0.0, self._px_to_time(0.0))
        t_end = self._px_to_time(w) + step
        tick_t = math.floor(t_start / step) * step
        while tick_t <= t_end:
            gx = self._time_to_px(tick_t)
            if 0.0 <= gx <= w:
                painter.setPen(QPen(qcolor("lane_major", 110), 1.0))
                painter.drawLine(QPointF(gx, 0.0), QPointF(gx, h))
            sub_x = self._time_to_px(tick_t + step * 0.5)
            if 0.0 <= sub_x <= w:
                painter.setPen(QPen(qcolor("lane_grid", 90), 1.0))
                painter.drawLine(QPointF(sub_x, 0.0), QPointF(sub_x, h))
            tick_t += step

    def _paint_clips(self, painter: QPainter) -> None:
        sel = getattr(self._vm.ctx, "selection", None)
        raw_cids = getattr(sel, "clip_ids", None) if sel is not None else None
        if raw_cids is None and sel is not None:
            raw_cids = getattr(sel, "selected_clip_ids", ())
        selected_ids = set(raw_cids or ())
        painter.setFont(ui_font(8.5, bold=True))

        for idx, track in enumerate(self._vm.tracks):
            y0 = float(idx * ROW_HEIGHT_PX)
            for clip in track.clips:
                x0 = self._time_to_px(clip.start_time)
                x1 = self._time_to_px(clip.end_time)
                rect = QRectF(x0, y0 + 5.0, max(12.0, x1 - x0), float(ROW_HEIGHT_PX - 10))
                self._paint_single_clip(painter, track, clip, rect, selected=(clip.id in selected_ids))

    def _paint_single_clip(
        self,
        painter: QPainter,
        track: Track,
        clip: Clip,
        rect: QRectF,
        *,
        selected: bool,
    ) -> None:
        is_ph = self._vm.is_placeholder(clip)
        if is_ph:
            bg = qcolor("hold_bg")
            border = qcolor("accent")
            pen_style = Qt.PenStyle.DashLine
        elif selected:
            bg = qcolor("selected_soft")
            border = qcolor("accent")
            pen_style = Qt.PenStyle.SolidLine
        else:
            bg = qcolor("surface")
            border = QColor(track.color)
            pen_style = Qt.PenStyle.SolidLine

        painter.setBrush(bg)
        painter.setPen(QPen(border, 1.8 if selected else 1.2, pen_style))
        painter.drawRoundedRect(rect, 7.0, 7.0)

        # Specular rim + left accent bar
        painter.setPen(QPen(qcolor("glass_top", 180), 1.0))
        painter.drawLine(QPointF(rect.left() + 8.0, rect.top() + 1.0), QPointF(rect.right() - 8.0, rect.top() + 1.0))
        painter.fillRect(QRectF(rect.left() + 1.0, rect.top() + 5.0, 3.5, rect.height() - 10.0), QColor(track.color))

        # Clip label
        painter.setPen(qcolor("ink"))
        title = clip.metadata.label or clip.effect.preset_name or PLACEHOLDER_LABEL
        elided = painter.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, max(20, int(rect.width() - 40)))
        painter.drawText(rect.adjusted(9.0, 0.0, -34.0, -6.0), Qt.AlignmentFlag.AlignVCenter, elided)

        # Post-process capsule pill (top-right)
        if clip.post.post_process_programs and rect.width() >= 48.0:
            cap = QRectF(rect.right() - 30.0, rect.top() + 4.0, 26.0, 14.0)
            enabled = any(pr.enabled for pr in clip.post.post_process_programs)
            painter.setBrush(qcolor("accent" if enabled else "input"))
            painter.setPen(QPen(qcolor("accent" if enabled else "border"), 0.8))
            painter.drawRoundedRect(cap, 6.0, 6.0)
            painter.setFont(mono_font(7, bold=True))
            painter.setPen(qcolor("glass_top" if enabled else "muted"))
            painter.drawText(cap, Qt.AlignmentFlag.AlignCenter, f"P{len(clip.post.post_process_programs)}")
            painter.setFont(ui_font(8.5, bold=True))

        # Parameter-lanes bottom affordance bar
        if clip.effect.effect_program_v3 or clip.post.post_process_programs or clip.effect.macro_envelopes:
            strip = QRectF(rect.left() + 8.0, rect.bottom() - 4.5, max(8.0, rect.width() - 16.0), 2.5)
            painter.fillRect(strip, qcolor("rhine_teal", 190))

    def _paint_drag_overlays(self, painter: QPainter) -> None:
        tracks = self._vm.tracks
        if self._brush_track_id is not None:
            t_idx = next((i for i, t in enumerate(tracks) if t.id == self._brush_track_id), -1)
            if t_idx >= 0:
                left, right = sorted((self._brush_start_s, self._brush_end_s))
                rect = QRectF(
                    self._time_to_px(left),
                    float(t_idx * ROW_HEIGHT_PX) + 5.0,
                    max(10.0, (right - left) * self._vm.px_per_sec),
                    float(ROW_HEIGHT_PX - 10),
                )
                painter.setBrush(qcolor("hold_bg", 220))
                painter.setPen(QPen(qcolor("accent"), 1.3, Qt.PenStyle.DashLine))
                painter.drawRoundedRect(rect, 6.0, 6.0)
                painter.setPen(qcolor("ink"))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, PLACEHOLDER_LABEL)

        if self._vm.drop_preview is not None:
            tid, start_s, dur_s, text = self._vm.drop_preview
            t_idx = next((i for i, t in enumerate(tracks) if t.id == tid), -1)
            if t_idx >= 0:
                rect = QRectF(
                    self._time_to_px(start_s),
                    float(t_idx * ROW_HEIGHT_PX) + 4.0,
                    max(18.0, dur_s * self._vm.px_per_sec),
                    float(ROW_HEIGHT_PX - 8),
                )
                painter.setBrush(qcolor("hold_bg", 225))
                painter.setPen(QPen(qcolor("accent"), 1.4, Qt.PenStyle.DashLine))
                painter.drawRoundedRect(rect, 6.0, 6.0)
                painter.setPen(qcolor("ink"))
                painter.drawText(rect.adjusted(6.0, 0.0, -6.0, 0.0), Qt.AlignmentFlag.AlignVCenter, text)

    def _paint_playhead(self, painter: QPainter, w: float, h: float) -> None:
        px = self._time_to_px(self._vm.playhead_s)
        if 0.0 <= px <= w:
            painter.setPen(QPen(qcolor("fl_playhead"), 1.6))
            painter.drawLine(QPointF(px, 0.0), QPointF(px, h))

    def _paint_empty_hint(self, painter: QPainter, w: float, h: float) -> None:
        hint = "右键按住片段 120ms 呼出 8 扇区轮盘 · 拖入效果存储台或启用画笔绘制「制作效果」"
        painter.setFont(ui_font(9.0))
        fm = painter.fontMetrics()
        pad_x = 18.0
        pad_y = 10.0
        max_pw = max(160.0, w - 24.0)
        single_w = float(fm.horizontalAdvance(hint)) + pad_x * 2.0
        if single_w <= max_pw:
            pw = single_w
            ph = max(40.0, float(fm.height()) + pad_y * 2.0)
            flags = int(Qt.AlignmentFlag.AlignCenter)
        else:
            pw = max_pw
            text_w = max(80, int(pw - pad_x * 2.0))
            wrapped = fm.boundingRect(
                QRect(0, 0, text_w, 400),
                int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                hint,
            )
            ph = max(44.0, float(wrapped.height()) + pad_y * 2.0)
            flags = int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap)

        pill = QRectF((w - pw) * 0.5, max(16.0, (h - ph) * 0.42), pw, ph)
        paint_floating_pill(painter, pill, radius=14.0, fill_alpha=240)
        painter.setPen(qcolor("muted"))
        painter.drawText(
            pill.adjusted(pad_x, pad_y * 0.5, -pad_x, -pad_y * 0.5),
            flags,
            hint,
        )


class MinimalTimelinePanel(QWidget):
    """Minimal Mode `极简时间线` panel sharing the exact same L1 session/playback/selection truth."""

    def __init__(
        self,
        ctx: Any,
        *,
        view_model: MinimalTimelineViewModel | None = None,
        scene_vault: SceneVaultViewModel | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("minimal_timeline")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._vm = view_model if view_model is not None else MinimalTimelineViewModel(ctx, scene_vault=scene_vault)
        self._owns_vm = view_model is None
        self._build_ui()
        self._unsub = self._vm.subscribe(self._sync_header)
        self._sync_header()

    @property
    def view_model(self) -> MinimalTimelineViewModel:
        return self._vm

    @property
    def canvas(self) -> _MinimalCanvas:
        return self._canvas

    def closeEvent(self, event: object) -> None:  # noqa: N802
        self._unsub()
        if self._owns_vm:
            self._vm.dispose()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_transport_row())
        root.addWidget(self._build_tool_row())

        grid_host = QWidget(self)
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)

        corner = QWidget(grid_host)
        corner.setFixedSize(HEADER_WIDTH_PX, RULER_HEIGHT_PX)
        set_widget_semantic_props(corner, role="panel_header", repolish=False)
        c_lay = QHBoxLayout(corner)
        c_lay.setContentsMargins(8, 2, 6, 2)
        c_lay.setSpacing(4)
        c_lbl = QLabel("轨道", corner)
        set_widget_semantic_props(c_lbl, role="card-title", repolish=False)
        c_lay.addWidget(c_lbl, 1)
        quick_add = QToolButton(corner)
        quick_add.setText("+")
        quick_add.setToolTip("快速添加 DMX 轨道")
        set_widget_semantic_props(quick_add, role="tool", density="compact", repolish=False)
        quick_add.clicked.connect(lambda: self._vm.add_track(TrackKind.DMX))
        c_lay.addWidget(quick_add)

        self._ruler = MinimalRulerWidget(self._vm, grid_host)
        self._headers = MinimalTrackHeaderWidget(self._vm, grid_host)
        self._canvas = _MinimalCanvas(self._vm, grid_host)

        grid.addWidget(corner, 0, 0)
        grid.addWidget(self._ruler, 0, 1)
        grid.addWidget(self._headers, 1, 0)
        grid.addWidget(self._canvas, 1, 1)
        grid.setRowStretch(1, 1)
        grid.setColumnStretch(1, 1)
        root.addWidget(grid_host, 1)

        self._lanes = ParameterLanesWidget(self._vm.parameter_lanes, self)
        root.addWidget(self._lanes)

    def _build_transport_row(self) -> QWidget:
        bar = QWidget(self)
        set_widget_semantic_props(bar, role="toolbar", density="compact", repolish=False)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(8, 4, 8, 3)
        lay.setSpacing(4)

        self._rewind_btn = self._icon_tool(bar, "skip_back", "回到起点", lambda: self._vm.scrub_to(0.0))
        self._play_btn = self._icon_tool(bar, "play", "播放 / 暂停", self._vm.toggle_play_pause, checkable=True)
        self._stop_btn = self._icon_tool(bar, "stop", "停止并归零", self._vm.stop)
        self._rec_btn = self._icon_tool(bar, "record", "录制开关", self._vm.toggle_record, checkable=True)
        for btn in (self._rewind_btn, self._play_btn, self._stop_btn, self._rec_btn):
            lay.addWidget(btn)

        self._pos_lbl = QLabel("位置 0.00 s", bar)
        self._pos_lbl.setFont(mono_font(8, bold=True))
        set_widget_semantic_props(self._pos_lbl, role="readout", repolish=False)
        lay.addWidget(self._pos_lbl)

        self._tc_badge = BadgeLabel("TC 25fps", variant="info", parent=bar)
        lay.addWidget(self._tc_badge)

        self._status = QLabel("右键按住片段 120ms 呼出 8 扇区轮盘 · Alt+拖拽绘制占位片段", bar)
        set_widget_semantic_props(self._status, role="status_label", repolish=False)
        lay.addWidget(self._status, 1)

        self._tc_readout = QLabel("00:00.00", bar)
        self._tc_readout.setFont(mono_font(9, bold=True))
        set_widget_semantic_props(self._tc_readout, role="readout", repolish=False)
        lay.addWidget(self._tc_readout)
        return bar

    def _build_tool_row(self) -> QWidget:
        bar = QWidget(self)
        set_widget_semantic_props(bar, role="panel_header", density="compact", repolish=False)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(8, 3, 8, 4)
        lay.setSpacing(5)

        self._select_btn = self._pill_btn(bar, "指针", checkable=True, checked=True)
        self._select_btn.clicked.connect(lambda: self._vm.set_edit_tool("select"))
        lay.addWidget(self._select_btn)

        self._pen_btn = self._pill_btn(bar, "画笔绘制 (制作效果)", checkable=True, checked=False)
        self._pen_btn.toggled.connect(self._on_pen_toggled)
        lay.addWidget(self._pen_btn)

        self._magnet_btn = self._pill_btn(bar, "磁吸", checkable=True, checked=True)
        self._magnet_btn.toggled.connect(self._on_magnet_toggled)
        lay.addWidget(self._magnet_btn)

        add_btn = QToolButton(bar)
        add_btn.setText("+ 轨道")
        add_btn.setMinimumWidth(84)
        add_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        set_widget_semantic_props(add_btn, role="pill", variant="primary", repolish=False)
        add_menu = QMenu(add_btn)
        for kind in BUILTIN_TRACK_KINDS:
            plugin = BuiltinTrackPlugin(kind)
            act = add_menu.addAction(f"{plugin.display_name} ({kind.value})")
            act.triggered.connect(lambda _=False, k=kind: self._vm.add_track(k))
        add_btn.setMenu(add_menu)
        lay.addWidget(add_btn)

        lay.addStretch(1)

        zoom_out = self._pill_btn(bar, "−")
        zoom_out.setFixedWidth(26)
        zoom_out.clicked.connect(self._vm.zoom_out)
        lay.addWidget(zoom_out)

        zoom_in = self._pill_btn(bar, "+")
        zoom_in.setFixedWidth(26)
        zoom_in.clicked.connect(self._vm.zoom_in)
        lay.addWidget(zoom_in)

        fit_btn = self._pill_btn(bar, "适配")
        fit_btn.clicked.connect(lambda: self._vm.zoom_fit(float(max(320, self._canvas.width()))))
        lay.addWidget(fit_btn)
        return bar

    @staticmethod
    def _icon_tool(
        parent: QWidget,
        icon_name: str,
        tooltip: str,
        slot: Any,
        *,
        checkable: bool = False,
    ) -> QToolButton:
        btn = QToolButton(parent)
        icon = load_toolbar_icon(icon_name, size=14)
        if not icon.isNull():
            btn.setIcon(icon)
        else:
            btn.setText(tooltip[:1])
        btn.setToolTip(tooltip)
        btn.setCheckable(checkable)
        btn.setFixedSize(26, 24)
        set_widget_semantic_props(btn, role="tool", density="compact", repolish=False)
        btn.clicked.connect(slot)
        return btn

    @staticmethod
    def _pill_btn(
        parent: QWidget,
        text: str,
        *,
        checkable: bool = False,
        checked: bool = False,
    ) -> QPushButton:
        btn = QPushButton(text, parent)
        btn.setCheckable(checkable)
        btn.setChecked(checked)
        set_widget_semantic_props(btn, role="pill", active=checked, repolish=False)
        return btn

    def _on_pen_toggled(self, checked: bool) -> None:
        self._vm.set_edit_tool("pen" if checked else "select")

    def _on_magnet_toggled(self, checked: bool) -> None:
        self._vm.magnetic_enabled = bool(checked)
        set_widget_semantic_props(self._magnet_btn, active=bool(checked))

    def _sync_header(self) -> None:
        self._pos_lbl.setText(f"位置 {self._vm.playhead_s:.2f} s")
        self._tc_readout.setText(self._vm.formatted_playhead())
        self._tc_badge.setText(f"TC {round(self._vm.timecode_fps)}fps")

        self._play_btn.blockSignals(True)
        self._play_btn.setChecked(self._vm.is_playing)
        set_widget_semantic_props(self._play_btn, active=self._vm.is_playing)
        self._play_btn.blockSignals(False)

        self._rec_btn.blockSignals(True)
        self._rec_btn.setChecked(self._vm.is_recording)
        set_widget_semantic_props(
            self._rec_btn,
            variant="danger" if self._vm.is_recording else None,
            active=self._vm.is_recording,
        )
        self._rec_btn.blockSignals(False)

        self._pen_btn.blockSignals(True)
        self._pen_btn.setChecked(self._vm.pen_mode)
        set_widget_semantic_props(self._pen_btn, active=self._vm.pen_mode)
        self._pen_btn.blockSignals(False)

        self._select_btn.blockSignals(True)
        self._select_btn.setChecked(not self._vm.pen_mode)
        set_widget_semantic_props(self._select_btn, active=not self._vm.pen_mode)
        self._select_btn.blockSignals(False)

        if self._vm.status_message:
            self._status.setText(self._vm.status_message)


__all__ = ["MinimalTimelinePanel"]
