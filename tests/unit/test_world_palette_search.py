"""Construction shelf queries preserve placement IDs across project and library changes."""

from __future__ import annotations

import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.ui.panels.scene3d.catalog import load_builtin_device_cards
from wubaiji.ui.panels.scene3d.world_builder import WorldBuilder
from wubaiji.ui.shell._world_palette_search import device_entries, filter_devices

pytestmark = pytest.mark.unit


def test_multilingual_words_and_exact_footprint_preserve_identifiers() -> None:
    profile = FixtureProfile(
        id="Desk-07",
        name="ＥＤＧＥ 光束",
        family="two_axis_jet",
        channels=("motor_x", "pump", "function_1"),
        function_channel_names={"function_1": "频闪速度"},
        gdtf_type_id="Type-A8",
        device_library_id="Lib-B5",
    )
    other = FixtureProfile("Desk-070", name="光束", channel_count=13)
    doc = ProjectDocument(fixture_profiles=(profile, other))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        entries = device_entries(h.ctx)
        first = entries[0]
        assert first.key == "fixture:Desk-07"
        assert first.label == profile.name
        assert first.detail == "工程 · 3 通道"
        assert filter_devices(entries, "  \t　") is entries
        assert filter_devices(entries, "光束 DESK-07", "工程") == entries[:2]
        for query in (
            "光束　ＤＥＳＫ－０７ edge",
            "type-a8 二维喷头 LIB-b5",
            "频闪\tMOTOR_X 光束",
            "３ＣＨ",
            "光束 3 通道",
            "3ch 3通道",
        ):
            (match,) = filter_devices(entries, query, "工程")
            assert match is first
        assert not filter_devices(entries, "3CH 13通道", "工程")
        assert not filter_devices(entries, "13CH 频闪", "工程")
        assert not filter_devices(entries, "不存在的设备")
        assert not h.ctx.session.is_dirty
        assert not h.sent_dmx_frames()


def test_builtin_alias_and_thumbnail_survive_project_override() -> None:
    card = next(c for c in load_builtin_device_cards() if c.model_id)
    original = filter_devices(device_entries(None), f"{card.card_id} {card.model_id}", "内置")
    assert original[0].device is card
    authored = FixtureProfile(card.card_id, name="现场改名", channels=("R", "G", "B"))
    doc = ProjectDocument(fixture_profiles=(authored,))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        entries = device_entries(h.ctx)
        assert sum(entry.key == original[0].key for entry in entries) == 1
        (entry,) = filter_devices(entries, "现场改名", "工程")
        assert entry.device is card
        assert entry.label == authored.name
        assert filter_devices(entries, f"{card.name} {card.model_id} 3ch", "内置")[0] is entry
        assert not filter_devices(entries, "现场改名", "设备库")


class _Provider:
    provider_id = "palette"
    calls = 0

    def list_profiles(self) -> tuple[FixtureProfile, ...]:
        self.calls += 1
        return FixtureProfile("desk-1", "同名预设"), FixtureProfile("installed", "独立设备")

    def get_profile(self, profile_id: str) -> FixtureProfile | None:
        return next((p for p in self.list_profiles() if p.id == profile_id), None)


def test_installed_profiles_are_read_once_and_follow_project_precedence() -> None:
    provider = _Provider()
    profiles = tuple(FixtureProfile(f"desk-{i}", f"光束 {i}") for i in range(2000))
    doc = ProjectDocument(fixture_profiles=profiles)
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        h.ctx.effects.register_fixture_provider(provider)
        entries = device_entries(h.ctx)
        assert not filter_devices(entries, "同名预设")
        assert filter_devices(entries, "", "设备库") == (entries[len(profiles)],)
        assert filter_devices(entries, "installed 独立")[0].detail == "设备库 · 1 通道"
        matches = filter_devices(entries, "desk-190")
        assert matches == (entries[190], *entries[1900:1910])
        assert filter_devices(entries, "光束 DESK-1634")[0] is entries[1634]
        assert provider.calls == 1


def test_installed_device_remains_searchable_after_placement_until_customized() -> None:
    provider = _Provider()
    with ScenarioHarness(load_builtins=False) as h:
        h.ctx.effects.register_fixture_provider(provider)
        (original,) = filter_devices(device_entries(h.ctx), "设备库 独立", "设备库")
        WorldBuilder(h.ctx).place(original.key, ((0.0, 0.0, 0.0),))
        before = provider.calls
        entries = device_entries(h.ctx)
        assert provider.calls == before + 1
        (promoted,) = filter_devices(entries, "设备库 独立", "设备库")
        assert promoted.key == original.key
        assert filter_devices(entries, "已安装 独立", "工程") == (promoted,)
        assert sum(row.key == promoted.key for row in entries) == 1

        override = FixtureProfile("installed", "独立设备", channel_count=2)
        h.ctx.session.new_project(document=ProjectDocument(fixture_profiles=(override,)))
        entries = device_entries(h.ctx)
        assert not filter_devices(entries, "独立", "设备库")
        assert not filter_devices(entries, "已安装 独立")
        assert filter_devices(entries, "独立 2CH", "工程")[0].key == original.key
        assert not h.sent_dmx_frames()
