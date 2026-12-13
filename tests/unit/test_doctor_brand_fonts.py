"""Font diagnostics use the existing resolver, without a display or an installed typeface."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest
from tools.debug import diag_doctor

from wubaiji.infrastructure.config import settings
from wubaiji.ui.theme import fonts

pytestmark = pytest.mark.unit


def test_headless_candidates_are_counts_and_do_not_import_qt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "PySide6.QtGui", None)
    paths = (Path(__file__), Path("private-name.ttf"))
    discover = Mock(return_value=paths)
    monkeypatch.setattr(fonts, "discover_brand_font_paths", discover)
    check = diag_doctor.check_brand_fonts(settings={})
    discover.assert_called_once_with(settings={}, repo_root=diag_doctor.REPO_ROOT)
    assert check.status == "ok"
    assert check.details == {"qt_checked": False, "candidate_count": 2, "candidate_files": 1}
    assert all(path.name not in repr(check) for path in paths)


@pytest.mark.parametrize(
    ("family", "style", "run_family", "missing", "reason", "bootstrap"),
    [
        ("汉仪文黑", "85W", "汉仪文黑 85W", 0, None, False),
        ("汉仪文黑", "85W", "Other", 0, "glyph_fallback", False),
        ("汉仪文黑", "85W", "汉仪文黑 85W", 1, "missing_glyphs", False),
        ("Other", "Regular", "Other", 0, "no_verified_brand_face", False),
        ("汉仪文黑", "85W", "汉仪文黑 85W", 0, None, True),
    ],
)
def test_qt_diagnostics_install_only_on_bootstrap(
    monkeypatch: pytest.MonkeyPatch,
    family: str,
    style: str,
    run_family: str,
    missing: int,
    reason: str | None,
    bootstrap: bool,
) -> None:
    class FakeApp:
        def __init__(self, argv: list[str] | None = None) -> None:
            self.argv = argv

        @staticmethod
        def instance() -> FakeApp | None:
            return None if bootstrap else app

        def thread(self) -> SimpleNamespace:
            return SimpleNamespace(isCurrentThread=lambda: True)

        def font(self) -> object:
            return font

    app, font = FakeApp(), object()
    gui = ModuleType("PySide6.QtGui")
    monkeypatch.setattr(gui, "QGuiApplication", FakeApp, raising=False)
    info = SimpleNamespace(family=lambda: family, styleName=lambda: style, weight=lambda: 800)
    monkeypatch.setattr(gui, "QFontInfo", lambda _: info, raising=False)
    monkeypatch.setitem(sys.modules, gui.__name__, gui)
    monkeypatch.setattr(diag_doctor, "sys", SimpleNamespace(platform="win32", modules=sys.modules))
    installed = fonts.BrandFaceInfo(family, Path("private-name.ttf"), family != "Other", family == "Other", style)
    monkeypatch.setattr(fonts, "current_brand_face", lambda _: installed)
    monkeypatch.setattr(fonts, "discover_brand_font_paths", Mock(return_value=()))
    install = Mock()
    monkeypatch.setattr(fonts, "install_brand_fonts", install)
    runs = Mock(return_value=((run_family, "Regular", missing),))
    monkeypatch.setattr(fonts, "font_glyph_runs", runs)
    check = diag_doctor.check_brand_fonts(settings={}, start_qt=True)
    if bootstrap:
        install.assert_called_once()
        assert install.call_args.args[0].argv == ["diag_doctor", "-platform", "windows"]
        assert install.call_args.kwargs == {"settings": {}, "repo_root": diag_doctor.REPO_ROOT}
    else:
        install.assert_not_called()
    runs.assert_called_once_with(font, "雾白纪设备库")
    assert check.details["qt_checked"]
    assert (check.details["family"], check.details["style"]) == (family, style)
    assert check.details["weight"] == 800
    assert check.details["glyph_runs"][0]["family"] == run_family
    assert check.details["fallback_reason"] == reason
    assert check.details["is_brand"] == (reason is None)
    assert "private-name" not in repr(check)


def test_font_only_cli_skips_unrelated_checks_and_redacts_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(diag_doctor, "run_diagnostics", Mock(side_effect=AssertionError))
    monkeypatch.setattr(settings, "AppSettingsStore", Mock(return_value={}))
    monkeypatch.setattr(fonts, "discover_brand_font_paths", Mock(side_effect=OSError("private-name.ttf")))
    assert diag_doctor.main(["--brand-fonts", "--json"]) == 0
    output = capsys.readouterr().out
    assert "private-name" not in output
    (check,) = json.loads(output)["checks"]
    assert check["check_id"] == "brand_fonts"
    assert check["status"] == "warn"
    assert check["details"]["error"] == "OSError"
