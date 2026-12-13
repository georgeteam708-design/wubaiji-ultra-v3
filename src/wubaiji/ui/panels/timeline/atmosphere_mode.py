"""Controller and QSS-driven segmented switches for Timeline Atmosphere / Musical-Score Mode.

Pure PySide6 (ZERO PyQt6, ZERO inline `.setStyleSheet()`, ZERO hardcoded `#RRGGBB` literals,
ZERO global mutable singletons, ZERO private attribute reflection).
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from math import inf
from typing import Any, Final

from PySide6.QtCore import QEasingCurve, QObject, Signal
from PySide6.QtWidgets import QApplication, QButtonGroup, QHBoxLayout, QToolButton, QWidget

from wubaiji.domain.enums import HoldMode, TrackKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, Track
from wubaiji.ui.theme.motion import animate_float, is_reduced_motion
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from .score_semantics import ClipScoreCache, resolve_clip_score

ATMOSPHERE_TRACK_HEIGHT: Final[int] = 128
_COMPACT_TRACK_KINDS: Final[frozenset[TrackKind]] = frozenset(
    {TrackKind.FOLDER, TrackKind.CAMERA, TrackKind.CAMERA_SWITCHER}
)
_REST_AMBIENT_PHASE: Final[float] = 0.35
_MAX_TRACK_ORDERS: Final[int] = 128


class ClipOrder:
    """One stable timeline order for an immutable track snapshot."""

    def __init__(self, clips: tuple[Clip, ...], *, score: bool = True) -> None:
        self.source = clips
        self.ordered = tuple(sorted(clips, key=lambda clip: clip.start_time))
        # Imported Minimal tracks can stack later document entries on top of earlier ones.
        self._stack: dict[int, int] = {}
        if not score and any(a is not b for a, b in zip(clips, self.ordered, strict=True)):
            self._stack = {id(clip): index for index, clip in enumerate(clips)}
        self.starts = tuple(clip.start_time for clip in self.ordered)
        self.prefix_ends: list[float] = []
        self.previous: dict[str, Clip] = {}
        reach = -inf
        for i, current in enumerate(self.ordered):
            if score and i:
                self.previous.setdefault(current.id, self.ordered[i - 1])
            reach = max(reach, current.end_time)
            if score and current.timing.hold_mode != HoldMode.NONE:
                reach = max(reach, self.starts[i + 1] if i + 1 < len(self.starts) else inf)
            self.prefix_ends.append(reach)

    def visible(self, start: float, end: float) -> tuple[Clip, ...]:
        """Binary-search a closed interval, retaining clips overlapping from the left."""
        left = bisect_left(self.prefix_ends, start)
        right = bisect_right(self.starts, end, lo=left)
        candidates = self.ordered[left:right]
        if self._stack:
            return tuple(sorted(candidates, key=lambda clip: self._stack[id(clip)]))
        return candidates


def _is_instant_motion() -> bool:
    app = QApplication.instance()
    return is_reduced_motion() or (isinstance(app, QApplication) and app.platformName().lower() == "offscreen")


class SegmentSwitchWidget(QWidget):
    """Two-segment Warm-Ivory capsule toggle (`编程 | 氛围`, `% | DMX`) styled via QSS `score_segment`."""

    mode_changed = Signal(str)

    def __init__(
        self,
        basic_label: str,
        advanced_label: str,
        *,
        default_mode: str = "basic",
        object_name: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if object_name:
            self.setObjectName(object_name)
        self._mode: str = "advanced" if str(default_mode) == "advanced" else "basic"

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        self._basic_btn = self._make_segment(basic_label, "first", f"{object_name}_basic" if object_name else "")
        self._adv_btn = self._make_segment(advanced_label, "last", f"{object_name}_advanced" if object_name else "")
        self._group.addButton(self._basic_btn, 0)
        self._group.addButton(self._adv_btn, 1)
        layout.addWidget(self._basic_btn)
        layout.addWidget(self._adv_btn)

        self._basic_btn.clicked.connect(lambda: self._on_segment_clicked("basic"))
        self._adv_btn.clicked.connect(lambda: self._on_segment_clicked("advanced"))
        self._apply_visual_state()

    def _make_segment(self, text: str, segment_pos: str, obj_name: str) -> QToolButton:
        btn = QToolButton(self)
        if obj_name:
            btn.setObjectName(obj_name)
        btn.setText(text)
        btn.setCheckable(True)
        btn.setFixedHeight(24)
        btn.setProperty("segment", segment_pos)
        set_widget_semantic_props(btn, role="score_segment", active=False, repolish=False)
        return btn

    def mode(self) -> str:
        return self._mode

    def basic_button(self) -> QToolButton:
        return self._basic_btn

    def advanced_button(self) -> QToolButton:
        return self._adv_btn

    def set_mode(self, mode: str, *, emit: bool = False) -> None:
        norm = "advanced" if str(mode) in ("advanced", "atmosphere", "dmx") else "basic"
        changed = norm != self._mode
        self._mode = norm
        self._apply_visual_state()
        if emit and changed:
            self.mode_changed.emit(self._mode)

    def _on_segment_clicked(self, target: str) -> None:
        self.set_mode(target, emit=True)

    def _apply_visual_state(self) -> None:
        is_adv = self._mode == "advanced"
        self._basic_btn.blockSignals(True)
        self._adv_btn.blockSignals(True)
        self._basic_btn.setChecked(not is_adv)
        self._adv_btn.setChecked(is_adv)
        self._basic_btn.blockSignals(False)
        self._adv_btn.blockSignals(False)
        set_widget_semantic_props(self._basic_btn, active=not is_adv)
        set_widget_semantic_props(self._adv_btn, active=is_adv)


class TimelineAtmosphereController(QObject):
    """Manages Programming/Atmosphere morph (`0.0 -> 1.0`), track heights, units & score cache."""

    mode_changed = Signal(str)
    unit_changed = Signal(str)
    progress_changed = Signal(float)

    def __init__(self, vm: Any, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self._mode: str = "programming"
        self._progress: float = 0.0
        self._unit: str = "percent"
        self._phase: float = _REST_AMBIENT_PHASE
        self._clip_channels: dict[str, str] = {}
        self._score_cache = ClipScoreCache()
        self._orders: OrderedDict[str, ClipOrder] = OrderedDict()
        self._document_id = id(getattr(vm, "document", None))
        self._mode_switch: SegmentSwitchWidget | None = None
        self._unit_switch: SegmentSwitchWidget | None = None

        # A document can close while the timeline is hidden and never repaints.
        if hasattr(vm, "subscribe"):
            unsubscribe = vm.subscribe(self._sync_document)
            if callable(unsubscribe):
                self.destroyed.connect(unsubscribe)
        if hasattr(self._vm, "set_track_height_resolver"):
            self._vm.set_track_height_resolver(self.resolve_track_height)

    def mode(self) -> str:
        return self._mode

    def is_atmosphere(self) -> bool:
        return self._mode == "atmosphere"

    def progress(self) -> float:
        return self._progress

    def display_unit(self) -> str:
        return self._unit

    def phase(self) -> float:
        return self._phase

    def advance_phase(self, delta: float = 0.05) -> float:
        self._phase = (self._phase + float(delta)) % 628.3185
        return self._phase

    def attach_switches(self, mode_switch: SegmentSwitchWidget, unit_switch: SegmentSwitchWidget) -> None:
        """Bind toolbar `编程 | 氛围` and `% | DMX` switches to this controller."""
        self._mode_switch = mode_switch
        self._unit_switch = unit_switch
        mode_switch.set_mode("advanced" if self.is_atmosphere() else "basic", emit=False)
        unit_switch.set_mode("advanced" if self._unit == "dmx" else "basic", emit=False)
        unit_switch.setVisible(self.is_atmosphere())
        mode_switch.mode_changed.connect(
            lambda m: self.set_mode("atmosphere" if m == "advanced" else "programming", animate=True)
        )
        unit_switch.mode_changed.connect(lambda m: self.set_unit("dmx" if m == "advanced" else "percent"))

    def set_atmosphere_mode(self, enabled: bool, *, animate: bool = False) -> None:
        """Toggle Atmosphere / Musical-Score Mode cleanly by boolean."""
        self.set_mode("atmosphere" if enabled else "programming", animate=animate)

    def set_mode(self, mode: str, *, animate: bool = True) -> None:
        """Switch between `'programming'` and `'atmosphere'` with optional 280ms OutCubic morph."""
        target_mode = "atmosphere" if str(mode).strip().lower() in ("atmosphere", "advanced", "true") else "programming"
        target_p = 1.0 if target_mode == "atmosphere" else 0.0
        changed = target_mode != self._mode
        self._mode = target_mode

        if self._mode_switch is not None:
            want_sw = "advanced" if target_mode == "atmosphere" else "basic"
            if self._mode_switch.mode() != want_sw:
                self._mode_switch.set_mode(want_sw, emit=False)
        if self._unit_switch is not None:
            self._unit_switch.setVisible(target_mode == "atmosphere")

        start_p = self._progress
        instant = (not animate) or _is_instant_motion()

        def _step(val: float) -> None:
            self._progress = max(0.0, min(1.0, start_p + (target_p - start_p) * val))
            if hasattr(self._vm, "notify_layout_changed"):
                self._vm.notify_layout_changed()
            self.progress_changed.emit(self._progress)

        animate_float(
            self,
            "atmo_morph",
            (0.0, 1.0),
            _step,
            duration=280 if not instant else 0,
            easing=QEasingCurve.Type.OutCubic,
            force_instant=instant,
        )
        if changed:
            self.mode_changed.emit(target_mode)

    def set_unit(self, unit: str) -> None:
        """Switch numeric readout unit between `'percent'` (`0-100%`) and `'dmx'` (`0-255`)."""
        norm = "dmx" if str(unit).strip().lower() in ("dmx", "advanced") else "percent"
        if norm == self._unit:
            return
        self._unit = norm
        if self._unit_switch is not None:
            want = "advanced" if norm == "dmx" else "basic"
            if self._unit_switch.mode() != want:
                self._unit_switch.set_mode(want, emit=False)
        if hasattr(self._vm, "notify_layout_changed"):
            self._vm.notify_layout_changed()
        self.unit_changed.emit(norm)

    def selected_channel_for(self, clip_id: str, series: Sequence[Mapping[str, Any]]) -> str:
        """Return currently selected channel key (`'__all__'` or specific series key) for `clip_id`."""
        cur = self._clip_channels.get(str(clip_id), "")
        valid = {str(s["key"]) for s in series}
        if cur == "__all__" and len(series) > 1:
            return "__all__"
        if cur in valid:
            return cur
        return str(series[0]["key"]) if series else ""

    def set_clip_channel(self, clip_id: str, channel_key: str) -> None:
        """Select active channel curve (or `'__all__'` overlay) for a specific score card."""
        self._clip_channels[str(clip_id)] = str(channel_key)
        if hasattr(self._vm, "notify_layout_changed"):
            self._vm.notify_layout_changed()

    def resolve_track_height(self, track: Track, base_height: int) -> int:
        """Interpolate track row height from compact `base_height` to `ATMOSPHERE_TRACK_HEIGHT`."""
        if track.kind in _COMPACT_TRACK_KINDS:
            return base_height
        if self._progress <= 1e-4:
            return base_height
        target = max(base_height, ATMOSPHERE_TRACK_HEIGHT)
        return round(base_height + (target - base_height) * self._progress)

    def _sync_document(self) -> ProjectDocument | None:
        project = getattr(self._vm, "document", None)
        if self._document_id != id(project):
            self._document_id = id(project)
            self.invalidate_cache()
        return project

    def _clip_order(self, track: Track) -> ClipOrder:
        order = self._orders.get(track.id)
        if order is None or order.source is not track.clips:
            if order is not None:
                # Preview revisions may keep the project and predecessor IDs
                # unchanged while replacing the previous channel's end value.
                self._score_cache.invalidate()
            order = ClipOrder(track.clips)
            self._orders[track.id] = order
        self._orders.move_to_end(track.id)
        if len(self._orders) > _MAX_TRACK_ORDERS:
            self._orders.popitem(last=False)
        return order

    def ordered_clips(self, track: Track) -> tuple[Clip, ...]:
        """Return the same stable order used by the score's previous-channel context."""
        self._sync_document()
        return self._clip_order(track).ordered

    def visible_clips(self, track: Track, start: float, end: float) -> tuple[Clip, ...]:
        """Return contiguous paint candidates touching the closed time window.

        Keep intervening clips under long overlaps so a hold still sees its
        immediate successor. A successor beyond the right edge can be omitted.
        """
        self._sync_document()
        if end < start:
            return ()
        return self._clip_order(track).visible(start, end)

    def drag_candidates(self, track: Track, start: float, end: float, moving: Mapping[str, float]) -> tuple[Clip, ...]:
        """Include the preceding hold and moved sources even when they begin offscreen."""
        self._sync_document()
        order = self._clip_order(track)
        left = bisect_left(order.prefix_ends, start)
        right = bisect_right(order.starts, end, lo=left)
        # Removing the first visible clip can extend an earlier hold through the window.
        while left > 0:
            left -= 1
            if order.ordered[left].id not in moving:
                break
        candidates = list(order.ordered[left:right])
        for seconds in set(moving.values()):
            first = bisect_left(order.starts, seconds)
            if left <= first < right:
                continue
            for index in range(first, bisect_right(order.starts, seconds, lo=first)):
                clip = order.ordered[index]
                if clip.id in moving and not left <= index < right:
                    candidates.append(clip)
        return tuple(candidates)

    def score_for_clip(self, clip: Clip, track: Track | None = None) -> dict[str, Any]:
        """Resolve cached semantic choreography score for `clip` against current `ProjectDocument`."""
        self._sync_document()
        prev_clip = self._clip_order(track).previous.get(clip.id) if track is not None else None
        return self.score_with_previous(clip, track, prev_clip)

    def score_with_previous(self, clip: Clip, track: Track | None, prev_clip: Clip | None) -> dict[str, Any]:
        """Support a projected order during dragging without modifying the document."""
        return resolve_clip_score(
            clip,
            track=track,
            project=self._sync_document(),
            prev_clip=prev_clip,
            display_unit=self._unit,
            cache=self._score_cache,
        )

    def invalidate_cache(self, clip_id: str | None = None) -> None:
        if clip_id is None:
            self._orders.clear()
        self._score_cache.invalidate(clip_id)


__all__ = [
    "ATMOSPHERE_TRACK_HEIGHT",
    "ClipOrder",
    "SegmentSwitchWidget",
    "TimelineAtmosphereController",
]
