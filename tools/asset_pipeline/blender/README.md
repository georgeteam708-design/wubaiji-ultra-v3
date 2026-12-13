# 场地与建造笔刷的 Blender 工作流

在仓库根目录执行下列 PowerShell 命令。已在 Blender 5.3 的后台模式验证。需要安装官方 Blender 并获取仓库 Git LFS 资源。设置 `$blender` 指向本机的 Blender 可执行文件。所有操作都在外部 Blender 进程内工作，使用 Blender 自带的 NumPy 和 glTF 导入导出插件。运行游戏不需要 Blender。

## 从场地布局生成可编辑母版

```powershell
$blender = 'blender.exe'
$builder = 'tools/asset_pipeline/blender/build.py'
& $blender --background --factory-startup --python-exit-code 1 --python $builder -- --scene all --out reports/masters
```

- 前五个世界输入为 `assets/worlds/*.glb`。原项目保留这些轻量模型，可继续在工程视口使用。输出写入独立目录，包含每个世界的 `.blend` 和 `.glb`。重新生成会替换同名输出，手工修改前请另存母版。
- 可以用 `--scene tide` 单独制作潮汐原。另四个名称为 `forest`、`cloud`、`ember`、`aurora`。附加 `--preview` 可用 Cycles 渲染一张日光下的静态几何检查图。游戏的天空、水面和喷泉由运行时绘制。发布模型中不含检查用相机和灯光。
- 前五个世界共用岩体细分、分层侵蚀和冲沟雕刻。潮汐原另有悬索、双层露台、桥塔、雪线、台阶、柱头、拱石、护栏、桥灯及分簇海松。铜板和砌体使用烘焙的底色、切线法线及金属粗糙度图。三组地形扫描图沿用输入布局的嵌入纹理。Blender 可能提示多张图采用相同的采样器，实际导出的扫描图数据由单元测试逐字节核对。

## 天穹庭

```powershell
& $blender --background --factory-startup --python-exit-code 1 --python $builder -- --scene aether --out reports/masters --preview
```

天穹庭包含在 `--scene all` 中。它在 Blender 内生成浮岛、远山、星仪、悬桥及林木，沿用 `assets/worlds/tide.glb` 的岩石扫描材质和 `assets/worlds/brush/tree.glb` 的枫树枝干。使用独立的遮罩贴图叠加花叶。请保留这两项源文件，发布已打包母版无需原文件。

瀑布、云层与水幕由 Godot 运行时绘制。四处落水口采用 Godot 原生米制坐标，沿 X 展开，向 +Z 流出。场地缩放后应同步变换这些位置。

| 落水口 | X | Y | Z | 宽度 | 落差 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 西庭 | -47 | 22 | -74 | 4.8 | 32 |
| 低园 | -22 | 15 | -117 | 2.8 | 25 |
| 星仪台 | 57 | 23 | -73 | 5.5 | 33 |
| 东庭 | 68 | 24 | -87 | 2.7 | 34 |

