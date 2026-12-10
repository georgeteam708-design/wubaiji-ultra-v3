"""Headless structured logging and offline-first crash reporting."""

from __future__ import annotations

from .bootstrap import (
    DEFAULT_BOOT_TRACE_MAX_BYTES,
    DEFAULT_LOG_MAX_BYTES,
    MAX_BREADCRUMBS,
    InterceptHandler,
    LoggingSession,
    OfflineBundleTransport,
    bootstrap_logging,
    capture_exception,
    enforce_log_dir_quota,
    flush_crash_reports,
    get_breadcrumbs,
    get_logging_session,
    get_trace_id,
    record_breadcrumb,
    resolve_crash_dir,
    resolve_log_dir,
    scrub_event_data,
    shutdown_logging,
    write_boot_trace,
    write_uncaught_exception,
)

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
