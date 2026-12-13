# 雾白纪 ULTRA · 舞台世界

## 开始演出

**从工作台启动。** 选「视图 → Godot 舞台」。工作台在后台读取当前会话的快照，未保存的编排也能预览。再次打开会返回现有舞台。Windows 支持把 Godot 窗口嵌入工作台。点「工作台」回到编辑区，点「返回舞台」恢复预览。工作台内容改变后会提示「旧预览」，关闭舞台再打开才能看到新内容。

**独立启动。** 运行 `StagePlayer/StagePlayer.exe`，默认使用随包的[多区数控喷泉秀](../../examples/to_the_moon_fountain.dmxt)。选「工程 → 打开工程」可在后台转换本机 DMXT。联动模式下请直接在工作台切换工程。两种入口都可以用「关联音轨」重连 WAV、OGG 或 MP3。独立播放器通过同级目录下的 `雾白纪ULTRA/雾白纪ULTRA.exe` 打开工作台和转换工程，部署时保留这两个目录的相对位置。

- 「星图」切换场地，灯港提供近岸夜间机位和商业街橱窗，天穹庭使用云海、浮岛和悬瀑。「自由存档」加载自有 GLB。
- 「观演」或 V 从活动设备区和水位推算视点，再按一次返回。Home 归位，Tab 切换演出区和全场。H 隐藏界面。建造时继续使用建造快捷键。
- 「建造」或 B 打开地形、配套景观和一体设备。自由布点、吸附、曲线、环形阵列、移动和撤销在当前场地的本地存档内生效。设备摆放暂不回写 DMXT 的地址和通道。
- 「编排」在传统和极简间切换，保留选区与片段历史。点「录制工作台」进入相应的编曲与时间线或极简模式。打开工作区不会改变轨道预备、录制和播放状态。完整录制仍由原工作台处理，录制前核对当前工程和播放位置。
- 「平面」多选已有设备后进入编排，画笔沿用设备顺序。片段微雕可批量改动时序、淡入淡出和速度。微雕页撤销整批片段，创作页撤销当前效果，存储台撤销效果库操作。只有三维点选后进入属性才能修改喷高与出水口径。
- 「工程」或 Ctrl+K 打开工作区与工具搜索。输入名称，用方向键选择，按 Enter 打开。「工程 → 控制 → 通道直接测试」打开工作台的独立推杆组。打开和重新聚焦不会改变通道值。手动推杆仍沿用工作台的测试层，验收时使用模拟混合器。
- F2 设置窗口尺寸、抗锯齿、缩放和效果。原生尺寸默认使用 SMAA，保留已有的 TAA 偏好。FSR 2 与原生时域滤镜互斥。Godot 路径没有启用 XeSS。
- F12 输出到系统图片目录下的 Wubaiji。单独渲染一个保持当前比例、最大 3840 × 2160 的视口，反射使用该视口一半的长和宽。PNG 是色调映射后的 SDR 图像。输出分辨率与窗口、显示器 HDR 能力相互独立。

## 工程菜单与送回工程

[随包目录](../../tools/stage_content.py)共 **33 个入口**。6 个工作区使用 20–25 号，原有 26 个面板使用 26–51 号。独立注册的「通道直接测试」追加为 52 号，ID 为 `channel_controller`。极简模式的统一效果创作台、效果存储台、极简时间线复用原面板位置。因此[逐面板验收](GAME_PANEL_ACCEPTANCE.md)统计 30 个页面，包含 27 个面板与 3 个极简替换页。完整编号及各端能力见[工作区交接清单](GODOT_STUDIO14_PARITY.md)。

游戏顶部「平面」「编排」直接在场景内编辑。经「工程」调用的工具由 Qt 提供。Windows [实时联动](../../src/wubaiji/ui/shell/_stage_link.py)建立后，游戏只发送工具 ID，工作台聚焦原控件。舞台布局有足够空间时，预览显示在面板上方。经典布局可在编辑后返回舞台。窗口嵌入失败时可独立显示。实时连接不可用时，联动播放器在确认离开后以对应编号退出，由原工作台接手。独立播放器会启动配套工作台。

「送回工程」单独传递标记、循环、片段、画笔、效果库、已有设备的平面坐标及喷口显示参数，单次最多 2 MiB。移动时保留安装高度，只改喷高时保留口径的原始来源。联动播放器写好修改文件后以 90 退出，工作台检查会话和工程指纹，再作为一次可撤销的命令合并。独立播放器需要有效的源工程及配套工作台。手动用 `--stage` 打开单独的 JSON 快照不会关联源文件。

