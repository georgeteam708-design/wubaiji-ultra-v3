# 舞台世界 · 从空水域开始

打开雾白纪，在原生三维星系中左键拖动环绕，滚轮拉近或拉远，点击星球或用方向键选择，双击或按 Enter 着陆。右上角「选项」提供舞台画质、光影与水景、声音与动效。进入工程模式后，常用状态集中到侧栏，时间线、建造工具和项目文档继续沿用当前会话。

## 先给喷泉留位置

五张内置地图都在舞台原点周围留出至少 75 米半径的建造空间。第六颗星球「自由存档」可从空白场地开始，也能直接导入自己的模型。星球、岛岸、背坡和远山均由原生引擎加载三维网格。水波、倒影、照明和天气实时变化，瀑布与熔岩使用静态造型。

| 星球 | 适合先观察的细节 |
| --- | --- |
| 潮汐原 | 暖色落日下的水柱轮廓和拱门中轴 |
| 浮云海 | 明亮天空下的屏幕、投影面和喷头间距 |
| 极光湾 | 夜场的发光强度、晶体与背景分离度 |
| 森屿庭 | 林冠、石拱和湖岸之间的层次 |
| 熔星环 | 暗色火山下的高亮颜色与倒影 |
| 自由存档 | 去掉内置远景，在当前工程导入或重连本地场景 |

切换地图保留当前布置。新建完全空白的作品可先点「工程 → 新建工程」。地图预览不改文档，确认后可一次撤销。工程只记录地图编号和笔刷模型种类。自带远景锁定，用户模型仍可单独编辑。迁移工程时请一起保留自己的外部文件。

## 在同一个视口里建造

1. 点「镜头 → 喷泉建造视角」俯看水面。底栏中「设备库」汇集工程配置与内置水型，可按设备名、编号、来源筛选。可自由连续点放，也可从直线、圆环、圆弧、镜像或坐标录入开始。切到「随绘」可按住拖动，也可松开后逐点续画。按数量或间距预览整条路线，确认后整笔可撤销。网格吸附可关，坐标单位为米。
2. 用「舞台」添加投影机、LED 冰屏、弧形水幕、补光或导入模型。自由放置且不吸附时，前三项在光标下显示原生线框。需要工程参数时，可从「建造」菜单调出对象和属性面板。
3. 「地形」里点「俯看」，从池区外围开始拖动。地块有三种高度，水面会替换扫过的地块与建筑。房屋、树和村庄自动补地基。村庄围绕钟塔排列房屋与林木。桥梁连接同高两岸，跨度 7 至 28 米。擦除只影响画笔生成的景物。
4. 画笔按六边形地块衔接，独立于设备的自由坐标。默认保留中心 12 米半径，可选 24 米、40 米或关闭。中心留白关闭后，画笔仍会跳过已有设备中心所在格。该辅助规则只识别落格点，不检测喷射轨迹或导入模型边界。
5. 默认松开左键落笔。关闭「松开落笔」可先看预览，再按 Enter 或点「确认落笔」。右键取消，Ctrl+Z 整笔撤销。每笔最多 96 格，每个工程最多 768 个画笔组件。景观水面用独立材质，工程水位由三维环境设置管理。
6. 选「编排 → 时间线」进入[音乐编排](CREATIVE_WORKFLOWS.md)。打开时间线或调度台，点「同屏」后可把调度场景直接拖入时间线。两种布局复用同一文档、播放时钟、撤销记录与设备输出。舞台世界同样可以操作真实演出。选图时屏蔽播放与录制，播放或暂停时默认 Esc 优先停止，空闲时逐层退出编辑。

天气菜单提供晴日、流云、阵雨、薄雾和飞雪。切换时云量、降水和表面湿润度错开变化，约 1.5 秒后停止过渡更新。选择「地图原貌」、切图或返回工作台可恢复环境。天气预览不写入工程。「音乐」可以切换工程音源，「控制」提供灯光和通道关联器入口。

菜单配乐在选星时随机播放三段 [Scott Buckley 的氛围音乐](../../assets/ui_mode_audio/Ambient/NOTICE.md)。同一轮每段只播放一次，下一轮开头也会避开刚播过的曲目。打开选项或切换星球不重启音乐。着陆时配乐淡出，工程播放、暂停或窗口失去前台状态时停止输出。菜单音乐不写入工程、音频分析或离线导出。

