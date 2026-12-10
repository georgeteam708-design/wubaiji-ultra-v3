//! Byte-exact wire packet encoders and decoders for Art-Net 4, ANSI E1.31 sACN,
//! and Pangolin BEYOND SNTC (UDP 8405).

use std::net::Ipv4Addr;

use crate::DMX_CHANNELS;
use crate::error::DmxError;

/// Standard Art-Net 4 UDP port.
pub const ARTNET_PORT: u16 = 6454;
/// Fixed 8-byte Art-Net header signature (`"Art-Net\0"`).
pub const ARTNET_HEADER: [u8; 8] = *b"Art-Net\0";
/// Art-Net OpPoll opcode (`0x2000`, serialized little-endian).
pub const ARTNET_OPCODE_POLL: u16 = 0x2000;
/// Art-Net OpPollReply opcode (`0x2100`, serialized little-endian).
pub const ARTNET_OPCODE_POLL_REPLY: u16 = 0x2100;
/// Art-Net OpDmx / OpOutput opcode (`0x5000`, serialized little-endian).
pub const ARTNET_OPCODE_DMX: u16 = 0x5000;
/// Art-Net OpTimeCode opcode (`0x9700`, serialized little-endian).
pub const ARTNET_OPCODE_TIMECODE: u16 = 0x9700;
/// Art-Net 4 protocol revision (`14`, serialized big-endian).
pub const ARTNET_PROTOCOL_VERSION: u16 = 14;
/// Fixed header size for Art-Net OpDmx packets.
pub const ARTNET_DMX_HEADER_LEN: usize = 18;
/// Full 512-slot Art-Net OpDmx packet byte length (`18 + 512 = 530`).
pub const ARTNET_DMX_PACKET_LEN: usize = ARTNET_DMX_HEADER_LEN + DMX_CHANNELS;
/// Fixed Art-Net OpPoll packet byte length.
pub const ARTNET_POLL_PACKET_LEN: usize = 14;
/// Maximum 1-based Art-Net 4 universe index (`32768` -> 15-bit `0x7FFF`).
pub const ARTNET_MAX_UNIVERSE_1BASED: u16 = 32_768;

/// Standard ANSI E1.31 sACN UDP port.
pub const SACN_PORT: u16 = 5568;
/// Minimum valid ANSI E1.31 universe (1-based).
pub const SACN_MIN_UNIVERSE: u16 = 1;
/// Maximum valid ANSI E1.31 universe (1-based).
pub const SACN_MAX_UNIVERSE: u16 = 63_999;
/// Fixed ANSI E1.31 header length preceding the 512 DMX slot bytes.
pub const SACN_DMX_HEADER_LEN: usize = 126;
/// Full 512-slot ANSI E1.31 sACN packet byte length (`126 + 512 = 638`).
pub const SACN_DMX_PACKET_LEN: usize = SACN_DMX_HEADER_LEN + DMX_CHANNELS;
/// Byte offset of the 8-bit sequence field inside a 638-byte sACN frame.
pub const SACN_SEQUENCE_OFFSET: usize = 111;
/// Default sACN source name field matching `RUST_CORE_SPEC.md`.
pub const SACN_DEFAULT_SOURCE_NAME: &str = "Wubaiji ULTRA";
/// Default sACN priority (`100`).
pub const SACN_DEFAULT_PRIORITY: u8 = 100;
/// ANSI E1.31-2018 §6.7.2 stale sequence rejection window width.
pub const SACN_SEQ_STALE_WINDOW: i8 = 20;

const ACN_PACKET_ID: [u8; 12] = *b"ASC-E1.17\0\0\0";

/// Standard Pangolin BEYOND SNTC UDP port.
pub const SNTC_PORT: u16 = 8405;
/// Fixed SNTC datagram length (`16` bytes).
pub const SNTC_PACKET_LEN: usize = 16;
/// Fixed 4-byte SNTC magic header.
pub const SNTC_MAGIC: [u8; 4] = *b"SNTC";
/// Default 4-byte ASCII sender tag emitted by [`encode_beyond_sntc`].
pub const SNTC_DEFAULT_SENDER_ID: [u8; 4] = *b"WBJ3";

