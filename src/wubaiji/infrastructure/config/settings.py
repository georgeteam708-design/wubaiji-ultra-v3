"""Unified headless application settings store backed by pydantic-settings and platformdirs.

Zero Qt imports. Implements `wubaiji.ports.services.ISettingsStore` with atomic
JSON persistence, strict Pydantic validation, and externalized AI bundle path
resolution (`WUBAIJI_AI_EFFECT_HOME` -> `ai-effect-lab.json` -> legacy fallback).
"""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

import platformdirs
from pydantic import BaseModel, Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from wubaiji.domain.enums import DmxProtocol, UiMode, Visual3DMode

logger = logging.getLogger(__name__)

APP_DIR_NAME: Final[str] = "WubaijiUltra"
AI_EFFECT_HOME_ENV: Final[str] = "WUBAIJI_AI_EFFECT_HOME"
AI_EFFECT_REGISTRY_FILENAME: Final[str] = "ai-effect-lab.json"
AI_EFFECT_REGISTRY_KIND: Final[str] = "qascade.ai_effect_registry"
LEGACY_AI_LAB_DIR: Final[str] = "ai_effect_lab"

DEFAULT_SHORTCUTS: Final[dict[str, str]] = {
    "toggle_ui_mode": "Ctrl+Shift+M",
    "workspace_construction": "Ctrl+Shift+1",
    "workspace_arrangement": "Ctrl+Shift+2",
    "workspace_control": "Ctrl+Shift+3",
    "workspace_quad": "Ctrl+Shift+4",
    "pane_maximize": "Alt+`",
    "panel_programmer": "Ctrl+1",
    "panel_topview": "Ctrl+2",
    "panel_effects": "Ctrl+3",
    "panel_dispatch": "Ctrl+4",
    "panel_fixture_groups": "Ctrl+5",
    "panel_patch": "Ctrl+6",
    "panel_matrix": "Ctrl+7",
    "panel_clip_studio": "Ctrl+8",
    "panel_network": "Ctrl+9",
}


def default_config_dir() -> Path:
    """Return platform-appropriate per-user configuration directory."""
    return Path(platformdirs.user_config_dir(APP_DIR_NAME, appauthor=False))


def default_data_dir() -> Path:
    """Return platform-appropriate per-user data directory."""
    return Path(platformdirs.user_data_dir(APP_DIR_NAME, appauthor=False))


def default_settings_path() -> Path:
    """Return default JSON settings file path under user config dir."""
    return default_config_dir() / "settings.json"


def ai_effect_registry_path(*, environ: Mapping[str, str] | None = None) -> Path:
    """Resolve user-level AI bundle registry path (`%LOCALAPPDATA%/WubaijiUltra/ai-effect-lab.json`)."""
    env = os.environ if environ is None else environ
    if os.name == "nt":
        local_app_data = env.get("LOCALAPPDATA", "").strip()
        base = Path(local_app_data) if local_app_data else (Path.home() / "AppData" / "Local")
        return base / APP_DIR_NAME / AI_EFFECT_REGISTRY_FILENAME
    xdg = env.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / APP_DIR_NAME / AI_EFFECT_REGISTRY_FILENAME


class AiEffectPathResolution(BaseModel):
    """Structured resolution result for externalized local AI bundle discovery."""

    resolved_home: str = ""
    source: str = "none"  # env | registry | legacy | none
    registry_file: str = ""
    candidates: tuple[str, ...] = ()


def _read_registered_ai_paths(registry_file: Path) -> list[str]:
    try:
        raw = registry_file.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError, UnicodeError):
        return []
    if not isinstance(data, dict) or data.get("kind") != AI_EFFECT_REGISTRY_KIND:
        return []
    bundles = data.get("bundles")
    if not isinstance(bundles, list):
        return []
    out: list[str] = []
    for item in bundles:
        if isinstance(item, dict):
            path_val = item.get("path")
            if isinstance(path_val, str) and path_val.strip():
                out.append(path_val.strip())
    return out


