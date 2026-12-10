#include "render/control_presentation_receipts.hpp"

#include <cstdio>
#include <cstdlib>
#include <string_view>

using namespace e3d::dx12;

static void require(bool condition, const char* message) {
    if (!condition) {
        std::fprintf(stderr, "FAIL: %s\n", message);
        std::exit(1);
    }
}

int main() {
    ControlPresentationReceipts<3> receipts;
    WindowPresentAttempt present;
    require(std::string_view(present.result()) == "not_attempted", "missing window Present classification");
    receipts.record("headless", std::nullopt, present);
    require(receipts.read(0, 64).records.empty(), "headless attempt produced a receipt");

    present.attempted = true;
    present.occluded = true;
    present.hresult = 0x087a0001;
    present.swapchain_generation = 3;
    present.render_id = 11;
    present.started_qpc = 100;
    present.returned_qpc = 110;
    auto input = ControlInputIdentity{87, 50, 1024, true};
    receipts.record("old-config", input, present);
    input = {88, 51, 512, false};
    present.occluded = false;
    present.hresult = -1;
    present.returned_qpc = 115;
    receipts.record("old-config", input, present);

    auto page = receipts.read(0, 1);
    require(page.oldest == 1 && page.latest == 2 && page.next_cursor == 1 && page.lost == 0,
            "first page cursor was incorrect");
    const auto& occluded = page.records.front();
    require(std::string_view(occluded.present.result()) == "occluded", "occlusion reported as submission");
    require(!occluded.present.dxgi_last_present_count && occluded.input->sequence == 87
            && occluded.input->complete_domain && *occluded.token == "old-config",
            "the occluded attempt did not retain its own input stamp");
    page = receipts.read(page.next_cursor, 1);
    require(page.records.size() == 1 && page.records[0].input->sequence == 88
            && !page.records[0].input->complete_domain
            && std::string_view(page.records[0].present.result()) == "failed"
            && !page.records[0].present.dxgi_last_present_count,
            "failed Present reported a successful submission");

    present.hresult = 1;
    require(std::string_view(present.result()) == "other_status", "other successful HRESULT counted as S_OK");
    present.hresult = 0;
    present.render_id = 12;
    present.dxgi_last_present_count = 37;
    present.proxy_swapchain = true;
    receipts.record("old-config", input, present);
    present.swapchain_generation = 4;
    present.render_id = 1; // A new swap chain may reuse ids.
    present.dxgi_last_present_count = 1;
    present.proxy_swapchain = false;
    receipts.record("new-config", std::nullopt, present);
    page = receipts.read(0, 64);
    require(page.records.size() == 3 && page.oldest == 2 && page.latest == 4
            && page.next_cursor == 4 && page.lost == 1, "ring overrun was not explicit");
    const auto& submitted = page.records[1];
    require(std::string_view(submitted.present.result()) == "submitted" && submitted.present.proxy_swapchain
            && submitted.present.dxgi_last_present_count == 37u && submitted.present.render_id == 12
            && submitted.present.swapchain_generation == 3 && submitted.present.returned_qpc == 115,
            "the submitted receipt did not retain the correct render/chain data");
    const auto& rebound = page.records.back();
    require(rebound.present.swapchain_generation == 4 && rebound.present.render_id == 1
            && *rebound.token == "new-config" && !rebound.input,
            "a recreated swap chain borrowed a stale control identity");
    require(receipts.read(3, 1).records[0].cursor == 4, "reading consumed the retained record");
    const auto end = receipts.read(page.next_cursor, 64);
    require(end.records.empty() && end.next_cursor == 4 && end.lost == 0,
            "polling a current cursor replayed a record");
    std::puts("PASS: bounded window Present receipts, immutable input, outcomes and cursors");
}
