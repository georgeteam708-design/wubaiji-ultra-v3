use std::collections::BTreeMap;
use std::io::{Cursor, Write};
use std::sync::Arc;
use std::thread;

use rmpv::Value;
use wubaiji_io::WubaijiIoError;
use wubaiji_io::depence_xml::{
    parse_depence_archive_bytes, parse_depence_project_xml, read_depence_zip_entry_bytes,
    safe_zip_entry,
};
use wubaiji_io::frame_blob::{
    DMX_FRAME_BYTES, FrameCodec, decode_legacy_frame_block_b64, decode_legacy_v1_zlib_b64,
    dmx_zstd_dictionary, encode_legacy_frame_block_b64, encode_legacy_v1_zlib_b64,
    pack_frames_blob, pack_frames_blob_named, unpack_frames_blob,
};
use wubaiji_io::journal::{
    JournalKey, JournalOp, JournalValue, apply_operations, apply_operations_json,
    apply_operations_msgpack, apply_operations_with_stats, copy_tree, tree_delta, tree_delta_json,
    tree_delta_msgpack, tree_same, tree_same_msgpack,
};
use wubaiji_io::undo_store::PersistentUndoStore;
use wubaiji_io::wasapi::{SpscAudioRing, choose_shared_period, enumerate_devices, start_capture};
use zip::CompressionMethod;
use zip::write::SimpleFileOptions;

fn make_timestamps_bytes(ts: &[f64]) -> Vec<u8> {
    let mut out = Vec::with_capacity(ts.len() * 8);
    for &t in ts {
        out.extend_from_slice(&t.to_le_bytes());
    }
    out
}

fn make_frames_bytes(count: usize) -> Vec<u8> {
    let mut out = vec![0u8; count * DMX_FRAME_BYTES];
    for f in 0..count {
        let base = f * DMX_FRAME_BYTES;
        out[base] = (f & 0xFF) as u8;
        out[base + 1] = ((f * 7) & 0xFF) as u8;
        out[base + 511] = 0xAA;
    }
    out
}

fn encode_rmpv(val: &Value) -> Vec<u8> {
    let mut out = Vec::new();
    rmpv::encode::write_value(&mut out, val).expect("encode rmpv");
    out
}

fn decode_rmpv(bytes: &[u8]) -> Value {
    let mut cursor = Cursor::new(bytes);
    rmpv::decode::read_value(&mut cursor).expect("decode rmpv")
}

// ============================================================================
// 1. frame_blob tests
// ============================================================================

#[test]
fn frame_blob_zstd_and_zlib_roundtrip() {
    let universes = vec![1, 2, 1, 5];
    let ts = make_timestamps_bytes(&[0.0, 0.025, 0.05, 0.075]);
    let frames = make_frames_bytes(4);

    for (codec_name, expected_codec) in [("zstd", FrameCodec::Zstd), ("zlib", FrameCodec::Zlib)] {
        let blob = pack_frames_blob_named(&universes, &ts, &frames, codec_name, 3).unwrap();
        let unpacked = unpack_frames_blob(&blob).unwrap();
        assert_eq!(unpacked.codec, expected_codec);
        assert_eq!(unpacked.universes, universes);
        assert_eq!(unpacked.timestamps_f64, ts);
        assert_eq!(unpacked.frames_concat_512b, frames);
    }

    // Empty 0-frame batch roundtrip.
    let empty_blob = pack_frames_blob(&[], &[], &[], FrameCodec::Zstd, 1).unwrap();
    let empty_unpacked = unpack_frames_blob(&empty_blob).unwrap();
    assert!(empty_unpacked.universes.is_empty());
    assert!(empty_unpacked.timestamps_f64.is_empty());
    assert!(empty_unpacked.frames_concat_512b.is_empty());
}