/// Transport status byte encoded at offset `9` of a 16-byte SNTC frame.
#[repr(u8)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum SntcClockState {
    /// Transport stopped (`0`).
    Stop = 0,
    /// Transport playing (`1`).
    Play = 1,
    /// Discrete seek / jump (`2`).
    Jump = 2,
}

impl TryFrom<u8> for SntcClockState {
    type Error = DmxError;

    fn try_from(value: u8) -> Result<Self, Self::Error> {
        match value {
            0 => Ok(Self::Stop),
            1 => Ok(Self::Play),
            2 => Ok(Self::Jump),
            other => Err(DmxError::InvalidArgument(format!(
                "invalid SNTC wire state byte: {other}"
            ))),
        }
    }
}

/// Decoded 16-byte SNTC timecode packet matching `ce_sntc_decode_v1`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SntcPacket {
    /// Nominal integer frames per second (`1..=255`).
    pub fps: u8,
    /// Hour component (`0..=23`).
    pub hour: u8,
    /// Minute component (`0..=59`).
    pub minute: u8,
    /// Second component (`0..=59`).
    pub second: u8,
    /// Frame component (`0..fps`).
    pub frame: u8,
    /// Wire transport state.
    pub state: SntcClockState,
    /// Lossless 4-byte sender identifier.
    pub sender_id: [u8; 4],
    /// Decoded position in seconds (integer rate, non-drop-frame).
    pub position_seconds: f64,
}

/// Advance an Art-Net OpDmx per-universe sequence byte across `1..=255` (never returning `0`).
#[inline]
#[must_use]
pub const fn next_artnet_sequence(current: u8) -> u8 {
    (current % 255) + 1
}

/// Advance an ANSI E1.31 sACN sequence byte wrapping modulo 256 (`0..=255`).
#[inline]
#[must_use]
pub const fn next_sacn_sequence(current: u8) -> u8 {
    current.wrapping_add(1)
}

/// Return `true` if `seq` is stale/duplicate relative to `last` per E1.31-2018 §6.7.2.
///
/// Uses signed 8-bit modular subtraction so rollovers across `255 -> 0` are handled strictly:
/// `diff` in `(-20, 0]` is rejected as stale.
#[inline]
#[must_use]
pub const fn is_stale_sacn_sequence(last: u8, seq: u8) -> bool {
    let diff = seq.wrapping_sub(last) as i8;
    diff > -SACN_SEQ_STALE_WINDOW && diff <= 0
}

/// Write a byte-exact 530-byte Art-Net 4 OpDmx (`0x5000`) frame directly into `out`.
///
/// Converts `universe_1based` (`1..=32768`) to Art-Net's 0-based 15-bit port address (`u - 1`)
/// and writes big-endian payload length `512` (`[0x02, 0x00]`).
pub fn encode_artnet_dmx_into(
    universe_1based: u16,
    data_512: &[u8; DMX_CHANNELS],
    sequence: u8,
    out: &mut [u8; ARTNET_DMX_PACKET_LEN],
) -> Result<(), DmxError> {
    if universe_1based == 0 || universe_1based > ARTNET_MAX_UNIVERSE_1BASED {
        return Err(DmxError::InvalidArgument(format!(
            "Art-Net 1-based universe must be in 1..={ARTNET_MAX_UNIVERSE_1BASED}, got {universe_1based}"
        )));
    }
    let uni_0based = (universe_1based - 1) & 0x7FFF;
    out[0..8].copy_from_slice(&ARTNET_HEADER);
    out[8..10].copy_from_slice(&ARTNET_OPCODE_DMX.to_le_bytes());
    out[10..12].copy_from_slice(&ARTNET_PROTOCOL_VERSION.to_be_bytes());
    out[12] = sequence;
    out[13] = 0x00;
    out[14..16].copy_from_slice(&uni_0based.to_le_bytes());
    out[16..18].copy_from_slice(&(DMX_CHANNELS as u16).to_be_bytes());
    out[18..ARTNET_DMX_PACKET_LEN].copy_from_slice(data_512);
    Ok(())
}

