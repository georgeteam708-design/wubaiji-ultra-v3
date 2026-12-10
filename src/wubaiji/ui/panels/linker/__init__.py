"""Track Linker and SelfMap panel package."""

from __future__ import annotations

from typing import Any

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.panels.linker.panel import LinkerPanel, SelfMapPanel, TrackLinkerPanel
from wubaiji.ui.panels.linker.viewmodel import (
    LINK_PRESET_BY_ID,
    LINK_PRESETS,
    SELFMAP_PRESET_BY_ID,
    SELFMAP_PRESETS,
    LinkerViewModel,
)
from wubaiji.ui.widgets.common_chrome import register_simple_panel


def register_panels(registry: Any, ctx: Any = None) -> tuple[str, ...]:
    """Register `processor` (Track Linker + SelfMap) panel with `registry`."""
    return (
        register_simple_panel(
            registry,
            PanelDescriptor(
                panel_id="processor",
                title="关联器 Linker",
                icon_name="git-merge",
                default_dock_zone="bottom",
                supported_ui_modes=(UiMode.CLASSIC,),
                workspace_presets=("control", "arrangement"),
                order=40,
            ),
            ctx,
            vm_factory=lambda svc: LinkerViewModel(session=svc.get("session")),
            widget_factory=LinkerPanel,
        ),
    )


__all__ = [
    "LINK_PRESETS",
    "LINK_PRESET_BY_ID",
    "SELFMAP_PRESETS",
    "SELFMAP_PRESET_BY_ID",
    "LinkerPanel",
    "LinkerViewModel",
    "SelfMapPanel",
    "TrackLinkerPanel",
    "register_panels",
]
