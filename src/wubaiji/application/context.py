"""Single ApplicationContext & CompositionRoot wiring all L2 services and all 6 typed Pluggy registries.

Strictly Qt-free, zero global mutable singletons, strict 5-layer DAG compliant
(imports ONLY from `wubaiji.domain`, `wubaiji.ports`, and `wubaiji.application`).
"""

from __future__ import annotations

import importlib
import logging
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pluggy

from wubaiji.domain.ai import McpToolInvocation
from wubaiji.domain.dmx import OutputUniverseRoute
from wubaiji.domain.effects import EffectPresetMeta
from wubaiji.domain.enums import DmxProtocol, TrackKind, UiMode
from wubaiji.domain.fixtures import FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.ports.fakes import (
    FakeAudioEngine,
    FakeDmxTransport,
    FakeEventBus,
    FakeRender3DHost,
    FakeSettingsStore,
)
from wubaiji.ports.registries import (
    PLUGIN_PROJECT_NAME,
    IAIModePlugin,
    IAIProvider,
    IAIRegistry,
    IDmxTransport,
    IEffectPlugin,
    IEffectRegistry,
    IFixtureProfileProvider,
    IFormatCodec,
    IFormatCodecRegistry,
    IOutputSink,
    IOutputTransportRegistry,
    IPanelDescriptor,
    ITrackTypePlugin,
    ITrackTypeRegistry,
    IWorkspaceRegistry,
    create_plugin_manager,
)
from wubaiji.ports.services import (
    IAudioEngine,
    IClock,
    IEventBus,
    IRender3DHost,
    ISettingsStore,
    IUndoService,
)

from .ai_service import AIService, McpToolHandler, PolicyGate
from .commands import CommandBus, InMemoryUndoService
from .live_mixer_service import IMixerBackend, LiveMixerService, RecordEngine
from .music_guide import MusicGuide
from .playback_service import BakeService, ITimelineEvalBackend, PlaybackService
from .project_session import ProjectSession
from .selection_store import SelectionStore

_LOG = logging.getLogger(__name__)


def _try_import_module(module_name: str) -> Any | None:
    """Dynamically load an L3 plugin/infrastructure module without static DAG coupling."""
    try:
        return importlib.import_module(module_name)
    except ImportError:
        _LOG.debug("Optional built-in module %s unavailable during CompositionRoot boot", module_name)
        return None


def _register_builtin_plugins(pm: pluggy.PluginManager) -> None:
    """Auto-register all built-in Pluggy plugins cleanly without static L2 -> L3 imports."""
    codecs_mod = _try_import_module("wubaiji.infrastructure.codecs.registry")
    if codecs_mod is not None and pm.get_plugin("wubaiji_builtin_codecs") is None:
        plugin_cls = getattr(codecs_mod, "BuiltinCodecsPlugin", None)
        if plugin_cls is not None:
            pm.register(plugin_cls(), name="wubaiji_builtin_codecs")

    ai_mod = _try_import_module("wubaiji.infrastructure.ai.providers")
    if ai_mod is not None and pm.get_plugin("wubaiji_builtin_ai_providers") is None:
        plugin_cls = getattr(ai_mod, "BuiltinAIProvidersPlugin", None)
        local_cls = getattr(ai_mod, "LocalQwenProvider", None)
        deepseek_cls = getattr(ai_mod, "DeepSeekProvider", None)
        openai_cls = getattr(ai_mod, "OpenAICompatibleProvider", None)
        cfg_cls = getattr(ai_mod, "ProviderConfig", None)
        if (
            callable(plugin_cls)
            and callable(local_cls)
            and callable(deepseek_cls)
            and callable(openai_cls)
            and callable(cfg_cls)
        ):
            default_providers = (
                local_cls(),
                deepseek_cls(),
                openai_cls(
                    cfg_cls(
                        provider_id="openai_compatible",
                        base_url="https://api.openai.com/v1",
                        default_model="gpt-4o-mini",
                        api_key_env="OPENAI_API_KEY",
                        supports_grammar=False,
                        allow_insecure_local_http=False,
                    )
                ),
            )
            pm.register(plugin_cls(default_providers), name="wubaiji_builtin_ai_providers")

    tracks_mod = _try_import_module("wubaiji.plugins.tracks")
    if tracks_mod is not None and pm.get_plugin("wubaiji_builtin_tracks") is None:
        plugin_cls = getattr(tracks_mod, "BuiltinTrackTypesPlugin", None)
        if plugin_cls is not None:
            pm.register(plugin_cls(), name="wubaiji_builtin_tracks")

    effects_mod = _try_import_module("wubaiji.plugins.effects")
    if effects_mod is not None and pm.get_plugin("wubaiji_builtin_legacy_presets") is None:
        plugin_cls = getattr(effects_mod, "BuiltinLegacyPresetsPlugin", None)
        if plugin_cls is not None:
            pm.register(plugin_cls(), name="wubaiji_builtin_legacy_presets")


