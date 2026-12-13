"""Check the compact effects dock and editing in a scrolled legacy preset catalogue."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import patch

import pytest
from PySide6.QtCore import QSize
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QAbstractItemView, QApplication, QScrollArea
from tests.harness import ScenarioHarness

from wubaiji.domain.effects import EffectMacroSpec, EffectPresetMeta, EffectProgramV3
from wubaiji.plugins.effects import BuiltinLegacyPresetsPlugin
from wubaiji.ui.panels.effects.panel import EffectBrowserPanel
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet
from wubaiji.ui.widgets import RangeFaderWidget

pytestmark = pytest.mark.gui


@pytest.fixture
def effects(gui: QApplication) -> Iterator[EffectBrowserPanel]:
    with ScenarioHarness(load_builtins=False, plugins=(BuiltinLegacyPresetsPlugin(),)) as harness:
        panel = EffectBrowserPanel(harness.ctx)
        try:
            apply_master_stylesheet(panel)
            assert not panel.view_model.is_preview_enabled()
            yield panel
            assert not panel.view_model.is_preview_enabled()
            assert not harness.sent_dmx_frames()
        finally:
            panel.close()
            panel.deleteLater()
            gui.processEvents()


def _settle(gui: QApplication) -> None:
    # Icon-mode layout can queue another pass when the splitter or scrollbar changes size.
    for _ in range(3):
        gui.processEvents()


def _select_preset(gui: QApplication, panel: EffectBrowserPanel, row: int) -> str:
    grid = panel._grid
    view = grid._view
    index = grid._model.index(row, 0)
    assert index.isValid()
    meta = index.data(grid._model.ROLE_META)
    assert isinstance(meta, EffectPresetMeta)
    view.setCurrentIndex(index)
    view.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)
    _settle(gui)
    assert view.viewport().rect().intersects(view.visualRect(index))
    view.clicked.emit(index)
    _settle(gui)
    return meta.preset_id


def _assert_highlight(panel: EffectBrowserPanel, preset_id: str) -> None:
    grid = panel._grid
    view = grid._view
    assert view.isVisible()
    current = view.currentIndex()
    assert current.isValid()
    assert view.selectedIndexes() == [current]
    assert current.data(grid._model.ROLE_META).preset_id == preset_id
    assert panel.view_model.selected_preset_id() == preset_id
    assert view.viewport().rect().intersects(view.visualRect(current))


@pytest.mark.parametrize(("width", "height"), [(1070, 360), (780, 318)])
def test_effect_dock_fits_before_and_after_preset_selection(
    gui: QApplication, effects: EffectBrowserPanel, width: int, height: int
) -> None:
    requested = QSize(width, height)
    effects.resize(requested)
    effects.show()
    _settle(gui)
    assert effects.size() == requested
    assert effects._inspector.isVisible()
    view = effects._grid._view
    assert view.viewport().isVisible()
    assert view.viewport().rect().intersects(view.visualRect(effects._grid._model.index(0, 0)))
    preset_id = _select_preset(gui, effects, 5)
    assert effects.size() == requested
    _assert_highlight(effects, preset_id)
    scroller = next(area for area in effects.findChildren(QScrollArea) if area.isAncestorOf(effects._inspector))
    assert scroller.horizontalScrollBar().maximum() == 0
    assert view.visualRect(view.model().index(0, 0)).top() == view.visualRect(view.model().index(1, 0)).top()
    longest = max(effects.view_model.all_presets(), key=lambda p: len(p.description) + len(p.preset_id))
    effects.view_model.select_preset(longest.preset_id)
    _settle(gui)
    assert effects.size() == requested
    assert scroller.horizontalScrollBar().maximum() == 0


def test_speed_and_amplitude_keep_scrolled_catalogue_and_selection(
    gui: QApplication, effects: EffectBrowserPanel
) -> None:
    effects.resize(1070, 360)
    effects.show()
    _settle(gui)
    grid = effects._grid
    model = grid._model
    view = grid._view
    preset_id = _select_preset(gui, effects, model.rowCount() // 2)
    _assert_highlight(effects, preset_id)
    scroll = view.verticalScrollBar()
    position = scroll.value()
    assert 0 < position < scroll.maximum()
    resets = QSignalSpy(model.modelReset)
    assert resets.isValid()
    inspector = effects._inspector
    for spin, value in ((inspector._speed_spin, 2.5), (inspector._amp_spin, 0.0)):
        assert spin.value() != value
        spin.setValue(value)
        _settle(gui)
        assert spin.value() == value
        assert resets.count() == 0
        assert view.model() is model
        assert view.verticalScrollBar().value() == position
        _assert_highlight(effects, preset_id)
    assert effects.view_model.params().speed_hz == 2.5
    assert effects.view_model.params().amplitude == 0.0
    assert not any(inspector._preview_bars._levels)


def test_presets_with_the_same_macro_keys_rebind_ranges_without_rescanning(
    gui: QApplication, effects: EffectBrowserPanel
) -> None:
    effects.resize(1070, 470)
    effects.show()
    vm = effects.view_model
    first = EffectProgramV3(macros=tuple(EffectMacroSpec(f"macro_{i}") for i in range(1, 4)))
    second = EffectProgramV3(
        macros=(
            EffectMacroSpec("macro_1", "范围", min_value=-50, max_value=150, default_value=0),
            EffectMacroSpec("macro_2", "固定", min_value=1, max_value=1, default_value=1),
            EffectMacroSpec("macro_3", "速度"),
        )
    )
    editor = effects._macro_editor
    changed = QSignalSpy(editor.macro_changed)
    vm.set_active_program_v3(first)
    _settle(gui)
    old = editor._faders["macro_1"]
    assert old.value() == pytest.approx(127.5)
    vm.set_active_program_v3(second)
    _settle(gui)
    assert changed.count() == 0
    assert len([f for f in editor.findChildren(RangeFaderWidget) if f.isVisible()]) == 3
    current = editor._faders["macro_1"]
    assert current is not old
    assert current.accessibleName() == "范围"
    assert current.value() == pytest.approx(63.75)
    assert not editor._faders["macro_2"].isEnabled()
    with patch.object(vm, "all_presets", wraps=vm.all_presets) as scan:
        current.value_changed.emit(255)
        assert vm.params().macro_values["macro_1"] == 150
        assert changed.count() == 1
        effects._inspector._bpm_sync.setChecked(True)
        assert effects._inspector._preview_bars._speed == pytest.approx(2.0)
        scan.assert_not_called()
    vm.set_active_program_v3(None)
    _settle(gui)
    assert not any(f.isVisible() for f in editor.findChildren(RangeFaderWidget))


def test_category_and_favorite_changes_keep_current_card(gui: QApplication, effects: EffectBrowserPanel) -> None:
    effects.resize(1070, 360)
    effects.show()
    _settle(gui)
    grid = effects._grid
    preset_id = _select_preset(gui, effects, 1)
    preset = effects.view_model.selected_preset()
    assert preset is not None
    grid._star_btn.click()
    assert effects.view_model.is_favorite(preset_id)
    _assert_highlight(effects, preset_id)
    grid._fav_chk.setChecked(True)
    _settle(gui)
    assert grid._model.rowCount() == 1
    _assert_highlight(effects, preset_id)
    button = grid._pill_btns[preset.category]
    button.click()
    button.click()
    _settle(gui)
    assert button.isChecked()
    assert not grid._fav_chk.isChecked()
    assert grid._cat_combo.currentData() == preset.category
    _assert_highlight(effects, preset_id)
