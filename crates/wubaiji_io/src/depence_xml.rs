//! Fast `quick-xml` streaming parser and PKWARE ZipCrypto reader for `.depence` archives.
//!
//! Replaces slow Python ElementTree DOM construction (1.37M+ XML elements on 270MB
//! `.depence` archives) with a bounded single-pass `quick-xml` streaming state machine
//! and native PKWARE ZipCrypto stream decryption.

use std::collections::{HashMap, HashSet};
use std::fs::File;
use std::io::{Cursor, Read, Seek};
use std::path::Path;

use flate2::read::DeflateDecoder;
use quick_xml::Reader;
use quick_xml::events::{BytesStart, Event};
use zip::CompressionMethod;
use zip::ZipArchive;

use crate::error::WubaijiIoError;

/// Maximum `.depence` XML size accepted (512 MiB).
pub const MAX_DEPENCE_XML_BYTES: usize = 512 * 1024 * 1024;

/// Maximum ZIP member uncompressed size accepted (1 GiB).
pub const MAX_ZIP_MEMBER_BYTES: u64 = 1024 * 1024 * 1024;

/// Maximum allowed uncompressed/compressed ratio for entries > 1 MiB (zip-bomb guard).
pub const MAX_ZIP_RATIO: f64 = 100.0;

/// Optional environment variable carrying user-supplied PKWARE ZipCrypto keys (`k0,k1,k2` hex).
pub const ENV_DEPENCE_ZIPCRYPTO_KEYS: &str = "WUBAIJI_DEPENCE_ZIPCRYPTO_KEYS";

const CRC_TABLE: [u32; 256] = build_crc32_table();

const fn build_crc32_table() -> [u32; 256] {
    let mut table = [0u32; 256];
    let mut n = 0usize;
    while n < 256 {
        let mut c = n as u32;
        let mut k = 0;
        while k < 8 {
            c = if (c & 1) != 0 {
                (c >> 1) ^ 0xEDB8_8320
            } else {
                c >> 1
            };
            k += 1;
        }
        table[n] = c;
        n += 1;
    }
    table
}

#[inline]
fn crc32_byte(crc: u32, b: u8) -> u32 {
    (crc >> 8) ^ CRC_TABLE[((crc ^ u32::from(b)) & 0xFF) as usize]
}

/// PKWARE ZipCrypto stream cipher state.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ZipCryptoState {
    k0: u32,
    k1: u32,
    k2: u32,
}

impl ZipCryptoState {
    /// Initialize directly from caller-supplied internal keys `(k0, k1, k2)`.
    pub fn from_keys(k0: u32, k1: u32, k2: u32) -> Self {
        Self { k0, k1, k2 }
    }

    /// Initialize from a password byte slice using standard PKWARE key schedule.
    pub fn from_password(password: &[u8]) -> Self {
        let mut st = Self {
            k0: 305_419_896,
            k1: 591_751_049,
            k2: 878_082_192,
        };
        for &b in password {
            st.update(b);
        }
        st
    }

    #[inline]
    fn update(&mut self, b: u8) {
        self.k0 = crc32_byte(self.k0, b);
        self.k1 = self.k1.wrapping_add(self.k0 & 0xFF);
        self.k1 = self.k1.wrapping_mul(134_775_813).wrapping_add(1);
        self.k2 = crc32_byte(self.k2, (self.k1 >> 24) as u8);
    }

    #[inline]
    fn stream_byte(&self) -> u8 {
        let tmp = (self.k2 | 2) & 0xFFFF;
        (((tmp.wrapping_mul(tmp ^ 1)) >> 8) & 0xFF) as u8
    }

    /// Decrypt ciphertext in-place.
    pub fn decrypt_in_place(&mut self, buf: &mut [u8]) {
        for c in buf.iter_mut() {
            let p = *c ^ self.stream_byte();
            *c = p;
            self.update(p);
        }
    }

    /// Decrypt ciphertext into a new buffer.
    pub fn decrypt(&mut self, data: &[u8]) -> Vec<u8> {
        let mut out = data.to_vec();
        self.decrypt_in_place(&mut out);
        out
    }

    /// Encrypt plaintext into a new buffer (useful for ZipCrypto roundtrip tests).
    pub fn encrypt(&mut self, plain: &[u8]) -> Vec<u8> {
        let mut out = Vec::with_capacity(plain.len());
        for &p in plain {
            let c = p ^ self.stream_byte();
            self.update(p);
            out.push(c);
        }
        out
    }
}

/// Decrypt raw ZipCrypto bytes using `keys` and strip the 12-byte PKWARE encryption header.
pub fn decrypt_zipcrypto_stored_entry(
    encrypted_with_header: &[u8],
    keys: [u32; 3],
) -> Result<Vec<u8>, WubaijiIoError> {
    if encrypted_with_header.len() < 12 {
        return Err(WubaijiIoError::Zip(format!(
            "encrypted ZipCrypto entry too short ({} < 12 bytes)",
            encrypted_with_header.len()
        )));
    }
    let mut state = ZipCryptoState::from_keys(keys[0], keys[1], keys[2]);
    let mut plain = state.decrypt(encrypted_with_header);
    plain.drain(..12);
    Ok(plain)
}