def _make_mcp_handler(runtime: Any) -> McpToolHandler:
    def _invoke(invocation: McpToolInvocation, _document: ProjectDocument) -> Mapping[str, Any]:
        return cast("Mapping[str, Any]", runtime.call_tool(invocation.tool_name, invocation.arguments))

    return _invoke


class SystemClock:
    """Default production `IClock` backed by `time.monotonic_ns()` and `time.time()`."""

    def monotonic_s(self) -> float:
        return time.monotonic_ns() / 1_000_000_000.0

    def monotonic_us(self) -> int:
        return time.monotonic_ns() // 1_000

    def wall_timestamp_s(self) -> float:
        return time.time()


# =============================================================================
# All 6 Typed Extension Registries (Zero Global Mutable Singletons)
# =============================================================================


class WorkspaceRegistry:
    """Typed `IWorkspaceRegistry` indexing pluggable workspace panels."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._panels: dict[str, IPanelDescriptor] = {}

    def register_panel(self, panel: IPanelDescriptor) -> None:
        pid = panel.descriptor.panel_id.strip()
        if not pid:
            raise ValueError("PanelDescriptor.panel_id must be non-empty")
        with self._lock:
            self._panels[pid] = panel

    def unregister_panel(self, panel_id: str) -> None:
        with self._lock:
            self._panels.pop(panel_id.strip(), None)

    def get_panel(self, panel_id: str) -> IPanelDescriptor | None:
        with self._lock:
            return self._panels.get(panel_id.strip())

    def list_panels(
        self,
        *,
        ui_mode: UiMode | None = None,
        workspace_preset: str | None = None,
    ) -> tuple[IPanelDescriptor, ...]:
        with self._lock:
            items = list(self._panels.values())
        filtered: list[IPanelDescriptor] = []
        for panel in items:
            desc = panel.descriptor
            if ui_mode is not None and ui_mode not in desc.supported_ui_modes:
                continue
            if workspace_preset is not None and workspace_preset not in desc.workspace_presets:
                continue
            filtered.append(panel)
        filtered.sort(key=lambda p: (p.descriptor.order, p.descriptor.panel_id))
        return tuple(filtered)


class TrackTypeRegistry:
    """Typed `ITrackTypeRegistry` for polymorphic timeline track type plugins."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._plugins: dict[tuple[TrackKind, str], ITrackTypePlugin] = {}

    def register(self, plugin: ITrackTypePlugin) -> None:
        key = (plugin.track_kind, plugin.custom_kind_id if plugin.track_kind == TrackKind.CUSTOM else "")
        with self._lock:
            self._plugins[key] = plugin

    def get(self, kind: TrackKind, custom_kind_id: str = "") -> ITrackTypePlugin | None:
        key = (kind, custom_kind_id if kind == TrackKind.CUSTOM else "")
        with self._lock:
            return self._plugins.get(key)

    def list_all(self) -> tuple[ITrackTypePlugin, ...]:
        with self._lock:
            return tuple(self._plugins.values())


