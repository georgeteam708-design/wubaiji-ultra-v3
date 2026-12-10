"""Patch, Fixture Group, and Channel Controller panel package."""

from __future__ import annotations

from typing import Any

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.panels.patch.panel import ChannelControllerPanel, FixtureGroupPanel, PatchPanel
from wubaiji.ui.panels.patch.viewmodel import (
    ChannelControllerViewModel,
    FixtureGroupViewModel,
    PatchViewModel,
)
from wubaiji.ui.widgets.common_chrome import register_simple_panel


def register_panels(registry: Any, ctx: Any = None) -> tuple[str, ...]:
    """Register `patch`, `fixture_groups`, and `channel_controller` panels with `registry`."""
    return (
        register_simple_panel(
            registry,
            PanelDescriptor(
                panel_id="patch",
                title="配接",
                icon_name="plug-connected",
                default_dock_zone="left",
                shortcut="Ctrl+6",
                supported_ui_modes=(UiMode.CLASSIC,),
                workspace_presets=("control",),
                order=20,
            ),
            ctx,
            vm_factory=lambda svc: PatchViewModel(
                session=svc.get("session"),
                commands=svc.get("commands"),
                events=svc.get("events"),
            ),
            widget_factory=PatchPanel,
        ),
        register_simple_panel(
            registry,
            PanelDescriptor(
                panel_id="fixture_groups",
                title="设备组",
                icon_name="folder",
                default_dock_zone="left",
                shortcut="Ctrl+5",
                supported_ui_modes=(UiMode.CLASSIC,),
                workspace_presets=("control",),
                order=21,
            ),
            ctx,
            vm_factory=lambda svc: FixtureGroupViewModel(
                session=svc.get("session"),
                selection=svc.get("selection"),
            ),
            widget_factory=FixtureGroupPanel,
        ),
        register_simple_panel(
            registry,
            PanelDescriptor(
                panel_id="channel_controller",
                title="通道直接测试",
                icon_name="sliders",
                default_dock_zone="bottom",
                supported_ui_modes=(UiMode.CLASSIC,),
                workspace_presets=("control",),
                order=22,
            ),
            ctx,
            vm_factory=lambda svc: ChannelControllerViewModel(mixer=svc.get("mixer")),
            widget_factory=ChannelControllerPanel,
        ),
    )


__all__ = [
    "ChannelControllerPanel",
    "ChannelControllerViewModel",
    "FixtureGroupPanel",
    "FixtureGroupViewModel",
    "PatchPanel",
    "PatchViewModel",
    "register_panels",
]