/// Return `true` only for safe relative non-traversing ZIP member paths.
pub fn safe_zip_entry(entry: &str) -> bool {
    if entry.is_empty() || entry.starts_with('/') || entry.starts_with('\\') || entry.contains(':')
    {
        return false;
    }
    !entry.replace('\\', "/").split('/').any(|seg| seg == "..")
}

/// Parse user-supplied PKWARE ZipCrypto keys (`k0,k1,k2` hex) from [`ENV_DEPENCE_ZIPCRYPTO_KEYS`].
pub fn resolve_env_zipcrypto_keys(env_var: &str) -> Result<Option<[u32; 3]>, WubaijiIoError> {
    let Ok(raw) = std::env::var(env_var) else {
        return Ok(None);
    };
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Ok(None);
    }
    let parts: Vec<&str> = trimmed
        .split([',', ';', ' '])
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .collect();
    if parts.len() != 3 {
        return Err(WubaijiIoError::Zip(format!(
            "{env_var} must contain 3 hex keys formatted as k0,k1,k2 (got {} token(s))",
            parts.len()
        )));
    }
    let mut keys = [0u32; 3];
    for (idx, part) in parts.iter().enumerate() {
        let hex = part
            .strip_prefix("0x")
            .or_else(|| part.strip_prefix("0X"))
            .unwrap_or(part);
        keys[idx] = u32::from_str_radix(hex, 16).map_err(|_| {
            WubaijiIoError::Zip(format!("{env_var} contains invalid hex key {part:?}"))
        })?;
    }
    Ok(Some(keys))
}

/// Safely read a plain or ZipCrypto-STORED member from a `.depence` ZIP file on disk.
pub fn read_depence_zip_entry(
    archive_path: &Path,
    entry: &str,
    keys: Option<[u32; 3]>,
) -> Result<Vec<u8>, WubaijiIoError> {
    let file = File::open(archive_path)?;
    read_depence_zip_entry_from_reader(file, entry, keys)
}

/// Safely read a plain or ZipCrypto-STORED member from an in-memory `.depence` ZIP slice.
pub fn read_depence_zip_entry_bytes(
    archive_bytes: &[u8],
    entry: &str,
    keys: Option<[u32; 3]>,
) -> Result<Vec<u8>, WubaijiIoError> {
    read_depence_zip_entry_from_reader(Cursor::new(archive_bytes), entry, keys)
}

fn read_depence_zip_entry_from_reader<R: Read + Seek>(
    reader: R,
    entry: &str,
    keys: Option<[u32; 3]>,
) -> Result<Vec<u8>, WubaijiIoError> {
    if !safe_zip_entry(entry) {
        return Err(WubaijiIoError::Zip(format!(
            "unsafe ZIP member path: {entry:?}"
        )));
    }

    let mut archive = ZipArchive::new(reader)
        .map_err(|e| WubaijiIoError::Zip(format!("bad ZIP archive: {e}")))?;
    let idx = archive
        .index_for_name(entry)
        .ok_or_else(|| WubaijiIoError::NotFound(format!("ZIP entry not found: {entry}")))?;

    let (encrypted, method, uncomp_size, comp_size) = {
        let info = archive.by_index_raw(idx).map_err(|e| {
            WubaijiIoError::Zip(format!("failed to inspect ZIP entry {entry}: {e}"))
        })?;
        (
            info.encrypted(),
            info.compression(),
            info.size(),
            info.compressed_size(),
        )
    };

    if uncomp_size > MAX_ZIP_MEMBER_BYTES {
        return Err(WubaijiIoError::Zip(format!(
            "ZIP member {entry} exceeds max size ({uncomp_size} > {MAX_ZIP_MEMBER_BYTES})"
        )));
    }
    if uncomp_size > 1024 * 1024
        && (comp_size == 0 || (uncomp_size as f64 / comp_size as f64) > MAX_ZIP_RATIO)
    {
        return Err(WubaijiIoError::Zip(format!(
            "ZIP member {entry} compression ratio exceeds {MAX_ZIP_RATIO}x"
        )));
    }

    if !encrypted {
        let file = archive
            .by_index(idx)
            .map_err(|e| WubaijiIoError::Zip(format!("failed to open ZIP entry {entry}: {e}")))?;
        return read_zip_bounded(file, MAX_ZIP_MEMBER_BYTES, entry);
    }

    let keys = match keys {
        Some(k) => k,
        None => resolve_env_zipcrypto_keys(ENV_DEPENCE_ZIPCRYPTO_KEYS)?.ok_or_else(|| {
            WubaijiIoError::Zip(format!(
                "ZIP entry {entry} is ZipCrypto-encrypted; encrypted third-party archives require user-supplied credentials via {ENV_DEPENCE_ZIPCRYPTO_KEYS} (comma-separated k0,k1,k2 hex) or explicit keys"
            ))
        })?,
    };
    if method != CompressionMethod::Stored && method != CompressionMethod::Deflated {
        return Err(WubaijiIoError::Zip(format!(
            "unsupported encrypted compression method ({method:?}) for {entry}"
        )));
    }
    let raw_file = archive
        .by_index_raw(idx)
        .map_err(|e| WubaijiIoError::Zip(format!("failed to read raw encrypted {entry}: {e}")))?;
    let raw = read_zip_bounded(raw_file, MAX_ZIP_MEMBER_BYTES.saturating_add(12), entry)?;
    let plain = decrypt_zipcrypto_stored_entry(&raw, keys)?;
    if method == CompressionMethod::Deflated {
        let decoder = DeflateDecoder::new(Cursor::new(plain));
        return read_zip_bounded(decoder, MAX_ZIP_MEMBER_BYTES, entry);
    }
    Ok(plain)
}

