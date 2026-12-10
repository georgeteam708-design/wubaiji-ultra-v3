#include "wubaiji_abi.h"
#include <nlohmann/json.hpp>

#ifndef WIN32_LEAN_AND_MEAN
#  define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#  define NOMINMAX
#endif
#include <windows.h>

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cwchar>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

#define REQUIRE(cond)                                                                              \
    do {                                                                                           \
        if (!(cond)) {                                                                             \
            std::fprintf(stderr, "FAIL [%s:%d]: %s\n", __FILE__, __LINE__, #cond);                 \
            std::exit(1);                                                                          \
        }                                                                                          \
    } while (0)

namespace {

std::string wide_to_utf8(const std::wstring& w) {
    if (w.empty()) return {};
    const int needed = WideCharToMultiByte(CP_UTF8, 0, w.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (needed <= 1) return {};
    std::string out(static_cast<size_t>(needed - 1), '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.c_str(), -1, out.data(), needed, nullptr, nullptr);
    return out;
}

__declspec(noinline) void trigger_access_violation(volatile int* ptr) {
    *ptr = 42;
}

int run_crash_child(const std::wstring& crash_dir_w) {
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    const std::string crash_dir_utf8 = wide_to_utf8(crash_dir_w);
    REQUIRE(wubaiji_diag_init_crash_handler(crash_dir_utf8.c_str(), "3.0.0-test", "") == 1);

    for (int i = 0; i < 60; ++i) {
        char msg[160];
        if (i == 58) {
            std::snprintf(msg, sizeof(msg), "path C:\\Users\\alice\\show.dmxt Bearer abc.def.ghi sk-123456");
        } else {
            std::snprintf(msg, sizeof(msg), "breadcrumb-%02d", i);
        }
        wubaiji_diag_add_breadcrumb("test.ring", msg, (i % 2 == 0) ? "info" : "warning");
    }

    volatile uintptr_t zero = 0;
    trigger_access_violation(reinterpret_cast<volatile int*>(zero));
    return 0;
}

void verify_minidump_header(const std::filesystem::path& p) {
    std::ifstream in(p, std::ios::binary);
    REQUIRE(in.is_open());
    char magic[4] = {};
    in.read(magic, sizeof(magic));
    REQUIRE(in.gcount() == 4);
    REQUIRE(std::memcmp(magic, "MDMP", 4) == 0);
    std::error_code ec;
    const auto sz = std::filesystem::file_size(p, ec);
    REQUIRE(!ec && sz > 4096);
}

void test_tracy_c_bridge() {
    const int32_t enabled = wubaiji_tracy_is_enabled();
    REQUIRE(enabled == E3D_EXPECT_TRACY);

    const uint64_t z = wubaiji_tracy_zone_begin("diag_test_zone", __func__, __FILE__, __LINE__, 0x2288FFu);
    if (!enabled) REQUIRE(z == 0);
    wubaiji_tracy_plot("diag_test_metric", 12.5);
    wubaiji_tracy_frame_mark("DiagTestFrame");
    wubaiji_tracy_frame_mark(nullptr);
    wubaiji_tracy_zone_end(z);
    wubaiji_tracy_zone_end(0);
}

void test_manual_minidump_and_init(const std::filesystem::path& base_dir) {
    REQUIRE(wubaiji_diag_init_crash_handler(nullptr, "3.0.0", "") == 0);
    REQUIRE(wubaiji_diag_init_crash_handler("", "3.0.0", "") == 0);
    REQUIRE(wubaiji_diag_write_minidump(nullptr) == 0);
    REQUIRE(wubaiji_diag_write_minidump("") == 0);

    const std::string base_utf8 = wide_to_utf8(base_dir.wstring());
    REQUIRE(wubaiji_diag_init_crash_handler(base_utf8.c_str(), "3.0.0-test", "") == 1);

    for (int i = 0; i < 60; ++i) {
        char msg[64];
        std::snprintf(msg, sizeof(msg), "manual-bc-%02d", i);
        wubaiji_diag_add_breadcrumb("manual", msg, "debug");
    }

    const std::filesystem::path manual_dmp = base_dir / L"manual_snapshot.dmp";
    const std::string manual_dmp_utf8 = wide_to_utf8(manual_dmp.wstring());
    REQUIRE(wubaiji_diag_write_minidump(manual_dmp_utf8.c_str()) == 1);
    verify_minidump_header(manual_dmp);

    wubaiji_diag_shutdown();
}

void test_seh_crash_child(const std::filesystem::path& crash_dir) {
    wchar_t exe_path[MAX_PATH * 2]{};
    const DWORD len = GetModuleFileNameW(nullptr, exe_path, static_cast<DWORD>(std::size(exe_path)));
    REQUIRE(len > 0 && len < std::size(exe_path));

    std::wstring cmdline = L"\"";
    cmdline += exe_path;
    cmdline += L"\" --crash-child \"";
    cmdline += crash_dir.wstring();
    cmdline += L"\"";

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    std::vector<wchar_t> cmd_mut(cmdline.begin(), cmdline.end());
    cmd_mut.push_back(L'\0');

    const BOOL ok = CreateProcessW(
        exe_path,
        cmd_mut.data(),
        nullptr,
        nullptr,
        FALSE,
        0,
        nullptr,
        nullptr,
        &si,
        &pi);
    REQUIRE(ok != FALSE);

    const DWORD wait_rc = WaitForSingleObject(pi.hProcess, 20000);
    REQUIRE(wait_rc == WAIT_OBJECT_0);
    DWORD exit_code = 0;
    REQUIRE(GetExitCodeProcess(pi.hProcess, &exit_code) != FALSE);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);

    REQUIRE(exit_code == static_cast<DWORD>(EXCEPTION_ACCESS_VIOLATION));

    std::error_code crash_dir_error;
    REQUIRE(std::filesystem::is_directory(crash_dir, crash_dir_error) && !crash_dir_error);
    std::filesystem::path found_dmp;
    std::filesystem::path found_bc;
    for (const auto& entry : std::filesystem::directory_iterator(crash_dir)) {
        const auto name = entry.path().filename().wstring();
        if (name.rfind(L"native_crash_", 0) == 0 && entry.path().extension() == L".dmp") {
            found_dmp = entry.path();
        } else if (name.rfind(L"native_crash_", 0) == 0 && name.size() > 17 &&
                   name.substr(name.size() - 17) == L".breadcrumbs.json") {
            found_bc = entry.path();
        }
    }

    REQUIRE(!found_dmp.empty());
    REQUIRE(!found_bc.empty());
    verify_minidump_header(found_dmp);

    std::ifstream bc_in(found_bc);
    REQUIRE(bc_in.is_open());
    const nlohmann::json doc = nlohmann::json::parse(bc_in);
    REQUIRE(doc.contains("breadcrumbs") && doc["breadcrumbs"].is_array());
    REQUIRE(doc["breadcrumbs"].size() == 50);
    REQUIRE(doc["breadcrumbs"][0]["message"] == "breadcrumb-10");
    REQUIRE(doc["breadcrumbs"][48]["message"] == "path <USER_HOME>\\show.dmxt Bearer [REDACTED] [REDACTED_KEY]");
    REQUIRE(doc["breadcrumbs"][49]["message"] == "breadcrumb-59");
    REQUIRE(doc["exception_code"] == "0xC0000005");
}

} // namespace

int wmain(int argc, wchar_t** argv) {
    std::setvbuf(stdout, nullptr, _IONBF, 0);
    std::setvbuf(stderr, nullptr, _IONBF, 0);

    if (argc >= 3 && std::wcscmp(argv[1], L"--crash-child") == 0) {
        return run_crash_child(argv[2]);
    }
    if (argc == 2 && std::wcscmp(argv[1], L"--tracy-bridge-only") == 0) {
        test_tracy_c_bridge();
        std::printf("dx12_tracy_bridge PASS (tracy_enabled=%d)\n", wubaiji_tracy_is_enabled());
        return 0;
    }

    const std::filesystem::path tmp_root =
        std::filesystem::temp_directory_path() /
        (L"wubaiji_diag_test_" + std::to_wstring(GetCurrentProcessId()));
    std::error_code ec;
    std::filesystem::remove_all(tmp_root, ec);
    std::filesystem::create_directories(tmp_root, ec);
    REQUIRE(!ec);

    test_tracy_c_bridge();
    test_manual_minidump_and_init(tmp_root / L"manual");
    test_seh_crash_child(tmp_root / L"seh_crash");

    std::filesystem::remove_all(tmp_root, ec);
    std::printf("test_dx12_diagnostics PASS (tracy_enabled=%d)\n", wubaiji_tracy_is_enabled());
    return 0;
}
