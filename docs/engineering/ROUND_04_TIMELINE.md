# 第四轮巡检 · 从时间线到三维排练

基于 `115e0ac`，2026-12-12。先打通音频分析、标尺、轨道网格和磁吸，再按同一套镜头评估三种 3D 风格。检查中扩大了修复范围，涉及节目数据保留、音频切换和 3D 场景同步。保留原工程格式、混音、设备输出和着色器。

## 视觉诊断与目标

对照 [氛围乐谱](../media/timeline_atmosphere_score.webp)、[极简工作台](../media/minimal_ai_studio.webp)、[四角混合板](../media/dispatch_blend_pad.webp) 和当前至冬工程的 Windows 实拍。暖白纸面已能区分轨道，橙色同时承担选中、播放和多个操作提示。窄标尺里应把最连续的橙线留给播放头，避免用整块高饱和色承载小字。

- [Ableton 编曲视图中的定位点与循环区](https://www.ableton.com/en/live-manual/12/arrangement-view/)把精确位置交给左端锚点，名称沿时间方向排布。保留本项目的暖白底和用户标记色，改用深色文字、浅色衬底和窄色签。相邻标记给文字划定右边界，空间不足只留锚点。循环区保留蓝色端点，拍点、秒数和段落线分层，缩远后优先读出小节。
- [Qt 字体度量](https://doc.qt.io/qt-6/qfontmetrics.html)用于中英文省略，[QPainter](https://doc.qt.io/qt-6/qpainter.html)用于批量画线。沿用项目现有秒刻度级距。参考 [Python bisect 的区间查询](https://docs.python.org/3/library/bisect.html)分离精确时间索引和可见刻度，缩放只影响展示，不降低吸附精度。

## 可复现的检查点

1. 音频面板的 `apply_analyzed_features` 发布 `audio.features_ready`，已打开的时间线仅订阅 `audio.beat_grid` 和 `audio.structure_events`。发送起拍 0.125 秒、间距 0.5 秒的分析结果，检查两处网格、段落线、吸附和音频时长能否同时更新。
2. 标尺和画布各自扫描整首节拍、重建强拍集合。拖动还会枚举所有拍点。以 120 BPM 的三小时序列压测，目标是只在输入发生变化时建立索引，绘制工作量随可见宽度变化。两处应共用同一投影，不增加计时器。
3. 在 60 像素/秒下放置 11.0 秒和 11.1 秒两个标记。原来两段文字重叠，点中后者也会拖动前者。检查精确命中、跨越、撤销、删除中的拖动，以及缩远到 9 像素/秒后的可读性。

## 3D 观察与下一轮预算

| 现有画面 | 参考观察 | 下轮验证方向 |
| --- | --- | --- |
| [幻想写实](../media/classic_3d_fantasy.webp)中部分水柱在逆光亮云前几乎消失 | [白昼喷泉实拍](https://dynamic-media-cdn.tripadvisor.com/media/photo-o/1a/54/ef/c2/bellagio-fountain-show.jpg?h=-1&s=1&w=1200)中水芯连续，飞沫向外变薄，落水处有局部白沫 | 在相同视角下分别检查水芯、薄雾和水面接触区的亮度衰减，避免用统一增亮压平层次 |
| [图形模式](../media/stylized_2d_plan.webp)中剪影清楚，水面细碎亮点仍多 | [川濑巴水的落日海浪](https://www.articelli.de/products/wellen-bei-sonnenuntergang-1933)以成片冷暖色分出远近，亮边集中在波峰 | 先试水面分色和连续边线，检查缩小后的轮廓及运动中亮点闪烁 |
| [绘景笔触](../media/stylized_npr_kuwahara.webp)中白色喷柱和亮地平线相融 | [晴空海面绘景](https://motionbgs.com/endless-summer-horizon)在亮云内部仍有冷色阴面，近水比远水更深 | 比较云底冷色、天水边界和水柱高光，分别关闭与开启笔触检查细线保留 |

沿用引擎已有的大气查找表、云图时域复用、水粒子预算和视锥裁剪。技术参考包括 [Takram three-geospatial](https://github.com/takram-design-engineering/three-geospatial)（MIT）、[Filament](https://github.com/google/filament)（Apache-2.0）和 [Kyprianidis 等的各向异性 Kuwahara](https://www.kyprianidis.com/p/gpupro/)。以上资料只作对照，未引入第三方素材、实现或新依赖。

本机 Arc B390，`dx12_perf_bench`，1,536 设备，1920 × 1080 原生分辨率，关闭帧生成。夜景 GPU 中位 15.48 ms，P95 19.80 ms。30 帧分项均值中，镜面与阴影 5.81 ms，主体模型 5.07 ms，水与特效 2.69 ms，其中水滴 2.58 ms。日间写实、绘景和绘景加笔触的分项均值之和分别为 15.94、15.77、15.94 ms。合成场景只作定位依据，不能代替至冬工程实测。

60 Hz 每帧预算约 16.67 ms，夜景尾帧已超出。下一轮先复测镜面与阴影、主体批次和水滴重叠绘制。以同机、同镜头、同时间点、同超分状态做交替采样，要求中位数与 P95 均无可复现的退化。保留 40 Hz 输出的独立 25 ms 周期。任何着色器变更前后均需实拍、按模式对比、校验着色器清单及双配置 CTest。

## 真实工程的阻断问题

至冬工程包含 4,889 个设备，但主窗口配置命令只传域号，原生引擎查询返回 0 个设备。先恢复设备、水路、朝向和标定，再做光照比较。沿用项目 WB3D 协议和自带设备定义，核对 [FlatBuffers 文档](https://flatbuffers.dev/languages/python/)、[Qt 线程池](https://doc.qt.io/qtforpython-6/PySide6/QtCore/QThreadPool.html)与[跨线程信号投递规则](https://doc.qt.io/qt-6/threads-qobject.html)。大工程采用后台构建、原生端后台串行提交，只保留一个待处理的新快照。检查快速切换、关闭、同数量设备中间项变化以及纯时间线编辑是否触发多余重建。

风格对照采用[原神的游戏画面](https://www.playstation.com/en-us/games/genshin-impact/)观察云层明暗分块和远景蓝紫色阶，采用[地平线 西之绝境](https://www.playstation.com/en-us/games/horizon-forbidden-west/)观察逆光剪影与雾层遮蔽。下一轮以水柱立体感、远山层次和地平线清晰度为重点。

## 辅助音符与本机模型

参考 [Ableton MIDI 编辑视图](https://www.ableton.com/en/live-manual/12/editing-midi/)和 [FL Studio 卷帘](https://www.image-line.com/fl-studio-learning/fl-studio-online-manual/html/pianoroll.htm)的音高行、时值条和弱化的辅助音符。卷帘与现有时间线共用秒轴。可框出一小节供本地模型解读，也可预览并保留起音标记。源音频保持不变，音量和力度均不能代替转录置信度。

[MuScriptor](https://github.com/muscriptor/muscriptor) 程序采用 MIT 许可，[Large 权重](https://huggingface.co/MuScriptor/muscriptor-large)采用 CC BY-NC 4.0，使用者需遵守模型卡的附加条件。仅对接已有的独立本机环境，仓库和安装包均不含模型或其权重。读取既有 MIDI 时按 [Mido 时间换算规则](https://mido.readthedocs.io/en/latest/files/midi.html)解释文件本身的速度变化。已导出的文件可能有额外起拍填充，请对照原声。

## 本轮复核结果

入口和安装边界见[创作工作流](CREATIVE_WORKFLOWS.md)。实测使用 Windows 独立桌面、Qt Windows 平台、Arc B390，本地工程使用模拟控制输出。以下均为指定条件下的观测值。

| 项目 | 改前或输入 | 改后与局限 |
| --- | --- | --- |
| 3D 配接 | 至冬工程的配置命令含 0 个设备 | 4,889 个设备、3,003 个水型，覆盖 35 个配接域。五个示例的设备数量均能对应。真实渲染端以固定镜头查看第 149 秒。 |
| 场景准备 | 后台编码后在主线程同步提交，单次事件处理最长 142.39 ms | 进一步将大工程原生提交移至线程池。三次无窗口配置总时长 213–235 ms，单次事件处理最长 28.73 ms。25 ms 精确定时器最长间隔 38.24 ms，仍有调度抖动。 |
| 节拍磁吸 | 至冬 30 轨叠加合成 21,600 拍，P50 为 2.6641 ms | 末次 0.0075 ms。按原始时间索引吸附，缩放后的稀疏刻度仅用于显示。 |
| 标尺与轨道 | 同一工程和长节拍，标尺与画布抓图 P50 分别为 1.3272 和 7.5998 ms | 末次 0.7952 和 6.6285 ms。逻辑像素 1,180 × 400，缩放 175%，预热 8 次，抓图各 60 次，磁吸 120 次。抓图耗时不代表播放帧率。 |
| 空间编排 | 至冬只选末台，关闭实时推送，单步均值 1.423 ms | 复用设备与坐标索引后为 0.012 ms。预热后三组各 40 次取最低均值。 |
| 卷帘与 MIDI | 独立环境读取四音 MIDI，另用合成 192 音符测量重绘 | MIDI 读取 0.22 s，卷帘缓存抓图 P50 / P95 为 0.50 / 0.71 ms，平移为 2.45 / 3.46 ms。 |
| 音频转录 | 自制四秒、四组三和弦，Intel XPU | 首次 36.27 s，其中模型生成 7.51 s，识别 9 / 12 音，漏了开头三个音。没有返回置信度。 |
| 本机音乐解读 | 8 个合成音，Qwen4 35B-A3B UD-Q4_K_M，CPU 3 线程 | 冷校验 20.25 s，再校验 13 ms，服务启动到完成 62.13 s。识别 2 秒处的音高峰值，工作集峰值约 9 GiB。未测试 Q5。 |

本轮未发送现场 DMX。原生窗口重建期间出现过一次 XeSS 帧生成预览回退。程序冻结仅做了转录子进程的独立目录包验证。

原生验证参考 [DXGI 缓冲区重建](https://learn.microsoft.com/en-us/windows/win32/api/dxgi/nf-dxgi-idxgiswapchain-resizebuffers)和 [D3D12 描述符堆](https://learn.microsoft.com/en-us/windows/win32/direct3d12/creating-descriptor-heaps)。WARP 重现了反复重建后 RTV 耗尽。修复后同一设备的 22 次重建和 HDR 回退不增加 RTV 使用量，设备最终销毁仍清理槽位。XeSS 开启、关闭的最终 CTest 分别通过 11 / 11、10 / 10。关闭配置较早两次全组运行的四光效增量超限，另交错复测六次有两次超出 1 ms 预算，开启与关闭各一次。两配置三次 P50 增量的中位数分别为 0.919 和 0.739 ms。保留原阈值，不能据此承诺稳定 60 FPS。

其他检查包括多节目草稿保留、撤销重做回到正确节目、切音源或工程时丢弃已排队的旧结果、显式原点和 [MVR 的毫米坐标](https://gdtf-share.com/help/developers/mvr_1_6/file-format-definition/index.html)。历史 v3 工程若将米值直接放入旧的厘米字段，又缺少单位信息，应重新标定。本轮也修正了补光和无人机的拾取、激光定位器与过期选择清理。暂停时删除 LED 墙后水面曾有短暂留影，尚需继续跟踪。

## 舞台世界实机复查

Windows 独立桌面中用 1440 × 900 逻辑分辨率和实际嵌入的 DX12 窗口验收。连续选择五个世界，重复切换三次工作台，视口 HWND 保持不变。浮云海的草地、村庄、树和桥梁通过建造栏连续绘制后，检查到 30 个模型（含背景），共 39,790 个三角形，加载失败为 0。独立遍历 30 个面板入口两轮，保留了工程布局的实例。

投影机、冰屏、水幕的自由放置线框在 175% DPI 的独立场景实测出现和取消，绘制调用从 24 到 25，再回到 24。1.31 秒内 193 个移动事件合并成 36 次移动命令。亮色水面上的线框较细。实际工程仍应复核细线可读性和大批设备同时播放时的尾帧延迟。

增加两颗星球后的双配置全量重建也通过了原生场景契约。启用 XeSS 的 CTest 为 11 / 11，四光效增量为 0.983 ms。关闭 XeSS 时首轮增量 1.251 ms，重跑 10 / 10，增量 0.572 ms。性能基准存在波动。
