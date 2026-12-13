"""Synthetic Clip previews with real domain data and headless playback parity."""

from __future__ import annotations

import sys

import pytest
from msgspec.structs import replace
from tests.harness import ScenarioHarness

from wubaiji.application.playback_service import PurePythonTimelineBackend
from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, DmxFrame
from wubaiji.domain.effects import CurveMapping, CurvePoint, EffectMacroSpec, EffectProgramV3
from wubaiji.domain.enums import ClipRunMode
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipEffectRef, ClipMetadata, ClipPostConfig, ClipTiming, Track
from wubaiji.ui.panels.timeline._clip_preview import ClipPreview, ClipPreviewCache, macro_line

pytestmark = pytest.mark.unit


def _frame(t: float, *levels: int, universe: int = 1) -> DmxFrame:
    return DmxFrame(universe, t, bytes(levels).ljust(DMX_CHANNELS_PER_UNIVERSE, b"\0"))


def _program() -> EffectProgramV3:
    return EffectProgramV3(
        macros=(
            EffectMacroSpec("macro_1", "转向", -90, 90, -45),
            EffectMacroSpec("macro_2", "流速", 0, 10, 3),
            EffectMacroSpec("macro_3", "定值", 2, 2, 2),
            EffectMacroSpec("macro_4", "", 1, 3, 2),
            EffectMacroSpec("macro_5", "高度", 0, 100, 60),
        )
    )


def test_static_parameters_use_declared_units_defaults_and_explicit_zero_only_as_fallback() -> None:
    effect = ClipEffectRef(effect_program_v3=_program(), macro_values={"macro_1": 0, "macro_2": 99, "macro_4": -1})
    clip = Clip("params", effect=effect)
    cache = ClipPreviewCache()
    result = cache.get(clip)
    assert result.kind == "parameters"
    assert not result.curves
    assert result.parameters == (("转向", 0.5), ("流速", 1), ("定值", 0.5), ("宏 4", 0), ("高度", 0.6))
    changed = replace(clip, effect=replace(effect, macro_values={}))
    assert cache.get(changed).parameters[0] == ("转向", 0.25)
    assert cache.get(replace(clip, post=ClipPostConfig(curve=CurveMapping()))).kind == "curve"
    assert cache.get(replace(clip, frames=(_frame(0, 20),))).kind == "frames"
    assert cache.get(replace(clip, effect=replace(effect, effect_program_v3=None))).kind == "empty"


@pytest.mark.parametrize(
    ("mode", "duration", "expected"),
    [
        (ClipRunMode.NORMAL, 2, (0.25, 0.375, 0.5)),
        (ClipRunMode.REVERSE, 2, (0.75, 0.625, 0.5)),
        (ClipRunMode.LOOP, 6, (0.25, 0.625, 0.5)),
        (ClipRunMode.PINGPONG, 6, (0.25, 0.625, 0.5)),
        (ClipRunMode.REVERSE, 5, (0.75, 0.4375, 0.625)),
    ],
)
def test_source_phase_matches_trimmed_offset_speed_and_traversal(
    mode: ClipRunMode, duration: float, expected: tuple[float, float, float]
) -> None:
    ramp = CurveMapping(points=(CurvePoint(0, 0), CurvePoint(1, 1)))
    effect = ClipEffectRef(
        effect_program_v3=_program(), effect_source_offset=4, effect_source_span=16, macro_envelopes={"macro_1": ramp}
    )
    clip = Clip(
        "phase", effect=effect, timing=ClipTiming(duration=4, source_duration=8, playback_rate=2, run_mode=mode)
    )
    cache = ClipPreviewCache()
    line = macro_line(clip, ramp, duration)
    assert cache.get(clip, duration=duration).curves == (line,)
    assert tuple(dict(line)[x] for x in (0, 0.5, 1)) == pytest.approx(expected)
    assert clip.duration == 4
    moved = replace(clip, effect=replace(effect, effect_source_offset=0))
    assert cache.get(moved, duration=duration).curves[0][0][1] == pytest.approx(expected[0] - 0.25)
    source = replace(clip, effect=replace(effect, effect_program_v3=None))
    assert cache.get(source).curves[0][-1] == (1, 1)


def test_macro_nodes_follow_source_time_and_do_not_repeat_a_held_endpoint() -> None:
    curve = CurveMapping(points=(CurvePoint(0, 0), CurvePoint(0.25, 0.75), CurvePoint(1, 0.25)))
    clip = Clip(
        "knots",
        timing=ClipTiming(duration=4, source_duration=2, resize_cycle=False),
        effect=ClipEffectRef(effect_program_v3=_program()),
    )
    markers: list[tuple[float, float]] = []
    line = macro_line(clip, curve, clip.duration, markers=markers)
    assert markers == [(0, 0), (0.125, 0.75), (0.5, 0.25)]
    assert all(node in line for node in markers)
    reversed_clip = replace(clip, timing=replace(clip.timing, run_mode=ClipRunMode.REVERSE))
    markers.clear()
    macro_line(reversed_clip, curve, 2, markers=markers)
    assert markers == [(0, 0.25), (0.75, 0.75), (1, 0)]


