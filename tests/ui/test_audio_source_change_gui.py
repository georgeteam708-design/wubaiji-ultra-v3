"""Pending background analysis must not reattach after changing audio files."""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtCore import QThreadPool
from tests.harness import ScenarioHarness

from wubaiji.ui.panels.audio.source_bar import GlobalAudioSourceBar


@pytest.mark.gui
@pytest.mark.parametrize("replacement", ["b.wav", "a.wav"])
def test_switch_before_queued_analysis_completion(gui: Any, replacement: str) -> None:
    with ScenarioHarness(load_builtins=False) as h:
        bar = GlobalAudioSourceBar(h.ctx)
        finished: list[str] = []
        bar.analysis_finished.connect(finished.append)
        try:
            vm = bar.view_model
            vm.load_audio_file("a.wav")
            bar._analyze_btn.click()
            # The old worker has emitted, but the GUI has not yet consumed its result.
            assert QThreadPool.globalInstance().waitForDone(5000)
            vm.load_audio_file(replacement)
            assert bar._analyze_btn.isEnabled()
            gui.processEvents()
            assert vm.features is None
            assert not finished
            assert not any(topic == "audio.features_ready" for topic, _ in h.events.published)
            bar._analyze_btn.click()
            assert QThreadPool.globalInstance().waitForDone(5000)
            gui.processEvents()
            assert vm.features is not None
            assert len(finished) == 1
            vm.load_audio_file("c.wav")
            gui.processEvents()
            assert vm.features is None
        finally:
            bar.close()
