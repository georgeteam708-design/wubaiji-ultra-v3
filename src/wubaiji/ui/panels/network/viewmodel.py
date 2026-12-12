"""Pure headless ViewModels for Network DMX Output, Co-Sim, MVR-xchange, and Universe Monitor.

STRICTLY ZERO PySide6 / Qt imports. Operates on L0 domain structs & L1 service protocols.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

import ifaddr
import msgspec

from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    ZERO_UNIVERSE_BYTES,
    ChannelFilterRule,
    NetworkConfig,
    OutputUniverseRoute,
)
from wubaiji.domain.enums import DmxProtocol, InterlockState
from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure.codecs.mvr_gdtf_codec import MvrXchangeHub, MvrXchangeStation
from wubaiji.ui.panels.network._artpoll import (
    DEFAULT_ARTNET_PORT,
    ArtPollNodeInfo,
    PacingStatsSnapshot,
    discover_artnet_nodes,
    encode_artpoll_packet,
    parse_artpoll_reply,
    read_explicit_pacing_stats,
    sample_transport_counters,
)

DEFAULT_SNTC_PORT: Final[int] = 8405
DEFAULT_SACN_PORT: Final[int] = 5568
_SNTC_DOC_KEY: Final[str] = "sntc_preview_clock"
_MVR_DOC_KEY: Final[str] = "mvr_xchange"
_SNTC_SETTINGS_KEY: Final[str] = "network_sntc"
_MVR_SETTINGS_KEY: Final[str] = "network_mvr_xchange"


class MonitorSnapshotMode(StrEnum):
    """Toggle between virtual pre-GM mixer frame and physical post-GM+Interlock frame."""

    VIRTUAL_PRE_GM = "virtual_pre_gm"
    PHYSICAL_POST_GM = "physical_post_gm"


@dataclass(frozen=True, slots=True)
class NicInterfaceInfo:
    """Host network interface descriptor discovered via `ifaddr`."""

    name: str
    ip: str
    network_prefix: int
    broadcast_ip: str


@dataclass(frozen=True, slots=True)
class MvrXchangePeer:
    """Peer station visible on MVR-xchange."""

    station_uuid: str
    station_name: str
    ip: str
    port: int
    last_commit_uuid: str = ""


@dataclass(frozen=True, slots=True)
class ChannelOwnerInfo:
    """Per-channel provenance and pre/post-GM values for tooltip display."""

    channel_1based: int
    virtual_value: int
    physical_value: int
    owner_layer: str = ""
    owner_source: str = ""


def sacn_multicast_ip(universe: int) -> str:
    """ANSI E1.31 standard multicast IPv4 for 1-based universe (`239.255.HI.LO`)."""
    u = max(1, min(63999, int(universe)))
    return f"239.255.{(u >> 8) & 0xFF}.{u & 0xFF}"


def compute_directed_broadcast(ip: str, prefix_len: int) -> str:
    """Compute IPv4 directed broadcast address from IP and CIDR prefix length."""
    parts = ip.split(".")
    if len(parts) != 4:
        return "255.255.255.255"
    try:
        octets = [int(p) for p in parts]
    except ValueError:
        return "255.255.255.255"
    if any(not 0 <= o <= 255 for o in octets):
        return "255.255.255.255"
    prefix = max(0, min(32, int(prefix_len)))
    ip_int = (octets[0] << 24) | (octets[1] << 16) | (octets[2] << 8) | octets[3]
    host_mask = (1 << (32 - prefix)) - 1 if prefix < 32 else 0
    bcast = ip_int | host_mask
    return f"{(bcast >> 24) & 0xFF}.{(bcast >> 16) & 0xFF}.{(bcast >> 8) & 0xFF}.{bcast & 0xFF}"


def discover_nic_interfaces() -> tuple[NicInterfaceInfo, ...]:
    """Enumerate local IPv4 NIC interfaces cleanly via `ifaddr`."""
    results: list[NicInterfaceInfo] = [
        NicInterfaceInfo(name="Loopback (本机回环)", ip="127.0.0.1", network_prefix=8, broadcast_ip="127.255.255.255"),
    ]
    seen: set[str] = {"127.0.0.1"}
    try:
        adapters = ifaddr.get_adapters()
    except OSError:
        adapters = []
    for adapter in adapters:
        for addr in adapter.ips:
            if isinstance(addr.ip, str) and "." in addr.ip and addr.ip not in seen:
                seen.add(addr.ip)
                prefix = int(getattr(addr, "network_prefix", 24) or 24)
                bcast = compute_directed_broadcast(addr.ip, prefix)
                results.append(
                    NicInterfaceInfo(
                        name=str(adapter.nice_name or adapter.name),
                        ip=addr.ip,
                        network_prefix=prefix,
                        broadcast_ip=bcast,
                    )
                )
    return tuple(results)


def auto_expand_routes(
    universes: Sequence[int],
    *,
    protocol: DmxProtocol,
    output_mode: str,
    target_ip: str,
    sacn_priority: int = 100,
) -> tuple[OutputUniverseRoute, ...]:
    """Generate clean per-universe `OutputUniverseRoute` entries for patched universes."""
    unique_unis = sorted({max(1, int(u)) for u in universes}) or [1]
    routes: list[OutputUniverseRoute] = []
    for uni in unique_unis:
        if protocol == DmxProtocol.SACN:
            effective_ip = sacn_multicast_ip(uni) if output_mode == "multicast" else target_ip
            port = DEFAULT_SACN_PORT
        elif protocol == DmxProtocol.BEYOND_SNTC:
            effective_ip = target_ip
            port = DEFAULT_SNTC_PORT
        else:
            effective_ip = target_ip
            port = DEFAULT_ARTNET_PORT
        routes.append(
            OutputUniverseRoute(
                protocol=protocol,
                universe=uni,
                target_ip=effective_ip,
                port=port,
                output_mode=output_mode,
                sacn_priority=max(0, min(200, int(sacn_priority))),
                enabled=True,
            )
        )
    return tuple(routes)


def apply_grand_master_byte(value: int, gain: float) -> int:
    """Exact QLC+ half-up Grand Master scaling (`floor(v * gain + 0.5)`)."""
    v = max(0, min(255, int(value)))
    g = max(0.0, min(1.0, float(gain)))
    return max(0, min(255, int(v * g + 0.5)))


def compute_level_histogram(channels: bytes, bins: int = 16) -> tuple[int, ...]:
    """Compute fixed-bin distribution of 512 DMX channel levels (0..255)."""
    n_bins = max(2, min(64, int(bins)))
    counts = [0] * n_bins
    for byte in channels:
        idx = min(n_bins - 1, (byte * n_bins) // 256)
        counts[idx] += 1
    return tuple(counts)


class NetworkViewModel:
    """Pure headless ViewModel for DMX output routing, ArtPoll, SNTC, MVR-xchange, and Interlock."""

    def __init__(
        self,
        session: Any = None,
        mixer: Any = None,
        transport: Any = None,
        settings: Any = None,
        playback: Any = None,
        clock: Any = None,
    ) -> None:
        self._session = session
        self._mixer = mixer
        self._transport = transport
        self._settings = settings
        self._playback = playback
        self._clock = clock
        self._document: ProjectDocument = (
            session.document if session is not None and hasattr(session, "document") else ProjectDocument()
        )
        self._routes: list[OutputUniverseRoute] = []
        self._artpoll_nodes: list[ArtPollNodeInfo] = []
        self._mvr_peers: list[MvrXchangePeer] = []
        self._mvr_hub = MvrXchangeHub()
        self._mvr_station_uuid: str = uuid.uuid4().hex
        self._selected_nic_ip: str = "0.0.0.0"
        self._sntc_enabled: bool = False
        self._sntc_ip: str = "127.0.0.1"
        self._sntc_port: int = DEFAULT_SNTC_PORT
        self._sntc_fps: int = 30
        self._mvr_xchange_enabled: bool = False
        self._mvr_station_name: str = "Wubaiji ULTRA"
        self._pacing_hz: float = float(self._document.metadata.sample_rate or 40.0)
        self._pacing_stats = PacingStatsSnapshot(target_hz=self._pacing_hz)
        self._last_pacing_time_s: float | None = None
        self._last_pacing_packets: int = 0
        self._last_pacing_ticks: int = 0
        self._jitter_sum_us: float = 0.0
        self._jitter_samples: int = 0
        self._max_jitter_us: float = 0.0
        self._overruns: int = 0
        self._firewall_status: str = "未检测"
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._in_self_commit: bool = False
        self._hydrate_persisted_state()
        self.expand_routes_from_document()
        if self._session is not None and hasattr(self._session, "subscribe_changes"):
            unsub = self._session.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def _hydrate_persisted_state(self) -> None:
        self._hydrate_sntc_state()
        self._hydrate_mvr_state()

    def _hydrate_sntc_state(self) -> None:
        raw_sntc = self.document.unknown_fields.get(_SNTC_DOC_KEY)
        if not isinstance(raw_sntc, Mapping) and self._settings is not None and hasattr(self._settings, "get"):
            raw_sntc = self._settings.get(_SNTC_SETTINGS_KEY)
        if isinstance(raw_sntc, Mapping):
            self._sntc_enabled = bool(raw_sntc.get("enabled", self._sntc_enabled))
            ip_val = str(raw_sntc.get("ip") or "").strip()
            if ip_val:
                self._sntc_ip = ip_val
            port_val = raw_sntc.get("port")
            if isinstance(port_val, int):
                self._sntc_port = max(1, min(65535, port_val))
            fps_val = raw_sntc.get("fps")
            if isinstance(fps_val, int):
                self._sntc_fps = max(1, min(255, fps_val))
            self._sync_playback_sntc()
        elif self._playback is not None and hasattr(self._playback, "sntc_enabled"):
            self._sntc_enabled = bool(self._playback.sntc_enabled)

    def _hydrate_mvr_state(self) -> None:
        raw_mvr = self.document.unknown_fields.get(_MVR_DOC_KEY)
        if not isinstance(raw_mvr, Mapping) and self._settings is not None and hasattr(self._settings, "get"):
            raw_mvr = self._settings.get(_MVR_SETTINGS_KEY)
        if isinstance(raw_mvr, Mapping):
            self._mvr_xchange_enabled = bool(raw_mvr.get("enabled", self._mvr_xchange_enabled))
            st_name = str(raw_mvr.get("station_name") or "").strip()
            if st_name:
                self._mvr_station_name = st_name
            self._sync_mvr_hub()

    def _sync_playback_sntc(self) -> None:
        if self._playback is not None and hasattr(self._playback, "set_sntc_enabled"):
            self._playback.set_sntc_enabled(self._sntc_enabled)

    def _sync_mvr_hub(self) -> None:
        if self._mvr_xchange_enabled:
            station = MvrXchangeStation(
                station_uuid=self._mvr_station_uuid,
                station_name=self._mvr_station_name,
                host=self._selected_nic_ip if self._selected_nic_ip != "0.0.0.0" else "127.0.0.1",
            )
            self._mvr_hub.join(station)
        else:
            self._mvr_hub.leave(self._mvr_station_uuid)
        self._mvr_peers = [
            MvrXchangePeer(
                station_uuid=st.station_uuid,
                station_name=st.station_name,
                ip=st.host,
                port=st.port,
            )
            for st in self._mvr_hub.discover_stations()
        ]

    def _commit_document(self, new_doc: ProjectDocument, *, label: str, record_undo: bool = True) -> ProjectDocument:
        if self._session is not None and hasattr(self._session, "replace_document"):
            self._in_self_commit = True
            try:
                self._document = self._session.replace_document(new_doc, label=label, record_undo=record_undo)
            finally:
                self._in_self_commit = False
        else:
            self._document = new_doc
        return self._document

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def _notify(self) -> None:
        for fn in list(self._listeners):
            fn()

    def _on_session_changed(self, doc: ProjectDocument) -> None:
        self._document = doc
        if self._in_self_commit:
            return
        self._hydrate_persisted_state()
        self.expand_routes_from_document()
        self._notify()

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()

    @property
    def document(self) -> ProjectDocument:
        if self._session is not None and hasattr(self._session, "document"):
            self._document = self._session.document
        return self._document

    @property
    def network_config(self) -> NetworkConfig:
        return self.document.network_config

    @property
    def routes(self) -> tuple[OutputUniverseRoute, ...]:
        return tuple(self._routes)

    @property
    def artpoll_nodes(self) -> tuple[ArtPollNodeInfo, ...]:
        return tuple(self._artpoll_nodes)

    @property
    def mvr_peers(self) -> tuple[MvrXchangePeer, ...]:
        return tuple(self._mvr_peers)

    @property
    def selected_nic_ip(self) -> str:
        return self._selected_nic_ip

    def set_selected_nic(self, ip: str) -> None:
        self._selected_nic_ip = ip.strip() or "0.0.0.0"
        if self._settings is not None and hasattr(self._settings, "set"):
            self._settings.set("dmx_nic", self._selected_nic_ip)

    @property
    def sntc_enabled(self) -> bool:
        return self._sntc_enabled

    def set_sntc_preview_clock(
        self, enabled: bool, *, ip: str | None = None, port: int | None = None, fps: int | None = None
    ) -> None:
        self._sntc_enabled = bool(enabled)
        if ip is not None:
            self._sntc_ip = ip.strip() or "127.0.0.1"
        if port is not None:
            self._sntc_port = max(1, min(65535, int(port)))
        if fps is not None:
            self._sntc_fps = max(1, min(255, int(fps)))

        self._sync_playback_sntc()
        payload = {
            "enabled": self._sntc_enabled,
            "ip": self._sntc_ip,
            "port": self._sntc_port,
            "fps": self._sntc_fps,
        }
        if self._settings is not None and hasattr(self._settings, "set"):
            self._settings.set(_SNTC_SETTINGS_KEY, dict(payload))

        doc = self.document
        new_unknown = dict(doc.unknown_fields)
        new_unknown[_SNTC_DOC_KEY] = payload
        new_meta = (
            msgspec.structs.replace(doc.metadata, timecode_fps=float(self._sntc_fps))
            if fps is not None and doc.metadata.timecode_fps != float(self._sntc_fps)
            else doc.metadata
        )
        new_doc = msgspec.structs.replace(doc, metadata=new_meta, unknown_fields=new_unknown)
        self._commit_document(new_doc, label="更新 SNTC 预览时钟配置", record_undo=True)
        self._notify()

    @property
    def sntc_target(self) -> tuple[str, int, int]:
        return self._sntc_ip, self._sntc_port, self._sntc_fps

    @property
    def mvr_xchange_enabled(self) -> bool:
        return self._mvr_xchange_enabled

    @property
    def mvr_station_name(self) -> str:
        return self._mvr_station_name

    @property
    def mvr_hub(self) -> MvrXchangeHub:
        return self._mvr_hub

    def set_mvr_xchange_enabled(self, enabled: bool, station_name: str | None = None) -> None:
        self._mvr_xchange_enabled = bool(enabled)
        if station_name is not None and station_name.strip():
            self._mvr_station_name = station_name.strip()

        self._sync_mvr_hub()
        payload = {
            "enabled": self._mvr_xchange_enabled,
            "station_name": self._mvr_station_name,
        }
        if self._settings is not None and hasattr(self._settings, "set"):
            self._settings.set(_MVR_SETTINGS_KEY, dict(payload))

        doc = self.document
        new_unknown = dict(doc.unknown_fields)
        new_unknown[_MVR_DOC_KEY] = payload
        new_doc = msgspec.structs.replace(doc, unknown_fields=new_unknown)
        self._commit_document(new_doc, label="更新 MVR-xchange 配置", record_undo=True)
        self._notify()

    def set_mvr_peers(self, peers: Sequence[MvrXchangePeer]) -> None:
        self._mvr_peers = list(peers)

    @property
    def pacing_stats(self) -> PacingStatsSnapshot:
        return self._pacing_stats

    def update_pacing_stats(self, stats: PacingStatsSnapshot) -> None:
        self._pacing_stats = stats

    def sample_live_pacing_stats(self, *, now_s: float | None = None) -> PacingStatsSnapshot:
        """Query live transport/mixer/playback telemetry and update `pacing_stats`."""
        target_hz = float(self.document.metadata.sample_rate or self._pacing_hz or 40.0)
        explicit = read_explicit_pacing_stats(self._transport, self._mixer, target_hz)
        if explicit is not None:
            self.update_pacing_stats(explicit)
            return explicit

        now = (
            float(now_s)
            if now_s is not None
            else (float(self._clock.monotonic_s()) if self._clock is not None else time.monotonic())
        )
        total_packets, total_errors, any_alive, cur_ticks, playback_playing = sample_transport_counters(
            self._transport,
            self._playback,
        )

        actual_hz = 0.0
        if self._last_pacing_time_s is not None and now > self._last_pacing_time_s:
            dt = now - self._last_pacing_time_s
            dp = max(0, total_packets - self._last_pacing_packets)
            dticks = max(0, cur_ticks - self._last_pacing_ticks)
            n_routes = max(1, sum(1 for r in self._routes if r.enabled))
            actual_hz = (dp / n_routes) / dt if dp > 0 else (dticks / dt if dticks > 0 else 0.0)

        if actual_hz > 0.0 and target_hz > 0.0:
            measured_period = 1.0 / actual_hz
            expected_period = 1.0 / target_hz
            jitter_us = abs(measured_period - expected_period) * 1_000_000.0
            self._jitter_sum_us += jitter_us
            self._jitter_samples += 1
            self._max_jitter_us = max(self._max_jitter_us, jitter_us)
            if measured_period > expected_period * 2.0:
                self._overruns += 1

        self._last_pacing_time_s = now
        self._last_pacing_packets = total_packets
        self._last_pacing_ticks = cur_ticks

        mean_jitter = (self._jitter_sum_us / self._jitter_samples) if self._jitter_samples > 0 else 0.0
        running = bool(
            actual_hz > 0.0
            or (any_alive and total_packets > 0)
            or playback_playing
            or self.interlock_state() == InterlockState.ARMED
        )
        snap = PacingStatsSnapshot(
            running=running,
            target_hz=target_hz,
            actual_hz=actual_hz,
            mean_jitter_us=mean_jitter,
            max_jitter_us=self._max_jitter_us,
            packets_sent=total_packets,
            errors=total_errors,
            overruns=self._overruns,
        )
        self.update_pacing_stats(snap)
        return snap

    @property
    def firewall_status(self) -> str:
        return self._firewall_status

    def set_firewall_status(self, status: str) -> None:
        self._firewall_status = status

    def list_nics(self) -> tuple[NicInterfaceInfo, ...]:
        return discover_nic_interfaces()

    def update_network_config(
        self,
        *,
        protocol: DmxProtocol | None = None,
        output_mode: str | None = None,
        output_ip: str | None = None,
        output_port: int | None = None,
        sacn_priority: int | None = None,
    ) -> NetworkConfig:
        doc = self.document
        cfg = doc.network_config
        next_proto = protocol if protocol is not None else cfg.protocol
        if output_port is not None:
            next_port = output_port
        elif protocol is not None and protocol != cfg.protocol:
            next_port = (
                DEFAULT_SACN_PORT
                if next_proto == DmxProtocol.SACN
                else (DEFAULT_SNTC_PORT if next_proto == DmxProtocol.BEYOND_SNTC else DEFAULT_ARTNET_PORT)
            )
        else:
            next_port = cfg.output_port
        new_cfg = msgspec.structs.replace(
            cfg,
            protocol=next_proto,
            output_mode=output_mode if output_mode is not None else cfg.output_mode,
            output_ip=output_ip if output_ip is not None else cfg.output_ip,
            output_port=next_port,
            sacn_priority=sacn_priority if sacn_priority is not None else cfg.sacn_priority,
        )
        new_doc = msgspec.structs.replace(doc, network_config=new_cfg)
        self._commit_document(new_doc, label="更新网络输出配置", record_undo=True)
        if self._settings is not None and hasattr(self._settings, "set"):
            self._settings.set("dmx_protocol", new_cfg.protocol)
            self._settings.set("dmx_output_ip", new_cfg.output_ip)
            self._settings.set("dmx_output_port", new_cfg.output_port)
        self.expand_routes_from_document()
        return new_cfg

    def expand_routes_from_document(self) -> tuple[OutputUniverseRoute, ...]:
        doc = self.document
        cfg = doc.network_config
        fixture_unis = [fx.universe for fx in doc.fixtures]
        all_unis = sorted(set(cfg.output_universes) | set(fixture_unis)) or [1]
        self._routes = list(
            auto_expand_routes(
                all_unis,
                protocol=cfg.protocol,
                output_mode=cfg.output_mode,
                target_ip=cfg.output_ip,
                sacn_priority=cfg.sacn_priority,
            )
        )
        if self._transport is not None and hasattr(self._transport, "configure_routes"):
            self._transport.configure_routes(self._routes)
        return tuple(self._routes)

    def apply_route_override(self, index: int, route: OutputUniverseRoute) -> None:
        if 0 <= index < len(self._routes):
            self._routes[index] = route
            if self._transport is not None and hasattr(self._transport, "configure_routes"):
                self._transport.configure_routes(self._routes)

    def set_artpoll_nodes(self, nodes: Sequence[ArtPollNodeInfo]) -> None:
        self._artpoll_nodes = list(nodes)

    def interlock_state(self) -> InterlockState:
        if self._mixer is not None and hasattr(self._mixer, "interlock_state"):
            return self._mixer.interlock_state
        return InterlockState.DISARMED

    def arm_interlock(self) -> None:
        if self._mixer is not None and hasattr(self._mixer, "arm_interlock"):
            self._mixer.arm_interlock()

    def disarm_interlock(self) -> None:
        if self._mixer is not None and hasattr(self._mixer, "disarm_interlock"):
            self._mixer.disarm_interlock()

    def reset_interlock(self) -> None:
        if self._mixer is not None and hasattr(self._mixer, "reset_interlock"):
            self._mixer.reset_interlock()

    def trigger_blackout(self, reason: str = "UI Operator Blackout") -> None:
        if self._mixer is not None and hasattr(self._mixer, "trigger_blackout"):
            self._mixer.trigger_blackout(reason)


class MonitorViewModel:
    """Headless ViewModel for 512-channel DMX Monitor (pre-GM vs post-GM, owners, histogram)."""

    def __init__(self, mixer: Any = None, session: Any = None) -> None:
        self._mixer = mixer
        self._session = session
        self._universe: int = 1
        self._mode: MonitorSnapshotMode = MonitorSnapshotMode.VIRTUAL_PRE_GM
        self._frozen: bool = False
        self._peak_hold_enabled: bool = False
        self._virtual_values: bytes = ZERO_UNIVERSE_BYTES
        self._physical_values: bytes = ZERO_UNIVERSE_BYTES
        self._peak_values: bytearray = bytearray(DMX_CHANNELS_PER_UNIVERSE)
        self._owners: dict[int, tuple[str, str]] = {}
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._in_self_commit: bool = False
        if self._session is not None and hasattr(self._session, "subscribe_changes"):
            unsub = self._session.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def _notify(self) -> None:
        for fn in list(self._listeners):
            fn()

    def _on_session_changed(self, _doc: ProjectDocument) -> None:
        if self._in_self_commit:
            return
        self._peak_values[:] = ZERO_UNIVERSE_BYTES
        self._notify()

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()

    @property
    def universe(self) -> int:
        return self._universe

    def set_universe(self, universe: int) -> None:
        self._universe = max(1, min(63999, int(universe)))
        self._peak_values[:] = ZERO_UNIVERSE_BYTES

    @property
    def snapshot_mode(self) -> MonitorSnapshotMode:
        return self._mode

    def set_snapshot_mode(self, mode: MonitorSnapshotMode) -> None:
        self._mode = mode

    @property
    def frozen(self) -> bool:
        return self._frozen

    def set_frozen(self, frozen: bool) -> None:
        self._frozen = bool(frozen)

    @property
    def peak_hold_enabled(self) -> bool:
        return self._peak_hold_enabled

    def set_peak_hold_enabled(self, enabled: bool) -> None:
        self._peak_hold_enabled = bool(enabled)
        if not enabled:
            self._peak_values[:] = ZERO_UNIVERSE_BYTES

    def reset_peaks(self) -> None:
        self._peak_values[:] = ZERO_UNIVERSE_BYTES

    def set_channel_owners(self, owners: dict[int, tuple[str, str]]) -> None:
        self._owners = dict(owners)

    def refresh_from_mixer(self) -> bytes:
        if self._frozen:
            return self.active_values()
        gm = 1.0
        if self._mixer is not None and hasattr(self._mixer, "grand_master"):
            gm = float(self._mixer.grand_master())
        if self._mixer is not None and hasattr(self._mixer, "mix_universe"):
            frame = self._mixer.mix_universe(self._universe)
            self._virtual_values = frame.channels

        phys_channels: bytes | None = None
        if self._mixer is not None and hasattr(self._mixer, "physical_snapshot"):
            phys_snap = self._mixer.physical_snapshot(self._universe)
            if phys_snap is not None:
                phys_channels = phys_snap.channels
        elif self._mixer is not None and hasattr(self._mixer, "snapshot_universe"):
            snap = self._mixer.snapshot_universe(self._universe)
            if snap is not None:
                phys_channels = snap.channels
        if phys_channels is None:
            if self._mixer is not None and getattr(self._mixer, "interlock_state", None) == InterlockState.BLACKOUT:
                phys_channels = ZERO_UNIVERSE_BYTES
            else:
                phys_channels = bytes(apply_grand_master_byte(b, gm) for b in self._virtual_values)
        self._physical_values = phys_channels

        if self._mixer is not None and hasattr(self._mixer, "channel_owners"):
            raw_owners = self._mixer.channel_owners(self._universe)
            synced: dict[int, tuple[str, str]] = {}
            for idx, layers in enumerate(raw_owners):
                if idx >= DMX_CHANNELS_PER_UNIVERSE or not layers:
                    continue
                names = [getattr(lid, "name", str(lid)).lower() for lid in layers]
                synced[idx + 1] = (names[0], ", ".join(names))
            self._owners = synced

        active = self.active_values()
        if self._peak_hold_enabled:
            for i, val in enumerate(active):
                if val > self._peak_values[i]:
                    self._peak_values[i] = val
        return active

    def feed_frame(
        self, virtual_channels: bytes, *, grand_master: float = 1.0, physical_channels: bytes | None = None
    ) -> None:
        """Direct frame injection for deterministic headless tests or event-bus updates."""
        if self._frozen:
            return
        if len(virtual_channels) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError(f"Expected 512 bytes, got {len(virtual_channels)}")
        self._virtual_values = virtual_channels
        if physical_channels is not None:
            self._physical_values = physical_channels
        else:
            self._physical_values = bytes(apply_grand_master_byte(b, grand_master) for b in virtual_channels)
        active = self.active_values()
        if self._peak_hold_enabled:
            for i, val in enumerate(active):
                if val > self._peak_values[i]:
                    self._peak_values[i] = val

    def active_values(self) -> bytes:
        if self._mode == MonitorSnapshotMode.PHYSICAL_POST_GM:
            return self._physical_values
        return self._virtual_values

    def peak_values(self) -> bytes:
        return bytes(self._peak_values)

    def histogram(self, bins: int = 16) -> tuple[int, ...]:
        return compute_level_histogram(self.active_values(), bins=bins)

    def channel_owner_info(self, channel_1based: int) -> ChannelOwnerInfo:
        ch = max(1, min(DMX_CHANNELS_PER_UNIVERSE, int(channel_1based)))
        idx = ch - 1
        layer, src = self._owners.get(ch, ("", ""))
        return ChannelOwnerInfo(
            channel_1based=ch,
            virtual_value=self._virtual_values[idx],
            physical_value=self._physical_values[idx],
            owner_layer=layer,
            owner_source=src,
        )

    def set_filter_rule(self, *, is_output: bool, channels: Sequence[int]) -> ChannelFilterRule:
        rule = ChannelFilterRule(universe=self._universe, channels=tuple(sorted(set(channels))))
        if self._session is not None and hasattr(self._session, "document"):
            doc = self._session.document
            new_doc = (
                msgspec.structs.replace(doc, output_filter=rule)
                if is_output
                else msgspec.structs.replace(doc, input_filter=rule)
            )
            self._in_self_commit = True
            try:
                self._session.replace_document(new_doc, label="更新通道过滤规则", record_undo=True)
            finally:
                self._in_self_commit = False
        return rule


__all__ = [
    "DEFAULT_ARTNET_PORT",
    "DEFAULT_SACN_PORT",
    "DEFAULT_SNTC_PORT",
    "ArtPollNodeInfo",
    "ChannelOwnerInfo",
    "MonitorSnapshotMode",
    "MonitorViewModel",
    "MvrXchangePeer",
    "NetworkViewModel",
    "NicInterfaceInfo",
    "PacingStatsSnapshot",
    "apply_grand_master_byte",
    "auto_expand_routes",
    "compute_directed_broadcast",
    "compute_level_histogram",
    "discover_artnet_nodes",
    "discover_nic_interfaces",
    "encode_artpoll_packet",
    "parse_artpoll_reply",
    "sacn_multicast_ip",
]