def test_resize_cycle_repeats_recorded_span_and_preserves_effect_knot() -> None:
    pulse = CurveMapping(points=(CurvePoint(0, 0), CurvePoint(0.317, 1), CurvePoint(0.318, 0)))
    clip = Clip(
        "pulse",
        timing=ClipTiming(duration=3, source_duration=2),
        frames=(_frame(0, 20), _frame(2, 80)),
        effect=ClipEffectRef(effect_program_v3=_program(), macro_envelopes={"macro_1": pulse}),
    )
    cache = ClipPreviewCache()
    hits = [x for x, y in cache.get(clip).curves[0] if y > 0.99]
    assert hits == pytest.approx([0.634 / 3, 2.634 / 3])
    held = replace(clip, timing=replace(clip.timing, resize_cycle=False))
    assert sum(y > 0.99 for _, y in cache.get(held).curves[0]) == 1


def test_macro_labels_two_curves_and_narrow_peak_precede_other_sources() -> None:
    ramp = CurveMapping(points=(CurvePoint(0, -0.1), CurvePoint(0.333, 1.1), CurvePoint(1, 0)))
    program = EffectProgramV3(macros=tuple(EffectMacroSpec(f"macro_{i}", "起伏") for i in range(1, 4)))
    effect = ClipEffectRef(effect_program_v3=program, macro_envelopes={m.key: ramp for m in program.macros})
    clip = Clip("a", effect=effect, frames=(_frame(0, 255),), post=ClipPostConfig(curve=CurveMapping()))
    result = ClipPreviewCache().get(clip)
    assert (result.kind, result.label, len(result.curves)) == ("macro", "起伏", 2)
    assert (0.333, 1.0) in result.curves[0]
    assert all(0 <= x <= 1 and 0 <= y <= 1 for line in result.curves for x, y in line)


def test_dense_bezier_mapping_uses_dmx_domain_and_no_effect_execution() -> None:
    points = tuple(CurvePoint(x, 255 - x, c2y=255 - x) for x in range(256))
    curve = CurveMapping(points=points, source="expression", expression="unused")
    clip = Clip("mapping", post=ClipPostConfig(curve=curve))
    preview = ClipPreviewCache().get(clip)
    assert (preview.label, preview.kind) == ("映射", "curve")
    assert len(preview.curves[0]) < 100
    for x, y in preview.curves[0]:
        assert y == pytest.approx(curve.evaluate(255 * x) / 255)


def test_trajectory_reuses_effect_and_programmer_units_and_falls_back_on_bad_payload() -> None:
    metadata = ClipMetadata(
        trajectories={
            "effect|brightness": ((0, 0.0), (2, 1.0)),
            "programmer|strip|pump": ((0, 255), (2, 0)),
        }
    )
    clip = Clip("fx", timing=ClipTiming(duration=2), metadata=metadata, frames=(_frame(0, 111),))
    cache = ClipPreviewCache()
    preview = cache.get(clip)
    assert (preview.kind, preview.label) == ("trajectory", "亮度")
    assert preview.secondary
    a, b = preview.curves
    assert (a[0], a[-1], b[0], b[-1]) == ((0, 0), (1, 1), (0, 1), (1, 0))
    bad = ClipMetadata(trajectories={"programmer|joystick|xyz": ((0, ("bad", 0, 0)),)})
    assert cache.get(replace(clip, metadata=bad)).kind == "frames"


def test_frame_channel_uses_visible_swing_masks_and_universe_time() -> None:
    clip = Clip(
        "c",
        clip_universes=(1, 2),
        active_channels_by_universe={1: (1,), 2: (1, 2, 3)},
        timing=ClipTiming(duration=1, source_duration=2),
        frames=(
            _frame(0, 255, 0),
            _frame(0, 255, 0, 0, universe=2),
            _frame(0.3, 255, 255),
            _frame(0.3, 255, 70, 0, universe=2),
            _frame(2, 255, 255),
            _frame(2, 255, 70, 130, universe=2),
        ),
    )
    preview = ClipPreviewCache().get(clip)
    assert preview.kind == "frames"
    assert preview.label == "U2.002"
    assert preview.curves[0] == ((0, 0), (0.3, 70 / 255), (1, 70 / 255))