/// Encode a byte-exact 530-byte Art-Net 4 OpDmx (`0x5000`) packet.
pub fn encode_artnet_dmx(
    universe_1based: u16,
    data_512: &[u8; DMX_CHANNELS],
    sequence: u8,
) -> Result<[u8; ARTNET_DMX_PACKET_LEN], DmxError> {
    let mut pkt = [0u8; ARTNET_DMX_PACKET_LEN];
    encode_artnet_dmx_into(universe_1based, data_512, sequence, &mut pkt)?;
    Ok(pkt)
}

/// Encode an Art-Net 4 OpDmx packet from a variable-length slice (`0..=512`),
/// padding to the next even payload length in `2..=512` (legacy R4h/P18 parity).
pub fn encode_artnet_dmx_padded(
    universe_1based: u16,
    data: &[u8],
    sequence: u8,
) -> Result<Vec<u8>, DmxError> {
    if universe_1based == 0 || universe_1based > ARTNET_MAX_UNIVERSE_1BASED {
        return Err(DmxError::InvalidArgument(format!(
            "Art-Net 1-based universe must be in 1..={ARTNET_MAX_UNIVERSE_1BASED}, got {universe_1based}"
        )));
    }
    let copy_len = data.len().min(DMX_CHANNELS);
    let mut wire_len = copy_len.max(2);
    if wire_len % 2 != 0 {
        wire_len += 1;
    }
    let uni_0based = (universe_1based - 1) & 0x7FFF;
    let mut pkt = vec![0u8; ARTNET_DMX_HEADER_LEN + wire_len];
    pkt[0..8].copy_from_slice(&ARTNET_HEADER);
    pkt[8..10].copy_from_slice(&ARTNET_OPCODE_DMX.to_le_bytes());
    pkt[10..12].copy_from_slice(&ARTNET_PROTOCOL_VERSION.to_be_bytes());
    pkt[12] = sequence;
    pkt[13] = 0x00;
    pkt[14..16].copy_from_slice(&uni_0based.to_le_bytes());
    pkt[16..18].copy_from_slice(&(wire_len as u16).to_be_bytes());
    pkt[18..18 + copy_len].copy_from_slice(&data[..copy_len]);
    Ok(pkt)
}

/// Parse an Art-Net 4 OpDmx packet, returning `(universe_1based, sequence, channels_512)`.
#[must_use]
pub fn parse_artnet_dmx(pkt: &[u8]) -> Option<(u16, u8, [u8; DMX_CHANNELS])> {
    if pkt.len() < ARTNET_DMX_HEADER_LEN || pkt[0..8] != ARTNET_HEADER {
        return None;
    }
    let opcode = u16::from_le_bytes([pkt[8], pkt[9]]);
    if opcode != ARTNET_OPCODE_DMX {
        return None;
    }
    let uni_0based = u16::from_le_bytes([pkt[14], pkt[15]]);
    let length = usize::from(u16::from_be_bytes([pkt[16], pkt[17]]));
    if !(2..=DMX_CHANNELS).contains(&length) || pkt.len() < ARTNET_DMX_HEADER_LEN + length {
        return None;
    }
    let mut channels = [0u8; DMX_CHANNELS];
    channels[..length].copy_from_slice(&pkt[ARTNET_DMX_HEADER_LEN..ARTNET_DMX_HEADER_LEN + length]);
    Some((uni_0based.checked_add(1)?, pkt[12], channels))
}

/// Encode a standard 14-byte Art-Net 4 OpPoll (`0x2000`) discovery packet (`talk_to_me = 0, priority = 0`).
#[must_use]
pub const fn encode_artnet_poll() -> [u8; ARTNET_POLL_PACKET_LEN] {
    encode_artnet_poll_with(0, 0)
}

