#pragma once

#include <cstdint>

namespace e3d::dx12::diag {

/**
 * Initialize Sentry Native (when enabled) and install a Win32 unhandled exception filter
 * that writes a minidump (.dmp) and up to 50 recent breadcrumbs (.breadcrumbs.json).
 * Returns 1 on success, 0 on failure.
 */
int32_t init_crash_handler(const char* crash_dir_utf8, const char* release_utf8, const char* dsn_utf8);

/**
 * Append an entry to the 50-entry circular breadcrumb ring and forward to Sentry Native.
 */
void add_breadcrumb(const char* category_utf8, const char* message_utf8, const char* level_utf8);

/**
 * Restore the previous unhandled exception filter and close Sentry Native cleanly.
 */
void shutdown();

/**
 * Write a MiniDumpWriteDump minidump for the current process/thread to dump_path_utf8.
 * Returns 1 on success, 0 on failure.
 */
int32_t write_minidump(const char* dump_path_utf8);

/**
 * Return 1 when built with Tracy profiling enabled, 0 otherwise.
 */
int32_t tracy_is_enabled();

/**
 * Begin a Tracy zone (dynamic source location) and return an opaque non-zero handle when active,
 * or 0 when disconnected / disabled.
 */
uint64_t tracy_zone_begin(
    const char* name_utf8,
    const char* func_utf8,
    const char* file_utf8,
    uint32_t line,
    uint32_t color);

/**
 * End a Tracy zone opened by tracy_zone_begin. Handle 0 is a safe no-op.
 */
void tracy_zone_end(uint64_t zone_ctx);

/**
 * Emit a Tracy frame mark (default unnamed frame when name_utf8 is NULL or empty).
 */
void tracy_frame_mark(const char* name_utf8);

/**
 * Emit a numeric sample to a named Tracy plot.
 */
void tracy_plot(const char* name_utf8, double value);

} // namespace e3d::dx12::diag
