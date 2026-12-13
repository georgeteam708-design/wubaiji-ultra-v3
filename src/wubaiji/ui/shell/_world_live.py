"""Short-lived command rows backed by the existing workspace toolbar controls."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, QSignalBlocker
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QToolButton

from wubaiji.application.project_session import TOPIC_PROJECT_CHANGED
from wubaiji.ui.theme.icons import load_tabler_icon

from .toolbar import AUDIO_SOURCE_BUTTONS, WorkspaceToolBar

if TYPE_CHECKING:
    from .main_window import MainWindow


class LiveAction(QAction):
    """The original button owns the state, exclusivity and application callbacks."""

    def __init__(
        self, menu: QMenu, key: str, label: str, icon: str, button: QToolButton, *, radio: bool = False
    ) -> None:
        super().__init__(load_tabler_icon(icon, size=20), label, menu)
        self.setObjectName("worldLive_" + key)
        self.radio = radio
        self._source = button
        self.setCheckable(True)
        self.setChecked(button.isChecked())
        self.setEnabled(button.isEnabled())
        button.toggled.connect(self.setChecked)
        button.installEventFilter(self)
        self.triggered.connect(self._apply)
        menu.addAction(self)

    @property
    def status(self) -> str:
        if self.radio:
            return "已选中" if self.isChecked() else "未选中"
        return "已开启" if self.isChecked() else "已关闭"

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is self._source and event.type() == QEvent.Type.EnabledChange:
            self.setEnabled(self._source.isEnabled())
        return False

    def _apply(self) -> None:
        # Reselecting an audio source must not restart capture.
        if self._source.isEnabled() and not (self.radio and self._source.isChecked()):
            self._source.click()
        self.setChecked(self._source.isChecked())


def _bind_linker(menu: QMenu, window: MainWindow) -> None:
    toolbar = window.workspace_bar
    linker = toolbar.linker_control_button

    def refresh(_payload: object = None) -> None:
        # Read the latest revision even if multiple undo/redo events have been queued.
        enabled = window.ctx.session.document.substores.processor_state.enabled
        if linker.isChecked() != enabled:
            # Refresh the hidden toolbar's own visuals without dispatching a command.
            with QSignalBlocker(toolbar):
                linker.setChecked(enabled)

    refresh()
    unsubscribe = window.event_bridge.subscribe(TOPIC_PROJECT_CHANGED, refresh)
    menu.destroyed.connect(unsubscribe)
    LiveAction(menu, "linker", "通道关联器", "link", linker)


def add_live_controls(menu: QMenu, category: str, window: MainWindow) -> None:
    toolbar = window.workspace_bar
    if not isinstance(toolbar, WorkspaceToolBar):
        return
    if category == "音乐":
        menu.addSeparator()
        for key, _, icon, label, _, _ in AUDIO_SOURCE_BUTTONS:
            source = toolbar.findChild(QToolButton, "workspace_audio_" + key)
            if source is not None:
                LiveAction(menu, key, label + "音源", icon, source, radio=True)
    elif category == "控制":
        menu.addSeparator()
        LiveAction(menu, "light", "灯光输出", "bulb", toolbar.light_control_button)
        _bind_linker(menu, window)
