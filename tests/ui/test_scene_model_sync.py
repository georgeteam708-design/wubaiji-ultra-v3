"""Small real-host requests must not generate native mesh LODs on the GUI thread."""

from __future__ import annotations

import json
import time
from threading import Event, get_ident
from types import SimpleNamespace
from typing import Any

import msgspec
import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import Environment3DDoc, ProjectSubstores
from wubaiji.infrastructure._wb3d_wire import Wb3dWireCodec
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost
from wubaiji.ui.shell._runtime_driver import MainWindowRuntimeDriver

pytestmark = pytest.mark.gui


def _device(name: str) -> ProjectDocument:
    profile = FixtureProfile(id="lamp", family="luminaire", channels=("R", "G", "B"))
    return ProjectDocument(fixture_profiles=(profile,), fixtures=(FixtureInstance(id=name, def_id=profile.id),))


def _drain(driver: MainWindowRuntimeDriver, gui: Any) -> None:
    end = time.monotonic() + 5
    while driver.scene_pending and time.monotonic() < end:
        gui.processEvents()
        time.sleep(0.002)
    assert not driver.scene_pending


def test_native_single_model_load_drains_before_orbit_and_restores_latest_project(gui: Any) -> None:
    main = get_ident()
    started, release = Event(), Event()
    submits: list[tuple[int, dict[str, Any]]] = []
    clocks: list[int] = []
    drained: list[int] = []

    class Bridge:
        def submit_command_fb(self, packet: bytes) -> None:
            submits.append((get_ident(), dict(Wb3dWireCodec.decode_envelope(packet).data)))
            if len(submits) == 1:
                started.set()
                release.wait(timeout=5)

        def publish_programme_clock(self, *args: Any) -> None:
            clocks.append(get_ident())

        def close(self) -> None:
            return None

    with ScenarioHarness(load_builtins=False, initial_document=_device("first")) as h:
        native = Dx12Render3DHost(bridge=Bridge(), headless=True)
        driver = MainWindowRuntimeDriver(SimpleNamespace(render3d=native, session=h.ctx.session))
        driver.stage_drained.connect(lambda: drained.append(get_ident()))
        try:
            assert started.wait(timeout=5)
            assert driver.scene_pending
            assert submits[0][0] != main
            models = json.loads(submits[0][1]["rig_models_json"])
            assert models["instances"][0]["fixture"] == 0
            assert models["instances"][0]["asset"] == "authored_rgbw_lamp_v1"
            driver.suspend_stage()
            h.ctx.session.new_project(document=_device("latest"))
            assert not drained
            release.set()
            _drain(driver, gui)
            assert drained == [main]
            assert len(submits) == 1
            assert not clocks
            driver.resume_stage()
            _drain(driver, gui)
            assert submits[1][0] != main
            assert submits[1][1]["fixtures"][0]["id"] == "latest"
            assert clocks == [main]
            h.ctx.session.new_project()
            assert not driver.scene_pending
            assert submits[2][0] == main
            assert not submits[2][1]["fixtures"]
        finally:
            release.set()
            driver.stop()
            native.close()


def test_small_fake_renderer_keeps_its_thread_affinity(gui: Any) -> None:
    with ScenarioHarness(load_builtins=False, initial_document=_device("fake")) as h:
        driver = MainWindowRuntimeDriver(h.ctx)
        try:
            assert not driver.scene_pending
            (packet,) = h.render3d.submitted_commands_fb
            assert Wb3dWireCodec.decode_envelope(packet).data["rig_models_json"]
            doc = h.ctx.session.document
            binding = {"fixture_id": "fake", "asset_id": "authored_winch_tube_v1"}
            env = Environment3DDoc(extra={"whole_rigs": {"bindings": [binding]}})
            updated = msgspec.structs.replace(doc, substores=ProjectSubstores(engine3d_state=env))
            h.ctx.session.new_project(document=updated)
            new_packet = h.render3d.submitted_commands_fb[-1]
            models = Wb3dWireCodec.decode_envelope(new_packet).data["rig_models_json"]
            assert json.loads(models)["instances"][0]["asset"] == binding["asset_id"]
        finally:
            driver.stop()
