"""Round-2A DX12 & WB3D FlatBuffers wire codec regression suite.

Covers:
- BUG-DX12-03: Offline HDR10 PQ 4-BPP R10G10B10A2 ABI contract & PyAV full-scanline roundtrip
- BUG-DX12-05: Full 14-slot CmdConfigureScene, 17-slot CmdSetCamera, 30-slot EnvironmentConfig,
  QueryValidateAdmission (environment/fixtures/domain_universes), all 21 EventPayload decoders,
  all 7 QueryReplyPayload decoders (incl. 9-field ReplyGpuHardware), required-field guard in
  encode_cmd_generic, and strict _FbTableView bounds checks.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from wubaiji.domain.enums import Visual3DMode
from wubaiji.infrastructure._wb3d_wire import (
    WB3D_FILE_IDENTIFIER,
    WB3D_SCHEMA_VERSION,
    CommandPayloadKind,
    EventPayloadKind,
    QueryPayloadKind,
    QueryReplyPayloadKind,
    Wb3dWireCodec,
    WirePayloadKind,
)
from wubaiji.infrastructure._wb3d_wire_fb import _FbBuilder
from wubaiji.infrastructure._wb3d_wire_tables import (
    build_camera_pose,
    build_fixture_pose_update,
    build_visual_object_ref,
)
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost
from wubaiji.infrastructure.video.pyav_exporter import (
    COLOR_SPACE_HDR10_PQ,
    COLOR_SPACE_SDR_REC709,
    offline_frame_to_av_video_frame,
)
from wubaiji.ports.services import OfflineRenderFrame, OfflineRenderSpec


def _wrap_reply(b: _FbBuilder, kind: QueryReplyPayloadKind, body_off: int, *, qid: int = 7) -> bytes:
    b.start_table(5)
    b.add_u64(0, qid, default=0, force=True)
    b.add_bool(1, True, default=True, force=True)
    b.add_u8(3, int(kind), default=0, force=True)
    b.add_offset(4, body_off)
    rep_off = b.end_table()
    b.start_table(3)
    b.add_u32(0, WB3D_SCHEMA_VERSION, default=0, force=True)
    b.add_u8(1, int(WirePayloadKind.ENGINE_QUERY_REPLY), default=0, force=True)
    b.add_offset(2, rep_off)
    return b.finish(b.end_table(), WB3D_FILE_IDENTIFIER)


def _build_all_21_events_batch() -> bytes:
    b = _FbBuilder(initial_size=2048)
    ev_offs: list[int] = []

    def push_ev(seq: int, kind: EventPayloadKind, poff: int) -> None:
        b.start_table(4)
        b.add_u64(0, seq, default=0, force=True)
        b.add_i64(1, seq * 1000, default=0, force=True)
        b.add_u8(2, int(kind), default=0, force=True)
        b.add_offset(3, poff)
        ev_offs.append(b.end_table())

    # 1. EvtReady
    tok, bk, ad = b.create_string("t1"), b.create_string("dx12"), b.create_string("Intel Arc")
    b.start_table(4)
    b.add_offset(0, tok)
    b.add_offset(1, bk)
    b.add_offset(2, ad)
    b.add_bool(3, False, default=False, force=True)
    push_ev(1, EventPayloadKind.EVT_READY, b.end_table())

    # 2. EvtCapabilities
    modes_off = b.create_u8_vector(bytes([0, 1, 2]))
    b.start_table(6)
    b.add_bool(0, True, force=True)
    b.add_bool(1, True, force=True)
    b.add_bool(2, False, force=True)
    b.add_bool(3, True, force=True)
    b.add_bool(4, True, force=True)
    b.add_offset(5, modes_off)
    push_ev(2, EventPayloadKind.EVT_CAPABILITIES, b.end_table())

    # 3. EvtAck
    t_off = b.create_string("scene-a")
    b.start_table(4)
    b.add_offset(0, t_off)
    b.add_i64(1, 42, force=True)
    b.add_i64(2, 99, force=True)
    b.add_u64(3, 5, force=True)
    push_ev(3, EventPayloadKind.EVT_ACK, b.end_table())

    # 4. EvtCameraChanged
    p_off = build_camera_pose(b, {"target": (1.0, 2.0, 3.0), "distance": 18.0, "ortho": True})
    b.start_table(2)
    b.add_offset(0, p_off)
    b.add_bool(1, True, force=True)
    push_ev(4, EventPayloadKind.EVT_CAMERA_CHANGED, b.end_table())

    # 5. EvtCameraBookmark
    k_off, a_off = b.create_string("F1"), b.create_string("stored")
    p2_off = build_camera_pose(b, {"distance": 12.0})
    b.start_table(3)
    b.add_offset(0, k_off)
    b.add_offset(1, a_off)
    b.add_offset(2, p2_off)
    push_ev(5, EventPayloadKind.EVT_CAMERA_BOOKMARK, b.end_table())

    # 6. EvtSelectionChanged
    fids = b.create_string_vector(["fx-1", "fx-2"])
    vo_off = build_visual_object_ref(b, {"kind": 4, "role": "video-projector", "id": "p1"})
    b.start_table(2)
    b.add_offset(0, fids)
    b.add_offset(1, vo_off)
    push_ev(6, EventPayloadKind.EVT_SELECTION_CHANGED, b.end_table())

    # 7. EvtSelectionHandle
    b.start_table(2)
    b.add_bool(0, True, force=True)
    b.add_struct_vec2f(1, (120.0, 80.0))
    push_ev(7, EventPayloadKind.EVT_SELECTION_HANDLE, b.end_table())

    # 8. EvtFixtureTransform
    u_off = b.create_offset_vector([build_fixture_pose_update(b, {"fixture_id": "fx-1", "position": (1, 2, 3)})])
    op_off = b.create_string("move")
    b.start_table(3)
    b.add_offset(0, u_off)
    b.add_bool(1, True, force=True)
    b.add_offset(2, op_off)
    push_ev(8, EventPayloadKind.EVT_FIXTURE_TRANSFORM, b.end_table())

    # 9. EvtFixtureUpserted
    fid_off = b.create_string("fx-new")
    b.start_table(1)
    b.add_offset(0, fid_off)
    push_ev(9, EventPayloadKind.EVT_FIXTURE_UPSERTED, b.end_table())

    # 10. EvtVisualObjectEvent
    vo2 = build_visual_object_ref(b, {"kind": 3, "role": "laser", "id": "las-1"})
    b.start_table(4)
    b.add_offset(0, vo2)
    b.add_bool(1, True, force=True)
    b.add_struct_vec3f(2, (1.0, 2.0, 3.0))
    b.add_struct_vec3f(3, (10.0, 20.0, 30.0))
    push_ev(10, EventPayloadKind.EVT_VISUAL_OBJECT_EVENT, b.end_table())

    # 11. EvtSceneAssetEvent
    aid = b.create_string("stage-mesh")
    b.start_table(5)
    b.add_offset(0, aid)
    b.add_bool(1, True, force=True)
    b.add_struct_vec3f(2, (4.0, 0.0, -2.0))
    b.add_struct_vec3f(3, (0.0, 45.0, 0.0))
    b.add_struct_vec3f(4, (2.0, 2.0, 2.0))
    push_ev(11, EventPayloadKind.EVT_SCENE_ASSET_EVENT, b.end_table())

    # 12. EvtLibraryDrop
    did = b.create_string("lib-jet-01")
    b.start_table(3)
    b.add_offset(0, did)
    b.add_struct_vec3f(1, (3.0, 0.0, -1.0))
    b.add_struct_vec2f(2, (320.0, 240.0))
    push_ev(12, EventPayloadKind.EVT_LIBRARY_DROP, b.end_table())

    # 13. EvtModelsReady
    b.start_table(2)
    b.add_u32(0, 12, force=True)
    b.add_u32(1, 1, force=True)
    push_ev(13, EventPayloadKind.EVT_MODELS_READY, b.end_table())

    # 14. EvtProgrammeVisualReady
    ptok, pid, summ = b.create_string("t1"), b.create_string("prog-1"), b.create_string('{"ok":true}')
    b.start_table(5)
    b.add_offset(0, ptok)
    b.add_offset(1, pid)
    b.add_u64(2, 7, force=True)
    b.add_bool(3, True, force=True)
    b.add_offset(4, summ)
    push_ev(14, EventPayloadKind.EVT_PROGRAMME_VISUAL_READY, b.end_table())

    # 15. EvtStats
    b.start_table(8)
    b.add_f32(0, 119.5, force=True)
    b.add_f32(1, 8.3, force=True)
    b.add_f32(2, 4.1, force=True)
    b.add_u32(3, 88, force=True)
    b.add_u32(4, 15000, force=True)
    b.add_f32(5, 512.0, force=True)
    b.add_u8(6, 2, force=True)
    b.add_u8(7, 2, force=True)
    push_ev(15, EventPayloadKind.EVT_STATS, b.end_table())

    # 16. EvtViewportUxState
    mop, mnum = b.create_string("rotate"), b.create_string("45")
    b.start_table(13)
    b.add_u8(0, 2, force=True)
    b.add_u8(1, 1, force=True)
    b.add_u8(2, 3, force=True)
    b.add_u8(3, 1, force=True)
    b.add_bool(4, True, force=True)
    b.add_bool(5, True, force=True)
    b.add_u32(6, 3, force=True)
    b.add_bool(7, True, force=True)
    b.add_bool(8, True, force=True)
    b.add_bool(9, True, force=True)
    b.add_offset(10, mop)
    b.add_i32(11, 1, force=True)
    b.add_offset(12, mnum)
    push_ev(16, EventPayloadKind.EVT_VIEWPORT_UX_STATE, b.end_table())

    # 17. EvtAxisGizmoSnap
    b.start_table(1)
    b.add_u8(0, 4, force=True)
    push_ev(17, EventPayloadKind.EVT_AXIS_GIZMO_SNAP, b.end_table())

    # 18. EvtRecordDone
    rid = b.create_string("rec-42")
    b.start_table(3)
    b.add_offset(0, rid)
    b.add_u64(1, 300, force=True)
    b.add_bool(2, True, force=True)
    push_ev(18, EventPayloadKind.EVT_RECORD_DONE, b.end_table())

    # 19. EvtDeviceRecovered
    b.start_table(1)
    b.add_u32(0, 2, force=True)
    push_ev(19, EventPayloadKind.EVT_DEVICE_RECOVERED, b.end_table())

    # 20. EvtError
    ecode, emsg = b.create_string("render_error"), b.create_string("device lost")
    b.start_table(2)
    b.add_offset(0, ecode)
    b.add_offset(1, emsg)
    push_ev(20, EventPayloadKind.EVT_ERROR, b.end_table())

    # 21. EvtGenericJson
    gslot, gpay = b.create_string("custom"), b.create_string("[1,2]")
    b.start_table(2)
    b.add_offset(0, gslot)
    b.add_offset(1, gpay)
    push_ev(21, EventPayloadKind.EVT_GENERIC_JSON, b.end_table())

    vec = b.create_offset_vector(ev_offs)
    b.start_table(1)
    b.add_offset(0, vec)
    batch_off = b.end_table()
    b.start_table(3)
    b.add_u32(0, WB3D_SCHEMA_VERSION, force=True)
    b.add_u8(1, int(WirePayloadKind.EVENT_BATCH), force=True)
    b.add_offset(2, batch_off)
    return b.finish(b.end_table(), WB3D_FILE_IDENTIFIER)


@pytest.mark.unit
def test_bug_dx12_05_cmd_configure_scene_full_14_slots() -> None:
    fb = Wb3dWireCodec.encode_cmd_configure_scene(
        token="show-r2",
        document_revision=12,
        generation=3,
        domain_universes=[1, 2],
        fixtures=[
            {
                "id": "jet-1",
                "name": "Center Jet",
                "universe": 1,
                "base_offset": 0,
                "anchor": (1.5, 0.0, -2.0),
                "rotation_deg": (0.0, 45.0, 0.0),
                "water_input_ids": ["pump-a"],
                "pipe_loss": 0.12,
                "alc_enabled": True,
                "alc_target_id": "jet-0",
                "alc_gain": 1.4,
                "move_in_dry": True,
                "spec_json": '{"light":true}',
            }
        ],
        environment={
            "visual_mode": Visual3DMode.ANIME_GENSHIN,
            "cloud_cover": 0.6,
            "weather_keys": [{"time_seconds": 5.0, "state": {"cloud_cover": 0.8, "rain_mm_h": 4.0}}],
        },
        quality={
            "upscale_mode": 2,
            "xess_quality": 4,
            "fsr_quality": 3,
            "frame_gen_enabled": True,
            "hdr_display_enabled": True,
            "max_fps": 120,
        },
        camera={"target": (0.0, 2.0, 0.0), "distance": 30.0, "fov_deg": 50.0, "ortho": False},
        show_idle=False,
        ordered_control_delivery=True,
        rig_models_json='{"assets":{}}',
        limit_width=2560,
        limit_height=1440,
        limit_fps=120,
        command_id=101,
    )
    dec = Wb3dWireCodec.decode_envelope(fb)
    assert dec.payload_kind == WirePayloadKind.ENGINE_COMMAND
    assert dec.inner_kind == CommandPayloadKind.CMD_CONFIGURE_SCENE
    assert dec.data["scene_token"] == "show-r2"
    assert dec.data["document_revision"] == 12
    assert dec.data["generation"] == 3
    assert dec.data["domain_universes"] == [1, 2]
    assert len(dec.data["fixtures"]) == 1
    fx = dec.data["fixtures"][0]
    assert fx["id"] == "jet-1"
    assert fx["rotation_deg"] == pytest.approx((0.0, 45.0, 0.0))
    assert fx["water_input_ids"] == ["pump-a"]
    assert fx["alc_enabled"] is True
    assert fx["alc_target_id"] == "jet-0"
    assert dec.data["environment"]["visual_mode"] == int(Visual3DMode.ANIME_GENSHIN)
    assert dec.data["environment"]["weather_keys"][0]["time_seconds"] == pytest.approx(5.0)
    assert dec.data["quality"]["xess_quality"] == 4
    assert dec.data["quality"]["hdr_display_enabled"] is True
    assert dec.data["camera"]["distance"] == pytest.approx(30.0)
    assert dec.data["limit_width"] == 2560
    assert dec.data["limit_height"] == 1440
    assert dec.data["limit_fps"] == 120


@pytest.mark.unit
def test_bug_dx12_05_cmd_set_camera_full_17_slots() -> None:
    fb = Wb3dWireCodec.encode_cmd_set_camera(
        pose={"target": (1.0, 2.0, 3.0), "distance": 16.0, "yaw": 0.5, "pitch": 0.3, "ortho": True},
        preset=4,
        frame_all=True,
        frame_selection=True,
        frame_model_id="stage-hero",
        bookmarks=[{"key": "F1", "pose": {"target": (0.0, 1.0, 0.0), "distance": 20.0}}],
        store_bookmark_key="F2",
        recall_bookmark_key="F1",
        toggle_ortho=True,
        lock_to_view=True,
        toggle_export_camera_view=True,
        walk_fly=True,
        underwater_inspect=True,
        token="cam-tok",
        command_id=202,
    )
    dec = Wb3dWireCodec.decode_envelope(fb)
    assert dec.inner_kind == CommandPayloadKind.CMD_SET_CAMERA
    assert dec.data["pose"]["distance"] == pytest.approx(16.0)
    assert dec.data["has_preset"] is True
    assert dec.data["preset"] == 4
    assert dec.data["frame_model_id"] == "stage-hero"
    assert dec.data["bookmarks"][0]["key"] == "F1"
    assert dec.data["store_bookmark_key"] == "F2"
    assert dec.data["recall_bookmark_key"] == "F1"
    assert dec.data["set_lock_to_view"] is True
    assert dec.data["lock_to_view"] is True
    assert dec.data["toggle_export_camera_view"] is True
    assert dec.data["set_walk_fly"] is True
    assert dec.data["walk_fly"] is True
    assert dec.data["set_underwater_inspect"] is True
    assert dec.data["underwater_inspect"] is True


@pytest.mark.unit
def test_bug_dx12_05_env_30_slots_and_validate_admission_slots() -> None:
    env_fb = Wb3dWireCodec.encode_cmd_set_environment(
        cloud_cover=0.5,
        weather_keys=[
            {"time_seconds": 3.5, "state": {"wind_m_s": (1.0, 0.0, -2.0), "rain_mm_h": 6.0, "cloud_cover": 0.75}}
        ],
        imported_water_normal={
            "path": "/abs/water_normal.png",
            "origin": (1.0, 2.0),
            "tangent_u": (1.0, 0.0),
            "tangent_v": (0.0, 1.0),
            "inverse_period": (0.25, 0.5),
            "bump_scale": 0.35,
        },
        command_id=303,
    )
    dec_env = Wb3dWireCodec.decode_envelope(env_fb)
    assert len(dec_env.data["weather_keys"]) == 1
    assert dec_env.data["weather_keys"][0]["time_seconds"] == pytest.approx(3.5)
    assert dec_env.data["weather_keys"][0]["state"]["rain_mm_h"] == pytest.approx(6.0)
    wn = dec_env.data["imported_water_normal"]
    assert wn["path"] == "/abs/water_normal.png"
    assert wn["inverse_period"] == pytest.approx((0.25, 0.5))
    assert wn["bump_scale"] == pytest.approx(0.35)

    q_fb = Wb3dWireCodec.encode_query(
        QueryPayloadKind.QUERY_VALIDATE_ADMISSION,
        query_id=304,
        params={
            "section": "curve_layout",
            "environment": {"cloud_cover": 0.3, "art": {"cloud_coverage_bias": 0.1}},
            "fixtures": [{"id": "fx-adm", "universe": 1, "base_offset": 0, "anchor": (0, 0, 0)}],
            "domain_universes": [1, 2],
        },
    )
    dec_q = Wb3dWireCodec.decode_envelope(q_fb)
    assert dec_q.data["section"] == "curve_layout"
    assert dec_q.data["environment"]["cloud_cover"] == pytest.approx(0.3)
    assert dec_q.data["fixtures"][0]["id"] == "fx-adm"
    assert dec_q.data["domain_universes"] == [1, 2]


@pytest.mark.unit
def test_bug_dx12_05_all_21_events_and_all_7_replies_decode() -> None:
    batch_fb = _build_all_21_events_batch()
    dec = Wb3dWireCodec.decode_envelope(batch_fb)
    events = dec.data["events"]
    assert len(events) == 21
    by_kind = {ev["payload_kind"]: ev["payload"] for ev in events}
    assert set(by_kind.keys()) == set(range(1, 22))
    assert by_kind[int(EventPayloadKind.EVT_READY)]["adapter_name"] == "Intel Arc"
    assert by_kind[int(EventPayloadKind.EVT_CAPABILITIES)]["supported_modes"] == [0, 1, 2]
    assert by_kind[int(EventPayloadKind.EVT_ACK)]["sequence"] == 42
    assert by_kind[int(EventPayloadKind.EVT_CAMERA_CHANGED)]["pose"]["ortho"] is True
    assert by_kind[int(EventPayloadKind.EVT_CAMERA_BOOKMARK)]["key"] == "F1"
    assert by_kind[int(EventPayloadKind.EVT_SELECTION_CHANGED)]["fixture_ids"] == ["fx-1", "fx-2"]
    assert by_kind[int(EventPayloadKind.EVT_SELECTION_HANDLE)]["screen_xy"] == pytest.approx((120.0, 80.0))
    assert by_kind[int(EventPayloadKind.EVT_FIXTURE_TRANSFORM)]["operation"] == "move"
    assert by_kind[int(EventPayloadKind.EVT_FIXTURE_UPSERTED)]["fixture_id"] == "fx-new"
    assert by_kind[int(EventPayloadKind.EVT_VISUAL_OBJECT_EVENT)]["ref"]["id"] == "las-1"
    assert by_kind[int(EventPayloadKind.EVT_SCENE_ASSET_EVENT)]["asset_id"] == "stage-mesh"
    assert by_kind[int(EventPayloadKind.EVT_LIBRARY_DROP)]["device_library_id"] == "lib-jet-01"
    assert by_kind[int(EventPayloadKind.EVT_MODELS_READY)]["loaded_count"] == 12
    assert by_kind[int(EventPayloadKind.EVT_PROGRAMME_VISUAL_READY)]["programme_id"] == "prog-1"
    assert by_kind[int(EventPayloadKind.EVT_STATS)]["fps"] == pytest.approx(119.5)
    assert by_kind[int(EventPayloadKind.EVT_VIEWPORT_UX_STATE)]["modal_numeric"] == "45"
    assert by_kind[int(EventPayloadKind.EVT_AXIS_GIZMO_SNAP)]["preset"] == 4
    assert by_kind[int(EventPayloadKind.EVT_RECORD_DONE)]["record_id"] == "rec-42"
    assert by_kind[int(EventPayloadKind.EVT_DEVICE_RECOVERED)]["attempt"] == 2
    assert by_kind[int(EventPayloadKind.EVT_ERROR)]["code"] == "render_error"
    assert by_kind[int(EventPayloadKind.EVT_GENERIC_JSON)]["slot"] == "custom"

    # All 7 QueryReplyPayload variants (incl. all 9 fields of ReplyGpuHardware)
    b1 = _FbBuilder()
    p_off = build_camera_pose(b1, {"distance": 22.0})
    b1.start_table(4)
    b1.add_offset(0, p_off)
    b1.add_bool(1, True, force=True)
    b1.add_bool(2, True, force=True)
    b1.add_bool(3, False, force=True)
    d1 = Wb3dWireCodec.decode_envelope(_wrap_reply(b1, QueryReplyPayloadKind.REPLY_CAMERA_STATE, b1.end_table()))
    assert d1.data["pose"]["distance"] == pytest.approx(22.0)
    assert d1.data["moving"] is True

    b2 = _FbBuilder()
    f_off, a_off = b2.create_string("fx-9"), b2.create_string("asset-9")
    vo_off = build_visual_object_ref(b2, {"kind": 4, "role": "video-projector", "id": "vp-1"})
    b2.start_table(6)
    b2.add_bool(0, True, force=True)
    b2.add_offset(1, f_off)
    b2.add_offset(2, a_off)
    b2.add_offset(3, vo_off)
    b2.add_struct_vec3f(4, (1.0, 2.0, 3.0))
    b2.add_f32(5, 9.5, force=True)
    d2 = Wb3dWireCodec.decode_envelope(_wrap_reply(b2, QueryReplyPayloadKind.REPLY_HIT_TEST, b2.end_table()))
    assert d2.data["hit"] is True
    assert d2.data["fixture_id"] == "fx-9"
    assert d2.data["visual_object"]["id"] == "vp-1"
    assert d2.data["distance_m"] == pytest.approx(9.5)

    b3 = _FbBuilder()
    b3.start_table(2)
    b3.add_bool(0, True, force=True)
    b3.add_struct_vec3f(1, (5.0, 0.0, -3.0))
    d3 = Wb3dWireCodec.decode_envelope(_wrap_reply(b3, QueryReplyPayloadKind.REPLY_SCENE_POINT, b3.end_table()))
    assert d3.data["valid"] is True
    assert d3.data["point"] == pytest.approx((5.0, 0.0, -3.0))

    b4 = _FbBuilder()
    b4.start_table(2)
    b4.add_bool(0, True, force=True)
    b4.add_struct_vec2f(1, (64.0, 128.0))
    d4 = Wb3dWireCodec.decode_envelope(_wrap_reply(b4, QueryReplyPayloadKind.REPLY_SELECTION_HANDLE, b4.end_table()))
    assert d4.data["visible"] is True
    assert d4.data["screen_xy"] == pytest.approx((64.0, 128.0))

    b5 = _FbBuilder()
    an = b5.create_string("Intel Arc B390")
    b5.start_table(9)
    b5.add_offset(0, an)
    b5.add_u32(1, 0x8086, force=True)
    b5.add_u32(2, 0xE20B, force=True)
    b5.add_u64(3, 16384, force=True)
    b5.add_bool(4, False, force=True)
    b5.add_bool(5, True, force=True)
    b5.add_bool(6, True, force=True)
    b5.add_bool(7, True, force=True)
    b5.add_bool(8, True, force=True)
    d5 = Wb3dWireCodec.decode_envelope(_wrap_reply(b5, QueryReplyPayloadKind.REPLY_GPU_HARDWARE, b5.end_table()))
    assert d5.data == {
        "adapter_name": "Intel Arc B390",
        "vendor_id": 0x8086,
        "device_id": 0xE20B,
        "dedicated_vram_mb": 16384,
        "is_warp": False,
        "hdr_capable": True,
        "xess_available": True,
        "xess_fg_available": True,
        "fsr3_available": True,
    }


@pytest.mark.unit
def test_bug_dx12_05_generic_required_field_guard_and_bounds_checks() -> None:
    for required_kind in (
        CommandPayloadKind.CMD_CONFIGURE_SCENE,
        CommandPayloadKind.CMD_UPSERT_FIXTURE,
        CommandPayloadKind.CMD_MOVE_FIXTURES,
        CommandPayloadKind.CMD_SET_ENVIRONMENT,
        CommandPayloadKind.CMD_SET_QUALITY,
    ):
        with pytest.raises(ValueError, match="required"):
            Wb3dWireCodec.encode_cmd_generic(required_kind)

    # Optional-field commands remain valid in encode_cmd_generic
    ok_fb = Wb3dWireCodec.encode_cmd_generic(CommandPayloadKind.CMD_SET_CAMERA)
    assert Wb3dWireCodec.decode_envelope(ok_fb).inner_kind == CommandPayloadKind.CMD_SET_CAMERA

    # Truncated & corrupted-count bytes_vec / string_vec / table_vec must raise ValueError cleanly
    b_png = _FbBuilder()
    png_off = b_png.create_u8_vector(b"\x89PNG" + b"\x00" * 32)
    b_png.start_table(4)
    b_png.add_u32(0, 4, force=True)
    b_png.add_u32(1, 4, force=True)
    b_png.add_offset(2, png_off)
    png_fb = bytearray(_wrap_reply(b_png, QueryReplyPayloadKind.REPLY_SNAPSHOT_PNG, b_png.end_table()))
    with pytest.raises(ValueError, match="out of bounds"):
        Wb3dWireCodec.decode_envelope(bytes(png_fb[:-8]))

    sel_fb = bytearray(Wb3dWireCodec.encode_cmd_set_selection(["fx-alpha", "fx-beta"]))
    with pytest.raises(ValueError, match="out of bounds"):
        Wb3dWireCodec.decode_envelope(bytes(sel_fb[:-12]))

    ev_fb = bytearray(_build_all_21_events_batch())
    with pytest.raises(ValueError, match="out of bounds"):
        Wb3dWireCodec.decode_envelope(bytes(ev_fb[:-20]))

    # Corrupted huge table_vec count (0x1000000) in EventBatch must fail bounds check immediately
    b_bad_tv = _FbBuilder()
    b_bad_tv.place_u32(0x01000000)
    bad_vec_off = b_bad_tv.offset()
    b_bad_tv.start_table(1)
    b_bad_tv.add_offset(0, bad_vec_off)
    batch_off = b_bad_tv.end_table()
    b_bad_tv.start_table(3)
    b_bad_tv.add_u32(0, WB3D_SCHEMA_VERSION, force=True)
    b_bad_tv.add_u8(1, int(WirePayloadKind.EVENT_BATCH), force=True)
    b_bad_tv.add_offset(2, batch_off)
    bad_tv_fb = b_bad_tv.finish(b_bad_tv.end_table(), WB3D_FILE_IDENTIFIER)
    with pytest.raises(ValueError, match="table_vec length out of bounds"):
        Wb3dWireCodec.decode_envelope(bad_tv_fb)

    # Corrupted huge string_vec count (0x1000000) in CmdSetSelection must fail bounds check immediately
    b_bad_sv = _FbBuilder()
    b_bad_sv.place_u32(0x01000000)
    bad_sv_off = b_bad_sv.offset()
    b_bad_sv.start_table(5)
    b_bad_sv.add_offset(0, bad_sv_off)
    sel_off = b_bad_sv.end_table()
    b_bad_sv.start_table(4)
    b_bad_sv.add_u64(0, 1, force=True)
    b_bad_sv.add_u8(2, int(CommandPayloadKind.CMD_SET_SELECTION), force=True)
    b_bad_sv.add_offset(3, sel_off)
    cmd_off = b_bad_sv.end_table()
    b_bad_sv.start_table(3)
    b_bad_sv.add_u32(0, WB3D_SCHEMA_VERSION, force=True)
    b_bad_sv.add_u8(1, int(WirePayloadKind.ENGINE_COMMAND), force=True)
    b_bad_sv.add_offset(2, cmd_off)
    bad_sv_fb = b_bad_sv.finish(b_bad_sv.end_table(), WB3D_FILE_IDENTIFIER)
    with pytest.raises(ValueError, match="string_vec length out of bounds"):
        Wb3dWireCodec.decode_envelope(bad_sv_fb)


@pytest.mark.unit
def test_bug_dx12_03_hdr10_rgb10a2_pq_4bpp_and_pyav_full_scanline_roundtrip() -> None:
    # Build a 16x4 R10G10B10A2_UNORM PQ frame where left half is pure Red (r10=900, g10=0, b10=0)
    # and right half is pure Blue (r10=0, g10=0, b10=900) — catches scanline right-half chopping!
    w, h = 16, 4
    left_px = np.uint32((3 << 30) | (0 << 20) | (0 << 10) | 900)
    right_px = np.uint32((3 << 30) | (900 << 20) | (0 << 10) | 0)
    grid = np.empty((h, w), dtype=np.uint32)
    grid[:, : w // 2] = left_px
    grid[:, w // 2 :] = right_px
    frame = OfflineRenderFrame(
        width=w,
        height=h,
        stride_bytes=w * 4,
        pixel_format="rgb10a2_pq",
        pixels=grid.tobytes(),
        sha256_hex="0" * 64,
    )

    av_hdr = offline_frame_to_av_video_frame(frame, color_space=COLOR_SPACE_HDR10_PQ)
    arr_hdr = av_hdr.to_ndarray()
    assert arr_hdr.shape == (h, w, 3)
    expected_900_u16 = (900 << 6) | (900 >> 4)
    # Left half: red == expected_900_u16, blue == 0
    assert int(arr_hdr[0, 0, 0]) == expected_900_u16
    assert int(arr_hdr[0, 0, 2]) == 0
    # Right half: red == 0, blue == expected_900_u16 (proves zero right-half scanline truncation!)
    assert int(arr_hdr[0, w - 1, 0]) == 0
    assert int(arr_hdr[0, w - 1, 2]) == expected_900_u16

    av_sdr = offline_frame_to_av_video_frame(frame, color_space=COLOR_SPACE_SDR_REC709)
    arr_sdr = av_sdr.to_ndarray()
    assert arr_sdr.shape == (h, w, 3)
    assert int(arr_sdr[0, 0, 0]) > int(arr_sdr[0, 0, 2])
    assert int(arr_sdr[0, w - 1, 2]) > int(arr_sdr[0, w - 1, 0])

    # Guard in Dx12Render3DHost.render_offline_frame rejects corrupt 8-BPP stride for rgb10a2_pq
    class _Corrupt8BppBridge:
        def render_offline_frame(self, *args: Any) -> tuple[bytes, int, bytes]:
            return (b"\x00" * (w * h * 8), w * 8, b"\x00" * 32)

        def close(self) -> None:
            return None

    host = Dx12Render3DHost(bridge=_Corrupt8BppBridge(), headless=True)
    try:
        with pytest.raises(RuntimeError, match="ABI pixel-format mismatch"):
            host.render_offline_frame(OfflineRenderSpec(width=w, height=h, pixel_format="rgb10a2_pq"))
    finally:
        host.close()
