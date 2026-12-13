# 雾白纪 ULTRA · 舞台交互声音

本目录九份立体声 WAV 由本项目离线合成，适用仓库 [MIT 许可](../../../LICENSE)。每份声音均从数学振荡器、种子噪声和自行构造的房间响应生成。无录音、外部声音采样、第三方混响脉冲或生成式音频服务。相邻目录的 Kenney 资源保留其独立许可。

| 文件 | 时长（毫秒） | 设计 |
|---|---:|---|
| hover.wav | 104 | 轻触水面，短促的小气泡和柔和玻璃余音 |
| select.wav | 154 | 两个错开的玻璃振动，叠一滴水 |
| place.wav | 236 | 低频落点和反弹，收在短水声上 |
| brush.wav | 186 | 湿刷的连续摩擦与细碎颗粒 |
| cancel.wav | 212 | 下行两音，收拢气流 |
| map.wav | 410 | 上行三音，带散开的水雾 |
| zoom.wav | 510 | 由低向高掠过的气流 |
| launch.wav | 1240 | 从 A2 沉到 D2 的低频，尾部以水滴和气流让出中频 |
| enter.wav | 640 | 分层奏出的 D6/9 玻璃和弦与水珠 |

[合成与混音工具](../../../tools/generate_world_sounds.py) 和 [飞行段落](../../../tools/_world_sound_flight.py) 在现有 Python、NumPy 和 SciPy 环境离线运行。固定种子，采样率 44.1 kHz，16 位 PCM，首尾淡化并去除直流。以下命令在独立目录再生成九份 WAV，不播放声音。

```powershell
.venv\Scripts\python.exe -m tools.generate_world_sounds --output reports/world-sound-rebuild
```

气泡振动的设计思路参考 Cornell 的 [Harmonic Fluids](https://research.cs.cornell.edu/HarmonicFluids/)。本实现使用独立编写的短时音高变化和衰减包络，未取用论文配套音频或代码。
