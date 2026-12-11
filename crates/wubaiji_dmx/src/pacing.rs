//! Dedicated high-resolution DMX UDP output pacer (`OutputPacer`).
//!
//! Runs completely outside any Python GIL on its own OS thread, paced via Win32
//! `CREATE_WAITABLE_TIMER_HIGH_RESOLUTION` combined with QPC deadline tracking
//! and short final spin-waits to maintain `< 0.5 ms` tick jitter at 40 Hz across
//! 64+ universes.
//!
//! Hardware egress discipline: every outbound UDP datagram in this crate passes
//! through the single private [`HardwareUdpPort::_send_to_hw`] method backed by
//! `socket2` non-blocking Winsock2 sockets.

use std::collections::HashMap;
use std::io::ErrorKind;
use std::net::{Ipv4Addr, SocketAddrV4};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};

use serde::{Deserialize, Serialize};
use socket2::{Domain, Protocol, SockAddr, Socket, Type};

use crate::DMX_CHANNELS;
use crate::error::DmxError;
use crate::mixer::DmxMixerEngine;
use crate::safety::{InterlockState, SafetyInterlockEngine};
use crate::wire::{
    ARTNET_DMX_PACKET_LEN, ARTNET_MAX_UNIVERSE_1BASED, ARTNET_PORT, SACN_DEFAULT_PRIORITY,
    SACN_DEFAULT_SOURCE_NAME, SACN_DMX_PACKET_LEN, SACN_MAX_UNIVERSE, SACN_MIN_UNIVERSE,
    SNTC_DEFAULT_SENDER_ID, SntcClockState, encode_artnet_dmx_into, encode_beyond_sntc_with,
    encode_sacn_dmx_into, next_artnet_sequence, next_sacn_sequence, sacn_multicast_ipv4,
};

const DEFAULT_SNDBUF_BYTES: usize = 512 * 1024;
const DEFAULT_MULTICAST_TTL: u32 = 20;
const MAX_WOULDBLOCK_SPINS: usize = 16;

/// Supported transport protocols matching `wubaiji.domain.enums.DmxProtocol`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default, Serialize, Deserialize)]
pub enum RouteProtocol {
    /// Art-Net 4 OpDmx over UDP 6454 (0-based wire universe).
    #[default]
    #[serde(rename = "Art-Net", alias = "artnet", alias = "art-net")]
    ArtNet,
    /// ANSI E1.31 sACN over UDP 5568 (1-based wire universe).
    #[serde(rename = "sACN", alias = "sacn")]
    Sacn,
    /// Pangolin BEYOND SNTC timecode over UDP 8405.
    #[serde(rename = "BEYOND-SNTC", alias = "beyond_sntc", alias = "sntc")]
    BeyondSntc,
}

const fn default_universe() -> u32 {
    1
}

fn default_target_ip() -> String {
    "255.255.255.255".to_owned()
}

const fn default_port() -> u16 {
    ARTNET_PORT
}

fn default_output_mode() -> String {
    "broadcast".to_owned()
}

const fn default_sacn_priority() -> u8 {
    SACN_DEFAULT_PRIORITY
}

const fn default_enabled() -> bool {
    true
}

const fn default_keepalive_interval_s() -> f64 {
    1.0
}

/// Single universe hardware egress route matching `wubaiji.domain.dmx.OutputUniverseRoute`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OutputUniverseRoute {
    /// Wire transport protocol.
    #[serde(default)]
    pub protocol: RouteProtocol,
    /// 1-based DMX universe index (`1..=32768` for Art-Net, `1..=63999` for sACN).
    #[serde(default = "default_universe")]
    pub universe: u32,
    /// Destination IPv4 address (ignored when sACN `output_mode == "multicast"` and empty/`0.0.0.0`).
    #[serde(default = "default_target_ip")]
    pub target_ip: String,
    /// Destination UDP port (`> 0`).
    #[serde(default = "default_port")]
    pub port: u16,
    /// Addressing mode: `"broadcast"`, `"unicast"`, or `"multicast"`.
    #[serde(default = "default_output_mode")]
    pub output_mode: String,
    /// sACN framing priority (`0..=255`, default `100`).
    #[serde(default = "default_sacn_priority")]
    pub sacn_priority: u8,
    /// Whether this route actively emits datagrams.
    #[serde(default = "default_enabled")]
    pub enabled: bool,
    /// Keepalive resend interval in seconds for unchanged frames (clamped `>= 0.05s`).
    #[serde(default = "default_keepalive_interval_s")]
    pub keepalive_interval_s: f64,
}

