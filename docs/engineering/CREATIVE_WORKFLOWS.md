# 雾白纪的创作工作流与设计取向

一场演出可以从一次推杆、一段旋律或四个场景之间的一个位置开始。雾白纪最值得保留的体验，是把这样的即兴动作录下来，回到时间线逐帧打磨，再用同一份工程在三维舞台复看。后续设计可以直接改变交互方式，也要让作者能找回原动作、修改结果、撤销和重放。

## 先从这五条路径观察

| 创作意图 | 仓库中的入口 | 适合继续推进的方向 |
| --- | --- | --- |
| 演奏一段水型 | [录制与实时混音](../../src/wubaiji/application/live_mixer_service.py)、[氛围时间线](../../src/wubaiji/ui/panels/timeline/)、[Clip 工坊](../../src/wubaiji/ui/panels/clip_studio/) | 同一段演奏可以先听、再看、后修。保留来源、细调精度、零值和真实控制的时序。 |
| 用手势塑造变化 | [极简轮盘](../../src/wubaiji/ui/panels/minimal/radial_menu.py)、[四角混合与场景固化](../../src/wubaiji/ui/panels/dispatch/viewmodel.py)、[手绘音频映射](../../src/wubaiji/ui/panels/audio/audio_mod_draw.py) | 按下就能看见作用对象和影响范围，拖动中直接比较，松开时可以留下一段可修改的曲线或场景。进阶参数放在动作附近。 |
| 让一组规则长出演出 | [跑动编排](../../src/wubaiji/plugins/engines/route_runner.py)、[关联器](../../src/wubaiji/plugins/engines/track_linker.py)、[矩阵](../../src/wubaiji/plugins/matrix/)、[信号修改器](../../src/wubaiji/ui/panels/modifier/viewmodel.py) | 把路线分叉、追逐和信号变化用可复现的规则串起来。先看局部预览，再将合适的结果应用到所选片段。 |
| 在同一个舞台布置和复看 | [一体化设备库](../../src/wubaiji/ui/panels/scene3d/catalog.py)、[平面布点](../../src/wubaiji/ui/panels/topview/)、[原生场景配置](../../src/wubaiji/infrastructure/scene_rig.py) | 初始姿态、单位、机位和选中状态应在平面、三维及重开工程时一致。用真实工程检查水柱、灯光和投影遮挡，画面应能解释控制动作。 |
| 让模型理解作者选择的乐句 | [卷帘](../../src/wubaiji/ui/panels/timeline/_note_roll.py)、[本机解读](../../src/wubaiji/infrastructure/ai/music_reading.py)、[Agent Harness](../../src/wubaiji/infrastructure/ai/harness.py) | 选区给出依据，模型解释节奏和声部，作者比较建议。所有会写入的步骤都可预览、能撤回。音符、原声和模型判断各自保留来源。 |

评价一个新动作，可以从一段已有作品开始。它能减少几次反复定位、保留哪些作者已经调好的细节、失误后怎么恢复？操作的乐趣来自对舞台变化的直接掌控。能够独立撤销、保存重开后仍能编辑、对大工程的空闲和播放没有可测的额外负担，是从原型走向日用的检验方法。

## 从一段原声开始

1. 请用自己的授权音频。示例工程已移除外部音乐。点经典时间线左上角的「音符卷帘」，在「转录音频 / MIDI」旁选择参考文件，也可直接分析当前音源。悬停检查音高、时间、力度和参考音色。
2. 框选乐句后点「Qwen4 解读」。只向本机模型提供选区的有限音符样本与问题。音色推测和缺失的力度只作参考。模型文本不会执行工程命令。
3. 预览起音标记，暂停后确认写入。Ctrl+Z 一次撤销。辅助音符只在当前会话中有效，切换音源、节目或工程后失效。原声保持不变。

### 可选本机环境

- 设置 `WUBAIJI_MUSCRIPTOR_HOME` 为可信本地安装根目录，或在应用配置目录的 `local-ai/muscriptor-home.txt` 中填入该目录。Windows 下使用此目录中独立的 `.venv/Scripts/python.exe`。读取已有 MIDI 使用该环境的 Mido。音频转录还需要 MuScriptor、支持 Intel XPU 的 PyTorch、音频读取依赖和本地 `weights/config.json`、`weights/model.safetensors`。程序不会下载权重。[Large 权重许可与附加条件](https://huggingface.co/MuScriptor/muscriptor-large)限制商业使用。
- 本机解读使用工作站登记的 Qwen4 CPU 部署和经过校验的运行库。点击才启动，按任务释放。当前适配双分片 UD-Q4_K_M 和 UD-Q5_K_M，实测为前者。缺少环境、内存不足或校验失败时显示本地统计。没有向外部提供方回退的路径。转录和解读共享单个任务位置。取消后待子进程释放，才能启动下一项。
- 转录和解读不启动播放。定位到时间线位置仍会触发现有的预览求值。

## 选示例验证创作体验

| 示例 | 代表任务 |
| --- | --- |
| 水幕弧形影院 | 对齐投影面与水幕，检查首尾状态 |
| 泊船入梦 | 复核多区喷泉的轨道编排 |
| 水泵主线与观察支路 | 从网络图变化追溯到片段 |
| To the Moon | 检查片段交接、反复播放和撤销 |
| 至冬 | 核对大工程、三种渲染模式和大量水型的轮廓 |

## 从编辑器走到实机的下一步

[Unity Timeline](https://docs.unity3d.com/Packages/com.unity.timeline@1.8/manual/index.html)和 [Unreal Niagara](https://dev.epicgames.com/documentation/en-us/unreal-engine/creating-visual-effects-in-niagara-for-unreal-engine)分别可用于对照对象与时间的关联、效果的模块化预览。更适合雾白纪的验收顺序是放入组件、改变属性、联动演出、撤销和删除、保存重开、切换到另一场演出。每一步同时核对工程状态和原生画面，特别关注残留对象。

[舞台世界](STAGE_WORLD.md)与工程工作台共用真实的设备配接、模型文件引用和同一个渲染会话。模型和虚拟补光走场景资产命令，投影面、水幕和虚拟效果走视觉媒体命令。模型导入、重新链接、替换场景时的选中状态和虚拟定位器由运行时契约测试覆盖。测试图只用于对齐显示面，工程交付前还应验证用户自己的视频、投影覆盖范围和设备响应。性能数据和已知限制见[第四轮记录](ROUND_04_TIMELINE.md)。