工作台与游戏各有播放头、草稿和编辑历史。发送失败时游戏保留草稿。若工作台工程已改变，接收端会拒绝过期修改。请在工作台核对合并结果，自行保存工程并重新生成预览。播放器不会直接写入 DMXT 或启动设备输出。

## 从源码复现

使用项目 Python 3.13 环境、Git LFS 和 Godot 4.8 标准版。设置环境变量 `WUBAIJI_GODOT` 指向 Godot 可执行文件。Windows 导出另需匹配的模板。需要生成美术母版时使用 [Blender 制作流程](../../tools/asset_pipeline/blender/README.md)。灯港使用同目录的 `quay.py`，通过 `--out` 指定独立目录，`--masters` 指向另存的母版目录。

先在仓库根目录生成内容。修改工作区或面板目录后重新运行 `tools.stage_content`，使 `game/content/studio.json`、图标与工作台的注册信息一致。

```powershell
git lfs pull
.venv\Scripts\python.exe -m tools.stage_content
& $env:WUBAIJI_GODOT --headless --path game --import
```

按需要选择一种启动方式。源码版游戏调用仓库内的 `.venv/Scripts/pythonw.exe` 与 `main.py`。联动预览从工作台菜单进入，让工作台生成快照和回传票据。

```powershell
# 打开工作台和公开示例
.venv\Scripts\python.exe main.py --project ".\examples\to_the_moon_fountain.dmxt" --workspace arrangement

# 打开工作台，直接定位通道测试面板
.venv\Scripts\python.exe main.py --workspace control --focus-panel channel_controller

# 独立运行游戏
& $env:WUBAIJI_GODOT --path game
```

导出时在新的 StagePlayer 目录中使用 Windows Desktop 预设，并将 `game/content` 整个目录放在 EXE 和 PCK 旁。随包保留 [素材清单](../../assets/stage/NOTICE.md)、Godot 的 LICENSE 和 COPYRIGHT，以及字体、音乐和图标目录内的许可文件。发布包只包含公开演示工程。用户快照、素材路径、音轨和验收录像保留在本机。

## 验证工作台与游戏

无头测试覆盖目录、启动参数、编辑交接和游戏逻辑。脚本约定的 `--linked` 不提供真实回传票据，不能据此判断 Windows 窗口已成功嵌入。

```powershell
Get-ChildItem tests/godot -Filter 'test_*.gd' | ForEach-Object {
    $extra = @()
    if ($_.Name -like "test_score_*") { $extra = @("--", "--mute", "--linked", "--balanced") }
    & $env:WUBAIJI_GODOT --headless --audio-driver Dummy --path game --script $_.FullName @extra
    if ($LASTEXITCODE) { throw $_.Name }
}
.venv\Scripts\python.exe -m pytest tests/unit/test_blender_worlds.py tests/unit/test_stage_equipment.py -q
.venv\Scripts\python.exe -m pytest -m unit -q tests/unit/test_stage_routes.py tests/unit/test_stage_live_link.py tests/unit/test_studio_parity.py
```

窗口回归需在隔离 Windows 桌面中执行。设置 `WUBAIJI_GODOT` 并确认已生成内容。缺少此变量时，嵌入用例会跳过。

```powershell
$env:QT_QPA_PLATFORM = "windows"
.venv\Scripts\python.exe -m pytest -m gui -q tests/ui/test_stage_live_routes_gui.py tests/ui/test_stage_live_embed_gui.py
```

[独立入口测试](../../tests/godot/test_studio_routes.gd)触发菜单按钮信号并拦截外部启动，逐项核对命令参数。在隔离 Windows 桌面验证联动时，使用模拟工程和真实 Godot 子进程。以下结果只覆盖联动相关用例。

| 范围 | 本机验证结果 |
| --- | --- |
| [工作台聚焦](../../tests/ui/test_stage_live_routes_gui.py) | 6 项通过。从舞台和经典布局分别打开真实的「通道直接测试」面板，16 个推杆均可见，重复聚焦复用原控件，假混合器零调用。 |
| [Windows 窗口嵌入](../../tests/ui/test_stage_live_embed_gui.py) | 从舞台和经典布局分别启动的 2 项通过。每次按顺序接收全部 33 条请求，核对 25 个非视口面板的可见性和实际注册状态，包含「通道直接测试」。两个视口入口单独核对路由。重新打开复用原子进程，改变窗口尺寸后预览对齐，工作台修改后出现旧预览提示。关闭播放器后工作台保留未保存标记，模拟发送 0 帧。 |

