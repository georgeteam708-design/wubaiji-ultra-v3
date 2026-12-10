# Wubaiji ULTRA Rust Core Specification (`_wubaiji_core`)

**Status:** Authoritative Phase 1 Implementation Spec (`arch-contracts`)  
**Workspace Root:** `crates/` (compiled via `maturin` + `PyO3` into Python extension module `_wubaiji_core`)  
**License Policy:** Strictly MIT / Apache-2.0 / BSD / Zlib (`crates/deny.toml` bans GPL/AGPL)

---

## 1. Cargo Workspace Topology

```
crates/
├── Cargo.toml                  # Workspace manifest (edition = "2024" or "2021", resolver = "2")
├── deny.toml                   # cargo-deny license & advisory gate (ZERO GPL/AGPL)
└── wubaiji_core/               # PyO3 cdylib `_wubaiji_core` + pure-Rust library targets
    ├── Cargo.toml
    └── src/
        ├── lib.rs              # PyO3 module root + submodule registration
        ├── dmx/                # 15-layer mixer, GM, 6-state SafetyInterlock, wire codecs, pacing
        │   ├── mod.rs
        │   ├── mixer.rs        # 15-layer BASE/SHAPE/CLIP mixing & sparse active masks
        │   ├── safety.rs       # 6-state SafetyInterlock + Grand Master
        │   ├── wire.rs         # Art-Net 4, sACN E1.31, BEYOND SNTC UDP 8405
        │   └── pacing.rs       # Windows high-res waitable-timer 40-120Hz output worker
        ├── timeline/           # Deterministic timeline evaluation, fades, curves, hold, light-track
        │   ├── mod.rs
        │   ├── curves.rs       # Monotonic cubic Bezier CurveMapping (32-subdiv exact parity)
        │   ├── evaluator.rs    # Multi-track/clip playback, hold_mode, move-in-dry, fades
        │   └── filters.rs      # Motor limit/speed/force, pump master/precharge, light-tracking
        ├── expr/               # Sandboxed EffectProgramV3 & ClipPostProgram AST compiler/VM
        │   ├── mod.rs
        │   ├── parser.rs       # Recursive-descent strict math expression parser
        │   └── vm.rs           # Bounded vector evaluator (no Python eval, NaN/Inf rejected)
        ├── io/                 # Frame blobs (Zstd/Zlib), persistent structural-sharing undo
        │   ├── mod.rs
        │   ├── frame_blob.rs   # Pack/unpack 512B frame batches with Zstd & legacy Zlib compat
        │   └── undo_store.rs   # O(changed) structural-sharing snapshot store (replaces Immer)
        └── dx12/               # Safe Rust FFI over native/include/wubaiji_abi.h + engine3d.fbs
            ├── mod.rs
            ├── abi.rs          # #[repr(C)] exact structs + compile-time size_of! assertions
            └── bridge.rs       # Dynamic DLL loader (`libloading`) + FlatBuffers wire framing
```

---

## 2. PyO3 Module Surface (`import _wubaiji_core`)

### 2.1 Root Functions
```python
def core_version() -> str: ...
def dx12_abi_version() -> int: ...  # Must equal WUBAIJI_DX12_ABI_VERSION (3)
```

### 2.2 Submodule `_wubaiji_core.dmx`

#### Constants & Pure Helpers
```python
DMX_CHANNELS: int = 512


def apply_grand_master(frame: bytes | bytearray | memoryview, gain: float) -> bytes:
    """Exact QLC+ parity: floor(v * gain + 0.5) clamped to 0..255. gain >= 1.0 returns unchanged."""


def motor_8bit_to_16bit_pair(logical_value: float) -> tuple[int, int]:
    """Exact legacy parity: >=255.0 -> (255, 255); else round(clamp(v,0,255)*256) split hi/lo."""
```

#### `DmxMixerEngine` (15-Layer Sparse Mixer)
```python
class DmxMixerEngine:
    def __init__(self) -> None: ...
    def set_idle_defaults(self, universe: int, values: bytes, mask: bytes) -> None: ...
    def set_xy_reference(self, universe: int, offsets: bytes, mask: bytes) -> None: ...
    def set_output_filter(self, universe: int, allow_mask: bytes | None) -> None: ...
    def set_grand_master(self, gain: float) -> None: ...
    def grand_master(self) -> float: ...
    def submit_layer(
        self,
        layer_id: str,  # One of the 15 DmxLayerId values
        universe: int,
        channels: bytes,  # Exact 512 bytes
        active_mask: bytes,  # Exact 512 bytes (0 or non-zero)
        gain: float = 1.0,
        anchor: bytes | None = None,
    ) -> None: ...
    def clear_layer(self, layer_id: str, universe: int | None = None) -> None: ...
    def release_all(self) -> None: ...
    def mix_universe(self, universe: int) -> tuple[bytes, bytes]:
        """Returns (virtual_512b, physical_post_gm_filter_512b). Releases GIL during batch mix."""

    def mix_dirty_batch(self) -> list[tuple[int, bytes, bool]]:
        """Mixes all dirty universes; returns [(universe, physical_512b, changed_since_last_send)]."""

    def channel_owners(self, universe: int) -> list[list[str]]: ...
```

