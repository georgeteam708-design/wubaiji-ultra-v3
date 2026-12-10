"""Unified out-of-process llama-server lifecycle, externalized bundle discovery, and SHA-256 verification.

Replaces the 3 legacy duplicated llama-server lifecycles (`local_ai_runtime.py`,
`effect_ai_backend.py`, and deprecated `lab/module_service.py`) with a single
100% headless L3 infrastructure manager:
- Externalized zero-bundled-weights resolution order:
  1. `WUBAIJI_AI_EFFECT_HOME` environment variable
  2. User registry `%LOCALAPPDATA%/WubaijiUltra/ai-effect-lab.json` (XDG on POSIX)
  3. Legacy `ai_effect_lab/` directory beside executable / workspace root
- Cryptographic SHA-256 verification of `manifest.json`, `provenance.json`,
  closed runtime DLL set, and license texts (zero bundled weights).
- Locked Qwen4 35B-A3B `UD-IQ4_XS` Vulkan + `q8_0` KV cache + FlashAttn launch defaults.
- Health probing via `httpx` (zero `http.client` / `urllib`) and graceful process supervision.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

import httpx
import msgspec

from wubaiji.domain.ai import LocalModelManifest
from wubaiji.ports.services import IClock

_LOG = logging.getLogger(__name__)

# ── Externalized Discovery & Manifest Constants ──────────────────────────────
ENV_AI_EFFECT_HOME: Final[str] = "WUBAIJI_AI_EFFECT_HOME"
LAB_DIR_NAME: Final[str] = "ai_effect_lab"
MANIFEST_KIND: Final[str] = "qascade.ai_effect_lab"
REGISTRY_KIND: Final[str] = "qascade.ai_effect_registry"

EFFECT_PROTOCOL_V2: Final[str] = "qascade.effect_program/v2"
EFFECT_PROTOCOL_V3: Final[str] = "qascade.effect_program/v3"
SUPPORTED_EFFECT_PROTOCOLS: Final[tuple[str, ...]] = (EFFECT_PROTOCOL_V2, EFFECT_PROTOCOL_V3)

V2_DEPLOYMENT_MODE: Final[str] = "base_plus_lora"
V2_REQUIRED_FIELDS: Final[tuple[str, ...]] = (
    "effect_protocol",
    "deployment_mode",
    "model",
    "server_exe",
    "lora",
    "provenance",
    "runtime_files",
    "license_files",
    "sha256",
)

# ── Locked Qwen4 35B-A3B UD-IQ4_XS Vulkan Workstation Pin ───────────────────
QWEN4_WORKSTATION_ID: Final[str] = "qwen4-ud-iq4xs-513d029c8c"
QWEN4_WORKSTATION_LABEL: Final[str] = "Qwen4 35B-A3B UD-IQ4_XS · Vulkan"
QWEN4_DEFAULT_QUANTIZATION: Final[str] = "UD-IQ4_XS"
QWEN4_DEFAULT_DEVICE: Final[str] = "Vulkan0"
QWEN4_DEFAULT_GPU_LAYERS: Final[str] = "all"
QWEN4_DEFAULT_KV_CACHE_TYPE: Final[str] = "q8_0"
QWEN4_DEFAULT_FLASH_ATTN: Final[str] = "on"
QWEN4_DEFAULT_PORT: Final[int] = 18780
QWEN4_DEFAULT_CONTEXT_TOKENS: Final[int] = 8192
QWEN4_ALLOWED_CONTEXT_TOKENS: Final[tuple[int, ...]] = (8192, 16384)
QWEN4_TOTAL_PARAMETERS: Final[int] = 35_000_000_000

QWEN4_WEIGHT_SHA256: Final[str] = "513d029c8c267ee07c9d6742dd9958629bb73d4046604524ce3a6734b813120c"
QWEN4_SERVER_SHA256: Final[str] = "fd2a127789a53b5e45139e0f590cff856a985c2b6abd19c2d6c5df35178309b3"
QWEN4_COMPANION_SHA256: Final[dict[str, str]] = {
    "Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf": ("419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4"),
}
QWEN4_RUNTIME_LIBRARIES_SHA256: Final[dict[str, str]] = {
    "ggml-base.dll": "7a4cfcd7ffc97d00427612453eddc3c5d57387ab93a0e7121e00126af6d25d61",
    "ggml-vulkan.dll": "bdba9ec0b9bf8ae72422a41acf4205b3da669c3e1eff1126417e53832242f3d2",
    "ggml.dll": "97a8748c4adca7bffbd1e827e6b2a9b9769aefa1526ce9480f9b365015aeefd8",
    "llama.dll": "add8ad90da1f6d35b1612139ad2b1e6862edd5bbea462e248a76323f8d467622",
    "llama-common.dll": "1f460f07dd1f597e5deaeca2d72b6ec2c9ebd47ff67e8950e625ab7ce14f61ff",
    "llama-server-impl.dll": "d2b6c11b4dd296cf9568c96a88cafedcadbb1cd59b3f9e297d4a17eb0733064b",
}

DEFAULT_PORT: Final[int] = 8910
_SHA_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-fA-F]{64}$")
_STRIP_ENV_KEYS: Final[frozenset[str]] = frozenset(
    {"PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "QT_QPA_PLATFORM", "QT_API"}
)
_STRIP_ENV_PREFIXES: Final[tuple[str, ...]] = ("LLAMA_ARG_", "GGML_")
_MAX_LOG_BYTES: Final[int] = 10 * 1024 * 1024


class LlamaServerError(RuntimeError):
    """Typed error raised on bundle verification, launch, or health failures."""


class BundleDiagnostic(msgspec.Struct, frozen=True):
    """Per-candidate discovery/verification diagnostic record."""

    path: str
    ok: bool
    reason: str = ""
    protocol: str = ""


class ResolvedBundle(msgspec.Struct, frozen=True):
    """Cryptographically verified external AI model bundle."""

    root: str
    manifest: dict[str, Any]
    model_manifest: LocalModelManifest
    provenance: dict[str, Any] | None = None
    lora_path: str = ""
    extra_args: tuple[str, ...] = ()
    effect_protocol: str = ""


class RuntimeHealth(msgspec.Struct, frozen=True):
    """Point-in-time health probe snapshot of a managed llama-server."""

    state: str  # "stopped" | "loading" | "ready" | "error"
    ready: bool
    model: str
    context_tokens: int | None
    uptime_s: float | None
    detail: str
    pid: int | None
    owned: bool


# =============================================================================
# Pure Path, SHA-256, Manifest & Provenance Verification
# =============================================================================


def sha256_file(path: str | Path) -> str:
    """Compute lowercase SHA-256 hex digest of a local file via streaming digest."""
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest().lower()


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and bool(_SHA_RE.fullmatch(value))


def _is_nonempty_str(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and "\x00" not in value


def _is_positive_int(value: object) -> bool:
    return type(value) is int and value >= 1


def _is_optional_int(value: object, maximum: int) -> bool:
    return value is None or (type(value) is int and 1 <= value <= maximum)


def _is_unc_or_control(raw: str) -> bool:
    return "\x00" in raw or "\r" in raw or "\n" in raw or raw.startswith(("\\\\", "//"))


def registry_file_path(
    *,
    local_app_data: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Return user-level external bundle registry path (`%LOCALAPPDATA%/WubaijiUltra/ai-effect-lab.json`)."""
    environ = env if env is not None else os.environ
    if local_app_data is not None:
        return local_app_data / "WubaijiUltra" / "ai-effect-lab.json"
    if sys.platform == "win32":
        base_str = environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base_str) / "WubaijiUltra" / "ai-effect-lab.json"
    base_str = environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base_str) / "WubaijiUltra" / "ai-effect-lab.json"


