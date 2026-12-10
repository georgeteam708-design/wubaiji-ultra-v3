"""L1 Pluggy SPI HookSpecs and typed extension-point protocols & registries.

STRICTLY ZERO Qt imports, ZERO IO, ZERO global mutable singletons.
Covers all 6 commercial extension points:
  1. Workspace Panels (`IPanelDescriptor`, `IWorkspaceRegistry`)
  2. Timeline Track Types (`ITrackTypePlugin`, `ITrackTypeRegistry`)
  3. Effects & Fixture Profiles (`IEffectPlugin`, `IFixtureProfileProvider`, `IEffectRegistry`)
  4. AI Providers & Modes (`IAIProvider`, `IAIModePlugin`, `IAIRegistry`)
  5. Headless Format Codecs (`IFormatCodec`, `IFormatCodecRegistry` — zero UI dialogs)
  6. DMX Output Sinks & Transports (`IOutputSink`, `IDmxTransport`, `IOutputTransportRegistry`)
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final, Protocol, runtime_checkable

import msgspec
import pluggy

from wubaiji.domain.ai import AIModeRequest, AIPlanProposal, LocalModelManifest
from wubaiji.domain.dmx import DmxUniverseFrame, OutputUniverseRoute
from wubaiji.domain.effects import EffectPresetMeta
from wubaiji.domain.enums import DmxProtocol, TrackKind, UiMode
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, Track

PLUGIN_PROJECT_NAME: Final[str] = "wubaiji"
hookspec = pluggy.HookspecMarker(PLUGIN_PROJECT_NAME)
hookimpl = pluggy.HookimplMarker(PLUGIN_PROJECT_NAME)


# =============================================================================
# 1. Workspace Panel Extension Point
# =============================================================================


class PanelDescriptor(msgspec.Struct, frozen=True):
    """Pure UI-framework-agnostic panel metadata (concrete QWidget bound in L4 UI)."""

    panel_id: str
    title: str
    icon_name: str = ""
    default_dock_zone: str = "center"  # left | right | top | bottom | center | floating
    shortcut: str = ""
    supported_ui_modes: tuple[UiMode, ...] = (UiMode.CLASSIC, UiMode.MINIMAL)
    workspace_presets: tuple[str, ...] = ("construction", "arrangement", "control")
    closable: bool = True
    singleton: bool = True
    order: int = 100


@runtime_checkable
class IPanelDescriptor(Protocol):
    """Protocol for any pluggable workspace panel contribution."""

    @property
    def descriptor(self) -> PanelDescriptor: ...

    def create_view_model(self, services: Mapping[str, Any]) -> Any: ...


@runtime_checkable
class IWorkspaceRegistry(Protocol):
    """Typed registry of workspace panels and named layout presets."""

    def register_panel(self, panel: IPanelDescriptor) -> None: ...

    def unregister_panel(self, panel_id: str) -> None: ...

    def get_panel(self, panel_id: str) -> IPanelDescriptor | None: ...

    def list_panels(
        self,
        *,
        ui_mode: UiMode | None = None,
        workspace_preset: str | None = None,
    ) -> tuple[IPanelDescriptor, ...]: ...


# =============================================================================
# 2. Timeline Track Type Extension Point
# =============================================================================


@runtime_checkable
class ITrackTypePlugin(Protocol):
    """Extension contract for custom or built-in timeline track types."""

    @property
    def track_kind(self) -> TrackKind: ...

    @property
    def custom_kind_id(self) -> str: ...

    @property
    def display_name(self) -> str: ...

    @property
    def supports_dmx_output(self) -> bool: ...

    @property
    def supports_move_in_dry(self) -> bool: ...

    def create_default_track(self, track_id: str, name: str) -> Track: ...

    def validate_clip(self, track: Track, clip: Clip) -> tuple[str, ...]: ...


@runtime_checkable
class ITrackTypeRegistry(Protocol):
    """Typed lookup for timeline track type plugins."""

    def register(self, plugin: ITrackTypePlugin) -> None: ...

    def get(self, kind: TrackKind, custom_kind_id: str = "") -> ITrackTypePlugin | None: ...

    def list_all(self) -> tuple[ITrackTypePlugin, ...]: ...


# =============================================================================
# 3. Effects & Fixture Profiles Extension Point
# =============================================================================


class EffectEvalContext(msgspec.Struct, frozen=True):
    """Pure evaluation input for an effect plugin tick."""

    phase: float
    time_seconds: float
    bpm: float = 120.0
    params: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    audio_bands: tuple[float, ...] = ()
    beat_phase: float = 0.0


@runtime_checkable
class IEffectPlugin(Protocol):
    """Extension contract for built-in, data, WGSL, ISF, and spatial effect plugins."""

    @property
    def plugin_id(self) -> str: ...

    @property
    def editions(self) -> tuple[str, ...]: ...

    def list_presets(self) -> tuple[EffectPresetMeta, ...]: ...

    def evaluate(
        self,
        preset_id: str,
        ctx: EffectEvalContext,
        fixtures: Sequence[FixtureInstance],
    ) -> Mapping[str, Mapping[str, int]]:
        """Evaluate preset for `fixtures`, returning `{fixture_id: {channel_code: 0..255}}`."""
        ...


@runtime_checkable
class IFixtureProfileProvider(Protocol):
    """Extension contract supplying reusable FixtureProfiles (GDTF / Depence / built-in)."""

    @property
    def provider_id(self) -> str: ...

    def list_profiles(self) -> tuple[FixtureProfile, ...]: ...

    def get_profile(self, profile_id: str) -> FixtureProfile | None: ...


@runtime_checkable
class IEffectRegistry(Protocol):
    """Uniform catalog over registered effect plugins and fixture profile providers."""

    def register_effect_plugin(self, plugin: IEffectPlugin) -> None: ...

    def register_fixture_provider(self, provider: IFixtureProfileProvider) -> None: ...

    def get_preset(self, preset_id: str) -> EffectPresetMeta | None: ...

    def search_presets(
        self,
        query: str = "",
        *,
        kind: str | None = None,
        category: str | None = None,
        tag: str | None = None,
    ) -> tuple[EffectPresetMeta, ...]: ...

    def get_fixture_profile(self, profile_id: str) -> FixtureProfile | None: ...

    def list_fixture_profiles(self) -> tuple[FixtureProfile, ...]: ...


# =============================================================================
# 4. AI Providers & AI Modes Extension Point
# =============================================================================


class AICompletionRequest(msgspec.Struct, frozen=True):
    """Provider-agnostic LLM completion / grammar-constrained generation request."""

    messages: tuple[dict[str, str], ...]
    model: str = ""
    grammar: str = ""
    max_tokens: int = 2048
    temperature: float = 0.0
    cache_prompt: bool = False
    timeout_s: float = 45.0
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class AICompletionResponse(msgspec.Struct, frozen=True):
    """Normalized LLM provider completion response."""

    content: str
    model: str = ""
    finish_reason: str = "stop"
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0


@runtime_checkable
class IAIProvider(Protocol):
    """Low-level LLM backend adapter (local llama.cpp / OpenAI-compatible / cloud)."""

    @property
    def provider_id(self) -> str: ...

    @property
    def supports_grammar(self) -> bool: ...

    def is_available(self) -> bool: ...

    def complete(
        self,
        request: AICompletionRequest,
        *,
        on_token: Callable[[str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AICompletionResponse: ...

    def active_local_manifest(self) -> LocalModelManifest | None: ...


@runtime_checkable
class IAIModePlugin(Protocol):
    """High-level domain AI workflow (effect creation, post refinement, choreography, layout)."""

    @property
    def mode_id(self) -> str: ...

    @property
    def display_name(self) -> str: ...

    @property
    def requires_grammar(self) -> bool: ...

    def plan(
        self,
        request: AIModeRequest,
        project: ProjectDocument,
        provider: IAIProvider,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AIPlanProposal: ...


@runtime_checkable
class IAIRegistry(Protocol):
    """Typed registry of AI backend providers and AI mode plugins."""

    def register_provider(self, provider: IAIProvider) -> None: ...

    def register_mode(self, mode: IAIModePlugin) -> None: ...

    def get_provider(self, provider_id: str) -> IAIProvider | None: ...

    def get_mode(self, mode_id: str) -> IAIModePlugin | None: ...

    def list_providers(self) -> tuple[IAIProvider, ...]: ...

    def list_modes(self) -> tuple[IAIModePlugin, ...]: ...


# =============================================================================
# 5. Headless Format Codecs Extension Point (ZERO UI dialogs!)
# =============================================================================


class CodecDescriptor(msgspec.Struct, frozen=True):
    """Metadata describing an import/export format codec."""

    codec_id: str
    display_name: str
    extensions: tuple[str, ...]  # lowercase with leading dot, e.g. (".dmxt", ".depence")
    can_import: bool = True
    can_export: bool = False
    media_type: str = "application/octet-stream"


class CodecImportResult(msgspec.Struct, frozen=True):
    """Headless structured import outcome (warnings reported as pure strings, no dialogs)."""

    document: ProjectDocument
    warnings: tuple[str, ...] = ()
    imported_fixtures: int = 0
    imported_tracks: int = 0
    metadata: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class CodecExportResult(msgspec.Struct, frozen=True):
    """Headless structured export outcome returning raw bytes or written artifact metrics."""

    payload: bytes = b""
    warnings: tuple[str, ...] = ()
    byte_count: int = 0
    sha256_hex: str = ""


@runtime_checkable
class IFormatCodec(Protocol):
    """Headless import/export contract for .dmxt, .depence, .dfix, MVR, GDTF, OTIO, DDSF, CSV."""

    @property
    def descriptor(self) -> CodecDescriptor: ...

    def sniff(self, header_bytes: bytes, filename: str = "") -> bool: ...

    def decode(
        self,
        source: bytes,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecImportResult: ...

    def encode(
        self,
        document: ProjectDocument,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecExportResult: ...


@runtime_checkable
class IFormatCodecRegistry(Protocol):
    """Typed lookup for headless format codecs by ID or extension."""

    def register(self, codec: IFormatCodec) -> None: ...

    def get(self, codec_id: str) -> IFormatCodec | None: ...

    def find_by_extension(self, extension: str, *, for_export: bool = False) -> tuple[IFormatCodec, ...]: ...

    def list_all(self) -> tuple[IFormatCodec, ...]: ...


# =============================================================================
# 6. Hardware DMX Output Sinks & Transports (Single `_send_to_hw` Boundary!)
# =============================================================================


class SinkStatus(msgspec.Struct, frozen=True):
    """Operational telemetry snapshot of a DMX output sink."""

    protocol: DmxProtocol
    target: str
    universe: int = 0  # 0 = multi-universe
    packets: int = 0
    errors: int = 0
    alive: bool = True


@runtime_checkable
class IOutputSink(Protocol):
    """Single-protocol hardware transmitter (Art-Net 4, sACN E1.31, BEYOND SNTC, Fake)."""

    def send_dmx(self, universe: int, data: bytes) -> None:
        """Transmit an exact 512-byte DMX frame on 1-based `universe`."""
        ...

    def get_status(self) -> SinkStatus: ...

    def close(self) -> None: ...


@runtime_checkable
class IDmxTransport(Protocol):
    """Authoritative single hardware transmission boundary (replaces scattered `_send_to_hw`).

    Every universe frame reaching physical hardware MUST cross `send_frame` / `send_batch`
    after Grand Master scaling, output filtering, and SafetyInterlock enforcement.
    """

    def configure_routes(self, routes: Sequence[OutputUniverseRoute]) -> None: ...

    def send_frame(self, frame: DmxUniverseFrame) -> None: ...

    def send_batch(self, frames: Sequence[DmxUniverseFrame]) -> int:
        """Transmit a batch of changed universes; return number of packets transmitted."""
        ...

    def send_keepalive(self, universes: Sequence[int]) -> int: ...

    def get_statuses(self) -> tuple[SinkStatus, ...]: ...

    def close(self) -> None: ...


@runtime_checkable
class IOutputTransportRegistry(Protocol):
    """Factory registry creating protocol-specific IOutputSink instances."""

    def register_sink_factory(
        self,
        protocol: DmxProtocol,
        factory: Callable[[OutputUniverseRoute], IOutputSink],
    ) -> None: ...

    def create_sink(self, route: OutputUniverseRoute) -> IOutputSink: ...

    def supported_protocols(self) -> tuple[DmxProtocol, ...]: ...


# =============================================================================
# Pluggy HookSpec & Manager Factory (Zero Global Mutable State)
# =============================================================================


class WubaijiHookSpec:
    """Stable Pluggy HookSpec unifying all 6 commercial extension points."""

    @hookspec
    def wubaiji_register_panels(self) -> tuple[IPanelDescriptor, ...]:
        """Return workspace panel descriptors contributed by this plugin."""
        raise NotImplementedError

    @hookspec
    def wubaiji_register_track_types(self) -> tuple[ITrackTypePlugin, ...]:
        """Return timeline track type plugins contributed by this plugin."""
        raise NotImplementedError

    @hookspec
    def wubaiji_register_effects(self) -> tuple[IEffectPlugin, ...]:
        """Return effect plugins (builtin/data/WGSL/ISF/spatial) contributed by this plugin."""
        raise NotImplementedError

    @hookspec
    def wubaiji_register_fixture_profiles(self) -> tuple[IFixtureProfileProvider, ...]:
        """Return fixture profile providers contributed by this plugin."""
        raise NotImplementedError

    @hookspec
    def wubaiji_register_ai_providers(self) -> tuple[IAIProvider, ...]:
        """Return LLM backend providers contributed by this plugin."""
        raise NotImplementedError

    @hookspec
    def wubaiji_register_ai_modes(self) -> tuple[IAIModePlugin, ...]:
        """Return high-level AI authoring mode plugins contributed by this plugin."""
        raise NotImplementedError

    @hookspec
    def wubaiji_register_codecs(self) -> tuple[IFormatCodec, ...]:
        """Return headless import/export format codecs contributed by this plugin."""
        raise NotImplementedError

    @hookspec
    def wubaiji_register_output_sinks(
        self,
    ) -> tuple[tuple[DmxProtocol, Callable[[OutputUniverseRoute], IOutputSink]], ...]:
        """Return `(DmxProtocol, factory)` pairs for hardware DMX transport sinks."""
        raise NotImplementedError


def create_plugin_manager() -> pluggy.PluginManager:
    """Create a fresh, isolated `pluggy.PluginManager` pre-bound to `WubaijiHookSpec`."""
    manager = pluggy.PluginManager(PLUGIN_PROJECT_NAME)
    manager.add_hookspecs(WubaijiHookSpec)
    return manager


__all__ = [
    "PLUGIN_PROJECT_NAME",
    "AICompletionRequest",
    "AICompletionResponse",
    "CodecDescriptor",
    "CodecExportResult",
    "CodecImportResult",
    "EffectEvalContext",
    "IAIModePlugin",
    "IAIProvider",
    "IAIRegistry",
    "IDmxTransport",
    "IEffectPlugin",
    "IEffectRegistry",
    "IFixtureProfileProvider",
    "IFormatCodec",
    "IFormatCodecRegistry",
    "IOutputSink",
    "IOutputTransportRegistry",
    "IPanelDescriptor",
    "ITrackTypePlugin",
    "ITrackTypeRegistry",
    "IWorkspaceRegistry",
    "PanelDescriptor",
    "SinkStatus",
    "WubaijiHookSpec",
    "create_plugin_manager",
    "hookimpl",
    "hookspec",
]
