# 雾白纪 ULTRA · 舞台世界

## 开始演出

在工程端「视图 → Godot 舞台」打开当前会话的预览。工程端在后台从当前文档快照生成演出数据，未保存的编排也能预览。直接运行 StagePlayer.exe 时使用随包的公开工程，可以从「工程」进入现有工作区。两个程序的安装目录应处在同一级。

- 「星图」切换场地，灯港提供近岸夜间机位和商业街橱窗，天穹庭使用云海、浮岛和悬瀑。「自由存档」加载自有 GLB。
- 「观演」或 V 从活动设备区和水位推算视点，再按一次返回。Home 归位，Tab 切换演出区和全场。H 隐藏界面。建造时继续使用建造快捷键。
- 「建造」或 B 打开地形、配套景观和一体设备。自由布点、吸附、曲线、环形阵列、移动和撤销在当前场地的本地存档内生效。设备摆放暂不回写 DMXT 的地址和通道。
- 「工程」按工程端注册表定位 6 个工作区和 26 个面板。完整编排仍由 Qt 负责。修改标记和循环区间后，桥接层校验文档和时间范围，通过可撤销命令回写。灯光、喷流和电机的预览平滑不修改原数据。预览器不启动设备输出。
- F2 设置窗口尺寸、抗锯齿、缩放和效果。原生尺寸默认使用 SMAA，保留已有的 TAA 偏好。FSR 2 与原生时域滤镜互斥。Godot 路径没有启用 XeSS。
- F12 输出到系统图片目录下的 Wubaiji。单独渲染一个保持当前比例、最大 3840 × 2160 的视口，反射使用该视口一半的长和宽。PNG 是色调映射后的 SDR 图像。输出分辨率与窗口、显示器 HDR 能力相互独立。

## 从源码复现

使用 Python 3.13 环境、Git LFS 文件和 Godot 4.8 标准版及匹配的 Windows 导出模板。设置环境变量 WUBAIJI_GODOT 指向 Godot 可执行文件。需要生成美术母版时使用 [Blender 制作流程](../../tools/asset_pipeline/blender/README.md)。灯港使用同目录的 quay.py，通过 --out 指定独立目录，--masters 指向另存的母版目录。

```powershell
git lfs pull
.venv\Scripts\python.exe -m tools.stage_content
& $env:WUBAIJI_GODOT --headless --path game --import
Get-ChildItem tests/godot -Filter 'test_*.gd' | ForEach-Object {
    & $env:WUBAIJI_GODOT --headless --path game --script $_.FullName
    if ($LASTEXITCODE) { throw $_.Name }
}
.venv\Scripts\python.exe -m pytest tests/unit/test_blender_worlds.py tests/unit/test_stage_equipment.py -q
```

导出时在新的 StagePlayer 目录中使用 Windows Desktop 预设，并将 game/content 整个目录放在 EXE 和 PCK 旁。随包保留 [素材清单](../../assets/stage/NOTICE.md)、Godot 的 LICENSE 和 COPYRIGHT，以及字体、音乐和图标目录内的许可文件。发布包只包含公开演示工程。用户快照、素材路径、音轨和验收录像保留在本机。

## 运行约束与实测方法

水柱和水珠共享 30 Hz 发射历史。机械转向平滑后用半精度纹理传给喷头、水流和随动灯，保留小角度变化。GPU 按原通道索引查压力、出射方向和当前灯色。喷头位置和光轴共用关节支点。仅对整个片段都无流量的通道省去喷流几何，灯光和机身继续存在。近景按空间分区筛出至多 16 个喷口，补充一批细水珠。最近三套设备可分配四盏随动聚光灯，其余设备按光锥和发射历史计算受光。水面使用一个平面反射视口，复用场景与光源。高画质下，主视口保留全部采样，反射视口只绘制水柱和每五个弹道采样中的一个。流体是弹道、体积近似与光学着色的组合。鸭嘴和凤凰头独立第三轴尚未接入。

验收必须同时拍摄近场出水口、低机位全喷程和全场。逐项检查关阀、关灯、回落和镜头移动时的拖尾。分别记录显示窗口、GPU 内部渲染尺寸、帧耗时中位数和第 95 百分位。测实时性能时关闭逐帧截图。固定步长输出的录像用于检查构图与运动，不用来宣称实时帧率。地形遮挡测试从相机向灯位、喷口与峰值采样，水下锚点抬至水面上方作为探测点。静态射线无法判断所有运动交叠。

## 美术与工程参考

- [OASE 45076](https://www.oase-professional.com/en/family/product/p/45076-multi-directional-drive-xl-2d-dmx-02-int.html) 作为未指定型号的二维喷头外形参考。按主体尺寸和原工程出水口对位，双泵和随动四灯为项目自定组合。显式指定的原型号优先。
- [华信双轴](https://huaxinfountain.com/zh/fountain-products/motion-controlled-jet-systems/multi-directional-drive-2d/)、[江苏恒源](https://patents.google.com/patent/CN209715542U/zh)、[杭州摇头龙](https://patents.google.com/patent/CN107377288A/zh) 与 [启源达](https://patents.google.com/patent/CN111229529A/zh) 用于了解外形和运动关系，未复制厂商模型。工程尺寸和内部结构需以设备资料为准。
- [GPU Gems 水面模拟](https://developer.nvidia.com/gpugems/gpugems/part-i-natural-effects/chapter-1-effective-water-simulation-physical-models) 用于分离几何波浪和法线细节。[Godot 抗锯齿](https://docs.godotengine.org/en/stable/tutorials/3d/3d_antialiasing.html) 和 [环境与后处理](https://docs.godotengine.org/en/stable/tutorials/3d/environment_and_post_processing.html) 用于滤镜和辉光选型。
- [城市天际线道路工具](https://www.paradoxinteractive.com/games/cities-skylines-ii/features/road-tools) 和 [Factorio 快捷栏](https://wiki.factorio.com/Quickbar) 用于研究曲线输入、吸附和分类。星图、设备、场地与 HUD 使用项目自有资产和独立实现。
