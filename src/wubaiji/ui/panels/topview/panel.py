"""TopView Panel (PySide6 view + SimplePanelRegistration)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, override

from PySide6.QtCore import QTimer
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import QVBoxLayout, QWidget

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.common_chrome import register_simple_panel

from .painter_canvas import TopViewPainterCanvas
from .toolbar import TopViewToolbar
from .viewmodel import TopViewViewModel


class TopViewPanel(QWidget):
    """TopView 2D layout & selection panel hosting WGPU/QPainter canvas and toolbar."""

    def __init__(
        self,
        ctx: Any = None,
        parent: QWidget | None = None,
        *,
        vm: TopViewViewModel | None = None,
        enable_wgpu: bool = True,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_topview")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self.ctx = ctx
        self._owns_vm = vm is None
        self.vm = vm or TopViewViewModel(ctx)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.toolbar = TopViewToolbar(self.vm, self)
        self.canvas = TopViewPainterCanvas(self.vm, self, enable_wgpu=enable_wgpu)
        layout.addWidget(self.toolbar)
        layout.addWidget(self.canvas, 1)

        self._telemetry_timer = QTimer(self)
        self._telemetry_timer.setInterval(50)
        self._telemetry_timer.timeout.connect(self.vm.refresh_telemetry)

    def activate_point_layout_tool(self) -> None:
        """Switch TopView into 2D point-layout placement tool and refresh preview."""
        self.toolbar.set_active_tool("point_layout")
        self.vm.update_point_layout_preview(self.vm.point_layout_spec)

    @override
    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._telemetry_timer.isActive():
            self._telemetry_timer.start()

    @override
    def hideEvent(self, event: QHideEvent) -> None:
        self._telemetry_timer.stop()
        super().hideEvent(event)

    @override
    def closeEvent(self, event: Any) -> None:
        self._telemetry_timer.stop()
        self.canvas.close()
        if self._owns_vm:
            self.vm.dispose()
        super().closeEvent(event)


def register_panels(registry: Any, ctx: Any) -> tuple[PanelDescriptor, ...]:
    """Register the TopView panel descriptor and widget factory on `registry`."""
    descriptor = PanelDescriptor(
        panel_id="topview",
        title="TopView 视图",
        icon_name="layout-grid",
        default_dock_zone="bottom",
        shortcut="Ctrl+2",
        supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
        workspace_presets=("arrangement", "quad"),
        closable=True,
        singleton=True,
        order=20,
    )

    def _create_vm(services: Any) -> TopViewViewModel:
        target = services.get("ctx", ctx) if isinstance(services, Mapping) else (services or ctx)
        return TopViewViewModel(target)

    def _create_widget(c: Any = None, parent: QWidget | None = None) -> TopViewPanel:
        return TopViewPanel(ctx if c is None else c, parent)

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


__all__ = ["TopViewPanel", "register_panels"]