#[test]
fn frame_blob_corrupt_and_truncated_inputs_never_panic() {
    let universes = vec![1, 2];
    let ts = make_timestamps_bytes(&[0.0, 0.5]);
    let frames = make_frames_bytes(2);
    let valid = pack_frames_blob(&universes, &ts, &frames, FrameCodec::Zstd, 3).unwrap();

    // Empty / truncated header
    assert!(matches!(
        unpack_frames_blob(&[]),
        Err(WubaijiIoError::CorruptData(_))
    ));
    assert!(matches!(
        unpack_frames_blob(&valid[..10]),
        Err(WubaijiIoError::CorruptData(_))
    ));

    // Bad magic
    let mut bad_magic = valid.clone();
    bad_magic[0] = b'X';
    assert!(matches!(
        unpack_frames_blob(&bad_magic),
        Err(WubaijiIoError::CorruptData(_))
    ));

    // Bad version
    let mut bad_ver = valid.clone();
    bad_ver[4] = 99;
    assert!(matches!(
        unpack_frames_blob(&bad_ver),
        Err(WubaijiIoError::CorruptData(_))
    ));

    // Bad codec id
    let mut bad_codec = valid.clone();
    bad_codec[5] = 77;
    assert!(matches!(
        unpack_frames_blob(&bad_codec),
        Err(WubaijiIoError::CorruptData(_))
    ));

    // Tampered declared length (zip bomb guard)
    let mut bad_len = valid.clone();
    bad_len[12..20].copy_from_slice(&(999_999_999u64).to_le_bytes());
    assert!(matches!(
        unpack_frames_blob(&bad_len),
        Err(WubaijiIoError::CorruptData(_))
    ));

    // Tampered CRC32
    let mut bad_crc = valid.clone();
    bad_crc[20] ^= 0xFF;
    assert!(matches!(
        unpack_frames_blob(&bad_crc),
        Err(WubaijiIoError::CorruptData(_))
    ));

    // Truncated compressed stream
    assert!(matches!(
        unpack_frames_blob(&valid[..valid.len() - 3]),
        Err(WubaijiIoError::CorruptData(_))
    ));

    // Invalid pack args
    assert!(matches!(
        pack_frames_blob(&[1], &[0u8; 7], &[0u8; 512], FrameCodec::Zstd, 1),
        Err(WubaijiIoError::InvalidInput(_))
    ));
    assert!(matches!(
        pack_frames_blob(&[1], &[0u8; 8], &[0u8; 511], FrameCodec::Zstd, 1),
        Err(WubaijiIoError::InvalidInput(_))
    ));
    assert!(matches!(
        pack_frames_blob_named(&[1], &[0u8; 8], &[0u8; 512], "lz4", 1),
        Err(WubaijiIoError::InvalidInput(_))
    ));
}

#[test]
fn legacy_frame_block_and_v1_zlib_compat() {
    assert_eq!(dmx_zstd_dictionary().len(), 1536);

    let frames = make_frames_bytes(3);
    let indexes = vec![0, 1, 0];
    let ts = vec![0.0, 0.025, 0.05];

    let b64_with_ts = encode_legacy_frame_block_b64(&frames, &indexes, Some(&ts), 1).unwrap();
    let decoded = decode_legacy_frame_block_b64(&b64_with_ts, 3).unwrap();
    assert_eq!(decoded.data, frames);
    assert_eq!(decoded.indexes, indexes);
    assert_eq!(decoded.timestamps, Some(ts));

    let b64_uniform = encode_legacy_frame_block_b64(&frames, &indexes, None, 1).unwrap();
    let decoded_uniform = decode_legacy_frame_block_b64(&b64_uniform, 3).unwrap();
    assert_eq!(decoded_uniform.data, frames);
    assert_eq!(decoded_uniform.indexes, indexes);
    assert_eq!(decoded_uniform.timestamps, None);

    // Wrong expected count & invalid base64
    assert!(decode_legacy_frame_block_b64(&b64_uniform, 2).is_err());
    assert!(decode_legacy_frame_block_b64("!!!not-base64!!!", 1).is_err());

    // Legacy v1 zlib + base64
    let v1_b64 = encode_legacy_v1_zlib_b64(&frames, 6).unwrap();
    let v1_out = decode_legacy_v1_zlib_b64(&v1_b64, 3).unwrap();
    assert_eq!(v1_out, frames);
    assert!(decode_legacy_v1_zlib_b64(&v1_b64, 2).is_err());
}

// ============================================================================
// 2. undo_store tests
// ============================================================================

