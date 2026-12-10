# Wubaiji ULTRA (雾白纪 ULTRA)

**English** | [简体中文](README_ZH.md)

A real-time music fountain, DMX512 show-control, and DirectX 12 3D virtual stagecraft studio for Windows — **built to drive real-world stage hardware while feeling like a playable, expressive creative sandbox game**.

Built with **Python 3.13**, **PySide6 (LGPL-3.0)**, **PySide6-QtAds (LGPL-2.1)**, a **6-crate Rust core (PyO3)**, and a **native C++20 DirectX 12 engine**.

> [!NOTE]
> This open-source repository builds and runs out of the box with **DirectX 12 + AMD FidelityFX FSR 3.1 (MIT)** and does not include proprietary third-party binaries (such as the Intel XeSS 3 SDK). To enable optional Intel XeSS 3 support in local or official builds, see [`resources/engine3d/XESS3_LOCAL_SDK.md`](resources/engine3d/XESS3_LOCAL_SDK.md).

---

## Why Wubaiji ULTRA — Four Core Pillars

Wubaiji ULTRA is built on real-world DMX512 engineering control, yet refuses to stop at the dry boundaries of traditional industrial consoles. Its design centers on four pillars:

### 1. Real-World Show Control with a Recording-First Choreography Workflow (Depence Interop Ready)
Designed to drive real music fountains and live stages reliably while modernizing how shows are authored:
- **Live Recording as the Core Workflow (`RecordEngine`):** Instead of plotting hundreds of dry keyframes by hand, hit record while the music plays and perform water jets, lighting cues, motor sweeps, and live effects directly onto multi-track timeline clips for instant layering and refinement.
- **Original Live-Performance Mechanics:** Combine **Sync Mode** (synchronized multi-group response, water-height light tracking, wing/block fan topologies) with **Joystick-Bound Effect Amplitude** (`Astrolabe Well` & `Alt+J` learn) so hand motion directly breathes dynamics and rhythm into live effects as you record.
- **Production-Grade Output & Depence Integration:** Deterministic **40 Hz** Art-Net 4 / sACN E1.31 / BEYOND SNTC (UDP 8405) output (`0.47 µs` jitter), 6-state pump/flame `SafetyInterlock`, 15-layer mixing, seamless live network sync with **Depence**, and headless import/export for `.depence` / `.dfix`, MVR 1.6, GDTF 1.2, and OpenTimelineIO — backed by Rust + C++20 DX12 (`0.26–0.59 ms/frame` real-show playback, `1–2 s` full-show baking, `0.21–0.65 ms` Undo).

### 2. Beyond Industrial Consoles: Game-Grade Art Direction, Interaction & Motion
Traditional engineering software stops at cramped dark parameter grids. Wubaiji ULTRA intentionally pushes visual craft and ergonomics toward the polish of a modern stylized game:
- **Cohesive Warm-Ivory Archive Aesthetic:** Unified single-source design tokens (`tokens.py` + `stylesheet.py`), chamfered dossier cards, clear typographic hierarchy, and zero dark-grid visual fatigue.
- **Game-Like Responsiveness & Tactile Feedback:** **120 Hz second-order spring-physics transitions**, subtle UI sound cues, an **8-sector liquid-glass radial timeline wheel**, and direct-manipulation controls (Astrolabe XY joystick, live faders, in-lane Bezier curves) that make cue sculpting feel responsive and playful.

### 3. Unbound from Physical Limits: Playful Advanced Features Built Purely for Virtual Worlds
While fully capable of driving real hardware, many of Wubaiji ULTRA's most enjoyable systems intentionally break free from bolted-down physical rigs — turning the studio into a **casual-game-like virtual water-show sandbox**:
- **Free-Roaming Kinetic Choreography:** Use the **Spatial Stage (`Boat Oarsmen`)** and **Route Animator** to send fixtures gliding along dynamic splines, branching track switches, and synchronized moving formations — exploring imaginative aquatic choreography that does not yet exist in conventional fixed installations.
- **Switchable Stylized 3D Worlds (DX12):** Toggle live between **Fantasy Atmospheric Ocean & Lighting (Mode 0)**, **Graphic 2D Plan (Mode 1)**, and **Stylized NPR / Painterly Soft Kuwahara (Mode 2)** so directing a show feels like playing inside an atmospheric virtual world rather than inspecting an engineering wireframe.

