"""The shipped screen reading face and its OFL notice are a single release unit."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from tools.release.generate_sbom import SbomComplianceError, generate_sbom

from wubaiji.ui.theme.tokens import BRAND_BUNDLED_FAMILY, BRAND_FAMILIES, DISPLAY_FONT_FAMILIES, UI_FONT_FAMILIES

pytestmark = pytest.mark.unit
_FONTS = Path("assets/brand/fonts")
_LICENSE = "ChillRoundGothic-LICENSE.txt"
_WEIGHTS = {
    "Medium": "401edab0771f03bd9a5fcdb51d9850c08ac2417c9dacc7843ac4dc6342838253",
    "Bold": "7786713cbc1bde2ec2a4161fbb552e2a7d3e187737eeb581a48485d352a14caa",
}


@pytest.mark.parametrize("weight", _WEIGHTS)
def test_bundled_weights_and_local_brand_precedence(weight: str) -> None:
    fonts = Path(__file__).resolve().parents[2] / _FONTS
    face = f"ChillRoundGothic_{weight}.otf"
    with (fonts / face).open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    assert digest == _WEIGHTS[weight]
    notice = (fonts / _LICENSE).read_text(encoding="utf-8")
    assert "SIL OPEN FONT LICENSE Version 1.1" in notice
    assert "Copyright 2023 The ChillRoundGothic Project Authors" in notice
    css = (fonts / "web-ui.css").read_text(encoding="utf-8")
    assert css.index("HYWenHei-85W") < css.index(BRAND_BUNDLED_FAMILY) < css.index("Source Han Sans SC")
    assert f'url("./{face}")' in css
    assert "http:" not in css
    assert "https:" not in css
    for families in (UI_FONT_FAMILIES, DISPLAY_FONT_FAMILIES):
        assert families[: len(BRAND_FAMILIES)] == BRAND_FAMILIES
        assert families[len(BRAND_FAMILIES)] == BRAND_BUNDLED_FAMILY


@pytest.mark.parametrize("weight", _WEIGHTS)
def test_only_present_assets_enter_sbom_and_require_license(tmp_path: Path, weight: str) -> None:
    fonts = tmp_path / _FONTS
    fonts.mkdir(parents=True)
    face = fonts / f"ChillRoundGothic_{weight}.otf"
    face.write_bytes(b"packaged font")
    with pytest.raises(SbomComplianceError, match="ChillRoundGothic-LICENSE"):
        generate_sbom(internal_dir=tmp_path)
    (fonts / _LICENSE).write_text("OFL-1.1", encoding="utf-8")
    components = generate_sbom(internal_dir=tmp_path)["components"]
    assert isinstance(components, list)
    (item,) = (c for c in components if c["name"].startswith(BRAND_BUNDLED_FAMILY))
    assert item["name"] == f"{BRAND_BUNDLED_FAMILY} {weight}"
    assert item["version"] == "3.750"
    assert item["licenses"] == [{"license": {"id": "OFL-1.1"}}]
    assert item["hashes"] == [{"alg": "SHA-256", "content": hashlib.sha256(face.read_bytes()).hexdigest()}]
