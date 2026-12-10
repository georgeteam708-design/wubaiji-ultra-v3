# Wubaiji ULTRA v3 Clean Architecture Specification

**Status:** Authoritative Phase 0 Contract (`arch-contracts`)  
**Stack:** Python 3.13 + PySide6 (LGPL-3.0) + PySide6-QtAds (LGPL-2.1) + Rust Core (`_wubaiji_core` via PyO3/maturin) + C++20 DirectX 12 3D Engine (`wubaiji_engine3d`) + FlatBuffers / NNG IPC (`wubaiji_ipc`)

---

## 1. Five-Layer Dependency Architecture

Wubaiji ULTRA v3 enforces a strict, acyclic 5-layer Clean Architecture verified on every commit by `import-linter`, `ruff`, and strict `pyright`/`mypy`:

```mermaid
flowchart TD
    L4["L4 Presentation / UI (wubaiji.ui — PySide6 + QtAds)"]
    L35["L3.5 Plugins (wubaiji.plugins — Pluggy implementations)"]
    L3["L3 Infrastructure (wubaiji.infrastructure — Rust FFI, Net, Disk, Audio, AI HTTP, DX12)"]
    L2["L2 Application (wubaiji.application — Services, Use-Cases, Session, Controllers)"]
    L1["L1 Ports & SPI (wubaiji.ports — typing.Protocol, Pluggy HookSpecs, Test Fakes)"]
    L0["L0 Pure Domain (wubaiji.domain — Immutable msgspec.Struct Models & Enums)"]

    L4 --> L2
    L4 --> L1
    L4 --> L0
    L35 --> L1
    L35 --> L0
    L3 --> L1
    L3 --> L0
    L2 --> L1
    L2 --> L0
    L1 --> L0
```

### Mandatory Layer Rules (Enforced by `import-linter`)

| Layer | Package | Allowed Internal Imports | Strictly Forbidden |
| :--- | :--- | :--- | :--- |
| **L0 Pure Domain** | `wubaiji.domain` | `wubaiji.domain` only | `PySide6`, `PyQt6`, `ports`, `application`, `infrastructure`, `plugins`, `ui`, disk/network IO, global singletons |
| **L1 Ports & SPI** | `wubaiji.ports` | `wubaiji.domain`, `wubaiji.ports` | `PySide6`, `PyQt6`, `application`, `infrastructure`, `plugins`, `ui`, concrete IO implementations |
| **L2 Application** | `wubaiji.application` | `domain`, `ports`, `application` | `PySide6`, `PyQt6`, `ui`, direct hardware sockets, direct `QWidget`/`QObject` |
| **L3 Infrastructure** | `wubaiji.infrastructure` | `domain`, `ports`, `infrastructure`, `_wubaiji_core` | `PySide6`, `PyQt6`, `ui` |
| **L3.5 Plugins** | `wubaiji.plugins` | `domain`, `ports`, `plugins` | `PySide6` (except dedicated UI panel adapters in `ui`), `PyQt6`, cross-plugin hidden globals |
| **L4 Presentation** | `wubaiji.ui` | `domain`, `ports`, `application`, `ui` | Direct hardware DMX sending, raw file parsing, business math (must delegate to L2/Rust) |

### Licensing & Dependency Hygiene
- **Allowed licenses:** MIT, BSD-2/3-Clause, Apache-2.0, Zlib, BSL-1.0, LGPL-3.0 (`PySide6`), LGPL-2.1 (`PySide6-QtAds`).
- **Permanently banned:** `PyQt6`, `PyQt6-WebEngine`, GPL/AGPL crates or packages (enforced via `crates/deny.toml`), `numba`/`llvmlite`, `pandas`, `pygame`, legacy OpenGL `engine3d.dll`, Three.js / `QWebChannel` 3D shims.

---

## 2. L0 Pure Domain Invariants (`src/wubaiji/domain/`)

All L0 models are immutable `msgspec.Struct(frozen=True)` value objects or `StrEnum`/`IntEnum` types with 100% strict annotations.

