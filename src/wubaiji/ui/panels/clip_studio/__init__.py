"""Clip Studio panel package exports and zero-coupling workspace registration."""

from __future__ import annotations

from typing import Any

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.widgets.common_chrome import SimplePanelRegistration, register_simple_panel

from .viewmodel import ClipStudioViewModel

CLIP_STUDIO_PANEL_DESCRIPTOR = PanelDescriptor(
    panel_id="clip_studio",
    title="Clip 处理",
    icon_name="cards",
    default_dock_zone="bottom",
    shortcut="Ctrl+8",
    supported_ui_modes=(UiMode.CLASSIC,),
    workspace_presets=("arrangement", "quad"),
    closable=True,
    singleton=True,
    order=40,
)


def _create_clip_studio_widget(ctx: Any, parent: Any = None) -> Any:
    from .panel import ClipStudioPanel

    return ClipStudioPanel(ctx, parent=parent)


def get_panel_descriptors(ctx: Any) -> list[Any]:
    """Return workspace panel descriptors contributed by the clip_studio package."""
    return [
        SimplePanelRegistration(
            CLIP_STUDIO_PANEL_DESCRIPTOR,
            ctx,
            vm_factory=ClipStudioViewModel,
            widget_factory=_create_clip_studio_widget,
        )
    ]


def register_panels(registry: Any, ctx: Any) -> None:
    """Register Clip Studio panel into an injected workspace registry."""
    register_simple_panel(
        registry,
        CLIP_STUDIO_PANEL_DESCRIPTOR,
        ctx,
        vm_factory=ClipStudioViewModel,
        widget_factory=_create_clip_studio_widget,
    )


__all__ = [
    "CLIP_STUDIO_PANEL_DESCRIPTOR",
    "ClipStudioViewModel",
    "get_panel_descriptors",
    "register_panels",
]
