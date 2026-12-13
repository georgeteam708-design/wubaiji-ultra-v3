"""Macro editor for `effect_program/v3` 3–5 macros (`macro_1`..`macro_5`)."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from wubaiji.domain.effects import EffectMacroSpec, EffectProgramV3
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import BRAND_ORANGE, RHINE_ARCHIVE, RHINE_PALETTE
from wubaiji.ui.widgets import BadgeLabel, ChamferCard, RangeFaderWidget

_MACRO_ACCENTS = (BRAND_ORANGE, RHINE_PALETTE["rhine_code"], RHINE_ARCHIVE, RHINE_PALETTE["rhine_teal"])


def _fader_position(spec: EffectMacroSpec, value: float) -> float:
    span = spec.max_value - spec.min_value
    if span <= 0:
        return 0.0
    return 255.0 * max(0.0, min(1.0, (value - spec.min_value) / span))


class EffectMacroEditor(QWidget):
    """Thin view displaying 3–5 macro faders (`macro_1..macro_5`) for an `EffectProgramV3`."""

    macro_changed = Signal(str, float)  # macro_key, value

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        set_widget_semantic_props(self, role="macro-editor", repolish=False)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)

        self._empty_label = QLabel("当前预设无 V3 宏参数，可在下方用 AI 生成", self)
        self._empty_label.setToolTip("当前预设无 V3 宏参数（可通过下方 AI 栏生成 effect_program/v3）")
        self._empty_label.setFixedHeight(24)
        self._empty_label.setIndent(6)
        set_widget_semantic_props(self._empty_label, role="muted", repolish=False)
        root.addWidget(self._empty_label)

        self._card = ChamferCard("宏参数", badge="V3", parent=self)
        self._rows_layout = self._card.content_layout()
        self._rows_layout.setSpacing(4)
        self._card.hide()
        root.addWidget(self._card)
        self._faders: dict[str, RangeFaderWidget] = {}
        self._specs: tuple[EffectMacroSpec, ...] = ()

    def _add_row(self, index: int, spec: EffectMacroSpec) -> None:
        host = QWidget(self._card)
        row = QHBoxLayout(host)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(BadgeLabel(f"M{index + 1}", variant="info" if index == 1 else "default", parent=host))
        name = spec.label or spec.key
        label = QLabel(host)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(name)
        label.setToolTip(name)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        label.setMinimumWidth(62)
        label.setMaximumWidth(114)
        row.addWidget(label, 1)

        accent = _MACRO_ACCENTS[index % len(_MACRO_ACCENTS)]
        neutral = round(_fader_position(spec, spec.default_value))
        fader = RangeFaderWidget(spec.key, accent, name, neutral_value=neutral, parent=host)
        fader.setAccessibleName(name)
        span = spec.max_value - spec.min_value
        fader.setEnabled(span > 0)
        fader.value_changed.connect(
            lambda value: self.macro_changed.emit(spec.key, spec.min_value + (value / 255.0) * span)
        )
        self._faders[spec.key] = fader
        row.addWidget(fader, 2)
        self._rows_layout.addWidget(host)

    def set_program(self, program: EffectProgramV3 | None, macro_values: dict[str, float]) -> None:
        specs = program.macros if program is not None else ()
        # V3 programs share macro keys even when labels and ranges differ.
        if specs != self._specs:
            self._specs = specs
            self._faders.clear()
            while self._rows_layout.count():
                item = self._rows_layout.takeAt(0)
                host = item.widget() if item is not None else None
                if host is not None:
                    host.hide()
                    host.deleteLater()
            for index, spec in enumerate(specs):
                self._add_row(index, spec)
            self._empty_label.setVisible(not specs)
            self._card.setVisible(bool(specs))
            self._card.set_badge(f"V3 · {len(specs)} 项")
            self.updateGeometry()

        for spec in specs:
            fader = self._faders[spec.key]
            value = macro_values.get(spec.key, spec.default_value)
            with QSignalBlocker(fader):
                fader.set_value(_fader_position(spec, value))
            fader.setToolTip(
                f"{spec.label or spec.key}  {value:g} {spec.unit}（{spec.min_value:g}–{spec.max_value:g}）"
            )
