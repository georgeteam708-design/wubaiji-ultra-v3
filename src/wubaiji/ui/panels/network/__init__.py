"""Network and Output Monitor panel package."""

from __future__ import annotations

from typing import Any

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.panels.network.monitor_panel import MonitorPanel
from wubaiji.ui.panels.network.network_panel import NetworkPanel
from wubaiji.ui.panels.network.viewmodel import MonitorViewModel, NetworkViewModel
from wubaiji.ui.widgets.common_chrome import register_simple_panel


def register_panels(registry: Any, ctx: Any = None) -> tuple[str, ...]:
    """Register `network` and `monitor` panels with `registry`."""
    return (
        register_simple_panel(
            registry,
            PanelDescriptor(
                panel_id="network",
                title="控制接入",
                icon_name="network",
                default_dock_zone="right",
                shortcut="Ctrl+9",
                supported_ui_modes=(UiMode.CLASSIC,),
                workspace_presets=("control",),
                order=30,
            ),
            ctx,
            vm_factory=lambda svc: NetworkViewModel(
                session=svc.get("session"),
                mixer=svc.get("mixer"),
                transport=svc.get("dmx_transport"),
                settings=svc.get("settings"),
                playback=svc.get("playback"),
                clock=svc.get("clock"),
            ),
            widget_factory=NetworkPanel,
        ),
        register_simple_panel(
            registry,
            PanelDescriptor(
                panel_id="monitor",
                title="输出监视",
                icon_name="activity",
                default_dock_zone="right",
                supported_ui_modes=(UiMode.CLASSIC,),
                workspace_presets=("control",),
                order=31,
            ),
            ctx,
            vm_factory=lambda svc: MonitorViewModel(
                mixer=svc.get("mixer"),
                session=svc.get("session"),
            ),
            widget_factory=MonitorPanel,
        ),
    )


__all__ = [
    "MonitorPanel",
    "MonitorViewModel",
    "NetworkPanel",
    "NetworkViewModel",
    "register_panels",
]
