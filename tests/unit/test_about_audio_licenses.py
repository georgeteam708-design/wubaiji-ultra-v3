"""Check visible credits against the shipped files without opening a dialog or playing audio."""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest
import soundfile as sf

from wubaiji.ui.dialogs.about_licenses_dialog import LGPL_NOTICE_TEXT, AboutLicensesDialog
from wubaiji.ui.dialogs.catalog import resolve_dialog_class

pytestmark = pytest.mark.unit

_ASSETS = Path(__file__).resolve().parents[2] / "assets"
_AUDIO = _ASSETS / "ui_mode_audio"


def test_about_keeps_program_licenses_and_distinguishes_the_two_sound_packs() -> None:
    assert resolve_dialog_class("about_licenses") is AboutLicensesDialog
    for notice in ("MIT License", "LGPL-3.0", "PySide6-QtAds", "PyAV / FFmpeg"):
        assert notice in LGPL_NOTICE_TEXT
    assert "Kenney Interface Sounds 1.0 · CC0 1.0" in LGPL_NOTICE_TEXT
    assert "https://kenney.nl/assets/interface-sounds" in LGPL_NOTICE_TEXT
    assert "Wubaiji · MIT License" in LGPL_NOTICE_TEXT
    cues = {file.stem for file in (_AUDIO / "Wubaiji").glob("*.wav")}
    assert len(cues) == 9
    assert any(set(line.split("、")) == cues for line in LGPL_NOTICE_TEXT.splitlines())


@pytest.mark.parametrize(
    ("title", "slug", "filename", "start", "end"),
    [
        ("Hymn To The Dawn", "hymn-to-the-dawn", "hymn.ogg", 4, 135),
        ("Sleep", "sleep", "sleep.ogg", 4, 147),
        ("Unraveling", "unraveling", "unraveling.ogg", 3, 117),
    ],
)
def test_menu_music_credits_match_published_excerpts(
    title: str, slug: str, filename: str, start: int, end: int
) -> None:
    notice = next(section for section in LGPL_NOTICE_TEXT.split("\n\n") if filename in section)
    assert f"'{title}' by Scott Buckley - released under CC-BY 4.0. www.scottbuckley.com.au" in notice
    assert f"https://www.scottbuckley.com.au/library/{slug}/" in notice
    assert f"00:{start:02d}–{end // 60:02d}:{end % 60:02d}" in notice
    assert "https://creativecommons.org/licenses/by/4.0/" in LGPL_NOTICE_TEXT
    for change in ("截取", "48 kHz", "调整音量", "2 秒淡入", "6 秒淡出", "Ogg Vorbis"):
        assert change in LGPL_NOTICE_TEXT
    info = sf.info(_AUDIO / "Ambient" / filename)
    assert (info.subtype, info.channels, info.samplerate, info.frames) == ("VORBIS", 2, 48000, (end - start) * 48000)


@pytest.mark.parametrize("scene", ["aurora", "tide", "ember", "cloud", "forest"])
def test_terrain_credits_match_the_embedded_poly_haven_maps(scene: str) -> None:
    assert "Poly Haven · CC0 1.0" in LGPL_NOTICE_TEXT
    for term in ("漫反射", "白平衡", "原版 OpenGL 法线", "重新压缩", "ARM", "环境光遮蔽、粗糙度、金属度"):
        assert term in LGPL_NOTICE_TEXT
    assert "https://creativecommons.org/publicdomain/zero/1.0/" in LGPL_NOTICE_TEXT
    # Read only the first (JSON) chunk. The binary textures are not needed for attribution.
    with (_ASSETS / "worlds" / f"{scene}.glb").open("rb") as stream:
        stream.seek(12)
        size, kind = struct.unpack("<I4s", stream.read(8))
        assert kind == b"JSON"
        metadata = json.loads(stream.read(size))
    source = metadata["asset"]["copyright"].split()[-1]
    credit = next(section for section in LGPL_NOTICE_TEXT.split("\n\n") if f"{scene}.glb" in section)
    assert source in credit.splitlines()
    texture = source.rsplit("/", 1)[-1]
    assert {image["name"] for image in metadata["images"]} == {
        f"{texture}_{kind}_1k" for kind in ("diff", "nor_gl", "arm")
    }
