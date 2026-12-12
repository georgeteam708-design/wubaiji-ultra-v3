"""Timeline transport and timecode, with contextual editing actions for narrow docks."""

from __future__ import annotations

from typing import override

from PySide6.QtCore import QSize, Qt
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

from wubaiji.domain.enums import TrackKind
from wubaiji.ui.theme.icons import load_tabler_icon, load_toolbar_icon
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from .atmosphere_mode import SegmentSwitchWidget, TimelineAtmosphereController
from .viewmodel import (
    ALL_CANONICAL_TRACK_KINDS,
    MAGNETIC_TARGET_LABELS,
    SNAP_LABELS,
    SNAP_MODES,
    TRACK_KIND_META,
    TimelineViewModel,
)


def _icon_btn(
    icon_key: str,
    tooltip: str,
    parent: QWidget,
    *,
    object_name: str = "",
    checkable: bool = False,
    use_toolbar_map: bool = True,
) -> QToolButton:
    btn = QToolButton(parent)
    if object_name:
        btn.setObjectName(object_name)
    btn.setCheckable(checkable)
    btn.setToolTip(tooltip)
    btn.setIcon(load_toolbar_icon(icon_key, size=14) if use_toolbar_map else load_tabler_icon(icon_key, size=14))
    btn.setIconSize(QSize(14, 14))
    btn.setFixedSize(26, 24)
    set_widget_semantic_props(btn, role="tool", density="compact", repolish=False)
    return btn


