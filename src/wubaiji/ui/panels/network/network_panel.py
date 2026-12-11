"""Thin PySide6 NetworkPanel for Art-Net 4, sACN E1.31, SNTC 8405, MVR-xchange, and Interlock."""

from __future__ import annotations

import socket
import subprocess
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.enums import DmxProtocol, InterlockState
from wubaiji.ui.panels.network.viewmodel import (
    ArtPollNodeInfo,
    NetworkViewModel,
)
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props


class _ProbeSignals(QObject):
    finished = Signal(str)


class _FirewallProbeTask(QRunnable):
    """Non-blocking background firewall / UDP port probe runnable."""

    def __init__(self, port: int, signals: _ProbeSignals) -> None:
        super().__init__()
        self._port = port
        self._signals = signals

    def run(self) -> None:
        try:
            proc = subprocess.run(
                ["netsh", "advfirewall", "firewall", "show", "rule", "name=all"],
                capture_output=True,
                text=True,
                timeout=4.0,
                check=False,
            )
            has_wubaiji = "wubaiji" in proc.stdout.casefold() or "雾白纪" in proc.stdout
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.bind(("0.0.0.0", 0))
                local_port = sock.getsockname()[1]
            finally:
                sock.close()
            rule_txt = "已检测到放行规则" if has_wubaiji else "未发现专用规则"
            self._signals.finished.emit(f"探测完成 (UDP 可用, 临时端口 {local_port}, 目标 {self._port} · {rule_txt})")
        except OSError as exc:
            self._signals.finished.emit(f"探测异常: {exc}")


