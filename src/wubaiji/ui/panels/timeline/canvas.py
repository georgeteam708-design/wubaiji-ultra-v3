"""High-speed viewport-clipped HiDPI QPainter Warm-Ivory timeline clip canvas.

Renders ALL 8 canonical TrackKinds (`dmx`, `audio`, `drone`, `firework`, `video`,
`laser_preview`, `camera`, `camera_switcher`) over Warm-Ivory paper tokens (`ui/theme/`)
with ZERO hardcoded `#RRGGBB` literals, ZERO QGraphicsView, and ZERO DMX timers.
"""

from __future__ import annotations

import json
from typing import Any, override

from msgspec.structs import replace
from PySide6.QtCore import QLineF, QMimeData, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QContextMenuEvent,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QMenu, QWidget

from wubaiji.domain.enums import HoldMode, TrackKind
from wubaiji.domain.timeline import Clip
from wubaiji.ui.theme.painting import paint_canvas_bed, paint_floating_pill, qcolor

from ._atmosphere_fx import paint_ambient_dot_lattice
from ._clip_paint import CompactClipPainter, clip_tooltip, paint_drag_origin, paint_drag_time, paint_waveform
from ._vm_types import DragSession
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
        self._compact = CompactClipPainter()
        self._pan_anchor: QPointF | None = None
        self._marquee_origin: QPointF | None = None
        self._marquee_current: QPointF | None = None
        self._atmosphere: TimelineAtmosphereController | None = None
        self._atmo_hit_zones: dict[str, AtmosphereCardHitZones] = {}
        self._hover_clip_id: str | None = None
        self._hover_u: float | None = None
        self._cursor_pos: QPointF | None = None
        self._drop_preview: tuple[str, float, float, str] | None = None
        self._phrase_preview: dict[str, tuple[Clip, ...]] = {}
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
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and self._vm.drag_session is not None:
            self._vm.cancel_drag()
            event.accept()
            return
        super().keyPressEvent(event)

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
            self.setToolTip("")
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
            current = hit[1].id if hit is not None else None
            if current != self._hover_clip_id or self._hover_u is not None:
                self._hover_clip_id, self._hover_u = current, None
                row = self._vm.row_at_y(pos.y()) if hit is not None else None
                if hit is not None and row is not None:
                    sample = self._compact.samples.get(hit[1]) if row.kind == TrackKind.DMX else None
                    self.setToolTip(clip_tooltip(hit[1], row, sample))
                else:
                    self.setToolTip("")
                self.update()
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
            self._paint_grid(painter, h)

        if self._atmosphere is not None and self._atmosphere.progress() > 0.02:
            paint_ambient_dot_lattice(
                painter,
                full_rect,
                phase=self._atmosphere.phase(),
                progress=self._atmosphere.progress(),
                cursor=self._cursor_pos,
            )

        selected_ids = set(self._vm.selected_clip_ids)
        drag = self._vm.drag_session
        live = drag if drag and drag.initial_clips != drag.preview_clips else None
        moved = self._drag_layout(rows, painter, scroll_y) if live else {}
        anchor_rect: QRectF | None = None
        for row in rows:
            y0 = float(row.y_top) - scroll_y
            if y0 + row.total_height < 0.0 or y0 > h:
                continue
            clips = moved.get(row.track.id)
            if clips is None:
                clips = (
                    self._atmosphere.visible_clips(row.track, t_vis_0, t_vis_1)
                    if self._atmosphere is not None
                    else self._ordered(row)
                )
            anchor = self._paint_row_clips(
                painter, row, clips, y0, w, t_vis_0, t_vis_1, selected_ids, row.track.id in moved
            )
            if anchor is not None:
                anchor_rect = anchor
            if self._phrase_preview:
                self._paint_phrase(painter, row, y0, w)
            if row.sublanes:
                self._paint_sublanes(painter, row, clips, y0, w)

        if not rows and w >= 220.0 and h >= 72.0:
            self._paint_empty_hint(painter, w, h)

        self._paint_drop_preview(painter, rows, scroll_y)
        self._paint_snap_guide(painter, h)
        self._paint_playhead(painter, w, h)
        self._paint_marquee(painter)
        if live and anchor_rect is not None:
            paint_drag_time(painter, anchor_rect, live, w, h, video_overlap=self._video_overlap(rows, live))
        painter.end()

    def set_phrase_preview(self, additions: dict[str, tuple[Clip, ...]]) -> None:
        self._phrase_preview = additions
        self.update()

    def _paint_phrase(self, painter: QPainter, row: TrackLaneRow, y0: float, width: float) -> None:
        painter.save()
        painter.setBrush(qcolor("accent", 34))
        painter.setPen(QPen(qcolor("accent"), 1.25, Qt.PenStyle.DashLine))
        for clip in self._phrase_preview.get(row.track.id, ()):
            x0, x1 = self._vm.time_to_px(clip.start_time), self._vm.time_to_px(clip.end_time)
            if x1 < 0 or x0 > width:
                continue
            rect = QRectF(x0, y0 + 4, max(1.0, x1 - x0), row.base_height - 8)
            painter.drawRoundedRect(rect, 3.0, 3.0)
            if rect.width() > 54:
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{clip.start_time:.2f}s")
        painter.restore()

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

    def _paint_grid(self, painter: QPainter, h: float) -> None:
        lines = self._vm.visible_grid()
        for positions, pen in (
            (lines.beats, QPen(qcolor("lane_grid"), 1.0)),
            (lines.bars, QPen(qcolor("lane_major"), 1.0)),
            (lines.sections, QPen(qcolor("rhine_amber"), 1.0, Qt.PenStyle.DashLine)),
        ):
            if positions:
                painter.setPen(pen)
                painter.drawLines([QLineF(x, 0.0, x, h) for x in positions])

    def _video_overlap(self, rows: tuple[TrackLaneRow, ...], drag: DragSession) -> bool:
        tracks = {row.track.id: row.track for row in rows if row.kind == TrackKind.VIDEO}
        for cid, (tid, start, duration) in drag.preview_clips.items():
            if (track := tracks.get(tid)) is not None:
                candidates = (
                    self._atmosphere.visible_clips(track, start, start + duration)
                    if self._atmosphere is not None
                    else track.clips
                )
                if drag.overlaps_video(cid, candidates):
                    return True
        return False

    @staticmethod
    def _ordered(row: TrackLaneRow) -> tuple[Clip, ...]:
        return tuple(sorted(row.track.clips, key=lambda c: c.start_time))

    def _drag_layout(
        self, rows: tuple[TrackLaneRow, ...], painter: QPainter, scroll_y: float
    ) -> dict[str, tuple[Clip, ...]]:
        """Reorder only affected rows. A move may begin above the scrolled viewport."""
        drag = self._vm.drag_session
        if drag is None:
            return {}
        sources: dict[str, dict[str, float]] = {}
        for cid, (tid, start, _) in drag.initial_clips.items():
            sources.setdefault(tid, {})[cid] = start
        target_ids = {tid for tid, _, _ in drag.preview_clips.values()}
        pending: dict[str, list[Clip]] = {tid: [] for tid in sources.keys() | target_ids}
        start, end = self._vm.viewport.visible_time_range()
        for row in rows:
            tid = row.track.id
            if tid not in pending:
                continue
            candidates = (
                self._atmosphere.drag_candidates(row.track, start, end, sources.get(tid, {}))
                if self._atmosphere is not None
                else self._ordered(row)
            )
            for clip in candidates:
                preview = drag.preview_clips.get(clip.id)
                if preview is None:
                    pending[tid].append(clip)
                    continue
                timing = replace(clip.timing, start_time=preview[1], duration=preview[2])
                pending[preview[0]].append(replace(clip, timing=timing, track_id=preview[0]))
                x = self._vm.time_to_px(clip.start_time)
                w = max(4.0, clip.duration * self._vm.viewport.px_per_sec)
                origin = QRectF(x, row.y_top - scroll_y + 3.0, w, row.base_height - 6.0)
                if origin.intersects(QRectF(self.rect())):
                    paint_drag_origin(painter, origin)
        return {tid: tuple(sorted(items, key=lambda c: (c.start_time, c.id))) for tid, items in pending.items()}

    def _paint_row_clips(
        self,
        painter: QPainter,
        row: TrackLaneRow,
        clips: tuple[Clip, ...],
        y0: float,
        w: float,
        t0: float,
        t1: float,
        selected_ids: set[str],
        projected: bool,
    ) -> QRectF | None:
        anchor = None
        drag = self._vm.drag_session
        deferred = []
        for idx, clip in enumerate(clips):
            _, start_s, dur_s = self._vm.effective_clip_geometry(clip)
            if start_s > t1:
                break
            end_s = start_s + dur_s
            if end_s < t0 and clip.timing.hold_mode == HoldMode.NONE:
                continue
            next_start = self._vm.effective_clip_geometry(clips[idx + 1])[1] if idx + 1 < len(clips) else None
            if end_s < t0 and next_start is not None and next_start <= t0:
                continue
            x0 = self._vm.time_to_px(start_s)
            x1 = self._vm.time_to_px(end_s)
            rect = QRectF(x0, y0 + 3.0, max(4.0, x1 - x0), float(row.base_height) - 6.0)
            if row.kind == TrackKind.DMX:
                self._paint_dmx_hold_and_precharge(painter, clip, rect, next_start, w)
            if x1 < 0:
                continue
            previous = clips[idx - 1] if idx else None
            if drag and clip.id in drag.preview_clips:
                if clip.id == drag.anchor_clip_id:
                    anchor = rect
                deferred.append((clip, rect, previous))
            else:
                self._paint_clip(painter, clip, rect, row, clip.id in selected_ids, projected, previous)
        for clip, rect, previous in deferred:
            self._paint_clip(painter, clip, rect, row, True, projected, previous)
        return anchor

    def _paint_clip(
        self,
        painter: QPainter,
        clip: Clip,
        rect: QRectF,
        row: TrackLaneRow,
        selected: bool,
        projected: bool,
        previous: Clip | None,
    ) -> None:
        dur_s = clip.duration

        def compact() -> None:
            peaks = self._audio_peaks(clip, row) if row.kind == TrackKind.AUDIO else ()
            self._compact.paint(
                painter,
                clip,
                rect,
                row,
                selected=selected,
                hovered=self._hover_clip_id == clip.id,
                duration=dur_s,
                peaks=peaks,
            )

        ctrl = self._atmosphere
        if row.kind != TrackKind.DMX or ctrl is None or ctrl.progress() <= 0.01:
            compact()
            return

        score = (
            ctrl.score_with_previous(clip, row.track, previous) if projected else ctrl.score_for_clip(clip, row.track)
        )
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
            painter, rect, score, state, ctrl.progress(), compact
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
                left = max(-1.0, rect.right())
                tail_rect = QRectF(left, rect.top() + 2.0, tail_end_x - left, rect.height() - 4.0)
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

    def _audio_peaks(self, clip: Clip, row: TrackLaneRow) -> tuple[float, ...]:
        drag = self._vm.drag_session
        source = drag.initial_clips[clip.id][0] if drag and clip.id in drag.initial_clips else row.track.id
        return self._vm.waveform_peaks(source)

    def _paint_sublanes(
        self, painter: QPainter, row: TrackLaneRow, clips: tuple[Clip, ...], y0: float, w: float
    ) -> None:
        sub_y = y0 + row.base_height
        for sub in row.sublanes:
            painter.setPen(QPen(qcolor("lane_grid"), 1.0, Qt.PenStyle.DotLine))
            mid = sub_y + sub.height_px * 0.5
            painter.drawLine(QPointF(0.0, mid), QPointF(w, mid))
            key = sub.sublane_id.removeprefix(f"{row.track.id}:").partition(":")[2]
            for clip in clips:
                _, st, dur = self._vm.effective_clip_geometry(clip)
                x0 = self._vm.time_to_px(st)
                x1 = self._vm.time_to_px(st + dur)
                if x1 < 0.0 or x0 > w or dur <= 0.0:
                    continue
                plot = QRectF(x0, sub_y + 4, x1 - x0, sub.height_px - 8)
                if sub.kind == "waveform":
                    paint_waveform(painter, plot, self._audio_peaks(clip, row), row.accent_color)
                elif sub.kind == "parameter_curve":
                    self._compact.paint_macro_lane(painter, clip, key, plot)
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
