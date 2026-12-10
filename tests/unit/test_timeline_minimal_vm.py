"""Tier-1 headless unit tests for Timeline, Minimal Mode, and Clip Studio ViewModels.

Runs in <1s with ZERO QApplication / PySide6 / PyQt6 imports.
Cross-checks exact Minimal Mode SceneVault defaults and 8-sector Liquid Glass radial menu
geometry/angles/labels/icons against `golden_baselines/feature_ui_parity_manifest.json`.
"""

from __future__ import annotations

import ast
import json
import math
import re
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from wubaiji.domain.ai import AIPlanProposal, AIPlanStep
from wubaiji.domain.audio import BeatGrid, MusicStructureEvent
from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, DmxFrame, DmxMixRequest
from wubaiji.domain.effects import ClipPostProgram, CurveMapping, CurvePoint, EffectMacroSpec, EffectProgramV3
from wubaiji.domain.enums import (
    ClipRunMode,
    DmxLayerId,
    HoldMode,
    MotorForcePreset,
    PlaybackState,
    SpatialScope,
    TrackKind,
    UiMode,
)
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipEffectRef, ClipMetadata, ClipPostConfig, ClipTiming, Track
from wubaiji.plugins.tracks.builtin_tracks import create_default_track_registry
from wubaiji.ports.fakes import FakeAIProvider, FakeAudioEngine, FakeEventBus, FakeSettingsStore
from wubaiji.ports.registries import IPanelDescriptor
from wubaiji.ports.services import PlaybackTelemetry
from wubaiji.ui.panels.clip_studio import get_panel_descriptors as get_clip_studio_descriptors
from wubaiji.ui.panels.clip_studio import register_panels as register_clip_studio_panels
from wubaiji.ui.panels.clip_studio.viewmodel import ClipStudioViewModel, UpdateClipSubstructCommand
from wubaiji.ui.panels.minimal import get_panel_descriptors as get_minimal_descriptors
from wubaiji.ui.panels.minimal import register_panels as register_minimal_panels
from wubaiji.ui.panels.minimal.viewmodel import (
    CLICK_VS_DRAG_THRESHOLD_PX,
    DEAD_ZONE_PX,
    DIRECTION_SECTORS,
    DIRECTION_SUBRING_TRIGGER_RADIUS_PX,
    DRAG_GHOST_SIZE_PX,
    EDGE_CENTER_ADOPT_MS,
    FLASH_RELEASE_MS,
    GROUP_COUNT_CHOICES,
    HOLD_MODES,
    MIN_PLACEHOLDER_DURATION_S,
    OBJECT_NAME_DIRECTION,
    OBJECT_NAME_PRIMARY,
    PLACEHOLDER_LABEL,
    PRESS_HOLD_OPEN_MS,
    PRIMARY_SECTORS,
    RATE_CHOICES,
    SCENE_MIME,
    SCENE_SETTINGS_PREFIX,
    SLOTS_PER_PAGE,
    STUDIO_STARTERS,
    TILE_HEIGHT_PX,
    TILE_ORBIT_PX,
    TILE_WIDTH_PX,
    WHEEL_ANGLES_DEG,
    WHEEL_CUSHION_PX,
    WHEEL_DIAMETER_PX,
    MinimalTimelineViewModel,
    ParameterLanesViewModel,
    RadialMenuGeometry,
    RadialMenuStateMachine,
    Rect2D,
    SceneVaultItem,
    SceneVaultViewModel,
    UnifiedStudioViewModel,
    add_curve_point,
    delete_curve_point,
    move_bezier_handle,
    move_curve_point,
    shape_curve_segment,
)
from wubaiji.ui.panels.scene3d import register_panels as register_scene3d_panels
from wubaiji.ui.panels.scene3d.catalog import AUXILIARY_COMPONENTS, load_builtin_device_cards
from wubaiji.ui.panels.scene3d.viewmodel import Scene3DViewModel
from wubaiji.ui.panels.timeline import get_panel_descriptors as get_timeline_descriptors
from wubaiji.ui.panels.timeline import register_panels as register_timeline_panels
from wubaiji.ui.panels.timeline.viewmodel import (
    ALL_CANONICAL_TRACK_KINDS,
    SNAP_BAR,
    SNAP_FRAME,
    SNAP_OFF,
    SNAP_SEC,
    TimelineViewModel,
    format_mmss_ff,
    parse_mmss_ff,
)

pytestmark = pytest.mark.unit

MANIFEST_PATH = Path(__file__).resolve().parents[2] / "golden_baselines" / "feature_ui_parity_manifest.json"


# ── Lightweight Headless L1 Service Fakes ────────────────────────────────────


class _FakeSession:
    def __init__(self, doc: ProjectDocument) -> None:
        self._doc = doc
        self.history: list[tuple[str, ProjectDocument]] = []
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
        bumped = document.with_bumped_revision(bump_patch=bump_patch_rev)
        if record_undo:
            self.history.append((label, self._doc))
        self._doc = bumped
        for cb in list(self._subs):
            cb(self._doc)
        return self._doc

    def subscribe_changes(self, handler: Callable[[ProjectDocument], None]) -> Callable[[], None]:
        self._subs.append(handler)
        return lambda: self._subs.remove(handler) if handler in self._subs else None


class _FakeCommandBus:
    def __init__(self, session: _FakeSession) -> None:
        self._session = session
        self.executed: list[Any] = []

    def execute(self, cmd: Any) -> Any:
        self.executed.append(cmd)
        if hasattr(cmd, "document"):
            return self._session.replace_document(
                cmd.document,
                label=getattr(cmd, "label", ""),
                bump_patch_rev=bool(getattr(cmd, "bump_patch_rev", False)),
            )
        if isinstance(cmd, dict) and "document" in cmd:
            return self._session.replace_document(cmd["document"], label=str(cmd.get("label", "")))
        return None


