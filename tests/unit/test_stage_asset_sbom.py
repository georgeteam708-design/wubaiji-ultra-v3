"""Exercise the frozen asset inventory and its missing-credit gate without rendering or playback."""

from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from tools.release.generate_sbom import SbomComplianceError, generate_sbom, write_sbom

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[2]
_AUDIO = Path("assets/ui_mode_audio")
_WORLDS = Path("assets/worlds")


def _components(bundle: Path) -> list[dict[str, Any]]:
    components = generate_sbom(internal_dir=bundle)["components"]
    assert isinstance(components, list)
    return components


def _copy(bundle: Path, relative: Path) -> Path:
    dest = bundle / relative
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_ROOT / relative, dest)
    return dest


@pytest.mark.parametrize(
    ("asset", "notice"),
    [
        ("Ambient/hymn.ogg", "Ambient/NOTICE.md"),
        ("Ambient/unraveling.ogg", "Ambient/NOTICE.md"),
        ("Ambient/sleep.ogg", "Ambient/NOTICE.md"),
        ("Wubaiji/enter.wav", "Wubaiji/NOTICE.md"),
        ("Kenney-Interface-Sounds/click_001.ogg", "Kenney-Interface-Sounds/License.txt"),
        ("Kenney-Interface-Sounds/click_001.wav", "Kenney-Interface-Sounds/NOTICE.md"),
        ("Kenney-Interface-Sounds/world/place.wav", "Kenney-Interface-Sounds/world/NOTICE.md"),
    ],
)
def test_missing_or_blank_frozen_audio_notice_blocks_writing(tmp_path: Path, asset: str, notice: str) -> None:
    bundle = tmp_path / "_internal"
    target = tmp_path / "sbom.json"
    path = bundle / _AUDIO / asset
    path.parent.mkdir(parents=True)
    path.write_bytes(b"frozen audio")
    if asset.startswith("Kenney"):
        for companion in ("Kenney-Interface-Sounds/License.txt", "Kenney-Interface-Sounds/NOTICE.md"):
            if companion != notice:
                _copy(bundle, _AUDIO / companion)
    for missing in (True, False):
        if not missing:
            (bundle / _AUDIO / notice).write_text("  \n", encoding="utf8")
        with pytest.raises(SbomComplianceError, match=re.escape(notice)):
            write_sbom(target, internal_dir=bundle)
        assert not target.exists()
    _copy(bundle, _AUDIO / notice)
    (item,) = _components(bundle)
    assert item["evidence"]["occurrences"] == [{"location": (_AUDIO / asset).as_posix()}]


def test_music_and_original_effects_keep_their_own_evidence(tmp_path: Path) -> None:
    for folder in ("Kenney-Interface-Sounds", "Wubaiji", "Ambient"):
        _copy(tmp_path, _AUDIO / folder / "NOTICE.md")
    _copy(tmp_path, _AUDIO / "Kenney-Interface-Sounds/License.txt")
    assert not _components(tmp_path)
    for name in ("Ambient/sleep.ogg", "Wubaiji/place.wav", "Kenney-Interface-Sounds/click_001.wav"):
        _copy(tmp_path, _AUDIO / name)
    items = {entry["author"]: entry for entry in _components(tmp_path)}
    assert set(items) == {"Scott Buckley", "Wubaiji ULTRA Contributors", "Kenney"}
    track = items["Scott Buckley"]
    assert "Sleep" in track["name"]
    assert track["licenses"] == [{"license": {"id": "CC-BY-4.0"}}]
    assert track["externalReferences"] == [{"type": "website", "url": "https://www.scottbuckley.com.au/library/sleep/"}]
    assert items["Kenney"]["bom-ref"] == "asset:kenney-interface-sounds@1.0"
    assert items["Kenney"]["licenses"] == [{"license": {"id": "CC0-1.0"}}]
    assert items["Wubaiji ULTRA Contributors"]["licenses"] == [{"license": {"id": "MIT"}}]
    for author in ("Scott Buckley", "Wubaiji ULTRA Contributors"):
        item = items[author]
        file = tmp_path / item["evidence"]["occurrences"][0]["location"]
        assert item["hashes"] == [{"alg": "SHA-256", "content": hashlib.sha256(file.read_bytes()).hexdigest()}]
        assert {
            "name": "wubaiji:notice",
            "value": file.with_name("NOTICE.md").relative_to(tmp_path).as_posix(),
        } in item["properties"]


