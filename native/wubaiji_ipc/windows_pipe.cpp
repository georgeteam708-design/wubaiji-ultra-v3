#include "windows_pipe.hpp"

#include <windows.h>

#include <algorithm>
#include <array>
#include <stdexcept>
#include <string>
#include <system_error>

namespace wubaiji::ipc {
namespace {

void check(nng_err result) {
    if (result != NNG_OK) throw std::runtime_error(nng_strerror(result));
}

void check_win(BOOL success) {
    if (!success) throw std::system_error(GetLastError(), std::system_category());
}

std::string address(std::string_view session) {
    if (session.size() != 32 || !std::all_of(session.begin(), session.end(), [](char ch) {
        return (ch >= 'a' && ch <= 'f') || (ch >= '0' && ch <= '9');
    })) {
        throw std::invalid_argument("Expected a 128-bit local channel ID");
    }
    return "winpipe://WubaijiE3Wire-" + std::string(session);
}

class UserPipeSecurity {
public:
    UserPipeSecurity() {
        alignas(TOKEN_USER) std::array<BYTE, sizeof(TOKEN_USER) + SECURITY_MAX_SID_SIZE> data{};
        HANDLE token = nullptr;
        check_win(OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token));
        const std::unique_ptr<void, decltype(&CloseHandle)> owner(token, CloseHandle);
        DWORD length = 0;
        check_win(GetTokenInformation(token, TokenUser, data.data(), static_cast<DWORD>(data.size()), &length));
        const auto sid = reinterpret_cast<const TOKEN_USER*>(data.data())->User.Sid;
        const auto acl = reinterpret_cast<ACL*>(acl_.data());
        check_win(InitializeAcl(acl, static_cast<DWORD>(acl_.size()), ACL_REVISION));
        check_win(AddAccessAllowedAce(acl, ACL_REVISION, GENERIC_READ | GENERIC_WRITE, sid));
        check_win(InitializeSecurityDescriptor(&descriptor, SECURITY_DESCRIPTOR_REVISION));
        check_win(SetSecurityDescriptorDacl(&descriptor, TRUE, acl, FALSE));
    }

    SECURITY_DESCRIPTOR descriptor{};

private:
    alignas(ACL) std::array<BYTE, sizeof(ACL) + sizeof(ACCESS_ALLOWED_ACE) + SECURITY_MAX_SID_SIZE> acl_{};
};

using TransferOperation = void (*)(nng_stream*, nng_aio*);

StreamRead transfer_some(nng_stream* stream, nng_aio* aio, std::span<uint8_t> bytes, nng_time deadline,
                         TransferOperation operation) {
    if (!stream) return {NNG_ECLOSED, 0};
    if (bytes.empty()) return {NNG_OK, 0};
    if (nng_clock() >= deadline) return {NNG_ETIMEDOUT, 0};
    nng_iov iov{bytes.data(), bytes.size()};
    const auto configured = nng_aio_set_iov(aio, 1, &iov);
    if (configured != NNG_OK) return {configured, 0};
    nng_aio_set_expire(aio, deadline);
    operation(stream, aio);
    nng_aio_wait(aio);
    const auto result = nng_aio_result(aio);
    if (result != NNG_OK) return {result, 0};
    const auto moved = nng_aio_count(aio);
    if (!moved || moved > bytes.size()) return {NNG_ECLOSED, 0};
    return {NNG_OK, moved};
}

nng_err transfer(nng_stream* stream, nng_aio* aio, std::span<uint8_t> bytes, nng_time deadline,
                 TransferOperation operation) {
    if (!stream) return NNG_ECLOSED;
    while (!bytes.empty()) {
        const auto result = transfer_some(stream, aio, bytes, deadline, operation);
        if (result.error != NNG_OK) return result.error;
        bytes = bytes.subspan(result.bytes);
    }
    return NNG_OK;
}

} // namespace

WindowsPipe::Runtime::Runtime() {
    check(nng_init(nullptr));
}

WindowsPipe::Runtime::~Runtime() {
    nng_fini();
}

