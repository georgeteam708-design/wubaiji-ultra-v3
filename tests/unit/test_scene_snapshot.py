"""No window, no sockets. Verify flags, identities, replacement scopes and document history."""

from __future__ import annotations

import base64
import json
import struct
from pathlib import Path
from typing import Any

import msgspec
import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure._wb3d_wire_fb import CommandPayloadKind, _FbTableView
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.scene_snapshot import SceneSnapshotSync, import_model, local_model_path

pytestmark = pytest.mark.unit


def doc_with(*, assets: tuple[dict[str, Any], ...] = (), fills: tuple[dict[str, Any], ...] = ()) -> ProjectDocument:
    doc = ProjectDocument()
    env = msgspec.structs.replace(doc.substores.engine3d_state, scene_assets=assets, virtual_fill_points=fills)
    return msgspec.structs.replace(doc, substores=msgspec.structs.replace(doc.substores, engine3d_state=env))


def payload(b: bytes, kind: int = CommandPayloadKind.CMD_SET_SCENE_ASSETS) -> _FbTableView:
    assert b[4:8] == b"WB3D"
    envelope = _FbTableView(b, struct.unpack_from("<I", b)[0])
    command = envelope.table(2)
    assert command is not None
    assert command.u8(2) == kind
    assert command.string(1) == "main"
    body = command.table(3)
    assert body is not None
    return body


def send(sync: SceneSnapshotSync, doc: ProjectDocument, project: Path | None = None, **kwargs: Any) -> list[bytes]:
    out: list[bytes] = []
    n = sync.push(
        doc, project_file=str(project) if project else None, token="main", command_id=3, submit=out.append, **kwargs
    )
    assert n == len(out)
    return out


def test_model_reference_roundtrip_and_native_units(tmp_path: Path) -> None:
    source = tmp_path / "几何 1 # %2F.OBJ"
    source.write_text("v 0 0 0\n", encoding="ascii")
    project = tmp_path / "test.dmxt"
    base = ProjectDocument()
    new = import_model(base, source=str(source), project_file=str(project), identity="a", position=(0, 2, -3))
    assert base.substores.engine3d_state.scene_assets == ()
    assert new.substores.engine3d_state.scene_assets[0]["asset_path"] == source.name
    codec = DmxtCodec()
    loaded = codec.decode(codec.encode(new, options={"binary": True}).payload).document
    assert loaded is not None
    models, media = send(SceneSnapshotSync(), loaded, project)
    model = payload(models).table_vec(0)[0]
    assert model.string(2) == source.as_uri()
    assert model.vec3f(3) == (0, 2, -3)
    assert local_model_path(model.string(2), None) == source
    assert payload(media, CommandPayloadKind.CMD_SET_VISUAL_MEDIA).table_vec(0) == []
    second = tmp_path / "other.glb"
    second.touch()
    relinked = import_model(
        loaded, source=str(second), project_file=str(project), identity="a", position=(0, 0, 0), replace=True
    )
    assert relinked.substores.engine3d_state.scene_assets[0]["position"] == [0, 2, -3]
    assert loaded.substores.engine3d_state.scene_assets[0]["asset_path"] == source.name


@pytest.mark.parametrize(
    "source",
    [
        "asset.glb",
        r"\\server\folder\stage.obj",
        "https://invalid.test/a.obj",
        "file://host/a.obj",
        r"C:relative.obj",
        "../a.obj",
        "file:///C:/fake.obj?x=1",
        "a.obj:extra.obj",
        "a.exe",
    ],
)
def test_no_cwd_guess_or_remote_load(source: str) -> None:
    with pytest.raises(ValueError, match=r".+"):
        local_model_path(source, None)


def test_mixed_cards_preserve_zero_and_filter_bad_rows(tmp_path: Path) -> None:
    mesh = tmp_path / "sample.glb"
    mesh.touch()
    doc = doc_with(
        assets=(
            {"id": "card", "component": "scene_model"},
            {"id": "bad", "file": str(mesh), "scale": [1, 2, 3]},
            {"id": "a", "file": str(mesh), "scale": 2, "rotation_deg": [0, 90, -25], "visible": False, "locked": True},
            {"id": "a", "file": str(mesh)},
            {"id": "lamp", "component": "camera"},
            {"id": "wall", "component": "wall"},
            {"id": "drone", "component": "drone"},
            {"id": "fire", "component": "stage_pyro"},
            {"id": "projector", "component": "waterscreen_arc"},
            {"id": "laser", "component": "laser"},
        ),
        fills=(
            {"id": "f", "colorLinear": [0.2, 0, 1], "intensity": 0, "rangeMeters": 0.01},
            {"id": "skip", "enabled": False},
            {"id": "f"},
            {"id": "b", "intensity": float("nan")},
            {"id": "a", "range_m": 0},
            {"id": "old", "color": "#" + "808000"},
            {"id": "光" * 43},
        ),
    )
    sync = SceneSnapshotSync()
    m, v = send(sync, doc)
    (model,) = payload(m).table_vec(0)
    assert model.vec3f(4) == (0, 90, -25)
    assert model.vec3f(5) == (2, 2, 2)
    assert not model.bool(6, True)
    assert model.bool(7)
    lights = payload(m).table_vec(2)
    assert [light.string(0) for light in lights] == ["f", "old"]
    assert lights[0].f32(3, 1) == 0
    assert lights[0].f32(4, 15) == pytest.approx(0.01)
    assert lights[1].vec3f(2) == pytest.approx((0.21586, 0.21586, 0))
    assert len(sync.issues) == 7
    items = payload(v, CommandPayloadKind.CMD_SET_VISUAL_MEDIA).table_vec(0)
    refs = [item.table(0) for item in items]
    assert [r.u8(0) for r in refs if r] == [4, 1, 2, 4, 3]
    assert all(not item.bool(7) for item in items)


