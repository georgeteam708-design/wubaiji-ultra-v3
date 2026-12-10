"""120Hz motion primitives, SecondOrderDynamics spring physics, and ControlReveal effect.

Design invariants:
- `SecondOrderDynamics(3.2, 0.88, 0.15)` and pure spring math require ZERO Qt imports.
- UI micro-motion (`should_freeze_ui_motion()`) is NEVER killed by `is_playback_busy()`;
  it only respects explicit reduced-motion preference or OS accessibility setting.
- `_ControlReveal` / `ControlRevealEffect` implements exact `160 + order * 25` ms delay
  and `90ms` cubic ease-out arrival (`10.0px` vertical slide).
- Strictly PySide6 + shiboken6 (ZERO PyQt6, ZERO sip, ZERO dead WGSL overlays).
"""

from __future__ import annotations

import ctypes
import logging
import math
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from wubaiji.plugins.engines.spatial_motion import SecondOrderDynamics as _CoreSecondOrderDynamics

from .tokens import FLIP_TRANSITION_SPEC, RHINE_ENTRY_MS

if TYPE_CHECKING:
    from PySide6.QtCore import QEasingCurve, QObject, QVariantAnimation

_LOG = logging.getLogger(__name__)

# Canonical duration tokens (ms)
DURATION_MICRO_MS: Final[int] = 140
DURATION_PRESS_MS: Final[int] = 85
DURATION_RELEASE_MS: Final[int] = 190
DURATION_FOCUS_MS: Final[int] = 180
DURATION_POPUP_MS: Final[int] = 135
DURATION_DIALOG_MS: Final[int] = 180
DURATION_SNAP_MS: Final[int] = 210
DURATION_PAGE_MS: Final[int] = 185
DURATION_DRAWER_MS: Final[int] = 240
DURATION_PULSE_MS: Final[int] = 240
DURATION_ENTRY_MS: Final[int] = RHINE_ENTRY_MS

CLOCK_INTERVAL_MS: Final[int] = 8  # ~120Hz target cadence when active; 0% idle wakeups


@dataclass
class _MotionRuntimeState:
    reduced_motion_override: bool | None = None
    active_playback_sources: dict[str, bool] = field(default_factory=dict)
    shared_clock: SharedMotionClock | None = None


_STATE = _MotionRuntimeState()


def set_reduced_motion(enabled: bool | None) -> None:
    """Override reduced-motion detection (`None` restores env/OS auto detection)."""
    _STATE.reduced_motion_override = None if enabled is None else bool(enabled)


def _windows_animations_disabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        flag = ctypes.c_int(1)
        ok = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(flag), 0)
        return bool(ok and flag.value == 0)
    except (AttributeError, OSError, ValueError):
        return False


def is_reduced_motion() -> bool:
    """Return True when UI animations should reduce/snap for accessibility."""
    if _STATE.reduced_motion_override is not None:
        return _STATE.reduced_motion_override
    for env_key in ("WUBAIJI_REDUCED_MOTION", "QASCADE_REDUCED_MOTION"):
        env = os.environ.get(env_key, "").strip().lower()
        if env in ("1", "true", "yes", "on"):
            return True
        if env in ("0", "false", "no", "off"):
            return False
    return _windows_animations_disabled()


def set_playback_busy(source: str, busy: bool) -> None:
    """Record active playback state (for heavy CPU batch throttling ONLY)."""
    key = str(source or "ui")
    if busy:
        _STATE.active_playback_sources[key] = True
    else:
        _STATE.active_playback_sources.pop(key, None)


def is_playback_busy() -> bool:
    """Return True while an active playback source is running (never freezes UI motion)."""
    return any(_STATE.active_playback_sources.values())


def should_freeze_ui_motion() -> bool:
    """Lightweight 120Hz UI motion stays fluid during playback; ONLY honors reduced-motion."""
    return is_reduced_motion()


def bias_snap_step(
    current: float,
    target: float,
    dt_s: float,
    rate: float = 16.0,
    snap_eps: float = 0.004,
) -> tuple[float, bool]:
    """Advance one exponential bias-snap step toward `target` -> `(next_value, settled)`."""
    diff = float(target) - float(current)
    if abs(diff) <= snap_eps:
        return float(target), True
    alpha = 1.0 - math.exp(-max(0.0005, float(dt_s)) * max(0.1, float(rate)))
    nxt = float(current) + diff * alpha
    if abs(float(target) - nxt) <= snap_eps:
        return float(target), True
    return nxt, False


