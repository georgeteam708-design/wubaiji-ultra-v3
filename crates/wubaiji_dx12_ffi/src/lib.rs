//! Safe Rust FFI bindings and dynamic loader bridge over `native/include/wubaiji_abi.h` (ABI v3).

pub mod abi;
pub mod bridge;

pub use abi::{
    RawDx12Status, WUBAIJI_DMX_UNIVERSE_SLOTS, WUBAIJI_DX12_ABI_VERSION,
    WUBAIJI_ENGINE3D_FILE_IDENTIFIER, WUBAIJI_WM_DX12_EVENT, WubaijiDmxFrameMeta,
    WubaijiDmxUniverseFrame, WubaijiDx12CreateParams, WubaijiDx12Session, WubaijiDx12Status,
    WubaijiInputKind, WubaijiOfflineFrameDesc, WubaijiOfflineFrameResult, WubaijiPixelFormat,
    WubaijiSpatialPose, WubaijiViewportInput, create_flags, dmx_flags, offline_flags,
};
pub use bridge::{
    Dx12CreateConfig, Dx12Error, Dx12SessionBridge, OfflineFrameOutput, ViewportInputEvent,
    has_wb3d_file_identifier, probe_dx12_abi_version, query_dx12_stateless_fb,
};
