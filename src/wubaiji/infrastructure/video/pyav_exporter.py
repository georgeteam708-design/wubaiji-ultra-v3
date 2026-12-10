"""LGPL PyAV (`av`) Broadcast-Grade 3D Offline Video Exporter.

Replaces the legacy 201 MB static `ffmpeg.exe`/`ffprobe.exe` subprocess pipe with direct
in-process `av` (PyAV, LGPL shared FFmpeg DLLs) muxing & probing:
- ZERO `subprocess`, ZERO `ffmpeg.exe`/`ffprobe.exe`, ZERO Qt, ZERO `ctypes`!
- Broadcast-grade presets: 720p–4K, 24–120fps exact rational frame rates,
  H.264 / H.265 (10-bit) / ProRes 422 HQ, QSV/NVENC/AMF/MF hardware + SW fallback.
- Full ITU-T H.273 color signaling for SDR Rec.709 and HDR10 PQ (BT.2020 + SMPTE ST 2084),
  including pure-NumPy ACES Filmic tone mapping (`rgba16f` / `rgb10a2_pq` -> SDR) and
  Rec.709 -> Rec.2020 PQ conversion (`rgba16f` / `rgba8` -> HDR10 `rgb48le`).
- Deterministic offline stepping via `IRender3DHost.render_offline_frame(..., freeze_xess_fg=True)`.
- Native PyAV audio decoding, resampling, trim/lead-padding, and AAC/FLAC/PCM muxing.
- Native PyAV `probe_media()` verification replacing `ffprobe.exe`.
"""

from __future__ import annotations

import logging
import math
import os
import time
from collections.abc import Callable, Mapping, Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any, Final, cast

import av
import av.codec
import av.error
import msgspec
import numpy as np
from numpy.typing import NDArray

from wubaiji.domain.dmx import DmxUniverseFrame
from wubaiji.ports.services import (
    IClock,
    IPlaybackService,
    IRender3DHost,
    OfflineRenderFrame,
    OfflineRenderSpec,
)

_LOG = logging.getLogger(__name__)

# =============================================================================
# Broadcast-Grade Presets & ITU-T H.273 Color Signaling Constants
# =============================================================================

COLOR_SPACE_SDR_REC709: Final[str] = "sdr_rec709"
COLOR_SPACE_HDR10_PQ: Final[str] = "hdr10_pq"
VALID_COLOR_SPACES: Final[frozenset[str]] = frozenset({COLOR_SPACE_SDR_REC709, COLOR_SPACE_HDR10_PQ})

# ITU-T H.273 / FFmpeg AVColor* integer enumerations
_AVCOL_PRI_BT709: Final[int] = 1
_AVCOL_PRI_BT2020: Final[int] = 9
_AVCOL_TRC_BT709: Final[int] = 1
_AVCOL_TRC_SMPTE2084: Final[int] = 16
_AVCOL_SPC_BT709: Final[int] = 1
_AVCOL_SPC_BT2020_NCL: Final[int] = 9
_AVCOL_RANGE_MPEG: Final[int] = 1

# Encoders under GPL in FFmpeg builds (filtered out automatically when `lgpl_only=True`)
GPL_ONLY_ENCODERS: Final[frozenset[str]] = frozenset({"libx264", "libx264rgb", "libx265", "libxvid"})
HARDWARE_ENCODERS: Final[frozenset[str]] = frozenset(
    {
        "h264_qsv",
        "h264_nvenc",
        "h264_amf",
        "h264_mf",
        "h264_d3d12va",
        "hevc_qsv",
        "hevc_nvenc",
        "hevc_amf",
        "hevc_mf",
        "hevc_d3d12va",
    }
)

RESOLUTION_PRESETS: Final[dict[str, tuple[int, int]]] = {
    "720p": (1280, 720),
    "1080p": (1920, 1080),
    "1440p": (2560, 1440),
    "2.8k": (2880, 1800),
    "4k": (3840, 2160),
}

RESOLUTION_LABELS: Final[dict[str, str]] = {
    "720p": "1280 × 720 (HD 720p)",
    "1080p": "1920 × 1080 (Full HD 1080p)",
    "1440p": "2560 × 1440 (2K QHD)",
    "2.8k": "2880 × 1800 (2.8K)",
    "4k": "3840 × 2160 (4K UHD)",
}

RESOLUTION_PRESET_CHOICES: Final[tuple[tuple[str, tuple[int, int]], ...]] = tuple(
    (RESOLUTION_LABELS[key], dims) for key, dims in RESOLUTION_PRESETS.items()
)

FPS_PRESETS: Final[dict[str, tuple[int, int]]] = {
    "23.976": (24000, 1001),
    "24": (24, 1),
    "25": (25, 1),
    "29.97": (30000, 1001),
    "30": (30, 1),
    "48": (48, 1),
    "50": (50, 1),
    "59.94": (60000, 1001),
    "60": (60, 1),
    "90": (90, 1),
    "120": (120, 1),
}

FPS_LABELS: Final[dict[str, str]] = {
    "24": "24 fps (电影)",
    "25": "25 fps (PAL)",
    "29.97": "29.97 fps (NTSC)",
    "30": "30 fps (标准)",
    "50": "50 fps (PAL 高帧率)",
    "59.94": "59.94 fps (NTSC 高帧率)",
    "60": "60 fps (流畅)",
    "120": "120 fps (高刷)",
}

FPS_PRESET_CHOICES: Final[tuple[tuple[str, float], ...]] = tuple(
    (label, FPS_PRESETS[key][0] / FPS_PRESETS[key][1]) for key, label in FPS_LABELS.items()
)

QUALITY_TIER_VALUES: Final[dict[str, int]] = {
    "ultra": 14,
    "high": 18,
    "standard": 22,
    "compact": 26,
}


class FormatPresetSpec(msgspec.Struct, frozen=True):
    """Static definition of a 3D offline video format preset."""

    preset_id: str
    label: str
    default_extension: str
    allowed_extensions: tuple[str, ...]
    bit_depth: int
    supports_hdr10: bool
    hw_candidates: tuple[str, ...]
    sw_candidates: tuple[str, ...]
    default_pix_fmt: str
    hdr_pix_fmt: str


