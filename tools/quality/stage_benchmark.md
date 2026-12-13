# 舞台实机基准

先按[舞台构建说明](../../docs/engineering/GODOT_STAGE.md)准备 Godot 4.8 和 `game/content`。在有 GPU 的测试桌面运行 Forward+。下面的 PowerShell 示例在仓库根目录执行，使用公开演出、独立偏好目录和静音驱动。它会创建真实渲染窗口，不能加 `--headless`。

```powershell
$run = New-Item -ItemType Directory -Path (Join-Path $PWD ("reports/stage-" + [guid]::NewGuid().ToString("N"))) -Force
$prior = $env:APPDATA
try {
    $env:APPDATA = $run.FullName
    & $env:WUBAIJI_GODOT --quiet --audio-driver Dummy --disable-vsync --resolution 1280x720 --path game --script "$PWD\tools\quality\stage_benchmark.gd" -- --mute --out "$($run.FullName)\bench.json" --pixels 1280x720 --world quay --time 154 --view concert --frames 120 --warmup 60 --hz 30
    if ($LASTEXITCODE -ne 0) { throw "Benchmark failed ($LASTEXITCODE)" }
    Get-Content -Raw "$($run.FullName)\bench.json"
} finally {
    $env:APPDATA = $prior
}
```

- `--mute` 必填。可在分隔符后追加 `--stage <本地舞台快照.json>`，并将 `--time` 改为相对快照起点的测量中点秒数。省略时间则取节目中点。输出为新建的绝对 JSON 路径，已有文件不会被覆盖。报告不含工程名或路径，保留 `--quiet` 以抑制播放器的启动信息。
- `--view` 可选 `concert`（默认）、`overview`、`spectator`。支持 `--hour 21.5` 固定时刻和 `--balanced` 均衡档。对比时统一场地、偏好、时刻、相机、分辨率与驱动。
- `--hz` 控制节目步长。计时覆盖求值和连续帧绘制回调之间的实际间隔，不代表 GPU 独立耗时。均值和最近秩 p50、p95、p99、最大值均排除预热、读回与几何检查。绘制调用和图元使用 [Godot 引擎全局计数器](https://docs.godotengine.org/en/stable/classes/class_performance.html)。
- `pixels` 通过[合成器](https://docs.godotengine.org/en/stable/tutorials/rendering/compositor.html)对照主相机内部纹理、目标、窗口和图像读回。`--pixels` 可选，用来强制校验输出物理尺寸。使用缩放时内部尺寸可与输出不同。
- `static_probes` 统计出水口、竖直标称顶点及独立灯位，演出和观演视角排除已标记为全程停喷的喷口。画幅越界全量统计，水下点单列。画幅内按顺序均匀抽取至多 `--max-rays 4096` 条[有限线段](https://docs.godotengine.org/en/stable/classes/class_trianglemesh.html)，仅检测内置场景的可见 ArrayMesh 几何。设为 0 可跳过。未检测点记录为 `untested`。透明度、动画、实时喷流、升降、导入模型和 HUD 遮挡不在范围内，不能据此判断整场动态可见性。