/// Runtime timing and delivery telemetry snapshot reported by [`OutputPacer::stats`].
#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize)]
pub struct PacerStats {
    /// Total executed output ticks.
    pub ticks: u64,
    /// Count of ticks where scheduling lag met or exceeded one full period and expired slots were skipped.
    pub overruns: u64,
    /// Total datagrams accepted by the OS socket boundary.
    pub packets_sent: u64,
    /// Total wire payload bytes accepted by the OS socket boundary.
    pub bytes_sent: u64,
    /// Subset of `packets_sent` emitted as unchanged-universe keepalive refreshes.
    pub keepalives_sent: u64,
    /// Count of dirty/idle checks where the frame matched the previous transmission and was skipped.
    pub skipped_unchanged: u64,
    /// Total non-recovered socket send failures.
    pub send_errors: u64,
    /// Absolute wake jitter of the most recent tick in microseconds.
    pub last_jitter_us: f64,
    /// Maximum observed absolute wake jitter in microseconds since `start()`.
    pub max_jitter_us: f64,
    /// Running mean absolute wake jitter in microseconds since `start()`.
    pub mean_jitter_us: f64,
    /// Whether the worker thread is currently active.
    pub running: bool,
    /// Configured pacing frequency in Hertz.
    pub hz: f64,
}

/// Optional live SNTC clock state polled by `BeyondSntc` routes on each pacer tick.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SntcClockSource {
    /// Timecode position in seconds.
    pub seconds: f64,
    /// Integer frames per second (`1..=255`).
    pub fps: f64,
    /// Transport state byte.
    pub state: SntcClockState,
    /// Four-byte ASCII sender tag.
    pub sender_id: [u8; 4],
}

impl Default for SntcClockSource {
    fn default() -> Self {
        Self {
            seconds: 0.0,
            fps: 25.0,
            state: SntcClockState::Stop,
            sender_id: SNTC_DEFAULT_SENDER_ID,
        }
    }
}

struct CompiledRoute {
    protocol: RouteProtocol,
    universe_u32: u32,
    universe_u16: u16,
    dest: SockAddr,
    is_multicast: bool,
    sacn_priority: u8,
    keepalive_ns: i64,
    sequence: u8,
    last_frame: Option<[u8; DMX_CHANNELS]>,
    last_send_ns: i64,
}

impl CompiledRoute {
    fn compile(route: &OutputUniverseRoute) -> Result<Self, DmxError> {
        if route.port == 0 {
            return Err(DmxError::InvalidArgument(
                "output route port must be in 1..=65535".to_owned(),
            ));
        }
        if !route.keepalive_interval_s.is_finite() || route.keepalive_interval_s < 0.0 {
            return Err(DmxError::InvalidArgument(format!(
                "invalid keepalive_interval_s: {}",
                route.keepalive_interval_s
            )));
        }
        let universe_u16 = match route.protocol {
            RouteProtocol::ArtNet => {
                if route.universe == 0 || route.universe > u32::from(ARTNET_MAX_UNIVERSE_1BASED) {
                    return Err(DmxError::InvalidArgument(format!(
                        "Art-Net route universe must be in 1..={ARTNET_MAX_UNIVERSE_1BASED}, got {}",
                        route.universe
                    )));
                }
                route.universe as u16
            }
            RouteProtocol::Sacn => {
                if route.universe < u32::from(SACN_MIN_UNIVERSE)
                    || route.universe > u32::from(SACN_MAX_UNIVERSE)
                {
                    return Err(DmxError::InvalidArgument(format!(
                        "sACN route universe must be in {SACN_MIN_UNIVERSE}..={SACN_MAX_UNIVERSE}, got {}",
                        route.universe
                    )));
                }
                route.universe as u16
            }
            RouteProtocol::BeyondSntc => route.universe.min(u32::from(u16::MAX)) as u16,
        };

        let mode = route.output_mode.trim().to_ascii_lowercase();
        let trimmed_ip = route.target_ip.trim();
        let ip: Ipv4Addr = if route.protocol == RouteProtocol::Sacn
            && mode == "multicast"
            && (trimmed_ip.is_empty() || trimmed_ip == "0.0.0.0")
        {
            sacn_multicast_ipv4(universe_u16)?
        } else if trimmed_ip.is_empty() || trimmed_ip == "0.0.0.0" {
            Ipv4Addr::BROADCAST
        } else {
            trimmed_ip.parse::<Ipv4Addr>().map_err(|_| {
                DmxError::InvalidArgument(format!(
                    "invalid IPv4 route target: '{}'",
                    route.target_ip
                ))
            })?
        };

        let is_multicast = ip.is_multicast();
        let dest = SockAddr::from(SocketAddrV4::new(ip, route.port));
        let keepalive_s = route.keepalive_interval_s.max(0.05);
        let keepalive_ns = (keepalive_s * 1_000_000_000.0).min(i64::MAX as f64) as i64;

        Ok(Self {
            protocol: route.protocol,
            universe_u32: route.universe,
            universe_u16,
            dest,
            is_multicast,
            sacn_priority: route.sacn_priority,
            keepalive_ns,
            sequence: 0,
            last_frame: None,
            last_send_ns: 0,
        })
    }
}