def _default_legacy_ai_roots(workspace_root: Path | None = None) -> list[Path]:
    roots: list[Path] = []
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent)
    meipass = getattr(sys, "_MEIPASS", "")
    if isinstance(meipass, str) and meipass:
        roots.append(Path(meipass))
    if workspace_root is not None:
        roots.append(workspace_root)
    else:
        roots.append(Path(__file__).resolve().parents[4])
    return roots


def resolve_ai_effect_paths(
    *,
    environ: Mapping[str, str] | None = None,
    registry_file: Path | None = None,
    legacy_roots: Sequence[Path] | None = None,
    workspace_root: Path | None = None,
    require_existing: bool = True,
) -> AiEffectPathResolution:
    """Resolve local AI model bundle location without any bundled weights.

    Precedence:
      1. `WUBAIJI_AI_EFFECT_HOME` environment variable
      2. User registry JSON (`%LOCALAPPDATA%/WubaijiUltra/ai-effect-lab.json`)
      3. Legacy sibling `ai_effect_lab/` directory fallback
    """
    env = os.environ if environ is None else environ
    reg_path = registry_file if registry_file is not None else ai_effect_registry_path(environ=env)

    ordered_candidates: list[tuple[str, Path]] = []
    seen: set[str] = set()

    def _add(source: str, candidate: Path) -> None:
        try:
            resolved = candidate.expanduser().resolve(strict=False)
        except (OSError, ValueError):
            return
        if require_existing and not resolved.is_dir():
            return
        norm = os.path.normcase(str(resolved))
        if norm not in seen:
            seen.add(norm)
            ordered_candidates.append((source, resolved))

    env_val = env.get(AI_EFFECT_HOME_ENV, "").strip()
    if env_val:
        _add("env", Path(env_val))

    for reg_entry in _read_registered_ai_paths(reg_path):
        _add("registry", Path(reg_entry))

    roots = list(legacy_roots) if legacy_roots is not None else _default_legacy_ai_roots(workspace_root)
    for root in roots:
        _add("legacy", Path(root) / LEGACY_AI_LAB_DIR)

    if ordered_candidates:
        first_src, first_path = ordered_candidates[0]
        return AiEffectPathResolution(
            resolved_home=str(first_path),
            source=first_src,
            registry_file=str(reg_path),
            candidates=tuple(str(p) for _, p in ordered_candidates),
        )
    return AiEffectPathResolution(
        resolved_home="",
        source="none",
        registry_file=str(reg_path),
        candidates=(),
    )


class BackupPolicySettings(BaseModel):
    """Project save backup & autosave policy settings."""

    enabled: bool = True
    max_backups: int = Field(default=10, ge=1, le=200)
    max_total_bytes: int = Field(default=1024**3, ge=1024 * 1024)
    autosave_enabled: bool = False
    autosave_interval_min: int = Field(default=5, ge=1, le=240)