### 2.1 Zero-Loss Clip Decomposition (88 / 88 Legacy Fields)
Legacy `Clip` held 88 flat fields in one mutable dataclass. In v3, `Clip` is cleanly decomposed into 9 cohesive sub-structs plus 6 root identity/frame fields (`LEGACY_CLIP_FIELDS` asserts exact 88-key parity):
- **Root (6):** `id`, `track_id`, `frames`, `clip_universes`, `active_channels_by_universe`, `recorded_channel_masks`
- **`ClipTiming` (9):** `start_time`, `duration`, `playback_rate`, `source_duration`, `resize_cycle`, `run_mode`, `hold_mode`, `hold_last_frame`, `hold_restore_fade_out`
- **`ClipFadeConfig` (14):** `fade_in`, `fade_out`, `fade_direction`, `fade_in_direction`, `fade_out_direction`, `fade_direction_edge`, `fade_type_ratio_in`, `fade_type_ratio_out`, `transition_strategy[_in|_out]`, `transition_curve[_in|_out]`
- **`ClipSequentialConfig` (16):** `fade_groups`, `fade_group_sequence_mode`, `fade_group_pause`, `fade_group_pauses`, `fade_group_single_duration`, `fade_group_sequence_batches`, `fade_group_spatial_scope`, `fade_group_skip_base_order`, `fade_group_direction_overrides`, `fade_group_mirror`, `fade_group_interleave`, `seq_delay_in`, `seq_delay_out`, `seq_delay_curve`, `base_order_fixture_ids`, `base_fixture_positions`
- **`ClipLightTrackingConfig` (7):** `enabled`, `source`, `threshold`, `attack`, `release`, `color`, `max_brightness`
- **`ClipPostConfig` (21):** `curve`, `smooth_preset`, `smooth_preset_name`, `smooth_custom_params`, `smooth_source_frames`, `motor_transition_phase_enabled`, `motor_transition_phase_amount`, `transitions_optimized`, `motor_force_preset`, `motor_force_phase_amount`, `motor_force_accel`, `motor_force_cruise`, `motor_force_decel`, `motor_limit_scale`, `motor_speed_limit_dps`, `pump_master_scale`, `precharge_enabled`, `precharge_lead_ms`, `precharge_level`, `post_process_programs`, `process_sheet_id`
- **`ClipEffectRef` (8):** `preset_name`, `is_preset_clip`, `effect_program_v3`, `effect_static_base`, `effect_source_offset`, `effect_source_span`, `macro_values`, `macro_envelopes`
- **`ClipMetadata` (7):** `label`, `scene_id`, `record_output_source_enabled`, `xy_reference_mode`, `xy_reference_state`, `trajectories`, `score_meta`
- **Unified Extensions:** `ClipVisualMediaRef` (replaces string-prefix fake objects) & `ClipAudioModRef`

**Critical Numeric Parity Invariants (Never Regress!):**
- `precharge_lead_ms = 0.0` is a valid explicit user setting — NEVER coalesce with `or 1000.0` (R131 invariant).
- `light_tracking_max_brightness = 0` is a valid explicit user setting (keep lights off) — NEVER coalesce with `or 255` (EDGE-03 invariant).
- `motor_z` belongs to `ABSOLUTE_HOME_MOTOR_CHANNELS`: respect explicit `function_channel_defaults["motor_z"]` (e.g. `0` for winches/lifts) instead of forcing `128`.
- `function_*` channels with default `0` are NOT registered into idle ownership baseline.

### 2.2 Zero-Loss Project Substores (33 / 33 Legacy Keys)
Legacy `Project` inherited `QObject`, mixed disk IO with data, and attached 33 untyped dict/list bags via `setattr` (`immer_undo_store.py::_RESTORE_STORES`). In v3:
- `ProjectDocument` is a pure immutable value tree (zero `QObject`, zero file IO).
- 9 core stores are first-class typed root fields (`fixture_profiles` [`fixture_defs`], `fixture_groups`, `logical_devices`, `splines`, `markers`, `loop`, `input_filter`, `output_filter`, `metadata.audio_path`).
- The remaining 24 stores live as explicitly typed `msgspec.Struct` models inside `ProjectSubstores` (`audio_clip_state`, `audio_modulation_state`, `audio_bridge_state`, `audio_driver_state`, `engine3d_state` [`Environment3DDoc` + `CameraRigDoc`], `topview_state`, `effect_browser_state`, `processor_state` [`TrackLinkerDoc` + `SelfMapDoc`], `clip_studio_state`, `matrix_slideshow_state`, `route_order_state` [`RouteGraphDoc`], `delay_function_presets`, `clip_postprocess_profiles`, `programmer_cues_data` [`CueStoreDoc`], `param_envelopes_data` [`EnvelopeStoreDoc`], `custom_effects_data`, `baked_arrangement_data`, `trajectory_curves_data`, `route_animator_state`, `dispatch_state` [`DispatchDoc` + `EffectCacheDoc`], `programmer_state` [`ProgrammerDoc` + `JoystickBindDoc`], `modifier_studio_state`, `spatial_layout_state` [`SpatialMotionDoc`], `effect_ai_programs`).
- Every sub-doc carries `extra: dict[str, Any]` and `ProjectDocument` carries `unknown_fields: dict[str, Any]` so future/legacy fields round-trip with 0 bytes lost.