fn build_synthetic_project_doc(
    fixture_count: usize,
    changed_idx: Option<usize>,
    val: i64,
) -> Vec<u8> {
    let fixtures: Vec<Value> = (0..fixture_count)
        .map(|i| {
            let universe = if changed_idx == Some(i) {
                val
            } else {
                (i % 4 + 1) as i64
            };
            Value::Map(vec![
                (
                    Value::String("id".into()),
                    Value::String(format!("fx_{i}").into()),
                ),
                (Value::String("universe".into()), Value::from(universe)),
                (
                    Value::String("start_channel".into()),
                    Value::from(((i * 8) % 500 + 1) as i64),
                ),
            ])
        })
        .collect();

    let substores = Value::Map(vec![
        (
            Value::String("engine3d_state".into()),
            Value::Map(vec![(Value::String("solar_hour".into()), Value::F64(10.5))]),
        ),
        (
            Value::String("programmer_state".into()),
            Value::Map(vec![(
                Value::String("blind".into()),
                Value::Boolean(changed_idx.is_some()),
            )]),
        ),
    ]);

    let doc = Value::Map(vec![
        (
            Value::String("metadata".into()),
            Value::Map(vec![(
                Value::String("name".into()),
                Value::String("Show".into()),
            )]),
        ),
        (Value::String("fixtures".into()), Value::Array(fixtures)),
        (Value::String("substores".into()), substores),
    ]);
    encode_rmpv(&doc)
}

#[test]
fn undo_store_capture_undo_redo_and_branch_truncation() {
    let mut store = PersistentUndoStore::new(256);
    assert!(store.is_empty());
    assert!(!store.can_undo());
    assert!(!store.can_redo());

    let doc_a = build_synthetic_project_doc(10, None, 1);
    let doc_b = build_synthetic_project_doc(10, Some(2), 9);
    let doc_c = build_synthetic_project_doc(10, Some(2), 15);
    let doc_d = build_synthetic_project_doc(10, Some(7), 22);

    let id_a = store.capture_msgpack(&doc_a, "initial").unwrap();
    let id_b = store.capture_msgpack(&doc_b, "edit fx2").unwrap();
    let id_c = store.capture_msgpack(&doc_c, "edit fx2 again").unwrap();

    assert_eq!(store.len(), 3);
    assert_eq!(store.current_snapshot_id(), Some(id_c.as_str()));
    assert_eq!(store.snapshot_label(&id_b), Some("edit fx2"));
    assert!(store.can_undo());
    assert!(!store.can_redo());

    let (u1_id, u1_bytes) = store.undo().unwrap().unwrap();
    assert_eq!(u1_id, id_b);
    assert_eq!(decode_rmpv(&u1_bytes), decode_rmpv(&doc_b));
    assert!(store.can_redo());

    // Capturing D while at B truncates redo branch C.
    let id_d = store.capture_msgpack(&doc_d, "branch D").unwrap();
    assert!(!store.can_redo());
    assert!(store.redo().unwrap().is_none());
    assert!(matches!(
        store.restore_msgpack(&id_c),
        Err(WubaijiIoError::NotFound(_))
    ));
    assert_eq!(store.current_snapshot_id(), Some(id_d.as_str()));

    let (u2_id, u2_bytes) = store.undo().unwrap().unwrap();
    assert_eq!(u2_id, id_b);
    assert_eq!(decode_rmpv(&u2_bytes), decode_rmpv(&doc_b));

    let (u3_id, u3_bytes) = store.undo().unwrap().unwrap();
    assert_eq!(u3_id, id_a);
    assert_eq!(decode_rmpv(&u3_bytes), decode_rmpv(&doc_a));
    assert!(store.undo().unwrap().is_none());

    let (r1_id, r1_bytes) = store.redo().unwrap().unwrap();
    assert_eq!(r1_id, id_b);
    assert_eq!(decode_rmpv(&r1_bytes), decode_rmpv(&doc_b));

    store.clear();
    assert!(store.is_empty());
    assert_eq!(store.live_chunk_count(), 0);
}

