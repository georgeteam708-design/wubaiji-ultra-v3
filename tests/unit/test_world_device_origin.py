"""A card's bundled visual identity survives placement, promotion and DMXT round trips."""

from __future__ import annotations

import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.ui.panels.scene3d.catalog import load_builtin_device_cards
from wubaiji.ui.panels.scene3d.world_builder import WorldBuilder
from wubaiji.ui.shell._world_palette_search import device_entries

pytestmark = pytest.mark.unit


def test_device_cards_keep_their_selected_model_without_changing_patch_semantics() -> None:
    with ScenarioHarness(load_builtins=False) as h:
        rows = device_entries(h.ctx)
        assert len(rows) == len(load_builtin_device_cards()) > 0
        builder = WorldBuilder(h.ctx)
        expected: list[FixtureProfile] = []
        for row in rows:
            card = row.device
            assert card is not None
            assert row.key == f"fixture:{card.card_id}"
            builder.place(row.key, ((0.0, 0.0, 0.0),))
            expected.append(
                FixtureProfile(
                    id=card.card_id,
                    name=card.name,
                    family=card.family_id,
                    channel_count=card.channel_count,
                    channels=card.channels,
                    device_library_id=card.model_id,
                )
            )
        promoted = device_entries(h.ctx)
        assert [(entry.key, entry.device) for entry in promoted] == [(entry.key, entry.device) for entry in rows]
        builder.place(promoted[0].key, ((-2.0, 0.5, -1.0),))
        document = h.ctx.session.document
        assert document.fixture_profiles == tuple(expected)
        assert document.fixtures[-1].def_id == document.fixtures[0].def_id
        assert any(profile.device_library_id for profile in expected)
        for binary in (True, False):
            codec = DmxtCodec()
            loaded = codec.decode(codec.encode(document, options={"binary": binary}).payload).document
            assert loaded
            assert loaded.fixture_profiles == document.fixture_profiles
            assert [(item.def_id, item.universe, item.start_channel) for item in loaded.fixtures] == [
                (item.def_id, item.universe, item.start_channel) for item in document.fixtures
            ]
        assert not h.sent_dmx_frames()


@pytest.mark.parametrize("library_id", ["", "external-profile-guid"])
def test_existing_profile_with_matching_card_id_is_never_rebound(library_id: str) -> None:
    card = next(c for c in load_builtin_device_cards() if c.model_id)
    fixture = FixtureProfile(
        id=card.card_id,
        name=card.name,
        channels=("custom",),
        device_library_id=library_id,
        function_channel_defaults={"custom": 0},
    )
    doc = ProjectDocument(fixture_profiles=(fixture,))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        (placed,) = WorldBuilder(h.ctx).place_fixtures(card.card_id, ((0.0, 0.0, 0.0),))
        assert h.ctx.session.document.get_fixture_profile(placed.def_id) is fixture
        assert not h.sent_dmx_frames()
