# 雾白纪 ULTRA (Wubaiji ULTRA)

[English](README.md) | **简体中文**

面向 Windows 的音乐喷泉、DMX512 演艺播控与 DirectX 12 三维虚拟舞台工作站——**既是具备真实演艺硬件输出能力的工程控制系统，也是注重直觉交互、幻想视觉与即时演奏乐趣的类休闲沙盒创作软件**。

技术栈：**Python 3.13** · **PySide6 (LGPL-3.0)** · **PySide6-QtAds (LGPL-2.1)** · **Rust (PyO3)** · **C++20 / DirectX 12**

> [!NOTE]
> 本仓库默认基于 **DirectX 12 + AMD FidelityFX FSR 3.1 (MIT)** 完整编译与运行，不包含第三方闭源二进制文件（如 Intel XeSS 3 SDK）。如需在本地构建中启用可选的 Intel XeSS 3 支持，请参阅 [`resources/engine3d/XESS3_LOCAL_SDK.md`](resources/engine3d/XESS3_LOCAL_SDK.md)。

---

## 四大核心优势与设计特色

雾白纪 ULTRA 扎根于真实 DMX512 演艺工程控制，但并未止步于传统工业软件的局限——它围绕以下四大核心特色构建：

### 1. 面向真实项目控制：更先进的「实时录制」编曲工作流（支持联动 Depence）
为真实音乐喷泉与大型舞台演出提供高可靠控制，同时革新繁琐的手工编曲方式：
- **以实时录制为核心的编曲模式（`RecordEngine`）**：告别手工逐帧画关键帧和枯燥填表——伴随音乐播放一键录制，现场演奏水柱、灯光、电机摇摆与动态效果，直接沉淀为可分层叠录、裁切精修的多轨时间线片段。
- **独创现场演奏编曲机制**：结合**同步模式**（多设备组联动、灯随水动、翼/块对称拓扑与实时接管）与**摇杆绑定 Effect 幅度**（星盘摇杆井 & `Alt+J` 快捷学键），一边听音乐一边推拉摇杆，像演奏乐器一样赋予效果动态呼吸感并同步录轨。
- **真实硬件输出、行业联动与性能飞跃**：确定性 **40Hz** Art-Net 4 / sACN E1.31 / BEYOND SNTC (UDP 8405) 发包（`0.47 µs` 抖动）、6 态水泵/火效安全联锁、15 层实时混音；支持实时网络联动 **Depence** 与 `.depence` / `.dfix`、MVR 1.6、GDTF 1.2、OpenTimelineIO 互通；Rust + C++20 DX12 带来显著性能飞跃（25–35 域真实大工程单帧仅 `0.26–0.59 ms`，全场烘焙 `1–2 s`，10 万+帧撤回 `0.21–0.65 ms`）。

### 2. 基于真实控制，但跳出工业控台局限：美术、交互与动效向游戏级靠拢
传统工程控制系统往往只追求“能用”，充斥压抑的黑灰表格与生硬弹窗。雾白纪 ULTRA 在视觉与操作手感上刻意对标现代游戏级体验：
- **统一暖象牙档案美学**：单一设计 Token（`tokens.py` + `stylesheet.py`）、切角档案卡片、克制的层次与高可读浅色工作台，长时间创作不易视觉疲劳。
- **游戏级动效与直觉交互**：**120Hz 二阶弹簧物理过渡动画**、轻量交互音效、**8 扇区液态玻璃径向轮盘**、星盘 XY 摇杆与轨内直接贝塞尔包络操控，让每一次拖拽与切换都具备流畅跟手的触感反馈。

### 3. 立足真实控制，却彻底脱离现实束缚：专为虚拟世界模拟打造的创意高级玩法
软件中的许多高阶功能并非为了迁就固定安装在地面的现实设备，而是纯粹面向**虚拟舞台幻想与类休闲沙盒游玩体验**而设计：
- **超越固定机位的自由移动编排**：借助**平面编排舞台（Boat Oarsmen）**与**路径动画器（Route Animator）**，让灯具与喷嘴沿着动态样条、多分支道岔轨道与协同阵型自由游走，玩转现实中尚未普遍实装的移动水秀构思。
- **多重幻想风格的 DX12 3D 世界**：视口可在**幻想写实大气海面（Mode 0）**、**平面构成（Mode 1）**与**卡通渲染 + 绘本笔触 Soft Kuwahara（Mode 2）**之间实时切换，像游览并导演一座虚拟幻想世界一样欣赏自己的作品。