WindowsPipe::WindowsPipe() {
    nng_aio* aio = nullptr;
    check(nng_aio_alloc(&aio, nullptr, nullptr));
    read_.reset(aio);
    check(nng_aio_alloc(&aio, nullptr, nullptr));
    write_.reset(aio);
}

void WindowsPipe::listen_and_accept(std::string_view session, int peer_pid, nng_duration timeout) {
    if (stream_) throw std::logic_error("Use a new pipe for a new connection");
    if (timeout <= 0) throw std::invalid_argument("Expected a bounded positive accept timeout");
    UserPipeSecurity security;
    nng_stream_listener* raw = nullptr;
    check(nng_stream_listener_alloc(&raw, address(session).c_str()));
    const std::unique_ptr<nng_stream_listener, decltype(&nng_stream_listener_free)> listener(
        raw, nng_stream_listener_free);
    check(nng_stream_listener_set_security_descriptor(raw, &security.descriptor));
    check(nng_stream_listener_listen(raw));
    nng_aio_set_timeout(read_.get(), timeout);
    nng_stream_listener_accept(raw, read_.get());
    nng_aio_wait(read_.get());
    check(nng_aio_result(read_.get()));
    adopt(static_cast<nng_stream*>(nng_aio_get_output(read_.get(), 0)), peer_pid);
}

void WindowsPipe::connect(std::string_view session, int peer_pid, nng_duration timeout) {
    if (stream_) throw std::logic_error("Use a new pipe for a new connection");
    if (timeout <= 0) throw std::invalid_argument("Expected a bounded positive connect timeout");
    nng_stream_dialer* raw = nullptr;
    check(nng_stream_dialer_alloc(&raw, address(session).c_str()));
    const std::unique_ptr<nng_stream_dialer, decltype(&nng_stream_dialer_free)> dialer(raw, nng_stream_dialer_free);
    const auto deadline = nng_clock() + timeout;
    nng_err result;
    do {
        nng_aio_set_expire(read_.get(), deadline);
        nng_stream_dialer_dial(raw, read_.get());
        nng_aio_wait(read_.get());
        result = nng_aio_result(read_.get());
        if (result == NNG_ECONNREFUSED) nng_msleep(1);
    } while (result == NNG_ECONNREFUSED && nng_clock() < deadline);
    check(result);
    adopt(static_cast<nng_stream*>(nng_aio_get_output(read_.get(), 0)), peer_pid);
}

void WindowsPipe::adopt(nng_stream* stream, int peer_pid) {
    Stream candidate(stream, nng_stream_free);
    if (!stream || peer_pid <= 0) throw std::invalid_argument("Missing process identity for IPC");
    int actual_pid = 0;
    check(nng_stream_get_int(stream, NNG_OPT_PEER_PID, &actual_pid));
    if (actual_pid != peer_pid) throw std::runtime_error("Unexpected local pipe peer PID");
    stream_ = std::move(candidate);
}

StreamRead WindowsPipe::read_some(std::span<uint8_t> destination, nng_time deadline) {
    const auto result = transfer_some(stream_.get(), read_.get(), destination, deadline, nng_stream_recv);
    if (result.error != NNG_OK && result.error != NNG_ETIMEDOUT) close();
    return result;
}

nng_err WindowsPipe::read_exact(std::span<uint8_t> destination, nng_time deadline) {
    const auto result = transfer(stream_.get(), read_.get(), destination, deadline, nng_stream_recv);
    if (result != NNG_OK) close();
    return result;
}

nng_err WindowsPipe::write_all(std::span<const uint8_t> source, nng_time deadline) {
    // NNG uses a writable iovec type for both directions and only reads send buffers.
    const auto result = transfer(stream_.get(), write_.get(), {const_cast<uint8_t*>(source.data()), source.size()},
                                 deadline, nng_stream_send);
    if (result != NNG_OK) close();
    return result;
}

void WindowsPipe::close() {
    if (read_) nng_aio_cancel(read_.get());
    if (write_) nng_aio_cancel(write_.get());
    if (stream_) nng_stream_close(stream_.get());
}

} // namespace wubaiji::ipc
