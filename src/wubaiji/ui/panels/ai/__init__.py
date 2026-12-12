"""AI assistant, pluggable provider connection, and micro-sculpt panel package."""

from __future__ import annotations

from typing import Any

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.panels.ai.assistant_panel import AIAssistantPanel
from wubaiji.ui.panels.ai.connection_widget import AIConnectionWidget
from wubaiji.ui.panels.ai.micro_sculpt_popup import MicroSculptPopup, create_micro_sculpt_popup
from wubaiji.ui.panels.ai.viewmodel import AIViewModel
from wubaiji.ui.widgets.common_chrome import register_simple_panel


def register_panels(registry: Any, ctx: Any = None) -> tuple[str, ...]:
    """Register `ai_chat` panel with `registry`."""
    return (
        register_simple_panel(
            registry,
            PanelDescriptor(
                panel_id="ai_chat",
                title="AI 助手",
                icon_name="message-chatbot",
                default_dock_zone="right",
                supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
                workspace_presets=("construction", "arrangement", "control"),
                order=60,
            ),
            ctx,
            vm_factory=lambda svc: AIViewModel(
                ai_registry=svc.get("ai_registry"),
                ai_service=svc.get("ai"),
                session=svc.get("session"),
                undo=svc.get("undo"),
                settings=svc.get("settings"),
                selection=svc.get("selection"),
                mixer=svc.get("mixer"),
            ),
            widget_factory=AIAssistantPanel,
        ),
    )


__all__ = [
    "AIAssistantPanel",
    "AIConnectionWidget",
    "AIViewModel",
    "MicroSculptPopup",
    "create_micro_sculpt_popup",
    "register_panels",
]
