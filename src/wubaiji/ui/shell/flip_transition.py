"""380ms interruptible FLIP Liquid Glass transition between Classic and Minimal modes.

Design invariants (matching `golden_baselines/feature_ui_parity_manifest.json`):
- Full duration `380ms`; reduced-motion / over-budget fallback `_REDUCED_MS = 160ms`;
  frame budget threshold `_BUSY_FRAME_MS = 25.0ms`.
- Hero spring physics: `SecondOrderDynamics(3.2, 0.88, 0.15)` per geometry coordinate.
- Heroes: `("scene3d_view", "topview", "dispatch", "timeline", "programmer")`.
- Caustic radial wash `110.0ms`, target reticle `[40, 220]ms`, leave fade `110ms`,
  arrive stagger `160 + idx*25` / `90ms`, `_ControlReveal` effects on newly revealed chrome.
- **0 DX12 black-frame guarantee**: Paints inside a separate transparent frameless Tool
  window overlay positioned above `MainWindow` so Qt NEVER replaces or tears down the live
  DX12 HWND swapchain, while suspending resize churn on `Dx12ViewportWidget` cleanly.
- Strictly PySide6 + shiboken6 (ZERO PyQt6, ZERO sip, ZERO dead WGSL overlay).
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from math import hypot, pi, sin
from time import monotonic
from typing import Any, Final

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from wubaiji.ui.theme.motion import (
    SecondOrderDynamics,
    create_control_reveal_effect,
    is_reduced_motion,
    shared_motion_clock,
)
from wubaiji.ui.theme.tokens import EDITOR_IVORY, FLIP_TRANSITION_SPEC, GLASS_TOKENS

FULL_TRANSITION_MS: Final[int] = FLIP_TRANSITION_SPEC.full_transition_ms  # 380
_REDUCED_MS: Final[int] = FLIP_TRANSITION_SPEC.reduced_motion_ms  # 160
_BUSY_FRAME_MS: Final[float] = FLIP_TRANSITION_SPEC.busy_frame_budget_ms  # 25.0
_HEROES: Final[tuple[str, ...]] = FLIP_TRANSITION_SPEC.heroes


def _glass_color(token: str, alpha: int) -> QColor:
    color = QColor(GLASS_TOKENS[token])
    color.setAlpha(max(0, min(255, int(alpha))))
    return color


@dataclass
class _HeroState:
    """Single FLIP hero pane spring state."""

    image: QPixmap
    motion: tuple[SecondOrderDynamics, SecondOrderDynamics, SecondOrderDynamics, SecondOrderDynamics]
    target: QRectF
    leaves: bool = False
    arrives: bool = False
    delay: int = 0

    @property
    def rect(self) -> QRectF:
        return QRectF(self.motion[0].y, self.motion[1].y, self.motion[2].y, self.motion[3].y)

    def step(self, dt_s: float) -> None:
        coords = (self.target.x(), self.target.y(), self.target.width(), self.target.height())
        for spring, target_val in zip(self.motion, coords, strict=True):
            spring.step(target_val, dt_s)


def _new_hero(
    image: QPixmap,
    start: QRectF,
    target: QRectF,
    *,
    leaves: bool = False,
    arrives: bool = False,
) -> _HeroState:
    sx, sy, sw, sh = start.x(), start.y(), start.width(), start.height()
    f = FLIP_TRANSITION_SPEC.spring_f
    z = FLIP_TRANSITION_SPEC.spring_z
    r = FLIP_TRANSITION_SPEC.spring_r
    motion = (
        SecondOrderDynamics(f, z, r, initial=sx),
        SecondOrderDynamics(f, z, r, initial=sy),
        SecondOrderDynamics(f, z, r, initial=sw),
        SecondOrderDynamics(f, z, r, initial=sh),
    )
    return _HeroState(image=image, motion=motion, target=target, leaves=leaves, arrives=arrives)


def _paint_wash(painter: QPainter, rect: QRect, anchor: QPointF, progress: float) -> None:
    if progress >= 1.0:
        return
    max_radius = hypot(rect.width(), rect.height())
    radius = 16.0 + max_radius * (1.0 - (1.0 - progress) ** 3)
    glow = QRadialGradient(anchor, radius)
    glow.setColorAt(0.0, _glass_color("caustic_cream", 0))
    glow.setColorAt(0.78, _glass_color("caustic_cream", 0))
    glow.setColorAt(0.93, _glass_color("caustic_cream", round(25 * (1.0 - progress))))
    glow.setColorAt(0.97, _glass_color("caustic_amber", round(50 * (1.0 - progress))))
    glow.setColorAt(1.0, _glass_color("caustic_amber", 0))
    painter.fillRect(rect, glow)


def _paint_glass_hero(painter: QPainter, hero: _HeroState, elapsed: float) -> None:
    rect = hero.rect.normalized()
    phase = min(1.0, elapsed / float(FULL_TRANSITION_MS))
    radius = min(5.0 + 5.0 * sin(pi * phase), rect.height() * 0.16, rect.width() * 0.16)
    shape = QPainterPath()
    shape.addRoundedRect(rect, radius, radius)
    painter.save()
    painter.setClipPath(shape)
    painter.drawPixmap(rect, hero.image, QRectF(hero.image.rect()))
    painter.restore()
    edge = QLinearGradient(rect.topLeft(), rect.bottomRight())
    strength = sin(pi * phase)
    edge.setColorAt(0.0, _glass_color("rim_inner", round(158 * strength)))
    edge.setColorAt(0.45, _glass_color("caustic_cream", round(32 * strength)))
    edge.setColorAt(1.0, _glass_color("rim_warm", round(105 * strength)))
    painter.strokePath(shape, QPen(QBrush(edge), 1.0))


def _paint_target_reticle(painter: QPainter, target: QRectF, elapsed: float) -> None:
    t0, t1 = FLIP_TRANSITION_SPEC.target_reticle_window_ms
    color = QColor(EDITOR_IVORY["accent"])
    color.setAlpha(round(118 * max(0.0, (t1 - elapsed) / float(max(1, t1 - t0)))))
    painter.setPen(QPen(color, 1.0))
    painter.drawRoundedRect(target.adjusted(1.0, 1.0, -1.0, -1.0), 5.0, 5.0)
    for corner in (target.topLeft(), target.topRight(), target.bottomLeft(), target.bottomRight()):
        x, y = round(corner.x()), round(corner.y())
        painter.drawLine(x - 4, y, x + 4, y)
        painter.drawLine(x, y - 4, x, y + 4)


def paint_transition_frame(painter: QPainter, rect: QRect, orchestrator: FlipTransitionOrchestrator) -> None:
    """Render one frame of the Liquid Glass FLIP morph overlay."""
    elapsed = orchestrator.elapsed_ms
    duration = orchestrator.duration_ms
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    t0, t1 = FLIP_TRANSITION_SPEC.target_reticle_window_ms
    leave_ms = float(FLIP_TRANSITION_SPEC.leave_fade_ms)
    arrive_start = float(FLIP_TRANSITION_SPEC.arrive_fade_start_ms)
    arrive_dur = float(FLIP_TRANSITION_SPEC.arrive_fade_duration_ms)

    for hero in orchestrator.heroes.values():
        if hero.image.isNull():
            continue
        opacity = max(0.0, min(1.0, (duration - elapsed) / 80.0))
        if hero.leaves:
            opacity *= max(0.0, 1.0 - elapsed / leave_ms) ** 3
        if hero.arrives:
            opacity *= max(0.0, min(1.0, (elapsed - arrive_start - hero.delay) / arrive_dur))
        painter.setOpacity(opacity)
        if duration == FULL_TRANSITION_MS:
            _paint_glass_hero(painter, hero, elapsed)
        else:
            painter.drawPixmap(hero.rect, hero.image, QRectF(hero.image.rect()))
        painter.setOpacity(1.0)
        if t0 <= elapsed <= t1 and not hero.leaves and duration == FULL_TRANSITION_MS:
            _paint_target_reticle(painter, hero.target, elapsed)

    _paint_wash(painter, rect, orchestrator.anchor, min(1.0, elapsed / FLIP_TRANSITION_SPEC.caustic_wash_ms))


class _LiquidGlassOverlay(QWidget):
    """Separate frameless transparent overlay keeping live DX12 HWND untouched (0 black-frame)."""

    def __init__(self, owner: QWidget, orchestrator: FlipTransitionOrchestrator, *, tool_window: bool) -> None:
        if tool_window:
            flags = (
                Qt.WindowType.Tool
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowDoesNotAcceptFocus
                | Qt.WindowType.WindowTransparentForInput
                | Qt.WindowType.NoDropShadowWindowHint
            )
            super().__init__(owner, flags)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        else:
            super().__init__(owner)
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self._tool_window = tool_window
        self._orchestrator = orchestrator
        self.setObjectName("flipLiquidGlassOverlay")
        self.hide()

    def place_over(self, owner: QWidget) -> None:
        if self._tool_window:
            self.setGeometry(QRect(owner.mapToGlobal(QPoint(0, 0)), owner.size()))
        else:
            self.setGeometry(owner.rect())

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        paint_transition_frame(painter, self.rect(), self._orchestrator)
        painter.end()


def _pane_rect_in_overlay(pane: QWidget, overlay: QWidget) -> QRectF:
    origin = overlay.mapFromGlobal(pane.mapToGlobal(QPoint(0, 0)))
    return QRectF(QRect(origin, pane.size()))


class FlipTransitionOrchestrator(QObject):
    """Interruptible 380ms FLIP Liquid Glass orchestrator for Classic <-> Minimal transitions."""

    completed = Signal()

    def __init__(self, window: QWidget, dock_host: Any, *, dx12_viewport: Any | None = None) -> None:
        super().__init__(window)
        self._window = window
        self._dock_host = dock_host
        self._dx12_viewport = dx12_viewport
        use_tool_overlay = QGuiApplication.platformName() == "windows"
        self._overlay = _LiquidGlassOverlay(window, self, tool_window=use_tool_overlay)

        self.heroes: dict[str, _HeroState] = {}
        self.elapsed_ms: float = 0.0
        self.duration_ms: int = FULL_TRANSITION_MS
        self.anchor: QPointF = QPointF()
        self.timing_history: deque[dict[str, Any]] = deque(maxlen=16)

        self._clock_token: int | None = None
        self._started_at: float = 0.0
        self._applying: bool = False
        self._duration_reason: str | None = None
        self._active_timing: dict[str, Any] | None = None
        self._reveals: list[Any] = []
        self._dx12_held: bool = False

        window.installEventFilter(self)

    def set_dx12_viewport(self, viewport: Any | None) -> None:
        self._dx12_viewport = viewport

    def is_running(self) -> bool:
        return self._clock_token is not None

    def run(
        self,
        apply_layout: Callable[[], None],
        *,
        reveal: Iterable[QWidget] | Callable[[], Iterable[QWidget]] = (),
        animate: bool = True,
    ) -> None:
        """Execute one interruptible FLIP layout morph over the live ADS workbench."""
        if not animate or not self._window.isVisible() or self._window.isMinimized():
            self.cancel(reason="instant")
            apply_layout()
            return

        started = monotonic()
        self._prepare()
        self._applying = True
        try:
            apply_layout()
            self.heroes = self._retarget(self.heroes)
            if self.duration_ms == FULL_TRANSITION_MS:
                widgets = reveal() if callable(reveal) else reveal
                self._start_reveals(widgets)
        except BaseException:
            self.cancel(reason="error")
            raise
        finally:
            self._applying = False

        self._overlay.raise_()
        self._started_at = monotonic()
        self._active_timing = {
            "target_ms": self.duration_ms,
            "initial_ms": (self._started_at - started) * 1000.0,
            "duration_reason": self._duration_reason,
            "hero_count": len(self.heroes),
        }
        self._clock_token = shared_motion_clock().register(self._tick)

    def _prepare(self) -> None:
        self._record_end("reversed")
        self._stop_clock()
        self._clear_reveals()

        budget_reason = self._frame_budget_reason()
        self._duration_reason = "reduced_motion" if is_reduced_motion() else budget_reason
        self.duration_ms = _REDUCED_MS if self._duration_reason else FULL_TRANSITION_MS

        self._overlay.place_over(self._window)
        self.anchor = self._switch_anchor()
        if not self.heroes and budget_reason is None:
            self.heroes = self._capture_before()
        self.elapsed_ms = 0.0
        self._overlay.show()
        self._overlay.raise_()
        self._overlay.repaint()
        self._hold_dx12_viewport()

    def _frame_budget_reason(self) -> str | None:
        if shared_motion_clock().over_frame_budget(_BUSY_FRAME_MS / 1000.0):
            return "gui_clock"
        return None

    def _switch_anchor(self) -> QPointF:
        button = self._window.findChild(QWidget, "main_ui_mode")
        if button is not None and button.isVisible():
            return QPointF(self._overlay.mapFromGlobal(button.mapToGlobal(button.rect().center())))
        return QPointF(self._overlay.rect().topLeft())

    def _visible_hero_panes(self) -> dict[str, QWidget]:
        panes: dict[str, QWidget] = {}
        dock_map = getattr(self._dock_host, "panels", {})
        for key in _HEROES:
            dock = dock_map.get(key)
            if dock is not None and shiboken6.isValid(dock) and not dock.isClosed() and dock.isVisible():
                panes[key] = dock
        return panes

    def _capture_before(self) -> dict[str, _HeroState]:
        captured: dict[str, _HeroState] = {}
        for key, pane in self._visible_hero_panes().items():
            rect = _pane_rect_in_overlay(pane, self._overlay)
            captured[key] = _new_hero(pane.grab(), rect, rect)
        return captured

    def _retarget(self, previous: dict[str, _HeroState]) -> dict[str, _HeroState]:
        panes = self._visible_hero_panes()
        result: dict[str, _HeroState] = {}
        for key, hero in previous.items():
            pane = panes.get(key)
            hero.leaves = pane is None
            hero.arrives = False
            if pane is not None and self.duration_ms == FULL_TRANSITION_MS:
                hero.target = _pane_rect_in_overlay(pane, self._overlay)
            elif pane is None:
                rect = hero.rect
                hero.target = rect.adjusted(
                    rect.width() * 0.03,
                    rect.height() * 0.03,
                    -rect.width() * 0.03,
                    -rect.height() * 0.03,
                )
            result[key] = hero

        if self.duration_ms == FULL_TRANSITION_MS:
            idx = 0
            for key, pane in panes.items():
                if key in result or key == "scene3d_view":
                    continue
                target = _pane_rect_in_overlay(pane, self._overlay)
                hero = _new_hero(
                    pane.grab(),
                    target.translated(0.0, FLIP_TRANSITION_SPEC.control_reveal_y_offset_px),
                    target,
                    arrives=True,
                )
                hero.delay = idx * FLIP_TRANSITION_SPEC.control_reveal_stagger_ms
                result[key] = hero
                idx += 1
        return result

    def _start_reveals(self, widgets: Iterable[QWidget]) -> None:
        idx = 0
        for widget in widgets:
            if not shiboken6.isValid(widget) or not widget.isVisible() or widget.graphicsEffect() is not None:
                continue
            effect = create_control_reveal_effect(widget, idx)
            self._reveals.append(effect)
            widget.setGraphicsEffect(effect)
            idx += 1

    def _clear_reveals(self) -> None:
        reveals, self._reveals = self._reveals, []
        for effect in reveals:
            if shiboken6.isValid(effect):
                widget = getattr(effect, "widget", None)
                if widget is not None and shiboken6.isValid(widget):
                    widget.setGraphicsEffect(None)

    def _hold_dx12_viewport(self) -> None:
        if self._dx12_held or self._dx12_viewport is None:
            return
        suspend = getattr(self._dx12_viewport, "set_transition_suspended", None)
        if callable(suspend):
            suspend(True)
            self._dx12_held = True

    def _release_dx12_viewport(self) -> None:
        if not self._dx12_held:
            return
        self._dx12_held = False
        if self._dx12_viewport is not None:
            suspend = getattr(self._dx12_viewport, "set_transition_suspended", None)
            if callable(suspend):
                suspend(False)

    def _tick(self, dt_s: float) -> None:
        self.elapsed_ms = (monotonic() - self._started_at) * 1000.0
        if self.elapsed_ms >= self.duration_ms:
            self.cancel(reason="completed")
            return
        if self.elapsed_ms >= 300.0:
            self._release_dx12_viewport()
        if self.duration_ms == FULL_TRANSITION_MS:
            arrive_start = FLIP_TRANSITION_SPEC.arrive_fade_start_ms
            for hero in self.heroes.values():
                start = arrive_start + hero.delay if hero.arrives else (0 if hero.leaves else 40)
                if self.elapsed_ms >= start:
                    hero.step(dt_s)
        for effect in self._reveals:
            if shiboken6.isValid(effect):
                effect.advance(self.elapsed_ms)
        if shiboken6.isValid(self._overlay):
            self._overlay.update()

    def _stop_clock(self) -> None:
        if self._clock_token is not None:
            shared_motion_clock().unregister(self._clock_token)
            self._clock_token = None

    def _record_end(self, reason: str) -> None:
        timing, self._active_timing = self._active_timing, None
        if timing is not None:
            timing["end"] = reason
            timing["elapsed_ms"] = (monotonic() - self._started_at) * 1000.0
            self.timing_history.append(timing)

    def cancel(self, *, reason: str = "cancelled") -> None:
        """Stop any running transition immediately and restore live DX12 & reveal effects."""
        was_completed = reason == "completed" and self._clock_token is not None
        self._stop_clock()
        self._release_dx12_viewport()
        self._clear_reveals()
        if shiboken6.isValid(self._overlay):
            self._overlay.hide()
        self._record_end(reason)
        self.heroes.clear()
        if was_completed:
            self.completed.emit()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if (
            watched is self._window
            and not self._applying
            and event.type()
            in (
                QEvent.Type.Close,
                QEvent.Type.Hide,
                QEvent.Type.Resize,
                QEvent.Type.Move,
            )
        ):
            self.cancel(reason="window_event")
        return False


__all__ = [
    "FULL_TRANSITION_MS",
    "FlipTransitionOrchestrator",
    "paint_transition_frame",
]
