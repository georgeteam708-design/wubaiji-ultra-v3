#pragma once

#include <nng/nng.h>

#include <memory>
#include <span>
#include <string_view>

namespace wubaiji::ipc {

struct StreamRead {
    nng_err error;
    size_t bytes;
};

// Same-user named pipes with a peer PID from the authenticated process owner.
class WindowsPipe {
public:
    WindowsPipe();
    void listen_and_accept(std::string_view session, int peer_pid, nng_duration timeout);
    void connect(std::string_view session, int peer_pid, nng_duration timeout);

    // One reader and one writer may use the established pipe concurrently.
    StreamRead read_some(std::span<uint8_t> destination, nng_time deadline);
    nng_err read_exact(std::span<uint8_t> destination, nng_time deadline);
    nng_err write_all(std::span<const uint8_t> source, nng_time deadline);
    void close();

private:
    void adopt(nng_stream* stream, int peer_pid);

    struct Runtime {
        Runtime();
        ~Runtime();
        Runtime(const Runtime&) = delete;
        Runtime& operator=(const Runtime&) = delete;
    };

    Runtime runtime_;
    using Aio = std::unique_ptr<nng_aio, decltype(&nng_aio_free)>;
    using Stream = std::unique_ptr<nng_stream, decltype(&nng_stream_free)>;
    Aio read_{nullptr, nng_aio_free};
    Aio write_{nullptr, nng_aio_free};
    Stream stream_{nullptr, nng_stream_free};
};

} // namespace wubaiji::ipc
