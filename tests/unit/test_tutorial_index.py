"""The offline manual must remain complete when paged and searchable."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from wubaiji.ui.panels.tutorial.viewmodel import TutorialViewModel

pytestmark = pytest.mark.unit


def test_manual_partitions_every_character_and_resolves_all_internal_links() -> None:
    vm = TutorialViewModel()
    path = vm.manual_path()
    assert path is not None
    original = path.read_text(encoding="utf-8-sig")
    pages = [entry for entry in vm.list_entries() if entry.path == path]
    assert "".join(page.html_content for page in pages) == original
    assert len({page.doc_id for page in pages}) == len(pages)
    assert len(pages) == original.count('<section class="chapter"') + 1
    assert pages[0].doc_id == "user_manual"
    anchors = {name for page in pages for name in page.anchors}
    references = set(re.findall(r"""href=["']#([^"']+)["']""", original))
    assert references <= anchors
    assert any("ultra-v2-quickstart" in p.anchors for p in pages if p.doc_id == "chapter:ch0")
    assert any(p.doc_id == "chapter:ch7" for p in vm.list_entries("TIMELINE"))
    assert any(p.doc_id == "guide:network_safety" for p in vm.list_entries("安全联锁"))


def test_cached_manual_refreshes_when_replaced_and_falls_back_when_absent(tmp_path: Path) -> None:
    path = tmp_path / "assets" / "tutorial" / "用户手册.html"
    path.parent.mkdir(parents=True)
    path.write_text("<html><body>独立页面</body></html>", encoding="utf-8")
    page = TutorialViewModel(repo_root=tmp_path).default_entry()
    assert page is not None
    assert "独立页面" in page.html_content
    assert TutorialViewModel(repo_root=tmp_path).default_entry() is page
    path.write_text(
        '<body>目录<section class="chapter" id="sample"><h2>示例 &amp; 指南</h2></section></body>', encoding="utf-8"
    )
    chapter = TutorialViewModel(repo_root=tmp_path).list_entries("示例")
    assert len(chapter) == 1
    assert chapter[0].title == "示例 & 指南"
    path.unlink()
    assert all(p.doc_id.startswith("guide:") for p in TutorialViewModel(repo_root=tmp_path).list_entries())
