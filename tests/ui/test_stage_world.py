"""Stage preview, committed map changes and shared dock ownership in a real window."""

from __future__ import annotations

import time
from collections.abc import Iterator

import msgspec
import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QToolButton
from tests.harness import ScenarioHarness

from wubaiji.app import discover_and_register_panels
from wubaiji.infrastructure.world_environments import WORLDS
from wubaiji.infrastructure.world_maps import world_key
from wubaiji.ui.shell.main_window import MainWindow
from wubaiji.ui.shell.registry import WorkspaceRegistry

pytestmark = pytest.mark.gui


@pytest.fixture
def stage(gui: QApplication) -> Iterator[tuple[ScenarioHarness, MainWindow]]:
    with ScenarioHarness() as harness:
        registry = WorkspaceRegistry()
        discover_and_register_panels(registry, harness.ctx)
        window = MainWindow(harness.ctx, registry=registry)
        try:
            yield harness, window
        finally:
            window.shutdown()
            window.close()
            window.deleteLater()
            gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            gui.processEvents()


def _finish_preview(window: MainWindow) -> None:
    # The launch preview starts on the first posted event and builds on a worker.
    QApplication.processEvents()
    deadline = time.monotonic() + 5
    while window.runtime_driver.scene_pending and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.002)
    assert not window.runtime_driver.scene_pending


def test_home_preview_is_ephemeral_and_commit_is_one_undo(stage: tuple[ScenarioHarness, MainWindow]) -> None:
    harness, window = stage
    ctx = harness.ctx
    source = ctx.session.document
    baseline = harness.render3d.environment_state["solar_hour"]
    world = window.world
    world.enter(home=True, fresh=True)
    window.show()
    _finish_preview(window)
    assert world.home.isVisible()
    assert world.home.key == WORLDS[0].key
    assert world.orbit.active
    assert harness.render3d.environment_state["solar_hour"] == pytest.approx(baseline)
    revision = window.runtime_driver.scene_generation
    assert ctx.session.document is source
    assert not ctx.session.is_dirty

    world.home.next.click()
    _finish_preview(window)
    assert world.home.key == WORLDS[1].key
    assert window.runtime_driver.scene_generation == revision
    assert harness.render3d.environment_state["solar_hour"] == pytest.approx(baseline)
    assert ctx.session.document is source
    assert not ctx.commands.can_undo()

    world.home.start.click()
    assert not world.home.isVisible()
    assert not world.orbit.active
    assert world.palette_bar.isVisible()
    assert world_key(ctx.session.document) == WORLDS[1].key
    assert ctx.session.is_dirty
    world.top_keys["undo"].click()
    _finish_preview(window)
    # Undo advances the session revision while restoring the original content.
    assert ctx.session.document == msgspec.structs.replace(source, revision=ctx.session.document.revision)
    assert not ctx.commands.can_undo()
    assert not ctx.session.is_dirty
    assert harness.render3d.environment_state["solar_hour"] == pytest.approx(baseline)
    world.top_keys["redo"].click()
    _finish_preview(window)
    assert world_key(ctx.session.document) == WORLDS[1].key
    assert harness.render3d.environment_state["solar_hour"] == pytest.approx(WORLDS[1].hour)
    assert not harness.sent_dmx_frames()


def test_engineering_entry_reuses_viewport_and_restores_live_docks(stage: tuple[ScenarioHarness, MainWindow]) -> None:
    harness, window = stage
    source = harness.ctx.session.document
    viewport = window.dx12_viewport
    assert viewport is not None
    world = window.world
    host = window.dock_host
    view_dock = host.ensure_panel_dock("scene3d_view")
    world.enter(home=True, fresh=True)
    window.show()
    _finish_preview(window)
    world.home.engineering.click()
    _finish_preview(window)
    assert world.active
    assert world.engineering
    assert world.home.isHidden()
    assert not window.workspace_bar.isVisible()
    assert viewport.parentWidget() is world
    assert world.production.isVisible() == (world.content_left > 116)
    world.commands["workspace.arrangement"]()
    assert world.tool == "timeline"
    assert world.sheet is not None
    live = world.sheet.widget
    for enabled in (False, True, False):
        world.top_keys["exit"].click()
        QApplication.processEvents()
        assert world.active
        assert world.engineering == enabled
        assert world.sheet_scroll.widget() is live
        assert viewport.parentWidget() is world
        assert not window.workspace_bar.isVisible()
    world.leave()
    assert not world.active
    assert window.workspace_bar.isVisible()
    assert not window.panel_bar.isVisible()
    assert view_dock.widget() is viewport
    assert harness.ctx.session.document is source
    assert not harness.ctx.commands.can_undo()

    entry = window.workspace_bar.findChild(QToolButton, "workspace_world_btn")
    assert entry is not None
    library = host.ensure_panel_dock("scene3d_library")
    timeline = host.ensure_panel_dock("timeline")
    original_library, original_stack = library.widget(), timeline.widget()
    for _ in range(2):
        entry.click()
        assert world.active
        assert not window.workspace_bar.isVisible()
        assert viewport.parentWidget() is world
        world.show_tool("scene3d_library")
        assert world.sheet_scroll.widget() is original_library
        world.show_tool("timeline")
        assert library.widget() is original_library
        assert world.sheet_scroll.widget() is original_stack
        assert world.tool == "timeline"
        world.leave()
        QApplication.processEvents()
        assert not world.active
        assert world.sheet_scroll.widget() is None
        assert timeline.widget() is original_stack
        assert view_dock.widget() is viewport
        assert window.workspace_bar.isVisible()
        assert host.manager.isVisible()
    assert harness.ctx.session.document is source
    assert not harness.sent_dmx_frames()


def test_stale_preview_cannot_write_to_a_replacement_project(stage: tuple[ScenarioHarness, MainWindow]) -> None:
    harness, window = stage
    world = window.world
    world.enter(home=True, fresh=True)
    window.show()
    _finish_preview(window)
    world.home.next.click()
    replacement = harness.ctx.session.new_project("replacement")
    world.home.start.click()
    _finish_preview(window)
    assert world.home.isVisible()
    assert world.home.key == ""
    assert harness.ctx.session.document is replacement
    assert not harness.ctx.session.is_dirty
    assert not harness.ctx.commands.can_undo()


@pytest.mark.parametrize("open_sheet", [False, True])
def test_shutdown_releases_borrowed_panels_and_ignores_late_preview(
    stage: tuple[ScenarioHarness, MainWindow], open_sheet: bool
) -> None:
    harness, window = stage
    world = window.world
    window.show()
    world.enter(home=True, fresh=True)
    if open_sheet:
        world.show_tool("timeline")
        assert world.sheet is not None
    # Close before the queued initial preview has a chance to run.
    assert window.close()
    count = len(harness.render3d.submitted_commands_fb)
    QApplication.processEvents()
    assert not world.active
    assert world.dock is None
    assert world.sheet is None
    assert not window.runtime_driver.is_running
    assert len(harness.render3d.submitted_commands_fb) == count
    assert not harness.sent_dmx_frames()