#[test]
fn undo_store_max_depth_and_structural_diff() {
    let mut store = PersistentUndoStore::new(3);
    let mut ids = Vec::new();
    for step in 0..5i64 {
        let doc = build_synthetic_project_doc(120, Some(5), step + 10);
        ids.push(
            store
                .capture_msgpack(&doc, &format!("step {step}"))
                .unwrap(),
        );
    }
    assert_eq!(store.len(), 3);
    // Oldest two snapshots (ids[0], ids[1]) evicted.
    assert!(matches!(
        store.restore_msgpack(&ids[0]),
        Err(WubaijiIoError::NotFound(_))
    ));
    assert!(matches!(
        store.restore_msgpack(&ids[1]),
        Err(WubaijiIoError::NotFound(_))
    ));
    assert!(store.restore_msgpack(&ids[2]).is_ok());

    // Diff between ids[2] (universe=12) and ids[4] (universe=14): only fixture[5].universe changed!
    let diff = store.diff_snapshots(&ids[2], &ids[4]).unwrap();
    assert_eq!(diff.modified, vec!["fixtures[5].universe".to_owned()]);
    assert!(diff.added.is_empty());
    assert!(diff.removed.is_empty());
    // 119 unchanged fixtures * 3 leaves + metadata(1) + substores(2) = 360 leaves skipped in O(1).
    assert!(diff.unchanged_leaves >= 350);

    // Array growth across radix-16 boundary (10 -> 35 elements) & shrink (35 -> 5).
    let small = build_synthetic_project_doc(10, None, 1);
    let large = build_synthetic_project_doc(35, Some(20), 99);
    let tiny = build_synthetic_project_doc(5, None, 1);
    let id_s = store.capture_msgpack(&small, "small").unwrap();
    let id_l = store.capture_msgpack(&large, "large").unwrap();
    let id_t = store.capture_msgpack(&tiny, "tiny").unwrap();

    let grow_diff = store.diff_snapshots(&id_s, &id_l).unwrap();
    assert!(!grow_diff.added.is_empty());
    let shrink_diff = store.diff_snapshots(&id_l, &id_t).unwrap();
    assert!(!shrink_diff.removed.is_empty());

    // Corrupt msgpack rejected cleanly.
    assert!(matches!(
        store.capture_msgpack(&[0xC1, 0xFF], "bad"),
        Err(WubaijiIoError::CorruptData(_))
    ));
}

// ============================================================================
// 3. journal tests
// ============================================================================

#[test]
fn journal_tree_same_bit_exact_semantics() {
    assert!(!tree_same(
        &JournalValue::Float(0.0),
        &JournalValue::Float(-0.0)
    ));
    assert!(tree_same(
        &JournalValue::Float(0.0),
        &JournalValue::Float(0.0)
    ));
    assert!(tree_same(
        &JournalValue::Float(f64::NAN),
        &JournalValue::Float(f64::NAN)
    ));
    let nan2 = f64::from_bits(f64::NAN.to_bits() ^ 1);
    assert!(!tree_same(
        &JournalValue::Float(f64::NAN),
        &JournalValue::Float(nan2)
    ));

    // Strict type separation: Bool != Int, Str != Bytes.
    assert!(!tree_same(&JournalValue::Bool(true), &JournalValue::Int(1)));
    assert!(!tree_same(
        &JournalValue::Str("abc".into()),
        &JournalValue::Bytes(b"abc".to_vec())
    ));

    // NdArray equality.
    let arr1 = JournalValue::NdArray {
        dtype: "uint8".into(),
        shape: vec![512],
        data: vec![7u8; 512],
    };
    let arr2 = copy_tree(&arr1);
    assert!(tree_same(&arr1, &arr2));
}

#[test]
fn journal_delta_apply_and_overlap_guard() {
    let mut prev_sub = BTreeMap::new();
    prev_sub.insert(JournalKey::from("alpha"), JournalValue::Float(1.0));
    prev_sub.insert(JournalKey::from("removed_key"), JournalValue::Int(42));
    let mut prev_map = BTreeMap::new();
    prev_map.insert(JournalKey::from("sub"), JournalValue::Map(prev_sub));
    prev_map.insert(JournalKey::from("unchanged"), JournalValue::Bool(true));
    let prev = JournalValue::Map(prev_map);

    let mut cur_sub = BTreeMap::new();
    cur_sub.insert(JournalKey::from("alpha"), JournalValue::Float(-0.0));
    cur_sub.insert(
        JournalKey::from("added_key"),
        JournalValue::Str("ok".into()),
    );
    let mut cur_map = BTreeMap::new();
    cur_map.insert(JournalKey::from("sub"), JournalValue::Map(cur_sub));
    cur_map.insert(JournalKey::from("unchanged"), JournalValue::Bool(true));
    let cur = JournalValue::Map(cur_map);

    let ops = tree_delta(&prev, &cur);
    // Removal emitted at start of `sub` delta, followed by added/modified keys.
    assert_eq!(ops.len(), 3);
    assert!(!ops[0].present);
    assert_eq!(
        ops[0].path,
        vec![JournalKey::from("sub"), JournalKey::from("removed_key")]
    );

    let (applied, copies) = apply_operations_with_stats(&prev, &ops).unwrap();
    assert!(tree_same(&applied, &cur));
    assert_eq!(copies, 2); // root map + sub map copied once each

    // Empty operations -> 0 mapping copies.
    let (noop, noop_copies) = apply_operations_with_stats(&prev, &[]).unwrap();
    assert!(tree_same(&noop, &prev));
    assert_eq!(noop_copies, 0);

    // Overlapping paths must return InvalidInput error.
    let overlap = vec![
        JournalOp {
            path: vec![JournalKey::from("sub")],
            present: true,
            value: Some(JournalValue::Int(1)),
        },
        JournalOp {
            path: vec![JournalKey::from("sub"), JournalKey::from("alpha")],
            present: true,
            value: Some(JournalValue::Float(2.0)),
        },
    ];
    assert!(matches!(
        apply_operations(&prev, &overlap),
        Err(WubaijiIoError::InvalidInput(_))
    ));
}

