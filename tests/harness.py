"""Headless 1-line modular test fixture (`ScenarioHarness`) for Wubaiji ULTRA v3.

Spins up an isolated `ApplicationContext` wired exclusively with in-memory L1 test fakes
(`FakeClock`, `FakeEventBus`, `FakeSettingsStore`, `FakeDmxTransport`, `FakeRender3DHost`,
`FakeAudioEngine`, `FakeAIProvider`) — ZERO `QApplication`, ZERO `monkeypatch`, ZERO
`_private` attribute access, ZERO real sockets or disk side effects!

Example (5-line feature test)::

    with ScenarioHarness() as h:
        h.arm_interlock()
        h.submit_dmx_layer(DmxLayerId.PROGRAMMER, universe=1, channels={1: 255})
        frame = h.flush_dmx(universe=1)
        assert frame[0] == 255
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from wubaiji.application.context import ApplicationContext, create_application_context
from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, DmxUniverseFrame
from wubaiji.domain.enums import DmxLayerId, UiMode
from wubaiji.domain.project import ProjectDocument
from wubaiji.ports.fakes import (
    FakeAIProvider,
    FakeAudioEngine,
    FakeClock,
    FakeDmxTransport,
    FakeEventBus,
    FakeRender3DHost,
    FakeSettingsStore,
)
from wubaiji.ports.services import DmxMixRequest


class ScenarioHarness:
    """Isolated headless runtime harness for rapid, deterministic feature & regression tests."""

    def __init__(
        self,
        *,
        initial_document: ProjectDocument | None = None,
        plugins: Sequence[object] = (),
        load_builtins: bool = True,
        ai_responses: Sequence[str] = (),
        settings_initial: Mapping[str, Any] | None = None,
        initial_ui_mode: UiMode = UiMode.CLASSIC,
        initial_workspace: str = "construction",
    ) -> None:
        self.clock = FakeClock()
        self.events = FakeEventBus()
        self.settings = FakeSettingsStore(initial=settings_initial)
        self.dmx = FakeDmxTransport()
        self.render3d = FakeRender3DHost()
        self.audio = FakeAudioEngine()
        self.ai_provider = FakeAIProvider(responses=ai_responses)

        self.ctx: ApplicationContext = create_application_context(
            plugins=plugins,
            load_builtins=load_builtins,
            use_native_adapters=False,
            initial_document=initial_document,
            clock=self.clock,
            event_bus=self.events,
            settings_store=self.settings,
            dmx_transport=self.dmx,
            render_host=self.render3d,
            audio_engine=self.audio,
            initial_ui_mode=initial_ui_mode,
            initial_workspace=initial_workspace,
        )
        self.ctx.ai_registry.register_provider(self.ai_provider)
        self._closed = False

    def __enter__(self) -> ScenarioHarness:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        _ = (exc_type, exc, tb)
        self.close()

    def close(self) -> None:
        """Deterministically tear down all services and fakes."""
        if not self._closed:
            self._closed = True
            self.ctx.close()

    def advance(self, delta_s: float, *, step_playback: bool = False) -> float:
        """Advance deterministic `FakeClock` by `delta_s` seconds and optionally step playback."""
        self.clock.advance(delta_s)
        if step_playback:
            self.ctx.playback.step_tick(delta_s)
        return self.clock.monotonic_s()

    def arm_interlock(self) -> None:
        """Arm the 6-state SafetyInterlock so DMX output is permitted."""
        self.ctx.mixer.arm_interlock()

    def submit_dmx_layer(
        self,
        layer: DmxLayerId,
        *,
        universe: int = 1,
        channels: Mapping[int, int] | None = None,
    ) -> None:
        """Submit 1-based DMX channel values (`{ch_1..512: 0..255}`) onto one mixing layer."""
        values = bytearray(DMX_CHANNELS_PER_UNIVERSE)
        mask = bytearray(DMX_CHANNELS_PER_UNIVERSE)
        for ch_idx, raw_val in (channels or {}).items():
            zero_based = int(ch_idx) - 1
            if not (0 <= zero_based < DMX_CHANNELS_PER_UNIVERSE):
                raise ValueError(f"DMX channel must be in 1..{DMX_CHANNELS_PER_UNIVERSE}, got {ch_idx}")
            values[zero_based] = max(0, min(255, int(raw_val)))
            mask[zero_based] = 1
        self.ctx.mixer.submit_layer(
            DmxMixRequest(
                layer=layer,
                universe=universe,
                channels=bytes(values),
                active_mask=bytes(mask),
            )
        )

    def flush_dmx(self, *, universe: int = 1) -> bytes:
        """Mix & flush `universe` to `FakeDmxTransport` and return the exact 512-byte frame."""
        self.ctx.mixer.flush_to_hardware((universe,))
        return self.latest_dmx_frame(universe=universe)

    def latest_dmx_frame(self, *, universe: int = 1) -> bytes:
        """Return the latest 512-byte frame transmitted for `universe` (or 512 zero bytes)."""
        return self.dmx.latest_by_universe.get(universe, bytes(DMX_CHANNELS_PER_UNIVERSE))

    def sent_dmx_frames(self, *, universe: int | None = None) -> tuple[DmxUniverseFrame, ...]:
        """Return all captured `DmxUniverseFrame` packets (optionally filtered by universe)."""
        if universe is None:
            return tuple(self.dmx.sent_frames)
        return tuple(f for f in self.dmx.sent_frames if f.universe == universe)

    def events_for(self, topic: str) -> list[Any]:
        """Return all payloads published on `topic` in chronological order."""
        return [payload for ev_topic, payload in self.events.published if ev_topic == topic]


__all__ = ["ScenarioHarness"]