fn read_zip_bounded<R: Read>(
    mut reader: R,
    max_bytes: u64,
    entry: &str,
) -> Result<Vec<u8>, WubaijiIoError> {
    let limit = max_bytes.saturating_add(1);
    let mut out = Vec::new();
    reader
        .by_ref()
        .take(limit)
        .read_to_end(&mut out)
        .map_err(|e| WubaijiIoError::Zip(format!("failed reading ZIP entry {entry}: {e}")))?;
    if out.len() as u64 > max_bytes {
        return Err(WubaijiIoError::Zip(format!(
            "ZIP entry {entry} exceeded bounded size ({max_bytes} bytes)"
        )));
    }
    Ok(out)
}

/// Map a DEPENCE `Feature TypeName` to a Wubaiji channel code (`import_depence.py`).
pub fn map_depence_feature_to_channel(feature: &str) -> Option<&'static str> {
    match feature {
        "TFeature_Red" => Some("R"),
        "TFeature_Green" => Some("G"),
        "TFeature_Blue" => Some("B"),
        "TFeature_White" => Some("W"),
        "TFeature_Dimmer" | "TFeature_Intensity" => Some("dimmer"),
        "TFeature_MotorPan" | "TFeature_MotorYaw" => Some("motor_x"),
        "TFeature_MotorTilt" => Some("motor_y"),
        "TFeature_MoveMotor" => Some("motor_z"),
        "TFeature_MotorPan_Fine" => Some("motor_x_fine"),
        "TFeature_MotorTilt_Fine" => Some("motor_y_fine"),
        "TFeature_PumpPower" | "TFeature_Pump" | "TFeature_PumpOn" | "TFeature_PumpOff" => {
            Some("pump")
        }
        "TFeature_Valve" | "TFeature_ValveClose" | "TFeature_ValveOpen" => Some("valve"),
        _ => None,
    }
}

/// Extracted `TFixture` object from `project.xml`.
#[derive(Debug, Clone, PartialEq)]
pub struct DepenceFixture {
    pub guid: String,
    pub name: String,
    pub parent_guid: String,
    pub pos_x: f64,
    pub pos_y: f64,
    pub pos_z: f64,
    pub rot_x: f64,
    pub rot_y: f64,
    pub rot_z: f64,
    pub is_aggregate: bool,
}

/// Extracted `<Feature>` inside a `<Source>`.
#[derive(Debug, Clone, PartialEq)]
pub struct DepenceFeature {
    pub type_name: String,
    pub text: String,
    pub min_value: f64,
    pub max_value: f64,
}

/// Extracted `<Source>` channel definition inside a `<Mode>`.
#[derive(Debug, Clone, PartialEq)]
pub struct DepenceSource {
    pub name: String,
    pub slot1: i32,
    pub slot2: i32,
    pub slot_type: String,
    pub parameter: i32,
    pub sub_fixture_id: i32,
    pub is_virtual: bool,
    pub dmx_home_value: i32,
    pub priority: i32,
    pub features: Vec<DepenceFeature>,
    pub linked_guids: Vec<String>,
}

/// Normalized DMX slot entry derived from a [`DepenceMode`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DepenceSlot {
    pub channel_type: String,
    pub source_name: String,
    pub feature: String,
    pub slot1: i32,
    pub default_value: i32,
    pub is_virtual: bool,
    pub is_fine: bool,
    pub parameter: i32,
}

/// Extracted `<Mode>` channel definition (majority-consistent per GUID).
#[derive(Debug, Clone, PartialEq)]
pub struct DepenceMode {
    pub guid: String,
    pub sources: Vec<DepenceSource>,
    pub slots: Vec<DepenceSlot>,
}

/// Extracted `<Patch>/<Items>/<x>` fixture DMX address binding.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DepencePatchItem {
    pub patch_name: String,
    pub fixture_guid: String,
    pub mode_guid: String,
    pub dmx_line: i32,
    pub dmx_chan: i32,
    pub is_patched: bool,
}

/// Extracted `V3D.TGroupFolder`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DepenceGroupFolder {
    pub guid: String,
    pub name: String,
    pub parent_guid: String,
    pub order: i32,
}

/// Extracted `TFixtureGroupItem` inside a `V3D.TSelectionGroup`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DepenceGroupItem {
    pub fixture_guid: String,
    pub sub_fixture_id: String,
    pub selection_index: i32,
}

/// Extracted `V3D.TSelectionGroup`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DepenceSelectionGroup {
    pub guid: String,
    pub name: String,
    pub folder_guid: String,
    pub order: i32,
    pub items: Vec<DepenceGroupItem>,
}