/// Owned non-blocking IPv4 UDP socket enforcing the single hardware egress boundary.
struct HardwareUdpPort {
    socket: Socket,
}

impl HardwareUdpPort {
    fn open(enable_multicast: bool) -> Result<Self, DmxError> {
        let socket = Socket::new(Domain::IPV4, Type::DGRAM, Some(Protocol::UDP))?;
        socket.set_broadcast(true)?;
        let _ = socket.set_send_buffer_size(DEFAULT_SNDBUF_BYTES);
        if enable_multicast {
            let _ = socket.set_multicast_ttl_v4(DEFAULT_MULTICAST_TTL);
        }
        socket.set_nonblocking(true)?;
        Ok(Self { socket })
    }

    /// Sole hardware UDP egress point in `wubaiji_dmx`.
    fn _send_to_hw(&self, payload: &[u8], dest: &SockAddr) -> std::io::Result<usize> {
        for _ in 0..MAX_WOULDBLOCK_SPINS {
            match self.socket.send_to(payload, dest) {
                Ok(n) => return Ok(n),
                Err(err) if err.kind() == ErrorKind::WouldBlock => {
                    std::hint::spin_loop();
                }
                Err(err) => return Err(err),
            }
        }
        self.socket.send_to(payload, dest)
    }
}

/// High-resolution OS-thread output pacer for DMX512 hardware transport.
pub struct OutputPacer {
    hz: f64,
    cid: [u8; 16],
    source_name: String,
    burst_group_step_ns: i64,
    stop_flag: Arc<AtomicBool>,
    stats: Arc<Mutex<PacerStats>>,
    sntc_clock: Arc<Mutex<SntcClockSource>>,
    worker: Option<JoinHandle<()>>,
}

impl OutputPacer {
    /// Create a stopped pacer targeting `hz` ticks per second (valid range `1.0..=1000.0`).
    pub fn new(hz: f64) -> Result<Self, DmxError> {
        if !hz.is_finite() || !(1.0..=1000.0).contains(&hz) {
            return Err(DmxError::InvalidArgument(format!(
                "pacer hz must be finite and in 1.0..=1000.0, got {hz}"
            )));
        }
        let initial = PacerStats {
            hz,
            ..PacerStats::default()
        };
        Ok(Self {
            hz,
            cid: *b"WUBAIJI-ULTRA-V3",
            source_name: SACN_DEFAULT_SOURCE_NAME.to_owned(),
            burst_group_step_ns: 0,
            stop_flag: Arc::new(AtomicBool::new(false)),
            stats: Arc::new(Mutex::new(initial)),
            sntc_clock: Arc::new(Mutex::new(SntcClockSource::default())),
            worker: None,
        })
    }

    /// Override the 16-byte ANSI E1.31 Component Identifier (CID) stamped into sACN packets.
    #[must_use]
    pub fn with_cid(mut self, cid: [u8; 16]) -> Self {
        self.cid = cid;
        self
    }

    /// Override the UTF-8 source name stamped into ANSI E1.31 sACN packets.
    #[must_use]
    pub fn with_source_name(mut self, source_name: impl Into<String>) -> Self {
        self.source_name = source_name.into();
        self
    }

    /// Optionally stagger groups of 4 outbound packets by `step_ns` nanoseconds when sending
    /// batches of 8 or more datagrams (default `0`, capped to `2_000_000` ns).
    #[must_use]
    pub fn with_burst_group_step_ns(mut self, step_ns: i64) -> Self {
        self.burst_group_step_ns = step_ns.clamp(0, 2_000_000);
        self
    }

