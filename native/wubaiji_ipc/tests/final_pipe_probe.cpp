#include "final_inbox.hpp"

#include <windows.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdlib>
#include <exception>
#include <iomanip>
#include <iostream>
#include <memory>
#include <semaphore>
#include <stdexcept>
#include <string>
#include <thread>

using namespace wubaiji::ipc;

namespace {

constexpr size_t universe_count = 64;
constexpr size_t warm_samples = 100;
constexpr size_t measured_samples = 800;
constexpr size_t frame_count = warm_samples + measured_samples;
std::atomic<uint64_t> allocations{0};

void require(bool condition, const char* problem) {
    if (!condition) throw std::runtime_error(problem);
}

void check(nng_err code) {
    require(code == NNG_OK, nng_strerror(code));
}

void print_latency(const char* key, std::array<double, measured_samples> samples) {
    std::sort(samples.begin(), samples.end());
    require(samples.front() >= 0, "Incomparable process clocks");
    std::cout << '\"' << key << "\":{\"p50_us\":" << samples[measured_samples / 2]
              << ",\"p95_us\":" << samples[measured_samples * 95 / 100 - 1]
              << ",\"p99_us\":" << samples[measured_samples * 99 / 100 - 1]
              << ",\"max_us\":" << samples.back() << '}';
}

void print_samples(const char* key, const std::array<double, measured_samples>& samples) {
    std::cout << ",\"" << key << "\":[" << samples.front();
    for (size_t index = 1; index < samples.size(); ++index) std::cout << ',' << samples[index];
    std::cout << ']';
}

class AllocationCounter {
public:
    AllocationCounter() {
        nng_init_params params{};
        params.malloc_fn = [](size_t size) {
            allocations.fetch_add(1, std::memory_order_relaxed);
            return std::malloc(size);
        };
        params.calloc_fn = [](size_t count, size_t size) {
            allocations.fetch_add(1, std::memory_order_relaxed);
            return std::calloc(count, size);
        };
        params.free_fn = [](void* pointer, size_t) { std::free(pointer); };
        check(nng_init(&params));
    }
    ~AllocationCounter() { nng_fini(); }
};

double qpc_seconds() {
    static const auto frequency = [] {
        LARGE_INTEGER result;
        require(QueryPerformanceFrequency(&result) != 0, "No QPC frequency");
        return static_cast<double>(result.QuadPart);
    }();
    LARGE_INTEGER count;
    require(QueryPerformanceCounter(&count) != 0, "No QPC counter");
    return static_cast<double>(count.QuadPart) / frequency;
}

uint8_t content(size_t sequence, size_t row, size_t channel) {
    return static_cast<uint8_t>(sequence * 3 + row * 9 + channel);
}

void receive_receipt(WindowsPipe& pipe, size_t index) {
    std::array<uint8_t, 1> receipt;
    check(pipe.read_exact(receipt, nng_clock() + 2000));
    require(receipt[0] == static_cast<uint8_t>(index), "Wrong consumer receipt");
}

void send(WindowsPipe& pipe) {
    FinalEncoder encoder;
    std::array<Row, universe_count> rows{};
    std::array<uint8_t, 2 * max_wire_size> two_frames;
    size_t first_size = 0;
    std::array<double, measured_samples> encoder_latency{};
    auto due = std::chrono::steady_clock::now();
    const auto origin = qpc_seconds();
    uint64_t warm_allocations = 0;
    for (size_t index = 0; index < frame_count; ++index) {
        std::this_thread::sleep_until(due);
        due += std::chrono::milliseconds(25);
        for (size_t row = 0; row < rows.size(); ++row) {
            rows[row].universe = static_cast<uint32_t>(row + 1);
            rows[row].revision = index * rows.size() + row;
            for (size_t channel = 0; channel < payload_size; ++channel) {
                rows[row].payload[channel] = content(index, row, channel);
            }
        }
        const auto captured = qpc_seconds();
        const FinalStamp stamp{5, 11, 7, index + 1, 0, wire::FrameSource::FinalOutputJournal, true,
                               wire::FrameClock(captured - origin, 120.0 + .025 * index, captured, origin),
                               wire::PhysicalInput(16, index + 1, captured - origin, origin)};
        const auto bytes = encoder.encode(stamp, rows);
        const auto encoded = qpc_seconds();
        require(!bytes.empty(), "Invalid generated frame");
        if (index >= warm_samples) encoder_latency[index - warm_samples] = 1e6 * (encoded - captured);
        if (index == 0) {
            check(pipe.write_all(bytes.first(2), nng_clock() + 2000));
            std::this_thread::sleep_for(std::chrono::milliseconds(8));
            check(pipe.write_all(bytes.subspan(2), nng_clock() + 2000));
        } else if (index == 1) {
            first_size = bytes.size();
            std::copy(bytes.begin(), bytes.end(), two_frames.begin());
            continue;
        } else if (index == 2) {
            std::copy(bytes.begin(), bytes.end(), two_frames.begin() + first_size);
            check(pipe.write_all(std::span(two_frames).first(first_size + bytes.size()), nng_clock() + 2000));
            receive_receipt(pipe, 1);
        } else {
            check(pipe.write_all(bytes, nng_clock() + 2000));
        }
        // Receipt after the consumer has verified every byte. Keeps measurements
        // independent and avoids pretending an unbounded backlog is sustainable.
        receive_receipt(pipe, index);
        if (index + 1 == warm_samples) warm_allocations = allocations.load(std::memory_order_relaxed);
    }
    std::cout << std::fixed << std::setprecision(3) << '{';
    print_latency("encode", encoder_latency);
    print_samples("encode_samples_us", encoder_latency);
    std::cout << ",\"nng_allocations_after_warmup\":" << allocations.load(std::memory_order_relaxed) - warm_allocations
              << "}\n";
}

void check_frame(const wire::FinalFrame& frame, size_t index) {
    require(frame.generation() == 5 && frame.document_revision() == 11 && frame.epoch() == 7 &&
            frame.sequence() == index + 1 && frame.physical_input()->ordinal() == index + 1 &&
            frame.playing() && frame.source() == wire::FrameSource::FinalOutputJournal &&
            frame.clock()->authored_seconds() == 120.0 + .025 * index, "Metadata differs");
    require(frame.rows()->size() == universe_count, "Wrong final domain count");
    for (size_t row = 0; row < universe_count; ++row) {
        const auto* current = frame.rows()->Get(static_cast<flatbuffers::uoffset_t>(row));
        require(current->universe() == row + 1 && current->revision() == index * universe_count + row, "Row identity differs");
        for (size_t channel = 0; channel < payload_size; ++channel) {
            require(current->payload()->Get(static_cast<flatbuffers::uoffset_t>(channel)) ==
                    content(index, row, channel), "DMX byte differs");
        }
    }
}

void receive(WindowsPipe& pipe) {
    const auto inbox = std::make_unique<FinalInbox>(pipe);
    std::array<double, measured_samples> samples{};
    std::array<double, frame_count> ready_at{};
    std::array<double, measured_samples> ready_latency{};
    std::array<double, measured_samples> wake_latency{};
    std::array<FinalReadInfo, 3> edge_reads{};
    size_t warm_single_reads = 0;
    std::counting_semaphore<frame_count + 1> incoming(0);
    uint64_t warm_allocations = 0;
    double first_sample = 0, last_sample = 0;
    std::exception_ptr consumer_error;
    std::jthread consumer([&](std::stop_token stop) {
        const std::stop_callback unblock(stop, [&] { incoming.release(); });
        try {
            for (size_t index = 0; index < frame_count; ++index) {
                incoming.acquire();
                if (stop.stop_requested()) return;
                const auto* frame = inbox->front();
                const double delivered = qpc_seconds();
                require(frame, "No validated final in inbox");
                if (index >= warm_samples) {
                    const auto captured = frame->clock()->captured_at();
                    samples[index - warm_samples] = 1e6 * (delivered - captured);
                    ready_latency[index - warm_samples] = 1e6 * (ready_at[index] - captured);
                    wake_latency[index - warm_samples] = 1e6 * (delivered - ready_at[index]);
                    if (index == warm_samples) first_sample = captured;
                    last_sample = captured;
                }
                check_frame(*frame, index);
                inbox->pop();
                const std::array receipt{static_cast<uint8_t>(index)};
                check(pipe.write_all(receipt, nng_clock() + 2000));
                if (index + 1 == warm_samples) warm_allocations = allocations.load(std::memory_order_relaxed);
            }
        } catch (...) {
            consumer_error = std::current_exception();
            pipe.close();
        }
    });
    for (size_t index = 0; index < frame_count; ++index) {
        FinalReadInfo info{};
        check(inbox->receive(nng_clock() + 2000, &info));
        ready_at[index] = qpc_seconds();
        if (index < edge_reads.size()) edge_reads[index] = info;
        if (index >= warm_samples && info.initial_reads == 1 && !info.tail && !info.from_buffer) ++warm_single_reads;
        incoming.release();
    }
    consumer.join();
    if (consumer_error) std::rethrow_exception(consumer_error);
    std::cout << std::fixed << std::setprecision(3)
              << "{\"warm_frames\":" << warm_samples << ",\"measured_frames\":" << measured_samples
              << ",\"universes\":" << universe_count << ",\"compared_bytes\":" << frame_count * universe_count * payload_size
              << ",\"split_header_reads\":" << edge_reads[0].initial_reads
              << ",\"first_joined_tail_buffered\":" << edge_reads[1].buffered_for_next
              << ",\"second_joined_from_buffer\":" << edge_reads[2].from_buffer
              << ",\"measured_single_reads\":" << warm_single_reads << ',';
    print_latency("encode_to_consumer", samples);
    std::cout << ',';
    print_latency("encode_to_verified_inbox", ready_latency);
    std::cout << ',';
    print_latency("inbox_to_consumer", wake_latency);
    print_samples("ready_samples_us", ready_latency);
    std::cout << ",\"measured_seconds\":" << last_sample - first_sample
              << ",\"nng_allocations_after_warmup\":" << allocations.load(std::memory_order_relaxed) - warm_allocations
              << ",\"same_thread_inbox_consumer\":false,\"external_packets\":0}\n";
}

} // namespace

int main(int argc, char** argv) try {
    require(argc == 3 || argc == 4, "Expected send/receive, session ID and peer PID");
    const std::string_view mode(argv[1]);
    const AllocationCounter count;
    if (mode == "send" && argc == 4) {
        WindowsPipe pipe;
        pipe.listen_and_accept(argv[2], std::stoi(argv[3]), 5000);
        send(pipe);
    } else if (mode == "receive" && argc == 3) {
        int peer = 0;
        require(static_cast<bool>(std::cin >> peer), "Expected authenticated sender PID");
        WindowsPipe pipe;
        pipe.connect(argv[2], peer, 5000);
        receive(pipe);
    } else {
        throw std::invalid_argument("Invalid probe mode");
    }
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