FORMAT_PRESETS: Final[dict[str, FormatPresetSpec]] = {
    "h264_hw": FormatPresetSpec(
        preset_id="h264_hw",
        label="H.264 (Hardware QSV/NVENC/AMF/MF)",
        default_extension=".mp4",
        allowed_extensions=(".mp4", ".mov", ".mkv"),
        bit_depth=8,
        supports_hdr10=False,
        hw_candidates=("h264_qsv", "h264_nvenc", "h264_amf", "h264_mf"),
        sw_candidates=("libopenh264", "libx264", "mpeg4"),
        default_pix_fmt="yuv420p",
        hdr_pix_fmt="yuv420p",
    ),
    "h264_sw": FormatPresetSpec(
        preset_id="h264_sw",
        label="H.264 (Software)",
        default_extension=".mp4",
        allowed_extensions=(".mp4", ".mov", ".mkv"),
        bit_depth=8,
        supports_hdr10=False,
        hw_candidates=(),
        sw_candidates=("libopenh264", "libx264", "mpeg4"),
        default_pix_fmt="yuv420p",
        hdr_pix_fmt="yuv420p",
    ),
    "hevc_10bit": FormatPresetSpec(
        preset_id="hevc_10bit",
        label="H.265 / HEVC 10-bit (SDR & HDR10 PQ)",
        default_extension=".mp4",
        allowed_extensions=(".mp4", ".mov", ".mkv"),
        bit_depth=10,
        supports_hdr10=True,
        hw_candidates=("hevc_qsv", "hevc_nvenc", "hevc_amf", "hevc_mf"),
        sw_candidates=("libx265",),
        default_pix_fmt="yuv420p10le",
        hdr_pix_fmt="yuv420p10le",
    ),
    "prores_422_hq": FormatPresetSpec(
        preset_id="prores_422_hq",
        label="Apple ProRes 422 HQ 10-bit (LGPL Mastering)",
        default_extension=".mov",
        allowed_extensions=(".mov",),
        bit_depth=10,
        supports_hdr10=True,
        hw_candidates=(),
        sw_candidates=("prores_ks", "prores_aw", "prores"),
        default_pix_fmt="yuv422p10le",
        hdr_pix_fmt="yuv422p10le",
    ),
}

CODEC_PRESET_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    (FORMAT_PRESETS["h264_hw"].label, "h264_qsv_or_sw"),
    (FORMAT_PRESETS["hevc_10bit"].label, "hevc_10bit"),
    (FORMAT_PRESETS["prores_422_hq"].label, "prores_422_hq"),
)


class AudioPresetSpec(msgspec.Struct, frozen=True):
    """Audio muxing codec preset."""

    preset_id: str
    codec_name: str
    bit_rate: int
    sample_rate: int = 48000
    channels: int = 2
    sample_format: str = "fltp"


AUDIO_PRESETS: Final[dict[str, AudioPresetSpec]] = {
    "aac_320": AudioPresetSpec("aac_320", "aac", 320_000, 48000, 2, "fltp"),
    "aac_256": AudioPresetSpec("aac_256", "aac", 256_000, 48000, 2, "fltp"),
    "aac_192": AudioPresetSpec("aac_192", "aac", 192_000, 48000, 2, "fltp"),
    "flac": AudioPresetSpec("flac", "flac", 0, 48000, 2, "s16"),
    "pcm_s16le": AudioPresetSpec("pcm_s16le", "pcm_s16le", 0, 48000, 2, "s16"),
    "none": AudioPresetSpec("none", "", 0, 48000, 2, "fltp"),
}


# =============================================================================
# Exceptions & Typed Configuration / Reports
# =============================================================================


class VideoExportError(RuntimeError):
    """Raised when offline PyAV video encoding, muxing, or verification fails."""


class VideoExportCancelledError(VideoExportError):
    """Raised when an offline export is cleanly cancelled by the caller."""