class EffectRegistry:
    """Typed `IEffectRegistry` unifying effect plugins & fixture profile providers."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._effect_plugins: dict[str, IEffectPlugin] = {}
        self._presets: dict[str, EffectPresetMeta] = {}
        self._preset_owner: dict[str, str] = {}
        self._fixture_providers: dict[str, IFixtureProfileProvider] = {}

    def register_effect_plugin(self, plugin: IEffectPlugin) -> None:
        pid = plugin.plugin_id.strip()
        if not pid:
            raise ValueError("IEffectPlugin.plugin_id must be non-empty")
        presets = plugin.list_presets()
        with self._lock:
            self._effect_plugins[pid] = plugin
            for meta in presets:
                self._presets[meta.preset_id] = meta
                self._preset_owner[meta.preset_id] = pid

    def register_fixture_provider(self, provider: IFixtureProfileProvider) -> None:
        pid = provider.provider_id.strip()
        if not pid:
            raise ValueError("IFixtureProfileProvider.provider_id must be non-empty")
        with self._lock:
            self._fixture_providers[pid] = provider

    def get_plugin_for_preset(self, preset_id: str) -> IEffectPlugin | None:
        with self._lock:
            owner = self._preset_owner.get(preset_id)
            return self._effect_plugins.get(owner) if owner is not None else None

    def get_preset(self, preset_id: str) -> EffectPresetMeta | None:
        with self._lock:
            return self._presets.get(preset_id)

    def search_presets(
        self,
        query: str = "",
        *,
        kind: str | None = None,
        category: str | None = None,
        tag: str | None = None,
    ) -> tuple[EffectPresetMeta, ...]:
        q = query.strip().lower()
        with self._lock:
            items = list(self._presets.values())
        matches: list[EffectPresetMeta] = []
        for meta in items:
            if kind is not None and meta.kind != kind:
                continue
            if category is not None and meta.category != category:
                continue
            if tag is not None and tag not in meta.tags:
                continue
            if q and not (
                q in meta.preset_id.lower()
                or q in meta.name.lower()
                or q in meta.category.lower()
                or q in meta.description.lower()
                or any(q in t.lower() for t in meta.tags)
            ):
                continue
            matches.append(meta)
        return tuple(matches)

    def get_fixture_profile(self, profile_id: str) -> FixtureProfile | None:
        with self._lock:
            providers = tuple(self._fixture_providers.values())
        for provider in providers:
            found = provider.get_profile(profile_id)
            if found is not None:
                return found
        return None

    def list_fixture_profiles(self) -> tuple[FixtureProfile, ...]:
        with self._lock:
            providers = tuple(self._fixture_providers.values())
        out: list[FixtureProfile] = []
        seen: set[str] = set()
        for provider in providers:
            for profile in provider.list_profiles():
                if profile.id not in seen:
                    seen.add(profile.id)
                    out.append(profile)
        return tuple(out)


class AIRegistry:
    """Typed `IAIRegistry` indexing LLM providers and domain AI authoring mode plugins."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._providers: dict[str, IAIProvider] = {}
        self._modes: dict[str, IAIModePlugin] = {}

    def register_provider(self, provider: IAIProvider) -> None:
        pid = provider.provider_id.strip()
        if not pid:
            raise ValueError("IAIProvider.provider_id must be non-empty")
        with self._lock:
            self._providers[pid] = provider

    def register_mode(self, mode: IAIModePlugin) -> None:
        mid = mode.mode_id.strip()
        if not mid:
            raise ValueError("IAIModePlugin.mode_id must be non-empty")
        with self._lock:
            self._modes[mid] = mode

    def get_provider(self, provider_id: str) -> IAIProvider | None:
        with self._lock:
            return self._providers.get(provider_id.strip())

    def get_mode(self, mode_id: str) -> IAIModePlugin | None:
        with self._lock:
            return self._modes.get(mode_id.strip())

    def list_providers(self) -> tuple[IAIProvider, ...]:
        with self._lock:
            return tuple(self._providers.values())

    def list_modes(self) -> tuple[IAIModePlugin, ...]:
        with self._lock:
            return tuple(self._modes.values())


class FormatCodecRegistry:
    """Typed `IFormatCodecRegistry` for headless import/export format codecs."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._codecs: dict[str, IFormatCodec] = {}

    def register(self, codec: IFormatCodec) -> None:
        cid = codec.descriptor.codec_id.strip().lower()
        if not cid:
            raise ValueError("CodecDescriptor.codec_id must be non-empty")
        with self._lock:
            self._codecs[cid] = codec

    def get(self, codec_id: str) -> IFormatCodec | None:
        with self._lock:
            return self._codecs.get(codec_id.strip().lower())

    def find_by_extension(self, extension: str, *, for_export: bool = False) -> tuple[IFormatCodec, ...]:
        norm = extension.strip().lower()
        if norm and not norm.startswith("."):
            norm = f".{norm}"
        if not norm:
            return ()
        with self._lock:
            items = list(self._codecs.values())
        matches: list[IFormatCodec] = []
        for codec in items:
            desc = codec.descriptor
            if for_export and not desc.can_export:
                continue
            if not for_export and not desc.can_import:
                continue
            if any(ext.lower() == norm for ext in desc.extensions):
                matches.append(codec)
        return tuple(matches)

    def list_all(self) -> tuple[IFormatCodec, ...]:
        with self._lock:
            return tuple(self._codecs.values())


class OutputTransportRegistry:
    """Typed `IOutputTransportRegistry` creating protocol-specific `IOutputSink` instances."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._factories: dict[DmxProtocol, Callable[[OutputUniverseRoute], IOutputSink]] = {}

    def register_sink_factory(
        self,
        protocol: DmxProtocol,
        factory: Callable[[OutputUniverseRoute], IOutputSink],
    ) -> None:
        with self._lock:
            self._factories[protocol] = factory

    def create_sink(self, route: OutputUniverseRoute) -> IOutputSink:
        with self._lock:
            factory = self._factories.get(route.protocol)
        if factory is None:
            raise LookupError(f"No output sink factory registered for protocol {route.protocol!r}")
        return factory(route)

    def supported_protocols(self) -> tuple[DmxProtocol, ...]:
        with self._lock:
            return tuple(self._factories.keys())


