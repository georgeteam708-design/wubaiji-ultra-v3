# 面板验收手册

**26 个原有工作台面板、3 个极简替换页及通道直接测试** · 2026-12-13

想知道一个功能在哪里能用，先看每项的 **Qt** 和 **Godot**。想复测，按下方的操作取样，再检查视觉和动态过程。工作区入口、进程切换及兼容编号见[工作台与游戏的交接清单](GODOT_STUDIO14_PARITY.md)。

[编排与音乐](#从演出回到编排) · [设备与控制](#从设备到控制信号) · [创作与调度](#创作与演出调度) · [场地与帮助](#设计场地与查阅说明) · [极简三页](#极简工作区) · [通道直接测试](#补充注册项) · [实测记录](#实测记录) · [复测命令](#如何复测)

## 怎样读结果

- **Qt** 链接指向现有工作台的代码。这里也包括在 Qt 舞台上借用的停靠面板。
- **Godot 局部** 表示游戏中已有相关操作。**Godot 转工作台** 表示还需使用 Qt 完成该场景。顶部「平面」「编排」直接打开游戏面板。经「工程」打开工作台工具时，即使三维舞台仍留在同一个窗口，工具本身仍由 Qt 提供。
- 游戏「编排」的传统和极简两种布局共享草稿。工作台的经典和极简模式则切换 Qt 面板。两端分别维护选区、历史和播放状态。Windows 联动可以直接请求工作台打开页面，制作改动另走「送回工程」。工作台合并后重新生成预览，才可听看新编排的采样结果。
- **操作、视觉、动效** 都是待验证的要求。**测试** 给出已有回归入口及其覆盖范围。源码、自动化断言、实拍画面分别记录。通过入口测试只能证明调用链，静帧只能证明截取时刻。未附实测记录的项目一律待验。
- 用公开样例或合成工程副本。给两台同名设备不同的 ID、位置、通道值，加一台锁定设备、两个同名片段和一段有静音的音轨。需要网络、摇杆、音频输入或模型响应时使用本地模拟数据，禁用实际设备和外发。剪辑及撤销只操作副本。

## 从演出回到编排

### 节目 `programme`

- [Qt](../../src/wubaiji/ui/panels/programme/viewmodel.py) 把未命名草稿编入节目单，筛选、复制、改名并切换活动节目。
- **Godot 转工作台** [打开工程](../../game/studio.gd) 可以切换整份演出，缺同工程内的节目列表和编辑。
- **操作** 先在草稿放片段再建首个节目。复制后只修改副本，返回原节目核对片段、音轨和活动标识。撤销首建须恢复草稿。
- **视觉** 相同前缀的长名称能区分，当前节目与键盘焦点各有标识。过滤到空列表仍能清空查询。
- **动效** 快速切换两首曲目，标题、波形、播放头同时归属最后一首。删除中间行时焦点不跳到错误节目。
- **测试** [首建、合并和活动镜像](../../tests/unit/test_programme_draft.py)，[切节目后的烘焙片段](../../tests/ui/test_r1_ui_wiring_regressions.py)。

### 时间线 `timeline`

- [Qt](../../src/wubaiji/ui/panels/timeline/viewmodel.py) 编辑多轨片段、吸附、裁剪与循环。[音乐助手](../../src/wubaiji/ui/panels/timeline/_music_assistant.py) 和[音符卷帘](../../src/wubaiji/ui/panels/timeline/_note_roll.py) 提供选音及乐句预览。
- **Godot 局部** [编排](../../game/studio/score.gd) 可在已有轨道上移动、裁剪片段，给已有片段调速，切换传统和极简布局，撤销与重做。[标记和循环](../../game/stage.gd) 随编辑一起送回。轨道增删、卷帘选音和直接按改后数据重算整场预览仍有缺口。
- **操作** 把两段视频首尾相接后试着拖至重叠，落点判定须与预览一致。拖动期间锁定目标轨要取消投放。只选两枚音符送入模拟请求，取消后原音源、片段和撤销栈保持不变。
- **视觉** 两档缩放逐项看波形、效果缩图、通道曲线、入出点、灯光跟踪、选框和短片段标题。音频偏移后音符仍与波峰对时。
- **动效** 播放中缩放以指针时间为锚。基本视图与氛围视图切换时同一片段连续可追踪，拖动影子在取消帧消失。
- **测试** [锁轨与跨工程拖放](../../tests/unit/test_timeline_drag_safety.py)，[片段细节与波形](../../tests/ui/test_timeline_clip_detail_gui.py)，[乐句与换源](../../tests/ui/test_timeline_music_gui.py)，[游戏编排](../../tests/godot/test_studio_arranger.gd)，[回传命令](../../tests/unit/test_godot_cues.py)。

### Clip 处理 `clip_studio`

- [Qt](../../src/wubaiji/ui/panels/clip_studio/viewmodel.py) 调整时长、淡入淡出、顺序、灯光跟踪、电机预充、媒体引用和后处理链。
- **Godot 局部** [片段微调](../../game/composer/sculpt.gd) 可调整已有片段的起点、速度、淡入淡出和曲线，由编排器接收。逐通道处理链、媒体与灯光跟踪仍需工作台。
- **操作** 把预充和跟踪最高亮度都设为零，重选片段核对。移除媒体后撤销须恢复原引用。旁路一个后处理节点，其他节点顺序和开关不变。
- **视觉** 窄栏逐页看五页标题、中文曲线、时间单位、色样和长媒体名。当前片段与时间线高亮一致。
- **动效** 拖动色值时先看局部预览，结束编辑后只提交一次。快速换片段再撤销，包络与标题同帧切换，无旧色闪回。
- **测试** [媒体撤销](../../tests/unit/test_clip_studio_media.py)，[五页布局、显式零值与局部预览](../../tests/ui/test_clip_studio_gui.py)，[游戏微调](../../tests/godot/test_studio_sculpt.gd)。

### 音频调制编辑 `audio_mod_editor`

- [Qt](../../src/wubaiji/ui/panels/audio/viewmodel.py) 选择音源，查看电平与频带，按域配置频带路由、起音触发及调制规则。
- **Godot 局部** [原音轨](../../game/soundtrack.gd) 可重连、暂停和同步定位。频谱分析、域开关和调制规则编辑仍在工作台。
- **操作** 导入先静音后有低频脉冲的样例。只在一个域添加再删除路由，其他域保留。分析未结束时换源，旧结果不得覆盖新源。
- **视觉** 电平、峰值、拍速、频段边界和规则目标一眼可辨，静音与无来源各有表达。路径过长不挤掉删除按钮。
- **动效** 峰值保持和衰减可追踪，暂停或切源时旧频带有明确终点。关闭后不再更新仪表。
- **测试** [换源](../../tests/unit/test_audio_source_change.py)，[频谱和路由删除](../../tests/ui/test_r3_audio_matrix_linker_regressions.py)，[游戏音轨时钟](../../tests/godot/test_soundtrack.gd)。

### 音频调制 Draw `audio_mod_draw`

- [Qt](../../src/wubaiji/ui/panels/audio/_vm_mod_draw.py) 选源和目标通道，手绘多笔曲线，简化、采样、撤销与提交。
- **Godot 转工作台** 游戏音轨没有手绘调制层及曲线提交入口。
- **操作** 连画一条斜坡和短平台，比较起点、中点和终点采样。撤销第二笔再重做，切换目标后核对提交归属。
- **视觉** 坐标方向、边界值、当前笔与已提交笔有明确层次。画布两端的端点不可裁切。
- **动效** 快速折返、移出画布再松开，尾迹应终止。下一笔不跨空白自动连线，撤销后不留残影。
- **测试** [手绘、采样及写入模型](../../tests/unit/test_patch_network_audio_ai_vm.py)。笔尖追随与越界释放需录屏复查。

### AI 助手 `ai_chat`

- [Qt](../../src/wubaiji/ui/panels/ai/assistant_panel.py) 读取当前设备、轨道与片段选区，提供快捷创作请求。[会话模型](../../src/wubaiji/ui/panels/ai/viewmodel.py) 管理提供方、微调预览及审计回滚。
- **Godot 转工作台** 缺游戏内的选区对话、提案预览和逐次回滚。音符转录与文本模型分别验收。
- **操作** 用模拟提供方记录实际发出的 ID。等待期间换选区，迟到提案不得写新目标。应用一次再人工编辑，回滚时保护后来的编辑。
- **视觉** 长中文、模型名、目标对象、预览和已应用状态清楚。失败时保留可检查的请求上下文，截图隐藏本机路径及连接配置。
- **动效** 连续微调只让最后一版更新预览。取消、超时及关页后等待指示能结束，迟到回调不能重开浮层。
- **测试** [提供方和微调模型](../../tests/unit/test_patch_network_audio_ai_vm.py)，[选区、过期结果与回滚](../../tests/ui/test_r3_net_ai_regressions.py)。涉及真实网络的其他用例不在离线复测范围。

## 从设备到控制信号

### 配接 `patch`

- [Qt](../../src/wubaiji/ui/panels/patch/viewmodel.py) 管理灯具定义、批量添加、推荐空位、重编号和地址冲突。
- **Godot 转工作台** 建造栏可以摆放设备，缺工程地址图、批量配接和冲突修复。
- **操作** 在域尾放置多通道设备，再创建重叠地址。只看冲突后更换排序重编号，核对真实 ID、占用区间及未选设备，禁止悄悄绕回域首。
- **视觉** 设备表和通道格高亮同一范围，首尾格、冲突、空闲、选中都可辨。长型号不盖住地址。
- **动效** 万台样例快速切域、过滤和滚动，旧选框不得滞留。批量更新后只按最终地址重绘。
- **测试** [大样本、配接与组](../../tests/unit/test_patch_network_audio_ai_vm.py)，[越界及工程快照](../../tests/unit/test_scene_rig.py)。

### 设备组 `fixture_groups`

- [Qt](../../src/wubaiji/ui/panels/patch/groups_panel.py) 从设备建立组，浏览成员、改名、删除并建立逻辑设备。
- **Godot 局部** [平面分组](../../game/topview/plan.gd) 可保存选区、按近邻聚类。工程组成员、逻辑设备和配接仍在工作台维护。
- **操作** 将同名但不同 ID 的两台设备加入组，改名再尝试建立逻辑设备。删除组后核对原始设备和配接仍在。
- **视觉** 组名、成员数、设备身份与逻辑设备分层清晰，空组不显示上一组成员。
- **动效** 快速切组和删除当前组时，成员区随选中行更新，焦点不落到已删除对象。重复展开无重复成员。
- **测试** [组和控制器模型](../../tests/unit/test_patch_network_audio_ai_vm.py)。同名行的实际点击及键盘焦点待录。

### 控制接入 `network`

- [Qt](../../src/wubaiji/ui/panels/network/viewmodel.py) 选择网卡、展开域路由、覆盖协议配置，查看节奏统计和联锁状态。
- **Godot 转工作台** 游戏内工程预览缺配置编辑与传输状态页。
- **操作** 仅用假网卡和内存输出。构造多域副本，对一个域设置覆盖，重读验证其余域不变。取消配置后校验模拟发送计数仍为零。
- **视觉** 域号、协议、目标和启用状态逐列对齐。禁用、未配置及连接错误有文字区分，长地址可完整查看。
- **动效** 模拟统计连续刷新时保持选中行和滚动位置。切走与关闭后停止采样，返回只恢复一个刷新源。
- **测试** [模拟路由与监视模型](../../tests/unit/test_patch_network_audio_ai_vm.py)，[仅选择 pacing_hud 的计时器用例](../../tests/ui/test_r3_net_ai_regressions.py)。不要整文件运行带实际发现的测试。

### 输出监视 `monitor`

- [Qt](../../src/wubaiji/ui/panels/network/monitor_panel.py) 浏览域内通道格、热图、通道归属、峰值和直方图，冻结或重置读数。
- **Godot 局部** [现场制作卡](../../game/studio/production.gd) 查看单台设备采样，缺完整域视图、总控前后比较及峰值历史。
- **操作** 模拟输入 0、127、255 和缺帧。冻结后换帧，解除冻结时追上最新值。总控归零时检查总控前后两组读数，复核通道归属。
- **视觉** 零值、黑灯和无采样要可区分。热图文字与背景有对比，最后一行和通道 512 可见。
- **动效** 切域后峰值不串域，冻结时图形静止，卡片折叠后不再采样。解除冻结不得高速补播旧帧。
- **测试** [总控及通道归属](../../tests/ui/test_r2_ui_controls_regressions.py)，[游戏设备采样](../../tests/godot/test_studio_production.gd)。

### 编程器 `programmer`

- [Qt](../../src/wubaiji/ui/panels/programmer/viewmodel.py) 按设备能力归组，编辑粗细通道、RGBW、扇形分布、快照和包络。
- **Godot 局部** 极简编排的[创作台](../../game/composer/desk.gd) 可调快捷通道和宏，保存至效果库。完整编程器的通道层、分布拓扑和快照召回仍在工作台。
- **操作** 选两种通道布局的设备，调整 16 位电机值与颜色后保存快照，清空再召回。释放一个通道应露出底层混合值，其余通道保留。
- **视觉** 能力分组、粗细通道、手动接管和未绑定状态可区分，颜色块和数值一致，扇形两端标注方向。
- **动效** 推杆往返不跳级，切设备不得沿用上一组滑块。松手和释放时检验预览、数值与模拟混合帧顺序。
- **测试** [能力分组、16 位、分布及快照](../../tests/unit/test_programmer_effects_vm.py)。

### 外接摇杆设备 `joystick`

- [Qt](../../src/wubaiji/ui/panels/joystick/__init__.py) 复用编程器的轴绑定、反向和倍率，可录制带时间的摇杆样本。
- **Godot 转工作台** 视角操控与表演设备轴绑定用途不同，后者缺录制入口及样本浏览。
- **操作** 注入两组有时间戳的轴值，验证方向、倍率和样本数。结束录制后再注入不应追加样本。释放跨域手动层后恢复原混合。
- **视觉** 轴名、中心线、端点、录制标志与录制时长可辨。未绑定轴的空态不显示上一台设备的值。
- **动效** 快速跨中心时轨迹跟随最新值。停止录制后计时冻结，面板失焦不重复触发录制。
- **测试** [合成轴输入和录制](../../tests/unit/test_programmer_effects_vm.py)，[释放与撤销绑定](../../tests/unit/test_programmer_joystick.py)。

### 关联器 Linker `processor`

- [Qt](../../src/wubaiji/ui/panels/linker/viewmodel.py) 按组编辑跨轨关联和自身映射，单独预览规则对输入值的变换。
- **Godot 转工作台** 缺源轨、目标、组及映射曲线编辑。
- **操作** 给两组添加不同规则，输入最小、中间、最大值。停用一组验证另一组输出不变，切换到自映射后核对其独立启用状态。
- **视觉** 源与目标方向明确，组名及规则启用标识可辨，换预设后只出现该预设需要的参数。
- **动效** 连切预设时参数行不堆叠。拖动源值，输入、曲线游标和输出保持同步，删除规则不残留预览。
- **测试** [关联及自映射预设](../../tests/unit/test_patch_network_audio_ai_vm.py)，[表单泄漏与组名持久化](../../tests/ui/test_r3_audio_matrix_linker_regressions.py)。

### 信号修改器工坊 `modifier_studio`

- [Qt](../../src/wubaiji/ui/panels/modifier/viewmodel.py) 按域增减、排序、旁路或独听节点，查看传递曲线，编译后挂到选中片段。
- **Godot 转工作台** 缺节点链、参数检查器及片段附加命令。
- **操作** 交换两个不满足交换律的节点，比较同一输入的结果。独听再恢复、保存预设再载入，核对顺序与目标通道。无选择时不能附加到旧片段。
- **视觉** 活动节点、旁路、独听和数据方向各有标记。曲线边界、单位及参数零值清楚。
- **动效** 重排时插入位置随指针移动，取消后复位。连续调参时曲线只反映当前链，关页后停止预览。
- **测试** [五域、节点、编译与附加](../../tests/unit/test_programmer_effects_vm.py)。

## 创作与演出调度

### 效果预设库 `effects`

- [Qt](../../src/wubaiji/ui/panels/effects/viewmodel.py) 筛选收藏、选择预设、调整宏、按选区预览并烘焙或存入效果库。
- **Godot 转工作台** 游戏的[场景效果库](../../game/composer/vault.gd) 能搜索、编辑和投放场景，工程插件预设目录、宏映射和烘焙仍走 Qt。
- **操作** 在长列表中收藏一项，切换两个宏同名但取值范围不同的预设。检查滑块范围随预设切换，取消预览时目标片段保持原值。
- **视觉** 卡片缩图、标题、收藏、当前选择与预览状态分别可读，窄栏仍能完整操作宏。
- **动效** 连调速度与幅度时不重置目录滚动位置。切分类后旧预览停止，缩图不闪回上一个预设。
- **测试** [效果模型及烘焙](../../tests/unit/test_programmer_effects_vm.py)，[卡片位置与宏范围](../../tests/ui/test_effect_inspector_gui.py)。

### 调度台 `dispatch`

- [Qt](../../src/wubaiji/ui/panels/dispatch/viewmodel.py) 闪触、锁存、独占、追逐和总控。[四角混合台](../../src/wubaiji/ui/panels/dispatch/scene_blend_pad.py) 支持混合预览和捕获。
- **Godot 局部** [效果库](../../game/composer/vault.gd) 有触发格和总控预览。当前回归只核对预览数据。实际混入舞台采样、追逐步进和四角混合仍待验。
- **操作** 按下后移出按钮再释放，闪触须结束。连续两次锁存恢复初始状态。把四角混合点拖到中心，核对四角等权，捕获后只生成一个场景。
- **视觉** 区分按下、持续激活、独占、追逐当前步和释放。四角标题、混合点和总控值互不遮挡。
- **动效** 收起混合区不残留控件影子，变速时追逐不重复步进。释放后模拟混合层及时清空。
- **测试** [四角权重与捕获](../../tests/unit/test_atmosphere_and_blend_pad.py)，[触发模式与追逐](../../tests/unit/test_programmer_effects_vm.py)，[折叠及残影](../../tests/ui/test_r2_ui_controls_regressions.py)。

### 矩阵幻灯片 `matrix`

- [Qt](../../src/wubaiji/ui/panels/matrix/viewmodel.py) 建立设备到格子的映射，生成幻灯片，调帧时长及转场，采样媒体并烘焙。
- **Godot 转工作台** 缺矩阵格编辑、像素模式、媒体输入及逐帧编排。
- **操作** 使用非正方形、含空格的矩阵。给两个对角像素不同颜色，调换两帧顺序并修改时长，核对预览、模拟样本和烘焙的目标 ID 与时间。
- **视觉** 检查行列方向、空格、选中帧、缩图和媒体宽高比。暗像素不能吞掉网格边界。
- **动效** 慢放转场逐帧看首尾色和中间值，暂停与单步不得前进两次，替换媒体后旧缩图不能闪回。
- **测试** [预设、过渡与像素内核](../../tests/unit/test_plugins_engines.py)，[映射及烘焙](../../tests/unit/test_spatial_matrix_route_vm.py)，[采样和重绘](../../tests/ui/test_r3_audio_matrix_linker_regressions.py)。

### 跑动编排 `route_animator`

- [Qt](../../src/wubaiji/ui/panels/route/viewmodel.py) 从设备生成节点图，设置分岔，编组与拆分列车，按路径步进及烘焙。
- **Godot 转工作台** 建造样条主要决定摆放位置，缺有向分岔、运行体和沿线信号调度。
- **操作** 构造一处分岔和两列车，在分岔前切换路径。联挂后拆开，核对车序与经过的设备。只在副本中烘焙，核对目标轨道。
- **视觉** 边方向、转辙状态、车头车尾与重合节点有区分。放大后标签不遮分岔操作点。
- **动效** 检查过弯、反向与拆分瞬间的位置连续性。暂停后单步一次只跨一个步长，关闭后停止更新。
- **测试** [图、列车与烘焙](../../tests/unit/test_spatial_matrix_route_vm.py)，[分岔与联挂](../../tests/unit/test_plugins_engines.py)。

### 平面编排 Boat Oarsmen `oarsmen_stage`

- [Qt](../../src/wubaiji/ui/panels/spatial/viewmodel.py) 依设备基准位置排队形，添加轨迹，调整二阶动态响应并输出姿态或烘焙到时间线。
- **Godot 转工作台** 舞台可显示已求值的演出，缺编队参数、轨迹及批量姿态编辑。
- **操作** 选一组不对称位置的设备，改变队形和动态参数，逐步采样后烘焙。核对目标设备、时长及未选设备的位置。
- **视觉** 检查俯视比例、朝向、路径、锚点与队形边界。缩放后点位与拖动命中区一致。
- **动效** 对比两套阻尼下的起步、过冲与收敛。暂停时零步长不漂移，换编队时上一条轨迹停止。
- **测试** [队形、动力学与烘焙](../../tests/unit/test_spatial_matrix_route_vm.py)，[编队按钮](../../tests/ui/test_r1_ui_wiring_regressions.py)。

## 设计场地与查阅说明

### TopView 视图 `topview`

- [Qt](../../src/wubaiji/ui/panels/topview/viewmodel.py) 用框、套索、环线等方式按序选设备，执行对齐、均布、镜像、点阵摆放及底图标定。
- **Godot 局部** [平面](../../game/topview/panel.gd) 支持底图、按序多选、对齐、布点、分组、相机定位和草稿历史。关闭后可把选区传给编排画笔。仅已登记设备移动后的水平坐标送回工程，安装高度保持不变。新增草图点、底图和局部分组不会变成已配接的工程设备或工程组。
- **操作** 从非零楼面高度开始，标定已知长度，环选一圈后镜像。检查起点、顺序、世界米制坐标与原高度，切换三维仍选同一批设备。
- **视觉** 缩放时底图、网格、设备中心、序号和翼组对齐，密集点位下选框可见，底图边缘没有额外偏移。
- **动效** 连续滚轮缩放时指针下世界坐标稳定。快速套索只更新候选，松开才确定选区。移出画布取消时回收轮廓。
- **测试** [点选、编辑和遥测](../../tests/unit/test_spatial_matrix_route_vm.py)，[标定与高度保持](../../tests/unit/test_scene_position_units.py)，[游戏面板](../../tests/godot/test_topview_panel.gd)，[草稿](../../tests/godot/test_topview_draft.gd)，[底图](../../tests/godot/test_topview_backdrop.gd)，[工程坐标与撤销](../../tests/unit/test_stage_layout_merge.py)。

### 独立三维视口 `viewer`

- [Qt](../../src/wubaiji/ui/shell/main_window.py) 默认工厂让两个视口入口复用同一个 DX12 控件，可读取相机书签及切换预设。插件可覆盖工厂。
- **Godot 转工作台** [游戏相机](../../game/rig/camera_rig.gd) 有自己的机位状态，缺工作台借出视口、恢复停靠与书签往返验证。
- **操作** 从独立入口定位一台设备，保存机位，切到场景视口再返回。检查默认工厂的实例身份、视角及焦点。关窗只释放一次资源。
- **视觉** 观察停靠、浮动和不同缩放下的画幅、工具条及宽高比，确认内容没有被其他面板裁切。
- **动效** 调整窗口和换父容器过程中检查黑帧、反复缩放、相机突跳。关闭时先隐藏，不能在销毁后继续刷新。
- **测试** [视口控制及书签](../../tests/ui/test_r2_ui_controls_regressions.py)，[销毁顺序](../../tests/ui/test_viewport_shutdown.py)。两入口共用时的画面连续性待实拍。

### 场景三维视口 `scene3d_view`

- [Qt](../../src/wubaiji/ui/shell/dx12_viewport.py) 处理相机、变换工具、轴锁、吸附及坐标空间切换。
- **Godot 局部** [机位切换](../../game/rig/camera_rig.gd)、[设备拾取](../../game/probe/inspect.gd) 和沙盒移动可用作检查入口。缺与工程对象树双向同步的变换编辑。
- **操作** 对同一台设备从树与视口分别定位，在本地轴和世界轴间切换后只沿一轴移动并撤销。建造时按观演快捷键不得抢走建造输入。
- **视觉** 近景核对出水口、转轴、灯座、喷流及倒影对齐，远景看遮挡与投影标志。检查面板边缘的拾取点和高分屏命中位置。
- **动效** 录下观演、返回和中途拖动打断。相机要从当帧姿态接续，静止时反射不反复刷新，恢复播放无旧帧闪烁。
- **测试** [工作台变换](../../tests/unit/test_scene_transform_edit.py)，[游戏机位](../../tests/godot/test_spectator.gd)，[反射调度](../../tests/godot/test_reflections.gd)。渲染质量须另录带 GPU 的实机画面。

### 三维对象 `scene3d_objects`

- [Qt](../../src/wubaiji/ui/panels/scene3d/objects_panel.py) 在层级树中浏览设备、组件和场景项，选择、锁定或切换可见性。
- **Godot 局部** [现场制作](../../game/studio/production.gd) 和设备索引可检索、浏览、聚焦。缺完整层级、多选批改及工程删除恢复。
- **操作** 用同名目标逐个浏览，确认浏览不改变场景选择，聚焦才切换。检查包含锁定成员的多选与删除撤销，重新打开工程不得复用旧选择。
- **视觉** 树层级、可见与锁定状态、焦点和多选层次清楚。设备卡分别呈现浏览中与已选中。
- **动效** 连续上下切换时只移动高亮，点击聚焦后相机再转向。空结果或折叠后停止刷新，不弹回上一行。
- **测试** [行复用与锁定保护](../../tests/ui/test_scene_object_selection_gui.py)，[游戏卡片与采样](../../tests/godot/test_studio_production.gd)。

### 三维组件库 `scene3d_library`

- [Qt](../../src/wubaiji/ui/panels/scene3d/viewmodel.py) 浏览设备及辅助组件，按定义实例化、分配地址、导入和重连模型。
- **Godot 局部** [建造栏](../../game/sandbox/bar.gd) 与[工坊](../../game/sandbox/workshop.gd) 支持沙盒摆放、阵列及历史。缺向原工程配接和对象树提交整批实例。工程快照、游戏模型校验及自由地图选择器支持的格式仍有差异。
- **操作** 以同型号连续放置两次，再取消一次。核对工作台地址无冲突，沙盒存档与工程数据分离。重连同一模型后保留身份，坏文件和中途换工程均不得提交。
- **视觉** 对照卡片、放置预览和实际模型，检查材质、支点、大小、方向与灯位。按设备类型分别看近景细节，避免把通用喷口当成全部型号。
- **动效** 预览随指针移动时检查吸附进出、冲突反馈和取消。批量投放后预览及时消失，模型换精度不闪白、不漂移。
- **测试** [批量放置及地址](../../tests/unit/test_scene_world_builder.py)，[导入与重连](../../tests/ui/test_scene_model_import_gui.py)，[建造模型一致性](../../tests/godot/test_builder_detail.gd)，[沙盒历史](../../tests/godot/test_builder_history.gd)。

### 三维属性 `scene3d_properties`

- [Qt](../../src/wubaiji/ui/panels/scene3d/properties_panel.py) 编辑位置、旋转和场景参数，按当前对象更新编辑目标。
- **Godot 局部** [沙盒检查器](../../game/sandbox/inspector.gd) 可改放置项。[喷口属性](../../game/probe/settings.gd) 可按米设置喷高、按毫米设置直径，只送回改过的显示参数。工作台按米存半径。保留显式零值和未编辑的默认值。完整对象组编辑与锁定保护仍待核对。
- **操作** 多选不同初始角度的设备，只改高度和偏航。核对其他轴原精度以及组内相对位置。输入未提交时锁定或切换对象，旧值不得落在新目标。
- **视觉** 窄抽屉下检查单位、正负号、精度、混合值和禁用态。浮动输入区不能遮住变换手柄。
- **动效** 拖动手柄时数值和模型同步，松开仅一次提交。取消或撤销后手柄与表单回到同一姿态。
- **测试** [组变换与无效输入](../../tests/unit/test_scene_transform_edit.py)，[窄栏及锁定](../../tests/ui/test_scene_transform_controls_gui.py)，[游戏手柄几何](../../tests/godot/test_builder_handles.gd)，[喷口零值和还原](../../tests/godot/test_probe_settings.gd)，[坐标和显示合并](../../tests/unit/test_stage_layout_merge.py)。

### 教程与说明书 `tutorial`

- [Qt](../../src/wubaiji/ui/panels/tutorial/panel.py) 检索内置中文章节和离线文件，在面板内阅读，另有系统浏览器入口。
- **Godot 转工作台** 缺保留当前场景上下文的章节检索和阅读页。
- **操作** 离线搜索“安全联锁”，切到无结果再清空。打开内置章节后返回先前面板，确认选区、草稿及播放状态保持。
- **视觉** 标题、目录、段落与空态有层次。放大字体和缩窄栏宽后长行可换行，搜索计数不截断。
- **动效** 连续输入时列表与正文同步，清空筛选后不闪回旧章节。关闭阅读页后焦点回到触发按钮。
- **测试** [内置条目与筛选](../../tests/unit/test_ui_shell_tokens.py)，[章节索引](../../tests/unit/test_tutorial_index.py)，[手册跳转](../../tests/ui/test_tutorial_manual_gui.py)，[帮助入口](../../tests/ui/test_world_shortcuts_gui.py)。性能取样见下方实测记录。

## 极简工作区

Qt 的三页通过[极简注册](../../src/wubaiji/ui/panels/minimal/__init__.py)及[停靠替换](../../src/wubaiji/ui/shell/dock_host.py)进入。游戏内从「编排 → 极简」打开同屏编辑区。在两端分别选一段和两台设备，切至极简，完成下面的操作后切回。对比播放头、选区、效果存储及撤销顺序。

### 统一效果创作台 `unified_studio`

- [Qt](../../src/wubaiji/ui/panels/minimal/_vm_studio.py) 替换编程器，提供起始效果、基础姿态锁、快捷参数、宏与包络、局部微调。
- **Godot 局部** [创作台](../../game/composer/desk.gd) 可编辑通道、宏和包络，保存场景或投放到所选位置。片段微调可提交到编排器。微调请求和预览信号仍需分别验证模型响应与实际舞台画面。
- **操作** 锁定基础姿态并修改宏。预览微调后分别用取消和确认结束，前者恢复原参数，后者仅提交到聚焦片段。退出后释放临时高亮。
- **视觉** 当前片段、锁定状态、曲线控制点及生效前后的差异明确。快捷参数与高级曲线在窄栏都能触达。
- **动效** 切换起始效果和微调弹层时曲线持续对应当前目标，连续请求只保留最后一次，关闭不遗留遮罩。
- **测试** [微调确认与取消](../../tests/unit/test_timeline_minimal_vm.py)，[曲线、径向菜单及录制](../../tests/ui/test_r3_minimal_timeline_regressions.py)，[游戏控制盘](../../tests/godot/test_composer_pad.gd)，[包络](../../tests/godot/test_composer_envelope.gd)，[微调](../../tests/godot/test_composer_sculpt.gd)。

### 效果存储台 `scene_vault`

- [Qt](../../src/wubaiji/ui/panels/minimal/_vm_scene_vault.py) 替换调度台，按类别和页检索槽位，捕获效果、触发、调总控并拖放到时间线。
- **Godot 局部** [效果库](../../game/composer/vault.gd) 可检索、捕获、触发、编辑和拖入场景。增改删除与片段一并送回，保留工作台未展示的参数。触发后的完整混合与真实硬件输出不在本轮验证内。
- **操作** 对同一卡片分别点按、长按、越过拖动阈值、拖出取消和成功投放。闪触松开要释放，拖动不能额外触发一次，成功投放只新增一个片段。
- **视觉** 空槽、已存、闪触、持续激活和拖动来源可辨。翻页时页号、标题、总控值与卡片一致。
- **动效** 检查闪触超时回落、拖动影子和翻页后的焦点。跨页释放不能让原槽位保持激活。
- **测试** [点按与拖动判定](../../tests/unit/test_timeline_minimal_vm.py)，[共享捕获、投放与总控](../../tests/ui/test_r3_minimal_timeline_regressions.py)，[游戏效果库](../../tests/godot/test_composer_vault.gd)，[场景交接](../../tests/godot/test_composer_transfer.gd)，[工程合并](../../tests/unit/test_stage_vault_merge.py)。

### 极简时间线 `minimal_timeline`

- [Qt](../../src/wubaiji/ui/panels/minimal/viewmodel.py) 替换经典时间线，支持占位绘制、效果投放、径向操作及后处理。[参数泳道](../../src/wubaiji/ui/panels/minimal/_vm_curves.py) 处理贝塞尔曲线和录制。
- **Godot 局部** [编排器](../../game/studio/arranger.gd) 支持按平面选序画空白片段、投放效果、移动与裁剪。新增画笔片段不能调速。径向命令、参数泳道和录制回写仍需 Qt。
- **操作** 画占位段，从存储台拖入效果，径向菜单执行切分。只给一条泳道录制，调整曲柄后撤销，核对相邻片段及未录泳道不变。
- **视觉** 窗口四角打开径向菜单，扇区、子环和键盘高亮都在可用区内。时间码、曲柄与录制灯可读。
- **动效** 由内环滑到外环再取消，不能误提交。播放时展开和收起泳道，播放头和片段横向位置保持一致。
- **测试** [扇区命中、占位及曲线](../../tests/unit/test_timeline_minimal_vm.py)，[跨页命令与撤销](../../tests/ui/test_r1_ui_wiring_regressions.py)，[共享投放](../../tests/ui/test_r3_minimal_timeline_regressions.py)，[游戏画笔](../../tests/godot/test_studio_strokes.gd)，[平面选序和整组交接](../../tests/godot/test_stage_handoff.gd)。

## 补充注册项

### 通道直接测试 `channel_controller`

- [Qt](../../src/wubaiji/ui/panels/patch/channel_controller.py) 按域及起始通道显示一页推杆并支持全部释放。它是额外注册项，单列在 26 个固定面板与 3 个极简页之外。
- **Godot 转工作台** 打开「工程 → 控制 → 通道直接测试」，或在工程菜单搜索面板名称。独立入口为 52 号，可使用 `--focus-panel channel_controller` 聚焦相同的 Qt 推杆组。打开页面不触发通道写入，人工验证使用模拟数据。
- **操作** 在假混合器设置页首和页尾，再切换起始通道。检查旧通道不被新页覆盖，全部释放后恢复底层值。
- **视觉** 每个推杆上方的通道号和下方数值对齐，翻到域末端不显示越界编号。
- **动效** 快速翻页时所有标签、滑块同步刷新，不生成写入事件。释放后全部回到对应值。
- **测试** [512 通道模型与释放](../../tests/unit/test_patch_network_audio_ai_vm.py)，[目录、启动参数及缺少插件回退](../../tests/unit/test_stage_routes.py)，[联动与重复聚焦](../../tests/ui/test_stage_live_routes_gui.py)。

## 实测记录

### Qt 舞台面板初筛

本机 `reports/round07/panel15/` 保留初筛清单 `baseline/audit.json` 和视口修正后清单 `audit.json`。两轮 Windows 缩放为 175%。用含 24 台模拟灯具的内存工程，视口为隔离占位，未开启真实渲染。每项各有三张 Qt 窗口采样，逻辑尺寸为游玩布局 1280×720、游玩布局展开 1600×900 和工程布局 1024×768。共享视口跳过抽屉展开。按 `samples[].size` 核对实际像素，例如 1280×720 这一档为 2240×1260。**这里的游玩布局运行在 Qt 舞台中。Godot 游戏须独立录制。**

复测 30 项均记录了返回与焦点恢复，模拟发送帧为 0，工程对象引用保持不变。90 张图片逐一比对 SHA-256 均与复测清单相符，本机 `index.html` 可查看原图。图集和 `findings.html` 记录的是教程分章优化前的版本。校验哈希只确认文件一致性。除两个视口入口之外的 28 项记录了面板位置变化。`sheet_y` 只说明移动轨迹被采到，`click_and_events_ms` 也只记录这次操作耗时，两者都不能给出连续帧分位数。

**共享视口遮挡**　初筛时两个入口各有 12 条可见区域不足和 5 条中心未命中。旧图 `viewer_1280x720.png`（哈希前缀 `083e48ce0228`）显示左侧入口遮挡缩放、X 轴、Z 轴。旧图 `scene3d_view_1024x768.png`（`4368077426fc`）中四个变换按钮右缘被裁。修正后这两个入口及其他 28 项的 `issues` 均为空。另见[视口留空检查](../../tests/ui/test_stage_panel_clearance.py)。真实渲染视口和按键执行次数需另测。

下表逐项限定 **1600×900 采到的动作范围**。聚焦按钮不会执行按钮命令。脚本通过设置焦点、页签或输入内容进行检查，实际鼠标命中、快捷键、内部业务修改和动效质量仍按各项复测。

| 对应面板 | 除打开与返回之外的记录 |
| --- | --- |
| `programme`、`tutorial`、`scene3d_objects`、`scene_vault` | 在各自的搜索或筛选框输入后恢复 |
| `effects` | 搜索输入恢复，预设列表滚动后回到原位置 |
| `matrix`、`scene3d_library` | 分别切到像素与媒体、配套组件页，搜索后恢复 |
| `unified_studio`、`programmer` | 分别切换颜色与摇杆、轨迹曲线，以及 Cue 库、参数包络和摇杆页 |
| `processor`、`network`、`patch` | 分别切到自映射、发现与诊断、配接表格页 |
| `audio_mod_editor` | 切到水泵、电机、阀门及自动调制分配页 |
| `viewer`、`scene3d_view` | 聚焦保存机位控件，初筛遮挡在复测中未再出现 |
| `timeline`、`minimal_timeline`、`topview`、`fixture_groups` | 分别聚焦回到起点、选择、新建组控件 |
| `monitor`、`channel_controller`、`dispatch`、`audio_mod_draw` | 聚焦数值框、滑杆或文本输入框 |
| `route_animator`、`joystick`、`ai_chat`、`scene3d_properties`、`oarsmen_stage`、`modifier_studio` | 分别聚焦播放、摇杆页、FlashAttn、滚动区、编排画布或应用按钮 |
| `clip_studio` | 仅工具区页签获得焦点，片段编辑器内部未覆盖 |

### 教程分章加载复测

在同机隔离 Windows 桌面用 Qt 舞台 1280×720，经「更多 → 教程与说明书」打开。分章前两轮首开从点击到处理完界面事件分别为 872.6 和 1078.8 毫秒，单独采样的 `timing/tutorial.txt` 中 `QTextBrowser.setSource` 用时 745 毫秒。改用[章节索引](../../src/wubaiji/ui/panels/tutorial/viewmodel.py)与[分章加载](../../src/wubaiji/ui/panels/tutorial/panel.py)后，首开 102.4 毫秒，三次复开 23.69、19.35、19.91 毫秒。该次首屏 2780 字符，目录 53 条。切换至工程布局 1024×768，跳到第七章用时 63.41 毫秒。上述结果是本机取样，不代表其他设备或稳定帧率。

新记录为 `reports/round04/tutorial-panel15.log`，对应 `reports/round07/panel15/manual_home.png`、`manual_toc.png` 和 `manual_ch7.png`。复测时还应检查跨章节链接、返回位置、搜索后阅读与中文长标题。

### 自动回归与交接实测

- 追加「通道直接测试」后，隔离 Windows 桌面运行[工作台联动](../../tests/ui/test_stage_live_routes_gui.py)，6 项通过。分别在舞台和经典布局打开实际 Qt 控件，确认 16 个推杆可见，重复请求聚焦原面板，假混合器未收到调用。该组从工作台路由处理函数开始，不覆盖游戏窗口的点击和管道连接。
- 初筛时选取 17 个 `tests/unit/` 文件，另加本手册和交接清单两份防漏测试，按 `-m unit` 运行。132 项通过，3 项 GUI 用例未选入。Godot 4.8 无头运行 [工作台路由](../../tests/godot/test_studio_routes.gd)、现场制作、原音轨、观演机位、反射调度、建造模型、建造历史及手柄几何共 8 个脚本，均返回成功。
- 新增回传能力后，工程编排、[片段微调](../../tests/unit/test_godot_sculpt.py)、坐标、效果库、入口、教程索引和文档防漏等 15 个 Python 单测文件合计 246 项通过。Godot 4.8 无头另跑 19 个脚本，覆盖编排、微调、画笔、平面、效果库、喷口参数、交接和无实时连接时的回退，均正常退出。与初筛测试有重叠，不相加。无头测试不评判光照、材质、抗锯齿或实际帧时。
- 将[公开样例](../../tests/fixtures/stage/bay_stage.dmxt)导出 5 秒、每秒 10 帧的预览，运行[交接脚本](../../tests/godot/test_stage_handoff.gd)。按指定顺序移动两台设备，画一个空白片段，放入一个场景效果，把原片段改为 1.5 倍速，新增标记并把第一台喷高设为零。无回传票据时草稿仍在。将脚本截获的实际数据交给工作台 `edit_command`，64 台中其余 62 台保持原对象，轨道共有 3 个片段。一次撤销恢复轨道、设备、子存储、标记和循环，模拟输出为 0 帧。这项验证绕开了真实进程退出和文件接收，Windows 联动另测。
- 另用[多区数控喷泉秀](../../examples/to_the_moon_fountain.dmxt)生成的 396 喷口预览，无头运行[编排与属性](../../tests/godot/test_score_edits.gd)及[缩放布局](../../tests/godot/test_score_integration.gd)，分别通过 100 和 90 项检查。在临时用户目录内用有效票据重跑前者，Godot 通过送出前 97 项检查后退出，退出码为 90。工作台 `ScenarioHarness` 调用 `receive_cues` 接收并清理 354 字节的交接文件。仅一台设备变为喷高 18.625 米、直径 47 毫米，剪辑与设备一起撤销、重做，模拟发送 0 帧。这次使用真实 Godot 子进程和无头工作台会话，未覆盖 Qt 窗口的自动聚焦。

### 怎样补录下一轮

1. 以面板 ID 关联本机 `<id>.json` 和 `samples[].image`。保留原始图片、`sha256`、`actions`、`issues`、`motion` 及执行日志。没有本机报告时，按本页各项重录，避免依赖私有演出文件。
2. Qt 与 Godot 分开记。Qt 记录工作区、停靠或抽屉布局、缩放和物理像素，Godot 记录场景、相机、渲染尺寸和界面缩放。对比同一数据集的空选、多选、长名称、窄屏和播放中状态。Qt 二维画布复核暖象牙色底及文字对比，游戏面板在白昼和夜景下检查边缘、字体和控件层次。
3. 连续录制展开、稳定、交互、反向打断和关闭。保留首帧、中间帧、末帧及时间戳。观察输入是否穿透、事件是否重复提交、滚动与焦点是否恢复、关闭后是否继续刷新。先热身，再分别统计稳定播放和交互期间的帧数、帧间隔中位数与 P95。只有一张图或一个耗时值时将动态结论留作待验。
4. 追加记录时使用下面的列。公开附件只用可分享样例和去标识的数据。私有报告留在本机，公开结论写明可重复的最小步骤。修复后保留前后两轮结果。

| 面板 ID / Qt 或 Godot | 版本 / 样例 / 布局 | 物理像素 / 缩放 | 输入 / 期望 / 实际 | 图片或片段与时间范围 | 帧数 / P50 / P95 毫秒 | 结论 / 未覆盖项 |
| --- | --- | --- | --- | --- | --- | --- |
| 每轮每端单列 | 可复现版本 | 宽×高 | 含取消或撤销 | 使用相对位置或哈希 | 缺数据写未采集 | 通过、失败或待验 |

## 如何复测

在仓库根目录运行。下列命令分开检查文档是否漏项、模型行为、真实 Windows Qt 窗口布局和 Godot 的无头逻辑。窗口用例使用隔离的测试桌面，避免干扰正常工作。Godot 示例要求已准备游戏内容并可从命令行调用 Godot 4.8。

```powershell
.venv\Scripts\python.exe -m pytest -q -m unit tests/unit/test_game_panel_acceptance.py tests/unit/test_studio_parity.py
.venv\Scripts\python.exe -m pytest -q -m unit tests/unit/test_timeline_minimal_vm.py tests/unit/test_spatial_matrix_route_vm.py
$env:QT_QPA_PLATFORM = "windows"
.venv\Scripts\python.exe -m pytest -q -m gui tests/ui/test_clip_studio_gui.py tests/ui/test_timeline_clip_detail_gui.py
godot --headless --audio-driver Dummy --path game --script "$PWD/tests/godot/test_studio_production.gd"
godot --headless --audio-driver Dummy --path game --script "$PWD/tests/godot/test_stage_handoff.gd"
godot --headless --audio-driver Dummy --path game --script "$PWD/tests/godot/test_probe_settings.gd"
godot --headless --audio-driver Dummy --path game --script "$PWD/tests/godot/test_score_edits.gd" -- --mute --linked --balanced
godot --headless --audio-driver Dummy --path game --script "$PWD/tests/godot/test_score_integration.gd" -- --mute --linked --balanced
```

要定位重复事件，可参考 Qt 的 [QSignalSpy](https://doc.qt.io/qtforpython-6/PySide6/QtTest/QSignalSpy.html) 记录信号次数。检查游戏输入坐标与动画打断时分别参阅 Godot 的 [Viewport](https://docs.godotengine.org/en/stable/classes/class_viewport.html) 和 [Tween](https://docs.godotengine.org/en/stable/classes/class_tween.html)。
