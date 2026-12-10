"""Clean headless Loguru + stdlib logging intercept + offline-capable Sentry bootstrap.

Zero Qt imports, zero `_InProcAsyncContext` monkey-subclassing, and zero `ctypes`/`dbghelp`.
"""

from __future__ import annotations

import atexit
import contextlib
import faulthandler
import json
import logging
import os
import re
import sys
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, TextIO

import platformdirs
import sentry_sdk
from loguru import logger
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.transport import Transport

DEFAULT_LOG_MAX_BYTES: Final[int] = 200 * 1024 * 1024
DEFAULT_BOOT_TRACE_MAX_BYTES: Final[int] = 10 * 1024 * 1024
MAX_BREADCRUMBS: Final[int] = 50
_APP_DIR_NAME: Final[str] = "WubaijiUltra"
_ACTIVE_LOG_NAMES: Final[frozenset[str]] = frozenset({"wubaiji_ultra.log", "boot_trace.log"})

_WIN_HOME_RE: Final[re.Pattern[str]] = re.compile(
    r"[A-Za-z]:[/\\]{1,2}Users[/\\]{1,2}[^/\\\s\"'<>|]+",
    re.IGNORECASE,
)
_BEARER_RE: Final[re.Pattern[str]] = re.compile(r"\bBearer\s+[A-Za-z0-9._\-~+/=]+", re.IGNORECASE)
_SK_KEY_RE: Final[re.Pattern[str]] = re.compile(r"\bsk-[A-Za-z0-9_\-]{4,}", re.IGNORECASE)
_SENSITIVE_KEY_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|_|-)(?:auth|authorization|cookie|set-cookie|password|passwd|secret|"
    r"token|api[-_]?key|private[-_]?key|dsn|credential)s?(?:$|_|-)",
    re.IGNORECASE,
)

_LOCK = threading.RLock()
_BREADCRUMBS: deque[dict[str, Any]] = deque(maxlen=MAX_BREADCRUMBS)


@dataclass(frozen=True, slots=True)
class LoggingSession:
    """Active logging and crash-reporting session metadata."""

    trace_id: str
    log_dir: Path
    crash_dir: Path
    debug: bool
    max_bytes: int
    sink_ids: tuple[int, ...]
    boot_sink_id: int | None
    sentry_online: bool
    release: str


@dataclass
class _RuntimeState:
    session: LoggingSession | None = None
    atexit_registered: bool = False
    fault_handle: TextIO | None = None
    orig_excepthook: Any = None
    orig_thread_excepthook: Any = None


_STATE_LOCK = threading.RLock()
_STATE = _RuntimeState()


def resolve_log_dir() -> Path:
    """Resolve log directory from `WUBAIJI_LOG_DIR` / `QASCADE_LOG_DIR` or `platformdirs`."""
    for env_key in ("WUBAIJI_LOG_DIR", "QASCADE_LOG_DIR"):
        override = os.environ.get(env_key, "").strip()
        if override:
            return Path(override)
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            return Path(local_app_data) / _APP_DIR_NAME / "logs"
    return Path(platformdirs.user_log_dir(_APP_DIR_NAME, appauthor=False))


def resolve_crash_dir() -> Path:
    """Resolve crash output directory from `WUBAIJI_CRASH_DIR` / `QASCADE_CRASH_DIR` or user data dir."""
    for env_key in ("WUBAIJI_CRASH_DIR", "QASCADE_CRASH_DIR"):
        override = os.environ.get(env_key, "").strip()
        if override:
            return Path(override)
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            return Path(local_app_data) / _APP_DIR_NAME / "crashes"
    return Path(platformdirs.user_data_dir(_APP_DIR_NAME, appauthor=False)) / "crashes"


def get_trace_id() -> str:
    """Return active session `trace_id` or fallback zero placeholder."""
    with _STATE_LOCK:
        if _STATE.session is not None:
            return _STATE.session.trace_id
    return "000000000000"


def get_logging_session() -> LoggingSession | None:
    """Return the active `LoggingSession`, if configured."""
    with _STATE_LOCK:
        return _STATE.session