# =============================================================================
# Single CompositionRoot & ApplicationContext (Zero Global Singletons)
# =============================================================================


@dataclass(frozen=True)
class ApplicationContext:
    """Immutable CompositionRoot holding all wired L2 services, L1 ports, and 6 typed registries."""

    plugin_manager: pluggy.PluginManager
    clock: IClock
    events: IEventBus
    settings: ISettingsStore
    undo: IUndoService
    selection: SelectionStore
    session: ProjectSession
    commands: CommandBus
    mixer: LiveMixerService
    recorder: RecordEngine
    playback: PlaybackService
    music_guide: MusicGuide
    bake: BakeService
    ai: AIService
    dmx_transport: IDmxTransport
    render3d: IRender3DHost
    audio: IAudioEngine
    # All 6 commercial Pluggy extension registries
    workspaces: IWorkspaceRegistry
    track_types: ITrackTypeRegistry
    effects: IEffectRegistry
    ai_registry: IAIRegistry
    codecs: IFormatCodecRegistry
    output_transports: IOutputTransportRegistry
    # Optional L3 infrastructure & plugin domain engines (populated when `load_builtins=True`)
    native_adapters: Any = None
    mir_analyzer: Any = None
    video_exporter: Any = None
    channel_capabilities: Any = None
    effect_engine: Any = None
    matrix_slide_engine: Any = None
    matrix_slide_presets: tuple[str, ...] = ()
    matrix_pixel_engine: Any = None
    matrix_pixel_modes: tuple[str, ...] = ()
    route_runner: Any = None
    spatial_formations: tuple[str, ...] = ()
    track_linker: Any = None
    self_map: Any = None
    effect_state_hub: Any = None
    scene_state_pool: Any = None
    chase_runner: Any = None
    mcp_runtime: Any = None
    ai_harness: Any = None

    @property
    def event_bus(self) -> IEventBus:
        return self.events

    @property
    def render_host(self) -> IRender3DHost:
        return self.render3d

    @property
    def render_3d(self) -> IRender3DHost:
        return self.render3d

    @property
    def audio_engine(self) -> IAudioEngine:
        return self.audio

    @property
    def transport(self) -> IDmxTransport:
        return self.dmx_transport

    def close(self) -> None:
        """Deterministic lifecycle teardown for clean headless or GUI shutdown."""
        self.music_guide.close()
        self.playback.stop()
        self.recorder.cancel()
        self.mixer.stop_all_live_sources(clear_shape_layers=True, clear_base_layers=True, flush=False)
        self.settings.flush()
        harness_close = getattr(self.ai_harness, "close", None)
        if callable(harness_close):
            harness_close()
        for provider in self.ai_registry.list_providers():
            prov_close = getattr(provider, "close", None)
            if callable(prov_close):
                prov_close()
        self.audio.close()
        self.render3d.close()
        self.dmx_transport.close()


def _populate_registries_from_plugins(
    pm: pluggy.PluginManager,
    *,
    workspaces: IWorkspaceRegistry,
    track_types: ITrackTypeRegistry,
    effects: IEffectRegistry,
    ai_registry: IAIRegistry,
    codecs: IFormatCodecRegistry,
    output_transports: IOutputTransportRegistry,
) -> None:
    panel_batches: list[Iterable[IPanelDescriptor]] = pm.hook.wubaiji_register_panels()
    for panel_batch in panel_batches:
        for panel in panel_batch:
            workspaces.register_panel(panel)

    track_batches: list[Iterable[ITrackTypePlugin]] = pm.hook.wubaiji_register_track_types()
    for track_batch in track_batches:
        for track_plugin in track_batch:
            track_types.register(track_plugin)

    effect_batches: list[Iterable[IEffectPlugin]] = pm.hook.wubaiji_register_effects()
    for effect_batch in effect_batches:
        for eff_plugin in effect_batch:
            effects.register_effect_plugin(eff_plugin)

    profile_batches: list[Iterable[IFixtureProfileProvider]] = pm.hook.wubaiji_register_fixture_profiles()
    for profile_batch in profile_batches:
        for profile_provider in profile_batch:
            effects.register_fixture_provider(profile_provider)

    ai_provider_batches: list[Iterable[IAIProvider]] = pm.hook.wubaiji_register_ai_providers()
    for provider_batch in ai_provider_batches:
        for ai_provider in provider_batch:
            ai_registry.register_provider(ai_provider)

    ai_mode_batches: list[Iterable[IAIModePlugin]] = pm.hook.wubaiji_register_ai_modes()
    for mode_batch in ai_mode_batches:
        for ai_mode in mode_batch:
            ai_registry.register_mode(ai_mode)

    codec_batches: list[Iterable[IFormatCodec]] = pm.hook.wubaiji_register_codecs()
    for codec_batch in codec_batches:
        for codec in codec_batch:
            codecs.register(codec)

    sink_batches: list[Iterable[tuple[DmxProtocol, Callable[[OutputUniverseRoute], IOutputSink]]]] = (
        pm.hook.wubaiji_register_output_sinks()
    )
    for sink_batch in sink_batches:
        for protocol, factory in sink_batch:
            output_transports.register_sink_factory(protocol, factory)