class AppSettings(BaseSettings):
    """Single source of truth for Wubaiji ULTRA user/workbench preferences."""

    model_config = SettingsConfigDict(
        env_prefix="WUBAIJI_",
        env_nested_delimiter="__",
        extra="ignore",
        use_enum_values=False,
    )

    ui_mode: UiMode = UiMode.CLASSIC
    classic_work_area: str = "construction"
    active_work_area: str = "construction"
    theme: str = "rhine_dark"
    ui_notifications_enabled: bool = True
    ui_mode_transition_sound: bool = False
    interface_scale_percent: float = 0.0

    audio_device: str = ""
    audio_sample_rate: int = Field(default=48000, ge=8000, le=384000)
    audio_buffer_frames: int = Field(default=512, ge=32, le=16384)

    dmx_protocol: DmxProtocol = DmxProtocol.ARTNET
    dmx_nic: str = ""
    dmx_output_ip: str = "255.255.255.255"
    dmx_output_port: int = Field(default=6454, ge=1, le=65535)
    dmx_fps: float = Field(default=40.0, ge=1.0, le=240.0)

    visual_3d_mode: Visual3DMode = Visual3DMode.FANTASY_AAA
    soft_kuwahara: bool = False
    show_fixture_names_3d: bool = False

    ai_effect_home: str = ""
    shortcuts: dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_SHORTCUTS))
    dock_layouts: dict[str, Any] = Field(default_factory=dict)
    backup_policy: BackupPolicySettings = Field(default_factory=BackupPolicySettings)
    extra: dict[str, Any] = Field(default_factory=dict)

    @field_validator("interface_scale_percent")
    @classmethod
    def _validate_scale(cls, value: float) -> float:
        val = float(value)
        if val == 0.0:
            return 0.0
        if not 100.0 <= val <= 400.0:
            raise ValueError("interface_scale_percent must be 0.0 (auto) or in [100.0, 400.0]")
        return val

    @field_validator("visual_3d_mode", mode="before")
    @classmethod
    def _coerce_visual_mode(cls, value: Any) -> Visual3DMode:
        if isinstance(value, Visual3DMode):
            return value
        if isinstance(value, str) and value.strip().isdigit():
            return Visual3DMode(int(value.strip()))
        return Visual3DMode(int(value) if isinstance(value, (int, float)) else value)

    def resolve_ai_paths(
        self,
        *,
        environ: Mapping[str, str] | None = None,
        registry_file: Path | None = None,
        legacy_roots: Sequence[Path] | None = None,
    ) -> AiEffectPathResolution:
        """Resolve effective local AI home using settings override or discovery chain."""
        if self.ai_effect_home.strip():
            merged_env = dict(os.environ if environ is None else environ)
            merged_env.setdefault(AI_EFFECT_HOME_ENV, self.ai_effect_home.strip())
            return resolve_ai_effect_paths(
                environ=merged_env,
                registry_file=registry_file,
                legacy_roots=legacy_roots,
            )
        return resolve_ai_effect_paths(
            environ=environ,
            registry_file=registry_file,
            legacy_roots=legacy_roots,
        )


_MISSING: Final[object] = object()


def _salvage_backup_policy(raw_policy: Mapping[str, Any]) -> dict[str, Any]:
    """Salvage valid subfields of `BackupPolicySettings` while replacing invalid ones with defaults."""
    salvaged = BackupPolicySettings().model_dump(mode="python")
    for sub_key in BackupPolicySettings.model_fields:
        if sub_key not in raw_policy:
            continue
        try:
            BackupPolicySettings.model_validate({sub_key: raw_policy[sub_key]})
        except (ValidationError, ValueError, TypeError):
            continue
        salvaged[sub_key] = raw_policy[sub_key]
    return salvaged


def _salvage_app_settings(data: Mapping[str, Any]) -> AppSettings:
    """Validate `data` field-by-field so corrupt fields fall back to defaults without losing valid preferences."""
    salvaged = AppSettings().model_dump(mode="python")
    for field_name in AppSettings.model_fields:
        if field_name not in data:
            continue
        raw_val = data[field_name]
        try:
            AppSettings.model_validate({field_name: raw_val})
        except (ValidationError, ValueError, TypeError):
            if field_name == "backup_policy" and isinstance(raw_val, Mapping):
                salvaged[field_name] = _salvage_backup_policy(raw_val)
            continue
        salvaged[field_name] = raw_val
    try:
        return AppSettings.model_validate(salvaged)
    except (ValidationError, ValueError, TypeError):
        return AppSettings()


