"""ProgrammerPanel view matching `v2_programmer.png` and `register_panels(registry, ctx)` entrypoint."""

from __future__ import annotations

from typing import Any, override

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.enums import ChannelCapability, UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.theme.painting import qcolor, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import CAPABILITY_ACCENT_TOKENS
from wubaiji.ui.widgets import (
    BadgeLabel,
    ChamferCard,
    ColorWheelWidget,
    EmptyStateBanner,
    RangeFaderWidget,
    SimplePanelRegistration,
)

from .channel_row import ChannelCapabilityRowWidget
from .cue_store_page import CueStorePage
from .envelope_page import EnvelopePage
from .fan_controls import FanTopologyBar
from .joystick_page import JoystickPage
from .viewmodel import ChannelGroupState, ProgrammerViewModel

PROGRAMMER_PANEL_DESCRIPTOR = PanelDescriptor(
    panel_id="programmer",
    title="编程器",
    icon_name="adjustments",
    default_dock_zone="right",
    shortcut="Ctrl+1",
    supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
    workspace_presets=("arrangement", "quad", "minimal_studio"),
    closable=True,
    singleton=True,
    order=20,
)


class _MiniChannelMeter(QWidget):
    """Compact 6-column live channel meter (`DIM R G B X Y`) matching `v2_programmer.png`."""

    _LABELS = ("DIM", "R", "G", "B", "X", "Y")
    _ACCENT_KEYS = ("intensity", "color_rgb", "hydraulic_pump", "motor_lift", "motor_pan", "motor_tilt")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._values: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0, 0.5, 0.5)
        self.setFixedSize(164, 42)

    def set_values(self, groups: tuple[ChannelGroupState, ...]) -> None:
        by_code = {g.channel_code.lower(): g.logical_value / 255.0 for g in groups}
        self._values = (
            by_code.get("dimmer", 0.0),
            by_code.get("r", 0.0),
            by_code.get("g", 0.0),
            by_code.get("b", 0.0),
            by_code.get("motor_x", 0.5),
            by_code.get("motor_y", 0.5),
        )
        self.update()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        _ = event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        n = len(self._LABELS)
        gap = 3.0
        col_w = (self.width() - gap * (n + 1)) / n
        bar_h = float(self.height()) - 14.0
        for idx, (label, acc_key, val) in enumerate(zip(self._LABELS, self._ACCENT_KEYS, self._values, strict=True)):
            x = gap + idx * (col_w + gap)
            box = QRectF(x, 2.0, col_w, bar_h)
            p.setPen(QPen(qcolor("hairline"), 1.0))
            p.setBrush(qcolor("surface"))
            p.drawRoundedRect(box, 3.0, 3.0)

            frac = max(0.0, min(1.0, val))
            if frac > 0.01:
                fill_h = max(3.0, (bar_h - 2.0) * frac)
                fill = QRectF(x + 1.0, box.bottom() - 1.0 - fill_h, col_w - 2.0, fill_h)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(qcolor(CAPABILITY_ACCENT_TOKENS.get(acc_key, "brand_orange")))
                p.drawRoundedRect(fill, 2.0, 2.0)

            p.setFont(ui_font(7.0, bold=False))
            p.setPen(qcolor("muted"))
            p.drawText(QRectF(x, bar_h + 2.0, col_w, 12.0), Qt.AlignmentFlag.AlignCenter, label)
        p.end()


