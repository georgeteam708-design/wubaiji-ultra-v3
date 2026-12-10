"""Standalone External Joystick panel package (`joystick`) with instant `R` recording."""

from __future__ import annotations

from typing import Any

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.panels.programmer.viewmodel import ProgrammerViewModel

JOYSTICK_PANEL_DESCRIPTOR = PanelDescriptor(
    panel_id="joystick",
    title="外接摇杆设备",
    icon_name="device-gamepad-2",
    default_dock_zone="right",
    supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
    workspace_presets=("arrangement", "control", "quad"),
    closable=True,
    singleton=True,
    order=190,
)


def _create_joystick_widget(ctx: Any, parent: Any = None) -> Any:
    from wubaiji.ui.panels.programmer.panel import JoystickPanel

    return JoystickPanel(ctx=ctx, parent=parent)


def register_panels(registry: Any, ctx: Any) -> tuple[str, ...]:
    """Register the `joystick` panel with `registry`."""
    from wubaiji.ui.widgets.common_chrome import register_simple_panel

    register_simple_panel(
        registry,
        JOYSTICK_PANEL_DESCRIPTOR,
        ctx,
        vm_factory=lambda _svc: ProgrammerViewModel(ctx),
        widget_factory=_create_joystick_widget,
    )
    return ("joystick",)


__all__ = [
    "JOYSTICK_PANEL_DESCRIPTOR",
    "register_panels",
]