    /// Update the clock payload emitted on ticks for any active `BeyondSntc` route.
    pub fn set_sntc_clock(&self, clock: SntcClockSource) {
        let mut guard = self
            .sntc_clock
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        *guard = clock;
    }

    /// Configured output pacing frequency in Hertz.
    #[must_use]
    pub const fn hz(&self) -> f64 {
        self.hz
    }

    /// Returns `true` if the dedicated pacer worker thread is running.
    #[must_use]
    pub fn is_running(&self) -> bool {
        self.worker.as_ref().is_some_and(|h| !h.is_finished())
    }

    /// Spawn the dedicated pacing thread using validated `routes`.
    pub fn start(
        &mut self,
        mixer: Arc<Mutex<DmxMixerEngine>>,
        safety: Arc<Mutex<SafetyInterlockEngine>>,
        routes: Vec<OutputUniverseRoute>,
    ) -> Result<(), DmxError> {
        if self.is_running() {
            return Err(DmxError::PacerAlreadyRunning);
        }
        if let Some(stale) = self.worker.take() {
            let _ = stale.join();
        }

        let mut compiled = Vec::with_capacity(routes.len());
        let mut needs_multicast = false;
        for route in &routes {
            if !route.enabled {
                continue;
            }
            let entry = CompiledRoute::compile(route)?;
            needs_multicast |= entry.is_multicast;
            compiled.push(entry);
        }

        let port = HardwareUdpPort::open(needs_multicast)?;
        let period_ns = ((1_000_000_000.0 / self.hz).round() as i64).max(1_000_000);
        self.stop_flag.store(false, Ordering::Release);

        {
            let mut guard = self
                .stats
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner);
            *guard = PacerStats {
                running: true,
                hz: self.hz,
                ..PacerStats::default()
            };
        }

        {
            let mut m = mixer
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner);
            m.reset_sent_baseline();
        }

        let stop_flag = Arc::clone(&self.stop_flag);
        let stats = Arc::clone(&self.stats);
        let sntc_clock = Arc::clone(&self.sntc_clock);
        let cid = self.cid;
        let source_name = self.source_name.clone();
        let burst_step_ns = self.burst_group_step_ns;

        let handle = thread::Builder::new()
            .name("wubaiji-dmx-pacer".to_owned())
            .spawn(move || {
                run_pacer_loop(WorkerContext {
                    mixer,
                    safety,
                    routes: compiled,
                    port,
                    period_ns,
                    burst_step_ns,
                    cid,
                    source_name,
                    stop_flag,
                    stats,
                    sntc_clock,
                });
            })?;

        self.worker = Some(handle);
        Ok(())
    }

    /// Deserialize a JSON array of [`OutputUniverseRoute`] and start the pacing thread.
    pub fn start_with_routes_json(
        &mut self,
        mixer: Arc<Mutex<DmxMixerEngine>>,
        safety: Arc<Mutex<SafetyInterlockEngine>>,
        routes_json: &[u8],
    ) -> Result<(), DmxError> {
        let routes: Vec<OutputUniverseRoute> = serde_json::from_slice(routes_json)?;
        self.start(mixer, safety, routes)
    }

    /// Signal the worker thread to exit and wait cleanly until it terminates. Idempotent.
    pub fn stop(&mut self) {
        self.stop_flag.store(true, Ordering::Release);
        if let Some(handle) = self.worker.take() {
            let _ = handle.join();
        }
        let mut guard = self
            .stats
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        guard.running = false;
    }

    /// Return a consistent snapshot of pacer telemetry.
    #[must_use]
    pub fn stats(&self) -> PacerStats {
        *self
            .stats
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }
}

impl Drop for OutputPacer {
    fn drop(&mut self) {
        self.stop();
    }
}

struct WorkerContext {
    mixer: Arc<Mutex<DmxMixerEngine>>,
    safety: Arc<Mutex<SafetyInterlockEngine>>,
    routes: Vec<CompiledRoute>,
    port: HardwareUdpPort,
    period_ns: i64,
    burst_step_ns: i64,
    cid: [u8; 16],
    source_name: String,
    stop_flag: Arc<AtomicBool>,
    stats: Arc<Mutex<PacerStats>>,
    sntc_clock: Arc<Mutex<SntcClockSource>>,
}