class VideoExportSettings(msgspec.Struct, frozen=True):
    """Immutable broadcast-grade 3D offline video export request."""

    output_path: str
    width: int = 1920
    height: int = 1080
    fps_num: int = 60
    fps_den: int = 1
    start_seconds: float = 0.0
    end_seconds: float = 10.0
    format_preset: str = "h264_hw"
    quality_tier: str = "high"
    color_space: str = COLOR_SPACE_SDR_REC709
    render_pixel_format: str = ""
    hdr_white_nits: float = 203.0
    hdr_peak_nits: float = 1000.0
    audio_preset: str = "aac_256"
    audio_path: str = ""
    audio_timeline_start: float = 0.0
    prefer_hardware: bool = True
    lgpl_only: bool = False
    faststart: bool = True
    verify_output: bool = True
    warmup_frames: int = 0

    def fps_fraction(self) -> Fraction:
        return Fraction(max(1, int(self.fps_num)), max(1, int(self.fps_den)))

    def duration_seconds(self) -> float:
        return max(0.0, float(self.end_seconds) - float(self.start_seconds))

    def total_frames(self) -> int:
        duration = self.duration_seconds()
        if duration <= 0.0:
            return 0
        fps = self.fps_fraction()
        return max(1, round(duration * float(fps)))

    def effective_pixel_format(self) -> str:
        if self.render_pixel_format:
            return self.render_pixel_format
        if self.color_space == COLOR_SPACE_HDR10_PQ:
            return "rgba16f"
        preset = FORMAT_PRESETS.get(self.format_preset)
        if preset is not None and preset.bit_depth >= 10:
            return "rgba16f"
        return "rgba8"

    def normalized(self) -> VideoExportSettings:
        preset_key = self.format_preset.strip().lower() or "h264_hw"
        spec = FORMAT_PRESETS.get(preset_key)
        raw_out = self.output_path.strip()
        if raw_out and spec is not None and not Path(raw_out).suffix:
            raw_out = f"{raw_out}{spec.default_extension}"
        audio_key = self.audio_preset.strip().lower() or "aac_256"
        if spec is not None and spec.preset_id == "prores_422_hq" and audio_key == "flac":
            audio_key = "pcm_s16le"
        return VideoExportSettings(
            output_path=raw_out,
            width=int(self.width),
            height=int(self.height),
            fps_num=int(self.fps_num),
            fps_den=int(self.fps_den),
            start_seconds=float(self.start_seconds),
            end_seconds=float(self.end_seconds),
            format_preset=preset_key,
            quality_tier=self.quality_tier.strip().lower() or "high",
            color_space=self.color_space.strip().lower() or COLOR_SPACE_SDR_REC709,
            render_pixel_format=self.render_pixel_format.strip().lower(),
            hdr_white_nits=float(self.hdr_white_nits),
            hdr_peak_nits=float(self.hdr_peak_nits),
            audio_preset=audio_key,
            audio_path=self.audio_path.strip(),
            audio_timeline_start=float(self.audio_timeline_start),
            prefer_hardware=bool(self.prefer_hardware),
            lgpl_only=bool(self.lgpl_only),
            faststart=bool(self.faststart),
            verify_output=bool(self.verify_output),
            warmup_frames=max(0, int(self.warmup_frames)),
        )

    def _validate_path_and_timing(self, errors: list[str]) -> None:
        if not self.output_path:
            errors.append("output_path must not be empty")
        else:
            if self.output_path.startswith(("\\\\", "//")):
                errors.append("UNC network paths are not permitted for direct video export")
            out_path = Path(self.output_path)
            if not out_path.is_absolute():
                errors.append("output_path must be an absolute path")
            if ".." in out_path.parts:
                errors.append("output_path must not contain parent '..' traversal segments")

        if not (16 <= self.width <= 7680) or self.width % 2 != 0:
            errors.append(f"width must be an even integer in [16, 7680], got {self.width}")
        if not (16 <= self.height <= 4320) or self.height % 2 != 0:
            errors.append(f"height must be an even integer in [16, 4320], got {self.height}")

        if self.fps_num <= 0 or self.fps_den <= 0:
            errors.append("fps_num and fps_den must be positive integers")
        elif float(self.fps_num) / float(self.fps_den) > 240.0:
            errors.append("fps must not exceed 240.0")

        if not (math.isfinite(self.start_seconds) and math.isfinite(self.end_seconds)):
            errors.append("start_seconds and end_seconds must be finite numbers")
        elif self.start_seconds < 0.0:
            errors.append("start_seconds must be >= 0.0")
        elif self.end_seconds <= self.start_seconds:
            errors.append("end_seconds must be strictly greater than start_seconds")

    def _validate_format_and_hdr(self, errors: list[str]) -> None:
        spec = FORMAT_PRESETS.get(self.format_preset)
        if spec is None:
            errors.append(f"Unknown format_preset: {self.format_preset!r}")
        else:
            ext = Path(self.output_path).suffix.lower() if self.output_path else ""
            if ext and ext not in spec.allowed_extensions:
                errors.append(
                    f"Extension {ext!r} is incompatible with {spec.preset_id} "
                    f"(allowed: {', '.join(spec.allowed_extensions)})"
                )
            if self.color_space == COLOR_SPACE_HDR10_PQ and not spec.supports_hdr10:
                errors.append(f"HDR10 PQ requires a 10-bit preset (hevc_10bit or prores_422_hq), got {spec.preset_id}")

        if self.quality_tier not in QUALITY_TIER_VALUES:
            errors.append(f"Unknown quality_tier: {self.quality_tier!r}")
        if self.color_space not in VALID_COLOR_SPACES:
            errors.append(f"Unknown color_space: {self.color_space!r}")
        if self.render_pixel_format and self.render_pixel_format not in {"rgba8", "rgba16f", "rgb10a2_pq"}:
            errors.append(f"Unsupported render_pixel_format: {self.render_pixel_format!r}")

        if not (math.isfinite(self.hdr_white_nits) and 80.0 <= self.hdr_white_nits <= 500.0):
            errors.append("hdr_white_nits must be in [80, 500]")
        if not (math.isfinite(self.hdr_peak_nits) and 203.0 <= self.hdr_peak_nits <= 10000.0):
            errors.append("hdr_peak_nits must be in [203, 10000]")
        if self.hdr_peak_nits < self.hdr_white_nits:
            errors.append("hdr_peak_nits must be >= hdr_white_nits")

    def _validate_audio_options(self, errors: list[str]) -> None:
        if self.audio_preset not in AUDIO_PRESETS:
            errors.append(f"Unknown audio_preset: {self.audio_preset!r}")
        elif self.output_path and Path(self.output_path).suffix.lower() == ".mov" and self.audio_preset == "flac":
            errors.append("FLAC audio muxing is not supported in .mov containers (use pcm_s16le or aac)")
        if self.audio_path and self.audio_preset != "none" and not Path(self.audio_path).is_file():
            errors.append(f"audio_path does not exist: {self.audio_path}")

    def validation_errors(self) -> tuple[str, ...]:
        errors: list[str] = []
        self._validate_path_and_timing(errors)
        self._validate_format_and_hdr(errors)
        self._validate_audio_options(errors)
        return tuple(errors)

    def validate(self) -> None:
        errors = self.validation_errors()
        if errors:
            raise ValueError("; ".join(errors))


class ExportProgress(msgspec.Struct, frozen=True):
    """Per-frame progress snapshot emitted by `PyAvVideoExporter`."""

    frame_index: int
    total_frames: int
    show_seconds: float
    progress_ratio: float
    encoder_name: str
    stage: str = "rendering"


class MediaProbeReport(msgspec.Struct, frozen=True):
    """Pure-PyAV container & stream inspection report (replaces `ffprobe.exe`)."""

    path: str
    format_name: str
    file_size_bytes: int
    duration_seconds: float
    video_codec: str = ""
    width: int = 0
    height: int = 0
    pixel_format: str = ""
    video_frames: int = 0
    average_fps: float = 0.0
    color_primaries: int = 0
    color_trc: int = 0
    colorspace: int = 0
    color_range: int = 0
    audio_codec: str = ""
    audio_sample_rate: int = 0
    audio_channels: int = 0


class VideoExportResult(msgspec.Struct, frozen=True):
    """Outcome of a completed PyAV offline video export."""

    output_path: str
    encoder_used: str
    pixel_format_used: str
    color_space: str
    frames_written: int
    duration_seconds: float
    audio_muxed: bool
    elapsed_seconds: float
    probe: MediaProbeReport | None = None


# =============================================================================
# Encoder Probing & Codec Option Builders (LGPL-Safe)
# =============================================================================


