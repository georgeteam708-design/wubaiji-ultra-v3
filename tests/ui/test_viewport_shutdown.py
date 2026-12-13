"""MainWindow must quiesce native resize calls before restoring the dock layout."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication
from tests.harness import ScenarioHarness

from wubaiji.app import discover_and_register_panels
from wubaiji.ui.shell.main_window import MainWindow
from wubaiji.ui.shell.registry import WorkspaceRegistry

pytestmark = pytest.mark.gui


def test_shutdown_hides_before_reparent_without_resizing(gui: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    with ScenarioHarness() as harness:
        registry = WorkspaceRegistry()
        discover_and_register_panels(registry, harness.ctx)
        window = MainWindow(harness.ctx, registry=registry)
        try:
            window.world.enter()
            window.show()
            gui.processEvents()
            view = window.dx12_viewport
            assert view is not None
            assert window.world.active
            calls: list[tuple[int, int, float, bool, bool]] = []

            def record(w: int, h: int, dpr: float, *, visible: bool) -> None:
                calls.append((w, h, dpr, visible, window.world.active))

            monkeypatch.setattr(harness.render3d, "configure_viewport", record)
            window.shutdown()
            assert not window.world.active
            window.shutdown()
            view.close_viewport()
            window.close()
            gui.processEvents()
            assert len(calls) == 1
            w, h, dpr, visible, world_active = calls[0]
            assert (w, h) == (0, 0)
            assert dpr > 0
            assert not visible
            assert world_active
        finally:
            window.shutdown()
            window.close()
            window.deleteLater()
            gui.processEvents()
