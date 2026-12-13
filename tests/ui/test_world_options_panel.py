"""Exercise the embedded stage options with isolated settings and widget-local Qt input."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from itertools import combinations
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QWidget
from tests.harness import ScenarioHarness

from wubaiji.domain.enums import RenderBackendKind
from wubaiji.infrastructure._wb3d_wire import CommandPayloadKind, Wb3dWireCodec
from wubaiji.infrastructure.world_quality import QUALITY_PRESETS, WorldQuality
from wubaiji.ports.fakes import FakeRender3DHost
from wubaiji.ui.shell._world_home import raised
from wubaiji.ui.shell._world_options import WorldOptions
from wubaiji.ui.shell._world_options_art import Preview
from wubaiji.ui.shell._world_options_preferences import WorldPreferences, load_preferences
from wubaiji.ui.shell.sound_fx import UiSoundPlayer
from wubaiji.ui.theme.icons import resolve_repo_root
from wubaiji.ui.theme.motion import is_reduced_motion, set_reduced_motion
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui
_KEY = Qt.Key
_PAGES = (
    ("preset", "aa", "scale", "bloom", "shadows"),
    ("ssr", "reflection", "splash", "rain"),
    ("sound", "volume", "music_volume", "reduced_motion"),
)
_LISTEN = ("listen", "listen_map", "listen_place")


def _inspection(query: bytes) -> bytes:
    state = {
        "backend": "native_cpp_dx12",
        "totalFrames": 17,
        "intelPlatform": {
            "renderResolution": [1920, 1080],
            "outputResolution": [1920, 1080],
            "viewportResolution": [1920, 1080],
        },
        "quality": {"upscaleMode": "native", "bloom": True, "ssrEnabled": True, "renderScale": 1.0},
        "hdr": {"active": False},
        "b390_framegen": {"requested_fg_mode": "off", "rcas_sharpness": 0.25},
    }
    request = Wb3dWireCodec.decode_envelope(query)
    return Wb3dWireCodec.encode_reply_generic_json(json.dumps(state), query_id=request.request_id)


class _SilentPlayer(UiSoundPlayer):
    """Keep the real mute and volume logic while avoiding multimedia devices."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(enabled=False, parent=parent)
        self.requests: list[tuple[str, float]] = []

    def play_world(self, cue: str) -> bool:
        self.requests.append((cue, self.volume))
        return not self.is_muted

    def play_mode_switch(self) -> bool:
        return False


class _MusicLevels:
    """Record normalized game music gain without constructing an audio backend."""

    def __init__(self) -> None:
        self.volume = 0.75
        self.changes: list[float] = []

    def set_volume(self, level: float) -> None:
        assert 0.0 <= level <= 1.0
        self.volume = level
        self.changes.append(level)


class OptionsStage(QWidget):
    """Minimal window with the same options lifecycle as the host."""

    def __init__(self, harness: ScenarioHarness) -> None:
        super().__init__()
        self.host3d = FakeRender3DHost(backend_kind=RenderBackendKind.DX12_WARP)
        self.host3d.query_handler = _inspection
        self.ctx = replace(harness.ctx, render3d=self.host3d)
        self.orbit = SimpleNamespace(active=False)
        self.runtime_driver = SimpleNamespace(scene_pending=False)
        self.sound_player = _SilentPlayer(parent=self)
        self.world = SimpleNamespace(music=_MusicLevels())
        self.panel = WorldOptions(self, self)
        self.panel.hide()
        raised(self.panel)
        self.panel.dismissed.connect(self.close_panel)
        self.panel.apply_preferences()

    def begin(self, width: int = 900, height: int = 620) -> None:
        self.resize(width, height)
        self.panel.setGeometry(self.rect())
        self.panel.show()
        self.panel.raise_()
        self.panel.begin()
        QApplication.processEvents()

    def close_panel(self) -> None:
        self.panel.reset()
        self.panel.hide()

    def button(self, name: str) -> QAbstractButton:
        button = self.panel.findChild(QAbstractButton, "worldOptions_" + name)
        assert button is not None, name
        return button

    def preview(self) -> Preview:
        widget = self.panel.findChild(Preview, "worldOptions_preview")
        assert widget is not None
        return widget

    def key(self, key: Qt.Key, mods: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier) -> None:
        focused = self.focusWidget()
        assert focused is not None
        assert self.panel is focused or self.panel.isAncestorOf(focused)
        QTest.keyClick(focused, key, mods)
        QApplication.processEvents()


