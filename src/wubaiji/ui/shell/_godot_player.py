"""Launch a document snapshot and resolve explicit editor requests from the child process."""

from __future__ import annotations

import logging
import os
import shutil
import sys
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from PySide6.QtCore import QObject, QProcess, QRunnable, QThreadPool, Signal, Slot

from wubaiji.domain.enums import UiMode
from wubaiji.infrastructure.godot_cues import receive_cues
from wubaiji.infrastructure.godot_stage import export_preview

from .registry import PANEL_SPECS, WORKSPACE_LAYOUT_SPECS

_LOG = logging.getLogger(__name__)


def studio_routes() -> list[dict[str, str | int]]:
    """Ordered, fixed routes. No command from a document or external file is executed."""
    rows = [
        {"id": spec.layout_id, "group": "工作区", "name": spec.title.split(" (")[0]}
        for spec in WORKSPACE_LAYOUT_SPECS.values()
    ]
    rows.extend({"id": s.panel_id, "group": s.catalog_group or "视图", "name": s.title} for s in PANEL_SPECS)
    return [dict(row, code=i + 20) for i, row in enumerate(rows)]


def focus_editor(window: Any, route: str) -> None:
    world = window.world
    if route in WORKSPACE_LAYOUT_SPECS:
        classic = WORKSPACE_LAYOUT_SPECS[route].ui_mode == UiMode.CLASSIC
        if not world.active and not classic:
            world.enter()
        if world.active:
            # Engineering changes the overlay. The workspace command also switches
            # the borrowed editor pages, including the three Minimal Studio pages.
            world.set_engineering(classic)
            world.commands[f"workspace.{route}"]()
        elif classic:
            window.activate_classic_workspace(route)
        else:
            window.switch_ui_mode(UiMode.MINIMAL)
    elif any(spec.panel_id == route for spec in PANEL_SPECS):
        if world.active:
            from ._world_workspace import dispatch_panel

            dispatch_panel(world, f"panel.{route}", route)
        else:
            window.dock_host.focus_panel(route)


def player_command() -> tuple[Path, list[str]] | None:
    package = Path(sys.executable).parent.parent / "StagePlayer/StagePlayer.exe"
    if getattr(sys, "frozen", False):
        return (package, []) if package.is_file() else None
    project = Path(__file__).resolve().parents[4] / "game"
    if not (project / "content/demo.json").is_file():
        return None
    exe = os.environ.get("WUBAIJI_GODOT") or shutil.which("godot")
    if not exe:
        folder = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Godot"
        exe = next((str(p) for p in sorted(folder.glob("*/Godot*_win64.exe"), reverse=True)), None)
    return (Path(exe), ["--path", str(project)]) if exe and Path(exe).is_file() else None


class _Signals(QObject):
    ready = Signal(str)


class _Export(QRunnable):
    def __init__(self, session: Any) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.session_document = session.document
        self.file_path = session.file_path
        self.store = TemporaryDirectory(prefix="wbj-stage-")
        self.path = Path(self.store.name) / "stage.json"
        self.ticket = uuid.uuid4().hex
        self.signals = _Signals()

    def run(self) -> None:
        try:
            export_preview(self.session_document, self.path, project_file=self.file_path)
        except (OSError, ValueError, OverflowError, RuntimeError, TypeError) as exc:
            _LOG.exception("Offline preview failed")
            self.signals.ready.emit(str(exc) or "无法生成舞台预览")
        else:
            self.signals.ready.emit("")


class StagePlayer(QObject):
    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self.window = window
        self.job: _Export | None = None
        self.child = QProcess(self)
        self.child.finished.connect(self.finished)
        self.child.errorOccurred.connect(self.failed)
        self.child.setStandardOutputFile(QProcess.nullDevice())
        self.child.setStandardErrorFile(QProcess.nullDevice())

    def _release_job(self) -> None:
        job, self.job = self.job, None
        if job is not None:
            try:
                job.store.cleanup()
            except OSError:
                _LOG.warning("Could not remove the temporary stage preview", exc_info=True)

    def launch(self) -> None:
        if self.job is not None:
            self.window.show_status_message("舞台已在运行")
            return
        command = player_command()
        if not command:
            self.window.show_status_message("找不到舞台播放器或资源包")
            return
        exe, self.args = command
        self.child.setProgram(str(exe))
        self.child.setWorkingDirectory(str(exe.parent))
        self.job = _Export(self.window.ctx.session)
        self.job.signals.ready.connect(self.start)
        self.window.show_status_message("正在生成演出预览…")
        QThreadPool.globalInstance().start(self.job)

    @Slot(str)
    def start(self, error: str) -> None:
        if not self.job:
            return
        if error:
            self._release_job()
            self.window.show_status_message(error)
            return
        self.child.setArguments(
            [*self.args, "--", "--linked", "--stage", str(self.job.path), "--return-id", self.job.ticket]
        )
        self.child.start()

    def failed(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._release_job()
            self.window.show_status_message(self.child.errorString())

    def finished(self, code: int, status: QProcess.ExitStatus) -> None:
        if self.job is not None and status == QProcess.ExitStatus.NormalExit and code == 90:
            try:
                if self.window.ctx.session.document is not self.job.session_document:
                    raise ValueError("工作台工程已改变，舞台标记未合并")
                receive_cues(self.window.ctx, self.job.ticket)
                code = 21
            except (ValueError, OSError) as exc:
                self.window.show_status_message(str(exc))
                self._release_job()
                return
        self._release_job()
        if status == QProcess.ExitStatus.NormalExit and code == 0:
            return
        if status == QProcess.ExitStatus.NormalExit:
            for item in studio_routes():
                if item["code"] == code:
                    focus_editor(self.window, str(item["id"]))
                    if self.window.isMinimized():
                        self.window.showNormal()
                    self.window.raise_()
                    self.window.activateWindow()
                    return
        self.window.show_status_message("舞台播放器异常退出")


def open_stage_player(window: Any) -> None:
    player = window.findChild(StagePlayer)
    if player is None:
        player = StagePlayer(window)
    player.launch()
