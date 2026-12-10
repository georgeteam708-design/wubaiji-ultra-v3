//! Compact DMX frame-batch codec (v3 Zstd + v2 Zlib + legacy base64/MsgPack FrameBlock parity).
//!
//! Zero panics on corrupt, truncated, or zip-bomb payloads: all lengths are checked with
//! saturating/checked arithmetic and decompression reads are strictly bounded.

use std::io::{Cursor, Read, Write};

use base64::{Engine as _, engine::general_purpose::STANDARD as BASE64_STD};
use flate2::{Compression, read::ZlibDecoder, write::ZlibEncoder};
use rmpv::Value;

use crate::error::WubaijiIoError;

/// Exact byte length of one DMX-512 universe frame.
pub const DMX_FRAME_BYTES: usize = 512;

/// Maximum frames accepted in a single blob (512 MiB of DMX payload).
pub const MAX_BLOB_FRAMES: usize = 1_048_576;

const HEADER_MAGIC: &[u8; 4] = b"WBFB";
const HEADER_VERSION: u8 = 3;
const HEADER_SIZE: usize = 24;
const CODEC_ID_ZSTD: u8 = 1;
const CODEC_ID_ZLIB: u8 = 2;

/// Supported frame-blob compression codecs.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FrameCodec {
    /// Zstandard with the fixed 1536-byte DMX raw-content dictionary (v3 default).
    Zstd,
    /// Zlib deflate (v2 backward compatibility).
    Zlib,
}

impl FrameCodec {
    /// Parse a codec name (`"zstd"` or `"zlib"`, case-insensitive).
    pub fn from_name(name: &str) -> Result<Self, WubaijiIoError> {
        match name.trim().to_ascii_lowercase().as_str() {
            "zstd" => Ok(Self::Zstd),
            "zlib" => Ok(Self::Zlib),
            other => Err(WubaijiIoError::InvalidInput(format!(
                "unsupported frame_blob codec: {other:?}"
            ))),
        }
    }

    /// Canonical lowercase codec name.
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Zstd => "zstd",
            Self::Zlib => "zlib",
        }
    }
}

/// Decoded output from [`unpack_frames_blob`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UnpackedFramesBlob {
    /// Per-frame universe IDs (length `N`).
    pub universes: Vec<u32>,
    /// Little-endian IEEE-754 `f64` timestamps (`N * 8` bytes).
    pub timestamps_f64: Vec<u8>,
    /// Concatenated 512-byte DMX frames (`N * 512` bytes).
    pub frames_concat_512b: Vec<u8>,
    /// Codec used to encode the blob.
    pub codec: FrameCodec,
}

/// Decoded legacy v2 MsgPack/Base64 `FrameBlock` matching `src/core/frame_blob_codec.py`.
#[derive(Debug, Clone, PartialEq)]
pub struct LegacyFrameBlock {
    /// Concatenated 512-byte DMX frames (`N * 512` bytes).
    pub data: Vec<u8>,
    /// Per-frame indexes into the outer `unis` table.
    pub indexes: Vec<u32>,
    /// Optional per-frame timestamps (`None` when uniform timing is stored externally).
    pub timestamps: Option<Vec<f64>>,
}

/// Build the fixed 1536-byte raw-content Zstd dictionary matching `frame_blob_codec.py`.
pub fn dmx_zstd_dictionary() -> Vec<u8> {
    let mut dict = Vec::with_capacity(DMX_FRAME_BYTES * 3);
    dict.resize(DMX_FRAME_BYTES, 0u8);
    dict.resize(DMX_FRAME_BYTES * 2, 0xFFu8);
    for _ in 0..2 {
        for b in 0u8..=255 {
            dict.push(b);
        }
    }
    dict
}

