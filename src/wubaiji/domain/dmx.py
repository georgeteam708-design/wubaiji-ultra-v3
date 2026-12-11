"""L0 Pure Domain DMX frame, mixing, safety interlock, routing, and timecode models.

Zero Qt imports, zero IO, zero NumPy dependency required for model definitions.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final, cast

import msgspec

from .enums import DmxLayerId, DmxProtocol, MixMode, TimecodeRate

DMX_CHANNELS_PER_UNIVERSE: Final[int] = 512
ZERO_UNIVERSE_BYTES: Final[bytes] = bytes(DMX_CHANNELS_PER_UNIVERSE)
FULL_ACTIVE_MASK_BYTES: Final[bytes] = bytes([1]) * DMX_CHANNELS_PER_UNIVERSE
EMPTY_ACTIVE_MASK_BYTES: Final[bytes] = bytes(DMX_CHANNELS_PER_UNIVERSE)
DEFAULT_GRAND_MASTER_GAIN: Final[float] = 1.0

_TC_FRAME_LIMITS: Final[tuple[int, int, int, int]] = (24, 25, 30, 30)


class ChannelFilterRule(msgspec.Struct, frozen=True):
    """Per-universe 1-based DMX channel pass-through filter (1..512)."""

    universe: int = 1
    channels: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        for ch in self.channels:
            if not 1 <= ch <= DMX_CHANNELS_PER_UNIVERSE:
                raise ValueError(f"DMX channel out of 1..512 range: {ch}")

    def is_empty(self) -> bool:
        return len(self.channels) == 0

    def allows_all(self) -> bool:
        return len(self.channels) == DMX_CHANNELS_PER_UNIVERSE and len(set(self.channels)) == DMX_CHANNELS_PER_UNIVERSE

    def to_expression(self) -> str:
        """Render canonical human-readable range expression, e.g. '1-50, 100'."""
        if not self.channels:
            return ""
        if self.allows_all():
            return "ALL"
        sorted_ch = sorted(set(self.channels))
        groups: list[str] = []
        i = 0
        n = len(sorted_ch)
        while i < n:
            j = i
            while j + 1 < n and sorted_ch[j + 1] == sorted_ch[j] + 1:
                j += 1
            groups.append(f"{sorted_ch[i]}-{sorted_ch[j]}" if j > i else str(sorted_ch[i]))
            i = j + 1
        return ", ".join(groups)

    def to_legacy_dict(self) -> dict[str, Any]:
        return {"universe": int(self.universe), "channels": sorted(set(self.channels))}

    @classmethod
    def from_legacy_dict(cls, raw: dict[str, Any] | None) -> ChannelFilterRule:
        if not isinstance(raw, dict):
            return cls()
        uni = int(raw.get("universe", 1) or 1)
        chans = tuple(
            sorted(
                {
                    int(c)
                    for c in (raw.get("channels") or ())
                    if isinstance(c, int) and 1 <= c <= DMX_CHANNELS_PER_UNIVERSE
                }
            )
        )
        return cls(universe=uni, channels=chans)


class DmxFrame(msgspec.Struct, frozen=True):
    """Timestamped recorded 512-byte DMX frame stored inside a Clip."""

    universe: int
    timestamp: float
    data: bytes = ZERO_UNIVERSE_BYTES

    def __post_init__(self) -> None:
        if len(self.data) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError(f"DmxFrame.data must be exactly {DMX_CHANNELS_PER_UNIVERSE} bytes, got {len(self.data)}")


class DmxUniverseFrame(msgspec.Struct, frozen=True):
    """Live 512-byte DMX universe buffer with optional sparse active mask & revision."""

    universe: int
    channels: bytes = ZERO_UNIVERSE_BYTES
    active_mask: bytes | None = None
    revision: int = 0
    timestamp_us: int = 0

    def __post_init__(self) -> None:
        if self.universe < 0:
            raise ValueError(f"Universe must be non-negative, got {self.universe}")
        if len(self.channels) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError(
                f"DmxUniverseFrame.channels must be {DMX_CHANNELS_PER_UNIVERSE} bytes, got {len(self.channels)}"
            )
        if self.active_mask is not None and len(self.active_mask) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError(
                f"DmxUniverseFrame.active_mask must be {DMX_CHANNELS_PER_UNIVERSE} bytes, got {len(self.active_mask)}"
            )


class DmxMixRequest(msgspec.Struct, frozen=True):
    """Typed write request into one of the 15 named DMX mixing layers."""

    layer: DmxLayerId
    universe: int
    channels: bytes = ZERO_UNIVERSE_BYTES
    active_mask: bytes = FULL_ACTIVE_MASK_BYTES
    mix_mode: MixMode | None = None
    gain: float = 1.0
    anchor: bytes | None = None
    source_id: str = ""
    timestamp_us: int = 0

    def __post_init__(self) -> None:
        if len(self.channels) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError(f"DmxMixRequest.channels must be {DMX_CHANNELS_PER_UNIVERSE} bytes")
        if len(self.active_mask) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError(f"DmxMixRequest.active_mask must be {DMX_CHANNELS_PER_UNIVERSE} bytes")
        if self.anchor is not None and len(self.anchor) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError(f"DmxMixRequest.anchor must be {DMX_CHANNELS_PER_UNIVERSE} bytes")


class SafetyInterlockRule(msgspec.Struct, frozen=True):
    """Per-fixture/channel-range constraint profile for the 6-state SafetyInterlock."""

    rule_id: str
    name: str
    universe: int
    start_channel: int  # 0-based channel offset inside universe (matching legacy SafetyInterlock)
    num_channels: int
    min_values: tuple[float, ...]
    max_values: tuple[float, ...]
    max_change_rate: tuple[float, ...]
    safe_default: tuple[float, ...]
    warning_threshold: int = 1
    soft_limit_threshold: int = 3
    hard_stop_threshold: int = 6
    blackout_device_ratio: float = 0.5

    def __post_init__(self) -> None:
        n = self.num_channels
        if n <= 0 or self.start_channel < 0 or self.start_channel + n > DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError(
                f"SafetyInterlockRule slice [{self.start_channel}..{self.start_channel + n}) out of 0..512"
            )
        for field_name in ("min_values", "max_values", "max_change_rate", "safe_default"):
            seq = getattr(self, field_name)
            if len(seq) != n:
                raise ValueError(f"{self.name}.{field_name}: expected length {n}, got {len(seq)}")


class OutputUniverseRoute(msgspec.Struct, frozen=True):
    """Single universe hardware transport route (Art-Net 4 / sACN E1.31 / BEYOND SNTC)."""

    protocol: DmxProtocol = DmxProtocol.ARTNET
    universe: int = 1
    target_ip: str = "255.255.255.255"
    port: int = 6454
    output_mode: str = "broadcast"  # broadcast | unicast | multicast
    sacn_priority: int = 100
    enabled: bool = True
    keepalive_interval_s: float = 1.0


class NetworkConfig(msgspec.Struct, frozen=True):
    """Project-level DMX network transport configuration (100% legacy parity)."""

    protocol: DmxProtocol = DmxProtocol.ARTNET
    input_mode: str = "broadcast"
    input_ip: str = "0.0.0.0"
    input_universes: tuple[int, ...] = (1,)
    input_enabled: bool = False
    output_mode: str = "broadcast"
    output_ip: str = "255.255.255.255"
    output_universes: tuple[int, ...] = (1,)
    output_port: int = 6454
    sacn_priority: int = 100
    grand_master_gain: float = DEFAULT_GRAND_MASTER_GAIN

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "protocol": self.protocol.value,
            "input_mode": self.input_mode,
            "input_ip": self.input_ip,
            "input_universes": list(self.input_universes) if self.input_universes else [1],
            "input_enabled": self.input_enabled,
            "output_mode": self.output_mode,
            "output_ip": self.output_ip,
            "output_universes": list(self.output_universes) if self.output_universes else [1],
            "output_port": self.output_port,
            "sacn_priority": self.sacn_priority,
            "grand_master_gain": self.grand_master_gain,
        }

    @classmethod
    def from_legacy_dict(cls, raw: dict[str, Any] | None) -> NetworkConfig:
        if not isinstance(raw, dict):
            return cls()
        try:
            proto = DmxProtocol(str(raw.get("protocol", DmxProtocol.ARTNET.value)))
        except ValueError:
            proto = DmxProtocol.ARTNET
        raw_in = raw.get("input_universes")
        if isinstance(raw_in, list):
            in_unis = tuple(int(u) for u in cast("Sequence[Any]", raw_in) if isinstance(u, int) and u >= 1)
        else:
            in_unis = (int(raw.get("input_universe", 1) or 1),)
        raw_out = raw.get("output_universes")
        if isinstance(raw_out, list):
            out_unis = tuple(int(u) for u in cast("Sequence[Any]", raw_out) if isinstance(u, int) and u >= 1)
        else:
            out_unis = (int(raw.get("output_universe", 1) or 1),)
        raw_port = raw.get("output_port")
        raw_prio = raw.get("sacn_priority")
        raw_gm = raw.get("grand_master_gain")
        return cls(
            protocol=proto,
            input_mode=str(raw.get("input_mode", "broadcast") or "broadcast"),
            input_ip=str(raw.get("input_ip", "0.0.0.0") or "0.0.0.0"),
            input_universes=in_unis or (1,),
            input_enabled=bool(raw.get("input_enabled", False)),
            output_mode=str(raw.get("output_mode", "broadcast") or "broadcast"),
            output_ip=str(raw.get("output_ip", "255.255.255.255") or "255.255.255.255"),
            output_universes=out_unis or (1,),
            output_port=int(raw_port) if raw_port not in (None, "") else 6454,
            sacn_priority=int(raw_prio) if raw_prio not in (None, "") else 100,
            grand_master_gain=float(raw_gm) if raw_gm not in (None, "") else DEFAULT_GRAND_MASTER_GAIN,
        )


class TimecodeFrame(msgspec.Struct, frozen=True):
    """Art-Net 4 / SMPTE timecode value object with exact DF/NDF seconds decoding."""

    hours: int = 0
    minutes: int = 0
    seconds: int = 0
    frames: int = 0
    rate: TimecodeRate = TimecodeRate.FPS_25

    def is_valid(self) -> bool:
        """Exact parity with legacy `is_valid_artnet_timecode`."""
        tc_type = int(self.rate)
        if not 0 <= tc_type < len(_TC_FRAME_LIMITS):
            return False
        limits = (24, 60, 60, _TC_FRAME_LIMITS[tc_type])
        values = (self.hours, self.minutes, self.seconds, self.frames)
        if not all(0 <= v < limit for v, limit in zip(values, limits, strict=True)):
            return False
        # 29.97 Drop-Frame skips ;00 and ;01 at every minute except multiples of 10.
        is_df_skip = (
            tc_type == TimecodeRate.FPS_29_97_DF and self.seconds == 0 and self.minutes % 10 != 0 and self.frames < 2
        )
        return not is_df_skip

    def to_seconds(self) -> float | None:
        """Exact parity with legacy `artnet_timecode_seconds`."""
        if not self.is_valid():
            return None
        tc_type = int(self.rate)
        nominal_fps = _TC_FRAME_LIMITS[tc_type]
        frame_index = ((self.hours * 60 + self.minutes) * 60 + self.seconds) * nominal_fps + self.frames
        if tc_type == TimecodeRate.FPS_29_97_DF:
            total_minutes = self.hours * 60 + self.minutes
            frame_index -= 2 * (total_minutes - total_minutes // 10)
            return frame_index * 1001.0 / 30000.0
        return frame_index / float(nominal_fps)

    def format_label(self) -> str:
        sep = ";" if self.rate == TimecodeRate.FPS_29_97_DF else ":"
        return f"{self.hours:02d}:{self.minutes:02d}:{self.seconds:02d}{sep}{self.frames:02d}"


__all__ = [
    "DEFAULT_GRAND_MASTER_GAIN",
    "DMX_CHANNELS_PER_UNIVERSE",
    "EMPTY_ACTIVE_MASK_BYTES",
    "FULL_ACTIVE_MASK_BYTES",
    "ZERO_UNIVERSE_BYTES",
    "ChannelFilterRule",
    "DmxFrame",
    "DmxMixRequest",
    "DmxUniverseFrame",
    "NetworkConfig",
    "OutputUniverseRoute",
    "SafetyInterlockRule",
    "TimecodeFrame",
]
