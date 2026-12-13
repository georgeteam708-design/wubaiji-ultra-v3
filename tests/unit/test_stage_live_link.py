"""Only the launch catalogue is routable. Preview deltas belong to one snapshot."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject, QProcess
from tests.harness import ScenarioHarness

from wubaiji.application.commands import SetMarkersCommand
from wubaiji.domain.timeline import TimelineMarker
from wubaiji.ui.shell import _godot_player
from wubaiji.ui.shell._godot_player import StagePlayer, _Export, studio_routes
from wubaiji.ui.shell._stage_link import StageLink

pytestmark = pytest.mark.unit


@pytest.fixture
def linked() -> Iterator[StagePlayer]:
    with ScenarioHarness(load_builtins=False) as harness:
        owner: Any = QObject()
        owner.ctx = harness.ctx
        owner.show_status_message = Mock()
        owner.world = Mock(active=False)
        owner.dock_host = Mock()
        owner.activateWindow = Mock()
        owner.raise_ = Mock()
        player = StagePlayer(owner)
        player.job = _Export(owner.ctx.session)
        try:
            yield player
        finally:
            player._release_job()
        assert not harness.sent_dmx_frames()


def test_player_pipe_only_accepts_exact_ids_after_surface(linked: StagePlayer) -> None:
    ids = tuple(str(item["id"]) for item in studio_routes())
    pipe = StageLink(linked.child, ids)
    frames: list[str] = []
    handles: list[int] = []
    pipe.requested.connect(frames.append)
    pipe.attached.connect(handles.append)
    assert not pipe._receive(b"timeline")
    assert not pipe._receive(b"1" * 100)
    assert pipe._receive(b"7654321")
    for data in (b"90", b"26", b"../timeline", b"timeline ", b"timeline\npatch", b"file.open", b"\xff", b""):
        assert not pipe._receive(data)
    for route in ids:
        assert pipe._receive(route.encode())
    assert handles == [7654321]
    assert frames == list(ids)
    pipe.dispose()


def test_stale_route_does_not_restart_or_overwrite_edits(linked: StagePlayer, monkeypatch: pytest.MonkeyPatch) -> None:
    # The router must defer while a modal owns the editor. Isolate that
    # process-wide Qt state from dialogs created by other GUI tests.
    app = Mock()
    monkeypatch.setattr(_godot_player, "QApplication", app)
    app.activeModalWidget.return_value = linked.window
    linked._route("timeline")
    linked.window.dock_host.focus_panel.assert_not_called()
    assert "对话框" in linked.window.show_status_message.call_args.args[0]
    app.activeModalWidget.return_value = None
    ctx = linked.window.ctx
    source = linked.job
    ctx.commands.execute(SetMarkersCommand((TimelineMarker(1, "工作台"),)))
    changed = ctx.session.document
    assert not linked.current()
    linked._route("file.open")
    linked.window.dock_host.focus_panel.assert_not_called()
    linked._route("timeline")
    linked.window.dock_host.focus_panel.assert_called_once_with("timeline")
    linked.window.activateWindow.assert_not_called()
    linked.window.raise_.assert_not_called()
    assert "旧预览" in linked.window.show_status_message.call_args.args[0]
    assert linked.job is source
    assert ctx.session.document is changed
    linked._release_job()
    linked._route("patch")
    linked.window.dock_host.focus_panel.assert_called_once_with("timeline")


@pytest.mark.parametrize("when", ["start", "commit"])
@pytest.mark.parametrize("change", ["edit", "save_as"])
def test_snapshot_identity_and_saved_location_are_both_required(
    linked: StagePlayer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str, change: str
) -> None:
    merge = Mock()
    monkeypatch.setattr(_godot_player, "receive_cues", merge)
    job = linked.job
    assert job is not None
    ctx = linked.window.ctx
    assert linked.current()
    if change == "edit":
        ctx.commands.execute(SetMarkersCommand((TimelineMarker(2, "改动"),)))
    else:
        ctx.session.mark_saved(str(tmp_path / "副本.dmxt"))
        assert ctx.session.document is job.session_document
    before = ctx.session.document
    if when == "start":
        linked.start("")
    else:
        linked.finished(90, QProcess.ExitStatus.NormalExit)
    merge.assert_not_called()
    assert "已改变" in linked.window.show_status_message.call_args.args[0]
    assert ctx.session.document is before
    assert linked.job is None
    assert not job.path.parent.exists()
    assert linked.child.state() == QProcess.ProcessState.NotRunning
