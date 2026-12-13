# 游戏内工程工作区移植与回归清单

2026-12-13 · Round 07 · studio14

**33 条工作台路由覆盖 6 个工作区、26 个原有面板和「通道直接测试」。** 新入口排在末尾，原有 20–51 号保持不变。游戏顶部另有「平面」「编排」等场景内入口。下表分开记录 Qt 去向、游戏已有能力和下一步验证。尚无一整项完成原生等价验收。验证完整性须覆盖场景内操作、数据结果与回归。使用公开演示或合成数据，不触碰用户原工程。

按编号和 ID 定位功能。逐面板场景、交互、视觉、动效和实拍记录见[面板验收手册](GAME_PANEL_ACCEPTANCE.md)。工作台实拍的 30 个页面含三个极简替换页。这里计入六个工作区，极简替换页共享经典面板的入口。

## 游戏内操作

顶部「平面」打开[二维布置](../../game/topview/panel.gd)，按顺序选设备，移动、对齐或布点，关闭后选区可供编排画笔使用。三维只突出主选设备。主动在舞台重新拾取设备时更新目标。平面历史独立于编排历史。底图、局部分组和无工程 ID 的草图点留在本地。

顶部「编排」打开[编排面板](../../game/studio/score.gd)。传统和极简布局复用[编排器](../../game/studio/arranger.gd)的选区、视窗与撤销历史。可移动、裁剪已有片段，选择已有片段后可调速。极简布局提供[效果库与创作台](../../game/composer/vault.gd)，可在 DMX 轨画空白片段或投放效果。新片段支持移动和裁剪，调速仅对原片段开放。游戏内局部预览与原工程的完整播放求值分开验证。

打开「工程 → 现场制作」可查看舞台设备。初次进入时，已在场景选中的设备显示「已选」。没有选择时，从索引首项开始「浏览」。按 Ctrl+F 按设备名称或类型筛选，用 ↑、↓ 或上一台、下一台切换预览。筛选框内按 Esc 清空条件并返回筛选前浏览的位置。按 Enter 或点「聚焦设备」才将浏览项设为场景选择并移动相机。底部播放条支持在卡片打开时暂停、播放、拖动。再次点击「工程」或按 Esc 关闭。折叠与关闭都会停止面板采样。

「标记与循环」返回同一份标记编辑会话。Insert 增加标记，Enter 改名，Ctrl+Z 撤销。「舞台建造」进入当前场地的沙盒。进入这两种模式时原舞台探针会清空选区，工程面板仍保留浏览位置和筛选条件。若在场景重新选择设备，以新选择为准。「工作台」下方的工具打开配套编辑器，Ctrl+K 可检索，↑ 和 ↓ 可跨页选择，Enter 执行。完整的工程设备树、配接和输出监视仍由工作台提供。

独立模式打开工程时先在后台转换。收到完成票据后，经 `stage.confirm_leave` 处理沙盒草稿及未送出的编辑。转换失败、取消、票据失效或重载返回错误均应保留原场景与草稿。设置页显示时不接管 Ctrl+K 和 Ctrl+O。

实现见 [制作面板](../../game/studio/production.gd)、[工程菜单](../../game/studio.gd)、[HUD](../../game/hud.gd)。`compat_audit` 复核输入与采样风险并编写路由测试，`requirements` 核查跨模块要求，`studio14` 负责场景联调与回归。现场验收材料仅保留在本机 `reports/round07/studio14/`。

## 如何复核入口

