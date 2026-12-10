"""Tier-1 headless unit tests for ScenarioHarness, diag_doctor, panel_sandbox, scaffold & visual metrics."""

from __future__ import annotations

import ast
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.harness import ScenarioHarness  # noqa: E402
from tools.debug.diag_doctor import run_diagnostics  # noqa: E402
from tools.debug.panel_sandbox import list_registered_panels  # noqa: E402
from tools.quality.ast_redundancy import (  # noqa: E402
    REPO_ROOT,
    check_no_inline_qss_and_scattered_hex,
    check_qss_role_coverage,
)
from tools.quality.check_commit_msg import validate_commit_message  # noqa: E402
from tools.quality.visual_metrics import (  # noqa: E402
    check_brand_icon_assets,
    compute_ssim_mad_delta,
    evaluate_canvas_luminance,
    evaluate_titlebar_luminance,
)
from tools.scaffold import SCAFFOLD_KINDS, generate_scaffold  # noqa: E402

from wubaiji.domain.enums import DmxLayerId  # noqa: E402
from wubaiji.ports.registries import (  # noqa: E402
    IAIProvider,
    IEffectPlugin,
    IFormatCodec,
    ITrackTypePlugin,
)


def _locate_ruff() -> str | None:
    venv_ruff = REPO_ROOT / ".venv" / "Scripts" / "ruff.exe"
    if venv_ruff.is_file():
        return str(venv_ruff)
    return shutil.which("ruff")