def _default_legacy_roots() -> tuple[Path, ...]:
    here = Path(__file__).resolve()
    roots: list[Path] = []
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent)
    meipass = getattr(sys, "_MEIPASS", None)
    if isinstance(meipass, str) and meipass:
        roots.append(Path(meipass).resolve())
    # Repository/package root heuristic (src/wubaiji/infrastructure/ai/llama_runtime.py -> repo root)
    if len(here.parents) >= 5:
        roots.append(here.parents[4])
    deduped: list[Path] = []
    seen: set[str] = set()
    for base in roots:
        key = os.path.normcase(str(base))
        if key not in seen:
            seen.add(key)
            deduped.append(base)
    return tuple(deduped)


def _read_registry_paths(reg_path: Path) -> list[Path]:
    if not reg_path.is_file():
        return []
    try:
        data = json.loads(reg_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeError):
        return []
    if not isinstance(data, dict) or data.get("kind") != REGISTRY_KIND:
        return []
    bundles = data.get("bundles")
    if not isinstance(bundles, list):
        return []
    paths: list[Path] = []
    for item in bundles:
        if not isinstance(item, dict):
            continue
        raw = item.get("path")
        if isinstance(raw, str) and raw.strip() and not _is_unc_or_control(raw.strip()):
            paths.append(Path(raw.strip()))
    return paths


def candidate_bundle_dirs(
    *,
    env: Mapping[str, str] | None = None,
    local_app_data: Path | None = None,
    legacy_roots: Sequence[Path] | None = None,
) -> tuple[Path, ...]:
    """Resolve candidate externalized bundle directories in strict priority order.

    Order:
      1. `WUBAIJI_AI_EFFECT_HOME`
      2. `%LOCALAPPDATA%/WubaijiUltra/ai-effect-lab.json`
      3. Legacy `ai_effect_lab/` beside exe / workspace roots
    """
    environ = env if env is not None else os.environ
    found: list[Path] = []
    seen: set[str] = set()

    def _add(path: Path) -> None:
        raw_str = str(path)
        if not raw_str or _is_unc_or_control(raw_str):
            return
        try:
            if not path.is_dir():
                return
            resolved = path.resolve()
        except (OSError, ValueError):
            return
        if _is_unc_or_control(str(resolved)):
            return
        norm = os.path.normcase(str(resolved))
        if norm not in seen:
            seen.add(norm)
            found.append(resolved)

    env_home = str(environ.get(ENV_AI_EFFECT_HOME, "") or "").strip()
    if env_home:
        _add(Path(env_home))

    for reg_dir in _read_registry_paths(registry_file_path(local_app_data=local_app_data, env=environ)):
        _add(reg_dir)

    roots = tuple(legacy_roots) if legacy_roots is not None else _default_legacy_roots()
    for base in roots:
        _add(Path(base) / LAB_DIR_NAME)

    return tuple(found)


def _contained_relative_path(bundle_root: Path, rel: str) -> tuple[Path | None, str]:
    if not _is_nonempty_str(rel) or _is_unc_or_control(rel):
        return None, "manifest path must be a non-empty relative path"
    if os.path.isabs(rel):
        return None, f"manifest path must be relative: {rel}"
    root_real = os.path.normcase(os.path.realpath(str(bundle_root)))
    candidate_real = os.path.normcase(os.path.realpath(str(bundle_root / rel)))
    try:
        if os.path.commonpath([candidate_real, root_real]) != root_real:
            return None, f"manifest path escapes bundle root: {rel}"
    except ValueError:
        return None, f"manifest path escapes bundle root: {rel}"
    return Path(os.path.realpath(str(bundle_root / rel))), ""


def _resolve_legacy_path(bundle_root: Path, rel: str) -> tuple[Path | None, str]:
    if not _is_nonempty_str(rel) or _is_unc_or_control(rel):
        return None, "invalid file path in manifest"
    p = Path(rel)
    resolved = p.resolve() if p.is_absolute() else (bundle_root / p).resolve()
    if _is_unc_or_control(str(resolved)):
        return None, "UNC paths are forbidden"
    return resolved, ""


def _validate_manifest_sha256(declared: object) -> str:
    if declared is None:
        return ""
    if not isinstance(declared, dict):
        return "manifest.sha256 must be a mapping"
    for rel, digest in declared.items():
        if not _is_nonempty_str(rel):
            return "manifest.sha256 keys must be non-empty paths"
        if not _is_sha256(digest):
            return f"manifest.sha256[{rel!r}] must be 64 hex characters"
    return ""


