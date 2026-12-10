# Wubaiji ULTRA Demo Shows (`examples/`)

Curated, legally sanitized `.dmxt` v3 (`DMXT3` + Zstandard) fountain and lighting showfiles open-sourced under the **MIT License** so anyone can immediately explore Wubaiji ULTRA's 3D stage, timeline choreography, TopView CAD layouts, Signal & Modifier Workshop, and deterministic DMX baking.

> **Copyright & Audio Compliance / 版权与音频说明**
> - **Original Choreography (MIT):** All fixture layouts, 2D TopView CAD pages, splines, signal graphs, and DMX fountain/lighting choreography in this directory are original author-created demo projects licensed under the repository's [MIT License](../LICENSE).
> - **No Third-Party Audio or External Assets:** Copyrighted music tracks, local machine paths, and external third-party 3D model references have been intentionally stripped. To play a show with music, open the `.dmxt` file in Wubaiji ULTRA and attach any local audio file (`.mp3` / `.wav` / `.flac` / `.ogg`) to the active program.

---

## Demo Show Index / 演示工程索引

| Demo File (`examples/*.dmxt`) | Size | Fixtures (Types / Groups) | Tracks / Clips | Active Universes | Duration | Frame Sampling | Featured Capabilities / 核心演示特性 |
|---|---:|---|---:|---:|---:|---:|---|
| [`waterscreen_arc_cinema.dmxt`](waterscreen_arc_cinema.dmxt) | 5.3 KB | 64 (1 / 0) | 1 / 1 | 1 | 10.0 s | 40 Hz lossless | **Arc Water-Screen & 3D Video Optics:** 64 calibrated 11.5 m water-film nozzles (`HJC 水膜`) + 4K 3D video projector rig + night optical environment. / 64 组弧形水膜喷头 + 4K 3D 投影机光学配置。 |
| [`narcissus_moored_in_dreams.dmxt`](narcissus_moored_in_dreams.dmxt) | 370.1 KB | 718 (7 / 58) | 24 / 35 | 9 (10 patched) | 120.5 s | 40 Hz lossless | **Full Multi-Zone Fountain Choreography (`泊船入梦`):** 2-Axis 15 m jets, 7 m nozzle fans, 8 m Vario, air-burst, winch LEDs, fog, 9 TopView CAD pages, 15 splines, Route Animator & Track Linker. / 718 设备全 40 Hz 无损多区喷泉编曲、路径动画与关联器。 |
| [`signal_workshop_pump_branch.dmxt`](signal_workshop_pump_branch.dmxt) | 424.7 KB | 718 (7 / 48) | 13 / 42 | 7 (10 patched) | 194.5 s | 20 Hz (40 Hz on bound clip) | **Signal & Modifier Workshop Graph (`水泵主线与观察支路`):** Complete 8-node, 7-wire branching signal graph (`Signal Input → Gain/Offset → Nonlinear Curve → Limit → Signal Output` + parallel `Invert → Quantize → Motor Force` branch) bound to live clip `REC a96f`. / 8 节点 7 连线复杂信号建图（主链 + 观察支路）绑定真实时间线片段。 |
| [`to_the_moon_fountain.dmxt`](to_the_moon_fountain.dmxt) | 477.5 KB | 1,356 (3 / 30) | 25 / 81 | 25 | 178.7 s | 6.67 Hz interpolated | **25-Universe Multi-Zone CNC & LED Show:** 1,356 3D-positioned fixtures (`HJC 二维`, `LED灯组`, `调压气爆`), 3 TopView CAD zones, 2 Route Order sheets & Track Linker rules. / 25 宇宙多区二维数控、灯组与气爆大型编排，含跑序表与关联规则。 |
| [`snezhnaya_grand_fountain.dmxt`](snezhnaya_grand_fountain.dmxt) | 463.7 KB | 4,889 (10 / 78) | 30 / 63 | 21 (35 patched) | 188.1 s | 8.0 Hz interpolated | **Flagship 4,889-Fixture Grand Fountain (`至冬 7.0`):** 40 m shooting jets, 18 m water flames, 15 m 2-axis jets, 2,000-nozzle water curtain, 1,500 RGB underwater LEDs, 13 TopView CAD pages & 16 splines. / 4,889 设备旗舰级大型喷泉秀，覆盖 10 类水型与 13 页二维 CAD 视图。 |

---

## How to Open & Play / 打开与播放方式

### 1. In Wubaiji ULTRA Desktop UI / 桌面端打开

1. Launch Wubaiji ULTRA (`uv run python main.py`).
2. Choose **File → Open Project (`Ctrl+O`)** and select any `.dmxt` file in `examples/`.
3. Press **Space** in the **Arrangement & Timeline** or **3D Construction** workspace to preview live DMX water & lighting choreography in real time.
4. For `signal_workshop_pump_branch.dmxt`, open the **Signal & Modifier Workshop** panel to inspect the 8-node branching graph bound to clip `REC a96f`.
5. *(Optional)* Attach any local audio track in the Timeline header to synchronize playback with music.

### 2. Headless Python Verification & Offline Bake / 无头加载与离线烘焙

```python
from pathlib import Path
from wubaiji.application.playback_service import BakeService, PlaybackService
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.ports.services import BakeRequest

raw = Path("examples/narcissus_moored_in_dreams.dmxt").read_bytes()
doc = DmxtCodec().decode(raw).document

playback = PlaybackService()
playback.load_project(doc)
duration_s = playback.compute_duration(doc)
mid_frames = playback.evaluate_at(duration_s * 0.5)
print(f"{doc.metadata.name}: {len(doc.fixtures)} fixtures, {duration_s:.1f}s, {len(mid_frames)} active universes")

bake = BakeService().bake(doc, BakeRequest(start_s=0.0, end_s=min(duration_s, 10.0), sample_rate_hz=40.0))
print(f"Baked {bake.frame_count} frames across {len(bake.universes)} universes, sha256={bake.sha256_hex[:12]}")
```