/// Encode a 14-byte Art-Net 4 OpPoll (`0x2000`) discovery packet with explicit `talk_to_me` and `priority`.
#[must_use]
pub const fn encode_artnet_poll_with(talk_to_me: u8, priority: u8) -> [u8; ARTNET_POLL_PACKET_LEN] {
    let op = ARTNET_OPCODE_POLL.to_le_bytes();
    let ver = ARTNET_PROTOCOL_VERSION.to_be_bytes();
    [
        b'A',
        b'r',
        b't',
        b'-',
        b'N',
        b'e',
        b't',
        0,
        op[0],
        op[1],
        ver[0],
        ver[1],
        talk_to_me & 0x03,
        priority,
    ]
}

/// Map a 1-based ANSI E1.31 sACN universe (`1..=63999`) to its multicast IPv4 address `239.255.hi.lo`.
pub fn sacn_multicast_ipv4(universe_1based: u16) -> Result<Ipv4Addr, DmxError> {
    if !(SACN_MIN_UNIVERSE..=SACN_MAX_UNIVERSE).contains(&universe_1based) {
        return Err(DmxError::InvalidArgument(format!(
            "sACN universe must be in {SACN_MIN_UNIVERSE}..={SACN_MAX_UNIVERSE}, got {universe_1based}"
        )));
    }
    Ok(Ipv4Addr::new(
        239,
        255,
        (universe_1based >> 8) as u8,
        (universe_1based & 0xFF) as u8,
    ))
}

fn write_utf8_nul_padded<const N: usize>(text: &str, dest: &mut [u8; N]) {
    dest.fill(0);
    if N == 0 {
        return;
    }
    let max_bytes = N - 1;
    let bytes = text.as_bytes();
    let mut end = bytes.len().min(max_bytes);
    while end > 0 && !text.is_char_boundary(end) {
        end -= 1;
    }
    dest[..end].copy_from_slice(&bytes[..end]);
}

/// Write a byte-exact 638-byte ANSI E1.31 sACN data packet directly into `out`.
pub fn encode_sacn_dmx_into(
    universe_1based: u16,
    data_512: &[u8; DMX_CHANNELS],
    sequence: u8,
    cid_16: &[u8; 16],
    source_name: &str,
    priority: u8,
    out: &mut [u8; SACN_DMX_PACKET_LEN],
) -> Result<(), DmxError> {
    if !(SACN_MIN_UNIVERSE..=SACN_MAX_UNIVERSE).contains(&universe_1based) {
        return Err(DmxError::InvalidArgument(format!(
            "sACN universe must be in {SACN_MIN_UNIVERSE}..={SACN_MAX_UNIVERSE}, got {universe_1based}"
        )));
    }

    const DMP_LEN: u16 = (11 + DMX_CHANNELS) as u16; // 523
    const FRAMING_LEN: u16 = 77 + DMP_LEN; // 600
    const ROOT_LEN: u16 = 22 + FRAMING_LEN; // 622

    // ACN Root Layer (offsets 0..38)
    out[0..2].copy_from_slice(&0x0010u16.to_be_bytes());
    out[2..4].copy_from_slice(&0x0000u16.to_be_bytes());
    out[4..16].copy_from_slice(&ACN_PACKET_ID);
    out[16..18].copy_from_slice(&(0x7000u16 | ROOT_LEN).to_be_bytes());
    out[18..22].copy_from_slice(&0x0000_0004u32.to_be_bytes());
    out[22..38].copy_from_slice(cid_16);

    // E1.31 Framing Layer (offsets 38..115)
    out[38..40].copy_from_slice(&(0x7000u16 | FRAMING_LEN).to_be_bytes());
    out[40..44].copy_from_slice(&0x0000_0002u32.to_be_bytes());
    let mut name_buf = [0u8; 64];
    write_utf8_nul_padded(source_name, &mut name_buf);
    out[44..108].copy_from_slice(&name_buf);
    out[108] = priority;
    out[109..111].copy_from_slice(&0x0000u16.to_be_bytes());
    out[SACN_SEQUENCE_OFFSET] = sequence;
    out[112] = 0x00;
    out[113..115].copy_from_slice(&universe_1based.to_be_bytes());

    // DMP Layer (offsets 115..638)
    out[115..117].copy_from_slice(&(0x7000u16 | DMP_LEN).to_be_bytes());
    out[117] = 0x02;
    out[118] = 0xA1;
    out[119..121].copy_from_slice(&0x0000u16.to_be_bytes());
    out[121..123].copy_from_slice(&0x0001u16.to_be_bytes());
    out[123..125].copy_from_slice(&((DMX_CHANNELS + 1) as u16).to_be_bytes());
    out[125] = 0x00;
    out[SACN_DMX_HEADER_LEN..SACN_DMX_PACKET_LEN].copy_from_slice(data_512);
    Ok(())
}

