"""Switching audio must invalidate analysis without changing the previous source on failure."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import numpy as np
import pytest
import soundfile as sf
from tests.harness import ScenarioHarness

from wubaiji.domain.audio import AudioFeatures, MusicStructureEvent
from wubaiji.infrastructure.audio.capture import AudioEngine
from wubaiji.infrastructure.audio.mir_analyzer import MirAnalyzer
from wubaiji.ui.panels.audio.viewmodel import AudioSourceViewModel

pytestmark = pytest.mark.unit


def test_source_load_invalidates_audio_features_and_meters() -> None:
    with ScenarioHarness(load_builtins=False) as h:
        vm = AudioSourceViewModel(h.audio, h.ctx.session, h.events)
        vm.load_audio_file("a.wav")
        vm.apply_analyzed_features(AudioFeatures(bpm=144, beat_times=(0.25, 0.75)))
        vm.ingest_structure_event(MusicStructureEvent(bpm=144, section_label="chorus", rms=0.5))
        vm.begin_analysis()
        vm.load_audio_file("b.wav")
        assert h.events.published[-1] == ("audio.features_cleared", None)
        assert vm.features is None
        assert vm.beat_grid is None
        assert vm.bpm == h.ctx.session.document.metadata.bpm
        assert vm.vu_level == 0.0
        assert vm.section_label == "unknown"
        assert not vm.analyzing
        vm.dispose()


class _DeferredAnalyzer(MirAnalyzer):
    def __init__(self) -> None:
        super().__init__()
        self.started = Event()
        self.release = Event()

    def analyze_file(self, path: str | Path, *, use_neural: bool = True) -> AudioFeatures:
        if Path(path).name == "a.wav":
            self.started.set()
            assert self.release.wait(5.0)
            return AudioFeatures(bpm=141, beat_times=(0.25,))
        return AudioFeatures(bpm=110, beat_times=(0.4,))


def test_late_analysis_cannot_overwrite_current_engine_grid(tmp_path: Path) -> None:
    first, second = tmp_path / "a.wav", tmp_path / "b.wav"
    for path in (first, second):
        sf.write(path, np.zeros(800, dtype=np.float32), 8000)
    analyzer = _DeferredAnalyzer()
    with analyzer, AudioEngine(mir_analyzer=analyzer) as engine:
        vm = AudioSourceViewModel(engine)
        vm.load_audio_file(str(first))
        with ThreadPoolExecutor(max_workers=1) as pool:
            old = pool.submit(engine.extract_features, str(first))
            try:
                assert analyzer.started.wait(5.0)
                vm.load_audio_file(str(second))
                active = vm.analyze_beat_this()
                assert active is not None
            finally:
                analyzer.release.set()
            assert old.result(timeout=5.0).bpm == 141
        assert engine.beat_grid() == active.beat_grid()
        with pytest.raises(FileNotFoundError):
            vm.load_audio_file(str(tmp_path / "missing.wav"))
        assert vm.loaded_path == str(second)
        assert vm.features is active
        assert engine.beat_grid() == active.beat_grid()
