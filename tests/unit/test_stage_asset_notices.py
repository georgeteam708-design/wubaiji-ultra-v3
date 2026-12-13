"""Verify the credited stage assets against shipped files without playback or regeneration."""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path

import pytest
import soundfile as sf

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[2]
_AUDIO = _ROOT / "assets/ui_mode_audio"
_TERRAIN = _ROOT / "tools/asset_pipeline/terrain"
_RECORDINGS = (
    ("hymn.ogg", "Hymn To The Dawn", "hymn-to-the-dawn", 4, 131),
    ("unraveling.ogg", "Unraveling", "unraveling", 3, 114),
    ("sleep.ogg", "Sleep", "sleep", 4, 143),
)


def _credit(text: str, key: str) -> str:
    rows = [line for line in text.splitlines() if key in line]
    assert len(rows) == 1, (key, rows)
    return rows[0]


def _timecode(seconds: int) -> str:
    minutes, remainder = divmod(seconds, 60)
    return f"{minutes:02d}:{remainder:02d}"


def test_menu_recordings_have_individual_credits_and_exact_excerpt_lengths() -> None:
    text = (_ROOT / "LICENSES.md").read_text(encoding="utf-8")
    assert "https://creativecommons.org/licenses/by/4.0/" in text
    assert "assets/ui_mode_audio/Ambient/" in text
    assert "2-second fade-in" in text
    assert "6-second fade-out" in text
    folder = _AUDIO / "Ambient"
    notice = (folder / "NOTICE.md").read_text(encoding="utf-8")
    assert "https://creativecommons.org/licenses/by/4.0/" in notice
    assert "2-second fade-in" in notice
    assert "6-second fade-out" in notice
    assert {p.name for p in folder.glob("*.ogg")} == {item[0] for item in _RECORDINGS}
    for filename, title, slug, start, length in _RECORDINGS:
        row = _credit(text, filename)
        assert title.casefold() in row.casefold()
        assert "Scott Buckley" in row
        assert f"https://www.scottbuckley.com.au/library/{slug}/" in row
        assert "CC BY 4.0" in row
        assert _timecode(start) in row
        assert _timecode(start + length) in row
        assert f"{length} s" in row
        section = next(block for block in notice.split("\n## ") if filename in block)
        assert f"'{title}' by Scott Buckley" in section
        assert f"https://www.scottbuckley.com.au/library/{slug}/" in section
        assert hashlib.sha256((folder / filename).read_bytes()).hexdigest() in section
        info = sf.info(folder / filename)
        assert (info.format, info.subtype) == ("OGG", "VORBIS")
        assert (info.channels, info.samplerate, info.frames) == (2, 48_000, 48_000 * length)


def test_original_effects_keep_a_separate_mit_notice() -> None:
    text = (_ROOT / "LICENSES.md").read_text(encoding="utf-8")
    row = _credit(text, "assets/ui_mode_audio/Wubaiji/NOTICE.md")
    assert "MIT" in row
    assert "CC0-1.0" in _credit(text, "https://kenney.nl/assets/interface-sounds")
    folder = _AUDIO / "Wubaiji"
    notice = (folder / "NOTICE.md").read_text(encoding="utf-8")
    assert "MIT" in notice
    files = list(folder.glob("*.wav"))
    assert len(files) == 9
    for path in files:
        assert path.name in notice


def test_surface_notices_distinguish_original_and_processed_jpegs() -> None:
    notice = (_TERRAIN / "NOTICE.md").read_text(encoding="utf-8")
    for text in (notice, (_ROOT / "LICENSES.md").read_text(encoding="utf-8")):
        for word in ("white-balanced", "OpenGL", "recompressed", "ambient occlusion", "roughness", "metalness"):
            assert word in text
    files = list(_TERRAIN.glob("*.jpg"))
    assert len(files) == 9
    for path in files:
        original = _credit(notice, path.name).split("`")[3]
        assert len(bytes.fromhex(original)) == 32
        unmodified = path.stem.endswith("_nor_gl_1k")
        assert (hashlib.sha256(path.read_bytes()).hexdigest() == original) is unmodified, path.name


def test_worlds_embed_the_credited_local_surface_jpegs_verbatim() -> None:
    text = (_ROOT / "LICENSES.md").read_text(encoding="utf-8")
    notice = (_TERRAIN / "NOTICE.md").read_text(encoding="utf-8")
    assert "https://creativecommons.org/publicdomain/zero/1.0/" in notice
    assert "CC0-1.0" in _credit(text, "https://polyhaven.com/license")
    seen: set[str] = set()
    for world in ("aurora", "tide", "ember", "cloud", "forest"):
        path = _ROOT / "assets/worlds" / f"{world}.glb"
        row = _credit(text, path.name)
        # Read just the glTF JSON chunk and the image views, leaving the mesh data on disk.
        with path.open("rb") as stream:
            stream.seek(12)
            size, kind = struct.unpack("<I4s", stream.read(8))
            assert kind == b"JSON"
            doc = json.loads(stream.read(size))
            binary_start = stream.tell() + 8
            images = doc["images"]
            source = doc["asset"]["copyright"].rsplit("/", 1)[-1]
            assert f"(https://polyhaven.com/a/{source})" in row, path.name
            assert f"(https://polyhaven.com/a/{source})" in notice
            assert len(images) == 3
            assert {img["name"] for img in images} == {f"{source}_{kind}_1k" for kind in ("diff", "nor_gl", "arm")}
            for image in images:
                original = _TERRAIN / (image["name"] + ".jpg")
                assert image["mimeType"] == "image/jpeg"
                view = doc["bufferViews"][image["bufferView"]]
                stream.seek(binary_start + view.get("byteOffset", 0))
                assert stream.read(view["byteLength"]) == original.read_bytes(), (path.name, original.name)
                seen.add(original.name)
    assert seen == {path.name for path in _TERRAIN.glob("*.jpg")}
