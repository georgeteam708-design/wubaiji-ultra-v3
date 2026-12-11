"""Timeline constants, timecode/snap helpers, and immutable read projections (zero Qt)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Final

from wubaiji.domain.enums import TrackKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Track
from wubaiji.plugins.tracks.builtin_tracks import BUILTIN_TRACK_KINDS, BuiltinTrackPlugin
from wubaiji.ui.theme.tokens import RHINE_PALETTE

# ── Single-source Timeline Constants & Palette Tokens ────────────────────────

DEFAULT_BPM: Final[float] = 120.0
DEFAULT_FPS: Final[float] = 25.0
MIN_PX_PER_SEC: Final[float] = 2.0
MAX_PX_PER_SEC: Final[float] = 1200.0
DEFAULT_PX_PER_SEC: Final[float] = 60.0
MAGNET_PX: Final[float] = 8.0
SNAP_HIT_EPS_PX: Final[float] = 0.6
MIN_CLIP_DURATION_S: Final[float] = 0.024
DEFAULT_TRIM_MIN_S: Final[float] = 0.1

SNAP_OFF: Final[str] = "off"
SNAP_SEC: Final[str] = "sec"
SNAP_FRAME: Final[str] = "frame"
SNAP_BAR: Final[str] = "bar"
SNAP_MODES: Final[tuple[str, ...]] = (SNAP_OFF, SNAP_SEC, SNAP_FRAME, SNAP_BAR)
SNAP_LABELS: Final[dict[str, str]] = {
    SNAP_OFF: "吸附:关",
    SNAP_SEC: "吸附:秒",
    SNAP_FRAME: "吸附:帧",
    SNAP_BAR: "吸附:小节",
}

DEFAULT_MAGNETIC_TARGETS: Final[frozenset[str]] = frozenset(
    {"beat", "section", "marker", "clip_edge", "playhead", "loop"}
)
MAGNETIC_TARGET_LABELS: Final[dict[str, str]] = {
    "beat": "节拍",
    "section": "乐段",
    "marker": "标记",
    "clip_edge": "片段边缘",
    "playhead": "播放头",
    "loop": "循环区",
}

ALL_CANONICAL_TRACK_KINDS: Final[tuple[TrackKind, ...]] = (
    TrackKind.DMX,
    TrackKind.AUDIO,
    TrackKind.DRONE,
    TrackKind.FIREWORK,
    TrackKind.VIDEO,
    TrackKind.LASER_PREVIEW,
    TrackKind.CAMERA,
    TrackKind.CAMERA_SWITCHER,
)

_TRACK_DEFAULT_HEIGHTS: Final[dict[TrackKind, int]] = {
    TrackKind.DMX: 60,
    TrackKind.AUDIO: 54,
    TrackKind.AUDIO_MOD: 48,
    TrackKind.FOLDER: 36,
    TrackKind.DRONE: 46,
    TrackKind.FIREWORK: 46,
    TrackKind.VIDEO: 46,
    TrackKind.LASER_PREVIEW: 46,
    TrackKind.CAMERA: 44,
    TrackKind.CAMERA_SWITCHER: 40,
    TrackKind.CUSTOM: 48,
}


def _build_track_kind_meta() -> dict[TrackKind, tuple[str, str, int, bool, bool]]:
    meta: dict[TrackKind, tuple[str, str, int, bool, bool]] = {
        TrackKind.AUDIO_MOD: ("音频调制轨", RHINE_PALETTE["rhine_teal"], 48, False, False),
        TrackKind.FOLDER: ("文件夹轨", RHINE_PALETTE["muted"], 36, False, False),
        TrackKind.CUSTOM: ("自定义轨", RHINE_PALETTE["accent"], 48, False, False),
    }
    for kind in BUILTIN_TRACK_KINDS:
        plugin = BuiltinTrackPlugin(kind)
        sample = plugin.create_default_track("_", "")
        meta[kind] = (
            plugin.display_name,
            sample.color,
            _TRACK_DEFAULT_HEIGHTS.get(kind, 48),
            plugin.supports_dmx_output,
            plugin.supports_move_in_dry,
        )
    return meta


TRACK_KIND_META: Final[dict[TrackKind, tuple[str, str, int, bool, bool]]] = _build_track_kind_meta()

SECOND_INTERVALS: Final[tuple[float, ...]] = (
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.0,
    5.0,
    10.0,
    30.0,
    60.0,
    120.0,
    300.0,
    600.0,
)

_TC_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(?:(\d+):)?(\d{1,2}):(\d{1,2})(?:\.(\d{1,3}))?\s*$")


# ── Pure Timecode & Snap Helpers ─────────────────────────────────────────────


def _positive_or(value: Any, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return float(default)
    if not math.isfinite(parsed) or parsed <= 0.0:
        return float(default)
    return parsed


def format_mmss_ff(seconds: float, fps: float = DEFAULT_FPS) -> str:
    """Format timeline seconds as `MM:SS.ff` (or `HH:MM:SS.ff` when >= 1 hour)."""
    rate = _positive_or(fps, DEFAULT_FPS)
    val = max(0.0, float(seconds)) if math.isfinite(seconds) else 0.0
    total_frames = round(val * rate)
    rate_int = max(1, round(rate))
    ff = total_frames % rate_int
    total_sec = total_frames // rate_int
    sec = total_sec % 60
    total_min = total_sec // 60
    mins = total_min % 60
    hours = total_min // 60
    if hours > 0:
        return f"{hours:02d}:{mins:02d}:{sec:02d}.{ff:02d}"
    return f"{mins:02d}:{sec:02d}.{ff:02d}"


def parse_mmss_ff(text: str, fps: float = DEFAULT_FPS) -> float | None:
    """Parse `MM:SS.ff`, `HH:MM:SS.ff`, or raw float seconds into non-negative seconds."""
    raw = str(text or "").strip()
    if not raw:
        return None
    match = _TC_RE.match(raw)
    if match is None:
        try:
            val = float(raw)
        except ValueError:
            return None
        return max(0.0, val) if math.isfinite(val) else None
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    frames = int(match.group(4) or 0)
    if minutes >= 60 or seconds >= 60:
        return None
    rate = _positive_or(fps, DEFAULT_FPS)
    return max(0.0, hours * 3600.0 + minutes * 60.0 + seconds + frames / rate)


def snap_step_seconds(mode: str, bpm: float = DEFAULT_BPM, fps: float = DEFAULT_FPS) -> float:
    """Return grid snap step in seconds for `off` | `sec` | `frame` | `bar`."""
    norm = str(mode or "").strip().lower()
    if norm == SNAP_SEC:
        return 1.0
    if norm == SNAP_FRAME:
        return 1.0 / _positive_or(fps, DEFAULT_FPS)
    if norm == SNAP_BAR:
        return 4.0 * 60.0 / _positive_or(bpm, DEFAULT_BPM)
    return 0.0


def grid_snap_time(
    t: float,
    mode: str,
    *,
    bpm: float = DEFAULT_BPM,
    fps: float = DEFAULT_FPS,
    bypass: bool = False,
) -> float:
    """QLC+-parity floor grid snap: `int(t / step) * step`, clamped >= 0."""
    clamped = max(0.0, float(t)) if math.isfinite(t) else 0.0
    if bypass:
        return clamped
    step = snap_step_seconds(mode, bpm=bpm, fps=fps)
    if step <= 0.0:
        return clamped
    return max(0.0, float(int(clamped / step) * step))


def pick_ruler_interval(px_per_sec: float, min_tick_px: int = 55) -> float:
    """Choose the smallest ruler major tick interval whose pixel spacing >= `min_tick_px`."""
    scale = max(MIN_PX_PER_SEC, float(px_per_sec))
    for interval in SECOND_INTERVALS:
        if interval * scale >= min_tick_px:
            return interval
    return SECOND_INTERVALS[-1]


def format_ruler_tick(t: float, interval: float) -> str:
    """Format a ruler major tick label (`m:ss` / `Ns` / `N.NN`)."""
    if interval >= 60.0:
        return f"{int(t // 60)}:{int(t % 60):02d}"
    if interval >= 1.0:
        return f"{int(t)}s"
    return f"{t:.2f}"


# ── View-Model Immutable Read Projections ────────────────────────────────────


@dataclass(frozen=True)
class SnapResult:
    """Outcome of magnetic + grid snap calculation."""

    snapped_s: float
    did_snap: bool
    source: str = ""  # "" | "beat" | "section" | "marker" | "clip_edge" | "playhead" | "loop" | "grid"


@dataclass(frozen=True)
class SubLaneDescriptor:
    """Expandable sub-lane attached underneath a track row."""

    sublane_id: str
    kind: str  # "waveform" | "camera_keyframes" | "parameter_curve"
    label: str
    height_px: int = 34


@dataclass(frozen=True)
class TrackLaneRow:
    """Polymorphic layout projection for a single visible timeline track row."""

    index: int
    track: Track
    kind: TrackKind
    display_name: str
    accent_color: str
    y_top: int
    base_height: int
    total_height: int
    supports_dmx: bool
    supports_move_in_dry: bool
    armed: bool
    locked: bool
    expanded: bool
    sublanes: tuple[SubLaneDescriptor, ...] = ()

    @property
    def y_bottom(self) -> int:
        return self.y_top + self.total_height


@dataclass(frozen=True)
class TimelineViewport:
    """Pure viewport transform converting timeline seconds <-> canvas pixels."""

    px_per_sec: float = DEFAULT_PX_PER_SEC
    scroll_x_px: float = 0.0
    scroll_y_px: float = 0.0
    viewport_width_px: float = 960.0
    viewport_height_px: float = 360.0

    def time_to_px(self, time_s: float) -> float:
        return float(time_s) * self.px_per_sec - self.scroll_x_px

    def px_to_time(self, x_px: float) -> float:
        return max(0.0, (float(x_px) + self.scroll_x_px) / max(MIN_PX_PER_SEC, self.px_per_sec))

    def visible_time_range(self) -> tuple[float, float]:
        t0 = self.px_to_time(0.0)
        t1 = self.px_to_time(max(1.0, self.viewport_width_px))
        return (t0, t1)

    def zoomed(self, factor: float, *, anchor_x_px: float | None = None) -> TimelineViewport:
        anchor = (self.viewport_width_px * 0.5) if anchor_x_px is None else float(anchor_x_px)
        anchor_time = self.px_to_time(anchor)
        new_scale = max(MIN_PX_PER_SEC, min(MAX_PX_PER_SEC, self.px_per_sec * float(factor)))
        new_scroll_x = max(0.0, anchor_time * new_scale - anchor)
        return TimelineViewport(
            px_per_sec=new_scale,
            scroll_x_px=new_scroll_x,
            scroll_y_px=self.scroll_y_px,
            viewport_width_px=self.viewport_width_px,
            viewport_height_px=self.viewport_height_px,
        )

    def panned(self, dx_px: float, dy_px: float = 0.0) -> TimelineViewport:
        return TimelineViewport(
            px_per_sec=self.px_per_sec,
            scroll_x_px=max(0.0, self.scroll_x_px + float(dx_px)),
            scroll_y_px=max(0.0, self.scroll_y_px + float(dy_px)),
            viewport_width_px=self.viewport_width_px,
            viewport_height_px=self.viewport_height_px,
        )


@dataclass(frozen=True)
class DragSession:
    """Active clip move or edge-trim drag preview state."""

    mode: str  # "move" | "trim_left" | "trim_right"
    anchor_clip_id: str
    origin_track_id: str
    origin_time_s: float
    initial_clips: dict[str, tuple[str, float, float]]  # clip_id -> (track_id, start, duration)
    preview_clips: dict[str, tuple[str, float, float]]
    snap_guide_s: float | None = None
    snap_source: str = ""


@dataclass(frozen=True)
class DocumentMutationCommand:
    """Typed command dispatched through `ctx.commands` (or applied directly via `ctx.session`)."""

    label: str
    document: ProjectDocument
    bump_patch_rev: bool = False

    def apply(self, document: ProjectDocument) -> ProjectDocument:
        """Return the precomputed immutable `ProjectDocument` for `CommandBus` execution."""
        _ = document
        return self.document


# ── Default Expandable Sub-Lanes ─────────────────────────────────────────────


def _default_sublanes_for_track(track: Track) -> tuple[SubLaneDescriptor, ...]:
    if track.kind == TrackKind.AUDIO:
        return (SubLaneDescriptor(f"{track.id}:waveform", "waveform", "音频波形详情", 42),)
    if track.kind in (TrackKind.CAMERA, TrackKind.CAMERA_SWITCHER):
        return (SubLaneDescriptor(f"{track.id}:camera_kf", "camera_keyframes", "关键帧曲线", 38),)
    if track.kind == TrackKind.DMX:
        rows: list[SubLaneDescriptor] = []
        seen: set[str] = set()
        for clip in track.clips:
            if clip.effect.effect_program_v3 is not None:
                for macro in clip.effect.effect_program_v3.macros:
                    if macro.key not in seen:
                        seen.add(macro.key)
                        rows.append(
                            SubLaneDescriptor(
                                f"{track.id}:macro:{macro.key}",
                                "parameter_curve",
                                macro.label or macro.key,
                                34,
                            )
                        )
            for env_key in clip.effect.macro_envelopes:
                if env_key not in seen:
                    seen.add(env_key)
                    rows.append(
                        SubLaneDescriptor(
                            f"{track.id}:env:{env_key}",
                            "parameter_curve",
                            env_key,
                            34,
                        )
                    )
        if not rows:
            rows.append(SubLaneDescriptor(f"{track.id}:curve", "parameter_curve", "参数曲线", 34))
        return tuple(rows)
    return ()
