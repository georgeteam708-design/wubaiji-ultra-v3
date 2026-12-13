"""Stage editing never replaces the original project and rejects conflicting edits."""

from __future__ import annotations

from types import SimpleNamespace

import msgspec
import pytest

from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import LoopRegion, TimelineMarker
from wubaiji.infrastructure.godot_cues import edit_command, receive_cues, revision

pytestmark = pytest.mark.unit


def test_apply_stage_cues_and_loop_as_one_command(tmp_path, monkeypatch):
    original = ProjectDocument()
    ticket = "1" * 32
    monkeypatch.setenv("APPDATA", str(tmp_path))
    folder = tmp_path / "WubaijiUltra/Stage/inbox"
    folder.mkdir(parents=True)
    path = folder / f"{ticket}.cues"
    payload = msgspec.json.encode(
        {
            "revision": revision(original),
            "markers": [{"t": 5, "text": "水幕"}, {"t": 1, "text": "前奏"}],
            "loop": {"start": 1.4, "end": 5.1},
        }
    )
    path.write_bytes(payload)
    saved = []
    ctx = SimpleNamespace(session=SimpleNamespace(document=original), commands=SimpleNamespace(execute=saved.append))
    receive_cues(ctx, ticket)
    assert not path.exists()
    assert len(saved) == 1
    changed = saved[0].apply(original)
    assert changed.markers == (TimelineMarker(1, "前奏"), TimelineMarker(5, "水幕"))
    assert changed.loop == LoopRegion(1.4, 5.1)
    assert original.markers == ()
    assert original.loop is None
    with pytest.raises(ValueError, match="合并"):
        edit_command(changed, payload)


@pytest.mark.parametrize(
    "changes",
    [
        {"loop": {"start": 2, "end": 2}},
        {"markers": [{"t": -1, "text": "无效"}]},
        {"markers": [{"t": 1, "text": "x" * 1025}]},
        {"project": "unknown"},
    ],
)
def test_invalid_cue_changes_are_rejected(changes):
    doc = ProjectDocument()
    payload = msgspec.json.encode({"revision": revision(doc), "markers": [], "loop": None, **changes})
    with pytest.raises(ValueError, match=r"无效|Invalid LoopRegion|unknown field"):
        edit_command(doc, payload)
