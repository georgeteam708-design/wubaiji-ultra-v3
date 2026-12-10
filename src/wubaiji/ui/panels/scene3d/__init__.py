"""3D Stage panels package exports (`scene3d_objects`, `scene3d_library`, `scene3d_properties`)."""

from __future__ import annotations

from typing import Any

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.widgets.common_chrome import register_simple_panel

from .catalog import AuxiliaryComponentCard, Scene3DDeviceCard
from .viewmodel import (
    Scene3DEnvironmentView,
    Scene3DObjectRow,
    Scene3DTransformView,
    Scene3DViewModel,
)

SCENE3D_OBJECTS_DESCRIPTOR = PanelDescriptor(
    panel_id="scene3d_objects",
    title="三维对象",
    icon_name="list-tree",
    default_dock_zone="right",
    supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
    workspace_presets=("construction",),
    closable=True,
    singleton=True,
    order=220,
)

SCENE3D_LIBRARY_DESCRIPTOR = PanelDescriptor(
    panel_id="scene3d_library",
    title="三维组件库",
    icon_name="packages",
    default_dock_zone="bottom",
    supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
    workspace_presets=("construction", "quad"),
    closable=True,
    singleton=True,
    order=230,
)

SCENE3D_PROPERTIES_DESCRIPTOR = PanelDescriptor(
    panel_id="scene3d_properties",
    title="三维属性",
    icon_name="list-details",
    default_dock_zone="right",
    supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
    workspace_presets=("construction", "quad"),
    closable=True,
    singleton=True,
    order=240,
)


def _make_objects(ctx: Any, parent: Any) -> Any:
    from .objects_panel import Scene3DObjectsPanel

    return Scene3DObjectsPanel(ctx, parent=parent)


def _make_library(ctx: Any, parent: Any) -> Any:
    from .library_panel import Scene3DLibraryPanel

    return Scene3DLibraryPanel(ctx, parent=parent)


def _make_properties(ctx: Any, parent: Any) -> Any:
    from .properties_panel import Scene3DPropertiesPanel

    return Scene3DPropertiesPanel(ctx, parent=parent)


def register_panels(registry: Any, ctx: Any) -> tuple[str, ...]:
    """Register `scene3d_objects`, `scene3d_library`, and `scene3d_properties` panels."""
    return (
        register_simple_panel(
            registry,
            SCENE3D_OBJECTS_DESCRIPTOR,
            ctx,
            vm_factory=Scene3DViewModel,
            widget_factory=_make_objects,
        ),
        register_simple_panel(
            registry,
            SCENE3D_LIBRARY_DESCRIPTOR,
            ctx,
            vm_factory=Scene3DViewModel,
            widget_factory=_make_library,
        ),
        register_simple_panel(
            registry,
            SCENE3D_PROPERTIES_DESCRIPTOR,
            ctx,
            vm_factory=Scene3DViewModel,
            widget_factory=_make_properties,
        ),
    )


__all__ = [
    "SCENE3D_LIBRARY_DESCRIPTOR",
    "SCENE3D_OBJECTS_DESCRIPTOR",
    "SCENE3D_PROPERTIES_DESCRIPTOR",
    "AuxiliaryComponentCard",
    "Scene3DDeviceCard",
    "Scene3DEnvironmentView",
    "Scene3DObjectRow",
    "Scene3DTransformView",
    "Scene3DViewModel",
    "register_panels",
]
