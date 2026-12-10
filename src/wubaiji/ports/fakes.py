"""L1 Reusable, strict-typed in-memory test fakes for Tier-1 headless unit testing.

STRICTLY ZERO Qt imports, ZERO sockets, ZERO disk IO, ZERO native DLLs.
Every fake structurally satisfies its corresponding L1 Protocol (`runtime_checkable`).
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from wubaiji.domain.ai import LocalModelManifest
from wubaiji.domain.audio import AudioFeatures, BeatGrid, MusicStructureEvent
from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    DmxUniverseFrame,
    OutputUniverseRoute,
)
from wubaiji.domain.enums import DmxProtocol, RenderBackendKind, Visual3DMode

from .registries import (
    AICompletionRequest,
    AICompletionResponse,
    SinkStatus,
)
from .services import (
    OfflineRenderFrame,
    OfflineRenderSpec,
    SpatialPoseOverride,
    UnsubscribeFn,
)


class FakeClock:
    """Deterministic controllable clock satisfying `IClock`."""

    def __init__(self, initial_monotonic_s: float = 0.0, initial_wall_s: float = 1_700_000_000.0) -> None:
        self._mono_s = float(initial_monotonic_s)
        self._wall_s = float(initial_wall_s)

    def advance(self, delta_s: float) -> None:
        if delta_s < 0.0:
            raise ValueError("FakeClock cannot advance backwards")
        self._mono_s += delta_s
        self._wall_s += delta_s

    def set_monotonic(self, seconds: float) -> None:
        self._mono_s = float(seconds)

    def monotonic_s(self) -> float:
        return self._mono_s

    def monotonic_us(self) -> int:
        return round(self._mono_s * 1_000_000.0)

    def wall_timestamp_s(self) -> float:
        return self._wall_s


class FakeEventBus:
    """Synchronous in-memory pub/sub bus satisfying `IEventBus` with full publish log."""

    def __init__(self) -> None:
        self._handlers: dict[str, list[Callable[[Any], None]]] = defaultdict(list)
        self.published: list[tuple[str, Any]] = []

    def publish(self, topic: str, payload: Any) -> None:
        self.published.append((topic, payload))
        for handler in list(self._handlers.get(topic, ())):
            handler(payload)

    def subscribe(self, topic: str, handler: Callable[[Any], None]) -> UnsubscribeFn:
        bucket = self._handlers[topic]
        bucket.append(handler)

        def _unsubscribe() -> None:
            if handler in bucket:
                bucket.remove(handler)

        return _unsubscribe

    def subscriber_count(self, topic: str) -> int:
        return len(self._handlers.get(topic, ()))


class FakeSettingsStore:
    """In-memory key-value store satisfying `ISettingsStore`."""

    def __init__(self, initial: Mapping[str, Any] | None = None) -> None:
        self._data: dict[str, Any] = dict(initial or {})
        self.flush_count: int = 0

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value

    def delete(self, key: str) -> None:
        self._data.pop(key, None)

    def all_keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._data.keys()))

    def flush(self) -> None:
        self.flush_count += 1


class FakeDmxTransport:
    """In-memory DMX transmitter satisfying BOTH `IOutputSink` and `IDmxTransport`."""

    def __init__(
        self,
        *,
        protocol: DmxProtocol = DmxProtocol.ARTNET,
        target: str = "127.0.0.1",
        fail_on_send: bool = False,
    ) -> None:
        self.protocol = protocol
        self.target = target
        self.fail_on_send = fail_on_send
        self.routes: tuple[OutputUniverseRoute, ...] = ()
        self.sent_frames: list[DmxUniverseFrame] = []
        self.latest_by_universe: dict[int, bytes] = {}
        self.keepalive_calls: list[tuple[int, ...]] = []
        self.packets: int = 0
        self.errors: int = 0
        self.closed: bool = False

    def configure_routes(self, routes: Sequence[OutputUniverseRoute]) -> None:
        self.routes = tuple(routes)

    def send_dmx(self, universe: int, data: bytes) -> None:
        if len(data) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError(f"Expected {DMX_CHANNELS_PER_UNIVERSE} DMX bytes, got {len(data)}")
        self.send_frame(DmxUniverseFrame(universe=universe, channels=data))

    def send_frame(self, frame: DmxUniverseFrame) -> None:
        if self.closed:
            raise RuntimeError("FakeDmxTransport is closed")
        if self.fail_on_send:
            self.errors += 1
            raise OSError("Injected FakeDmxTransport send failure")
        self.sent_frames.append(frame)
        self.latest_by_universe[frame.universe] = frame.channels
        self.packets += 1

    def send_batch(self, frames: Sequence[DmxUniverseFrame]) -> int:
        sent = 0
        for frame in frames:
            self.send_frame(frame)
            sent += 1
        return sent

    def send_keepalive(self, universes: Sequence[int]) -> int:
        uni_tuple = tuple(int(u) for u in universes)
        self.keepalive_calls.append(uni_tuple)
        self.packets += len(uni_tuple)
        return len(uni_tuple)

    def get_status(self) -> SinkStatus:
        return SinkStatus(
            protocol=self.protocol,
            target=self.target,
            universe=0,
            packets=self.packets,
            errors=self.errors,
            alive=not self.closed,
        )

    def get_statuses(self) -> tuple[SinkStatus, ...]:
        return (self.get_status(),)

    def close(self) -> None:
        self.closed = True


class FakeRender3DHost:
    """In-memory headless 3D host satisfying `IRender3DHost` with full call capture."""

    def __init__(
        self,
        *,
        backend_kind: RenderBackendKind = RenderBackendKind.HEADLESS_NULL,
        ready: bool = True,
    ) -> None:
        self._backend_kind = backend_kind
        self._ready = ready
        self.viewport: tuple[int, int, float, bool] = (1280, 720, 1.0, True)
        self.visual_mode: Visual3DMode = Visual3DMode.FANTASY_AAA
        self.soft_kuwahara: bool = False
        self.environment_state: dict[str, Any] = {
            "visual_mode": Visual3DMode.FANTASY_AAA,
            "soft_kuwahara": False,
            "hdr_preview": True,
            "solar_hour": 10.5,
            "cloud_cover": 0.45,
            "clouds_enabled": True,
            "atmosphere_enabled": True,
            "water_enabled": True,
            "reflection_enabled": True,
            "water_y": -0.02,
            "art": {
                "sky": True,
                "weather": True,
                "ocean": True,
                "cloud_coverage_bias": 0.0,
                "cloud_altitude_km": 1.4,
                "wave_scale": 1.0,
                "aerial": True,
                "aerial_distance_m": 4200.0,
                "stars": True,
                "aurora": False,
                "moon": True,
            },
            "lighting_policy": {
                "enabled": False,
                "integrated_lamps": True,
                "lamp_intensity": 10.0,
                "range_m": 22.0,
                "inner_degrees": 25.0,
                "outer_degrees": 60.0,
                "source_radius_m": 0.15,
                "source_response": 0.18,
                "volume_response": 1.0,
                "night_lamp_only": False,
            },
        }
        self.environment_updates: list[dict[str, Any]] = []
        self.pushed_dmx: list[tuple[str, tuple[DmxUniverseFrame, ...], dict[str, Any]]] = []
        self.published_clocks: list[tuple[str, str, int, int, bool]] = []
        self.pushed_poses: list[tuple[SpatialPoseOverride, ...]] = []
        self.submitted_commands_fb: list[bytes] = []
        self.query_handler: Callable[[bytes], bytes] | None = None
        self._event_queue: list[bytes] = []
        self.closed: bool = False

    @property
    def backend_kind(self) -> RenderBackendKind:
        return self._backend_kind

    @property
    def is_ready(self) -> bool:
        return self._ready and not self.closed

    def enqueue_event_fb(self, fb_bytes: bytes) -> None:
        self._event_queue.append(fb_bytes)

    def configure_viewport(
        self,
        physical_width: int,
        physical_height: int,
        dpi_scale: float,
        *,
        visible: bool,
    ) -> None:
        self.viewport = (physical_width, physical_height, dpi_scale, visible)

    def set_visual_mode(
        self,
        mode: Visual3DMode,
        *,
        soft_kuwahara: bool = False,
        instant: bool = False,
    ) -> None:
        _ = instant
        self.visual_mode = mode
        self.soft_kuwahara = soft_kuwahara
        self.environment_state["visual_mode"] = mode
        self.environment_state["soft_kuwahara"] = bool(soft_kuwahara)

    @staticmethod
    def _apply_lighting_source(lp_map: dict[str, Any], source: str) -> None:
        src = source.strip().lower()
        if src in ("legacy_compat", "legacy"):
            lp_map["enabled"] = False
            lp_map["night_lamp_only"] = False
        elif src in ("physical_sky", "actual"):
            lp_map["enabled"] = True
            lp_map["integrated_lamps"] = True
            lp_map["night_lamp_only"] = False
        elif src == "night_stage":
            lp_map["enabled"] = True
            lp_map["integrated_lamps"] = True
            lp_map["night_lamp_only"] = True

    def set_environment_state(
        self,
        *,
        instant: bool = False,
        art: Mapping[str, Any] | None = None,
        lighting_policy: Mapping[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        _ = instant
        art_map: dict[str, Any] = dict(self.environment_state["art"])
        lp_map: dict[str, Any] = dict(self.environment_state["lighting_policy"])
        for key, value in kwargs.items():
            if value is None:
                continue
            if key == "water_reflection":
                self.environment_state["reflection_enabled"] = bool(value)
            elif key == "lighting_source":
                self._apply_lighting_source(lp_map, str(value))
            elif key in art_map:
                art_map[key] = value
            elif key in lp_map:
                lp_map[key] = value
            else:
                self.environment_state[key] = value
        if art is not None:
            art_map.update({k: v for k, v in art.items() if v is not None})
        if lighting_policy is not None:
            lp_map.update({k: v for k, v in lighting_policy.items() if v is not None})
        self.environment_state["art"] = art_map
        self.environment_state["lighting_policy"] = lp_map
        if kwargs.get("visual_mode") is not None:
            self.visual_mode = Visual3DMode(int(kwargs["visual_mode"]))
            self.environment_state["visual_mode"] = self.visual_mode
        if kwargs.get("soft_kuwahara") is not None:
            self.soft_kuwahara = bool(kwargs["soft_kuwahara"])
            self.environment_state["soft_kuwahara"] = self.soft_kuwahara
        self.environment_updates.append(
            {
                **self.environment_state,
                "art": dict(art_map),
                "lighting_policy": dict(lp_map),
            }
        )

    def push_dmx_universes(
        self,
        scene_token: str,
        frames: Sequence[DmxUniverseFrame],
        *,
        tick: int,
        sequence: int,
        seconds: float,
        authored_seconds: float | None = None,
        playing: bool = False,
        is_cut: bool = False,
    ) -> None:
        self.pushed_dmx.append(
            (
                scene_token,
                tuple(frames),
                {
                    "tick": tick,
                    "sequence": sequence,
                    "seconds": seconds,
                    "authored_seconds": authored_seconds,
                    "playing": playing,
                    "is_cut": is_cut,
                },
            )
        )

    def publish_programme_clock(
        self,
        scene_token: str,
        programme_id: str,
        revision: int,
        position_us: int,
        *,
        playing: bool,
    ) -> None:
        self.published_clocks.append((scene_token, programme_id, revision, position_us, playing))

    def push_spatial_poses(self, poses: Sequence[SpatialPoseOverride]) -> None:
        self.pushed_poses.append(tuple(poses))

    def submit_command_fb(self, fb_bytes: bytes) -> None:
        self.submitted_commands_fb.append(bytes(fb_bytes))

    def query_fb(self, req_fb_bytes: bytes) -> bytes:
        if self.query_handler is not None:
            return self.query_handler(req_fb_bytes)
        return b""

    def poll_events_fb(self) -> bytes | None:
        if not self._event_queue:
            return None
        return self._event_queue.pop(0)

    def render_offline_frame(
        self,
        spec: OfflineRenderSpec,
        frames: Sequence[DmxUniverseFrame] = (),
    ) -> OfflineRenderFrame:
        bpp = 8 if spec.pixel_format == "rgba16f" else 4
        stride = spec.width * bpp
        seed = hashlib.sha256(
            f"{spec.frame_index}:{spec.show_seconds:.6f}:{self.visual_mode}:{len(frames)}".encode()
        ).digest()
        row = (seed * ((stride // len(seed)) + 1))[:stride]
        pixels = row * spec.height
        digest = hashlib.sha256(pixels).hexdigest()
        return OfflineRenderFrame(
            width=spec.width,
            height=spec.height,
            stride_bytes=stride,
            pixel_format=spec.pixel_format,
            pixels=pixels,
            sha256_hex=digest,
        )

    def close(self) -> None:
        self.closed = True


class FakeAudioEngine:
    """In-memory deterministic audio playback & MIR feature engine satisfying `IAudioEngine`."""

    def __init__(
        self,
        *,
        duration_s: float = 180.0,
        features: AudioFeatures | None = None,
        structure_event: MusicStructureEvent | None = None,
    ) -> None:
        self.loaded_path: str = ""
        self._duration_s = float(duration_s)
        self._position_s: float = 0.0
        self._playing: bool = False
        self._features = features or AudioFeatures(bpm=120.0, duration=duration_s)
        self._structure_event = structure_event
        self.closed: bool = False

    def load_file(self, path: str) -> float:
        self.loaded_path = path
        self._position_s = 0.0
        return self._duration_s

    def play(self, start_time_s: float = 0.0) -> None:
        self._position_s = max(0.0, float(start_time_s))
        self._playing = True

    def pause(self) -> None:
        self._playing = False

    def stop(self) -> None:
        self._playing = False
        self._position_s = 0.0

    def seek(self, position_s: float) -> None:
        self._position_s = max(0.0, min(self._duration_s, float(position_s)))

    def position_s(self) -> float:
        return self._position_s

    def is_playing(self) -> bool:
        return self._playing

    def extract_features(self, path: str, *, use_neural: bool = True) -> AudioFeatures:
        _ = (path, use_neural)
        return self._features

    def beat_grid(self) -> BeatGrid | None:
        return self._features.beat_grid()

    def current_structure_event(self) -> MusicStructureEvent | None:
        return self._structure_event

    def close(self) -> None:
        self._playing = False
        self.closed = True


class FakeAIProvider:
    """Scriptable deterministic LLM backend satisfying `IAIProvider`."""

    def __init__(
        self,
        *,
        provider_id: str = "fake_ai",
        responses: Sequence[str] = (),
        supports_grammar: bool = True,
        available: bool = True,
        manifest: LocalModelManifest | None = None,
    ) -> None:
        self._provider_id = provider_id
        self._responses = list(responses)
        self._supports_grammar = supports_grammar
        self._available = available
        self._manifest = manifest
        self.requests: list[AICompletionRequest] = []

    @property
    def provider_id(self) -> str:
        return self._provider_id

    @property
    def supports_grammar(self) -> bool:
        return self._supports_grammar

    def is_available(self) -> bool:
        return self._available

    def complete(
        self,
        request: AICompletionRequest,
        *,
        on_token: Callable[[str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AICompletionResponse:
        if is_cancelled is not None and is_cancelled():
            raise RuntimeError("FakeAIProvider request cancelled")
        self.requests.append(request)
        content = self._responses.pop(0) if self._responses else "{}"
        if on_token is not None:
            on_token(content)
        return AICompletionResponse(
            content=content,
            model=request.model or "fake-model",
            finish_reason="stop",
            prompt_tokens=len(str(request.messages)),
            completion_tokens=len(content),
            latency_ms=1.0,
        )

    def active_local_manifest(self) -> LocalModelManifest | None:
        return self._manifest


__all__ = [
    "FakeAIProvider",
    "FakeAudioEngine",
    "FakeClock",
    "FakeDmxTransport",
    "FakeEventBus",
    "FakeRender3DHost",
    "FakeSettingsStore",
]