class AppSettingsStore:
    """Persistent `ISettingsStore` implementation backed by `AppSettings` and atomic JSON IO."""

    def __init__(
        self,
        path: Path | str | None = None,
        *,
        initial: AppSettings | None = None,
    ) -> None:
        self._path = Path(path) if path is not None else default_settings_path()
        self._settings = initial if initial is not None else self._load_from_disk()
        self._dirty = False

    @property
    def path(self) -> Path:
        return self._path

    @property
    def settings(self) -> AppSettings:
        return self._settings

    def _load_from_disk(self) -> AppSettings:
        if not self._path.is_file():
            return AppSettings()
        try:
            raw = self._path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, ValueError, UnicodeError) as exc:
            logger.warning("Failed to read settings file %s (%s); using defaults.", self._path, exc)
            return AppSettings()
        if not isinstance(data, dict):
            logger.warning("Settings file %s did not contain a JSON object; using defaults.", self._path)
            return AppSettings()
        try:
            return AppSettings.model_validate(data)
        except (ValidationError, ValueError, TypeError) as exc:
            logger.warning(
                "Invalid fields in settings file %s (%s); salvaging valid fields and using defaults.",
                self._path,
                exc,
            )
            return _salvage_app_settings(data)

    def reload(self) -> AppSettings:
        self._settings = self._load_from_disk()
        self._dirty = False
        return self._settings

    def get(self, key: str, default: Any = None) -> Any:
        if key in AppSettings.model_fields:
            return getattr(self._settings, key)
        if "." in key:
            head, tail = key.split(".", 1)
            if head in AppSettings.model_fields:
                cur: Any = getattr(self._settings, head)
                for part in tail.split("."):
                    if isinstance(cur, BaseModel) and part in type(cur).model_fields:
                        cur = getattr(cur, part)
                    elif isinstance(cur, Mapping) and part in cur:
                        cur = cur[part]
                    else:
                        return default
                return cur
        return self._settings.extra.get(key, default)

    def set(self, key: str, value: Any) -> None:
        data = self._settings.model_dump(mode="python")
        if key in AppSettings.model_fields and key != "extra":
            data[key] = value
        elif "." in key:
            head, tail = key.split(".", 1)
            if head in AppSettings.model_fields and head != "extra":
                target = data[head]
                parts = tail.split(".")
                for part in parts[:-1]:
                    if not isinstance(target, dict):
                        raise KeyError(f"Cannot traverse non-mapping key segment {part!r} in {key!r}")
                    if part not in target or not isinstance(target[part], dict):
                        target[part] = {}
                    target = target[part]
                if not isinstance(target, dict):
                    raise KeyError(f"Cannot assign nested key {key!r}")
                target[parts[-1]] = value
            else:
                data["extra"][key] = value
        else:
            data["extra"][key] = value
        self._settings = AppSettings.model_validate(data)
        self._dirty = True

    def delete(self, key: str) -> None:
        data = self._settings.model_dump(mode="python")
        if key in AppSettings.model_fields and key != "extra":
            field_info = AppSettings.model_fields[key]
            if field_info.default_factory is not None:
                data[key] = field_info.default_factory()  # type: ignore[call-arg]
            else:
                data[key] = field_info.default
        elif "." in key:
            head, tail = key.split(".", 1)
            if head in AppSettings.model_fields and head != "extra":
                cur = data.get(head)
                parts = tail.split(".")
                for part in parts[:-1]:
                    if not isinstance(cur, dict) or part not in cur:
                        return
                    cur = cur[part]
                if isinstance(cur, dict):
                    cur.pop(parts[-1], None)
            else:
                data["extra"].pop(key, None)
        else:
            data["extra"].pop(key, None)
        self._settings = AppSettings.model_validate(data)
        self._dirty = True

    def all_keys(self) -> tuple[str, ...]:
        keys = set(AppSettings.model_fields.keys()) - {"extra"}
        keys.update(self._settings.extra.keys())
        return tuple(sorted(keys))

    def flush(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            self._settings.model_dump(mode="json"),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        fd, tmp_name = tempfile.mkstemp(prefix=f".{self._path.name}.", suffix=".tmp", dir=str(self._path.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self._path)
            self._dirty = False
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise

    def apply_patch(self, updates: Mapping[str, Any]) -> AppSettings:
        """Apply a mapping of updates atomically through Pydantic validation."""
        for k, v in updates.items():
            self.set(k, v)
        return self._settings


__all__ = [
    "AI_EFFECT_HOME_ENV",
    "AI_EFFECT_REGISTRY_FILENAME",
    "AI_EFFECT_REGISTRY_KIND",
    "APP_DIR_NAME",
    "DEFAULT_SHORTCUTS",
    "LEGACY_AI_LAB_DIR",
    "AiEffectPathResolution",
    "AppSettings",
    "AppSettingsStore",
    "BackupPolicySettings",
    "ai_effect_registry_path",
    "default_config_dir",
    "default_data_dir",
    "default_settings_path",
    "resolve_ai_effect_paths",
]
