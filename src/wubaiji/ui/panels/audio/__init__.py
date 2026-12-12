"""Audio source bar, bridge, and freehand modulation draw panel package."""

from __future__ import annotations

from typing import Any

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.panels.audio.audio_bridge_panel import AudioBridgePanel
from wubaiji.ui.panels.audio.audio_mod_draw import AudioModDrawPanel
from wubaiji.ui.panels.audio.source_bar import GlobalAudioSourceBar
from wubaiji.ui.panels.audio.viewmodel import (
    AudioBridgeViewModel,
    AudioModDrawViewModel,
    AudioSourceViewModel,
)
from wubaiji.ui.widgets.common_chrome import register_simple_panel


def register_panels(registry: Any, ctx: Any = None) -> tuple[str, ...]:
    """Register `audio_mod_draw` and `audio_mod_editor` panels with `registry`."""
    return (
        register_simple_panel(
            registry,
            PanelDescriptor(
                panel_id="audio_mod_draw",
                title="音频调制 Draw",
                icon_name="wave-sine",
                default_dock_zone="right",
                supported_ui_modes=(UiMode.CLASSIC,),
                workspace_presets=("arrangement",),
                order=50,
            ),
            ctx,
            vm_factory=lambda svc: AudioModDrawViewModel(session=svc.get("session")),
            widget_factory=AudioModDrawPanel,
        ),
        register_simple_panel(
            registry,
            PanelDescriptor(
                panel_id="audio_mod_editor",
                title="音频调制编辑",
                icon_name="adjustments",
                default_dock_zone="right",
                supported_ui_modes=(UiMode.CLASSIC,),
                workspace_presets=("arrangement",),
                order=51,
            ),
            ctx,
            vm_factory=lambda svc: AudioBridgeViewModel(
                session=svc.get("session"),
                events=svc.get("events"),
                audio_engine=svc.get("audio"),
            ),
            widget_factory=AudioBridgePanel,
        ),
    )


__all__ = [
    "AudioBridgePanel",
    "AudioBridgeViewModel",
    "AudioModDrawPanel",
    "AudioModDrawViewModel",
    "AudioSourceViewModel",
    "GlobalAudioSourceBar",
    "register_panels",
]
