"""Channel capability row widget wrapping `RangeFaderWidget` and 16-bit coarse/fine readout."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import BRAND_ORANGE_TEXT, CAPABILITY_ACCENT_TOKENS
from wubaiji.ui.widgets import BadgeLabel, RangeFaderWidget

from .viewmodel import ChannelGroupState


class ChannelCapabilityRowWidget(QWidget):
    """Thin view row for one `ChannelGroupState` capability group."""

    range_edited = Signal(str, str, float, float)  # channel_code, mode, base, target
    release_clicked = Signal(str)  # channel_code

    def __init__(self, group: ChannelGroupState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._channel_code = group.channel_code
        set_widget_semantic_props(self, role="channel-row", active=group.active, repolish=False)

        row = QHBoxLayout(self)
        row.setContentsMargins(4, 2, 4, 2)
        row.setSpacing(6)

        self._name_label = QLabel(group.display_name, self)
        self._name_label.setMinimumWidth(118)
        set_widget_semantic_props(self._name_label, role="channel-name", repolish=False)
        row.addWidget(self._name_label)

        accent = CAPABILITY_ACCENT_TOKENS.get(group.capability.value, BRAND_ORANGE_TEXT)
        self._fader = RangeFaderWidget(
            group.channel_code,
            accent,
            group.display_name,
            bipolar=group.is_bipolar,
            neutral_value=group.neutral_value,
            parent=self,
        )
        self._fader.range_changed.connect(self.range_edited.emit)
        self._fader.strip_release_requested.connect(self.release_clicked.emit)
        row.addWidget(self._fader, 1)

        self._fine_badge = BadgeLabel("", parent=self)
        self._fine_badge.setMinimumWidth(78)
        row.addWidget(self._fine_badge)

        self._release_btn = QPushButton("释放", self)
        set_widget_semantic_props(self._release_btn, role="pill", repolish=False)
        self._release_btn.clicked.connect(lambda: self.release_clicked.emit(self._channel_code))
        row.addWidget(self._release_btn)

        self.sync_state(group)

    def sync_state(self, group: ChannelGroupState, *, wings: int = 1, block_size: int = 1) -> None:
        self._fader.set_bipolar(group.is_bipolar, neutral_value=group.neutral_value)
        self._fader.set_wing_block(wings, block_size)
        self._fader.set_state(group.mode, group.base_value, group.target_value)
        if group.has_16bit:
            self._fine_badge.setText(f"16b {group.coarse:03d}.{group.fine:03d}")
        else:
            self._fine_badge.setText(f"{len(group.fixture_ids)}台")
        self._release_btn.setEnabled(group.active)
        set_widget_semantic_props(self, active=group.active)
