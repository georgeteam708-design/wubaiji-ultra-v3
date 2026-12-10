"""Pure-Python / Windows-registry one-way reader shim migrating legacy QSettings keys.

ZERO Qt imports (`PySide6`/`PyQt6`). Supports:
  - Windows Registry (`HKCU\\Software\\Qascade\\<App>`) via stdlib `winreg`
  - Qt `IniFormat` `.ini` files (`MainWindow.ini`, `OperatingPreferences.ini`, `WorkspaceDocking.ini`)
  - In-memory raw legacy dictionaries (for deterministic unit testing)
"""

from __future__ import annotations

import base64
import configparser
import math
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final, Protocol

from pydantic import BaseModel, Field

from wubaiji.domain.enums import DmxProtocol, UiMode, Visual3DMode

from .settings import AppSettings, AppSettingsStore

LEGACY_QSETTINGS_ORG: Final[str] = "Qascade"
LEGACY_QSETTINGS_APPS: Final[tuple[str, ...]] = (
    "MainWindow",
    "OperatingPreferences",
    "WorkspaceDocking",
    "ExternalJoystickBindings",
)
MIGRATION_MARKER_KEY: Final[str] = "legacy_qsettings_migrated"


class RegistryReader(Protocol):
    """Injectable Windows Registry abstraction for headless testing."""

    def read_app_values(self, organization: str, application: str) -> dict[str, Any]: ...


class Win32RegistryReader:
    """Read `HKCU\\Software\\<org>\\<app>` recursively using stdlib `winreg`."""

    def read_app_values(self, organization: str, application: str) -> dict[str, Any]:
        if sys.platform != "win32":
            return {}
        import winreg

        root_subkey = rf"Software\{organization}\{application}"
        out: dict[str, Any] = {}
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, root_subkey) as key:
                self._walk_key(winreg, key, "", out)
        except OSError:
            return {}
        return out

    def _walk_key(self, winreg: Any, key: Any, prefix: str, out: dict[str, Any]) -> None:
        num_subkeys, num_values, _ = winreg.QueryInfoKey(key)
        for idx in range(num_values):
            try:
                name, val, _reg_type = winreg.EnumValue(key, idx)
            except OSError:
                continue
            full_name = f"{prefix}/{name}" if prefix else str(name)
            out[full_name] = _decode_qt_variant(val)
        for idx in range(num_subkeys):
            try:
                sub_name = winreg.EnumKey(key, idx)
                with winreg.OpenKey(key, sub_name) as sub_key:
                    next_prefix = f"{prefix}/{sub_name}" if prefix else sub_name
                    self._walk_key(winreg, sub_key, next_prefix, out)
            except OSError:
                continue


def _decode_qt_variant(value: Any) -> Any:
    """Decode common Qt QSettings string/bytes encodings into JSON-safe Python types."""
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, str):
        stripped = value.strip()
        low = stripped.lower()
        if low == "true":
            return True
        if low == "false":
            return False
        if stripped.startswith("@ByteArray(") and stripped.endswith(")"):
            inner = stripped[len("@ByteArray(") : -1]
            return base64.b64encode(inner.encode("latin-1", errors="replace")).decode("ascii")
        if stripped.startswith("@Invalid("):
            return None
        return value
    return value


def _parse_bool(raw: Any, default: bool) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)) and raw in (0, 1):
        return bool(raw)
    if isinstance(raw, str):
        parsed = {"true": True, "false": False, "1": True, "0": False, "yes": True, "no": False}
        hit = parsed.get(raw.strip().lower())
        if hit is not None:
            return hit
    return default