### 4. 一软件「双系统」无缝切换，搭配本地 AI 助手协同创作
在同一款软件里融汇了两套截然不同的使用心智与智能创作体验：
- **双系统切换（120Hz FLIP 动效）**：**默认专业模式**（5 套完整工程工作区、20 个深度面板，覆盖精密配接、信号图调制与大型项目制作）与**极简模式**（界面、交互与视觉节奏完全不同，由「统一效果创作台 + 15 槽位效果存储台 + 画笔绘制极简时间线」构成）一键切换，兼顾工程深度与随手创作的自由度。
- **原生面向本地大模型的 AI 助手与 MCP**：极简模式的设计初衷即原生全流程适配本地大模型编曲创作——已在本地实测搭配 **Qwen4 35B-A3B**（MoE 架构，`llama.cpp` Vulkan）顺畅实现自然语言起稿与选区实时微雕，并内置 55 个 FastMCP 工具（本仓库不含模型权重，亦可接入任意 OpenAI 兼容接口）。

---

## 核心功能

- **多轨时间线与编排**：支持 DMX、效果、音频、视觉等多态轨道、曲线包络编辑、循环区、标记点、1,060 个内置效果预设、427 个矩阵幻灯片预设、51 种像素模式，以及空间编队（划船机舞台）与路径动画器。
- **低延迟实时播控核心（Rust）**：独立于 Python GIL 的 6-Crate Rust 引擎（`_wubaiji_core`），负责 15 层 DMX 混音（`BASE` / `SHAPE` / `CLIP`）、6 态硬件安全联锁、Grand Master、Win32 高精度 40Hz 定时发包、Art-Net 4 / sACN E1.31 / BEYOND SNTC (UDP 8405) 协议编码、结构共享撤销栈与受限 AST 表达式求值器。
- **DirectX 12 三维水秀仿真（C++20）**：通过精简 C ABI v3（[`native/include/wubaiji_abi.h`](native/include/wubaiji_abi.h)）与 FlatBuffers `"WB3D"` 二进制帧协议（[`native/schemas/engine3d.fbs`](native/schemas/engine3d.fbs)）以及 NNG 管道 IPC（`wubaiji_ipc`）驱动。相比 Depence 等重型商业预演套件，原生 C++20 DX12 + `meshoptimizer` LOD 压缩网格 + AMD FSR 3.1 / 可选 XeSS 3 超分与约 `516 MB` 轻量体积显著降低显存占用，在中端显卡乃至现代大内存核显上也可流畅实现高帧率实时预演：
  - **音乐喷泉与灯光矩阵**：40Hz DMX 同步驱动实时水柱物理仿真、喷嘴/水泵/阀门联动与 RGBW 灯光矩阵。
  - **三维激光仿真**：实时体积激光束渲染，支持 **BEYOND SNTC (UDP 8405)** 同步。
  - **烟火仿真（自有开放格式 `.qfpyro.json`）**：第一方开放 JSON 编排格式（`QFPYRO v1.0`，39+ 种礼花弹型），直接在 3D 舞台中实时燃放渲染。
  - **视频投影渲染**：场景内建 DX12 视频投影仪着色器，支持水幕与建筑表面投影映射。
  - **无人机集群仿真（兼容 Depence `.ddsf` 生态）**：通过读取未加密 `.ddsf` JSON 轨迹文件实现实时三维无人机集群编队渲染。
  - **自定义 3D 场景/道具模型导入（`FBX` / `glTF` / `GLB`）**：基于原生 `ufbx` 与 `cgltf` 导入自定义舞台与道具模型，结合 `meshoptimizer` LOD 优化与 Dear ImGui / ImGuizmo 视口交互摆放。
  - **摄像机时间线动画**：支持直接与音乐时间线对齐的关键帧式影视级运镜轨道。
  - **多机位实时切换与机位管理**：支持在现场预演及 720p–4K 离线视频导出中实时切换多角度机位与预设视角。
  - **内置 3 种风格化渲染**：支持实时切换**幻想写实大气光影（Mode 0）**、**平面构成 2D 视图（Mode 1）**与**风格化 NPR + Soft Kuwahara 绘本笔触渲染（Mode 2）**。
  - **内置 AMD FSR 3.1 (MIT) + 可选 Intel XeSS 3 超分/帧生成加速**：开源构建默认基于 DX12 + FSR 3.1 完整运行；将可选 SDK 放入本地目录后，本地与正式构建可自动启用 XeSS-SR / XeSS-FG / XeLL。
  - **原生 HDR 离线视频导出**：直接从 DX12 管线经 LGPL `PyAV` 确定性导出 720p–4K、24–120fps 离线视频（支持 `RGB10A2_PQ` HDR10 / `RGBA16F` / `RGBA8`）。
