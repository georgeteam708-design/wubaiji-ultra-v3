# Wubaiji ULTRA (雾白纪 ULTRA)

[![Windows CI Gates](https://github.com/georgeteam708-design/wubaiji-ultra-v3/actions/workflows/ci.yml/badge.svg)](https://github.com/georgeteam708-design/wubaiji-ultra-v3/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Platform: Windows x64](https://img.shields.io/badge/Platform-Windows%20x64-0078D6.svg)](#build--run-from-source)
[![Stack: Python 3.13 | Rust | C++20 DX12](https://img.shields.io/badge/Stack-Python%203.13%20%7C%20Rust%20%7C%20C%2B%2B20%20DX12-orange.svg)](#architecture)

**English** | [简体中文](README_ZH.md)

A real-time music fountain, DMX512 show-control, and DirectX 12 3D virtual stagecraft studio for Windows — **built to drive real-world stage hardware reliably while feeling like a playable, expressive virtual-world sandbox**.

Built with **Python 3.13**, **PySide6 (LGPL-3.0)**, **PySide6-QtAds (LGPL-2.1)**, a **6-crate Rust core (PyO3)**, and a **native C++20 DirectX 12 engine**.

> [!NOTE]
> This open-source repository builds and runs out of the box with **DirectX 12 + AMD FidelityFX FSR 3.1 (MIT)** and includes no proprietary third-party binaries (such as the Intel XeSS 3 SDK). To enable optional Intel XeSS 3 upscaling, frame generation, and low latency in local builds, see [`resources/engine3d/XESS3_LOCAL_SDK.md`](resources/engine3d/XESS3_LOCAL_SDK.md).

---

## Visual Showcase

https://github.com/user-attachments/assets/89b1f958-2bae-4fa4-9296-8bdb097635e9

*35-second live desktop capture (Windows 11, hardware DX12): Mode 0 Fantasy → Mode 2 NPR + Soft Kuwahara → Mode 1 2D Plan → 120 Hz FLIP Dual-System Minimal Studio + 8-sector radial wheel → Timeline Atmosphere Musical-Score Mode → Boat Oarsmen + 4-Corner Scene Blend Pad.*

<p align="center">
  <img src="docs/media/classic_3d_fantasy.webp" alt="Wubaiji ULTRA Classic 3D Construction workspace in DirectX 12 Mode 0 Fantasy Atmospheric twilight" width="100%" />
  <br />
  <sub><b>Classic 3D Construction (DirectX 12 Mode 0 — Fantasy Atmospheric)</b> — Real-time glowing 2-Axis water jets across a 4,987-object fountain stage, live 3D property inspector, and the built-in 50-item all-in-one 3D equipment library.</sub>
</p>

### Stylized DX12 3D Worlds, Weather & Multi-View

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/stylized_npr_kuwahara.webp" alt="DirectX 12 Mode 2 Stylized NPR with Soft Kuwahara painterly filter" width="100%" />
      <br />
      <sub><b>Mode 2 — Stylized NPR + Soft Kuwahara</b> — Live-switchable toon shading and painterly brushstroke post-processing over real-time DMX water physics.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/stylized_2d_plan.webp" alt="DirectX 12 Mode 1 Graphic 2D Plan mode" width="100%" />
      <br />
      <sub><b>Mode 1 — Graphic 2D Plan</b> — High-contrast inked orthographic/illustration rendering for clear spatial composition and stage framing.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/scene3d_weather_screensaver.webp" alt="Early-stage Weather and Atmosphere night sky with stars, aurora, rain and snow trails" width="100%" />
      <br />
      <sub><b>Weather &amp; Atmosphere System (Early-Stage)</b> — Native DX12 solar cycle, night stars, moon, aurora, volumetric clouds, and wind-blown rain/snow trails alongside active water jets.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/quad_multiview.webp" alt="Quad Multi-View workspace with DX12 3D viewport, properties, timeline and 3D library" width="100%" />
      <br />
      <sub><b>Quad Multi-View Workspace</b> — Simultaneous DX12 3D viewport, synchronized inspector, multi-track timeline, and all-in-one 3D equipment shelf.</sub>
    </td>
  </tr>
</table>

### Recording-First Choreography, Musical-Score Timeline & Clip Studio

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/arrangement_timeline.webp" alt="Arrangement workspace with multi-track timeline, WGPU TopView and Programmer" width="100%" />
      <br />
      <sub><b>Arrangement &amp; Multi-Track Timeline</b> — Non-destructive fade wedges, dashed/hatched hold tails, amber hydraulic precharge leads, Live ALC 2.0 dots, expandable macro envelopes, WGPU 2D TopView, and Programmer.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/timeline_atmosphere_score.webp" alt="Timeline Atmosphere Musical-Score Mode showing provenance cards, curves and TopView minimaps" width="100%" />
      <br />
      <sub><b>Timeline Atmosphere / Musical-Score Mode (<code>编程 | 氛围</code>, <code>% | DMX</code>)</b> — One-click morph into 128 px score cards with 6 source-family provenance badges, live value-time curves, embedded TopView fixture minimaps, and post-op pills.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/clip_studio_postprocess.webp" alt="Clip Studio 5-tab non-destructive post-processing inspector" width="100%" />
      <br />
      <sub><b>Clip Studio (<code>Ctrl+8</code>)</b> — 5-tab non-destructive post-processing pipeline: 15 directional fade patterns, 5 transition strategies, 6 easing curves, wing-block mirror/interleave, Live ALC 2.0, Move-in-Dry, and Pump Precharge.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/programmer_joystick_sync.webp" alt="Programmer with Astrolabe XY Joystick well, 16-bit readout and instant R recording" width="100%" />
      <br />
      <sub><b>Astrolabe XY Joystick &amp; Instant Live Recording</b> — 16-bit <code>coarse.fine</code> XY well bound to Effect amplitude (<code>Alt+J</code> learn), Sync Mode fan topologies, and zero-countdown <code>R</code> recording.</sub>
    </td>
  </tr>
</table>

### Dual-System Minimal Studio, Local AI & Liquid Glass Ergonomics

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/minimal_ai_studio.webp" alt="Dual-System Minimal Studio with live DX12 viewport, Unified AI Creation Studio, 15-slot Scene Vault and Minimal Timeline" width="100%" />
      <br />
      <sub><b>Minimal Mode &amp; Local AI Studio (<code>Ctrl+Shift+M</code>)</b> — 120 Hz FLIP switch into Unified AI Creation Studio (verified locally with Qwen4 35B-A3B), 15-Slot Scene Vault, and Pen-Draw Minimal Timeline.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/minimal_radial_wheel.webp" alt="8-Sector Liquid Glass Radial Wheel over Minimal Timeline" width="100%" />
      <br />
      <sub><b>8-Sector Liquid Glass Radial Wheel</b> — Spring-physics pie menu over timeline clips featuring radial-distance continuous speed dial (<code>0.25×–4.0×</code>), scroll-wheel wing groups, and 70 px push-through 8-direction sub-ring.</sub>
    </td>
  </tr>
</table>

### Virtual-World Stagecraft, Signal Workshop & Matrix Canvas

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/spatial_stage_oarsmen.webp" alt="Boat Oarsmen Spatial Choreography Stage with rose curve formation and anti-crossing rays" width="100%" />
      <br />
      <sub><b>Boat Oarsmen Spatial Stage</b> — 9 geometric/artistic formations (<code>rose_curve</code>, <code>butterfly</code>, <code>star</code>, <code>text_outline</code>), anti-crossing assignment rays, second-order spring physics, and staggered Motion Rails.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/dispatch_blend_pad.webp" alt="Interactive 4-Corner Scene Look Blend Pad with bilinear corner washes and live DMX projection" width="100%" />
      <br />
      <sub><b>4-Corner Scene Look Blend Pad &amp; Chaser</b> — Interactive 2D XY bilinear morphing across 4 live stage scenes with real-time DMX projection and one-click capture into a new scene card.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/route_animator.webp" alt="Fountain Railway Route Animator with branching track switches and multi-car chase trains" width="100%" />
      <br />
      <sub><b>Fountain Railway Route Animator</b> — Miniature railway network over stage fixtures: automatic branching switches, multi-car chase trains with coupling/uncoupling, and proximity coverage halos.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/modifier_signal_workshop.webp" alt="5-in-1 Visual Signal and Modifier Workshop with Bezier patch wires and 17-point transfer curve" width="100%" />
      <br />
      <sub><b>Signal &amp; Modifier Workshop</b> — 5-domain node-graph DSP pipeline (11 node kinds) with live 17-point transfer-curve oscilloscope compiling directly to Rust <code>ClipPostProgram</code>.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/audio_mod_draw.webp" alt="Freehand Audio Modulation Draw canvas on Warm-Ivory dotted parchment" width="100%" />
      <br />
      <sub><b>Freehand Audio Modulation Draw</b> — Hand-drawn nonlinear audio-to-DMX transfer curves driven by 6 MIR features alongside the 4-domain Audio Bridge and 6-instrument onset triggers.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/matrix_slideshow.webp" alt="Matrix Slideshow with 427 presets and 51 pixel modes over fountain grid" width="100%" />
      <br />
      <sub><b>Matrix Slideshow (427 Presets &amp; 51 Pixel Modes)</b> — Audio-reactive shaders plus live <b>Conway's Game of Life, Snake, and Tetris</b> running directly on fountain/LED matrices.</sub>
    </td>
  </tr>
</table>

### Production DMX Output, Patch & 512-Channel Provenance Monitor

<p align="center">
  <img src="docs/media/control_dmx_output.webp" alt="Control and Patch workspace with Art-Net 4, sACN, BEYOND SNTC, 32x16 512ch DMX Monitor, wave strip, histogram and patch grid" width="100%" />
  <br />
  <sub><b>Control, Patch &amp; 512-Channel Live Monitor</b> — Deterministic 40 Hz Art-Net 4 / sACN E1.31 / BEYOND SNTC output, 32×16 channel grid with 6-stop thermal heatmap and 15-layer provenance hover, dense 512ch wave strip, 16-bin histogram, 10 s sparkline, and 6-state Rust Safety Interlock.</sub>
</p>

---

## Build a fountain in Stage World

Choose a planet on startup, open the engineering workbench, or use a free save to work with your own geometry. Five original 3D environments keep the central area clear. Use the construction bar for devices, display surfaces and landscape brushes. Open the same timeline and show controls inside the native viewport. [Stage workflow and design notes](docs/engineering/STAGE_WORLD.md) are available in Chinese.

| Tidal sunset | Cloud islands | Aurora bay | Forest garden | Volcanic ring |
| --- | --- | --- | --- | --- |
| ![Tide](assets/worlds/tide.png) | ![Cloud](assets/worlds/cloud.png) | ![Aurora](assets/worlds/aurora.png) | ![Forest](assets/worlds/forest.png) | ![Ember](assets/worlds/ember.png) |

## From music to timeline cues

Open **音符卷帘** in the classic timeline to inspect notes alongside the original audio. Select a phrase, ask the local Qwen4 model about the arrangement or preview onset markers and commit them in one undoable edit. See the [workflow guide and model license notes](docs/engineering/CREATIVE_WORKFLOWS.md). Model weights are distributed separately.

## Why Wubaiji ULTRA — Four Core Pillars

Wubaiji ULTRA is grounded in deterministic real-world DMX512 engineering control, yet intentionally moves beyond rigid industrial parameter grids. Its design centers on four pillars:

### 1. Recording-First Choreography, Provenance Musical-Score Timeline & Clip Studio
Designed to drive real music fountains and live stages reliably while modernizing show authoring:
- **Live Recording as the Core Workflow (`RecordEngine`):** Instead of plotting hundreds of manual keyframes, press `R` with zero countdown while music plays and perform water jets, lighting cues, motor sweeps, and live effects directly onto multi-track timeline clips for instant layering and trimming.
- **Sync Mode & Astrolabe XY Joystick (`Alt+J` Learn):** Combine **Sync Mode** (multi-group synchronized response, water-height light tracking, wing/block fan topologies) with the **Astrolabe XY Joystick** (16-bit `coarse.fine` readout, `0.12×` Shift vernier) bound directly to Effect amplitude so physical hand motion breathes rhythm into live effects as you record.
- **Timeline Atmosphere / Musical-Score Mode (`编程 | 氛围`, `% | DMX`):** Toggle opaque raw DMX blocks into readable 128 px choreography score cards with **6 source-family provenance badges** (`Programmer`, `Recorded FX`, `Effect`, `Dispatch`, `Route`, `Command`), trajectory-first provenance surviving razor splits, live value-time curves, **embedded TopView fixture minimaps**, and color-coded post-op provenance pills.
- **Clip Studio Non-Destructive Post-Processing (`Ctrl+8`):** 5-tab inspector backed by deterministic Rust evaluation — timing, 5 run modes (`normal`, `reverse`, `pingpong`, `loop`, `once`), 3 hold modes (`none`, `last_frame`, `last_cycle`), **15 directional fade patterns**, **5 transition strategies**, **6 easing curves**, 1–64 wing groups with **mirror & interleave**, **Live ALC 2.0** water-apex luminaire tracking (blackout-safe `max_brightness=0`), **Move-in-Dry (`干移`)** lookahead nozzle pre-aiming while water is shut off, motor velocity/slew limits, and **Hydraulic Precharge Lead (`预充`)** (honoring explicit `0.0 ms`).

### 2. Game-Grade Art Direction, Interaction & Tactile Ergonomics
Traditional show-control consoles stop at dense dark parameter tables. Wubaiji ULTRA applies modern game-UI craft to ergonomics and visual clarity:
- **Warm-Ivory Archive Aesthetic:** Single-source light design tokens (`tokens.py` + `stylesheet.py`), chamfered dossier cards, clear typographic hierarchy, and comfortable long-session legibility.
- **120 Hz Spring Physics & Tactile Controls:** Second-order spring transitions (`SecondOrderDynamics`), the **8-sector liquid-glass radial wheel (`minimalTimelineWheel`)** with continuous radial-distance speed dial (`0.25×–4.0×` with magnetic detents) and 70 px push-through 8-direction sub-ring, direct in-lane Bezier curves, and optional **CC0 Kenney UI sound cues** (strictly muted by default).

### 3. Built-In All-in-One 3D Equipment Library & Stylized Virtual Worlds
Built to be far easier to pick up than heavy commercial pre-visualization suites such as Depence, while opening imaginative virtual-world choreography beyond bolted-down physical rigs:
- **All-in-One Default 3D Equipment Library (Far Lower Entry Barrier vs. Depence):** Every fixture in the built-in 3D library (`29` authored fixture profiles + `11` stage auxiliaries, dynamically extended by active project definitions) is a **pre-tuned, integrated all-in-one assembly**:
  - **Zero multi-part component stitching** — no assembling separate bases, pipes, motors, nozzles, and lamps manually;
  - **Zero manual water-state parameter tuning** — jet arcs, spread, and hydraulic response come pre-calibrated out of the box;
  - **Built-in mechanical light-nozzle coupling by default** — CNC and motorized nozzles automatically synchronize mounted luminaire tilt/swing angles to the nozzle's mechanical movement with zero manual binding required. Drop a device onto the water and start choreographing immediately.
- **3 Live-Switchable DX12 Stylized Render Modes + Quad Multi-View:** Switch instantaneously between **Mode 0 Fantasy Atmospheric Ocean & Lighting**, **Mode 2 Stylized NPR + Soft Kuwahara painterly look**, and **Mode 1 Graphic 2D Plan**, or work across **Quad Multi-View**.
- **Nozzle Screensaver Mode (`喷嘴屏保模式`):** Automatically parks revolute fountain nozzles along staggered smootherstep arcs and seats protective caps on airburst units during idle periods, inhibiting water output until activity resumes.
- **Early-Stage Weather & Atmosphere System:** Actively evolving — the native C++20 DX12 engine already renders solar cycles, night stars, moon, aurora, volumetric clouds, wind-blown rain/snow/mist, wetness/contact splashes, and aerial perspective, while exposed UI controls continue to expand.
- **Playful Virtual-World Stagecraft:**
  - **Boat Oarsmen Spatial Stage:** 9 formations (`rose_curve`, `butterfly`, `star`, `text_outline`, `svg_path`, etc.) with anti-crossing assignment rays, spring physics, and staggered Motion Rails.
  - **4-Corner Scene Look Blend Pad & Chaser Sequencer:** Interactive 2D XY bilinear morphing across 4 live stage scenes with one-click capture.
  - **Fountain Railway Route Animator:** Branching switch-node spline tracks with multi-car chase trains, coupling/uncoupling, and proximity halos.
  - **Signal & Modifier Workshop:** 5-domain visual node-graph DSP pipeline (11 node kinds) compiling directly to Rust `ClipPostProgram` with live 17-point transfer curves, paired with **TrackLinker (40 presets)** and **SelfMap (12 presets)** cross-channel reflexes.
  - **Audio Modulation Freehand Draw & Matrix Slideshow:** Freehand nonlinear audio-to-DMX curve drawing + **427 matrix presets** & **51 real-time pixel modes** (including **Conway's Game of Life, Snake, and Tetris** on live fountain/LED matrices), plus **36 built-in water-curtain bitmap glyphs (`glyph_a..z`, `0..9`)** inside the bounded zero-`eval()` AST expression VM (`effect_program/v3`, alongside 1,060 effect presets).

### 4. One App, "Dual-System" Switching & Native Local AI Studio
Two genuinely distinct workflows live inside one binary, connected by an offline-capable local AI studio:
- **120 Hz Interruptible FLIP Switching (`Classic Mode ⇄ Minimal Mode`):** Switch smoothly with zero DX12 black frames between **Classic Mode** (5 engineering workspaces & 20 horizontally isolated panels) and **Minimal Mode** (Unified AI Creation Studio + 15-Slot Scene Vault + Pen-Draw Minimal Timeline + 8-sector radial wheel).
- **Local LLM Choreography & Built-In MCP:** Minimal Mode and the constrained-grammar effect generator (`effect_program/v3` & `ClipPostProgram`) are designed natively for local models — locally verified end-to-end with **Qwen4 35B-A3B** (MoE via `llama.cpp` Vulkan) and complemented by **55 in-process FastMCP tools** (no model weights bundled; also works with any OpenAI-compatible local or cloud endpoint).

---

## Core Engineering & Multi-Media Capabilities

- **Deterministic Real-Time Rust Core (`_wubaiji_core`):** Six-crate workspace running outside the Python GIL for 15-layer DMX mixing (`BASE` / `SHAPE` / `CLIP`), a **6-state hardware safety interlock** (`Disarmed → Armed → Warning → SoftLimit → HardStop → Blackout`), Grand Master scaling, Win32 high-resolution **40 Hz** pacing (`0.47 µs` jitter), Art-Net 4 / sACN E1.31 / BEYOND SNTC (UDP 8405) wire codecs, **`<0.05 ms` O(V+E) hydraulic pipe manifold solver**, **pure-Rust 16-bit XY sync-reference**, structural-sharing undo (`PersistentUndoStore`), Zstd/Zlib frame blobs, and a bounded AST expression VM.
- **Native DirectX 12 Multi-Media 3D Stage (`wubaiji_engine3d`):** Driven through a 22-function C ABI v3 ([`native/include/wubaiji_abi.h`](native/include/wubaiji_abi.h)), FlatBuffers `"WB3D"` frames ([`native/schemas/engine3d.fbs`](native/schemas/engine3d.fbs)), and NNG named-pipe IPC (`wubaiji_ipc`), keeping standalone size around `~516 MB` with compressed LOD meshes (`meshoptimizer`) and built-in **AMD FSR 3.1 (MIT)** + optional **Intel XeSS 3** for smooth frame rates even on mid-range GPUs and modern high-memory integrated graphics:
  - **Fountains & DMX Lighting:** Real-time water-jet physics, nozzles, pumps, valves, and RGBW lighting matrices synchronized to 40 Hz DMX output.
  - **3D Volumetric Lasers:** Real-time volumetric beam rendering synchronized over **BEYOND SNTC (UDP 8405)**.
  - **Fireworks / Pyrotechnics (`.qfpyro.json`):** First-party open JSON choreography format (`QFPYRO v1.0`, 39+ shell types) rendered directly in 3D.
  - **Video Projection Mapping:** DirectX 12 projector shaders for architectural surfaces, transparent LED ice screens, and arc water screens.
  - **Drone Swarm Visualization (`.ddsf`):** Real-time 3D drone swarm trajectories via unencrypted `.ddsf` JSON files.
  - **Custom 3D Model Import (`FBX` / `glTF` / `GLB`):** Native `ufbx` and `cgltf` ingestion with `meshoptimizer` LODs and Dear ImGui / ImGuizmo viewport placement.
  - **Camera Timeline & Multi-Camera Director Switching:** Keyframeable cinematic camera tracks synced to music plus live multi-angle switching.
  - **Native HDR10 PQ Offline Video Export:** Deterministic 720p–4K, 24–120fps offline DX12 rendering (`RGB10A2_PQ` HDR10 / `RGBA16F` / `RGBA8`) via LGPL `PyAV`.
- **Production Control, 512ch Provenance Monitor & Open Format Interop:** 32×16 512-channel DMX Monitor (Warm-Ivory tiles vs 6-stop thermal heatmap, Virtual Pre-GM vs Physical Post-GM, 15-layer provenance hover, 512ch wave strip, 16-bin histogram, 10 s sparkline), TopView 2D CAD arrangement with 1-click `2D→3D` calibration, headless codecs for `.dmxt`, open **MVR 1.6**, **GDTF 1.2**, **OpenTimelineIO**, `.qfpyro.json`, unencrypted `.ddsf` / `.depence` / `.dfix` XML, and CSV patch tables, plus Pluggy extension hooks and 55 FastMCP tools.

---

## Demo Projects (`examples/`)

Five curated, legally sanitized `.dmxt` v3 (`DMXT3` + Zstandard) showfiles are bundled under the **MIT License** so you can explore Wubaiji ULTRA's 3D stage, timeline choreography, TopView CAD layouts, Signal & Modifier Workshop, and deterministic DMX baking immediately (see [`examples/README.md`](examples/README.md) for headless Python scripts and walkthroughs):

> [!NOTE]
> Third-party copyrighted music tracks, personal machine paths, and external third-party asset references are intentionally omitted under MIT. Open any `.dmxt` file in Wubaiji ULTRA (`Ctrl+O`) and optionally attach your own local audio file (`.mp3` / `.wav` / `.flac` / `.ogg`) to play along with music.

| Demo Show (`examples/*.dmxt`) | Size | Fixtures (Types / Groups) | Tracks / Clips | Active Universes | Duration | Highlights |
| :--- | ---: | :--- | ---: | ---: | ---: | :--- |
| [`waterscreen_arc_cinema.dmxt`](examples/waterscreen_arc_cinema.dmxt) | 5.3 KB | 64 (1 / 0) | 1 / 1 | 1 | 10.0 s | 64 calibrated 11.5 m arc water-film nozzles + 4K 3D video projector rig + night optics. |
| [`narcissus_moored_in_dreams.dmxt`](examples/narcissus_moored_in_dreams.dmxt) | 370.1 KB | 718 (7 / 58) | 24 / 35 | 9 (10 patched) | 120.5 s | Full 40 Hz lossless multi-zone fountain show: 2-Axis 15 m jets, nozzle fans, Vario, airburst, winch LEDs, fog, 9 CAD pages, 15 splines, Route Animator & Track Linker. |
| [`signal_workshop_pump_branch.dmxt`](examples/signal_workshop_pump_branch.dmxt) | 424.7 KB | 718 (7 / 48) | 13 / 42 | 7 (10 patched) | 194.5 s | Complete 8-node, 7-wire branching Signal & Modifier Workshop graph bound to live clip `REC a96f`. |
| [`to_the_moon_fountain.dmxt`](examples/to_the_moon_fountain.dmxt) | 477.5 KB | 1,356 (3 / 30) | 25 / 81 | 25 | 178.7 s | 25-universe multi-zone CNC, LED & airburst show with 3 TopView CAD zones, 2 Route Order sheets, and Track Linker rules. |
| [`snezhnaya_grand_fountain.dmxt`](examples/snezhnaya_grand_fountain.dmxt) | 463.7 KB | 4,889 (10 / 78) | 30 / 63 | 21 (35 patched) | 188.1 s | Flagship 4,889-fixture grand fountain: 40 m shooting jets, 18 m water flames, 15 m 2-axis jets, 2,000-nozzle water curtain, 1,500 RGB LEDs, 13 CAD pages & 16 splines. |

---

## Measured Benchmarks (Windows 11 x64)

Local measurements on multi-universe production shows (40 Hz playback = `25.0 ms` frame budget):

| Workload | Test Scenario | Measured Result |
| :--- | :--- | :--- |
| Real-time timeline eval + 15-layer mix + interlock | 25–35 universes, real full-length shows | `0.26–0.59 ms / frame` |
| Full-show 40 Hz timeline baking (Rust batch) | 178–188 s, 25–35 universes (178k–263k universe-frames) | `1.09–2.14 s` |
| Undo / Redo snapshot restore | 102,135-frame project (`PersistentUndoStore`) | `0.21–0.65 ms` |
| 64-universe 40 Hz DMX output pacing | Rust Win32 WaitableTimer (`OutputPacer`) | `0.47 µs` mean jitter (0 overruns) |
| Hardware safety interlock pass | 512-channel 6-state rule evaluation | `0.747 µs / 512B` |
| Hydraulic manifold pipe solver | Multi-hop O(V+E) pipe head-loss & check-valve pass | `< 0.05 ms` |
| Standalone bundle size (`--onedir --plain`) | Windows x64 (without XeSS3 / with optional XeSS3) | `516 MB` / `613 MB` |

Compared with heavy commercial pre-visualization suites like Depence, the native C++20 DX12 renderer + `meshoptimizer` LOD pipeline + AMD FSR 3.1 (MIT) / optional Intel XeSS 3 upscaling keeps the standalone footprint around `516 MB`, reducing VRAM pressure and sustaining smooth real-time frame rates on mid-range GPUs and modern high-memory integrated graphics.

---

## Architecture

The Python codebase enforces a strict acyclic 5-layer Clean Architecture via `import-linter` (zero Qt imports outside `ui/`, and horizontal isolation across all 20 workspace panels):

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
├── CMakeLists.txt & CMakePresets.json       # MSVC C++20 DX12 preset (windows-x64-relwithdebinfo)
├── crates/                                  # 6-crate Rust workspace (_wubaiji_core)
│   ├── Cargo.toml & deny.toml               # Workspace config & dependency license policy
│   ├── wubaiji_dmx/                         # 15-layer DMX mixer, safety interlock, XY ref, 40 Hz pacer & wire codecs
│   ├── wubaiji_timeline/                    # Deterministic timeline evaluator, batch bake, post-filters & curves
│   ├── wubaiji_expr/                        # Signal chain & bounded AST expression VM (with 36 bitmap glyphs)
│   ├── wubaiji_io/                          # Zstd/Zlib frame blobs, PersistentUndoStore, unencrypted XML, WASAPI
│   ├── wubaiji_dx12_ffi/                    # Safe Rust <-> C ABI v3 bridge
│   └── wubaiji_core/                        # PyO3 0.29 bindings & .pyi type stubs
├── native/                                  # C++20 DirectX 12 engine & IPC
│   ├── include/wubaiji_abi.h                # 22-function C ABI v3 contract
│   ├── schemas/engine3d.fbs                 # "WB3D" FlatBuffers wire schema
│   ├── wubaiji_ipc/                         # NNG named-pipe IPC library & tests
│   └── wubaiji_engine3d/                    # DX12 renderer, nozzle screensaver, ImGui controls & CTest suite
├── src/wubaiji/                             # Layered Python application
│   ├── app.py                               # CompositionRoot bootstrap & CLI mode dispatch
│   ├── domain/                              # L0 immutable msgspec.Struct models & enums (zero Qt / IO)
│   ├── ports/                               # L1 Protocol interfaces, Pluggy HookSpecs & test fakes
│   ├── application/                         # L2 session, command bus, playback, mixer, recording & AI services
│   ├── infrastructure/                      # L3 native adapters, DMX transport, codecs, PyAV & FastMCP
│   ├── plugins/                             # L3.5 effect presets, matrix, spatial/route engines & tracks
│   └── ui/                                  # L4 theme tokens, widgets, QtAds shell & 20 isolated panels
├── examples/                                # 5 curated MIT open-source .dmxt v3 demo showfiles + guide
├── assets/                                  # Fonts, CC0 UI sound effects & offline user manual
├── resources/                               # 3D asset manifests, Takram atmosphere LUTs, FSR 3.1 & Tabler icons
├── golden_baselines/                        # Deterministic regression baselines (DMX / wire contracts / UI manifest)
├── packaging/                               # PyInstaller --onedir --plain release spec
├── tests/                                   # unit / contract / integration / e2e suites & ScenarioHarness
├── tools/                                   # Diagnostics (diag_doctor), panel sandbox, scaffolder, gates & release tools
├── docs/                                    # Architecture, Rust core spec, engineering docs & showcase media/
├── .github/                                 # Windows CI workflows, CODEOWNERS & Issue/PR templates
└── .agents/                                 # Automated coding-agent guidelines (paired with AGENTS.md)
```

---

## Build & Run from Source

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

Minimal Mode and the constrained-grammar effect generator (`effect_program/v3` & `ClipPostProgram`) are verified locally with **Qwen4 35B-A3B** (MoE, GGUF via `llama.cpp` Vulkan), smoothly supporting the full Minimal Mode choreography workflow offline. No model weights are bundled in this repository; point the studio at a local `llama-server` (`WUBAIJI_AI_EFFECT_HOME`) or any OpenAI-compatible local/cloud endpoint.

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
.venv\Scripts\python.exe -m tools.quality.check_commercial_gates --static --rust --gui --release
.venv\Scripts\pytest.exe -q

# Build standalone Windows bundle (--onedir --plain) + CycloneDX SBOM
.venv\Scripts\python.exe -m tools.release.build_release
```

---

## Acknowledgements

Wubaiji ULTRA builds on many open-source libraries, graphics research projects, and community design resources. Full per-component license texts and attributions are maintained in [`LICENSES.md`](LICENSES.md) and [`resources/icons/art_assets/LICENSES.md`](resources/icons/art_assets/LICENSES.md).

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

## License & Legal Interoperability

- First-party source code and the curated `examples/*.dmxt` demo showfiles are licensed under the [**MIT License**](LICENSE).
- Dynamically linked LGPL components (`PySide6` LGPL-3.0; `PySide6-QtAds`, `PyAV`/FFmpeg, `libsndfile`, `soxr` LGPL-2.1) are shipped as unmodified user-replaceable shared libraries in `--onedir --plain` distributions; see [`LGPL-CORRESPONDING-SOURCE-OFFER.md`](LGPL-CORRESPONDING-SOURCE-OFFER.md).
- See [`LICENSES.md`](LICENSES.md), [`CHANGELOG.md`](CHANGELOG.md), and [`SECURITY.md`](SECURITY.md) for complete component licensing, release notes, and physical DMX safety boundaries.

### Third-Party Format Interoperability & Trademark Notice

- **Independent Project:** Wubaiji ULTRA is an independent open-source project and is **not** affiliated with, endorsed by, or sponsored by Syncronorm GmbH, Pangolin Laser Systems, DroneForge, or any third-party vendor. `Depence` is a trademark of Syncronorm GmbH; all third-party product names and extensions (`.depence`, `.dfix`, `.ddsf`, `BEYOND` / `SNTC`) belong to their respective owners and are referenced strictly for interoperability.
- **Clean-Room Unencrypted XML Interoperability Only:** Built-in `.depence` (import-only) and `.dfix` support is strictly limited to clean-room parsing of **unencrypted** XML / ZIP interchange files. Encrypted third-party containers are cleanly refused with actionable guidance to export open-standard **MVR 1.6 (`.mvr`)**, **GDTF 1.2 (`.gdtf`)**, or unencrypted plain XML instead.
- **Zero Circumvention & Zero Proprietary Asset Extraction:** This repository contains **zero** decryption keys or encryption circumvention code, **zero** third-party binary 3D mesh/texture extraction (proprietary binary containers are ignored with guidance to import open **FBX**, **glTF/GLB**, or **MVR 1.6** assets), **zero** third-party commercial showfiles, and **zero** copied vendor specifications or icons.
- **User Responsibility:** Users are responsible for holding valid rights and licenses for any third-party showfiles, music tracks, or media assets they import.