def probe_available_encoders(*, lgpl_only: bool = False) -> tuple[str, ...]:
    """Return sorted video encoder names available in the installed PyAV FFmpeg runtime."""
    available = set(av.codecs_available)
    candidates = [
        "h264_qsv",
        "h264_nvenc",
        "h264_amf",
        "h264_mf",
        "libopenh264",
        "libx264",
        "mpeg4",
        "hevc_qsv",
        "hevc_nvenc",
        "hevc_amf",
        "hevc_mf",
        "libx265",
        "prores_ks",
        "prores_aw",
        "prores",
    ]
    result: list[str] = []
    for name in candidates:
        if name not in available:
            continue
        if lgpl_only and name in GPL_ONLY_ENCODERS:
            continue
        try:
            codec = av.codec.Codec(name, "w")
            if codec.is_encoder:
                result.append(name)
        except (av.error.FFmpegError, ValueError, RuntimeError):
            continue
    return tuple(result)


def select_encoder_candidates(settings: VideoExportSettings) -> tuple[str, ...]:
    """Build the ordered encoder fallback chain for `settings` filtered by PyAV availability."""
    spec = FORMAT_PRESETS.get(settings.format_preset)
    if spec is None:
        raise ValueError(f"Unknown format_preset: {settings.format_preset!r}")

    ordered: list[str] = []
    if settings.prefer_hardware:
        ordered.extend(spec.hw_candidates)
    ordered.extend(spec.sw_candidates)
    if not settings.prefer_hardware:
        ordered.extend(spec.hw_candidates)

    # For .mov 10-bit HEVC when lgpl_only filters out libx265 and HW is unavailable, allow ProRes HQ fallback
    ext = Path(settings.output_path).suffix.lower() if settings.output_path else spec.default_extension
    if spec.preset_id == "hevc_10bit" and ext == ".mov":
        ordered.extend(("prores_ks", "prores_aw"))

    available = set(probe_available_encoders(lgpl_only=settings.lgpl_only))
    deduped: list[str] = []
    for name in ordered:
        if name in available and name not in deduped:
            deduped.append(name)
    return tuple(deduped)


def _supported_pix_fmts(encoder_name: str) -> tuple[str, ...]:
    try:
        codec = av.codec.Codec(encoder_name, "w")
        formats = getattr(codec, "video_formats", None) or ()
        return tuple(str(fmt.name) for fmt in formats if getattr(fmt, "name", None))
    except (av.error.FFmpegError, ValueError, RuntimeError):
        return ()


def _pick_encoder_pix_fmt(encoder_name: str, settings: VideoExportSettings) -> str:
    spec = FORMAT_PRESETS[settings.format_preset]
    supported = _supported_pix_fmts(encoder_name)
    if encoder_name in {"prores_ks", "prores_aw", "prores"}:
        preferred = ("yuv422p10le", "yuv444p10le")
    elif spec.bit_depth >= 10 or settings.color_space == COLOR_SPACE_HDR10_PQ:
        if encoder_name in HARDWARE_ENCODERS:
            preferred = ("p010le", "yuv420p10le", "nv12", "yuv420p")
        else:
            preferred = ("yuv420p10le", "p010le", "yuv422p10le", "yuv420p")
    elif encoder_name in HARDWARE_ENCODERS:
        preferred = ("nv12", "yuv420p")
    else:
        preferred = ("yuv420p", "nv12")

    if supported:
        for candidate in preferred:
            if candidate in supported:
                return candidate
        return supported[0]
    return preferred[0]


def _build_codec_options(encoder_name: str, settings: VideoExportSettings) -> dict[str, str]:
    crf = QUALITY_TIER_VALUES.get(settings.quality_tier, 18)
    opts: dict[str, str] = {}
    if encoder_name == "libx264":
        opts = {"crf": str(crf), "preset": "medium"}
    elif encoder_name == "libx265":
        opts = {"crf": str(crf), "preset": "medium"}
        if settings.color_space == COLOR_SPACE_HDR10_PQ:
            opts["x265-params"] = "hdr-opt=1:repeat-headers=1:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc"
    elif encoder_name == "libopenh264":
        opts = {"profile": "high"}
    elif encoder_name in {"h264_qsv", "hevc_qsv"}:
        opts = {"global_quality": str(crf), "preset": "medium"}
    elif encoder_name in {"h264_nvenc", "hevc_nvenc"}:
        opts = {"rc": "vbr", "cq": str(crf), "preset": "p4"}
    elif encoder_name in {"h264_amf", "hevc_amf"}:
        opts = {"quality": "balanced"}
    elif encoder_name in {"h264_mf", "hevc_mf"}:
        opts = {"rate_control": "quality", "quality": str(max(1, min(100, 100 - crf * 2)))}
    elif encoder_name == "prores_ks":
        opts = {"profile": "3", "vendor": "apl0"}
    elif encoder_name == "prores_aw":
        opts = {"profile": "3"}
    elif encoder_name == "mpeg4":
        opts = {"qscale:v": str(max(2, min(10, round(crf / 3.0))))}
    return opts


def _apply_color_metadata(codec_ctx: Any, color_space: str) -> None:
    if color_space == COLOR_SPACE_HDR10_PQ:
        codec_ctx.color_primaries = _AVCOL_PRI_BT2020
        codec_ctx.color_trc = _AVCOL_TRC_SMPTE2084
        codec_ctx.colorspace = _AVCOL_SPC_BT2020_NCL
        codec_ctx.color_range = _AVCOL_RANGE_MPEG
    else:
        codec_ctx.color_primaries = _AVCOL_PRI_BT709
        codec_ctx.color_trc = _AVCOL_TRC_BT709
        codec_ctx.colorspace = _AVCOL_SPC_BT709
        codec_ctx.color_range = _AVCOL_RANGE_MPEG


# =============================================================================
# Pure-NumPy Pixel Conversion & Color Transforms (SDR Rec.709 & HDR10 PQ)
# =============================================================================

# Rec.709 linear RGB <-> Rec.2020 linear RGB (ITU-R BT.2087)
_REC709_TO_REC2020: Final[NDArray[np.float32]] = np.array(
    [
        [0.6274040, 0.3292820, 0.0433136],
        [0.0690970, 0.9195400, 0.0113612],
        [0.0163916, 0.0880132, 0.8955950],
    ],
    dtype=np.float32,
)
_REC2020_TO_REC709: Final[NDArray[np.float32]] = np.array(
    [
        [1.6604910, -0.5876411, -0.0728499],
        [-0.1245505, 1.1328999, -0.0083494],
        [-0.0181508, -0.1005789, 1.1187297],
    ],
    dtype=np.float32,
)