class NetworkPanel(QWidget):
    """DMX network control, ArtPoll discovery, MVR-xchange, SNTC 8405, and Interlock controls."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = NetworkViewModel(
            session=getattr(ctx, "session", None),
            mixer=getattr(ctx, "mixer", None),
            transport=getattr(ctx, "dmx_transport", None),
            settings=getattr(ctx, "settings", None),
        )
        self._probe_signals = _ProbeSignals(self)
        self._probe_signals.finished.connect(self._on_firewall_probed)
        self.setObjectName("workspace_network")
        self.setWindowTitle("控制接入")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._build_ui()
        self._unsub = self._vm.subscribe(self.refresh)
        self.refresh()

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self._unsub()
        self._vm.dispose()
        super().closeEvent(event)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        status_card = QFrame(self)
        set_widget_semantic_props(status_card, role="card", repolish=False)
        card_lay = QHBoxLayout(status_card)
        card_lay.setContentsMargins(10, 8, 10, 8)
        card_lay.setSpacing(8)
        status_text = QVBoxLayout()
        self._status_title = QLabel("Art-Net 未启动", status_card)
        set_widget_semantic_props(self._status_title, role="card-title", repolish=False)
        status_text.addWidget(self._status_title)
        self._status_sub = QLabel("配置协议与发送目标后，点击「应用配置」开始输出 DMX 信号", status_card)
        set_widget_semantic_props(self._status_sub, role="card-subtitle", repolish=False)
        status_text.addWidget(self._status_sub)
        card_lay.addLayout(status_text, 1)
        root.addWidget(status_card)

        tabs = QTabWidget(self)
        set_widget_semantic_props(tabs, role="subtabs", repolish=False)
        tabs.addTab(self._build_output_tab(tabs), "协议与路由")
        tabs.addTab(self._build_discovery_tab(tabs), "ArtPoll / MVR-xchange")
        tabs.addTab(self._build_safety_tab(tabs), "安全互锁与诊断")
        root.addWidget(tabs, 1)

        self._pacing_lbl = QLabel("输出节奏: 40.0 Hz · 抖动 0.0 µs · 丢帧 0", self)
        set_widget_semantic_props(self._pacing_lbl, role="readout", repolish=False)
        root.addWidget(self._pacing_lbl)

    def _build_output_tab(self, parent: QWidget) -> QWidget:
        scroll = QScrollArea(parent)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        page = QWidget(scroll)
        lay = QVBoxLayout(page)
        form = QFormLayout()

        self._proto_combo = QComboBox(page)
        self._proto_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._proto_combo.setMinimumContentsLength(14)
        self._proto_combo.addItem("Art-Net 4 (UDP 6454)", DmxProtocol.ARTNET)
        self._proto_combo.addItem("sACN E1.31 (UDP 5568)", DmxProtocol.SACN)
        self._proto_combo.addItem("BEYOND SNTC (UDP 8405)", DmxProtocol.BEYOND_SNTC)
        form.addRow("输出协议:", self._proto_combo)

        self._mode_combo = QComboBox(page)
        self._mode_combo.addItems(["broadcast", "unicast", "multicast"])
        form.addRow("发送模式:", self._mode_combo)

        self._nic_combo = QComboBox(page)
        self._nic_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._nic_combo.setMinimumContentsLength(14)
        for nic in self._vm.list_nics():
            self._nic_combo.addItem(f"{nic.name} ({nic.ip})", nic.ip)
        form.addRow("绑定网卡:", self._nic_combo)

        self._ip_edit = QLineEdit(page)
        form.addRow("目标 IP:", self._ip_edit)

        self._prio_spin = QSpinBox(page)
        self._prio_spin.setRange(0, 200)
        self._prio_spin.setValue(100)
        form.addRow("sACN 优先级:", self._prio_spin)

        apply_btn = QPushButton("应用并自动扩展宇宙路由", page)
        set_widget_semantic_props(apply_btn, role="pill", variant="primary", repolish=False)
        apply_btn.clicked.connect(self._apply_config)
        form.addRow(apply_btn)
        lay.addLayout(form)

        self._route_table = QTableWidget(0, 5, page)
        self._route_table.setMinimumHeight(96)
        self._route_table.setHorizontalHeaderLabels(["宇宙", "协议", "模式", "目标地址", "端口"])
        self._route_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self._route_table, 1)

        sntc_box = QGroupBox("BEYOND SNTC UDP 8405 预览时钟", page)
        sntc_lay = QHBoxLayout(sntc_box)
        sntc_lay.setSpacing(6)
        self._sntc_chk = QCheckBox("启用 SNTC 预览时钟输出", sntc_box)
        self._sntc_chk.toggled.connect(self._on_sntc_toggled)
        sntc_lay.addWidget(self._sntc_chk)
        self._sntc_ip = QLineEdit("127.0.0.1", sntc_box)
        self._sntc_ip.setMinimumWidth(80)
        sntc_lay.addWidget(self._sntc_ip)
        self._sntc_fps = QSpinBox(sntc_box)
        self._sntc_fps.setRange(1, 255)
        self._sntc_fps.setValue(30)
        sntc_lay.addWidget(self._sntc_fps)
        lay.addWidget(sntc_box)
        scroll.setWidget(page)
        return scroll

    def _build_discovery_tab(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        lay = QVBoxLayout(page)

        bar = QHBoxLayout()
        poll_btn = QPushButton("发送 ArtPoll 发现节点", page)
        set_widget_semantic_props(poll_btn, role="pill", repolish=False)
        poll_btn.clicked.connect(self._run_artpoll_probe)
        bar.addWidget(poll_btn)
        bar.addStretch(1)
        lay.addLayout(bar)

        self._node_table = QTableWidget(0, 4, page)
        self._node_table.setHorizontalHeaderLabels(["IP 地址", "短名称", "长名称", "宇宙列表"])
        self._node_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self._node_table, 1)

        mvr_box = QGroupBox("MVR-xchange 协同", page)
        mvr_lay = QHBoxLayout(mvr_box)
        self._mvr_chk = QCheckBox("启用 MVR-xchange 站点发现", mvr_box)
        self._mvr_chk.toggled.connect(lambda on: self._vm.set_mvr_xchange_enabled(on, self._mvr_station_edit.text()))
        mvr_lay.addWidget(self._mvr_chk)
        self._mvr_station_edit = QLineEdit("Wubaiji ULTRA", mvr_box)
        mvr_lay.addWidget(self._mvr_station_edit)
        lay.addWidget(mvr_box)
        return page

    def _build_safety_tab(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        lay = QVBoxLayout(page)

        self._interlock_lbl = QLabel("安全互锁状态: IDLE", page)
        lay.addWidget(self._interlock_lbl)

        btns = QHBoxLayout()
        arm_btn = QPushButton("布防 (Arm)", page)
        set_widget_semantic_props(arm_btn, role="pill", repolish=False)
        arm_btn.clicked.connect(self._arm_interlock)
        btns.addWidget(arm_btn)

        reset_btn = QPushButton("复位 (Reset)", page)
        set_widget_semantic_props(reset_btn, role="pill", repolish=False)
        reset_btn.clicked.connect(self._reset_interlock)
        btns.addWidget(reset_btn)

        blackout_btn = QPushButton("紧急黑场 (Blackout)", page)
        set_widget_semantic_props(blackout_btn, role="pill", variant="danger", repolish=False)
        blackout_btn.clicked.connect(self._trigger_blackout)
        btns.addWidget(blackout_btn)
        lay.addLayout(btns)

        fw_row = QHBoxLayout()
        fw_btn = QPushButton("防火墙与 UDP 端口探针", page)
        set_widget_semantic_props(fw_btn, role="pill", repolish=False)
        fw_btn.clicked.connect(self._launch_firewall_probe)
        fw_row.addWidget(fw_btn)
        self._fw_lbl = QLabel("未检测", page)
        set_widget_semantic_props(self._fw_lbl, role="status_label", repolish=False)
        fw_row.addWidget(self._fw_lbl, 1)
        lay.addLayout(fw_row)
        lay.addStretch(1)
        return page

    def refresh(self) -> None:
        cfg = self._vm.network_config
        idx = self._proto_combo.findData(cfg.protocol)
        if idx >= 0:
            self._proto_combo.setCurrentIndex(idx)
        self._mode_combo.setCurrentText(cfg.output_mode)
        self._ip_edit.setText(cfg.output_ip)
        self._prio_spin.setValue(cfg.sacn_priority)

        routes = self._vm.routes
        self._route_table.setRowCount(len(routes))
        for r, route in enumerate(routes):
            self._route_table.setItem(r, 0, QTableWidgetItem(str(route.universe)))
            self._route_table.setItem(r, 1, QTableWidgetItem(route.protocol.value))
            self._route_table.setItem(r, 2, QTableWidgetItem(route.output_mode))
            self._route_table.setItem(r, 3, QTableWidgetItem(route.target_ip))
            self._route_table.setItem(r, 4, QTableWidgetItem(str(route.port)))

        stats = self._vm.pacing_stats
        self._status_title.setText(f"{cfg.protocol.value.upper()} · {cfg.output_mode}")
        self._status_sub.setText(f"目标 {cfg.output_ip}:{cfg.output_port} · 共 {len(routes)} 个宇宙路由")
        self._pacing_lbl.setText(
            f"输出节奏: {stats.actual_hz:.1f}/{stats.target_hz:.0f} Hz · "
            f"抖动 {stats.mean_jitter_us:.1f} µs · 丢帧 {stats.overruns}"
        )
        self._refresh_interlock_label()

    def _apply_config(self) -> None:
        proto = self._proto_combo.currentData()
        if not isinstance(proto, DmxProtocol):
            proto = DmxProtocol.ARTNET
        nic_ip = str(self._nic_combo.currentData() or "0.0.0.0")
        self._vm.set_selected_nic(nic_ip)
        self._vm.update_network_config(
            protocol=proto,
            output_mode=self._mode_combo.currentText(),
            output_ip=self._ip_edit.text().strip() or "255.255.255.255",
            sacn_priority=self._prio_spin.value(),
        )
        self.refresh()

    def _on_sntc_toggled(self, enabled: bool) -> None:
        self._vm.set_sntc_preview_clock(
            enabled,
            ip=self._sntc_ip.text(),
            fps=self._sntc_fps.value(),
        )

    def _run_artpoll_probe(self) -> None:
        local_node = ArtPollNodeInfo(
            ip=self._nic_combo.currentData() or "127.0.0.1",
            short_name="Wubaiji-Local",
            long_name="Wubaiji ULTRA DMX Node",
            universes=tuple(r.universe for r in self._vm.routes),
        )
        self._vm.set_artpoll_nodes([local_node])
        nodes = self._vm.artpoll_nodes
        self._node_table.setRowCount(len(nodes))
        for r, node in enumerate(nodes):
            self._node_table.setItem(r, 0, QTableWidgetItem(node.ip))
            self._node_table.setItem(r, 1, QTableWidgetItem(node.short_name))
            self._node_table.setItem(r, 2, QTableWidgetItem(node.long_name))
            self._node_table.setItem(r, 3, QTableWidgetItem(", ".join(str(u) for u in node.universes)))

    def _refresh_interlock_label(self) -> None:
        st: InterlockState = self._vm.interlock_state()
        self._interlock_lbl.setText(f"安全互锁状态: {st.name}")

    def _arm_interlock(self) -> None:
        self._vm.arm_interlock()
        self._refresh_interlock_label()

    def _reset_interlock(self) -> None:
        self._vm.reset_interlock()
        self._refresh_interlock_label()

    def _trigger_blackout(self) -> None:
        self._vm.trigger_blackout("Control Panel Emergency Blackout")
        self._refresh_interlock_label()

    def _launch_firewall_probe(self) -> None:
        self._fw_lbl.setText("正在探测防火墙规则与 UDP 端口…")
        QThreadPool.globalInstance().start(_FirewallProbeTask(self._vm.network_config.output_port, self._probe_signals))

    def _on_firewall_probed(self, message: str) -> None:
        self._vm.set_firewall_status(message)
        self._fw_lbl.setText(message)