def _parse_int(raw: Any, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    if isinstance(raw, bool):
        return default
    try:
        val = int(float(str(raw).strip()))
    except (TypeError, ValueError, OverflowError):
        return default
    if minimum is not None and val < minimum:
        return default
    if maximum is not None and val > maximum:
        return default
    return val


def _parse_float(raw: Any, default: float, *, minimum: float | None = None, maximum: float | None = None) -> float:
    if isinstance(raw, bool):
        return default
    try:
        val = float(str(raw).strip())
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(val):
        return default
    if minimum is not None and val < minimum:
        return default
    if maximum is not None and val > maximum:
        return default
    return val


def read_qsettings_ini_dir(
    ini_dir: Path | str,
    *,
    organization: str = LEGACY_QSETTINGS_ORG,
) -> dict[str, dict[str, Any]]:
    """Parse Qt `QSettings.IniFormat` files inside `ini_dir` without importing Qt."""
    base = Path(ini_dir)
    result: dict[str, dict[str, Any]] = {}
    if not base.is_dir():
        return result

    candidates_by_app: dict[str, list[Path]] = {
        app: [base / organization / f"{app}.ini", base / f"{app}.ini"] for app in LEGACY_QSETTINGS_APPS
    }
    for app, files in candidates_by_app.items():
        for path in files:
            if not path.is_file():
                continue
            parser = configparser.ConfigParser(interpolation=None)
            parser.optionxform = str  # type: ignore[assignment]
            try:
                parser.read(path, encoding="utf-8")
            except (OSError, configparser.Error, UnicodeError):
                continue
            app_map: dict[str, Any] = {}
            for section in parser.sections():
                clean_sec = section.replace("%2F", "/")
                for key, val in parser.items(section):
                    clean_key = key.replace("%2F", "/")
                    full_key = clean_key if clean_sec in ("General", "%General") else f"{clean_sec}/{clean_key}"
                    app_map[full_key] = _decode_qt_variant(val)
            if app_map:
                result[app] = app_map
            break
    return result


def read_legacy_registry(
    *,
    organization: str = LEGACY_QSETTINGS_ORG,
    reader: RegistryReader | None = None,
) -> dict[str, dict[str, Any]]:
    """Read all legacy `QSettings(organization, app)` buckets via Windows Registry."""
    reg = reader if reader is not None else Win32RegistryReader()
    out: dict[str, dict[str, Any]] = {}
    for app in LEGACY_QSETTINGS_APPS:
        values = reg.read_app_values(organization, app)
        if values:
            out[app] = values
    return out


class MigrationReport(BaseModel):
    """Structured outcome of a one-way legacy QSettings migration."""

    settings: AppSettings
    migrated_keys: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    source_kind: str = "empty"
    legacy_buckets: dict[str, dict[str, Any]] = Field(default_factory=dict)


def _norm_lookup(bucket: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in bucket:
            return bucket[key]
        alt = key.replace("/", "\\")
        if alt in bucket:
            return bucket[alt]
    return None


def _migrate_shortcuts_from_main(
    main_win: Mapping[str, Any],
    data: dict[str, Any],
    migrated: list[str],
) -> None:
    shortcuts_map = dict(data.get("shortcuts") or {})
    for k, v in main_win.items():
        norm_k = k.replace("\\", "/")
        if norm_k.startswith("shortcuts/") and isinstance(v, str) and v.strip():
            action = norm_k[len("shortcuts/") :]
            if action:
                shortcuts_map[action] = v.strip()
                migrated.append(f"shortcuts.{action}")
    data["shortcuts"] = shortcuts_map


def _migrate_main_ui_fields(
    main_win: Mapping[str, Any],
    data: dict[str, Any],
    migrated: list[str],
    warnings: list[str],
) -> None:
    raw_mode = _norm_lookup(main_win, "ui_mode")
    if isinstance(raw_mode, str) and raw_mode.strip().lower() in ("classic", "minimal"):
        data["ui_mode"] = UiMode(raw_mode.strip().lower())
        migrated.append("ui_mode")

    for lookup_keys, dst_key in (
        (("classic_work_area",), "classic_work_area"),
        (("active_work_area_v1", "active_work_area"), "active_work_area"),
        (("theme", "ui/theme"), "theme"),
    ):
        val = _norm_lookup(main_win, *lookup_keys)
        if isinstance(val, str) and val.strip():
            data[dst_key] = val.strip()
            migrated.append(dst_key)

    for lookup_keys, dst_key, default_bool in (
        (("ui_notifications_enabled",), "ui_notifications_enabled", True),
        (("ui_mode_transition_sound",), "ui_mode_transition_sound", False),
        (("soft_kuwahara", "engine3d/soft_kuwahara"), "soft_kuwahara", False),
        (("engine3d/show_fixture_names", "show_fixture_names_3d"), "show_fixture_names_3d", False),
    ):
        raw_bool = _norm_lookup(main_win, *lookup_keys)
        if raw_bool is not None:
            data[dst_key] = _parse_bool(raw_bool, default_bool)
            migrated.append(dst_key)

    raw_scale = _norm_lookup(main_win, "display/interface_scale_percent")
    if raw_scale is not None:
        scale = _parse_float(raw_scale, 0.0, minimum=100.0, maximum=400.0)
        if scale >= 100.0:
            data["interface_scale_percent"] = scale
            migrated.append("interface_scale_percent")
        elif str(raw_scale).strip() not in ("0", "0.0", ""):
            warnings.append(f"Ignored out-of-range interface_scale_percent: {raw_scale!r}")

    raw_vmode = _norm_lookup(main_win, "engine3d/visual_mode", "visual_3d_mode")
    if raw_vmode is not None:
        mode_int = _parse_int(raw_vmode, -1, minimum=0, maximum=2)
        if mode_int in (0, 1, 2):
            data["visual_3d_mode"] = Visual3DMode(mode_int)
            migrated.append("visual_3d_mode")


def _migrate_main_io_and_docking(
    main_win: Mapping[str, Any],
    data: dict[str, Any],
    migrated: list[str],
    warnings: list[str],
) -> None:
    raw_audio_dev = _norm_lookup(main_win, "audio/device", "audio_device")
    if isinstance(raw_audio_dev, str):
        data["audio_device"] = raw_audio_dev.strip()
        migrated.append("audio_device")

    raw_dmx_proto = _norm_lookup(main_win, "dmx/protocol", "dmx_protocol")
    if isinstance(raw_dmx_proto, str):
        try:
            data["dmx_protocol"] = DmxProtocol(raw_dmx_proto.strip())
            migrated.append("dmx_protocol")
        except ValueError:
            warnings.append(f"Ignored unknown legacy DMX protocol: {raw_dmx_proto!r}")

    raw_dmx_nic = _norm_lookup(main_win, "dmx/nic", "network/nic", "dmx_nic")
    if isinstance(raw_dmx_nic, str):
        data["dmx_nic"] = raw_dmx_nic.strip()
        migrated.append("dmx_nic")

    backup_policy = dict(data.get("backup_policy") or {})
    raw_as_en = _norm_lookup(main_win, "autosave/enabled")
    if raw_as_en is not None:
        backup_policy["autosave_enabled"] = _parse_bool(raw_as_en, False)
        migrated.append("backup_policy.autosave_enabled")
    raw_as_int = _norm_lookup(main_win, "autosave/interval")
    if raw_as_int is not None:
        backup_policy["autosave_interval_min"] = _parse_int(raw_as_int, 5, minimum=1, maximum=240)
        migrated.append("backup_policy.autosave_interval_min")
    data["backup_policy"] = backup_policy

    dock_layouts = dict(data.get("dock_layouts") or {})
    for dock_key in ("geometry", "windowState", "ui_layout_ver"):
        dval = _norm_lookup(main_win, dock_key)
        if dval is not None:
            dock_layouts[dock_key] = _decode_qt_variant(dval)
            migrated.append(f"dock_layouts.{dock_key}")
    data["dock_layouts"] = dock_layouts


def migrate_legacy_buckets(
    buckets: Mapping[str, Mapping[str, Any]],
    *,
    base_settings: AppSettings | None = None,
    source_kind: str = "mapping",
) -> MigrationReport:
    """Convert raw QSettings buckets (`MainWindow`, `OperatingPreferences`, ...) into `AppSettings`."""
    data = (base_settings or AppSettings()).model_dump(mode="python")
    migrated: list[str] = []
    warnings: list[str] = []

    main_win = buckets.get("MainWindow", {})
    if main_win:
        _migrate_main_ui_fields(main_win, data, migrated, warnings)
        _migrate_main_io_and_docking(main_win, data, migrated, warnings)
        _migrate_shortcuts_from_main(main_win, data, migrated)

    docking = buckets.get("WorkspaceDocking", {})
    if docking:
        dock_layouts = dict(data.get("dock_layouts") or {})
        dock_layouts["workspace_docking"] = {k: _decode_qt_variant(v) for k, v in docking.items()}
        data["dock_layouts"] = dock_layouts
        _migrate_shortcuts_from_main(main_win, data, migrated)
        migrated.append("dock_layouts.workspace_docking")

    for bucket_name, extra_key in (
        ("OperatingPreferences", "operating_preferences"),
        ("ExternalJoystickBindings", "external_joystick_bindings"),
    ):
        bucket = buckets.get(bucket_name, {})
        if bucket:
            extra = dict(data.get("extra") or {})
            extra[extra_key] = {k: _decode_qt_variant(v) for k, v in bucket.items()}
            data["extra"] = extra
            migrated.append(f"extra.{extra_key}")

    extra = dict(data.get("extra") or {})
    if migrated:
        extra[MIGRATION_MARKER_KEY] = True
    data["extra"] = extra

    settings = AppSettings.model_validate(data)
    return MigrationReport(
        settings=settings,
        migrated_keys=tuple(migrated),
        warnings=tuple(warnings),
        source_kind=source_kind if buckets else "empty",
        legacy_buckets={k: dict(v) for k, v in buckets.items()},
    )


def migrate_from_legacy_qsettings(
    *,
    ini_dir: Path | str | None = None,
    organization: str = LEGACY_QSETTINGS_ORG,
    registry_reader: RegistryReader | None = None,
    base_settings: AppSettings | None = None,
) -> MigrationReport:
    """Read legacy QSettings from INI dir (if provided) or Windows Registry and convert to `AppSettings`."""
    if ini_dir is not None:
        buckets = read_qsettings_ini_dir(ini_dir, organization=organization)
        source_kind = "ini"
    else:
        buckets = read_legacy_registry(organization=organization, reader=registry_reader)
        source_kind = "registry"
    return migrate_legacy_buckets(buckets, base_settings=base_settings, source_kind=source_kind)


def migrate_into_store(
    store: AppSettingsStore,
    *,
    ini_dir: Path | str | None = None,
    organization: str = LEGACY_QSETTINGS_ORG,
    registry_reader: RegistryReader | None = None,
    force: bool = False,
) -> MigrationReport:
    """Idempotently run one-way migration into `AppSettingsStore` and flush if changes were applied."""
    if not force and bool(store.get(MIGRATION_MARKER_KEY, False)):
        return MigrationReport(settings=store.settings, source_kind="already_migrated")

    report = migrate_from_legacy_qsettings(
        ini_dir=ini_dir,
        organization=organization,
        registry_reader=registry_reader,
        base_settings=store.settings,
    )
    if report.migrated_keys:
        dumped = report.settings.model_dump(mode="python")
        for key, val in dumped.items():
            if key == "extra":
                for ek, ev in val.items():
                    store.set(ek, ev)
            else:
                store.set(key, val)
        store.flush()
    return report


__all__ = [
    "LEGACY_QSETTINGS_APPS",
    "LEGACY_QSETTINGS_ORG",
    "MIGRATION_MARKER_KEY",
    "MigrationReport",
    "RegistryReader",
    "Win32RegistryReader",
    "migrate_from_legacy_qsettings",
    "migrate_into_store",
    "migrate_legacy_buckets",
    "read_legacy_registry",
    "read_qsettings_ini_dir",
]