/// Pack `(universes, timestamps_f64, frames_concat_512b)` into a self-validating binary blob.
pub fn pack_frames_blob(
    universes: &[u32],
    timestamps_f64: &[u8],
    frames_concat_512b: &[u8],
    codec: FrameCodec,
    level: i32,
) -> Result<Vec<u8>, WubaijiIoError> {
    if timestamps_f64.len() % 8 != 0 {
        return Err(WubaijiIoError::InvalidInput(format!(
            "timestamps_f64 byte length ({}) must be a multiple of 8",
            timestamps_f64.len()
        )));
    }
    if frames_concat_512b.len() % DMX_FRAME_BYTES != 0 {
        return Err(WubaijiIoError::InvalidInput(format!(
            "frames_concat_512b byte length ({}) must be a multiple of {DMX_FRAME_BYTES}",
            frames_concat_512b.len()
        )));
    }
    let frame_count = frames_concat_512b.len() / DMX_FRAME_BYTES;
    if frame_count > MAX_BLOB_FRAMES {
        return Err(WubaijiIoError::InvalidInput(format!(
            "frame_count ({frame_count}) exceeds MAX_BLOB_FRAMES ({MAX_BLOB_FRAMES})"
        )));
    }
    if universes.len() != frame_count {
        return Err(WubaijiIoError::InvalidInput(format!(
            "universes len ({}) does not match frame count ({frame_count})",
            universes.len()
        )));
    }
    if timestamps_f64.len() != frame_count * 8 {
        return Err(WubaijiIoError::InvalidInput(format!(
            "timestamps_f64 count ({}) does not match frame count ({frame_count})",
            timestamps_f64.len() / 8
        )));
    }

    let raw_len = frame_count
        .checked_mul(4 + 8 + DMX_FRAME_BYTES)
        .ok_or_else(|| WubaijiIoError::InvalidInput("frame payload size overflow".into()))?;
    let mut raw = Vec::with_capacity(raw_len);
    for &u in universes {
        raw.extend_from_slice(&u.to_le_bytes());
    }
    raw.extend_from_slice(timestamps_f64);
    raw.extend_from_slice(frames_concat_512b);

    let crc = crc32fast::hash(&raw);
    let compressed = match codec {
        FrameCodec::Zstd => compress_zstd_with_dict(&raw, level)?,
        FrameCodec::Zlib => compress_zlib(&raw, level)?,
    };

    let codec_id = match codec {
        FrameCodec::Zstd => CODEC_ID_ZSTD,
        FrameCodec::Zlib => CODEC_ID_ZLIB,
    };

    let mut out = Vec::with_capacity(HEADER_SIZE + compressed.len());
    out.extend_from_slice(HEADER_MAGIC);
    out.push(HEADER_VERSION);
    out.push(codec_id);
    out.extend_from_slice(&0u16.to_le_bytes());
    out.extend_from_slice(&(frame_count as u32).to_le_bytes());
    out.extend_from_slice(&(raw_len as u64).to_le_bytes());
    out.extend_from_slice(&crc.to_le_bytes());
    out.extend_from_slice(&compressed);
    Ok(out)
}

/// Convenience wrapper accepting `"zstd"` or `"zlib"` codec name.
pub fn pack_frames_blob_named(
    universes: &[u32],
    timestamps_f64: &[u8],
    frames_concat_512b: &[u8],
    codec: &str,
    level: i32,
) -> Result<Vec<u8>, WubaijiIoError> {
    let parsed = FrameCodec::from_name(codec)?;
    pack_frames_blob(universes, timestamps_f64, frames_concat_512b, parsed, level)
}

