"""High-speed viewport-clipped HiDPI QPainter Warm-Ivory timeline clip canvas.

Renders ALL 8 canonical TrackKinds (`dmx`, `audio`, `drone`, `firework`, `video`,
`laser_preview`, `camera`, `camera_switcher`) over Warm-Ivory paper tokens (`ui/theme/`)
with ZERO hardcoded `#RRGGBB` literals, ZERO QGraphicsView, and ZERO DMX timers.
"""

from __future__ import annotations

import json
import math
from typing import Any, override

from PySide6.QtCore import QMimeData, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QContextMenuEvent,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPolygonF,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QMenu, QWidget

from wubaiji.domain.enums import HoldMode, TrackKind
from wubaiji.domain.timeline import Clip
from wubaiji.ui.theme.painting import paint_canvas_bed, paint_floating_pill, qcolor

from ._atmosphere_fx import paint_ambient_dot_lattice
from .atmosphere_mode import TimelineAtmosphereController
from .atmosphere_paint import (
    AtmosphereCardHitZones,
    AtmosphereCardRenderState,
    format_score_tooltip,
    paint_clip_with_atmosphere_blend,
)
from .viewmodel import DISPATCH_SCENE_MIME, SCENE_VAULT_MIME, TimelineViewModel, TrackLaneRow


def _parse_scene_drop_mime(mime: QMimeData | None) -> dict[str, Any] | None:
    """Extract normalized scene payload from Dispatch or SceneVault MIME data."""
    if mime is None:
        return None
    for fmt in (DISPATCH_SCENE_MIME, SCENE_VAULT_MIME):
        if not mime.hasFormat(fmt):
            continue
        raw = bytes(mime.data(fmt).data()).decode("utf-8", errors="ignore").strip()
        if not raw:
            return None
        if raw.startswith("{"):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return parsed
            except ValueError:
                return None
        return {"scene_id": raw}
    return None


