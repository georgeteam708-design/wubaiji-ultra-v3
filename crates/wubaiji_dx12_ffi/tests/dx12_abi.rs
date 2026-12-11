//! ABI v3 layout assertions, untrusted-input error handling, and optional live smoke test
//! against the compiled `wubaiji_engine3d.dll`.

use core::mem::{align_of, size_of};
use std::path::PathBuf;

use wubaiji_dx12_ffi::{
    Dx12CreateConfig, Dx12Error, Dx12SessionBridge, ViewportInputEvent, WUBAIJI_DMX_UNIVERSE_SLOTS,
    WUBAIJI_DX12_ABI_VERSION, WUBAIJI_WM_DX12_EVENT, WubaijiDmxFrameMeta, WubaijiDmxUniverseFrame,
    WubaijiDx12CreateParams, WubaijiDx12Status, WubaijiInputKind, WubaijiOfflineFrameDesc,
    WubaijiOfflineFrameResult, WubaijiPixelFormat, WubaijiSpatialPose, WubaijiViewportInput,
    create_flags, dmx_flags, has_wb3d_file_identifier, probe_dx12_abi_version,
    query_dx12_stateless_fb,
};

fn compiled_engine_dll() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("build")
        .join("wubaiji_engine3d")
        .join("windows-x64-relwithdebinfo")
        .join("bin")
        .join("wubaiji_engine3d.dll")
}

#[test]
fn abi_v3_sizes_and_constants() {
    assert_eq!(WUBAIJI_DX12_ABI_VERSION, 3);
    assert_eq!(WUBAIJI_WM_DX12_EVENT, 0xBD12);
    assert_eq!(WUBAIJI_DMX_UNIVERSE_SLOTS, 512);

    assert_eq!(size_of::<WubaijiDmxFrameMeta>(), 64);
    assert_eq!(align_of::<WubaijiDmxFrameMeta>(), 8);
    assert_eq!(size_of::<WubaijiDmxUniverseFrame>(), 528);
    assert_eq!(align_of::<WubaijiDmxUniverseFrame>(), 8);
    assert_eq!(size_of::<WubaijiSpatialPose>(), 20);
    assert_eq!(align_of::<WubaijiSpatialPose>(), 4);
    assert_eq!(size_of::<WubaijiOfflineFrameDesc>(), 56);
    assert_eq!(align_of::<WubaijiOfflineFrameDesc>(), 8);
    assert_eq!(size_of::<WubaijiOfflineFrameResult>(), 56);
    assert_eq!(align_of::<WubaijiOfflineFrameResult>(), 8);

    #[cfg(target_pointer_width = "64")]
    {
        assert_eq!(size_of::<WubaijiDx12CreateParams>(), 72);
        assert_eq!(align_of::<WubaijiDx12CreateParams>(), 8);
        assert_eq!(size_of::<WubaijiViewportInput>(), 40);
        assert_eq!(align_of::<WubaijiViewportInput>(), 8);
    }
}

#[test]
fn enum_discriminants_and_wb3d_identifier_validation() {
    for raw in 0..=10 {
        let status = WubaijiDx12Status::from_raw(raw).expect("valid status discriminant");
        assert_eq!(status as i32, raw);
    }
    assert_eq!(WubaijiDx12Status::from_raw(-1), None);
    assert_eq!(WubaijiDx12Status::from_raw(11), None);
    assert_eq!(WubaijiDx12Status::from_raw(i32::MAX), None);

    for raw in 0..=7 {
        assert!(WubaijiInputKind::from_raw(raw).is_some());
    }
    assert_eq!(WubaijiInputKind::from_raw(8), None);

    assert_eq!(WubaijiPixelFormat::Rgba8Unorm.bytes_per_pixel(), 4);
    assert_eq!(WubaijiPixelFormat::Rgba16Float.bytes_per_pixel(), 8);
    assert_eq!(WubaijiPixelFormat::Rgb10A2Pq.bytes_per_pixel(), 4);
    assert_eq!(WubaijiPixelFormat::from_raw(3), None);

    let cfg = Dx12CreateConfig {
        prefer_warp: true,
        headless: true,
        hdr_swapchain: true,
        ..Dx12CreateConfig::default()
    };
    assert_eq!(
        cfg.flags(),
        create_flags::WUBAIJI_CREATE_PREFER_WARP
            | create_flags::WUBAIJI_CREATE_HEADLESS
            | create_flags::WUBAIJI_CREATE_HDR_SWAPCHAIN
    );

    assert!(has_wb3d_file_identifier(b"\x0c\x00\x00\x00WB3D\x00"));
    assert!(!has_wb3d_file_identifier(b"WB3D"));
    assert!(!has_wb3d_file_identifier(b"\x0c\x00\x00\x00NOPE"));
}

