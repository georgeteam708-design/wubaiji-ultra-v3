"""SafetyInterlockDialog: rules table, 6-state status, arm/disarm/reset/blackout."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.dmx import SafetyInterlockRule
from wubaiji.domain.enums import InterlockState


class SafetyInterlockDialog(QDialog):
    """Configuration & operator control dialog for the 6-state `SafetyInterlock`."""

    def __init__(
        self,
        ctx: Any = None,
        rules: tuple[SafetyInterlockRule, ...] = (),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._mixer = getattr(ctx, "mixer", None)
        self._rules: list[SafetyInterlockRule] = list(rules)
        self.setObjectName("safety_interlock_dialog")
        self.setWindowTitle("安全互锁规则与状态控制")
        self.setMinimumSize(560, 360)
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        top = QHBoxLayout()
        self._state_lbl = QLabel("当前状态: IDLE", self)
        top.addWidget(self._state_lbl, 1)

        arm_btn = QPushButton("布防 (Arm)", self)
        arm_btn.clicked.connect(self._arm)
        top.addWidget(arm_btn)

        disarm_btn = QPushButton("撤防 (Disarm)", self)
        disarm_btn.clicked.connect(self._disarm)
        top.addWidget(disarm_btn)

        reset_btn = QPushButton("复位 (Reset)", self)
        reset_btn.clicked.connect(self._reset)
        top.addWidget(reset_btn)

        bo_btn = QPushButton("急停黑场 (Blackout)", self)
        bo_btn.clicked.connect(self._blackout)
        top.addWidget(bo_btn)
        root.addLayout(top)

        self._table = QTableWidget(0, 5, self)
        self._table.setHorizontalHeaderLabels(["规则名称", "宇宙", "起始通道", "通道数", "黑场阈值占比"])
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        root.addWidget(self._table, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def set_rules(self, rules: tuple[SafetyInterlockRule, ...]) -> None:
        self._rules = list(rules)
        if self._mixer is not None and hasattr(self._mixer, "set_interlock_rules"):
            self._mixer.set_interlock_rules(self._rules)
        self.refresh()

    def refresh(self) -> None:
        state: InterlockState = (
            self._mixer.interlock_state
            if self._mixer is not None and hasattr(self._mixer, "interlock_state")
            else InterlockState.DISARMED
        )
        self._state_lbl.setText(f"当前状态: {state.name} ({int(state)})")
        self._table.setRowCount(len(self._rules))
        for r, rule in enumerate(self._rules):
            self._table.setItem(r, 0, QTableWidgetItem(rule.name))
            self._table.setItem(r, 1, QTableWidgetItem(str(rule.universe)))
            self._table.setItem(r, 2, QTableWidgetItem(str(rule.start_channel + 1)))
            self._table.setItem(r, 3, QTableWidgetItem(str(rule.num_channels)))
            self._table.setItem(r, 4, QTableWidgetItem(f"{rule.blackout_device_ratio:.2f}"))

    def _arm(self) -> None:
        if self._mixer is not None and hasattr(self._mixer, "arm_interlock"):
            self._mixer.arm_interlock()
        self.refresh()

    def _disarm(self) -> None:
        if self._mixer is not None and hasattr(self._mixer, "disarm_interlock"):
            self._mixer.disarm_interlock()
        self.refresh()

    def _reset(self) -> None:
        if self._mixer is not None and hasattr(self._mixer, "reset_interlock"):
            self._mixer.reset_interlock()
        self.refresh()

    def _blackout(self) -> None:
        if self._mixer is not None and hasattr(self._mixer, "trigger_blackout"):
            self._mixer.trigger_blackout("SafetyInterlockDialog Emergency Blackout")
        self.refresh()