#[test]
fn journal_msgpack_and_json_helpers_roundtrip() {
    let prev_json = r#"{"a": 1, "b": {"x": 10, "y": 20}}"#;
    let cur_json = r#"{"a": 1, "b": {"x": 99, "z": "new"}}"#;
    let ops = tree_delta_json(prev_json, cur_json).unwrap();
    let applied_json = apply_operations_json(prev_json, &ops).unwrap();
    let v1: serde_json::Value = serde_json::from_str(&applied_json).unwrap();
    let v2: serde_json::Value = serde_json::from_str(cur_json).unwrap();
    assert_eq!(v1, v2);

    let m1 = encode_rmpv(&Value::Map(vec![
        (Value::String("k".into()), Value::from(1)),
        (Value::String("arr".into()), Value::Binary(vec![1, 2, 3])),
    ]));
    let m2 = encode_rmpv(&Value::Map(vec![
        (Value::String("k".into()), Value::from(2)),
        (Value::String("arr".into()), Value::Binary(vec![1, 2, 3])),
    ]));
    assert!(!tree_same_msgpack(&m1, &m2).unwrap());
    let m_ops = tree_delta_msgpack(&m1, &m2).unwrap();
    let m_applied = apply_operations_msgpack(&m1, &m_ops).unwrap();
    assert!(tree_same_msgpack(&m_applied, &m2).unwrap());
}

// ============================================================================
// 4. depence_xml tests
// ============================================================================

const SAMPLE_DEPENCE_XML: &str = r#"<?xml version="1.0" encoding="utf-8"?>
<Syncronorm_ProjectFile>
  <Objects>
    <Object TypeName="TFixture" GUID="fix-1" Name="Fountain Head 1" ParentObjectGUID="00000000" PosX="100.0" PosY="0.0" PosZ="-200.0" RotX="0" RotY="45" RotZ="0" IsAggregat="False">
      <Modes>
        <Mode GUID="mode-1">
          <Sources>
            <Source Name="Pan" Slot1="1" Slot2="2" SlotType="1" Parameter="1">
              <Feature TypeName="TFeature_MotorPan" Text="Pan" Minimum_Value="0" Maximum_Value="1"/>
              <ControlData DMXHomeValue="128" Priority="0"/>
              <Object LinkedGUID="spec-pan"/>
            </Source>
            <Source Name="Dimmer" Slot1="3" Parameter="2">
              <Feature TypeName="TFeature_Dimmer" Text="Dimmer" Minimum_Value="0" Maximum_Value="1"/>
              <ControlData DMXHomeValue="0" Priority="0"/>
            </Source>
            <Source Name="VirtualMacro" Slot1="0" IsVirtualSource="True">
              <Feature TypeName="TFeature_Shutter" Text="Macro" Minimum_Value="0" Maximum_Value="1"/>
              <ControlData DMXHomeValue="0" Priority="-1"/>
            </Source>
          </Sources>
        </Mode>
      </Modes>
    </Object>
    <Object TypeName="TMotorObject" GUID="motor-1" ParentObjectGUID="fix-1" SpecifiedObjectGUID="spec-pan" MinAngle="-180" MaxAngle="180"/>
    <Object TypeName="TSpline3D" GUID="sp-1" Name="Main Arc" PosX="10.0" PosZ="20.0" RotY="90.0" SplineMode="1" InvertDirection="True">
      <Points>
        <p0 X="1.0" Y="0.0" Z="0.0"/>
        <p1 X="2.0" Y="0.0" Z="0.0"/>
      </Points>
    </Object>
    <Object TypeName="TStarSpline" GUID="sp-2" Name="Star" PosX="0" PosZ="0" PointCount="5" InnerRadius="10" OuterRadius="25" Twist="0" Axis="1"/>
    <Object TypeName="TCircleSpline" GUID="sp-3" Name="Ring" PosX="0" PosZ="0" Radius="50" NumPoints="13" MinAngle="0" MaxAngle="360" Axis="1"/>
  </Objects>
  <Patches>
    <Patch PatchName="Default Patch">
      <Items>
        <x FixtureGUID="fix-1" ModeGUID="mode-1" dmxLine="0" dmxChan="17" IsPatched="True"/>
      </Items>
    </Patch>
  </Patches>
  <SelectionGroups>
    <Group TypeName="V3D.TGroupFolder" GUID="fld-1" ParentGUID="00000000" Name="Main Pool" Order="1"/>
    <Group TypeName="V3D.TSelectionGroup" GUID="grp-1" ParentGUID="fld-1" Name="Arc 1" Order="2">
      <ITEMS>
        <TFixtureGroupItem FixtureGUID="fix-1" SubFixtureID="0" SelectionIndex="0"/>
      </ITEMS>
    </Group>
  </SelectionGroups>
