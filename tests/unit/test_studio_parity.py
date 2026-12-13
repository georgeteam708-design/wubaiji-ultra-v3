"""Keep the staged migration checklist accountable to the actual workbench registry."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from wubaiji.ui.shell._godot_player import studio_routes

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[2]


def test_studio_checklist_covers_each_registered_route_in_order() -> None:
    ledger = (_ROOT / "docs/engineering/GODOT_STUDIO14_PARITY.md").read_text(encoding="utf-8")
    rows = [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in ledger.splitlines()
        if re.match(r"^\|\s*\d+\s*\|", line)
    ]
    catalog = studio_routes()
    assert [(int(row[0]), row[1].strip("`")) for row in rows] == [(r["code"], r["id"]) for r in catalog]
    for row, route in zip(rows, catalog, strict=True):
        assert len(row) == 6, route["id"]
        assert all(row), f"Missing evidence, status or regression step for {route['id']}"
        if route["group"] != "工作区":
            evidence = _ROOT / "src/wubaiji/ui/panels" / row[3].strip("`")
            assert evidence.is_file(), f"Update source reference for {route['id']}"