#[test]
fn error_handling_on_empty_missing_and_invalid_config() {
    let bad_dpi = Dx12CreateConfig {
        dpi_scale: 0.0,
        ..Dx12CreateConfig::default()
    };
    assert!(matches!(
        Dx12SessionBridge::open("wubaiji_engine3d.dll", &bad_dpi),
        Err(Dx12Error::InvalidArgument(_))
    ));
    let nan_dpi = Dx12CreateConfig {
        dpi_scale: f32::NAN,
        ..Dx12CreateConfig::default()
    };
    assert!(matches!(
        Dx12SessionBridge::open("wubaiji_engine3d.dll", &nan_dpi),
        Err(Dx12Error::InvalidArgument(_))
    ));
    assert!(matches!(
        Dx12SessionBridge::open("", &Dx12CreateConfig::default()),
        Err(Dx12Error::InvalidArgument(_))
    ));
    assert!(matches!(
        probe_dx12_abi_version(""),
        Err(Dx12Error::InvalidArgument(_))
    ));
    assert!(matches!(
        Dx12SessionBridge::open(
            "nonexistent_wubaiji_engine3d_missing_12345.dll",
            &Dx12CreateConfig::default()
        ),
        Err(Dx12Error::LoadLibrary { .. })
    ));
    assert!(matches!(
        query_dx12_stateless_fb("nonexistent_wubaiji_engine3d_missing_12345.dll", b"WB3D"),
        Err(Dx12Error::LoadLibrary { .. })
    ));
}