class TimelineCanvasWidget(QWidget):
    """Viewport-clipped custom HiDPI QPainter Warm-Ivory canvas for all polymorphic timeline tracks."""

    def __init__(self, vm: TimelineViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self._pan_anchor: QPointF | None = None
        self._marquee_origin: QPointF | None = None
        self._marquee_current: QPointF | None = None
        self._atmosphere: TimelineAtmosphereController | None = None
        self._atmo_hit_zones: dict[str, AtmosphereCardHitZones] = {}
        self._hover_clip_id: str | None = None
        self._hover_u: float | None = None
        self._cursor_pos: QPointF | None = None
        self._drop_preview: tuple[str, float, float, str] | None = None
        self.setObjectName("timelineCanvas")
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._unsub = vm.subscribe(self.update)

    @property
    def atmosphere_controller(self) -> TimelineAtmosphereController | None:
        return self._atmosphere

    @property
    def atmosphere_mode(self) -> bool:
        return bool(self._atmosphere is not None and self._atmosphere.is_atmosphere())

    def set_atmosphere_controller(self, controller: TimelineAtmosphereController | None) -> None:
        self._atmosphere = controller
        self.update()

    def set_atmosphere_mode(self, enabled: bool, *, animate: bool = False) -> None:
        """Enable or disable Atmosphere / Musical-Score Mode directly on this canvas."""
        if self._atmosphere is None:
            self._atmosphere = TimelineAtmosphereController(self._vm, self)
        self._atmosphere.set_atmosphere_mode(enabled, animate=animate)
        self.update()

    def set_atmosphere_unit(self, unit: str) -> None:
        """Switch Atmosphere numeric unit (`'percent'` or `'dmx'`)."""
        if self._atmosphere is None:
            self._atmosphere = TimelineAtmosphereController(self._vm, self)
        self._atmosphere.set_unit(unit)
        self.update()

    @override
    def closeEvent(self, event: object) -> None:
        self._unsub()
        super().closeEvent(event)  # type: ignore[arg-type]

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._vm.set_viewport_size(float(self.width()), float(self.height()))

    # ── Mouse / Wheel Navigation & Direct Clip Editing ───────────────────────

    @override
    def wheelEvent(self, event: QWheelEvent) -> None:
        delta_y = event.angleDelta().y()
        if delta_y == 0:
            super().wheelEvent(event)
            return
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._vm.pan_by_px(-delta_y * 0.45, 0.0)
        else:
            factor = 1.15 if delta_y > 0 else (1.0 / 1.15)
            self._vm.zoom_at(factor, anchor_x_px=event.position().x())
        event.accept()

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_anchor = pos
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        if self._try_hit_atmosphere_pill(pos):
            event.accept()
            return

        hit = self._vm.hit_test_clip(pos.x(), pos.y())
        if hit is not None:
            _track, clip, zone = hit
            mods = event.modifiers()
            if mods & Qt.KeyboardModifier.ControlModifier:
                self._vm.select_clip(clip.id, toggle=True)
            elif mods & Qt.KeyboardModifier.ShiftModifier:
                self._vm.select_clip(clip.id, additive=True)
            elif clip.id not in self._vm.selected_clip_ids:
                self._vm.select_clip(clip.id)
            mode = "trim_left" if zone == "left" else ("trim_right" if zone == "right" else "move")
            self._vm.begin_drag(clip.id, mode=mode, origin_time_s=self._vm.px_to_time(pos.x()))
            event.accept()
            return

        if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self._vm.clear_selection()
        self._marquee_origin = pos
        self._marquee_current = pos
        self.update()
        event.accept()

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        if self._pan_anchor is not None:
            delta = pos - self._pan_anchor
            self._pan_anchor = pos
            self._vm.pan_by_px(-delta.x(), -delta.y())
            event.accept()
            return

        if self._vm.drag_session is not None:
            row = self._vm.row_at_y(pos.y())
            self._vm.update_drag(
                self._vm.px_to_time(pos.x()),
                target_track_id=row.track.id if row is not None else None,
                alt_bypass=bool(event.modifiers() & Qt.KeyboardModifier.AltModifier),
            )
            event.accept()
            return

        if self._marquee_origin is not None:
            self._marquee_current = pos
            self._vm.marquee_select(
                self._vm.px_to_time(self._marquee_origin.x()),
                self._vm.px_to_time(pos.x()),
                self._marquee_origin.y(),
                pos.y(),
                additive=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier),
            )
            self.update()
            event.accept()
            return

        hit = self._vm.hit_test_clip(pos.x(), pos.y())
        self._update_atmosphere_hover(pos, hit)
        self.setCursor(
            Qt.CursorShape.SizeHorCursor
            if (hit is not None and hit[2] in ("left", "right"))
            else Qt.CursorShape.ArrowCursor
        )
        super().mouseMoveEvent(event)

    @override
    def leaveEvent(self, event: object) -> None:
        if self._hover_clip_id is not None or self._hover_u is not None or self._cursor_pos is not None:
            self._hover_clip_id = None
            self._hover_u = None
            self._cursor_pos = None
            self.update()
        super().leaveEvent(event)  # type: ignore[arg-type]

    @override
    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        ctrl = self._atmosphere
        if ctrl is None or not ctrl.is_atmosphere():
            super().contextMenuEvent(event)
            return
        pos = event.pos()
        hit = self._vm.hit_test_clip(float(pos.x()), float(pos.y()))
        if hit is None:
            super().contextMenuEvent(event)
            return
        track, clip, _zone = hit
        score = ctrl.score_for_clip(clip, track)
        menu = QMenu(self)
        series = list(score.get("channel_series") or ())
        if len(series) > 1:
            ch_menu = menu.addMenu("查看通道曲线")
            cur_k = ctrl.selected_channel_for(clip.id, series)
            for s in series:
                k = str(s["key"])
                act = ch_menu.addAction(("● " if k == cur_k else "○ ") + str(s["label"]))
                act.triggered.connect(lambda _c=False, cid=clip.id, ck=k: ctrl.set_clip_channel(cid, ck))
            act_all = ch_menu.addAction(("● " if cur_k == "__all__" else "○ ") + "全部叠加总览")
            act_all.triggered.connect(lambda _c=False, cid=clip.id: ctrl.set_clip_channel(cid, "__all__"))
        unit_menu = menu.addMenu("数值单位")
        cur_u = ctrl.display_unit()
        for uid, ulbl in (("percent", "百分比 (0–100%)"), ("dmx", "DMX 数值 (0–255)")):
            uact = unit_menu.addAction(("● " if cur_u == uid else "○ ") + ulbl)
            uact.triggered.connect(lambda _c=False, u=uid: ctrl.set_unit(u))
        menu.addSeparator()
        sw_act = menu.addAction("切换到编程模式编辑后处理…")
        sw_act.triggered.connect(lambda: ctrl.set_mode("programming", animate=True))
        menu.exec(event.globalPos())

    def _try_hit_atmosphere_pill(self, pos: QPointF) -> bool:
        ctrl = self._atmosphere
        if ctrl is None or ctrl.progress() < 0.5:
            return False
        for clip_id, zones in self._atmo_hit_zones.items():
            for pill_rect, channel_key in zones.channel_pills:
                if pill_rect.contains(pos):
                    ctrl.set_clip_channel(clip_id, channel_key)
                    self.update()
                    return True
        return False

    def _update_atmosphere_hover(self, pos: QPointF, hit: tuple[object, Clip, str] | None) -> None:
        ctrl = self._atmosphere
        if ctrl is None or ctrl.progress() <= 0.02:
            return
        self._cursor_pos = pos
        new_cid: str | None = None
        new_u: float | None = None
        if hit is not None:
            track, clip, _zone = hit
            new_cid = clip.id
            zones = self._atmo_hit_zones.get(clip.id)
            if zones is not None and zones.plot_rect is not None and zones.plot_rect.width() > 0.0:
                in_fixture = zones.fixture_rect is not None and zones.fixture_rect.contains(pos)
                if not in_fixture and zones.plot_rect.adjusted(-4.0, -10.0, 4.0, 10.0).contains(pos):
                    new_u = max(0.0, min(1.0, (pos.x() - zones.plot_rect.left()) / zones.plot_rect.width()))
            score = ctrl.score_for_clip(clip, track)  # type: ignore[arg-type]
            self.setToolTip(format_score_tooltip(score, ctrl.display_unit()))
        elif self.toolTip():
            self.setToolTip("")
        if new_cid != self._hover_clip_id or new_u != self._hover_u:
            self._hover_clip_id = new_cid
            self._hover_u = new_u
            self.update()

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.MiddleButton and self._pan_anchor is not None:
            self._pan_anchor = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            if self._vm.drag_session is not None:
                self._vm.commit_drag()
                event.accept()
                return
            if self._marquee_origin is not None:
                self._marquee_origin = None
                self._marquee_current = None
                self.update()
                event.accept()
                return
        super().mouseReleaseEvent(event)

    # ── Scene Drag-and-Drop Target (Dispatch & SceneVault Cards) ─────────────

    def _resolve_drop_track_id(self, y_px: float) -> tuple[str | None, bool]:
        """Return `(target_track_id, allowed)` for a scene drop at vertical coordinate `y_px`."""
        row = self._vm.row_at_y(y_px)
        if row is not None:
            if row.kind == TrackKind.DMX and not row.locked:
                return (row.track.id, True)
            return (None, False)
        fallback = next(
            (t for t in self._vm.tracks if t.kind == TrackKind.DMX and not self._vm.is_track_locked(t.id)), None
        )
        if fallback is not None:
            return (fallback.id, True)
        # Allow drop onto empty canvas (auto-creates a DMX track on commit)
        return (None, True)

    @override
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if _parse_scene_drop_mime(event.mimeData()) is not None:
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    @override
    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        payload = _parse_scene_drop_mime(event.mimeData())
        if payload is None:
            event.ignore()
            return
        pos = event.position()
        target_tid, allowed = self._resolve_drop_track_id(pos.y())
        if not allowed:
            self._drop_preview = None
            self.update()
            event.ignore()
            return
        bypass = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        start_s = self._vm.snap_time(self._vm.px_to_time(pos.x()), bypass=bypass).snapped_s
        raw_dur = payload.get("duration_s", 4.0)
        dur_s = float(raw_dur) if isinstance(raw_dur, (int, float)) and raw_dur > 0 else 4.0
        label = str(payload.get("name") or payload.get("scene_id") or "场景")
        self._drop_preview = (target_tid or "", start_s, dur_s, label)
        self.update()
        event.acceptProposedAction()

    @override
    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        if self._drop_preview is not None:
            self._drop_preview = None
            self.update()
        super().dragLeaveEvent(event)

    @override
    def dropEvent(self, event: QDropEvent) -> None:
        payload = _parse_scene_drop_mime(event.mimeData())
        self._drop_preview = None
        if payload is None:
            self.update()
            event.ignore()
            return
        pos = event.position()
        target_tid, allowed = self._resolve_drop_track_id(pos.y())
        if not allowed:
            self.update()
            event.ignore()
            return
        bypass = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        start_s = self._vm.snap_time(self._vm.px_to_time(pos.x()), bypass=bypass).snapped_s
        clip = self._vm.drop_scene_payload(payload, track_id=target_tid, start_time_s=start_s)
        self.update()
        if clip is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    # ── HiDPI Clipped Warm-Ivory QPainter Rendering ──────────────────────────

    @override
    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._atmo_hit_zones.clear()
        w = float(self.width())
        h = float(self.height())
        full_rect = QRectF(0.0, 0.0, w, h)
        paint_canvas_bed(painter, full_rect, style="paper", top_rim=False)
        painter.fillRect(full_rect, qcolor("lane_bed", 180))

        scroll_y = self._vm.viewport.scroll_y_px
        t_vis_0, t_vis_1 = self._vm.viewport.visible_time_range()
        rows = self._vm.track_rows()

        for row in rows:
            y0 = float(row.y_top) - scroll_y
            if y0 + row.total_height < 0.0 or y0 > h:
                continue
            lane_token = "lane_even" if row.index % 2 == 0 else "lane_odd"
            painter.fillRect(QRectF(0.0, y0, w, float(row.base_height)), qcolor(lane_token))
            if row.sublanes:
                painter.fillRect(
                    QRectF(0.0, y0 + row.base_height, w, float(row.total_height - row.base_height)),
                    qcolor("input"),
                )
            painter.setPen(QPen(qcolor("lane_grid"), 1.0))
            painter.drawLine(QPointF(0.0, y0 + row.total_height - 0.5), QPointF(w, y0 + row.total_height - 0.5))

        if self._vm.show_grid:
            self._paint_grid(painter, w, h, t_vis_0, t_vis_1)

        if self._atmosphere is not None and self._atmosphere.progress() > 0.02:
            paint_ambient_dot_lattice(
                painter,
                full_rect,
                phase=self._atmosphere.phase(),
                progress=self._atmosphere.progress(),
                cursor=self._cursor_pos,
            )

        selected_ids = set(self._vm.selected_clip_ids)
        for row in rows:
            y0 = float(row.y_top) - scroll_y
            if y0 + row.total_height < 0.0 or y0 > h:
                continue
            self._paint_row_clips(painter, row, y0, w, t_vis_0, t_vis_1, selected_ids)
            if row.sublanes:
                self._paint_sublanes(painter, row, y0, w)

        if not rows and w >= 220.0 and h >= 72.0:
            self._paint_empty_hint(painter, w, h)

        self._paint_drop_preview(painter, rows, scroll_y)
        self._paint_snap_guide(painter, h)
        self._paint_playhead(painter, w, h)
        self._paint_marquee(painter)
        painter.end()

    def _paint_drop_preview(self, painter: QPainter, rows: tuple[TrackLaneRow, ...], scroll_y: float) -> None:
        if self._drop_preview is None:
            return
        tid, start_s, dur_s, label = self._drop_preview
        row = next((r for r in rows if r.track.id == tid), rows[0] if rows else None)
        y0 = (float(row.y_top) - scroll_y) if row is not None else 4.0
        h_box = (float(row.base_height) - 6.0) if row is not None else 46.0
        x0 = self._vm.time_to_px(start_s)
        w_box = max(18.0, dur_s * self._vm.viewport.px_per_sec)
        rect = QRectF(x0, y0 + 3.0, w_box, h_box)
        painter.setBrush(qcolor("hold_bg", 220))
        painter.setPen(QPen(qcolor("accent"), 1.4, Qt.PenStyle.DashLine))
        painter.drawRoundedRect(rect, 5.0, 5.0)
        self._paint_clip_label(painter, rect, label)

    def _paint_empty_hint(self, painter: QPainter, w: float, h: float) -> None:
        pill_w = min(280.0, w - 32.0)
        pill_h = 34.0
        rect = QRectF((w - pill_w) * 0.5, (h - pill_h) * 0.5, pill_w, pill_h)
        paint_floating_pill(painter, rect, radius=10.0)
        painter.setPen(qcolor("muted"))
        font = QFont(self.font())
        font.setPixelSize(11)
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "点击「+ 轨道」添加 DMX / 视觉轨开始编排")

    def _paint_grid(self, painter: QPainter, w: float, h: float, t0: float, t1: float) -> None:
        grid = self._vm.beat_grid
        beat_pen = QPen(qcolor("lane_grid"), 1.0)
        bar_pen = QPen(qcolor("lane_major"), 1.0)
        if grid is not None and grid.beat_times:
            downbeats = set(grid.downbeat_times)
            for bt in grid.beat_times:
                if bt < t0 - 1.0 or bt > t1 + 1.0:
                    continue
                x = self._vm.time_to_px(bt)
                if 0.0 <= x <= w:
                    painter.setPen(bar_pen if bt in downbeats else beat_pen)
                    painter.drawLine(QPointF(x, 0.0), QPointF(x, h))
        else:
            beat_step = 60.0 / self._vm.bpm
            if beat_step * self._vm.viewport.px_per_sec >= 12.0:
                start_k = max(0, int(t0 / beat_step))
                end_k = int(t1 / beat_step) + 1
                for k in range(start_k, min(end_k + 1, start_k + 300)):
                    x = self._vm.time_to_px(k * beat_step)
                    if 0.0 <= x <= w:
                        painter.setPen(bar_pen if k % 4 == 0 else beat_pen)
                        painter.drawLine(QPointF(x, 0.0), QPointF(x, h))

        sec_pen = QPen(qcolor("rhine_amber"), 1.0, Qt.PenStyle.DashLine)
        for evt in self._vm.structure_events:
            if t0 <= evt.t <= t1 and (evt.event_type in ("section", "section_change", "boundary") or evt.prev_section):
                x = self._vm.time_to_px(evt.t)
                painter.setPen(sec_pen)
                painter.drawLine(QPointF(x, 0.0), QPointF(x, h))

    def _paint_row_clips(
        self,
        painter: QPainter,
        row: TrackLaneRow,
        y0: float,
        w: float,
        t0: float,
        t1: float,
        selected_ids: set[str],
    ) -> None:
        clips = sorted(row.track.clips, key=lambda c: c.start_time)
        for idx, clip in enumerate(clips):
            _, start_s, dur_s = self._vm.effective_clip_geometry(clip)
            end_s = start_s + dur_s
            next_start = clips[idx + 1].start_time if idx + 1 < len(clips) else None
            has_hold = clip.timing.hold_mode != HoldMode.NONE
            if end_s < t0 and not has_hold:
                continue
            if start_s > t1:
                continue

            x0 = self._vm.time_to_px(start_s)
            x1 = self._vm.time_to_px(end_s)
            clip_rect = QRectF(x0, y0 + 3.0, max(4.0, x1 - x0), float(row.base_height) - 6.0)
            selected = clip.id in selected_ids

            if row.kind == TrackKind.DMX:
                self._paint_dmx_clip(painter, clip, clip_rect, row, selected, next_start, w)
            elif row.kind == TrackKind.AUDIO:
                self._paint_audio_clip(painter, clip, clip_rect, row, selected)
            elif row.kind in (TrackKind.CAMERA, TrackKind.CAMERA_SWITCHER):
                self._paint_camera_clip(painter, clip, clip_rect, row, selected)
            else:
                self._paint_visual_media_clip(painter, clip, clip_rect, row, selected)

    def _paint_dmx_clip(
        self,
        painter: QPainter,
        clip: Clip,
        rect: QRectF,
        row: TrackLaneRow,
        selected: bool,
        next_start_s: float | None,
        canvas_w: float,
    ) -> None:
        self._paint_dmx_hold_and_precharge(painter, clip, rect, next_start_s, canvas_w)

        def _paint_compact_programming_clip() -> None:
            base = QColor(row.accent_color)
            fill = qcolor("selected_strong", 235) if selected else QColor(base.lighter(168))
            fill.setAlpha(235 if not row.track.muted else 110)
            border_col = qcolor("accent") if selected else base.darker(115)
            painter.setBrush(fill)
            painter.setPen(QPen(border_col, 2.0 if selected else 1.1))
            painter.drawRoundedRect(rect, 5.0, 5.0)

            painter.setPen(QPen(qcolor("glass_top", 165), 1.0))
            painter.drawLine(
                QPointF(rect.left() + 4.0, rect.top() + 1.0), QPointF(rect.right() - 4.0, rect.top() + 1.0)
            )

            if clip.frames and rect.width() >= 10.0:
                self._paint_dmx_envelope(painter, clip, rect, base)

            self._paint_fade_wedges(painter, clip, rect)
            self._paint_clip_label(painter, rect, clip.metadata.label or clip.effect.preset_name or clip.id)
            self._paint_dmx_badges(painter, clip, rect)

        ctrl = self._atmosphere
        if ctrl is None or ctrl.progress() <= 0.01:
            _paint_compact_programming_clip()
            return

        score = ctrl.score_for_clip(clip, row.track)
        _, start_s, dur_s = self._vm.effective_clip_geometry(clip)
        play_s = self._vm.playhead_s
        play_u = (
            max(0.0, min(1.0, (play_s - start_s) / dur_s))
            if (dur_s > 1e-6 and start_s <= play_s <= start_s + dur_s)
            else None
        )
        hover_u = self._hover_u if self._hover_clip_id == clip.id else None
        series = list(score.get("channel_series") or ())
        state = AtmosphereCardRenderState(
            duration_s=dur_s,
            selected=selected,
            hovered=(self._hover_clip_id == clip.id),
            unit=ctrl.display_unit(),
            selected_channel=ctrl.selected_channel_for(clip.id, series),
            phase=ctrl.phase(),
            playhead_u=play_u,
            hover_u=hover_u,
        )
        self._atmo_hit_zones[clip.id] = paint_clip_with_atmosphere_blend(
            painter, rect, score, state, ctrl.progress(), _paint_compact_programming_clip
        )

    def _paint_dmx_hold_and_precharge(
        self,
        painter: QPainter,
        clip: Clip,
        rect: QRectF,
        next_start_s: float | None,
        canvas_w: float,
    ) -> None:
        if clip.timing.hold_mode != HoldMode.NONE:
            tail_end_x = canvas_w if next_start_s is None else min(canvas_w, self._vm.time_to_px(next_start_s))
            if tail_end_x > rect.right():
                tail_rect = QRectF(rect.right(), rect.top() + 2.0, tail_end_x - rect.right(), rect.height() - 4.0)
                hold_bg = qcolor("hold_bg", 155)
                if clip.timing.hold_mode == HoldMode.LAST_CYCLE:
                    painter.fillRect(tail_rect, hold_bg)
                    painter.setBrush(QBrush(qcolor("hold_border"), Qt.BrushStyle.BDiagPattern))
                else:
                    painter.setBrush(hold_bg)
                painter.setPen(QPen(qcolor("hold_border"), 1.0, Qt.PenStyle.DashLine))
                painter.drawRect(tail_rect)

        if (clip.post.precharge_enabled or self._vm.precharge_global) and clip.post.precharge_lead_ms > 0.0:
            lead_px = (clip.post.precharge_lead_ms / 1000.0) * self._vm.viewport.px_per_sec
            px0 = max(0.0, rect.left() - lead_px)
            painter.setPen(QPen(qcolor("rhine_amber"), 2.0, Qt.PenStyle.DotLine))
            painter.drawLine(QPointF(px0, rect.center().y()), QPointF(rect.left(), rect.center().y()))

    def _paint_fade_wedges(self, painter: QPainter, clip: Clip, rect: QRectF) -> None:
        scale = self._vm.viewport.px_per_sec
        if clip.fade.fade_in > 0.0:
            fi_w = min(rect.width(), clip.fade.fade_in * scale)
            tri = QPolygonF([rect.topLeft(), QPointF(rect.left() + fi_w, rect.top()), rect.bottomLeft()])
            painter.setBrush(qcolor("ink", 38 if clip.fade.fade_in_direction == "none" else 62))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPolygon(tri)
        if clip.fade.fade_out > 0.0:
            fo_w = min(rect.width(), clip.fade.fade_out * scale)
            tri = QPolygonF([QPointF(rect.right() - fo_w, rect.top()), rect.topRight(), rect.bottomRight()])
            painter.setBrush(qcolor("ink", 38 if clip.fade.fade_out_direction == "none" else 62))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPolygon(tri)

    def _paint_dmx_badges(self, painter: QPainter, clip: Clip, rect: QRectF) -> None:
        badge_x = rect.right() - 6.0
        if clip.post.post_process_programs:
            badge_w = 26.0
            brect = QRectF(badge_x - badge_w, rect.top() + 3.0, badge_w, 14.0)
            painter.setBrush(qcolor("accent"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(brect, 3.0, 3.0)
            painter.setPen(qcolor("glass_top"))
            font = QFont(self.font())
            font.setPixelSize(8)
            painter.setFont(font)
            painter.drawText(brect, Qt.AlignmentFlag.AlignCenter, f"P{len(clip.post.post_process_programs)}")
            badge_x -= badge_w + 3.0
        if clip.light_tracking.enabled:
            painter.setBrush(qcolor("KEYFRAME_GOLD"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(badge_x - 5.0, rect.top() + 10.0), 4.0, 4.0)

    def _paint_dmx_envelope(self, painter: QPainter, clip: Clip, rect: QRectF, accent: QColor) -> None:
        frames = clip.frames
        dur = max(0.001, clip.duration)
        step = max(1, len(frames) // max(2, min(80, int(rect.width() / 3.0))))
        path = QPainterPath()
        first = True
        for f in frames[::step]:
            frac = max(0.0, min(1.0, f.timestamp / dur))
            peak = (max(f.data) / 255.0) if f.data else 0.0
            px = rect.left() + frac * rect.width()
            py = rect.bottom() - 3.0 - peak * (rect.height() - 18.0)
            if first:
                path.moveTo(px, py)
                first = False
            else:
                path.lineTo(px, py)
        if not first:
            painter.setPen(QPen(QColor(accent.darker(130)), 1.3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)

    def _paint_audio_clip(self, painter: QPainter, clip: Clip, rect: QRectF, row: TrackLaneRow, selected: bool) -> None:
        fill = qcolor("hold_bg" if selected else "score_disp_top")
        painter.setBrush(fill)
        border_col = qcolor("accent") if selected else QColor(row.accent_color)
        painter.setPen(QPen(border_col, 1.6 if selected else 1.1))
        painter.drawRoundedRect(rect, 5.0, 5.0)
        peaks = self._vm.waveform_peaks(row.track.id)
        mid_y = rect.center().y() + 4.0
        max_amp = max(4.0, (rect.height() - 18.0) * 0.5)
        n_bars = max(4, min(160, int(rect.width() / 3.0)))
        painter.setPen(QPen(qcolor("muted"), 1.3))
        for i in range(n_bars):
            frac = i / max(1, n_bars - 1)
            amp = (
                peaks[min(len(peaks) - 1, int(frac * len(peaks)))]
                if peaks
                else (0.25 + 0.65 * abs(math.sin(frac * 18.0 + 0.7)))
            )
            bx = rect.left() + 2.0 + frac * max(1.0, rect.width() - 4.0)
            h_bar = amp * max_amp
            painter.drawLine(QPointF(bx, mid_y - h_bar), QPointF(bx, mid_y + h_bar))
        self._paint_clip_label(painter, rect, clip.metadata.label or "Audio")

    def _paint_visual_media_clip(
        self, painter: QPainter, clip: Clip, rect: QRectF, row: TrackLaneRow, selected: bool
    ) -> None:
        accent = QColor(row.accent_color)
        bg = QColor(accent)
        bg.setAlpha(60 if not selected else 110)
        painter.setBrush(bg)
        painter.setPen(QPen(qcolor("accent") if selected else accent, 1.8 if selected else 1.2))
        painter.drawRoundedRect(rect, 5.0, 5.0)
        painter.fillRect(QRectF(rect.left() + 1.0, rect.top() + 1.0, max(0.0, rect.width() - 2.0), 4.0), accent)
        suffix = ""
        if row.kind == TrackKind.VIDEO and clip.visual_media is not None and clip.visual_media.water_reflection_enabled:
            suffix = " · 水幕反射"
        self._paint_clip_label(painter, rect, (clip.metadata.label or row.display_name) + suffix)

    def _paint_camera_clip(
        self, painter: QPainter, clip: Clip, rect: QRectF, row: TrackLaneRow, selected: bool
    ) -> None:
        accent = QColor(row.accent_color)
        bg = QColor(accent)
        bg.setAlpha(42 if not selected else 86)
        painter.setBrush(bg)
        painter.setPen(QPen(qcolor("accent") if selected else accent, 1.5 if selected else 1.0))
        painter.drawRoundedRect(rect, 4.0, 4.0)
        cy = rect.center().y()
        kf_xs = [rect.left() + 6.0, rect.right() - 6.0]
        for traj in clip.metadata.trajectories.values():
            for t_rel, _val in traj:
                kf_xs.append(self._vm.time_to_px(clip.start_time + float(t_rel)))
        painter.setBrush(qcolor("KEYFRAME_GOLD"))
        painter.setPen(QPen(qcolor("ink"), 1.0))
        for kx in kf_xs:
            if rect.left() - 2.0 <= kx <= rect.right() + 2.0:
                diamond = QPolygonF(
                    [
                        QPointF(kx, cy - 5.0),
                        QPointF(kx + 5.0, cy),
                        QPointF(kx, cy + 5.0),
                        QPointF(kx - 5.0, cy),
                    ]
                )
                painter.drawPolygon(diamond)
        self._paint_clip_label(painter, rect, clip.metadata.label or row.display_name)

    def _paint_sublanes(self, painter: QPainter, row: TrackLaneRow, y0: float, w: float) -> None:
        sub_y = y0 + row.base_height
        for sub in row.sublanes:
            painter.setPen(QPen(qcolor("lane_grid"), 1.0, Qt.PenStyle.DotLine))
            mid = sub_y + sub.height_px * 0.5
            painter.drawLine(QPointF(0.0, mid), QPointF(w, mid))
            for clip in row.track.clips:
                _, st, dur = self._vm.effective_clip_geometry(clip)
                x0 = self._vm.time_to_px(st)
                x1 = self._vm.time_to_px(st + dur)
                if x1 < 0.0 or x0 > w or dur <= 0.0:
                    continue
                curve = clip.effect.macro_envelopes.get(sub.label)
                if curve is not None:
                    path = QPainterPath()
                    samples = 32
                    for i in range(samples + 1):
                        u = i / samples
                        val = max(0.0, min(1.0, curve.evaluate(u)))
                        px = x0 + u * (x1 - x0)
                        py = sub_y + sub.height_px - 4.0 - val * (sub.height_px - 8.0)
                        if i == 0:
                            path.moveTo(px, py)
                        else:
                            path.lineTo(px, py)
                    painter.setPen(QPen(qcolor("accent"), 1.5))
                    painter.drawPath(path)
            sub_y += sub.height_px

    def _paint_clip_label(self, painter: QPainter, rect: QRectF, text: str) -> None:
        if rect.width() < 18.0:
            return
        font = QFont(self.font())
        font.setPixelSize(11)
        painter.setFont(font)
        painter.setPen(qcolor("ink"))
        elided = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, max(4, int(rect.width() - 10)))
        painter.drawText(
            rect.adjusted(5.0, 2.0, -5.0, -2.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            elided,
        )

    def _paint_snap_guide(self, painter: QPainter, h: float) -> None:
        drag = self._vm.drag_session
        if drag is None or drag.snap_guide_s is None:
            return
        x = self._vm.time_to_px(drag.snap_guide_s)
        painter.setPen(QPen(qcolor("SELECT_BLUE"), 1.5, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(x, 0.0), QPointF(x, h))

    def _paint_playhead(self, painter: QPainter, w: float, h: float) -> None:
        x = self._vm.time_to_px(self._vm.playhead_s)
        if -2.0 <= x <= w + 2.0:
            painter.setPen(QPen(qcolor("fl_playhead"), 1.6))
            painter.drawLine(QPointF(x, 0.0), QPointF(x, h))

    def _paint_marquee(self, painter: QPainter) -> None:
        if self._marquee_origin is None or self._marquee_current is None:
            return
        rect = QRectF(self._marquee_origin, self._marquee_current).normalized()
        painter.setBrush(qcolor("SELECT_BLUE", 44))
        painter.setPen(QPen(qcolor("SELECT_BLUE"), 1.2, Qt.PenStyle.DashLine))
        painter.drawRect(rect)


__all__ = ["TimelineCanvasWidget"]