def _validate_protocol_manifest_fields(manifest: Mapping[str, Any], proto: object, version: object) -> str:
    if not _is_nonempty_str(proto) or proto not in SUPPORTED_EFFECT_PROTOCOLS:
        return f"unsupported effect_protocol: {proto!r}"
    if type(version) is not int or version not in (2, 3):
        return "protocol-bearing manifest requires version 2 or 3"
    for req_key in V2_REQUIRED_FIELDS:
        if manifest.get(req_key) is None:
            return f"manifest missing required field: {req_key}"
    if manifest.get("deployment_mode") != V2_DEPLOYMENT_MODE:
        return f"manifest.deployment_mode must be {V2_DEPLOYMENT_MODE!r}"
    if not _is_nonempty_str(manifest.get("provenance")):
        return "manifest.provenance must be a non-empty relative path"
    for list_key in ("runtime_files", "license_files"):
        items = manifest.get(list_key)
        if not isinstance(items, list) or not items:
            return f"manifest.{list_key} must be a non-empty list"
        if any(not _is_nonempty_str(item) for item in items):
            return f"manifest.{list_key} entries must be non-empty strings"
        if len(set(items)) != len(items):
            return f"manifest.{list_key} must not contain duplicates"
    if str(manifest["server_exe"]) not in manifest["runtime_files"]:
        return "manifest.runtime_files must include server_exe"
    return ""


def validate_manifest_fields(manifest: Mapping[str, Any]) -> tuple[bool, str]:
    """Validate structural field types of `manifest.json` before hashing any weights."""
    if manifest.get("kind") != MANIFEST_KIND:
        return False, f"unrecognized manifest kind: {manifest.get('kind')!r}"
    version = manifest.get("version")
    if version is not None and not _is_positive_int(version):
        return False, "manifest.version must be a positive integer"
    for key in ("server_exe", "model"):
        if not _is_nonempty_str(manifest.get(key)):
            return False, f"manifest.{key} must be a non-empty string"
    lora = manifest.get("lora")
    if lora is not None and not _is_nonempty_str(lora):
        return False, "manifest.lora must be a non-empty string or null"
    if not _is_optional_int(manifest.get("ctx"), 1_000_000):
        return False, "manifest.ctx must be a positive integer <= 1_000_000"
    if not _is_optional_int(manifest.get("port_hint"), 65535):
        return False, "manifest.port_hint must be an integer in 1..65535"
    extra = manifest.get("extra_args")
    if extra is not None and (not isinstance(extra, list) or any(not isinstance(a, str) or "\x00" in a for a in extra)):
        return False, "manifest.extra_args must be a list of strings"
    sha_err = _validate_manifest_sha256(manifest.get("sha256"))
    if sha_err:
        return False, sha_err
    label = manifest.get("model_label")
    if label is not None and not isinstance(label, str):
        return False, "manifest.model_label must be a string"

    proto = manifest.get("effect_protocol")
    if proto is None:
        return True, ""
    proto_err = _validate_protocol_manifest_fields(manifest, proto, version)
    if proto_err:
        return False, proto_err
    return True, ""


def _check_provenance_section(data: Mapping[str, Any], section: str, keys: tuple[str, ...]) -> str:
    block = data.get(section)
    if not isinstance(block, dict):
        return f"provenance.{section} must be an object"
    for key in keys:
        if not _is_nonempty_str(block.get(key)):
            return f"provenance.{section}.{key} must be a non-empty string"
    return ""