# SMPTE ST 2084 PQ constants
_PQ_M1: Final[float] = 2610.0 / 16384.0
_PQ_M2: Final[float] = (2523.0 / 4096.0) * 128.0
_PQ_C1: Final[float] = 3424.0 / 4096.0
_PQ_C2: Final[float] = (2413.0 / 4096.0) * 32.0
_PQ_C3: Final[float] = (2392.0 / 4096.0) * 32.0


def _aces_filmic_tonemap(linear_rgb: NDArray[np.float32]) -> NDArray[np.float32]:
    x = np.clip(linear_rgb, 0.0, 65504.0).astype(np.float32)
    mapped = (x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14)
    return np.clip(mapped, 0.0, 1.0).astype(np.float32)


def _linear_to_srgb(linear_rgb: NDArray[np.float32]) -> NDArray[np.float32]:
    x = np.clip(linear_rgb, 0.0, 1.0)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1.0 / 2.4) - 0.055).astype(np.float32)


def _srgb_to_linear(srgb: NDArray[np.float32]) -> NDArray[np.float32]:
    x = np.clip(srgb, 0.0, 1.0)
    return np.where(x <= 0.04045, x / 12.92, np.power((x + 0.055) / 1.055, 2.4)).astype(np.float32)


def _linear_to_pq(normalized_10k: NDArray[np.float32]) -> NDArray[np.float32]:
    y = np.clip(normalized_10k, 0.0, 1.0).astype(np.float64)
    ym1 = np.power(y, _PQ_M1)
    num = _PQ_C1 + _PQ_C2 * ym1
    den = 1.0 + _PQ_C3 * ym1
    return np.clip(np.power(num / den, _PQ_M2), 0.0, 1.0).astype(np.float32)


def _pq_to_linear(pq_norm: NDArray[np.float32]) -> NDArray[np.float32]:
    p = np.clip(pq_norm, 0.0, 1.0).astype(np.float64)
    pm2 = np.power(p, 1.0 / _PQ_M2)
    num = np.maximum(pm2 - _PQ_C1, 0.0)
    den = np.maximum(_PQ_C2 - _PQ_C3 * pm2, 1e-12)
    return np.clip(np.power(num / den, 1.0 / _PQ_M1), 0.0, 1.0).astype(np.float32)


def _unpack_rows(frame: OfflineRenderFrame, bpp: int) -> NDArray[np.uint8]:
    row_bytes = frame.width * bpp
    if frame.stride_bytes < row_bytes:
        raise VideoExportError(
            f"OfflineRenderFrame stride {frame.stride_bytes} < row bytes {row_bytes} "
            f"for {frame.width}x{frame.height} {frame.pixel_format}"
        )
    expected_len = frame.stride_bytes * frame.height
    if len(frame.pixels) < expected_len:
        raise VideoExportError(f"OfflineRenderFrame buffer truncated: {len(frame.pixels)} < {expected_len}")
    raw = np.frombuffer(frame.pixels, dtype=np.uint8, count=expected_len).reshape(frame.height, frame.stride_bytes)
    return np.ascontiguousarray(raw[:, :row_bytes])


def offline_frame_to_av_video_frame(
    frame: OfflineRenderFrame,
    *,
    color_space: str = COLOR_SPACE_SDR_REC709,
    hdr_white_nits: float = 203.0,
    hdr_peak_nits: float = 1000.0,
) -> av.VideoFrame:
    """Convert an `OfflineRenderFrame` (`rgba8`/`rgba16f`/`rgb10a2_pq`) to an `av.VideoFrame`."""
    fmt = frame.pixel_format.lower()
    if fmt == "rgba8":
        rgba = _unpack_rows(frame, 4).reshape(frame.height, frame.width, 4)
        rgb8 = np.ascontiguousarray(rgba[:, :, :3])
        if color_space == COLOR_SPACE_HDR10_PQ:
            lin709 = _srgb_to_linear(rgb8.astype(np.float32) / 255.0)
            lin2020 = np.clip(lin709 @ _REC709_TO_REC2020.T, 0.0, None)
            nits_norm = np.clip(lin2020 * (hdr_white_nits / 10000.0), 0.0, hdr_peak_nits / 10000.0)
            rgb16 = np.round(_linear_to_pq(nits_norm) * 65535.0).astype(np.uint16)
            return av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb16), format="rgb48le")
        return av.VideoFrame.from_ndarray(rgb8, format="rgb24")

    if fmt == "rgba16f":
        rgba_f16 = _unpack_rows(frame, 8).view(np.float16).reshape(frame.height, frame.width, 4)
        rgb_lin = np.nan_to_num(rgba_f16[:, :, :3].astype(np.float32), nan=0.0, posinf=100.0, neginf=0.0)
        if color_space == COLOR_SPACE_HDR10_PQ:
            lin2020 = np.clip(rgb_lin @ _REC709_TO_REC2020.T, 0.0, None)
            nits_norm = np.clip(lin2020 * (hdr_white_nits / 10000.0), 0.0, hdr_peak_nits / 10000.0)
            rgb16 = np.round(_linear_to_pq(nits_norm) * 65535.0).astype(np.uint16)
            return av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb16), format="rgb48le")
        srgb = _linear_to_srgb(_aces_filmic_tonemap(rgb_lin))
        rgb8 = np.round(srgb * 255.0).astype(np.uint8)
        return av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb8), format="rgb24")

    if fmt == "rgb10a2_pq":
        packed = _unpack_rows(frame, 4).view(np.uint32).reshape(frame.height, frame.width)
        r10 = (packed & np.uint32(0x3FF)).astype(np.uint16)
        g10 = ((packed >> np.uint32(10)) & np.uint32(0x3FF)).astype(np.uint16)
        b10 = ((packed >> np.uint32(20)) & np.uint32(0x3FF)).astype(np.uint16)
        if color_space == COLOR_SPACE_HDR10_PQ:
            rgb16 = np.stack(
                (
                    (r10 << np.uint16(6)) | (r10 >> np.uint16(4)),
                    (g10 << np.uint16(6)) | (g10 >> np.uint16(4)),
                    (b10 << np.uint16(6)) | (b10 >> np.uint16(4)),
                ),
                axis=-1,
            )
            return av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb16), format="rgb48le")
        pq_norm = np.stack((r10, g10, b10), axis=-1).astype(np.float32) / 1023.0
        lin2020 = _pq_to_linear(pq_norm) * (10000.0 / max(1.0, hdr_white_nits))
        lin709 = np.clip(lin2020 @ _REC2020_TO_REC709.T, 0.0, None).astype(np.float32)
        srgb = _linear_to_srgb(_aces_filmic_tonemap(lin709))
        rgb8 = np.round(srgb * 255.0).astype(np.uint8)
        return av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb8), format="rgb24")

    raise VideoExportError(f"Unsupported OfflineRenderFrame pixel_format: {frame.pixel_format!r}")