def _scrub_string(value: str) -> str:
    cleaned = _WIN_HOME_RE.sub("<USER_HOME>", value)
    return _SK_KEY_RE.sub("[REDACTED_KEY]", _BEARER_RE.sub("Bearer [REDACTED]", cleaned))


def scrub_event_data(obj: Any) -> Any:
    """Recursively redact user home paths, Bearer tokens, API keys, and sensitive dict keys."""
    if isinstance(obj, str):
        return _scrub_string(obj)
    if isinstance(obj, dict):
        return {
            k: (
                "[REDACTED]"
                if isinstance(k, str) and (_SENSITIVE_KEY_RE.search(k) or k == "vars")
                else scrub_event_data(v)
            )
            for k, v in obj.items()
        }
    if isinstance(obj, (list, tuple)):
        return [scrub_event_data(item) for item in obj]
    return obj


def _prepare_bundle_event(event: Any, _hint: Any = None) -> Any:
    if not isinstance(event, dict):
        return event
    tags = event.setdefault("tags", {})
    if isinstance(tags, dict):
        tags.setdefault("trace_id", get_trace_id())
    scrubbed = scrub_event_data(event)
    if not isinstance(scrubbed, dict):
        return event
    crumbs = scrubbed.get("breadcrumbs")
    if isinstance(crumbs, dict) and isinstance(crumbs.get("values"), list):
        crumbs["values"] = crumbs["values"][-MAX_BREADCRUMBS:]
    elif isinstance(crumbs, list):
        scrubbed["breadcrumbs"] = crumbs[-MAX_BREADCRUMBS:]
    return scrubbed


def _write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f"{path.suffix}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


class OfflineBundleTransport(Transport):
    """Sentry Transport writing PII-scrubbed JSON bundles locally with zero network sockets."""

    def __init__(self, crash_dir: Path, options: dict[str, Any] | None = None) -> None:
        super().__init__(options or {"dsn": None})
        self.crash_dir = Path(crash_dir)
        self.crash_dir.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.Lock()
        self.written_bundles: list[Path] = []

    def capture_envelope(self, envelope: Any) -> None:
        event = envelope.get_event()
        if not isinstance(event, dict):
            return
        scrubbed = _prepare_bundle_event(event)
        event_id = str(scrubbed.get("event_id") or uuid.uuid4().hex)
        target = self.crash_dir / f"sentry_bundle_{int(time.time() * 1000)}_{event_id[:12]}.json"
        with self._write_lock:
            _write_json_atomic(target, scrubbed)
            self.written_bundles.append(target)


class InterceptHandler(logging.Handler):
    """Forward stdlib `logging` records cleanly into Loguru."""

    def emit(self, record: logging.LogRecord) -> None:
        if sys.is_finalizing():
            return
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        frame = sys._getframe(1) if hasattr(sys, "_getframe") else None
        depth = 1
        while frame is not None and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back
            depth += 1
        logger.opt(depth=depth, exception=record.exc_info).log(level, "{}: {}", record.name, record.getMessage())


def enforce_log_dir_quota(log_dir: Path, max_bytes: int = DEFAULT_LOG_MAX_BYTES) -> int:
    """Trim oldest inactive log files until `log_dir` total bytes <= `max_bytes`."""
    target_dir = Path(log_dir)
    if not target_dir.is_dir():
        return 0
    cap = max(0, int(max_bytes))
    entries: list[tuple[bool, float, int, Path]] = []
    for path in target_dir.iterdir():
        if not path.is_file():
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        entries.append((path.name in _ACTIVE_LOG_NAMES, stat.st_mtime, stat.st_size, path))
    entries.sort(key=lambda item: (item[0], item[1], item[3].name))
    total = sum(item[2] for item in entries)
    for _is_active, _mtime, size, path in entries:
        if total <= cap:
            break
        try:
            path.unlink()
            total -= size
        except OSError:
            continue
    return total


def _is_app_record(record: Any) -> bool:
    return not bool(record["extra"].get("boot_trace"))


def _is_boot_trace_record(record: Any) -> bool:
    return bool(record["extra"].get("boot_trace"))


def _clear_active_sinks() -> None:
    with contextlib.suppress(OSError, RuntimeError, ValueError):
        logger.complete()
    with contextlib.suppress(OSError, RuntimeError, ValueError):
        logger.remove()


