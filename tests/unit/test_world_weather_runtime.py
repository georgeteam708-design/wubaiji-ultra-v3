"""Drive the real weather callbacks with an in-memory host and no windows or Qt event loop."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from copy import deepcopy
from functools import partial
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.enums import PlaybackState
from wubaiji.infrastructure._wb3d_wire_tables import default_environment_state
from wubaiji.infrastructure.world_environments import apply_world, restore_world
from wubaiji.infrastructure.world_weather import AUTO_WEATHER, weather_cycle
from wubaiji.infrastructure.world_weather_cycle import DAY_SECONDS


@pytest.fixture
def harness() -> Iterator[ScenarioHarness]:
    with ScenarioHarness(load_builtins=False) as runtime:
        host = runtime.render3d
        host.set_environment_state(**default_environment_state())
        host.set_environment_state(
            solar_hour=23.95,
            day_length_seconds=720.0,
            wetness=0.07,
            rain_enabled=False,
            art={"sky": False, "stars": False, "weather": False},
        )
        host.environment_updates.clear()
        yield runtime


@pytest.mark.unit
def test_preview_has_one_clock_even_when_the_project_already_cycles(harness: ScenarioHarness) -> None:
    host = harness.render3d
    document = harness.ctx.session.document
    host.set_environment_state(sunlight_scale=0.0)
    original = deepcopy(host.environment_state)
    host.set_environment_state(water_y=2.5, wind_xz=(3.0, -1.0), art={"wave_scale": 1.8})
    for hours in (0.0, 0.1, 12.0, 24.0, 48.1):
        state = weather_cycle(original, hours * DAY_SECONDS / 24)
        host.set_environment_state(instant=True, **state)
        env = host.environment_state
        assert env["solar_hour"] == pytest.approx((23.95 + hours) % 24)
        assert env["day_length_seconds"] == env["sunlight_scale"] == 0.0
        assert env["water_y"] == 2.5
        assert env["wind_xz"] == (3.0, -1.0)
        assert env["art"]["wave_scale"] == 1.8
    assert original["day_length_seconds"] == 720.0
    assert not original["art"]["sky"]
    assert harness.ctx.session.document is document
    assert not harness.sent_dmx_frames()
    assert not host.submitted_commands_fb


class _Ticks:
    """A second active weather subscription is always an error."""

    def __init__(self, harness: ScenarioHarness) -> None:
        self.harness = harness
        self.callback: Callable[[float], None] | None = None
        self.registrations = 0

    def register(self, hz: int, callback: Callable[[float], None]) -> int:
        assert self.callback is None
        assert hz == 10
        self.callback = callback
        self.registrations += 1
        return self.registrations

    def unregister(self, token: int) -> None:
        assert self.callback is not None
        assert self.registrations == token
        self.callback = None

    def advance(self, ticks: int, interval: float = 0.1) -> None:
        for _ in range(ticks):
            self.harness.advance(interval)
            if self.callback is not None:
                self.callback(min(0.25, interval))


@pytest.fixture
def stage(harness: ScenarioHarness, monkeypatch: pytest.MonkeyPatch) -> Any:
    from wubaiji.ui.shell import world

    monkeypatch.setattr(world, "time", SimpleNamespace(monotonic=harness.clock.monotonic_s))
    hud: Any = Mock(active=True, ready=True, dock=None, _old=[], _preview_source=None)
    hud._weather, hud._weather_token, hud._weather_key = None, None, "baseline"
    hud.owner.ctx = harness.ctx
    hud.owner.runtime_driver.scene_pending = False
    hud.owner.tick_scheduler = _Ticks(harness)
    hud.home.isVisible.return_value = hud.orbit.active = False
    hud.top_keys = {"sky": Mock(), "map": Mock()}
    hud.weather = partial(world.StageWorld.weather, hud)
    hud._step_weather = partial(world.StageWorld._step_weather, hud)
    hud._stop_weather = partial(world.StageWorld._stop_weather, hud)
    hud._restore_weather = partial(world.StageWorld._restore_weather, hud)
    hud.open_home = partial(world.StageWorld.open_home, hud)
    hud.leave = partial(world.StageWorld.leave, hud)
    return hud


@pytest.mark.gui
@pytest.mark.parametrize(
    "blocked", ["inactive", "home", "preview", "orbit", "pending", "unready", "no_snapshot", "stopped"]
)
def test_stale_menu_action_cannot_start_weather(stage: Any, harness: ScenarioHarness, blocked: str) -> None:
    stage.active = blocked != "inactive"
    stage.home.isVisible.return_value = blocked == "home"
    stage._preview_source = harness.ctx.session.document if blocked == "preview" else None
    stage.orbit.active = blocked == "orbit"
    stage.owner.runtime_driver.scene_pending = blocked == "pending"
    if blocked == "unready":
        harness.render3d.close()
    if blocked == "no_snapshot":
        # A ready IRender3DHost may support writes without exposing its current state.
        del harness.render3d.environment_state
        assert harness.render3d.is_ready
    if blocked == "stopped":
        stage.owner.tick_scheduler.register = Mock(side_effect=RuntimeError("scheduler stopped"))
    for key in ("rain", AUTO_WEATHER.key):
        stage.weather(key)
    assert stage.owner.tick_scheduler.registrations == 0
    assert stage._weather is None
    assert stage._weather_key == "baseline"
    assert not harness.render3d.environment_updates


@pytest.mark.gui
def test_auto_uses_one_subscription_and_yields_to_playback(stage: Any, harness: ScenarioHarness) -> None:
    ticks = stage.owner.tick_scheduler
    host = harness.render3d
    ticks.advance(30)
    assert not host.environment_updates
    stage.weather(AUTO_WEATHER.key)
    start = stage._weather_at
    ticks.advance(30)
    stage.weather(AUTO_WEATHER.key)
    assert stage._weather_at == start
    assert ticks.registrations == 1
    before = len(host.environment_updates)
    ticks.advance(40)
    assert len(host.environment_updates) - before == 20
    harness.ctx.playback.play(start_time_s=0.0)
    before = len(host.environment_updates)
    ticks.advance(40)
    assert len(host.environment_updates) - before == 8
    hour = host.environment_state["solar_hour"]
    before = len(host.environment_updates)
    ticks.advance(1, interval=90.0)
    assert len(host.environment_updates) <= before + 1
    assert abs(host.environment_state["solar_hour"] - hour) < 0.2
    assert harness.ctx.playback.telemetry().state == PlaybackState.PLAYING
    assert not harness.sent_dmx_frames()
    stage._restore_weather()
    assert ticks.callback is None


@pytest.mark.gui
def test_scene_rebuild_pauses_sun_without_a_catch_up_burst(stage: Any, harness: ScenarioHarness) -> None:
    ticks = stage.owner.tick_scheduler
    host = harness.render3d
    stage.weather(AUTO_WEATHER.key)
    ticks.advance(35)
    before = len(host.environment_updates)
    hour = host.environment_state["solar_hour"]
    stage.owner.runtime_driver.scene_pending = True
    ticks.advance(100)
    stage.weather("snow")
    assert len(host.environment_updates) == before
    assert stage._weather_key == AUTO_WEATHER.key
    stage.owner.runtime_driver.scene_pending = False
    ticks.advance(2)
    assert len(host.environment_updates) == before + 1
    assert 0 < host.environment_state["solar_hour"] - hour <= 0.15 * 0.2 + 1e-9
    stage._restore_weather()


@pytest.mark.gui
def test_manual_interrupt_restores_sun_and_preserves_unrelated_changes(stage: Any, harness: ScenarioHarness) -> None:
    ticks = stage.owner.tick_scheduler
    host = harness.render3d
    document = harness.ctx.session.document
    original = deepcopy(host.environment_state)
    stage.weather("snow")
    ticks.advance(8)
    assert host.environment_state["snow_density"] > 0
    stage.weather(AUTO_WEATHER.key)
    ticks.advance(50)
    assert host.environment_state["day_length_seconds"] == 0
    assert host.environment_state["solar_hour"] < 1.0
    active = deepcopy(host.environment_state)
    stage.weather("rain")
    assert host.environment_state == active
    ticks.advance(1)
    assert not 1.0 < host.environment_state["solar_hour"] < 23.0
    ticks.advance(100)
    assert ticks.callback is None
    assert host.environment_state["rain_mm_h"] == 12.0
    for key in ("solar_hour", "sunlight_scale", "day_length_seconds"):
        assert host.environment_state[key] == original[key]
    # Once the automatic day has faded out, an operator owns its solar fields again.
    host.set_environment_state(water_y=3.0, solar_hour=0.0, sunlight_scale=0.0, art={"wave_scale": 0.75, "stars": True})
    stage.weather("baseline")
    ticks.advance(100)
    original.update(water_y=3.0, solar_hour=0.0, sunlight_scale=0.0)
    original["art"].update(wave_scale=0.75, stars=True)
    assert host.environment_state == original
    assert stage._weather is None
    assert ticks.callback is None
    assert harness.ctx.session.document is document
    assert not host.submitted_commands_fb


@pytest.mark.gui
def test_opening_orbit_and_leaving_restore_the_correct_map_each_time(stage: Any, harness: ScenarioHarness) -> None:
    ticks = stage.owner.tick_scheduler
    host = harness.render3d
    original = deepcopy(host.environment_state)
    project = apply_world(host, "tide")
    first = deepcopy(host.environment_state)
    stage.weather(AUTO_WEATHER.key)
    ticks.advance(30)
    stale = ticks.callback
    assert stale is not None
    assert host.environment_state != first
    captured = []
    stage.orbit.begin.side_effect = lambda _key: captured.append(deepcopy(host.environment_state))
    stage.open_home()
    assert captured == [first]
    assert ticks.callback is None
    assert stage._weather_key == "baseline"
    apply_world(host, "aurora")
    second = deepcopy(host.environment_state)
    writes = len(host.environment_updates)
    harness.advance(0.25)
    stale(0.05)
    assert len(host.environment_updates) == writes
    stage._preview_source = None
    stage.weather(AUTO_WEATHER.key)
    harness.advance(0.25)
    stale(0.05)
    assert len(host.environment_updates) == writes
    ticks.advance(25)
    assert host.environment_state != second
    stage.leave()
    assert ticks.callback is None
    assert host.environment_state == second
    restore_world(host, project)
    assert host.environment_state == original


@pytest.mark.gui
def test_reload_releases_automatic_sky_before_the_driver_captures_a_map(stage: Any, harness: ScenarioHarness) -> None:
    from PySide6.QtCore import QObject

    from wubaiji.infrastructure.world_maps import with_world
    from wubaiji.ui.shell._runtime_driver import MainWindowRuntimeDriver, _SceneRequest
    from wubaiji.ui.shell.world import StageWorld

    class Driver(MainWindowRuntimeDriver):
        def __init__(self) -> None:
            QObject.__init__(self)
            self._world = ""
            self._baseline = None

    driver = Driver()
    host = harness.render3d
    original = deepcopy(host.environment_state)
    driver.world_changing.connect(stage._restore_weather)
    driver.world_changed.connect(partial(StageWorld._world_changed, stage))

    def load(key: str) -> None:
        document = with_world(harness.ctx.session.document, key)
        driver._apply_map(host, _SceneRequest(document, "main", 1, (1,), None, False, None, True))

    load("forest")
    forest = deepcopy(host.environment_state)
    for key in ("forest", ""):
        stage.weather(AUTO_WEATHER.key)
        stage.owner.tick_scheduler.advance(30)
        assert host.environment_state != forest
        load(key)
        assert host.environment_state == (forest if key else original)
        assert stage._weather_key == "baseline"
        assert stage.owner.tick_scheduler.callback is None


@pytest.mark.gui
def test_failed_weather_write_releases_tick_and_rolls_back_partial_update(
    stage: Any, harness: ScenarioHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = harness.render3d
    original = deepcopy(host.environment_state)
    apply = host.set_environment_state
    ticks = stage.owner.tick_scheduler
    stage.weather(AUTO_WEATHER.key)
    ticks.advance(25)

    def fail_once(**state: Any) -> None:
        apply(**state)
        monkeypatch.setattr(host, "set_environment_state", apply)
        raise RuntimeError("environment submission failed")

    monkeypatch.setattr(host, "set_environment_state", fail_once)
    ticks.advance(10)
    assert ticks.callback is None
    assert stage._weather_key == "baseline"
    assert host.environment_state == original
    stage.weather("clear")
    ticks.advance(20)
    assert ticks.callback is None
    assert stage._weather_key == "clear"