</Syncronorm_ProjectFile>
"#;

#[test]
fn depence_xml_streaming_parser_extracts_all_entities() {
    let data = parse_depence_project_xml(SAMPLE_DEPENCE_XML.as_bytes()).unwrap();
    assert_eq!(data.fixtures.len(), 1);
    assert_eq!(data.fixtures[0].name, "Fountain Head 1");
    assert!((data.fixtures[0].pos_x - 100.0).abs() < 1e-9);

    assert_eq!(data.motors.len(), 1);
    assert_eq!(data.motors[0].min_angle, -180.0);
    assert_eq!(data.motors[0].max_angle, 180.0);

    let mode = data.modes.get("mode-1").expect("mode-1 parsed");
    assert_eq!(mode.slots.len(), 4); // motor_x, motor_x_fine, dimmer, VirtualMacro
    assert_eq!(mode.slots[0].channel_type, "motor_x");
    assert_eq!(mode.slots[0].slot1, 1);
    assert_eq!(mode.slots[1].channel_type, "motor_x_fine");
    assert!(mode.slots[1].is_fine);
    assert_eq!(mode.slots[2].channel_type, "dimmer");
    assert!(mode.slots[3].is_virtual);

    assert_eq!(data.patch_items.len(), 1);
    assert_eq!(data.patch_items[0].dmx_chan, 17);
    assert!(data.patched_fixture_guids.contains("fix-1"));

    assert_eq!(data.group_folders.len(), 1);
    assert_eq!(data.selection_groups.len(), 1);
    assert_eq!(data.selection_groups[0].items.len(), 1);

    assert_eq!(data.splines.len(), 3);
    assert_eq!(data.splines[0].name, "Main Arc");
    assert_eq!(data.splines[0].points.len(), 2);
    // InvertDirection reversed p1 before p0; RotY=90° maps (lx, 0) -> (ox + 0, oz - lx)
    assert!((data.splines[0].points[0].0 - 10.0).abs() < 1e-9);
    assert!((data.splines[0].points[0].1 - 18.0).abs() < 1e-9);
}