class TimelineToolbarWidget(QWidget):
    """Two-row commercial timeline transport, track-add, snap, loop, zoom & precharge bar."""

    def __init__(self, vm: TimelineViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self.setObjectName("timelineToolbar")
        set_widget_semantic_props(self, role="panel_header", density="compact", repolish=False)
        self._secondary_controls: list[QWidget] = []
        self._playing: bool | None = None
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
        compact = self.width() < 620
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
        root.addLayout(self._build_tools_row())

    def _build_transport_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)

        self._prev_btn = _icon_btn("skip_back", "回到起点", self)
        self._prev_btn.clicked.connect(lambda: self._vm.scrub_to(0.0))
        row.addWidget(self._prev_btn)

        self._play_btn = _icon_btn("play", "播放 / 暂停 (Space)", self, object_name="timelinePlayBtn")
        self._play_btn.clicked.connect(self._vm.toggle_play_pause)
        row.addWidget(self._play_btn)

        self._play_btn.setFixedWidth(38)

        self._stop_btn = _icon_btn("stop", "停止并归零", self, object_name="timelineStopBtn")
        self._stop_btn.clicked.connect(self._vm.stop)
        row.addWidget(self._stop_btn)

        self._rec_btn = _icon_btn("record", "录制模式", self, object_name="timelineRecordBtn", checkable=True)
        self._rec_btn.clicked.connect(self._vm.toggle_record)
        row.addWidget(self._rec_btn)

        self._next_btn = _icon_btn("skip_forward", "跳到末尾", self)
        self._next_btn.clicked.connect(lambda: self._vm.scrub_to(self._vm.content_duration_s()))
        row.addWidget(self._next_btn)

        row.addSpacing(6)
        self._tc_edit = QLineEdit("00:00.00", self)
        self._tc_edit.setObjectName("timelineTimecodeJump")
        self._tc_edit.setFixedSize(108, 24)
        self._tc_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._tc_edit.setToolTip("输入时间码并按回车跳转 (MM:SS.ff)")
        self._tc_edit.returnPressed.connect(self._on_tc_return)
        row.addWidget(self._tc_edit)

        self._pos_readout = QLabel("0.00 s", self)
        self._pos_readout.setFixedWidth(84)
        self._secondary_controls.append(self._pos_readout)
        self._pos_readout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        set_widget_semantic_props(self._pos_readout, role="readout", repolish=False)
        row.addWidget(self._pos_readout)

        self._fps_badge = QLabel("TC 25fps", self)
        set_widget_semantic_props(self._fps_badge, role="badge", repolish=False)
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

        self._add_track_btn = QToolButton(self)
        self._add_track_btn.setObjectName("timelineAddTrackBtn")
        self._add_track_btn.setText("+ 轨道")
        self._add_track_btn.setFixedHeight(24)
        self._add_track_btn.setMinimumWidth(86)
        self._add_track_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        set_widget_semantic_props(self._add_track_btn, role="pill", variant="primary", repolish=False)
        self._add_track_btn.clicked.connect(lambda: self._vm.add_track(TrackKind.DMX))
        add_menu = QMenu(self._add_track_btn)
        for kind in ALL_CANONICAL_TRACK_KINDS:
            disp_name = TRACK_KIND_META[kind][0]
            add_menu.addAction(disp_name, lambda k=kind: self._vm.add_track(k))
        self._add_track_btn.setMenu(add_menu)
        row.addWidget(self._add_track_btn)

        row.addSpacing(6)
        self._loop_btn = QToolButton(self)
        self._loop_btn.setObjectName("timelineLoopBtn")
        self._loop_btn.setText("循环")
        self._loop_btn.setCheckable(True)
        self._loop_btn.setFixedSize(68, 24)
        self._loop_btn.setToolTip("开关循环，展开菜单可在播放头处设置入点和出点")
        self._loop_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        set_widget_semantic_props(self._loop_btn, role="tool", repolish=False)
        self._loop_btn.clicked.connect(self._vm.toggle_loop)
        loop_menu = QMenu(self._loop_btn)
        loop_menu.addAction("在播放头设置入点", self._on_set_loop_in)
        loop_menu.addAction("在播放头设置出点", self._on_set_loop_out)
        loop_menu.addSeparator()
        self._clear_loop = loop_menu.addAction("清除循环区间", self._vm.clear_loop)
        self._loop_btn.setMenu(loop_menu)
        row.addWidget(self._loop_btn)
        row.addSpacing(6)

        self._snap_combo = QComboBox(self)
        self._snap_combo.setFixedHeight(24)
        self._snap_combo.setMinimumWidth(92)
        for mode in SNAP_MODES:
            self._snap_combo.addItem(SNAP_LABELS[mode], mode)
        self._snap_combo.currentIndexChanged.connect(self._on_snap_combo_changed)
        row.addWidget(self._snap_combo)

        self._mag_btn = QToolButton(self)
        self._mag_btn.setObjectName("timelineMagneticSnapBtn")
        self._mag_btn.setText("磁吸")
        self._mag_btn.setFixedHeight(24)
        self._mag_btn.setMinimumWidth(68)
        self._mag_btn.setCheckable(True)
        self._mag_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        set_widget_semantic_props(self._mag_btn, role="tool", repolish=False)
        self._mag_btn.clicked.connect(self._vm.set_magnetic_enabled)
        self._mag_menu = QMenu(self._mag_btn)
        self._mag_actions = {}
        for key, label in MAGNETIC_TARGET_LABELS.items():
            act = self._mag_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(key in self._vm.magnetic_targets)
            act.toggled.connect(lambda checked, k=key: self._vm.set_magnetic_target(k, checked))
            self._mag_actions[key] = act
        self._mag_btn.setMenu(self._mag_menu)
        row.addWidget(self._mag_btn)

        self._grid_btn = QPushButton("网格", self)
        self._grid_btn.setCheckable(True)
        self._grid_btn.setFixedHeight(24)
        set_widget_semantic_props(self._grid_btn, role="tool", repolish=False)
        self._grid_btn.clicked.connect(self._vm.set_show_grid)
        row.addWidget(self._grid_btn)

        self._options_btn = QToolButton(self)
        self._options_btn.setObjectName("timelineTrackOptions")
        self._options_btn.setText("更多")
        self._options_btn.setFixedSize(60, 24)
        self._options_btn.setToolTip("选中轨道的干态预移与全局水泵预充预览")
        self._options_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        set_widget_semantic_props(self._options_btn, role="tool", repolish=False)
        menu = QMenu(self._options_btn)
        self._mid_action = menu.addAction("选中轨道 · 干态预移", self._on_toggle_selected_mid)
        self._mid_action.setCheckable(True)
        self._precharge_action = menu.addAction("全局水泵预充预览", self._vm.toggle_precharge_global)
        self._precharge_action.setCheckable(True)
        menu.aboutToShow.connect(self._sync_options)
        self._options_btn.setMenu(menu)
        row.addWidget(self._options_btn)

        row.addStretch(1)

        zoom_out_btn = _icon_btn("zoom_out", "缩小时间线 (-)", self)
        zoom_out_btn.clicked.connect(self._on_zoom_out)
        row.addWidget(zoom_out_btn)

        zoom_in_btn = _icon_btn("zoom_in", "放大时间线 (=)", self)
        zoom_in_btn.clicked.connect(self._on_zoom_in)
        row.addWidget(zoom_in_btn)

        fit_btn = QPushButton("适配", self)
        fit_btn.setFixedHeight(24)
        fit_btn.setToolTip("适配全部 (F)")
        set_widget_semantic_props(fit_btn, role="tool", repolish=False)
        fit_btn.clicked.connect(self._on_zoom_fit)
        row.addWidget(fit_btn)
        return row

    def _on_set_loop_in(self) -> None:
        self._vm.set_loop_in()

    def _on_set_loop_out(self) -> None:
        self._vm.set_loop_out()

    def _on_zoom_in(self) -> None:
        self._vm.zoom_in()

    def _on_zoom_out(self) -> None:
        self._vm.zoom_out()

    def _on_zoom_fit(self) -> None:
        self._vm.zoom_fit()

    def _on_tc_return(self) -> None:
        if self._vm.jump_timecode(self._tc_edit.text()) is None:
            self._tc_edit.setText(self._vm.formatted_playhead())

    def _on_snap_combo_changed(self, index: int) -> None:
        mode = self._snap_combo.itemData(index)
        if isinstance(mode, str):
            self._vm.set_snap_mode(mode)

    def _on_toggle_selected_mid(self) -> None:
        selected = self._vm.selected_track_ids
        if selected:
            self._vm.toggle_move_in_dry(selected[0])

    def _sync_options(self) -> None:
        selected = self._vm.selected_track_ids
        track = next((t for t in self._vm.tracks if selected and t.id == selected[0]), None)
        self._mid_action.setEnabled(track is not None and track.supports_move_in_dry())
        self._mid_action.setChecked(track is not None and track.move_in_dry)
        self._precharge_action.setChecked(self._vm.precharge_global)

    def _sync_from_vm(self) -> None:
        if self._playing != self._vm.is_playing:
            self._playing = self._vm.is_playing
            self._play_btn.setIcon(load_toolbar_icon("pause" if self._playing else "play", size=14))
            set_widget_semantic_props(self._play_btn, active=self._playing)
        self._rec_btn.setChecked(self._vm.is_recording)
        self._pos_readout.setText(f"{self._vm.playhead_s:.2f} s")
        self._fps_badge.setText(f"TC {round(self._vm.timecode_fps)}fps")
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
        if self._options_btn.menu().isVisible():
            self._sync_options()


__all__ = ["TimelineToolbarWidget"]
