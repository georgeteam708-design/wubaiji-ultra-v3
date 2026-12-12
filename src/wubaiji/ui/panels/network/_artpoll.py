"""Pure-Python Art-Net 4 ArtPoll (0x2000) / ArtPollReply (0x2100) UDP discovery helpers.

STRICTLY ZERO PySide6 / Qt imports, ZERO global mutable singletons.
Wire-compatible with `crates/wubaiji_dmx/src/wire.rs` (Art-Net 4 Protocol Rev 14).
"""

from __future__ import annotations

import socket
import struct
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

DEFAULT_ARTNET_PORT: Final[int] = 6454
ARTNET_HEADER: Final[bytes] = b"Art-Net\x00"
ARTNET_OPCODE_POLL: Final[int] = 0x2000
ARTNET_OPCODE_POLL_REPLY: Final[int] = 0x2100
ARTNET_PROTOCOL_VERSION: Final[int] = 14
ARTPOLL_REPLY_MIN_LEN: Final[int] = 207


@dataclass(frozen=True, slots=True)
class ArtPollNodeInfo:
    """Discovered Art-Net 4 node returned by ArtPoll discovery."""

    ip: str
    short_name: str
    long_name: str
    universes: tuple[int, ...] = ()
    port_count: int = 1
    firmware: str = ""


def encode_artpoll_packet(*, talk_to_me: int = 0x00, priority: int = 0x00) -> bytes:
    """Encode a byte-exact 14-byte Art-Net 4 OpPoll (`0x2000`) discovery datagram."""
    return (
        ARTNET_HEADER
        + struct.pack("<H", ARTNET_OPCODE_POLL)
        + struct.pack(">H", ARTNET_PROTOCOL_VERSION)
        + bytes((int(talk_to_me) & 0x03, int(priority) & 0xFF))
    )


def _decode_cstr(raw: bytes) -> str:
    nul = raw.find(b"\x00")
    chunk = raw[:nul] if nul >= 0 else raw
    return chunk.decode("utf-8", errors="replace").strip()


def _extract_reply_universes(data: bytes, port_count: int) -> tuple[int, ...]:
    net_switch = data[18] & 0x7F
    sub_switch = data[19] & 0x0F
    port_types = data[174:178]
    sw_in = data[186:190]
    sw_out = data[190:194]

    universes: set[int] = set()
    limit = max(0, min(4, port_count))
    for i in range(limit):
        ptype = port_types[i]
        if ptype & 0x80:
            universes.add(((net_switch << 8) | (sub_switch << 4) | (sw_out[i] & 0x0F)) + 1)
        if ptype & 0x40:
            universes.add(((net_switch << 8) | (sub_switch << 4) | (sw_in[i] & 0x0F)) + 1)
        if ptype == 0:
            universes.add(((net_switch << 8) | (sub_switch << 4) | (sw_out[i] & 0x0F)) + 1)
    return tuple(sorted(universes))


def parse_artpoll_reply(data: bytes, source_ip: str = "") -> ArtPollNodeInfo | None:
    """Parse a standard Art-Net 4 OpPollReply (`0x2100`) datagram into `ArtPollNodeInfo`."""
    if len(data) < ARTPOLL_REPLY_MIN_LEN or data[:8] != ARTNET_HEADER:
        return None
    opcode = struct.unpack_from("<H", data, 8)[0]
    if opcode != ARTNET_OPCODE_POLL_REPLY:
        return None

    ip_bytes = data[10:14]
    ip_str = ".".join(str(b) for b in ip_bytes)
    if ip_str == "0.0.0.0" and source_ip:
        ip_str = source_ip

    firmware = f"{data[16]}.{data[17]}"
    short_name = _decode_cstr(data[26:44]) or ip_str
    long_name = _decode_cstr(data[44:108]) or short_name
    num_ports = min(4, int(struct.unpack_from(">H", data, 172)[0]))
    universes = _extract_reply_universes(data, num_ports)

    return ArtPollNodeInfo(
        ip=ip_str,
        short_name=short_name,
        long_name=long_name,
        universes=universes,
        port_count=max(1, num_ports),
        firmware=firmware,
    )


