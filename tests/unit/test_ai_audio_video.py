"""Tier-1 headless unit tests for L3 AI, FastMCP, Audio/MIR, and LGPL PyAV Video infrastructure.

Strictly ZERO Qt imports, ZERO live network sockets, ZERO external ffmpeg.exe subprocesses.
All dependencies use L1 protocols, fakes (`wubaiji.ports.fakes`), `httpx.MockTransport`,
and temporary files under pytest `tmp_path`.
"""

from __future__ import annotations

import ast
import hashlib
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import msgspec
import numpy as np
import pytest
import soundfile as sf

from wubaiji.domain.ai import (
    McpToolInvocation,
    PolicyOutcome,
)
from wubaiji.domain.audio import AudioModulationRule, MusicStructureEvent
from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    DmxMixRequest,
    DmxUniverseFrame,
    SafetyInterlockRule,
)
from wubaiji.domain.enums import DmxLayerId, InterlockState, PlaybackState
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import DocumentSnapshotRef, ProjectDocument, UndoPatch
from wubaiji.infrastructure.ai import (
    ENV_AI_EFFECT_HOME,
    EXPECTED_MCP_TOOL_NAMES,
    MICRO_SCULPT_LATENCY_BUDGET_MS,
    VETOED_AI_MODES,
    AgentHarness,
    AIProviderCancelledError,
    AIProviderError,
    ApprovalDecision,
    ApprovalPolicy,
    BudgetExceededError,
    BudgetTracker,
    CompactionConfig,
    DeepSeekProvider,
    ExecutionBudget,
    GrammarValidationError,
    InMemoryAIRegistry,
    LlamaServerManager,
    LocalQwenProvider,
    McpRuntimeServices,
    MicroSculptSession,
    PolicyGate,
    ProviderConfig,
    WubaijiMcpRuntime,
    build_launch_command,
    compact_messages,
    create_in_memory_tracer,
    decode_compact_qfpyro,
    default_qwen4_manifest,
    discover_bundles,
    ensure_vertical_mode_allowed,
    expand_compact_qfpyro,
    grammar_for_id,
    preview_micro_sculpt,
    register_builtin_ai_providers,
    register_bundle,
    sha256_file,
    validate_bundle,
    validate_clip_post_program,
    validate_effect_program_v3,
    validate_strict_expression,
)
from wubaiji.infrastructure.audio import (
    AudioDeviceInfo,
    AudioEngine,
    AudioParamModulator,
    BPMDetector,
    CaptureStats,
    MirAnalyzer,
    ModRule,
    MusicToEffectBridge,
    RustWasapiCaptureBackend,
    TypeModConfig,
    build_structure_events,
    evaluate_domain_rule,
    hann_window,
    normalized_bands,
)
from wubaiji.infrastructure.video import (
    CODEC_PRESET_CHOICES,
    COLOR_SPACE_HDR10_PQ,
    COLOR_SPACE_SDR_REC709,
    FPS_PRESET_CHOICES,
    GPL_ONLY_ENCODERS,
    RESOLUTION_PRESET_CHOICES,
    PyAvVideoExporter,
    VideoExportCancelledError,
    VideoExportSettings,
    offline_frame_to_av_video_frame,
    probe_available_encoders,
    probe_media,
)
from wubaiji.ports.fakes import FakeClock, FakeEventBus, FakeRender3DHost
from wubaiji.ports.registries import AICompletionRequest, create_plugin_manager
from wubaiji.ports.services import (
    IAudioEngine,
    ILiveMixerService,
    IPlaybackService,
    IProjectSession,
    IUndoService,
    OfflineRenderFrame,
    OfflineRenderSpec,
    PlaybackTelemetry,
    UnsubscribeFn,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_DIR = REPO_ROOT / "golden_baselines"


# =============================================================================
# Lightweight Headless L1 Protocol Fakes (Session, Undo, Mixer, Playback)
# =============================================================================


class _MemUndoService:
    """In-memory structural snapshot stack satisfying `IUndoService`."""

    def __init__(self) -> None:
        self._undo: list[tuple[DocumentSnapshotRef, ProjectDocument]] = []
        self._redo: list[tuple[DocumentSnapshotRef, ProjectDocument]] = []
        self._seq = 0

    def capture(self, document: ProjectDocument, *, label: str = "") -> DocumentSnapshotRef:
        self._seq += 1
        snap = DocumentSnapshotRef(
            snapshot_id=f"snap_{self._seq}",
            revision=document.revision,
            label=label,
        )
        self._undo.append((snap, document))
        self._redo.clear()
        return snap

    def push_patch(self, document: ProjectDocument, patch: UndoPatch) -> DocumentSnapshotRef:
        return self.capture(document, label=patch.label)

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self, current: ProjectDocument) -> tuple[ProjectDocument, DocumentSnapshotRef] | None:
        if not self._undo:
            return None
        snap, prev_doc = self._undo.pop()
        self._redo.append(
            (DocumentSnapshotRef(snapshot_id=f"redo_{self._seq}", revision=current.revision, label=snap.label), current)
        )
        return prev_doc, snap

    def redo(self, current: ProjectDocument) -> tuple[ProjectDocument, DocumentSnapshotRef] | None:
        if not self._redo:
            return None
        snap, next_doc = self._redo.pop()
        self._undo.append(
            (DocumentSnapshotRef(snapshot_id=f"undo_{self._seq}", revision=current.revision, label=snap.label), current)
        )
        return next_doc, snap

    def history(self) -> tuple[DocumentSnapshotRef, ...]:
        return tuple(s for s, _ in self._undo)

    def clear(self) -> None:
        self._undo.clear()
        self._redo.clear()


class _MemProjectSession:
    """Authoritative in-memory document session satisfying `IProjectSession`."""

    def __init__(self, doc: ProjectDocument | None = None, undo: _MemUndoService | None = None) -> None:
        self._doc = doc or ProjectDocument()
        self._undo = undo
        self._file_path: str | None = None
        self._dirty = False
        self._subs: list[Callable[[ProjectDocument], None]] = []

    @property
    def document(self) -> ProjectDocument:
        return self._doc

    @property
    def file_path(self) -> str | None:
        return self._file_path

    @property
    def is_dirty(self) -> bool:
        return self._dirty

    def replace_document(
        self,
        document: ProjectDocument,
        *,
        label: str = "",
        record_undo: bool = True,
        bump_patch_rev: bool = False,
    ) -> ProjectDocument:
        if record_undo and self._undo is not None:
            self._undo.capture(self._doc, label=label)
        _ = bump_patch_rev
        next_rev = self._doc.revision + 1
        self._doc = msgspec.structs.replace(
            document,
            revision=next_rev,
        )
        self._dirty = True
        for handler in list(self._subs):
            handler(self._doc)
        return self._doc

    def mark_saved(self, file_path: str) -> None:
        self._file_path = file_path
        self._dirty = False

    def subscribe_changes(self, handler: Callable[[ProjectDocument], None]) -> UnsubscribeFn:
        self._subs.append(handler)

        def _unsub() -> None:
            if handler in self._subs:
                self._subs.remove(handler)

        return _unsub


