"""Offline contracts for the original stage cues. No Qt, playback or audio device."""

from __future__ import annotations

import filecmp
import wave
from pathlib import Path
from types import MappingProxyType
from typing import Final

import numpy as np
import pytest

pytestmark = pytest.mark.unit

ASSETS: Final = Path(__file__).resolve().parents[2] / "assets/ui_mode_audio/Wubaiji"
RATE: Final = 44_100
FULL_SCALE: Final = 1 << 15
MAX_PEAK: Final = 0.256
DURATION_MS: Final = MappingProxyType(
    {
        "hover": 104,
        "select": 154,
        "place": 236,
        "brush": 186,
        "cancel": 212,
        "map": 410,
        "enter": 640,
        "zoom": 510,
        "launch": 1240,
    }
)


def read_pcm(cue: str, directory: Path = ASSETS) -> np.ndarray:
    """Return stereo samples in integer code units, widened before abs, squaring or summing."""
    frames = round(RATE * DURATION_MS[cue] / 1000)
    with wave.open(str(directory / f"{cue}.wav"), "rb") as stream:
        assert stream.getcomptype() == "NONE", cue
        assert (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) == (2, 2, RATE), cue
        assert stream.getnframes() == frames, cue
        data = stream.readframes(frames + 1)
    assert len(data) == frames * 4, cue
    return np.frombuffer(data, dtype="<i2").reshape(frames, 2).astype(np.float64)


@pytest.mark.parametrize("cue", tuple(DURATION_MS))
def test_stereo_cue_has_clean_boundaries_and_signal(cue: str) -> None:
    samples = read_pcm(cue)
    assert np.all(samples[[0, -1]] == 0)
    assert np.max(np.abs(samples)) <= MAX_PEAK * FULL_SCALE
    # One signed PCM code tolerates integer quantisation without prescribing an artistic level.
    assert np.max(np.abs(samples.mean(axis=0))) <= 1.0
    left, right = samples.T
    for name, signal in (("left", left), ("right", right), ("mid", (left + right) / 2), ("side", (left - right) / 2)):
        assert signal.std() > 1.0, (cue, name)


def test_three_overlapping_cues_have_sample_headroom_at_arbitrary_offsets() -> None:
    peaks = np.stack([np.abs(read_pcm(cue)).max(axis=0) for cue in DURATION_MS])
    # Triangle inequality, including three copies of the same cue aligned at their peak.
    worst = 3 * peaks.max(axis=0) / FULL_SCALE
    assert np.all(worst <= 3 * MAX_PEAK)
    assert np.all(worst < 1.0)


def test_repeated_generation_matches_every_shipped_wav(tmp_path: Path) -> None:
    from tools.generate_world_sounds import generate

    first, second = tmp_path / "first", tmp_path / "second"
    for destination in (first, second):
        destination.mkdir()
        generate(destination)
    for directory in (ASSETS, first, second):
        assert {p.name for p in directory.glob("*.wav")} == {f"{cue}.wav" for cue in DURATION_MS}
    for cue in DURATION_MS:
        name = f"{cue}.wav"
        assert filecmp.cmp(first / name, second / name, shallow=False), cue
        # A different FFT build may round a near-halfway sample to its neighbouring PCM code.
        delta = np.abs(read_pcm(cue, first) - read_pcm(cue))
        assert delta.max() <= 1.0, (cue, delta.max())
