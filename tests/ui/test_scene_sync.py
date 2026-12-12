"""Real Qt event delivery with an in-memory renderer and no network transport."""

from __future__ import annotations

import time
from threading import Event, get_ident
from types import SimpleNamespace
from typing import Any

import msgspec
import pytest
from PySide6.QtCore import QEvent, QObject
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import Environment3DDoc, ProjectSubstores
from wubaiji.infrastructure._wb3d_wire import Wb3dWireCodec
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost
from wubaiji.ui.shell._runtime_driver import MainWindowRuntimeDriver

pytestmark = pytest.mark.gui


def _show(count: int, prefix: str = "fx") -> ProjectDocument:
    return ProjectDocument(
        fixture_profiles=(FixtureProfile(id="p", channels=("pump",)),),
        fixtures=tuple(
            FixtureInstance(id=f"{prefix}{i}", def_id="p", universe=1, start_channel=i + 1) for i in range(count)
        ),
    )


def _wait(driver: MainWindowRuntimeDriver, gui: Any) -> None:
    deadline = time.monotonic() + 10
    while driver.scene_pending and time.monotonic() < deadline:
        gui.processEvents()
        time.sleep(0.005)
    assert not driver.scene_pending


def test_scene_follows_middle_fixture_and_pose_without_rebuilding_on_unrelated_edits(gui: Any) -> None:
    doc = _show(3)
    with ScenarioHarness(load_builtins=False, initial_document=doc) as h:
        driver = MainWindowRuntimeDriver(h.ctx)
        try:
            commands = h.render3d.submitted_commands_fb
            assert len(commands) == 1
            h.ctx.session.new_project(document=msgspec.structs.replace(doc, revision=2))
            assert len(commands) == 1
            a, b, c = doc.fixtures
            moved = msgspec.structs.replace(doc, fixtures=(a, msgspec.structs.replace(b, start_channel=18), c))
            h.ctx.session.new_project(document=moved)
            assert Wb3dWireCodec.decode_envelope(commands[-1]).data["fixtures"][1]["base_offset"] == 17
            env = Environment3DDoc(owned_positions={b.id: (3, 2, 1)}, owned_orientations={b.id: (0, 45, 0)})
            pose = msgspec.structs.replace(moved, substores=ProjectSubstores(engine3d_state=env))
            h.ctx.session.new_project(document=pose)
            entry = Wb3dWireCodec.decode_envelope(commands[-1]).data["fixtures"][1]
            assert entry["anchor"] == (3, 2, 1)
            assert entry["rotation_deg"] == (0, 45, 0)
            assert len(commands) == 3
        finally:
            driver.stop()


def test_scene_coalesces_large_shows_and_drops_stale_results(gui: Any) -> None:
    with ScenarioHarness(load_builtins=False, initial_document=_show(128)) as h:
        driver = MainWindowRuntimeDriver(h.ctx)
        try:
            assert driver.scene_pending
            h.ctx.session.new_project(document=_show(64, "skip"))
            h.ctx.session.new_project(document=_show(72, "latest"))
            driver.tick(dt_s=0.025)
            assert not h.render3d.pushed_dmx
            _wait(driver, gui)
            (command,) = h.render3d.submitted_commands_fb
            scene = Wb3dWireCodec.decode_envelope(command).data
            assert len(scene["fixtures"]) == 72
            assert scene["fixtures"][0]["id"] == "latest0"
            assert scene["generation"] == driver.scene_generation
            h.ctx.session.new_project()
            assert not Wb3dWireCodec.decode_envelope(h.render3d.submitted_commands_fb[-1]).data["fixtures"]
        finally:
            driver.stop()


def test_stopping_driver_never_submits_pending_scene(gui: Any) -> None:
    with ScenarioHarness(load_builtins=False, initial_document=_show(64)) as h:
        driver = MainWindowRuntimeDriver(h.ctx)
        h.ctx.session.new_project(document=_show(65))
        driver.stop()
        _wait(driver, gui)
        assert not h.render3d.submitted_commands_fb
        assert not h.render3d.published_clocks