def critically_damped_spring_step(
    x: float,
    v: float,
    target: float,
    dt_s: float,
    *,
    omega: float = 18.0,
    settle_eps: float = 0.004,
) -> tuple[float, float, bool]:
    """Analytical critically damped spring (zeta=1.0) -> `(next_x, next_v, settled)`."""
    dt = max(0.0005, min(0.05, float(dt_s)))
    w = max(1.0, float(omega))
    offset = float(x) - float(target)
    if abs(offset) <= settle_eps and abs(float(v)) <= settle_eps * w:
        return float(target), 0.0, True
    decay = math.exp(-w * dt)
    c1 = offset
    c2 = float(v) + w * offset
    nxt_offset = (c1 + c2 * dt) * decay
    nxt_v = (c2 - w * (c1 + c2 * dt)) * decay
    nxt_x = float(target) + nxt_offset
    if abs(nxt_offset) <= settle_eps and abs(nxt_v) <= settle_eps * w:
        return float(target), 0.0, True
    return nxt_x, nxt_v, False


class ScalarSpringDynamics:
    """Scalar adapter over canonical `wubaiji.plugins.engines.spatial_motion.SecondOrderDynamics`.

    Default `(3.2, 0.88, 0.15)` matches the 380ms FLIP Liquid Glass hero spring spec while
    sharing a single spring-damper implementation across UI and spatial choreography.
    """

    def __init__(
        self,
        f: float = FLIP_TRANSITION_SPEC.spring_f,
        zeta: float = FLIP_TRANSITION_SPEC.spring_z,
        r: float = FLIP_TRANSITION_SPEC.spring_r,
        *,
        initial: float = 0.0,
    ) -> None:
        self._f = max(0.25, float(f))
        self._zeta = max(0.05, float(zeta))
        self._r = float(r)
        self._core = _CoreSecondOrderDynamics(
            (float(initial),),
            f=self._f,
            zeta=self._zeta,
            r=self._r,
        )

    @property
    def params(self) -> tuple[float, float, float]:
        return (self._f, self._zeta, self._r)

    @property
    def y(self) -> float:
        return float(self._core.position[0])

    @property
    def yd(self) -> float:
        return float(self._core.velocity[0])

    def reset(self, value: float) -> None:
        self._core.reset((float(value),))

    def step(
        self,
        target: float,
        dt_s: float,
        *,
        settle_eps: float = 0.004,
    ) -> tuple[float, float, bool]:
        """Advance one pole-stable semi-implicit Euler step -> `(y, yd, settled)`."""
        dt = max(0.0005, min(0.05, float(dt_s)))
        x = float(target)
        pos = self._core.update(dt, (x,))
        y = float(pos[0])
        yd = float(self._core.velocity[0])
        vel_limit = settle_eps * max(2.0, 2.0 * math.pi * self._f)
        if abs(x - y) <= settle_eps and abs(yd) <= vel_limit:
            self._core.reset((x,))
            return x, 0.0, True
        return y, yd, False


# Backward-compatible export alias (ZERO duplicate `class SecondOrderDynamics` definition)
SecondOrderDynamics = ScalarSpringDynamics


def second_order_step(
    state: SecondOrderDynamics,
    target: float,
    dt_s: float,
    *,
    settle_eps: float = 0.004,
) -> tuple[float, float, bool]:
    """Functional wrapper stepping a `SecondOrderDynamics` instance."""
    return state.step(target, dt_s, settle_eps=settle_eps)


def compute_control_reveal_progress(
    elapsed_ms: float,
    order: int,
    *,
    base_delay_ms: int = FLIP_TRANSITION_SPEC.arrive_fade_start_ms,
    stagger_ms: int = FLIP_TRANSITION_SPEC.control_reveal_stagger_ms,
    duration_ms: int = FLIP_TRANSITION_SPEC.arrive_fade_duration_ms,
) -> float:
    """Pure cubic ease-out progress for staggered `_ControlReveal` (`160 + order*25` / `90ms`)."""
    start = base_delay_ms + max(0, int(order)) * stagger_ms
    dur = max(1, int(duration_ms))
    fraction = max(0.0, min(1.0, (float(elapsed_ms) - float(start)) / float(dur)))
    return 1.0 - (1.0 - fraction) ** 3


# =============================================================================
# Qt-Side 120Hz SharedMotionClock, ControlRevealEffect & Scalar Animator
# =============================================================================


