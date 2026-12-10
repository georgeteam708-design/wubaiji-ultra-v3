// Zero-alloc nanobind bridge for Main <-> DX12 FlatBuffers + nng + SPSCQueue IPC.
#include <Python.h>

#include "control_authority.hpp"
#include "control_message.hpp"
#include "final_frame.hpp"
#include "final_inbox.hpp"
#include "windows_pipe.hpp"

#include <nanobind/nanobind.h>
#include <nanobind/stl/optional.h>
#include <nanobind/stl/string.h>

#include <array>
#include <atomic>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace nb = nanobind;

namespace wubaiji::ipc {
namespace {

bool extract_512_payload(PyObject* obj, Payload& dest) {
    if (PyBytes_CheckExact(obj) && PyBytes_GET_SIZE(obj) == static_cast<Py_ssize_t>(payload_size)) {
        std::memcpy(dest.data(), PyBytes_AS_STRING(obj), payload_size);
        return true;
    }
    Py_buffer view{};
    if (PyObject_GetBuffer(obj, &view, PyBUF_SIMPLE) == 0) {
        const bool ok = view.len == static_cast<Py_ssize_t>(payload_size);
        if (ok) std::memcpy(dest.data(), view.buf, payload_size);
        PyBuffer_Release(&view);
        return ok;
    }
    PyErr_Clear();
    return false;
}

size_t pack_rows_from_py(nb::handle rows_obj, std::array<Row, max_rows>& out_rows) {
    PyObject* seq = rows_obj.ptr();
    Py_ssize_t count = 0;
    PyObject** items = nullptr;
    if (PyTuple_CheckExact(seq)) {
        count = PyTuple_GET_SIZE(seq);
        items = ((PyTupleObject*)seq)->ob_item;
    } else if (PyList_CheckExact(seq)) {
        count = PyList_GET_SIZE(seq);
        items = ((PyListObject*)seq)->ob_item;
    } else {
        throw std::invalid_argument("rows must be a tuple or list");
    }
    if (count <= 0 || static_cast<size_t>(count) > max_rows) {
        throw std::invalid_argument("row count out of [1, 96] bounds");
    }
    for (Py_ssize_t i = 0; i < count; ++i) {
        PyObject* tup = items[i];
        if (!PyTuple_CheckExact(tup) || PyTuple_GET_SIZE(tup) != 3) {
            throw std::invalid_argument("each row must be (universe, payload512, revision)");
        }
        PyObject* u_obj = PyTuple_GET_ITEM(tup, 0);
        PyObject* p_obj = PyTuple_GET_ITEM(tup, 1);
        PyObject* r_obj = PyTuple_GET_ITEM(tup, 2);
        unsigned long u = PyLong_AsUnsignedLong(u_obj);
        unsigned long long rev = PyLong_AsUnsignedLongLong(r_obj);
        if (PyErr_Occurred()) {
            PyErr_Clear();
            throw std::invalid_argument("invalid row universe or revision");
        }
        Row& dst = out_rows[static_cast<size_t>(i)];
        dst.universe = static_cast<uint32_t>(u);
        dst.revision = static_cast<uint64_t>(rev);
        if (!extract_512_payload(p_obj, dst.payload)) {
            throw std::invalid_argument("row payload must be 512 bytes");
        }
    }
    return static_cast<size_t>(count);
}

wire::PhysicalInput make_physical(nb::handle phys_opt) {
    PyObject* p = phys_opt.ptr();
    if (!PyTuple_CheckExact(p) || PyTuple_GET_SIZE(p) != 4) {
        throw std::invalid_argument("physical_input must be (owner_epoch, ordinal, seconds, origin)");
    }
    return wire::PhysicalInput(
        PyLong_AsUnsignedLongLong(PyTuple_GET_ITEM(p, 0)),
        PyLong_AsUnsignedLongLong(PyTuple_GET_ITEM(p, 1)),
        PyFloat_AsDouble(PyTuple_GET_ITEM(p, 2)),
        PyFloat_AsDouble(PyTuple_GET_ITEM(p, 3)));
}

class IpcFinalSender {
public:
    IpcFinalSender() = default;
    ~IpcFinalSender() { close(); }

    void listen_async(const std::string& session, int peer_pid, int timeout_ms) {
        close();
        closed_.store(false, std::memory_order_release);
        stop_requested_.store(false, std::memory_order_release);
        accepted_.store(false, std::memory_order_release);
        {
            std::lock_guard lk(err_mu_);
            error_.clear();
        }
        accept_thread_ = std::thread([this, session, peer_pid, timeout_ms]() {
            try {
                pipe_.listen_and_accept(session, peer_pid, static_cast<nng_duration>(timeout_ms));
                accepted_.store(true, std::memory_order_release);
            } catch (const std::exception& e) {
                std::lock_guard lk(err_mu_);
                error_ = e.what();
            }
        });
    }