def test_calibration_cards_are_bounded_local_previews_only() -> None:
    unsafe = {"source_path": "external.mp4", "params_json": '{"local_path":"external.mp4"}'}
    doc = doc_with(
        assets=tuple(
            {"id": component, "component": component, **unsafe}
            for component in ("camera", "camera_switcher", "wall", "projector", "waterscreen_arc", "drone")
        )
    )
    original = msgspec.json.encode(doc.substores.engine3d_state)
    sync = SceneSnapshotSync()
    _, visuals = send(sync, doc)
    assert not sync.issues
    assert b"external.mp4" not in visuals
    items = payload(visuals, CommandPayloadKind.CMD_SET_VISUAL_MEDIA).table_vec(0)
    wall, projector, curtain, drone = items
    assert not drone.string(8)
    for item in (wall, projector, curtain):
        assert not item.string(2)
        card = json.loads(item.string(8))
        assert card["width"] * 9 == card["height"] * 16
        rgba = base64.b64decode(card["rgba_b64"], validate=True)
        assert len(rgba) == card["width"] * card["height"] * 4
        assert len(rgba) <= 128 * 72 * 4
        assert len(set(rgba[::4])) > 2
        assert set(rgba[3::4]) == {255}
        assert card.get("waterscreen_mask", False) is (item is curtain)
        if item is curtain:
            assert card["receive_waterscreen"] is True
            assert card["receive_ground"] is False
    assert send(sync, doc) == []
    assert send(sync, doc, force=True)[1] == visuals
    assert msgspec.json.encode(doc.substores.engine3d_state) == original


def test_large_screen_grid_keeps_preview_upload_compact() -> None:
    doc = doc_with(assets=tuple({"id": f"panel-{i}", "component": "wall"} for i in range(128)))
    _, visuals = send(SceneSnapshotSync(), doc)
    panels = payload(visuals, CommandPayloadKind.CMD_SET_VISUAL_MEDIA).table_vec(0)
    assert len(panels) == 128
    assert all(panel.string(8) for panel in panels)
    assert len(visuals) < 512 * 1024


def test_session_history_isolated_from_fixtures_and_output(tmp_path: Path) -> None:
    source = tmp_path / "stage.obj"
    source.touch()
    sync = SceneSnapshotSync()
    with ScenarioHarness(load_builtins=False) as h:
        session = h.ctx.session
        original = session.document

        def update(d: ProjectDocument) -> None:
            sync.push(d, project_file=None, token="main", command_id=d.revision, submit=h.render3d.submit_command_fb)

        stop = session.subscribe_changes(update)
        update(original)
        doc = import_model(original, source=str(source), project_file=None, identity="m", position=(4, 2, -1))
        session.replace_document(doc, label="导入模型", record_undo=True)
        assert h.ctx.commands.undo() is not None
        assert h.ctx.commands.redo() is not None
        stop()
        packets = h.render3d.submitted_commands_fb
        assert len(packets) == 5
        assert [len(payload(p).table_vec(0)) for p in packets[2:]] == [1, 0, 1]
        assert all(payload(p).bool(1) and not payload(p).bool(3) for p in packets[2:])
        assert original.patch_rev == session.document.patch_rev
        assert h.dmx.sent_frames == []


def test_partial_updates_reconfigure_reopen_and_overflow(tmp_path: Path) -> None:
    scene = ({"id": "d", "component": "drone"},)
    doc = doc_with(assets=scene, fills=tuple({"id": str(i)} for i in range(10)))
    sync = SceneSnapshotSync()
    first = send(sync, doc)
    assert len(first) == 2
    assert len(payload(first[0]).table_vec(2)) == 8
    assert len(sync.issues) == 2
    assert len(doc.substores.engine3d_state.virtual_fill_points) == 10
    assert send(sync, msgspec.structs.replace(doc, revision=50)) == []
    (refill,) = send(sync, doc, configured=True)
    assert not payload(refill).bool(1)
    assert payload(refill).bool(3)
    assert len(payload(refill).table_vec(2)) == 8
    (clear,) = send(sync, doc_with(assets=scene))
    assert not payload(clear).bool(1)
    assert payload(clear).bool(3)
    assert payload(clear).table_vec(2) == []
    (media,) = send(sync, doc_with())
    cleared = payload(media, CommandPayloadKind.CMD_SET_VISUAL_MEDIA)
    assert cleared.bool(1)
    assert cleared.table_vec(0) == []
    assert len(send(sync, doc_with(), tmp_path / "different.dmxt")) == 2
    assert len(send(sync, doc_with(), tmp_path / "different.dmxt", force=True)) == 2


def test_failure_replays_full_snapshot() -> None:
    sync = SceneSnapshotSync()
    doc = doc_with()
    send(sync, doc)
    with pytest.raises(RuntimeError, match="rejected"):
        sync.push(doc, project_file=None, token="main", command_id=1, submit=lambda _: False, configured=True)
    assert len(send(sync, doc)) == 2
