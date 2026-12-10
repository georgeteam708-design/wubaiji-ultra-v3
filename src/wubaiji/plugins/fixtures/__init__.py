"""Fixture capability descriptors, 16-bit motor metadata, and logical device expansion."""

from __future__ import annotations

from .capabilities import (
    ChannelCapabilityDescriptor,
    ChannelCapabilityRegistry,
    Motor16BitMeta,
    broadcast_logical_channel_values,
    create_default_capability_registry,
    expand_logical_devices,
    expand_selection_ids,
)

__all__ = [
    "ChannelCapabilityDescriptor",
    "ChannelCapabilityRegistry",
    "Motor16BitMeta",
    "broadcast_logical_channel_values",
    "create_default_capability_registry",
    "expand_logical_devices",
    "expand_selection_ids",
]