- 工作台的[原始目录](../../src/wubaiji/ui/shell/_builtin_registry_specs.py)保留六个布局和 26 个面板。[STUDIO_PANEL_SPECS](../../src/wubaiji/ui/shell/registry.py) 在原面板后追加由[配接模块](../../src/wubaiji/ui/panels/patch/__init__.py)注册的「通道直接测试」，沿用配接分组。由 [studio_routes](../../src/wubaiji/ui/shell/_godot_player.py) 按顺序编号，[build_studio](../../tools/stage_content.py) 生成 `game/content/studio.json`。游戏将独立视口归到「场景」页，保留两个视口 ID。其他运行时扩展不会自动成为游戏命令。
- **Windows 联动。** 工作台启动带 `--linked` 的子进程。在 `--live-routes` 可用时，[游戏端](../../game/studio/live_bridge.gd)先传窗口句柄，随后只传工具 ID。[工作台](../../src/wubaiji/ui/shell/_stage_link.py)验证来源和 ID，[窗口容器](../../src/wubaiji/ui/shell/_stage_embed.py)尝试嵌入，嵌入失败可保留独立窗口。游戏 [studio.gd](../../game/studio.gd) 的 `_go` 发出请求后关闭菜单，游戏继续运行。若工作台正在显示模态框，会提示先处理对话框。请求写入成功没有页面已打开的回执。工作台与游戏各自持有工程及预览快照，实时通道不传选区、播放头、DMX 或工程修改。
- **兼容回退。** 联动连接不可用或写入失败时，先经 [confirm_leave](../../game/stage.gd) 检查未送出的编辑，再由 `_editor` 退出并返回下表代码，工作台 `StagePlayer.finished` 处理正常退出。独立运行时，工作区传 `--workspace <id>`，面板传 `--workspace arrangement --focus-panel <id>`，有源文件再传 `--project`。启动失败应留在场景并提示。进程行为参照 Godot [SceneTree.quit](https://docs.godotengine.org/en/stable/classes/class_scenetree.html#class-scenetree-method-quit) 和 [OS.create_process](https://docs.godotengine.org/en/stable/classes/class_os.html#class-os-method-create-process)。
- 工作台 [world.py](../../src/wubaiji/ui/shell/world.py) 的 `StageWorld.show_tool` 借用 Qt 停靠面板，关闭时还原。[工作区分派](../../src/wubaiji/ui/shell/_world_workspace.py) 和 [面板容器](../../src/wubaiji/ui/shell/_world_sheet.py) 负责聚焦。Qt 舞台未激活时，经典布局由工作台直接激活，面板由 DockHost 聚焦。下表的「Qt 舞台」列专指已激活的 StageWorld。

## 工作区

| 退出码 | ID | 工作区 | Qt 舞台 | 游戏内已有部分 | 缺口与下次验收 |
| --- | --- | --- | --- | --- | --- |
| 20 | `construction` | 3D 建造 | scene3d_objects | 沙盒摆放、吸附、阵列和撤销 | 从组件库建对象，核对对象树、属性、视口同步和撤销 |
| 21 | `arrangement` | 编曲与时间线 | timeline | 播放、原音轨、标记、循环、片段和效果投放 | 切节目、增删轨道，核对编程器及平面选区 |
| 22 | `control` | 控制接入与输出 | monitor | 当前设备预览读数 | 用模拟通道比对配接、组、协议配置和监视，保持离线 |
| 23 | `oarsmen` | 平面编排舞台 | oarsmen_stage | 仅跳转 | 编队预览，验证调度和时间线联动 |
| 24 | `quad` | 四分屏全能 | topview | 仅跳转 | 四区同时显示并切换选项卡，核对选择与布局恢复 |
| 25 | `minimal_studio` | 极简模式 | 切换极简页 | 编排内切换传统和极简布局，含创作、存储和时间线 | 核对跨页选区、效果覆盖、片段历史和返回传统布局时的状态 |

极简页映射见 [dock_host.py](../../src/wubaiji/ui/shell/dock_host.py) 的 `_MINIMAL_PANEL_SWAPS`。须分别复测 programmer → unified_studio、dispatch → scene_vault、timeline → minimal_timeline，以及视口、TopView、平面编排页切换。极简页不另占退出码。

## 面板

证据路径默认相对 [src/wubaiji/ui/panels/](../../src/wubaiji/ui/panels/)，`../shell/` 指同级工作台外壳。每行都要保留旧路由。「仅跳转」表示尚无对应的原生面板操作证据。「部分」仅指下列已定位的场景能力。

| 退出码 | ID | 工作台面板 | 实现证据 | 游戏内现状 | 缺口与下次验收 |
| --- | --- | --- | --- | --- | --- |
| 26 | `timeline` | 时间线 | `timeline/panel.py` | 部分，定位、标记、循环、移动、裁剪、调速、撤销 | 增删轨道，对比片段修改前后的采样与波形 |
| 27 | `topview` | TopView 视图 | `topview/panel.py` | 部分，底图、按序多选、布局、定位、草稿和坐标回传 | 核对非零安装高度、底图标定、跨页选序和新增草图点隔离 |
| 28 | `processor` | 关联器 Linker | `linker/panel.py` | 仅跳转 | 建立轨道关联及自映射，核对源和目标变化 |
| 29 | `viewer` | 独立三维视口 | `../shell/main_window.py` | 仅跳转 | 与 46 分别定位，验证独立视口及返回时的相机状态 |
| 30 | `programme` | 节目 | `programme/panel.py` | 仅跳转 | 新建、复制、改名、切换和删除节目，核对活动时间线 |
| 31 | `programmer` | 编程器 | `programmer/panel.py` | 部分，极简创作台提供快捷通道、宏与包络 | 比对完整通道层和分布，模拟预览再撤销 |
| 32 | `network` | 控制接入 | `network/network_panel.py` | 仅跳转 | 离线修改配置副本，核对域和协议，断言无外发 |
| 33 | `monitor` | 输出监视 | `network/monitor_panel.py` | 部分，选中设备的舞台采样 | 用模拟帧比对域、通道和零值，区分无采样与关灯 |
| 34 | `patch` | 配接 | `patch/panel.py` | 仅跳转 | 在内存副本中配地址，检查冲突和撤销 |
| 35 | `fixture_groups` | 设备组 | `patch/groups_panel.py` | 部分，平面可保存局部选区组 | 新建工程组、调整成员、联选与恢复 |
| 36 | `effects` | 效果预设库 | `effects/panel.py` | 仅跳转 | 检索预设、应用到选区并验证撤销 |
| 37 | `matrix` | 矩阵幻灯片 | `matrix/panel.py` | 仅跳转 | 编辑并切换帧，核对矩阵映射和播放 |
| 38 | `dispatch` | 调度台 | `dispatch/panel.py` | 部分，存储场景、触发格与总控预览 | 用模拟采样验证触发、追逐和混合是否反映到演出 |
| 39 | `clip_studio` | Clip 处理 | `clip_studio/panel.py` | 部分，起点、速度、淡入淡出与曲线微调 | 编辑媒体、逐通道参数和灯光跟踪，回看时间线 |
| 40 | `tutorial` | 教程与说明书 | `tutorial/panel.py` | 仅跳转 | 离线打开章节并从帮助返回原操作 |
| 41 | `route_animator` | 跑动编排 | `route/panel.py` | 仅跳转 | 单步、播放并烘焙至模拟时间线，禁用实时输出 |
| 42 | `audio_mod_draw` | 音频调制 Draw | `audio/audio_mod_draw.py` | 仅跳转 | 手绘调制曲线，核对采样点和撤销 |
| 43 | `audio_mod_editor` | 音频调制编辑 | `audio/audio_bridge_panel.py` | 仅跳转 | 选择离线音源并验证调制映射，单独关联音轨不计入 |
| 44 | `joystick` | 外接摇杆设备 | `joystick/__init__.py` | 仅跳转 | 注入合成轴值并核对录制和回放，无外设连接 |
| 45 | `ai_chat` | AI 助手 | `ai/assistant_panel.py` | 仅跳转 | 用本地模拟响应验证会话、取消与失败恢复 |
| 46 | `scene3d_view` | 场景三维视口 | `../shell/main_window.py` | 部分，舞台、相机、拾取 | 核对工程编辑变换、选择联动与预览一致性 |
| 47 | `scene3d_objects` | 三维对象 | `scene3d/objects_panel.py` | 部分，设备查找、选择与定位 | 核对完整对象树、多选、删除和恢复 |
| 48 | `scene3d_library` | 三维组件库 | `scene3d/library_panel.py` | 部分，沙盒组件摆放 | 逐类核对组件与工程实例，确保本地存档和工程隔离 |
| 49 | `scene3d_properties` | 三维属性 | `scene3d/properties_panel.py` | 部分，喷高和口径、设备信息和沙盒变换 | 验证工程组变换、锁定、旋转和撤销 |
| 50 | `oarsmen_stage` | 平面编排 Boat Oarsmen | `spatial/panel.py` | 仅跳转 | 改编队参数、播放、烘焙并核对目标片段 |
| 51 | `modifier_studio` | 信号修改器工坊 | `modifier/panel.py` | 仅跳转 | 编辑信号修改器并对照模拟输入、输出与重置 |
| 52 | `channel_controller` | 通道直接测试 | `patch/channel_controller.py` | 仅跳转，控制页可聚焦工作台的独立推杆组 | 用假混合器检查打开和重复聚焦不改值、翻页及全部释放 |

## 跨面板回归与接班

本轮 [现场制作](../../game/studio/production.gd) 由 studio14 实施。展开时默认取已选设备，有设备但未选中时浏览第一台。「上一台」「下一台」只改变浏览位置，「聚焦设备」才提交选择。「标记与循环」「舞台建造」连接现有场景工具。折叠、关闭或没有设备时应停止采样。以上对应 20、21、22、26、33、46–49 的部分流程，保留表内所有缺口。

1. **场景内工作。** 在公开演示上选择喷口、灯具和升降灯，播放、暂停、拖动后核对 [DeviceIndex.read 和 position](../../game/probe/device_index.gd) 以及 [原选择器](../../game/probe/inspect.gd)。打开、折叠、恢复和关闭工程面板，核对选择、时钟与相机。空设备、全零、缺采样分别验证。不得重复解析快照、创建第二个场景或逐帧扫描全部设备。
2. **工作台数据边界。** [Qt 工程栏](../../src/wubaiji/ui/shell/_world_engineering.py) 有对象、属性、俯视、配接、设备组、编程器、时间线、监视八个快捷入口。逐项核对 47、49、27、34、35、31、26、33。舞台的设备索引仅覆盖导出子集。保存状态、完整配接、组、物理输出域须有权威数据来源后再显示。[沙盒](../../game/sandbox/workshop.gd) 的摆放和撤销仅作用于本地场地。
3. **旧工程与退出。** 独立和联动两种入口分别遍历 33 个 ID，验证同名视口、极简模式、取消离开、工作台缺失、无源文件、中文带空格路径及异常退出。转换期间禁止重复启动。工程打开和音轨关联分开验证。未知退出码、崩溃不得触发聚焦或写入。
4. **改动交接。** 选择「送回工程」后，游戏写入交接文件。联动模式以 90 正常退出，工作台核对会话，交给 [godot_cues.py](../../src/wubaiji/infrastructure/godot_cues.py) 校验，成功后定位 21。独立模式须有有效源文件和配套工作台，通过 `--project` 和 `--stage-cues` 启动接收。无来源的独立演示不能直接送回。发送失败时游戏保留草稿。发送成功仅代表已交接，退出后若工作台工程已改变，接收端仍会拒绝合并。
5. **范围之外的回归。** 工作台菜单、快捷键、插件扩展、撤销栈、音视频资源、项目格式和离线控制核心还需逐命令验收。33 个固定入口只覆盖随包目录。游戏回归禁用实控和外部服务，保留工作台现有编辑入口。

## 一次送回包含哪些修改

从「平面」移动两台设备，再到「编排 → 极简」按选序画一个片段、放入场景效果。调整原片段速度、插入标记，在[喷口属性](../../game/probe/settings.gd)把喷高设为零，保留原口径。由 [commit_cues](../../game/stage.gd) 收集同一份改动。

- 原片段使用轨道和片段 ID。新增片段限已有可编辑 DMX 轨，工作台分配新 ID。[效果库](../../src/wubaiji/infrastructure/_godot_vault.py)合并增改与删除，保留未展示的原始数据。
- [平面位置](../../src/wubaiji/infrastructure/_godot_layout.py)按设备 ID 与索引行双重核对。只更新发生变化的水平轴，保留安装高度、未动轴精度与原始锚点。喷高、半径分别可省略。直径从毫米换算为米制半径后传输。零是显式值，没改的口径继续使用默认来源。
- 总体上限为 2 MiB，原片段编辑最多 4096 条，新增画笔或效果片段最多 256 条，坐标和喷口参数各最多 8192 条。工作台另校验轨道、选区、效果引用与容量。冲突或格式错误应整批拒绝。
- 接收时核验工程指纹，将上述内容连同[标记与循环](../../game/cues/editor.gd)作为一次可撤销命令应用到内存会话。无自动保存、无硬件输出。复核撤销与重做后再重新生成演出预览，游戏已载入的采样不会随工作台编辑自动替换。

## 可复核测试

在仓库根目录运行以下后台测试。它们覆盖目录生成、参数、分派、临时快照和标记交接。测试中的模拟窗口不能证明全部生产面板已在真实窗口中完成操作。

```powershell
.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -m unit -q tests/unit/test_stage_routes.py tests/unit/test_godot_stage_inbox.py
.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -m unit -q tests/unit/test_world_workspace.py tests/unit/test_godot_cues.py
.venv\Scripts\python.exe -B -m pytest -q -m unit tests/unit/test_stage_live_link.py tests/unit/test_godot_arrangement.py tests/unit/test_stage_layout_merge.py tests/unit/test_stage_vault_merge.py
godot --headless --audio-driver Dummy --path game --script "$PWD/tests/godot/test_stage_handoff.gd"
```

初版前两组分别通过 28 项和 13 项，本机记录为 `reports/round07/studio14/baseline-pytest.log` 与 `panel-map-tests.txt`。更新后的组合回归见[实测记录](GAME_PANEL_ACCEPTANCE.md#实测记录)。最后一条默认构造两台合成设备，不依赖外部工程或回传票据。可在脚本路径后追加 `-- --mute --linked --balanced --stage <预览文件>`，使用公开样例 `tests/fixtures/stage/bay_stage.dmxt` 导出的预览。该脚本在交接边界截取数据，检验未送出时的草稿保留。

Windows 隔离桌面另跑[实时路由](../../tests/ui/test_stage_live_routes_gui.py)和[窗口嵌入](../../tests/ui/test_stage_live_embed_gui.py)。单独运行[游戏端桥接脚本](../../tests/godot/test_stage_live_bridge.gd)只能核对无连接回退。完整面板编辑、动效、真实进程交接和旧工程兼容性仍需分项记录。

新增 [台账测试](../../tests/unit/test_studio_parity.py) 将本表与工作台的有序 ID、退出码及面板源码文件比对。变更目录时还要重新生成游戏内容并运行下列测试。

| 回归项 | 数据与断言 |
| --- | --- |
| [游戏端路由](../../tests/godot/test_studio_routes.gd) | 使用已生成的目录，核对所有启动参数，拦截外部进程和选文件对话框。覆盖分页、同名视口、取消、忙碌、中文路径与联动限制。 |
| [游戏端设备](../../tests/godot/test_studio_production.gd) | 合成空设备、无采样、零水压、黑灯、升降读数及循环。核实折叠和隐藏时的读取次数。 |
| [异步换工程](../../tests/godot/test_studio_transfer.gd) | 使用临时票据模拟失败、重复启动、取消、延迟关闭、保存受阻和重载失败。成功重载另用场景脚本验证。 |
| 现场交互 | 内置演示与三份本地只读演出片段。检查按钮命中、播放条、查找、聚焦、标记撤销重做、建造、净屏及切换过程。 |

三份游戏端测试均可用 Godot 4.8 加 `--headless --path game --script <测试文件绝对路径>` 执行。已有游戏内容目录时，可用以下命令只读比对本表、随包目录、注册表和工作台文件。若目录顺序发生变化，应先评估新旧工作台与游戏混用时的退出码兼容性。

```powershell
@'
import json, re
from pathlib import Path
from wubaiji.ui.shell._godot_player import studio_routes

doc = Path("docs/engineering/GODOT_STUDIO14_PARITY.md").read_text(encoding="utf8")
rows = [s.split("|") for s in doc.splitlines() if re.match(r"^\| \d+ \|", s)]
table = [(int(row[1]), row[2].strip(" `")) for row in rows]
catalog = json.loads(Path("game/content/studio.json").read_bytes())
assert len(table) == len({key for code, key in table})
assert table[-1] == (52, "channel_controller")
for source in (catalog, studio_routes()):
    assert table == [(entry["code"], entry["id"]) for entry in source]
panels = [row for row, entry in zip(rows, catalog, strict=True) if entry["group"] != "工作区"]
for row in panels:
    assert (Path("src/wubaiji/ui/panels") / row[4].strip(" `")).is_file(), row
print(f"PASS {len(table)} routes and {len(panels)} panel sources")
'@ | .venv\Scripts\python.exe -B -X utf8 -
```