/// Unpack and integrity-verify a blob produced by [`pack_frames_blob`].
pub fn unpack_frames_blob(blob: &[u8]) -> Result<UnpackedFramesBlob, WubaijiIoError> {
    if blob.len() < HEADER_SIZE {
        return Err(WubaijiIoError::CorruptData(format!(
            "truncated frame blob header: {} < {HEADER_SIZE}",
            blob.len()
        )));
    }
    if &blob[0..4] != HEADER_MAGIC {
        return Err(WubaijiIoError::CorruptData(
            "invalid frame blob magic".into(),
        ));
    }
    let version = blob[4];
    if version != HEADER_VERSION {
        return Err(WubaijiIoError::CorruptData(format!(
            "unsupported frame blob version: {version}"
        )));
    }
    let codec = match blob[5] {
        CODEC_ID_ZSTD => FrameCodec::Zstd,
        CODEC_ID_ZLIB => FrameCodec::Zlib,
        other => {
            return Err(WubaijiIoError::CorruptData(format!(
                "unknown frame blob codec id: {other}"
            )));
        }
    };

    let frame_count = u32::from_le_bytes([blob[8], blob[9], blob[10], blob[11]]) as usize;
    if frame_count > MAX_BLOB_FRAMES {
        return Err(WubaijiIoError::CorruptData(format!(
            "frame_count ({frame_count}) exceeds safety limit"
        )));
    }
    let expected_len = frame_count
        .checked_mul(4 + 8 + DMX_FRAME_BYTES)
        .ok_or_else(|| WubaijiIoError::CorruptData("frame payload length overflow".into()))?;
    let declared_len = u64::from_le_bytes([
        blob[12], blob[13], blob[14], blob[15], blob[16], blob[17], blob[18], blob[19],
    ]);
    if declared_len != expected_len as u64 {
        return Err(WubaijiIoError::CorruptData(format!(
            "declared payload length ({declared_len}) != expected ({expected_len})"
        )));
    }
    let expected_crc = u32::from_le_bytes([blob[20], blob[21], blob[22], blob[23]]);
    let compressed = &blob[HEADER_SIZE..];

    let raw = match codec {
        FrameCodec::Zstd => decompress_zstd_bounded(compressed, expected_len)?,
        FrameCodec::Zlib => decompress_zlib_bounded(compressed, expected_len)?,
    };

    if raw.len() != expected_len {
        return Err(WubaijiIoError::CorruptData(format!(
            "decompressed length ({}) != expected ({expected_len})",
            raw.len()
        )));
    }
    if crc32fast::hash(&raw) != expected_crc {
        return Err(WubaijiIoError::CorruptData(
            "frame blob CRC32 mismatch".into(),
        ));
    }

    let u_bytes = frame_count * 4;
    let ts_bytes = frame_count * 8;
    let (u_slice, rest) = raw.split_at(u_bytes);
    let (ts_slice, frames_slice) = rest.split_at(ts_bytes);

    let mut universes = Vec::with_capacity(frame_count);
    for chunk in u_slice.chunks_exact(4) {
        universes.push(u32::from_le_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]));
    }

    Ok(UnpackedFramesBlob {
        universes,
        timestamps_f64: ts_slice.to_vec(),
        frames_concat_512b: frames_slice.to_vec(),
        codec,
    })
}

/// Encode a legacy v2 MsgPack/Zstd/Base64 `FrameBlock` matching `src/core/frame_blob_codec.py`.
pub fn encode_legacy_frame_block_b64(
    frames_concat_512b: &[u8],
    indexes: &[u32],
    timestamps: Option<&[f64]>,
    level: i32,
) -> Result<String, WubaijiIoError> {
    if frames_concat_512b.len() % DMX_FRAME_BYTES != 0 {
        return Err(WubaijiIoError::InvalidInput(format!(
            "frames_concat_512b length ({}) must be a multiple of {DMX_FRAME_BYTES}",
            frames_concat_512b.len()
        )));
    }
    let count = frames_concat_512b.len() / DMX_FRAME_BYTES;
    if indexes.len() != count {
        return Err(WubaijiIoError::InvalidInput(format!(
            "indexes length ({}) != frame count ({count})",
            indexes.len()
        )));
    }
    if let Some(ts) = timestamps
        && ts.len() != count
    {
        return Err(WubaijiIoError::InvalidInput(format!(
            "timestamps length ({}) != frame count ({count})",
            ts.len()
        )));
    }

    let idx_val = Value::Array(indexes.iter().map(|&i| Value::from(i)).collect());
    let ts_val = match timestamps {
        Some(ts) => Value::Array(ts.iter().map(|&t| Value::from(t)).collect()),
        None => Value::Nil,
    };
    let block_val = Value::Array(vec![
        Value::Binary(frames_concat_512b.to_vec()),
        idx_val,
        ts_val,
    ]);
    let mut packed = Vec::new();
    rmpv::encode::write_value(&mut packed, &block_val)
        .map_err(|e| WubaijiIoError::Codec(format!("msgpack encode failed: {e}")))?;
    let compressed = compress_zstd_with_dict(&packed, level)?;
    Ok(BASE64_STD.encode(&compressed))
}

