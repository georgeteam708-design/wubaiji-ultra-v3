"""Consolidated offline MIR pipeline (pure `scipy`/`numpy` DSP + optional `beat_this` + `diskcache`).

Replaces 6 overlapping legacy analyzers (`audio_features.py`, `deep_music_analysis.py`,
`enhanced_bpm.py`, `music_structure_analyzer.py`, `neural_beats.py`, `section_boundaries.py`)
with one deterministic, disk-cached L3 infrastructure module.

Zero `librosa`, zero `numba`, zero `llvmlite`, zero Qt, zero global singletons!
- Release builds save ~102 MB by relying solely on `numpy` + `scipy` + `soundfile` + `soxr`
  (with PyAV `av` fallback for MP3/M4A/AAC/MP4 audio).
- Optional out-of-process `beat_this` runtime (`<5s` magnetic beat & downbeat landmarks) runs
  in its isolated venv with pinned SHA-256 checkpoint verification so PyTorch never enters
  the main application process.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import logging
import math
import os
import subprocess
import sys
from collections.abc import Sequence
from multiprocessing.shared_memory import SharedMemory
from pathlib import Path
from typing import Any, Final, Protocol, runtime_checkable

import diskcache
import msgspec
import numpy as np
import soundfile as sf
import soxr
from numpy.typing import NDArray

from wubaiji.domain.audio import (
    AUDIO_FEATURE_VERSION,
    AUDIO_INSTRUMENTS,
    AudioFeatures,
    BeatGrid,
    MusicStructureEvent,
)

_LOG = logging.getLogger(__name__)

ANALYSIS_SAMPLE_RATE: Final[int] = 22050
STFT_N_FFT: Final[int] = 2048
STFT_HOP: Final[int] = 512
DEFAULT_MIN_BPM: Final[float] = 60.0
DEFAULT_MAX_BPM: Final[float] = 200.0
DEFAULT_MIN_SECTION_GAP_S: Final[float] = 8.0

# Pinned optional out-of-process BeatThis 1.1.0 runtime constants
BEAT_THIS_RUNTIME_VERSION: Final[str] = "1.1.0"
BEAT_THIS_CHECKPOINT_NAME: Final[str] = "beat_this-small0.ckpt"
BEAT_THIS_CHECKPOINT_SHA256: Final[str] = "6074be2c4d490c5f6101fcc374a1ec72ae93456e23bb6019783b849f5dc7d47b"
BEAT_THIS_CHECKPOINT_BYTES: Final[int] = 8_451_101


@runtime_checkable
class IBeatTracker(Protocol):
    """Pluggable beat/downbeat detector (e.g. out-of-process `beat_this` or test fake)."""

    def is_available(self) -> bool: ...

    def track_beats(self, samples: NDArray[np.float32], sample_rate: int) -> BeatGrid | None: ...


def file_sha256(path: str | Path) -> str:
    """Compute streaming SHA-256 hex digest for deterministic MIR cache keys."""
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest().lower()


def load_mono_audio(
    path: str | Path,
    *,
    target_sr: int | None = None,
) -> tuple[NDArray[np.float32], int, float]:
    """Load an audio file as contiguous mono float32 PCM via `soundfile` (+ PyAV fallback) and `soxr`.

    Returns `(samples_mono_f32, sample_rate, duration_seconds)`.
    """
    audio_path = Path(path)
    if not audio_path.is_file():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    samples: NDArray[np.float32] | None = None
    native_sr: int = 0
    try:
        raw, sr = sf.read(str(audio_path), dtype="float32", always_2d=True)
        native_sr = int(sr)
        samples = np.ascontiguousarray(raw.mean(axis=1, dtype=np.float32))
    except (sf.LibsndfileError, RuntimeError, OSError):
        samples, native_sr = _decode_audio_via_pyav(audio_path)

    if samples is None or samples.size == 0 or native_sr <= 0:
        raise ValueError(f"Audio file contains no decodable samples: {audio_path}")

    duration_s = float(samples.size) / float(native_sr)
    if target_sr is not None and target_sr > 0 and native_sr != target_sr:
        resampled = soxr.resample(samples, native_sr, target_sr, quality="HQ")
        samples = np.ascontiguousarray(resampled, dtype=np.float32)
        native_sr = int(target_sr)
    return samples, native_sr, duration_s


def _decode_audio_via_pyav(path: Path) -> tuple[NDArray[np.float32], int]:
    """Decode compressed audio containers (MP3/M4A/AAC/MP4) cleanly using LGPL PyAV."""
    import av

    chunks: list[NDArray[np.float32]] = []
    sample_rate = 44100
    with av.open(str(path), mode="r") as container:
        audio_streams = container.streams.audio
        if not audio_streams:
            raise ValueError(f"No audio stream found in {path}")
        stream = audio_streams[0]
        sample_rate = int(stream.rate or 44100)
        resampler = av.AudioResampler(format="flt", layout="mono", rate=sample_rate)
        for frame in container.decode(stream):
            for out_frame in resampler.resample(frame):
                arr = np.asarray(out_frame.to_ndarray(), dtype=np.float32).reshape(-1)
                if arr.size:
                    chunks.append(arr)
        for out_frame in resampler.resample(None):
            arr = np.asarray(out_frame.to_ndarray(), dtype=np.float32).reshape(-1)
            if arr.size:
                chunks.append(arr)
    if not chunks:
        return np.zeros(0, dtype=np.float32), sample_rate
    return np.ascontiguousarray(np.concatenate(chunks), dtype=np.float32), sample_rate


# =============================================================================
# Optional Out-of-Process `beat_this` Neural Beat Tracker
# =============================================================================

_BEAT_THIS_WORKER_SCRIPT: Final[str] = """
import hashlib, json, os, sys
from contextlib import closing
from importlib.metadata import version
from multiprocessing.shared_memory import SharedMemory
path, digest, byte_count, release, rate, segment, *shape = sys.argv[1:]
with open(path, "rb") as ckpt:
    if os.fstat(ckpt.fileno()).st_size != int(byte_count):
        raise ValueError("Unexpected BeatThis checkpoint size")
    if hashlib.file_digest(ckpt, "sha256").hexdigest() != digest:
        raise ValueError("Unexpected BeatThis checkpoint SHA-256")
    if version("beat-this") != release:
        raise ValueError("Unexpected BeatThis inference package")
    ckpt.seek(0)
    import numpy
    import torch
    from beat_this.inference import Audio2Beats
    model = Audio2Beats(checkpoint_path=ckpt, device="cpu", dbn=False)