def _append_bounded_trace(trace_path: Path, line: str, max_bytes: int = DEFAULT_BOOT_TRACE_MAX_BYTES) -> None:
    try:
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        if trace_path.exists() and trace_path.stat().st_size >= max_bytes:
            rotated = trace_path.with_name(f"{trace_path.name}.1")
            if rotated.exists():
                rotated.unlink()
            trace_path.replace(rotated)
        with trace_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        return


def write_boot_trace(stage: str, *, compat_dir: str | Path | None = None) -> None:
    """Write `[HH:MM:SS] <stage>` to Loguru boot trace sink and optional compat path."""
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {stage}"
    with _STATE_LOCK:
        session = _STATE.session
    if session is not None and session.boot_sink_id is not None:
        logger.bind(boot_trace=True).info(line)
        active_dir = session.log_dir
    else:
        active_dir = resolve_log_dir()
        _append_bounded_trace(active_dir / "boot_trace.log", line)

    if compat_dir is not None:
        compat_path = Path(compat_dir)
        try:
            same_dir = compat_path.resolve() == active_dir.resolve()
        except OSError:
            same_dir = False
        if not same_dir:
            _append_bounded_trace(compat_path / "boot_trace.log", line)


def write_uncaught_exception(message: str) -> None:
    """Persist traceback text directly to `crash.log`."""
    session = get_logging_session()
    directory = session.log_dir if session is not None else resolve_log_dir()
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _append_bounded_trace(directory / "crash.log", f"[{stamp}] {_scrub_string(message)}")


def record_breadcrumb(
    category: str,
    message: str,
    *,
    level: str = "info",
    data: dict[str, Any] | None = None,
) -> None:
    """Record a PII-scrubbed breadcrumb to in-memory ring buffer and Sentry."""
    clean_msg = _scrub_string(str(message))
    clean_data = scrub_event_data(data) if data else None
    entry: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "category": str(category),
        "level": str(level),
        "message": clean_msg,
    }
    if isinstance(clean_data, dict):
        entry["data"] = clean_data
    with _LOCK:
        _BREADCRUMBS.append(entry)
    sentry_sdk.add_breadcrumb(
        category=str(category),
        message=clean_msg,
        level=str(level),
        data=clean_data if isinstance(clean_data, dict) else None,
    )


def get_breadcrumbs() -> list[dict[str, Any]]:
    """Return a copy of the latest capped (<= 50) breadcrumbs."""
    with _LOCK:
        return list(_BREADCRUMBS)


def capture_exception(exc: BaseException | None = None, *, extra: dict[str, Any] | None = None) -> str | None:
    """Capture an exception into Sentry (offline JSON bundle by default or online DSN)."""
    with sentry_sdk.new_scope() as scope:
        scope.set_tag("trace_id", get_trace_id())
        if extra:
            cleaned = scrub_event_data(extra)
            if isinstance(cleaned, dict):
                for key, val in cleaned.items():
                    scope.set_extra(str(key), val)
        return sentry_sdk.capture_exception(exc)


def _persist_breadcrumbs_file(crash_dir: Path, release: str) -> Path:
    with _LOCK:
        items = list(_BREADCRUMBS)
    payload = {
        "trace_id": get_trace_id(),
        "release": release,
        "count": len(items),
        "breadcrumbs": items,
    }
    target = crash_dir / "breadcrumbs_latest.json"
    _write_json_atomic(target, payload)
    return target


def _init_sentry(crash_dir: Path, release: str, dsn_value: str, *, online: bool) -> bool:
    use_online = bool(dsn_value and online)
    logging_int = LoggingIntegration(level=None, event_level=None, breadcrumb_level=logging.WARNING)
    if use_online:
        sentry_sdk.init(
            dsn=dsn_value,
            release=release,
            max_breadcrumbs=MAX_BREADCRUMBS,
            auto_session_tracking=False,
            enable_backpressure_handling=True,
            send_client_reports=False,
            server_name="local-workstation",
            integrations=[logging_int],
            before_send=_prepare_bundle_event,
        )
    else:
        sentry_sdk.init(
            dsn=None,
            release=release,
            max_breadcrumbs=MAX_BREADCRUMBS,
            auto_session_tracking=False,
            enable_backpressure_handling=False,
            send_client_reports=False,
            server_name="local-workstation",
            integrations=[logging_int],
            before_send=_prepare_bundle_event,
            transport=OfflineBundleTransport(crash_dir),
        )
    sentry_sdk.set_tag("trace_id", get_trace_id())
    return use_online