class _FakePlayback:
    def __init__(self) -> None:
        self.state = PlaybackState.IDLE
        self.pos = 0.0
        self.calls: list[tuple[str, Any]] = []

    def play(self, *, start_time_s: float | None = None) -> None:
        if start_time_s is not None:
            self.pos = start_time_s
        self.state = PlaybackState.PLAYING
        self.calls.append(("play", self.pos))

    def pause(self) -> None:
        self.state = PlaybackState.PAUSED
        self.calls.append(("pause", self.pos))

    def stop(self) -> None:
        self.state = PlaybackState.IDLE
        self.pos = 0.0
        self.calls.append(("stop", 0.0))

    def seek(self, position_s: float) -> None:
        self.pos = position_s
        self.calls.append(("seek", position_s))

    def telemetry(self) -> PlaybackTelemetry:
        return PlaybackTelemetry(state=self.state, position_s=self.pos)


class _FakeSelection:
    def __init__(self) -> None:
        self.selected_clip_ids: tuple[str, ...] = ()
        self.selected_track_ids: tuple[str, ...] = ()
        self.selected_fixture_ids: tuple[str, ...] = ()

    def set_clips(self, ids: tuple[str, ...]) -> None:
        self.selected_clip_ids = tuple(ids)

    def set_tracks(self, ids: tuple[str, ...]) -> None:
        self.selected_track_ids = tuple(ids)

    def set_fixtures(self, ids: tuple[str, ...]) -> None:
        self.selected_fixture_ids = tuple(ids)


class _FakeMixer:
    def __init__(self) -> None:
        self.submitted: list[DmxMixRequest] = []
        self.cleared: list[DmxLayerId] = []

    def submit_layer(self, request: DmxMixRequest) -> None:
        self.submitted.append(request)

    def clear_layer(self, layer: DmxLayerId, universe: int | None = None) -> None:
        _ = universe
        self.cleared.append(layer)


class _FakeAIRegistry:
    def __init__(self, providers: tuple[FakeAIProvider, ...]) -> None:
        self._providers = providers

    def list_providers(self) -> tuple[FakeAIProvider, ...]:
        return self._providers

    def get_provider(self, provider_id: str) -> FakeAIProvider | None:
        return next((p for p in self._providers if p.provider_id == provider_id), None)


class _FakeAIService:
    def __init__(self, sculpt_payload: dict[str, Any]) -> None:
        self._payload = sculpt_payload
        self.calls: list[tuple[Any, str | None]] = []

    def run_mode(
        self,
        request: Any,
        document: ProjectDocument,
        *,
        provider_id: str | None = None,
        is_cancelled: Any = None,
    ) -> AIPlanProposal:
        _ = (document, is_cancelled)
        self.calls.append((request, provider_id))
        return AIPlanProposal(
            proposal_id="prop_1",
            request_id=request.request_id,
            mode_id=request.mode_id,
            summary="micro sculpt",
            steps=(AIPlanStep(step_id="s1", action="micro_sculpt", arguments=dict(self._payload)),),
        )


class _FakeWorkspaceRegistry:
    def __init__(self) -> None:
        self.panels: dict[str, IPanelDescriptor] = {}

    def register_panel(self, panel: IPanelDescriptor) -> None:
        self.panels[panel.descriptor.panel_id] = panel


def _frame_bytes(ch_map: dict[int, int]) -> bytes:
    buf = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    for ch, val in ch_map.items():
        buf[ch - 1] = val
    return bytes(buf)


def _make_ctx(doc: ProjectDocument | None = None) -> SimpleNamespace:
    if doc is None:
        profile = FixtureProfile(
            id="prof_rgbw",
            name="RGBW Fountain Light",
            channel_count=4,
            channels=("dimmer", "R", "G", "B"),
        )
        fixture = FixtureInstance(id="fx_1", def_id="prof_rgbw", name="Jet 1", universe=1, start_channel=1)
        effect_v3 = EffectProgramV3(
            name="Ripple",
            macros=(
                EffectMacroSpec("macro_1", "速度", 0.0, 1.0, 0.5),
                EffectMacroSpec("macro_2", "幅度", 0.0, 1.0, 0.8),
                EffectMacroSpec("macro_3", "相位", 0.0, 1.0, 0.2),
            ),
            outputs={"dimmer": "macro_1"},
        )
        post = ClipPostProgram(name="Pulse", outputs={"dimmer": "v * param_1"}, parameters={"param_1": 0.5})
        clip1 = Clip(
            id="c1",
            track_id="t_dmx",
            frames=(
                DmxFrame(universe=1, timestamp=0.0, data=_frame_bytes({1: 100})),
                DmxFrame(universe=1, timestamp=1.0, data=_frame_bytes({1: 200})),
                DmxFrame(universe=1, timestamp=3.0, data=_frame_bytes({1: 255})),
            ),
            timing=ClipTiming(start_time=2.0, duration=4.0, source_duration=4.0),
            effect=ClipEffectRef(preset_name="Ripple", effect_program_v3=effect_v3),
            post=ClipPostConfig(post_process_programs=(post,)),
            metadata=ClipMetadata(label="Clip One"),
        )
        clip2 = Clip(
            id="c2",
            track_id="t_dmx",
            timing=ClipTiming(start_time=8.0, duration=2.0, source_duration=2.0),
            metadata=ClipMetadata(label="Clip Two"),
        )
        doc = ProjectDocument(
            fixture_profiles=(profile,),
            fixtures=(fixture,),
            tracks=(
                Track(id="t_dmx", name="Main DMX", kind=TrackKind.DMX, clips=(clip1, clip2)),
                Track(id="t_vid", name="Stage Video", kind=TrackKind.VIDEO, universes=()),
            ),
        )
    session = _FakeSession(doc)
    commands = _FakeCommandBus(session)
    providers = (
        FakeAIProvider(provider_id="qwen4_local_vulkan", supports_grammar=True, available=True),
        FakeAIProvider(provider_id="openrouter_custom", supports_grammar=False, available=True),
        FakeAIProvider(provider_id="studio_relay_v2", supports_grammar=True, available=False),
    )
    return SimpleNamespace(
        session=session,
        commands=commands,
        playback=_FakePlayback(),
        selection=_FakeSelection(),
        events=FakeEventBus(),
        settings=FakeSettingsStore(),
        mixer=_FakeMixer(),
        audio=FakeAudioEngine(),
        track_types=create_default_track_registry(),
        ai_registry=_FakeAIRegistry(providers),
        ai=_FakeAIService(
            {
                "shift_ms": 500,
                "stagger_ms": 250,
                "fade_in_ms": 400,
                "fade_out_ms": 600,
                "rate_cent": 150,
                "alternate": False,
                "curve": "exp",
            }
        ),
    )


