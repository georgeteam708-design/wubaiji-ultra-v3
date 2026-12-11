"""Route Animator Panel (PySide6 view + SimplePanelRegistration)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, override

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSplitter, QVBoxLayout, QWidget

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.common_chrome import register_simple_panel

from .graph_canvas import RouteGraphCanvas
from .runner_controls import RouteRunnerControls
from .viewmodel import RouteAnimatorViewModel


class RouteAnimatorPanel(QWidget):
    """Fountain route graph editor, live chase runner, coverage preview & bake panel."""

    def __init__(
        self,
        ctx: Any = None,
        parent: QWidget | None = None,
        *,
        vm: RouteAnimatorViewModel | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_route_animator")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self.ctx = ctx
        self._owns_vm = vm is None
        self.vm = vm or RouteAnimatorViewModel(ctx)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        bar = QHBoxLayout()
        self._btn_play = QPushButton("播放", self)
        self._btn_play.setCheckable(True)
        set_widget_semantic_props(self._btn_play, role="pill", repolish=False)
        self._btn_play.toggled.connect(self._on_play_toggled)
        bar.addWidget(self._btn_play)

        btn_step = QPushButton("单步", self)
        set_widget_semantic_props(btn_step, role="pill", repolish=False)
        btn_step.clicked.connect(lambda: self.vm.step(0.05))
        bar.addWidget(btn_step)

        self._btn_live = QPushButton("实时输出", self)
        self._btn_live.setCheckable(True)
        set_widget_semantic_props(self._btn_live, role="pill", repolish=False)
        self._btn_live.setChecked(self.vm.live_output_enabled)
        self._btn_live.toggled.connect(self.vm.set_live_output)
        bar.addWidget(self._btn_live)

        btn_bake = QPushButton("烘焙到时间线", self)
        set_widget_semantic_props(btn_bake, role="pill", repolish=False)
        btn_bake.clicked.connect(self.vm.bake_to_timeline)
        bar.addWidget(btn_bake)
        bar.addStretch(1)
        root.addLayout(bar)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.canvas = RouteGraphCanvas(self.vm, splitter)
        self.controls = RouteRunnerControls(self.vm, splitter)
        splitter.addWidget(self.canvas)
        splitter.addWidget(self.controls)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        root.addWidget(splitter, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(25)
        self._timer.timeout.connect(self._on_tick)

    def _on_play_toggled(self, playing: bool) -> None:
        self.vm.playing = bool(playing)
        self._btn_play.setText("暂停" if playing else "播放")
        if playing:
            self._timer.start()
        else:
            self._timer.stop()

    def _on_tick(self) -> None:
        if self.vm.playing:
            self.vm.step(0.025)

    @override
    def closeEvent(self, event: Any) -> None:
        self._timer.stop()
        self.vm.set_live_output(False)
        if self._owns_vm:
            self.vm.dispose()
        super().closeEvent(event)


def register_panels(registry: Any, ctx: Any) -> tuple[PanelDescriptor, ...]:
    """Register Route Animator panel on `registry`."""
    descriptor = PanelDescriptor(
        panel_id="route_animator",
        title="跑动编排",
        icon_name="route",
        default_dock_zone="right",
        shortcut="",
        supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
        workspace_presets=("arrangement", "oarsmen"),
        closable=True,
        singleton=True,
        order=90,
    )

    def _create_vm(services: Any) -> RouteAnimatorViewModel:
        target = services.get("ctx", ctx) if isinstance(services, Mapping) else (services or ctx)
        return RouteAnimatorViewModel(target)

    def _create_widget(c: Any = None, parent: QWidget | None = None) -> RouteAnimatorPanel:
        return RouteAnimatorPanel(ctx if c is None else c, parent)

    register_simple_panel(
        registry,
        descriptor,
        ctx,
        vm_factory=_create_vm,
        widget_factory=_create_widget,
    )
    if hasattr(registry, "register_widget_factory"):
        registry.register_widget_factory(descriptor.panel_id, _create_widget)
    return (descriptor,)


__all__ = ["RouteAnimatorPanel", "register_panels"]