def validate_provenance(bundle_root: Path, manifest: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """Verify `provenance.json` schema, training receipts, and cross-hash parity with `manifest.json`."""
    prov_rel = manifest.get("provenance")
    if not isinstance(prov_rel, str):
        return None, "manifest missing provenance path"
    prov_path, err = _contained_relative_path(bundle_root, prov_rel)
    if err or prov_path is None:
        return None, err
    if not prov_path.is_file():
        return None, f"missing provenance file: {prov_rel}"
    try:
        data = json.loads(prov_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeError) as exc:
        return None, f"unreadable or malformed provenance.json: {exc}"
    if not isinstance(data, dict):
        return None, "provenance.json root must be a JSON object"
    if manifest.get("effect_protocol") and data.get("effect_protocol") != manifest.get("effect_protocol"):
        return None, "provenance.effect_protocol does not match manifest"

    for section, keys in (("base", ("repo_id", "revision")), ("runtime", ("repository", "commit", "release"))):
        sec_err = _check_provenance_section(data, section, keys)
        if sec_err:
            return None, sec_err

    training = data.get("training")
    if not isinstance(training, dict):
        return None, "provenance.training must be an object"
    for sha_key in ("data_identity_sha256", "prompt_sha256", "schema_sha256"):
        if not _is_sha256(training.get(sha_key)):
            return None, f"provenance.training.{sha_key} must be 64 hex chars"
    step = training.get("checkpoint_step")
    if not _is_positive_int(step):
        return None, "provenance.training.checkpoint_step must be a positive integer"

    artifacts = data.get("artifacts")
    if not isinstance(artifacts, dict):
        return None, "provenance.artifacts must be an object"
    declared = manifest.get("sha256")
    if not isinstance(declared, dict):
        return None, "manifest.sha256 must be an object for provenance cross-check"
    for art_key, manifest_key in (("model_sha256", "model"), ("lora_sha256", "lora")):
        rel = manifest.get(manifest_key)
        if not rel:
            continue
        got_art = artifacts.get(art_key)
        expected = declared.get(rel)
        if not _is_sha256(got_art):
            return None, f"provenance.artifacts.{art_key} must be 64 hex chars"
        if not _is_sha256(expected) or str(got_art).lower() != str(expected).lower():
            return None, f"provenance.artifacts.{art_key} mismatches manifest sha256[{rel!r}]"
    return data, ""


def _check_runtime_closure(bundle_root: Path, manifest: Mapping[str, Any]) -> str:
    server_path, err = _contained_relative_path(bundle_root, str(manifest["server_exe"]))
    if err or server_path is None:
        return err
    bin_dir = server_path.parent
    declared = {os.path.normcase(str(rel).replace("\\", "/")) for rel in manifest["runtime_files"]}
    root_real = os.path.normcase(os.path.realpath(str(bundle_root)))
    for dirpath, _dirs, files in os.walk(bin_dir):
        for fname in files:
            fpath = os.path.join(dirpath, fname)
            if not os.path.isfile(fpath):
                continue
            real = os.path.normcase(os.path.realpath(fpath))
            try:
                if os.path.commonpath([real, root_real]) != root_real:
                    return f"runtime file escapes bundle root: {fname}"
            except ValueError:
                return f"runtime file escapes bundle root: {fname}"
            rel = os.path.normcase(os.path.relpath(real, root_real).replace("\\", "/"))
            if rel not in declared:
                return f"undeclared file inside runtime bin directory: {rel}"
    return ""


def _check_licenses(bundle_root: Path, manifest: Mapping[str, Any]) -> str:
    licenses = [str(item) for item in manifest["license_files"]]
    if len(licenses) < 2:
        return "license_files must contain at least 2 distinct license files (base + runtime)"
    seen_digests: dict[str, str] = {}
    for rel in licenses:
        path, err = _contained_relative_path(bundle_root, rel)
        if err or path is None:
            return err
        if not path.is_file():
            return f"missing license file: {rel}"
        try:
            raw = path.read_bytes()
        except OSError as exc:
            return f"unreadable license file {rel}: {exc}"
        if not raw.strip():
            return f"empty license file: {rel}"
        digest = hashlib.sha256(raw).hexdigest()
        if digest in seen_digests and seen_digests[digest] != rel:
            return f"duplicate license content: {rel} and {seen_digests[digest]}"
        seen_digests[digest] = rel
    return ""


def _verify_v2_hashes(
    bundle_root: Path,
    manifest: Mapping[str, Any],
    rels: Sequence[str],
) -> tuple[dict[str, str], str]:
    declared = manifest.get("sha256")
    if not isinstance(declared, dict):
        return {}, "manifest.sha256 must be an object"
    hashed_by_real: dict[str, str] = {}
    verified_by_rel: dict[str, str] = {}
    for rel in rels:
        path, err = _contained_relative_path(bundle_root, rel)
        if err or path is None:
            return {}, err
        if not path.is_file():
            return {}, f"missing bundle file: {rel}"
        expected = declared.get(rel)
        if not _is_sha256(expected):
            return {}, f"missing valid SHA-256 receipt for {rel}"
        key = os.path.normcase(str(path))
        if key not in hashed_by_real:
            try:
                hashed_by_real[key] = sha256_file(path)
            except OSError as exc:
                return {}, f"cannot hash {rel}: {exc}"
        if hashed_by_real[key] != str(expected).lower():
            return {}, f"SHA-256 mismatch for {rel}"
        verified_by_rel[rel] = hashed_by_real[key]
    return verified_by_rel, ""


def _build_local_model_manifest(
    bundle_root: Path,
    manifest: Mapping[str, Any],
    *,
    server_path: Path,
    weight_path: Path,
    server_sha: str,
    weight_sha: str,
) -> LocalModelManifest:
    identity = str(manifest.get("identity") or manifest.get("model_id") or bundle_root.name).strip()
    label = str(manifest.get("model_label") or identity or "Local Model")
    port = int(manifest.get("port_hint") or DEFAULT_PORT)
    ctx = int(manifest.get("ctx") or QWEN4_DEFAULT_CONTEXT_TOKENS)
    quant = str(manifest.get("quantization") or QWEN4_DEFAULT_QUANTIZATION)
    device = str(manifest.get("device") or QWEN4_DEFAULT_DEVICE)
    gpu_layers = str(manifest.get("gpu_layers") or QWEN4_DEFAULT_GPU_LAYERS)
    threads = int(manifest.get("threads") or max(2, min(8, (os.cpu_count() or 4))))
    microbatch = int(manifest.get("microbatch") or 512)
    return LocalModelManifest(
        identity=identity,
        label=label,
        backend="llama.cpp",
        port=port,
        context_tokens=ctx,
        quantization=quant,
        total_parameters=int(manifest.get("total_parameters") or 0),
        server_path=str(server_path),
        server_sha256=server_sha.lower(),
        weight_path=str(weight_path),
        weight_sha256=weight_sha.lower(),
        device=device,
        gpu_layers=gpu_layers,
        threads=threads,
        microbatch=microbatch,
        disable_thinking=bool(manifest.get("disable_thinking", True)),
        workstation=bool(manifest.get("workstation", False)),
    )


def _load_and_validate_manifest(root: Path) -> tuple[dict[str, Any] | None, str]:
    if not root.is_dir():
        return None, "bundle directory does not exist"
    manifest_file = root / "manifest.json"
    if not manifest_file.is_file():
        return None, "manifest.json missing"
    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeError) as exc:
        return None, f"manifest.json unreadable or invalid JSON: {exc}"
    if not isinstance(manifest, dict):
        return None, "manifest.json root must be a JSON object"
    ok, reason = validate_manifest_fields(manifest)
    if not ok:
        return None, reason
    return manifest, ""


def _validate_protocol_bundle(
    root: Path,
    manifest: Mapping[str, Any],
    proto: str,
    extra_args: tuple[str, ...],
) -> tuple[ResolvedBundle | None, str]:
    rels = [
        str(manifest["model"]),
        str(manifest["server_exe"]),
        str(manifest["lora"]),
        str(manifest["provenance"]),
        *(str(x) for x in manifest["runtime_files"]),
        *(str(x) for x in manifest["license_files"]),
    ]
    verified, hash_err = _verify_v2_hashes(root, manifest, rels)
    if hash_err:
        return None, hash_err
    closure_err = _check_runtime_closure(root, manifest)
    if closure_err:
        return None, closure_err
    lic_err = _check_licenses(root, manifest)
    if lic_err:
        return None, lic_err
    prov_data, prov_err = validate_provenance(root, manifest)
    if prov_err or prov_data is None:
        return None, prov_err

    server_p, _ = _contained_relative_path(root, str(manifest["server_exe"]))
    weight_p, _ = _contained_relative_path(root, str(manifest["model"]))
    lora_p, _ = _contained_relative_path(root, str(manifest["lora"]))
    if server_p is None or weight_p is None or lora_p is None:
        return None, "manifest artifact path escaped bundle root"
    model_manifest = _build_local_model_manifest(
        root.resolve(),
        manifest,
        server_path=server_p,
        weight_path=weight_p,
        server_sha=verified[str(manifest["server_exe"])],
        weight_sha=verified[str(manifest["model"])],
    )
    return (
        ResolvedBundle(
            root=str(root.resolve()),
            manifest=dict(manifest),
            model_manifest=model_manifest,
            provenance=prov_data,
            lora_path=str(lora_p),
            extra_args=extra_args,
            effect_protocol=proto,
        ),
        "",
    )


