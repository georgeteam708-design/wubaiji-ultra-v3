from collections.abc import Buffer, Sequence
from typing import TypedDict

class SnapshotDiffDict(TypedDict):
    added: list[str]
    removed: list[str]
    modified: list[str]
    unchanged_leaves: int
    changed_entries: list[tuple[str, bytes | None]]

class WasapiDeviceInfoDict(TypedDict):
    id: str
    name: str
    is_default_capture: bool
    is_default_render: bool
    is_loopback_capable: bool
    default_sample_rate: int
    channels: int

class WasapiCaptureStatsDict(TypedDict):
    sample_rate: int
    channels: int
    period_frames: int
    frames_captured: int
    samples_dropped: int
    active: bool

def pack_frames_blob(
    universes: Sequence[int],
    timestamps_f64: bytes | bytearray | memoryview | Buffer,
    frames_concat_512b: bytes | bytearray | memoryview | Buffer,
    codec: str = "zstd",
    level: int = 3,
) -> bytes: ...
def unpack_frames_blob(
    blob: bytes | bytearray | memoryview | Buffer,
) -> tuple[list[int], bytes, bytes]: ...
def tree_same_msgpack(
    first_msgpack: bytes | bytearray | memoryview | Buffer,
    second_msgpack: bytes | bytearray | memoryview | Buffer,
) -> bool: ...
def tree_delta_msgpack(
    previous_msgpack: bytes | bytearray | memoryview | Buffer,
    current_msgpack: bytes | bytearray | memoryview | Buffer,
) -> bytes: ...
def apply_operations_msgpack(
    previous_msgpack: bytes | bytearray | memoryview | Buffer,
    operations_msgpack: bytes | bytearray | memoryview | Buffer,
) -> bytes: ...
def enumerate_wasapi_devices() -> list[WasapiDeviceInfoDict]: ...

class PersistentUndoStore:
    def __init__(self, max_depth: int = 256) -> None: ...
    def capture_msgpack(
        self,
        document_msgpack: bytes | bytearray | memoryview | Buffer,
        label: str = "",
    ) -> str: ...
    def restore_msgpack(self, snapshot_id: str) -> bytes: ...
    def undo(self) -> tuple[str, bytes] | None: ...
    def redo(self) -> tuple[str, bytes] | None: ...
    def clear(self) -> None: ...
    def can_undo(self) -> bool: ...
    def can_redo(self) -> bool: ...
    def __len__(self) -> int: ...
    def current_snapshot_id(self) -> str | None: ...
    def snapshot_label(self, snapshot_id: str) -> str | None: ...
    def live_chunk_count(self) -> int: ...
    def diff_snapshots(self, from_id: str, to_id: str) -> SnapshotDiffDict: ...

class WasapiCaptureSession:
    def __init__(
        self,
        device_id: str | None = None,
        loopback: bool = False,
        sample_rate: int = 0,
        ring_capacity: int = 65536,
    ) -> None: ...
    def read_samples(self, max_samples: int | None = None) -> list[float]: ...
    def read_samples_bytes(self, max_samples: int | None = None) -> bytes: ...
    def stats(self) -> WasapiCaptureStatsDict: ...
    def stop(self) -> None: ...