# =============================================================================
# Pure-PyAV Audio Muxer & Media Prober (Replaces ffmpeg.exe / ffprobe.exe)
# =============================================================================


def _encode_audio_pcm_stereo(
    container: Any,
    audio_stream: Any,
    pcm_stereo: NDArray[np.float32],
    *,
    sample_rate: int,
    target_format: str,
) -> None:
    """Encode a contiguous stereo float32 array `(N, 2)` into `audio_stream`."""
    total_samples = int(pcm_stereo.shape[0])
    if total_samples <= 0:
        return
    frame_size = int(getattr(audio_stream.codec_context, "frame_size", 0) or 1024)
    if frame_size <= 0:
        frame_size = 1024
    resampler = av.AudioResampler(format=target_format, layout="stereo", rate=sample_rate)
    pts = 0
    for start in range(0, total_samples, frame_size):
        chunk = pcm_stereo[start : start + frame_size]
        # Build packed float32 stereo frame (1, samples*2) for `flt`
        packed = np.ascontiguousarray(chunk, dtype=np.float32).reshape(1, -1)
        src_frame = av.AudioFrame.from_ndarray(packed, format="flt", layout="stereo")
        src_frame.sample_rate = sample_rate
        for resampled in resampler.resample(src_frame):
            resampled.pts = pts
            pts += resampled.samples
            for packet in audio_stream.encode(resampled):
                container.mux(packet)
    for resampled in resampler.resample(None):
        resampled.pts = pts
        pts += resampled.samples
        for packet in audio_stream.encode(resampled):
            container.mux(packet)
    for packet in audio_stream.encode(None):
        container.mux(packet)


def _decode_audio_window_stereo(
    audio_path: str,
    *,
    start_seconds: float,
    duration_seconds: float,
    audio_timeline_start: float,
    sample_rate: int = 48000,
) -> NDArray[np.float32]:
    """Decode & align `audio_path` onto `[start_seconds, start_seconds + duration_seconds]` as stereo float32."""
    total_target = max(1, round(duration_seconds * sample_rate))
    out = np.zeros((total_target, 2), dtype=np.float32)

    rel_start = float(start_seconds) - float(audio_timeline_start)
    rel_end = rel_start + float(duration_seconds)
    if rel_end <= 0.0:
        return out

    skip_samples = max(0, round(rel_start * sample_rate))
    lead_pad_samples = max(0, round(-rel_start * sample_rate))

    chunks: list[NDArray[np.float32]] = []
    collected = 0
    needed_decoded = skip_samples + max(0, total_target - lead_pad_samples)
    resampler = av.AudioResampler(format="flt", layout="stereo", rate=sample_rate)

    with av.open(audio_path, mode="r") as in_container:
        if not in_container.streams.audio:
            return out
        in_stream = in_container.streams.audio[0]
        for frame in in_container.decode(in_stream):
            for resampled in resampler.resample(frame):
                arr = resampled.to_ndarray()
                # Packed `flt` stereo has shape (1, samples*2)
                stereo = np.ascontiguousarray(arr, dtype=np.float32).reshape(-1, 2)
                chunks.append(stereo)
                collected += int(stereo.shape[0])
            if collected >= needed_decoded:
                break
        if collected < needed_decoded:
            for resampled in resampler.resample(None):
                arr = resampled.to_ndarray()
                stereo = np.ascontiguousarray(arr, dtype=np.float32).reshape(-1, 2)
                chunks.append(stereo)
                collected += int(stereo.shape[0])

    if not chunks:
        return out
    merged = np.concatenate(chunks, axis=0)
    if skip_samples >= merged.shape[0]:
        return out
    avail = merged[skip_samples:]
    copy_count = min(int(avail.shape[0]), total_target - lead_pad_samples)
    if copy_count > 0:
        out[lead_pad_samples : lead_pad_samples + copy_count] = avail[:copy_count]
    return out


def probe_media(path: str | Path, *, count_frames: bool = False) -> MediaProbeReport:
    """Inspect a rendered media container using PyAV directly (replaces `ffprobe.exe`)."""
    media_path = Path(path)
    if not media_path.is_file():
        raise FileNotFoundError(f"Media file not found: {media_path}")
    file_size = media_path.stat().st_size

    with av.open(str(media_path), mode="r") as container:
        fmt_name = str(container.format.name or "")
        duration_s = float(container.duration) / float(av.time_base) if container.duration else 0.0

        video_codec = ""
        width = 0
        height = 0
        pixel_format = ""
        video_frames = 0
        average_fps = 0.0
        color_primaries = 0
        color_trc = 0
        colorspace = 0
        color_range = 0

        if container.streams.video:
            vs = container.streams.video[0]
            ctx = vs.codec_context
            video_codec = str(ctx.name or "")
            width = int(ctx.width or 0)
            height = int(ctx.height or 0)
            pixel_format = str(ctx.pix_fmt or "")
            video_frames = int(vs.frames or 0)
            if vs.average_rate is not None:
                average_fps = float(vs.average_rate)
            color_primaries = int(getattr(ctx, "color_primaries", 0) or 0)
            color_trc = int(getattr(ctx, "color_trc", 0) or 0)
            colorspace = int(getattr(ctx, "colorspace", 0) or 0)
            color_range = int(getattr(ctx, "color_range", 0) or 0)
            if count_frames or video_frames <= 0:
                counted = 0
                for _pkt in container.demux(vs):
                    if _pkt.dts is not None or _pkt.pts is not None:
                        counted += 1
                if counted > 0:
                    video_frames = counted

        audio_codec = ""
        audio_sample_rate = 0
        audio_channels = 0
        if container.streams.audio:
            aus = container.streams.audio[0]
            actx = aus.codec_context
            audio_codec = str(actx.name or "")
            audio_sample_rate = int(actx.sample_rate or 0)
            audio_channels = int(actx.channels or 0)

    return MediaProbeReport(
        path=str(media_path),
        format_name=fmt_name,
        file_size_bytes=file_size,
        duration_seconds=duration_s,
        video_codec=video_codec,
        width=width,
        height=height,
        pixel_format=pixel_format,
        video_frames=video_frames,
        average_fps=average_fps,
        color_primaries=color_primaries,
        color_trc=color_trc,
        colorspace=colorspace,
        color_range=color_range,
        audio_codec=audio_codec,
        audio_sample_rate=audio_sample_rate,
        audio_channels=audio_channels,
    )