def _verify_legacy_sha256(root: Path, declared: object) -> tuple[dict[str, str], str]:
    verified_hashes: dict[str, str] = {}
    if not isinstance(declared, dict):
        return verified_hashes, ""
    for rel, expected in declared.items():
        target_p, path_err = _resolve_legacy_path(root, str(rel))
        if path_err or target_p is None or not target_p.is_file():
            return {}, path_err or f"SHA-256 target missing: {rel}"
        try:
            actual = sha256_file(target_p)
        except OSError as exc:
            return {}, f"cannot hash {rel}: {exc}"
        if actual != str(expected).lower():
            return {}, f"SHA-256 mismatch for {rel}"
        verified_hashes[str(rel)] = actual
    return verified_hashes, ""


def _validate_legacy_bundle(
    root: Path,
    manifest: Mapping[str, Any],
    extra_args: tuple[str, ...],
) -> tuple[ResolvedBundle | None, str]:
    # Legacy v1 manifest verification (SHA-256 verified for every declared receipt)
    server_p, err = _resolve_legacy_path(root, str(manifest["server_exe"]))
    if err or server_p is None or not server_p.is_file():
        return None, err or f"missing server_exe: {manifest['server_exe']}"
    weight_p, err = _resolve_legacy_path(root, str(manifest["model"]))
    if err or weight_p is None or not weight_p.is_file():
        return None, err or f"missing model: {manifest['model']}"
    lora_str = ""
    if manifest.get("lora"):
        lora_p, err = _resolve_legacy_path(root, str(manifest["lora"]))
        if err or lora_p is None or not lora_p.is_file():
            return None, err or f"missing lora: {manifest['lora']}"
        lora_str = str(lora_p)

    verified_hashes, hash_err = _verify_legacy_sha256(root, manifest.get("sha256"))
    if hash_err:
        return None, hash_err

    prov_data = None
    if manifest.get("provenance"):
        prov_data, prov_err = validate_provenance(root, manifest)
        if prov_err:
            return None, prov_err

    model_manifest = _build_local_model_manifest(
        root.resolve(),
        manifest,
        server_path=server_p,
        weight_path=weight_p,
        server_sha=verified_hashes.get(str(manifest["server_exe"]), ""),
        weight_sha=verified_hashes.get(str(manifest["model"]), ""),
    )
    return (
        ResolvedBundle(
            root=str(root.resolve()),
            manifest=dict(manifest),
            model_manifest=model_manifest,
            provenance=prov_data,
            lora_path=lora_str,
            extra_args=extra_args,
            effect_protocol="",
        ),
        "",
    )


def validate_bundle(bundle_dir: Path | str) -> tuple[ResolvedBundle | None, str]:
    """Verify a candidate external bundle (`manifest.json`, SHA-256 receipts, `provenance.json`)."""
    root = Path(bundle_dir)
    manifest, err = _load_and_validate_manifest(root)
    if err or manifest is None:
        return None, err

    proto = str(manifest.get("effect_protocol") or "")
    extra_args = tuple(str(a) for a in (manifest.get("extra_args") or ()))

    if proto in SUPPORTED_EFFECT_PROTOCOLS:
        return _validate_protocol_bundle(root, manifest, proto, extra_args)
    return _validate_legacy_bundle(root, manifest, extra_args)


def discover_bundles(
    *,
    required_protocol: str | None = None,
    env: Mapping[str, str] | None = None,
    local_app_data: Path | None = None,
    legacy_roots: Sequence[Path] | None = None,
) -> tuple[ResolvedBundle | None, tuple[BundleDiagnostic, ...]]:
    """Discover and verify the highest-priority external bundle without global mutable state."""
    if required_protocol is not None and required_protocol not in SUPPORTED_EFFECT_PROTOCOLS:
        raise ValueError(f"Unsupported required_protocol: {required_protocol!r}")
    diagnostics: list[BundleDiagnostic] = []
    for candidate in candidate_bundle_dirs(env=env, local_app_data=local_app_data, legacy_roots=legacy_roots):
        if required_protocol is not None:
            mfile = candidate / "manifest.json"
            if mfile.is_file():
                try:
                    raw = json.loads(mfile.read_text(encoding="utf-8-sig"))
                except (OSError, ValueError, UnicodeError):
                    raw = None
                if isinstance(raw, dict) and raw.get("kind") == MANIFEST_KIND:
                    proto = str(raw.get("effect_protocol") or "")
                    if proto != required_protocol:
                        diagnostics.append(
                            BundleDiagnostic(
                                path=str(candidate),
                                ok=False,
                                reason=f"protocol mismatch: expected {required_protocol}, got {proto or 'none'}",
                                protocol=proto,
                            )
                        )
                        continue
        resolved, reason = validate_bundle(candidate)
        if resolved is None:
            diagnostics.append(BundleDiagnostic(path=str(candidate), ok=False, reason=reason))
            continue
        if required_protocol is not None and resolved.effect_protocol != required_protocol:
            diagnostics.append(
                BundleDiagnostic(
                    path=str(candidate),
                    ok=False,
                    reason=f"protocol mismatch: expected {required_protocol}",
                    protocol=resolved.effect_protocol,
                )
            )
            continue
        diagnostics.append(BundleDiagnostic(path=str(candidate), ok=True, reason="", protocol=resolved.effect_protocol))
        return resolved, tuple(diagnostics)
    return None, tuple(diagnostics)