/// Extracted world-coordinate spline (`TSpline3D`, `TStarSpline`, `TCircleSpline`).
#[derive(Debug, Clone, PartialEq)]
pub struct DepenceSpline {
    pub guid: String,
    pub name: String,
    pub type_name: String,
    pub mode: String,
    pub star: bool,
    pub flip_z: bool,
    pub points: Vec<(f64, f64)>,
}

/// Extracted motor object (`TMotorObject` / `TMoveMotor`).
#[derive(Debug, Clone, PartialEq)]
pub struct DepenceMotor {
    pub guid: String,
    pub parent_guid: String,
    pub specified_object_guid: String,
    pub min_angle: f64,
    pub max_angle: f64,
}

/// Aggregated result of streaming a `.depence` `project.xml`.
#[derive(Debug, Clone, Default)]
pub struct DepenceProjectData {
    pub fixtures: Vec<DepenceFixture>,
    pub modes: HashMap<String, DepenceMode>,
    pub patch_items: Vec<DepencePatchItem>,
    pub group_folders: Vec<DepenceGroupFolder>,
    pub selection_groups: Vec<DepenceSelectionGroup>,
    pub splines: Vec<DepenceSpline>,
    pub motors: Vec<DepenceMotor>,
    pub patched_fixture_guids: HashSet<String>,
}

/// Parse `project.xml` directly from a `.depence` archive path on disk.
pub fn parse_depence_archive(
    archive_path: &Path,
    keys: Option<[u32; 3]>,
) -> Result<DepenceProjectData, WubaijiIoError> {
    let xml = read_depence_zip_entry(archive_path, "project.xml", keys)?;
    parse_depence_project_xml(&xml)
}

/// Parse `project.xml` directly from an in-memory `.depence` ZIP byte slice.
pub fn parse_depence_archive_bytes(
    archive_bytes: &[u8],
    keys: Option<[u32; 3]>,
) -> Result<DepenceProjectData, WubaijiIoError> {
    let xml = read_depence_zip_entry_bytes(archive_bytes, "project.xml", keys)?;
    parse_depence_project_xml(&xml)
}

/// Stream-parse a `.depence` `project.xml` byte payload with zero DOM allocation.
pub fn parse_depence_project_xml(xml_bytes: &[u8]) -> Result<DepenceProjectData, WubaijiIoError> {
    if xml_bytes.len() > MAX_DEPENCE_XML_BYTES {
        return Err(WubaijiIoError::Xml(format!(
            "XML payload exceeds limit ({} > {MAX_DEPENCE_XML_BYTES})",
            xml_bytes.len()
        )));
    }
    if contains_unsafe_dtd_or_entity(xml_bytes) {
        return Err(WubaijiIoError::Xml(
            "XML DTD/ENTITY declarations are forbidden".into(),
        ));
    }

    let mut reader = Reader::from_reader(xml_bytes);
    reader.config_mut().trim_text(false);

    let mut out = DepenceProjectData::default();
    let mut buf = Vec::new();
    let mut depth: usize = 0;

    // Context stack helpers for active enclosing elements.
    let mut cur_patch_name: Option<(usize, String)> = None;
    let mut in_items_depth: Option<usize> = None;
    let mut cur_group: Option<(usize, DepenceSelectionGroup)> = None;
    let mut in_group_items_depth: Option<usize> = None;
    let mut cur_spline: Option<(usize, SplineBuilder)> = None;
    let mut in_points_depth: Option<usize> = None;
    let mut cur_mode: Option<(usize, String, Vec<DepenceSource>)> = None;
    let mut cur_source: Option<(usize, DepenceSource)> = None;

    // Mode majority-vote map: mode_guid -> fingerprint -> (count, DepenceMode)
    let mut mode_votes: ModeVoteMap = HashMap::new();

    loop {
        match reader.read_event_into(&mut buf) {
            Ok(Event::Start(ref e)) => {
                depth += 1;
                handle_open_element(
                    e,
                    depth,
                    false,
                    &mut out,
                    &mut cur_patch_name,
                    &mut in_items_depth,
                    &mut cur_group,
                    &mut in_group_items_depth,
                    &mut cur_spline,
                    &mut in_points_depth,
                    &mut cur_mode,
                    &mut cur_source,
                    &mut mode_votes,
                );
            }
            Ok(Event::Empty(ref e)) => {
                let elem_depth = depth + 1;
                handle_open_element(
                    e,
                    elem_depth,
                    true,
                    &mut out,
                    &mut cur_patch_name,
                    &mut in_items_depth,
                    &mut cur_group,
                    &mut in_group_items_depth,
                    &mut cur_spline,
                    &mut in_points_depth,
                    &mut cur_mode,
                    &mut cur_source,
                    &mut mode_votes,
                );
            }
            Ok(Event::End(_)) => {
                if let Some((sd, _)) = cur_source.as_ref()
                    && *sd == depth
                    && let Some((_, src)) = cur_source.take()
                    && let Some((_, _, ref mut sources)) = cur_mode
                {
                    sources.push(src);
                }
                if let Some((md, _, _)) = cur_mode.as_ref()
                    && *md == depth
                    && let Some((_, guid, sources)) = cur_mode.take()
                {
                    record_mode_vote(&mut mode_votes, guid, sources);
                }
                if let Some(id) = in_items_depth
                    && id == depth
                {
                    in_items_depth = None;
                }
                if let Some((pd, _)) = cur_patch_name.as_ref()
                    && *pd == depth
                {
                    cur_patch_name = None;
                }
                if let Some(gid) = in_group_items_depth
                    && gid == depth
                {
                    in_group_items_depth = None;
                }
                if let Some((gd, _)) = cur_group.as_ref()
                    && *gd == depth
                    && let Some((_, grp)) = cur_group.take()
                {
                    out.selection_groups.push(grp);
                }
                if let Some(pd) = in_points_depth
                    && pd == depth
                {
                    in_points_depth = None;
                }
                if let Some((spd, _)) = cur_spline.as_ref()
                    && *spd == depth
                    && let Some((_, builder)) = cur_spline.take()
                    && let Some(sp) = builder.finish()
                {
                    out.splines.push(sp);
                }
                depth = depth.saturating_sub(1);
            }
            Ok(Event::Eof) => break,
            Err(e) => {
                return Err(WubaijiIoError::Xml(format!(
                    "malformed XML at byte {}: {e}",
                    reader.error_position()
                )));
            }
            _ => {}
        }
        buf.clear();
    }

    // Resolve majority-winning Mode variant per GUID and derive normalized DMX slot tables.
    for (guid, votes) in mode_votes {
        if let Some((_, best_sources)) = votes.into_values().max_by_key(|(cnt, _)| *cnt) {
            let slots = derive_mode_slots(&best_sources);
            out.modes.insert(
                guid.clone(),
                DepenceMode {
                    guid,
                    sources: best_sources,
                    slots,
                },
            );
        }
    }

    Ok(out)
}