def test_unregistered_music_is_not_misattributed(tmp_path: Path) -> None:
    notice = _copy(tmp_path, _AUDIO / "Ambient/NOTICE.md")
    notice.with_name("untitled.ogg").write_bytes(b"unknown")
    with pytest.raises(SbomComplianceError, match=r"untitled\.ogg"):
        _components(tmp_path)
    payload = generate_sbom(internal_dir=tmp_path, enforce_compliance=False)
    assert payload["components"] == []
    metadata = payload["metadata"]
    assert isinstance(metadata, dict)
    assert {"name": "wubaiji:asset_violations_count", "value": "1"} in metadata["properties"]


def test_surfaces_are_discovered_in_frozen_glbs_and_reused_by_content(tmp_path: Path) -> None:
    _copy(tmp_path, _WORLDS / "cloud.glb")
    with pytest.raises(SbomComplianceError, match=r"LICENSES\.md"):
        _components(tmp_path)
    _copy(tmp_path, Path("LICENSES.md"))
    assert len(_components(tmp_path)) == 3
    for name in ("forest", "tide", "ember", "aurora"):
        _copy(tmp_path, _WORLDS / f"{name}.glb")
    items = _components(tmp_path)
    sources = _ROOT / "tools/asset_pipeline/terrain"
    expected = {hashlib.sha256(p.read_bytes()).hexdigest(): p.stem for p in sources.glob("*.jpg")}
    assert len(items) == len(expected) == 9
    assert {c["hashes"][0]["content"] for c in items} == set(expected)
    assert len({c["bom-ref"] for c in items}) == 9
    for item in items:
        assert item["licenses"] == [{"license": {"id": "CC0-1.0"}}]
        slug = item["externalReferences"][0]["url"].removeprefix("https://polyhaven.com/a/")
        stem = expected[item["hashes"][0]["content"]]
        label = stem.removeprefix(f"{slug}_").removesuffix("_1k")
        assert {"diff": "white-balanced diffuse", "nor_gl": "OpenGL", "arm": "recompressed"}[label] in item["name"]
        assert {"name": "wubaiji:notice", "value": "LICENSES.md"} in item["properties"]
        paths = {row["location"] for row in item["evidence"]["occurrences"]}
        names = {"rock_face": {"aurora"}, "rock_face_03": {"tide", "ember"}, "cliff_side": {"cloud", "forest"}}
        assert paths == {f"assets/worlds/{key}.glb" for key in names[slug]}


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        (b"cliff_side_arm_1k", b"cliff_side_bad_1k"),
        (b"cliff_side_diff_1k", b"cliff_side_arm_1k"),
        (b"polyhaven.com/a/cliff_side", b"polyhaven.com/a/rock_face"),
    ],
)
def test_damaged_map_names_block_partial_credits(tmp_path: Path, original: bytes, replacement: bytes) -> None:
    _copy(tmp_path, Path("LICENSES.md"))
    scene = _copy(tmp_path, _WORLDS / "cloud.glb")
    with scene.open("r+b") as stream:
        header = stream.read(20)
        chunk = stream.read(int.from_bytes(header[12:16], "little"))
        assert original in chunk
        stream.seek(20)
        patched = chunk.replace(original + b'"', replacement + b'"' + b" " * (len(original) - len(replacement)), 1)
        stream.write(patched)
    with pytest.raises(SbomComplianceError, match=r"cloud\.glb.*terrain"):
        _components(tmp_path)
    assert generate_sbom(internal_dir=tmp_path, enforce_compliance=False)["components"] == []


def test_unreadable_world_cannot_be_silently_certified(tmp_path: Path) -> None:
    scene = tmp_path / _WORLDS / "cloud.glb"
    scene.parent.mkdir(parents=True)
    scene.write_bytes(b"glTF")
    with pytest.raises(SbomComplianceError, match=r"assets/worlds/cloud\.glb"):
        _components(tmp_path)