with closing(SharedMemory(name=segment, track=False)) as mem:
    samples = numpy.ndarray(tuple(map(int, shape)), dtype="<f4", buffer=mem.buf)
    try:
        beats, downbeats = model(samples, int(rate))
    finally:
        del samples
print(json.dumps([beats.tolist(), downbeats.tolist()], allow_nan=False))
"""


class BeatThisSubprocessTracker:
    """Isolated out-of-process `beat_this` tracker (zero PyTorch in main process)."""

    def __init__(self, *, runtime_root: Path | None = None, timeout_s: float = 120.0) -> None:
        self._runtime_root = runtime_root
        self._timeout_s = float(timeout_s)

    def _resolve_runtime(self) -> tuple[Path, Path] | None:
        root = self._runtime_root
        if root is None:
            local = os.environ.get("LOCALAPPDATA")
            if not local:
                return None
            root = Path(local) / "WubaijiUltra" / "beat-this" / BEAT_THIS_RUNTIME_VERSION
        python_exe = root / "Scripts" / "python.exe" if sys.platform == "win32" else root / "bin" / "python"
        checkpoint = root / BEAT_THIS_CHECKPOINT_NAME
        if python_exe.is_file() and checkpoint.is_file():
            return python_exe, checkpoint
        return None

    def is_available(self) -> bool:
        return self._resolve_runtime() is not None

    def track_beats(self, samples: NDArray[np.float32], sample_rate: int) -> BeatGrid | None:
        runtime = self._resolve_runtime()
        if runtime is None or samples.size == 0:
            return None
        python_exe, checkpoint = runtime
        arr = np.ascontiguousarray(samples, dtype="<f4")
        payload = memoryview(arr).cast("B")
        mem = SharedMemory(create=True, size=payload.nbytes)
        try:
            buf = mem.buf
            if buf is None:
                raise RuntimeError("SharedMemory buffer unavailable")
            buf[: payload.nbytes] = payload
            cmd = [
                str(python_exe),
                "-I",
                "-B",
                "-c",
                _BEAT_THIS_WORKER_SCRIPT,
                str(checkpoint),
                BEAT_THIS_CHECKPOINT_SHA256,
                str(BEAT_THIS_CHECKPOINT_BYTES),
                BEAT_THIS_RUNTIME_VERSION,
                str(int(sample_rate)),
                mem.name,
                *(str(dim) for dim in arr.shape),
            ]
            proc = subprocess.run(
                cmd,
                cwd=str(python_exe.parent),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=self._timeout_s,
                creationflags=int(getattr(subprocess, "CREATE_NO_WINDOW", 0)),
                check=True,
            )
            beats_raw, downbeats_raw = json.loads(proc.stdout.decode("utf-8"))
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            _LOG.debug("Optional beat_this worker unavailable/failed, falling back to pure-scipy DSP: %s", exc)
            return None
        finally:
            mem.close()
            mem.unlink()

        beats = tuple(float(t) for t in beats_raw)
        downbeats = tuple(float(t) for t in downbeats_raw)
        if not beats:
            return None
        intervals = np.diff(np.asarray(beats, dtype=np.float64))
        valid_iv = intervals[intervals > 0.15]
        bpm = float(60.0 / np.median(valid_iv)) if valid_iv.size else 120.0
        bpm = max(DEFAULT_MIN_BPM, min(DEFAULT_MAX_BPM, bpm))
        bpb = _infer_beats_per_bar(beats, downbeats)
        return BeatGrid(bpm=round(bpm, 3), beats_per_bar=bpb, beat_times=beats, downbeat_times=downbeats)


def _infer_beats_per_bar(beats: Sequence[float], downbeats: Sequence[float]) -> int:
    if len(downbeats) < 2 or len(beats) < 4:
        return 4
    counts: list[int] = []
    bt = np.asarray(beats, dtype=np.float64)
    for left, right in itertools.pairwise(downbeats):
        n = int(np.sum((bt >= left - 0.04) & (bt < right - 0.04)))
        if 2 <= n <= 7:
            counts.append(n)
    if not counts:
        return 4
    return round(float(np.median(counts)))


# =============================================================================
# Pure `scipy` / `numpy` DSP MIR Engine (Zero `librosa` / `numba` / `llvmlite`)
# =============================================================================


def _compute_stft_and_rms(
    samples: NDArray[np.float32],
    sample_rate: int,
    *,
    n_fft: int = STFT_N_FFT,
    hop_length: int = STFT_HOP,
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """Compute Hann STFT magnitude, frequency axis, frame times, and per-frame RMS purely with SciPy/NumPy."""
    from scipy.signal import stft

    y = np.asarray(samples, dtype=np.float64)
    if y.size < n_fft:
        y = np.pad(y, (0, n_fft - y.size), mode="constant")

    freqs, times, zxx = stft(
        y,
        fs=float(sample_rate),
        window="hann",
        nperseg=n_fft,
        noverlap=n_fft - hop_length,
        boundary="zeros",
        padded=True,
    )
    mag = np.abs(zxx).astype(np.float64, copy=False)
    n_frames = mag.shape[1]

    # Frame-aligned RMS over Hann-centered windows
    pad = n_fft // 2
    y_pad = np.pad(y, (pad, pad + hop_length), mode="constant")
    rms = np.empty(n_frames, dtype=np.float64)
    for idx in range(n_frames):
        start = idx * hop_length
        seg = y_pad[start : start + n_fft]
        rms[idx] = math.sqrt(float(np.mean(seg * seg))) if seg.size else 0.0
    return mag, freqs.astype(np.float64, copy=False), times.astype(np.float64, copy=False), rms


def _compute_onset_envelope(mag: NDArray[np.float64]) -> NDArray[np.float64]:
    """Half-wave rectified log-spectral flux onset strength envelope."""
    from scipy.ndimage import gaussian_filter1d

    log_mag = np.log1p(10.0 * mag)
    diff = np.diff(log_mag, axis=1, prepend=log_mag[:, :1])
    pos = np.maximum(diff, 0.0)
    onset = np.mean(pos, axis=0)
    # Remove slow baseline drift via local moving median/gaussian subtraction
    if onset.size > 8:
        baseline = gaussian_filter1d(onset, sigma=4.0)
        onset = np.maximum(onset - 0.5 * baseline, 0.0)
    peak = float(onset.max()) if onset.size else 0.0
    if peak > 1e-12:
        onset = onset / peak
    return onset


def _estimate_bpm_scipy(
    onset_env: NDArray[np.float64],
    frame_rate: float,
    *,
    min_bpm: float = DEFAULT_MIN_BPM,
    max_bpm: float = DEFAULT_MAX_BPM,
    prior_bpm: float = 120.0,
) -> float:
    """Estimate BPM from onset envelope using biased autocorrelation + log-Gaussian tempo prior."""
    n = onset_env.size
    if n < 16 or float(onset_env.max()) <= 1e-9:
        return 120.0

    centered = onset_env - float(np.mean(onset_env))
    # FFT-based linear autocorrelation (exact, O(N log N))
    fft_len = 1 << (2 * n - 1).bit_length()
    spec = np.fft.rfft(centered, n=fft_len)
    ac = np.fft.irfft(spec * np.conj(spec), n=fft_len)[:n]
    if ac[0] <= 1e-12:
        return 120.0
    ac = ac / ac[0]

    min_lag = max(2, math.floor(60.0 * frame_rate / max_bpm))
    max_lag = min(n - 2, math.ceil(60.0 * frame_rate / min_bpm))
    if max_lag <= min_lag:
        return 120.0

    lags = np.arange(min_lag, max_lag + 1, dtype=np.float64)
    bpms = 60.0 * frame_rate / lags
    # Mild log-Gaussian prior favoring musically standard tempos around 120 BPM (sigma = 1.0 octave)
    prior = np.exp(-0.5 * (np.log2(bpms / prior_bpm) / 1.0) ** 2)
    scores = np.maximum(ac[min_lag : max_lag + 1], 0.0) * prior

    best_rel = int(np.argmax(scores))
    if scores[best_rel] <= 1e-9:
        return 120.0
    best_lag = float(min_lag + best_rel)

    # Parabolic peak interpolation for sub-frame BPM accuracy
    if 0 < best_rel < len(scores) - 1:
        y0, y1, y2 = float(scores[best_rel - 1]), float(scores[best_rel]), float(scores[best_rel + 1])
        denom = y0 - 2.0 * y1 + y2
        if abs(denom) > 1e-12:
            delta = max(-0.5, min(0.5, 0.5 * (y0 - y2) / denom))
            best_lag += delta

    bpm = 60.0 * frame_rate / best_lag
    return round(float(max(min_bpm, min(max_bpm, bpm))), 2)


def _track_beats_dp(
    onset_env: NDArray[np.float64],
    times: NDArray[np.float64],
    bpm: float,
    frame_rate: float,
    duration_s: float,
    *,
    tightness: float = 100.0,
) -> tuple[float, ...]:
    """Ellis (2007) dynamic-programming beat tracker snapped to onset strength peaks."""
    from scipy.ndimage import gaussian_filter1d

    n = onset_env.size
    period_frames = max(2.0, 60.0 * frame_rate / max(DEFAULT_MIN_BPM, bpm))
    if n < 4 or float(onset_env.max()) <= 1e-9:
        step = 60.0 / max(DEFAULT_MIN_BPM, bpm)
        count = max(1, math.floor(duration_s / step))
        return tuple(round(i * step, 6) for i in range(count) if i * step < duration_s)

    # Mild Gaussian smoothing so adjacent frames share onset peak energy cleanly
    local_score = gaussian_filter1d(onset_env, sigma=max(0.5, period_frames / 32.0))
    cum_score = np.zeros(n, dtype=np.float64)
    backlink = np.full(n, -1, dtype=np.int64)

    lo_off = max(1, round(period_frames * 0.5))
    hi_off = max(lo_off + 1, round(period_frames * 2.0))
    offsets = np.arange(lo_off, hi_off + 1, dtype=np.float64)
    penalties = -tightness * (np.log(offsets / period_frames) ** 2)

    for i in range(n):
        start_j = i - hi_off
        end_j = i - lo_off
        if end_j < 0:
            cum_score[i] = local_score[i]
            continue
        valid_start = max(0, start_j)
        # Align penalty slice: for j in [valid_start..end_j], offset = i - j in [lo_off .. i - valid_start]
        slice_len = end_j - valid_start + 1
        prev_scores = cum_score[valid_start : end_j + 1]
        # Reverse penalties because offsets increase as j decreases
        cand = prev_scores + penalties[slice_len - 1 :: -1]
        best_pos = int(np.argmax(cand))
        if cand[best_pos] > 0.0:
            cum_score[i] = local_score[i] + cand[best_pos]
            backlink[i] = valid_start + best_pos
        else:
            cum_score[i] = local_score[i]

    # Start backtracking from the strongest tail beat candidate
    tail_start = max(0, n - round(period_frames * 1.5))
    cursor = tail_start + int(np.argmax(cum_score[tail_start:]))
    beat_indices: list[int] = []
    while cursor >= 0:
        beat_indices.append(cursor)
        nxt = int(backlink[cursor])
        if nxt >= cursor:
            break
        cursor = nxt
    beat_indices.reverse()

    beat_times = [round(float(times[idx]), 6) for idx in beat_indices if 0.0 <= float(times[idx]) < duration_s]
    # Deduplicate/monotonic guard
    dedup: list[float] = []
    for t in beat_times:
        if not dedup or t > dedup[-1] + 0.05:
            dedup.append(t)
    return tuple(dedup)


def _detect_sections_scipy(
    beat_times: Sequence[float],
    beat_matrix: NDArray[np.float64],
    *,
    min_gap_s: float = DEFAULT_MIN_SECTION_GAP_S,
) -> tuple[float, ...]:
    """Pure SciPy/NumPy checkerboard-kernel novelty section boundary detector on beat-sync features."""
    from scipy.signal import find_peaks

    n_beats = len(beat_times)
    if n_beats < 16 or beat_matrix.shape[0] != n_beats:
        return ()

    # Standardize columns
    mean = beat_matrix.mean(axis=0, keepdims=True)
    std = beat_matrix.std(axis=0, keepdims=True) + 1e-9
    normed = (beat_matrix - mean) / std
    row_norms = np.linalg.norm(normed, axis=1, keepdims=True) + 1e-9
    unit = normed / row_norms
    ssm = unit @ unit.T  # Cosine self-similarity matrix (N x N)

    # Checkerboard kernel of half-width L beats (default 8 beats = 2 bars)
    half = min(8, max(4, n_beats // 6))
    kernel_size = 2 * half
    coords = np.linspace(-1.0, 1.0, kernel_size)
    gx, gy = np.meshgrid(coords, coords)
    gauss = np.exp(-(gx * gx + gy * gy) / 0.5)
    checker = np.ones((kernel_size, kernel_size), dtype=np.float64)
    checker[:half, half:] = -1.0
    checker[half:, :half] = -1.0
    kernel = checker * gauss

    novelty = np.zeros(n_beats, dtype=np.float64)
    for idx in range(half, n_beats - half):
        patch = ssm[idx - half : idx + half, idx - half : idx + half]
        novelty[idx] = float(np.sum(patch * kernel))
    novelty = np.maximum(novelty, 0.0)
    peak = float(novelty.max())
    if peak <= 1e-9:
        return ()
    novelty /= peak

    avg_beat_s = float(np.median(np.diff(np.asarray(beat_times, dtype=np.float64))))
    min_dist_beats = max(4, round(min_gap_s / max(0.1, avg_beat_s)))
    peaks, _props = find_peaks(novelty, distance=min_dist_beats, prominence=0.18, height=0.25)

    out: list[float] = []
    for p_idx in peaks:
        t = float(beat_times[int(p_idx)])
        if not out or (t - out[-1]) >= min_gap_s:
            out.append(round(t, 4))
    return tuple(out)


def analyze_pcm(
    samples: NDArray[np.float32],
    sample_rate: int,
    *,
    source_sha256: str = "",
    beat_tracker: IBeatTracker | None = None,
    use_neural: bool = True,
    min_section_gap_s: float = DEFAULT_MIN_SECTION_GAP_S,
) -> AudioFeatures:
    """Run deterministic MIR extraction on mono float32 PCM using pure SciPy/NumPy (+ optional neural tracker)."""
    pcm = np.ascontiguousarray(samples, dtype=np.float32).reshape(-1)
    if pcm.size == 0 or sample_rate <= 0:
        raise ValueError("Cannot analyze empty audio buffer or non-positive sample_rate")
    duration_s = float(pcm.size) / float(sample_rate)

    # Optionally resample to analysis rate (22050 Hz) for deterministic STFT bands and speed
    if sample_rate != ANALYSIS_SAMPLE_RATE:
        work_pcm = np.ascontiguousarray(
            soxr.resample(pcm, sample_rate, ANALYSIS_SAMPLE_RATE, quality="HQ"),
            dtype=np.float32,
        )
        work_sr = ANALYSIS_SAMPLE_RATE
    else:
        work_pcm = pcm
        work_sr = sample_rate

    mag, freqs, times, rms = _compute_stft_and_rms(work_pcm, work_sr)
    frame_rate = float(work_sr) / float(STFT_HOP)
    onset_env = _compute_onset_envelope(mag)

    # 3-band spectral energies (matching legacy AudioFeatures low/mid/high definitions)
    low_mask = (freqs >= 20.0) & (freqs < 250.0)
    mid_mask = (freqs >= 250.0) & (freqs < 2000.0)
    high_mask = (freqs >= 2000.0) & (freqs < 10000.0)
    low = mag[low_mask].mean(axis=0) if np.any(low_mask) else np.zeros(mag.shape[1], dtype=np.float64)
    mid = mag[mid_mask].mean(axis=0) if np.any(mid_mask) else np.zeros(mag.shape[1], dtype=np.float64)
    high = mag[high_mask].mean(axis=0) if np.any(high_mask) else np.zeros(mag.shape[1], dtype=np.float64)
    raw_flux = np.sqrt(np.sum(np.diff(mag, axis=1, prepend=mag[:, :1]) ** 2, axis=0))

    # Beat grid: optional neural `beat_this` first, pure SciPy DP fallback
    grid: BeatGrid | None = None
    if use_neural and beat_tracker is not None and beat_tracker.is_available():
        grid = beat_tracker.track_beats(pcm, sample_rate)

    if grid is not None and grid.beat_times:
        bpm = float(grid.bpm)
        beats_per_bar = int(grid.beats_per_bar)
        beat_times = tuple(t for t in grid.beat_times if 0.0 <= t < duration_s)
    else:
        bpm = _estimate_bpm_scipy(onset_env, frame_rate)
        beats_per_bar = 4
        beat_times = _track_beats_dp(onset_env, times, bpm, frame_rate, duration_s)

    rms_max = float(rms.max()) or 1.0
    low_max = float(low.max()) or 1.0
    mid_max = float(mid.max()) or 1.0
    high_max = float(high.max()) or 1.0
    flux_max = float(raw_flux.max()) or 1.0

    beat_strength: list[float] = []
    band_energy: list[tuple[float, float, float]] = []
    onset_flux: list[float] = []
    beat_feat_rows: list[list[float]] = []

    n_frames = len(times)
    for idx, t in enumerate(beat_times):
        t_end = beat_times[idx + 1] if idx + 1 < len(beat_times) else min(duration_s, t + 60.0 / max(60.0, bpm))
        fi = int(np.clip(np.searchsorted(times, t), 0, n_frames - 1))
        fj = int(np.clip(np.searchsorted(times, t_end), fi, n_frames - 1))
        seg_rms = float(rms[fi : fj + 1].max()) / rms_max
        seg_flux = float(raw_flux[fi : fj + 1].max()) / flux_max
        b_low = float(low[fi]) / low_max
        b_mid = float(mid[fi]) / mid_max
        b_high = float(high[fi]) / high_max
        beat_strength.append(round(seg_rms, 5))
        band_energy.append((round(b_low, 5), round(b_mid, 5), round(b_high, 5)))
        onset_flux.append(round(seg_flux, 5))
        beat_feat_rows.append([seg_rms, b_low, b_mid, b_high, seg_flux])

    beat_matrix = np.asarray(beat_feat_rows, dtype=np.float64) if beat_feat_rows else np.zeros((0, 5), dtype=np.float64)
    section_boundaries = _detect_sections_scipy(beat_times, beat_matrix, min_gap_s=min_section_gap_s)

    curve_times = tuple(round(float(v), 5) for v in times)
    energy_curve = tuple(round(float(v / rms_max), 5) for v in rms)
    rms_curve = tuple(round(float(v), 6) for v in rms)
    band_curve = tuple(
        (round(float(low[k] / low_max), 5), round(float(mid[k] / mid_max), 5), round(float(high[k] / high_max), 5))
        for k in range(n_frames)
    )
    onset_curve = tuple(round(float(v / flux_max), 5) for v in raw_flux)

    return AudioFeatures(
        version=AUDIO_FEATURE_VERSION,
        bpm=round(float(bpm), 2),
        beats_per_bar=beats_per_bar,
        beat_times=beat_times,
        beat_strength=tuple(beat_strength),
        band_energy=tuple(band_energy),
        onset_flux=tuple(onset_flux),
        section_boundaries=section_boundaries,
        duration=round(duration_s, 6),
        curve_times=curve_times,
        energy_curve=energy_curve,
        rms_curve=rms_curve,
        band_curve=band_curve,
        onset_curve=onset_curve,
        source_sha256=source_sha256,
    )


def build_structure_events(features: AudioFeatures) -> tuple[MusicStructureEvent, ...]:
    """Convert offline `AudioFeatures` into magnetic beat/bar/section `MusicStructureEvent` markers."""
    if not features.beat_times:
        return ()

    boundaries = sorted(features.section_boundaries)
    seg_starts = [0.0, *boundaries]
    seg_ends = [*boundaries, max(features.duration, features.beat_times[-1] + 0.5)]
    n_segs = len(seg_starts)

    # Label each musical section by relative energy & position
    seg_energies: list[float] = []
    for s_lo, s_hi in zip(seg_starts, seg_ends, strict=True):
        vals = [
            features.beat_strength[i]
            for i, bt in enumerate(features.beat_times)
            if s_lo <= bt < s_hi and i < len(features.beat_strength)
        ]
        seg_energies.append(sum(vals) / len(vals) if vals else 0.0)
    median_e = float(np.median(seg_energies)) if seg_energies else 0.5

    seg_labels: list[str] = []
    for idx, e in enumerate(seg_energies):
        if idx == 0 and n_segs > 2 and e <= median_e:
            seg_labels.append("intro")
        elif idx == n_segs - 1 and n_segs > 2 and e <= median_e:
            seg_labels.append("outro")
        elif e >= median_e * 1.25:
            seg_labels.append("drop" if idx > 0 and seg_energies[idx - 1] < e * 0.85 else "chorus")
        elif idx + 1 < n_segs and seg_energies[idx + 1] > e * 1.25:
            seg_labels.append("build")
        elif e <= median_e * 0.65:
            seg_labels.append("breakdown")
        else:
            seg_labels.append("verse")

    events: list[MusicStructureEvent] = []
    prev_label = ""
    bpb = max(1, features.beats_per_bar)
    for beat_idx, bt in enumerate(features.beat_times):
        seg_idx = 0
        for s_i, s_lo in enumerate(seg_starts):
            if bt >= s_lo - 1e-6:
                seg_idx = s_i
        label = seg_labels[seg_idx]
        sec_age = max(0.0, bt - seg_starts[seg_idx])
        strength = features.beat_strength[beat_idx] if beat_idx < len(features.beat_strength) else 0.0
        b_low, b_mid, b_high = (
            features.band_energy[beat_idx] if beat_idx < len(features.band_energy) else (0.0, 0.0, 0.0)
        )
        flux = features.onset_flux[beat_idx] if beat_idx < len(features.onset_flux) else 0.0
        bands8 = (b_low, b_low, b_mid * 0.9, b_mid, b_high * 0.8, b_high, b_high * 0.7, b_high * 0.5)
        instruments = {
            "kick": min(1.0, b_low * (0.6 + 0.4 * flux)),
            "snare": min(1.0, b_mid * flux),
            "hihat": min(1.0, b_high * flux),
            "bass": b_low,
            "melody": b_mid,
            "pad": max(0.0, b_mid * (1.0 - 0.5 * flux)),
        }
        # Ensure exact AUDIO_INSTRUMENTS key coverage
        instruments = {k: float(instruments.get(k, 0.0)) for k in AUDIO_INSTRUMENTS}
        if label != prev_label and prev_label:
            ev_type = "section_change"
        elif beat_idx % bpb == 0:
            ev_type = "bar_change"
        else:
            ev_type = "beat"
        events.append(
            MusicStructureEvent(
                t=bt,
                event_type=ev_type,
                rms=strength,
                peak=min(1.0, strength * 1.15),
                bands=bands8,
                bpm=features.bpm,
                beat_phase=0.0,
                is_beat=True,
                instruments=instruments,
                section_label=label,
                section_age=round(sec_age, 4),
                energy_short=strength,
                energy_long=seg_energies[seg_idx],
                novelty=flux,
                prev_section=prev_label,
                bar_number=beat_idx // bpb,
                beat_in_bar=beat_idx % bpb,
                beats_per_bar=bpb,
                bar_energy=seg_energies[seg_idx],
                has_audio=True,
            )
        )
        prev_label = label
    return tuple(events)


# =============================================================================
# Consolidated Disk-Cached MIR Analyzer Class
# =============================================================================


class MirAnalyzer:
    """Single consolidated offline MIR analyzer with deterministic `diskcache` persistence."""

    def __init__(
        self,
        *,
        cache_dir: str | Path | None = None,
        beat_tracker: IBeatTracker | None = None,
        min_section_gap_s: float = DEFAULT_MIN_SECTION_GAP_S,
    ) -> None:
        self._beat_tracker = beat_tracker if beat_tracker is not None else BeatThisSubprocessTracker()
        self._min_section_gap_s = float(min_section_gap_s)
        self._cache: diskcache.Cache | None = diskcache.Cache(str(Path(cache_dir))) if cache_dir is not None else None
        self._memory_cache: dict[str, AudioFeatures] = {}
        self.cache_hits: int = 0
        self.cache_misses: int = 0

    @staticmethod
    def build_cache_key(sha256_hex: str, *, use_neural: bool) -> str:
        mode = "neural" if use_neural else "dsp"
        return f"{sha256_hex}:v{AUDIO_FEATURE_VERSION}:{mode}"

    def analyze_file(self, path: str | Path, *, use_neural: bool = True) -> AudioFeatures:
        """Analyze an audio file with deterministic disk + memory caching."""
        audio_path = Path(path)
        sha = file_sha256(audio_path)
        neural_effective = bool(use_neural and self._beat_tracker.is_available())
        key = self.build_cache_key(sha, use_neural=neural_effective)

        cached = self._memory_cache.get(key)
        if cached is not None:
            self.cache_hits += 1
            return cached

        if self._cache is not None:
            raw_bytes: Any = self._cache.get(key)
            if isinstance(raw_bytes, (bytes, bytearray)):
                try:
                    decoded = msgspec.json.decode(raw_bytes, type=AudioFeatures)
                    if decoded.version == AUDIO_FEATURE_VERSION:
                        self._memory_cache[key] = decoded
                        self.cache_hits += 1
                        return decoded
                except msgspec.DecodeError as exc:
                    _LOG.debug("Ignoring stale MIR diskcache entry %s: %s", key, exc)

        self.cache_misses += 1
        samples, sr, _dur = load_mono_audio(audio_path)
        features = analyze_pcm(
            samples,
            sr,
            source_sha256=sha,
            beat_tracker=self._beat_tracker,
            use_neural=neural_effective,
            min_section_gap_s=self._min_section_gap_s,
        )
        self._memory_cache[key] = features
        if self._cache is not None:
            self._cache.set(key, msgspec.json.encode(features))
        return features

    def analyze_samples(
        self,
        samples: NDArray[np.float32],
        sample_rate: int,
        *,
        use_neural: bool = False,
    ) -> AudioFeatures:
        """Analyze an in-memory mono float32 PCM buffer directly."""
        return analyze_pcm(
            samples,
            sample_rate,
            beat_tracker=self._beat_tracker,
            use_neural=use_neural,
            min_section_gap_s=self._min_section_gap_s,
        )

    def clear_cache(self) -> None:
        self._memory_cache.clear()
        if self._cache is not None:
            self._cache.clear()

    def close(self) -> None:
        if self._cache is not None:
            self._cache.close()
            self._cache = None

    def __enter__(self) -> MirAnalyzer:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


__all__ = [
    "ANALYSIS_SAMPLE_RATE",
    "BEAT_THIS_CHECKPOINT_BYTES",
    "BEAT_THIS_CHECKPOINT_NAME",
    "BEAT_THIS_CHECKPOINT_SHA256",
    "BEAT_THIS_RUNTIME_VERSION",
    "DEFAULT_MAX_BPM",
    "DEFAULT_MIN_BPM",
    "DEFAULT_MIN_SECTION_GAP_S",
    "STFT_HOP",
    "STFT_N_FFT",
    "BeatThisSubprocessTracker",
    "IBeatTracker",
    "MirAnalyzer",
    "analyze_pcm",
    "build_structure_events",
    "file_sha256",
    "load_mono_audio",
]
