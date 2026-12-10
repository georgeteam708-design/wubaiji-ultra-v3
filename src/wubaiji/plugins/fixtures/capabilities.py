"""Extensible DMX channel capabilities, bipolar/unipolar scaling, 16-bit motors, and logical device expansion.

Zero Qt imports, zero IO, zero global mutable singletons.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import msgspec

from wubaiji.domain.enums import (
    ABSOLUTE_HOME_MOTOR_CHANNELS,
    BIPOLAR_POSITION_CHANNELS,
    CH_COLOR_ALIASES,
    CHANNEL_LABELS,
    LIGHT_OUTPUT_CHANNEL_TYPES,
    MOTOR_CENTER_HOME,
    MOTOR_FINE_CHANNELS,
    MOTOR_FINE_TO_COARSE,
    ChannelCapability,
    ChannelType,
)
from wubaiji.domain.fixtures import (
    FixtureInstance,
    FixtureProfile,
    LogicalDevice,
    motor_8bit_to_16bit_pair,
    motor_16bit_pair_to_8bit,
)


def _clamp_dmx(value: float) -> int:
    return max(0, min(255, round(float(value))))


class ChannelCapabilityDescriptor(msgspec.Struct, frozen=True):
    """Rich metadata descriptor for a logical or physical DMX channel code."""

    code: str
    channel_type: ChannelType | None
    capability: ChannelCapability
    label: str
    is_bipolar: bool = False
    neutral_value: int = 0
    is_motor: bool = False
    is_motor_coarse: bool = False
    is_motor_fine: bool = False
    fine_pair_code: str | None = None
    coarse_pair_code: str | None = None
    is_light_output: bool = False
    aliases: tuple[str, ...] = ()
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class Motor16BitMeta(msgspec.Struct, frozen=True):
    """Derived 16-bit coarse/fine motor metadata for a FixtureProfile axis."""

    coarse_code: str
    fine_code: str | None
    coarse_offset: int
    fine_offset: int | None
    min_angle_deg: float = -180.0
    max_angle_deg: float = 180.0
    neutral_value: int = MOTOR_CENTER_HOME
    is_absolute_home: bool = False


_CAPABILITY_BY_CODE: dict[str, ChannelCapability] = {
    ChannelType.DIMMER.value: ChannelCapability.INTENSITY,
    ChannelType.RED.value: ChannelCapability.COLOR_RGB,
    ChannelType.GREEN.value: ChannelCapability.COLOR_RGB,
    ChannelType.BLUE.value: ChannelCapability.COLOR_RGB,
    ChannelType.WHITE.value: ChannelCapability.COLOR_WHITE,
    ChannelType.VALVE.value: ChannelCapability.HYDRAULIC_VALVE,
    ChannelType.MOTOR_X.value: ChannelCapability.MOTOR_PAN,
    ChannelType.MOTOR_Y.value: ChannelCapability.MOTOR_TILT,
    ChannelType.MOTOR_Z.value: ChannelCapability.MOTOR_YAW,
    ChannelType.MOTOR_X_FINE.value: ChannelCapability.FINE_16BIT,
    ChannelType.MOTOR_Y_FINE.value: ChannelCapability.FINE_16BIT,
    ChannelType.MOTOR_Z_FINE.value: ChannelCapability.FINE_16BIT,
    ChannelType.PUMP.value: ChannelCapability.HYDRAULIC_PUMP,
    ChannelType.FOG.value: ChannelCapability.FOG,
    ChannelType.LASER.value: ChannelCapability.LASER,
    ChannelType.PLACEHOLDER.value: ChannelCapability.CUSTOM,
}

_ALIASES_BY_CODE: dict[str, tuple[str, ...]] = {
    ChannelType.DIMMER.value: ("intensity",),
    ChannelType.RED.value: ("r", "red"),
    ChannelType.GREEN.value: ("g", "green"),
    ChannelType.BLUE.value: ("b", "blue"),
    ChannelType.WHITE.value: ("w", "white"),
    ChannelType.MOTOR_X.value: ("pan",),
    ChannelType.MOTOR_Y.value: ("tilt",),
}


def _descriptor_for_channel_type(ch_type: ChannelType) -> ChannelCapabilityDescriptor:
    code = ch_type.value
    is_bipolar = code in BIPOLAR_POSITION_CHANNELS
    return ChannelCapabilityDescriptor(
        code=code,
        channel_type=ch_type,
        capability=_CAPABILITY_BY_CODE.get(code, ChannelCapability.CUSTOM),
        label=CHANNEL_LABELS.get(code, code),
        is_bipolar=is_bipolar,
        neutral_value=MOTOR_CENTER_HOME if is_bipolar else 0,
        is_motor=ch_type.is_motor,
        is_motor_coarse=ch_type.is_motor_coarse,
        is_motor_fine=ch_type.is_motor_fine,
        fine_pair_code=MOTOR_FINE_CHANNELS.get(code),
        coarse_pair_code=MOTOR_FINE_TO_COARSE.get(code),
        is_light_output=code.lower() in LIGHT_OUTPUT_CHANNEL_TYPES,
        aliases=_ALIASES_BY_CODE.get(code, ()),
    )


class ChannelCapabilityRegistry:
    """Extensible registry of DMX channel capabilities, amplitude semantics, and 16-bit motor rules."""

    def __init__(self) -> None:
        self._descriptors: dict[str, ChannelCapabilityDescriptor] = {}
        self._aliases: dict[str, str] = {}

    def register(self, descriptor: ChannelCapabilityDescriptor) -> None:
        self._descriptors[descriptor.code] = descriptor
        self._aliases[descriptor.code.lower()] = descriptor.code
        for alias in descriptor.aliases:
            self._aliases[alias.strip().lower()] = descriptor.code

    def unregister(self, code: str) -> None:
        desc = self._descriptors.pop(code, None)
        if desc is None:
            return
        self._aliases.pop(code.lower(), None)
        for alias in desc.aliases:
            self._aliases.pop(alias.strip().lower(), None)

    def resolve(self, code: str) -> ChannelCapabilityDescriptor:
        raw = str(code or "").strip()
        if raw in self._descriptors:
            return self._descriptors[raw]
        low = raw.lower()
        canonical = self._aliases.get(low)
        if canonical is not None and canonical in self._descriptors:
            return self._descriptors[canonical]
        alias_target = CH_COLOR_ALIASES.get(low)
        if alias_target is not None:
            mapped = self._aliases.get(alias_target)
            if mapped is not None and mapped in self._descriptors:
                return self._descriptors[mapped]
        if low.startswith("function_"):
            return ChannelCapabilityDescriptor(
                code=raw,
                channel_type=None,
                capability=ChannelCapability.FUNCTION_MODE,
                label=raw,
                is_bipolar=False,
                neutral_value=0,
            )
        is_bipolar = low in BIPOLAR_POSITION_CHANNELS
        return ChannelCapabilityDescriptor(
            code=raw,
            channel_type=None,
            capability=ChannelCapability.CUSTOM,
            label=raw,
            is_bipolar=is_bipolar,
            neutral_value=MOTOR_CENTER_HOME if is_bipolar else 0,
            is_motor=low in BIPOLAR_POSITION_CHANNELS,
            is_light_output=low in LIGHT_OUTPUT_CHANNEL_TYPES,
        )

    def list_descriptors(self) -> tuple[ChannelCapabilityDescriptor, ...]:
        return tuple(self._descriptors.values())

    def neutral_value(self, code: str, *, profile: FixtureProfile | None = None) -> int:
        """Return baseline neutral DMX byte (0 unipolar, 128 bipolar, respecting explicit motor_z/function defaults)."""
        desc = self.resolve(code)
        if profile is not None:
            if desc.code in ABSOLUTE_HOME_MOTOR_CHANNELS and desc.code in profile.function_channel_defaults:
                return max(0, min(255, int(profile.function_channel_defaults[desc.code])))
            if code in profile.function_channel_defaults:
                return max(0, min(255, int(profile.function_channel_defaults[code])))
        return desc.neutral_value

    def apply_amplitude(
        self,
        code: str,
        value: float,
        amplitude: float = 1.0,
        *,
        normalized: bool = False,
        profile: FixtureProfile | None = None,
    ) -> int:
        """Scale channel value around its bipolar (128) or unipolar (0) baseline."""
        desc = self.resolve(code)
        center = self.neutral_value(desc.code, profile=profile)
        amp = float(amplitude)
        if normalized:
            norm = max(0.0, min(1.0, float(value)))
            if desc.is_bipolar:
                raw = float(center) + (norm - 0.5) * 2.0 * 127.0 * amp
            else:
                raw = float(center) + norm * (255.0 - float(center)) * amp
            return _clamp_dmx(raw)
        if desc.is_bipolar:
            return _clamp_dmx(float(center) + (float(value) - float(center)) * amp)
        return _clamp_dmx(float(center) + (float(value) - float(center)) * amp)

    def motor_metadata(self, profile: FixtureProfile) -> dict[str, Motor16BitMeta]:
        """Extract 16-bit coarse/fine offsets, angle limits, and baseline metadata from a FixtureProfile."""
        ch_defs = profile.build_channel_defs()
        by_code = {ch.channel_code: ch for ch in ch_defs}
        out: dict[str, Motor16BitMeta] = {}
        for ch in ch_defs:
            desc = self.resolve(ch.channel_code)
            if not desc.is_motor or desc.is_motor_fine:
                continue
            fine_code = desc.fine_pair_code
            fine_def = by_code.get(fine_code) if fine_code is not None else None
            ang = profile.motor_ranges.get(ch.channel_code)
            min_deg = float(ang[0]) if ang is not None else -180.0
            max_deg = float(ang[1]) if ang is not None else 180.0
            out[ch.channel_code] = Motor16BitMeta(
                coarse_code=ch.channel_code,
                fine_code=fine_def.channel_code if fine_def is not None else None,
                coarse_offset=ch.offset,
                fine_offset=fine_def.offset if fine_def is not None else ch.fine_offset,
                min_angle_deg=min_deg,
                max_angle_deg=max_deg,
                neutral_value=self.neutral_value(ch.channel_code, profile=profile),
                is_absolute_home=ch.channel_code in ABSOLUTE_HOME_MOTOR_CHANNELS,
            )
        return out

    @staticmethod
    def encode_16bit(logical_value: float) -> tuple[int, int]:
        """Encode logical 0..255 float into DMX (coarse, fine) bytes."""
        return motor_8bit_to_16bit_pair(logical_value)

    @staticmethod
    def decode_16bit(coarse: int, fine: int) -> float:
        """Decode DMX (coarse, fine) bytes back into logical 0..255 float."""
        return motor_16bit_pair_to_8bit(coarse, fine)


def create_default_capability_registry() -> ChannelCapabilityRegistry:
    """Create a fresh registry pre-populated with all 16 ChannelType descriptors (14 legacy + fog/laser)."""
    registry = ChannelCapabilityRegistry()
    for ch_type in ChannelType:
        registry.register(_descriptor_for_channel_type(ch_type))
    return registry


def expand_logical_devices(
    fixtures: Sequence[FixtureInstance],
    logical_devices: Sequence[LogicalDevice],
    *,
    include_hidden: bool = False,
) -> list[list[FixtureInstance]]:
    """Group concrete FixtureInstances according to LogicalDevice definitions (preserving order)."""
    if not logical_devices:
        return [[fx] for fx in fixtures]
    pkg_members: dict[str, set[str]] = {}
    for ld in logical_devices:
        if ld.hidden and not include_hidden:
            continue
        if ld.kind not in ("package", "composite", "unit"):
            continue
        if len(ld.member_fixture_ids) < 2:
            continue
        members = {str(fid) for fid in ld.member_fixture_ids if fid}
        for fid in members:
            pkg_members.setdefault(fid, set()).update(members)
    if not pkg_members:
        return [[fx] for fx in fixtures]
    units: list[list[FixtureInstance]] = []
    seen: set[str] = set()
    for fx in fixtures:
        if fx.id in seen:
            continue
        group = pkg_members.get(fx.id)
        if not group:
            seen.add(fx.id)
            units.append([fx])
            continue
        unit: list[FixtureInstance] = []
        for cand in fixtures:
            if cand.id in group and cand.id not in seen:
                unit.append(cand)
                seen.add(cand.id)
        if unit:
            units.append(unit)
    return units


def expand_selection_ids(
    selected_ids: Sequence[str],
    fixtures: Sequence[FixtureInstance],
    logical_devices: Sequence[LogicalDevice],
) -> tuple[str, ...]:
    """Expand mixed fixture/logical-device IDs into deduplicated concrete FixtureInstance IDs."""
    valid_fixture_ids = {fx.id for fx in fixtures}
    logical_map = {ld.id: ld for ld in logical_devices}
    out: list[str] = []
    seen: set[str] = set()

    def _add_fixture(fid: str) -> None:
        if fid in valid_fixture_ids and fid not in seen:
            seen.add(fid)
            out.append(fid)

    for raw_id in selected_ids:
        ld = logical_map.get(raw_id)
        if ld is not None:
            for member_id in ld.member_fixture_ids:
                _add_fixture(member_id)
        else:
            _add_fixture(raw_id)
    return tuple(out)


def broadcast_logical_channel_values(
    values_by_id: Mapping[str, Mapping[str, int]],
    logical_devices: Sequence[LogicalDevice],
) -> dict[str, dict[str, int]]:
    """Expand merged LogicalDevice channel overrides onto all concrete member FixtureInstance IDs."""
    logical_map = {ld.id: ld for ld in logical_devices}
    out: dict[str, dict[str, int]] = {}
    for target_id, ch_map in values_by_id.items():
        ld = logical_map.get(target_id)
        if ld is not None and ld.control_mode == "merged":
            for member_id in ld.member_fixture_ids:
                bucket = out.setdefault(member_id, {})
                for ch, val in ch_map.items():
                    bucket[str(ch)] = max(0, min(255, int(val)))
        else:
            bucket = out.setdefault(target_id, {})
            for ch, val in ch_map.items():
                bucket[str(ch)] = max(0, min(255, int(val)))
    return out


__all__ = [
    "ChannelCapabilityDescriptor",
    "ChannelCapabilityRegistry",
    "Motor16BitMeta",
    "broadcast_logical_channel_values",
    "create_default_capability_registry",
    "expand_logical_devices",
    "expand_selection_ids",
]