#[test]
fn live_dll_abi_v3_headless_warp_smoke_if_present() {
    let dll = compiled_engine_dll();
    if !dll.exists() {
        return;
    }

    assert_eq!(
        probe_dx12_abi_version(&dll).unwrap(),
        WUBAIJI_DX12_ABI_VERSION
    );

    // Empty query rejected before crossing FFI; malformed payload surfaced as NativeStatus.
    assert!(matches!(
        query_dx12_stateless_fb(&dll, &[]),
        Err(Dx12Error::InvalidArgument(_))
    ));
    assert!(matches!(
        query_dx12_stateless_fb(&dll, b"not-a-valid-flatbuffer"),
        Err(Dx12Error::NativeStatus {
            status: Some(WubaijiDx12Status::ErrInvalidFlatbuffer),
            ..
        })
    ));

    let cfg = Dx12CreateConfig {
        width: 320,
        height: 180,
        dpi_scale: 1.0,
        prefer_warp: true,
        headless: true,
        ..Dx12CreateConfig::default()
    };
    let bridge = Dx12SessionBridge::open(&dll, &cfg).expect("open headless WARP ABI v3 session");
    assert_eq!(bridge.abi_version(), WUBAIJI_DX12_ABI_VERSION);
    assert!(bridge.is_open());

    // Interior NUL and non-finite inputs are rejected cleanly without panics.
    assert!(matches!(
        bridge.publish_programme_clock("tok\0bad", "prog", 1, 0, false),
        Err(Dx12Error::InteriorNul {
            field: "scene_token"
        })
    ));
    assert!(matches!(
        bridge.push_spatial_poses(&[WubaijiSpatialPose {
            fixture_index: 0,
            x: f32::NAN,
            y: 0.0,
            z: 0.0,
            yaw_rad: 0.0,
        }]),
        Err(Dx12Error::InvalidArgument(_))
    ));
    assert!(matches!(
        bridge.push_input(&ViewportInputEvent {
            kind: 99,
            modifiers: 0,
            button_or_pressed: 0,
            buttons_or_repeat: 0,
            x: 0.0,
            y: 0.0,
            delta_x: 0.0,
            delta_y: 0.0,
            text_or_key: "",
        }),
        Err(Dx12Error::InvalidArgument(_))
    ));
    assert!(matches!(
        bridge.submit_command_fb(&[]),
        Err(Dx12Error::InvalidArgument(_))
    ));
    assert!(matches!(
        bridge.submit_command_fb(b"corrupt"),
        Err(Dx12Error::NativeStatus {
            status: Some(WubaijiDx12Status::ErrInvalidFlatbuffer),
            ..
        })
    ));

    // Exercise live zero-copy hot-path calls (including minimized 0x0 viewport!).
    bridge.configure_viewport(0, 0, 1.0, false).unwrap();
    bridge.configure_viewport(320, 0, 1.0, false).unwrap();
    bridge.configure_viewport(0, 180, 1.0, false).unwrap();
    assert!(matches!(
        bridge.configure_viewport(0, 0, 0.0, false),
        Err(Dx12Error::InvalidArgument(_))
    ));
    bridge.configure_viewport(320, 180, 1.0, false).unwrap();
    let meta = WubaijiDmxFrameMeta {
        tick: 1,
        sequence: 1,
        generation: 1,
        document_revision: 1,
        epoch: 1,
        seconds: 0.025,
        authored_seconds: 0.025,
        flags: dmx_flags::WUBAIJI_DMX_FLAG_PLAYING
            | dmx_flags::WUBAIJI_DMX_FLAG_HAS_AUTHORED_SECONDS,
        reserved0: 0,
    };
    let frame = WubaijiDmxUniverseFrame::new(0, 1, [0u8; WUBAIJI_DMX_UNIVERSE_SLOTS]);
    bridge
        .push_dmx_universes("smoke-scene", &meta, &[frame])
        .unwrap();
    // Before CmdConfigureScene is dispatched, the engine legitimately reports ErrState (5)
    // for programme clock publication.
    let clk_res = bridge.publish_programme_clock("smoke-scene", "prog-1", 1, 25_000, true);
    assert!(
        matches!(
            clk_res,
            Ok(())
                | Err(Dx12Error::NativeStatus {
                    status: Some(WubaijiDx12Status::ErrState),
                    ..
                })
        ),
        "unexpected publish_programme_clock result: {clk_res:?}"
    );
    bridge
        .push_spatial_poses(&[WubaijiSpatialPose {
            fixture_index: 0,
            x: 1.0,
            y: 2.0,
            z: 0.5,
            yaw_rad: 0.25,
        }])
        .unwrap();
    bridge.push_spatial_poses(&[]).unwrap();
    bridge
        .push_input(&ViewportInputEvent {
            kind: WubaijiInputKind::Focus as u32,
            modifiers: 0,
            button_or_pressed: 1,
            buttons_or_repeat: 0,
            x: 0.0,
            y: 0.0,
            delta_x: 0.0,
            delta_y: 0.0,
            text_or_key: "",
        })
        .unwrap();
    let _events = bridge.poll_events_fb().unwrap();

    // Verify invalid offline render inputs fail safely.
    let bad_desc = WubaijiOfflineFrameDesc {
        width: 0,
        ..WubaijiOfflineFrameDesc::default()
    };
    assert!(matches!(
        bridge.render_offline_frame(&bad_desc, &[]),
        Err(Dx12Error::InvalidArgument(_))
    ));

    // Explicit close is idempotent and subsequent calls return SessionClosed.
    bridge.close();
    bridge.close();
    assert!(!bridge.is_open());
    assert!(matches!(
        bridge.poll_events_fb(),
        Err(Dx12Error::SessionClosed)
    ));
}
