# 雾白纪 ULTRA (Wubaiji ULTRA)

[![Windows CI Gates](https://github.com/georgeteam708-design/wubaiji-ultra-v3/actions/workflows/ci.yml/badge.svg)](https://github.com/georgeteam708-design/wubaiji-ultra-v3/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Platform: Windows x64](https://img.shields.io/badge/Platform-Windows%20x64-0078D6.svg)](#本地构建与运行)
[![Stack: Python 3.13 | Rust | C++20 DX12](https://img.shields.io/badge/Stack-Python%203.13%20%7C%20Rust%20%7C%20C%2B%2B20%20DX12-orange.svg)](#系统架构)

[English](README.md) | **简体中文**

面向 Windows 的音乐喷泉、DMX512 演艺播控与 DirectX 12 三维虚拟舞台工作站——**既是具备真实演艺硬件输出能力的工程控制系统，也是注重直觉交互、幻想视觉与即时演奏乐趣的虚拟舞台创作沙盒**。

技术栈：**Python 3.13** · **PySide6 (LGPL-3.0)** · **PySide6-QtAds (LGPL-2.1)** · **Rust (PyO3)** · **C++20 / DirectX 12**

> [!NOTE]
> 本开源仓库默认基于 **DirectX 12 + AMD FidelityFX FSR 3.1 (MIT)** 完整编译与运行，不包含第三方闭源二进制文件（如 Intel XeSS 3 SDK）。如需在本地构建中启用可选的 Intel XeSS 3 超分、帧生成与低延迟支持，请参阅 [`resources/engine3d/XESS3_LOCAL_SDK.md`](resources/engine3d/XESS3_LOCAL_SDK.md)。

---

## 实机画面与核心亮点

https://github.com/user-attachments/assets/89b1f958-2bae-4fa4-9296-8bdb097635e9

*35 秒 Windows 11 硬件 DX12 实机录屏：Mode 0 幻想水景 → Mode 2 风格化 NPR + 绘本笔触 → Mode 1 2D 平面 → 120Hz FLIP 双系统切入极简 AI 创作台与 8 扇区液态玻璃轮盘 → 时间线氛围乐谱模式 → Boat Oarsmen 舞台与 4 角场景混合板。*

<p align="center">
  <img src="docs/media/classic_3d_fantasy.webp" alt="雾白纪 ULTRA 经典 3D 建造工作区 — DirectX 12 Mode 0 幻想大气夜景" width="100%" />
  <br />
  <sub><b>3D 建造工作区（DirectX 12 Mode 0 · 幻想大气）</b>——4,987 个场景对象的实时二维数控水柱与灯光、同步三维属性面板，以及开箱即用的一体化 50 项三维组件库。</sub>
</p>

### 风格化 DX12 三维世界、天气演进与多视角协同

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/stylized_npr_kuwahara.webp" alt="DirectX 12 Mode 2 风格化 NPR 与绘本笔触 Soft Kuwahara 渲染" width="100%" />
      <br />
      <sub><b>Mode 2 — 风格化 NPR + 绘本笔触（Soft Kuwahara）</b>——在真实 DMX 水力仿真上实时切换卡通着色与油画/绘本笔触后处理。</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/stylized_2d_plan.webp" alt="DirectX 12 Mode 1 2D 平面构成渲染" width="100%" />
      <br />
      <sub><b>Mode 1 — 平面构成 2D 视图</b>——高对比度描边与插画化构图，便于快速检视喷泉群阵型与空间层次。</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/scene3d_weather_screensaver.webp" alt="初级演进阶段的天气与大气系统：星空、极光、风吹雨雪轨迹与水柱" width="100%" />
      <br />
      <sub><b>天气与大气系统（初级演进阶段）</b>——原生 DX12 已实现昼夜太阳周期、星空、月亮、极光、体积云与风吹雨雪轨迹，配套 UI 面板仍在持续扩展中。</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/quad_multiview.webp" alt="四分屏协同工作区：DX12 3D 视口、三维属性、多轨时间线与三维组件库" width="100%" />
      <br />
      <sub><b>四分屏工作区</b>——同屏联动 DX12 三维视口、同步属性检视、多轨时间线与一体化三维组件库。</sub>
    </td>
  </tr>
</table>

### 实时录制编曲、乐谱级氛围时间线与 Clip 后处理工坊

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/arrangement_timeline.webp" alt="编曲与时间线工作区：多轨时间线、WGPU 二维 TopView 与编程器" width="100%" />
      <br />
      <sub><b>编曲与多轨时间线</b>——无损方向淡入淡出楔形、虚线保持尾段、琥珀色水泵预充提前量、Live ALC 2.0 标记、可展开宏包络子轨、WGPU TopView 与编程器。</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/timeline_atmosphere_score.webp" alt="时间线氛围乐谱模式：来源溯源徽章、数值时间曲线与内嵌 TopView 设备缩略图" width="100%" />
      <br />
      <sub><b>时间线氛围 / 乐谱模式（<code>编程 | 氛围</code>，<code>% | DMX</code>）</b>——一键切换 128 px 溯源乐谱卡片，呈现 6 类来源徽章、实时数值时间曲线、内嵌 TopView 设备缩略图与彩色后处理药丸。</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/clip_studio_postprocess.webp" alt="Clip 处理 5 标签无损后处理面板" width="100%" />
      <br />
      <sub><b>Clip 处理工坊（<code>Ctrl+8</code>）</b>——5 标签无损管线：15 种方向淡入淡出、5 种过渡策略、6 种缓动曲线、翼块镜像/交错、Live ALC 2.0 灯跟踪、干移预对准与水泵预充。</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/programmer_joystick_sync.webp" alt="编程器星盘摇杆井、16 位精度读数与即时 R 录制" width="100%" />
      <br />
      <sub><b>星盘 XY 摇杆井与零倒计时即时录制</b>——16 位 <code>coarse.fine</code> 坐标读数绑定 Effect 幅度（<code>Alt+J</code> 学键）、同步模式翼/块扇形拓扑与按下 <code>R</code> 即刻录轨。</sub>
    </td>
  </tr>
</table>

### 双系统极简工作台、本地 AI 协同与液态玻璃交互

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/minimal_ai_studio.webp" alt="极简模式与本地 AI 统一效果创作台、15 槽位效果存储台与极简时间线" width="100%" />
      <br />
      <sub><b>极简模式与本地 AI 创作台（<code>Ctrl+Shift+M</code>）</b>——120 Hz FLIP 切换至「统一效果创作台（本地实测 Qwen4 35B-A3B）+ 15 槽位效果存储台 + 画笔极简时间线」。</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/minimal_radial_wheel.webp" alt="8 扇区液态玻璃径向轮盘菜单悬停于极简时间线片段上方" width="100%" />
      <br />
      <sub><b>8 扇区液态玻璃径向轮盘</b>——弹簧物理驱动的径向菜单：按径向距离无级调速（<code>0.25×–4.0×</code> 磁吸刻度）、滚轮切换翼组数量、外推 70 px 展开 8 方向二级环。</sub>
    </td>
  </tr>
</table>

### 虚拟世界创意编排、信号修改器工坊与像素矩阵

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/spatial_stage_oarsmen.webp" alt="平面编排舞台 Boat Oarsmen 玫瑰曲线阵型与防交叉分配射线" width="100%" />
      <br />
      <sub><b>平面编排舞台（Boat Oarsmen）</b>——9 类几何/艺术阵型（<code>rose_curve</code>、<code>butterfly</code>、<code>star</code>、<code>text_outline</code>）、防交叉目标分配射线、二阶弹簧动力学与错峰运动轨。</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/dispatch_blend_pad.webp" alt="4 角场景混合板与实时双线性通道融合" width="100%" />
      <br />
      <sub><b>4 角场景混合板与序列追逐器</b>——2D XY 交互式双线性融合 4 组现场舞台场景，实时输出 DMX 预览并支持一键固化为新场景卡。</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/route_animator.webp" alt="跑动编排微型铁路轨道、分支道岔与多节编组追逐列车" width="100%" />
      <br />
      <sub><b>跑动编排（喷泉微型铁路动画器）</b>——基于舞台设备自动构图、多分支道岔样条轨道、多节编组追逐列车（支持连挂/解挂）与设备邻近光环可视化。</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/modifier_signal_workshop.webp" alt="信号修改器工坊节点连线图与 17 点传递曲线示波器" width="100%" />
      <br />
      <sub><b>信号修改器工坊</b>——5 大信号域 11 类 DSP 节点连线与实时 17 点传递曲线示波，一键编译为 Rust <code>ClipPostProgram</code> 挂载至时间线片段。</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/audio_mod_draw.webp" alt="音频调制手绘曲线画布" width="100%" />
      <br />
      <sub><b>音频调制手绘曲线（Draw）</b>——在暖象牙点阵画布上手绘非线性音频→DMX 映射曲线，联动 6 项 MIR 音频特征与 6 乐器瞬态触发器。</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/matrix_slideshow.webp" alt="矩阵幻灯片 427 个预设与 51 种实时像素模式" width="100%" />
      <br />
      <sub><b>矩阵幻灯片（427 预设 &amp; 51 像素模式）</b>——覆盖音频响应着色器，并支持在真实喷泉/灯阵上实时运行<b>康威生命游戏、贪吃蛇与俄罗斯方块</b>。</sub>
    </td>
  </tr>
</table>

### 真实演艺输出、配接与 512 通道溯源监视

<p align="center">
  <img src="docs/media/control_dmx_output.webp" alt="控制接入与输出工作区：Art-Net 4、sACN、BEYOND SNTC、512 通道实时监视器与配接网格" width="100%" />
  <br />
  <sub><b>控制接入、配接与 512 通道实时监视</b>——40 Hz Art-Net 4 / sACN E1.31 / BEYOND SNTC 确定性输出、32×16 通道网格（支持 6 段热力图与 15 层来源悬停溯源）、512 通道波形带、16 柱直方图、10 秒滚动折线与 6 态 Rust 安全互锁。</sub>
</p>

---

## 舞台世界与工程工作台

普通启动时先选星球。潮汐原、浮云海、极光湾、森屿庭和熔星环都在中央留出了喷泉建造水域。「自由存档」允许从空场或自己的模型开始。进入舞台世界后，底部建造栏可在舞台组件、设备库和地形画笔之间切换，左侧可打开同一工程的时间线、效果和控制工具。

[建造、留白、切换天气与返回工作台](docs/engineering/STAGE_WORLD.md)

| 潮汐原 | 浮云海 | 极光湾 | 森屿庭 | 熔星环 |
| --- | --- | --- | --- | --- |
| ![潮汐原](assets/worlds/tide.png) | ![浮云海](assets/worlds/cloud.png) | ![极光湾](assets/worlds/aurora.png) | ![森屿庭](assets/worlds/forest.png) | ![熔星环](assets/worlds/ember.png) |

## 从原声到时间线

展开经典时间线左上角的「音符卷帘」，对照原声框选乐句。可以请本机 Qwen4 解读选区，也可以预览起音位置，再一次写入可撤销的标记。[体验步骤、环境要求与模型许可](docs/engineering/CREATIVE_WORKFLOWS.md)

## 四大核心优势与设计特色

雾白纪 ULTRA 扎根于真实 DMX512 演艺工程控制，同时主动跳出传统工业软件的枯燥参数表格。其整体设计围绕四大支柱展开：

### 1. 面向真实项目控制：实时录制编曲、乐谱级氛围时间线与 Clip 工坊
为真实音乐喷泉与大型舞台演出提供确定性播控，同时革新繁琐的手工逐帧编曲方式：
- **以实时录制为核心的编曲工作流（`RecordEngine`）**：伴随音乐播放按下 `R`（零倒计时即刻进入录制），现场演奏水柱、灯光、电机摇摆与动态效果，直接沉淀为可分层叠录、裁切精修的多轨时间线片段。
- **同步模式与星盘 XY 摇杆绑定 Effect 幅度（`Alt+J` 学键）**：将**同步模式**（多设备组联动、灯随水动、翼/块对称拓扑）与**星盘摇杆井**（16 位 `coarse.fine` 精度、`Shift` `0.12×` 精调）绑定至效果幅度，推拉摇杆即可把演奏呼吸感实时录进轨道。
- **时间线氛围 / 乐谱模式（`编程 | 氛围`，`% | DMX`）**：一键将晦涩的原始 DMX 色块切换为 128 px 溯源视觉乐谱卡片——标注 **6 类来源家族徽章**（`编程器` / `录制 FX` / `效果` / `调度台` / `路径` / `命令`），切分片段后依然保留轨迹来源，同时展示数值时间曲线、**内嵌 TopView 设备缩略图**与多达 9 类彩色后处理药丸。
- **Clip 处理无损后处理管线（`Ctrl+8`）**：5 标签检视器 + Rust 确定性实时求值——时序、5 种运行模式（`normal` / `reverse` / `pingpong` / `loop` / `once`）、3 种保持模式（`none` / `last_frame` / `last_cycle`）、**15 种方向淡入淡出**、**5 种过渡策略**、**6 种缓动曲线**、1–64 翼块分组（含**镜像翼块**与**交错分组**）、**Live ALC 2.0** 水峰灯跟踪（严格遵守 `max_brightness=0` 全黑安全不变式）、停水提前预对准的**干移（Move-in-Dry）**、电机速度/角速度限制，以及严格保留显式 `0.0 ms` 的**水泵预充（Hydraulic Precharge）**。

### 2. 游戏级美术规范、交互动效与触觉人体工学
传统工程控制台大多止步于黑灰密集表单。雾白纪 ULTRA 在视觉规范与交互手感上坚持现代游戏级标准：
- **统一暖象牙档案美学**：单一设计 Token（`tokens.py` + `stylesheet.py`）、切角档案卡片与克制的高可读浅色工作台，长时间编排不易视觉疲劳。
- **120 Hz 二阶弹簧物理与液态玻璃轮盘**：基于 `SecondOrderDynamics` 的流畅物理过渡、**8 扇区液态玻璃径向轮盘（`minimalTimelineWheel`）**（含 `0.25×–4.0×` 径向磁吸无级调速与外推 70 px 展开的 8 方向二级环）、轨内直接贝塞尔包络操控，以及默认静音、可按需开启的 **CC0 Kenney 交互音效**。

### 3. 开箱即用的一体化 3D 设备库与风格化虚拟舞台（大幅降低 Depence 式上手门槛）
相比 Depence 等重型商业预演套件，雾白纪 ULTRA 从设备建库到创意玩法都为极速上手与高自由度虚拟创作重新设计：
- **内置一体化默认 3D 设备库（零拼接、零调水、机械灯随喷嘴摆动）**：内置 3D 组件库（`29` 个自研设备档案 + `11` 类舞台配套组件，并自动并入当前工程自定义设备）中的每一台设备均为**预调校的一体化完整组件**：
  - **无需多部件拼接**：不必手动组装底座、立管、电机、喷嘴与灯头；
  - **无需手动调水态参数**：水柱形态、压差曲线与雾化特征出厂即已完成物理校准；
  - **数控/摇摆喷嘴默认自带灯光随喷嘴机械联动**：灯具随喷嘴俯仰/摇摆角度同步偏转属于设备原生机械行为，无需额外手动绑定。拖放到水面即可直接进入编曲。
- **3 种实时可切换的 DX12 风格化渲染模式 + 四分屏**：在 **Mode 0 幻想大气写实**、**Mode 2 风格化 NPR + 绘本笔触（Soft Kuwahara）** 与 **Mode 1 平面构成 2D 视图** 之间一键切换，也可在**四分屏**中协同编排。
- **喷嘴屏保模式（`喷嘴屏保模式`）**：长时间无动作时，转轴喷嘴自动按错峰 smootherstep 曲线归位停泊，气爆喷口自动复位防护盖，并在恢复活动前自动抑制出水。
- **天气与大气系统（初级演进阶段）**：诚实说明当前处于**初级演进阶段**——底层原生 C++20 DX12 引擎已实现昼夜太阳周期、星空/月亮/极光、体积云、风吹雨雪/薄雾、湿润度/溅落与空气透视，前端 UI 控制面板正在逐步完善。
- **突破现实束缚的虚拟舞台创意玩法**：
  - **平面编排舞台（Boat Oarsmen）**：玫瑰曲线、蝴蝶、星形、文字轮廓等 9 类阵型，配合防交叉分配射线、弹簧物理与错峰运动轨。
  - **4 角场景混合板与序列追逐器**：2D XY 双线性混合 4 组现场场景并支持一键固化保存。
  - **跑动编排（喷泉微型铁路）**：分支道岔样条轨道 + 多节编组追逐列车 + 设备邻近光环。
  - **信号修改器工坊、关联器与自映射**：可视化 11 类 DSP 节点连线（实时 17 点传递曲线）编译至 Rust `ClipPostProgram`，辅以 **TrackLinker（40 个预设）** 与 **SelfMap（12 个预设）** 跨通道神经反射。
  - **音频调制手绘曲线与矩阵幻灯片**：手绘音频→DMX 非线性传递曲线 + **427 个矩阵预设** & **51 种实时像素模式**（含直接运行在喷泉/灯阵上的**康威生命游戏、贪吃蛇与俄罗斯方块**）；受限无 `eval()` 的 AST 表达式虚拟机（`effect_program/v3`，配套 1,060 个效果预设）还内置 **36 个水幕/矩阵点阵字形（`glyph_a..z` / `0..9`）**。

### 4. 一软件「双系统」切换与原生本地 AI 工作室
同一程序内共存两套心智完全不同的创作系统，并与本地离线大模型深度衔接：
- **120 Hz 可打断 FLIP 双系统切换（`传统模式 ⇄ 极简模式`）**：零黑屏流畅切换**传统模式**（5 套完整工程工作区、20 个水平隔离面板）与**极简模式**（统一效果创作台 + 15 槽位效果存储台 + 画笔极简时间线 + 8 扇区径向轮盘）。
- **原生面向本地大模型的 AI 助手与 55 个 FastMCP 工具**：极简模式与受限文法效果生成器专为离线本地大模型设计——已在本地完整实测 **Qwen4 35B-A3B**（MoE 架构，`llama.cpp` Vulkan），搭配 55 个进程内 FastMCP 工具实现自然语言起稿与选区微雕（仓库不含模型权重，亦可连接任意 OpenAI 兼容接口）。

---

## 核心工程能力与多媒体导演套件

- **确定性实时 Rust 核心（`_wubaiji_core`）**：独立于 Python GIL 的 6-Crate 工作区，负责 15 层 DMX 混音（`BASE` / `SHAPE` / `CLIP`）、**6 态硬件安全互锁**（`Disarmed → Armed → Warning → SoftLimit → HardStop → Blackout`，`0.747 µs / 512B`）、Grand Master、Win32 高精度 **40 Hz** 节拍器（平均抖动 `0.47 µs`）、Art-Net 4 / sACN E1.31 / BEYOND SNTC (UDP 8405) 线协议编码、**`<0.05 ms` O(V+E) 水力管网压降求解器**、**纯 Rust 16 位 XY 同步基准旋转**、结构共享撤销栈（`PersistentUndoStore`）、Zstd/Zlib 帧块与有界 AST 表达式虚拟机。
- **原生 DirectX 12 多媒体三维舞台（`wubaiji_engine3d`）**：通过 22 函数 C ABI v3（[`native/include/wubaiji_abi.h`](native/include/wubaiji_abi.h)）、FlatBuffers `"WB3D"` 帧协议（[`native/schemas/engine3d.fbs`](native/schemas/engine3d.fbs)）与 NNG 命名管道 IPC 驱动；借助 `meshoptimizer` LOD 压缩与 **AMD FSR 3.1 (MIT)** / 可选 **Intel XeSS 3** 超分，独立发行包仅约 `~516 MB`，在中端独显及现代大内存核显上即可流畅预演：
  - **音乐喷泉与灯光矩阵**：40 Hz DMX 同步驱动实时水柱物理仿真、喷嘴/水泵/阀门联动与 RGBW 灯光矩阵。
  - **三维体积激光**：实时体积激光束渲染，支持 **BEYOND SNTC (UDP 8405)** 同步。
  - **烟火仿真（自有开放格式 `.qfpyro.json`）**：第一方开放 JSON 格式（`QFPYRO v1.0`，39+ 种礼花弹型）场景内实时燃放。
  - **视频投影映射**：DX12 投影着色器，支持建筑表面、透明 LED 冰屏与弧形雾化水幕投影。
  - **无人机集群仿真（未加密 `.ddsf`）**：实时三维无人机轨迹渲染。
  - **自定义 3D 模型导入（`FBX` / `glTF` / `GLB`）**：原生 `ufbx` 与 `cgltf` 导入 + `meshoptimizer` LOD 优化 + Dear ImGui / ImGuizmo 视口交互摆放。
  - **摄像机时间线与多机位导演切换**：音乐对齐的关键帧运镜曲线与多机位实时切换。
  - **原生 HDR10 PQ 离线视频导出**：直接从 DX12 管线经 LGPL `PyAV` 确定性导出 720p–4K、24–120fps 视频（支持 `RGB10A2_PQ` HDR10 / `RGBA16F` / `RGBA8`）。
- **生产级控制、512 通道溯源监视与行业格式互通**：32×16 512 通道实时监视器（数字格 / 6 段热力图切换、虚拟 Pre-GM / 物理 Post-GM 切换、15 层来源悬停溯源、512 通道波形带、16 柱直方图与 10 秒滚动折线），TopView 2D CAD 布点与一键 `2D→3D` 标定；内置 `.dmxt`、开放标准 **MVR 1.6**、**GDTF 1.2**、**OpenTimelineIO**、`.qfpyro.json`、未加密 `.ddsf` / `.depence` / `.dfix` XML 与配接表 CSV 编解码，以及 Pluggy 扩展钩子与 55 个 FastMCP 工具。

---

## 开源演示工程（`examples/`）

仓库内置 5 个经合规脱敏与清洗的 **MIT 开源 `.dmxt` v3（`DMXT3` + Zstandard）演示工程**，下载即可立即体验 3D 舞台预演、多轨时间线编曲、TopView 二维布局、信号修改器工坊与 Rust 确定性烘焙（无头加载脚本与操作指引见 [`examples/README.md`](examples/README.md)）：

> [!NOTE]
> 为严格遵守 MIT 开源与版权合规要求，全部示例工程均已移除第三方受版权保护的音频文件与本地路径引用。在雾白纪 ULTRA 中按 `Ctrl+O` 打开任意 `.dmxt` 工程后，可在时间线顶部自由挂载本地音乐文件（`.mp3` / `.wav` / `.flac` / `.ogg`）同步播放。

| 演示工程（`examples/*.dmxt`） | 体积 | 设备数（类型 / 组） | 轨道 / 片段 | 活跃域 | 时长 | 核心演示内容 |
| :--- | ---: | :--- | ---: | ---: | ---: | :--- |
| [`waterscreen_arc_cinema.dmxt`](examples/waterscreen_arc_cinema.dmxt) | 5.3 KB | 64 (1 / 0) | 1 / 1 | 1 | 10.0 s | 64 组 11.5 m 弧形水膜喷头 + 4K 3D 视频投影机光学配置 + 夜间光学环境。 |
| [`narcissus_moored_in_dreams.dmxt`](examples/narcissus_moored_in_dreams.dmxt) | 370.1 KB | 718 (7 / 58) | 24 / 35 | 9（配接 10） | 120.5 s | 全 40 Hz 无损多区喷泉编曲（《泊船入梦》）：二维 15 m 喷头、扇形喷头、百变、气爆、卷扬灯、冷雾、9 页 CAD、15 条样条、跑动编排与关联器。 |
| [`signal_workshop_pump_branch.dmxt`](examples/signal_workshop_pump_branch.dmxt) | 424.7 KB | 718 (7 / 48) | 13 / 42 | 7（配接 10） | 194.5 s | 完整 8 节点 7 连线「水泵主线与观察支路」信号修改器工坊建图，实时绑定时间线片段 `REC a96f`。 |
| [`to_the_moon_fountain.dmxt`](examples/to_the_moon_fountain.dmxt) | 477.5 KB | 1,356 (3 / 30) | 25 / 81 | 25 | 178.7 s | 25 域多区二维数控、LED 灯组与调压气爆大型编排，含 3 个 CAD 分区、2 张跑序表与关联规则。 |
| [`snezhnaya_grand_fountain.dmxt`](examples/snezhnaya_grand_fountain.dmxt) | 463.7 KB | 4,889 (10 / 78) | 30 / 63 | 21（配接 35） | 188.1 s | 4,889 设备旗舰级大型喷泉秀：40 m 高喷、18 m 水火交融、15 m 二维、2,000 喷嘴水帘、1,500 盏 RGB 水下灯、13 页 CAD 与 16 条样条。 |

---

## 实测性能参考（Windows 11 x64）

以下为本机 Windows 11 x64 环境下的基准测试结果（40 Hz 实时播控帧预算 = `25.0 ms`）：

| 测试项 | 测试条件 | 实测结果 |
| :--- | :--- | :--- |
| 实时时间线求值 + 15 层混音 + 安全联锁 | 25–35 域真实大型秀场（40 Hz） | `0.26–0.59 ms / 帧` |
| 全场 40 Hz 时间线烘焙（Rust 批量） | 178–188 秒、25–35 域（17.8 万–26.3 万域帧） | `1.09–2.14 s` |
| 撤回 / 重做延迟 | 102,135 帧工程快照（结构共享 `PersistentUndoStore`） | `0.21–0.65 ms` |
| 64 域 40 Hz DMX 定时节拍 | Rust Win32 WaitableTimer (`OutputPacer`) | 平均抖动 `0.47 µs`（0 overrun） |
| 硬件安全联锁开销 | 512 通道单域 6 态检查 (`SafetyInterlock`) | `0.747 µs / 512B` |
| 水力管网拓扑求解 | O(V+E) 多跳压降与止回阀衰减计算 | `< 0.05 ms` |
| 独立打包体积（`--onedir --plain`） | Windows x64（不含可选 XeSS3 / 含可选 XeSS3） | `516 MB` / `613 MB` |

在同等舞台预演场景下，相较于 Depence 等重型商业预演套件，本项目的原生 C++20 DX12 管线配合 `meshoptimizer` 压缩 LOD 网格、AMD FSR 3.1 (MIT) / 可选 Intel XeSS 3 超分以及约 `516 MB` 的精简发行体积，能够有效降低显存占用，在中端独立显卡和现代大内存集成显卡上保持更高的实时渲染帧率。

---

## 系统架构

代码采用严格单向五层分层结构（由 `import-linter` 强制校验无环依赖，非 UI 层零 Qt 导入，20 个面板彼此水平隔离）：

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

## 目录结构

```text
wubaiji-ultra-v3/
├── main.py                                  # 程序入口（GUI / --fountain3d / --mcp / --check-boot）
├── pyproject.toml                           # Python 依赖、ruff / pyright / mypy / import-linter / deptry / pytest
├── CMakeLists.txt & CMakePresets.json       # MSVC C++20 DX12 构建预设 (windows-x64-relwithdebinfo)
├── crates/                                  # 6-Crate Rust 工作区（_wubaiji_core）
│   ├── Cargo.toml & deny.toml               # 依赖与许可策略配置
│   ├── wubaiji_dmx/                         # 15 层混音、Grand Master、6 态安全联锁、XY 基准、40 Hz 节拍与线协议
│   ├── wubaiji_timeline/                    # 时间线求值、批量烘焙、无损后处理滤波与样条曲线
│   ├── wubaiji_expr/                        # 信号链与有界 AST 表达式虚拟机（含 36 个点阵字形）
│   ├── wubaiji_io/                          # Zstd/Zlib 帧块、结构共享 Undo、未加密 XML 流式解析、WASAPI
│   ├── wubaiji_dx12_ffi/                    # Rust <-> C ABI v3 安全桥接
│   └── wubaiji_core/                        # PyO3 0.29 绑定与 .pyi 类型存根
├── native/                                  # C++20 DirectX 12 渲染引擎与 IPC
│   ├── include/wubaiji_abi.h                # 22 个 C ABI v3 导出声明
│   ├── schemas/engine3d.fbs                 # "WB3D" FlatBuffers 通信协议
│   ├── wubaiji_ipc/                         # NNG Named Pipe 跨进程帧通道
│   └── wubaiji_engine3d/                    # DX12 渲染器本体、喷嘴屏保、ImGui 视口交互与单元测试
├── src/wubaiji/                             # 分层 Python 应用源码
│   ├── app.py                               # CompositionRoot 启动与运行模式分发
│   ├── domain/                              # L0 不可变领域模型与枚举（零 Qt / 零 IO）
│   ├── ports/                               # L1 Protocol 契约、Pluggy SPI 与测试 Fakes
│   ├── application/                         # L2 会话、命令总线、回放、混音、录制与 AI 编排
│   ├── infrastructure/                      # L3 原生适配器、网络输出、格式编解码、PyAV、FastMCP
│   ├── plugins/                             # L3.5 效果预设、矩阵、空间/路由引擎、多态轨道
│   └── ui/                                  # L4 主题 Token、公共控件、QtAds 壳层与 20 个独立面板
├── examples/                                # 5 个 MIT 开源 .dmxt v3 演示工程与指南
├── assets/                                  # 品牌字体、CC0 界面音效与离线用户手册
├── resources/                               # 3D 资产清单、Takram 大气 LUT、FSR 3.1、Tabler 图标
├── golden_baselines/                        # 回归验证用确定性基线向量（DMX / 线协议 / UI 清单）
├── packaging/                               # PyInstaller --onedir --plain 打包配置
├── tests/                                   # unit / contract / integration / e2e 测试套件与 ScenarioHarness
├── tools/                                   # 诊断 (diag_doctor)、单面板沙盒、脚手架、质检与发版脚本
├── docs/                                    # 架构说明、Rust 核心规格、研发规范与实机画廊 media/
├── .github/                                 # Windows CI 工作流、CODEOWNERS 与 Issue/PR 模板
└── .agents/                                 # 自动化编码代理约束与检查清单（配合 AGENTS.md）
```

---

## 本地构建与运行

### 环境要求（Windows x64）

- **Python 3.13** + [`uv`](https://docs.astral.sh/uv/)
- **Rust stable** + `maturin`（可选 `cargo-deny`）
- **Visual Studio 2022 (MSVC C++20)** + **CMake >= 3.21** + **Ninja**

### 构建步骤（PowerShell）

```powershell
# 1. 安装 Python 依赖
uv sync --frozen --all-extras

# 2. 编译 Rust 核心扩展 (_wubaiji_core)
uv run maturin develop --uv --manifest-path crates/wubaiji_core/Cargo.toml --release

# 3. 编译并测试 C++20 DX12 引擎（在 MSVC Developer PowerShell 下执行）
cmake --preset windows-x64-relwithdebinfo
cmake --build --preset windows-x64-relwithdebinfo --parallel
ctest --preset windows-x64-relwithdebinfo --output-on-failure

# 4. 启动程序
.venv\Scripts\python.exe main.py
```

### 本地大模型支持

极简模式与受限文法效果生成器（`effect_program/v3`、`ClipPostProgram`）已在本地实测搭配 **Qwen4 35B-A3B**（MoE 架构，经 `llama.cpp` Vulkan 托管）顺利跑通自然语言起稿与选区实时微雕全流程。本仓库不包含模型权重，可通过 `WUBAIJI_AI_EFFECT_HOME` 接入本地 `llama-server`，或直接连接任意本地/云端 OpenAI 兼容接口。

### 可选 Intel XeSS 3 支持

开源仓库默认以 `WUBAIJI_HAS_XESS3_SDK=0` 构建，使用 DirectX 12 与 AMD FidelityFX FSR 3.1 (MIT) 运行。如需在本地开发环境或正式发行包中启用 Intel XeSS 3（超分 / 帧生成 / 低延迟），按 [`resources/engine3d/XESS3_LOCAL_SDK.md`](resources/engine3d/XESS3_LOCAL_SDK.md) 将官方 SDK 文件放入本地忽略目录后重新构建即可。

---

## 开发与测试

常用检查与辅助工具（完整规范见 [`CONTRIBUTING.md`](CONTRIBUTING.md) 与 [`docs/engineering/DEVELOPMENT_WORKFLOW.md`](docs/engineering/DEVELOPMENT_WORKFLOW.md)；若使用 AI 辅助编码请同步参阅 [`AGENTS.md`](AGENTS.md)）：

```powershell
# 运行环境与原生 ABI 自检
.venv\Scripts\python.exe -m tools.debug.diag_doctor

# 隔离预览单个 UI 面板（无需启动完整工作台）
$env:QT_QPA_PLATFORM = "windows"
.venv\Scripts\python.exe -m tools.debug.panel_sandbox programmer

# 生成符合分层规范的新模块骨架（panel / effect / codec / track / ai-provider）
.venv\Scripts\python.exe -m tools.scaffold panel my_panel

# 静态检查、架构契约与全量测试
.venv\Scripts\ruff.exe format --check .
.venv\Scripts\ruff.exe check .
.venv\Scripts\pyright.exe
.venv\Scripts\mypy.exe --strict src/wubaiji/domain src/wubaiji/ports src/wubaiji/application
.venv\Scripts\lint-imports.exe
.venv\Scripts\deptry.exe src
$env:QT_QPA_PLATFORM = "windows"
.venv\Scripts\python.exe -m tools.quality.check_commercial_gates --static --rust --gui --release
.venv\Scripts\pytest.exe -q

# 构建独立目录发行包（--onedir --plain）及 CycloneDX SBOM
.venv\Scripts\python.exe -m tools.release.build_release
```

---

## 致谢与开源参考

雾白纪 ULTRA 的实现离不开众多优秀的开源项目、图形学算法研究与社区设计资源。在此向以下上游项目及作者致以诚挚感谢（完整逐项许可文本与署名表见 [`LICENSES.md`](LICENSES.md) 与 [`resources/icons/art_assets/LICENSES.md`](resources/icons/art_assets/LICENSES.md)）：

### 直接依赖与集成的开源项目

- **界面、停靠与 2D GPU 画布**：[Qt for Python (PySide6)](https://code.qt.io/cgit/pyside/pyside-setup.git) (LGPL-3.0)、[Qt-Advanced-Docking-System](https://github.com/githubuser0xFFFF/Qt-Advanced-Docking-System) (LGPL-2.1)、[pygfx/wgpu-py](https://github.com/pygfx/wgpu-py) (BSD-2-Clause)、[pyapp-kit/superqt](https://github.com/pyapp-kit/superqt) (BSD-3-Clause)
- **Rust 原生核心、序列化与工具链**：[PyO3](https://github.com/PyO3/pyo3) & [maturin](https://github.com/PyO3/maturin) (MIT/Apache-2.0)、[rayon](https://github.com/rayon-rs/rayon) (MIT/Apache-2.0)、[zstd](https://github.com/facebook/zstd) (BSD-3-Clause)、[msgspec](https://github.com/jcrist/msgspec) (BSD-3-Clause)、[orjson](https://github.com/ijl/orjson) (MIT/Apache-2.0)、[pluggy](https://github.com/pytest-dev/pluggy) (MIT)、[loguru](https://github.com/Delgan/loguru) (MIT)、[uv](https://github.com/astral-sh/uv) & [ruff](https://github.com/astral-sh/ruff)
- **DirectX 12 3D 渲染与图形学基础库**：
  - [AMD FidelityFX SDK (FSR 3.1)](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK) (MIT)
  - [Takram Three-Geospatial / Atmosphere](https://github.com/takram-design-engineering/three-geospatial) by Shota Matsuda (MIT) — 物理大气散射与体积云 LUT
  - [Painted Valley](https://github.com/lucienlmy/painted-valley) (MIT) & [Petalwake](https://github.com/jjcm/petalwake) by Jacob Miller (MIT) — Mode 2 风格化着色、描边、Kuwahara 滤波与水体光效算法移植来源（详见 [`native/wubaiji_engine3d/third_party/mode2/NOTICE.md`](native/wubaiji_engine3d/third_party/mode2/NOTICE.md)）
  - [Dear ImGui](https://github.com/ocornut/imgui) (MIT)、[ImGuizmo](https://github.com/CedricGuillemet/ImGuizmo) (MIT)、[ImPlot](https://github.com/epezent/implot) (MIT)、[FlatBuffers](https://github.com/google/flatbuffers) (Apache-2.0)、[nng](https://github.com/nanomsg/nng) (MIT)、[glm](https://github.com/g-truc/glm) (MIT)、[meshoptimizer](https://github.com/zeux/meshoptimizer) (MIT)、[ufbx](https://github.com/ufbx/ufbx) (MIT)、[cgltf](https://github.com/jkuhlmann/cgltf) (MIT)、[stb](https://github.com/nothings/stb) (MIT/Unlicense)、[nlohmann/json](https://github.com/nlohmann/json) (MIT)、[Tracy](https://github.com/wolfpld/tracy) (BSD-3-Clause)、[sentry-native](https://github.com/getsentry/sentry-native) (MIT)
- **音视频、演艺格式与 AI / MCP 生态**：[PyAV](https://github.com/PyAV-Org/PyAV) & [FFmpeg](https://ffmpeg.org) (BSD-3 / LGPL-2.1)、[OpenTimelineIO](https://github.com/AcademySoftwareFoundation/OpenTimelineIO) (Apache-2.0)、[open-stage/python-mvr](https://github.com/open-stage/python-mvr) & [python-gdtf](https://github.com/open-stage/python-gdtf) (MIT)、[coloraide](https://github.com/facelessuser/coloraide) (MIT)、[NumPy](https://numpy.org/) & [SciPy](https://scipy.org/) (BSD-3-Clause)、[libsndfile](https://github.com/libsndfile/libsndfile) & [libsoxr](https://sourceforge.net/p/soxr/) (LGPL-2.1)、[FastMCP](https://github.com/PrefectHQ/fastmcp) (Apache-2.0)、[llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT)、[OpenTelemetry](https://github.com/open-telemetry/opentelemetry-python) (Apache-2.0)
- **字体、图标与视听设计素材**：[Source Han Sans 思源黑体](https://github.com/adobe-fonts/source-han-sans) (SIL OFL-1.1)、[Tabler Icons](https://github.com/tabler/tabler-icons) (MIT)、[Bootstrap Icons](https://github.com/twbs/icons) (MIT)、[game-icons.net](https://game-icons.net)（`lorc`、`delapouite`，CC-BY-3.0）、[Hero Patterns](https://heropatterns.com/) by Steve Schoger (CC-BY-4.0)、[Open Doodles](https://www.opendoodles.com/) by Pablo Stanley、[Kenney Assets](https://kenney.nl/) (CC0-1.0)、[Poly Haven](https://polyhaven.com/) (CC0-1.0)、[The Met Open Access](https://www.metmuseum.org/about-the-met/policies-and-documents/open-access) (CC0-1.0)

### 架构与交互设计参考（洁净室借鉴，未拷贝源码）

- **舞台演控与协议架构**：[QLC+](https://github.com/mcallegari/qlcplus)（DMX 场景、EFX 与播控交互语义）、[SuperTimecodeConverter](https://github.com/fiverecords/SuperTimecodeConverter)（多协议时间码同步思路）、[MIDIMonster](https://github.com/cbdevnet/midimonster)（跨协议路由映射思想）
- **交互控件与状态管理**：[NodeGraphQt](https://github.com/jchanvfx/NodeGraphQt)（节点连线与撤销交互模型）、[Kando](https://github.com/kando-menu/kando)（径向轮盘菜单交互启发）、[immer](https://github.com/arximboldi/immer)（结构共享不可变撤销栈设计思路）
- **视觉语言与动效曲线**：[RhineLabUI](https://github.com/LBEILC/RhineLabUI)、[rhine-lab-motion](https://github.com/Rad-Weed/rhine-lab-motion)、[rhine-archive-terminal](https://github.com/CHleon900/rhine-archive-terminal)、[Rhine-Music-Database](https://github.com/MikeQu223/Rhine-Music-Database)（暖象牙档案美学与二阶弹簧阻尼动效参考）
- **MCP 场景控制闭环**：[blender-mcp](https://github.com/ahujasid/blender-mcp)、[ableton-mcp](https://github.com/ahujasid/ableton-mcp)、[gma2-mcp](https://github.com/chienchuanw/gma2-mcp)（写后读回校验与视口反馈设计范式）

---

## 许可协议与合规互通说明

- 第一方源码与 `examples/*.dmxt` 开源演示工程采用 [**MIT License**](LICENSE)。
- 动态链接的 LGPL 组件（`PySide6` LGPL-3.0、`PySide6-QtAds` / `PyAV` / `libsndfile` / `soxr` LGPL-2.1）以未修改共享库形式分发于 `_internal/`，终端用户可自行替换；详见 [`LGPL-CORRESPONDING-SOURCE-OFFER.md`](LGPL-CORRESPONDING-SOURCE-OFFER.md)。
- 全部第三方库、图标、字体与音效的许可归属清单见 [`LICENSES.md`](LICENSES.md)；版本变更记录见 [`CHANGELOG.md`](CHANGELOG.md)，安全与物理 DMX 安全边界说明见 [`SECURITY.md`](SECURITY.md)。

### 第三方格式互操作与版权免责声明

- **独立开源项目**：**雾白纪 ULTRA** 是独立的开源软件项目，与 Syncronorm GmbH、Pangolin Laser Systems、DroneForge 或任何第三方商业厂商不存在隶属、赞助或授权合作关系。`Depence` 为 Syncronorm GmbH 的商标；文中提及的外部产品名及文件扩展名（`.depence`、`.dfix`、`.ddsf`、`BEYOND` / `SNTC`）均归其各自权利人所有，仅用于说明数据互操作目标。
- **仅限未加密 XML 洁净室互操作**：内置 `.depence`（只读导入）与 `.dfix` 解析器严格限定于**未加密** XML / ZIP 交换文件的洁净室读取。遇到已加密的第三方容器时将直接拒绝并提示用户改用开放标准 **MVR 1.6 (`.mvr`)**、**GDTF 1.2 (`.gdtf`)** 或未加密纯 XML 进行导出交换。
- **零加密规避、零专有资产提取**：本开源仓库**不包含**任何解密密钥或加密规避代码、**不执行**任何第三方二进制 3D 网格/贴图容器提取（遇到专有二进制资产包时将忽略并提示改用开放 **FBX**、**glTF/GLB** 或 **MVR 1.6** 格式导入）、**不包含**任何第三方商业示例工程、亦**不包含**任何复制的厂商规范文档或图标。
- **用户合规责任**：用户须自行确保对其导入或转换的任何第三方工程文件、音乐曲目及媒体资产拥有合法的版权与使用授权。
