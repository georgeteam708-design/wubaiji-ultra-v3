"""Build the construction shelf once per catalog change and filter it without Qt."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING
from unicodedata import normalize

from msgspec.structs import replace

from wubaiji.ui.panels.scene3d.catalog import FAMILY_LABELS, Scene3DDeviceCard, load_builtin_device_cards
from wubaiji.ui.panels.scene3d.world_builder import library_profiles

if TYPE_CHECKING:
    from wubaiji.application.context import ApplicationContext
    from wubaiji.domain.fixtures import FixtureProfile

_CHANNEL_COUNT = re.compile(r"(?<!\S)([0-9]{1,4})\s*(?:ch|通道)(?!\S)")


@dataclass(frozen=True, slots=True)
class PaletteEntry:
    key: str
    label: str
    detail: str
    group: str = ""
    keywords: str = ""
    device: Scene3DDeviceCard | None = None
    channel_count: int = 0
    installed: bool = False


def _fold(text: str) -> str:
    return normalize("NFKC", text).casefold()


def _card_terms(card: Scene3DDeviceCard) -> tuple[str, ...]:
    return card.name, card.family_label, card.family_id, card.model_id, card.status_badge, "内置"


def _profile_entry(
    profile: FixtureProfile, group: str, card: Scene3DDeviceCard | None, *, installed: bool
) -> PaletteEntry:
    count = profile.effective_channel_count()
    fields = (
        profile.name,
        profile.id,
        profile.family,
        FAMILY_LABELS.get(profile.family, ""),
        "已安装 设备库" if installed else "",
        group,
        profile.device_library_id,
        profile.gdtf_type_id,
        *profile.channels,
        *profile.function_channel_names.values(),
        *(_card_terms(card) if card else ()),
    )
    return PaletteEntry(
        f"fixture:{profile.id}",
        profile.name,
        f"{group} · {count} 通道",
        group,
        _fold(" ".join(fields)),
        card,
        count,
        installed,
    )


def device_entries(ctx: ApplicationContext | None) -> tuple[PaletteEntry, ...]:
    """Follow WorldBuilder's profile precedence, retaining the original IDs and thumbnails."""
    builtins = {card.card_id: card for card in load_builtin_device_cards()}
    rows: list[PaletteEntry] = []
    if ctx is not None:
        doc = ctx.session.document
        # Query providers once without masking IDs already in the project. Only identical
        # profiles keep installed membership after promotion, never custom overrides.
        catalog = library_profiles(replace(doc, fixture_profiles=()), getattr(ctx, "effects", None))
        installed = {profile.id: profile for profile in catalog if profile.id}
        seen: set[str] = set()
        for profile in doc.fixture_profiles:
            if not profile.id or profile.id in seen:
                continue
            seen.add(profile.id)
            same = installed.pop(profile.id, None) == profile
            rows.append(_profile_entry(profile, "工程", builtins.pop(profile.id, None), installed=same))
        for profile in installed.values():
            rows.append(_profile_entry(profile, "设备库", builtins.pop(profile.id, None), installed=True))
    for card in builtins.values():
        fields = (card.card_id, *_card_terms(card), *card.channels)
        rows.append(
            PaletteEntry(
                f"fixture:{card.card_id}",
                card.name,
                f"{card.family_label} · {card.channel_count} 通道",
                "内置",
                _fold(" ".join(fields)),
                card,
                card.channel_count,
            )
        )
    return tuple(rows)


def filter_devices(entries: tuple[PaletteEntry, ...], query: str, group: str = "") -> tuple[PaletteEntry, ...]:
    """Match all words in any order. A standalone '3CH' or '3 通道' specifies an exact footprint."""
    query = _fold(query)
    counts = {int(value) for value in _CHANNEL_COUNT.findall(query)}
    if len(counts) > 1:
        return ()
    words = (_CHANNEL_COUNT.sub(" ", query) if counts else query).split()
    if not group and not words and not counts:
        return entries
    # A device promoted to the project after first placement remains on both shelves.
    return tuple(
        row
        for row in entries
        if (
            not group
            or row.group == group
            or (group == "内置" and row.device is not None)
            or (group == "设备库" and row.installed)
        )
        and (not counts or row.channel_count in counts)
        and all(word in row.keywords for word in words)
    )