@pytest.fixture
def stage(gui: QApplication, monkeypatch: pytest.MonkeyPatch) -> Iterator[OptionsStage]:
    monkeypatch.setenv("WUBAIJI_REDUCED_MOTION", "0")
    set_reduced_motion(None)
    with ScenarioHarness(load_builtins=False) as harness:
        project = harness.ctx.session.document
        window = OptionsStage(harness)
        try:
            apply_master_stylesheet(window)
            window.show()
            window.activateWindow()
            gui.processEvents()
            yield window
            assert harness.ctx.session.document is project
            assert not harness.sent_dmx_frames()
        finally:
            window.close_panel()
            window.sound_player.close()
            window.host3d.close()
            window.close()
            window.deleteLater()
            gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            gui.processEvents()
            set_reduced_motion(None)


def _bounds(stage: OptionsStage, name: str) -> QRect:
    panel = stage.panel
    button = stage.button(name)
    rect = QRect(button.mapTo(panel, QPoint()), button.size())
    detail = (panel.size(), name, rect)
    assert button.isVisible(), detail
    assert button.accessibleName() or button.text(), detail
    assert button.focusPolicy() & Qt.FocusPolicy.TabFocus, detail
    assert rect.isValid(), detail
    assert panel.rect().contains(rect), detail
    hit = panel.childAt(rect.center())
    assert hit is button or (hit is not None and button.isAncestorOf(hit)), detail
    return rect


def test_pages_remain_embedded_and_reachable_at_compact_and_full_sizes(stage: OptionsStage) -> None:
    panel = stage.panel
    assert not panel.isWindow()
    for width, height in ((900, 620), (620, 430), (760, 500), (900, 620)):
        stage.begin(width, height)
        assert panel.size() == QSize(width, height)
        for index, names in enumerate(_PAGES):
            stage.button(f"tab_{index}").click()
            QApplication.processEvents()
            extra = _LISTEN if index == 2 else ()
            buttons = ("tab_0", "tab_1", "tab_2", *names, *extra, "defaults", "cancel", "apply")
            rects = [_bounds(stage, name) for name in buttons]
            for first, second in combinations(rects, 2):
                assert not first.intersects(second), (panel.size(), first, second)
            assert not panel.grab().isNull()
        stage.close_panel()


def test_keyboard_navigation_and_cancel_do_not_fire_stage_shortcuts(stage: OptionsStage) -> None:
    dismissed = QSignalSpy(stage.panel.dismissed)
    shortcuts = [QShortcut(QKeySequence(key), stage) for key in (_KEY.Key_Space, _KEY.Key_Escape, _KEY.Key_Home)]
    activations = [QSignalSpy(shortcut.activated) for shortcut in shortcuts]
    stage.begin()
    assert stage.focusWidget() is stage.button("preset")
    stage.key(_KEY.Key_Down)
    assert stage.focusWidget() is stage.button("aa")
    stage.key(_KEY.Key_Up)
    assert stage.focusWidget() is stage.button("preset")
    stage.key(_KEY.Key_E)
    assert stage.focusWidget() is stage.button("ssr")
    stage.key(_KEY.Key_PageUp)
    assert stage.focusWidget() is stage.button("preset")
    stage.key(_KEY.Key_PageDown)
    stage.key(_KEY.Key_E)
    assert stage.focusWidget() is stage.button("sound")
    stage.key(_KEY.Key_Space)
    assert stage.sound_player.enabled
    stage.key(_KEY.Key_Down)
    stage.key(_KEY.Key_Home)
    assert stage.sound_player.is_muted
    assert stage.sound_player.volume == 0
    stage.key(_KEY.Key_Escape)
    assert all(spy.count() == 0 for spy in activations)
    assert dismissed.count() == 1
    assert not stage.panel.isVisible()
    assert not stage.sound_player.enabled
    assert stage.sound_player.volume == pytest.approx(0.35)
    assert not stage.ctx.settings.all_keys()