星仪采用多轴黄铜环带、分度标记和中央天球，参考[格林尼治皇家博物馆馆藏](https://www.rmg.co.uk/collections/objects/rmgc-object-10785)与[科学博物馆藏品](https://collection.sciencemuseumgroup.org.uk/objects/co56284/armillary-sphere-by-girolamo-della-volpaia)的结构。造型为项目原创，未使用馆藏图像或模型。

## 发布手工编辑后的母版

保留以米计的世界坐标，Blender 中 Z 轴向上，水面高度为 0。中央半径 75 米范围内留给喷泉。导出前应用静态物体变换，将关联资产转为本地数据，把外部纹理打包到文件中。请保留名为 Color 的活动顶点颜色层。雕刻或调整时避免移动原有设备、灯光和喷泉的参照原点。

```powershell
& $blender --background --factory-startup --python-exit-code 1 --python $builder -- --scene all --masters reports/masters --out reports/publish
```

`--masters` 会重新打开指定目录中的母版，关闭文件内脚本，核对纹理、剔除检查灯光和相机，导出 Y 轴向上的自包含 GLB。此操作不回写母版，不会再次细分模型。已单独在空目录做过重开、渲染及导出验证。Blender 重算切线时有少量约万分之一的浮点差异，完整 GLB 哈希不作为跨次重建的一致性条件。

检查通过后只把更新的 GLB 放入 `assets/stage/worlds/`，执行以下测试并用 Godot 核对画面。测试检查运行文件的嵌入材质、坐标、有效三角形、中央净空以及每张图的大小。镜头应分别靠近湿岩、桥洞和穹顶，并在远景检查水位和天际线。

```powershell
.venv\Scripts\python.exe -m pytest tests/unit/test_blender_worlds.py -q
```

## 海湾建造画笔

```powershell
& $blender --background --factory-startup --python-exit-code 1 --python $builder -- --scene brush --out reports/masters/brush --preview
& $blender --background --factory-startup --python-exit-code 1 --python $builder -- --scene brush --masters reports/masters/brush --out reports/publish/brush
```

`--scene brush` 处理 `land`、`tree` 和 `house`，也可以单独给出名称。三个模型沿用 `assets/worlds/brush/` 的原始贴图。地块保留单位半径、0.45 米高的六边形草面，外伸岸石与水草低于拼接面，不参与布置坐标计算。树冠复用镂空贴图。民房补入脊瓦、防雨檐、烟囱和窗下种植槽。预览采用独立的室外日光，未提供环境水面。

## 设备母版

在 Blender 5.3 中批量创建或回读设备。默认读取项目已经生成的 `game/content/equipment/`，也可以用 `--source` 指向另一个包含 `catalog.json` 和设备 GLB 的目录。对应的 `rig.json` 位于这个目录的上一级。导入规则参考 [Blender glTF 2.0](https://docs.blender.org/manual/en/latest/addons/import_export/scene_gltf2.html)，使用 Blender 自带插件。

```powershell
$equipment = 'tools/asset_pipeline/blender/equipment.py'
& $blender --background --factory-startup --python-exit-code 1 --python $equipment -- --out reports/masters/equipment
& $blender --background --factory-startup --python-exit-code 1 --python $equipment -- --masters reports/masters/equipment --out reports/publish/equipment
```

- 第一行 Blender 命令为每个主模型生成同名的 `.blend`，也处理建造栏隐藏的演出设备和基础双轴机身。保留 `lod/` 中的远景版。第二行重开母版、仅导出机身 GLB。两条命令都可以附加 `--device jet_dual_rig` 处理单件。生成会覆盖输出目录同名文件，请将手工编辑的母版另存。
- 每个文件包含一个已标记为资产的机身网格。打开后直接查看顶点色，切换材质预览检查金属和玻璃。在编辑模式按材质槽选中对应的面。保留活动顶点颜色、安装原点和以 `Reflective lens preview` 开头的材质名，灯光系统依赖这个名称识别透镜。
- 一个单位为一米。游戏坐标 `(X,Y,Z)` 对应 Blender 的 `(X,-Z,Y)`，正面朝 Blender 的 −Y。打开大纲视图中 `Rig | 安装参考` 集合的显示开关可检查已有的锚点、转心、喷口和灯位。绑定数据按 `game/rig/waterline.gd` 的规则扣除了设备底面偏移。标记仅作定位参考，不会随机身导出。
- 发布前合并为一个机身网格并应用物体变换，保持米制和原点位置。核对近远景的量纲、遮挡和喷口对齐，再在 Godot 中检视实景。脚本不修改游戏资源、目录清单、绑定数据或远景模型。设备原型与参考尺寸见 [stage_equipment.py](../../stage_equipment.py)。

## 来源

项目自行生成地形几何、建筑、植被及建筑材质。地形图来自 Poly Haven，使用 CC0 1.0，作者、来源和处理方式见[地形许可](../terrain/NOTICE.md)与[项目许可](../../../LICENSES.md)。Blender 是独立的外部制作工具，本项目不分发其程序和插件。

参考 [Blender BMesh](https://docs.blender.org/api/current/bmesh.ops.html) 的网格操作、[Godot 的运行时场地加载](https://docs.godotengine.org/en/stable/tutorials/io/runtime_file_loading_and_saving.html)、[拱门国家公园的地貌资料](https://www.nps.gov/arch/learn/nature/geologicformations.htm)、[铜质穹顶接缝](https://live.copper.org/applications/architecture/arch_dhb/arch-details/domes_spires_vaults/dome_standing_seam.html)与[意大利石松树冠](https://www.conifers.org/pi/Pinus_pinea.php)。未复制外部模型、代码或示意图。