fn run_pacer_loop(mut ctx: WorkerContext) {
    let _timing_guard = platform::ThreadTimingGuard::acquire();
    let timer = platform::PrecisionTimer::new().ok();

    let mut route_index_by_uni: HashMap<u32, Vec<usize>> = HashMap::new();
    for (idx, route) in ctx.routes.iter().enumerate() {
        if route.protocol != RouteProtocol::BeyondSntc {
            route_index_by_uni
                .entry(route.universe_u32)
                .or_default()
                .push(idx);
        }
    }

    let mut artnet_buf = [0u8; ARTNET_DMX_PACKET_LEN];
    let mut sacn_buf = [0u8; SACN_DMX_PACKET_LEN];
    let mut sent_this_tick = vec![false; ctx.routes.len()];
    let mut total_jitter_ns: f64 = 0.0;
    let mut max_jitter_ns: i64 = 0;
    let mut ticks: u64 = 0;
    let mut overruns: u64 = 0;
    let mut packets_sent: u64 = 0;
    let mut bytes_sent: u64 = 0;
    let mut keepalives_sent: u64 = 0;
    let mut skipped_unchanged: u64 = 0;
    let mut send_errors: u64 = 0;

    let (mut last_safety_state, mut last_safety_rev) = {
        let safety = ctx
            .safety
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        (safety.state(), safety.revision())
    };
    if last_safety_state == InterlockState::Blackout {
        let mut mixer = ctx
            .mixer
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        mixer.mark_all_known_dirty();
        for &uni in route_index_by_uni.keys() {
            mixer.mark_dirty(uni);
        }
    }

    let mut deadline_ns = platform::monotonic_now_ns();

    while !ctx.stop_flag.load(Ordering::Acquire) {
        let now_ns = platform::monotonic_now_ns();
        let late_ns = now_ns.saturating_sub(deadline_ns);
        if late_ns < 0 {
            if !platform::wait_until_ns(timer.as_ref(), deadline_ns, &ctx.stop_flag) {
                break;
            }
            continue;
        }
        if late_ns >= ctx.period_ns {
            let skipped_slots = (late_ns / ctx.period_ns) + 1;
            deadline_ns = deadline_ns.saturating_add(skipped_slots.saturating_mul(ctx.period_ns));
            overruns = overruns.saturating_add(1);
            continue;
        }

        let jitter_ns = late_ns.abs();
        ticks = ticks.saturating_add(1);
        total_jitter_ns += jitter_ns as f64;
        if jitter_ns > max_jitter_ns {
            max_jitter_ns = jitter_ns;
        }
        deadline_ns = deadline_ns.saturating_add(ctx.period_ns);

        let (batch, blackout_active) = {
            let mut mixer = ctx
                .mixer
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner);
            let mut safety = ctx
                .safety
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner);
            let cur_state = safety.state();
            let cur_rev = safety.revision();
            if cur_state != last_safety_state || cur_rev != last_safety_rev {
                mixer.mark_all_known_dirty();
                for &uni in route_index_by_uni.keys() {
                    mixer.mark_dirty(uni);
                }
                last_safety_state = cur_state;
            }
            if cur_state == InterlockState::Blackout {
                for route in &ctx.routes {
                    if route.protocol != RouteProtocol::BeyondSntc
                        && route
                            .last_frame
                            .is_some_and(|prev| prev != [0u8; DMX_CHANNELS])
                    {
                        mixer.mark_dirty(route.universe_u32);
                    }
                }
            }
            let mut res = mixer.mix_dirty_batch_with_interlock(&mut safety);
            let post_state = safety.state();
            let post_rev = safety.revision();
            if post_state == InterlockState::Blackout && post_state != last_safety_state {
                let mut missing_routes: Vec<u32> = Vec::new();
                for &uni in route_index_by_uni.keys() {
                    if !res.iter().any(|(u, _, _)| *u == uni) {
                        missing_routes.push(uni);
                    }
                }
                if !missing_routes.is_empty() {
                    let extra = mixer.mix_universes_with_interlock(&missing_routes, &mut safety);
                    res.extend(extra);
                    res.sort_by_key(|(u, _, _)| *u);
                }
            }
            last_safety_state = post_state;
            last_safety_rev = post_rev;
            (res, post_state == InterlockState::Blackout)
        };

        sent_this_tick.fill(false);
        let mut burst_emitted: usize = 0;
        let burst_base_ns = now_ns;
        let apply_pacing = ctx.burst_step_ns > 0 && ctx.routes.len() >= 8;

        for (universe, physical, changed) in batch {
            let Some(indices) = route_index_by_uni.get(&universe) else {
                continue;
            };
            let out_frame = if blackout_active {
                [0u8; DMX_CHANNELS]
            } else {
                physical
            };
            for &r_idx in indices {
                let route = &mut ctx.routes[r_idx];
                let route_differs = route.last_frame.is_none_or(|prev| prev != out_frame);
                if !changed && !route_differs {
                    skipped_unchanged = skipped_unchanged.saturating_add(1);
                    continue;
                }
                if apply_pacing && burst_emitted > 0 && burst_emitted % 4 == 0 {
                    let group_idx = (burst_emitted / 4) as i64;
                    let slot_target =
                        burst_base_ns.saturating_add(group_idx.saturating_mul(ctx.burst_step_ns));
                    if !platform::wait_until_ns(timer.as_ref(), slot_target, &ctx.stop_flag) {
                        break;
                    }
                }
                match transmit_dmx_route(
                    &ctx.port,
                    route,
                    &out_frame,
                    &ctx.cid,
                    &ctx.source_name,
                    &mut artnet_buf,
                    &mut sacn_buf,
                ) {
                    Ok(n) => {
                        packets_sent = packets_sent.saturating_add(1);
                        bytes_sent = bytes_sent.saturating_add(n as u64);
                    }
                    Err(_) => {
                        send_errors = send_errors.saturating_add(1);
                    }
                }
                route.last_frame = Some(out_frame);
                route.last_send_ns = now_ns;
                sent_this_tick[r_idx] = true;
                burst_emitted += 1;
            }
        }

        // Keepalive refreshes for static universes and optional BEYOND SNTC ticks.
        let mut cached_sntc: Option<SntcClockSource> = None;
        for (r_idx, route) in ctx.routes.iter_mut().enumerate() {
            if sent_this_tick[r_idx] {
                continue;
            }
            if route.protocol == RouteProtocol::BeyondSntc {
                let src = *cached_sntc.get_or_insert_with(|| {
                    *ctx.sntc_clock
                        .lock()
                        .unwrap_or_else(std::sync::PoisonError::into_inner)
                });
                if let Ok(pkt) =
                    encode_beyond_sntc_with(src.seconds, src.fps, src.state, src.sender_id)
                {
                    match ctx.port._send_to_hw(&pkt, &route.dest) {
                        Ok(n) => {
                            packets_sent = packets_sent.saturating_add(1);
                            bytes_sent = bytes_sent.saturating_add(n as u64);
                        }
                        Err(_) => {
                            send_errors = send_errors.saturating_add(1);
                        }
                    }
                    route.last_send_ns = now_ns;
                }
                continue;
            }
            if let Some(frame) = route.last_frame
                && now_ns.saturating_sub(route.last_send_ns) >= route.keepalive_ns
            {
                let keepalive_frame = if blackout_active {
                    [0u8; DMX_CHANNELS]
                } else {
                    frame
                };
                match transmit_dmx_route(
                    &ctx.port,
                    route,
                    &keepalive_frame,
                    &ctx.cid,
                    &ctx.source_name,
                    &mut artnet_buf,
                    &mut sacn_buf,
                ) {
                    Ok(n) => {
                        packets_sent = packets_sent.saturating_add(1);
                        bytes_sent = bytes_sent.saturating_add(n as u64);
                        keepalives_sent = keepalives_sent.saturating_add(1);
                    }
                    Err(_) => {
                        send_errors = send_errors.saturating_add(1);
                    }
                }
                if blackout_active {
                    route.last_frame = Some([0u8; DMX_CHANNELS]);
                }
                route.last_send_ns = now_ns;
            }
        }

        let mut guard = ctx
            .stats
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        guard.ticks = ticks;
        guard.overruns = overruns;
        guard.packets_sent = packets_sent;
        guard.bytes_sent = bytes_sent;
        guard.keepalives_sent = keepalives_sent;
        guard.skipped_unchanged = skipped_unchanged;
        guard.send_errors = send_errors;
        guard.last_jitter_us = (jitter_ns as f64) / 1_000.0;
        guard.max_jitter_us = (max_jitter_ns as f64) / 1_000.0;
        guard.mean_jitter_us = (total_jitter_ns / (ticks as f64)) / 1_000.0;
    }

    let mut guard = ctx
        .stats
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    guard.running = false;
}

