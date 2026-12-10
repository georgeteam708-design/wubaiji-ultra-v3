"""Tier-1 unit tests for unified configuration, legacy QSettings migration, and logging bootstrap."""

from __future__ import annotations

import ast
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from wubaiji.domain.enums import DmxProtocol, UiMode, Visual3DMode
from wubaiji.infrastructure.config import (
    AI_EFFECT_REGISTRY_FILENAME,
    AI_EFFECT_REGISTRY_KIND,
    MIGRATION_MARKER_KEY,
    AppSettings,
    AppSettingsStore,
    BackupPolicySettings,
    migrate_from_legacy_qsettings,
    migrate_into_store,
    migrate_legacy_buckets,
    resolve_ai_effect_paths,
)
from wubaiji.infrastructure.logging import (
    InterceptHandler,
    LoggingSession,
    bootstrap_logging,
    capture_exception,
    enforce_log_dir_quota,
    flush_crash_reports,
    get_breadcrumbs,
    record_breadcrumb,
    scrub_event_data,
    shutdown_logging,
    write_boot_trace,
)
from wubaiji.ports.services import ISettingsStore


class _FakeRegistryReader:
    def __init__(self, buckets: dict[str, dict[str, Any]]) -> None:
        self._buckets = buckets

    def read_app_values(self, organization: str, application: str) -> dict[str, Any]:
        assert organization == "Qascade"
        return dict(self._buckets.get(application, {}))


@pytest.mark.unit
def test_app_settings_defaults_and_validation(tmp_path: Path) -> None:
    cfg = AppSettings(
        ui_mode=UiMode.MINIMAL,
        theme="light",
        audio_device="ASIO4ALL",
        dmx_protocol=DmxProtocol.SACN,
        dmx_nic="192.168.10.20",
        visual_3d_mode=Visual3DMode.ANIME_GENSHIN,
        backup_policy=BackupPolicySettings(enabled=True, autosave_interval_min=5, max_backups=12),
    )
    assert cfg.ui_mode == UiMode.MINIMAL
    assert cfg.visual_3d_mode == Visual3DMode.ANIME_GENSHIN
    assert cfg.dmx_protocol == DmxProtocol.SACN
    assert cfg.backup_policy.max_backups == 12
    assert "toggle_ui_mode" in cfg.shortcuts

    with pytest.raises(ValidationError):
        AppSettings.model_validate({"visual_3d_mode": 9})

    settings_file = tmp_path / "settings.json"
    store = AppSettingsStore(settings_file, initial=cfg)
    assert isinstance(store, ISettingsStore)
    assert store.get("ui_mode") == UiMode.MINIMAL
    store.set("backup_policy.max_backups", 20)
    store.set("custom_flag", "alpha")
    assert "custom_flag" in store.all_keys()
    store.flush()

    reloaded = AppSettingsStore(settings_file)
    assert reloaded.settings.backup_policy.max_backups == 20
    assert reloaded.get("custom_flag") == "alpha"
    reloaded.delete("custom_flag")
    assert reloaded.get("custom_flag") is None


