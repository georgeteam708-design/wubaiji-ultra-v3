"""FixtureProfileDialog: create/edit FixtureProfile channels, 16-bit motor pairing, & modes."""

from __future__ import annotations

import uuid

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.enums import ChannelType
from wubaiji.domain.fixtures import FixtureProfile


class FixtureProfileDialog(QDialog):
    """Dialog for creating or editing a `FixtureProfile` (L0 pure value object)."""

    def __init__(self, profile: FixtureProfile | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._base = profile
        self.setObjectName("fixture_profile_dialog")
        self.setWindowTitle("设备类型编辑器 (FixtureProfile)")
        self.setMinimumSize(440, 380)
        self._build_ui()
        if profile is not None:
            self._load_profile(profile)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        form = QFormLayout()

        self._name_edit = QLineEdit("New Fixture", self)
        form.addRow("设备名称:", self._name_edit)

        self._family_edit = QLineEdit("generic", self)
        form.addRow("设备族/类别:", self._family_edit)

        self._gdtf_edit = QLineEdit("", self)
        form.addRow("GDTF Type ID:", self._gdtf_edit)
        root.addLayout(form)

        add_bar = QHBoxLayout()
        self._ch_combo = QComboBox(self)
        for ct in ChannelType:
            self._ch_combo.addItem(ct.value, ct.value)
        for fn_ch in ("function_1", "function_2", "function_3", "function_4"):
            self._ch_combo.addItem(fn_ch, fn_ch)
        add_bar.addWidget(self._ch_combo, 1)

        add_ch_btn = QPushButton("添加通道", self)
        add_ch_btn.clicked.connect(self._add_channel)
        add_bar.addWidget(add_ch_btn)

        add_16_btn = QPushButton("+16bit Pan/Tilt", self)
        add_16_btn.clicked.connect(self._add_16bit_motor_pair)
        add_bar.addWidget(add_16_btn)

        rem_btn = QPushButton("移除", self)
        rem_btn.clicked.connect(self._remove_channel)
        add_bar.addWidget(rem_btn)
        root.addLayout(add_bar)

        self._ch_list = QListWidget(self)
        root.addWidget(self._ch_list, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _load_profile(self, prof: FixtureProfile) -> None:
        self._name_edit.setText(prof.name)
        self._family_edit.setText(prof.family)
        self._gdtf_edit.setText(prof.gdtf_type_id)
        self._ch_list.clear()
        for ch in prof.channels:
            self._ch_list.addItem(ch)

    def _add_channel(self) -> None:
        code = str(self._ch_combo.currentData() or "dimmer")
        self._ch_list.addItem(code)

    def _add_16bit_motor_pair(self) -> None:
        self._ch_list.addItem("motor_x")
        self._ch_list.addItem("motor_x_fine")

    def _remove_channel(self) -> None:
        row = self._ch_list.currentRow()
        if row >= 0:
            self._ch_list.takeItem(row)

    def build_profile(self) -> FixtureProfile:
        channels = tuple(self._ch_list.item(i).text() for i in range(self._ch_list.count()))
        if not channels:
            channels = ("dimmer",)
        pid = self._base.id if self._base is not None and self._base.id else f"def_{uuid.uuid4().hex[:8]}"
        return FixtureProfile(
            id=pid,
            name=self._name_edit.text().strip() or "New Fixture",
            channel_count=len(channels),
            channels=channels,
            family=self._family_edit.text().strip() or "generic",
            gdtf_type_id=self._gdtf_edit.text().strip(),
            function_channel_names=dict(self._base.function_channel_names) if self._base is not None else {},
            function_channel_defaults=dict(self._base.function_channel_defaults) if self._base is not None else {},
            channel_modes=dict(self._base.channel_modes) if self._base is not None else {},
            motor_ranges=dict(self._base.motor_ranges) if self._base is not None else {},
        )