#[allow(clippy::too_many_arguments)]
fn handle_open_element(
    e: &BytesStart<'_>,
    elem_depth: usize,
    is_empty: bool,
    out: &mut DepenceProjectData,
    cur_patch_name: &mut Option<(usize, String)>,
    in_items_depth: &mut Option<usize>,
    cur_group: &mut Option<(usize, DepenceSelectionGroup)>,
    in_group_items_depth: &mut Option<usize>,
    cur_spline: &mut Option<(usize, SplineBuilder)>,
    in_points_depth: &mut Option<usize>,
    cur_mode: &mut Option<(usize, String, Vec<DepenceSource>)>,
    cur_source: &mut Option<(usize, DepenceSource)>,
    mode_votes: &mut ModeVoteMap,
) {
    let tag_binding = e.local_name();
    let tag: &str = tag_binding.as_ref();

    match tag {
        "Object" => {
            let tn = attr_str(e, "TypeName").unwrap_or_default();
            if tn == "TFixture" {
                out.fixtures.push(DepenceFixture {
                    guid: attr_str(e, "GUID").unwrap_or_default(),
                    name: attr_str(e, "Name").unwrap_or_default(),
                    parent_guid: attr_str(e, "ParentObjectGUID").unwrap_or_default(),
                    pos_x: attr_f64(e, "PosX", 0.0),
                    pos_y: attr_f64(e, "PosY", 0.0),
                    pos_z: attr_f64(e, "PosZ", 0.0),
                    rot_x: attr_f64(e, "RotX", 0.0),
                    rot_y: attr_f64(e, "RotY", 0.0),
                    rot_z: attr_f64(e, "RotZ", 0.0),
                    is_aggregate: attr_bool(e, "IsAggregat"),
                });
            } else if tn == "TMotorObject" || tn == "TMoveMotor" {
                let guid = attr_str(e, "GUID").unwrap_or_default();
                let specified = attr_str(e, "SpecifiedObjectGUID").unwrap_or_default();
                if !guid.is_empty() && !specified.is_empty() {
                    out.motors.push(DepenceMotor {
                        guid,
                        parent_guid: attr_str(e, "ParentObjectGUID").unwrap_or_default(),
                        specified_object_guid: specified,
                        min_angle: attr_f64(e, "MinAngle", 0.0),
                        max_angle: attr_f64(e, "MaxAngle", 0.0),
                    });
                }
            } else if matches!(tn.as_str(), "TSpline3D" | "TStarSpline" | "TCircleSpline") {
                let builder = SplineBuilder::from_element(e, &tn);
                if is_empty {
                    if let Some(sp) = builder.finish() {
                        out.splines.push(sp);
                    }
                } else {
                    *cur_spline = Some((elem_depth, builder));
                }
            } else if let Some((_, ref mut src)) = *cur_source
                && let Some(linked) = attr_str(e, "LinkedGUID")
                && !linked.is_empty()
            {
                src.linked_guids.push(linked);
            }
        }
        "Points" => {
            if !is_empty && cur_spline.is_some() {
                *in_points_depth = Some(elem_depth);
            }
        }
        _ if in_points_depth.is_some() => {
            if let Some((_, ref mut builder)) = *cur_spline {
                let lx = attr_f64(e, "X", 0.0);
                let lz = attr_f64(e, "Z", 0.0);
                builder.raw_points.push((lx, lz));
            }
        }
        "Mode" => {
            let guid = attr_str(e, "GUID").unwrap_or_default();
            if !guid.is_empty() {
                if is_empty {
                    record_mode_vote(mode_votes, guid, Vec::new());
                } else {
                    *cur_mode = Some((elem_depth, guid, Vec::new()));
                }
            }
        }
        "Source" if cur_mode.is_some() => {
            let src = DepenceSource {
                name: attr_str(e, "Name").unwrap_or_default(),
                slot1: attr_i32(e, "Slot1", 0),
                slot2: attr_i32(e, "Slot2", 0),
                slot_type: attr_str(e, "SlotType").unwrap_or_default(),
                parameter: attr_i32(e, "Parameter", 0),
                sub_fixture_id: attr_i32(e, "SubFixtureID", 0),
                is_virtual: attr_bool(e, "IsVirtualSource"),
                dmx_home_value: 0,
                priority: 0,
                features: Vec::new(),
                linked_guids: Vec::new(),
            };
            if is_empty {
                if let Some((_, _, ref mut sources)) = *cur_mode {
                    sources.push(src);
                }
            } else {
                *cur_source = Some((elem_depth, src));
            }
        }
        "Feature" => {
            if let Some((_, ref mut src)) = *cur_source {
                let tn = attr_str(e, "TypeName").unwrap_or_default();
                if !tn.is_empty() && tn != "TFeature_RAW" {
                    src.features.push(DepenceFeature {
                        type_name: tn,
                        text: attr_str(e, "Text").unwrap_or_default(),
                        min_value: attr_f64(e, "Minimum_Value", 0.0),
                        max_value: attr_f64(e, "Maximum_Value", 0.0),
                    });
                }
            }
        }
        "ControlData" => {
            if let Some((_, ref mut src)) = *cur_source {
                src.dmx_home_value = attr_i32(e, "DMXHomeValue", 0);
                src.priority = attr_i32(e, "Priority", 0);
                if src.priority < 0 {
                    src.is_virtual = true;
                }
            }
        }
        "Patch" => {
            if !is_empty {
                let pname = attr_str(e, "PatchName").unwrap_or_default();
                *cur_patch_name = Some((elem_depth, pname));
            }
        }
        "Items" => {
            if !is_empty && cur_patch_name.is_some() {
                *in_items_depth = Some(elem_depth);
            }
        }
        "x" => {
            let fg = attr_str(e, "FixtureGUID").unwrap_or_default();
            let patched = attr_bool(e, "IsPatched");
            if !fg.is_empty() && patched {
                out.patched_fixture_guids.insert(fg.clone());
            }
            if let Some((_, ref pname)) = *cur_patch_name
                && in_items_depth.is_some()
                && !fg.is_empty()
            {
                out.patch_items.push(DepencePatchItem {
                    patch_name: pname.clone(),
                    fixture_guid: fg,
                    mode_guid: attr_str(e, "ModeGUID").unwrap_or_default(),
                    dmx_line: attr_i32(e, "dmxLine", 0),
                    dmx_chan: attr_i32(e, "dmxChan", 1),
                    is_patched: patched,
                });
            }
        }
        "Group" => {
            let tn = attr_str(e, "TypeName").unwrap_or_default();
            let guid = attr_str(e, "GUID").unwrap_or_default();
            let parent = attr_str(e, "ParentGUID")
                .unwrap_or_else(|| "00000000-0000-0000-0000-000000000000".into());
            let name = attr_str(e, "Name").unwrap_or_else(|| "?".into());
            let order = attr_i32(e, "Order", 0);
            if tn == "V3D.TGroupFolder" {
                out.group_folders.push(DepenceGroupFolder {
                    guid,
                    name,
                    parent_guid: parent,
                    order,
                });
            } else if tn == "V3D.TSelectionGroup" {
                let grp = DepenceSelectionGroup {
                    guid,
                    name,
                    folder_guid: parent,
                    order,
                    items: Vec::new(),
                };
                if is_empty {
                    out.selection_groups.push(grp);
                } else {
                    *cur_group = Some((elem_depth, grp));
                }
            }
        }
        "ITEMS" => {
            if !is_empty && cur_group.is_some() {
                *in_group_items_depth = Some(elem_depth);
            }
        }
        _ if in_group_items_depth.is_some() => {
            if let Some((_, ref mut grp)) = *cur_group
                && let Some(fg) = attr_str(e, "FixtureGUID")
                && !fg.is_empty()
            {
                grp.items.push(DepenceGroupItem {
                    fixture_guid: fg,
                    sub_fixture_id: attr_str(e, "SubFixtureID").unwrap_or_else(|| "0".into()),
                    selection_index: attr_i32(e, "SelectionIndex", 0),
                });
            }
        }
        _ => {}
    }
}