    bool listen_and_accept(const std::string& session, int peer_pid, int timeout_ms) {
        nb::gil_scoped_release release;
        pipe_.listen_and_accept(session, peer_pid, static_cast<nng_duration>(timeout_ms));
        accepted_.store(true, std::memory_order_release);
        return true;
    }

    bool is_connected() const noexcept {
        return accepted_.load(std::memory_order_acquire) && !closed_.load(std::memory_order_acquire);
    }

    std::string last_error() const {
        std::lock_guard lk(err_mu_);
        return error_;
    }

    size_t encode_final_into(
        uint64_t generation, uint64_t document_revision, uint64_t epoch, uint64_t sequence,
        uint64_t initial_unsubmitted_prefix, int source_kind, bool playing,
        double seconds, double authored_seconds, double captured_at, double epoch_started_at,
        nb::object physical_input, nb::handle rows_obj, std::span<const uint8_t>& out_packet) {
        const size_t n_rows = pack_rows_from_py(rows_obj, rows_);
        std::optional<wire::PhysicalInput> phys;
        if (!physical_input.is_none()) phys = make_physical(physical_input);
        const FinalStamp stamp{
            generation, document_revision, epoch, sequence, initial_unsubmitted_prefix,
            static_cast<wire::FrameSource>(source_kind), playing,
            wire::FrameClock(seconds, authored_seconds, captured_at, epoch_started_at),
            phys,
        };
        out_packet = final_encoder_.encode(stamp, std::span<const Row>(rows_.data(), n_rows));
        if (out_packet.empty()) {
            throw std::invalid_argument("FinalEncoder rejected invalid final stamp or rows");
        }
        return out_packet.size();
    }

    nb::bytes encode_final(
        uint64_t generation, uint64_t document_revision, uint64_t epoch, uint64_t sequence,
        uint64_t initial_unsubmitted_prefix, int source_kind, bool playing,
        double seconds, double authored_seconds, double captured_at, double epoch_started_at,
        nb::object physical_input, nb::handle rows_obj) {
        std::span<const uint8_t> pkt;
        encode_final_into(generation, document_revision, epoch, sequence, initial_unsubmitted_prefix,
                          source_kind, playing, seconds, authored_seconds, captured_at,
                          epoch_started_at, physical_input, rows_obj, pkt);
        return nb::bytes(reinterpret_cast<const char*>(pkt.data()), pkt.size());
    }

    size_t send_final(
        uint64_t generation, uint64_t document_revision, uint64_t epoch, uint64_t sequence,
        uint64_t initial_unsubmitted_prefix, int source_kind, bool playing,
        double seconds, double authored_seconds, double captured_at, double epoch_started_at,
        nb::object physical_input, nb::handle rows_obj, int timeout_ms = 250) {
        if (!is_connected()) throw std::runtime_error("IPC pipe is not connected");
        std::span<const uint8_t> pkt;
        const size_t sz = encode_final_into(
            generation, document_revision, epoch, sequence, initial_unsubmitted_prefix,
            source_kind, playing, seconds, authored_seconds, captured_at,
            epoch_started_at, physical_input, rows_obj, pkt);
        nng_err err;
        {
            nb::gil_scoped_release release;
            const nng_time deadline = nng_clock() + static_cast<nng_time>(timeout_ms);
            err = pipe_.write_all(pkt, deadline);
        }
        if (err != NNG_OK) {
            closed_.store(true, std::memory_order_release);
            throw std::runtime_error(std::string("IPC write failed: ") + nng_strerror(err));
        }
        return sz;
    }

    size_t send_confirmed_hold(
        uint64_t generation, uint64_t document_revision, uint64_t epoch, uint64_t actual_sequence,
        uint64_t source_observer_epoch, double seconds, double confirmed_at, double epoch_started_at,
        nb::object physical_input, int timeout_ms = 250) {
        if (!is_connected()) throw std::runtime_error("IPC pipe is not connected");
        std::optional<wire::PhysicalInput> phys;
        if (!physical_input.is_none()) phys = make_physical(physical_input);
        const HoldStamp stamp{
            generation, document_revision, epoch, actual_sequence, source_observer_epoch,
            wire::HoldClock(seconds, confirmed_at, epoch_started_at), phys,
        };
        const auto pkt = hold_encoder_.encode(stamp);
        if (pkt.empty()) throw std::invalid_argument("HoldEncoder rejected hold stamp");
        nng_err err;
        {
            nb::gil_scoped_release release;
            const nng_time deadline = nng_clock() + static_cast<nng_time>(timeout_ms);
            err = pipe_.write_all(pkt, deadline);
        }
        if (err != NNG_OK) {
            closed_.store(true, std::memory_order_release);
            throw std::runtime_error(std::string("IPC hold write failed: ") + nng_strerror(err));
        }
        return pkt.size();
    }

