"""Thin PySide6 NetworkPanel for Art-Net 4, sACN E1.31, SNTC 8405, MVR-xchange, and Interlock."""

from __future__ import annotations

import socket
import subprocess
from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QSignalBlocker, QThreadPool, QTimer, Signal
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
from wubaiji.ui.panels.network._artpoll import DEFAULT_ARTNET_PORT, discover_artnet_nodes
from wubaiji.ui.panels.network.viewmodel import (
    ArtPollNodeInfo,
    NetworkViewModel,
)
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props


class _ProbeSignals(QObject):
    finished = Signal(str)


class _ArtPollSignals(QObject):
    discovered = Signal(int, object)
    failed = Signal(int, str)


class _ArtPollDiscoveryTask(QRunnable):
    """Non-blocking Art-Net 4 ArtPoll UDP discovery worker running on QThreadPool."""

    def __init__(
        self,
        *,
        request_id: int,
        discoverer: Callable[..., Sequence[ArtPollNodeInfo]],
        bind_ip: str,
        target_ip: str,
        port: int,
        timeout_s: float,
        signals: _ArtPollSignals,
    ) -> None:
        super().__init__()
        self._request_id = request_id
        self._discoverer = discoverer
        self._bind_ip = bind_ip
        self._target_ip = target_ip
        self._port = port
        self._timeout_s = timeout_s
        self._signals = signals

    def run(self) -> None:
        try:
            nodes = tuple(
                self._discoverer(
                    bind_ip=self._bind_ip,
                    target_ip=self._target_ip,
                    port=self._port,
                    timeout_s=self._timeout_s,
                )
            )
            self._signals.discovered.emit(self._request_id, nodes)
        except OSError as exc:
            self._signals.failed.emit(self._request_id, str(exc))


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

    def __init__(
        self,
        ctx: Any = None,
        parent: QWidget | None = None,
        *,
        artpoll_discoverer: Callable[..., Sequence[ArtPollNodeInfo]] | None = None,
        artpoll_port: int = DEFAULT_ARTNET_PORT,
        artpoll_timeout_s: float = 0.35,
        pacing_interval_ms: int = 250,
    ) -> None:
        super().__init__(parent)
        self._vm = NetworkViewModel(
            session=getattr(ctx, "session", None),
            mixer=getattr(ctx, "mixer", None),
            transport=getattr(ctx, "dmx_transport", None),
            settings=getattr(ctx, "settings", None),
            playback=getattr(ctx, "playback", None),
            clock=getattr(ctx, "clock", None),
        )
        self._artpoll_discoverer: Callable[..., Sequence[ArtPollNodeInfo]] = (
            artpoll_discoverer if artpoll_discoverer is not None else discover_artnet_nodes
        )
        self._artpoll_port = int(artpoll_port)
        self._artpoll_timeout_s = float(artpoll_timeout_s)
        self._artpoll_req_id: int = 0
        self._disposed: bool = False
        self._nic_broadcast_by_ip: dict[str, str] = {}

        self._probe_signals = _ProbeSignals(self)
        self._probe_signals.finished.connect(self._on_firewall_probed)
        self._artpoll_signals = _ArtPollSignals(self)
        self._artpoll_signals.discovered.connect(self._on_artpoll_discovered)
        self._artpoll_signals.failed.connect(self._on_artpoll_failed)

        self._pacing_timer = QTimer(self)
        self._pacing_timer.setInterval(max(50, int(pacing_interval_ms)))
        self._pacing_timer.timeout.connect(self._poll_pacing_stats)

        self.setObjectName("workspace_network")
        self.setWindowTitle("控制接入")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._build_ui()
        self._unsub = self._vm.subscribe(self.refresh)
        self.refresh()

    @property
    def view_model(self) -> NetworkViewModel:
        return self._vm

    def showEvent(self, event: Any) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._disposed:
            self._poll_pacing_stats()
            self._pacing_timer.start()

    def hideEvent(self, event: Any) -> None:  # noqa: N802
        self._pacing_timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self._disposed = True
        self._pacing_timer.stop()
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
            self._nic_broadcast_by_ip[nic.ip] = nic.broadcast_ip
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
        self._sntc_ip.editingFinished.connect(self._on_sntc_params_changed)
        sntc_lay.addWidget(self._sntc_ip)
        self._sntc_fps = QSpinBox(sntc_box)
        self._sntc_fps.setRange(1, 255)
        self._sntc_fps.setValue(30)
        self._sntc_fps.valueChanged.connect(self._on_sntc_params_changed)
        sntc_lay.addWidget(self._sntc_fps)
        lay.addWidget(sntc_box)
        scroll.setWidget(page)
        return scroll

    def _build_discovery_tab(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        lay = QVBoxLayout(page)

        bar = QHBoxLayout()
        self._poll_btn = QPushButton("发送 ArtPoll 发现节点", page)
        set_widget_semantic_props(self._poll_btn, role="pill", repolish=False)
        self._poll_btn.clicked.connect(self._run_artpoll_probe)
        bar.addWidget(self._poll_btn)
        self._artpoll_status_lbl = QLabel("未探测", page)
        set_widget_semantic_props(self._artpoll_status_lbl, role="status_label", repolish=False)
        bar.addWidget(self._artpoll_status_lbl, 1)
        lay.addLayout(bar)

        self._node_table = QTableWidget(0, 4, page)
        self._node_table.setHorizontalHeaderLabels(["IP 地址", "短名称", "长名称", "宇宙列表"])
        self._node_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self._node_table, 1)

        mvr_box = QGroupBox("MVR-xchange 协同", page)
        mvr_lay = QHBoxLayout(mvr_box)
        self._mvr_chk = QCheckBox("启用 MVR-xchange 站点发现", mvr_box)
        self._mvr_chk.toggled.connect(self._on_mvr_changed)
        mvr_lay.addWidget(self._mvr_chk)
        self._mvr_station_edit = QLineEdit("Wubaiji ULTRA", mvr_box)
        self._mvr_station_edit.editingFinished.connect(self._on_mvr_station_edited)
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
        with (
            QSignalBlocker(self._proto_combo),
            QSignalBlocker(self._mode_combo),
            QSignalBlocker(self._ip_edit),
            QSignalBlocker(self._prio_spin),
            QSignalBlocker(self._sntc_chk),
            QSignalBlocker(self._sntc_ip),
            QSignalBlocker(self._sntc_fps),
            QSignalBlocker(self._mvr_chk),
            QSignalBlocker(self._mvr_station_edit),
        ):
            idx = self._proto_combo.findData(cfg.protocol)
            if idx >= 0:
                self._proto_combo.setCurrentIndex(idx)
            self._mode_combo.setCurrentText(cfg.output_mode)
            self._ip_edit.setText(cfg.output_ip)
            self._prio_spin.setValue(cfg.sacn_priority)

            sntc_ip, _sntc_port, sntc_fps = self._vm.sntc_target
            self._sntc_chk.setChecked(self._vm.sntc_enabled)
            self._sntc_ip.setText(sntc_ip)
            self._sntc_fps.setValue(sntc_fps)

            self._mvr_chk.setChecked(self._vm.mvr_xchange_enabled)
            self._mvr_station_edit.setText(self._vm.mvr_station_name)

        routes = self._vm.routes
        self._route_table.setRowCount(len(routes))
        for r, route in enumerate(routes):
            self._route_table.setItem(r, 0, QTableWidgetItem(str(route.universe)))
            self._route_table.setItem(r, 1, QTableWidgetItem(route.protocol.value))
            self._route_table.setItem(r, 2, QTableWidgetItem(route.output_mode))
            self._route_table.setItem(r, 3, QTableWidgetItem(route.target_ip))
            self._route_table.setItem(r, 4, QTableWidgetItem(str(route.port)))

        self._status_title.setText(f"{cfg.protocol.value.upper()} · {cfg.output_mode}")
        self._status_sub.setText(f"目标 {cfg.output_ip}:{cfg.output_port} · 共 {len(routes)} 个宇宙路由")
        self._refresh_pacing_label()
        self._refresh_interlock_label()

    def _refresh_pacing_label(self) -> None:
        stats = self._vm.pacing_stats
        self._pacing_lbl.setText(
            f"输出节奏: {stats.actual_hz:.1f}/{stats.target_hz:.0f} Hz · "
            f"抖动 {stats.mean_jitter_us:.1f} µs · 丢帧 {stats.overruns}"
        )

    def _poll_pacing_stats(self) -> None:
        if self._disposed:
            return
        self._vm.sample_live_pacing_stats()
        self._refresh_pacing_label()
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

    def _on_sntc_params_changed(self) -> None:
        self._vm.set_sntc_preview_clock(
            self._sntc_chk.isChecked(),
            ip=self._sntc_ip.text(),
            fps=self._sntc_fps.value(),
        )

    def _on_mvr_changed(self, enabled: bool) -> None:
        self._vm.set_mvr_xchange_enabled(enabled, self._mvr_station_edit.text())

    def _on_mvr_station_edited(self) -> None:
        self._vm.set_mvr_xchange_enabled(self._mvr_chk.isChecked(), self._mvr_station_edit.text())

    def _resolve_artpoll_endpoints(self) -> tuple[str, str]:
        nic_ip = str(self._nic_combo.currentData() or "0.0.0.0").strip() or "0.0.0.0"
        if nic_ip == "127.0.0.1":
            return "127.0.0.1", "127.0.0.1"
        target_ip = self._nic_broadcast_by_ip.get(nic_ip, "255.255.255.255")
        return nic_ip, target_ip

    def _run_artpoll_probe(self) -> None:
        self._artpoll_req_id += 1
        req_id = self._artpoll_req_id
        bind_ip, target_ip = self._resolve_artpoll_endpoints()
        self._poll_btn.setEnabled(False)
        self._artpoll_status_lbl.setText(f"正在向 {target_ip}:{self._artpoll_port} 广播 ArtPoll…")
        task = _ArtPollDiscoveryTask(
            request_id=req_id,
            discoverer=self._artpoll_discoverer,
            bind_ip=bind_ip,
            target_ip=target_ip,
            port=self._artpoll_port,
            timeout_s=self._artpoll_timeout_s,
            signals=self._artpoll_signals,
        )
        QThreadPool.globalInstance().start(task)

    def _on_artpoll_discovered(self, request_id: int, raw_nodes: object) -> None:
        if self._disposed or request_id != self._artpoll_req_id:
            return
        self._poll_btn.setEnabled(True)
        nodes = tuple(raw_nodes) if isinstance(raw_nodes, Sequence) else ()
        self._vm.set_artpoll_nodes(nodes)
        self._populate_node_table(self._vm.artpoll_nodes)
        if nodes:
            self._artpoll_status_lbl.setText(f"已发现 {len(nodes)} 个 Art-Net 节点")
        else:
            self._artpoll_status_lbl.setText("未发现响应的 Art-Net 节点")

    def _on_artpoll_failed(self, request_id: int, message: str) -> None:
        if self._disposed or request_id != self._artpoll_req_id:
            return
        self._poll_btn.setEnabled(True)
        self._vm.set_artpoll_nodes(())
        self._populate_node_table(())
        self._artpoll_status_lbl.setText(f"ArtPoll 探测失败: {message}")

    def _populate_node_table(self, nodes: Sequence[ArtPollNodeInfo]) -> None:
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
