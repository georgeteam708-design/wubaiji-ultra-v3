"""The Godot studio and Qt editor share a fixed catalogue and process exit codes."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import Mock, call

import pytest
from PySide6.QtCore import QObject, QProcess
from tools.stage_content import build_studio

from wubaiji.app import parse_args
from wubaiji.domain.enums import UiMode
from wubaiji.domain.project import ProjectDocument
from wubaiji.ui.panels.patch import register_panels
from wubaiji.ui.shell import _godot_player, _world_workspace
from wubaiji.ui.shell._godot_player import StagePlayer, focus_editor, player_command, studio_routes
from wubaiji.ui.shell.registry import (
    CLASSIC_LAYOUT_IDS,
    MINIMAL_WORKSPACE_ID,
    PANEL_SPECS,
    WORKSPACE_LAYOUT_SPECS,
    WorkspaceRegistry,
)

pytestmark = pytest.mark.unit


def test_studio_catalogue_round_trips_all_layouts_and_panels(tmp_path: Path) -> None:
    rows = studio_routes()
    keys = [*WORKSPACE_LAYOUT_SPECS, *(panel.panel_id for panel in PANEL_SPECS), "channel_controller"]
    assert [row["id"] for row in rows] == keys
    assert len(set(keys)) == len(rows)
    assert [row["code"] for row in rows] == list(range(20, 20 + len(rows)))
    build_studio(tmp_path)
    catalogue = json.loads((tmp_path / "studio.json").read_bytes())
    registry = WorkspaceRegistry()
    assert "channel_controller" in register_panels(registry)
    direct = registry.get_spec("channel_controller")
    patch = registry.get_spec("patch")
    assert patch is not None
    assert direct is not None
    assert registry.has_plugin_widget(direct.panel_id)
    assert catalogue[-1] == {
        "code": 52,
        "id": direct.panel_id,
        "name": direct.title,
        "icon": direct.icon_name,
        "group": patch.catalog_group,
    }
    for entry, row in zip(catalogue, rows, strict=True):
        icon = entry.pop("icon")
        assert (tmp_path / "icons" / f"{icon}.svg").is_file()
        assert entry == row
        assert str(row["name"]).strip()
        assert str(row["group"]).strip()
        key = str(row["id"])
        if key in WORKSPACE_LAYOUT_SPECS:
            assert row["group"] == "工作区"
            args = parse_args(["--workspace", key])
            assert args.ui_mode == WORKSPACE_LAYOUT_SPECS[key].ui_mode
            assert args.focus_panel is None
        else:
            assert row["group"] != "工作区"
            args = parse_args(["--workspace", "arrangement", "--focus-panel", key, "--project", "泉 水.dmxt"])
            assert args.focus_panel == key
            assert args.workspace == "arrangement"
            assert args.ui_mode == UiMode.CLASSIC
            assert args.project == "泉 水.dmxt"


@pytest.mark.parametrize("value", ["unknown", "arrangement", "../timeline"])
def test_focus_option_rejects_anything_but_a_registered_panel(value: str) -> None:
    with pytest.raises(SystemExit) as error:
        parse_args(["--focus-panel", value])
    assert error.value.code == 2


def test_panel_focus_preserves_the_current_host(monkeypatch: pytest.MonkeyPatch) -> None:
    dispatch = Mock()
    monkeypatch.setattr(_world_workspace, "dispatch_panel", dispatch)
    window = Mock()
    panels = [*(spec.panel_id for spec in PANEL_SPECS), "channel_controller"]
    for active in (True, False):
        window.world.active = active
        for panel in panels:
            focus_editor(window, panel)
        focus_editor(window, "../unknown")
    assert dispatch.call_args_list == [call(window.world, f"panel.{pid}", pid) for pid in panels]
    assert window.dock_host.focus_panel.call_args_list == [call(pid) for pid in panels]
    window.world.enter.assert_not_called()
    window.activate_classic_workspace.assert_not_called()


@pytest.mark.parametrize("active", [True, False])
def test_missing_controller_plugin_is_not_opened_as_a_placeholder(active: bool) -> None:
    window = Mock(registry=WorkspaceRegistry())
    window.world.active = active
    assert not focus_editor(window, "channel_controller")
    window.dock_host.focus_panel.assert_not_called()
    window.world.show_tool.assert_not_called()


@pytest.mark.parametrize("active", [True, False])
def test_workspaces_route_to_stage_or_dock_host(active: bool) -> None:
    window = Mock()
    world = window.world
    world.active = active
    world.enter.side_effect = lambda: setattr(world, "active", True)
    world.commands = {f"workspace.{key}": Mock() for key in WORKSPACE_LAYOUT_SPECS}
    for key in CLASSIC_LAYOUT_IDS:
        focus_editor(window, key)
        command = world.commands[f"workspace.{key}"]
        if active:
            command.assert_called_once_with()
            world.set_engineering.assert_called_with(True)
            window.activate_classic_workspace.assert_not_called()
        else:
            window.activate_classic_workspace.assert_called_with(key)
            command.assert_not_called()
    focus_editor(window, MINIMAL_WORKSPACE_ID)
    if not active:
        world.enter.assert_called_once_with()
    world.set_engineering.assert_called_with(False)
    world.commands[f"workspace.{MINIMAL_WORKSPACE_ID}"].assert_called_once_with()


def test_minimal_workspace_falls_back_if_the_viewport_cannot_enter() -> None:
    window = Mock()
    window.world.active = False
    focus_editor(window, MINIMAL_WORKSPACE_ID)
    window.world.enter.assert_called_once_with()
    window.world.set_engineering.assert_not_called()
    window.switch_ui_mode.assert_called_once_with(UiMode.MINIMAL)


@pytest.mark.parametrize("exit_path", ["export", "start", "normal", "crash"])
def test_snapshot_released_on_every_terminal_path(exit_path: str) -> None:
    owner: Any = QObject()
    owner.show_status_message = Mock()
    player = StagePlayer(owner)
    job = _godot_player._Export(Mock(document=ProjectDocument(), file_path=None))
    player.job = job
    job.path.write_text("{}", encoding="utf8")
    if exit_path == "export":
        player.start("导出失败")
    elif exit_path == "start":
        player.failed(QProcess.ProcessError.FailedToStart)
    elif exit_path == "crash":
        player.failed(QProcess.ProcessError.Crashed)
        assert job.path.exists()
        player.finished(1, QProcess.ExitStatus.CrashExit)
    else:
        player.finished(0, QProcess.ExitStatus.NormalExit)
    assert player.job is None
    # The local reference to job prevents a misleading GC-only success.
    assert not job.path.parent.exists()
    assert owner.show_status_message.call_count == int(exit_path != "normal")


def test_linked_player_only_focuses_on_normal_registered_exit_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    focus = Mock()
    monkeypatch.setattr(_godot_player, "focus_editor", focus)
    player = Mock()
    player.window.isMinimized.return_value = True
    normal = QProcess.ExitStatus.NormalExit
    for route in studio_routes():
        StagePlayer.finished(player, int(route["code"]), normal)
        focus.assert_called_with(player.window, route["id"])
    assert player.window.activateWindow.call_count == len(studio_routes())
    assert player.window.showNormal.call_count == len(studio_routes())
    focus.reset_mock()
    StagePlayer.finished(player, 0, normal)
    player.window.show_status_message.assert_not_called()
    StagePlayer.finished(player, 1, normal)
    StagePlayer.finished(player, 20, QProcess.ExitStatus.CrashExit)
    assert player.window.show_status_message.call_count == 2
    focus.assert_not_called()


def test_release_launch_targets_only_the_sibling_player(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "工作台" / "editor.exe"))
    unrelated = tmp_path / "developer.exe"
    unrelated.touch()
    monkeypatch.setenv("WUBAIJI_GODOT", str(unrelated))
    assert player_command() is None
    target = tmp_path / "StagePlayer" / "StagePlayer.exe"
    target.parent.mkdir()
    target.touch()
    assert player_command() == (target, [])


def test_source_launch_requires_built_content_and_an_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = tmp_path / "src" / "wubaiji" / "ui" / "shell" / "_godot_player.py"
    project = tmp_path / "game"
    exe = tmp_path / "local engine.exe"
    exe.touch()
    monkeypatch.setattr(_godot_player, "__file__", str(module))
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setenv("WUBAIJI_GODOT", str(exe))
    assert player_command() is None
    (project / "content").mkdir(parents=True)
    (project / "content" / "demo.json").touch()
    assert player_command() == (exe, ["--path", str(project)])
    monkeypatch.delenv("WUBAIJI_GODOT")
    monkeypatch.setattr(_godot_player.shutil, "which", lambda _name: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert player_command() is None
    installed = tmp_path / "Programs" / "Godot" / "stable" / "Godot_stable_win64.exe"
    installed.parent.mkdir(parents=True)
    installed.touch()
    assert player_command() == (installed, ["--path", str(project)])
