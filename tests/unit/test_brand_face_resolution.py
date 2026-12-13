"""Local brand discovery and face selection without a Qt application or licensed font files."""

from __future__ import annotations

from pathlib import Path

import pytest

from wubaiji.ui.theme import fonts

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "family",
    [
        "HYWenHei-85W",
        "hywenhei 85w [HanYi]",
        "汉仪文黑85W",
        "漢儀文黑 85W",
        "汉仪文黑－８５Ｗ",
        "汉仪文黑-85W (TrueType)",
        "HYWenHei-HEW",
    ],
)
def test_localized_face_aliases(family: str) -> None:
    assert fonts.is_brand_family(family)


@pytest.mark.parametrize(
    "family",
    ["", "HYWenHei-75W", "汉仪文黑 55W", "HYWenHei-85WPreview", "汉仪文黑85W测试版", "HYWenHei-HEW2"],
)
def test_other_weights_and_prefix_lookalikes_are_rejected(family: str) -> None:
    assert not fonts.is_brand_family(family)
    assert fonts.brand_style(family, ("85W", "Extra Bold")) is None


@pytest.mark.parametrize(
    ("family", "styles", "expected"),
    [
        ("汉仪文黑", ("Regular", "Extra Bold", "85W"), "85W"),
        ("HYWenHei", ("Heavy", "85W", "Extra Bold"), "85W"),
        ("漢儀文黑", ("75W", "Extra Bold"), "Extra Bold"),
        ("HYWenHei", ("75W", "Regular", "Heavy"), None),
        ("汉仪文黑", ("HEW", "85WPreview"), None),
        ("汉仪文黑", (), None),
        ("汉仪文黑-85W", ("Regular",), "Regular"),
        ("HYWenHei 85W", (), ""),
        ("HYWenHei-HEW", ("Heavy",), "Heavy"),
    ],
)
def test_style_is_verified_and_returned_as_reported(family: str, styles: tuple[str, ...], expected: str | None) -> None:
    assert fonts.brand_style(family, iter(styles)) == expected


@pytest.mark.parametrize(
    ("family", "style", "accepted"),
    [
        ("漢儀文黑 85W [HanYi]", "Regular", True),
        ("HYWenHei-HEW", "Heavy", True),
        ("汉仪文黑", "８５Ｗ", True),
        ("HYWenHei", "Extra Bold", True),
        ("HYWenHei", "Regular", False),
        ("汉仪文黑", "Heavy", False),
        ("HYWenHei-75W", "Extra Bold", False),
        ("LXGW WenKai Screen", "Regular", False),
    ],
)
def test_resolved_face_requires_both_family_and_style(family: str, style: str, accepted: bool) -> None:
    assert fonts.is_brand_face(family, style) is accepted


def test_discovery_preserves_source_order_and_deduplicates_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    primary = tmp_path / "override" / "HYWenHei-85W.ttf"
    legacy = tmp_path / "legacy" / "HYWenHei-85W.ttf"
    setting = tmp_path / "configured" / "汉仪文黑 85W.otf"
    repo = tmp_path / "assets" / "brand" / "fonts" / "漢儀文黑 ８５Ｗ.ttf"
    local = tmp_path / "WubaijiUltra" / "fonts" / "HYWenHei-85W.ttc"
    system = tmp_path / "system" / "HYWenHei-85W.ttf"
    monkeypatch.setenv("WUBAIJI_UI_FONT_FILE", str(primary))
    monkeypatch.setenv("QASCADE_UI_FONT_FILE", str(legacy))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(fonts, "_iter_windows_registry_fonts", lambda: iter((system, primary, system)))
    monkeypatch.setattr(fonts, "_iter_dir_fonts", lambda folder: (p for p in (repo, local) if p.parent == folder))
    paths = fonts.discover_brand_font_paths(settings={"display.brand_font_file": str(setting)}, repo_root=tmp_path)
    expected = (primary, legacy, setting, repo, local, system)
    assert tuple(p for p in paths if p in expected) == expected


@pytest.mark.parametrize("exact_path", [None, Path("local.otf")])
def test_explicit_85w_outranks_earlier_aliases_and_keeps_first_equal_candidate(exact_path: Path | None) -> None:
    styles = {"HYWenHei-HEW": ["Heavy"], "HYWenHei": ["Extra Bold"], "汉仪文黑": ["85W"], "HYWenHei-85W": ["Regular"]}
    candidates = (
        (Path("postscript.ttf"), "HYWenHei-HEW"),
        (Path("collection.ttc"), "HYWenHei"),
        (exact_path, "汉仪文黑"),
        (Path("later.otf"), "HYWenHei-85W"),
    )
    chosen = fonts.select_brand_face(iter(candidates), styles.__getitem__)
    assert chosen is not None
    assert (chosen.path, chosen.family, chosen.style) == (exact_path, "汉仪文黑", "85W")
    assert chosen.is_brand
    assert not chosen.bundled


def test_postscript_face_remains_available_when_no_explicit_85w_exists() -> None:
    chosen = fonts.select_brand_face([(None, "HYWenHei-HEW")], lambda _: ("Heavy",))
    assert chosen is not None
    assert (chosen.family, chosen.style, chosen.path) == ("HYWenHei-HEW", "Heavy", None)


def test_installed_full_85w_family_beats_postscript_file_even_with_regular_style() -> None:
    candidates = [(Path("override.ttf"), "HYWenHei-HEW"), (None, "汉仪文黑 85W")]
    chosen = fonts.select_brand_face(candidates, lambda _: ("Regular",))
    assert chosen is not None
    assert (chosen.family, chosen.style, chosen.path) == ("汉仪文黑 85W", "Regular", None)


def test_failed_glyph_verification_tries_the_next_source() -> None:
    checked: list[Path | None] = []

    def verify(face: fonts.BrandFaceInfo) -> bool:
        checked.append(face.path)
        return face.path is None

    rejected = Path("override.ttf")
    candidates = [(rejected, "HYWenHei-85W"), (None, "汉仪文黑 85W")]
    chosen = fonts.select_brand_face(candidates, lambda _: ("Regular",), verify=verify)
    assert checked == [rejected, None]
    assert chosen is not None
    assert (chosen.path, chosen.family) == (None, "汉仪文黑 85W")
    assert fonts.select_brand_face(candidates, lambda _: ("Regular",), verify=lambda _: False) is None


def test_unavailable_brand_returns_no_face_even_with_a_promising_filename() -> None:
    assert fonts.select_brand_face((), lambda _: ()) is None
    candidates = ((Path("HYWenHei-85W.ttf"), "HYWenHei-75W"), (None, "汉仪文黑"), (None, "LXGW WenKai Screen"))
    assert fonts.select_brand_face(candidates, lambda _: ("Heavy", "Regular")) is None


def test_rejected_style_does_not_hide_a_verified_style_in_the_same_family() -> None:
    candidates = [(None, "漢儀文黑")]
    chosen = fonts.select_brand_face(
        candidates, lambda _: ("Regular", "85W", "Extra Bold"), verify=lambda face: face.style == "Extra Bold"
    )
    assert chosen is not None
    assert chosen.style == "Extra Bold"