/// Encode a byte-exact 638-byte ANSI E1.31 sACN data packet.
pub fn encode_sacn_dmx(
    universe_1based: u16,
    data_512: &[u8; DMX_CHANNELS],
    sequence: u8,
    cid_16: &[u8; 16],
    source_name: &str,
    priority: u8,
) -> Result<[u8; SACN_DMX_PACKET_LEN], DmxError> {
    let mut pkt = [0u8; SACN_DMX_PACKET_LEN];
    encode_sacn_dmx_into(
        universe_1based,
        data_512,
        sequence,
        cid_16,
        source_name,
        priority,
        &mut pkt,
    )?;
    Ok(pkt)
}

/// Encode an ANSI E1.31 sACN data packet for a variable-length slot slice (`0..=512`),
/// matching `sacn_node._build_sacn` byte-for-byte.
pub fn encode_sacn_dmx_slice(
    universe_1based: u16,
    data: &[u8],
    sequence: u8,
    cid_16: &[u8; 16],
    source_name: &str,
    priority: u8,
) -> Result<Vec<u8>, DmxError> {
    if !(SACN_MIN_UNIVERSE..=SACN_MAX_UNIVERSE).contains(&universe_1based) {
        return Err(DmxError::InvalidArgument(format!(
            "sACN universe must be in {SACN_MIN_UNIVERSE}..={SACN_MAX_UNIVERSE}, got {universe_1based}"
        )));
    }
    if data.len() > DMX_CHANNELS {
        return Err(DmxError::InvalidLength {
            field: "data",
            expected: DMX_CHANNELS,
            actual: data.len(),
        });
    }
    let slot_len = data.len();
    let dmp_len = (11 + slot_len) as u16;
    let framing_len = 77 + dmp_len;
    let root_len = 22 + framing_len;

    let mut out = vec![0u8; SACN_DMX_HEADER_LEN + slot_len];
    out[0..2].copy_from_slice(&0x0010u16.to_be_bytes());
    out[2..4].copy_from_slice(&0x0000u16.to_be_bytes());
    out[4..16].copy_from_slice(&ACN_PACKET_ID);
    out[16..18].copy_from_slice(&(0x7000u16 | root_len).to_be_bytes());
    out[18..22].copy_from_slice(&0x0000_0004u32.to_be_bytes());
    out[22..38].copy_from_slice(cid_16);

    out[38..40].copy_from_slice(&(0x7000u16 | framing_len).to_be_bytes());
    out[40..44].copy_from_slice(&0x0000_0002u32.to_be_bytes());
    let mut name_buf = [0u8; 64];
    write_utf8_nul_padded(source_name, &mut name_buf);
    out[44..108].copy_from_slice(&name_buf);
    out[108] = priority;
    out[109..111].copy_from_slice(&0x0000u16.to_be_bytes());
    out[SACN_SEQUENCE_OFFSET] = sequence;
    out[112] = 0x00;
    out[113..115].copy_from_slice(&universe_1based.to_be_bytes());

    out[115..117].copy_from_slice(&(0x7000u16 | dmp_len).to_be_bytes());
    out[117] = 0x02;
    out[118] = 0xA1;
    out[119..121].copy_from_slice(&0x0000u16.to_be_bytes());
    out[121..123].copy_from_slice(&0x0001u16.to_be_bytes());
    out[123..125].copy_from_slice(&((slot_len + 1) as u16).to_be_bytes());
    out[125] = 0x00;
    out[SACN_DMX_HEADER_LEN..SACN_DMX_HEADER_LEN + slot_len].copy_from_slice(data);
    Ok(out)
}

