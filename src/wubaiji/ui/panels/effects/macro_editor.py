"""Macro editor for `effect_program/v3` 3–5 macros (`macro_1`..`macro_5`)."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from wubaiji.domain.effects import EffectProgramV3
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import BRAND_ORANGE, RHINE_ARCHIVE, RHINE_PALETTE
from wubaiji.ui.widgets import BadgeLabel, ChamferCard, RangeFaderWidget

_MACRO_ACCENTS = (BRAND_ORANGE, RHINE_PALETTE["rhine_code"], RHINE_ARCHIVE, RHINE_PALETTE["rhine_teal"])


class EffectMacroEditor(QWidget):
    """Thin view displaying 3–5 macro faders (`macro_1..macro_5`) for an `EffectProgramV3`."""

    macro_changed = Signal(str, float)  # macro_key, value

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        set_widget_semantic_props(self, role="macro-editor", repolish=False)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)

        self._card = ChamferCard("EffectProgram V3 宏控 (macro_1..macro_5)", badge="V3", parent=self)
        self._body = self._card.content_layout()
        self._empty_label = QLabel("当前预设无 V3 宏参数（可通过下方 AI 栏生成 effect_program/v3）", self._card)
        set_widget_semantic_props(self._empty_label, role="muted", repolish=False)
        self._body.addWidget(self._empty_label)

        self._rows_host = QWidget(self._card)
        self._rows_layout = QVBoxLayout(self._rows_host)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(4)
        self._body.addWidget(self._rows_host)

        root.addWidget(self._card)
        self._faders: dict[str, RangeFaderWidget] = {}
        self._sig: tuple[str, ...] = ()

    def set_program(self, program: EffectProgramV3 | None, macro_values: dict[str, float]) -> None:
        if program is None or not program.macros:
            self._empty_label.setVisible(True)
            self._rows_host.setVisible(False)
            self._card.set_badge("NONE")
            return

        self._empty_label.setVisible(False)
        self._rows_host.setVisible(True)
        self._card.set_badge(f"{len(program.macros)} MACROS")

        sig = tuple(m.key for m in program.macros)
        if sig != self._sig:
            self._sig = sig
            self._faders.clear()
            while self._rows_layout.count():
                item = self._rows_layout.takeAt(0)
                w = item.widget() if item is not None else None
                if w is not None:
                    w.deleteLater()

            for idx, spec in enumerate(program.macros):
                row = QHBoxLayout()
                row.setSpacing(6)
                tag = BadgeLabel(f"M{idx + 1}", variant="info" if idx == 1 else "default", parent=self._rows_host)
                row.addWidget(tag)
                lbl = QLabel(spec.label or spec.key, self._rows_host)
                lbl.setMinimumWidth(84)
                row.addWidget(lbl)

                accent = _MACRO_ACCENTS[idx % len(_MACRO_ACCENTS)]
                fader = RangeFaderWidget(spec.key, accent, spec.label or spec.key, parent=self._rows_host)
                span = max(1e-6, spec.max_value - spec.min_value)
                fader.value_changed.connect(
                    lambda dmx_v, s=spec, sp=span: self.macro_changed.emit(s.key, s.min_value + (dmx_v / 255.0) * sp)
                )
                self._faders[spec.key] = fader
                row.addWidget(fader, 1)
                self._rows_layout.addLayout(row)

        for spec in program.macros:
            fader = self._faders.get(spec.key)
            if fader is not None:
                val = macro_values.get(spec.key, spec.default_value)
                span = max(1e-6, spec.max_value - spec.min_value)
                norm = max(0.0, min(1.0, (val - spec.min_value) / span))
                fader.blockSignals(True)
                fader.set_value(norm * 255.0)
                fader.blockSignals(False)
