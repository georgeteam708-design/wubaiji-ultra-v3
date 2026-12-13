"""Exercise stage action boundaries without constructing a window, renderer or audio backend."""

from __future__ import annotations

from unittest.mock import Mock

import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure.world_environments import WORLDS
from wubaiji.ui.panels.scene3d.world_builder import WorldBuilder
from wubaiji.ui.shell._world_build import WorldBuild
from wubaiji.ui.shell.world import StageWorld

pytestmark = pytest.mark.unit


def test_initial_map_sync_is_silent_and_stale_previews_do_not_play() -> None:
    stage = Mock()
    stage.active = True
    stage._preview_source = ProjectDocument()
    stage.owner.ctx.session.document = stage._preview_source
    stage.home.isVisible.return_value = True
    stage.home.key = WORLDS[0].key
    sound = stage.owner.sound_player.play_world
    StageWorld.preview(stage, stage.home.key)
    stage.orbit.select.assert_called_once_with(stage.home.key)
    stage.owner.runtime_driver.sync_scene.assert_not_called()
    sound.assert_not_called()
    StageWorld.preview(stage, stage.home.key, user_action=True)
    sound.assert_called_once_with("map")
    stage.owner.ctx.session.document = ProjectDocument()
    StageWorld.preview(stage, stage.home.key, user_action=True)
    StageWorld.choose(stage, stage.home.key)
    sound.assert_called_once_with("map")


def test_only_confirmed_entry_emits_enter_and_escape_cancels_once() -> None:
    stage = Mock()
    stage._preview_source = ProjectDocument()
    stage.owner.ctx.session.document = stage._preview_source
    StageWorld.choose(stage, "")
    stage._play.assert_called_once()
    stage.owner.sound_player.play_world.assert_called_once_with("enter")
    stage.owner.sound_player.reset_mock()
    stage._overlay = None
    stage._command_deck.return_value = None
    stage.builder.active = True
    StageWorld.escape(stage)
    stage.builder.cancel.assert_called_once()
    stage.builder.dismiss.assert_not_called()
    stage.owner.sound_player.play_world.assert_called_once_with("cancel")


def test_explicit_dismissal_and_passive_invalidations_are_distinct() -> None:
    strip = Mock()
    strip.active = True
    strip._writing = False
    strip._source = ProjectDocument()
    strip._ctx.session.document = ProjectDocument()
    WorldBuild._check_source(strip)
    strip.cancel.assert_called_once()
    strip.dismissed.emit.assert_not_called()
    strip.reset_mock()
    WorldBuild.dismiss(strip)
    strip.cancel.assert_called_once()
    strip.dismissed.emit.assert_called_once_with()
    strip.active = False
    WorldBuild.dismiss(strip)
    strip.dismissed.emit.assert_called_once_with()


def test_only_successful_batch_emits_a_single_placement_signal() -> None:
    with ScenarioHarness(load_builtins=False) as harness:
        strip = Mock()
        strip._ctx = harness.ctx
        strip._builder = WorldBuilder(harness.ctx)
        strip._writing = False
        strip._component = "scene_model"
        strip._draft = ((1.0, 0.0, 0.0), (2.0, 0.0, 1.0), (3.0, 0.0, 2.0))
        WorldBuild._commit(strip)
        strip.placed.emit.assert_not_called()
        strip._component = "wall"
        WorldBuild._commit(strip)
        strip.placed.emit.assert_called_once_with()
        assert len(harness.ctx.session.document.substores.engine3d_state.scene_assets) == 3
        assert harness.ctx.commands.undo() is not None
        assert not harness.sent_dmx_frames()