/// Decoded ANSI E1.31 sACN frame metadata plus 512 DMX slot values.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SacnPacket {
    /// 1-based sACN universe (`1..=63999`).
    pub universe: u16,
    /// Wrapping sequence counter (`0..=255`).
    pub sequence: u8,
    /// Source priority (`0..=255`).
    pub priority: u8,
    /// True if the Stream Terminated option bit (`0x40`) is set.
    pub terminated: bool,
    /// 16-byte originator Component Identifier (CID).
    pub cid: [u8; 16],
    /// Zero-padded 512-byte DMX slot frame.
    pub channels: [u8; DMX_CHANNELS],
}

/// Parse an ANSI E1.31 sACN DMX data packet matching `sacn_node._parse_sacn`.
#[must_use]
pub fn parse_sacn_dmx(pkt: &[u8]) -> Option<SacnPacket> {
    if pkt.len() < SACN_DMX_HEADER_LEN {
        return None;
    }
    if pkt[4..16] != ACN_PACKET_ID
        || pkt[18..22] != 0x0000_0004u32.to_be_bytes()
        || pkt[40..44] != 0x0000_0002u32.to_be_bytes()
    {
        return None;
    }
    let universe = u16::from_be_bytes([pkt[113], pkt[114]]);
    if !(SACN_MIN_UNIVERSE..=SACN_MAX_UNIVERSE).contains(&universe) {
        return None;
    }
    if pkt[117] != 0x02 || pkt[125] != 0x00 {
        return None;
    }
    let prop_count = usize::from(u16::from_be_bytes([pkt[123], pkt[124]]));
    if !(1..=DMX_CHANNELS + 1).contains(&prop_count) {
        return None;
    }
    let slot_len = prop_count - 1;
    if pkt.len() < SACN_DMX_HEADER_LEN + slot_len {
        return None;
    }
    let mut cid = [0u8; 16];
    cid.copy_from_slice(&pkt[22..38]);
    let mut channels = [0u8; DMX_CHANNELS];
    channels[..slot_len].copy_from_slice(&pkt[SACN_DMX_HEADER_LEN..SACN_DMX_HEADER_LEN + slot_len]);
    Some(SacnPacket {
        universe,
        sequence: pkt[SACN_SEQUENCE_OFFSET],
        priority: pkt[108],
        terminated: (pkt[112] & 0x40) != 0,
        cid,
        channels,
    })
}

/// Encode an integer-rate 16-byte SNTC UDP 8405 timecode datagram.
///
/// Exact byte parity with `sntc_preview_clock_output.encode_sntc_clock_frame`
/// and `ce_sntc_decode_v1`.
pub fn encode_sntc_clock_frame(
    frame_number: u32,
    fps: u8,
    state: SntcClockState,
    sender_id: [u8; 4],
) -> Result<[u8; SNTC_PACKET_LEN], DmxError> {
    if fps == 0 {
        return Err(DmxError::InvalidArgument(
            "SNTC frame rate must be an integer in 1..=255".to_owned(),
        ));
    }
    let fps_u64 = u64::from(fps);
    let max_frames = 24 * 3600 * fps_u64;
    let frame_u64 = u64::from(frame_number);
    if frame_u64 >= max_frames {
        return Err(DmxError::InvalidArgument(format!(
            "SNTC frame number {frame_number} exceeds 24-hour range for {fps} fps"
        )));
    }
    let whole_seconds = frame_u64 / fps_u64;
    let frame = (frame_u64 % fps_u64) as u8;
    let hours = (whole_seconds / 3600) as u8;
    let rem = whole_seconds % 3600;
    let minutes = (rem / 60) as u8;
    let seconds = (rem % 60) as u8;

    let mut pkt = [0u8; SNTC_PACKET_LEN];
    pkt[0..4].copy_from_slice(&SNTC_MAGIC);
    pkt[4] = fps;
    pkt[5] = hours;
    pkt[6] = minutes;
    pkt[7] = seconds;
    pkt[8] = frame;
    pkt[9] = state as u8;
    pkt[10..14].copy_from_slice(&sender_id);
    let checksum: u16 = pkt[0..14].iter().map(|&b| u16::from(b)).sum();
    pkt[14..16].copy_from_slice(&checksum.to_be_bytes());
    Ok(pkt)
}

