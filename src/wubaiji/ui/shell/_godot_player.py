"""Launch a preview once and route linked editor requests into the current workbench."""

from __future__ import annotations

import logging
import os
import shutil
import sys
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, QProcess, QRunnable, QThreadPool, Signal, Slot
from PySide6.QtWidgets import QApplication, QWidget

from wubaiji.domain.enums import UiMode
from wubaiji.infrastructure.godot_cues import receive_cues
from wubaiji.infrastructure.godot_stage import export_preview

from ._stage_link import StageLink
from .registry import PANEL_SPECS_BY_ID, STUDIO_PANEL_SPECS, WORKSPACE_LAYOUT_SPECS

if TYPE_CHECKING:
    from ._stage_embed import StageHost

_LOG = logging.getLogger(__name__)
_STALE = "工作台工程已改变，舞台仍显示旧预览。关闭舞台后可重新生成。"


def studio_routes() -> list[dict[str, str | int]]:
    """Ordered, fixed routes. No command from a document or external file is executed."""
    rows = [
        {"id": spec.layout_id, "group": "工作区", "name": spec.title.split(" (")[0]}
        for spec in WORKSPACE_LAYOUT_SPECS.values()
    ]
    rows.extend({"id": s.panel_id, "group": s.catalog_group or "视图", "name": s.title} for s in STUDIO_PANEL_SPECS)
    return [dict(row, code=i + 20) for i, row in enumerate(rows)]


def focus_editor(window: Any, route: str) -> bool:
    world = window.world
    if route in WORKSPACE_LAYOUT_SPECS:
        classic = WORKSPACE_LAYOUT_SPECS[route].ui_mode == UiMode.CLASSIC
        if not world.active and not classic:
            world.enter()
        if world.active:
            # Engineering changes the overlay. The workspace command also switches
            # the borrowed editor pages, including the three Minimal Studio pages.
            world.set_engineering(classic)
            return world.commands[f"workspace.{route}"]() is not False
        if classic:
            window.activate_classic_workspace(route)
        else:
            window.switch_ui_mode(UiMode.MINIMAL)
        return True
    if any(spec.panel_id == route for spec in STUDIO_PANEL_SPECS):
        if route not in PANEL_SPECS_BY_ID and not window.registry.has_plugin_widget(route):
            return False
        if world.active:
            from ._world_workspace import dispatch_panel

            return dispatch_panel(world, f"panel.{route}", route)
        # Both viewport entries can resolve to the same DX12 widget. Opening
        # another ADS dock for it would detach the canonical StageWorld view.
        if route == "viewer":
            viewport = window.dock_host.panel_widget("scene3d_view")
            if viewport is not None and viewport is window.dx12_viewport:
                route = "scene3d_view"
        return window.dock_host.focus_panel(route)
    return False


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
    if not exe or not Path(exe).is_file():
        return None
    # Godot's console wrapper starts another process. Link to the engine PID itself.
    engine = Path(exe)
    if engine.name.endswith("_console.exe"):
        direct = engine.with_name(engine.name.removesuffix("_console.exe") + ".exe")
        if direct.is_file():
            engine = direct
    return engine, ["--path", str(project)]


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

    def matches(self, session: Any) -> bool:
        return session.document is self.session_document and session.file_path == self.file_path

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
        self.link: StageLink | None = None
        self.host: StageHost | None = None
        self.child = QProcess(self)
        self.child.finished.connect(self.finished)
        self.child.errorOccurred.connect(self.failed)
        self.child.setStandardOutputFile(QProcess.nullDevice())
        self.child.setStandardErrorFile(QProcess.nullDevice())

    def _release_job(self) -> None:
        if self.link is not None:
            self.link.dispose()
            self.link = None
        if self.host is not None:
            self.host.dispose()
            self.host = None
        job, self.job = self.job, None
        if job is not None:
            try:
                job.store.cleanup()
            except OSError:
                _LOG.warning("Could not remove the temporary stage preview", exc_info=True)

    def launch(self) -> None:
        if self.job is not None:
            if self.host is not None:
                self.host.show_stage()
            else:
                self.window.show_status_message("舞台已在运行" if self.current() else _STALE)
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
        if error or not self.current():
            self._release_job()
            self.window.show_status_message(error or "导出期间工程已改变，请重新打开舞台")
            return
        job = self.job
        self.link = StageLink(self.child, tuple(str(r["id"]) for r in studio_routes()))
        self.link.attached.connect(self._attach)
        self.link.requested.connect(self._route)
        live = self.link.arguments(job.ticket)
        options = list(self.args)
        if live and isinstance(self.window, QWidget):
            options.extend(["--wid", str(self.window.winId()), "--windowed", "--single-window"])
        self.child.setArguments(
            [*options, "--", "--linked", "--stage", str(job.path), "--return-id", job.ticket, *live]
        )
        self.child.start()

    def current(self) -> bool:
        return self.job is not None and self.job.matches(self.window.ctx.session)

    @Slot(object)
    def _attach(self, handle: int) -> None:
        if not handle or self.job is None or self.host is not None:
            return
        from ._stage_embed import StageHost

        self.host = StageHost.attach(self.window, handle, self.child.processId(), self.current)
        if self.host is None:
            self.window.show_status_message("舞台已在独立窗口运行")
        else:
            self.window.show_status_message("" if self.current() else _STALE)

    @Slot(str)
    def _route(self, route: str) -> None:
        if self.job is None or route not in {r["id"] for r in studio_routes()}:
            return
        window = self.window
        if QApplication.activeModalWidget() is not None or (window.world.active and not window.world.view.isEnabled()):
            window.show_status_message("请先完成当前对话框")
            return
        if self.host is not None:
            self.host.route_to_editor()
        focused = focus_editor(window, route)
        if self.host is not None:
            self.host.arrange()
        if not focused:
            window.show_status_message("工作台暂时无法打开此工具")
        elif not self.current():
            window.show_status_message(_STALE)

    def failed(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._release_job()
            self.window.show_status_message(self.child.errorString())

    def finished(self, code: int, status: QProcess.ExitStatus) -> None:
        embedded = isinstance(self.host, QWidget)
        if self.job is not None and status == QProcess.ExitStatus.NormalExit and code == 90:
            try:
                if not self.current():
                    raise ValueError("工作台工程已改变，舞台修改未合并")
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
                    if embedded:
                        return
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