# =============================================================================
# Deterministic Offline Exporter (`PyAvVideoExporter`)
# =============================================================================


class PyAvVideoExporter:
    """Headless broadcast-grade 3D offline video exporter using PyAV and `IRender3DHost.render_offline_frame`.

    Deterministic stepping guarantees:
    - Exact rational timestamps `start_seconds + Fraction(i * fps_den, fps_num)`.
    - ALWAYS sets `OfflineRenderSpec.freeze_xess_fg = True` (never allows frame-generation jitter).
    - Atomic temp-file write + optional PyAV `probe_media()` verification + `os.replace()`.
    - Automatic encoder fallback across `select_encoder_candidates()` if a hardware encoder
      cannot initialize for the requested geometry/pixel format.
    """

    def __init__(
        self,
        render_host: IRender3DHost,
        *,
        playback_service: IPlaybackService | None = None,
        dmx_provider: Callable[[float, int], Sequence[DmxUniverseFrame]] | None = None,
        clock: IClock | None = None,
    ) -> None:
        self._render_host = render_host
        self._playback = playback_service
        self._dmx_provider = dmx_provider
        self._clock = clock

    def _now_s(self) -> float:
        if self._clock is not None:
            return self._clock.monotonic_s()
        return time.monotonic()

    def _dmx_frames_for(self, show_seconds: float, frame_index: int) -> tuple[DmxUniverseFrame, ...]:
        if self._dmx_provider is not None:
            return tuple(self._dmx_provider(show_seconds, frame_index))
        if self._playback is not None:
            evaluated = self._playback.evaluate_at(show_seconds)
            return tuple(evaluated[u] for u in sorted(evaluated))
        return ()

    def export(
        self,
        settings: VideoExportSettings,
        *,
        on_progress: Callable[[ExportProgress], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        encoder_override: str | None = None,
    ) -> VideoExportResult:
        """Render, encode, optionally mux audio, verify via PyAV, and atomically publish the video."""
        cfg = settings.normalized()
        cfg.validate()
        if not self._render_host.is_ready:
            raise VideoExportError("IRender3DHost is not ready for offline video export")

        candidates = (encoder_override,) if encoder_override else select_encoder_candidates(cfg)
        if not candidates:
            raise VideoExportError(
                f"No PyAV video encoder available for preset={cfg.format_preset!r} (lgpl_only={cfg.lgpl_only})"
            )

        out_path = Path(cfg.output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = out_path.with_name(f".{out_path.stem}.tmp.{os.getpid()}{out_path.suffix}")
        t0 = self._now_s()

        last_err: Exception | None = None
        for encoder_name in candidates:
            if tmp_path.exists():
                tmp_path.unlink()
            try:
                frames_written, pix_fmt_used, audio_muxed = self._encode_with_candidate(
                    cfg,
                    tmp_path=tmp_path,
                    encoder_name=encoder_name,
                    on_progress=on_progress,
                    is_cancelled=is_cancelled,
                )
            except VideoExportCancelledError:
                if tmp_path.exists():
                    tmp_path.unlink()
                raise
            except (av.error.FFmpegError, ValueError, RuntimeError, OSError) as exc:
                last_err = exc
                _LOG.warning("PyAV encoder %s failed (%s); trying next fallback", encoder_name, exc)
                if tmp_path.exists():
                    tmp_path.unlink()
                continue

            probe_report: MediaProbeReport | None = None
            if cfg.verify_output:
                probe_report = probe_media(tmp_path, count_frames=True)
                if probe_report.width != cfg.width or probe_report.height != cfg.height:
                    tmp_path.unlink(missing_ok=True)
                    raise VideoExportError(
                        f"Verification mismatch: expected {cfg.width}x{cfg.height}, "
                        f"got {probe_report.width}x{probe_report.height}"
                    )
                if probe_report.video_frames <= 0:
                    tmp_path.unlink(missing_ok=True)
                    raise VideoExportError("Verification failed: encoded container has 0 video frames")

            os.replace(tmp_path, out_path)
            if probe_report is not None:
                probe_report = msgspec.structs.replace(probe_report, path=str(out_path))
            return VideoExportResult(
                output_path=str(out_path),
                encoder_used=encoder_name,
                pixel_format_used=pix_fmt_used,
                color_space=cfg.color_space,
                frames_written=frames_written,
                duration_seconds=cfg.duration_seconds(),
                audio_muxed=audio_muxed,
                elapsed_seconds=max(0.0, self._now_s() - t0),
                probe=probe_report,
            )

        raise VideoExportError(f"All PyAV encoder candidates {candidates} failed for {cfg.format_preset!r}: {last_err}")

    def _encode_with_candidate(
        self,
        cfg: VideoExportSettings,
        *,
        tmp_path: Path,
        encoder_name: str,
        on_progress: Callable[[ExportProgress], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[int, str, bool]:
        fps_frac = cfg.fps_fraction()
        total_frames = cfg.total_frames()
        render_pix_fmt = cfg.effective_pixel_format()
        target_pix_fmt = _pick_encoder_pix_fmt(encoder_name, cfg)
        codec_opts = _build_codec_options(encoder_name, cfg)

        container_opts: dict[str, str] = {}
        ext = tmp_path.suffix.lower()
        if cfg.faststart and ext in {".mp4", ".mov"}:
            container_opts["movflags"] = "+faststart"

        want_audio = bool(cfg.audio_path and cfg.audio_preset != "none")
        audio_spec = AUDIO_PRESETS[cfg.audio_preset]
        audio_pcm: NDArray[np.float32] | None = None
        if want_audio:
            audio_pcm = _decode_audio_window_stereo(
                cfg.audio_path,
                start_seconds=cfg.start_seconds,
                duration_seconds=cfg.duration_seconds(),
                audio_timeline_start=cfg.audio_timeline_start,
                sample_rate=audio_spec.sample_rate,
            )

        # Deterministic history warmup frames (XeSS-FG strictly frozen)
        for warmup_idx in range(cfg.warmup_frames):
            if is_cancelled is not None and is_cancelled():
                raise VideoExportCancelledError("Video export cancelled during warmup")
            warmup_spec = OfflineRenderSpec(
                width=cfg.width,
                height=cfg.height,
                pixel_format=render_pix_fmt,
                frame_index=0,
                show_seconds=cfg.start_seconds,
                authored_seconds=cfg.start_seconds,
                hdr_white_nits=cfg.hdr_white_nits,
                hdr_peak_nits=cfg.hdr_peak_nits,
                freeze_xess_fg=True,
                advance_history=(warmup_idx > 0),
            )
            self._render_host.render_offline_frame(
                warmup_spec, self._dmx_frames_for(cfg.start_seconds, -1 - warmup_idx)
            )

        frames_written = 0
        audio_muxed = False
        with av.open(str(tmp_path), mode="w", options=container_opts) as container:
            video_stream = cast(Any, container.add_stream(encoder_name, rate=fps_frac))
            video_stream.width = cfg.width
            video_stream.height = cfg.height
            video_stream.pix_fmt = target_pix_fmt
            video_stream.time_base = Fraction(fps_frac.denominator, fps_frac.numerator)
            video_stream.options = codec_opts
            _apply_color_metadata(video_stream.codec_context, cfg.color_space)
            if ("hevc" in encoder_name or encoder_name == "libx265") and ext in {".mp4", ".mov"}:
                video_stream.codec_context.codec_tag = "hvc1"

            audio_stream: Any = None
            if want_audio and audio_spec.codec_name:
                audio_stream = cast(Any, container.add_stream(audio_spec.codec_name, rate=audio_spec.sample_rate))
                audio_stream.layout = "stereo"
                if audio_spec.bit_rate > 0:
                    audio_stream.bit_rate = audio_spec.bit_rate

            for frame_idx in range(total_frames):
                if is_cancelled is not None and is_cancelled():
                    raise VideoExportCancelledError(f"Video export cancelled at frame {frame_idx}/{total_frames}")
                frame_offset = float(Fraction(frame_idx * cfg.fps_den, cfg.fps_num))
                show_s = cfg.start_seconds + frame_offset
                dmx_frames = self._dmx_frames_for(show_s, frame_idx)
                spec = OfflineRenderSpec(
                    width=cfg.width,
                    height=cfg.height,
                    pixel_format=render_pix_fmt,
                    frame_index=frame_idx,
                    show_seconds=show_s,
                    authored_seconds=show_s,
                    hdr_white_nits=cfg.hdr_white_nits,
                    hdr_peak_nits=cfg.hdr_peak_nits,
                    freeze_xess_fg=True,
                    advance_history=True,
                )
                rendered = self._render_host.render_offline_frame(spec, dmx_frames)
                av_frame = offline_frame_to_av_video_frame(
                    rendered,
                    color_space=cfg.color_space,
                    hdr_white_nits=cfg.hdr_white_nits,
                    hdr_peak_nits=cfg.hdr_peak_nits,
                )
                if av_frame.format.name != target_pix_fmt:
                    av_frame = av_frame.reformat(format=target_pix_fmt)
                av_frame.pts = frame_idx
                av_frame.time_base = video_stream.time_base
                for packet in video_stream.encode(av_frame):
                    container.mux(packet)
                frames_written += 1

                if on_progress is not None:
                    on_progress(
                        ExportProgress(
                            frame_index=frames_written,
                            total_frames=total_frames,
                            show_seconds=show_s,
                            progress_ratio=min(1.0, frames_written / max(1, total_frames)),
                            encoder_name=encoder_name,
                            stage="rendering",
                        )
                    )

            for packet in video_stream.encode(None):
                container.mux(packet)

            if audio_stream is not None and audio_pcm is not None:
                if on_progress is not None:
                    on_progress(
                        ExportProgress(
                            frame_index=frames_written,
                            total_frames=total_frames,
                            show_seconds=cfg.end_seconds,
                            progress_ratio=0.98,
                            encoder_name=encoder_name,
                            stage="muxing_audio",
                        )
                    )
                _encode_audio_pcm_stereo(
                    container,
                    audio_stream,
                    audio_pcm,
                    sample_rate=audio_spec.sample_rate,
                    target_format=audio_spec.sample_format,
                )
                audio_muxed = True

        return frames_written, target_pix_fmt, audio_muxed


def preset_catalog_summary(*, lgpl_only: bool = False) -> Mapping[str, Any]:
    """Return a serializable summary of video export presets & locally available PyAV encoders."""
    return {
        "resolutions": dict(RESOLUTION_PRESETS),
        "fps": dict(FPS_PRESETS),
        "quality_tiers": dict(QUALITY_TIER_VALUES),
        "color_spaces": sorted(VALID_COLOR_SPACES),
        "formats": {k: msgspec.to_builtins(v) for k, v in FORMAT_PRESETS.items()},
        "audio_presets": {k: msgspec.to_builtins(v) for k, v in AUDIO_PRESETS.items()},
        "available_encoders": list(probe_available_encoders(lgpl_only=lgpl_only)),
    }


__all__ = [
    "AUDIO_PRESETS",
    "CODEC_PRESET_CHOICES",
    "COLOR_SPACE_HDR10_PQ",
    "COLOR_SPACE_SDR_REC709",
    "FORMAT_PRESETS",
    "FPS_LABELS",
    "FPS_PRESETS",
    "FPS_PRESET_CHOICES",
    "GPL_ONLY_ENCODERS",
    "HARDWARE_ENCODERS",
    "QUALITY_TIER_VALUES",
    "RESOLUTION_LABELS",
    "RESOLUTION_PRESETS",
    "RESOLUTION_PRESET_CHOICES",
    "VALID_COLOR_SPACES",
    "AudioPresetSpec",
    "ExportProgress",
    "FormatPresetSpec",
    "MediaProbeReport",
    "PyAvVideoExporter",
    "VideoExportCancelledError",
    "VideoExportError",
    "VideoExportResult",
    "VideoExportSettings",
    "offline_frame_to_av_video_frame",
    "preset_catalog_summary",
    "probe_available_encoders",
    "probe_media",
    "select_encoder_candidates",
]