def _resolve_event_bus(load_builtins: bool, event_bus: IEventBus | None) -> IEventBus:
    if event_bus is not None:
        return event_bus
    ev_mod = _try_import_module("wubaiji.infrastructure.event_bus") if load_builtins else None
    ev_cls = getattr(ev_mod, "PsygnalEventBus", None) if ev_mod is not None else None
    return cast("IEventBus", ev_cls()) if callable(ev_cls) else FakeEventBus()


def _resolve_settings_store(
    load_builtins: bool,
    settings_store: ISettingsStore | None,
    settings_path: Path | str | None,
) -> ISettingsStore:
    if settings_store is not None:
        return settings_store
    cfg_mod = _try_import_module("wubaiji.infrastructure.config.settings") if load_builtins else None
    cfg_cls = getattr(cfg_mod, "AppSettingsStore", None) if cfg_mod is not None else None
    if callable(cfg_cls):
        return cast("ISettingsStore", cfg_cls(path=settings_path))
    return FakeSettingsStore()


def _resolve_native_adapters(
    *,
    load_builtins: bool,
    use_native_adapters: bool,
    out_reg: IOutputTransportRegistry,
    dx12_dll_path: str | None,
    prefer_warp: bool,
    headless_3d: bool,
    eager_dx12: bool | None,
    clock: IClock,
) -> Any:
    if not (load_builtins and use_native_adapters):
        return None
    na_mod = _try_import_module("wubaiji.infrastructure.native_adapters")
    na_factory = getattr(na_mod, "create_native_runtime_adapters", None) if na_mod is not None else None
    if not callable(na_factory):
        return None
    return na_factory(
        output_registry=out_reg,
        dx12_dll_path=dx12_dll_path,
        prefer_warp=prefer_warp,
        headless_3d=headless_3d,
        eager_dx12=eager_dx12,
        clock=clock,
    )


def _resolve_audio_and_mir(
    load_builtins: bool,
    audio_engine: IAudioEngine | None,
    clock: IClock,
) -> tuple[IAudioEngine, Any]:
    mir_analyzer: Any = None
    if load_builtins:
        mir_mod = _try_import_module("wubaiji.infrastructure.audio.mir_analyzer")
        mir_cls = getattr(mir_mod, "MirAnalyzer", None) if mir_mod is not None else None
        if callable(mir_cls):
            mir_analyzer = mir_cls()
    if audio_engine is not None:
        return audio_engine, mir_analyzer
    if load_builtins:
        cap_mod = _try_import_module("wubaiji.infrastructure.audio.capture")
        aud_cls = getattr(cap_mod, "AudioEngine", None) if cap_mod is not None else None
        if callable(aud_cls):
            return cast("IAudioEngine", aud_cls(mir_analyzer=mir_analyzer, clock=clock)), mir_analyzer
    return FakeAudioEngine(), mir_analyzer