/// Encode a 16-byte Pangolin BEYOND SNTC UDP 8405 packet from `(seconds, fps)` with explicit state and sender id.
pub fn encode_beyond_sntc_with(
    seconds: f64,
    fps: f64,
    state: SntcClockState,
    sender_id: [u8; 4],
) -> Result<[u8; SNTC_PACKET_LEN], DmxError> {
    if !seconds.is_finite() || seconds < 0.0 {
        return Err(DmxError::InvalidArgument(format!(
            "SNTC seconds must be finite and non-negative, got {seconds}"
        )));
    }
    if !fps.is_finite() || !(1.0..=255.0).contains(&fps) || fps.fract() != 0.0 {
        return Err(DmxError::InvalidArgument(format!(
            "SNTC fps must be an integer in 1..=255, got {fps}"
        )));
    }
    let fps_u8 = fps as u8;
    let max_frames = 24.0 * 3600.0 * fps;
    let frame_f = (seconds * fps + 1e-9).floor();
    if !frame_f.is_finite() || frame_f < 0.0 || frame_f >= max_frames {
        return Err(DmxError::InvalidArgument(format!(
            "SNTC timestamp {seconds}s exceeds 24-hour range at {fps_u8} fps"
        )));
    }
    encode_sntc_clock_frame(frame_f as u32, fps_u8, state, sender_id)
}

/// Encode a 16-byte Pangolin BEYOND SNTC UDP 8405 `PLAY` packet using [`SNTC_DEFAULT_SENDER_ID`].
pub fn encode_beyond_sntc(seconds: f64, fps: f64) -> Result<[u8; SNTC_PACKET_LEN], DmxError> {
    encode_beyond_sntc_with(seconds, fps, SntcClockState::Play, SNTC_DEFAULT_SENDER_ID)
}

/// Decode and verify a 16-byte SNTC UDP 8405 packet matching `ce_sntc_decode_v1`.
#[must_use]
pub fn parse_beyond_sntc(pkt: &[u8]) -> Option<SntcPacket> {
    if pkt.len() != SNTC_PACKET_LEN || pkt[0..4] != SNTC_MAGIC {
        return None;
    }
    let sum: u16 = pkt[0..14].iter().map(|&b| u16::from(b)).sum();
    let expected = u16::from_be_bytes([pkt[14], pkt[15]]);
    if sum != expected {
        return None;
    }
    let fps = if pkt[4] == 0 { 25 } else { pkt[4] };
    let (hour, minute, second, frame) = (pkt[5], pkt[6], pkt[7], pkt[8]);
    if hour > 23 || minute > 59 || second > 59 || frame >= fps {
        return None;
    }
    let state = SntcClockState::try_from(pkt[9]).ok()?;
    let mut sender_id = [0u8; 4];
    sender_id.copy_from_slice(&pkt[10..14]);
    let position_seconds = f64::from(hour) * 3600.0
        + f64::from(minute) * 60.0
        + f64::from(second)
        + f64::from(frame) / f64::from(fps);
    Some(SntcPacket {
        fps,
        hour,
        minute,
        second,
        frame,
        state,
        sender_id,
        position_seconds,
    })
}
