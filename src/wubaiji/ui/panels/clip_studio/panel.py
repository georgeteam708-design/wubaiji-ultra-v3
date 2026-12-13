"""ClipStudioPanel QWidget exposing all cohesive `Clip` sub-struct editors via CommandBus.

Warm-Ivory Rhine Lab styled tabbed Clip inspector with empty-state banner when no clip is selected.
Pure PySide6 (ZERO inline QSS, ZERO hardcoded `#RRGGBB`, ZERO QGraphicsView, ZERO sibling panel imports).
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, override

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap, QResizeEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.enums import ClipRunMode, HoldMode, MotorForcePreset, SpatialScope
from wubaiji.domain.timeline import Clip
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import RHINE_PALETTE

from .envelope import FadeEnvelope
from .post_chain import PostChain
from .sections import ClipChoice, ClipName, ClipPage, ClipPrompt, ClipTabs
from .viewmodel import (
    FADE_DIRECTIONS,
    FADE_EDGES,
    LIGHT_TRACKING_SOURCES,
    SEQUENCE_MODES,
    TRANSITION_CURVES,
    TRANSITION_STRATEGIES,
    VISUAL_MEDIA_KINDS,
    ClipStudioViewModel,
)

_CHOICE_NAMES = MappingProxyType(
    {
        "normal": "正常播放",
        "reverse": "反向播放",
        "pingpong": "往返播放",
        "loop": "循环播放",
        "once": "播放一次",
        "none": "无方向",
        "ltr": "从左到右",
        "rtl": "从右到左",
        "ftb": "从前到后",
        "btf": "从后到前",
        "cw": "顺时针",
        "ccw": "逆时针",
        "ctr": "由中间向两侧",
        "rtc": "由两侧向中间",
        "both": "淡入和淡出",
        "in": "仅淡入",
        "out": "仅淡出",
        "standard_fade": "标准渐变",
        "cross_dissolve": "交叉溶解",
        "dip_to_black": "淡至黑场",
        "snap_cut": "直接切换",
        "step_wipe": "阶梯擦除",
        "Linear": "线性",
        "EaseIn": "缓入",
        "EaseOut": "缓出",
        "EaseInOut": "缓入缓出",
        "Exponential": "指数",
        "SCurve": "S 形曲线",
        "parallel": "同时执行",
        "sequential": "依次执行",
        "follow": "跟随全局设置",
        "per_shape": "按图形",
        "global": "全局",
        "pump": "水泵",
        "valve": "阀门",
        "": "无",
        "gentle": "轻柔",
        "soft": "柔和",
        "natural": "自然",
        "strong": "强劲",
        "blast": "爆发",
        "drone": "无人机",
        "firework": "烟花",
        "video": "视频",
        "laser_preview": "激光预览",
    }
)


def _choice(combo: QComboBox, key: str) -> None:
    combo.addItem(_CHOICE_NAMES.get(key, key), key)
    combo.setItemData(combo.count() - 1, key, Qt.ItemDataRole.ToolTipRole)


class ClipStudioPanel(QWidget):
    """Commercial-grade tabbed Clip inspector covering all cohesive `Clip` sub-structs."""

    def __init__(
        self,
        ctx: Any,
        *,
        view_model: ClipStudioViewModel | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_clip_studio")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._vm = view_model if view_model is not None else ClipStudioViewModel(ctx)
        self._owns_vm = view_model is None
        self._syncing = False
        self._shown_clip: Clip | None = None
        self._build_ui()
        self._unsub = self._vm.subscribe(self._sync_from_vm)
        self.destroyed.connect(self._unsub)
        if self._owns_vm:
            self.destroyed.connect(self._vm.dispose)
        self._sync_from_vm()

    @property
    def view_model(self) -> ClipStudioViewModel:
        return self._vm

    def closeEvent(self, event: object) -> None:  # noqa: N802
        self._unsub()
        if self._owns_vm:
            self._vm.dispose()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        self._header_bar = QWidget(self)
        set_widget_semantic_props(self._header_bar, role="subpage", repolish=False)
        h_lay = QHBoxLayout(self._header_bar)
        h_lay.setContentsMargins(6, 2, 6, 2)
        h_lay.setSpacing(6)

        self._header = ClipName(self._header_bar)
        set_widget_semantic_props(self._header, role="card-title", repolish=False)
        h_lay.addWidget(self._header, 1)

        self._dur_badge = QLabel(self._header_bar)
        set_widget_semantic_props(self._dur_badge, role="muted", repolish=False)
        h_lay.addWidget(self._dur_badge)
        root.addWidget(self._header_bar)

        self._stack = QStackedWidget(self)
        set_widget_semantic_props(self._stack, role="panel", repolish=False)
        self._empty_banner = ClipPrompt(self._stack)
        self._stack.addWidget(self._empty_banner)

        self._tabs = ClipTabs(self._stack)
        set_widget_semantic_props(self._tabs, role="subtabs", repolish=False)
        self._tabs.add_page(self._build_timing_tab())
        self._tabs.add_page(self._build_fade_seq_tab())
        self._tabs.add_page(self._build_light_tracking_tab())
        self._tabs.add_page(self._build_motor_precharge_tab())
        self._tabs.add_page(self._build_effect_visual_tab())
        self._stack.addWidget(self._tabs)
        root.addWidget(self._stack, 1)

    def _build_timing_tab(self) -> ClipPage:
        w = ClipPage(self)
        form = w.section("片段时间", "clock")

        self._start_spin = QDoubleSpinBox(w)
        self._start_spin.setRange(0.0, 86400.0)
        self._start_spin.setDecimals(3)
        self._start_spin.setSuffix(" s")
        self._start_spin.valueChanged.connect(lambda v: self._guard(lambda: self._vm.update_timing(start_time=v)))
        form.addRow("起始时间", self._start_spin)

        self._dur_spin = QDoubleSpinBox(w)
        self._dur_spin.setRange(0.024, 86400.0)
        self._dur_spin.setDecimals(3)
        self._dur_spin.setSuffix(" s")
        self._dur_spin.valueChanged.connect(lambda v: self._guard(lambda: self._vm.update_timing(duration=v)))
        form.addRow("时长", self._dur_spin)

        self._end_value = QLabel(w)
        set_widget_semantic_props(self._end_value, role="readout", repolish=False)
        form.addRow("结束时间", self._end_value)

        self._rate_spin = QDoubleSpinBox(w)
        self._rate_spin.setRange(0.05, 16.0)
        self._rate_spin.setDecimals(2)
        self._rate_spin.setSuffix(" ×")
        self._rate_spin.valueChanged.connect(lambda v: self._guard(lambda: self._vm.update_timing(playback_rate=v)))
        form.addRow("播放速率", self._rate_spin)

        form = w.section("播放与保持", "player-play")
        self._run_mode = ClipChoice(w)
        for rm in ClipRunMode:
            _choice(self._run_mode, rm.value)
        self._run_mode.currentIndexChanged.connect(
            lambda _: self._guard(lambda: self._vm.update_timing(run_mode=str(self._run_mode.currentData())))
        )
        form.addRow("运行模式", self._run_mode)

        self._hold_mode = ClipChoice(w)
        for hm, lbl in (
            (HoldMode.NONE.value, "不保持"),
            (HoldMode.LAST_FRAME.value, "保持末帧"),
            (HoldMode.LAST_CYCLE.value, "保持末周期"),
        ):
            self._hold_mode.addItem(lbl, hm)
        self._hold_mode.currentIndexChanged.connect(
            lambda _: self._guard(lambda: self._vm.update_timing(hold_mode=str(self._hold_mode.currentData())))
        )
        form.addRow("保持模式", self._hold_mode)

        self._hold_fade = QDoubleSpinBox(w)
        self._hold_fade.setRange(0.0, 30.0)
        self._hold_fade.setDecimals(2)
        self._hold_fade.setSuffix(" s")
        self._hold_fade.valueChanged.connect(
            lambda v: self._guard(lambda: self._vm.update_timing(hold_restore_fade_out=v))
        )
        form.addRow("保持恢复淡出", self._hold_fade)

        self._resize_cycle = QCheckBox("缩放时循环周期", w)
        self._resize_cycle.toggled.connect(lambda c: self._guard(lambda: self._vm.update_timing(resize_cycle=c)))
        form.addRow(self._resize_cycle)

        form = w.section("过渡时长占比", "wave-sine")
        self._timing_preview = FadeEnvelope(w)
        form.addRow(self._timing_preview)
        return w

    def _build_fade_seq_tab(self) -> ClipPage:
        w = ClipPage(self)
        form = w.section("淡入与淡出", "wave-sine")

        self._fi_spin = QDoubleSpinBox(w)
        self._fi_spin.setRange(0.0, 120.0)
        self._fi_spin.setDecimals(2)
        self._fi_spin.setSuffix(" s")
        self._fi_spin.valueChanged.connect(lambda v: self._guard(lambda: self._vm.update_fade(fade_in=v)))
        form.addRow("淡入", self._fi_spin)

        self._fo_spin = QDoubleSpinBox(w)
        self._fo_spin.setRange(0.0, 120.0)
        self._fo_spin.setDecimals(2)
        self._fo_spin.setSuffix(" s")
        self._fo_spin.valueChanged.connect(lambda v: self._guard(lambda: self._vm.update_fade(fade_out=v)))
        form.addRow("淡出", self._fo_spin)

        self._fade_preview = FadeEnvelope(w, compact=True)
        form.addRow(self._fade_preview)

        form = w.section("过渡方式", "arrows-left-right")
        self._fade_dir = ClipChoice(w)
        for d in FADE_DIRECTIONS:
            _choice(self._fade_dir, d)
        self._fade_dir.currentIndexChanged.connect(
            lambda _: self._guard(
                lambda: self._vm.update_fade(
                    fade_direction=str(self._fade_dir.currentData()),
                    fade_in_direction=str(self._fade_dir.currentData()),
                    fade_out_direction=str(self._fade_dir.currentData()),
                )
            )
        )
        form.addRow("过渡方向", self._fade_dir)

        self._fade_edge = ClipChoice(w)
        for e in FADE_EDGES:
            _choice(self._fade_edge, e)
        self._fade_edge.currentIndexChanged.connect(
            lambda _: self._guard(lambda: self._vm.update_fade(fade_direction_edge=str(self._fade_edge.currentData())))
        )
        form.addRow("方向作用边", self._fade_edge)

        self._strategy = ClipChoice(w)
        for st in TRANSITION_STRATEGIES:
            _choice(self._strategy, st)
        self._strategy.currentIndexChanged.connect(
            lambda _: self._guard(lambda: self._vm.update_fade(transition_strategy=str(self._strategy.currentData())))
        )
        form.addRow("过渡策略", self._strategy)

        self._curve = ClipChoice(w)
        for cv in TRANSITION_CURVES:
            _choice(self._curve, cv)
        self._curve.currentIndexChanged.connect(
            lambda _: self._guard(lambda: self._vm.update_fade(transition_curve=str(self._curve.currentData())))
        )
        form.addRow("过渡曲线", self._curve)

        form = w.section("分组与空间", "layout-grid")
        self._groups_spin = QSpinBox(w)
        self._groups_spin.setRange(1, 64)
        self._groups_spin.valueChanged.connect(lambda v: self._guard(lambda: self._vm.update_sequential(fade_groups=v)))
        form.addRow("分组翼块数", self._groups_spin)

        self._seq_mode = ClipChoice(w)
        for m in SEQUENCE_MODES:
            _choice(self._seq_mode, m)
        self._seq_mode.currentIndexChanged.connect(
            lambda _: self._guard(
                lambda: self._vm.update_sequential(fade_group_sequence_mode=str(self._seq_mode.currentData()))
            )
        )
        form.addRow("分组顺序模式", self._seq_mode)

        self._spatial_scope = ClipChoice(w)
        for sc in SpatialScope:
            _choice(self._spatial_scope, sc.value)
        self._spatial_scope.currentIndexChanged.connect(
            lambda _: self._guard(
                lambda: self._vm.update_sequential(fade_group_spatial_scope=str(self._spatial_scope.currentData()))
            )
        )
        form.addRow("空间作用域", self._spatial_scope)

        self._mirror_chk = QCheckBox("镜像翼块", w)
        self._mirror_chk.toggled.connect(lambda c: self._guard(lambda: self._vm.update_sequential(fade_group_mirror=c)))
        flags = QHBoxLayout()
        flags.addWidget(self._mirror_chk)

        self._interleave_chk = QCheckBox("交错分组", w)
        self._interleave_chk.toggled.connect(
            lambda c: self._guard(lambda: self._vm.update_sequential(fade_group_interleave=c))
        )
        flags.addWidget(self._interleave_chk)
        flags.addStretch()
        form.addRow(flags)
        return w

    def _build_light_tracking_tab(self) -> ClipPage:
        w = ClipPage(self)
        form = w.section("灯光跟踪", "bulb")

        self._lt_enabled = QCheckBox("启用灯跟踪 (Live ALC 2.0)", w)
        self._lt_enabled.toggled.connect(lambda c: self._guard(lambda: self._vm.update_light_tracking(enabled=c)))
        form.addRow(self._lt_enabled)

        self._lt_source = ClipChoice(w)
        for src in LIGHT_TRACKING_SOURCES:
            _choice(self._lt_source, src)
        self._lt_source.currentIndexChanged.connect(
            lambda _: self._guard(lambda: self._vm.update_light_tracking(source=str(self._lt_source.currentData())))
        )
        form.addRow("驱动源", self._lt_source)

        self._lt_threshold = QSpinBox(w)
        self._lt_threshold.setRange(0, 255)
        self._lt_threshold.valueChanged.connect(
            lambda v: self._guard(lambda: self._vm.update_light_tracking(threshold=v))
        )
        form.addRow("触发阈值", self._lt_threshold)

        self._lt_max_b = QSpinBox(w)
        self._lt_max_b.setRange(0, 255)  # 0 is strictly valid (EDGE-03)
        self._lt_max_b.valueChanged.connect(
            lambda v: self._guard(lambda: self._vm.update_light_tracking(max_brightness=v))
        )
        self._lt_max_b.setToolTip("设为 0 时熄灯")
        form.addRow("最大亮度 (0=灭灯)", self._lt_max_b)

        form = w.section("响应与颜色", "palette")
        self._lt_attack = QDoubleSpinBox(w)
        self._lt_attack.setRange(0.01, 5.0)
        self._lt_attack.setDecimals(2)
        self._lt_attack.setSuffix(" s")
        self._lt_attack.valueChanged.connect(lambda v: self._guard(lambda: self._vm.update_light_tracking(attack=v)))
        form.addRow("起音 Attack", self._lt_attack)

        self._lt_release = QDoubleSpinBox(w)
        self._lt_release.setRange(0.01, 10.0)
        self._lt_release.setDecimals(2)
        self._lt_release.setSuffix(" s")
        self._lt_release.valueChanged.connect(lambda v: self._guard(lambda: self._vm.update_light_tracking(release=v)))
        form.addRow("释音 Release", self._lt_release)

        color_row = QHBoxLayout()
        self._lt_swatch = QLabel(w)
        set_widget_semantic_props(self._lt_swatch, role="readout", repolish=False)
        self._lt_color = QLineEdit(RHINE_PALETTE["glass_top"], w)
        self._lt_color.setAccessibleName("灯跟踪目标色")
        self._lt_color.textChanged.connect(self._show_color)
        self._show_color(self._lt_color.text())
        self._lt_color.editingFinished.connect(
            lambda: self._guard(lambda: self._vm.update_light_tracking(color=self._lt_color.text()))
        )
        color_row.addWidget(self._lt_swatch)
        color_row.addWidget(self._lt_color, 1)
        form.addRow("目标色", color_row)
        return w

    def _show_color(self, text: str) -> None:
        color = QColor(text.strip())
        if color.isValid():
            sample = QPixmap(24, 16)
            sample.fill(color)
            self._lt_swatch.setPixmap(sample)
            self._lt_swatch.setToolTip(color.name().upper())
        else:
            self._lt_swatch.setText("—")
            self._lt_swatch.setToolTip("无法预览该颜色")

    def _build_motor_precharge_tab(self) -> ClipPage:
        w = ClipPage(self)
        form = w.section("电机控制", "gauge")

        self._motor_limit = QDoubleSpinBox(w)
        self._motor_limit.setRange(0.0, 1.0)
        self._motor_limit.setSingleStep(0.05)
        self._motor_limit.setDecimals(2)
        self._motor_limit.valueChanged.connect(
            lambda v: self._guard(lambda: self._vm.update_motor_and_precharge(motor_limit_scale=v))
        )
        form.addRow("电机行程限幅", self._motor_limit)

        self._motor_speed = QDoubleSpinBox(w)
        self._motor_speed.setRange(0.0, 1000.0)
        self._motor_speed.setDecimals(1)
        self._motor_speed.setSuffix(" °/s")
        self._motor_speed.valueChanged.connect(
            lambda v: self._guard(lambda: self._vm.update_motor_and_precharge(motor_speed_limit_dps=v))
        )
        form.addRow("电机限速", self._motor_speed)

        self._force_preset = ClipChoice(w)
        for fp in MotorForcePreset:
            _choice(self._force_preset, fp.value)
        self._force_preset.currentIndexChanged.connect(
            lambda _: self._guard(
                lambda: self._vm.update_motor_and_precharge(motor_force_preset=str(self._force_preset.currentData()))
            )
        )
        form.addRow("电机力度预设", self._force_preset)

        form = w.section("水泵预充", "droplet")
        self._pump_scale = QDoubleSpinBox(w)
        self._pump_scale.setRange(0.0, 1.0)
        self._pump_scale.setSingleStep(0.05)
        self._pump_scale.setDecimals(2)
        self._pump_scale.valueChanged.connect(
            lambda v: self._guard(lambda: self._vm.update_motor_and_precharge(pump_master_scale=v))
        )
        form.addRow("水泵总缩放", self._pump_scale)

        self._precharge_chk = QCheckBox("启用水泵预充 (Precharge)", w)
        self._precharge_chk.toggled.connect(
            lambda c: self._guard(lambda: self._vm.update_motor_and_precharge(precharge_enabled=c))
        )
        form.addRow(self._precharge_chk)

        self._precharge_lead = QDoubleSpinBox(w)
        self._precharge_lead.setRange(0.0, 10000.0)  # 0.0 is strictly valid (R131)
        self._precharge_lead.setDecimals(1)
        self._precharge_lead.setSuffix(" ms")
        self._precharge_lead.valueChanged.connect(
            lambda v: self._guard(lambda: self._vm.update_motor_and_precharge(precharge_lead_ms=v))
        )
        self._precharge_lead.setToolTip("设为 0 ms 时不提前预充")
        form.addRow("预充提前量 (允许 0ms)", self._precharge_lead)

        self._precharge_level = QSpinBox(w)
        self._precharge_level.setRange(0, 255)
        self._precharge_level.valueChanged.connect(
            lambda v: self._guard(lambda: self._vm.update_motor_and_precharge(precharge_level=v))
        )
        form.addRow("预充 DMX 电平", self._precharge_level)
        return w

    def _build_effect_visual_tab(self) -> ClipPage:
        w = ClipPage(self)
        form = w.section("效果预设", "sparkles")

        self._preset_edit = QLineEdit(w)
        self._preset_edit.setPlaceholderText("输入效果预设名称")
        self._preset_edit.editingFinished.connect(
            lambda: self._guard(lambda: self._vm.update_effect_ref(preset_name=self._preset_edit.text()))
        )
        form.addRow("关联预设", self._preset_edit)
        self._program = ClipName(w)
        set_widget_semantic_props(self._program, role="muted", repolish=False)
        form.addRow("效果程序", self._program)

        self._post_summary = QLabel(w)
        set_widget_semantic_props(self._post_summary, role="muted", repolish=False)
        form = w.section("后处理链", "stack-2", summary=self._post_summary)
        self._post_chain = PostChain(w)
        self._post_chain.toggled.connect(lambda i: self._guard(lambda: self._vm.toggle_post_program(i)))
        form.addRow(self._post_chain)

        form = w.section("视觉媒体", "video")
        self._vm_kind = ClipChoice(w)
        self._vm_kind.addItem("无", "")
        for kind in VISUAL_MEDIA_KINDS:
            _choice(self._vm_kind, kind.value)
        self._vm_kind.currentIndexChanged.connect(self._on_vm_kind_changed)
        form.addRow("视觉媒体类型", self._vm_kind)

        self._vm_asset = QLineEdit(w)
        self._vm_asset.setPlaceholderText("输入媒体资源 ID")
        self._vm_asset.editingFinished.connect(
            lambda: self._guard(lambda: self._vm.update_visual_media(asset_id=self._vm_asset.text()))
        )
        form.addRow("媒体资源 ID", self._vm_asset)

        self._vm_water_refl = QCheckBox("视频水幕反射（默认关闭）", w)
        self._vm_water_refl.toggled.connect(
            lambda c: self._guard(lambda: self._vm.update_visual_media(water_reflection_enabled=c))
        )
        form.addRow(self._vm_water_refl)
        return w

    def _on_vm_kind_changed(self) -> None:
        val = str(self._vm_kind.currentData() or "")
        if val:
            self._guard(lambda: self._vm.update_visual_media(media_kind=val))
        elif self._vm_kind.currentIndex() == 0:
            self._guard(self._vm.clear_visual_media)

    def _guard(self, fn: Any) -> None:
        if not self._syncing:
            fn()

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._shown_clip is not None:
            self._show_duration(self._shown_clip)

    def _show_duration(self, clip: Clip) -> None:
        duration = f"时长 {clip.duration:.3f} s"
        full = f"{clip.start_time:.3f} – {clip.end_time:.3f} s  ·  {duration}"
        self._dur_badge.setToolTip(full)
        self._dur_badge.setText(full if self.width() >= 560 else duration)

    def _sync_from_vm(self) -> None:
        clip = self._vm.active_clip
        if clip is not None and self._shown_clip is clip:
            return
        self._shown_clip = clip
        self._syncing = True
        try:
            self._header_bar.setVisible(clip is not None)
            self._tabs.setEnabled(clip is not None)
            if clip is None:
                self._header.show_name("片段处理")
                self._post_chain.set_programs(())
                self._stack.setCurrentWidget(self._empty_banner)
                return
            self._stack.setCurrentWidget(self._tabs)
            self._header.show_name(clip.metadata.label or clip.id)
            self._show_duration(clip)
            self._end_value.setText(f"{clip.end_time:.3f} s")
            self._timing_preview.set_clip(clip)
            self._fade_preview.set_clip(clip)
            self._sync_timing_and_fade(clip)
            self._sync_tracking_motor_and_media(clip)
        finally:
            self._syncing = False

    def _sync_timing_and_fade(self, clip: Clip) -> None:
        self._start_spin.setValue(clip.timing.start_time)
        self._dur_spin.setValue(max(0.024, clip.timing.duration))
        self._rate_spin.setValue(clip.timing.playback_rate)
        self._set_combo(self._run_mode, clip.timing.run_mode.value)
        self._set_combo(self._hold_mode, clip.timing.hold_mode.value)
        self._hold_fade.setValue(clip.timing.hold_restore_fade_out)
        self._resize_cycle.setChecked(clip.timing.resize_cycle)

        self._fi_spin.setValue(clip.fade.fade_in)
        self._fo_spin.setValue(clip.fade.fade_out)
        self._set_combo(self._fade_dir, clip.fade.fade_direction)
        self._set_combo(self._fade_edge, clip.fade.fade_direction_edge)
        self._set_combo(self._strategy, clip.fade.transition_strategy)
        self._set_combo(self._curve, clip.fade.transition_curve)
        self._groups_spin.setValue(clip.sequential.fade_groups)
        self._set_combo(self._seq_mode, clip.sequential.fade_group_sequence_mode)
        self._set_combo(self._spatial_scope, clip.sequential.fade_group_spatial_scope.value)
        self._mirror_chk.setChecked(clip.sequential.fade_group_mirror)
        self._interleave_chk.setChecked(clip.sequential.fade_group_interleave)

    def _sync_tracking_motor_and_media(self, clip: Clip) -> None:
        self._lt_enabled.setChecked(clip.light_tracking.enabled)
        self._set_combo(self._lt_source, clip.light_tracking.source)
        self._lt_threshold.setValue(clip.light_tracking.threshold)
        self._lt_max_b.setValue(clip.light_tracking.max_brightness)
        self._lt_attack.setValue(clip.light_tracking.attack)
        self._lt_release.setValue(clip.light_tracking.release)
        self._lt_color.setText(clip.light_tracking.color)

        self._motor_limit.setValue(clip.post.motor_limit_scale)
        self._motor_speed.setValue(clip.post.motor_speed_limit_dps)
        self._set_combo(self._force_preset, clip.post.motor_force_preset)
        self._pump_scale.setValue(clip.post.pump_master_scale)
        self._precharge_chk.setChecked(clip.post.precharge_enabled)
        self._precharge_lead.setValue(clip.post.precharge_lead_ms)
        self._precharge_level.setValue(clip.post.precharge_level)

        self._preset_edit.setText(clip.effect.preset_name)
        program = clip.effect.effect_program_v3
        self._program.show_name((program.name or "未命名程序") if program else "未关联")
        programs = clip.post.post_process_programs
        self._post_summary.setText(
            f"已启用 {sum(p.enabled for p in programs)} / {len(programs)}" if programs else "无后处理程序"
        )
        self._post_summary.setVisible(bool(programs))
        self._post_chain.set_programs(programs)
        self._vm_asset.setEnabled(clip.visual_media is not None)
        self._vm_water_refl.setEnabled(clip.visual_media is not None)
        if clip.visual_media is not None:
            mk = clip.visual_media.media_kind.value if clip.visual_media.media_kind else ""
            self._set_combo(self._vm_kind, mk)
            self._vm_asset.setText(clip.visual_media.asset_id)
            self._vm_water_refl.setChecked(clip.visual_media.water_reflection_enabled)
        else:
            self._set_combo(self._vm_kind, "")
            self._vm_asset.setText("")
            self._vm_water_refl.setChecked(False)

    @staticmethod
    def _set_combo(combo: QComboBox, data: str) -> None:
        idx = combo.findData(data)
        combo.setCurrentIndex(idx)
        combo.setToolTip(data)


__all__ = ["ClipStudioPanel"]
