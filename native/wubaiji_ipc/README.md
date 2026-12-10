# Wubaiji ULTRA Standalone 3D IPC (`wubaiji_ipc`)

Zero-allocation Windows Named Pipe IPC transport for standalone `--fountain3d` process isolation, built on the unified FlatBuffers wire schema (`native/schemas/engine3d.fbs`, `wubaiji.engine3d.wire`, file identifier `"WB3D"`).

## Components
- **FlatBuffers (`03fffb25e2d777462b719cb4964249c30b19d58f`, Apache-2.0)**: Verified size-prefixed `WireEnvelope` framing for `FinalFrame`, `ConfirmedHold`, and `ProgrammeClockUpdate`.
- **NNG (`v2.1.0` / `0912dcbd63f2f44324fa974e9fc9695c7621abb9`, MIT)**: Local same-user Windows Named Pipe (`winpipe://WubaijiE3Wire-<session>`) with explicit Win32 DACL + authenticated peer PID verification (`NNG_OPT_PEER_PID`).
- **SPSCQueue (`v2.0.1` / `cd49c7cb430fbb298d981c1793c0d46348c4c9d5`, MIT)**: Preallocated lock-free ring buffer between pipe reader and native consumer (`FinalInbox`).
- **ControlAuthority**: Ordered document-generation barrier, sequence continuity, confirmed-hold watermark advancement, and physical-input alias validation.

## Build & Test

```powershell
cmake -S native/wubaiji_ipc -B build/wubaiji_ipc -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo -DBUILD_TESTING=ON
cmake --build build/wubaiji_ipc --parallel
ctest --test-dir build/wubaiji_ipc --output-on-failure
```

Offline/air-gapped builds can pass `-DWUBAIJI_FLATBUFFERS_SOURCE=...`, `-DWUBAIJI_NNG_SOURCE=...`, and `-DWUBAIJI_SPSCQUEUE_SOURCE=...`.
