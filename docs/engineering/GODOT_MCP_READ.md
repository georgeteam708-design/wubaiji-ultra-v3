# 通过 AI Harness 查询 Godot 舞台

构建预览前，可以先查看工程选择的场景、节目长度和标记时间。已有的 `read_3d_view` 与 `read_project` 各提供一个只读分区。调用方式遵循 [MCP tools/list 与 tools/call](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)。先从 `tools/list` 检查 `section` 枚举是否包含下表中的名字。

| 工具 | arguments | 返回内容 |
| --- | --- | --- |
| `read_3d_view` | `{"section":"godot_stage"}` | 工程地图键、以米为单位的水面高度、设备数、可见场景资产数、补光点数、预览时长和标记总数 |
| `read_project` | `{"section":"godot_cues","offset":0,"limit":20}` | 按原顺序排列的标记序号与秒数、循环区、音频引用标志、标记总数和下一页位置 |

两个分区均标记 `source="project_snapshot"`、`live=false`，只读取当前 MCP 会话中的文档。单独启动的 `--mcp` 进程会创建自己的会话，无法自动读取另一个桌面进程正在编辑的节目。使用桌面当前工程时，应使用该会话已创建的 `ctx.ai_harness`。时间线和场景可能在查询期间发生变化，合并多次查询前检查 `revision` 是否一致。

- `godot_stage` 仅支持省略 `workspace_id` 或传 `main`。空地图键表示没有识别到预设地图。设备数对应工程设备，预览时长使用与 Godot 导出一致的 `PlaybackService.compute_duration`。这些字段不能判断模型加载是否成功，也不能判断当前喷头状态或帧率。
- `godot_cues` 从零计数。每页默认 100 个标记，最多 500 个。`next_offset` 为 null 时结束。循环区可为空或已停用。`audio_referenced` 仅表示工程引用了音频，不检查文件是否存在。查询不返回音频路径、标记文字或工程名。
- 两个分区都不导出文件、不启动播放器、不调用模型、不控制设备。查询不到实时游戏状态时，应直接说明缺少实时信息。

## 本地离线示例

下面用内存工程和模拟设备运行实际工具调度，不依赖 Qwen 服务。

```python
from tests.harness import ScenarioHarness
from wubaiji.domain.ai import McpToolInvocation

with ScenarioHarness() as h:
    agent = h.ctx.ai_harness
    agent.policy_gate.set_mode("read_only")
    agent.policy_gate.set_allow_live_dmx(False)
    invocation = McpToolInvocation("preview", "read_3d_view", {"section": "godot_stage"})
    stage = agent.invoke_mcp_tool(invocation, h.ctx.session.document)
    assert stage["live"] is False
    assert not h.sent_dmx_frames()
```

回归测试见 [test_mcp_godot_read.py](../../tests/unit/test_mcp_godot_read.py)。
