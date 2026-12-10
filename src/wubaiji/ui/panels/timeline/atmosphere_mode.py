"""Controller and QSS-driven segmented switches for Timeline Atmosphere / Musical-Score Mode.

Pure PySide6 (ZERO PyQt6, ZERO inline `.setStyleSheet()`, ZERO hardcoded `#RRGGBB` literals,
ZERO global mutable singletons, ZERO private attribute reflection).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from PySide6.QtCore import QEasingCurve, QObject, Signal
from PySide6.QtWidgets import QApplication, QButtonGroup, QHBoxLayout, QToolButton, QWidget

from wubaiji.domain.enums import TrackKind
from wubaiji.domain.timeline import Clip, Track
from wubaiji.ui.theme.motion import animate_float, is_reduced_motion
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from .score_semantics import ClipScoreCache, resolve_clip_score

ATMOSPHERE_TRACK_HEIGHT: Final[int] = 128
_COMPACT_TRACK_KINDS: Final[frozenset[TrackKind]] = frozenset(
    {TrackKind.FOLDER, TrackKind.CAMERA, TrackKind.CAMERA_SWITCHER}
)
_REST_AMBIENT_PHASE: Final[float] = 0.35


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
        self._mode_switch: SegmentSwitchWidget | None = None
        self._unit_switch: SegmentSwitchWidget | None = None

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

    def score_for_clip(self, clip: Clip, track: Track | None = None) -> dict[str, Any]:
        """Resolve cached semantic choreography score for `clip` against current `ProjectDocument`."""
        project = getattr(self._vm, "document", None)
        prev_clip: Clip | None = None
        if track is not None and track.clips:
            ordered = sorted(track.clips, key=lambda c: float(c.start_time))
            for idx, item in enumerate(ordered):
                if item.id == clip.id and idx > 0:
                    prev_clip = ordered[idx - 1]
                    break
        return resolve_clip_score(
            clip,
            track=track,
            project=project,
            prev_clip=prev_clip,
            display_unit=self._unit,
            cache=self._score_cache,
        )

    def invalidate_cache(self, clip_id: str | None = None) -> None:
        self._score_cache.invalidate(clip_id)


__all__ = [
    "ATMOSPHERE_TRACK_HEIGHT",
    "SegmentSwitchWidget",
    "TimelineAtmosphereController",
]