- **多工作区桌面界面**：基于 `PySide6` 与 `PySide6-QtAds` 构建的 Warm-Ivory 浅色工作台，提供 5 套经典工作区（3D 建造 / 编曲与时间线 / 控制接入与输出 / 平面编排舞台 / 四分屏）与极简创作模式（支持 8 扇区径向轮盘与快速场景槽位）。
- **行业格式互操作与 MCP 扩展**：支持 `.dmxt`、`.depence`（只读导入）、`.dfix`、MVR 1.6、GDTF 1.2、OpenTimelineIO、`.qfpyro.json`、`.ddsf` 与配接表 CSV 编解码，并通过 Pluggy SPI 与内嵌 FastMCP 工具暴露扩展能力。

---

## 实测性能参考（Windows 11 x64）

以下为本机 Windows 11 x64 环境下的基准测试结果（用于评估复杂多域秀场的实时余量）：

| 测试项 | 测试条件 | 实测结果 |
| :--- | :--- | :--- |
| 实时时间线求值 + 15 层混音 + 安全联锁 | 25–35 域真实大型秀场（40Hz，25ms 帧预算） | `0.26–0.59 ms / 帧` |
| 全场 40Hz 时间线烘焙（Rust 批量） | 178–188 秒、25–35 域（17.8 万–26.3 万域帧） | `1.09–2.14 s` |
| 撤回 / 重做延迟 | 102,135 帧工程快照（结构共享 `PersistentUndoStore`） | `0.21–0.65 ms` |
| 64 域 40Hz DMX 定时节拍 | Rust Win32 WaitableTimer (`OutputPacer`) | 平均抖动 `0.47 µs`（0 overrun） |
| 硬件安全联锁开销 | 512 通道单域 6 态检查 (`SafetyInterlock`) | `0.747 µs / 512B` |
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
├── CMakePresets.json                        # MSVC C++20 DX12 构建预设 (windows-x64-relwithdebinfo)
├── crates/                                  # 6-Crate Rust 工作区（_wubaiji_core）
│   ├── Cargo.toml & deny.toml               # 依赖与许可策略配置
│   ├── wubaiji_dmx/                         # 15 层混音、Grand Master、6 态安全联锁、40Hz 节拍与线协议
│   ├── wubaiji_timeline/                    # 时间线求值、批量烘焙、样条曲线与 ZipCrypto
│   ├── wubaiji_expr/                        # 信号链与有界 AST 表达式虚拟机
│   ├── wubaiji_io/                          # Zstd/Zlib 帧块、结构共享 Undo、流式 .depence、WASAPI
│   ├── wubaiji_dx12_ffi/                    # Rust <-> C ABI v3 安全桥接
│   └── wubaiji_core/                        # PyO3 0.29 绑定与 .pyi 类型存根
├── native/                                  # C++20 DirectX 12 渲染引擎与 IPC
│   ├── include/wubaiji_abi.h                # 22 个 C ABI v3 导出声明
│   ├── schemas/engine3d.fbs                 # "WB3D" FlatBuffers 通信协议
│   ├── wubaiji_ipc/                         # NNG Named Pipe 跨进程帧通道
│   └── wubaiji_engine3d/                    # DX12 渲染器本体、ImGui 视口交互与单元测试
├── src/wubaiji/                             # 分层 Python 应用源码
│   ├── app.py                               # CompositionRoot 启动与运行模式分发
│   ├── domain/                              # L0 不可变领域模型与枚举（零 Qt / 零 IO）
│   ├── ports/                               # L1 Protocol 契约、Pluggy SPI 与测试 Fakes
│   ├── application/                         # L2 会话、命令总线、回放、混音、录制与 AI 编排
│   ├── infrastructure/                      # L3 原生适配器、网络输出、格式编解码、PyAV、FastMCP
│   ├── plugins/                             # L3.5 效果预设、矩阵、空间/路由引擎、多态轨道
│   └── ui/                                  # L4 主题 Token、公共控件、QtAds 壳层与 20 个独立面板
├── assets/                                  # 品牌字体、CC0 界面音效与离线用户手册
├── resources/                               # 3D 资产清单、Takram 大气 LUT、FSR 3.1、Tabler 图标
├── golden_baselines/                        # 回归验证用确定性基线向量（DMX / 线协议 / UI 清单）
├── packaging/                               # PyInstaller --onedir --plain 打包配置
├── tests/                                   # unit / contract / integration / e2e 测试套件与 ScenarioHarness
├── tools/                                   # 诊断 (diag_doctor)、单面板沙盒、脚手架、质检与发版脚本
├── docs/                                    # 架构说明、Rust 核心规格与研发规范文档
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

