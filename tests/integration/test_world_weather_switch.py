"""Synchronous world-change signals, without starting a window, event loop or driver timer."""

from __future__ import annotations

from copy import deepcopy
from time import monotonic
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure._wb3d_wire_tables import default_environment_state
from wubaiji.infrastructure.world_environments import apply_world
from wubaiji.infrastructure.world_maps import with_world
from wubaiji.ports.fakes import FakeRender3DHost

pytestmark = pytest.mark.gui


@pytest.mark.parametrize(
    ("source", "destination", "refresh"),
    [
        ("tide", "aurora", False),
        ("tide", "tide", True),
        ("cloud", "", False),
        ("", "cloud", False),
        ("", "", True),
    ],
)
def test_weather_is_released_before_map_snapshot_and_late_tick_is_inert(
    source: str, destination: str, refresh: bool
) -> None:
    from PySide6.QtCore import QObject

    from wubaiji.ui.shell._runtime_driver import MainWindowRuntimeDriver, _SceneRequest
    from wubaiji.ui.shell.world import StageWorld

    class Driver(MainWindowRuntimeDriver):
        def __init__(self) -> None:
            QObject.__init__(self)
            self._world = ""
            self._baseline = None

        @property
        def scene_pending(self) -> bool:
            return False

    host = FakeRender3DHost()
    host.set_environment_state(**default_environment_state())
    host.set_environment_state(rain_enabled=False, wetness=0.02, art={"weather": False}, wind_xz=(2.0, 1.0))
    original = deepcopy(host.environment_state)
    driver = Driver()
    scheduler = Mock()
    scheduler.register.return_value = 1
    hud: Any = SimpleNamespace(
        owner=SimpleNamespace(
            ctx=SimpleNamespace(render3d=host),
            runtime_driver=driver,
            tick_scheduler=scheduler,
            show_status_message=Mock(),
        ),
        options=Mock(),
        view=SimpleNamespace(apply_environment_state=host.set_environment_state),
        top_keys={"sky": Mock(), "map": Mock()},
        _weather=None,
        _weather_token=None,
        _weather_key="baseline",
    )
    hud._stop_weather = lambda: StageWorld._stop_weather(hud)
    hud._step_weather = lambda dt: StageWorld._step_weather(hud, dt)
    driver.world_changing.connect(lambda: StageWorld._restore_weather(hud))
    driver.world_changed.connect(lambda key: StageWorld._world_changed(hud, key))

    def switch(key: str, force: bool = False) -> None:
        request = _SceneRequest(with_world(ProjectDocument(), key), "main", 1, (1,), None, False, None, force)
        driver._apply_map(host, request)

    switch(source)
    assert hud.options.apply_stage.call_count == int(bool(source))
    StageWorld.weather(hud, "snow")
    hud._weather_at = monotonic() - 0.8
    hud._step_weather(0.05)
    assert host.environment_state["snow_density"] > 0
    StageWorld.weather(hud, "rain")
    scheduler.register.assert_called_once()
    hud._weather_at = monotonic() - 1.2
    hud._step_weather(0.05)
    assert host.environment_state["wetness"] > 0.02
    switch(source)
    assert hud._weather_token == 1
    hud.options.apply_stage.reset_mock()
    switch(destination, refresh)
    hud.options.apply_stage.assert_called_once_with()
    scheduler.unregister.assert_called_once_with(1)
    assert hud._weather is None
    assert hud._weather_key == "baseline"
    expected = FakeRender3DHost()
    expected.set_environment_state(**original)
    if destination:
        apply_world(expected, destination)
    assert host.environment_state == expected.environment_state
    writes = len(host.environment_updates)
    hud._step_weather(0.05)
    assert len(host.environment_updates) == writes
    switch("")
    assert host.environment_state == original
    assert not host.submitted_commands_fb