class SharedMotionClock:
    """Single 120Hz real-dt animation clock backed by PySide6 `QTimer` with 0% idle wakeups."""

    def __init__(self, parent: QObject | None = None) -> None:
        from PySide6.QtCore import QElapsedTimer, Qt, QTimer

        self._subscribers: dict[int, Callable[[float], None]] = {}
        self._next_token = 1
        self._last_dt_s = CLOCK_INTERVAL_MS / 1000.0
        self._previous_dt_s = 0.0
        self._elapsed = QElapsedTimer()
        self._timer = QTimer(parent)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(CLOCK_INTERVAL_MS)
        self._timer.timeout.connect(self._tick)

    def register(self, callback: Callable[[float], None]) -> int:
        token = self._next_token
        self._next_token += 1
        self._subscribers[token] = callback
        if not self._timer.isActive():
            self._previous_dt_s = 0.0
            self._last_dt_s = CLOCK_INTERVAL_MS / 1000.0
            self._elapsed.start()
            self._timer.start()
        return token

    def unregister(self, token: int) -> None:
        self._subscribers.pop(token, None)
        if not self._subscribers:
            self._stop_idle()

    def clear(self) -> None:
        self._subscribers.clear()
        self._stop_idle()

    def is_active(self) -> bool:
        return self._timer.isActive()

    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def over_frame_budget(self, budget_s: float) -> bool:
        """Return True if the active clock just observed two consecutive over-budget frames."""
        if not self._timer.isActive():
            return False
        limit = max(0.005, float(budget_s))
        return self._last_dt_s >= limit and self._previous_dt_s >= limit

    def _stop_idle(self) -> None:
        import shiboken6

        if shiboken6.isValid(self._timer) and self._timer.isActive():
            self._timer.stop()

    def _tick(self) -> None:
        if not self._subscribers:
            self._stop_idle()
            return
        raw_ms = self._elapsed.restart()
        dt_s = max(0.001, min(0.05, raw_ms / 1000.0)) if raw_ms > 0 else CLOCK_INTERVAL_MS / 1000.0
        self._previous_dt_s = self._last_dt_s
        self._last_dt_s = dt_s
        for token, cb in tuple(self._subscribers.items()):
            if token not in self._subscribers:
                continue
            try:
                cb(dt_s)
            except (RuntimeError, ValueError, TypeError, AttributeError):
                _LOG.warning("SharedMotionClock subscriber %d failed; removing", token, exc_info=True)
                self._subscribers.pop(token, None)
        if not self._subscribers:
            self._stop_idle()


def shared_motion_clock() -> SharedMotionClock:
    """Return the lazily initialized process-wide 120Hz `SharedMotionClock`."""
    if _STATE.shared_clock is None:
        from PySide6.QtCore import QCoreApplication

        _STATE.shared_clock = SharedMotionClock(QCoreApplication.instance())
    return _STATE.shared_clock


def reset_shared_motion_clock() -> None:
    """Stop and clear the shared motion clock (primarily for clean teardown and tests)."""
    if _STATE.shared_clock is not None:
        _STATE.shared_clock.clear()
        _STATE.shared_clock = None


def create_control_reveal_effect(widget: Any, order: int) -> Any:
    """Build a PySide6 `QGraphicsEffect` implementing `_ControlReveal` (`160 + order*25` / `90ms`)."""
    from PySide6.QtCore import QRect, QRectF
    from PySide6.QtWidgets import QGraphicsEffect

    y_offset = FLIP_TRANSITION_SPEC.control_reveal_y_offset_px

    class _ControlReveal(QGraphicsEffect):
        def __init__(self, target_widget: Any, idx: int) -> None:
            super().__init__(target_widget)
            self.widget = target_widget
            self.order = max(0, int(idx))
            self.start = FLIP_TRANSITION_SPEC.arrive_fade_start_ms + self.order * (
                FLIP_TRANSITION_SPEC.control_reveal_stagger_ms
            )
            self.duration = FLIP_TRANSITION_SPEC.arrive_fade_duration_ms
            self.progress = 0.0

        def boundingRectFor(self, source: QRectF | QRect) -> QRectF:  # noqa: N802
            return QRectF(source).adjusted(0.0, 0.0, 0.0, y_offset)

        def draw(self, painter: Any) -> None:
            if self.progress <= 0.0:
                return
            painter.save()
            painter.setOpacity(painter.opacity() * self.progress)
            painter.translate(0.0, y_offset * (1.0 - self.progress))
            self.drawSource(painter)
            painter.restore()

        def advance(self, elapsed_ms: float) -> None:
            progress = compute_control_reveal_progress(
                elapsed_ms,
                self.order,
                base_delay_ms=FLIP_TRANSITION_SPEC.arrive_fade_start_ms,
                stagger_ms=FLIP_TRANSITION_SPEC.control_reveal_stagger_ms,
                duration_ms=self.duration,
            )
            if progress != self.progress:
                self.progress = progress
                self.update()

    return _ControlReveal(widget, order)