### 2.3 All 15 DMX Mixing Layers & Single Hardware Output Boundary
Exact layer priority (`DmxLayerId` 0..14):
1. **BASE (0..3, LTP ascending):** `fader` (0) → `programmer` (1) → `tester` (2) → `linker` (3)
2. **SHAPE (4..11):** `effect` (4, DIRECT), `effect_auto` (5, DIRECT), `matrix` (6, DIRECT), `matrix_audio` (7, HTP/DIRECT), `audio` (8, HTP/DIRECT), `joystick` (9, RELATIVE), `clip_traj` (10, RELATIVE), `ml_lab` (11, DIRECT)
3. **CLIP (12..14, OVERRIDE):** `clip_playback` (12) → `clip_preview` (13) → `timeline` (14)

**Mandatory Output Pipeline Order (Single Boundary = `IDmxTransport`):**
```
15-Layer Virtual Mix → XY Reference Physical Transform → Snapshot (Monitor sees programmed values)
  → Grand Master (`floor(v * gain + 0.5)`) → Output Smoother → 6-State SafetyInterlock
  → Output Channel Filter (`FilterRule`) → Change Split (changed vs keepalive) → IDmxTransport.send_batch()
```
No UI widget, plugin, or application service may open a UDP socket or bypass `IDmxTransport`.

---

## 3. L1 Pluggy SPI & 6 Commercial Extension Points (`src/wubaiji/ports/`)

`WubaijiHookSpec` (`pluggy` project name `"wubaiji"`) eliminates all hardcoded `if/elif` registries across the codebase. Plugins register via an injected `pluggy.PluginManager` created by `create_plugin_manager()` (zero global mutable singletons):

1. **Workspace Panels (`IPanelDescriptor`, `IWorkspaceRegistry`):** Declarative `PanelDescriptor` metadata (`panel_id`, `title`, `icon_name`, `default_dock_zone`, `shortcut`, `supported_ui_modes`, `workspace_presets`). Supports Classic 3 layouts (3D Construction, Arrangement/Timeline, Control/Network) and Minimal Mode (`UiMode.MINIMAL`).
2. **Track Types (`ITrackTypePlugin`, `ITrackTypeRegistry`):** Unified `TrackKind` (`dmx`, `audio`, `audio_mod`, `folder`, `drone`, `firework`, `video`, `laser_preview`, `camera`, `camera_switcher`, `custom`) replacing string-prefix fake objects.
3. **Effects & Fixture Profiles (`IEffectPlugin`, `IFixtureProfileProvider`, `IEffectRegistry`):** Uniform catalog across built-in presets, data specs, WGSL/ISF shaders, spatial presets, and GDTF/Depence fixture profiles.
4. **AI Providers & Modes (`IAIProvider`, `IAIModePlugin`, `IAIRegistry`):** Separates LLM transport (local `llama.cpp` with LLGuidance grammar / cloud OpenAI-compatible) from domain workflows (`IAIService` enforces `PolicyDecision` before any mutation).
5. **Format Codecs (`IFormatCodec`, `IFormatCodecRegistry`):** 100% headless `.dmxt`, `.depence`, `.dfix`, MVR, GDTF, OTIO, DDSF, CSV codecs taking/returning bytes + `CodecImportResult`/`CodecExportResult` — strictly zero UI dialogs.
6. **Hardware Output Sinks (`IOutputSink`, `IDmxTransport`, `IOutputTransportRegistry`):** Art-Net 4, sACN E1.31, Pangolin BEYOND SNTC UDP 8405, and `FakeDmxTransport` behind one uniform transport contract.

---

## 4. Rust ↔ C++20 DX12 Binary Boundary