fn transmit_dmx_route(
    port: &HardwareUdpPort,
    route: &mut CompiledRoute,
    frame: &[u8; DMX_CHANNELS],
    cid: &[u8; 16],
    source_name: &str,
    artnet_buf: &mut [u8; ARTNET_DMX_PACKET_LEN],
    sacn_buf: &mut [u8; SACN_DMX_PACKET_LEN],
) -> Result<usize, DmxError> {
    match route.protocol {
        RouteProtocol::ArtNet => {
            route.sequence = next_artnet_sequence(route.sequence);
            encode_artnet_dmx_into(route.universe_u16, frame, route.sequence, artnet_buf)?;
            Ok(port._send_to_hw(artnet_buf, &route.dest)?)
        }
        RouteProtocol::Sacn => {
            let seq = route.sequence;
            route.sequence = next_sacn_sequence(seq);
            encode_sacn_dmx_into(
                route.universe_u16,
                frame,
                seq,
                cid,
                source_name,
                route.sacn_priority,
                sacn_buf,
            )?;
            Ok(port._send_to_hw(sacn_buf, &route.dest)?)
        }
        RouteProtocol::BeyondSntc => Ok(0),
    }
}

#[cfg(windows)]
#[allow(unsafe_code)]
mod platform {
    use std::ptr;
    use std::sync::OnceLock;
    use std::sync::atomic::{AtomicBool, Ordering};

