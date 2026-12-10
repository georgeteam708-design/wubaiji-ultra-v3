"""Thread-safe Qt-free event bus backed by `psygnal`.

Replaces legacy `CrossModuleBus`, `FastSignalHub`, and non-UI `pyqtSignal` wiring
across L2 Application and L3 Infrastructure layers.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Any

import psygnal

from wubaiji.ports.services import UnsubscribeFn

logger = logging.getLogger(__name__)


class _TopicEmitter:
    """Single-topic `psygnal.Signal` holder."""

    emitted = psygnal.Signal(object)


class PsygnalEventBus:
    """Thread-safe `IEventBus` implementation powered by `psygnal`.

    Zero Qt imports, zero global mutable state. Each topic owns an isolated
    `psygnal.SignalInstance` created lazily under an `RLock`.
    """

    def __init__(
        self,
        *,
        propagate_errors: bool = True,
        on_error: Callable[[str, BaseException], None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._channels: dict[str, _TopicEmitter] = {}
        self._wrappers: dict[str, list[tuple[Callable[[Any], None], Callable[[Any], None]]]] = {}
        self._paused_all: bool = False
        self._paused_topics: set[str] = set()
        self._propagate_errors = propagate_errors
        self._on_error = on_error

    def _get_or_create_channel(self, topic: str) -> _TopicEmitter:
        channel = self._channels.get(topic)
        if channel is None:
            channel = _TopicEmitter()
            self._channels[topic] = channel
        return channel

    def publish(self, topic: str, payload: Any) -> None:
        """Publish `payload` to all current subscribers of `topic`."""
        with self._lock:
            if self._paused_all or topic in self._paused_topics:
                return
            channel = self._channels.get(topic)
            if channel is None or len(channel.emitted) == 0:
                return
            signal_instance = channel.emitted
        signal_instance.emit(payload)

    def subscribe(self, topic: str, handler: Callable[[Any], None]) -> UnsubscribeFn:
        """Subscribe `handler` to `topic` and return an idempotent unsubscribe handle."""
        if not topic:
            raise ValueError("Event bus topic must be a non-empty string")
        if not callable(handler):
            raise TypeError("Event bus handler must be callable")

        def _dispatch(payload: Any) -> None:
            try:
                handler(payload)
            except Exception as exc:
                if self._on_error is not None:
                    self._on_error(topic, exc)
                if self._propagate_errors:
                    raise
                logger.exception("Unhandled subscriber error on topic %r", topic)

        with self._lock:
            channel = self._get_or_create_channel(topic)
            channel.emitted.connect(_dispatch, check_nargs=False, check_types=False)
            bucket = self._wrappers.setdefault(topic, [])
            bucket.append((handler, _dispatch))

        unsubscribed = False

        def _unsubscribe() -> None:
            nonlocal unsubscribed
            with self._lock:
                if unsubscribed:
                    return
                unsubscribed = True
                chan = self._channels.get(topic)
                if chan is not None:
                    chan.emitted.disconnect(_dispatch)
                entries = self._wrappers.get(topic)
                if entries is not None:
                    self._wrappers[topic] = [pair for pair in entries if pair[1] is not _dispatch]
                    if not self._wrappers[topic]:
                        del self._wrappers[topic]
                if chan is not None and len(chan.emitted) == 0:
                    self._channels.pop(topic, None)

        return _unsubscribe

    def subscriber_count(self, topic: str) -> int:
        """Return active subscriber count for `topic`."""
        with self._lock:
            channel = self._channels.get(topic)
            return len(channel.emitted) if channel is not None else 0

    def topics(self) -> tuple[str, ...]:
        """Return sorted tuple of topics with at least one subscriber."""
        with self._lock:
            return tuple(sorted(topic for topic, ch in self._channels.items() if len(ch.emitted) > 0))

    def clear(self, topic: str | None = None) -> None:
        """Disconnect all subscribers for `topic`, or all topics when `topic is None`."""
        with self._lock:
            if topic is None:
                for ch in self._channels.values():
                    ch.emitted.disconnect()
                self._channels.clear()
                self._wrappers.clear()
                return
            removed = self._channels.pop(topic, None)
            if removed is not None:
                removed.emitted.disconnect()
            self._wrappers.pop(topic, None)

    @contextmanager
    def paused(self, topic: str | None = None) -> Generator[None]:
        """Temporarily suppress event delivery for one topic or the entire bus."""
        prev_all = False
        prev_present = False
        with self._lock:
            if topic is None:
                prev_all = self._paused_all
                self._paused_all = True
            else:
                prev_present = topic in self._paused_topics
                self._paused_topics.add(topic)
        try:
            yield
        finally:
            with self._lock:
                if topic is None:
                    self._paused_all = prev_all
                elif not prev_present:
                    self._paused_topics.discard(topic)


__all__ = ["PsygnalEventBus"]
