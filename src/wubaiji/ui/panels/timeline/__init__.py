"""Timeline panel package exports and zero-coupling workspace panel registration."""

from __future__ import annotations

from typing import Any

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor

from .score_semantics import (
    ClipScoreCache,
    format_score_headline,
    format_score_value,
    resolve_clip_score,
)
from .viewmodel import TimelineViewModel

TIMELINE_PANEL_DESCRIPTOR = PanelDescriptor(
    panel_id="timeline",
    title="时间线",
    icon_name="timeline-event",
    default_dock_zone="bottom",
    shortcut="",
    supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
    workspace_presets=("arrangement", "oarsmen", "quad", "minimal_studio"),
    closable=False,
    singleton=True,
    order=10,
)


def _make_timeline_widget(ctx: Any, parent: Any = None) -> Any:
    from .panel import TimelinePanel

    return TimelinePanel(ctx, parent=parent)


def get_panel_descriptors(ctx: Any) -> list[Any]:
    """Return all workspace panel descriptors contributed by the timeline package."""
    from wubaiji.ui.widgets.common_chrome import SimplePanelRegistration

    return [
        SimplePanelRegistration(
            TIMELINE_PANEL_DESCRIPTOR,
            ctx,
            vm_factory=TimelineViewModel,
            widget_factory=_make_timeline_widget,
        )
    ]


def register_panels(registry: Any, ctx: Any) -> str:
    """Register timeline panel descriptors into an injected workspace registry."""
    from wubaiji.ui.widgets.common_chrome import register_simple_panel

    return register_simple_panel(
        registry,
        TIMELINE_PANEL_DESCRIPTOR,
        ctx,
        vm_factory=TimelineViewModel,
        widget_factory=_make_timeline_widget,
    )


__all__ = [
    "TIMELINE_PANEL_DESCRIPTOR",
    "ClipScoreCache",
    "TimelineViewModel",
    "format_score_headline",
    "format_score_value",
    "get_panel_descriptors",
    "register_panels",
    "resolve_clip_score",
]