#[test]
fn depence_xml_security_and_encrypted_archive_rejection() {
    assert!(!safe_zip_entry("../evil.xml"));
    assert!(!safe_zip_entry("/etc/passwd"));
    assert!(!safe_zip_entry("C:\\evil.xml"));
    assert!(safe_zip_entry("Showfiles/abc.show"));

    // Reject DTD / ENTITY bombs.
    let dtd_xml = b"<?xml version='1.0'?><!DOCTYPE foo [<!ENTITY xxe 'boom'>]><a/>";
    assert!(matches!(
        parse_depence_project_xml(dtd_xml),
        Err(WubaijiIoError::Xml(_))
    ));

    // Build an in-memory unencrypted .depence ZIP archive with deflated project.xml and parse it.
    let mut zip_buf = Cursor::new(Vec::new());
    {
        let mut writer = zip::ZipWriter::new(&mut zip_buf);
        let opts = SimpleFileOptions::default().compression_method(CompressionMethod::Deflated);
        writer.start_file("project.xml", opts).unwrap();
        writer.write_all(SAMPLE_DEPENCE_XML.as_bytes()).unwrap();
        writer.finish().unwrap();
    }
    let archive_bytes = zip_buf.into_inner();
    let parsed = parse_depence_archive_bytes(&archive_bytes).unwrap();
    assert_eq!(parsed.fixtures.len(), 1);
    assert!(read_depence_zip_entry_bytes(&archive_bytes, "../project.xml").is_err());

    // Encrypted ZIP entry (flag_bits = 0x1) MUST be cleanly refused with MVR 1.6 / GDTF 1.2 guidance.
    let mut enc_zip = Vec::new();
    let dummy_enc_payload = [0xAAu8; 24];
    let name_bytes = b"project.xml";
    let comp_len = dummy_enc_payload.len() as u32;
    let uncomp_len = 12u32;
    let flag_bits: u16 = 0x1;
    // Minimal local header + central directory + EOCD with encrypted flag set
    enc_zip.extend_from_slice(&0x0403_4B50u32.to_le_bytes());
    enc_zip.extend_from_slice(&20u16.to_le_bytes());
    enc_zip.extend_from_slice(&flag_bits.to_le_bytes());
    enc_zip.extend_from_slice(&0u16.to_le_bytes()); // STORED
    enc_zip.extend_from_slice(&0u32.to_le_bytes()); // mod time/date
    enc_zip.extend_from_slice(&0u32.to_le_bytes()); // crc
    enc_zip.extend_from_slice(&comp_len.to_le_bytes());
    enc_zip.extend_from_slice(&uncomp_len.to_le_bytes());
    enc_zip.extend_from_slice(&(name_bytes.len() as u16).to_le_bytes());
    enc_zip.extend_from_slice(&0u16.to_le_bytes());
    enc_zip.extend_from_slice(name_bytes);
    enc_zip.extend_from_slice(&dummy_enc_payload);
    let cd_offset = enc_zip.len() as u32;
    enc_zip.extend_from_slice(&0x0201_4B50u32.to_le_bytes());
    enc_zip.extend_from_slice(&20u16.to_le_bytes());
    enc_zip.extend_from_slice(&20u16.to_le_bytes());
    enc_zip.extend_from_slice(&flag_bits.to_le_bytes());
    enc_zip.extend_from_slice(&0u16.to_le_bytes());
    enc_zip.extend_from_slice(&0u32.to_le_bytes());
    enc_zip.extend_from_slice(&0u32.to_le_bytes());
    enc_zip.extend_from_slice(&comp_len.to_le_bytes());
    enc_zip.extend_from_slice(&uncomp_len.to_le_bytes());
    enc_zip.extend_from_slice(&(name_bytes.len() as u16).to_le_bytes());
    enc_zip.extend_from_slice(&0u16.to_le_bytes());
    enc_zip.extend_from_slice(&0u16.to_le_bytes());
    enc_zip.extend_from_slice(&0u16.to_le_bytes());
    enc_zip.extend_from_slice(&0u16.to_le_bytes());
    enc_zip.extend_from_slice(&0u32.to_le_bytes());
    enc_zip.extend_from_slice(&0u32.to_le_bytes());
    enc_zip.extend_from_slice(name_bytes);
    let cd_size = (enc_zip.len() as u32) - cd_offset;
    enc_zip.extend_from_slice(&0x0605_4B50u32.to_le_bytes());
    enc_zip.extend_from_slice(&0u32.to_le_bytes());
    enc_zip.extend_from_slice(&1u16.to_le_bytes());
    enc_zip.extend_from_slice(&1u16.to_le_bytes());
    enc_zip.extend_from_slice(&cd_size.to_le_bytes());
    enc_zip.extend_from_slice(&cd_offset.to_le_bytes());
    enc_zip.extend_from_slice(&0u16.to_le_bytes());

    let refused = read_depence_zip_entry_bytes(&enc_zip, "project.xml").unwrap_err();
    let msg = refused.to_string();
    assert!(msg.contains("does not decrypt"), "unexpected error: {msg}");
    assert!(msg.contains("MVR 1.6"), "unexpected error: {msg}");
    assert!(msg.contains("GDTF 1.2"), "unexpected error: {msg}");
    assert!(parse_depence_archive_bytes(&enc_zip).is_err());
}