def _wire_matrix_and_spatial_engines() -> dict[str, Any]:
    out: dict[str, Any] = {
        "matrix_slide_engine": None,
        "matrix_slide_presets": (),
        "matrix_pixel_engine": None,
        "matrix_pixel_modes": (),
        "route_runner": None,
        "spatial_formations": (),
        "track_linker": None,
        "self_map": None,
        "effect_state_hub": None,
        "scene_state_pool": None,
        "chase_runner": None,
    }
    mat_mod = _try_import_module("wubaiji.plugins.matrix")
    if mat_mod is not None:
        slide_cls = getattr(mat_mod, "MatrixSlideEngine", None)
        pixel_cls = getattr(mat_mod, "MatrixPixelEngine", None)
        slide_reg = getattr(mat_mod, "SLIDE_EFFECT_REGISTRY", None)
        pixel_reg = getattr(mat_mod, "PIXEL_EFFECT_REGISTRY", None)
        if callable(slide_cls):
            out["matrix_slide_engine"] = slide_cls()
        if callable(pixel_cls):
            out["matrix_pixel_engine"] = pixel_cls()
        if isinstance(slide_reg, Mapping):
            out["matrix_slide_presets"] = tuple(str(k) for k in cast("Mapping[str, Any]", slide_reg))
        if isinstance(pixel_reg, Mapping):
            out["matrix_pixel_modes"] = tuple(str(k) for k in cast("Mapping[str, Any]", pixel_reg))

    eng_mod = _try_import_module("wubaiji.plugins.engines")
    if eng_mod is not None:
        for attr_name, key in (
            ("RouteRunnerEngine", "route_runner"),
            ("TrackLinkerEngine", "track_linker"),
            ("SelfMapEngine", "self_map"),
            ("EffectStateHub", "effect_state_hub"),
            ("SceneStatePool", "scene_state_pool"),
            ("ChaseRunner", "chase_runner"),
        ):
            cls = getattr(eng_mod, attr_name, None)
            if callable(cls):
                out[key] = cls()
        formations = getattr(eng_mod, "FORMATION_GENERATORS", None)
        if isinstance(formations, Mapping):
            out["spatial_formations"] = tuple(str(k) for k in cast("Mapping[str, Any]", formations))
        elif isinstance(formations, (tuple, list)):
            out["spatial_formations"] = tuple(str(k) for k in cast("Sequence[Any]", formations))
    return out


def _wire_mcp_and_harness(
    *,
    session: ProjectSession,
    playback: PlaybackService,
    mixer: LiveMixerService,
    undo: IUndoService,
    render: IRender3DHost,
    eff_reg: IEffectRegistry,
    ws_reg: IWorkspaceRegistry,
    audio: IAudioEngine,
    bus: IEventBus,
    ai_reg: IAIRegistry,
    clk: IClock,
    merged_mcp_handlers: dict[str, McpToolHandler],
) -> tuple[Any, Any]:
    mcp_runtime: Any = None
    ai_harness: Any = None
    mcp_mod = _try_import_module("wubaiji.infrastructure.ai.mcp_server")
    harness_mod = _try_import_module("wubaiji.infrastructure.ai.harness")
    if mcp_mod is not None:
        svc_cls = getattr(mcp_mod, "McpRuntimeServices", None)
        rt_cls = getattr(mcp_mod, "WubaijiMcpRuntime", None)
        expected_names = getattr(mcp_mod, "EXPECTED_MCP_TOOL_NAMES", ())
        if callable(svc_cls) and callable(rt_cls):
            mcp_services = svc_cls(
                session=session,
                playback=playback,
                mixer=mixer,
                undo=undo,
                render3d=render,
                effects=eff_reg,
                workspaces=ws_reg,
                audio=audio,
                event_bus=bus,
            )
            mcp_runtime = rt_cls(mcp_services)
            handler_fn = _make_mcp_handler(mcp_runtime)
            for tool_name in expected_names:
                merged_mcp_handlers.setdefault(str(tool_name), handler_fn)

    if harness_mod is not None:
        harness_cls = getattr(harness_mod, "AgentHarness", None)
        if callable(harness_cls):
            executor = mcp_runtime.as_harness_executor() if mcp_runtime is not None else None
            ai_harness = harness_cls(
                registry=ai_reg,
                session=session,
                undo_service=undo,
                tool_executor=executor,
                clock=clk,
            )
    return mcp_runtime, ai_harness


