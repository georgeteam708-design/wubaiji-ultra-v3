"""SafetyInterlockDialog: rules table, 6-state status, arm/disarm/reset/blackout."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

import msgspec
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

from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, SafetyInterlockRule
from wubaiji.domain.enums import InterlockState


def _deserialize_rules(raw: Any) -> list[SafetyInterlockRule]:
    out: list[SafetyInterlockRule] = []
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return out
    for idx, entry in enumerate(raw):
        if isinstance(entry, SafetyInterlockRule):
            out.append(entry)
            continue
        if not isinstance(entry, Mapping):
            continue
        try:
            start0 = max(0, min(DMX_CHANNELS_PER_UNIVERSE - 1, int(entry.get("start_channel", 0) or 0)))
            n = max(1, min(DMX_CHANNELS_PER_UNIVERSE - start0, int(entry.get("num_channels", 1) or 1)))
            mins = tuple(float(v) for v in (entry.get("min_values") or (0.0,) * n))[:n]
            maxs = tuple(float(v) for v in (entry.get("max_values") or (255.0,) * n))[:n]
            rates = tuple(float(v) for v in (entry.get("max_change_rate") or (255.0,) * n))[:n]
            defs = tuple(float(v) for v in (entry.get("safe_default") or (0.0,) * n))[:n]
            if len(mins) < n:
                mins = (*mins, *((0.0,) * (n - len(mins))))
            if len(maxs) < n:
                maxs = (*maxs, *((255.0,) * (n - len(maxs))))
            if len(rates) < n:
                rates = (*rates, *((255.0,) * (n - len(rates))))
            if len(defs) < n:
                defs = (*defs, *((0.0,) * (n - len(defs))))
            out.append(
                SafetyInterlockRule(
                    rule_id=str(entry.get("rule_id") or f"rule_{idx}_{uuid.uuid4().hex[:6]}"),
                    name=str(entry.get("name") or f"Rule {idx + 1}"),
                    universe=max(1, int(entry.get("universe", 1) or 1)),
                    start_channel=start0,
                    num_channels=n,
                    min_values=mins,
                    max_values=maxs,
                    max_change_rate=rates,
                    safe_default=defs,
                    warning_threshold=max(1, int(entry.get("warning_threshold", 1) or 1)),
                    soft_limit_threshold=max(1, int(entry.get("soft_limit_threshold", 3) or 3)),
                    hard_stop_threshold=max(1, int(entry.get("hard_stop_threshold", 6) or 6)),
                    blackout_device_ratio=max(0.1, min(1.0, float(entry.get("blackout_device_ratio", 0.5) or 0.5))),
                )
            )
        except (TypeError, ValueError):
            continue
    return out


def _serialize_rules(rules: Sequence[SafetyInterlockRule]) -> list[dict[str, Any]]:
    return [
        {
            "rule_id": r.rule_id,
            "name": r.name,
            "universe": r.universe,
            "start_channel": r.start_channel,
            "num_channels": r.num_channels,
            "min_values": list(r.min_values),
            "max_values": list(r.max_values),
            "max_change_rate": list(r.max_change_rate),
            "safe_default": list(r.safe_default),
            "warning_threshold": r.warning_threshold,
            "soft_limit_threshold": r.soft_limit_threshold,
            "hard_stop_threshold": r.hard_stop_threshold,
            "blackout_device_ratio": r.blackout_device_ratio,
        }
        for r in rules
    ]


def _load_existing_rules(ctx: Any) -> list[SafetyInterlockRule]:
    mixer = getattr(ctx, "mixer", None)
    for attr in ("interlock_rules", "get_interlock_rules"):
        getter = getattr(mixer, attr, None)
        raw = getter() if callable(getter) else getter
        parsed = _deserialize_rules(raw)
        if parsed:
            return parsed
    session = getattr(ctx, "session", None)
    if session is not None and hasattr(session, "document"):
        doc = session.document
        for candidate in (
            doc.unknown_fields.get("safety_interlock_rules"),
            doc.substores.dispatch_state.extra.get("safety_interlock_rules"),
        ):
            parsed = _deserialize_rules(candidate)
            if parsed:
                return parsed
    return []


class SafetyInterlockDialog(QDialog):
    """Configuration & operator control dialog for the 6-state `SafetyInterlock`."""

    def __init__(
        self,
        ctx: Any = None,
        rules: tuple[SafetyInterlockRule, ...] = (),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._mixer = getattr(ctx, "mixer", None)
        self._session = getattr(ctx, "session", None)
        self._rules: list[SafetyInterlockRule] = list(rules) if rules else _load_existing_rules(ctx)
        self.setObjectName("safety_interlock_dialog")
        self.setWindowTitle("安全互锁规则与状态控制")
        self.setMinimumSize(620, 380)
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

        edit_row = QHBoxLayout()
        add_btn = QPushButton("+ 添加规则", self)
        add_btn.clicked.connect(self._add_rule_row)
        edit_row.addWidget(add_btn)

        del_btn = QPushButton("- 删除选中规则", self)
        del_btn.clicked.connect(self._remove_selected_rule)
        edit_row.addWidget(del_btn)
        edit_row.addStretch(1)
        root.addLayout(edit_row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    @property
    def rules(self) -> tuple[SafetyInterlockRule, ...]:
        return tuple(self._rules)

    def _add_rule_row(self) -> None:
        idx = len(self._rules) + 1
        new_rule = SafetyInterlockRule(
            rule_id=f"rule_{uuid.uuid4().hex[:8]}",
            name=f"互锁规则 {idx}",
            universe=1,
            start_channel=0,
            num_channels=4,
            min_values=(0.0,) * 4,
            max_values=(255.0,) * 4,
            max_change_rate=(255.0,) * 4,
            safe_default=(0.0,) * 4,
        )
        self._rules.append(new_rule)
        self.refresh()

    def _remove_selected_rule(self) -> None:
        row = self._table.currentRow()
        if 0 <= row < len(self._rules):
            self._rules.pop(row)
            self.refresh()

    def _collect_rules_from_table(self) -> list[SafetyInterlockRule]:
        collected: list[SafetyInterlockRule] = []
        for row in range(self._table.rowCount()):
            base = self._rules[row] if row < len(self._rules) else None
            name_it = self._table.item(row, 0)
            uni_it = self._table.item(row, 1)
            start_it = self._table.item(row, 2)
            cnt_it = self._table.item(row, 3)
            ratio_it = self._table.item(row, 4)
            try:
                name = (name_it.text().strip() if name_it else "") or f"Rule {row + 1}"
                uni = max(1, int((uni_it.text().strip() if uni_it else "1") or "1"))
                start1 = max(
                    1, min(DMX_CHANNELS_PER_UNIVERSE, int((start_it.text().strip() if start_it else "1") or "1"))
                )
                start0 = start1 - 1
                max_n = DMX_CHANNELS_PER_UNIVERSE - start0
                n = max(1, min(max_n, int((cnt_it.text().strip() if cnt_it else "1") or "1")))
                ratio = max(0.1, min(1.0, float((ratio_it.text().strip() if ratio_it else "0.5") or "0.5")))
            except ValueError:
                if base is not None:
                    collected.append(base)
                continue

            def _resize(src: tuple[float, ...], fill: float, count: int = n) -> tuple[float, ...]:
                trimmed = src[:count]
                return (*trimmed, *((fill,) * max(0, count - len(trimmed))))

            collected.append(
                SafetyInterlockRule(
                    rule_id=base.rule_id if base is not None else f"rule_{uuid.uuid4().hex[:8]}",
                    name=name,
                    universe=uni,
                    start_channel=start0,
                    num_channels=n,
                    min_values=_resize(base.min_values if base else (), 0.0),
                    max_values=_resize(base.max_values if base else (), 255.0),
                    max_change_rate=_resize(base.max_change_rate if base else (), 255.0),
                    safe_default=_resize(base.safe_default if base else (), 0.0),
                    warning_threshold=base.warning_threshold if base else 1,
                    soft_limit_threshold=base.soft_limit_threshold if base else 3,
                    hard_stop_threshold=base.hard_stop_threshold if base else 6,
                    blackout_device_ratio=ratio,
                )
            )
        return collected

    def set_rules(self, rules: tuple[SafetyInterlockRule, ...]) -> None:
        self._rules = list(rules)
        if self._mixer is not None and hasattr(self._mixer, "set_interlock_rules"):
            self._mixer.set_interlock_rules(self._rules)
        if self._session is not None and hasattr(self._session, "replace_document"):
            doc = self._session.document
            new_unknown = dict(doc.unknown_fields)
            new_unknown["safety_interlock_rules"] = _serialize_rules(self._rules)
            self._session.replace_document(
                msgspec.structs.replace(doc, unknown_fields=new_unknown),
                label="保存安全互锁规则",
                record_undo=True,
            )
        self.refresh()

    def accept(self) -> None:
        self.set_rules(tuple(self._collect_rules_from_table()))
        super().accept()

    def _save_and_accept(self) -> None:
        self.accept()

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