- **C ABI Header:** `native/include/wubaiji_abi.h` (`WUBAIJI_DX12_ABI_VERSION = 3`)
- **FlatBuffers Schema:** `native/schemas/engine3d.fbs` (`namespace wubaiji.engine3d.wire;`, file id `"WB3D"`)

### Elimination of Legacy Shims
- **Zero JS-string marshaling:** `window.lite.*` formatting and `parse_js_call()` are permanently deleted.
- **Zero JSON hot paths:** 60–120Hz DMX universes (`WubaijiDmxUniverseFrame`, 528 bytes aligned), 120Hz Boat Oarsmen poses (`WubaijiSpatialPose`, 20 bytes), programme clocks, viewport inputs (`WubaijiViewportInput`, 40 bytes), and deterministic offline video frames (`WubaijiOfflineFrameDesc`/`Result`) cross zero-copy `#[repr(C)]` C structs.
- **Unified Wire Envelope:** Structured commands (`EngineCommand`), synchronous queries (`EngineQuery` → `EngineQueryReply`), batched events (`EventBatch`), and standalone `--fountain3d` NNG Named Pipe frames (`FinalFrame`, `ConfirmedHold`, `ProgrammeClockUpdate`) share one verified FlatBuffers schema (`WireEnvelope`).
- **Elimination of legacy GL `engine3d.dll`:** Stateless pure-CPU queries (`QueryWorkspaceDefaults`, `QueryValidateAdmission`, `QueryDeviceLibraryCatalog`) are serviced directly by `wubaiji_dx12_query_fb(NULL, ...)` inside `wubaiji_engine3d`.
- **Visual Parity Preserved:** All 3 visual modes (`Visual3DMode 0/1/2` + Soft Kuwahara + animated mode wipe), native 120Hz ImGui/ImGuizmo HUD, all 5 visual display types (waterscreen reflection OFF by default), optional XeSS 3.0.2 / FSR 3.1, DX12 WARP fallback (`WUBAIJI_CREATE_PREFER_WARP`), Depence R4 deterministic offline 720p–4K SDR/HDR10 export, Sentry Native crash handler, and Tracy profiler hooks.

---

## 5. Error Handling & Concurrency Discipline

1. **No silent swallowing:** Bare `except:` and silent `except Exception: pass` are banned by `ruff`. Every boundary logs structured context or propagates a typed error.
2. **Immutable Document Commits:** Mutations produce a new `ProjectDocument` committed through `IProjectSession.replace_document()`, which increments `revision` (and `patch_rev` on DMX address/channel geometry edits) and records an O(changed) `IUndoService` snapshot.
3. **Real-Time Threads Off the GIL:** 40–120Hz DMX output pacing, 15-layer mixing, timeline frame evaluation, AST expression evaluation, and DX12 rendering execute in Rust/C++ threads without holding the Python GIL.
4. **Atomic File Persistence:** Project saves write compact UTF-8 / Zstd frame blobs to a sibling temporary file and atomically replace via `os.replace`, preventing 0-byte truncation on crash.

---

## 6. Four-Tier Verification Pyramid

- **Tier 1 (`pytest -m unit`):** Headless sub-second tests against L0/L1/L2 using `wubaiji.ports.fakes` (`FakeClock`, `FakeEventBus`, `FakeDmxTransport`, `FakeRender3DHost`, `FakeAudioEngine`, `FakeAIProvider`, `FakeSettingsStore`). Zero `QApplication` created.
- **Tier 2 (`pytest -m contract` — Golden Twin DMX Oracle):** Byte-exact 512B/universe SHA-256 comparison against `golden_baselines/dmx_oracle/` on real showfiles (`水仙十字.dmxt`, `喷泉编曲至冬7.0.dmxt`, `To The Moon项目.dmxt`) — required byte diff = **0**.
- **Tier 3 (`pytest -m contract` — Wire, Format & AST Contracts):** Bit-exact Art-Net/sACN/BEYOND framing, `EffectProgramV3`/`ClipPostProgram` AST evaluation + sandbox rejection, `.dmxt`/`.depence`/`.dfix`/MVR/GDTF/OTIO roundtrip vectors.
- **Tier 4 (`pytest -m gui` / `e2e`):** Native Windows visible-window (`QT_QPA_PLATFORM=windows`) PySide6 + QtAds + DX12 viewport visual SSIM & DPI (100%/150%/200%) parity verification.