**Exact 15-Layer Mixing Parity Invariants:**
1. Layer order is strictly `BASE (fader < programmer < tester < linker)` → `SHAPE (effect, effect_auto, matrix, matrix_audio, audio, joystick, clip_traj, ml_lab)` → `CLIP (clip_playback, clip_preview, timeline)`.
2. Every layer is sparse `(data[512], active_mask[512])`: writing `0` with `active_mask[i] = 1` is distinct from inactive (`active_mask[i] = 0`).
3. `BASE` layers resolve by ascending LTP over idle defaults (`motor_x/y` neutral = `128`, `motor_z` respects explicit profile default or `128`, `motor_*_fine` = `0`, `function_* == 0` NOT registered).
4. `SHAPE` layers:
   - `ABSOLUTE_DIRECT_SHAPE_LAYERS` (`effect`, `effect_auto`, `matrix`, `audio`, `matrix_audio`, `ml_lab`) write absolute values (do NOT subtract base anchor); `AUDIO_HTP_SHAPE_LAYERS` (`audio`, `matrix_audio`) resolve HTP against active levels.
   - Relative shape layers (`joystick`, `clip_traj`) apply `base + mean((shape_k - anchor_k) * gain_k)` clamped to `0..255`.
5. `CLIP` layers (`clip_playback`, `clip_preview`, `timeline`) override active channels cleanly in deterministic order.
6. Snapshot exposed to monitors/UI is captured **before** Grand Master and output filtering; hardware output applies `Grand Master → SafetyInterlock → Output Filter` in exact order.

#### `SafetyInterlockEngine` (6-State Hardware Interlock)
```python
class SafetyInterlockEngine:
    def __init__(self) -> None: ...
    def set_rules(self, rules_json: bytes) -> None: ...  # msgspec JSON of list[SafetyInterlockRule]
    def arm(self) -> None: ...
    def disarm(self) -> None: ...
    def trigger_blackout(self) -> None: ...
    def reset(self) -> None: ...
    def state(self) -> int: ...  # InterlockState IntEnum 0..5
    def process(self, universe: int, frame: bytes) -> bytes:
        """Pure <10us check/clamp/hard-stop/blackout over 512 channels."""
```
- Threshold defaults: `warning >= 1`, `soft_limit >= 3`, `hard_stop >= 6`, `blackout_device_ratio = 0.5`.
- `BLACKOUT (5)` zeroes all output bytes and latches until explicit `reset()`.

#### Wire Packet Codecs & Precision Pacer
```python
def encode_artnet_dmx(universe_1based: int, data_512: bytes, sequence: int = 0) -> bytes:
    """Art-Net 4 OpDmx (0x5000): 0-based universe (u-1), even payload length 512 (0x02, 0x00)."""


def encode_artnet_poll() -> bytes: ...


def encode_sacn_dmx(
    universe_1based: int,
    data_512: bytes,
    sequence: int,
    cid_16: bytes,
    source_name: str = "Wubaiji ULTRA",
    priority: int = 100,
) -> bytes:
    """ANSI E1.31 sACN packet: 1-based universe, sequence wraps mod 256 (0..255)."""


def encode_beyond_sntc(seconds: float, fps: float = 25.0) -> bytes:
    """Pangolin BEYOND SNTC UDP 8405 timecode packet."""


class OutputPacer:
    """Dedicated OS thread (outside GIL) using Win32 CREATE_WAITABLE_TIMER_HIGH_RESOLUTION."""

    def __init__(self, hz: float = 40.0) -> None: ...
    def start(self, mixer: DmxMixerEngine, safety: SafetyInterlockEngine, routes_json: bytes) -> None: ...
    def stop(self) -> None: ...
    def stats(self) -> dict[str, int | float]: ...
```

---

### 2.3 Submodule `_wubaiji_core.timeline`

```python
def evaluate_curve_scalar(
    points: list[tuple[float, float, float | None, float | None, float | None, float | None]], x: float
) -> float:
    """Bit-exact monotonic cubic Bezier (32-subdiv) / linear curve evaluation."""


def evaluate_curve_batch(
    points: list[tuple[float, float, float | None, float | None, float | None, float | None]], xs: bytes
) -> bytes:
    """Vectorized float64 array curve evaluation (releases GIL)."""


class TimelineEvaluator:
    def __init__(self) -> None: ...
    def load_document_msgpack(self, payload: bytes) -> None:
        """Ingest serialized ProjectDocument (msgspec.msgpack.encode) and precompile clip tables."""

    def reset_consumption(self) -> None: ...
    def evaluate_at(self, position_s: float) -> dict[int, bytes]:
        """Deterministic evaluation at `position_s` returning {universe: 512B}. Releases GIL."""

    def bake_range(
        self,
        start_s: float,
        end_s: float,
        sample_rate_hz: float,
        universes: list[int] | None = None,
    ) -> tuple[dict[int, bytes], str]:
        """Returns ({universe: concatenated N*512B}, sha256_hex). Releases GIL."""
```

