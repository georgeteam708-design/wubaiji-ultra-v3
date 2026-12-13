"""Expanded sublanes scan an immutable clip tuple once and release outdated data."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch
from weakref import ref

import pytest
from msgspec.structs import replace

from wubaiji.application.project_session import ProjectSession
from wubaiji.domain.effects import EffectMacroSpec, EffectProgramV3
from wubaiji.domain.enums import TrackKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipEffectRef, Track
from wubaiji.ui.panels.timeline import _vm_base
from wubaiji.ui.panels.timeline.viewmodel import TimelineViewModel

pytestmark = pytest.mark.unit


def _track(label: str) -> Track:
    program = EffectProgramV3(
        macros=(
            EffectMacroSpec("macro_1", label, 0, 100, 25),
            EffectMacroSpec("macro_2", "角度", -90, 90, 0),
            EffectMacroSpec("macro_3", "亮度", 0, 100, 50),
        )
    )
    clip = Clip(id="pump", track_id="water", effect=ClipEffectRef(effect_program_v3=program))
    return Track(id="water", clips=(clip,))


def test_expanded_rows_only_rebuild_changed_clip_tuples() -> None:
    water = _track("水量")
    other = Track(id="other", clips=(Clip(id="fixture"),))
    session = ProjectSession(initial_document=ProjectDocument(tracks=(water, other)))
    vm = TimelineViewModel(SimpleNamespace(session=session))
    with patch.object(_vm_base, "_default_sublanes_for_track", wraps=_vm_base._default_sublanes_for_track) as scan:
        assert not vm.track_rows()[0].sublanes
        assert scan.call_count == 0
        assert vm.toggle_sublane_expand("water")
        assert vm.toggle_sublane_expand("other")
        first, second = vm.track_rows()
        assert first.sublanes[0].label == "水量"
        for _ in range(10):
            assert vm.track_rows()[0].sublanes is first.sublanes
        session.replace_document(ProjectDocument(tracks=(replace(water, height=90), other)))
        assert vm.track_rows()[0].sublanes is first.sublanes
        assert scan.call_count == 2
        session.replace_document(ProjectDocument(tracks=(_track("流速"), other)))
        updated, unchanged = vm.track_rows()
        assert updated.sublanes[0].label == "流速"
        assert unchanged.sublanes is second.sublanes
        assert scan.call_count == 3
    vm.dispose()


def test_same_empty_tuple_across_track_kinds_and_collapse() -> None:
    track = Track(id="water", kind=TrackKind.AUDIO)
    session = ProjectSession(initial_document=ProjectDocument(tracks=(track,)))
    vm = TimelineViewModel(SimpleNamespace(session=session))
    assert vm.toggle_sublane_expand(track.id)
    assert vm.track_rows()[0].sublanes[0].kind == "waveform"
    session.replace_document(ProjectDocument(tracks=(replace(track, kind=TrackKind.CAMERA),)))
    assert vm.track_rows()[0].sublanes[0].kind == "camera_keyframes"
    assert vm.toggle_sublane_expand(track.id)
    collapsed = vm.track_rows()[0]
    assert not collapsed.sublanes
    assert collapsed.total_height == collapsed.base_height
    vm.dispose()


def test_closed_project_releases_cached_payload_before_next_layout() -> None:
    class Payload:
        pass

    session = ProjectSession()
    vm = TimelineViewModel(SimpleNamespace(session=session))
    data = Payload()
    probe = ref(data)
    clip = Clip(id="fixture", recorded_channel_masks={"payload": data})
    session.replace_document(ProjectDocument(tracks=(Track(id="water", clips=(clip,)),)))
    assert vm.toggle_sublane_expand("water")
    assert vm.track_rows()[0].sublanes
    del data, clip
    session.replace_document(ProjectDocument())
    assert probe() is None
    vm.dispose()