极简模式与受限文法效果生成器（`effect_program/v3`、`ClipPostProgram`）已在本地实测搭配 **Qwen4 35B-A3B**（MoE 架构，经 `llama.cpp` Vulkan 托管）顺利跑通自然语言起稿与选区实时微雕的全流程构思。本仓库不包含模型权重，可通过 `WUBAIJI_AI_EFFECT_HOME` 接入本地 `llama-server`，或直接连接任意本地/云端 OpenAI 兼容接口。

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
.venv\Scripts\python.exe -m tools.quality.check_commercial_gates --static --rust --gui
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

## 许可协议

- 第一方源码采用 [**MIT License**](LICENSE)。
- 动态链接的 LGPL 组件（`PySide6` LGPL-3.0、`PySide6-QtAds` / `PyAV` / `libsndfile` / `soxr` LGPL-2.1）以未修改共享库形式分发于 `_internal/`，终端用户可自行替换；详见 [`LGPL-CORRESPONDING-SOURCE-OFFER.md`](LGPL-CORRESPONDING-SOURCE-OFFER.md)。
- 全部第三方库、图标、字体与音效的许可归属清单见 [`LICENSES.md`](LICENSES.md)。
- 版本变更记录见 [`CHANGELOG.md`](CHANGELOG.md)，安全与硬件安全边界说明见 [`SECURITY.md`](SECURITY.md)。

### 第三方格式与版权免责声明

- `.ddsf`（Depence / DroneForge 无人机秀格式）及 `.depence` / `.dfix` 均为第三方专有或外部生态格式；**雾白纪 ULTRA** 是独立的开源软件项目，与 Syncronorm GmbH 或任何第三方商业厂商不存在隶属、赞助或授权合作关系。
- 本开源仓库**不包含**任何第三方 `.ddsf` / `.depence` / `.dfix` 示例工程文件、**不包含**任何复制的厂商私有规范文档、亦**不包含**任何专有解密密钥——仅提供针对未加密交换文件的洁净室独立解析器（针对用户自持的已加密归档，仅在用户自行通过环境变量 `WUBAIJI_DEPENCE_ZIPCRYPTO_KEYS` / `WUBAIJI_DFIX_ZIPCRYPTO_KEYS` 或 API 参数提供凭证时才执行解密）。
- 用户须自行确保对其导入或转换的任何第三方工程文件及媒体资产拥有合法的版权与使用授权。