def _install_python_excepthooks() -> None:
    if _STATE.orig_excepthook is None:
        _STATE.orig_excepthook = sys.excepthook

    def _hook(exc_type: type[BaseException], exc_val: BaseException, exc_tb: Any) -> None:
        if not issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            capture_exception(exc_val)
            flush_crash_reports()
        if _STATE.orig_excepthook is not None:
            _STATE.orig_excepthook(exc_type, exc_val, exc_tb)

    sys.excepthook = _hook

    if _STATE.orig_thread_excepthook is None:
        _STATE.orig_thread_excepthook = threading.excepthook

    def _thread_hook(args: Any) -> None:
        if args.exc_value is not None and not issubclass(args.exc_type, (KeyboardInterrupt, SystemExit)):
            capture_exception(args.exc_value)
        if _STATE.orig_thread_excepthook is not None:
            _STATE.orig_thread_excepthook(args)

    threading.excepthook = _thread_hook


def _enable_faulthandler(crash_dir: Path) -> None:
    if faulthandler.is_enabled():
        return
    try:
        handle = (crash_dir / "python_fault.log").open("a", encoding="utf-8")
        _STATE.fault_handle = handle
        faulthandler.enable(file=handle, all_threads=True)
    except (OSError, RuntimeError, ValueError):
        return


def _ensure_atexit_hook() -> None:
    if not _STATE.atexit_registered:
        atexit.register(shutdown_logging)
        _STATE.atexit_registered = True