def create_application_context(
    *,
    plugins: Sequence[object] = (),
    load_builtins: bool = True,
    use_native_adapters: bool = True,
    load_entrypoints: bool = False,
    plugin_manager: pluggy.PluginManager | None = None,
    initial_document: ProjectDocument | None = None,
    clock: IClock | None = None,
    event_bus: IEventBus | None = None,
    settings_store: ISettingsStore | None = None,
    settings_path: Path | str | None = None,
    undo_service: IUndoService | None = None,
    dmx_transport: IDmxTransport | None = None,
    render_host: IRender3DHost | None = None,
    audio_engine: IAudioEngine | None = None,
    mixer_backend: IMixerBackend | None = None,
    timeline_backend: ITimelineEvalBackend | None = None,
    bake_backend_factory: Callable[[], ITimelineEvalBackend] | None = None,
    dx12_dll_path: str | None = None,
    eager_dx12: bool | None = None,
    prefer_warp: bool = False,
    headless_3d: bool = True,
    policy_gate: PolicyGate | None = None,
    mcp_handlers: Mapping[str, McpToolHandler] | None = None,
    autosave_dir: Path | str | None = None,
    workspaces: IWorkspaceRegistry | None = None,
    track_types: ITrackTypeRegistry | None = None,
    effects: IEffectRegistry | None = None,
    ai_registry: IAIRegistry | None = None,
    codecs: IFormatCodecRegistry | None = None,
    output_transports: IOutputTransportRegistry | None = None,
    initial_ui_mode: UiMode = UiMode.CLASSIC,
    initial_workspace: str = "construction",
    scene_token: str = "main",
) -> ApplicationContext:
    """CompositionRoot constructing a fresh, isolated `ApplicationContext` via Pluggy discovery."""
    pm = plugin_manager if plugin_manager is not None else create_plugin_manager()
    if load_builtins:
        _register_builtin_plugins(pm)
    for plugin in plugins:
        if not pm.is_registered(plugin):
            pm.register(plugin)
    if load_entrypoints:
        pm.load_setuptools_entrypoints(PLUGIN_PROJECT_NAME)

    ws_reg: IWorkspaceRegistry = workspaces if workspaces is not None else WorkspaceRegistry()
    tt_reg: ITrackTypeRegistry = track_types if track_types is not None else TrackTypeRegistry()
    eff_reg: IEffectRegistry = effects if effects is not None else EffectRegistry()
    ai_reg: IAIRegistry = ai_registry if ai_registry is not None else AIRegistry()
    codec_reg: IFormatCodecRegistry = codecs if codecs is not None else FormatCodecRegistry()
    out_reg: IOutputTransportRegistry = (
        output_transports if output_transports is not None else OutputTransportRegistry()
    )

    _populate_registries_from_plugins(
        pm,
        workspaces=ws_reg,
        track_types=tt_reg,
        effects=eff_reg,
        ai_registry=ai_reg,
        codecs=codec_reg,
        output_transports=out_reg,
    )

    clk: IClock = clock if clock is not None else SystemClock()
    bus = _resolve_event_bus(load_builtins, event_bus)
    settings = _resolve_settings_store(load_builtins, settings_store, settings_path)
    native_adapters = _resolve_native_adapters(
        load_builtins=load_builtins,
        use_native_adapters=use_native_adapters,
        out_reg=out_reg,
        dx12_dll_path=dx12_dll_path,
        prefer_warp=prefer_warp,
        headless_3d=headless_3d,
        eager_dx12=eager_dx12,
        clock=clk,
    )

    undo: IUndoService = (
        undo_service
        if undo_service is not None
        else (
            cast("IUndoService", native_adapters.undo_service)
            if native_adapters is not None
            else InMemoryUndoService(clock=clk)
        )
    )
    transport: IDmxTransport = (
        dmx_transport
        if dmx_transport is not None
        else (
            cast("IDmxTransport", native_adapters.dmx_transport) if native_adapters is not None else FakeDmxTransport()
        )
    )
    render: IRender3DHost = (
        render_host
        if render_host is not None
        else (cast("IRender3DHost", native_adapters.render_host) if native_adapters is not None else FakeRender3DHost())
    )
    eff_mixer_backend: IMixerBackend | None = (
        mixer_backend
        if mixer_backend is not None
        else (cast("IMixerBackend", native_adapters.mixer_backend) if native_adapters is not None else None)
    )
    eff_timeline_backend: ITimelineEvalBackend | None = (
        timeline_backend
        if timeline_backend is not None
        else (cast("ITimelineEvalBackend", native_adapters.timeline_backend) if native_adapters is not None else None)
    )
    eff_bake_factory: Callable[[], ITimelineEvalBackend] | None = (
        bake_backend_factory
        if bake_backend_factory is not None
        else (
            cast("Callable[[], ITimelineEvalBackend]", native_adapters.bake_backend_factory)
            if native_adapters is not None
            else None
        )
    )

    audio, mir_analyzer = _resolve_audio_and_mir(load_builtins, audio_engine, clk)

    doc = initial_document if initial_document is not None else ProjectDocument()
    active_prog = doc.active_program()
    active_prog_id = active_prog.id if active_prog is not None else doc.metadata.current_program_id

    selection = SelectionStore(
        event_bus=bus,
        initial_ui_mode=initial_ui_mode,
        initial_workspace=initial_workspace,
        active_programme_id=active_prog_id,
    )
    session = ProjectSession(
        initial_document=doc,
        codec_registry=codec_reg,
        undo_service=undo,
        event_bus=bus,
        clock=clk,
        autosave_dir=autosave_dir,
    )
    commands = CommandBus(session, undo, event_bus=bus, clock=clk)
    mixer = LiveMixerService(transport=transport, event_bus=bus, clock=clk, backend=eff_mixer_backend)
    recorder = RecordEngine(mixer, clock=clk, event_bus=bus)
    playback = PlaybackService(
        mixer=mixer,
        render_host=render,
        audio_engine=audio,
        event_bus=bus,
        clock=clk,
        backend=eff_timeline_backend,
        scene_token=scene_token,
    )

    def _on_document_changed_prune(doc_updated: ProjectDocument) -> None:
        selection.prune_to_document(doc_updated)

    playback.load_project(session.document)
    session.subscribe_changes(playback.load_project)
    session.subscribe_changes(_on_document_changed_prune)

    bake = BakeService(backend_factory=eff_bake_factory)

    video_exporter: Any = None
    channel_capabilities: Any = None
    effect_engine: Any = None
    engines_map: dict[str, Any] = {
        "matrix_slide_engine": None,
        "matrix_slide_presets": (),
        "matrix_pixel_engine": None,
        "matrix_pixel_modes": (),
        "route_runner": None,
        "spatial_formations": (),
        "track_linker": None,
        "self_map": None,
        "effect_state_hub": None,
        "scene_state_pool": None,
        "chase_runner": None,
    }
    mcp_runtime: Any = None
    ai_harness: Any = None
    merged_mcp_handlers: dict[str, McpToolHandler] = dict(mcp_handlers or {})

    if load_builtins:
        vid_mod = _try_import_module("wubaiji.infrastructure.video.pyav_exporter")
        vid_cls = getattr(vid_mod, "PyAvVideoExporter", None) if vid_mod is not None else None
        if callable(vid_cls):
            video_exporter = vid_cls(render, playback_service=playback, clock=clk)

        fix_mod = _try_import_module("wubaiji.plugins.fixtures")
        cap_fn = getattr(fix_mod, "create_default_capability_registry", None) if fix_mod is not None else None
        if callable(cap_fn):
            channel_capabilities = cap_fn()

        eff_mod = _try_import_module("wubaiji.plugins.effects")
        eff_eng_cls = getattr(eff_mod, "EffectEngine", None) if eff_mod is not None else None
        if callable(eff_eng_cls):
            effect_engine = eff_eng_cls(capabilities=channel_capabilities)

        engines_map = _wire_matrix_and_spatial_engines()
        mcp_runtime, ai_harness = _wire_mcp_and_harness(
            session=session,
            playback=playback,
            mixer=mixer,
            undo=undo,
            render=render,
            eff_reg=eff_reg,
            ws_reg=ws_reg,
            audio=audio,
            bus=bus,
            ai_reg=ai_reg,
            clk=clk,
            merged_mcp_handlers=merged_mcp_handlers,
        )

    ai = AIService(
        ai_reg,
        policy_gate=policy_gate,
        session=session,
        command_bus=commands,
        mixer=mixer,
        event_bus=bus,
        clock=clk,
        mcp_handlers=merged_mcp_handlers,
    )

    return ApplicationContext(
        plugin_manager=pm,
        clock=clk,
        events=bus,
        settings=settings,
        undo=undo,
        selection=selection,
        session=session,
        commands=commands,
        mixer=mixer,
        recorder=recorder,
        playback=playback,
        music_guide=MusicGuide(session, bus, audio),
        bake=bake,
        ai=ai,
        dmx_transport=transport,
        render3d=render,
        audio=audio,
        workspaces=ws_reg,
        track_types=tt_reg,
        effects=eff_reg,
        ai_registry=ai_reg,
        codecs=codec_reg,
        output_transports=out_reg,
        native_adapters=native_adapters,
        mir_analyzer=mir_analyzer,
        video_exporter=video_exporter,
        channel_capabilities=channel_capabilities,
        effect_engine=effect_engine,
        matrix_slide_engine=engines_map["matrix_slide_engine"],
        matrix_slide_presets=engines_map["matrix_slide_presets"],
        matrix_pixel_engine=engines_map["matrix_pixel_engine"],
        matrix_pixel_modes=engines_map["matrix_pixel_modes"],
        route_runner=engines_map["route_runner"],
        spatial_formations=engines_map["spatial_formations"],
        track_linker=engines_map["track_linker"],
        self_map=engines_map["self_map"],
        effect_state_hub=engines_map["effect_state_hub"],
        scene_state_pool=engines_map["scene_state_pool"],
        chase_runner=engines_map["chase_runner"],
        mcp_runtime=mcp_runtime,
        ai_harness=ai_harness,
    )


__all__ = [
    "AIRegistry",
    "ApplicationContext",
    "EffectRegistry",
    "FormatCodecRegistry",
    "OutputTransportRegistry",
    "SystemClock",
    "TrackTypeRegistry",
    "WorkspaceRegistry",
    "create_application_context",
]
