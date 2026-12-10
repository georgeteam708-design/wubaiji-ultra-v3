"""Programme panel package exports and workspace registration (`programme`)."""

from __future__ import annotations

from typing import Any

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor

from .viewmodel import ProgrammeItemView, ProgrammeViewModel

PROGRAMME_PANEL_DESCRIPTOR = PanelDescriptor(
    panel_id="programme",
    title="节目",
    icon_name="playlist",
    default_dock_zone="left",
    supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
    workspace_presets=("arrangement",),
    closable=True,
    singleton=True,
    order=50,
)


def _create_programme_widget(ctx: Any, parent: Any = None) -> Any:
    from .panel import ProgrammePanel

    return ProgrammePanel(ctx, parent=parent)


def register_panels(registry: Any, ctx: Any) -> tuple[str, ...]:
    """Register the `programme` panel with `registry`."""
    from wubaiji.ui.widgets.common_chrome import register_simple_panel

    register_simple_panel(
        registry,
        PROGRAMME_PANEL_DESCRIPTOR,
        ctx,
        vm_factory=lambda _svc: ProgrammeViewModel(ctx),
        widget_factory=_create_programme_widget,
    )
    return ("programme",)


__all__ = [
    "PROGRAMME_PANEL_DESCRIPTOR",
    "ProgrammeItemView",
    "ProgrammeViewModel",
    "register_panels",
]