/// Decode and strictly validate a legacy v2 MsgPack/Zstd/Base64 `FrameBlock`.
pub fn decode_legacy_frame_block_b64(
    encoded: &str,
    expected_count: usize,
) -> Result<LegacyFrameBlock, WubaijiIoError> {
    if expected_count > MAX_BLOB_FRAMES {
        return Err(WubaijiIoError::InvalidInput(format!(
            "expected_count ({expected_count}) exceeds MAX_BLOB_FRAMES"
        )));
    }
    let compressed = BASE64_STD
        .decode(encoded.as_bytes())
        .map_err(|e| WubaijiIoError::CorruptData(format!("invalid base64 frame block: {e}")))?;

    // Match frame_blob_codec.py upper bound: count * (512 + 14) + 32.
    let max_size = expected_count
        .saturating_mul(DMX_FRAME_BYTES + 14)
        .saturating_add(32);
    let raw = decompress_zstd_bounded(&compressed, max_size)?;
    let mut cursor = Cursor::new(raw.as_slice());
    let val = rmpv::decode::read_value(&mut cursor)
        .map_err(|e| WubaijiIoError::CorruptData(format!("invalid msgpack FrameBlock: {e}")))?;
    if cursor.position() as usize != raw.len() {
        return Err(WubaijiIoError::CorruptData(
            "trailing bytes after msgpack FrameBlock".into(),
        ));
    }

    let arr = match val {
        Value::Array(items) if items.len() == 3 => items,
        _ => {
            return Err(WubaijiIoError::CorruptData(
                "FrameBlock must be a 3-element msgpack array".into(),
            ));
        }
    };

    let mut iter = arr.into_iter();
    let data = match iter.next() {
        Some(Value::Binary(b)) => b,
        _ => {
            return Err(WubaijiIoError::CorruptData(
                "FrameBlock[0] must be binary data".into(),
            ));
        }
    };
    if data.len() != expected_count * DMX_FRAME_BYTES {
        return Err(WubaijiIoError::CorruptData(format!(
            "FrameBlock data length ({}) != expected ({})",
            data.len(),
            expected_count * DMX_FRAME_BYTES
        )));
    }

    let idx_arr = match iter.next() {
        Some(Value::Array(a)) => a,
        _ => {
            return Err(WubaijiIoError::CorruptData(
                "FrameBlock[1] must be index array".into(),
            ));
        }
    };
    if idx_arr.len() != expected_count {
        return Err(WubaijiIoError::CorruptData(format!(
            "FrameBlock indexes length ({}) != expected ({expected_count})",
            idx_arr.len()
        )));
    }
    let mut indexes = Vec::with_capacity(expected_count);
    for item in idx_arr {
        let idx = item
            .as_u64()
            .and_then(|v| u32::try_from(v).ok())
            .ok_or_else(|| {
                WubaijiIoError::CorruptData("invalid universe index in FrameBlock".into())
            })?;
        indexes.push(idx);
    }

    let timestamps = match iter.next() {
        Some(Value::Nil) => None,
        Some(Value::Array(ts_arr)) => {
            if ts_arr.len() != expected_count {
                return Err(WubaijiIoError::CorruptData(format!(
                    "FrameBlock timestamps length ({}) != expected ({expected_count})",
                    ts_arr.len()
                )));
            }
            let mut ts = Vec::with_capacity(expected_count);
            for item in ts_arr {
                let f = item
                    .as_f64()
                    .ok_or_else(|| WubaijiIoError::CorruptData("non-numeric timestamp".into()))?;
                ts.push(f);
            }
            Some(ts)
        }
        _ => {
            return Err(WubaijiIoError::CorruptData(
                "FrameBlock[2] must be nil or timestamp array".into(),
            ));
        }
    };

    Ok(LegacyFrameBlock {
        data,
        indexes,
        timestamps,
    })
}

/// Encode legacy v1 zlib+base64 raw frame body (`frame_blob.py` backward compat).
pub fn encode_legacy_v1_zlib_b64(
    frames_concat_512b: &[u8],
    level: i32,
) -> Result<String, WubaijiIoError> {
    if frames_concat_512b.len() % DMX_FRAME_BYTES != 0 {
        return Err(WubaijiIoError::InvalidInput(format!(
            "frames_concat_512b length ({}) must be a multiple of {DMX_FRAME_BYTES}",
            frames_concat_512b.len()
        )));
    }
    let compressed = compress_zlib(frames_concat_512b, level)?;
    Ok(BASE64_STD.encode(&compressed))
}