## 片段与字体

- 时间线的 Clip 显示包络、淡入淡出和控制点。跨轨拖动时可以对照原位置和目标位置，按 Esc 取消。缩略图对录制数据和轨迹做有限采样，极短的脉冲请在编辑器里核对。预览采样不改变播放数据。
- 打开片段编辑器可查看保持、分组、灯跟踪、电机和泵设置。「效果与视觉媒体」可以逐项切换后处理、解绑媒体并撤销。切换预设时保留列表位置。
- 优先使用本机的汉仪文黑 85W。没有匹配字形时，正文使用随包分发的[寒蝉圆黑体](https://github.com/Warren2060/ChillRoundGothic) Medium，标题使用 Bold。用 `python -m tools.debug.diag_doctor --brand-fonts` 核对本机字体。发行包不含汉仪字库。

## 画面检查

从默认视点、靠近地标、越过山脊和反向观察四个角度检查场景。默认镜头要看清喷泉和场地关系。近景用来查验石壁拉伸、构件悬空和水面接缝。反向镜头要能看到背坡。动态检查时观察细小树枝、反射、高光与远处纹理有无闪烁。性能记录应分开标明首次载入、持续渲染和同步截图读回。

- 用 `python -m tools.generate_worlds --out assets/worlds` 离线生成场地。五个场地默认使用写实模式。每张地图内嵌一组 [Poly Haven 贴图](../../tools/asset_pipeline/terrain/NOTICE.md)。UV 接缝拆点保留法线与水线着色。地形、树木和建筑在导出时用体素估算接触遮蔽，结果写入顶点色。移动这些静态网格后需要重新烘焙。玩家后来放入的设备使用实时阴影。
- 导入的 glTF 材质遵循 [Khronos 对遮蔽与金属粗糙度贴图的定义](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html#additional-textures-occlusion)。底色按 sRGB 解码，法线和材质数据按线性值读取。共享数据图的红、绿、蓝通道分别控制间接光遮蔽、粗糙度、金属度。当前顶点格式支持一组 UV 和一个材质数据图槽。AO 与 MR 分图时优先使用 MR，UV 或变换不兼容的贴图会跳过。防止同图不同用途共用错误的 mip，见 `test_dx12_scene_mips.cpp`。
- 只有大场景启用双层太阳阴影。共用 2048 × 1024 深度图，左侧覆盖设备，右侧覆盖周边景观，远近共用一次裁剪。性能模式和轨道视图只绘制左侧。参考 [Direct3D 阴影贴图稳定性](https://learn.microsoft.com/en-us/windows/win32/dxtecharts/common-techniques-to-improve-shadow-depth-maps)与 [UE 体积雾](https://dev.epicgames.com/documentation/en-us/unreal-engine/volumetric-fog-in-unreal-engine)，低雾按六个位置估算阳光可见度，夜间和性能模式跳过。接触遮蔽参考 [XeGTAO](https://github.com/GameTechDev/XeGTAO) 的深度处理思路，用更接近当前表面的相邻像素重建法线。
- 开启辉光时，带天空的写实透视视口复用五级半精度贴图的透明通道，逐级过滤对数亮度。用局部与宽域亮度的差异调整暗部和细节，遇到高反差的天际线减弱调整。低角度太阳在画面附近时，根据深度遮挡采样天空亮度。关闭辉光、启用现场性能模式或进入无天空检查视图时跳过这组效果。参照 [UE 局部曝光](https://dev.epicgames.com/documentation/en-us/unreal-engine/auto-exposure-in-unreal-engine) 和[光束遮挡](https://dev.epicgames.com/documentation/en-us/unreal-engine/light-shafts-in-unreal-engine)。这条路径没有增加常驻纹理。
- 用 `tests/contract/test_native_scene_cutout.py` 比较 127 和 128 盏灯下同一镂空模型。密集场景的深度预通道必须绑定实际透明遮罩，避免背后的几何消失。类别显隐独立于姿态版本号，方向光、各灯具与投影深度图分别记录参与遮挡的类别。
- 熔岩使用 [KHR_materials_emissive_strength](https://github.com/KhronosGroup/glTF/tree/main/extensions/2.0/Khronos/KHR_materials_emissive_strength) 区分发光核心和冷却表层。高亮扩散来自屏幕泛光，不能替代真实间接照明。
- 静态贴图在解码阶段生成逐级缩小的贴图。颜色以线性亮度滤波，法线过滤后重新归一。水面和岸景使用同一套高度雾，阴影采样位置跟随光源空间。截图在交换链提交当前画面前按需读取。
- 写实模式将天空、地平线和下半球漫反射与太阳直射阴影分开计算，保留夜场仅灯光模式。AgX 暗部采用连续曲线，避免压掉单个颜色通道。用熔星环检查背光岩壁、穹顶肋条和熔流分支。参考 [UE 的天空光照](https://dev.epicgames.com/documentation/en-us/unreal-engine/sky-lights-in-unreal-engine)与 [Blender 色彩管理](https://docs.blender.org/manual/en/latest/render/color_management.html)。
- 构图和光照对照 [Guerrilla 水体演讲](https://advances.realtimerendering.com/s2022/SIGGRAPH2022-Advances-Water-Malan.pdf)、[CD PROJEKT RED 的环境扫描流程](https://www.realityscan.com/spotlights/how-cd-projekt-red-used-realityscan-to-create-the-witcher-4-unreal-engine-5-tech-demo)和 [Blender Studio 的布景与灯光分解](https://studio.blender.org/blog/sprite-fright-workflow-lighting-set-dressing/)。技术参考包括 [Blender 的色彩管理配置](https://github.com/blender/blender/blob/19b49268ac05cb5f3acdecb16927c0342a6836f8/release/datafiles/colormanagement/config.ocio)、[DirectX 纹理缩小示例](https://github.com/microsoft/DirectX-Graphics-Samples/blob/f07dd946f12850a735847a3eff51e1245a2327aa/MiniEngine/Core/Shaders/GenerateMipsGammaCS.hlsl)与 [Castaño 的阴影过滤分析](https://www.ludicon.com/castano/blog/articles/shadow-mapping-summary-part-1/)。

## 技术选择与参考

保留已有 C++20 / [Direct3D 12](https://learn.microsoft.com/en-us/windows/win32/direct3d12/direct3d-12-graphics) 视口。PySide6 承载工作台和舞台工具。Rust 负责既有原生时间线。对照了 [Godot GDExtension](https://docs.godotengine.org/en/stable/tutorials/scripting/cpp/gdextension_cpp_example.html) 与 [Unity Windows 集成](https://docs.unity3d.com/cn/2023.2/Manual/UnityasaLibrary-Windows.html)。这个项目已经有可复用的原生窗口、相机、模型缓存和演出同步链路，保留单一渲染会话可以直接复用上述资源。

编辑规划在 [landscape.py](../../src/wubaiji/application/landscape.py)，场景快照在 [scene_snapshot.py](../../src/wubaiji/infrastructure/scene_snapshot.py)。拖动时按地块合并输入，预览复用已有场景提交队列，设备位置索引按数据引用失效。模型由 [地貌生成器](../../tools/generate_worlds.py) 与 [画笔模型生成器](../../tools/generate_landscape.py) 生成，测试会重建并逐字节对比。

交互设计参考 [Besiege](https://store.steampowered.com/app/346010/Besiege/) 的组件建造、[Factorio 快捷栏](https://wiki.factorio.com/Quickbar) 的选取方式、[Tiny Glade](https://store.steampowered.com/app/2198150/Tiny_Glade/) 的笔画构造、[Townscaper](https://store.steampowered.com/app/1291340/Townscaper/) 的小岛组合和 [Godot GridMap](https://docs.godotengine.org/en/stable/tutorials/3d/using_gridmaps.html) 的模块化放置。天空层次参考 [Unreal Sky Atmosphere](https://dev.epicgames.com/documentation/en-us/unreal-engine/sky-atmosphere-component-in-unreal-engine)。这些参考仅用于设计研究，未引入游戏资源、代码或引擎运行库。字体与声音许可见 [LICENSES.md](../../LICENSES.md)。
