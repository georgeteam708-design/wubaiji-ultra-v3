"""Godot previews from the current MCP session, without a player, files or output."""

from __future__ import annotations

import asyncio
import json

import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.ai import McpToolInvocation
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.timeline import LoopRegion, TimelineMarker, TimelineProgram
from wubaiji.infrastructure.ai.mcp_server import EXPECTED_MCP_TOOL_NAMES
from wubaiji.infrastructure.world_maps import with_world

pytestmark = pytest.mark.unit


def test_godot_sections_are_discoverable_and_callable_under_read_only_policy() -> None:
    doc = ProjectDocument(
        metadata=ProjectMetadata(name="private-show"),
        programs=(TimelineProgram("a", audio_path="private-recording.wav"),),
        markers=(TimelineMarker(0.0, "private-cue"), TimelineMarker(2.5), TimelineMarker(4.0)),
        loop=LoopRegion(0, 6, enabled=True),
    )
    with ScenarioHarness(initial_document=with_world(doc, "tide")) as h:
        ctx = h.ctx
        runtime = ctx.mcp_runtime
        harness = ctx.ai_harness
        harness.policy_gate.set_mode("read_only")
        harness.policy_gate.set_allow_live_dmx(False)
        before = ctx.session.document
        history = ctx.undo.history()
        tools = {t.name: t for t in asyncio.run(runtime.server.list_tools())}
        assert set(tools) == set(EXPECTED_MCP_TOOL_NAMES)
        for name, section in (("read_3d_view", "godot_stage"), ("read_project", "godot_cues")):
            assert tools[name].annotations.read_only_hint
            assert section in tools[name].input_schema["properties"]["section"]["enum"]
        stage = harness.invoke_mcp_tool(McpToolInvocation("stage", "read_3d_view", {"section": "godot_stage"}), before)
        cues = harness.invoke_mcp_tool(
            McpToolInvocation("cues", "read_project", {"section": "godot_cues", "offset": 1, "limit": 1}), before
        )
        assert stage["source"] == cues["source"] == "project_snapshot"
        assert stage["live"] is cues["live"] is False
        assert stage["revision"] == cues["revision"] == str(before.revision)
        assert stage["world"] == "tide"
        assert stage["duration_s"] == 6
        assert stage["marker_count"] == cues["total"] == 3
        assert cues["audio_referenced"] is True
        assert cues["items"] == [{"index": 1, "time_s": 2.5}]
        assert cues["next_offset"] == 2
        assert cues["loop"] == {"start": 0.0, "end": 6.0, "enabled": True}
        assert "private-" not in json.dumps([stage, cues])
        assert (
            ctx.ai.invoke_mcp_tool(McpToolInvocation("same", "read_3d_view", {"section": "godot_stage"}), before)
            == stage
        )
        assert ctx.session.document is before
        assert not ctx.session.is_dirty
        assert ctx.undo.history() == history
        assert not h.sent_dmx_frames()


def test_godot_empty_session_never_claims_an_attached_player_or_other_workspace() -> None:
    with ScenarioHarness() as h:
        read = h.ctx.mcp_runtime.call_tool
        stage = read("read_3d_view", {"section": "godot_stage"})
        assert stage["world"] == ""
        assert stage["duration_s"] == stage["marker_count"] == 0
        assert stage["live"] is False
        assert "ready" not in stage
        assert "backend" in read("read_3d_view", {})
        cues = read("read_project", {"section": "godot_cues"})
        assert cues["loop"] is None
        assert cues["items"] == []
        with pytest.raises(RuntimeError, match="main project session"):
            read("read_3d_view", {"section": "godot_stage", "workspace_id": "elsewhere"})
        assert not h.sent_dmx_frames()


def test_godot_cue_pages_bound_payloads_and_preserve_zero_and_disabled_loop() -> None:
    doc = ProjectDocument(markers=tuple(TimelineMarker(i / 10) for i in range(507)), loop=LoopRegion(0, 1, False))
    with ScenarioHarness(initial_document=doc) as h:
        read = h.ctx.mcp_runtime.call_tool
        first = read("read_project", {"section": "godot_cues", "offset": -1, "limit": 100000})
        assert first["items"][0] == {"index": 0, "time_s": 0.0}
        assert len(first["items"]) == first["next_offset"] == 500
        assert first["loop"]["enabled"] is False
        assert first["audio_referenced"] is False
        last = read("read_project", {"section": "godot_cues", "offset": 500})
        assert len(last["items"]) == 7
        assert last["next_offset"] is None
        empty = read("read_project", {"section": "godot_cues", "offset": 507})
        assert empty["items"] == []
        assert empty["next_offset"] is None
        assert not h.sent_dmx_frames()