// ============================================================================
// 5. wasapi tests (safe headless enumeration + lock-free ring buffer)
// ============================================================================

#[test]
fn wasapi_enumeration_smoke_and_lock_free_ring() {
    // Must succeed gracefully even on headless runners with zero audio endpoints.
    let devices = enumerate_devices().expect("enumerate_devices must not fail");
    for dev in &devices {
        assert!(!dev.id.is_empty());
        assert!(dev.default_sample_rate > 0);
    }

    // Period alignment parity check.
    assert_eq!(choose_shared_period(192, 96, 48, 480), 192);
    assert_eq!(choose_shared_period(50, 128, 64, 512), 128);
    assert_eq!(choose_shared_period(170, 128, 64, 512), 128);
    assert_eq!(choose_shared_period(200, 128, 64, 512), 192);

    // Invalid device ID must return Audio error cleanly without panicking.
    let invalid = start_capture(
        Some("{0.0.0.00000000}.{nonexistent-device-id}"),
        false,
        48_000,
        1024,
    );
    assert!(matches!(invalid, Err(WubaijiIoError::Audio(_))));

    // Lock-free SPSC ring concurrent producer/consumer stress test.
    let ring = Arc::new(SpscAudioRing::new(1024));
    assert!(ring.capacity() >= 1024);

    let prod_ring = Arc::clone(&ring);
    let producer = thread::spawn(move || {
        let mut sent = 0usize;
        let mut next_val = 0u32;
        while sent < 20_000 {
            let batch_len = (20_000 - sent).min(64);
            let chunk: Vec<f32> = (0..batch_len as u32)
                .map(|i| (next_val + i) as f32)
                .collect();
            let written = prod_ring.push_slice(&chunk);
            if written > 0 {
                next_val += written as u32;
                sent += written;
            } else {
                thread::yield_now();
            }
        }
    });

    let mut received = Vec::with_capacity(20_000);
    while received.len() < 20_000 {
        let batch = ring.pop_all(Some(256));
        if batch.is_empty() {
            thread::yield_now();
        } else {
            received.extend_from_slice(&batch);
        }
    }
    producer.join().unwrap();

    assert_eq!(received.len(), 20_000);
    for (idx, &v) in received.iter().enumerate() {
        assert_eq!(v, idx as f32);
    }
}

#[test]
fn undo_store_radix_diff_reports_exact_indices_past_radix_width() {
    let mut store = PersistentUndoStore::new(16);

    // 2-level radix tree (len = 120, shift = 4): index 20 (chunk 1, slot 4) and index 99 (chunk 6, slot 3).
    let base_120 = build_synthetic_project_doc(120, None, 1);
    let edit_20 = build_synthetic_project_doc(120, Some(20), 77);
    let edit_99 = build_synthetic_project_doc(120, Some(99), 88);
    let id_base = store.capture_msgpack(&base_120, "base120").unwrap();
    let id_20 = store.capture_msgpack(&edit_20, "edit20").unwrap();
    let id_99 = store.capture_msgpack(&edit_99, "edit99").unwrap();

    let diff_20 = store.diff_snapshots(&id_base, &id_20).unwrap();
    assert!(
        diff_20
            .modified
            .contains(&"fixtures[20].universe".to_owned()),
        "expected fixtures[20].universe, got {:?}",
        diff_20.modified
    );
    let diff_99 = store.diff_snapshots(&id_base, &id_99).unwrap();
    assert!(
        diff_99
            .modified
            .contains(&"fixtures[99].universe".to_owned()),
        "expected fixtures[99].universe, got {:?}",
        diff_99.modified
    );

    // 3-level radix tree (len = 300, shift = 8): index 275 (1*256 + 1*16 + 3).
    let base_300 = build_synthetic_project_doc(300, None, 1);
    let edit_275 = build_synthetic_project_doc(300, Some(275), 99);
    let id_base3 = store.capture_msgpack(&base_300, "base300").unwrap();
    let id_275 = store.capture_msgpack(&edit_275, "edit275").unwrap();
    let diff_275 = store.diff_snapshots(&id_base3, &id_275).unwrap();
    assert!(
        diff_275
            .modified
            .contains(&"fixtures[275].universe".to_owned()),
        "expected fixtures[275].universe, got {:?}",
        diff_275.modified
    );
}