    void close() {
        stop_requested_.store(true, std::memory_order_release);
        closed_.store(true, std::memory_order_release);
        {
            nb::gil_scoped_release release;
            pipe_.close();
            if (accept_thread_.joinable()) accept_thread_.join();
        }
    }

private:
    WindowsPipe pipe_;
    FinalEncoder final_encoder_;
    HoldEncoder hold_encoder_;
    std::array<Row, max_rows> rows_{};
    std::thread accept_thread_;
    std::atomic<bool> accepted_{false};
    std::atomic<bool> stop_requested_{false};
    std::atomic<bool> closed_{false};
    mutable std::mutex err_mu_;
    std::string error_;
};

class IpcFinalReceiver {
public:
    IpcFinalReceiver() = default;
    ~IpcFinalReceiver() { close(); }

    bool connect(const std::string& session, int peer_pid, int timeout_ms) {
        close();
        {
            nb::gil_scoped_release release;
            pipe_.connect(session, peer_pid, static_cast<nng_duration>(timeout_ms));
        }
        inbox_ = std::make_unique<FinalInbox>(pipe_, InboxMode::final_and_hold);
        connected_.store(true, std::memory_order_release);
        stop_.store(false, std::memory_order_release);
        reader_ = std::thread([this]() { reader_loop(); });
        return true;
    }

    // Receive synchronously on pipe (or drain queue) for non-threaded deterministic probes.
    void start_reader() {
        if (reader_.joinable() || !inbox_) return;
        stop_.store(false, std::memory_order_release);
        reader_ = std::thread([this]() { reader_loop(); });
    }

    // Pop one decoded frame/hold tuple from the SPSCQueue without touching pipe I/O or JSON.
    nb::object poll_batch() {
        if (!inbox_) return nb::none();
        const ControlView view = inbox_->front_control();
        if (!view) return nb::none();

        nb::object result;
        if (const auto* f = view.final()) {
            const auto* rows = f->rows();
            const size_t n = rows->size();
            nb::tuple py_rows = nb::steal<nb::tuple>(PyTuple_New(static_cast<Py_ssize_t>(n)));
            for (size_t i = 0; i < n; ++i) {
                const auto* row = rows->Get(static_cast<flatbuffers::uoffset_t>(i));
                nb::bytes payload(reinterpret_cast<const char*>(row->payload()->data()), payload_size);
                nb::tuple item = nb::make_tuple(row->universe(), std::move(payload), row->revision());
                PyTuple_SET_ITEM(py_rows.ptr(), static_cast<Py_ssize_t>(i), item.release().ptr());
            }
            nb::object phys = nb::none();
            if (const auto* pi = f->physical_input()) {
                phys = nb::make_tuple(pi->owner_epoch(), pi->ordinal(), pi->seconds(), pi->origin());
            }
            const auto* clk = f->clock();
            result = nb::make_tuple(
                nb::str("final"),
                f->generation(), f->document_revision(), f->epoch(), f->sequence(),
                f->initial_unsubmitted_prefix(), static_cast<int>(f->source()), f->playing(),
                nb::make_tuple(clk->seconds(), clk->authored_seconds(), clk->captured_at(), clk->epoch_started_at()),
                std::move(phys),
                std::move(py_rows));
        } else if (const auto* h = view.hold()) {
            nb::object phys = nb::none();
            if (const auto* pi = h->physical_input()) {
                phys = nb::make_tuple(pi->owner_epoch(), pi->ordinal(), pi->seconds(), pi->origin());
            }
            const auto* clk = h->clock();
            result = nb::make_tuple(
                nb::str("confirmed_hold"),
                h->generation(), h->document_revision(), h->epoch(), h->actual_sequence(),
                h->source_observer_epoch(),
                nb::make_tuple(clk->seconds(), clk->confirmed_at(), clk->epoch_started_at()),
                std::move(phys));
        } else {
            result = nb::none();
        }
        inbox_->pop();
        return result;
    }