    use windows_sys::Win32::Foundation::{CloseHandle, FALSE, HANDLE};
    use windows_sys::Win32::Media::{TIMERR_NOERROR, timeBeginPeriod, timeEndPeriod};
    use windows_sys::Win32::System::Performance::{
        QueryPerformanceCounter, QueryPerformanceFrequency,
    };
    use windows_sys::Win32::System::Threading::{
        CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, CreateWaitableTimerExW, GetCurrentThread,
        GetThreadPriority, SetThreadPriority, SetWaitableTimer, THREAD_PRIORITY_HIGHEST,
        TIMER_ALL_ACCESS, WaitForSingleObject,
    };

    use crate::error::DmxError;

    const THREAD_PRIORITY_ERROR: i32 = 0x7FFF_FFFF;
    const TIMER_SPIN_GUARD_NS: i64 = 1_200_000;
    const TIMER_WAKE_LEAD_NS: i64 = 800_000;
    const MAX_SINGLE_WAIT_NS: i64 = 20_000_000;

    fn qpc_freq() -> i64 {
        static FREQ: OnceLock<i64> = OnceLock::new();
        *FREQ.get_or_init(|| {
            let mut f: i64 = 0;
            // SAFETY: `f` is a valid stack-allocated out-pointer.
            unsafe {
                QueryPerformanceFrequency(&mut f);
            }
            if f > 0 { f } else { 10_000_000 }
        })
    }

    #[inline]
    pub fn monotonic_now_ns() -> i64 {
        let mut count: i64 = 0;
        // SAFETY: `count` is a valid stack-allocated out-pointer.
        unsafe {
            QueryPerformanceCounter(&mut count);
        }
        let freq = i128::from(qpc_freq());
        ((i128::from(count) * 1_000_000_000) / freq) as i64
    }

    pub struct PrecisionTimer {
        handle: HANDLE,
    }

    impl PrecisionTimer {
        pub fn new() -> Result<Self, DmxError> {
            // SAFETY: All pointers are null for an unnamed waitable timer with default security.
            let mut handle = unsafe {
                CreateWaitableTimerExW(
                    ptr::null(),
                    ptr::null(),
                    CREATE_WAITABLE_TIMER_HIGH_RESOLUTION,
                    TIMER_ALL_ACCESS,
                )
            };
            if handle == 0 {
                // SAFETY: Fallback for pre-Win10-1803 kernels lacking high-res waitable timer flag.
                handle = unsafe {
                    CreateWaitableTimerExW(ptr::null(), ptr::null(), 0, TIMER_ALL_ACCESS)
                };
            }
            if handle == 0 {
                return Err(DmxError::Timer(std::io::Error::last_os_error().to_string()));
            }
            Ok(Self { handle })
        }

        fn wait_relative_ns(&self, duration_ns: i64) {
            let ticks_100ns = (duration_ns / 100).max(1);
            let due_time: i64 = -ticks_100ns;
            // SAFETY: `self.handle` is a live timer handle; `due_time` is a valid stack pointer.
            let armed = unsafe {
                SetWaitableTimer(self.handle, &due_time, 0, None, ptr::null(), FALSE) != 0
            };
            if armed {
                let timeout_ms = ((duration_ns / 1_000_000) + 5).clamp(1, 100) as u32;
                // SAFETY: `self.handle` is owned exclusively by the calling worker thread.
                unsafe {
                    WaitForSingleObject(self.handle, timeout_ms);
                }
            }
        }
    }

