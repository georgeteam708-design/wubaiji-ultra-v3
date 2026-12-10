"""Pure headless data types and fan topology math for Programmer (ZERO Qt imports)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from wubaiji.domain.enums import ChannelCapability
from wubaiji.ui.theme.tokens import BRAND_ORANGE_TEXT


def _clamp_dmx_float(value: float) -> float:
    return max(0.0, min(255.0, float(value)))


def _clamp_dmx_byte(value: float) -> int:
    return max(0, min(255, round(float(value))))


def _capability_display_label(capability: ChannelCapability) -> str:
    """Derive human-readable group header from ChannelCapability enum (no hardcoded 14-item list)."""
    return capability.value.replace("_", " ").title()


@dataclass
class ChannelGroupState:
    """Aggregated Programmer channel group keyed by `(capability, channel_code)`."""

    capability: ChannelCapability
    channel_code: str
    display_name: str
    is_bipolar: bool
    neutral_value: int
    has_16bit: bool
    fixture_ids: tuple[str, ...]
    mode: str = "flat"  # flat | one_way | two_way
    base_value: float = 0.0
    target_value: float = 0.0
    logical_value: float = 0.0
    coarse: int = 0
    fine: int = 0
    active: bool = False
    fixture_values: dict[str, float] = field(default_factory=dict)

    @property
    def value_16bit(self) -> int:
        return (self.coarse << 8) | self.fine


@dataclass
class FanTopology:
    """Wing / block / mirror / reverse spread topology for Programmer channels."""

    wings: int = 1
    block_size: int = 1
    mirror: bool = False
    reverse: bool = False


@dataclass
class CueEntry:
    """Typed cue snapshot entry stored in `CueStoreDoc`."""

    cue_id: str
    name: str
    color: str = BRAND_ORANGE_TEXT
    values: dict[str, dict[str, float]] = field(default_factory=dict)  # {fixture_id: {channel_code: 0..255}}

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.cue_id,
            "name": self.name,
            "color": self.color,
            "values": {fid: dict(chs) for fid, chs in self.values.items()},
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> CueEntry:
        raw_vals = raw.get("values")
        values: dict[str, dict[str, float]] = {}
        if isinstance(raw_vals, Mapping):
            for fid, chs in raw_vals.items():
                if isinstance(chs, Mapping):
                    values[str(fid)] = {str(c): float(v) for c, v in chs.items()}
        return cls(
            cue_id=str(raw.get("id") or uuid.uuid4().hex[:10]),
            name=str(raw.get("name") or "Cue"),
            color=str(raw.get("color") or BRAND_ORANGE_TEXT),
            values=values,
        )


@dataclass
class EnvelopeBinding:
    """Binding between a channel code and a periodic `ParameterEnvelope`."""

    channel_code: str
    envelope_id: str
    duration_s: float = 4.0
    min_output: float = 0.0
    max_output: float = 255.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "channel_code": self.channel_code,
            "envelope_id": self.envelope_id,
            "duration_s": float(self.duration_s),
            "min_output": float(self.min_output),
            "max_output": float(self.max_output),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> EnvelopeBinding:
        return cls(
            channel_code=str(raw.get("channel_code") or ""),
            envelope_id=str(raw.get("envelope_id") or ""),
            duration_s=max(0.1, float(raw.get("duration_s", 4.0) or 4.0)),
            min_output=float(raw.get("min_output", 0.0)),
            max_output=float(raw.get("max_output", 255.0)),
        )


@dataclass
class JoystickAxisBinding:
    """Mapping from a joystick axis (`x` | `y`) to a Programmer channel code."""

    axis: str  # "x" | "y"
    channel_code: str
    scale: float = 1.0
    invert: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "axis": self.axis,
            "channel_code": self.channel_code,
            "scale": float(self.scale),
            "invert": bool(self.invert),
        }

    @classmethod
    def from_dict(cls, axis: str, raw: Mapping[str, Any]) -> JoystickAxisBinding:
        return cls(
            axis=axis,
            channel_code=str(raw.get("channel_code") or ""),
            scale=float(raw.get("scale", 1.0)),
            invert=bool(raw.get("invert", False)),
        )


def compute_fan_phases(count: int, topology: FanTopology) -> list[float]:
    """Compute normalized `[0.0 .. 1.0]` spread positions across `count` fixtures.

    Respects `block_size`, `wings`, `mirror`, and `reverse` deterministically.
    """
    if count <= 0:
        return []
    if count == 1:
        return [0.0]

    bs = max(1, int(topology.block_size))
    blocks: list[list[int]] = [list(range(start, min(count, start + bs))) for start in range(0, count, bs)]
    num_blocks = len(blocks)
    if num_blocks <= 1:
        return [0.0] * count

    wings = max(1, min(int(topology.wings), num_blocks))
    base_len = num_blocks // wings
    remainder = num_blocks % wings

    phases = [0.0] * count
    cursor = 0
    for wing_idx in range(wings):
        w_len = base_len + (1 if wing_idx < remainder else 0)
        wing_blocks = blocks[cursor : cursor + w_len]
        cursor += w_len
        if not wing_blocks:
            continue

        flip_wing = topology.mirror and (wing_idx % 2 == 1)
        if topology.reverse:
            flip_wing = not flip_wing

        for local_idx, blk in enumerate(wing_blocks):
            u = 0.0 if len(wing_blocks) == 1 else local_idx / float(len(wing_blocks) - 1)
            if flip_wing:
                u = 1.0 - u
            for fx_idx in blk:
                phases[fx_idx] = u
    return phases


def evaluate_fan_values(
    count: int,
    *,
    mode: str,
    base: float,
    target: float,
    topology: FanTopology,
) -> list[float]:
    """Evaluate per-fixture logical `[0..255]` values for `flat`, `one_way`, or `two_way` spread."""
    if count <= 0:
        return []
    b = _clamp_dmx_float(base)
    t = _clamp_dmx_float(target)
    if mode == "flat" or count == 1:
        return [t] * count

    phases = compute_fan_phases(count, topology)
    if mode == "one_way":
        return [_clamp_dmx_float(b + (t - b) * u) for u in phases]

    if mode == "two_way":
        span = abs(t - b)
        lo = _clamp_dmx_float(b - span)
        hi = _clamp_dmx_float(b + span)
        if t < b:
            lo, hi = hi, lo
        return [_clamp_dmx_float(lo + (hi - lo) * u) for u in phases]

    return [t] * count


__all__ = [
    "ChannelGroupState",
    "CueEntry",
    "EnvelopeBinding",
    "FanTopology",
    "JoystickAxisBinding",
    "_capability_display_label",
    "_clamp_dmx_byte",
    "_clamp_dmx_float",
    "compute_fan_phases",
    "evaluate_fan_values",
]
