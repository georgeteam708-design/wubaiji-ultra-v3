"""Opt-in Windows integration. WUBAIJI_GODOT points to the local editor build."""

from __future__ import annotations

import ctypes
import os
import sys
from collections.abc import Iterator
from ctypes import wintypes
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QProcess
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot
from tests.harness import ScenarioHarness

from wubaiji.app import discover_and_register_panels
from wubaiji.application.commands import SetMarkersCommand
from wubaiji.domain.timeline import TimelineMarker
from wubaiji.infrastructure.godot_stage import export_preview
from wubaiji.ui.shell._godot_player import StagePlayer, _Export, player_command, studio_routes
from wubaiji.ui.shell._world_sheet import VIEW_PANELS
from wubaiji.ui.shell.main_window import MainWindow
from wubaiji.ui.shell.registry import STUDIO_PANEL_SPECS, WorkspaceRegistry

pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(sys.platform != "win32" or not os.getenv("WUBAIJI_GODOT"), reason="Windows Godot SDK required"),
]


@pytest.fixture(params=[True, False], ids=["stage", "classic"])
def stage(
    gui: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[MainWindow]:
    assert gui.platformName() == "windows"
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    with ScenarioHarness(load_builtins=False) as harness:
        registry = WorkspaceRegistry()
        discover_and_register_panels(registry, harness.ctx)
        window = MainWindow(harness.ctx, registry=registry)
        try:
            if request.param:
                window.world.enter()
            window.show()
            gui.processEvents()
            yield window
            assert not harness.sent_dmx_frames()
        finally:
            window.shutdown()
            window.close()
            window.deleteLater()
            gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            gui.processEvents()


def _rect(handle: int) -> tuple[int, int, int, int]:
    box = wintypes.RECT()
    assert ctypes.windll.user32.IsWindowVisible(wintypes.HWND(handle))
    assert ctypes.windll.user32.GetWindowRect(wintypes.HWND(handle), ctypes.byref(box))
    return box.left, box.top, box.right, box.bottom


def test_game_keeps_dirty_stage_and_embeds_real_window(stage: MainWindow, tmp_path: Path, qtbot: QtBot) -> None:
    command = player_command()
    assert command is not None
    engine, options = command
    script = Path(__file__).parents[1] / "godot" / "test_stage_live_bridge.gd"
    player = StagePlayer(stage)
    job = player.job = _Export(stage.ctx.session)
    export_preview(job.session_document, job.path)
    log = tmp_path / "godot.log"
    player.args = [*options, "--audio-driver", "Dummy", "--max-fps", "30", "--script", str(script)]
    child = player.child
    child.setWorkingDirectory(str(engine.parent))
    child.setProgram(str(engine))
    child.setStandardErrorFile("")
    child.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
    child.setStandardOutputFile(str(log))
    expected = [str(r["id"]) for r in studio_routes()]
    seen: list[str] = []
    embedded: list[bool] = []
    inline: list[bool] = []
    editors: list[str] = []

    def aligned() -> None:
        host = player.host
        assert host is not None
        assert _rect(host.handle) == _rect(int(host.container.winId()))

    def routed(route: str) -> None:
        seen.append(route)
        host = player.host
        if host is None:
            return
        embedded.append(ctypes.windll.user32.GetWindow(wintypes.HWND(host.handle), 4) == int(stage.winId()))
        if not stage.world.active:
            inline.append(not host.isVisible() and stage.dock_host.active_layout_id == route)
        elif route not in VIEW_PANELS:
            inline.append(host.isVisible() and host.geometry().bottom() < stage.world.frame.y())
            panel = stage.dock_host.panel_widget(route)
            if (
                panel is not None
                and panel.isVisible()
                and stage.world.tool == route
                and stage.registry.has_plugin_widget(route)
            ):
                editors.append(route)

    try:
        player.start("")
        assert player.link is not None
        player.link.requested.connect(routed)
        qtbot.waitUntil(lambda: seen == expected or player.job is None, timeout=45000)
        assert seen == expected, log.read_text(encoding="utf-8", errors="replace")
        qtbot.waitUntil(aligned, timeout=4000)
        host = player.host
        assert host is not None
        pid = child.processId()
        player.launch()
        assert host.full
        assert host.isVisible()
        assert player.job is job
        assert child.processId() == pid
        stage.resize(1250, 765)
        stage.ctx.commands.execute(SetMarkersCommand((TimelineMarker(0.4, "保留工作台更改"),)))
        qtbot.waitUntil(lambda: "旧预览" in host._notice.text(), timeout=2000)
        assert not player.current()
        assert host._notice.isVisible()
        qtbot.waitUntil(aligned, timeout=4000)
        # The owner's close first goes through Godot's regular leave flow.
        # MainWindow must stay alive, with its unsaved local change.
        with qtbot.waitSignal(child.finished, timeout=10000):
            assert not stage.close()
        errors = log.read_text(encoding="utf-8", errors="replace")
        assert child.state() == QProcess.ProcessState.NotRunning, errors
        assert child.exitCode() == 0, errors
        assert child.exitStatus() == QProcess.ExitStatus.NormalExit, errors
        assert "SCRIPT ERROR" not in errors
        assert len(embedded) == len(seen)
        assert all(embedded)
        assert inline
        assert all(inline)
        assert editors == [p.panel_id for p in STUDIO_PANEL_SPECS if p.panel_id not in VIEW_PANELS]
        assert stage.ctx.session.document.markers == (TimelineMarker(0.4, "保留工作台更改"),)
        assert player.job is player.host is player.link is None
        assert stage.isVisible()
        assert stage.dx12_viewport is not None
        assert stage.dx12_viewport.surface.isVisible()
        assert not job.path.exists()
    finally:
        if child.state() != QProcess.ProcessState.NotRunning:
            child.kill()
            child.waitForFinished(5000)
        player._release_job()