    impl Drop for PrecisionTimer {
        fn drop(&mut self) {
            if self.handle != 0 {
                // SAFETY: Closing the unique owned Win32 timer handle once.
                unsafe {
                    CloseHandle(self.handle);
                }
                self.handle = 0;
            }
        }
    }

    pub struct ThreadTimingGuard {
        period_active: bool,
        prev_priority: Option<i32>,
    }

    impl ThreadTimingGuard {
        pub fn acquire() -> Self {
            // SAFETY: Paired with `timeEndPeriod(1)` inside `Drop` on success.
            let period_active = unsafe { timeBeginPeriod(1) == TIMERR_NOERROR };
            // SAFETY: Pseudo-handle returned by `GetCurrentThread` requires no close.
            let prev = unsafe { GetThreadPriority(GetCurrentThread()) };
            let prev_priority = if prev != THREAD_PRIORITY_ERROR && prev < THREAD_PRIORITY_HIGHEST {
                // SAFETY: Elevating only this dedicated output thread; restored in `Drop`.
                let ok = unsafe { SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_HIGHEST) };
                if ok != 0 { Some(prev) } else { None }
            } else {
                None
            };
            Self {
                period_active,
                prev_priority,
            }
        }
    }

    impl Drop for ThreadTimingGuard {
        fn drop(&mut self) {
            if let Some(prev) = self.prev_priority {
                // SAFETY: Restoring the worker thread's previous Win32 scheduling priority.
                unsafe {
                    SetThreadPriority(GetCurrentThread(), prev);
                }
            }
            if self.period_active {
                // SAFETY: Releases the matching `timeBeginPeriod(1)` request from `acquire`.
                unsafe {
                    timeEndPeriod(1);
                }
            }
        }
    }

    pub fn wait_until_ns(
        timer: Option<&PrecisionTimer>,
        target_ns: i64,
        stop_flag: &AtomicBool,
    ) -> bool {
        loop {
            if stop_flag.load(Ordering::Acquire) {
                return false;
            }
            let remaining = target_ns.saturating_sub(monotonic_now_ns());
            if remaining <= 0 {
                return true;
            }
            if remaining > TIMER_SPIN_GUARD_NS {
                let sleep_ns = (remaining - TIMER_WAKE_LEAD_NS).min(MAX_SINGLE_WAIT_NS);
                if let Some(t) = timer {
                    t.wait_relative_ns(sleep_ns);
                } else {
                    std::thread::sleep(std::time::Duration::from_nanos(sleep_ns as u64));
                }
            } else {
                std::hint::spin_loop();
            }
        }
    }
}

#[cfg(not(windows))]
mod platform {
    use std::sync::OnceLock;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::time::{Duration, Instant};

    use crate::error::DmxError;

    const SPIN_GUARD_NS: i64 = 1_200_000;
    const WAKE_LEAD_NS: i64 = 800_000;
    const MAX_SINGLE_WAIT_NS: i64 = 20_000_000;

    #[inline]
    pub fn monotonic_now_ns() -> i64 {
        static ORIGIN: OnceLock<Instant> = OnceLock::new();
        let origin = ORIGIN.get_or_init(Instant::now);
        origin.elapsed().as_nanos().min(i64::MAX as u128) as i64
    }

    pub struct PrecisionTimer;

    impl PrecisionTimer {
        pub const fn new() -> Result<Self, DmxError> {
            Ok(Self)
        }
    }

    pub struct ThreadTimingGuard;

    impl ThreadTimingGuard {
        pub const fn acquire() -> Self {
            Self
        }
    }

    pub fn wait_until_ns(
        _timer: Option<&PrecisionTimer>,
        target_ns: i64,
        stop_flag: &AtomicBool,
    ) -> bool {
        loop {
            if stop_flag.load(Ordering::Acquire) {
                return false;
            }
            let remaining = target_ns.saturating_sub(monotonic_now_ns());
            if remaining <= 0 {
                return true;
            }
            if remaining > SPIN_GUARD_NS {
                let sleep_ns = (remaining - WAKE_LEAD_NS).min(MAX_SINGLE_WAIT_NS) as u64;
                std::thread::sleep(Duration::from_nanos(sleep_ns));
            } else {
                std::hint::spin_loop();
            }
        }
    }
}