[游戏端联动脚本](../../tests/godot/test_stage_live_bridge.gd)直接调用菜单分派函数，切换期间检查未提交的游戏标记仍在。它没有逐个模拟鼠标点击，也没有操作真实设备。窗口测试中的 30 FPS 上限用于控制测试负载，画质和实时性能另行测量。上述本机记录见 `reports/round04/stage-controller.log` 和 `reports/round04/r7-pytest25.log`。后者同轮另有 4 项失败，涉及 Clip 表头和气爆时序。

## 运行约束与实测方法

水柱和水珠共享 30 Hz 发射历史。机械转向平滑后用半精度纹理传给喷头、水流和随动灯，保留小角度变化。GPU 按原通道索引查压力、出射方向和当前灯色。喷头位置和光轴共用关节支点。仅对整个片段都无流量的通道省去喷流几何，灯光和机身继续存在。近景按空间分区筛出至多 16 个喷口，补充一批细水珠。近景光源池按最近三组已点亮设备的实际灯位分配聚光灯，最近一组开启阴影。远处按当前灯位、光轴、锥角与距离计算水滴受光。水面使用一个平面反射视口，复用场景与光源。高画质下，主视口保留全部采样，反射视口只绘制水柱和每五个弹道采样中的一个。流体是弹道、体积近似与光学着色的组合。鸭嘴和凤凰头独立第三轴尚未接入。

验收必须同时拍摄近场出水口、低机位全喷程和全场。逐项检查关阀、关灯、回落和镜头移动时的拖尾。分别记录显示窗口、GPU 内部渲染尺寸、帧耗时中位数和第 95 百分位。测实时性能时关闭逐帧截图。固定步长输出的录像用于检查构图与运动，不用来宣称实时帧率。地形遮挡测试从相机向灯位、喷口与峰值采样，水下锚点抬至水面上方作为探测点。静态射线无法判断所有运动交叠。

## 美术与工程参考

- [OASE 45076](https://www.oase-professional.com/en/family/product/p/45076-multi-directional-drive-xl-2d-dmx-02-int.html) 作为未指定型号的二维喷头外形参考。按主体尺寸和原工程出水口对位，[OASE 灯组](https://www.oase.com/en/fountain-technology/led-modul-mdd-xl-2d-dmx02-int)采用环绕喷头的三联 RGBW 布局，预览选用 31° 全角。明确标为框架随动的设备保留框架结构，固定安装不随喷头转向。工程显式型号优先。
- 灯港的花坛由 Blender 模型定位，近远景树木共用建造栏的树皮和枝叶资源。五类建筑表面的顶点色第四分量保存局部天空可见度，直接光仍由实时灯光决定。无贴图石材的法线扰动参考 [Mikkelsen 的曲面梯度方法](https://docs.unrealengine.com/4.27/Attachments/RenderingAndGraphics/Materials/BumpMappingWithoutTangentSpace/mm_sfgrad_bump.pdf)。
- [华信双轴](https://huaxinfountain.com/zh/fountain-products/motion-controlled-jet-systems/multi-directional-drive-2d/)、[江苏恒源](https://patents.google.com/patent/CN209715542U/zh)、[杭州摇头龙](https://patents.google.com/patent/CN107377288A/zh) 与 [启源达](https://patents.google.com/patent/CN111229529A/zh) 用于了解外形和运动关系，未复制厂商模型。工程尺寸和内部结构需以设备资料为准。
- [GPU Gems 水面模拟](https://developer.nvidia.com/gpugems/gpugems/part-i-natural-effects/chapter-1-effective-water-simulation-physical-models) 用于分离几何波浪和法线细节。[Godot 抗锯齿](https://docs.godotengine.org/en/stable/tutorials/3d/3d_antialiasing.html) 和 [环境与后处理](https://docs.godotengine.org/en/stable/tutorials/3d/environment_and_post_processing.html) 用于滤镜和辉光选型。
- [城市天际线道路工具](https://www.paradoxinteractive.com/games/cities-skylines-ii/features/road-tools) 和 [Factorio 快捷栏](https://wiki.factorio.com/Quickbar) 用于研究曲线输入、吸附和分类。星图、设备、场地与 HUD 使用项目自有资产和独立实现。