class _MemLiveMixer:
    """In-memory multi-layer DMX mixer satisfying `ILiveMixerService`."""

    def __init__(self) -> None:
        self._layers: dict[tuple[DmxLayerId, int], tuple[bytearray, bytearray | None]] = {}
        self._gm = 1.0
        self._interlock = InterlockState.DISARMED
        self._rules: tuple[SafetyInterlockRule, ...] = ()

    def submit_layer(self, request: DmxMixRequest) -> None:
        key = (request.layer, request.universe)
        if request.active_mask is not None and key in self._layers:
            buf, prev_mask = self._layers[key]
            mask = bytearray(prev_mask) if prev_mask is not None else bytearray(DMX_CHANNELS_PER_UNIVERSE)
            for idx, active in enumerate(request.active_mask):
                if active:
                    buf[idx] = request.channels[idx]
                    mask[idx] = 1
            self._layers[key] = (buf, mask)
        else:
            mask = bytearray(request.active_mask) if request.active_mask is not None else None
            self._layers[key] = (bytearray(request.channels), mask)

    def clear_layer(self, layer: DmxLayerId, universe: int | None = None) -> None:
        for key in list(self._layers):
            if key[0] == layer and (universe is None or key[1] == universe):
                del self._layers[key]

    def release_all(self) -> None:
        self._layers.clear()

    def set_grand_master(self, gain: float) -> None:
        self._gm = max(0.0, min(1.0, float(gain)))

    def grand_master(self) -> float:
        return self._gm

    def set_interlock_rules(self, rules: Sequence[SafetyInterlockRule]) -> None:
        self._rules = tuple(rules)

    def arm_interlock(self) -> None:
        self._interlock = InterlockState.ARMED

    def disarm_interlock(self) -> None:
        self._interlock = InterlockState.DISARMED

    def trigger_blackout(self, reason: str = "") -> None:
        _ = reason
        self._interlock = InterlockState.BLACKOUT

    def reset_interlock(self) -> None:
        self._interlock = InterlockState.DISARMED

    @property
    def interlock_state(self) -> InterlockState:
        return self._interlock

    def mix_universe(self, universe: int) -> DmxUniverseFrame:
        out = bytearray(DMX_CHANNELS_PER_UNIVERSE)
        for (_, uni), (buf, mask) in self._layers.items():
            if uni != universe:
                continue
            for idx in range(DMX_CHANNELS_PER_UNIVERSE):
                if mask is None or mask[idx]:
                    out[idx] = buf[idx]
        return DmxUniverseFrame(universe=universe, channels=bytes(out))

    def flush_to_hardware(self, universes: Sequence[int] | None = None) -> int:
        targets = tuple(universes) if universes is not None else tuple({u for _, u in self._layers})
        return len(targets)

    def snapshot_universe(self, universe: int) -> DmxUniverseFrame | None:
        return self.mix_universe(universe)


class _MemPlayback:
    """In-memory playback transport satisfying `IPlaybackService`."""

    def __init__(self) -> None:
        self._state = PlaybackState.IDLE
        self._pos = 0.0
        self._duration = 120.0
        self._tick = 0

    def load_project(self, document: ProjectDocument) -> None:
        _ = document

    def play(self, *, start_time_s: float | None = None) -> None:
        if start_time_s is not None:
            self._pos = max(0.0, float(start_time_s))
        self._state = PlaybackState.PLAYING

    def pause(self) -> None:
        self._state = PlaybackState.PAUSED

    def stop(self) -> None:
        self._state = PlaybackState.IDLE
        self._pos = 0.0

    def seek(self, position_s: float) -> None:
        self._pos = max(0.0, float(position_s))

    def evaluate_at(self, position_s: float) -> dict[int, DmxUniverseFrame]:
        val = round(position_s * 10.0) % 256
        return {0: DmxUniverseFrame(universe=0, channels=bytes([val]) * DMX_CHANNELS_PER_UNIVERSE)}

    def step_tick(self, dt_s: float) -> dict[int, DmxUniverseFrame]:
        self._tick += 1
        self._pos += max(0.0, float(dt_s))
        return self.evaluate_at(self._pos)

    def telemetry(self) -> PlaybackTelemetry:
        return PlaybackTelemetry(
            state=self._state,
            position_s=self._pos,
            authored_s=self._pos,
            duration_s=self._duration,
            tick_index=self._tick,
        )


class _RecordingRenderHost(FakeRender3DHost):
    """Fake 3D host capturing every `OfflineRenderSpec` and supporting all 3 pixel formats."""

    def __init__(self, *, extra_stride_pad: int = 0) -> None:
        super().__init__()
        self.recorded_specs: list[OfflineRenderSpec] = []
        self.recorded_dmx_counts: list[int] = []
        self._extra_stride_pad = extra_stride_pad

    def render_offline_frame(
        self,
        spec: OfflineRenderSpec,
        frames: Sequence[DmxUniverseFrame] = (),
    ) -> OfflineRenderFrame:
        self.recorded_specs.append(spec)
        self.recorded_dmx_counts.append(len(frames))
        if spec.pixel_format == "rgba8":
            arr = np.zeros((spec.height, spec.width, 4), dtype=np.uint8)
            arr[:, :, 0] = (spec.frame_index * 17 + 40) % 256
            arr[:, :, 1] = 120
            arr[:, :, 2] = 200
            arr[:, :, 3] = 255
            raw_rows = arr.reshape(spec.height, spec.width * 4)
        elif spec.pixel_format == "rgba16f":
            arr_f = np.zeros((spec.height, spec.width, 4), dtype=np.float16)
            arr_f[:, :, 0] = np.float16(0.5 + 0.1 * (spec.frame_index % 5))
            arr_f[:, :, 1] = np.float16(0.8)
            arr_f[:, :, 2] = np.float16(1.5)
            arr_f[:, :, 3] = np.float16(1.0)
            raw_rows = arr_f.view(np.uint8).reshape(spec.height, spec.width * 8)
        elif spec.pixel_format == "rgb10a2_pq":
            r = np.full((spec.height, spec.width), 512, dtype=np.uint32)
            g = np.full((spec.height, spec.width), 600, dtype=np.uint32)
            b = np.full((spec.height, spec.width), 700, dtype=np.uint32)
            a = np.full((spec.height, spec.width), 3, dtype=np.uint32)
            packed = r | (g << np.uint32(10)) | (b << np.uint32(20)) | (a << np.uint32(30))
            raw_rows = packed.view(np.uint8).reshape(spec.height, spec.width * 4)
        else:
            raise ValueError(f"Unsupported format: {spec.pixel_format}")

        if self._extra_stride_pad > 0:
            pad = np.zeros((spec.height, self._extra_stride_pad), dtype=np.uint8)
            raw_rows = np.concatenate((raw_rows, pad), axis=1)
        pixels = np.ascontiguousarray(raw_rows).tobytes()
        return OfflineRenderFrame(
            width=spec.width,
            height=spec.height,
            stride_bytes=int(raw_rows.shape[1]),
            pixel_format=spec.pixel_format,
            pixels=pixels,
            sha256_hex=hashlib.sha256(pixels).hexdigest(),
        )