**Required Timeline Parity Features (Verified by Tier-2 Golden Twin Oracle = 0 byte diffs):**
- `hold_mode` (`none`, `last_frame`, `last_cycle`) & consumption / takeover masks on seek/rewind.
- `LEAD_IN` pre-arrival boost & track `move_in_dry` (`move_in_dry_lead_sec` clamped `[0.05, 5.0]`, default `0.6`).
- Independent `fade_in_direction` / `fade_out_direction` / `fade_direction_edge` (`both`/`in`/`out`), `fade_type_ratio_in/out`, F14 `transition_strategy` & `transition_curve`.
- Directional grouping (`fade_groups`, `parallel`/`sequential`, `fade_group_pauses`, `fade_group_sequence_batches`, `fade_group_spatial_scope`, `fade_group_skip_base_order`, `fade_group_direction_overrides`, `fade_group_mirror`, `fade_group_interleave`, `seq_delay_in/out`, `seq_delay_curve`).
- Light-tracking attack/release envelope (`pump`/`valve`, `threshold`, `color`, `max_brightness` honoring `0`).
- Post-output filters (`motor_limit_scale`, `motor_speed_limit_dps`, `pump_master_scale`, trapezoidal `motor_force_*`, `precharge_*` honoring `0.0ms`, `trajectories` overlay, `EffectProgramV3`, `ClipPostProgram`).

---

### 2.4 Submodule `_wubaiji_core.expr`

```python
class CompiledEffectV3:
    @staticmethod
    def compile(program_json: bytes) -> "CompiledEffectV3": ...
    @property
    def referenced_fields(self) -> list[str]: ...
    @property
    def output_channels(self) -> list[str]: ...
    def evaluate(
        self,
        fixture_count: int,
        context_f64: dict[str, bytes | float],  # scalar float or contiguous float64 bytes[N]
    ) -> dict[str, bytes]:
        """Returns {channel: uint8 bytes[fixture_count]} rounded & clamped [0..255]. Releases GIL."""


class CompiledClipPost:
    @staticmethod
    def compile(program_json: bytes) -> "CompiledClipPost": ...
    @property
    def work_units(self) -> int: ...
    def evaluate(
        self,
        fixture_count: int,
        context_f64: dict[str, bytes | float],
    ) -> dict[str, bytes]:
        """Enforces fixture_count <= 8192 and fixture_count * work_units <= 262_144."""
```

**Sandbox Invariants (Must Reject Malicious Inputs with `ValueError`):**
- Strictly allowlisted AST nodes: numeric literals, identifiers in declared context/vars, unary `+/-`, binary `+ - * / % **`, comparisons `< <= > >= == !=`, conditional `a if cond else b`, pure math functions (`sin`, `cos`, `tan`, `abs`, `min`, `max`, `clamp`, `floor`, `ceil`, `round`, `sqrt`, `pow`, `exp`, `log`, `atan2`, `lerp`, `smoothstep`, `fract`, `mod`).
- **Forbidden:** attribute access (`.`), subscripts, lambdas, comprehensions, imports, calls to unlisted names, strings, division by zero yielding NaN/Inf without clamp, AST depth > 32, total nodes > 512, work units > 262,144.

---

### 2.5 Submodule `_wubaiji_core.io`

```python
def pack_frames_blob(
    universes: list[int],
    timestamps_f64: bytes,
    frames_concat_512b: bytes,
    codec: str = "zstd",  # "zstd" (v3 default) or "zlib" (v2 backward compat)
    level: int = 3,
) -> bytes: ...


def unpack_frames_blob(blob: bytes) -> tuple[list[int], bytes, bytes]: ...


class PersistentUndoStore:
    """Structural-sharing O(changed) snapshot engine (Rust `im`/`rpds`, replaces C++ Immer+nanobind)."""

    def __init__(self, max_depth: int = 256) -> None: ...
    def capture_msgpack(self, document_msgpack: bytes, label: str = "") -> str:
        """Returns snapshot_id."""

    def restore_msgpack(self, snapshot_id: str) -> bytes: ...
    def undo(self) -> tuple[str, bytes] | None: ...
    def redo(self) -> tuple[str, bytes] | None: ...
    def clear(self) -> None: ...
```

---

