"""Timeline transport and timecode, with contextual editing actions for narrow docks."""

from __future__ import annotations

from typing import override

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.icons import load_toolbar_icon
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from ._workbench import add_track_button, icon_button, sync_play_button, sync_record_button, zoom_controls
from .atmosphere_mode import SegmentSwitchWidget, TimelineAtmosphereController
from .viewmodel import (
    MAGNETIC_TARGET_LABELS,
    SNAP_LABELS,
    SNAP_MODES,
    TimelineViewModel,
)


class TimelineToolbarWidget(QWidget):
    """Two-row commercial timeline transport, track-add, snap, loop, zoom & precharge bar."""

    def __init__(self, vm: TimelineViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self.setObjectName("timelineToolbar")
        set_widget_semantic_props(self, role="panel_header", repolish=False)
        self._secondary_controls: list[QWidget] = []
        self._build_ui()
        self._unsub = vm.subscribe(self._sync_from_vm)
        self.destroyed.connect(self._unsub)
        self._sync_from_vm()

    @override
    def closeEvent(self, event: object) -> None:
        self._unsub()
        super().closeEvent(event)  # type: ignore[arg-type]

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._adapt_width()

    @override
    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest:
            self._adapt_width()
        return super().event(event)

    def _adapt_width(self) -> None:
        # The same logical dock width can have very different system and editor font sizes.
        budget = self.width() - 12
        current = max(self._options_btn.minimumWidth(), self._options_btn.sizeHint().width())
        # Compare with normal spacing even when already compact, to avoid resize oscillation.
        regular_gaps = (self._tools.count() - 2) * (4 - self._tools.spacing())
        tight = budget < self._tools.sizeHint().width() - current + 80 + regular_gaps
        spacing = 1 if tight else 4
        if self._tools.spacing() != spacing:
            self._tools.setSpacing(spacing)
        style = Qt.ToolButtonStyle.ToolButtonIconOnly if tight else Qt.ToolButtonStyle.ToolButtonTextOnly
        if self._options_btn.toolButtonStyle() != style:
            self._options_btn.setToolButtonStyle(style)
        minimum = 36 if tight else 60
        if self._options_btn.minimumWidth() != minimum:
            self._options_btn.setMinimumWidth(minimum)
        compact = self.width() < 620 or (tight and self._unit_switch.isVisible())
        for widget in self._secondary_controls:
            widget.setVisible(not compact)

    @property
    def mode_switch(self) -> SegmentSwitchWidget:
        return self._mode_switch

    @property
    def unit_switch(self) -> SegmentSwitchWidget:
        return self._unit_switch

    def bind_atmosphere_controller(self, controller: TimelineAtmosphereController) -> None:
        """Bind `编程 | 氛围` and `% | DMX` switches to the panel's Atmosphere controller."""
        controller.attach_switches(self._mode_switch, self._unit_switch)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(4)
        root.addLayout(self._build_transport_row())
        self._tools = self._build_tools_row()
        root.addLayout(self._tools)

    def _build_transport_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)

        self._prev_btn = icon_button("skip_back", "回到起点", self)
        self._prev_btn.clicked.connect(lambda: self._vm.scrub_to(0.0))
        row.addWidget(self._prev_btn)

        self._play_btn = icon_button("play", "播放 / 暂停 (Space)", self, object_name="timelinePlayBtn")
        self._play_btn.clicked.connect(self._vm.toggle_play_pause)
        row.addWidget(self._play_btn)

        self._stop_btn = icon_button("stop", "停止并归零", self, object_name="timelineStopBtn")
        self._stop_btn.clicked.connect(self._vm.stop)
        row.addWidget(self._stop_btn)

        self._rec_btn = icon_button("record", "录制模式", self, object_name="timelineRecordBtn", checkable=True)
        self._rec_btn.clicked.connect(self._vm.toggle_record)
        row.addWidget(self._rec_btn)

        self._next_btn = icon_button("skip_forward", "跳到末尾", self)
        self._next_btn.clicked.connect(lambda: self._vm.scrub_to(self._vm.content_duration_s()))
        row.addWidget(self._next_btn)

        row.addSpacing(6)
        self._tc_edit = QLineEdit("00:00.00", self)
        self._tc_edit.setObjectName("timelineTimecodeJump")
        self._tc_edit.setFixedSize(116, 26)
        self._tc_edit.setAccessibleName("跳转时间码")
        self._tc_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._tc_edit.setToolTip("输入时间码并按回车跳转 (MM:SS.ff)")
        self._tc_edit.returnPressed.connect(self._on_tc_return)
        self._tc_edit.editingFinished.connect(self._restore_timecode)
        row.addWidget(self._tc_edit)

        self._pos_readout = QLabel("0.00 s", self)
        self._pos_readout.setFixedWidth(88)
        self._secondary_controls.append(self._pos_readout)
        self._pos_readout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        set_widget_semantic_props(self._pos_readout, role="muted", repolish=False)
        row.addWidget(self._pos_readout)

        self._fps_badge = QLabel("TC 25fps", self)
        set_widget_semantic_props(self._fps_badge, role="muted", repolish=False)
        row.addWidget(self._fps_badge)
        self._secondary_controls.append(self._fps_badge)

        row.addStretch(1)

        self._mode_switch = SegmentSwitchWidget(
            "编程",
            "氛围",
            default_mode="basic",
            object_name="timelineAtmosphereModeSwitch",
            parent=self,
        )
        self._mode_switch.setToolTip("编程模式（紧凑数据编辑） / 氛围模式（音乐喷泉编曲乐谱赏析）")
        row.addWidget(self._mode_switch)

        self._unit_switch = SegmentSwitchWidget(
            "%",
            "DMX",
            default_mode="basic",
            object_name="timelineAtmosphereUnitSwitch",
            parent=self,
        )
        self._unit_switch.setToolTip("切换数值单位：0-100% / 0-255 DMX")
        self._unit_switch.setVisible(False)
        row.addWidget(self._unit_switch)

        return row

    def _build_tools_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)

        self._add_track_btn = add_track_button(self, self._vm.add_track)
        row.addWidget(self._add_track_btn)

        self._loop_btn = QToolButton(self)
        self._loop_btn.setObjectName("timelineLoopBtn")
        self._loop_btn.setText("循环")
        self._loop_btn.setCheckable(True)
        self._loop_btn.setMinimumWidth(68)
        self._loop_btn.setFixedHeight(26)
        self._loop_btn.setToolTip("开关循环，展开菜单可在播放头处设置入点和出点")
        self._loop_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self._loop_btn.clicked.connect(self._vm.toggle_loop)
        loop_menu = QMenu(self._loop_btn)
        loop_menu.addAction("在播放头设置入点", self._on_set_loop_in)
        loop_menu.addAction("在播放头设置出点", self._on_set_loop_out)
        loop_menu.addSeparator()
        self._clear_loop = loop_menu.addAction("清除循环区间", self._vm.clear_loop)
        self._loop_btn.setMenu(loop_menu)
        row.addWidget(self._loop_btn)

        self._snap_combo = QComboBox(self)
        self._snap_combo.setFixedHeight(26)
        self._snap_combo.setMinimumWidth(78)
        self._snap_combo.setToolTip("切换时间吸附 (V)，磁吸单独控制片段和标记")
        self._snap_combo.setAccessibleName("时间吸附")
        for mode in SNAP_MODES:
            self._snap_combo.addItem(SNAP_LABELS[mode], mode)
        self._snap_combo.currentIndexChanged.connect(self._on_snap_combo_changed)
        row.addWidget(self._snap_combo)

        self._mag_btn = QToolButton(self)
        self._mag_btn.setObjectName("timelineMagneticSnapBtn")
        self._mag_btn.setText("磁吸")
        self._mag_btn.setToolTip("开关磁吸，展开选择吸附目标")
        self._mag_btn.setFixedHeight(26)
        self._mag_btn.setMinimumWidth(68)
        self._mag_btn.setCheckable(True)
        self._mag_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self._mag_btn.clicked.connect(self._vm.set_magnetic_enabled)
        self._mag_menu = QMenu(self._mag_btn)
        self._mag_actions = {}
        for key, label in MAGNETIC_TARGET_LABELS.items():
            act = self._mag_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(key in self._vm.magnetic_targets)
            act.toggled.connect(lambda checked, k=key: self._vm.set_magnetic_target(k, checked))
            self._mag_actions[key] = act
        self._mag_menu.aboutToShow.connect(self._sync_magnets)
        self._mag_btn.setMenu(self._mag_menu)
        row.addWidget(self._mag_btn)

        self._grid_btn = QPushButton("网格", self)
        self._grid_btn.setCheckable(True)
        self._grid_btn.setToolTip("显示或隐藏时间网格")
        self._grid_btn.setFixedHeight(26)
        self._grid_btn.clicked.connect(self._vm.set_show_grid)
        row.addWidget(self._grid_btn)

        self._options_btn = QToolButton(self)
        self._options_btn.setObjectName("timelineTrackOptions")
        self._options_btn.setText("更多")
        self._options_btn.setIcon(load_toolbar_icon("smooth", size=16))
        self._options_btn.setAccessibleName("更多轨道设置")
        self._options_btn.setFixedHeight(26)
        self._options_btn.setToolTip("选中轨道的干态预移与全局水泵预充预览")
        self._options_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self._options_btn)
        self._mid_action = menu.addAction("选中轨道 · 干态预移", self._on_toggle_selected_mid)
        self._mid_action.setCheckable(True)
        self._precharge_action = menu.addAction("全局水泵预充预览", self._vm.toggle_precharge_global)
        self._precharge_action.setCheckable(True)
        menu.aboutToShow.connect(self._sync_options)
        self._options_btn.setMenu(menu)
        row.addWidget(self._options_btn)

        zoom_controls(self, row, self._vm.zoom_out, self._vm.zoom_in, self._vm.zoom_fit)
        return row

    def _on_set_loop_in(self) -> None:
        self._vm.set_loop_in()

    def _on_set_loop_out(self) -> None:
        self._vm.set_loop_out()

    def _restore_timecode(self) -> None:
        self._tc_edit.setText(self._vm.formatted_playhead())

    def _on_tc_return(self) -> None:
        self._vm.jump_timecode(self._tc_edit.text())
        self._restore_timecode()
        self._tc_edit.clearFocus()

    def _on_snap_combo_changed(self, index: int) -> None:
        mode = self._snap_combo.itemData(index)
        if isinstance(mode, str):
            self._vm.set_snap_mode(mode)

    def _on_toggle_selected_mid(self) -> None:
        selected = self._vm.selected_track_ids
        if selected:
            self._vm.toggle_move_in_dry(selected[0])

    def _sync_magnets(self) -> None:
        targets = self._vm.magnetic_targets
        for key, action in self._mag_actions.items():
            previous = action.blockSignals(True)
            action.setChecked(key in targets)
            action.blockSignals(previous)

    def _sync_options(self) -> None:
        selected = self._vm.selected_track_ids
        track = next((t for t in self._vm.tracks if selected and t.id == selected[0]), None)
        self._mid_action.setEnabled(track is not None and track.supports_move_in_dry())
        self._mid_action.setChecked(track is not None and track.move_in_dry)
        self._precharge_action.setChecked(self._vm.precharge_global)

    def _sync_from_vm(self) -> None:
        sync_play_button(self._play_btn, self._vm.is_playing)
        sync_record_button(self._rec_btn, self._vm.is_recording)
        self._pos_readout.setText(f"{self._vm.playhead_s:.2f} s")
        self._fps_badge.setText(f"TC {self._vm.timecode_fps:g}fps")
        if not self._tc_edit.hasFocus():
            self._tc_edit.setText(self._vm.formatted_playhead())
        loop = self._vm.loop_region
        self._loop_btn.setChecked(bool(loop is not None and loop.enabled))
        self._clear_loop.setEnabled(loop is not None)
        idx = self._snap_combo.findData(self._vm.snap_mode)
        if idx >= 0 and idx != self._snap_combo.currentIndex():
            self._snap_combo.blockSignals(True)
            self._snap_combo.setCurrentIndex(idx)
            self._snap_combo.blockSignals(False)
        self._mag_btn.setChecked(self._vm.magnetic_enabled)
        self._grid_btn.setChecked(self._vm.show_grid)
        if self._mag_menu.isVisible():
            self._sync_magnets()
        if self._options_btn.menu().isVisible():
            self._sync_options()


__all__ = ["TimelineToolbarWidget"]