@pytest.mark.unit
def test_ai_effect_path_resolution_precedence(tmp_path: Path) -> None:
    env_home = tmp_path / "env_ai"
    reg_home = tmp_path / "reg_ai"
    legacy_root = tmp_path / "project_root"
    legacy_dir = legacy_root / "ai_effect_lab"
    local_app = tmp_path / "LocalAppData"

    env_home.mkdir()
    reg_home.mkdir()
    legacy_dir.mkdir(parents=True)
    reg_file = local_app / "WubaijiUltra" / AI_EFFECT_REGISTRY_FILENAME
    reg_file.parent.mkdir(parents=True)
    reg_file.write_text(
        json.dumps({"kind": AI_EFFECT_REGISTRY_KIND, "bundles": [{"path": str(reg_home)}]}),
        encoding="utf-8",
    )

    # 1. Explicit env wins over registry & legacy
    res1 = resolve_ai_effect_paths(
        environ={"WUBAIJI_AI_EFFECT_HOME": str(env_home), "LOCALAPPDATA": str(local_app)},
        workspace_root=legacy_root,
    )
    assert res1.source == "env"
    assert Path(res1.resolved_home) == env_home.resolve()

    # 2. Registry wins when env absent
    res2 = resolve_ai_effect_paths(
        environ={"LOCALAPPDATA": str(local_app)},
        workspace_root=legacy_root,
    )
    assert res2.source == "registry"
    assert Path(res2.resolved_home) == reg_home.resolve()

    # 3. Legacy dir fallback when registry has no existing bundle
    reg_file.unlink()
    res3 = resolve_ai_effect_paths(
        environ={"LOCALAPPDATA": str(local_app)},
        workspace_root=legacy_root,
    )
    assert res3.source == "legacy"
    assert Path(res3.resolved_home) == legacy_dir.resolve()


@pytest.mark.unit
def test_legacy_qsettings_migration_registry_ini_and_idempotency(tmp_path: Path) -> None:
    reader = _FakeRegistryReader(
        {
            "MainWindow": {
                "ui_mode": "minimal",
                "theme": "light",
                "visual_3d_mode": "1",
                "dmx_protocol": "sACN",
                "dmx_nic": "10.0.0.5",
                "audio_device": "Focusrite USB",
                "shortcuts/pane_maximize": "F11",
                "Geometry": b"\x01\x02\x03\x04",
            },
            "WorkspaceDocking": {
                "active_workspace": "arrangement",
                "dock_state": "@ByteArray(abcd)",
            },
            "OperatingPreferences": {"confirm_delete": "false"},
        }
    )

    store = AppSettingsStore(tmp_path / "app_settings.json")
    report = migrate_into_store(store, registry_reader=reader)
    assert report.settings.ui_mode == UiMode.MINIMAL
    assert report.settings.theme == "light"
    assert report.settings.visual_3d_mode == Visual3DMode.STYLIZED_2D_GRAPHIC
    assert report.settings.dmx_protocol == DmxProtocol.SACN
    assert report.settings.dmx_nic == "10.0.0.5"
    assert report.settings.audio_device == "Focusrite USB"
    assert report.settings.shortcuts["pane_maximize"] == "F11"
    assert "workspace_docking" in report.settings.dock_layouts
    assert store.get(MIGRATION_MARKER_KEY) is True

    # Idempotent second run does nothing
    second = migrate_into_store(store, registry_reader=reader)
    assert second.source_kind == "already_migrated"

    # Qt INI directory parsing parity
    ini_dir = tmp_path / "ini"
    ini_dir.mkdir()
    (ini_dir / "MainWindow.ini").write_text(
        "[General]\nui_mode=classic\nvisual_3d_mode=2\ndmx_nic=192.168.1.99\n[shortcuts]\ntoggle_ui_mode=Ctrl+M\n",
        encoding="utf-8",
    )
    ini_report = migrate_from_legacy_qsettings(ini_dir=ini_dir)
    assert ini_report.source_kind == "ini"
    assert ini_report.settings.visual_3d_mode == Visual3DMode.ANIME_GENSHIN
    assert ini_report.settings.shortcuts["toggle_ui_mode"] == "Ctrl+M"

    # Empty buckets edge case
    empty_report = migrate_legacy_buckets({})
    assert empty_report.source_kind == "empty"