### 4. One App, "Dual-System" Switching & Native Local AI Assistant
Two genuinely different workflows live side-by-side inside one application, joined by an offline-capable AI assistant:
- **Seamless Dual-System Switching (120 Hz FLIP):** Switch instantaneously between **Classic Mode** (5 full engineering workspaces & 20 deep panels for precision patching, signal graphs, and multi-universe production) and **Minimal Mode** (distinct layout, visual rhythm, and interaction grammar built from scratch for shorter workflows and higher creative freedom: Unified Creation Studio + 15-Slot Scene Vault + Pen-Draw Minimal Timeline).
- **Local AI Assistant & Built-in MCP:** Minimal Mode is natively designed for end-to-end local LLM choreography — verified locally with **Qwen4 35B-A3B** (MoE, `llama.cpp` Vulkan) for offline natural-language cue creation and live selection sculpting, complemented by 55 in-process FastMCP tools (no model weights bundled; also connects to any OpenAI-compatible endpoint).

---

## Key Features

- **Multi-Track Timeline & Choreography:** Polymorphic DMX, effect, audio, and visual tracks with curve/envelope editing, loop regions, markers, 1,060 built-in effect presets, 427 matrix slideshow presets, 51 pixel modes, spatial formation staging, and a route animator.
- **Deterministic Real-Time Rust Core (`_wubaiji_core`):** Six-crate workspace executing outside the Python GIL for 15-layer DMX mixing (`BASE` / `SHAPE` / `CLIP`), a 6-state hardware safety interlock, Grand Master scaling, Win32 high-resolution 40 Hz hardware pacing, Art-Net 4 / sACN E1.31 / BEYOND SNTC (UDP 8405) wire encoding, structural-sharing undo (`PersistentUndoStore`), Zstd/Zlib frame blobs, and a bounded AST expression VM.
- **Native DirectX 12 3D Simulation (`wubaiji_engine3d`):** Driven through a 22-function C ABI v3 ([`native/include/wubaiji_abi.h`](native/include/wubaiji_abi.h)), FlatBuffers `"WB3D"` frames ([`native/schemas/engine3d.fbs`](native/schemas/engine3d.fbs)), and NNG named-pipe IPC (`wubaiji_ipc`), delivering a lightweight, high-framerate real-time 3D stage compared to heavy commercial pre-visualization suites (such as Depence) — native C++20 DX12 with compressed LOD meshes (`meshoptimizer`), AMD FSR 3.1 / optional XeSS 3 upscaling, and a ~516 MB footprint for lower VRAM consumption and smooth frame rates even on mid-range GPUs and modern high-memory integrated graphics:
  - **Music Fountains & DMX Lighting:** Real-time water-jet physics, nozzles, pumps, valves, and RGBW lighting matrices synchronized to 40 Hz DMX output.
  - **3D Volumetric Lasers:** Real-time volumetric laser beam rendering with live **BEYOND SNTC (UDP 8405)** synchronization.
  - **Fireworks / Pyrotechnics (`.qfpyro.json`):** First-party open JSON choreography format (`QFPYRO v1.0`, 39+ shell types) rendered directly in the 3D scene.
  - **Video Projection Mapping:** In-scene DirectX 12 video projector shaders for surface and water-screen projection.
  - **Drone Swarm Visualization (`.ddsf`):** Real-time 3D drone swarm rendering via unencrypted `.ddsf` JSON trajectories (compatible with the Depence / DroneForge `.ddsf` ecosystem).
  - **Custom 3D Model Import (`FBX` / `glTF` / `GLB`):** Native `ufbx` and `cgltf` asset ingestion with compressed LOD meshes (`meshoptimizer`) and Dear ImGui / ImGuizmo stage placement.
  - **Camera Timeline Animation:** Keyframeable cinematic camera tracks synchronized directly to the music timeline.
  - **Multi-Camera Live Switching & Bookmarked Viewpoints:** Direct multi-angle camera switching during live performance and deterministic offline video export.
  - **3 Built-in Stylized 3D Render Modes:** Live-switchable **Fantasy Atmospheric Lighting (`Mode 0`)**, **Graphic 2D Plan (`Mode 1`)**, and **Stylized NPR + Soft Kuwahara painterly look (`Mode 2`)**.
  - **Built-in AMD FSR 3.1 (MIT) + Optional Intel XeSS 3 Acceleration:** Open-source builds run out of the box on DX12 + FSR 3.1; local and official builds automatically enable XeSS-SR / XeSS-FG / XeLL when the optional SDK is placed locally.
  - **Native HDR10 Offline Video Export:** Deterministic 720p–4K 24–120fps offline rendering directly from DX12 (`RGB10A2_PQ` HDR10 / `RGBA16F` / `RGBA8`) via LGPL `PyAV`.
- **Dockable Desktop Workbench:** Warm-Ivory light theme driven by centralized design tokens (`tokens.py` + `stylesheet.py`), 5 classic workspaces (3D Construction, Arrangement & Timeline, Control & Patch, Spatial Stage, Quad View) plus a Minimal Studio mode with an 8-sector radial timeline wheel and quick scene slots.
- **Industry Format Interop & Extensibility:** Headless codecs for `.dmxt`, `.depence` (import-only), `.dfix`, MVR 1.6, GDTF 1.2, OpenTimelineIO, `.qfpyro.json`, `.ddsf`, and CSV patch tables, plus Pluggy extension hooks and in-process FastMCP tooling.

---

## Measured Benchmarks (Windows 11 x64)

Local measurements on complex multi-universe production shows (40 Hz playback = `25.0 ms` frame budget):

| Workload | Test Scenario | Measured Result |
| :--- | :--- | :--- |
| Real-time timeline eval + 15-layer mix + interlock | 25–35 universes, real full-length shows | `0.26–0.59 ms / frame` |
| Full-show 40 Hz timeline baking (Rust batch) | 178–188 s, 25–35 universes (178k–263k universe-frames) | `1.09–2.14 s` |
| Undo / Redo snapshot restore | 102,135-frame project (`PersistentUndoStore`) | `0.21–0.65 ms` |
| 64-universe 40 Hz DMX output pacing | Rust Win32 WaitableTimer (`OutputPacer`) | `0.47 µs` mean jitter (0 overruns) |
| Hardware safety interlock pass | 512-channel 6-state rule evaluation | `0.747 µs / 512B` |
| Standalone bundle size (`--onedir --plain`) | Windows x64 (without XeSS3 / with optional XeSS3) | `516 MB` / `613 MB` |

Compared with heavy commercial pre-visualization suites like Depence, the native C++20 DX12 renderer + `meshoptimizer` LOD pipeline + AMD FSR 3.1 (MIT) / optional Intel XeSS 3 upscaling keeps the standalone footprint around `516 MB`, reducing VRAM pressure and sustaining smooth real-time frame rates on mid-range GPUs and modern high-memory integrated graphics.

---

## Architecture

The Python codebase follows a strict acyclic 5-layer architecture enforced by `import-linter` (zero Qt imports outside `ui/`, and horizontal isolation across all 20 workspace panels):

```mermaid
flowchart TD
    subgraph L4["UI Layer (src/wubaiji/ui — PySide6 + QtAds + wgpu)"]
        SHELL["Workbench Shell (MainWindow / DockWorkspaceHost / Win11 Chrome)"]
        THEME["Theme Tokens & Master Stylesheet (tokens.py / stylesheet.py)"]
        PANELS["20 Isolated Workspace Panels (timeline / programmer / topview / scene3d ...)"]
        VIEWPORT["DX12 Viewport Host & Standalone --fountain3d Window"]
    end

    subgraph L35["Plugins Layer (src/wubaiji/plugins — Pluggy)"]
        PRESETS["Effect Presets (1,060) / Matrix Slides (427) / Pixel Modes (51)"]
        ENGINES["Spatial Motion / Oarsmen / TrackLinker / RouteAnimator / SelfMap"]
        TRACKS["Polymorphic Tracks & AST Expression Sandbox"]
    end

    subgraph L2["Application Layer (src/wubaiji/application — Headless)"]
        ROOT["CompositionRoot (ProjectSession / CommandBus)"]
        PLAYBACK["PlaybackService & BakeService"]
        MIXER["LiveMixerService & SafetyInterlockProcessor"]
        AIAPP["AIService & PolicyGate"]
    end

    subgraph L1["Ports & SPI (src/wubaiji/ports)"]
        PROTO["typing.Protocol Contracts, Pluggy HookSpecs & Memory Fakes"]
    end

    subgraph L0["Domain Layer (src/wubaiji/domain)"]
        DOMAIN["Immutable msgspec.Struct Models (ProjectDocument / Clip / DmxLayerId)"]
    end

    subgraph L3["Infrastructure & Native Cores"]
        INFRA["src/wubaiji/infrastructure (Adapters / Codecs / PyAV / FastMCP)"]
        RUST["Rust Workspace (_wubaiji_core: dmx / timeline / expr / io / dx12_ffi / core)"]
        CPP["C++20 DX12 Engine (wubaiji_engine3d.dll: C ABI v3 + WB3D FlatBuffers)"]
        HW["DMX Output Boundary (Art-Net 4 / sACN E1.31 / SNTC UDP 8405)"]
    end

    SHELL --> PANELS
    PANELS --> THEME
    PANELS --> ROOT
    SHELL --> VIEWPORT

    L4 --> L2
    L4 --> L1
    L4 --> L0

    L35 --> L1
    L35 --> L0

    ROOT --> PLAYBACK
    ROOT --> MIXER
    ROOT --> AIAPP
    L2 --> L1
    L2 --> L0
    L1 --> L0

    INFRA --> L1
    INFRA --> L0
    INFRA <--> RUST
    RUST <--> CPP
    VIEWPORT -. "C ABI v3 + WB3D FlatBuffers / NNG IPC" .-> CPP
    MIXER -. "40Hz Frame Batch" .-> RUST
    RUST -. "512B/Universe Wire Packets" .-> HW
```

---

## Directory Structure

```text
wubaiji-ultra-v3/
├── main.py                                  # Entry point (GUI / --fountain3d / --mcp / --check-boot)
├── pyproject.toml                           # Dependencies, ruff, pyright, mypy, import-linter, deptry, pytest
├── CMakePresets.json                        # MSVC C++20 DX12 preset (windows-x64-relwithdebinfo)
├── crates/                                  # 6-crate Rust workspace (_wubaiji_core)
│   ├── Cargo.toml & deny.toml               # Workspace config & dependency license policy
│   ├── wubaiji_dmx/                         # 15-layer DMX mixer, safety interlock, 40 Hz pacer & wire codecs
│   ├── wubaiji_timeline/                    # Deterministic timeline evaluator, batch bake, curves & ZipCrypto
│   ├── wubaiji_expr/                        # Signal chain & bounded AST expression VM
│   ├── wubaiji_io/                          # Zstd/Zlib frame blobs, PersistentUndoStore, .depence XML, WASAPI
│   ├── wubaiji_dx12_ffi/                    # Safe Rust <-> C ABI v3 bridge
│   └── wubaiji_core/                        # PyO3 0.29 bindings & .pyi type stubs
├── native/                                  # C++20 DirectX 12 engine & IPC
│   ├── include/wubaiji_abi.h                # 22-function C ABI v3 contract
│   ├── schemas/engine3d.fbs                 # "WB3D" FlatBuffers wire schema
│   ├── wubaiji_ipc/                         # NNG named-pipe IPC library & tests
│   └── wubaiji_engine3d/                    # DX12 renderer, ImGui viewport controls & CTest suite
├── src/wubaiji/                             # Layered Python application
│   ├── app.py                               # CompositionRoot bootstrap & CLI mode dispatch
│   ├── domain/                              # L0 immutable msgspec.Struct models & enums (zero Qt / IO)
│   ├── ports/                               # L1 Protocol interfaces, Pluggy HookSpecs & test fakes
│   ├── application/                         # L2 session, command bus, playback, mixer, recording & AI services
│   ├── infrastructure/                      # L3 native adapters, DMX transport, codecs, PyAV & FastMCP
│   ├── plugins/                             # L3.5 effect presets, matrix, spatial/route engines & tracks
│   └── ui/                                  # L4 theme tokens, widgets, QtAds shell & 20 isolated panels
├── assets/                                  # Fonts, CC0 UI sound effects & offline user manual
├── resources/                               # 3D asset manifests, Takram atmosphere LUTs, FSR 3.1 & Tabler icons
├── golden_baselines/                        # Deterministic regression baselines (DMX / wire contracts / UI manifest)
├── packaging/                               # PyInstaller --onedir --plain release spec
├── tests/                                   # unit / contract / integration / e2e suites & ScenarioHarness
├── tools/                                   # Diagnostics (diag_doctor), panel sandbox, scaffolder, gates & release tools
├── docs/                                    # Architecture, Rust core spec & engineering workflow docs
├── .github/                                 # Windows CI workflows, CODEOWNERS & Issue/PR templates
└── .agents/                                 # Automated coding-agent guidelines (paired with AGENTS.md)
```