type ModeVoteMap = HashMap<String, HashMap<Vec<u8>, (usize, Vec<DepenceSource>)>>;

fn record_mode_vote(votes: &mut ModeVoteMap, guid: String, sources: Vec<DepenceSource>) {
    let mut rows: Vec<String> = sources
        .iter()
        .map(|s| format!("{}:{}:{}", s.slot1, s.name, s.is_virtual))
        .collect();
    rows.sort();
    let fp = rows.join("|").into_bytes();
    let entry = votes
        .entry(guid)
        .or_default()
        .entry(fp)
        .or_insert((0, sources));
    entry.0 += 1;
}

fn derive_mode_slots(sources: &[DepenceSource]) -> Vec<DepenceSlot> {
    let mut phys: Vec<DepenceSlot> = Vec::new();
    let mut virt: Vec<DepenceSlot> = Vec::new();

    for src in sources {
        let feature = src
            .features
            .first()
            .map(|f| f.type_name.as_str())
            .unwrap_or("");
        let mapped = map_depence_feature_to_channel(feature)
            .unwrap_or("")
            .to_owned();
        let slot = DepenceSlot {
            channel_type: mapped.clone(),
            source_name: src.name.clone(),
            feature: feature.to_owned(),
            slot1: src.slot1,
            default_value: src.dmx_home_value,
            is_virtual: src.is_virtual,
            is_fine: false,
            parameter: src.parameter,
        };
        if src.is_virtual {
            virt.push(slot);
        } else {
            phys.push(slot);
            if src.slot_type == "1" && src.slot2 == src.slot1 + 1 && src.slot1 > 0 {
                let fine_ct = match mapped.as_str() {
                    "motor_x" => "motor_x_fine",
                    "motor_y" => "motor_y_fine",
                    "motor_z" => "motor_z_fine",
                    _ => "",
                }
                .to_owned();
                phys.push(DepenceSlot {
                    channel_type: fine_ct,
                    source_name: format!("{} Fine", src.name),
                    feature: feature.to_owned(),
                    slot1: src.slot2,
                    default_value: 0,
                    is_virtual: false,
                    is_fine: true,
                    parameter: src.parameter,
                });
            }
        }
    }

    phys.sort_by_key(|s| s.slot1);

    let mut fn_idx = 0usize;
    for slot in &mut phys {
        if slot.channel_type.is_empty() && !slot.is_fine {
            fn_idx += 1;
            slot.channel_type = format!("function_{fn_idx}");
        }
    }

    let mut seen: HashMap<String, usize> = HashMap::new();
    for slot in &mut phys {
        if slot.is_fine || slot.channel_type.is_empty() {
            continue;
        }
        let ct = slot.channel_type.clone();
        let count = seen.entry(ct.clone()).or_insert(0);
        *count += 1;
        if *count > 1 {
            if ct == "motor_x"
                && (slot.source_name.to_ascii_lowercase().contains("yaw")
                    || slot.feature.to_ascii_lowercase().contains("yaw"))
            {
                let zc = seen.entry("motor_z".into()).or_insert(0);
                *zc += 1;
                slot.channel_type = if *zc == 1 {
                    "motor_z".into()
                } else {
                    format!("motor_z#{zc}")
                };
            } else {
                slot.channel_type = format!("{ct}#{}", *count);
            }
        }
    }

    // Bind 16-bit fine slots to their preceding coarse channel_type.
    let coarse_by_slot: HashMap<i32, String> = phys
        .iter()
        .filter(|s| !s.is_fine && !s.channel_type.is_empty())
        .map(|s| (s.slot1, s.channel_type.clone()))
        .collect();
    for slot in &mut phys {
        if slot.is_fine
            && let Some(parent_ct) = coarse_by_slot.get(&(slot.slot1 - 1))
        {
            slot.channel_type = format!("{parent_ct}_fine");
        }
    }

    phys.extend(virt);
    phys
}