class ProgrammerPanel(QWidget):
    """Thin PySide6 view for Programmer matching `v2_programmer.png`."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_programmer")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._vm = ProgrammerViewModel(ctx)
        self._rows: dict[str, ChannelCapabilityRowWidget] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Top header bar: 2 compact rows so title, badge, and actions never clip at 360px
        header_col = QVBoxLayout()
        header_col.setContentsMargins(0, 0, 0, 0)
        header_col.setSpacing(4)

        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        title_lbl = QLabel("Programmer", self)
        title_lbl.setMinimumWidth(0)
        title_lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        set_widget_semantic_props(title_lbl, role="card-title", repolish=False)
        title_row.addWidget(title_lbl)

        self._header_badge = BadgeLabel("临时编辑 · 0台", parent=self)
        self._header_badge.setMinimumWidth(0)
        self._header_badge.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        title_row.addWidget(self._header_badge)
        title_row.addStretch(1)
        header_col.addLayout(title_row)

        action_row = QHBoxLayout()
        action_row.setSpacing(4)
        full_btn = QPushButton("Full", self)
        full_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        set_widget_semantic_props(full_btn, role="pill", repolish=False)
        full_btn.clicked.connect(self._vm.full_open)
        action_row.addWidget(full_btn)

        rel_btn = QPushButton("Release", self)
        rel_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        set_widget_semantic_props(rel_btn, role="pill", variant="danger", repolish=False)
        rel_btn.clicked.connect(self._vm.clear_all)
        action_row.addWidget(rel_btn)

        self._tools_btn = QPushButton("工具与外设", self)
        self._tools_btn.setCheckable(True)
        self._tools_btn.setChecked(True)
        self._tools_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        set_widget_semantic_props(self._tools_btn, role="pill", active=True, repolish=False)
        self._tools_btn.toggled.connect(self._toggle_tools_shelf)
        action_row.addWidget(self._tools_btn)
        action_row.addStretch(1)
        header_col.addLayout(action_row)
        root.addLayout(header_col)

        # Visual Quick-Strip: full-width DIMMER bar above 6-bar meter + Alt+J learn shortcut
        strip_card = ChamferCard("", accent_color="brand_orange", parent=self)
        strip_body = strip_card.content_layout()
        strip_body.setSpacing(4)

        self._quick_dimmer = RangeFaderWidget(
            "dimmer",
            CAPABILITY_ACCENT_TOKENS["intensity"],
            "DIMMER",
            parent=strip_card,
        )
        self._quick_dimmer.setMinimumWidth(0)
        self._quick_dimmer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._quick_dimmer.range_changed.connect(
            lambda ch, mode, base, target: self._vm.set_channel_range(ch, mode=mode, base=base, target=target)
        )
        strip_body.addWidget(self._quick_dimmer)

        meter_row = QHBoxLayout()
        meter_row.setSpacing(6)
        self._mini_meter = _MiniChannelMeter(strip_card)
        meter_row.addWidget(self._mini_meter)
        meter_row.addStretch(1)

        learn_btn = QPushButton("Alt+J 学键", strip_card)
        learn_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        set_widget_semantic_props(learn_btn, role="pill", repolish=False)
        learn_btn.clicked.connect(lambda: self._tabs.setCurrentWidget(self._joy_page))
        meter_row.addWidget(learn_btn)
        strip_body.addLayout(meter_row)
        root.addWidget(strip_card)

        self._fan_bar = FanTopologyBar(self)
        self._fan_bar.topology_changed.connect(
            lambda w, b, m, r: self._vm.set_topology(wings=w, block_size=b, mirror=m, reverse=r)
        )
        self._fan_bar.full_open_clicked.connect(self._vm.full_open)
        self._fan_bar.clear_clicked.connect(self._vm.clear_all)
        root.addWidget(self._fan_bar)

        self._tabs = QTabWidget(self)
        self._tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        set_widget_semantic_props(self._tabs, role="subtabs", repolish=False)

        # Tab 1: Dynamic Capability Channel Strips + Color Wheel (or Warm-Ivory empty banner)
        ch_page = QWidget(self._tabs)
        ch_layout = QVBoxLayout(ch_page)
        ch_layout.setContentsMargins(2, 2, 2, 2)
        ch_layout.setSpacing(6)

        self._ch_stack = QStackedWidget(ch_page)
        self._empty_banner = EmptyStateBanner(
            "当前设备组没有可编辑的设备",
            "先在「配接面板」添加设备，或从工作区选择设备进行编辑。",
            icon_name="adjustments",
            parent=self._ch_stack,
        )
        self._ch_stack.addWidget(self._empty_banner)

        scroll_host = QWidget(self._ch_stack)
        scroll_layout = QVBoxLayout(scroll_host)
        scroll_layout.setContentsMargins(0, 0, 0, 0)
        scroll_layout.setSpacing(6)

        scroll = QScrollArea(scroll_host)
        scroll.setWidgetResizable(True)
        self._strips_host = QWidget(scroll)
        self._strips_layout = QVBoxLayout(self._strips_host)
        self._strips_layout.setContentsMargins(2, 2, 2, 2)
        self._strips_layout.setSpacing(4)
        scroll.setWidget(self._strips_host)
        scroll_layout.addWidget(scroll, 1)

        self._color_card = ChamferCard("RGBW 混色器", accent_color="accent_bright", parent=scroll_host)
        self._color_wheel = ColorWheelWidget(mode="rgbw", parent=self._color_card)
        self._color_wheel.color_changed.connect(self._vm.set_rgbw_color)
        self._color_card.content_layout().addWidget(self._color_wheel)
        scroll_layout.addWidget(self._color_card)

        self._ch_stack.addWidget(scroll_host)
        ch_layout.addWidget(self._ch_stack, 1)
        self._tabs.addTab(ch_page, "通道推杆")

        # Tab 2: Cue Store
        self._cue_page = CueStorePage(self._tabs)
        self._cue_page.save_requested.connect(self._vm.save_cue)
        self._cue_page.recall_requested.connect(self._vm.recall_cue)
        self._cue_page.update_requested.connect(self._vm.update_cue)
        self._cue_page.delete_requested.connect(self._vm.delete_cue)
        self._tabs.addTab(self._cue_page, "Cue 库")

        # Tab 3: Envelopes
        self._env_page = EnvelopePage(self._tabs)
        self._env_page.envelope_saved.connect(lambda env, dur: self._vm.save_envelope(env, duration_s=dur))
        self._env_page.bind_requested.connect(self._vm.bind_envelope_to_channel)
        self._env_page.unbind_requested.connect(self._vm.unbind_envelope)
        self._tabs.addTab(self._env_page, "参数包络")

        # Tab 4: Joystick (Instant R Record + optional Astrolabe well)
        self._joy_page = JoystickPage(astrolabe_well=False, parent=self._tabs)
        self._joy_page.position_moved.connect(self._vm.apply_joystick_position)
        self._joy_page.record_toggled.connect(self._vm.toggle_joystick_record)
        self._joy_page.axis_bound.connect(lambda ax, ch, inv: self._vm.assign_joystick_axis(ax, ch, invert=inv))
        self._tabs.addTab(self._joy_page, "摇杆控制")

        root.addWidget(self._tabs, 1)

        self._unsub = self._vm.subscribe(self._refresh)
        self._refresh()

    @property
    def view_model(self) -> ProgrammerViewModel:
        return self._vm

    def _toggle_tools_shelf(self, visible: bool) -> None:
        self._fan_bar.setVisible(visible)
        set_widget_semantic_props(self._tools_btn, active=visible)

    @override
    def closeEvent(self, event: object) -> None:
        self._unsub()
        self._vm.dispose()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _refresh(self) -> None:
        sel = self._vm.selected_fixture_ids()
        groups = self._vm.groups()
        topo = self._vm.topology()

        self._header_badge.setText(f"已选 {len(sel)} 台 · {len(groups)} 通道")
        self._fan_bar.sync_topology(topo)
        self._mini_meter.set_values(groups)
        dim_grp = self._vm.get_group("dimmer")
        if dim_grp is not None:
            self._quick_dimmer.set_wing_block(topo.wings, topo.block_size)
            self._quick_dimmer.set_state(dim_grp.mode, dim_grp.base_value, dim_grp.target_value)
        else:
            self._quick_dimmer.set_state("flat", 0.0, 0.0)

        self._ch_stack.setCurrentIndex(1 if groups else 0)

        sig = tuple(g.channel_code for g in groups)
        if tuple(self._rows.keys()) != sig:
            self._rows.clear()
            while self._strips_layout.count():
                item = self._strips_layout.takeAt(0)
                w = item.widget() if item is not None else None
                if w is not None:
                    w.deleteLater()
            for g in groups:
                row_w = ChannelCapabilityRowWidget(g, self._strips_host)
                row_w.range_edited.connect(
                    lambda ch, mode, base, target: self._vm.set_channel_range(ch, mode=mode, base=base, target=target)
                )
                row_w.release_clicked.connect(self._vm.release_channel)
                self._rows[g.channel_code] = row_w
                self._strips_layout.addWidget(row_w)
            self._strips_layout.addStretch(1)
        else:
            for g in groups:
                row_w = self._rows.get(g.channel_code)
                if row_w is not None:
                    row_w.sync_state(g, wings=topo.wings, block_size=topo.block_size)

        has_color = any(g.capability in (ChannelCapability.COLOR_RGB, ChannelCapability.COLOR_WHITE) for g in groups)
        self._color_card.setVisible(has_color)

        self._cue_page.set_cues(self._vm.cues(), self._vm.active_cue_id())
        self._env_page.set_data(self._vm.envelopes(), self._vm.envelope_bindings(), sig)
        self._joy_page.sync_state(
            self._vm.joystick_bindings(),
            sig,
            recording=self._vm.is_joystick_recording(),
        )


class JoystickPanel(QWidget):
    """Standalone dock panel (`joystick`) hosting `JoystickPage` with instant `R` recording."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_joystick")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._vm = ProgrammerViewModel(ctx)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        self._header_label = QLabel("外接摇杆控制 · 即时录制 (R)", self)
        set_widget_semantic_props(self._header_label, role="panel-subtitle", repolish=False)
        root.addWidget(self._header_label)

        self._joy_page = JoystickPage(astrolabe_well=False, parent=self)
        self._joy_page.position_moved.connect(self._vm.apply_joystick_position)
        self._joy_page.record_toggled.connect(self._vm.toggle_joystick_record)
        self._joy_page.axis_bound.connect(lambda ax, ch, inv: self._vm.assign_joystick_axis(ax, ch, invert=inv))
        root.addWidget(self._joy_page, 1)

        self._unsub = self._vm.subscribe(self._refresh)
        self._refresh()

    @property
    def view_model(self) -> ProgrammerViewModel:
        return self._vm

    @override
    def closeEvent(self, event: object) -> None:
        self._unsub()
        self._vm.dispose()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _refresh(self) -> None:
        sel = self._vm.selected_fixture_ids()
        groups = self._vm.groups()
        sig = tuple(g.channel_code for g in groups)
        self._header_label.setText(f"外接摇杆设备 · 已选 {len(sel)} 台设备" if sel else "外接摇杆设备 · 未选中设备")
        self._joy_page.sync_state(
            self._vm.joystick_bindings(),
            sig,
            recording=self._vm.is_joystick_recording(),
        )


def register_panels(registry: Any, ctx: Any) -> None:
    """Register the `programmer` panel into an `IWorkspaceRegistry` / factory registry."""
    entry = SimplePanelRegistration(
        PROGRAMMER_PANEL_DESCRIPTOR,
        ctx,
        vm_factory=lambda _svc: ProgrammerViewModel(ctx),
        widget_factory=lambda c, p=None: ProgrammerPanel(ctx=c, parent=p),
    )
    if hasattr(registry, "register_panel"):
        registry.register_panel(entry)
    elif hasattr(registry, "register"):
        registry.register(entry)
    if hasattr(registry, "register_factory"):
        registry.register_factory("programmer", entry.create_widget)