    // Pre-allocated flat byte verification helper (zero pipe I/O) for unit probes.
    static nb::object verify_final_packet(nb::bytes packet) {
        const auto* f = verify_final(std::span<const uint8_t>(
            reinterpret_cast<const uint8_t*>(packet.c_str()), packet.size()));
        if (!f) return nb::none();
        const auto* clk = f->clock();
        return nb::make_tuple(
            f->generation(), f->document_revision(), f->epoch(), f->sequence(),
            f->playing(), clk->seconds(), clk->authored_seconds(), f->rows()->size());
    }

    std::string reader_error() const {
        std::lock_guard lk(err_mu_);
        return reader_error_;
    }

    bool is_connected() const noexcept { return connected_.load(std::memory_order_acquire); }

    void close() {
        stop_.store(true, std::memory_order_release);
        connected_.store(false, std::memory_order_release);
        {
            nb::gil_scoped_release release;
            pipe_.close();
            if (reader_.joinable()) reader_.join();
        }
        inbox_.reset();
    }

private:
    void reader_loop() {
        while (!stop_.load(std::memory_order_acquire)) {
            const nng_err err = inbox_->receive(nng_clock() + 50);
            if (err == NNG_OK || err == NNG_ETIMEDOUT) continue;
            if (err == NNG_EAGAIN) {
                std::this_thread::yield();
                continue;
            }
            if (!stop_.load(std::memory_order_acquire)) {
                std::lock_guard lk(err_mu_);
                reader_error_ = nng_strerror(err);
                connected_.store(false, std::memory_order_release);
            }
            break;
        }
    }

    WindowsPipe pipe_;
    std::unique_ptr<FinalInbox> inbox_;
    std::thread reader_;
    std::atomic<bool> stop_{false};
    std::atomic<bool> connected_{false};
    mutable std::mutex err_mu_;
    std::string reader_error_;
};

} // namespace
} // namespace wubaiji::ipc

NB_MODULE(_wubaiji_ipc, m) {
    using namespace wubaiji::ipc;
    m.doc() = "FlatBuffers (WB3D WireEnvelope) + nng WindowsPipe + rigtorp::SPSCQueue Main<->DX12 IPC data plane.";

    m.def("verify_final_packet", &IpcFinalReceiver::verify_final_packet);

    nb::class_<IpcFinalSender>(m, "IpcFinalSender")
        .def(nb::init<>())
        .def("listen_async", &IpcFinalSender::listen_async)
        .def("listen_and_accept", &IpcFinalSender::listen_and_accept)
        .def("is_connected", &IpcFinalSender::is_connected)
        .def("last_error", &IpcFinalSender::last_error)
        .def("encode_final", &IpcFinalSender::encode_final,
             nb::arg("generation"), nb::arg("document_revision"), nb::arg("epoch"),
             nb::arg("sequence"), nb::arg("initial_unsubmitted_prefix"), nb::arg("source_kind"),
             nb::arg("playing"), nb::arg("seconds"), nb::arg("authored_seconds"),
             nb::arg("captured_at"), nb::arg("epoch_started_at"),
             nb::arg("physical_input").none(), nb::arg("rows"))
        .def("send_final", &IpcFinalSender::send_final,
             nb::arg("generation"), nb::arg("document_revision"), nb::arg("epoch"),
             nb::arg("sequence"), nb::arg("initial_unsubmitted_prefix"), nb::arg("source_kind"),
             nb::arg("playing"), nb::arg("seconds"), nb::arg("authored_seconds"),
             nb::arg("captured_at"), nb::arg("epoch_started_at"),
             nb::arg("physical_input").none(), nb::arg("rows"), nb::arg("timeout_ms") = 250)
        .def("send_confirmed_hold", &IpcFinalSender::send_confirmed_hold,
             nb::arg("generation"), nb::arg("document_revision"), nb::arg("epoch"),
             nb::arg("actual_sequence"), nb::arg("source_observer_epoch"),
             nb::arg("seconds"), nb::arg("confirmed_at"), nb::arg("epoch_started_at"),
             nb::arg("physical_input").none(), nb::arg("timeout_ms") = 250)
        .def("close", &IpcFinalSender::close);

    nb::class_<IpcFinalReceiver>(m, "IpcFinalReceiver")
        .def(nb::init<>())
        .def("connect", &IpcFinalReceiver::connect)
        .def("poll_batch", &IpcFinalReceiver::poll_batch)
        .def("reader_error", &IpcFinalReceiver::reader_error)
        .def("is_connected", &IpcFinalReceiver::is_connected)
        .def("close", &IpcFinalReceiver::close);
}
