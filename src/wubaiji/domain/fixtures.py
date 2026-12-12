"""L0 Pure Domain fixture profiles, instances, 16-bit motor pairing, logical wrappers, groups, and hydraulics.

Zero Qt imports, zero IO. Preserves 100% of legacy FixtureDefinition (8 fields),
FixtureInstance (15 fields), LogicalDevice (10 fields), and FixtureGroup (6 fields).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, cast

import msgspec

from .enums import (
    BIPOLAR_POSITION_CHANNELS,
    MOTOR_FINE_CHANNELS,
    ChannelCapability,
    ChannelType,
)


def motor_8bit_to_16bit_pair(logical_value: float) -> tuple[int, int]:
    """Map logical 0..255 motor position to DMX (coarse, fine) bytes (exact legacy contract).

    Integer positions keep the coarse byte unchanged; fractional positions fill the fine byte:
    e.g., 128.5 -> (128, 128), 255.0 -> (255, 255).
    """
    logical = max(0.0, min(255.0, float(logical_value)))
    v16 = 65535 if logical >= 255.0 else max(0, min(65535, round(logical * 256.0)))
    return (v16 >> 8) & 0xFF, v16 & 0xFF


def motor_16bit_pair_to_8bit(coarse: int, fine: int) -> float:
    """Inverse mapping from DMX (coarse, fine) bytes to logical 0..255 float."""
    c = max(0, min(255, int(coarse)))
    f = max(0, min(255, int(fine)))
    v16 = (c << 8) | f
    if v16 >= 65535:
        return 255.0
    return v16 / 256.0


def _infer_capability(channel_code: str) -> ChannelCapability:
    code = channel_code.strip()
    low = code.lower()
    if low == "dimmer":
        return ChannelCapability.INTENSITY
    if low in ("r", "g", "b", "red", "green", "blue"):
        return ChannelCapability.COLOR_RGB
    if low in ("w", "white"):
        return ChannelCapability.COLOR_WHITE
    if low == "pump":
        return ChannelCapability.HYDRAULIC_PUMP
    if low == "valve":
        return ChannelCapability.HYDRAULIC_VALVE
    if low == "motor_x":
        return ChannelCapability.MOTOR_PAN
    if low == "motor_y":
        return ChannelCapability.MOTOR_TILT
    if low == "motor_z":
        return ChannelCapability.MOTOR_YAW
    if low in ("motor_x_fine", "motor_y_fine", "motor_z_fine"):
        return ChannelCapability.FINE_16BIT
    if low == "fog":
        return ChannelCapability.FOG
    if low == "laser":
        return ChannelCapability.LASER
    if low.startswith("function_"):
        return ChannelCapability.FUNCTION_MODE
    return ChannelCapability.CUSTOM


class ChannelModeRange(msgspec.Struct, frozen=True):
    """DEPENCE / GDTF discrete function-channel mode range (e.g. Motor Stop 0-7)."""

    name: str
    dmx_min: int = 0
    dmx_max: int = 255


class ChannelDef(msgspec.Struct, frozen=True):
    """Typed single-channel descriptor inside a FixtureProfile."""

    offset: int  # 0-based channel index within fixture footprint
    channel_code: str  # Legacy ChannelType.value or "function_N"
    capability: ChannelCapability = ChannelCapability.CUSTOM
    name: str = ""
    default_value: int = 0
    fine_offset: int | None = None
    is_bipolar: bool = False
    min_angle_deg: float | None = None
    max_angle_deg: float | None = None
    modes: tuple[ChannelModeRange, ...] = ()

    @property
    def channel_type(self) -> ChannelType | None:
        try:
            return ChannelType(self.channel_code)
        except ValueError:
            return None


class FixtureProfile(msgspec.Struct, frozen=True):
    """Reusable fixture template preserving all 8 legacy FixtureDefinition fields + rich typing."""

    id: str
    name: str = "New Fixture"
    channel_count: int = 1
    channels: tuple[str, ...] = ()
    function_channel_names: dict[str, str] = msgspec.field(default_factory=dict[str, str])
    function_channel_defaults: dict[str, int] = msgspec.field(default_factory=dict[str, int])
    channel_modes: dict[str, tuple[ChannelModeRange, ...]] = msgspec.field(
        default_factory=dict[str, tuple[ChannelModeRange, ...]]
    )
    motor_ranges: dict[str, tuple[float, float]] = msgspec.field(default_factory=dict[str, tuple[float, float]])
    # Extended commercial metadata (GDTF / Depence library linkage)
    gdtf_type_id: str = ""
    device_library_id: str = ""
    family: str = "generic"

    def effective_channel_count(self) -> int:
        return max(self.channel_count, len(self.channels))

    def build_channel_defs(self) -> tuple[ChannelDef, ...]:
        """Derive structured ChannelDefs with automatic 16-bit coarse/fine motor pairing."""
        fine_lookup: dict[str, int] = {}
        for idx, ch in enumerate(self.channels):
            if ch in MOTOR_FINE_CHANNELS.values():
                fine_lookup[ch] = idx
        defs: list[ChannelDef] = []
        for idx, ch in enumerate(self.channels):
            fine_name = MOTOR_FINE_CHANNELS.get(ch)
            fine_offset = fine_lookup.get(fine_name) if fine_name is not None else None
            ang = self.motor_ranges.get(ch)
            defs.append(
                ChannelDef(
                    offset=idx,
                    channel_code=ch,
                    capability=_infer_capability(ch),
                    name=self.function_channel_names.get(ch, ch),
                    default_value=int(self.function_channel_defaults.get(ch, 0)),
                    fine_offset=fine_offset,
                    is_bipolar=ch in BIPOLAR_POSITION_CHANNELS,
                    min_angle_deg=ang[0] if ang is not None else None,
                    max_angle_deg=ang[1] if ang is not None else None,
                    modes=self.channel_modes.get(ch, ()),
                )
            )
        return tuple(defs)

    def motor_16bit_pairs(self) -> dict[str, tuple[int, int]]:
        """Return `{coarse_code: (coarse_offset, fine_offset)}` for all 16-bit motor axes."""
        pairs: dict[str, tuple[int, int]] = {}
        for ch_def in self.build_channel_defs():
            if ch_def.fine_offset is not None:
                pairs[ch_def.channel_code] = (ch_def.offset, ch_def.fine_offset)
        return pairs

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "channel_count": self.effective_channel_count(),
            "channels": list(self.channels),
            "function_channel_names": dict(self.function_channel_names),
            "function_channel_defaults": dict(self.function_channel_defaults),
            "channel_modes": {
                k: [{"name": m.name, "dmx_min": m.dmx_min, "dmx_max": m.dmx_max} for m in modes]
                for k, modes in self.channel_modes.items()
            },
            "motor_ranges": {k: [float(v[0]), float(v[1])] for k, v in self.motor_ranges.items()},
            "gdtf_type_id": self.gdtf_type_id,
            "device_library_id": self.device_library_id,
            "family": self.family,
        }

    @classmethod
    def from_legacy_dict(cls, raw: dict[str, Any]) -> FixtureProfile:
        channels = tuple(str(c) for c in (raw.get("channels") or ()))
        raw_cc = raw.get("channel_count")
        decl_count = int(raw_cc) if raw_cc not in (None, "") else 1
        modes_out: dict[str, tuple[ChannelModeRange, ...]] = {}
        raw_modes = raw.get("channel_modes")
        for ch_key, rows in (cast("dict[str, Any]", raw_modes) if isinstance(raw_modes, dict) else {}).items():
            if isinstance(rows, (list, tuple)):
                mode_rows: list[ChannelModeRange] = []
                for row in cast("Sequence[Any]", rows):
                    if isinstance(row, dict):
                        row_d = cast("dict[str, Any]", row)
                        mode_rows.append(
                            ChannelModeRange(
                                name=str(row_d.get("name", "")),
                                dmx_min=int(row_d.get("dmx_min", 0)),
                                dmx_max=int(row_d.get("dmx_max", 255)),
                            )
                        )
                modes_out[str(ch_key)] = tuple(mode_rows)
        ranges_out: dict[str, tuple[float, float]] = {}
        raw_ranges = raw.get("motor_ranges")
        for ch_key, pair in (cast("dict[str, Any]", raw_ranges) if isinstance(raw_ranges, dict) else {}).items():
            if isinstance(pair, (list, tuple)):
                pair_seq = cast("Sequence[Any]", pair)
                if len(pair_seq) >= 2:
                    ranges_out[str(ch_key)] = (float(pair_seq[0]), float(pair_seq[1]))
        raw_fn_names = raw.get("function_channel_names")
        raw_fn_defs = raw.get("function_channel_defaults")
        raw_family = raw.get("family")
        return cls(
            id=str(raw.get("id", "")),
            name=str(raw.get("name", "Fixture")),
            channel_count=max(decl_count, len(channels)),
            channels=channels,
            function_channel_names=(
                {str(k): str(v) for k, v in cast("dict[str, Any]", raw_fn_names).items()}
                if isinstance(raw_fn_names, dict)
                else {}
            ),
            function_channel_defaults=(
                {str(k): int(v) for k, v in cast("dict[str, Any]", raw_fn_defs).items()}
                if isinstance(raw_fn_defs, dict)
                else {}
            ),
            channel_modes=modes_out,
            motor_ranges=ranges_out,
            gdtf_type_id=str(raw.get("gdtf_type_id") or ""),
            device_library_id=str(raw.get("device_library_id") or ""),
            family=str(raw_family) if raw_family not in (None, "") else "generic",
        )


class HydraulicNetworkSpec(msgspec.Struct, frozen=True):
    """Multi-hop hydraulic manifold / pump / check-valve & ALC 2.0 tracking topology."""

    water_input_ids: tuple[str, ...] = ()
    pipe_loss: float = 0.0  # [0.0..0.9] frictional head loss
    check_valve_decay: float = 0.0  # pressure bleed rate (0 = instant)
    alc_enabled: bool = False  # Live ALC 2.0 water-apex lamp tracking
    alc_target_id: str = ""
    alc_gain: float = 1.0

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "water_input_ids": list(self.water_input_ids),
            "pipe_loss": self.pipe_loss,
            "check_valve_decay": self.check_valve_decay,
            "alc_enabled": self.alc_enabled,
            "alc_target_id": self.alc_target_id,
            "alc_gain": self.alc_gain,
        }

    @classmethod
    def from_legacy_dict(cls, raw: Mapping[str, Any]) -> HydraulicNetworkSpec:
        raw_inputs = raw.get("water_input_ids")
        inputs = (
            tuple(str(item) for item in cast("Sequence[Any]", raw_inputs))
            if isinstance(raw_inputs, (list, tuple))
            else ()
        )
        raw_pipe = raw.get("pipe_loss")
        raw_decay = raw.get("check_valve_decay")
        raw_gain = raw.get("alc_gain")
        return cls(
            water_input_ids=inputs,
            pipe_loss=float(raw_pipe) if raw_pipe not in (None, "") else 0.0,
            check_valve_decay=float(raw_decay) if raw_decay not in (None, "") else 0.0,
            alc_enabled=bool(raw.get("alc_enabled", False)),
            alc_target_id=str(raw.get("alc_target_id") or ""),
            alc_gain=float(raw_gain) if raw_gain not in (None, "") else 1.0,
        )


class FixtureInstance(msgspec.Struct, frozen=True):
    """Patched fixture instance preserving 100% of all 15 legacy fields + optional hydraulics."""

    id: str
    def_id: str = ""
    name: str = "Fixture 1"
    universe: int = 1
    start_channel: int = 1  # 1-based DMX start address
    pos_x: float = 0.0  # TopView local X (cm)
    pos_y: float = 0.0  # TopView local Y (cm)
    pos_z: float = 0.0  # Height (cm; DEPENCE PosY)
    world_x: float = 0.0  # World X after parent transform
    world_z: float = 0.0  # World Z after parent transform
    rot_x: float = 0.0  # Installation Euler X (deg)
    rot_z: float = 0.0  # Installation Euler Z (deg)
    rot_y: float = 0.0  # World yaw Euler Y (deg)
    installation_quaternion: tuple[float, float, float, float] | None = None  # scalar-last [x, y, z, w]
    preview_physical: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    hydraulic: HydraulicNetworkSpec | None = None

    def to_legacy_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "def_id": self.def_id,
            "name": self.name,
            "universe": self.universe,
            "start_channel": self.start_channel,
            "pos_x": self.pos_x,
            "pos_y": self.pos_y,
            "pos_z": self.pos_z,
            "world_x": self.world_x,
            "world_z": self.world_z,
            "rot_x": self.rot_x,
            "rot_z": self.rot_z,
            "rot_y": self.rot_y,
            "installation_quaternion": (
                list(self.installation_quaternion) if self.installation_quaternion is not None else None
            ),
            "preview_physical": dict(self.preview_physical),
        }
        if self.hydraulic is not None:
            out["hydraulic"] = self.hydraulic.to_legacy_dict()
        return out

    @classmethod
    def from_legacy_dict(cls, raw: dict[str, Any]) -> FixtureInstance:
        q = raw.get("installation_quaternion")
        quat: tuple[float, float, float, float] | None = None
        if isinstance(q, (list, tuple)):
            q_seq = cast("Sequence[Any]", q)
            if len(q_seq) == 4:
                quat = (float(q_seq[0]), float(q_seq[1]), float(q_seq[2]), float(q_seq[3]))
        pp = raw.get("preview_physical")
        raw_hyd = raw.get("hydraulic")
        hydraulic = (
            HydraulicNetworkSpec.from_legacy_dict(cast("Mapping[str, Any]", raw_hyd))
            if isinstance(raw_hyd, Mapping)
            else None
        )
        return cls(
            id=str(raw.get("id", "")),
            def_id=str(raw.get("def_id", "")),
            name=str(raw.get("name", "Fixture")),
            universe=int(raw.get("universe", 1) or 1),
            start_channel=int(raw.get("start_channel", 1) or 1),
            pos_x=float(raw.get("pos_x", 0.0) or 0.0),
            pos_y=float(raw.get("pos_y", 0.0) or 0.0),
            pos_z=float(raw.get("pos_z", 0.0) or 0.0),
            world_x=float(raw.get("world_x", 0.0) or 0.0),
            world_z=float(raw.get("world_z", 0.0) or 0.0),
            rot_x=float(raw.get("rot_x", 0.0) or 0.0),
            rot_z=float(raw.get("rot_z", 0.0) or 0.0),
            rot_y=float(raw.get("rot_y", 0.0) or 0.0),
            installation_quaternion=quat,
            preview_physical=dict(cast("dict[str, Any]", pp)) if isinstance(pp, dict) else {},
            hydraulic=hydraulic,
        )


def resolve_fixture_position_m(
    fixture: FixtureInstance,
    owned_positions: Mapping[str, tuple[float, float, float]],
) -> tuple[float, float, float]:
    """Resolve Y-up scene coordinates in metres, including explicit positions at the origin.

    Scene edits and calibration own a metre triplet. Imported physical metadata can
    supply one too. Legacy world and local TopView coordinates use centimetres.
    """
    owned = owned_positions.get(fixture.id)
    if owned is not None:
        return owned

    physical = fixture.preview_physical
    raw = physical.get("world_position_m")
    if isinstance(raw, (list, tuple)) and physical.get("world_valid", True):
        xyz = cast("Sequence[Any]", raw)
        if len(xyz) == 3 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in xyz):
            return float(xyz[0]), float(xyz[1]), float(xyz[2])

    if fixture.world_x or fixture.world_z or physical.get("source_world_position_valid"):
        return fixture.world_x / 100.0, fixture.pos_z / 100.0, fixture.world_z / 100.0
    return fixture.pos_x / 100.0, fixture.pos_z / 100.0, fixture.pos_y / 100.0


class LogicalDevice(msgspec.Struct, frozen=True):
    """Presentation/selection wrapper folding multiple FixtureInstances into one logical node."""

    id: str
    name: str = "Logical 1"
    member_fixture_ids: tuple[str, ...] = ()
    pos_x: float = 0.0
    pos_y: float = 0.0
    local_offsets: dict[str, tuple[float, float]] = msgspec.field(default_factory=dict[str, tuple[float, float]])
    control_mode: str = "merged"  # merged | decomposed
    kind: str = "unit"  # unit | composite | package
    hidden: bool = False
    merge_group: str = ""

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "member_fixture_ids": list(self.member_fixture_ids),
            "pos_x": self.pos_x,
            "pos_y": self.pos_y,
            "local_offsets": {k: [float(v[0]), float(v[1])] for k, v in self.local_offsets.items()},
            "control_mode": self.control_mode if self.control_mode in ("merged", "decomposed") else "merged",
            "kind": self.kind if self.kind in ("unit", "composite", "package") else "unit",
            "hidden": self.hidden,
            "merge_group": self.merge_group,
        }

    @classmethod
    def from_legacy_dict(cls, raw: dict[str, Any]) -> LogicalDevice:
        offsets: dict[str, tuple[float, float]] = {}
        raw_offsets = raw.get("local_offsets")
        for k, v in (cast("dict[str, Any]", raw_offsets) if isinstance(raw_offsets, dict) else {}).items():
            if isinstance(v, (list, tuple)):
                v_seq = cast("Sequence[Any]", v)
                if len(v_seq) >= 2:
                    offsets[str(k)] = (float(v_seq[0]), float(v_seq[1]))
        mode = str(raw.get("control_mode", "merged") or "merged")
        kind = str(raw.get("kind", "unit") or "unit")
        return cls(
            id=str(raw.get("id", "")),
            name=str(raw.get("name", "Logical")),
            member_fixture_ids=tuple(str(fid) for fid in (raw.get("member_fixture_ids") or ())),
            pos_x=float(raw.get("pos_x", 0.0) or 0.0),
            pos_y=float(raw.get("pos_y", 0.0) or 0.0),
            local_offsets=offsets,
            control_mode=mode if mode in ("merged", "decomposed") else "merged",
            kind=kind if kind in ("unit", "composite", "package") else "unit",
            hidden=bool(raw.get("hidden", False)),
            merge_group=str(raw.get("merge_group", "") or ""),
        )


class FixtureGroup(msgspec.Struct, frozen=True):
    """Named fixture selection group with ordering and route-order sheet presets."""

    id: str
    name: str = "Group 1"
    color: str = "#2A4A7A"
    fixture_ids: tuple[str, ...] = ()
    base_order_fixture_ids: tuple[str, ...] = ()
    route_order_sheets: tuple[dict[str, Any], ...] = ()

    def effective_base_order(self) -> tuple[str, ...]:
        return self.base_order_fixture_ids if self.base_order_fixture_ids else self.fixture_ids

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "color": self.color,
            "fixture_ids": list(self.fixture_ids),
            "base_order_fixture_ids": list(self.effective_base_order()),
            "route_order_sheets": [dict(row) for row in self.route_order_sheets],
        }

    @classmethod
    def from_legacy_dict(cls, raw: dict[str, Any]) -> FixtureGroup:
        fids = tuple(str(fid) for fid in (raw.get("fixture_ids") or ()))
        base_order = tuple(str(fid) for fid in (raw.get("base_order_fixture_ids") or ())) or fids
        sheets = tuple(
            dict(cast("dict[str, Any]", row)) for row in (raw.get("route_order_sheets") or ()) if isinstance(row, dict)
        )
        return cls(
            id=str(raw.get("id", "")),
            name=str(raw.get("name", "Group")),
            color=str(raw.get("color", "#2A4A7A") or "#2A4A7A"),
            fixture_ids=fids,
            base_order_fixture_ids=base_order,
            route_order_sheets=sheets,
        )


__all__ = [
    "ChannelDef",
    "ChannelModeRange",
    "FixtureGroup",
    "FixtureInstance",
    "FixtureProfile",
    "HydraulicNetworkSpec",
    "LogicalDevice",
    "motor_8bit_to_16bit_pair",
    "motor_16bit_pair_to_8bit",
    "resolve_fixture_position_m",
]
