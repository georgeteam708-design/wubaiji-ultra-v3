#include "core/native_diagnostics.h"

#ifndef WIN32_LEAN_AND_MEAN
#  define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#  define NOMINMAX
#endif
#include <windows.h>
#include <dbghelp.h>

#ifdef QASCADE_ENABLE_SENTRY_NATIVE
#  include <sentry.h>
#endif

#ifdef QASCADE_ENABLE_TRACY
#  include <tracy/TracyC.h>
#endif

#include <algorithm>
#include <array>
#include <atomic>
#include <cctype>
#include <cstdio>
#include <cstring>
#include <deque>
#include <filesystem>
#include <mutex>
#include <string>
#include <unordered_map>

namespace e3d::dx12::diag {
namespace {

constexpr size_t kMaxBreadcrumbs = 50;
constexpr size_t kCrashDirCapacity = 1024;
constexpr size_t kMaxInternedTracyNames = 4096;

struct BreadcrumbSlot {
    char timestamp[32];
    char category[64];
    char level[32];
    char message[256];
};

std::mutex g_diag_mutex;
std::mutex g_minidump_mutex;
bool g_initialized = false;
bool g_sentry_active = false;
wchar_t g_crash_dir_w[kCrashDirCapacity] = {};
LPTOP_LEVEL_EXCEPTION_FILTER g_prev_uef = nullptr;
std::atomic<long> g_in_crash_handler{0};

std::array<BreadcrumbSlot, kMaxBreadcrumbs> g_breadcrumbs{};
size_t g_bc_head = 0;
size_t g_bc_count = 0;

#ifdef QASCADE_ENABLE_TRACY
std::mutex g_zone_mutex;
std::unordered_map<uint64_t, TracyCZoneCtx> g_active_zones;
uint64_t g_next_zone_handle = 1;

std::mutex g_tracy_names_mutex;
std::deque<std::string> g_tracy_name_storage;
std::unordered_map<std::string, const char*> g_tracy_name_map;

const char* intern_tracy_name(const char* raw) {
    if (!raw || raw[0] == '\0') return nullptr;
    std::lock_guard<std::mutex> lk(g_tracy_names_mutex);
    const std::string key(raw);
    const auto it = g_tracy_name_map.find(key);
    if (it != g_tracy_name_map.end()) return it->second;
    if (g_tracy_name_storage.size() >= kMaxInternedTracyNames) {
        return "e3d_tracy_overflow";
    }
    g_tracy_name_storage.push_back(key);
    const char* ptr = g_tracy_name_storage.back().c_str();
    g_tracy_name_map.emplace(g_tracy_name_storage.back(), ptr);
    return ptr;
}
#endif

std::wstring utf8_to_wide(const char* utf8) {
    if (!utf8 || utf8[0] == '\0') return {};
    const int needed = MultiByteToWideChar(CP_UTF8, 0, utf8, -1, nullptr, 0);
    if (needed <= 1) return {};
    std::wstring out(static_cast<size_t>(needed - 1), L'\0');
    if (MultiByteToWideChar(CP_UTF8, 0, utf8, -1, out.data(), needed) <= 0) {
        return {};
    }
    return out;
}

void copy_utf8_trunc(char* dst, size_t dst_cap, const char* src, const char* fallback) {
    if (!dst || dst_cap == 0) return;
    const char* chosen = (src && src[0] != '\0') ? src : fallback;
    if (!chosen) {
        dst[0] = '\0';
        return;
    }
    const size_t src_len = std::strlen(chosen);
    size_t n = std::min(src_len, dst_cap - 1);
    while (n > 0 && n < src_len && (static_cast<unsigned char>(chosen[n]) & 0xC0u) == 0x80u) {
        --n;
    }
    std::memcpy(dst, chosen, n);
    dst[n] = '\0';
}

void scrub_pii_message(char* dst, size_t dst_cap, const char* src) {
    std::string text = src ? src : "";
    auto replace_ci = [&](size_t pos, size_t len, const char* rep) {
        text.replace(pos, len, rep);
        return pos + std::strlen(rep);
    };
    auto is_path_stop = [](unsigned char c) {
        return c == '/' || c == '\\' || c <= ' ' || c == '"' || c == '\'' || c == '<' || c == '>' || c == '|';
    };
    for (size_t i = 0; i + 8 < text.size();) {
        const unsigned char d = static_cast<unsigned char>(text[i]);
        const bool is_drive = ((d >= 'A' && d <= 'Z') || (d >= 'a' && d <= 'z')) && text[i + 1] == ':';
        if (is_drive && (text[i + 2] == '\\' || text[i + 2] == '/')) {
            size_t j = i + 3;
            while (j < text.size() && (text[j] == '\\' || text[j] == '/')) ++j;
            if (j + 5 < text.size() &&
                (text[j] == 'U' || text[j] == 'u') && (text[j + 1] == 's' || text[j + 1] == 'S') &&
                (text[j + 2] == 'e' || text[j + 2] == 'E') && (text[j + 3] == 'r' || text[j + 3] == 'R') &&
                (text[j + 4] == 's' || text[j + 4] == 'S') && (text[j + 5] == '\\' || text[j + 5] == '/')) {
                size_t k = j + 6;
                while (k < text.size() && (text[k] == '\\' || text[k] == '/')) ++k;
                if (k < text.size() && !is_path_stop(static_cast<unsigned char>(text[k]))) {
                    while (k < text.size() && !is_path_stop(static_cast<unsigned char>(text[k]))) ++k;
                    i = replace_ci(i, k - i, "<USER_HOME>");
                    continue;
                }
            }
        }
        if (i + 7 < text.size() && _strnicmp(text.c_str() + i, "Bearer ", 7) == 0 &&
            (i == 0 || !std::isalnum(static_cast<unsigned char>(text[i - 1])))) {
            size_t k = i + 7;
            while (k < text.size() && text[k] == ' ') ++k;
            const size_t start = k;
            while (k < text.size() && !std::isspace(static_cast<unsigned char>(text[k])) &&
                   text[k] != '"' && text[k] != '\'') {
                ++k;
            }
            if (k > start) {
                i = replace_ci(i, k - i, "Bearer [REDACTED]");
                continue;
            }
        }
        if (i + 7 <= text.size() && _strnicmp(text.c_str() + i, "sk-", 3) == 0 &&
            (i == 0 || !std::isalnum(static_cast<unsigned char>(text[i - 1])))) {
            size_t k = i + 3;
            while (k < text.size() && (std::isalnum(static_cast<unsigned char>(text[k])) || text[k] == '_' || text[k] == '-')) {
                ++k;
            }
            if (k - (i + 3) >= 4) {
                i = replace_ci(i, k - i, "[REDACTED_KEY]");
                continue;
            }
        }
        ++i;
    }
    copy_utf8_trunc(dst, dst_cap, text.c_str(), "");
}

uint64_t current_utc_timestamp(char* iso_buf, size_t iso_cap) {
    FILETIME ft{};
    GetSystemTimeAsFileTime(&ft);
    ULARGE_INTEGER uli{};
    uli.LowPart = ft.dwLowDateTime;
    uli.HighPart = ft.dwHighDateTime;
    constexpr uint64_t kWinToUnixEpoch100Ns = 116444736000000000ULL;
    const uint64_t epoch_ms =
        (uli.QuadPart >= kWinToUnixEpoch100Ns) ? ((uli.QuadPart - kWinToUnixEpoch100Ns) / 10000ULL) : 0ULL;
    if (iso_buf && iso_cap > 0) {
        SYSTEMTIME st{};
        if (FileTimeToSystemTime(&ft, &st)) {
            std::snprintf(
                iso_buf,
                iso_cap,
                "%04u-%02u-%02uT%02u:%02u:%02u.%03uZ",
                static_cast<unsigned>(st.wYear),
                static_cast<unsigned>(st.wMonth),
                static_cast<unsigned>(st.wDay),
                static_cast<unsigned>(st.wHour),
                static_cast<unsigned>(st.wMinute),
                static_cast<unsigned>(st.wSecond),
                static_cast<unsigned>(st.wMilliseconds));
        } else {
            iso_buf[0] = '\0';
        }
    }
    return epoch_ms;
}

bool write_all(HANDLE h_file, const void* data, size_t len) {
    const auto* bytes = static_cast<const uint8_t*>(data);
    size_t offset = 0;
    while (offset < len) {
        const DWORD chunk = static_cast<DWORD>(std::min<size_t>(len - offset, 65536u));
        DWORD written = 0;
        if (!WriteFile(h_file, bytes + offset, chunk, &written, nullptr) || written == 0) {
            return false;
        }
        offset += written;
    }
    return true;
}

void write_json_escaped(HANDLE h_file, const char* s) {
    write_all(h_file, "\"", 1);
    if (s) {
        for (const unsigned char* p = reinterpret_cast<const unsigned char*>(s); *p != '\0'; ++p) {
            const unsigned char ch = *p;
            if (ch == '"') {
                write_all(h_file, "\\\"", 2);
            } else if (ch == '\\') {
                write_all(h_file, "\\\\", 2);
            } else if (ch == '\b') {
                write_all(h_file, "\\b", 2);
            } else if (ch == '\f') {
                write_all(h_file, "\\f", 2);
            } else if (ch == '\n') {
                write_all(h_file, "\\n", 2);
            } else if (ch == '\r') {
                write_all(h_file, "\\r", 2);
            } else if (ch == '\t') {
                write_all(h_file, "\\t", 2);
            } else if (ch < 0x20u) {
                char esc[8];
                const int n = std::snprintf(esc, sizeof(esc), "\\u%04x", static_cast<unsigned>(ch));
                if (n > 0) write_all(h_file, esc, static_cast<size_t>(n));
            } else {
                write_all(h_file, p, 1);
            }
        }
    }
    write_all(h_file, "\"", 1);
}

bool write_minidump_file(const wchar_t* path_w, EXCEPTION_POINTERS* ex_info) {
    HANDLE h_file = CreateFileW(
        path_w,
        GENERIC_WRITE,
        0,
        nullptr,
        CREATE_ALWAYS,
        FILE_ATTRIBUTE_NORMAL,
        nullptr);
    if (h_file == INVALID_HANDLE_VALUE) {
        return false;
    }

    MINIDUMP_EXCEPTION_INFORMATION mei{};
    MINIDUMP_EXCEPTION_INFORMATION* p_mei = nullptr;
    if (ex_info != nullptr) {
        mei.ThreadId = GetCurrentThreadId();
        mei.ExceptionPointers = ex_info;
        mei.ClientPointers = FALSE;
        p_mei = &mei;
    }

    const auto dump_type = static_cast<MINIDUMP_TYPE>(
        MiniDumpWithIndirectlyReferencedMemory | MiniDumpScanMemory);
    const BOOL ok = MiniDumpWriteDump(
        GetCurrentProcess(),
        GetCurrentProcessId(),
        h_file,
        dump_type,
        p_mei,
        nullptr,
        nullptr);
    CloseHandle(h_file);
    if (!ok) {
        DeleteFileW(path_w);
    }
    return ok != FALSE;
}

void write_breadcrumbs_json_file(
    const wchar_t* path_w,
    DWORD pid,
    uint64_t epoch_ms,
    DWORD exception_code) {
    HANDLE h_file = CreateFileW(
        path_w,
        GENERIC_WRITE,
        0,
        nullptr,
        CREATE_ALWAYS,
        FILE_ATTRIBUTE_NORMAL,
        nullptr);
    if (h_file == INVALID_HANDLE_VALUE) {
        return;
    }

    const bool locked = g_diag_mutex.try_lock();

    char header[256];
    const int hlen = std::snprintf(
        header,
        sizeof(header),
        "{\n  \"pid\": %lu,\n  \"timestamp_ms\": %llu,\n  \"exception_code\": \"0x%08lX\",\n  \"breadcrumbs\": [",
        static_cast<unsigned long>(pid),
        static_cast<unsigned long long>(epoch_ms),
        static_cast<unsigned long>(exception_code));
    if (hlen > 0) {
        write_all(h_file, header, static_cast<size_t>(hlen));
    }

    const size_t count = g_bc_count;
    const size_t oldest = (count < kMaxBreadcrumbs)
        ? 0
        : (g_bc_head % kMaxBreadcrumbs);
    for (size_t i = 0; i < count; ++i) {
        const BreadcrumbSlot& slot = g_breadcrumbs[(oldest + i) % kMaxBreadcrumbs];
        write_all(h_file, i == 0 ? "\n    {" : ",\n    {", i == 0 ? 6 : 7);
        write_all(h_file, "\"timestamp\": ", 13);
        write_json_escaped(h_file, slot.timestamp);
        write_all(h_file, ", \"category\": ", 14);
        write_json_escaped(h_file, slot.category);
        write_all(h_file, ", \"level\": ", 11);
        write_json_escaped(h_file, slot.level);
        write_all(h_file, ", \"message\": ", 13);
        write_json_escaped(h_file, slot.message);
        write_all(h_file, "}", 1);
    }

    write_all(h_file, count > 0 ? "\n  ]\n}\n" : "]\n}\n", count > 0 ? 7 : 5);

    if (locked) {
        g_diag_mutex.unlock();
    }
    CloseHandle(h_file);
}

LONG WINAPI native_unhandled_exception_filter(EXCEPTION_POINTERS* ex_info) {
    if (ex_info && ex_info->ExceptionRecord) {
        const DWORD code = ex_info->ExceptionRecord->ExceptionCode;
        if (code == EXCEPTION_BREAKPOINT || code == EXCEPTION_SINGLE_STEP) {
            return EXCEPTION_CONTINUE_SEARCH;
        }
    }

    if (g_in_crash_handler.exchange(1, std::memory_order_acq_rel) != 0) {
        return EXCEPTION_CONTINUE_SEARCH;
    }

    if (g_crash_dir_w[0] != L'\0') {
        const DWORD pid = GetCurrentProcessId();
        const uint64_t epoch_ms = current_utc_timestamp(nullptr, 0);
        const DWORD ex_code = (ex_info && ex_info->ExceptionRecord)
            ? ex_info->ExceptionRecord->ExceptionCode
            : 0u;

        const size_t dir_len = std::wcslen(g_crash_dir_w);
        const wchar_t* sep = (dir_len > 0 && (g_crash_dir_w[dir_len - 1] == L'\\' || g_crash_dir_w[dir_len - 1] == L'/'))
            ? L""
            : L"\\";

        wchar_t dmp_path[kCrashDirCapacity]{};
        wchar_t bc_path[kCrashDirCapacity]{};
        std::swprintf(
            dmp_path,
            kCrashDirCapacity,
            L"%ls%lsnative_crash_%lu_%llu.dmp",
            g_crash_dir_w,
            sep,
            static_cast<unsigned long>(pid),
            static_cast<unsigned long long>(epoch_ms));
        std::swprintf(
            bc_path,
            kCrashDirCapacity,
            L"%ls%lsnative_crash_%lu_%llu.breadcrumbs.json",
            g_crash_dir_w,
            sep,
            static_cast<unsigned long>(pid),
            static_cast<unsigned long long>(epoch_ms));

        const bool md_locked = g_minidump_mutex.try_lock();
        write_minidump_file(dmp_path, ex_info);
        if (md_locked) {
            g_minidump_mutex.unlock();
        }
        write_breadcrumbs_json_file(bc_path, pid, epoch_ms, ex_code);
    }

    if (g_prev_uef != nullptr && g_prev_uef != &native_unhandled_exception_filter) {
        g_prev_uef(ex_info);
    }
    return EXCEPTION_CONTINUE_SEARCH;
}

void shutdown_locked() {
    if (!g_initialized) return;

    LPTOP_LEVEL_EXCEPTION_FILTER cur = SetUnhandledExceptionFilter(g_prev_uef);
    if (cur != &native_unhandled_exception_filter) {
        SetUnhandledExceptionFilter(cur);
    }
    g_prev_uef = nullptr;

#ifdef QASCADE_ENABLE_SENTRY_NATIVE
    if (g_sentry_active) {
        sentry_close();
        g_sentry_active = false;
    }
#endif

    g_initialized = false;
    g_crash_dir_w[0] = L'\0';
    g_bc_head = 0;
    g_bc_count = 0;
}

} // namespace

int32_t init_crash_handler(const char* crash_dir_utf8, const char* release_utf8, const char* dsn_utf8) {
    if (!crash_dir_utf8 || crash_dir_utf8[0] == '\0') return 0;

    const std::wstring dir_w = utf8_to_wide(crash_dir_utf8);
    if (dir_w.empty() || dir_w.size() >= kCrashDirCapacity - 80) return 0;

    std::error_code ec;
    const std::filesystem::path dir_path(dir_w);
    std::filesystem::create_directories(dir_path, ec);
    if (ec) return 0;

    std::lock_guard<std::mutex> lk(g_diag_mutex);
    shutdown_locked();

    std::wmemcpy(g_crash_dir_w, dir_w.c_str(), dir_w.size() + 1);
    g_in_crash_handler.store(0, std::memory_order_release);

#ifdef QASCADE_ENABLE_SENTRY_NATIVE
    const std::filesystem::path sentry_db = dir_path / L"sentry-db";
    std::filesystem::create_directories(sentry_db, ec);
    sentry_options_t* opts = sentry_options_new();
    if (opts) {
        sentry_options_set_debug(opts, 0);
        sentry_options_set_database_pathw(opts, sentry_db.c_str());
        if (release_utf8 && release_utf8[0] != '\0') {
            sentry_options_set_release(opts, release_utf8);
        }
        if (dsn_utf8 && dsn_utf8[0] != '\0') {
            sentry_options_set_dsn(opts, dsn_utf8);
        }
        sentry_options_set_max_breadcrumbs(opts, kMaxBreadcrumbs);
        sentry_options_set_auto_session_tracking(opts, 0);
        if (sentry_init(opts) == 0) {
            g_sentry_active = true;
        }
    }
#else
    (void)release_utf8;
    (void)dsn_utf8;
#endif

    g_prev_uef = SetUnhandledExceptionFilter(&native_unhandled_exception_filter);
    g_initialized = true;
    return 1;
}

void add_breadcrumb(const char* category_utf8, const char* message_utf8, const char* level_utf8) {
    BreadcrumbSlot slot{};
    current_utc_timestamp(slot.timestamp, sizeof(slot.timestamp));
    copy_utf8_trunc(slot.category, sizeof(slot.category), category_utf8, "default");
    copy_utf8_trunc(slot.level, sizeof(slot.level), level_utf8, "info");
    scrub_pii_message(slot.message, sizeof(slot.message), message_utf8);

    std::lock_guard<std::mutex> lk(g_diag_mutex);
    g_breadcrumbs[g_bc_head] = slot;
    g_bc_head = (g_bc_head + 1) % kMaxBreadcrumbs;
    if (g_bc_count < kMaxBreadcrumbs) {
        ++g_bc_count;
    }

#ifdef QASCADE_ENABLE_SENTRY_NATIVE
    if (g_sentry_active) {
        sentry_value_t crumb = sentry_value_new_breadcrumb("default", slot.message);
        sentry_value_set_by_key(crumb, "category", sentry_value_new_string(slot.category));
        sentry_value_set_by_key(crumb, "level", sentry_value_new_string(slot.level));
        sentry_add_breadcrumb(crumb);
    }
#endif
}

void shutdown() {
    std::lock_guard<std::mutex> lk(g_diag_mutex);
    shutdown_locked();
}

int32_t write_minidump(const char* dump_path_utf8) {
    if (!dump_path_utf8 || dump_path_utf8[0] == '\0') return 0;
    const std::wstring path_w = utf8_to_wide(dump_path_utf8);
    if (path_w.empty()) return 0;

    const std::filesystem::path fs_path(path_w);
    if (fs_path.has_parent_path()) {
        std::error_code ec;
        std::filesystem::create_directories(fs_path.parent_path(), ec);
        if (ec) return 0;
    }

    std::lock_guard<std::mutex> lk(g_minidump_mutex);
    return write_minidump_file(path_w.c_str(), nullptr) ? 1 : 0;
}

int32_t tracy_is_enabled() {
#ifdef QASCADE_ENABLE_TRACY
    return 1;
#else
    return 0;
#endif
}

uint64_t tracy_zone_begin(
    const char* name_utf8,
    const char* func_utf8,
    const char* file_utf8,
    uint32_t line,
    uint32_t color) {
#ifdef QASCADE_ENABLE_TRACY
    if (!TracyCIsConnected) return 0;
    const char* name_s = (name_utf8 && name_utf8[0] != '\0') ? name_utf8 : "zone";
    const char* func_s = (func_utf8 && func_utf8[0] != '\0') ? func_utf8 : "python";
    const char* file_s = file_utf8 ? file_utf8 : "";
    const uint64_t srcloc = ___tracy_alloc_srcloc_name(
        line,
        file_s,
        std::strlen(file_s),
        func_s,
        std::strlen(func_s),
        name_s,
        std::strlen(name_s),
        color);
    const TracyCZoneCtx ctx = ___tracy_emit_zone_begin_alloc(srcloc, 1);
    if (!ctx.active) return 0;

    std::lock_guard<std::mutex> lk(g_zone_mutex);
    uint64_t handle = g_next_zone_handle++;
    if (handle == 0) handle = g_next_zone_handle++;
    g_active_zones.emplace(handle, ctx);
    return handle;
#else
    (void)name_utf8;
    (void)func_utf8;
    (void)file_utf8;
    (void)line;
    (void)color;
    return 0;
#endif
}

void tracy_zone_end(uint64_t zone_ctx) {
#ifdef QASCADE_ENABLE_TRACY
    if (zone_ctx == 0) return;
    TracyCZoneCtx ctx{};
    bool found = false;
    {
        std::lock_guard<std::mutex> lk(g_zone_mutex);
        const auto it = g_active_zones.find(zone_ctx);
        if (it != g_active_zones.end()) {
            ctx = it->second;
            g_active_zones.erase(it);
            found = true;
        }
    }
    if (found) {
        ___tracy_emit_zone_end(ctx);
    }
#else
    (void)zone_ctx;
#endif
}

void tracy_frame_mark(const char* name_utf8) {
#ifdef QASCADE_ENABLE_TRACY
    if (!name_utf8 || name_utf8[0] == '\0') {
        TracyCFrameMark;
        return;
    }
    if (!TracyCIsConnected) return;
    const char* interned = intern_tracy_name(name_utf8);
    if (interned) {
        TracyCFrameMarkNamed(interned);
    }
#else
    (void)name_utf8;
#endif
}

void tracy_plot(const char* name_utf8, double value) {
#ifdef QASCADE_ENABLE_TRACY
    if (!name_utf8 || name_utf8[0] == '\0' || !TracyCIsConnected) return;
    const char* interned = intern_tracy_name(name_utf8);
    if (interned) {
        TracyCPlot(interned, value);
    }
#else
    (void)name_utf8;
    (void)value;
#endif
}

} // namespace e3d::dx12::diag