def test_options_block_editor_shortcuts_only_while_open(stage: OptionsStage) -> None:
    bindings = ("Delete", "Ctrl+X", "Ctrl+Z", "Ctrl+C", "Ctrl+V", "Ctrl+Y", "S", "Ctrl+Shift+F8")
    sequences = [QKeySequence(text) for text in bindings]
    shortcuts = [QShortcut(sequence, stage) for sequence in sequences]
    activations = [QSignalSpy(shortcut.activated) for shortcut in shortcuts]
    stage.begin()
    preview = stage.preview()
    before = preview.split
    targets: list[QWidget] = [stage.button("preset"), stage.button("tab_1"), stage.button("apply"), stage.panel]
    if preview.comparing:
        targets.append(preview)
    for target in targets:
        target.setFocus()
        for sequence, spy in zip(sequences, activations, strict=True):
            QTest.keySequence(target, sequence)
            assert spy.count() == 0, (target.objectName(), sequence.toString())
        for chord in ("Ctrl+Home", "Ctrl+Q", "Ctrl+Space", "Ctrl+Shift+Return"):
            QTest.keySequence(target, QKeySequence(chord))
            assert stage.panel.isVisible(), chord
            assert stage.focusWidget() is target, chord
        assert preview.split == before
    assert not stage.host3d.submitted_commands_fb
    assert not stage.ctx.settings.all_keys()
    stage.key(_KEY.Key_Escape)
    assert stage.panel.isHidden()
    stage.setFocus()
    for sequence, spy in zip(sequences, activations, strict=True):
        QTest.keySequence(stage, sequence)
        assert spy.count() == 1, sequence.toString()