def register_bundle(
    bundle_dir: Path | str,
    *,
    local_app_data: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> ResolvedBundle:
    """Validate an external bundle and atomically register its absolute path in `ai-effect-lab.json`."""
    target = Path(bundle_dir).resolve()
    resolved, reason = validate_bundle(target)
    if resolved is None:
        raise LlamaServerError(f"Cannot register invalid bundle {target}: {reason}")
    reg_path = registry_file_path(local_app_data=local_app_data, env=env)
    target_key = os.path.normcase(str(target))
    existing = [p for p in _read_registry_paths(reg_path) if os.path.normcase(str(p.resolve())) != target_key]
    ordered = [target, *existing]
    payload = {
        "kind": REGISTRY_KIND,
        "version": 1,
        "bundles": [{"path": str(p)} for p in ordered],
    }
    reg_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=".ai-effect-lab-", suffix=".tmp", dir=str(reg_path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, reg_path)
        tmp_path = None
    except OSError as exc:
        if tmp_path is not None:
            try:
                Path(tmp_path).unlink(missing_ok=True)
            except OSError as cleanup_exc:
                _LOG.debug("Ignoring temp registry cleanup error: %s", cleanup_exc)
        raise LlamaServerError(f"Failed writing bundle registry {reg_path}: {exc}") from exc
    return resolved


# =============================================================================
# Qwen4 Launch Command Recipe & Binary Verification
# =============================================================================


def default_qwen4_manifest(
    *,
    server_path: str,
    weight_path: str,
    server_sha256: str = QWEN4_SERVER_SHA256,
    weight_sha256: str = QWEN4_WEIGHT_SHA256,
    port: int = QWEN4_DEFAULT_PORT,
    context_tokens: int = QWEN4_DEFAULT_CONTEXT_TOKENS,
    threads: int = 8,
    microbatch: int = 512,
    disable_thinking: bool = True,
) -> LocalModelManifest:
    """Create the locked Qwen4 35B-A3B UD-IQ4_XS Vulkan workstation manifest."""
    if context_tokens not in QWEN4_ALLOWED_CONTEXT_TOKENS:
        raise ValueError(f"Qwen4 workstation context_tokens must be in {QWEN4_ALLOWED_CONTEXT_TOKENS}")
    return LocalModelManifest(
        identity=QWEN4_WORKSTATION_ID,
        label=QWEN4_WORKSTATION_LABEL,
        backend="llama.cpp",
        port=port,
        context_tokens=context_tokens,
        quantization=QWEN4_DEFAULT_QUANTIZATION,
        total_parameters=QWEN4_TOTAL_PARAMETERS,
        server_path=server_path,
        server_sha256=server_sha256,
        weight_path=weight_path,
        weight_sha256=weight_sha256,
        device=QWEN4_DEFAULT_DEVICE,
        gpu_layers=QWEN4_DEFAULT_GPU_LAYERS,
        threads=threads,
        microbatch=microbatch,
        reasoning_budget=0,
        reasoning_effort="none",
        disable_thinking=disable_thinking,
        workstation=True,
        mtp_enabled=False,
        reasoning_mode="fast",
    )


def verify_manifest_binaries(manifest: LocalModelManifest) -> None:
    """Verify server executable and GGUF weight SHA-256 with TOCTOU stat-stamp check."""
    checks = (
        ("server", Path(manifest.server_path), manifest.server_sha256),
        ("weight", Path(manifest.weight_path), manifest.weight_sha256),
    )
    for label, path, expected in checks:
        if not path.is_file():
            raise LlamaServerError(f"Local model {label} file not found: {path}")
        if not expected:
            continue
        before = path.stat()
        digest = sha256_file(path)
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise LlamaServerError(f"Local model {label} file changed during verification: {path}")
        if digest != expected.lower():
            raise LlamaServerError(
                f"Local model {label} SHA-256 mismatch for {path.name}: expected {expected}, got {digest}"
            )


def build_launch_command(
    manifest: LocalModelManifest,
    *,
    lora_path: str = "",
    extra_args: Sequence[str] = (),
    kv_cache_type: str = QWEN4_DEFAULT_KV_CACHE_TYPE,
    flash_attn: bool = True,
) -> list[str]:
    """Construct verified `llama-server` CLI arguments enforcing loopback + Qwen4 Vulkan defaults."""
    for label, value in (("server_path", manifest.server_path), ("weight_path", manifest.weight_path)):
        if not value or _is_unc_or_control(value):
            raise LlamaServerError(f"Invalid {label} in LocalModelManifest: {value!r}")
    if kv_cache_type not in ("f16", "q8_0", "q4_0"):
        raise LlamaServerError(f"Unsupported KV cache quantization: {kv_cache_type!r}")

    max_reasoning = manifest.reasoning_mode == "max"
    cmd: list[str] = [
        manifest.server_path,
        "--model",
        manifest.weight_path,
        "--alias",
        manifest.identity,
        "--host",
        "127.0.0.1",
        "--port",
        str(manifest.port),
        "--no-webui",
        "--no-mmproj",
        "--parallel",
        "1",
        "--ctx-size",
        str(manifest.context_tokens),
        "--ubatch-size",
        str(manifest.microbatch),
        "--batch-size",
        str(manifest.microbatch),
        "--device",
        manifest.device,
        "--n-gpu-layers",
        manifest.gpu_layers,
        "--threads",
        str(manifest.threads),
        "--threads-batch",
        str(manifest.threads),
        "--poll",
        "0",
        "--reasoning-budget",
        "-1" if max_reasoning else str(manifest.reasoning_budget),
        "--reasoning-effort",
        "xhigh" if max_reasoning else manifest.reasoning_effort,
        "--cache-type-k",
        kv_cache_type,
        "--cache-type-v",
        kv_cache_type,
    ]
    if flash_attn:
        cmd.extend(("--flash-attn", QWEN4_DEFAULT_FLASH_ATTN))
    if max_reasoning:
        cmd.extend(("--reasoning", "on"))
    if lora_path:
        if _is_unc_or_control(lora_path):
            raise LlamaServerError(f"Invalid lora_path: {lora_path!r}")
        cmd.extend(("--lora", lora_path))
    for arg in extra_args:
        if not isinstance(arg, str) or "\x00" in arg or "\r" in arg or "\n" in arg:
            raise LlamaServerError(f"Invalid extra_arg: {arg!r}")
        cmd.append(arg)
    return cmd


def _build_child_env(api_key: str, base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    source = base_env if base_env is not None else os.environ
    env = {k: v for k, v in source.items() if k not in _STRIP_ENV_KEYS and not k.startswith(_STRIP_ENV_PREFIXES)}
    env["LLAMA_API_KEY"] = api_key
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _rotate_log(log_path: Path) -> None:
    try:
        if log_path.is_file() and log_path.stat().st_size > _MAX_LOG_BYTES:
            log_path.replace(log_path.with_suffix(".log.1"))
    except OSError as exc:
        _LOG.debug("Ignoring llama-server log rotation error: %s", exc)


def _is_loopback_port_listening(port: int, timeout_s: float = 0.25) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout_s):
            return True
    except OSError:
        return False


# =============================================================================
# Unified Out-of-Process LlamaServerManager
# =============================================================================


class LlamaServerManager:
    """Single supervised out-of-process `llama-server` lifecycle manager (zero globals, zero Qt)."""

    def __init__(
        self,
        *,
        clock: IClock | None = None,
        http_transport: httpx.BaseTransport | None = None,
        process_factory: Callable[..., Any] | None = None,
        port_probe: Callable[[int], bool] | None = None,
        env: Mapping[str, str] | None = None,
        local_app_data: Path | None = None,
        legacy_roots: Sequence[Path] | None = None,
        log_dir: Path | None = None,
    ) -> None:
        self._clock = clock
        self._http_transport = http_transport
        self._process_factory = process_factory or subprocess.Popen
        self._port_probe = port_probe or _is_loopback_port_listening
        self._env = env
        self._local_app_data = local_app_data
        self._legacy_roots = legacy_roots
        self._log_dir = log_dir
        self._lock = threading.RLock()
        self._process: Any | None = None
        self._manifest: LocalModelManifest | None = None
        self._api_key: str = ""
        self._started_at_s: float = 0.0
        self._last_diagnostics: tuple[BundleDiagnostic, ...] = ()

    def _now_s(self) -> float:
        return self._clock.monotonic_s() if self._clock is not None else time.monotonic()

    @property
    def last_diagnostics(self) -> tuple[BundleDiagnostic, ...]:
        return self._last_diagnostics

    def discover(self, *, required_protocol: str | None = None) -> ResolvedBundle | None:
        """Discover and verify the highest-priority external bundle."""
        resolved, diags = discover_bundles(
            required_protocol=required_protocol,
            env=self._env,
            local_app_data=self._local_app_data,
            legacy_roots=self._legacy_roots,
        )
        self._last_diagnostics = diags
        return resolved

    def list_manifests(self) -> tuple[LocalModelManifest, ...]:
        """Return verified `LocalModelManifest` instances for all valid discovered bundles."""
        manifests: list[LocalModelManifest] = []
        diags: list[BundleDiagnostic] = []
        for candidate in candidate_bundle_dirs(
            env=self._env,
            local_app_data=self._local_app_data,
            legacy_roots=self._legacy_roots,
        ):
            resolved, reason = validate_bundle(candidate)
            if resolved is not None:
                manifests.append(resolved.model_manifest)
                diags.append(BundleDiagnostic(path=str(candidate), ok=True, protocol=resolved.effect_protocol))
            else:
                diags.append(BundleDiagnostic(path=str(candidate), ok=False, reason=reason))
        self._last_diagnostics = tuple(diags)
        return tuple(manifests)

    def active_manifest(self) -> LocalModelManifest | None:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                return self._manifest
            return None

    def api_key(self) -> str:
        with self._lock:
            return self._api_key

    def is_running(self) -> bool:
        with self._lock:
            return self._process is not None and self._process.poll() is None

    def pid(self) -> int | None:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                return int(self._process.pid)
            return None

    def start(
        self,
        manifest: LocalModelManifest,
        *,
        lora_path: str = "",
        extra_args: Sequence[str] = (),
        verify_sha: bool = True,
        kv_cache_type: str = QWEN4_DEFAULT_KV_CACHE_TYPE,
        flash_attn: bool = True,
        api_key: str | None = None,
    ) -> int:
        """Verify binaries, guard loopback port, and spawn supervised `llama-server`."""
        with self._lock:
            if self.is_running():
                if self._manifest == manifest and self._process is not None:
                    return int(self._process.pid)
                raise LlamaServerError("Another managed llama-server instance is running; stop it first")
            if verify_sha:
                verify_manifest_binaries(manifest)
            if self._port_probe(manifest.port):
                raise LlamaServerError(f"Loopback port {manifest.port} is already in use")

            cmd = build_launch_command(
                manifest,
                lora_path=lora_path,
                extra_args=extra_args,
                kv_cache_type=kv_cache_type,
                flash_attn=flash_attn,
            )
            token = api_key if api_key is not None else secrets.token_urlsafe(32)
            child_env = _build_child_env(token, self._env)
            cwd = Path(manifest.server_path).parent

            log_dir = self._log_dir or (
                registry_file_path(local_app_data=self._local_app_data, env=self._env).parent / "logs"
            )
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / f"{manifest.identity}.log"
            _rotate_log(log_path)

            creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
            with log_path.open("ab") as log_handle:
                proc = self._process_factory(
                    cmd,
                    cwd=str(cwd),
                    stdin=subprocess.DEVNULL,
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    env=child_env,
                    creationflags=creationflags,
                )
            self._process = proc
            self._manifest = manifest
            self._api_key = token
            self._started_at_s = self._now_s()
            return int(proc.pid)

    def probe_health(
        self,
        manifest: LocalModelManifest | None = None,
        *,
        timeout_s: float = 1.5,
    ) -> RuntimeHealth:
        """Probe loopback `/health` and `/props` via `httpx` without blocking on dead sockets."""
        with self._lock:
            target = manifest or self._manifest
            owned_proc = self._process if (self._process is not None and self._process.poll() is None) else None
            owned = owned_proc is not None and (manifest is None or manifest == self._manifest)
            pid = int(owned_proc.pid) if owned and owned_proc is not None else None
            uptime_s = max(0.0, self._now_s() - self._started_at_s) if owned else None
            token = self._api_key if owned else ""

        if target is None:
            return RuntimeHealth("stopped", False, "", None, None, "No local model configured", None, False)

        base = f"http://127.0.0.1:{target.port}"
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"

        try:
            with httpx.Client(
                base_url=base,
                timeout=timeout_s,
                transport=self._http_transport,
                trust_env=False,
            ) as client:
                resp = client.get("/health", headers=headers)
                if resp.status_code == 503:
                    return RuntimeHealth(
                        "loading",
                        False,
                        target.identity,
                        None,
                        uptime_s,
                        "Local model is initializing",
                        pid,
                        owned,
                    )
                if resp.status_code != 200:
                    return RuntimeHealth(
                        "error",
                        False,
                        target.identity,
                        None,
                        uptime_s,
                        f"Health check failed (HTTP {resp.status_code})",
                        pid,
                        owned,
                    )
                data = resp.json() if resp.content else {}
                if not isinstance(data, dict) or data.get("status") != "ok":
                    return RuntimeHealth(
                        "error",
                        False,
                        target.identity,
                        None,
                        uptime_s,
                        f"Unexpected /health payload: {data!r}",
                        pid,
                        owned,
                    )
                ctx_tokens = self._read_context_tokens(client, headers, target)
                return RuntimeHealth(
                    "ready",
                    True,
                    target.identity,
                    ctx_tokens,
                    uptime_s,
                    "Connected and ready",
                    pid,
                    owned,
                )
        except httpx.ConnectError:
            state = "loading" if owned else "stopped"
            detail = "Model server starting up" if owned else "Model server is not running"
            return RuntimeHealth(state, False, target.identity, None, uptime_s, detail, pid, owned)
        except (httpx.HTTPError, ValueError) as exc:
            return RuntimeHealth(
                "error",
                False,
                target.identity,
                None,
                uptime_s,
                f"Health probe error: {type(exc).__name__}: {exc}",
                pid,
                owned,
            )

    @staticmethod
    def _read_context_tokens(
        client: httpx.Client,
        headers: Mapping[str, str],
        target: LocalModelManifest,
    ) -> int:
        try:
            props_resp = client.get("/props", headers=headers)
            if props_resp.status_code == 200 and props_resp.content:
                props = props_resp.json()
                if isinstance(props, dict):
                    gen = props.get("default_generation_settings")
                    if isinstance(gen, dict) and type(gen.get("n_ctx")) is int:
                        return int(gen["n_ctx"])
        except (httpx.HTTPError, ValueError) as exc:
            _LOG.debug("Ignoring optional /props probe error: %s", exc)
        return target.context_tokens

    def wait_until_ready(
        self,
        *,
        timeout_s: float = 120.0,
        poll_interval_s: float = 0.25,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> RuntimeHealth:
        """Poll `/health` until ready, terminal error, process exit, or deadline."""
        deadline = self._now_s() + max(0.05, timeout_s)
        last_health = self.probe_health(timeout_s=min(2.0, poll_interval_s + 1.0))
        while True:
            if last_health.ready or last_health.state == "error":
                return last_health
            if not self.is_running() and last_health.state == "stopped":
                return RuntimeHealth(
                    "stopped",
                    False,
                    last_health.model,
                    None,
                    None,
                    "Managed llama-server exited before becoming ready",
                    None,
                    False,
                )
            if self._now_s() >= deadline:
                return RuntimeHealth(
                    "error",
                    False,
                    last_health.model,
                    None,
                    last_health.uptime_s,
                    "Timed out waiting for local llama-server readiness",
                    self.pid(),
                    self.is_running(),
                )
            sleep_fn(poll_interval_s)
            last_health = self.probe_health(timeout_s=min(2.0, poll_interval_s + 1.0))

    def stop(self, *, timeout_s: float = 5.0) -> bool:
        """Gracefully terminate the managed `llama-server` child process."""
        with self._lock:
            proc = self._process
            self._process = None
            self._manifest = None
            self._api_key = ""
        if proc is None or proc.poll() is not None:
            return False
        proc.terminate()
        try:
            proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3.0)
        return True

    def close(self) -> None:
        self.stop()

    def __enter__(self) -> LlamaServerManager:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


__all__ = [
    "DEFAULT_PORT",
    "EFFECT_PROTOCOL_V2",
    "EFFECT_PROTOCOL_V3",
    "ENV_AI_EFFECT_HOME",
    "LAB_DIR_NAME",
    "MANIFEST_KIND",
    "QWEN4_ALLOWED_CONTEXT_TOKENS",
    "QWEN4_COMPANION_SHA256",
    "QWEN4_DEFAULT_CONTEXT_TOKENS",
    "QWEN4_DEFAULT_DEVICE",
    "QWEN4_DEFAULT_FLASH_ATTN",
    "QWEN4_DEFAULT_GPU_LAYERS",
    "QWEN4_DEFAULT_KV_CACHE_TYPE",
    "QWEN4_DEFAULT_PORT",
    "QWEN4_DEFAULT_QUANTIZATION",
    "QWEN4_RUNTIME_LIBRARIES_SHA256",
    "QWEN4_SERVER_SHA256",
    "QWEN4_TOTAL_PARAMETERS",
    "QWEN4_WEIGHT_SHA256",
    "QWEN4_WORKSTATION_ID",
    "QWEN4_WORKSTATION_LABEL",
    "REGISTRY_KIND",
    "SUPPORTED_EFFECT_PROTOCOLS",
    "V2_DEPLOYMENT_MODE",
    "V2_REQUIRED_FIELDS",
    "BundleDiagnostic",
    "LlamaServerError",
    "LlamaServerManager",
    "ResolvedBundle",
    "RuntimeHealth",
    "build_launch_command",
    "candidate_bundle_dirs",
    "default_qwen4_manifest",
    "discover_bundles",
    "register_bundle",
    "registry_file_path",
    "sha256_file",
    "validate_bundle",
    "validate_manifest_fields",
    "validate_provenance",
    "verify_manifest_binaries",
]