struct SplineBuilder {
    guid: String,
    name: String,
    type_name: String,
    pos_x: f64,
    pos_z: f64,
    rot_x: f64,
    rot_y: f64,
    rot_z: f64,
    spline_mode: String,
    invert_direction: bool,
    point_count: i32,
    inner_radius: f64,
    outer_radius: f64,
    twist: f64,
    axis: i32,
    radius: f64,
    radius_y: f64,
    min_angle: f64,
    max_angle: f64,
    num_points: i32,
    raw_points: Vec<(f64, f64)>,
}

impl SplineBuilder {
    fn from_element(e: &BytesStart<'_>, type_name: &str) -> Self {
        let radius = attr_f64(e, "Radius", 0.0).max(0.0);
        Self {
            guid: attr_str(e, "GUID").unwrap_or_default(),
            name: attr_str(e, "Name").unwrap_or_else(|| "Spline".into()),
            type_name: type_name.to_owned(),
            pos_x: attr_f64(e, "PosX", 0.0),
            pos_z: attr_f64(e, "PosZ", 0.0),
            rot_x: attr_f64(e, "RotX", 0.0),
            rot_y: attr_f64(e, "RotY", 0.0),
            rot_z: attr_f64(e, "RotZ", 0.0),
            spline_mode: attr_str(e, "SplineMode").unwrap_or_else(|| "1".into()),
            invert_direction: attr_bool(e, "InvertDirection"),
            point_count: attr_i32(e, "PointCount", 5).max(2),
            inner_radius: attr_f64(e, "InnerRadius", 0.0).max(0.0),
            outer_radius: attr_f64(e, "OuterRadius", 0.0),
            twist: attr_f64(e, "Twist", 0.0) / 100.0,
            axis: attr_i32(e, "Axis", 1),
            radius,
            radius_y: attr_f64(e, "RadiusY", radius).max(0.0),
            min_angle: attr_f64(e, "MinAngle", 0.0),
            max_angle: attr_f64(e, "MaxAngle", 360.0),
            num_points: attr_i32(e, "NumPoints", 60).max(2),
            raw_points: Vec::new(),
        }
    }

