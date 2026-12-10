"""Thread-safe EventBus <-> Qt GUI marshaler and UI-only read-snapshot tick scheduler.

Design invariants:
- `QtEventBridge` subscribes to `IEventBus` (`psygnal` or fake) from any thread and
  marshals payloads safely onto the Qt GUI thread via a queued `Signal(str, object)`.
- `UiTickScheduler` drives UI-only read-snapshot refreshes at 60Hz / 20Hz / 10Hz with
  0% idle wakeups when no subscribers are registered. It NEVER drives DMX output.
- Strictly PySide6 + shiboken6 (ZERO PyQt6, ZERO sip).
"""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from typing import Any, Final

import shiboken6
from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from wubaiji.ports.services import IEventBus, UnsubscribeFn

_LOG = logging.getLogger(__name__)

UI_TICK_RATES_HZ: Final[tuple[int, ...]] = (60, 20, 10)
_TICK_INTERVAL_MS: Final[dict[int, int]] = {
    60: 16,
    20: 50,
    10: 100,
}


def is_qt_object_valid(obj: QObject | None) -> bool:
    """Return True when a PySide6 QObject is still alive in C++."""
    return obj is not None and shiboken6.isValid(obj)


class QtEventBridge(QObject):
    """Thread-safe bridge marshaling `IEventBus` topics onto the Qt GUI thread."""

    event_received = Signal(str, object)

    def __init__(self, event_bus: IEventBus | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._event_bus = event_bus
        self._lock = threading.RLock()
        self._bus_unsubs: dict[str, UnsubscribeFn] = {}
        self._handlers: dict[str, list[Callable[[Any], None]]] = defaultdict(list)
        self._closed = False
        self.event_received.connect(self._dispatch_on_gui_thread, Qt.ConnectionType.QueuedConnection)

    @property
    def event_bus(self) -> IEventBus | None:
        return self._event_bus

    def attach_bus(self, event_bus: IEventBus) -> None:
        """Bind or replace the underlying `IEventBus`, re-subscribing active topics."""
        with self._lock:
            if self._closed:
                return
            self._detach_bus_locked()
            self._event_bus = event_bus
            for topic in list(self._handlers.keys()):
                if self._handlers[topic]:
                    self._ensure_bus_subscription_locked(topic)

    def _detach_bus_locked(self) -> None:
        for unsub in self._bus_unsubs.values():
            try:
                unsub()
            except (RuntimeError, ValueError, KeyError):
                _LOG.debug("Ignoring unsubscribe failure during QtEventBridge detach", exc_info=True)
        self._bus_unsubs.clear()

    def _ensure_bus_subscription_locked(self, topic: str) -> None:
        if self._event_bus is None or topic in self._bus_unsubs:
            return

        def _forward(payload: Any, *, _topic: str = topic) -> None:
            if self._closed or not is_qt_object_valid(self):
                return
            try:
                self.event_received.emit(_topic, payload)
            except RuntimeError:
                return

        self._bus_unsubs[topic] = self._event_bus.subscribe(topic, _forward)

    def subscribe(self, topic: str, handler: Callable[[Any], None]) -> UnsubscribeFn:
        """Subscribe a GUI-thread callback to `topic` on the bound `IEventBus`."""
        with self._lock:
            if self._closed:
                return lambda: None
            bucket = self._handlers[topic]
            bucket.append(handler)
            self._ensure_bus_subscription_locked(topic)

        def _unsubscribe() -> None:
            with self._lock:
                handlers = self._handlers.get(topic)
                if handlers is not None and handler in handlers:
                    handlers.remove(handler)
                if handlers is not None and not handlers:
                    self._handlers.pop(topic, None)
                    unsub = self._bus_unsubs.pop(topic, None)
                    if unsub is not None:
                        try:
                            unsub()
                        except (RuntimeError, ValueError, KeyError):
                            _LOG.debug("Failed to detach bus subscription for topic %s", topic, exc_info=True)

        return _unsubscribe

    def publish(self, topic: str, payload: Any) -> None:
        """Publish an event through the underlying `IEventBus` (or directly to GUI handlers if detached)."""
        bus = self._event_bus
        if bus is not None:
            bus.publish(topic, payload)
        elif not self._closed and is_qt_object_valid(self):
            self.event_received.emit(topic, payload)

    def emit_local(self, topic: str, payload: Any) -> None:
        """Deliver a thread-safe local GUI event without re-entering the external bus."""
        if not self._closed and is_qt_object_valid(self):
            self.event_received.emit(topic, payload)

    @Slot(str, object)
    def _dispatch_on_gui_thread(self, topic: str, payload: Any) -> None:
        if self._closed:
            return
        with self._lock:
            handlers = tuple(self._handlers.get(topic, ()))
        for handler in handlers:
            try:
                handler(payload)
            except (RuntimeError, ValueError, TypeError, KeyError, AttributeError):
                _LOG.warning("QtEventBridge handler failed for topic '%s'", topic, exc_info=True)

    def subscriber_count(self, topic: str) -> int:
        with self._lock:
            return len(self._handlers.get(topic, ()))

    def close(self) -> None:
        """Detach all `IEventBus` subscriptions and stop dispatching queued events."""
        with self._lock:
            self._closed = True
            self._detach_bus_locked()
            self._handlers.clear()


class UiTickScheduler(QObject):
    """UI-only read-snapshot refresh scheduler (60Hz / 20Hz / 10Hz).

    Strictly presentation-only: NEVER drives DMX output, audio transport, or hardware pacing.
    Timers stop automatically whenever a tier has zero active subscribers (0% idle wakeups).
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._timers: dict[int, QTimer] = {}
        self._subscribers: dict[int, dict[int, Callable[[float], None]]] = {hz: {} for hz in UI_TICK_RATES_HZ}
        self._last_tick_s: dict[int, float] = {}
        self._next_token: int = 1
        self._paused: bool = False
        self._stopped: bool = False

        for hz in UI_TICK_RATES_HZ:
            timer = QTimer(self)
            timer.setTimerType(Qt.TimerType.CoarseTimer if hz < 60 else Qt.TimerType.PreciseTimer)
            timer.setInterval(_TICK_INTERVAL_MS[hz])
            timer.timeout.connect(lambda _hz=hz: self._on_tier_tick(_hz))
            self._timers[hz] = timer

    @staticmethod
    def normalize_rate(hz: int) -> int:
        """Snap an arbitrary UI refresh rate to the nearest supported tier (60, 20, or 10 Hz)."""
        if hz >= 40:
            return 60
        if hz >= 15:
            return 20
        return 10

    def register(self, hz: int, callback: Callable[[float], None]) -> int:
        """Register a UI snapshot callback on the 60Hz, 20Hz, or 10Hz tier."""
        if self._stopped:
            raise RuntimeError("UiTickScheduler is stopped")
        tier = self.normalize_rate(int(hz))
        token = self._next_token
        self._next_token += 1
        self._subscribers[tier][token] = callback
        if not self._paused and not self._timers[tier].isActive():
            self._last_tick_s[tier] = time.monotonic()
            self._timers[tier].start()
        return token

    def unregister(self, token: int) -> None:
        """Remove a previously registered UI snapshot callback and stop empty tiers."""
        for tier, bucket in self._subscribers.items():
            if token in bucket:
                bucket.pop(token, None)
                if not bucket and self._timers[tier].isActive():
                    self._timers[tier].stop()
                return

    def subscriber_count(self, hz: int | None = None) -> int:
        if hz is not None:
            return len(self._subscribers[self.normalize_rate(hz)])
        return sum(len(bucket) for bucket in self._subscribers.values())

    def is_tier_active(self, hz: int) -> bool:
        return self._timers[self.normalize_rate(hz)].isActive()

    def pause(self) -> None:
        """Suspend all UI snapshot timers without clearing subscriptions."""
        self._paused = True
        for timer in self._timers.values():
            if timer.isActive():
                timer.stop()

    def resume(self) -> None:
        """Resume timers for tiers that currently have subscribers."""
        if self._stopped:
            return
        self._paused = False
        now = time.monotonic()
        for tier, bucket in self._subscribers.items():
            if bucket and not self._timers[tier].isActive():
                self._last_tick_s[tier] = now
                self._timers[tier].start()

    def stop(self) -> None:
        """Permanently stop all timers and release subscriber references."""
        self._stopped = True
        self._paused = True
        for tier, timer in self._timers.items():
            if is_qt_object_valid(timer) and timer.isActive():
                timer.stop()
            self._subscribers[tier].clear()

    def _on_tier_tick(self, tier: int) -> None:
        if self._paused or self._stopped:
            return
        now = time.monotonic()
        prev = self._last_tick_s.get(tier, now)
        dt_s = max(0.001, min(0.25, now - prev))
        self._last_tick_s[tier] = now
        callbacks = tuple(self._subscribers[tier].values())
        if not callbacks:
            self._timers[tier].stop()
            return
        for cb in callbacks:
            try:
                cb(dt_s)
            except (RuntimeError, ValueError, TypeError, KeyError, AttributeError):
                _LOG.warning("UiTickScheduler %dHz callback failed", tier, exc_info=True)


__all__ = [
    "UI_TICK_RATES_HZ",
    "QtEventBridge",
    "UiTickScheduler",
    "is_qt_object_valid",
]