---

## Building & Running Locally

### Prerequisites (Windows x64)

- **Python 3.13** + [`uv`](https://docs.astral.sh/uv/)
- **Rust stable** + `maturin` (optional: `cargo-deny`)
- **Visual Studio 2022 (MSVC C++20)** + **CMake >= 3.21** + **Ninja**

### Quick Start (PowerShell)

```powershell
# 1. Sync Python environment (.venv)
uv sync --frozen --all-extras

# 2. Build Rust PyO3 extension (_wubaiji_core)
uv run maturin develop --uv --manifest-path crates/wubaiji_core/Cargo.toml --release

# 3. Configure, build & test C++20 DX12 engine (run from MSVC Developer PowerShell)
cmake --preset windows-x64-relwithdebinfo
cmake --build --preset windows-x64-relwithdebinfo --parallel
ctest --preset windows-x64-relwithdebinfo --output-on-failure

# 4. Launch Wubaiji ULTRA
.venv\Scripts\python.exe main.py
```

### Local LLM Support

Minimal Mode and the constrained-grammar effect generator (`effect_program/v3` & `ClipPostProgram`) are verified locally with **Qwen4 35B-A3B** (MoE, GGUF via `llama.cpp` Vulkan), smoothly supporting the full Minimal Mode choreography workflow offline. No model weights are bundled in this repository; you can point the studio at a local `llama-server` (`WUBAIJI_AI_EFFECT_HOME`) or any OpenAI-compatible local/cloud endpoint.

### Optional Intel XeSS 3 Support

Open-source checkouts compile cleanly with `WUBAIJI_HAS_XESS3_SDK=0` using DirectX 12 and AMD FidelityFX FSR 3.1 (MIT). To enable optional Intel XeSS 3 upscaling, frame generation, and low-latency support locally or in official builds, place the Intel XeSS 3.0.2 SDK files in the gitignored paths documented in [`resources/engine3d/XESS3_LOCAL_SDK.md`](resources/engine3d/XESS3_LOCAL_SDK.md) and rebuild.

---

## Development & Testing

See [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`docs/engineering/DEVELOPMENT_WORKFLOW.md`](docs/engineering/DEVELOPMENT_WORKFLOW.md) for contribution guidelines (and [`AGENTS.md`](AGENTS.md) if using AI coding assistants):

```powershell
# Runtime & native ABI diagnostics
.venv\Scripts\python.exe -m tools.debug.diag_doctor

# Launch a single UI panel in isolation
$env:QT_QPA_PLATFORM = "windows"
.venv\Scripts\python.exe -m tools.debug.panel_sandbox programmer

# Scaffold a new extension module (panel / effect / codec / track / ai-provider)
.venv\Scripts\python.exe -m tools.scaffold panel my_panel

# Static checks, architecture contracts & full test suite
.venv\Scripts\ruff.exe format --check .
.venv\Scripts\ruff.exe check .
.venv\Scripts\pyright.exe
.venv\Scripts\mypy.exe --strict src/wubaiji/domain src/wubaiji/ports src/wubaiji/application
.venv\Scripts\lint-imports.exe
.venv\Scripts\deptry.exe src
$env:QT_QPA_PLATFORM = "windows"
.venv\Scripts\python.exe -m tools.quality.check_commercial_gates --static --rust --gui
.venv\Scripts\pytest.exe -q

# Build standalone Windows bundle (--onedir --plain) + CycloneDX SBOM
.venv\Scripts\python.exe -m tools.release.build_release
```

---

## Acknowledgements

Wubaiji ULTRA stands on the shoulders of many open-source libraries, graphics research projects, and community design resources. Full per-component license texts and attributions are maintained in [`LICENSES.md`](LICENSES.md) and [`resources/icons/art_assets/LICENSES.md`](resources/icons/art_assets/LICENSES.md).

### Direct Dependencies & Integrated Projects

- **Desktop UI, Docking & 2D GPU Canvas:** [Qt for Python (PySide6)](https://code.qt.io/cgit/pyside/pyside-setup.git) (LGPL-3.0), [Qt-Advanced-Docking-System](https://github.com/githubuser0xFFFF/Qt-Advanced-Docking-System) (LGPL-2.1), [pygfx/wgpu-py](https://github.com/pygfx/wgpu-py) (BSD-2-Clause), [pyapp-kit/superqt](https://github.com/pyapp-kit/superqt) (BSD-3-Clause)
- **Rust Core, Serialization & Tooling:** [PyO3](https://github.com/PyO3/pyo3) & [maturin](https://github.com/PyO3/maturin) (MIT/Apache-2.0), [rayon](https://github.com/rayon-rs/rayon) (MIT/Apache-2.0), [zstd](https://github.com/facebook/zstd) (BSD-3-Clause), [msgspec](https://github.com/jcrist/msgspec) (BSD-3-Clause), [orjson](https://github.com/ijl/orjson) (MIT/Apache-2.0), [pluggy](https://github.com/pytest-dev/pluggy) (MIT), [loguru](https://github.com/Delgan/loguru) (MIT), [uv](https://github.com/astral-sh/uv) & [ruff](https://github.com/astral-sh/ruff)
- **DirectX 12 3D Engine & Graphics:**
  - [AMD FidelityFX SDK (FSR 3.1)](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK) (MIT)
  - [Takram Three-Geospatial / Atmosphere](https://github.com/takram-design-engineering/three-geospatial) by Shota Matsuda (MIT) — atmospheric scattering & volumetric cloud LUTs
  - [Painted Valley](https://github.com/lucienlmy/painted-valley) (MIT) & [Petalwake](https://github.com/jjcm/petalwake) by Jacob Miller (MIT) — stylized Mode 2 shading, outlines, Kuwahara filter & water optics references (see [`native/wubaiji_engine3d/third_party/mode2/NOTICE.md`](native/wubaiji_engine3d/third_party/mode2/NOTICE.md))
  - [Dear ImGui](https://github.com/ocornut/imgui) (MIT), [ImGuizmo](https://github.com/CedricGuillemet/ImGuizmo) (MIT), [ImPlot](https://github.com/epezent/implot) (MIT), [FlatBuffers](https://github.com/google/flatbuffers) (Apache-2.0), [nng](https://github.com/nanomsg/nng) (MIT), [glm](https://github.com/g-truc/glm) (MIT), [meshoptimizer](https://github.com/zeux/meshoptimizer) (MIT), [ufbx](https://github.com/ufbx/ufbx) (MIT), [cgltf](https://github.com/jkuhlmann/cgltf) (MIT), [stb](https://github.com/nothings/stb) (MIT/Unlicense), [nlohmann/json](https://github.com/nlohmann/json) (MIT), [Tracy](https://github.com/wolfpld/tracy) (BSD-3-Clause), [sentry-native](https://github.com/getsentry/sentry-native) (MIT)
- **Media, Show-Control Formats & AI / MCP:** [PyAV](https://github.com/PyAV-Org/PyAV) & [FFmpeg](https://ffmpeg.org) (BSD-3 / LGPL-2.1), [OpenTimelineIO](https://github.com/AcademySoftwareFoundation/OpenTimelineIO) (Apache-2.0), [open-stage/python-mvr](https://github.com/open-stage/python-mvr) & [python-gdtf](https://github.com/open-stage/python-gdtf) (MIT), [coloraide](https://github.com/facelessuser/coloraide) (MIT), [NumPy](https://numpy.org/) & [SciPy](https://scipy.org/) (BSD-3-Clause), [libsndfile](https://github.com/libsndfile/libsndfile) & [libsoxr](https://sourceforge.net/p/soxr/) (LGPL-2.1), [FastMCP](https://github.com/PrefectHQ/fastmcp) (Apache-2.0), [llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT), [OpenTelemetry](https://github.com/open-telemetry/opentelemetry-python) (Apache-2.0)
- **Fonts, Icons & Visual/Audio Assets:** [Source Han Sans](https://github.com/adobe-fonts/source-han-sans) (SIL OFL-1.1), [Tabler Icons](https://github.com/tabler/tabler-icons) (MIT), [Bootstrap Icons](https://github.com/twbs/icons) (MIT), [game-icons.net](https://game-icons.net) (`lorc`, `delapouite`, CC-BY-3.0), [Hero Patterns](https://heropatterns.com/) by Steve Schoger (CC-BY-4.0), [Open Doodles](https://www.opendoodles.com/) by Pablo Stanley, [Kenney Assets](https://kenney.nl/) (CC0-1.0), [Poly Haven](https://polyhaven.com/) (CC0-1.0), [The Met Open Access](https://www.metmuseum.org/about-the-met/policies-and-documents/open-access) (CC0-1.0)

### Clean-Room Architectural & UX Inspirations (No Source Copied)

- **Show Control & Protocol Design:** [QLC+](https://github.com/mcallegari/qlcplus) (DMX scenes, EFX & show-control ergonomics), [SuperTimecodeConverter](https://github.com/fiverecords/SuperTimecodeConverter) (multi-protocol timecode synchronization), [MIDIMonster](https://github.com/cbdevnet/midimonster) (protocol routing concepts)
- **UI Controls & State Management:** [NodeGraphQt](https://github.com/jchanvfx/NodeGraphQt) (node graph UX & undo semantics), [Kando](https://github.com/kando-menu/kando) (radial pie-menu interaction), [immer](https://github.com/arximboldi/immer) (structural-sharing immutable undo concepts)
- **Visual Language & Spring Motion:** [RhineLabUI](https://github.com/LBEILC/RhineLabUI), [rhine-lab-motion](https://github.com/Rad-Weed/rhine-lab-motion), [rhine-archive-terminal](https://github.com/CHleon900/rhine-archive-terminal), [Rhine-Music-Database](https://github.com/MikeQu223/Rhine-Music-Database)
- **MCP Scene Control Workflows:** [blender-mcp](https://github.com/ahujasid/blender-mcp), [ableton-mcp](https://github.com/ahujasid/ableton-mcp), [gma2-mcp](https://github.com/chienchuanw/gma2-mcp)

---

## License

- First-party source code is licensed under the [**MIT License**](LICENSE).
- Dynamically linked LGPL components (`PySide6` LGPL-3.0; `PySide6-QtAds`, `PyAV`/FFmpeg, `libsndfile`, `soxr` LGPL-2.1) are shipped as unmodified user-replaceable shared libraries in `--onedir --plain` distributions; see [`LGPL-CORRESPONDING-SOURCE-OFFER.md`](LGPL-CORRESPONDING-SOURCE-OFFER.md).
- See [`LICENSES.md`](LICENSES.md), [`CHANGELOG.md`](CHANGELOG.md), and [`SECURITY.md`](SECURITY.md) for full compliance, release notes, and physical DMX safety boundaries.

### Third-Party Format & Copyright Notice

- `.ddsf` (Depence / DroneForge drone show format) and `.depence` / `.dfix` are third-party formats; **Wubaiji ULTRA** is an independent open-source project and is **not** affiliated with, endorsed by, or sponsored by Syncronorm GmbH or any third-party vendor.
- This open-source repository contains **zero** third-party sample `.ddsf`/`.depence`/`.dfix` files, **zero** copied vendor specifications, and **zero** proprietary decryption keys — only clean-room parsers for unencrypted interchange files (plus optional user-supplied credentials via environment variables such as `WUBAIJI_DEPENCE_ZIPCRYPTO_KEYS` / `WUBAIJI_DFIX_ZIPCRYPTO_KEYS` for user-owned encrypted archives).
- Users must ensure they hold valid rights and licenses for any third-party showfiles or media assets they import.