def test_trim_sample_matches_committed_geometry_and_cancel_restores_original() -> None:
    clip = Clip(
        "trim",
        timing=ClipTiming(duration=4, source_duration=4),
        active_channels_by_universe={1: (3,)},
        frames=(_frame(0, 255, 0, 0), _frame(4, 0, 255, 200)),
    )
    cache = ClipPreviewCache()
    original = cache.get(clip)
    trimmed = cache.get(clip, duration=1)
    assert trimmed.label == "U1.003"
    assert trimmed.curves[0][-1] == pytest.approx((1, 50 / 255))
    assert cache.get(replace(clip, timing=replace(clip.timing, duration=1))) is trimmed
    assert cache.get(clip) == original


@pytest.mark.parametrize("mode", list(ClipRunMode))
def test_source_times_match_real_backend(mode: ClipRunMode) -> None:
    timing = ClipTiming(start_time=3, duration=2, source_duration=1, playback_rate=1.5, run_mode=mode)
    clip = Clip("pulse", timing=timing, frames=(_frame(0, 0), _frame(0.25, 255), _frame(1, 40)))
    backend = PurePythonTimelineBackend()
    backend.load_document(ProjectDocument(tracks=(Track("dmx", clips=(clip,)),)))
    line = ClipPreviewCache().get(clip).curves[0]
    assert (line[0][0], line[-1][0]) == (0, 1)
    for x, y in line:
        channels, _ = backend.evaluate_at(clip.start_time + x * clip.duration)[1]
        assert abs(y * 255 - channels[0]) <= 0.51


def test_empty_source_steady_zero_invalid_and_masked_frames() -> None:
    cache = ClipPreviewCache()
    assert cache.get(Clip("empty")) == ClipPreview()
    assert cache.get(Clip("bad", frames=(_frame(float("nan"), 10),))) == ClipPreview()
    clip = Clip("zero", frames=(_frame(0, 0),))
    assert cache.get(clip).curves == (((0, 0), (1, 0)),)
    assert cache.get(replace(clip, active_channels_by_universe={1: ()})) == ClipPreview()


def test_long_interleaved_recording_does_not_alias_away_every_second_universe() -> None:
    pairs = tuple(f for i in range(95) for f in (_frame(i, 255), _frame(i, i, universe=2)))
    clip = Clip("interleaved", frames=(*pairs, _frame(95, 255)), clip_universes=(1, 2))
    line = ClipPreviewCache().get(clip).curves[0]
    assert (line[0], line[-1]) == ((0, 0), (1, 94 / 255))


def test_loop_keeps_a_short_pulse_between_grid_samples() -> None:
    clip = Clip(
        "loop",
        timing=ClipTiming(duration=2, run_mode=ClipRunMode.LOOP),
        frames=(_frame(0, 0), _frame(0.001, 255), _frame(0.002, 0), _frame(1, 0)),
    )
    line = ClipPreviewCache().get(clip).curves[0]
    assert [x for x, y in line if y > 0.99] == pytest.approx([0.0005, 0.5005])


def test_cache_reuses_moves_but_invalidates_edits_and_evicts_least_recent() -> None:
    cache = ClipPreviewCache(max_entries=2)
    clip = Clip("sample", frames=(_frame(0, 0), _frame(1, 42)), timing=ClipTiming(duration=1))
    preview = cache.get(clip)
    other = Clip("other")
    other_preview = cache.get(other)
    assert cache.get(replace(clip, timing=replace(clip.timing, start_time=10))) is preview
    cache.get(Clip("third"))
    assert len(cache) == 2
    assert cache.get(clip) is preview
    assert cache.get(other) is not other_preview
    new = replace(clip, frames=(_frame(0, 0), _frame(1, 255)))
    assert cache.get(new).curves[0][-1] == (1, 1)
    assert cache.get(replace(new, timing=replace(new.timing, duration=0.5))).curves[0][-1] == (1, 0.5)
    cache.invalidate(clip.id)
    assert len(cache) == 1
    cache.invalidate()
    assert len(cache) == 0


def test_long_take_keeps_endpoint_without_pinning_project_or_frames() -> None:
    clip = Clip("take", frames=(_frame(0, 0),) * 100_000 + (_frame(100, 240),), timing=ClipTiming(duration=100))
    doc = ProjectDocument(tracks=(Track("track", clips=(clip,)),))
    with ScenarioHarness(initial_document=doc, load_builtins=False):
        refs = sys.getrefcount(clip), sys.getrefcount(clip.frames)
        cache = ClipPreviewCache()
        result = cache.get(clip)
        assert (sys.getrefcount(clip), sys.getrefcount(clip.frames)) == refs
        assert result.curves[0][-1] == (1, 240 / 255)
        assert len(result.curves[0]) < 100