@pytest.mark.unit
def test_logging_bootstrap_intercept_quota_and_offline_crash_bundle(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    crash_dir = tmp_path / "crashes"
    session: LoggingSession = bootstrap_logging(
        log_dir=log_dir,
        crash_dir=crash_dir,
        debug=True,
        online=False,
        dsn="",
        enable_stderr=False,
        install_hooks=False,
    )
    try:
        assert session.sentry_online is False
        assert isinstance(logging.root.handlers[0], InterceptHandler)

        write_boot_trace("boot ok")
        logging.getLogger("unit.test.probe").info("stdlib intercepted message")
        record_breadcrumb("ui", "Opened fixture library", level="info", data={"count": 46})
        assert len(get_breadcrumbs()) == 1

        secret_val = "".join(["secret", "-value-xyz"])
        user_path = "".join(["C:\\Users\\", "al", "ice\\secret"])
        bearer = "Bearer " + "".join(["tok", "_secret_123"])
        sk_tok = "sk-" + "".join(["9988", "7766"])
        try:
            raise RuntimeError(f"Failure reading {user_path} {bearer} {sk_tok}")
        except RuntimeError as exc:
            capture_exception(exc, extra={"api_key": secret_val})

        report_path = flush_crash_reports()
        assert report_path is not None
        assert report_path.is_file()
        bundles = list(crash_dir.glob("sentry_bundle_*.json"))
        assert len(bundles) == 1
        bundle_data = json.loads(bundles[0].read_text(encoding="utf-8"))
        assert bundle_data["extra"]["api_key"] == "[REDACTED]"
        exc_msg = bundle_data["exception"]["values"][0]["value"]
        assert "alice" not in exc_msg
        assert "tok_secret_123" not in exc_msg
        assert "99887766" not in exc_msg
        assert "<USER_HOME>" in exc_msg
        assert "[REDACTED]" in exc_msg
        assert "[REDACTED_KEY]" in exc_msg

        log_text = (log_dir / "wubaiji_ultra.log").read_text(encoding="utf-8")
        assert "stdlib intercepted message" in log_text
        boot_text = (log_dir / "boot_trace.log").read_text(encoding="utf-8")
        assert "boot ok" in boot_text
    finally:
        shutdown_logging()

    # Quota trim preserves active logs while removing older rotated logs
    old_file = log_dir / "wubaiji_ultra.1.log"
    mid_file = log_dir / "wubaiji_ultra.2.log"
    old_file.write_bytes(b"A" * 512)
    mid_file.write_bytes(b"B" * 512)
    now = time.time()
    os.utime(old_file, (now - 100, now - 100))
    os.utime(mid_file, (now - 50, now - 50))
    enforce_log_dir_quota(log_dir, max_bytes=600)
    assert not old_file.exists()
    assert (log_dir / "wubaiji_ultra.log").exists()


@pytest.mark.unit
def test_scrub_event_data_and_zero_forbidden_patterns() -> None:
    raw = {
        "message": r"Path C:\Users\BobUser\Desktop\show.dmxt Bearer abcDEF12345 sk-prod12345",
        "headers": {"Authorization": "secret", "x_token": "tok"},
        "safe": 42,
    }
    scrubbed = scrub_event_data(raw)
    assert "BobUser" not in scrubbed["message"]
    assert "abcDEF12345" not in scrubbed["message"]
    assert "sk-prod12345" not in scrubbed["message"]
    assert scrubbed["headers"]["Authorization"] == "[REDACTED]"
    assert scrubbed["headers"]["x_token"] == "[REDACTED]"
    assert scrubbed["safe"] == 42

    # Verify logging bootstrap contains zero ctypes/dbghelp/_InProcAsyncContext
    src_path = Path(__file__).resolve().parents[2] / "src" / "wubaiji" / "infrastructure" / "logging" / "bootstrap.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names} | {
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module
    }
    assert "ctypes" not in imported
    defined_classes = {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}
    referenced_names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    assert "_InProcAsyncContext" not in defined_classes
    assert "_InProcAsyncContext" not in referenced_names

    # Verify headless import purity: no PySide6 / PyQt6 loaded when importing config/logging/codecs
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "import wubaiji.infrastructure.config, wubaiji.infrastructure.logging, wubaiji.infrastructure.codecs; "
                "assert not any(k.startswith(('PySide6', 'PyQt6')) for k in sys.modules)"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr
