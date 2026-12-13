"""Headless Clip Studio media removal through the real command history."""

from __future__ import annotations

import msgspec
import pytest
from tests.harness import ScenarioHarness

from wubaiji.application.commands import TOPIC_COMMAND_EXECUTED
from wubaiji.domain.enums import TrackKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipAudioModRef, ClipTiming, ClipVisualMediaRef, Track
from wubaiji.ui.panels.clip_studio.viewmodel import ClipStudioViewModel

pytestmark = pytest.mark.unit


def _document() -> ProjectDocument:
    media = ClipVisualMediaRef(
        media_kind=TrackKind.VIDEO,
        asset_id="mist",
        start_us=125_000,
        duration_us=3_750_000,
        water_reflection_enabled=True,
    )
    clip = Clip(
        id="selected",
        track_id="stage",
        timing=ClipTiming(start_time=1.25, duration=4.5, playback_rate=0.75),
        visual_media=media,
        audio_mod=ClipAudioModRef(enabled=True, modulation_track_id="beat", wet=0.0),
    )
    neighbour = Clip(id="other", track_id="stage", visual_media=media)
    return ProjectDocument(tracks=(Track(id="stage", clips=(clip, neighbour)),))


def test_clear_media_only_changes_selected_reference_and_undo_restores_all_fields() -> None:
    doc = _document()
    original, neighbour = doc.tracks[0].clips
    cleared = msgspec.structs.replace(original, visual_media=None)
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        vm = ClipStudioViewModel(h.ctx)
        h.ctx.selection.set_clips((original.id,))
        bus = h.ctx.commands
        before = bus.history()
        assert vm.clear_visual_media() == cleared
        after = vm.document
        assert after.tracks[0].clips == (cleared, neighbour)
        assert after.revision == doc.revision + 1
        assert after.patch_rev == doc.patch_rev
        history = bus.history()
        assert len(history) == len(before) + 1

        notifications: list[Clip | None] = []
        unsubscribe = vm.subscribe(lambda: notifications.append(vm.active_clip))
        assert vm.clear_visual_media() == cleared
        assert vm.document is after
        assert bus.history() == history
        assert notifications == []
        unsubscribe()
        assert len(h.events_for(TOPIC_COMMAND_EXECUTED)) == 1
        assert bus.undo() is not None
        assert vm.active_clip == original
        assert bus.redo() is not None
        assert vm.active_clip == cleared
        assert h.sent_dmx_frames() == ()
        vm.dispose()


@pytest.mark.parametrize("selection", [(), ("missing",)])
def test_clear_media_without_a_resolved_clip_is_a_noop(selection: tuple[str, ...]) -> None:
    with ScenarioHarness(initial_document=_document(), load_builtins=False) as h:
        vm = ClipStudioViewModel(h.ctx)
        h.ctx.selection.set_clips(selection)
        before = vm.document
        assert vm.clear_visual_media() is None
        assert vm.document is before
        assert not h.ctx.commands.can_undo()
        assert not h.events_for(TOPIC_COMMAND_EXECUTED)
        vm.dispose()


def test_reassigning_after_clear_does_not_revive_old_asset_or_playback_options() -> None:
    with ScenarioHarness(initial_document=_document(), load_builtins=False) as h:
        vm = ClipStudioViewModel(h.ctx)
        vm.set_clip_id("selected")
        vm.clear_visual_media()
        clip = vm.update_visual_media(media_kind=TrackKind.DRONE)
        assert clip is not None
        assert clip.visual_media == ClipVisualMediaRef(media_kind=TrackKind.DRONE)
        assert h.ctx.commands.undo() is not None
        restored = vm.active_clip
        assert restored is not None
        assert restored.visual_media is None
        vm.dispose()