def _load_module_from_path(module_name: str, file_path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.unit
def test_scenario_harness_headless_dmx_clock_events_and_zero_qt() -> None:
    with ScenarioHarness(ai_responses=('{"ok": true}',)) as h:
        h.arm_interlock()
        h.submit_dmx_layer(DmxLayerId.PROGRAMMER, universe=1, channels={1: 200, 5: 128})
        frame = h.flush_dmx(universe=1)
        assert len(frame) == 512
        assert frame[0] == 200
        assert frame[4] == 128
        assert len(h.sent_dmx_frames(universe=1)) >= 1

        t1 = h.advance(0.5)
        assert t1 == pytest.approx(0.5)
        h.events.publish("test.ping", {"v": 42})
        assert h.events_for("test.ping") == [{"v": 42}]
        assert h.ctx.ai_registry.get_provider("fake_ai") is h.ai_provider


@pytest.mark.unit
def test_diag_doctor_runs_cleanly_and_returns_structured_checks() -> None:
    checks = run_diagnostics(repo_root=REPO_ROOT)
    assert len(checks) >= 9
    ids = {c.check_id for c in checks}
    assert {"python_runtime", "brand_icon_sha256", "runtime_assets", "artnet_udp_loopback"} <= ids
    for chk in checks:
        assert chk.status in {"ok", "warn", "fail"}
        assert chk.summary


@pytest.mark.unit
def test_panel_sandbox_lists_registered_panels_headlessly() -> None:
    rows = list_registered_panels()
    panel_ids = {pid for pid, _, _ in rows}
    assert len(rows) >= 12
    assert {"programmer", "timeline", "topview", "dispatch"} <= panel_ids


@pytest.mark.unit
def test_visual_metrics_evaluators_and_brand_icon_gate() -> None:
    icon_gate = check_brand_icon_assets(REPO_ROOT)
    assert icon_gate.passed, icon_gate.summary

    ivory = np.full((120, 200, 3), (246, 242, 234), dtype=np.uint8)
    dark = np.full((120, 200, 3), (24, 27, 33), dtype=np.uint8)

    assert evaluate_titlebar_luminance(ivory).passed is True
    assert evaluate_titlebar_luminance(dark).passed is False
    assert evaluate_canvas_luminance(ivory, surface_name="ivory").passed is True
    assert evaluate_canvas_luminance(dark, surface_name="dark").passed is False

    same = compute_ssim_mad_delta(ivory, ivory, workspace="same")
    assert same.ssim == pytest.approx(1.0, abs=1e-4)
    assert same.mad_rgb == pytest.approx(0.0, abs=1e-4)

    diff = compute_ssim_mad_delta(dark, ivory, workspace="diff")
    assert diff.mad_rgb > 180.0
    assert diff.candidate_dark_ratio > 0.99


@pytest.mark.unit
def test_scaffold_all_five_kinds_compile_lint_and_satisfy_contracts(tmp_path: Path) -> None:
    all_generated: list[Path] = []
    for kind in SCAFFOLD_KINDS:
        name = f"demo_{kind.replace('-', '_')}"
        paths = generate_scaffold(kind, name, output_root=tmp_path)
        assert paths
        all_generated.extend(paths)
        for path in paths:
            assert path.is_file()
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            assert tree is not None

    # Verify generated panel ViewModel has ZERO Qt imports
    panel_vm = tmp_path / "src" / "wubaiji" / "ui" / "panels" / "demo_panel" / "viewmodel.py"
    vm_text = panel_vm.read_text(encoding="utf-8")
    assert "PySide6" not in vm_text
    assert "PyQt6" not in vm_text

    # Verify generated UI tree passes inline-QSS & scattered-hex gate + role coverage against real stylesheet
    tmp_src = tmp_path / "src" / "wubaiji"
    (tmp_src / "ui" / "theme").mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        REPO_ROOT / "src" / "wubaiji" / "ui" / "theme" / "stylesheet.py",
        tmp_src / "ui" / "theme" / "stylesheet.py",
    )
    assert check_no_inline_qss_and_scattered_hex(tmp_src).passed
    assert check_qss_role_coverage(tmp_src).passed

    # Verify ruff check (including C901) passes cleanly on EVERY generated file
    ruff_bin = _locate_ruff()
    if ruff_bin is not None:
        proc = subprocess.run(
            [
                ruff_bin,
                "check",
                "--config",
                str(REPO_ROOT / "pyproject.toml"),
                "--select",
                "E,F,W,I,UP,B,SIM,C90",
                *[str(p) for p in all_generated],
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Ruff failed on scaffolded files:\n{proc.stdout}\n{proc.stderr}"

    # Verify generated plugins satisfy their L1 Protocols & plug into ScenarioHarness
    eff_mod = _load_module_from_path(
        "_scaffold_demo_effect",
        tmp_src / "plugins" / "effects" / "demo_effect_plugin.py",
    )
    eff_plugin = eff_mod.DemoEffectEffectPlugin()
    assert isinstance(eff_plugin, IEffectPlugin)

    codec_mod = _load_module_from_path(
        "_scaffold_demo_codec",
        tmp_src / "infrastructure" / "codecs" / "demo_codec_codec.py",
    )
    codec_plugin = codec_mod.DemoCodecCodec()
    assert isinstance(codec_plugin, IFormatCodec)

    track_mod = _load_module_from_path(
        "_scaffold_demo_track",
        tmp_src / "plugins" / "tracks" / "demo_track_track.py",
    )
    track_plugin = track_mod.DemoTrackTrackPlugin()
    assert isinstance(track_plugin, ITrackTypePlugin)

    ai_mod = _load_module_from_path(
        "_scaffold_demo_ai",
        tmp_src / "infrastructure" / "ai" / "demo_ai_provider_provider.py",
    )
    ai_plugin = ai_mod.DemoAiProviderAIProvider()
    assert isinstance(ai_plugin, IAIProvider)

    with ScenarioHarness(plugins=(eff_plugin, codec_plugin, track_plugin, ai_plugin)) as h:
        assert h.ctx.effects.get_preset("demo_effect_pulse") is not None
        assert h.ctx.codecs.get("demo_codec") is codec_plugin
        assert h.ctx.ai_registry.get_provider("demo_ai_provider") is ai_plugin


@pytest.mark.unit
@pytest.mark.parametrize(
    "msg",
    [
        "feat(dmx): add 16-bit motor clamp",
        "fix(ui/timeline): preserve precharge_lead_ms=0.0",
        "chore(repo)!: drop legacy oracle_tools directory",
        "docs: update CONTRIBUTING guide",
        "Merge pull request #42 from wubaiji/feat/dx12-hud",
        'Revert "feat(dmx): experimental clamp"',
        "# Git comment header\nstyle(repo): apply ruff format\n\n# Please enter the commit message\n",
    ],
)
def test_check_commit_msg_accepts_valid_conventional_commits(msg: str) -> None:
    res = validate_commit_message(msg)
    assert res.valid, res.reason


@pytest.mark.unit
@pytest.mark.parametrize(
    "msg",
    [
        "",
        "   \n# only comments\n",
        "update stuff",
        "WIP: quick hack",
        "feat(dmx): wip",
        "Feat(dmx): uppercase type rejected",
        "feat(DMX): uppercase scope rejected",
        "feat(dmx): ok",
        "feat(dmx): trailing period rejected.",
        "unknown(dmx): invalid commit type",
    ],
)
def test_check_commit_msg_rejects_non_conforming_commits(msg: str) -> None:
    res = validate_commit_message(msg)
    assert not res.valid
