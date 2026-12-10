"""Unit & opt-in visible-Windows GUI tests for Timeline Atmosphere Mode & 4-Corner Blend Pad.

Covers:
1. Pure-Python `score_semantics` (zero Qt): 6 source provenance families, trajectory-first &
   DMX-fallback series extraction, `% | DMX` headline formatting, RGB color swatch, origin
   provenance, TopView fixture minimap geometry, all 9 post-processing pills (including
   explicit zero `precharge_lead_ms=0.0`), and bounded LRU `ClipScoreCache`.
2. Pure-Python 4-corner bilinear blend math (`bilinear_corner_weights`, `blend_scene_corners`)
   verifying `w_tl + w_tr + w_bl + w_br == 1.0`, partial corner occupancy, spatial motion layer
   aggregation, and live `DispatchViewModel.apply_blend_preview` / `capture_blend_as_scene`.
3. Opt-in GUI smoke tests (`gui` fixture): `TimelineAtmosphereController` morph & unit toggle,
   `TimelinePanel` Atmosphere mode render + Warm-Ivory luminance (`L >= 190`, dark px `< 3.5%`)
   in BOTH `编程` and `氛围` modes, and `DispatchPanel` + `SceneLookBlendPad` collapsed default,
   interactive 4-corner scrub, mixer dispatch, scene capture, and Warm-Ivory luminance check.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, DmxFrame, DmxMixRequest, DmxUniverseFrame
from wubaiji.domain.effects import EffectProgramV3
from wubaiji.domain.enums import DmxLayerId, HoldMode, TrackKind
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import ClipStudioDoc, ProjectSubstores, TopViewDoc
from wubaiji.domain.timeline import (
    Clip,
    ClipEffectRef,
    ClipFadeConfig,
    ClipLightTrackingConfig,
    ClipMetadata,
    ClipPostConfig,
    ClipSequentialConfig,
    ClipTiming,
    Track,
)
from wubaiji.plugins.tracks.builtin_tracks import create_default_track_registry
from wubaiji.ports.fakes import FakeAudioEngine, FakeEventBus, FakeSettingsStore
from wubaiji.ui.panels.dispatch.viewmodel import (
    CORNER_KEYS,
    DispatchSceneItem,
    DispatchViewModel,
    bilinear_corner_weights,
    blend_scene_corners,
)
from wubaiji.ui.panels.timeline.score_semantics import (
    SOURCE_LABELS,
    ClipScoreCache,
    format_score_headline,
    format_score_value,
    resolve_clip_score,
)


class _FakeSession:
    def __init__(self, doc: ProjectDocument) -> None:
        self._doc = doc
        self._subs: list[Callable[[ProjectDocument], None]] = []

    @property
    def document(self) -> ProjectDocument:
        return self._doc

    def replace_document(
        self,
        document: ProjectDocument,
        *,
        label: str = "",
        record_undo: bool = True,
        bump_patch_rev: bool = False,
    ) -> ProjectDocument:
        _ = (label, record_undo)
        self._doc = document.with_bumped_revision(bump_patch=bump_patch_rev)
        for cb in list(self._subs):
            cb(self._doc)
        return self._doc

    def subscribe_changes(self, handler: Callable[[ProjectDocument], None]) -> Callable[[], None]:
        self._subs.append(handler)
        return lambda: self._subs.remove(handler) if handler in self._subs else None


class _FakeMixer:
    def __init__(self) -> None:
        self.submitted: list[DmxMixRequest] = []
        self.cleared: list[DmxLayerId] = []
        self._gm = 1.0
        self._uni_frames: dict[int, DmxUniverseFrame] = {}

    def grand_master(self) -> float:
        return self._gm

    def set_grand_master(self, value: float) -> None:
        self._gm = max(0.0, min(1.0, float(value)))

    def submit_layer(self, request: DmxMixRequest) -> None:
        self.submitted.append(request)
        self._uni_frames[request.universe] = DmxUniverseFrame(
            universe=request.universe,
            channels=request.channels,
            active_mask=request.active_mask,
        )

    def clear_layer(self, layer: DmxLayerId, universe: int | None = None) -> None:
        _ = universe
        self.cleared.append(layer)
        self._uni_frames.clear()

    def mix_universe(self, universe: int) -> DmxUniverseFrame:
        return self._uni_frames.get(
            universe,
            DmxUniverseFrame(universe=universe, channels=bytes(DMX_CHANNELS_PER_UNIVERSE)),
        )


def _dmx_bytes(values: dict[int, int]) -> bytes:
    buf = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    for ch1, val in values.items():
        buf[ch1 - 1] = max(0, min(255, int(val)))
    return bytes(buf)


def _build_rich_project() -> tuple[ProjectDocument, Track, dict[str, Clip]]:
    profile = FixtureProfile(
        id="prof_jet",
        name="1D数控喷泉",
        channel_count=6,
        channels=("motor_x", "pump", "dimmer", "R", "G", "B"),
    )
    fixtures = tuple(
        FixtureInstance(
            id=f"fx_{i}",
            def_id="prof_jet",
            name=f"喷头 {i + 1}",
            universe=1,
            start_channel=1 + i * 6,
            pos_x=float(i * 120),
            pos_y=float((i % 2) * 80),
        )
        for i in range(6)
    )
    topview = TopViewDoc(
        active_page_id="pg_main",
        pages=(
            {
                "id": "pg_main",
                "fixtures": {fx.id: {"x": fx.pos_x, "y": fx.pos_y} for fx in fixtures},
                "visible_fixture_ids": [fx.id for fx in fixtures],
            },
        ),
    )
    studio = ClipStudioDoc(sheets=({"id": "sheet_1", "name": "荷塘柔波方案"},))

    clip_prog = Clip(
        id="c_prog",
        track_id="trk_main",
        timing=ClipTiming(start_time=0.0, duration=3.0, hold_mode=HoldMode.LAST_FRAME),
        fade=ClipFadeConfig(fade_in=0.4, fade_in_direction="ltr"),
        sequential=ClipSequentialConfig(
            fade_groups=2,
            fade_group_sequence_mode="sequential",
            base_order_fixture_ids=("fx_0", "fx_1", "fx_2"),
        ),
        light_tracking=ClipLightTrackingConfig(enabled=True, source="pump", color="#40C4FF"),
        post=ClipPostConfig(
            smooth_preset_name="柔顺S线",
            motor_force_preset="natural",
            motor_limit_scale=0.85,
            precharge_enabled=True,
            precharge_lead_ms=0.0,
            process_sheet_id="sheet_1",
        ),
        metadata=ClipMetadata(
            label="开场推杆 2翼",
            trajectories={
                "programmer|strip|motor_x": ((0.0, 51), (3.0, 217)),
                "programmer|strip|pump": ((0.0, 0), (3.0, 235)),
            },
            score_meta={"origin_module": "programmer", "origin_action_id": "act_42"},
        ),
    )

    clip_rec = Clip(
        id="c_rec",
        track_id="trk_main",
        frames=(
            DmxFrame(universe=1, timestamp=0.0, data=_dmx_bytes({1: 30, 2: 20, 4: 240, 5: 120, 6: 40})),
            DmxFrame(universe=1, timestamp=1.5, data=_dmx_bytes({1: 220, 2: 210, 4: 255, 5: 160, 6: 60})),
            DmxFrame(universe=1, timestamp=3.0, data=_dmx_bytes({1: 60, 2: 40, 4: 180, 5: 90, 6: 30})),
        ),
        active_channels_by_universe={1: (1, 2, 4, 5, 6)},
        timing=ClipTiming(start_time=3.5, duration=3.0),
        metadata=ClipMetadata(label="Recording 01"),
    )

    clip_fx = Clip(
        id="c_fx",
        track_id="trk_main",
        timing=ClipTiming(start_time=7.0, duration=3.0),
        effect=ClipEffectRef(
            preset_name="极光涟漪 Aurora",
            effect_program_v3=EffectProgramV3(name="极光涟漪 Aurora", outputs={"dimmer": "0.8"}),
        ),
        metadata=ClipMetadata(label="极光涟漪"),
    )

    clip_disp = Clip(
        id="c_disp",
        track_id="trk_main",
        timing=ClipTiming(start_time=10.5, duration=2.5),
        metadata=ClipMetadata(label="高潮齐放", scene_id="scene_climax"),
    )

    clip_route = Clip(
        id="c_route",
        track_id="trk_main",
        timing=ClipTiming(start_time=13.5, duration=2.5),
        metadata=ClipMetadata(label="环湖路径火车"),
    )

    clip_cmd = Clip(
        id="c_cmd",
        track_id="trk_main",
        timing=ClipTiming(start_time=16.5, duration=2.0),
        effect=ClipEffectRef(preset_name="cmd", is_preset_clip=True),
        metadata=ClipMetadata(label="复位归零"),
    )

    clips_map = {
        "programmer_step": clip_prog,
        "recorded_fx": clip_rec,
        "effect": clip_fx,
        "dispatch": clip_disp,
        "route": clip_route,
        "command": clip_cmd,
    }
    trk = Track(id="trk_main", name="主水幕 DMX", kind=TrackKind.DMX, clips=tuple(clips_map.values()))
    cam_trk = Track(id="trk_cam", name="机位轨", kind=TrackKind.CAMERA, universes=())
    doc = ProjectDocument(
        fixture_profiles=(profile,),
        fixtures=fixtures,
        tracks=(trk, cam_trk),
        substores=ProjectSubstores(topview_state=topview, clip_studio_state=studio),
    )
    return doc, trk, clips_map


def _make_ctx(doc: ProjectDocument) -> SimpleNamespace:
    return SimpleNamespace(
        session=_FakeSession(doc),
        mixer=_FakeMixer(),
        events=FakeEventBus(),
        settings=FakeSettingsStore(),
        audio=FakeAudioEngine(),
        track_types=create_default_track_registry(),
    )


# =============================================================================
# 1. Pure-Python Score Semantics Tests (Zero Qt)
# =============================================================================


@pytest.mark.unit
def test_score_semantics_imports_with_zero_qt() -> None:
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "import wubaiji.ui.panels.timeline.score_semantics; "
                "import wubaiji.ui.panels.dispatch.viewmodel; "
                "assert 'PySide6' not in sys.modules; "
                "assert 'PyQt6' not in sys.modules"
            ),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0, probe.stderr


@pytest.mark.unit
def test_score_semantics_six_source_families_units_minimap_and_post_ops() -> None:
    doc, trk, clips = _build_rich_project()
    cache = ClipScoreCache(max_entries=32)

    # All 6 color-coded source-provenance families resolve accurately
    for expected_kind, clip in clips.items():
        score = resolve_clip_score(clip, track=trk, project=doc, display_unit="percent", cache=cache)
        assert score["source_kind"] == expected_kind
        assert score["source_label"] == SOURCE_LABELS[expected_kind]

    # Programmer step: trajectory-first priority, dynamic % vs DMX headline, origin & minimap & post-ops
    prog_pct = resolve_clip_score(clips["programmer_step"], track=trk, project=doc, display_unit="percent", cache=cache)
    prog_dmx = resolve_clip_score(clips["programmer_step"], track=trk, project=doc, display_unit="dmx", cache=cache)
    assert prog_pct["headline"] == "电机 X  20% → 85%"
    assert prog_dmx["headline"] == "电机 X  51 → 217"
    assert prog_pct["channel_series"][0]["origin"] == "control_trajectory"
    assert prog_pct["origin_module"] == "programmer"
    assert prog_pct["origin_action_id"] == "act_42"
    assert "2翼" in prog_pct["wing_block_tags"]
    assert prog_pct["rgb_swatch"] == [64, 196, 255]

    # Embedded TopView minimap highlights exact 3/6 active fixtures
    fmap = prog_pct["fixture_map"]
    assert fmap["active_count"] == 3
    assert fmap["total_count"] == 6
    assert fmap["type_label"] == "1D数控喷泉"
    assert len(fmap["dots"]) == 6

    # All post-ops translated, including explicit zero precharge_lead_ms=0.0 preserved as 0ms
    op_kinds = {op["kind"]: op["label"] for op in prog_pct["post_ops"]}
    assert {
        "direction",
        "smooth",
        "motor_opt",
        "hold",
        "light_track",
        "precharge",
        "fade",
        "limiter",
        "studio_sheet",
    } <= set(op_kinds.keys())
    assert op_kinds["precharge"] == "泵预充 0ms"
    assert op_kinds["studio_sheet"] == "Studio · 荷塘柔波方案"

    # DMX fallback clip derives RGB swatch and multi-channel series from DMX frames
    rec_score = resolve_clip_score(clips["recorded_fx"], track=trk, project=doc, display_unit="percent", cache=cache)
    assert rec_score["channel_series"][0]["origin"] == "dmx_fallback"
    assert rec_score["rgb_swatch"] is not None
    r_sw, g_sw, b_sw = rec_score["rgb_swatch"]
    assert r_sw >= 250
    assert 155 <= g_sw <= 160
    assert 55 <= b_sw <= 60

    # Cache hit & invalidation
    assert len(cache) >= 6
    cache.invalidate("c_prog")
    assert format_score_value(0.5, 128, "dmx") == "128"
    assert format_score_headline(prog_pct, "dmx") == "电机 X  51 → 217"


# =============================================================================
# 2. Pure-Python 4-Corner Bilinear Blend Math & Live Mixer ViewModel Tests
# =============================================================================


@pytest.mark.unit
@pytest.mark.parametrize(
    ("nx", "ny"),
    [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0), (0.5, 0.5), (0.27, 0.73), (-0.4, 1.9)],
)
def test_bilinear_corner_weights_sum_to_one(nx: float, ny: float) -> None:
    w = bilinear_corner_weights(nx, ny)
    assert set(w.keys()) == set(CORNER_KEYS)
    assert all(0.0 <= v <= 1.0 for v in w.values())
    assert sum(w.values()) == pytest.approx(1.0, abs=1e-9)

    # Partial occupancy (2 corners) still normalizes cleanly to 1.0
    w_two = bilinear_corner_weights(nx, ny, occupied={"tl", "br"})
    assert set(w_two.keys()) == {"tl", "br"}
    assert sum(w_two.values()) == pytest.approx(1.0, abs=1e-9)


@pytest.mark.unit
def test_blend_scene_corners_and_dispatch_live_mixer_capture() -> None:
    doc, _trk, _clips = _build_rich_project()
    ctx = _make_ctx(doc)
    vm = DispatchViewModel(ctx)

    s_tl = DispatchSceneItem(
        scene_id="s_tl",
        name="暖金开场",
        fixture_ids=("fx_0", "fx_1"),
        channel_values={"pump": 200, "R": 255, "B": 0},
    )
    s_tr = DispatchSceneItem(
        scene_id="s_tr",
        name="海蓝浪涌",
        fixture_ids=("fx_0", "fx_1"),
        channel_values={"pump": 100, "R": 0, "B": 240},
    )
    s_bl = {
        "id": "s_bl",
        "name": "舟行玫瑰",
        "entries": [{"node": {"panel": "spatial_motion", "fixture_ids": ["fx_2"]}, "state": {"radius": 4.0}}],
        "channel_values": {"pump": 40, "R": 120, "B": 120},
    }
    s_br = DispatchSceneItem(
        scene_id="s_br",
        name="满瀑高潮",
        fixture_ids=("fx_0",),
        channel_values={"pump": 255, "R": 255, "B": 255},
    )

    center = blend_scene_corners({"tl": s_tl, "tr": s_tr, "bl": s_bl, "br": s_br}, 0.5, 0.5)
    assert sum(center["weights"].values()) == pytest.approx(1.0, abs=1e-9)
    assert center["blended_channels"]["pump"] == round((200 + 100 + 40 + 255) * 0.25)
    assert center["blended_params"]["radius"] == pytest.approx(1.0)
    assert len(center["spatial_motion"]) == 1
    assert set(center["fixture_ids"]) == {"fx_0", "fx_1", "fx_2"}

    # Live mixer submission & capture as new scene card
    assert vm.apply_blend_preview(center) is True
    assert ctx.mixer.submitted[-1].layer == DmxLayerId.EFFECT
    assert ctx.mixer.submitted[-1].source_id == "dispatch_blend_pad"

    captured = vm.capture_blend_as_scene(center, name="黄金混合卡")
    assert captured.name == "黄金混合卡"
    assert captured.channel_values["pump"] == center["blended_channels"]["pump"]
    assert vm.get_scene(captured.scene_id) is not None


# =============================================================================
# 3. Visible-Window Qt GUI Smoke & Warm-Ivory Luminance Tests
# =============================================================================


@pytest.mark.gui
def test_timeline_atmosphere_controller_toggle_paint_and_warm_ivory_luma(gui: Any) -> None:
    from tools.quality.visual_metrics import MAX_CANVAS_DARK_RATIO, MIN_CANVAS_LUMA, evaluate_canvas_luminance

    from wubaiji.ui.panels.timeline.atmosphere_mode import ATMOSPHERE_TRACK_HEIGHT
    from wubaiji.ui.panels.timeline.panel import TimelinePanel
    from wubaiji.ui.theme.fonts import build_editor_ivory_palette
    from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

    gui.setStyle("Fusion")
    gui.setPalette(build_editor_ivory_palette())
    apply_master_stylesheet(gui)

    doc, _trk, _clips = _build_rich_project()
    ctx = _make_ctx(doc)
    panel = TimelinePanel(ctx)
    try:
        panel.resize(1120, 420)
        panel.show()
        gui.processEvents()

        # Default on boot MUST remain Programming mode (`atmosphere_mode == False`)
        assert panel.atmosphere_mode is False
        assert panel.atmosphere_controller.progress() == pytest.approx(0.0)
        assert panel.toolbar.unit_switch.isVisible() is False

        rows_prog = panel.view_model.track_rows()
        base_dmx_h = rows_prog[0].base_height
        base_cam_h = rows_prog[1].base_height
        assert base_dmx_h < ATMOSPHERE_TRACK_HEIGHT

        # Warm-Ivory luminance check in Programming mode
        prog_img = panel.canvas.grab().toImage()
        prog_luma = evaluate_canvas_luminance(
            prog_img,
            surface_name="timeline:programming",
            min_median_luma=MIN_CANVAS_LUMA,
            max_dark_ratio=MAX_CANVAS_DARK_RATIO,
        )
        assert prog_luma.passed, f"Programming canvas failed Warm-Ivory gate: {prog_luma}"

        # Switch to Atmosphere / Musical-Score Mode
        panel.set_atmosphere_mode(True, animate=False)
        gui.processEvents()
        assert panel.atmosphere_mode is True
        assert panel.atmosphere_controller.progress() == pytest.approx(1.0)
        assert panel.toolbar.unit_switch.isVisible() is True

        rows_atmo = panel.view_model.track_rows()
        assert rows_atmo[0].base_height == ATMOSPHERE_TRACK_HEIGHT
        assert rows_atmo[1].base_height == base_cam_h  # camera track stays compact

        # Switch numeric unit to DMX & multi-channel overlay
        panel.set_atmosphere_unit("dmx")
        panel.atmosphere_controller.set_clip_channel("c_prog", "__all__")
        gui.processEvents()
        assert panel.atmosphere_controller.display_unit() == "dmx"

        # Warm-Ivory luminance check in Atmosphere mode
        atmo_img = panel.canvas.grab().toImage()
        atmo_luma = evaluate_canvas_luminance(
            atmo_img,
            surface_name="timeline:atmosphere",
            min_median_luma=MIN_CANVAS_LUMA,
            max_dark_ratio=MAX_CANVAS_DARK_RATIO,
        )
        assert atmo_luma.passed, f"Atmosphere canvas failed Warm-Ivory gate: {atmo_luma}"
    finally:
        panel.close()
        panel.deleteLater()
        gui.processEvents()


@pytest.mark.gui
def test_dispatch_scene_blend_pad_toggle_scrub_capture_and_warm_ivory_luma(gui: Any) -> None:
    from tools.quality.visual_metrics import MAX_CANVAS_DARK_RATIO, MIN_CANVAS_LUMA, evaluate_canvas_luminance

    from wubaiji.ui.panels.dispatch.panel import DispatchPanel
    from wubaiji.ui.theme.fonts import build_editor_ivory_palette
    from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

    gui.setStyle("Fusion")
    gui.setPalette(build_editor_ivory_palette())
    apply_master_stylesheet(gui)

    doc, _trk, _clips = _build_rich_project()
    ctx = _make_ctx(doc)
    panel = DispatchPanel(ctx)
    try:
        panel.resize(760, 520)
        panel.show()
        gui.processEvents()

        # Seed 4 scenes into Dispatch
        s1 = panel.view_model.add_scene("暖金开场", channel_values={"pump": 220, "R": 255, "G": 180})
        s2 = panel.view_model.add_scene("苍蓝涟漪", channel_values={"pump": 140, "B": 240})
        s3 = panel.view_model.add_scene("紫极脉冲", channel_values={"pump": 90, "R": 180, "B": 255})
        s4 = panel.view_model.add_scene("白虹齐放", channel_values={"pump": 255, "R": 255, "G": 255, "B": 255})

        # Compact collapsed default state
        assert panel.blend_pad.is_expanded() is False

        # Expand 4-Corner Blend Pad & verify auto-assignment + interactive 2D scrub
        panel.set_blend_pad_expanded(True)
        gui.processEvents()
        assert panel.blend_pad.is_expanded() is True
        assert set(panel.blend_pad.corners().keys()) == {"tl", "tr", "bl", "br"}

        blend = panel.blend_pad.scrub_puck(0.25, 0.75)
        gui.processEvents()
        assert sum(blend["weights"].values()) == pytest.approx(1.0, abs=1e-9)
        assert blend["source_scene_ids"] == [s1.scene_id, s2.scene_id, s3.scene_id, s4.scene_id]
        assert any(req.source_id == "dispatch_blend_pad" for req in ctx.mixer.submitted)

        # Capture blended scene card directly into Dispatch SceneVault
        before_count = len(panel.view_model.scenes())
        panel.blend_pad.capture_current_blend()
        gui.processEvents()
        assert len(panel.view_model.scenes()) == before_count + 1

        # Warm-Ivory luminance check on expanded Blend Pad
        pad_img = panel.blend_pad.grab().toImage()
        pad_luma = evaluate_canvas_luminance(
            pad_img,
            surface_name="dispatch:blend_pad",
            min_median_luma=MIN_CANVAS_LUMA,
            max_dark_ratio=MAX_CANVAS_DARK_RATIO,
        )
        assert pad_luma.passed, f"SceneLookBlendPad failed Warm-Ivory gate: {pad_luma}"
    finally:
        panel.close()
        panel.deleteLater()
        gui.processEvents()