def test_parent_destruction_during_session_notification_detaches_scene_sync(gui: Any) -> None:
    with ScenarioHarness(load_builtins=False, initial_document=_show(64)) as h:
        parent = QObject()

        def destroy_parent(_doc: ProjectDocument) -> None:
            parent.deleteLater()
            gui.sendPostedEvents(parent, QEvent.Type.DeferredDelete)

        # This callback runs after the session has already copied the listener list.
        unsubscribe = h.ctx.session.subscribe_changes(destroy_parent)
        driver = MainWindowRuntimeDriver(h.ctx, parent=parent)
        assert driver.scene_pending
        received: list[ProjectDocument] = []
        h.ctx.session.subscribe_changes(received.append)
        h.ctx.session.new_project()
        unsubscribe()
        h.ctx.session.new_project(document=_show(1))
        gui.processEvents()
        assert len(received) == 2
        assert not driver.is_running
        assert not driver.scene_pending
        assert not h.render3d.submitted_commands_fb
        assert not h.render3d.published_clocks
        driver.stop()


def test_dormant_native_host_defers_scene_until_bridge_activation(gui: Any) -> None:
    commands: list[bytes] = []
    bridge = SimpleNamespace(
        submit_command_fb=commands.append, publish_programme_clock=lambda *args: None, close=lambda: None
    )
    with ScenarioHarness(load_builtins=False, initial_document=_show(128)) as h:
        dormant = Dx12Render3DHost(eager_bridge=False)
        active = Dx12Render3DHost(bridge=bridge, headless=True)
        ctx = SimpleNamespace(render3d=dormant, session=h.ctx.session)
        driver = MainWindowRuntimeDriver(ctx)
        try:
            assert not driver.scene_pending
            h.ctx.session.new_project(document=_show(96, "latest"))
            assert driver.scene_generation == 0
            ctx.render3d = active
            assert driver.sync_scene_now()
            _wait(driver, gui)
            (command,) = commands
            scene = Wb3dWireCodec.decode_envelope(command).data
            assert len(scene["fixtures"]) == 96
            assert scene["fixtures"][0]["id"] == "latest0"
        finally:
            driver.stop()
            dormant.close()
            active.close()


def test_native_upload_runs_outside_gui_and_keeps_clock_on_main_thread(gui: Any) -> None:
    main_thread = get_ident()
    started, release = Event(), Event()
    calls: list[tuple[str, int]] = []

    class Bridge:
        def submit_command_fb(self, payload: bytes) -> None:
            calls.append(("upload", get_ident()))
            started.set()
            release.wait(timeout=5)

        def publish_programme_clock(self, *args: Any) -> None:
            calls.append(("clock", get_ident()))

        def close(self) -> None:
            return None

    with ScenarioHarness(load_builtins=False, initial_document=_show(128)) as h:
        host = Dx12Render3DHost(bridge=Bridge())
        driver = MainWindowRuntimeDriver(SimpleNamespace(render3d=host, session=h.ctx.session))
        try:
            assert started.wait(timeout=5)
            assert driver.scene_pending
            driver.tick(dt_s=0.025)
            assert len(calls) == 1
            assert calls[0][0] == "upload"
            assert calls[0][1] != main_thread
            release.set()
            _wait(driver, gui)
            assert calls[1:] == [("clock", main_thread)]
        finally:
            release.set()
            driver.stop()
            host.close()


def test_objects_follow_edits_and_clear_on_new_project_without_rebuilding_fixture_data(gui: Any) -> None:
    doc = _show(4)
    with ScenarioHarness(load_builtins=False, initial_document=doc) as h:
        driver = MainWindowRuntimeDriver(h.ctx)
        try:
            commands = h.render3d.submitted_commands_fb
            assert len(commands) == 1
            env = Environment3DDoc(scene_assets=({"component": "wall", "id": "wall-1"},))
            placed = msgspec.structs.replace(doc, substores=ProjectSubstores(engine3d_state=env))
            h.ctx.session.new_project(document=placed)
            _wait(driver, gui)
            assert len(commands) == 3
            assert b"wall-1" in commands[-1]
            assert b"fx0" not in commands[-1]
            h.ctx.session.new_project(document=msgspec.structs.replace(placed, revision=12))
            assert not driver.scene_pending
            assert len(commands) == 3
            h.ctx.session.new_project(document=doc)
            _wait(driver, gui)
            assert len(commands) == 4
            assert b"wall-1" not in commands[-1]
            assert not h.dmx.sent_frames
        finally:
            driver.stop()