/// Decode legacy v1 zlib+base64 raw frame body (`frame_blob.py` backward compat).
pub fn decode_legacy_v1_zlib_b64(
    encoded: &str,
    expected_count: usize,
) -> Result<Vec<u8>, WubaijiIoError> {
    if expected_count > MAX_BLOB_FRAMES {
        return Err(WubaijiIoError::InvalidInput(format!(
            "expected_count ({expected_count}) exceeds MAX_BLOB_FRAMES"
        )));
    }
    let compressed = BASE64_STD
        .decode(encoded.as_bytes())
        .map_err(|e| WubaijiIoError::CorruptData(format!("invalid base64 v1 blob: {e}")))?;
    let expected_bytes = expected_count * DMX_FRAME_BYTES;
    let data = decompress_zlib_bounded(&compressed, expected_bytes)?;
    if data.len() != expected_bytes {
        return Err(WubaijiIoError::CorruptData(format!(
            "v1 blob byte length ({}) != expected ({expected_bytes})",
            data.len()
        )));
    }
    Ok(data)
}

fn compress_zstd_with_dict(raw: &[u8], level: i32) -> Result<Vec<u8>, WubaijiIoError> {
    let dict = dmx_zstd_dictionary();
    let clamped = level.clamp(1, 22);
    let mut encoder = zstd::stream::write::Encoder::with_dictionary(Vec::new(), clamped, &dict)
        .map_err(|e| WubaijiIoError::Codec(format!("zstd encoder init failed: {e}")))?;
    encoder
        .include_checksum(true)
        .map_err(|e| WubaijiIoError::Codec(format!("zstd checksum init failed: {e}")))?;
    encoder
        .set_pledged_src_size(Some(raw.len() as u64))
        .map_err(|e| WubaijiIoError::Codec(format!("zstd pledged size failed: {e}")))?;
    encoder
        .write_all(raw)
        .map_err(|e| WubaijiIoError::Codec(format!("zstd write failed: {e}")))?;
    encoder
        .finish()
        .map_err(|e| WubaijiIoError::Codec(format!("zstd finish failed: {e}")))
}

fn decompress_zstd_bounded(compressed: &[u8], max_bytes: usize) -> Result<Vec<u8>, WubaijiIoError> {
    let dict = dmx_zstd_dictionary();
    let decoder = zstd::stream::read::Decoder::with_dictionary(Cursor::new(compressed), &dict)
        .map_err(|e| WubaijiIoError::CorruptData(format!("zstd decoder init failed: {e}")))?;
    read_bounded(decoder, max_bytes, "zstd")
}

fn compress_zlib(raw: &[u8], level: i32) -> Result<Vec<u8>, WubaijiIoError> {
    let lvl = level.clamp(0, 9) as u32;
    let mut encoder = ZlibEncoder::new(Vec::new(), Compression::new(lvl));
    encoder
        .write_all(raw)
        .map_err(|e| WubaijiIoError::Codec(format!("zlib write failed: {e}")))?;
    encoder
        .finish()
        .map_err(|e| WubaijiIoError::Codec(format!("zlib finish failed: {e}")))
}

fn decompress_zlib_bounded(compressed: &[u8], max_bytes: usize) -> Result<Vec<u8>, WubaijiIoError> {
    let decoder = ZlibDecoder::new(Cursor::new(compressed));
    read_bounded(decoder, max_bytes, "zlib")
}

fn read_bounded<R: Read>(
    mut reader: R,
    max_bytes: usize,
    label: &str,
) -> Result<Vec<u8>, WubaijiIoError> {
    let limit = max_bytes.saturating_add(1) as u64;
    let mut out = Vec::with_capacity(max_bytes.min(64 * 1024));
    reader
        .by_ref()
        .take(limit)
        .read_to_end(&mut out)
        .map_err(|e| WubaijiIoError::CorruptData(format!("{label} decompress failed: {e}")))?;
    if out.len() > max_bytes {
        return Err(WubaijiIoError::CorruptData(format!(
            "{label} decompressed output exceeds safety limit ({max_bytes} bytes)"
        )));
    }
    Ok(out)
}