# ── 1. Headless Zero-Qt & Registration Invariant Tests ───────────────────────


def test_viewmodels_and_registration_require_zero_qt() -> None:
    assert "PyQt6" not in sys.modules
    repo_root = Path(__file__).resolve().parents[2]
    panel_dirs = [
        repo_root / "src" / "wubaiji" / "ui" / "panels" / name
        for name in ("scene3d", "timeline", "minimal", "clip_studio")
    ]
    hex_re = re.compile(r"^#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$")
    # Commercial discipline AST audit across all owned packages:
    # zero PyQt6, zero QGraphicsView, zero inline setStyleSheet, zero hardcoded #RRGGBB,
    # zero files > 900 LOC, zero PySide6 in viewmodel/_vm_*/catalog/__init__, zero cross-panel/shell imports.
    for pdir in panel_dirs:
        for py_file in sorted(pdir.glob("*.py")):
            src = py_file.read_text(encoding="utf-8")
            assert len(src.splitlines()) <= 900, f"{py_file.name} exceeds 900 LOC"
            tree = ast.parse(src, filename=str(py_file))
            imported_mods: list[str] = []
            imported_names: list[str] = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported_mods.extend(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    if node.module:
                        imported_mods.append(node.module)
                    imported_names.extend(alias.name for alias in node.names)
                elif (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "setStyleSheet"
                ):
                    raise AssertionError(f"{py_file} contains forbidden inline setStyleSheet()")
                elif isinstance(node, ast.Constant) and isinstance(node.value, str) and hex_re.match(node.value):
                    raise AssertionError(f"{py_file} contains hardcoded hex literal {node.value!r}")
                elif isinstance(node, ast.Name) and node.id in ("TIMELINE_PALETTE", "MINIMAL_PALETTE"):
                    raise AssertionError(f"{py_file} references deleted palette {node.id}")
            is_headless_mod = py_file.name in ("viewmodel.py", "__init__.py", "catalog.py") or py_file.name.startswith(
                "_vm_"
            )
            for mod in imported_mods:
                assert not mod.startswith("PyQt6"), f"{py_file.name} imports PyQt6"
                assert not mod.startswith("wubaiji.ui.panels."), f"{py_file.name} cross-imports {mod}"
                assert not mod.startswith("wubaiji.ui.shell"), f"{py_file.name} imports shell {mod}"
                if is_headless_mod:
                    assert not mod.startswith("PySide6"), f"{py_file.name} must have zero PySide6 imports"
            assert "QGraphicsView" not in imported_names, f"{py_file.name} uses forbidden QGraphicsView"

    ctx = _make_ctx()
    reg = _FakeWorkspaceRegistry()
    register_scene3d_panels(reg, ctx)
    register_timeline_panels(reg, ctx)
    register_minimal_panels(reg, ctx)
    register_clip_studio_panels(reg, ctx)

    assert set(reg.panels.keys()) == {
        "scene3d_library",
        "scene3d_objects",
        "scene3d_properties",
        "timeline",
        "minimal_timeline",
        "scene_vault",
        "unified_studio",
        "clip_studio",
    }
    assert reg.panels["minimal_timeline"].descriptor.title == "极简时间线"
    assert reg.panels["scene_vault"].descriptor.title == "效果存储台"
    assert reg.panels["unified_studio"].descriptor.title == "统一效果创作台"
    assert reg.panels["clip_studio"].descriptor.shortcut == "Ctrl+8"
    assert UiMode.MINIMAL in reg.panels["minimal_timeline"].descriptor.supported_ui_modes
    assert len(get_timeline_descriptors(ctx)) == 1
    assert len(get_minimal_descriptors(ctx)) == 3
    assert len(get_clip_studio_descriptors(ctx)) == 1


# ── 2. TimelineViewModel Tests ───────────────────────────────────────────────


def test_timeline_viewport_zoom_pan_fit_and_timecode() -> None:
    ctx = _make_ctx()
    vm = TimelineViewModel(ctx)
    vm.set_viewport_size(1000.0, 400.0)

    assert vm.time_to_px(2.0) == pytest.approx(120.0)
    assert vm.px_to_time(120.0) == pytest.approx(2.0)

    # Cursor-anchored zoom keeps the time under cursor X invariant
    anchor_x = 300.0
    t_before = vm.px_to_time(anchor_x)
    vm.zoom_at(2.0, anchor_x_px=anchor_x)
    assert vm.px_to_time(anchor_x) == pytest.approx(t_before, abs=1e-6)

    vm.pan_by_px(-5000.0, -5000.0)
    assert vm.viewport.scroll_x_px == 0.0
    assert vm.viewport.scroll_y_px == 0.0

    scale = vm.zoom_fit()
    assert scale > 0.0
    assert vm.viewport.scroll_x_px == 0.0

    # Timecode formatting & parsing
    assert format_mmss_ff(65.4, fps=25.0) == "01:05.10"
    assert parse_mmss_ff("01:05.10", fps=25.0) == pytest.approx(65.4)
    assert vm.jump_timecode("00:10.00") == pytest.approx(10.0)
    assert vm.playhead_s == pytest.approx(10.0)
    assert ctx.playback.pos == pytest.approx(10.0)


def test_timeline_magnetic_and_grid_snap_across_all_sources() -> None:
    ctx = _make_ctx()
    vm = TimelineViewModel(ctx)
    vm.set_beat_grid(
        BeatGrid(
            bpm=120.0,
            beats_per_bar=4,
            beat_times=(0.0, 0.5, 1.0, 1.5, 2.0),
            downbeat_times=(0.0, 2.0),
        )
    )
    vm.set_structure_events(
        (MusicStructureEvent(t=5.25, event_type="section_change", section_label="chorus", prev_section="verse"),)
    )
    vm.add_marker(7.5, "Drop")
    vm.set_loop_region(3.0, 9.0)
    vm.scrub_to(4.25)

    # Magnetic snap to BeatGrid beat (within 8px at 60px/s -> 0.133s)
    r_beat = vm.snap_time(1.54)
    assert r_beat.did_snap
    assert r_beat.source == "beat"
    assert r_beat.snapped_s == pytest.approx(1.5)

    # Magnetic snap to MusicStructureEvent section boundary
    r_sec = vm.snap_time(5.28)
    assert r_sec.did_snap
    assert r_sec.source == "section"
    assert r_sec.snapped_s == pytest.approx(5.25)

    # Magnetic snap to TimelineMarker
    r_mark = vm.snap_time(7.48)
    assert r_mark.did_snap
    assert r_mark.source == "marker"
    assert r_mark.snapped_s == pytest.approx(7.5)

    # Magnetic snap to sibling clip edge (c2 starts at 8.0)
    r_edge = vm.snap_time(8.05, exclude_clip_ids=frozenset({"c1"}))
    assert r_edge.did_snap
    assert r_edge.source == "clip_edge"
    assert r_edge.snapped_s == pytest.approx(8.0)

    # Alt bypass disables all snapping
    r_alt = vm.snap_time(1.54, bypass=True)
    assert not r_alt.did_snap
    assert r_alt.snapped_s == pytest.approx(1.54)

    # Grid snap fallback when magnetic disabled
    vm.set_magnetic_enabled(False)
    vm.set_snap_mode(SNAP_SEC)
    assert vm.snap_time(2.73).snapped_s == pytest.approx(2.0)
    vm.set_snap_mode(SNAP_BAR)  # 4 beats @ 120 BPM = 2.0s bar
    assert vm.snap_time(3.9).snapped_s == pytest.approx(2.0)
    vm.set_snap_mode(SNAP_FRAME)  # 25fps -> 0.04s
    assert vm.snap_time(0.105).snapped_s == pytest.approx(0.08)
    vm.set_snap_mode(SNAP_OFF)
    assert not vm.snap_time(2.73).did_snap


def test_timeline_all_8_polymorphic_track_kinds_and_track_ops() -> None:
    ctx = _make_ctx(ProjectDocument())
    vm = TimelineViewModel(ctx)

    created = [vm.add_track(kind) for kind in ALL_CANONICAL_TRACK_KINDS]
    assert len(created) == 8
    rows = vm.track_rows()
    assert tuple(r.kind for r in rows) == ALL_CANONICAL_TRACK_KINDS
    # Zero legacy string-prefix fake objects
    for row in rows:
        assert not row.track.id.startswith(("vis:", "kf:", "vclip:"))

    dmx_row = rows[0]
    vid_row = next(r for r in rows if r.kind == TrackKind.VIDEO)
    assert dmx_row.supports_dmx
    assert dmx_row.supports_move_in_dry
    assert not vid_row.supports_dmx
    assert not vid_row.supports_move_in_dry

    assert vm.toggle_mute(dmx_row.track.id)
    assert vm.toggle_solo(dmx_row.track.id)
    assert vm.toggle_arm(dmx_row.track.id)
    assert vm.toggle_lock(dmx_row.track.id)
    assert vm.toggle_move_in_dry(dmx_row.track.id)
    assert not vm.toggle_move_in_dry(vid_row.track.id)

    # Sub-lane expand grows total row height cleanly
    base_h = vm.track_rows()[0].total_height
    assert vm.toggle_sublane_expand(dmx_row.track.id)
    assert vm.track_rows()[0].total_height > base_h

    # Reorder track
    assert vm.reorder_track(vid_row.track.id, 0)
    assert vm.track_rows()[0].kind == TrackKind.VIDEO


def test_timeline_selection_drag_trim_split_duplicate_nudge_and_video_no_overlap() -> None:
    ctx = _make_ctx()
    vm = TimelineViewModel(ctx)
    vm.set_magnetic_enabled(False)

    # Marquee selects c1 and c2
    selected = vm.marquee_select(1.0, 9.0, 0.0, 50.0)
    assert set(selected) == {"c1", "c2"}
    assert set(ctx.selection.selected_clip_ids) == {"c1", "c2"}

    # Drag-move both selected clips +1.5s preserving relative distance
    assert vm.begin_drag("c1", mode="move", origin_time_s=3.0)
    vm.update_drag(4.5, alt_bypass=True)
    assert vm.commit_drag()
    c1_after = vm.tracks[0].clips[0]
    c2_after = vm.tracks[0].clips[1]
    assert c1_after.start_time == pytest.approx(3.5)
    assert c2_after.start_time == pytest.approx(9.5)

    # Right trim c1 by +1.0s
    assert vm.begin_drag("c1", mode="trim_right", origin_time_s=7.5)
    vm.update_drag(8.5, alt_bypass=True)
    assert vm.commit_drag()
    assert vm.tracks[0].clips[0].duration == pytest.approx(5.0)

    # Razor split c1 at t=5.5 -> left dur 2.0s, right dur 3.0s
    split_res = vm.split_clip("c1", 5.5)
    assert split_res is not None
    left_c, right_c = split_res
    assert left_c.duration == pytest.approx(2.0)
    assert right_c.start_time == pytest.approx(5.5)
    assert right_c.duration == pytest.approx(3.0)
    assert len(left_c.frames) == 2
    assert len(right_c.frames) == 1
    assert right_c.frames[0].timestamp == pytest.approx(1.0)

    # Duplicate & nudge
    vm.select_clip(right_c.id)
    dups = vm.duplicate_selected()
    assert len(dups) == 1
    assert dups[0].start_time == pytest.approx(right_c.end_time)
    assert vm.nudge_selected(-0.5)

    # Copy / paste / delete
    assert vm.copy_selected() == 1
    pasted = vm.paste_at("t_dmx", 20.0)
    assert len(pasted) == 1
    assert pasted[0].start_time == pytest.approx(20.0)
    assert vm.delete_selected() == 1

    # Non-overlapping video track invariant enforced on drag commit
    v1 = Clip(id="v1", track_id="t_vid", timing=ClipTiming(start_time=0.0, duration=3.0))
    v2 = Clip(id="v2", track_id="t_vid", timing=ClipTiming(start_time=4.0, duration=3.0))
    vm.add_clip("t_vid", v1)
    vm.add_clip("t_vid", v2)
    vm.select_clip("v2")
    assert vm.begin_drag("v2", mode="move", origin_time_s=4.0)
    vm.update_drag(2.0, alt_bypass=True)  # overlaps v1 [0, 3]
    assert not vm.commit_drag()

    # Transport bindings
    vm.play()
    assert vm.is_playing
    assert ctx.playback.state == PlaybackState.PLAYING
    vm.pause()
    assert not vm.is_playing
    assert ctx.playback.state == PlaybackState.PAUSED
    vm.stop()
    assert vm.playhead_s == 0.0
    assert ctx.playback.state == PlaybackState.IDLE


# ── 3. Minimal Mode Exact Parity Tests (SceneVault + 8-Sector Radial Menu) ──


def test_minimal_manifest_exact_parity_constants() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    sv = manifest["workspace_modes"]["minimal_mode"]["surfaces"]["scene_vault"]
    mt = manifest["workspace_modes"]["minimal_mode"]["surfaces"]["minimal_timeline"]
    rm = manifest["theme_and_motion_tokens"]["radial_menu_8_sector"]

    # SceneVault exact parity
    assert sv["mime_type"] == SCENE_MIME
    assert sv["settings_prefix"] == SCENE_SETTINGS_PREFIX
    assert sv["click_vs_drag_threshold_px"] == CLICK_VS_DRAG_THRESHOLD_PX
    assert sv["flash_release_ms"] == FLASH_RELEASE_MS
    assert list(DRAG_GHOST_SIZE_PX) == sv["drag_ghost_size_px"]
    assert [(lbl, ident) for lbl, ident in HOLD_MODES] == [(h["label"], h["id"]) for h in sv["hold_modes"]]

    # MinimalTimeline placeholder parity
    assert mt["placeholder_label"] == PLACEHOLDER_LABEL
    assert mt["min_placeholder_duration_s"] == MIN_PLACEHOLDER_DURATION_S

    # 8-sector Radial Menu exact parity
    assert rm["object_name_primary"] == OBJECT_NAME_PRIMARY
    assert rm["object_name_direction"] == OBJECT_NAME_DIRECTION
    assert rm["diameter_px"] == WHEEL_DIAMETER_PX
    assert rm["cushion_px"] == WHEEL_CUSHION_PX
    assert rm["tile_orbit_px"] == TILE_ORBIT_PX
    assert rm["tile_size_px"] == [TILE_WIDTH_PX, TILE_HEIGHT_PX]
    assert rm["dead_zone_px"] == DEAD_ZONE_PX
    assert rm["press_hold_open_ms"] == PRESS_HOLD_OPEN_MS
    assert rm["edge_center_adopt_ms"] == EDGE_CENTER_ADOPT_MS
    assert rm["direction_subring_trigger_radius_px"] == DIRECTION_SUBRING_TRIGGER_RADIUS_PX
    assert list(WHEEL_ANGLES_DEG) == rm["angles_deg"]
    assert list(GROUP_COUNT_CHOICES) == rm["group_count_choices"]
    assert list(RATE_CHOICES) == rm["rate_choices"]

    assert [
        {"angle_deg": s.angle_deg, "action_id": s.action_id, "label": s.label, "icon": s.icon} for s in PRIMARY_SECTORS
    ] == rm["primary_sectors"]
    assert [
        {"angle_deg": s.angle_deg, "direction_id": s.action_id, "label": s.label, "icon": s.icon}
        for s in DIRECTION_SECTORS
    ] == rm["direction_subring_sectors"]


def test_radial_menu_8_sector_geometry_and_subring_hit_test() -> None:
    # Dead zone < 18px cancels cleanly
    dead = RadialMenuGeometry.hit_test(10.0, 10.0)
    assert dead.in_dead_zone
    assert dead.sector is None

    # Every primary sector hits its exact angle
    for sector in PRIMARY_SECTORS:
        rad = math.radians(sector.angle_deg)
        dx, dy = math.cos(rad) * 55.0, math.sin(rad) * 55.0
        hit = RadialMenuGeometry.hit_test(dx, dy)
        assert not hit.in_dead_zone
        assert hit.sector == sector
        assert not hit.triggers_direction_subring

    # Direction sector (-45 deg) triggers sub-ring at radius >= 70px
    sm = RadialMenuStateMachine()
    sm.open_primary("c1", 200.0, 200.0)
    rad_dir = math.radians(-45)
    hit_sub = sm.move_pointer(200.0 + math.cos(rad_dir) * 80.0, 200.0 + math.sin(rad_dir) * 80.0)
    assert sm.in_subring is True
    assert sm.active_object_name == OBJECT_NAME_DIRECTION
    assert hit_sub.sector is not None
    assert hit_sub.sector.action_id == "rtl"

    # Returning inside dead zone exits sub-ring back to primary
    sm.move_pointer(205.0, 205.0)
    assert sm.in_subring is False
    assert sm.active_object_name == OBJECT_NAME_PRIMARY

    # Rate sector (+45 deg) computes continuous speed with detent snaps
    rad_rate = math.radians(45)
    hit_rate = sm.move_pointer(200.0 + math.cos(rad_rate) * 102.0, 200.0 + math.sin(rad_rate) * 102.0)
    assert hit_rate.sector is not None
    assert hit_rate.sector.action_id == "rate"
    assert hit_rate.measured_rate == pytest.approx(1.0)

    # Groups sector (0 deg) supports scroll wheel cycling through GROUP_COUNT_CHOICES
    sm.move_pointer(260.0, 200.0)
    assert sm.scroll_group_count(1, current_clip_groups=1) == 2
    assert sm.scroll_group_count(1, current_clip_groups=1) == 3

    # Bounds clamping keeps 394px wheel inside viewport cushion
    placed = RadialMenuGeometry.clamp_wheel_bounds(Rect2D(0, 0, 800, 600), 10.0, 10.0)
    assert placed.x == WHEEL_CUSHION_PX
    assert placed.y == WHEEL_CUSHION_PX
    assert placed.width == WHEEL_DIAMETER_PX
    assert placed.height == WHEEL_DIAMETER_PX


def test_scene_vault_defaults_click_vs_drag_flash_and_drop() -> None:
    ctx = _make_ctx()
    vault = SceneVaultViewModel(ctx)
    opts = vault.options
    assert (opts.duration, opts.unit, opts.hold_mode, opts.fade_in, opts.fade_out, opts.live) == (
        4.0,
        "seconds",
        "none",
        0.3,
        0.3,
        True,
    )
    assert opts.fade_out_editable is True

    vault.register_scene(
        SceneVaultItem(
            scene_id="sc_flash",
            name="Flash Burst",
            category="爆闪",
            trigger_mode="flash",
            channels=((1, 1, 255),),
        )
    )
    vault.register_scene(SceneVaultItem(scene_id="sc_wave", name="Blue Wave", category="水浪", trigger_mode="latch"))
    assert len(vault.filtered_scenes()) == 2
    vault.set_search_query("wave")
    assert [s.scene_id for s in vault.filtered_scenes()] == ["sc_wave"]
    vault.set_search_query("")
    vault.set_active_category("爆闪")
    assert [s.scene_id for s in vault.filtered_scenes()] == ["sc_flash"]

    # Click (< 6px inside tile) triggers 70ms flash press + live mixer preview, timeout releases
    tile = Rect2D(10.0, 10.0, 120.0, 40.0)
    vault.pointer_press("sc_flash", 20.0, 20.0, tile)
    assert vault.pointer_move(24.0, 22.0).action == "none"
    assert vault.pointer_release(24.0, 22.0).action == "flash_press"
    assert "sc_flash" in vault.flashing_scene_ids
    assert len(ctx.mixer.submitted) == 1
    assert ctx.mixer.submitted[0].layer == DmxLayerId.CLIP_PREVIEW
    assert vault.on_flash_timeout("sc_flash").action == "flash_release"
    assert DmxLayerId.CLIP_PREVIEW in ctx.mixer.cleared

    # Drag (>= 6px outside tile) resolves to start_drag
    vault.pointer_press("sc_wave", 20.0, 20.0, tile)
    assert vault.pointer_move(20.0, 60.0).action == "start_drag"

    # Hold mode disables fade_out and persists via ISettingsStore
    updated = vault.update_options(duration=8.0, unit="beats", hold_mode="last_frame")
    assert updated.fade_out_editable is False
    assert updated.duration_seconds(120.0) == pytest.approx(4.0)
    assert ctx.settings.get(SCENE_SETTINGS_PREFIX + "hold_mode") == "last_frame"

    # Drop onto MinimalTimeline creates clip with exact drop options
    mt = MinimalTimelineViewModel(ctx, scene_vault=vault)
    dropped = mt.drop_scene("sc_wave", "t_dmx", 12.0)
    assert dropped is not None
    assert dropped.timing.start_time == pytest.approx(12.0)
    assert dropped.timing.duration == pytest.approx(4.0)
    assert dropped.timing.hold_mode == HoldMode.LAST_FRAME
    assert dropped.fade.fade_out == 0.0  # suppressed while holding
    assert dropped.metadata.scene_id == "sc_wave"


def test_minimal_timeline_placeholder_radial_actions_and_bezier_arm_lanes() -> None:
    ctx = _make_ctx()
    mt = MinimalTimelineViewModel(ctx)

    # Pen-draw gate & min 0.024s duration check
    assert not mt.can_pen_draw(alt_modifier=False)
    assert mt.can_pen_draw(alt_modifier=True)
    assert mt.create_placeholder("t_dmx", 1.0, 1.01) is None  # < 0.024s rejected
    ph = mt.create_placeholder("t_dmx", 15.0, 17.5)
    assert ph is not None
    assert ph.metadata.label == PLACEHOLDER_LABEL
    assert ph.effect.preset_name == PLACEHOLDER_LABEL
    assert mt.is_placeholder(ph)

    # Radial menu actions mutate clip cleanly via session
    assert mt.execute_radial_action("c1", "ltr", is_direction=True)
    assert mt.execute_radial_action("c1", "tracking")
    assert mt.execute_radial_action("c1", "groups", measured_group_count=4)
    assert mt.execute_radial_action("c1", "rate", measured_rate=2.0)
    c1 = next(c for c in mt.tracks[0].clips if c.id == "c1")
    assert c1.fade.fade_in_direction == "ltr"
    assert c1.fade.fade_out_direction == "ltr"
    assert c1.light_tracking.enabled is True
    assert c1.sequential.fade_groups == 4
    assert c1.timing.playback_rate == pytest.approx(2.0)

    # Post-capsule toggle & remove
    assert mt.handle_post_capsule_action("c1", "toggle", program_index=0)
    assert next(c for c in mt.tracks[0].clips if c.id == "c1").post.post_process_programs[0].enabled is False
    assert mt.handle_post_capsule_action("c1", "remove", program_index=0)
    assert len(next(c for c in mt.tracks[0].clips if c.id == "c1").post.post_process_programs) == 0

    # BEYOND-style Parameter Lanes: Bezier math + ARM recording single-undo commit
    lanes = ParameterLanesViewModel(ctx)
    assert lanes.open_for_clip("c1")
    rows = lanes.rows()
    assert [r.key for r in rows[:3]] == ["macro_1", "macro_2", "macro_3"]

    c = CurveMapping(points=(CurvePoint(0.0, 0.0), CurvePoint(1.0, 1.0)))
    c, idx = add_curve_point(c, 0.5, 0.75)
    assert idx == 1
    assert len(c.points) == 3
    c = move_curve_point(c, 1, 0.6, 0.8)
    c = shape_curve_segment(c, 0, "smooth", tension=0.33)
    c = move_bezier_handle(c, 0, "c2", 0.9, 0.5)  # monotonically clamped <= next handle/point
    assert c.points[0].c2x is not None
    assert c.points[0].c2x <= c.points[1].x
    assert 0.0 <= c.evaluate(0.3) <= 1.0
    assert len(delete_curve_point(c, 1).points) == 2
    assert len(delete_curve_point(c, 0).points) == 3  # endpoint protected

    # ARM take recording commits a single Undo entry
    undo_before = len(ctx.session.history)
    assert lanes.toggle_arm("macro_1")
    assert lanes.begin_take()
    for step in range(5):
        assert lanes.record_sample(step * 1.0, "macro_1", step * 0.25)
    fitted = lanes.finish_take()
    assert "macro_1" in fitted
    assert len(ctx.session.history) == undo_before + 1


def test_unified_studio_dynamic_ai_registry_and_micro_sculpt_enter_esc() -> None:
    ctx = _make_ctx()
    studio = UnifiedStudioViewModel(ctx)

    # Dynamic provider enumeration from IAIRegistry (NOT hardcoded local/deepseek!)
    providers = studio.available_providers()
    assert [p.provider_id for p in providers] == ["qwen4_local_vulkan", "openrouter_custom", "studio_relay_v2"]
    assert studio.select_provider("openrouter_custom")
    assert studio.selected_provider_id == "openrouter_custom"

    # Quick fixture parameter sculpt pushes directly to DmxLayerId.PROGRAMMER
    ctx.selection.set_fixtures(("fx_1",))
    studio.set_quick_param("dimmer", 200)
    assert ctx.mixer.submitted[-1].layer == DmxLayerId.PROGRAMMER
    assert ctx.mixer.submitted[-1].channels[0] == 200
    assert ctx.mixer.submitted[-1].active_mask[0] == 1

    # Inline AI Micro-Sculpt: Esc reverts with ZERO document commits; Enter commits atomically
    ctx.selection.set_clips(("c1", "c2"))
    rev_before = ctx.session.document.revision
    preview = studio.preview_micro_sculpt("整体后移0.5秒并错峰0.25秒")
    assert preview is not None
    assert preview.provider_id == "openrouter_custom"
    assert preview.affected_clip_ids == ("c1", "c2")
    assert ctx.session.document.revision == rev_before  # non-destructive!

    # Esc revert leaves document untouched
    assert studio.revert_micro_sculpt()
    assert studio.active_micro_sculpt is None
    assert ctx.session.document.revision == rev_before

    # Preview again and Enter commit produces single atomic revision bump
    assert studio.preview_micro_sculpt("错峰") is not None
    assert studio.commit_micro_sculpt()
    assert ctx.session.document.revision == rev_before + 1
    c1_new, c2_new = ctx.session.document.tracks[0].clips
    assert c1_new.start_time == pytest.approx(2.5)  # 2.0 + 0.5
    assert c2_new.start_time == pytest.approx(8.75)  # 8.0 + 0.5 + 0.25
    assert c1_new.timing.playback_rate == pytest.approx(1.5)


# ── 4. ClipStudioViewModel All Sub-Structs & Numeric Invariants ──────────────


def test_clip_studio_edits_all_substructs_and_preserves_zero_invariants() -> None:
    ctx = _make_ctx()
    ctx.selection.set_clips(("c1",))
    vm = ClipStudioViewModel(ctx)

    # 1. Timing & HoldMode
    c = vm.update_timing(duration=6.0, playback_rate=1.25, run_mode=ClipRunMode.PINGPONG, hold_mode=HoldMode.LAST_CYCLE)
    assert c is not None
    assert c.timing.hold_mode == HoldMode.LAST_CYCLE
    assert c.timing.hold_last_frame is True

    # 2. Fade & Sequential Group Matrix
    c = vm.update_fade(fade_in=0.5, fade_out=0.8, fade_direction="cw", transition_strategy="cross_dissolve")
    c = vm.update_sequential(
        fade_groups=6,
        fade_group_sequence_mode="sequential",
        fade_group_spatial_scope=SpatialScope.PER_SHAPE,
        fade_group_mirror=True,
        fade_group_interleave=True,
    )
    assert c is not None
    assert c.sequential.fade_groups == 6
    assert c.sequential.fade_group_mirror is True

    # 3. Light-Tracking Live ALC 2.0 — EDGE-03 invariant: max_brightness=0 MUST stay 0!
    c = vm.update_light_tracking(enabled=True, source="valve", threshold=90, max_brightness=0, color="#00FFAA")
    assert c is not None
    assert c.light_tracking.enabled is True
    assert c.light_tracking.source == "valve"
    assert c.light_tracking.max_brightness == 0  # NEVER coerced to 255!

    # 4. Motor Limit/Speed/Force & Pump Precharge — R131 invariant: precharge_lead_ms=0.0 MUST stay 0.0!
    c = vm.update_motor_and_precharge(
        motor_limit_scale=0.75,
        motor_speed_limit_dps=180.0,
        motor_force_preset=MotorForcePreset.STRONG,
        pump_master_scale=0.85,
        precharge_enabled=True,
        precharge_lead_ms=0.0,
        precharge_level=20,
    )
    assert c is not None
    assert c.post.motor_force_preset == "strong"
    assert c.post.motor_force_cruise == pytest.approx(0.70)
    assert c.post.precharge_enabled is True
    assert c.post.precharge_lead_ms == 0.0  # NEVER coerced to 1000.0!

    # 5. Effect Ref & Visual Media Ref
    c = vm.update_effect_ref(preset_name="FountainArc", macro_values={"macro_1": 0.9})
    c = vm.update_visual_media(
        media_kind=TrackKind.VIDEO,
        asset_id="vid_01",
        duration_us=5_000_000,
        water_reflection_enabled=False,
    )
    assert c is not None
    assert c.effect.preset_name == "FountainArc"
    assert c.visual_media is not None
    assert c.visual_media.media_kind == TrackKind.VIDEO
    assert c.visual_media.water_reflection_enabled is False

    # Every mutation went through CommandBus as UpdateClipSubstructCommand
    assert all(isinstance(cmd, UpdateClipSubstructCommand) for cmd in ctx.commands.executed)
    assert len(ctx.commands.executed) >= 7


# ── 5. Scene3D Construction Catalog, Default Hierarchy & Minimal Extensions ──


def test_scene3d_catalog_default_hierarchy_and_spawn() -> None:
    cards = load_builtin_device_cards()
    assert len(cards) >= 12
    assert len(AUXILIARY_COMPONENTS) == 11
    thumbs = [Path(c.thumbnail_path) for c in cards if c.thumbnail_path]
    assert len(thumbs) >= 5
    assert all(p.is_file() for p in thumbs)

    # Fresh empty project NEVER yields an empty object hierarchy (>= 4 default items immediately)
    ctx = _make_ctx(ProjectDocument())
    vm = Scene3DViewModel(ctx)
    rows = vm.list_hierarchy_rows()
    assert len(rows) >= 4
    labels = [r.label for r in rows]
    assert "场景 / 画质" in labels
    assert "天气与大气" in labels
    assert "默认水面" in labels
    assert "主摄像机" in labels

    # Visibility & lock toggles work cleanly
    assert vm.toggle_visibility(rows[0].item_id) is False
    assert vm.toggle_lock(rows[0].item_id) is True

    # Spawning a real device profile card appends a fixture & updates hierarchy
    first_card = vm.list_device_cards()[0]
    spawned = vm.spawn_fixture_from_profile(first_card.card_id)
    assert spawned is not None
    assert len(ctx.session.document.fixtures) == 1
    assert len(vm.list_hierarchy_rows()) >= 5

    # Spawning an auxiliary Depence R4 component updates scene assets or tracks cleanly
    aux = vm.spawn_component_card("camera")
    assert aux is not None
    assert len(vm.list_component_cards()) == 11

    # Environment settings round-trip
    vm.update_environment_settings(lighting_source="physical_sky", refresh_hz=60, solar_hour=14.0)
    env = vm.environment_settings()
    assert env.lighting_source == "physical_sky"
    assert env.refresh_hz == 60
    assert env.solar_hour == pytest.approx(14.0)


def test_minimal_slot_grid_starters_and_transport() -> None:
    ctx = _make_ctx()
    vault = SceneVaultViewModel(ctx)
    slots = vault.slot_entries()
    assert len(slots) == SLOTS_PER_PAGE == 15
    assert [n for n, _ in slots] == list(range(1, 16))
    vault.set_master_level(72)
    assert vault.master_level == 72
    vault.set_page_index(1)
    assert vault.slot_entries()[0][0] == 16
    vault.release_all()

    studio = UnifiedStudioViewModel(ctx)
    assert len(STUDIO_STARTERS) == 3
    starter = studio.apply_starter("涟漪")
    assert starter is not None
    assert studio.active_starter == "涟漪"
    assert studio.quick_params["dimmer"] == 220
    studio.set_full_live()
    assert studio.quick_params["dimmer"] == 255
    assert studio.toggle_highlight() is True
    studio.release_live()
    assert studio.quick_params["dimmer"] == 0

    mt = MinimalTimelineViewModel(ctx)
    mt.scrub_to(3.5)
    assert mt.playhead_s == pytest.approx(3.5)
    assert mt.formatted_playhead() == "00:03.13"
    mt.play()
    assert mt.is_playing
    mt.pause()
    assert not mt.is_playing
    mt.stop()
    assert mt.playhead_s == 0.0
    added = mt.add_track(TrackKind.DMX, "极简 DMX 2")
    assert added.name == "极简 DMX 2"
    assert mt.toggle_track_flag(added.id, "arm")
    assert mt.is_track_armed(added.id)
    assert mt.zoom_in() > 52.0
    assert mt.zoom_fit(800.0) > 0.0