def discover_artnet_nodes(
    *,
    bind_ip: str = "0.0.0.0",
    target_ip: str = "255.255.255.255",
    port: int = DEFAULT_ARTNET_PORT,
    timeout_s: float = 0.35,
    socket_factory: Callable[[], Any] | None = None,
) -> tuple[ArtPollNodeInfo, ...]:
    """Broadcast a real 14-byte ArtPoll UDP packet and collect ArtPollReply responses.

    Uses a bounded short socket timeout so discovery never hangs. Returns an empty
    tuple when no Art-Net nodes respond on the network.
    """
    eff_timeout = max(0.05, min(3.0, float(timeout_s)))
    eff_bind = (bind_ip or "").strip() or "0.0.0.0"
    eff_target = (target_ip or "").strip() or "255.255.255.255"
    packet = encode_artpoll_packet()

    sock = socket_factory() if socket_factory is not None else socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    nodes: list[ArtPollNodeInfo] = []
    seen: set[tuple[str, str, tuple[int, ...]]] = set()
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if eff_target.endswith(".255") or eff_target == "255.255.255.255":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind((eff_bind, 0))
        sock.settimeout(min(0.08, eff_timeout))
        sock.sendto(packet, (eff_target, int(port)))

        deadline = time.monotonic() + eff_timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                break
            sock.settimeout(min(0.08, remaining))
            try:
                raw, addr = sock.recvfrom(1024)
            except TimeoutError:
                continue
            except OSError:
                break
            src_ip = str(addr[0]) if isinstance(addr, tuple) and addr else ""
            node = parse_artpoll_reply(bytes(raw), source_ip=src_ip)
            if node is None:
                continue
            key = (node.ip, node.short_name, node.universes)
            if key not in seen:
                seen.add(key)
                nodes.append(node)
    finally:
        sock.close()
    return tuple(nodes)


@dataclass(frozen=True, slots=True)
class PacingStatsSnapshot:
    """Output pacer telemetry (Hz, jitter, packet counts)."""

    running: bool = False
    target_hz: float = 40.0
    actual_hz: float = 0.0
    mean_jitter_us: float = 0.0
    max_jitter_us: float = 0.0
    packets_sent: int = 0
    errors: int = 0
    overruns: int = 0


def read_explicit_pacing_stats(
    transport: Any,
    mixer: Any,
    target_hz: float,
) -> PacingStatsSnapshot | None:
    """Read native/explicit pacing stats from transport or mixer if exposed."""
    for src in (transport, mixer):
        if src is None:
            continue
        for attr in ("pacing_stats", "get_pacing_stats", "pacer_stats"):
            provider = getattr(src, attr, None)
            if provider is None:
                continue
            raw = provider() if callable(provider) else provider
            if isinstance(raw, PacingStatsSnapshot):
                return raw
            if isinstance(raw, Mapping):
                return PacingStatsSnapshot(
                    running=bool(raw.get("running", False)),
                    target_hz=float(raw.get("target_hz", raw.get("hz", target_hz)) or target_hz),
                    actual_hz=float(raw.get("actual_hz", raw.get("hz", 0.0)) or 0.0),
                    mean_jitter_us=float(raw.get("mean_jitter_us", 0.0) or 0.0),
                    max_jitter_us=float(raw.get("max_jitter_us", 0.0) or 0.0),
                    packets_sent=int(raw.get("packets_sent", 0) or 0),
                    errors=int(raw.get("errors", raw.get("send_errors", 0)) or 0),
                    overruns=int(raw.get("overruns", 0) or 0),
                )
    return None


def sample_transport_counters(transport: Any, playback: Any) -> tuple[int, int, bool, int, bool]:
    """Read aggregate `(packets, errors, alive, playback_ticks, playback_playing)` telemetry."""
    statuses = tuple(transport.get_statuses()) if transport is not None and hasattr(transport, "get_statuses") else ()
    total_packets = sum(int(getattr(s, "packets", 0) or 0) for s in statuses)
    total_errors = sum(int(getattr(s, "errors", 0) or 0) for s in statuses)
    any_alive = any(bool(getattr(s, "alive", False)) for s in statuses)

    cur_ticks = 0
    playback_playing = False
    if playback is not None and hasattr(playback, "telemetry"):
        telem = playback.telemetry()
        cur_ticks = int(getattr(telem, "tick_index", 0) or 0)
        st_val = getattr(telem, "state", None)
        playback_playing = getattr(st_val, "name", "") == "PLAYING"
    return total_packets, total_errors, any_alive, cur_ticks, playback_playing


__all__ = [
    "ARTNET_HEADER",
    "ARTNET_OPCODE_POLL",
    "ARTNET_OPCODE_POLL_REPLY",
    "ARTNET_PROTOCOL_VERSION",
    "ARTPOLL_REPLY_MIN_LEN",
    "DEFAULT_ARTNET_PORT",
    "ArtPollNodeInfo",
    "PacingStatsSnapshot",
    "discover_artnet_nodes",
    "encode_artpoll_packet",
    "parse_artpoll_reply",
    "read_explicit_pacing_stats",
    "sample_transport_counters",
]
