"""The shipped rounded face and its OFL notice are a single release unit."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from tools.release.generate_sbom import SbomComplianceError, generate_sbom

from wubaiji.ui.theme.tokens import BRAND_BUNDLED_FAMILY, BRAND_FAMILIES, DISPLAY_FONT_FAMILIES, UI_FONT_FAMILIES

pytestmark = pytest.mark.unit
_FONTS = Path("assets/brand/fonts")
_FACE = "ResourceHanRoundedCN-Medium.ttf"
_LICENSE = "ResourceHanRounded-LICENSE.txt"


def test_rounded_release_asset_and_local_brand_precedence() -> None:
    fonts = Path(__file__).resolve().parents[2] / _FONTS
    with (fonts / _FACE).open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    assert digest == "b2ec1727fbc04b70255db6cb71be0eca3b7a7167ef11655059c5576cc920143f"
    notice = (fonts / _LICENSE).read_text(encoding="utf-8")
    assert "SIL OPEN FONT LICENSE Version 1.1" in notice
    assert "Cyano Hao" in notice
    assert "Adobe" in notice
    for families in (UI_FONT_FAMILIES, DISPLAY_FONT_FAMILIES):
        assert families[: len(BRAND_FAMILIES)] == BRAND_FAMILIES
        assert families[len(BRAND_FAMILIES)] == BRAND_BUNDLED_FAMILY


def test_only_present_assets_enter_sbom_and_require_license(tmp_path: Path) -> None:
    fonts = tmp_path / _FONTS
    fonts.mkdir(parents=True)
    face = fonts / _FACE
    face.write_bytes(b"packaged font")
    with pytest.raises(SbomComplianceError, match="ResourceHanRounded-LICENSE"):
        generate_sbom(internal_dir=tmp_path)
    (fonts / _LICENSE).write_text("OFL-1.1", encoding="utf-8")
    components = generate_sbom(internal_dir=tmp_path)["components"]
    assert isinstance(components, list)
    (rounded,) = (c for c in components if c["name"] == "Resource Han Rounded CN Medium")
    assert rounded["version"] == "0.990"
    assert rounded["licenses"] == [{"license": {"id": "OFL-1.1"}}]
    assert rounded["hashes"] == [{"alg": "SHA-256", "content": hashlib.sha256(face.read_bytes()).hexdigest()}]