    fn finish(self) -> Option<DepenceSpline> {
        match self.type_name.as_str() {
            "TSpline3D" => {
                let ry = self.rot_y.to_radians();
                let (sin_y, cos_y) = ry.sin_cos();
                let mut pts: Vec<(f64, f64)> = self
                    .raw_points
                    .into_iter()
                    .map(|(lx, lz)| {
                        (
                            self.pos_x + lx * cos_y + lz * sin_y,
                            self.pos_z - lx * sin_y + lz * cos_y,
                        )
                    })
                    .collect();
                if pts.len() < 2 {
                    return None;
                }
                if self.invert_direction {
                    pts.reverse();
                }
                let flip_z = ((self.rot_x.rem_euclid(360.0)) - 180.0).abs() < 1e-6
                    && self.rot_y.abs() < 1e-6
                    && self.rot_z.abs() < 1e-6;
                let mode = if self.spline_mode == "0" {
                    "linear"
                } else {
                    "cubic"
                }
                .to_owned();
                Some(DepenceSpline {
                    guid: self.guid,
                    name: self.name,
                    type_name: self.type_name,
                    mode,
                    star: false,
                    flip_z,
                    points: pts,
                })
            }
            "TStarSpline" => {
                let n = self.point_count as usize;
                let ri = self.inner_radius;
                let ro = self.outer_radius.max(ri);
                let mut pts = Vec::with_capacity(2 * n + 1);
                for i in 0..(2 * n) {
                    let a = std::f64::consts::PI * (i as f64) / (n as f64);
                    let (mut x, mut z) = if i % 2 == 0 {
                        (a.sin() * ro, a.cos() * ro)
                    } else {
                        ((a + self.twist).sin() * ri, (a + self.twist).cos() * ri)
                    };
                    if self.axis == 0 {
                        z = x;
                        x = 0.0;
                    } else if self.axis == 2 {
                        z = 0.0;
                    }
                    pts.push((self.pos_x + x, self.pos_z + z));
                }
                if let Some(&first) = pts.first() {
                    pts.push(first);
                }
                Some(DepenceSpline {
                    guid: self.guid,
                    name: self.name,
                    type_name: self.type_name,
                    mode: "linear".into(),
                    star: true,
                    flip_z: false,
                    points: pts,
                })
            }
            "TCircleSpline" => {
                let n_arc = (self.num_points - 1).max(1) as usize;
                let denom = (n_arc.saturating_sub(1)).max(1) as f64;
                let mut pts = Vec::with_capacity(n_arc + 1);
                for i in 0..n_arc {
                    let ang = (self.min_angle
                        + (i as f64) * (self.max_angle - self.min_angle) / denom)
                        .to_radians();
                    let (mut x, mut z) = (ang.sin() * self.radius, ang.cos() * self.radius_y);
                    if self.axis == 0 {
                        z = x;
                        x = 0.0;
                    } else if self.axis == 2 {
                        z = 0.0;
                    }
                    pts.push((self.pos_x + x, self.pos_z + z));
                }
                if self.max_angle - self.min_angle >= 359.999
                    && let Some(&first) = pts.first()
                {
                    pts.push(first);
                }
                if pts.len() < 2 {
                    return None;
                }
                let mode = if self.spline_mode == "0" {
                    "linear"
                } else {
                    "cubic"
                }
                .to_owned();
                Some(DepenceSpline {
                    guid: self.guid,
                    name: self.name,
                    type_name: self.type_name,
                    mode,
                    star: true,
                    flip_z: false,
                    points: pts,
                })
            }
            _ => None,
        }
    }
}

fn contains_unsafe_dtd_or_entity(bytes: &[u8]) -> bool {
    let scan_len = bytes.len().min(64 * 1024);
    let head = String::from_utf8_lossy(&bytes[..scan_len]).to_ascii_uppercase();
    head.contains("<!DOCTYPE") || head.contains("<!ENTITY")
}

fn attr_str(e: &BytesStart<'_>, key: &str) -> Option<String> {
    for attr in e.attributes().flatten() {
        let local = attr.key.local_name();
        if local.as_ref() == key {
            return Some(attr.value.into_owned());
        }
    }
    None
}

fn attr_f64(e: &BytesStart<'_>, key: &str, default: f64) -> f64 {
    let Some(raw) = attr_str(e, key) else {
        return default;
    };
    match raw.trim().parse::<f64>() {
        Ok(v) if v.is_finite() => v,
        _ => default,
    }
}

fn attr_i32(e: &BytesStart<'_>, key: &str, default: i32) -> i32 {
    let Some(raw) = attr_str(e, key) else {
        return default;
    };
    let trimmed = raw.trim();
    if let Ok(v) = trimmed.parse::<i32>() {
        return v;
    }
    match trimmed.parse::<f64>() {
        Ok(v) if v.is_finite() && v >= f64::from(i32::MIN) && v <= f64::from(i32::MAX) => v as i32,
        _ => default,
    }
}

fn attr_bool(e: &BytesStart<'_>, key: &str) -> bool {
    attr_str(e, key)
        .is_some_and(|v| matches!(v.trim().to_ascii_lowercase().as_str(), "true" | "1" | "yes"))
}
