"""Workshop entry points, resolved in memory without a renderer or a full asset bake."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from tools import stage_equipment as equipment

pytestmark = pytest.mark.unit


def test_workshop_catalog_preserves_offsets_and_retired_meshes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Stub only expensive geometry generation. Keep the installed manifest and catalog writer.
    def stub(*_args: object, **_kwargs: object) -> bytes:
        return b"glTF"

    for factory in ("_reference", "_optics", "_truss", "_wall"):
        monkeypatch.setattr(equipment, factory, stub)
    monkeypatch.setattr(equipment.stage_hydraulics, "build", stub)
    rigs = equipment._ASSEMBLIES
    monkeypatch.setattr(equipment, "_ASSEMBLIES", tuple((k, title, stub, outlet) for k, title, _, outlet in rigs))
    equipment.build(tmp_path)

    root = tmp_path / "equipment"
    catalog = json.loads((root / "catalog.json").read_bytes())
    rows = {row["key"]: row for row in catalog}
    assert len(rows) == len(catalog)
    assert len({row["title"] for row in catalog}) == len(catalog)
    for key, row in rows.items():
        assert row["path"] == f"equipment/{key}.glb"
        assert (tmp_path / row["path"]).is_file()
    for key in ("pump", "light_rgbw", "light_winch", "jet_fan", "jet_axial", "jet_swirl", "jet_air", "jet_air_multi"):
        assert rows[key]["hidden"] is True
        assert (root / "lod" / f"{key}.glb").is_file()
    assert (root / "jet_dual_basic.glb").is_file()
    assert "jet_dual_basic" not in rows
    assert {"jet_huaxin", "jet_oase", "jet_leaper", "jet_vario", "jet_hjc"} <= rows.keys()
    assert len({factory for _, _, factory, _ in rigs}) == len(rigs)
    for key, _, _, outlet in rigs:
        assert rows[key]["category"] == "jet"
        assert not rows[key].get("hidden")
        assert rows[key]["outlet"] == list(outlet)
        assert len(outlet) == 3
        assert all(math.isfinite(v) for v in outlet)
    assert rows["jet_curtain"]["outlet"] == [0.0, 0.0, 0.0]
    assert rows["jet_hjc"]["outlet"][2] != 0.0
    assert rows["jet_oase"]["outlet"][0] != 0.0