def _create_verified_v2_bundle(bundle_dir: Path, *, port: int = 18088) -> Path:
    """Write a complete, cryptographically verified synthetic v3 llama-server bundle."""
    (bundle_dir / "bin").mkdir(parents=True, exist_ok=True)
    (bundle_dir / "weights").mkdir(parents=True, exist_ok=True)
    (bundle_dir / "licenses").mkdir(parents=True, exist_ok=True)

    server_exe = bundle_dir / "bin" / "llama-server.exe"
    vk_dll = bundle_dir / "bin" / "ggml-vulkan.dll"
    model_gguf = bundle_dir / "weights" / "qwen4-35b-a3b-ud-iq4-xs.gguf"
    lora_gguf = bundle_dir / "weights" / "adapter.gguf"
    lic_base = bundle_dir / "licenses" / "LICENSE-QWEN.txt"
    lic_runtime = bundle_dir / "licenses" / "LICENSE-LLAMA.txt"

    server_exe.write_bytes(b"MZ-synthetic-llama-server-binary")
    vk_dll.write_bytes(b"MZ-synthetic-ggml-vulkan-runtime")
    model_gguf.write_bytes(b"GGUF-synthetic-qwen4-weights-v3")
    lora_gguf.write_bytes(b"GGUF-synthetic-lora-adapter-v3")
    lic_base.write_text("Apache-2.0 Base Model License Notice\n", encoding="utf-8")
    lic_runtime.write_text("MIT llama.cpp Runtime License Notice\n", encoding="utf-8")

    sha_map = {
        "bin/llama-server.exe": sha256_file(server_exe),
        "bin/ggml-vulkan.dll": sha256_file(vk_dll),
        "weights/qwen4-35b-a3b-ud-iq4-xs.gguf": sha256_file(model_gguf),
        "weights/adapter.gguf": sha256_file(lora_gguf),
        "licenses/LICENSE-QWEN.txt": sha256_file(lic_base),
        "licenses/LICENSE-LLAMA.txt": sha256_file(lic_runtime),
    }
    prov = {
        "effect_protocol": "qascade.effect_program/v3",
        "base": {"repo_id": "Qwen/Qwen4-35B-A3B", "revision": "main-pin-2026"},
        "runtime": {"repository": "ggml-org/llama.cpp", "commit": "abcdef0123456789", "release": "b5000"},
        "training": {
            "data_identity_sha256": "1" * 64,
            "prompt_sha256": "2" * 64,
            "schema_sha256": "3" * 64,
            "checkpoint_step": 1200,
        },
        "artifacts": {
            "model_sha256": sha_map["weights/qwen4-35b-a3b-ud-iq4-xs.gguf"],
            "lora_sha256": sha_map["weights/adapter.gguf"],
        },
    }
    prov_path = bundle_dir / "provenance.json"
    prov_path.write_text(json.dumps(prov, indent=2), encoding="utf-8")
    sha_map["provenance.json"] = sha256_file(prov_path)

    manifest = {
        "kind": "qascade.ai_effect_lab",
        "version": 3,
        "effect_protocol": "qascade.effect_program/v3",
        "deployment_mode": "base_plus_lora",
        "model_label": "Qwen4 35B-A3B UD-IQ4_XS",
        "server_exe": "bin/llama-server.exe",
        "model": "weights/qwen4-35b-a3b-ud-iq4-xs.gguf",
        "lora": "weights/adapter.gguf",
        "provenance": "provenance.json",
        "runtime_files": ["bin/llama-server.exe", "bin/ggml-vulkan.dll"],
        "license_files": ["licenses/LICENSE-QWEN.txt", "licenses/LICENSE-LLAMA.txt"],
        "port_hint": port,
        "ctx": 16384,
        "sha256": sha_map,
    }
    (bundle_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return bundle_dir


def _synthesize_click_track_wav(
    wav_path: Path, *, bpm: float = 120.0, duration_s: float = 12.0, sr: int = 44100
) -> Path:
    """Generate a deterministic stereo WAV with strong clicks at `bpm` and two distinct sections."""
    n = round(duration_s * sr)
    t = np.arange(n, dtype=np.float64) / sr
    signal = np.zeros(n, dtype=np.float64)

    # Section A (0..6s): warm low bass drone; Section B (6..12s): bright upper harmonic chord
    split = n // 2
    signal[:split] += 0.12 * np.sin(2.0 * np.pi * 110.0 * t[:split])
    signal[split:] += (
        0.15 * np.sin(2.0 * np.pi * 880.0 * t[split:])
        + 0.12 * np.sin(2.0 * np.pi * 1320.0 * t[split:])
        + 0.10 * np.sin(2.0 * np.pi * 1760.0 * t[split:])
    )

    # Sharp percussive click bursts strictly on the beat grid
    beat_period = 60.0 / bpm
    click_len = round(0.035 * sr)
    ct = np.arange(click_len, dtype=np.float64) / sr
    click_env = np.exp(-ct * 90.0)
    click_wave = click_env * (np.sin(2.0 * np.pi * 180.0 * ct) + 0.6 * np.sin(2.0 * np.pi * 1600.0 * ct))
    beat_t = 0.0
    while beat_t + 0.04 < duration_s:
        idx = round(beat_t * sr)
        end = min(n, idx + click_len)
        signal[idx:end] += 0.75 * click_wave[: end - idx]
        beat_t += beat_period

    peak = float(np.max(np.abs(signal))) or 1.0
    mono = (signal / peak * 0.85).astype(np.float32)
    stereo = np.stack((mono, mono), axis=-1)
    sf.write(str(wav_path), stereo, sr, subtype="PCM_16")
    return wav_path


# =============================================================================
# 1. Architecture & Dependency Hygiene
# =============================================================================


@pytest.mark.unit
def test_zero_forbidden_imports_across_ai_audio_video() -> None:
    forbidden_roots = {
        "PySide6",
        "PyQt6",
        "PySide6QtAds",
        "superqt",
        "http",
        "urllib",
        "pygame",
        "ctypes",
        "librosa",
        "numba",
        "llvmlite",
        "pyqtgraph",
    }
    pkg_dirs = [
        REPO_ROOT / "src" / "wubaiji" / "infrastructure" / "ai",
        REPO_ROOT / "src" / "wubaiji" / "infrastructure" / "audio",
        REPO_ROOT / "src" / "wubaiji" / "infrastructure" / "video",
    ]
    scanned = 0
    for pkg_dir in pkg_dirs:
        for py_file in sorted(pkg_dir.rglob("*.py")):
            scanned += 1
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        assert top not in forbidden_roots, f"Forbidden import {alias.name} in {py_file}"
                        assert not alias.name.startswith("wubaiji.ui"), f"UI import in {py_file}"
                        if py_file.parent.name == "video":
                            assert top != "subprocess", f"subprocess forbidden in video exporter: {py_file}"
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    assert top not in forbidden_roots, f"Forbidden import-from {node.module} in {py_file}"
                    assert not node.module.startswith("wubaiji.ui"), f"UI import-from in {py_file}"
                    if py_file.parent.name == "video":
                        assert top != "subprocess", f"subprocess forbidden in video exporter: {py_file}"
    assert scanned >= 12


# =============================================================================
# 2. LlamaRuntime Externalized Discovery, SHA-256 & Lifecycle Supervision
# =============================================================================


@pytest.mark.unit
def test_llama_runtime_discovery_sha256_and_supervision(tmp_path: Path) -> None:
    env_bundle = _create_verified_v2_bundle(tmp_path / "env_bundle", port=18101)
    reg_bundle = _create_verified_v2_bundle(tmp_path / "reg_bundle", port=18102)
    legacy_root = tmp_path / "app_root"
    _create_verified_v2_bundle(legacy_root / "ai_effect_lab", port=18103)
    local_app_data = tmp_path / "localappdata"

    # Register reg_bundle in %LOCALAPPDATA%/WubaijiUltra/ai-effect-lab.json
    registered = register_bundle(reg_bundle, local_app_data=local_app_data, env={})
    assert registered.model_manifest.port == 18102

    # Priority 1: WUBAIJI_AI_EFFECT_HOME overrides registry & legacy
    resolved_env, _ = discover_bundles(
        env={ENV_AI_EFFECT_HOME: str(env_bundle)},
        local_app_data=local_app_data,
        legacy_roots=(legacy_root,),
    )
    assert resolved_env is not None
    assert Path(resolved_env.root).resolve() == env_bundle.resolve()

    # Priority 2: registry overrides legacy when env var absent
    resolved_reg, _ = discover_bundles(
        env={},
        local_app_data=local_app_data,
        legacy_roots=(legacy_root,),
    )
    assert resolved_reg is not None
    assert Path(resolved_reg.root).resolve() == reg_bundle.resolve()

    # Tamper detection: corrupting weights fails SHA-256 verification
    (env_bundle / "weights" / "qwen4-35b-a3b-ud-iq4-xs.gguf").write_bytes(b"TAMPERED-WEIGHTS")
    bad_bundle, err = validate_bundle(env_bundle)
    assert bad_bundle is None
    assert "sha256" in err.lower() or "mismatch" in err.lower()

    # Locked Qwen4 35B-A3B UD-IQ4_XS Vulkan + q8_0 KV + FlashAttn defaults
    qwen_manifest = default_qwen4_manifest(
        server_path=str(reg_bundle / "bin" / "llama-server.exe"),
        weight_path=str(reg_bundle / "weights" / "qwen4-35b-a3b-ud-iq4-xs.gguf"),
    )
    cmd = build_launch_command(qwen_manifest)
    assert "--flash-attn" in cmd
    assert "on" in cmd
    assert "--cache-type-k" in cmd
    assert "q8_0" in cmd
    assert "--cache-type-v" in cmd
    assert "--device" in cmd
    assert "Vulkan0" in cmd
    assert "--n-gpu-layers" in cmd
    assert "all" in cmd
    assert "--no-webui" in cmd

    # Supervised start + httpx.MockTransport /health (503 loading -> 200 ok) & /props
    health_calls = {"count": 0}

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            health_calls["count"] += 1
            if health_calls["count"] == 1:
                return httpx.Response(503, json={"status": "loading"})
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/props":
            return httpx.Response(200, json={"default_generation_settings": {"n_ctx": 16384}})
        return httpx.Response(404)

    class _FakeProc:
        def __init__(self, args: list[str], **_kwargs: Any) -> None:
            self.args = args
            self.pid = 42424
            self._alive = True

        def poll(self) -> int | None:
            return None if self._alive else 0

        def terminate(self) -> None:
            self._alive = False

        def wait(self, timeout: float | None = None) -> int:
            _ = timeout
            self._alive = False
            return 0

        def kill(self) -> None:
            self._alive = False

    clock = FakeClock(initial_monotonic_s=100.0)
    mgr = LlamaServerManager(
        clock=clock,
        http_transport=httpx.MockTransport(_mock_handler),
        process_factory=_FakeProc,
        port_probe=lambda _p: False,
        env={},
        local_app_data=local_app_data,
        log_dir=tmp_path / "logs",
    )
    pid = mgr.start(registered.model_manifest)
    assert pid == 42424
    assert mgr.is_running()
    clock.advance(2.5)

    loading = mgr.probe_health()
    assert loading.state == "loading"
    assert loading.ready is False
    assert loading.owned is True

    ready = mgr.probe_health()
    assert ready.state == "ready"
    assert ready.ready is True
    assert ready.context_tokens == 16384
    assert ready.pid == 42424

    mgr.stop()
    assert not mgr.is_running()
    assert mgr.active_manifest() is None


# =============================================================================
# 3. Providers (httpx + openai SDK) & Pluggy Registration
# =============================================================================


@pytest.mark.unit
def test_providers_openai_sdk_llguidance_and_pluggy() -> None:
    pm = create_plugin_manager()
    registry = InMemoryAIRegistry()
    register_builtin_ai_providers(pm, registry=registry)
    provider_ids = {p.provider_id for p in registry.list_providers()}
    assert {"local_qwen", "deepseek", "openai_compatible"} <= provider_ids

    # Capture raw JSON body sent by openai.OpenAI SDK through httpx.MockTransport
    captured_bodies: list[dict[str, Any]] = []

    def _mock_chat(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_bodies.append(body)
        if body.get("stream"):
            chunk1 = json.dumps(
                {
                    "id": "chatcmpl-stream",
                    "object": "chat.completion.chunk",
                    "created": 1700000000,
                    "model": body["model"],
                    "choices": [
                        {"index": 0, "delta": {"role": "assistant", "content": '{"ok":'}, "finish_reason": None}
                    ],
                }
            )
            chunk2 = json.dumps(
                {
                    "id": "chatcmpl-stream",
                    "object": "chat.completion.chunk",
                    "created": 1700000000,
                    "model": body["model"],
                    "choices": [{"index": 0, "delta": {"content": "true}"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
                }
            )
            sse = f"data: {chunk1}\n\ndata: {chunk2}\n\ndata: [DONE]\n\n"
            return httpx.Response(200, content=sse.encode("utf-8"), headers={"content-type": "text/event-stream"})
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "created": 1700000000,
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": '{"ok":true}'},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(_mock_chat))
    try:
        qwen_manifest = default_qwen4_manifest(
            server_path="llama-server.exe",
            weight_path="qwen4.gguf",
        )
        local = LocalQwenProvider(
            manifest=qwen_manifest,
            provider_id="local_qwen",
            http_client=client,
        )
        tokens: list[str] = []
        resp = local.complete(
            AICompletionRequest(
                messages=({"role": "user", "content": "sculpt"},),
                grammar=grammar_for_id("micro_sculpt"),
                temperature=0.0,
            ),
            on_token=tokens.append,
        )
        assert resp.content == '{"ok":true}'
        assert tokens == ['{"ok":', "true}"]
        assert len(captured_bodies) == 1
        assert captured_bodies[0]["grammar"].startswith("%llguidance")
        assert captured_bodies[0]["chat_template_kwargs"] == {"enable_thinking": False}

        with pytest.raises(AIProviderCancelledError):
            local.complete(
                AICompletionRequest(messages=({"role": "user", "content": "cancel"},)),
                is_cancelled=lambda: True,
            )

        # Loopback enforcement on ProviderConfig(require_loopback=True)
        with pytest.raises(AIProviderError):
            ProviderConfig(
                provider_id="local_bad",
                base_url="http://example.com/v1",
                default_model="m",
                require_loopback=True,
            )

        # HTTPS enforcement on DeepSeekProvider & JSON-mode fallback when grammar unsupported
        with pytest.raises(AIProviderError):
            DeepSeekProvider(
                provider_id="ds_bad",
                base_url="http://api.deepseek.com/v1",
                default_model="deepseek-chat",
            )
        ds = DeepSeekProvider(
            provider_id="deepseek",
            base_url="https://api.deepseek.com/v1",
            api_key="sk-test-secret",
            default_model="deepseek-chat",
            http_client=client,
        )
        ds_resp = ds.complete(
            AICompletionRequest(
                messages=({"role": "user", "content": "json"},),
                grammar=grammar_for_id("effect_program_v3"),
            )
        )
        assert ds_resp.content == '{"ok":true}'
        assert "grammar" not in captured_bodies[-1]
        assert captured_bodies[-1].get("response_format") == {"type": "json_object"}
    finally:
        client.close()


# =============================================================================
# 4. Grammars, Golden AST Sandbox Vectors, Vetoed Modes & <1.5s Micro-Sculpt
# =============================================================================


@pytest.mark.unit
def test_grammars_golden_ast_qfpyro_and_micro_sculpt() -> None:
    vectors_path = GOLDEN_DIR / "contracts" / "effect_v3_and_clip_post_ast_vectors.json"
    vectors = json.loads(vectors_path.read_text(encoding="utf-8"))

    # Golden EffectProgramV3
    ev3_program = vectors["effect_program_v3"]["program"]
    validated_ev3 = validate_effect_program_v3(ev3_program)
    assert validated_ev3.kind == "qascade.effect_program"
    assert validated_ev3.version == 3
    assert tuple(m.key for m in validated_ev3.macros) == ("macro_1", "macro_2", "macro_3")

    # Reject non-canonical macro keys & macro count outside [3, 5]
    bad_ev3 = dict(ev3_program)
    bad_ev3["macros"] = list(ev3_program["macros"])[:2]
    with pytest.raises(GrammarValidationError):
        validate_effect_program_v3(bad_ev3)

    # Golden ClipPostProgram (plain & signal_chain)
    cp_plain = validate_clip_post_program(vectors["clip_post_program"]["plain_program"])
    assert cp_plain.enabled is True
    cp_chain = validate_clip_post_program(vectors["clip_post_program"]["signal_chain_program"])
    assert len(cp_chain.signal_chain) > 0

    # ALL golden static AST sandbox rejections (`target == "strict_expr"`) must be rejected!
    ast_rejections = [item for item in vectors["sandbox_rejections"] if item.get("target") == "strict_expr"]
    assert len(ast_rejections) >= 15
    for item in ast_rejections:
        expr = item["expr"]
        with pytest.raises(GrammarValidationError, match=r".+"):
            validate_strict_expression(expr, allowed_names={"x", "t", "u", "v", "val"})

    # Vetoed full-song auto-choreography modes MUST be blocked
    for vetoed in VETOED_AI_MODES:
        with pytest.raises(GrammarValidationError):
            ensure_vertical_mode_allowed(vetoed)

    # QFPYRO compact decode + expand to valid v1 schema
    compact = decode_compact_qfpyro(
        json.dumps(
            {
                "title": "Finale Burst",
                "dur": 20,
                "bpm": 128,
                "mood": "finale",
                "items": [
                    {"t": 1.0, "p": "peony", "m": "fan", "n": 5, "c": "#ff4422", "c2": "#ffd700", "h": 90},
                    {"t": 6.5, "p": "willow", "m": "simultaneous", "n": 3, "c": "#44aaff", "c2": "#ffffff", "h": 110},
                ],
            }
        )
    )
    expanded = expand_compact_qfpyro(compact)
    assert expanded["version"] == "1.0"
    assert len(expanded["salvos"]) == 2
    assert len(expanded["effects"]) == 2
    assert len(expanded["racks"]) == 2

    # <1.5s Micro-Sculpt stage -> revert (Esc: 0 Undo, DMX restored) & stage -> confirm (Enter: 1 atomic Undo)
    undo = _MemUndoService()
    profile = FixtureProfile(id="prof_rgb", name="RGBW", channels=("dimmer", "R", "G", "B"))
    fx = FixtureInstance(id="fx_1", name="Spot 1", def_id="prof_rgb", universe=0, start_channel=1)
    doc = ProjectDocument(fixture_profiles=(profile,), fixtures=(fx,))
    session = _MemProjectSession(doc=doc, undo=undo)
    mixer = _MemLiveMixer()
    # Set baseline dimmer=40
    baseline_ch = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    baseline_ch[0] = 40
    mixer.submit_layer(DmxMixRequest(layer=DmxLayerId.PROGRAMMER, universe=0, channels=bytes(baseline_ch)))

    t0 = time.perf_counter()
    preview = preview_micro_sculpt(
        ("fx_1",),
        {("fx_1", "dimmer"): 40},
        {"decision": "review", "edits": [{"op": "set", "ch": "dimmer", "v": 220}]},
    )
    sculpt = MicroSculptSession(session=session, undo_service=undo, mixer=mixer)
    sculpt.stage(preview)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < MICRO_SCULPT_LATENCY_BUDGET_MS
    assert mixer.mix_universe(0).channels[0] == 220
    assert len(undo.history()) == 0

    # Esc revert restores DMX bytes and creates ZERO Undo entries
    sculpt.revert()
    assert mixer.mix_universe(0).channels[0] == 40
    assert len(undo.history()) == 0

    # Re-stage + Enter confirm creates 1 atomic Undo checkpoint and persists cells
    sculpt.stage(preview)
    snap = sculpt.confirm()
    assert snap.snapshot_id == "snap_1"
    assert len(undo.history()) == 1
    assert session.document.substores.programmer_state.extra["sculpted_cells"]["fx_1:dimmer"] == 220


# =============================================================================
# 5. AgentHarness: PolicyGate, Undo Rollback, Compaction, Budget & OTel
# =============================================================================


@pytest.mark.unit
def test_agent_harness_policy_undo_rollback_and_otel() -> None:
    undo = _MemUndoService()
    session = _MemProjectSession(doc=ProjectDocument(), undo=undo)
    registry = InMemoryAIRegistry()
    _provider, exporter, tracer = create_in_memory_tracer()

    # Block unapproved live DMX write via ApprovalPolicy(mode="ask_all_writes") without handler
    gate = PolicyGate(policy=ApprovalPolicy(mode="ask_all_writes", allow_live_dmx=True))
    harness = AgentHarness(
        registry=registry,
        policy_gate=gate,
        session=session,
        undo_service=undo,
        tracer=tracer,
    )

    blocked = harness.execute_with_undo(
        McpToolInvocation(
            invocation_id="inv_block",
            tool_name="set_channels",
            arguments={
                "rows": [{"fixture_id": "fx_1", "channel": "dimmer", "value": 255}],
                "api_key": "sk-secret-value",
            },
        ),
        executor=lambda _inv: {"status": "ok"},
        live_dmx=True,
    )
    assert blocked["status"] == "blocked"
    assert blocked["policy_outcome"] == PolicyOutcome.REQUIRE_CONFIRMATION.value

    # Approve via interrupt_handler -> rollback automatically on mid-mutation exception!
    approved_gate = PolicyGate(
        policy=ApprovalPolicy(mode="auto_safe", allow_live_dmx=True),
        interrupt_handler=lambda _req: ApprovalDecision(approved=True, reason="operator approved"),
    )
    harness2 = AgentHarness(
        registry=registry,
        policy_gate=approved_gate,
        session=session,
        undo_service=undo,
        tracer=tracer,
    )
    initial_rev = session.document.revision
    initial_name = session.document.metadata.name

    def _failing_mutator(_inv: McpToolInvocation) -> dict[str, Any]:
        # Mutate document then fail mid-way
        mutated = msgspec.structs.replace(
            session.document,
            metadata=msgspec.structs.replace(session.document.metadata, name="CORRUPTED"),
        )
        session.replace_document(mutated, label="bad_partial_write", record_undo=False)
        raise RuntimeError("Simulated downstream failure after partial write")

    failed = harness2.execute_with_undo(
        McpToolInvocation(invocation_id="inv_fail", tool_name="timeline_edit", arguments={"action": "create_track"}),
        executor=_failing_mutator,
    )
    assert failed["status"] == "failed"
    assert failed["rolled_back"] is True
    assert session.document.metadata.name == initial_name

    # Returned status="failed" also triggers atomic rollback!
    def _soft_fail_mutator(_inv: McpToolInvocation) -> dict[str, Any]:
        mutated = msgspec.structs.replace(
            session.document,
            metadata=msgspec.structs.replace(session.document.metadata, name="SOFT_FAIL"),
        )
        session.replace_document(mutated, label="soft_fail", record_undo=False)
        return {"status": "failed", "error": "validation rejected"}

    soft_failed = harness2.execute_with_undo(
        McpToolInvocation(invocation_id="inv_soft", tool_name="timeline_edit", arguments={"action": "rename"}),
        executor=_soft_fail_mutator,
    )
    assert soft_failed["status"] == "failed"
    assert soft_failed["rolled_back"] is True
    assert session.document.metadata.name == initial_name
    assert initial_rev >= 0

    # Verify OpenTelemetry spans were recorded
    spans = exporter.get_finished_spans()
    assert len(spans) >= 3
    assert any(s.name == "ai.mcp.timeline_edit" for s in spans)

    # Compaction preserves system prompt and keeps tool_call/tool pairs intact
    msgs = [
        {"role": "system", "content": "You are a lighting assistant."},
        {"role": "user", "content": "old turn 1 " * 40},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "tc1", "function": {"name": "read_project", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "tc1", "content": "result " * 40},
        {"role": "user", "content": "latest question"},
        {"role": "assistant", "content": "latest answer"},
    ]
    compacted = compact_messages(
        msgs,
        config=CompactionConfig(
            context_tokens=2048,
            reserve_output_tokens=1024,
            auto_compact_ratio=0.1,
            keep_recent_messages=2,
        ),
        force=True,
    )
    assert compacted.compacted is True
    assert compacted.messages[0]["role"] == "system"
    assert compacted.messages[-1]["content"] == "latest answer"

    # BudgetTracker enforces tool call budget
    tracker = BudgetTracker(ExecutionBudget(max_tool_calls=1, max_prompt_tokens=100))
    tracker.consume_tool_call()
    with pytest.raises(BudgetExceededError):
        tracker.consume_tool_call()


# =============================================================================
# 6. In-Process FastMCP Server (All 55 Live Tools Parity & Dispatch)
# =============================================================================


@pytest.mark.unit
def test_fastmcp_55_tools_parity_and_dispatch() -> None:
    manifest_path = GOLDEN_DIR / "feature_ui_parity_manifest.json"
    parity = json.loads(manifest_path.read_text(encoding="utf-8"))
    golden_tools = {t["name"] for t in parity["ai_modes_and_mcp_tools"]["mcp_tools"]}
    assert len(golden_tools) == 55
    assert set(EXPECTED_MCP_TOOL_NAMES) == golden_tools

    undo = _MemUndoService()
    session = _MemProjectSession(doc=ProjectDocument(), undo=undo)
    mixer = _MemLiveMixer()
    playback = _MemPlayback()
    render3d = FakeRender3DHost()
    bus = FakeEventBus()

    assert isinstance(session, IProjectSession)
    assert isinstance(undo, IUndoService)
    assert isinstance(mixer, ILiveMixerService)
    assert isinstance(playback, IPlaybackService)

    runtime = WubaijiMcpRuntime(
        McpRuntimeServices(
            session=session,
            playback=playback,
            mixer=mixer,
            undo=undo,
            render3d=render3d,
            event_bus=bus,
        )
    )
    registered_tools = set(runtime.list_tool_names())
    assert len(registered_tools) == 55
    assert registered_tools == golden_tools

    # Read qascade://application resource
    app_res = runtime.read_resource("qascade://application")
    assert app_res["tool_count"] == 55
    assert "coordinate_domains" in app_res

    # Describe application & get current revision
    desc = runtime.call_tool("describe_application")
    rev = desc["revision"]

    # Define fixture type & patch fixtures
    def_receipt = runtime.call_tool(
        "define_fixture_type",
        {"name": "Fountain RGB", "channels": ["dimmer", "R", "G", "B"], "revision": rev, "request_id": "req_def_1"},
    )
    assert def_receipt["status"] == "completed"
    def_res = def_receipt["result"]
    assert def_res["channel_count"] == 4
    # Idempotent replay with same request_id returns cached receipt without double-mutating
    def_replay = runtime.call_tool(
        "define_fixture_type",
        {"name": "Fountain RGB", "channels": ["dimmer", "R", "G", "B"], "revision": rev, "request_id": "req_def_1"},
    )
    assert def_replay["result"]["fixture_def_id"] == def_res["fixture_def_id"]
    assert len(session.document.fixture_profiles) == 1

    # Stale revision rejection
    with pytest.raises(RuntimeError, match="Stale revision"):
        runtime.call_tool(
            "patch_fixtures",
            {"fixture_def_id": def_res["fixture_def_id"], "name_prefix": "Spot", "count": 2, "revision": "0"},
        )

    rev = str(session.document.revision)
    patched = runtime.call_tool(
        "patch_fixtures",
        {
            "fixture_def_id": def_res["fixture_def_id"],
            "name_prefix": "Spot",
            "count": 2,
            "universe": 0,
            "start_channel": 1,
            "revision": rev,
        },
    )
    assert patched["result"]["count"] == 2
    first_fx_id = patched["result"]["fixture_ids"][0]
    rev = str(session.document.revision)
    conflicts = runtime.call_tool(
        "authoring",
        {"action": "check_channel_conflicts", "parameters": {}, "revision": rev},
    )
    assert conflicts["result"]["ok"] is True

    # Timeline add_track -> create_clip -> split_clip
    rev = str(session.document.revision)
    tr_res = runtime.call_tool(
        "timeline_edit",
        {"action": "add_track", "name": "Light Main", "revision": rev},
    )
    track_id = tr_res["result"]["track_id"]

    rev = str(session.document.revision)
    cl_res = runtime.call_tool(
        "timeline_edit",
        {
            "action": "create_clip",
            "track_id": track_id,
            "name": "Intro Wash",
            "start_time": 1.0,
            "duration": 4.0,
            "revision": rev,
        },
    )
    clip_id = cl_res["result"]["clip_id"]

    rev = str(session.document.revision)
    split_res = runtime.call_tool(
        "timeline_edit",
        {"action": "split_clip", "track_id": track_id, "clip_id": clip_id, "split_time": 3.0, "revision": rev},
    )
    assert split_res["result"]["left_clip_id"] == clip_id
    assert split_res["result"]["right_clip_id"] != clip_id
    assert len(session.document.tracks[0].clips) == 2

    # Live DMX set_channels + read_output
    rev = str(session.document.revision)
    runtime.call_tool(
        "set_channels",
        {"rows": [{"fixture_id": first_fx_id, "channel": "dimmer", "value": 200}], "revision": rev},
    )
    out = runtime.call_tool("read_output", {"universes": [0]})
    assert out["universes"]["0"]["non_zero_channels"]["1"] == 200

    # Transport control
    rev = str(session.document.revision)
    tr_play = runtime.call_tool("transport", {"action": "play", "seconds": 5.5, "revision": rev})
    assert tr_play["result"]["telemetry"]["position_s"] == pytest.approx(5.5)

    # Programme create & history undo/redo
    before_progs = len(session.document.programs)
    rev = str(session.document.revision)
    prog_res = runtime.call_tool("programme_edit", {"action": "create", "name": "Act II", "revision": rev})
    assert prog_res["result"]["action"] == "create"
    assert len(session.document.programs) == before_progs + 1

    rev = str(session.document.revision)
    undo_res = runtime.call_tool("history", {"action": "undo", "revision": rev})
    assert undo_res["result"]["applied"] is True
    assert len(session.document.programs) == before_progs

    rev = str(session.document.revision)
    redo_res = runtime.call_tool("history", {"action": "redo", "revision": rev})
    assert redo_res["result"]["applied"] is True
    assert len(session.document.programs) == before_progs + 1


# =============================================================================
# 7. Headless Audio Engine, Pure-SciPy MIR & Parameter Modulator
# =============================================================================


@pytest.mark.unit
def test_audio_engine_pure_scipy_mir_and_modulator(tmp_path: Path) -> None:
    wav_path = _synthesize_click_track_wav(tmp_path / "click_120bpm.wav", bpm=120.0, duration_s=12.0, sr=44100)

    # Pure-scipy MIR analyzer + diskcache hit
    analyzer = MirAnalyzer(cache_dir=tmp_path / "mir_cache")
    try:
        features = analyzer.analyze_file(str(wav_path), use_neural=False)
        assert 115.0 <= features.bpm <= 125.0
        assert features.duration == pytest.approx(12.0, abs=0.05)
        assert len(features.beat_times) >= 18
        assert list(features.beat_times) == sorted(features.beat_times)
        assert len(features.onset_flux) == len(features.beat_times)
        assert len(features.section_boundaries) >= 1
        assert len(features.source_sha256) == 64

        # 2nd call hits diskcache cleanly
        cached = analyzer.analyze_file(str(wav_path), use_neural=False)
        assert cached == features

        # Structure events over full track
        events = build_structure_events(features)
        assert len(events) >= 10
        assert all(ev.has_audio for ev in events)
    finally:
        analyzer.close()

    # AudioEngine satisfying IAudioEngine with FakeClock + soxr resampling + Rust WASAPI adapter
    clock = FakeClock(initial_monotonic_s=10.0)
    engine = AudioEngine(clock=clock, mir_analyzer=MirAnalyzer(cache_dir=tmp_path / "mir_cache2"))
    assert isinstance(engine, IAudioEngine)
    try:
        dur = engine.load_file(str(wav_path))
        assert dur == pytest.approx(12.0, abs=0.05)
        engine.play(start_time_s=1.0)
        assert engine.is_playing()
        clock.advance(2.5)
        assert engine.position_s() == pytest.approx(3.5, abs=1e-3)
        ev_now = engine.current_structure_event()
        assert ev_now is not None
        assert ev_now.has_audio is True
        engine.pause()
        clock.advance(5.0)
        assert engine.position_s() == pytest.approx(3.5, abs=1e-3)
        engine.seek(7.0)
        assert engine.position_s() == pytest.approx(7.0, abs=1e-3)
        engine.stop()
        assert engine.position_s() == 0.0
    finally:
        engine.close()

    # Test RustWasapiCaptureBackend with fake `_wubaiji_core.io` interface
    class _FakeWasapiSession:
        def __init__(self, **_kwargs: Any) -> None:
            self.stopped = False

        def read_samples(self, max_samples: int) -> bytes:
            return np.full(min(16, max_samples), 0.25, dtype=np.float32).tobytes()

        def stats(self) -> dict[str, Any]:
            return {"sample_rate": 48000, "channels": 1, "frames_captured": 16, "active": not self.stopped}

        def stop(self) -> None:
            self.stopped = True

    class _FakeCoreIo:
        WasapiCaptureSession = _FakeWasapiSession

        @staticmethod
        def enumerate_wasapi_devices() -> list[dict[str, Any]]:
            return [{"id": "dev0", "name": "Speakers (Loopback)", "is_loopback_capable": True}]

    wasapi = RustWasapiCaptureBackend(native_wasapi=_FakeCoreIo())
    assert wasapi.is_available
    devs = wasapi.enumerate_devices()
    assert len(devs) == 1
    assert isinstance(devs[0], AudioDeviceInfo)
    cap_sess = wasapi.start_capture(device_id="dev0", loopback=True)
    pcm = cap_sess.read_samples(64)
    assert pcm.shape == (16,)
    assert float(pcm[0]) == pytest.approx(0.25)
    st = cap_sess.stats()
    assert isinstance(st, CaptureStats)
    assert st.active is True
    cap_sess.stop()
    assert cap_sess.stats().active is False

    # Spectrum bands & BPMDetector
    sig = np.sin(2.0 * np.pi * 100.0 * np.arange(1024) / 48000.0) * hann_window(1024)
    bands = normalized_bands(np.abs(np.fft.rfft(sig)), 48000.0, 1024)
    assert bands.shape == (8,)
    assert bands[1] > bands[6]
    bpm_det = BPMDetector()
    for i in range(6):
        bpm_det.update(i * 0.5, 0.9)
    assert 115.0 <= bpm_det.bpm <= 125.0

    # AudioParamModulator & MusicToEffectBridge (zero QObject, has_audio guard, common range remap)
    mod = AudioParamModulator()
    mod.set_global_enabled(True)
    mod.set_config(
        TypeModConfig(
            track_type="light",
            enabled=True,
            rules=[ModRule(source="bass", param_key="speed", out_min=0.2, out_max=1.0, smooth_mode="fir5")],
        )
    )
    bus = FakeEventBus()

    @dataclass
    class _CapProf:
        out_lo: int = 50
        out_hi: int = 200

        def get_active_channels(self) -> tuple[str, ...]:
            return ("dimmer",)

    bridge = MusicToEffectBridge(
        modulator=mod,
        event_bus=bus,
        preset_params_provider=lambda _pid: {"speed": 0.5, "max": 255},
    )
    bridge.set_enabled(True)
    bridge.set_type_active("light", True)
    bridge.set_common_range_enabled(True)
    bridge.set_capability_profiles({"p1": _CapProf()})

    # Silence guard: has_audio=False must emit NOTHING
    silent_ev = MusicStructureEvent(t=1.0, event_type="section_change", section_label="chorus", has_audio=False)
    assert bridge.on_structure_event(silent_ev) == ()
    assert len(bus.published) == 0

    # Active section_change + analysis_tick dispatches onto IEventBus with common range remapping (255 -> 200)
    chorus_ev = MusicStructureEvent(
        t=2.0,
        event_type="section_change",
        section_label="chorus",
        rms=0.7,
        instruments={"kick": 0.6, "snare": 0.2, "hihat": 0.3, "bass": 0.8, "melody": 0.4, "pad": 0.2},
        has_audio=True,
    )
    cmds = bridge.on_structure_event(chorus_ev)
    assert len(cmds) == 1
    assert cmds[0].params["max"] == 200
    tick_cmds = bridge.on_analysis_tick(
        MusicStructureEvent(
            t=2.1,
            event_type="tick",
            section_label="chorus",
            rms=0.9,
            instruments={"kick": 0.9, "snare": 0.3, "hihat": 0.4, "bass": 1.0, "melody": 0.5, "pad": 0.3},
            has_audio=True,
        )
    )
    assert len(tick_cmds) == 1
    assert 0.2 <= tick_cmds[0].params["speed"] <= 1.0
    assert len(bus.published) == 2

    # L0 domain AudioModulationRule pure evaluation
    domain_val = evaluate_domain_rule(
        AudioModulationRule(id="r1", kind="accent", source="energy", wet=0.5),
        MusicStructureEvent(t=0.0, rms=0.8, has_audio=True),
    )
    assert domain_val == pytest.approx(0.4)


# =============================================================================
# 8. LGPL PyAV Video Exporter (MP4 SDR + Audio Mux & MOV ProRes 422 HQ HDR10)
# =============================================================================


@pytest.mark.unit
def test_pyav_video_exporter_mp4_audio_and_prores_hdr10(tmp_path: Path) -> None:
    # Verify lgpl_only filters out GPL-only encoders (libx264 / libx265)
    lgpl_encoders = set(probe_available_encoders(lgpl_only=True))
    assert lgpl_encoders.isdisjoint(GPL_ONLY_ENCODERS)
    assert "prores_ks" in lgpl_encoders

    # Synthetic 2-second stereo audio track for muxing
    wav_path = _synthesize_click_track_wav(tmp_path / "mux_audio.wav", bpm=120.0, duration_s=2.0, sr=48000)

    # Test A: MP4 SDR Rec.709 (rgba8 + padded stride + PyAV AAC audio muxing)
    host_sdr = _RecordingRenderHost(extra_stride_pad=16)
    playback = _MemPlayback()
    exporter_sdr = PyAvVideoExporter(host_sdr, playback_service=playback, clock=FakeClock())
    mp4_path = tmp_path / "depence_sdr.mp4"
    progress_events: list[float] = []

    res_sdr = exporter_sdr.export(
        VideoExportSettings(
            output_path=str(mp4_path),
            width=128,
            height=72,
            fps_num=24,
            fps_den=1,
            start_seconds=0.0,
            end_seconds=0.5,
            format_preset="h264_sw",
            quality_tier="standard",
            color_space=COLOR_SPACE_SDR_REC709,
            audio_preset="aac_192",
            audio_path=str(wav_path),
            prefer_hardware=False,
            warmup_frames=1,
        ),
        on_progress=lambda p: progress_events.append(p.progress_ratio),
    )
    assert mp4_path.is_file()
    assert res_sdr.frames_written == 12
    assert res_sdr.audio_muxed is True
    assert res_sdr.probe is not None
    assert res_sdr.probe.width == 128
    assert res_sdr.probe.height == 72
    assert res_sdr.probe.video_frames == 12
    assert res_sdr.probe.color_primaries == 1  # BT.709
    assert res_sdr.probe.color_trc == 1  # BT.709
    assert res_sdr.probe.colorspace == 1  # BT.709
    assert res_sdr.probe.audio_codec == "aac"
    assert res_sdr.probe.audio_sample_rate == 48000
    assert res_sdr.probe.audio_channels == 2
    assert progress_events[-1] >= 0.98
    # XeSS-FG MUST ALWAYS be frozen for deterministic offline capture (+ 1 warmup frame)
    assert len(host_sdr.recorded_specs) == 13
    assert all(spec.freeze_xess_fg is True for spec in host_sdr.recorded_specs)

    # Test B: MOV ProRes 422 HQ 10-bit HDR10 PQ (rgba16f, lgpl_only=True, PCM audio)
    host_hdr = _RecordingRenderHost()
    exporter_hdr = PyAvVideoExporter(host_hdr, playback_service=playback, clock=FakeClock())
    mov_path = tmp_path / "depence_hdr10_prores.mov"

    res_hdr = exporter_hdr.export(
        VideoExportSettings(
            output_path=str(mov_path),
            width=128,
            height=72,
            fps_num=24,
            fps_den=1,
            start_seconds=0.0,
            end_seconds=0.25,
            format_preset="prores_422_hq",
            color_space=COLOR_SPACE_HDR10_PQ,
            audio_preset="pcm_s16le",
            audio_path=str(wav_path),
            lgpl_only=True,
        )
    )
    assert mov_path.is_file()
    assert res_hdr.encoder_used == "prores_ks"
    assert res_hdr.frames_written == 6
    assert res_hdr.audio_muxed is True
    probed = probe_media(mov_path, count_frames=True)
    assert probed.video_codec == "prores"
    assert probed.pixel_format == "yuv422p10le"
    assert probed.width == 128
    assert probed.height == 72
    assert probed.video_frames == 6
    assert probed.color_primaries == 9  # BT.2020
    assert probed.color_trc == 16  # SMPTE ST 2084 PQ
    assert probed.colorspace == 9  # BT.2020nc
    assert probed.audio_codec == "pcm_s16le"
    assert all(spec.freeze_xess_fg is True for spec in host_hdr.recorded_specs)

    # Test C: rgb10a2_pq pixel conversion (both HDR10 rgb48le and SDR tone-mapped rgb24)
    pq_frame = host_hdr.render_offline_frame(OfflineRenderSpec(width=32, height=16, pixel_format="rgb10a2_pq"))
    av_hdr = offline_frame_to_av_video_frame(pq_frame, color_space=COLOR_SPACE_HDR10_PQ)
    assert av_hdr.format.name == "rgb48le"
    av_sdr = offline_frame_to_av_video_frame(pq_frame, color_space=COLOR_SPACE_SDR_REC709)
    assert av_sdr.format.name == "rgb24"

    # Test D: Validation guards & clean cancellation cleanup
    with pytest.raises(ValueError, match="even integer"):
        VideoExportSettings(output_path=str(tmp_path / "odd.mp4"), width=127, height=72).validate()
    with pytest.raises(ValueError, match="HDR10"):
        VideoExportSettings(
            output_path=str(tmp_path / "bad_hdr.mp4"),
            width=128,
            height=72,
            format_preset="h264_sw",
            color_space=COLOR_SPACE_HDR10_PQ,
        ).validate()
    with pytest.raises(ValueError, match="FLAC"):
        VideoExportSettings(
            output_path=str(tmp_path / "bad_mov.mov"),
            width=128,
            height=72,
            format_preset="prores_422_hq",
            audio_preset="flac",
        ).validate()

    cancel_path = tmp_path / "cancelled.mov"
    cancel_counter = {"n": 0}

    def _cancel_after_two() -> bool:
        cancel_counter["n"] += 1
        return cancel_counter["n"] > 2

    with pytest.raises(VideoExportCancelledError):
        exporter_hdr.export(
            VideoExportSettings(
                output_path=str(cancel_path),
                width=128,
                height=72,
                fps_num=24,
                fps_den=1,
                start_seconds=0.0,
                end_seconds=0.5,
                format_preset="prores_422_hq",
                audio_preset="none",
                lgpl_only=True,
            ),
            is_cancelled=_cancel_after_two,
        )
    assert not cancel_path.exists()
    assert not list(tmp_path.glob(".cancelled.tmp.*"))

    # UI preset choices exported cleanly from pyav_exporter
    assert any(dims == (1920, 1080) for _, dims in RESOLUTION_PRESET_CHOICES)
    assert any(abs(fps - 60.0) < 1e-6 for _, fps in FPS_PRESET_CHOICES)
    assert [key for _, key in CODEC_PRESET_CHOICES] == ["h264_qsv_or_sw", "hevc_10bit", "prores_422_hq"]