def test_tab_cycle_excludes_hidden_pages_and_stage_controls(stage: OptionsStage) -> None:
    outside = QWidget(stage)
    outside.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    outside.show()
    stage.begin()
    for index, page in enumerate(_PAGES):
        stage.button(f"tab_{index}").click()
        for name in page:
            assert stage.focusWidget() is stage.button(name)
            stage.key(_KEY.Key_Tab)
        if index == 2:
            for name in _LISTEN:
                assert stage.focusWidget() is stage.button(name)
                stage.key(_KEY.Key_Tab)
        elif stage.preview().comparing:
            assert stage.focusWidget() is stage.preview()
            stage.key(_KEY.Key_Tab)
        for name in ("defaults", "cancel", "apply", "tab_0", "tab_1", "tab_2"):
            assert stage.focusWidget() is stage.button(name)
            stage.key(_KEY.Key_Tab)
        assert stage.focusWidget() is stage.button(page[0])
        stage.key(_KEY.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
        assert stage.focusWidget() is stage.button("tab_2")


def test_sound_zero_and_motion_persist_only_after_apply_and_defaults_are_reversible(stage: OptionsStage) -> None:
    dismissed = QSignalSpy(stage.panel.dismissed)
    stage.begin()
    stage.button("tab_2").click()
    stage.key(_KEY.Key_Return)
    stage.key(_KEY.Key_Down)
    stage.key(_KEY.Key_End)
    assert stage.sound_player.volume == 1.0
    stage.key(_KEY.Key_Left)
    assert stage.sound_player.volume == pytest.approx(0.95)
    stage.key(_KEY.Key_Home)
    stage.key(_KEY.Key_Down)
    assert stage.focusWidget() is stage.button("music_volume")
    stage.key(_KEY.Key_Down)
    assert stage.focusWidget() is stage.button("reduced_motion")
    stage.key(_KEY.Key_Right)
    assert is_reduced_motion()
    assert not stage.ctx.settings.all_keys()
    stage.key(_KEY.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert dismissed.count() == 1
    expected = WorldPreferences(sound=True, volume=0, reduced_motion=True)
    assert load_preferences(stage) == expected
    stage.sound_player.set_volume(0.75)
    stage.sound_player.set_enabled(False)
    set_reduced_motion(None)
    stage.panel.apply_preferences()
    assert stage.sound_player.enabled
    assert stage.sound_player.volume == 0
    assert is_reduced_motion()
    stage.begin()
    stage.button("defaults").click()
    assert not stage.sound_player.enabled
    assert stage.sound_player.volume == pytest.approx(0.35)
    assert not is_reduced_motion()
    assert load_preferences(stage) == expected
    stage.close_panel()
    stage.panel.reset()
    assert dismissed.count() == 1
    assert stage.sound_player.enabled
    assert stage.sound_player.volume == 0
    assert is_reduced_motion()
    stage.begin()
    stage.button("defaults").click()
    stage.button("apply").click()
    assert dismissed.count() == 2
    assert load_preferences(stage) == WorldPreferences(quality=WorldQuality())


def test_music_preview_is_independent_of_cue_gain_and_cancel_restores_both(stage: OptionsStage) -> None:
    music = stage.world.music
    player = stage.sound_player
    assert music.volume == pytest.approx(0.24)
    stage.begin(620, 430)
    stage.button("tab_2").click()
    stage.button("music_volume").setFocus()
    stage.key(_KEY.Key_Right)
    assert music.changes[-1] == pytest.approx(0.29)
    assert not player.enabled
    assert not player.requests
    stage.key(_KEY.Key_End)
    assert music.volume == 1.0
    stage.key(_KEY.Key_Home)
    assert music.volume == 0
    stage.button("sound").click()
    stage.button("volume").setFocus()
    stage.key(_KEY.Key_Left)
    stage.button("listen_map").click()
    assert player.requests[-1] == ("map", 0.30)
    assert music.volume == 0
    assert not stage.ctx.settings.all_keys()
    stage.key(_KEY.Key_Escape)
    assert music.volume == pytest.approx(0.24)
    assert not player.enabled
    assert player.volume == pytest.approx(0.35)
    assert not stage.ctx.settings.all_keys()


def test_music_drag_to_zero_survives_apply_reload_and_reversible_defaults(stage: OptionsStage) -> None:
    music = stage.world.music
    stage.begin()
    stage.button("tab_2").click()
    slider = stage.button("music_volume")
    left = Qt.MouseButton.LeftButton
    QTest.mousePress(slider, left, pos=QPoint(round(slider.width() * 0.70), slider.height() // 2))
    assert music.volume > 0.24
    QTest.mouseRelease(slider, left, pos=QPoint(2, slider.height() // 2))
    assert music.volume == 0
    assert stage.sound_player.volume == pytest.approx(0.35)
    stage.button("apply").click()
    assert load_preferences(stage) == WorldPreferences(music_volume=0)
    music.set_volume(0.70)
    stage.panel.apply_preferences()
    assert music.volume == 0
    stage.begin()
    stage.button("defaults").click()
    assert music.volume == pytest.approx(0.24)
    assert load_preferences(stage).music_volume == 0
    stage.close_panel()
    assert music.volume == 0
    stage.begin()
    stage.button("defaults").click()
    stage.button("apply").click()
    assert music.volume == pytest.approx(0.24)
    assert load_preferences(stage).music_volume == 24
    assert not stage.sound_player.requests


def _bloom(stage: OptionsStage) -> bool:
    packet = Wb3dWireCodec.decode_envelope(stage.host3d.submitted_commands_fb[-1])
    assert packet.inner_kind == CommandPayloadKind.CMD_SET_QUALITY
    assert packet.data is not None
    return json.loads(packet.data["quality"]["b390_profile_json"])["bloom"]


def test_live_stage_preview_can_be_cancelled_without_touching_project_or_settings(stage: OptionsStage) -> None:
    stage.begin()
    stage.button("bloom").setFocus()
    stage.key(_KEY.Key_Space)
    assert _bloom(stage) is False
    stage.button("tab_1").click()
    stage.button("reflection").setFocus()
    stage.key(_KEY.Key_Return)
    assert stage.host3d.environment_state["reflection_enabled"] is False
    stage.button("cancel").click()
    assert _bloom(stage) is True
    assert stage.host3d.environment_state["reflection_enabled"] is True
    assert not stage.ctx.settings.all_keys()


def test_orbit_defers_saved_graphics_until_the_stage_is_ready(stage: OptionsStage) -> None:
    stage.orbit.active = True
    stage.begin()
    stage.button("bloom").setFocus()
    stage.key(_KEY.Key_Left)
    stage.button("apply").click()
    saved = load_preferences(stage)
    assert saved.quality is not None
    assert not saved.quality.bloom
    stage.panel.apply_preferences()
    stage.panel.apply_stage()
    stage.orbit.active = False
    stage.runtime_driver.scene_pending = True
    stage.panel.apply_stage()
    assert not stage.host3d.environment_updates
    assert not stage.host3d.submitted_commands_fb
    stage.runtime_driver.scene_pending = False
    stage.panel.apply_stage()
    assert _bloom(stage) is False


def test_failed_write_keeps_panel_open_and_allows_cancel(stage: OptionsStage, monkeypatch: pytest.MonkeyPatch) -> None:
    def reject() -> None:
        raise PermissionError("Settings store is read-only")

    dismissed = QSignalSpy(stage.panel.dismissed)
    stage.begin()
    stage.button("bloom").click()
    stage.button("tab_2").click()
    stage.button("sound").click()
    stage.button("music_volume").setFocus()
    stage.key(_KEY.Key_End)
    with monkeypatch.context() as temporary:
        temporary.setattr(stage.ctx.settings, "flush", reject)
        stage.button("apply").click()
    assert dismissed.count() == 0
    assert not stage.ctx.settings.all_keys()
    assert stage.panel.isVisible()
    assert stage.sound_player.enabled
    assert stage.world.music.volume == 1.0
    assert _bloom(stage) is False
    stage.key(_KEY.Key_Escape)
    assert dismissed.count() == 1
    assert not stage.sound_player.enabled
    assert stage.world.music.volume == pytest.approx(0.24)
    assert _bloom(stage) is True


@pytest.mark.parametrize(("width", "height"), [(900, 620), (620, 430)])
def test_pointer_picks_preset_and_zero_volume_without_cycling(stage: OptionsStage, width: int, height: int) -> None:
    stage.begin(width, height)
    left = Qt.MouseButton.LeftButton
    preset = stage.button("preset")
    QTest.mouseClick(preset, left, pos=QPoint(round(preset.width() * 0.52), preset.height() // 2))
    assert _bloom(stage) is False
    assert stage.host3d.environment_state["reflection_enabled"] is False
    stage.button("tab_2").click()
    volume = stage.button("volume")
    QTest.mousePress(volume, left, pos=QPoint(round(volume.width() * 0.68), volume.height() // 2))
    assert stage.sound_player.volume > 0
    QTest.mouseRelease(volume, left, pos=QPoint(2, volume.height() // 2))
    assert stage.sound_player.volume == 0
    stage.button("apply").click()
    assert load_preferences(stage) == WorldPreferences(volume=0, quality=QUALITY_PRESETS["performance"])


def test_manual_render_scale_overrides_auto_and_sends_real_ratios(stage: OptionsStage) -> None:
    stage.begin()
    stage.button("aa").setFocus()
    stage.key(_KEY.Key_End)
    stage.key(_KEY.Key_Down)
    assert stage.focusWidget() is stage.button("scale")
    for key, ratio in (
        (_KEY.Key_Home, 0.50),
        (_KEY.Key_Right, 0.67),
        (_KEY.Key_Right, 0.75),
        (_KEY.Key_Right, 0.85),
        (_KEY.Key_Right, 1.0),
        (_KEY.Key_Left, 0.85),
    ):
        stage.key(key)
        packet = Wb3dWireCodec.decode_envelope(stage.host3d.submitted_commands_fb[-1])
        assert packet.inner_kind == CommandPayloadKind.CMD_SET_QUALITY
        assert packet.data["quality"]["upscale_mode"] == 0
        assert packet.data["quality"]["render_scale"] == pytest.approx(ratio)
    assert not stage.ctx.settings.all_keys()
    stage.button("apply").click()
    assert load_preferences(stage).quality == WorldQuality(aa="native", scale=85)


def test_listen_requests_only_an_enabled_nonzero_cue_and_never_saves(stage: OptionsStage) -> None:
    stage.begin(620, 430)
    stage.button("tab_2").click()
    player = stage.sound_player
    for name in _LISTEN:
        stage.button(name).setFocus()
        stage.key(_KEY.Key_Return)
    assert not player.requests
    stage.button("sound").click()
    stage.button("volume").setFocus()
    stage.key(_KEY.Key_Home)
    player.requests.clear()
    for name in _LISTEN:
        stage.button(name).click()
    assert not player.requests
    stage.button("volume").setFocus()
    stage.key(_KEY.Key_Right)
    player.requests.clear()
    for name in _LISTEN:
        stage.button(name).setFocus()
        stage.key(_KEY.Key_Space)
    assert player.requests == [("enter", 0.05), ("map", 0.05), ("place", 0.05)]
    assert not stage.ctx.settings.all_keys()
    assert stage.panel.isVisible()
    stage.key(_KEY.Key_Escape)
    assert not player.enabled


def test_comparison_changes_only_the_preview_and_stays_optional_without_images(stage: OptionsStage) -> None:
    stage.begin()
    preview = stage.preview()
    if preview.comparing:
        stage.key(_KEY.Key_C)
        assert stage.focusWidget() is preview
        stage.key(_KEY.Key_C)
        assert stage.focusWidget() is stage.button("preset")
        stage.key(_KEY.Key_C)
        stage.key(_KEY.Key_Home)
        assert preview.split == 0
        left = preview.grab().toImage()
        stage.key(_KEY.Key_End)
        assert preview.split == 1
        right = preview.grab().toImage()
        assert left != right
        stage.key(_KEY.Key_Left)
        assert preview.split == pytest.approx(0.95)
        stage.key(_KEY.Key_Right)
        assert preview.split == 1
        stage.key(_KEY.Key_Space)
        assert preview.split == 0.5
        QTest.mouseClick(preview, Qt.MouseButton.LeftButton, pos=QPoint(preview.width() // 4, preview.height() // 2))
        assert preview.split == pytest.approx(0.25, abs=0.01)
        stage.key(_KEY.Key_Tab)
        assert stage.focusWidget() is stage.button("defaults")
    else:
        assert not (preview.focusPolicy() & Qt.FocusPolicy.TabFocus)
    assert not stage.host3d.submitted_commands_fb
    assert not stage.host3d.environment_updates
    assert not stage.ctx.settings.all_keys()
    stage.button("shadows").setFocus()
    QApplication.processEvents()
    assert not preview.comparing


def test_shipped_comparisons_follow_the_selected_row_on_the_launch_screen(stage: OptionsStage) -> None:
    stage.orbit.active = True
    stage.begin(620, 430)
    preview = stage.preview()
    directory = resolve_repo_root() / "assets/worlds/previews"
    for key, first, second in (
        ("preset", "performance", "quality"),
        ("aa", "fsr1", "native"),
        ("scale", "scale_50", "scale_100"),
        ("bloom", "bloom_off", "bloom_on"),
        ("reflection", "reflection_off", "reflection_on"),
    ):
        if key == "reflection":
            stage.button("tab_1").click()
        stage.button(key).setFocus()
        QApplication.processEvents()
        available = all((directory / f"{name}.png").is_file() for name in (first, second))
        assert preview.comparing == available, (key, preview.status_text)
        if available:
            assert preview.loaded
            assert preview.size_text
    stage.button("tab_2").click()
    assert not preview.isVisible()
    assert not stage.host3d.submitted_commands_fb
    assert not stage.host3d.environment_updates