### 2.6 Submodule `_wubaiji_core.dx12`

Thin, safe Rust FFI bridge wrapping `native/include/wubaiji_abi.h` (ABI v3) and `native/schemas/engine3d.fbs` (`"WB3D"`):

```python
class Dx12SessionBridge:
    def __init__(
        self,
        dll_path: str,
        *,
        hwnd: int = 0,
        notify_hwnd: int = 0,
        notify_msg_id: int = 0,
        width: int = 1280,
        height: int = 720,
        dpi_scale: float = 1.0,
        prefer_warp: bool = False,
        enable_debug_layer: bool = False,
        headless: bool = False,
        hdr_swapchain: bool = False,
        resource_root: str = "",
        xess_dll_dir: str = "",
        fsr_dll_dir: str = "",
    ) -> None: ...
    def configure_viewport(self, width: int, height: int, dpi_scale: float, visible: bool) -> None: ...
    def push_dmx_universes(
        self,
        scene_token: str,
        tick: int,
        sequence: int,
        generation: int,
        document_revision: int,
        epoch: int,
        seconds: float,
        authored_seconds: float,
        flags: int,
        universes: list[tuple[int, int, bytes]],  # (universe_id, revision, 512B)
    ) -> None: ...
    def publish_programme_clock(
        self, scene_token: str, programme_id: str, revision: int, position_us: int, playing: bool
    ) -> None: ...
    def push_spatial_poses(self, poses: list[tuple[int, float, float, float, float]]) -> None: ...
    def push_input(
        self,
        kind: int,
        modifiers: int,
        button_or_pressed: int,
        buttons_or_repeat: int,
        x: float,
        y: float,
        delta_x: float,
        delta_y: float,
        text_or_key: str = "",
    ) -> None: ...
    def submit_command_fb(self, fb_bytes: bytes) -> None: ...
    def query_fb(self, req_fb_bytes: bytes) -> bytes: ...
    def poll_events_fb(self) -> bytes | None: ...
    def render_offline_frame(
        self,
        width: int,
        height: int,
        pixel_format: int,
        flags: int,
        frame_index: int,
        show_seconds: float,
        authored_seconds: float,
        hdr_white_nits: float,
        hdr_peak_nits: float,
        universes: list[tuple[int, int, bytes]] = [],
    ) -> tuple[bytes, int, bytes]:
        """Returns (pixel_bytes, stride_bytes, sha256_32b). Releases GIL during GPU readback."""

    def close(self) -> None: ...


def query_dx12_stateless_fb(dll_path: str, req_fb_bytes: bytes) -> bytes:
    """Calls wubaiji_dx12_query_fb(NULL, ...) for pure-CPU defaults/admission/catalog queries."""
```

### Rust `#[repr(C)]` Compile-Time ABI Assertions (Required in `crates/wubaiji_core/src/dx12/abi.rs`)
```rust
const _: () = {
    assert!(core::mem::size_of::<WubaijiDmxFrameMeta>() == 64);
    assert!(core::mem::size_of::<WubaijiDmxUniverseFrame>() == 528);
    assert!(core::mem::size_of::<WubaijiSpatialPose>() == 20);
    assert!(core::mem::size_of::<WubaijiOfflineFrameDesc>() == 56);
    assert!(core::mem::size_of::<WubaijiOfflineFrameResult>() == 56);
    #[cfg(target_pointer_width = "64")]
    {
        assert!(core::mem::size_of::<WubaijiDx12CreateParams>() == 72);
        assert!(core::mem::size_of::<WubaijiViewportInput>() == 40);
    }
};
```

---

## 3. GIL, Error Mapping & Performance Gates

1. **GIL Discipline:** Every batch operation (`mix_dirty_batch`, `evaluate_at`, `bake_range`, `CompiledEffectV3::evaluate`, `pack_frames_blob`, `unpack_frames_blob`, `render_offline_frame`) MUST call `py.allow_threads(|| ...)` after borrowing input buffers.
2. **Error Mapping:**
   - Invalid arguments / out-of-range indices / sandbox violations → `PyValueError`
   - Invalid FlatBuffer / ABI version mismatch / DX12 device error → `PyRuntimeError` with `wubaiji_dx12_last_error()` detail
   - Socket / file IO failures → `PyOSError`
   - Zero `unwrap()` or `panic!()` reachable from untrusted Python/file/network inputs.
3. **CI Acceptance Gates:**
   - `cargo test --workspace` — 100% pass
   - `cargo clippy --workspace --all-targets -- -D warnings` — 0 warnings
   - `cargo deny check` — 0 license/advisory violations
   - `maturin develop --release` — clean wheel build for Python 3.13 x86_64 Windows
   - Tier-2 Golden Twin Oracle: **0 byte diffs** across all reference showfiles (`水仙十字`, `至冬7.0`, `To The Moon`).