def bootstrap_logging(
    *,
    debug: bool | None = None,
    log_dir: Path | str | None = None,
    crash_dir: Path | str | None = None,
    max_bytes: int = DEFAULT_LOG_MAX_BYTES,
    release: str = "3.0.0",
    dsn: str | None = None,
    online: bool | None = None,
    enable_stderr: bool | None = None,
    install_hooks: bool = True,
) -> LoggingSession:
    """Configure thread-safe Loguru sinks, stdlib logging intercept, and offline-capable Sentry."""
    is_debug = (
        (os.environ.get("WUBAIJI_LOG_DEBUG", os.environ.get("QASCADE_LOG_DEBUG", "0")) == "1")
        if debug is None
        else bool(debug)
    )
    target_log_dir = Path(log_dir) if log_dir is not None else resolve_log_dir()
    target_crash_dir = Path(crash_dir) if crash_dir is not None else resolve_crash_dir()
    target_log_dir.mkdir(parents=True, exist_ok=True)
    target_crash_dir.mkdir(parents=True, exist_ok=True)

    dsn_value = (
        dsn if dsn is not None else os.environ.get("WUBAIJI_SENTRY_DSN", os.environ.get("QASCADE_SENTRY_DSN", ""))
    ).strip()
    is_online = (
        (os.environ.get("WUBAIJI_SENTRY_ONLINE", os.environ.get("QASCADE_SENTRY_ONLINE", "0")) == "1")
        if online is None
        else bool(online)
    )
    use_stderr = (
        (
            sys.stderr is not None
            and os.environ.get("WUBAIJI_LOG_STDERR", os.environ.get("QASCADE_LOG_STDERR", "1")) != "0"
        )
        if enable_stderr is None
        else bool(enable_stderr and sys.stderr is not None)
    )
    trace_id = uuid.uuid4().hex[:12]

    with _STATE_LOCK:
        _clear_active_sinks()
        _BREADCRUMBS.clear()
        logger.configure(extra={"trace_id": trace_id, "boot_trace": False})

        app_level = "DEBUG" if is_debug else "INFO"
        app_sink_id = logger.add(
            target_log_dir / "wubaiji_ultra.log",
            level=app_level,
            rotation="20 MB",
            retention=7,
            backtrace=False,
            diagnose=False,
            enqueue=False,
            encoding="utf-8",
            filter=_is_app_record,
            format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level:<7} | {extra[trace_id]} | {message}",
        )
        boot_sink_id = logger.add(
            target_log_dir / "boot_trace.log",
            level="INFO",
            rotation="10 MB",
            retention=3,
            backtrace=False,
            diagnose=False,
            enqueue=False,
            encoding="utf-8",
            filter=_is_boot_trace_record,
            format="{message}",
        )
        sink_ids: list[int] = [app_sink_id, boot_sink_id]
        if use_stderr and sys.stderr is not None:
            stderr_debug = (
                os.environ.get(
                    "WUBAIJI_LOG_STDERR_DEBUG",
                    os.environ.get("QASCADE_LOG_STDERR_DEBUG", "0"),
                )
                == "1"
            )
            stderr_level = "DEBUG" if (is_debug and stderr_debug) else "INFO"
            stderr_id = logger.add(
                sys.stderr,
                level=stderr_level,
                backtrace=False,
                diagnose=False,
                enqueue=False,
                filter=_is_app_record,
                format="{time:HH:mm:ss} [{level}] {extra[trace_id]} | {message}",
            )
            sink_ids.append(stderr_id)

        logging.root.handlers[:] = [InterceptHandler()]
        logging.root.setLevel(logging.DEBUG if is_debug else logging.INFO)

        session_prelim = LoggingSession(
            trace_id=trace_id,
            log_dir=target_log_dir,
            crash_dir=target_crash_dir,
            debug=is_debug,
            max_bytes=int(max_bytes),
            sink_ids=tuple(sink_ids),
            boot_sink_id=boot_sink_id,
            sentry_online=False,
            release=release,
        )
        _STATE.session = session_prelim
        sentry_online = _init_sentry(target_crash_dir, release, dsn_value, online=is_online)
        session = LoggingSession(
            trace_id=trace_id,
            log_dir=target_log_dir,
            crash_dir=target_crash_dir,
            debug=is_debug,
            max_bytes=int(max_bytes),
            sink_ids=tuple(sink_ids),
            boot_sink_id=boot_sink_id,
            sentry_online=sentry_online,
            release=release,
        )
        _STATE.session = session
        if install_hooks:
            _enable_faulthandler(target_crash_dir)
            _install_python_excepthooks()
        _ensure_atexit_hook()

    enforce_log_dir_quota(target_log_dir, max_bytes)
    return session


def flush_crash_reports(*, timeout_s: float = 1.0) -> Path | None:
    """Flush pending Sentry reports and persist breadcrumbs JSON."""
    with _STATE_LOCK:
        session = _STATE.session
    with contextlib.suppress(OSError, RuntimeError, ValueError):
        sentry_sdk.flush(timeout=timeout_s)
    if session is None:
        return None
    try:
        return _persist_breadcrumbs_file(session.crash_dir, session.release)
    except OSError:
        return None


def shutdown_logging() -> None:
    """Flush crash reports, close Loguru sinks, and enforce disk quota."""
    flush_crash_reports(timeout_s=0.5)
    with _STATE_LOCK:
        session = _STATE.session
        _STATE.session = None
        if _STATE.fault_handle is not None:
            with contextlib.suppress(OSError):
                if faulthandler.is_enabled():
                    faulthandler.disable()
                _STATE.fault_handle.close()
            _STATE.fault_handle = None
    _clear_active_sinks()
    if session is not None:
        enforce_log_dir_quota(session.log_dir, session.max_bytes)


__all__ = [
    "DEFAULT_BOOT_TRACE_MAX_BYTES",
    "DEFAULT_LOG_MAX_BYTES",
    "MAX_BREADCRUMBS",
    "InterceptHandler",
    "LoggingSession",
    "OfflineBundleTransport",
    "bootstrap_logging",
    "capture_exception",
    "enforce_log_dir_quota",
    "flush_crash_reports",
    "get_breadcrumbs",
    "get_logging_session",
    "get_trace_id",
    "record_breadcrumb",
    "resolve_crash_dir",
    "resolve_log_dir",
    "scrub_event_data",
    "shutdown_logging",
    "write_boot_trace",
    "write_uncaught_exception",
]
