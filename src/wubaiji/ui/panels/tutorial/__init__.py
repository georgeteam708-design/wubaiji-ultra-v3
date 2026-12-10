"""Tutorial panel package exports and workspace registration (`tutorial`)."""

from __future__ import annotations

from typing import Any

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor

from .viewmodel import TutorialDocumentEntry, TutorialViewModel

TUTORIAL_PANEL_DESCRIPTOR = PanelDescriptor(
    panel_id="tutorial",
    title="教程与说明书",
    icon_name="book",
    default_dock_zone="right",
    supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
    workspace_presets=("construction", "arrangement"),
    closable=True,
    singleton=True,
    order=150,
)


def _create_tutorial_widget(ctx: Any, parent: Any = None) -> Any:
    from .panel import TutorialPanel

    return TutorialPanel(ctx, parent=parent)


def register_panels(registry: Any, ctx: Any) -> tuple[str, ...]:
    """Register the `tutorial` panel with `registry`."""
    from wubaiji.ui.widgets.common_chrome import register_simple_panel

    register_simple_panel(
        registry,
        TUTORIAL_PANEL_DESCRIPTOR,
        ctx,
        vm_factory=lambda _svc: TutorialViewModel(),
        widget_factory=_create_tutorial_widget,
    )
    return ("tutorial",)


__all__ = [
    "TUTORIAL_PANEL_DESCRIPTOR",
    "TutorialDocumentEntry",
    "TutorialViewModel",
    "register_panels",
]
