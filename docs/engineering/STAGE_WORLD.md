# 舞台世界 · 从空水域开始

打开雾白纪，选一颗星球，在实时水面上看一眼镜头和光线。选「进入舞台世界」确认地图。选「工程工作台」可回到停靠面板。命令行显式传入 `--workspace` 或 `--ui-mode` 时沿用工程入口。

## 先给喷泉留位置

五张内置地图都在舞台原点周围留出至少 75 米半径的建造空间。选图图标使用两张原创插画图集。窗口里的实际场景由原生引擎加载 GLB，水波、倒影、照明和天气仍在实时运行。外围建筑、瀑布和熔岩模型是静态造型。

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

1. 点「镜头 → 喷泉建造视角」俯看水面。底栏中「设备库」汇集工程配置与内置水型，可按设备名、编号、来源筛选。可自由连续点放，也可从直线、圆环、圆弧、镜像或坐标录入开始。网格吸附可关，坐标单位为米。
2. 用「舞台」添加投影机、LED 冰屏、弧形水幕、补光或导入模型。自由放置且不吸附时，前三项在光标下显示原生线框。需要工程参数时，可从「建造」菜单调出对象和属性面板。
3. 「地形」里点「俯看」，从池区外围开始拖动。地块有三种高度，水面会替换扫过的地块与建筑。房屋、树和村庄自动补地基。村庄围绕钟塔排列房屋与林木。桥梁连接同高两岸，跨度 7 至 28 米。擦除只影响画笔生成的景物。
4. 画笔按六边形地块衔接，独立于设备的自由坐标。默认保留中心 12 米半径，可选 24 米、40 米或关闭。中心留白关闭后，画笔仍会跳过已有设备中心所在格。该辅助规则只识别落格点，不检测喷射轨迹或导入模型边界。
5. 默认松开左键落笔。关闭「松开落笔」可先看预览，再按 Enter 或点「确认落笔」。右键取消，Ctrl+Z 整笔撤销。每笔最多 96 格，每个工程最多 768 个画笔组件。景观水面用独立材质，工程水位由三维环境设置管理。
6. 选「编排 → 时间线」进入[音乐编排](CREATIVE_WORKFLOWS.md)。舞台和工作台复用同一文档、播放时钟、撤销记录与设备输出。舞台世界同样可以操作真实演出。选图时屏蔽播放与录制，播放或暂停时默认 Esc 优先停止，空闲时逐层退出编辑。

天气菜单提供晴日、流云、阵雨、薄雾和飞雪。切换时云量、降水和表面湿润度错开变化，约 1.5 秒后停止过渡更新。选择「地图原貌」、切图或返回工作台可恢复环境。天气预览不写入工程。设置里的模式切换与舞台音效默认关闭。

## 技术选择与参考

保留已有 C++20 / [Direct3D 12](https://learn.microsoft.com/en-us/windows/win32/direct3d12/direct3d-12-graphics) 视口。PySide6 承载工作台和舞台工具。Rust 负责既有原生时间线。对照了 [Godot GDExtension](https://docs.godotengine.org/en/stable/tutorials/scripting/cpp/gdextension_cpp_example.html) 与 [Unity Windows 集成](https://docs.unity3d.com/cn/2023.2/Manual/UnityasaLibrary-Windows.html)。这个项目已经有可复用的原生窗口、相机、模型缓存和演出同步链路，保留单一渲染会话可以直接复用上述资源。

编辑规划在 [landscape.py](../../src/wubaiji/application/landscape.py)，场景快照在 [scene_snapshot.py](../../src/wubaiji/infrastructure/scene_snapshot.py)。拖动时按地块合并输入，预览复用已有场景提交队列，设备位置索引按数据引用失效。模型由 [地貌生成器](../../tools/generate_worlds.py) 与 [画笔模型生成器](../../tools/generate_landscape.py) 生成，测试会重建并逐字节对比。

交互设计参考 [Besiege](https://store.steampowered.com/app/346010/Besiege/) 的组件建造、[Factorio 快捷栏](https://wiki.factorio.com/Quickbar) 的选取方式、[Tiny Glade](https://store.steampowered.com/app/2198150/Tiny_Glade/) 的笔画构造、[Townscaper](https://store.steampowered.com/app/1291340/Townscaper/) 的小岛组合和 [Godot GridMap](https://docs.godotengine.org/en/stable/tutorials/3d/using_gridmaps.html) 的模块化放置。天空层次参考 [Unreal Sky Atmosphere](https://dev.epicgames.com/documentation/en-us/unreal-engine/sky-atmosphere-component-in-unreal-engine)。这些参考仅用于设计研究，未引入游戏资源、代码或引擎运行库。字体与声音许可见 [LICENSES.md](../../LICENSES.md)。
