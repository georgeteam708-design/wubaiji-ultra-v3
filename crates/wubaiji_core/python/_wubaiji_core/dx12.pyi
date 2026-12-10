from collections.abc import Buffer, Sequence

UniverseTuple = tuple[int, int, bytes | bytearray | memoryview | Buffer]
SpatialPoseTuple = tuple[int, float, float, float, float]

def query_dx12_stateless_fb(
    dll_path: str,
    req_fb_bytes: bytes | bytearray | memoryview | Buffer,
) -> bytes: ...
def probe_dx12_abi_version(dll_path: str) -> int: ...

class Dx12SessionBridge:
    def __init__(
        self,
        dll_path: str,
        *,
        hwnd: int = 0,
        notify_hwnd: int = 0,
        notify_msg_id: int = 0,
        width: int = 1280,
        height: int = 720,
        dpi_scale: float = 1.0,
        prefer_warp: bool = False,
        enable_debug_layer: bool = False,
        headless: bool = False,
        hdr_swapchain: bool = False,
        resource_root: str = "",
        xess_dll_dir: str = "",
        fsr_dll_dir: str = "",
    ) -> None: ...
    def abi_version(self) -> int: ...
    def is_open(self) -> bool: ...
    def configure_viewport(
        self,
        width: int,
        height: int,
        dpi_scale: float,
        visible: bool,
    ) -> None: ...
    def push_dmx_universes(
        self,
        scene_token: str,
        tick: int,
        sequence: int,
        generation: int,
        document_revision: int,
        epoch: int,
        seconds: float,
        authored_seconds: float,
        flags: int,
        universes: Sequence[UniverseTuple],
    ) -> None: ...
    def publish_programme_clock(
        self,
        scene_token: str,
        programme_id: str,
        revision: int,
        position_us: int,
        playing: bool,
    ) -> None: ...
    def push_spatial_poses(self, poses: Sequence[SpatialPoseTuple]) -> None: ...
    def push_input(
        self,
        kind: int,
        modifiers: int,
        button_or_pressed: int,
        buttons_or_repeat: int,
        x: float,
        y: float,
        delta_x: float,
        delta_y: float,
        text_or_key: str = "",
    ) -> None: ...
    def submit_command_fb(self, fb_bytes: bytes | bytearray | memoryview | Buffer) -> None: ...
    def query_fb(self, req_fb_bytes: bytes | bytearray | memoryview | Buffer) -> bytes: ...
    def poll_events_fb(self) -> bytes | None: ...
    def render_offline_frame(
        self,
        width: int,
        height: int,
        pixel_format: int,
        flags: int,
        frame_index: int,
        show_seconds: float,
        authored_seconds: float,
        hdr_white_nits: float,
        hdr_peak_nits: float,
        universes: Sequence[UniverseTuple] | None = None,
    ) -> tuple[bytes, int, bytes]: ...
    def close(self) -> None: ...
