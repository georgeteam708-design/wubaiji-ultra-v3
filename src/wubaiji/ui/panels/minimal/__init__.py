"""Minimal Mode panel package exports and zero-coupling workspace registration."""

from __future__ import annotations

from typing import Any

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.widgets.common_chrome import SimplePanelRegistration, register_simple_panel

from .viewmodel import (
    MinimalTimelineViewModel,
    ParameterLanesViewModel,
    SceneVaultViewModel,
    UnifiedStudioViewModel,
)

MINIMAL_TIMELINE_DESCRIPTOR = PanelDescriptor(
    panel_id="minimal_timeline",
    title="极简时间线",
    icon_name="timeline-event",
    default_dock_zone="bottom",
    supported_ui_modes=(UiMode.MINIMAL,),
    workspace_presets=("minimal_studio",),
    closable=False,
    singleton=True,
    order=11,
)

SCENE_VAULT_DESCRIPTOR = PanelDescriptor(
    panel_id="scene_vault",
    title="效果存储台",
    icon_name="broadcast",
    default_dock_zone="right",
    supported_ui_modes=(UiMode.MINIMAL,),
    workspace_presets=("minimal_studio",),
    closable=True,
    singleton=True,
    order=12,
)

UNIFIED_STUDIO_DESCRIPTOR = PanelDescriptor(
    panel_id="unified_studio",
    title="统一效果创作台",
    icon_name="adjustments",
    default_dock_zone="right",
    supported_ui_modes=(UiMode.MINIMAL,),
    workspace_presets=("minimal_studio",),
    closable=True,
    singleton=True,
    order=13,
)


def _make_minimal_timeline_widget(ctx: Any, parent: Any = None) -> Any:
    from .minimal_timeline import MinimalTimelinePanel

    return MinimalTimelinePanel(ctx, parent=parent)


def _make_scene_vault_widget(ctx: Any, parent: Any = None) -> Any:
    from .scene_vault import SceneVaultWidget

    return SceneVaultWidget(ctx, parent=parent)


def _make_unified_studio_widget(ctx: Any, parent: Any = None) -> Any:
    from .unified_studio import UnifiedStudioPanel

    return UnifiedStudioPanel(ctx, parent=parent)


def get_panel_descriptors(ctx: Any) -> list[Any]:
    """Return all Minimal Mode workspace panel descriptors (`极简时间线`, `效果存储台`, `统一效果创作台`)."""
    return [
        SimplePanelRegistration(
            MINIMAL_TIMELINE_DESCRIPTOR,
            ctx,
            vm_factory=MinimalTimelineViewModel,
            widget_factory=_make_minimal_timeline_widget,
        ),
        SimplePanelRegistration(
            SCENE_VAULT_DESCRIPTOR,
            ctx,
            vm_factory=SceneVaultViewModel,
            widget_factory=_make_scene_vault_widget,
        ),
        SimplePanelRegistration(
            UNIFIED_STUDIO_DESCRIPTOR,
            ctx,
            vm_factory=UnifiedStudioViewModel,
            widget_factory=_make_unified_studio_widget,
        ),
    ]


def register_panels(registry: Any, ctx: Any) -> tuple[str, ...]:
    """Register Minimal Mode panels into an injected workspace registry."""
    return (
        register_simple_panel(
            registry,
            MINIMAL_TIMELINE_DESCRIPTOR,
            ctx,
            vm_factory=MinimalTimelineViewModel,
            widget_factory=_make_minimal_timeline_widget,
        ),
        register_simple_panel(
            registry,
            SCENE_VAULT_DESCRIPTOR,
            ctx,
            vm_factory=SceneVaultViewModel,
            widget_factory=_make_scene_vault_widget,
        ),
        register_simple_panel(
            registry,
            UNIFIED_STUDIO_DESCRIPTOR,
            ctx,
            vm_factory=UnifiedStudioViewModel,
            widget_factory=_make_unified_studio_widget,
        ),
    )


__all__ = [
    "MINIMAL_TIMELINE_DESCRIPTOR",
    "SCENE_VAULT_DESCRIPTOR",
    "UNIFIED_STUDIO_DESCRIPTOR",
    "MinimalTimelineViewModel",
    "ParameterLanesViewModel",
    "SceneVaultViewModel",
    "UnifiedStudioViewModel",
    "get_panel_descriptors",
    "register_panels",
]