def _anim_registry(owner: QObject) -> dict[str, QVariantAnimation]:
    existing = owner.property("_wubaiji_motion_anims")
    if isinstance(existing, dict):
        return existing
    created: dict[str, QVariantAnimation] = {}
    owner.setProperty("_wubaiji_motion_anims", created)
    return created


def stop_animation(owner: QObject | None, key: str) -> None:
    """Stop and clean up a tracked `QVariantAnimation` on `owner` safely."""
    import shiboken6

    if owner is None or not shiboken6.isValid(owner):
        return
    anims = owner.property("_wubaiji_motion_anims")
    if not isinstance(anims, dict):
        return
    anim = anims.pop(key, None)
    if anim is not None and shiboken6.isValid(anim):
        anim.stop()
        anim.deleteLater()


def is_animating(owner: QObject | None, key: str) -> bool:
    """Return True if `owner` has a running scalar animation registered under `key`."""
    import shiboken6
    from PySide6.QtCore import QAbstractAnimation

    if owner is None or not shiboken6.isValid(owner):
        return False
    anims = owner.property("_wubaiji_motion_anims")
    if not isinstance(anims, dict):
        return False
    anim = anims.get(key)
    return anim is not None and shiboken6.isValid(anim) and anim.state() == QAbstractAnimation.State.Running


def animate_float(
    owner: Any,
    key: str,
    target: tuple[float, float],
    on_value: Callable[[float], None],
    *,
    duration: int = DURATION_MICRO_MS,
    easing: QEasingCurve.Type | None = None,
    on_finished: Callable[[], None] | None = None,
    force_instant: bool = False,
) -> QVariantAnimation | None:
    """Animate a float property using PySide6 `QVariantAnimation` (never killed by playback)."""
    import shiboken6
    from PySide6.QtCore import QEasingCurve, QVariantAnimation
    from PySide6.QtWidgets import QWidget

    if owner is None or not shiboken6.isValid(owner):
        return None
    start, end = float(target[0]), float(target[1])
    stop_animation(owner, key)

    hidden = isinstance(owner, QWidget) and not owner.isVisible()
    if force_instant or should_freeze_ui_motion() or duration <= 0 or abs(end - start) < 1e-4 or hidden:
        on_value(end)
        if on_finished is not None:
            on_finished()
        return None

    anim = QVariantAnimation(owner)
    anim.setDuration(int(duration))
    anim.setStartValue(start)
    anim.setEndValue(end)
    anim.setEasingCurve(QEasingCurve(easing if easing is not None else QEasingCurve.Type.OutCubic))
    anims = _anim_registry(owner)
    anims[key] = anim

    def _on_val(val: Any) -> None:
        if shiboken6.isValid(owner) and anims.get(key) is anim:
            on_value(float(val))

    def _on_done() -> None:
        if shiboken6.isValid(owner) and anims.get(key) is anim:
            anims.pop(key, None)
            if on_finished is not None:
                on_finished()
        if shiboken6.isValid(anim):
            anim.deleteLater()

    anim.valueChanged.connect(_on_val)
    anim.finished.connect(_on_done)
    on_value(start)
    anim.start()
    return anim


__all__ = [
    "CLOCK_INTERVAL_MS",
    "DURATION_DIALOG_MS",
    "DURATION_DRAWER_MS",
    "DURATION_ENTRY_MS",
    "DURATION_FOCUS_MS",
    "DURATION_MICRO_MS",
    "DURATION_PAGE_MS",
    "DURATION_POPUP_MS",
    "DURATION_PRESS_MS",
    "DURATION_PULSE_MS",
    "DURATION_RELEASE_MS",
    "DURATION_SNAP_MS",
    "ScalarSpringDynamics",
    "SecondOrderDynamics",
    "SharedMotionClock",
    "animate_float",
    "bias_snap_step",
    "compute_control_reveal_progress",
    "create_control_reveal_effect",
    "critically_damped_spring_step",
    "is_animating",
    "is_playback_busy",
    "is_reduced_motion",
    "reset_shared_motion_clock",
    "second_order_step",
    "set_playback_busy",
    "set_reduced_motion",
    "shared_motion_clock",
    "should_freeze_ui_motion",
    "stop_animation",
]
