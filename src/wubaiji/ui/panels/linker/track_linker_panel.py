"""TrackLinkerPanel supporting all 40 Track Linker presets, curve preview, rule groups & bypass."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.panels.linker.viewmodel import (
    LINK_PRESET_BY_ID,
    LINK_PRESETS,
    LinkerViewModel,
)
from wubaiji.ui.theme.painting import paint_canvas_bed, paint_grid_lines, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import BRAND_ORANGE_INK, BRAND_ORANGE_SELECTED, RHINE_PALETTE


class LinkCurvePreviewWidget(QWidget):
    """Warm-Ivory QPainter transfer curve preview (0..255 input -> 0..255 output)."""

    def __init__(self, vm: LinkerViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self._preset_id = "passthrough"
        self._params: dict[str, Any] = {}
        self.setMinimumHeight(110)
        self.setMaximumHeight(150)

    def set_curve(self, preset_id: str, params: Mapping[str, Any] | None = None) -> None:
        self._preset_id = preset_id or "passthrough"
        self._params = dict(params or {})
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        _ = event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = max(1, self.width()), max(1, self.height())
        rect = QRectF(0.0, 0.0, float(w), float(h))
        paint_canvas_bed(p, rect, style="paper", top_rim=True)

        plot = rect.adjusted(10.0, 10.0, -10.0, -18.0)
        paint_grid_lines(p, plot, subdivisions=4, center_cross=True)
        p.setPen(QPen(QColor(RHINE_PALETTE["border"]), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(plot)

        if self._preset_id in LINK_PRESET_BY_ID and plot.width() > 4.0 and plot.height() > 4.0:
            samples = 64
            pts: list[QPointF] = []
            for i in range(samples + 1):
                t = i / samples
                y_val = self._vm.evaluate_link_preview(self._preset_id, t * 255.0, self._params)
                ny = max(0.0, min(1.0, y_val / 255.0))
                pts.append(QPointF(plot.left() + t * plot.width(), plot.bottom() - ny * plot.height()))

            fill = QPainterPath(QPointF(pts[0].x(), plot.bottom()))
            for pt in pts:
                fill.lineTo(pt)
            fill.lineTo(QPointF(pts[-1].x(), plot.bottom()))
            fill.closeSubpath()
            fill_col = QColor(BRAND_ORANGE_SELECTED)
            fill_col.setAlpha(70)
            p.fillPath(fill, fill_col)

            stroke = QPainterPath(pts[0])
            for pt in pts[1:]:
                stroke.lineTo(pt)
            p.setPen(QPen(QColor(BRAND_ORANGE_INK), 2.0))
            p.drawPath(stroke)

        p.setFont(ui_font(7.5))
        p.setPen(QColor(RHINE_PALETTE["muted"]))
        p.drawText(
            QRectF(plot.left(), plot.bottom() + 2.0, plot.width(), 14.0),
            Qt.AlignmentFlag.AlignCenter,
            f"输入 0..255 → 输出 0..255 ({self._preset_id})",
        )
        p.end()


class TrackLinkerPanel(QWidget):
    """Clean Warm-Ivory TrackLinkerPanel supporting all 40 presets & live curve preview."""

    def __init__(self, vm: LinkerViewModel | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm if vm is not None else LinkerViewModel()
        self._param_widgets: dict[str, QDoubleSpinBox] = {}
        self._editing_rule_id: str = ""
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        top = QHBoxLayout()
        self._master_enable = QCheckBox("启用实时通道关联 (Linker)", self)
        self._master_enable.toggled.connect(self._vm.set_linker_enabled)
        top.addWidget(self._master_enable)

        self._preset_combo = QComboBox(self)
        for p in LINK_PRESETS:
            self._preset_combo.addItem(f"[{p.category}] {p.name}", p.id)
        self._preset_combo.currentIndexChanged.connect(self._on_preset_combo_changed)
        top.addWidget(self._preset_combo, 1)

        add_btn = QPushButton("添加规则", self)
        set_widget_semantic_props(add_btn, role="pill", variant="primary", repolish=False)
        add_btn.clicked.connect(self._add_rule)
        top.addWidget(add_btn)

        del_btn = QPushButton("删除规则", self)
        set_widget_semantic_props(del_btn, role="pill", repolish=False)
        del_btn.clicked.connect(self._remove_selected)
        top.addWidget(del_btn)
        root.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self._rule_list = QListWidget(splitter)
        self._rule_list.currentItemChanged.connect(self._on_rule_selected)
        splitter.addWidget(self._rule_list)

        editor = QWidget(splitter)
        set_widget_semantic_props(editor, role="card", repolish=False)
        ed_lay = QVBoxLayout(editor)
        ed_lay.setContentsMargins(8, 8, 8, 8)
        ed_lay.setSpacing(6)

        self._curve_preview = LinkCurvePreviewWidget(self._vm, editor)
        ed_lay.addWidget(self._curve_preview)

        self._form = QFormLayout()
        self._group_edit = QLineEdit(editor)
        self._group_edit.editingFinished.connect(self._on_group_edited)
        self._form.addRow("规则分组:", self._group_edit)

        self._pairing_lbl = QLabel("-", editor)
        set_widget_semantic_props(self._pairing_lbl, role="readout", repolish=False)
        self._form.addRow("通道配对:", self._pairing_lbl)

        self._rule_enable = QCheckBox("规则启用 (取消勾选即旁通)", editor)
        self._rule_enable.toggled.connect(self._on_rule_toggled)
        self._form.addRow(self._rule_enable)

        self._params_box = QWidget(editor)
        self._params_layout = QFormLayout(self._params_box)
        self._form.addRow("预设参数:", self._params_box)
        ed_lay.addLayout(self._form, 1)

        splitter.addWidget(editor)
        splitter.setSizes([300, 400])
        root.addWidget(splitter, 1)

    def refresh(self, *, select_rule_id: str | None = None) -> None:
        target_id = select_rule_id if select_rule_id is not None else self._current_rule_id()
        with QSignalBlocker(self._master_enable):
            self._master_enable.setChecked(self._vm.linker_enabled)

        matched_row = -1
        with QSignalBlocker(self._rule_list):
            self._rule_list.clear()
            for idx, rule in enumerate(self._vm.list_link_rules()):
                state = "●" if rule.enabled else "○"
                src = ",".join(rule.src_channels)
                dst = ",".join(rule.dst_channels)
                item = QListWidgetItem(f"{state} [{rule.group_label}] {rule.name} ({src}→{dst})")
                item.setData(Qt.ItemDataRole.UserRole, rule.id)
                self._rule_list.addItem(item)
                if target_id and rule.id == target_id:
                    matched_row = idx
            if matched_row >= 0:
                self._rule_list.setCurrentRow(matched_row)

        if matched_row >= 0:
            self._load_rule_into_editor(self._rule_list.item(matched_row))
        else:
            self._clear_param_rows()
            self._editing_rule_id = ""
            self._pairing_lbl.setText("-")
            self._on_preset_combo_changed()

    def _on_preset_combo_changed(self) -> None:
        if self._rule_list.currentItem() is None:
            pid = str(self._preset_combo.currentData() or "passthrough")
            self._curve_preview.set_curve(pid)

    def _current_rule_id(self) -> str:
        it = self._rule_list.currentItem()
        return str(it.data(Qt.ItemDataRole.UserRole) or "") if it is not None else ""

    def _add_rule(self) -> None:
        pid = str(self._preset_combo.currentData() or "passthrough")
        rule = self._vm.add_link_rule(pid, group_label=self._group_edit.text().strip() or "默认分组")
        self.refresh(select_rule_id=rule.id)

    def _remove_selected(self) -> None:
        rid = self._current_rule_id()
        if rid and self._vm.remove_link_rule(rid):
            self._editing_rule_id = ""
            self.refresh(select_rule_id="")

    def _on_rule_toggled(self, checked: bool) -> None:
        rid = self._current_rule_id()
        if rid:
            self._vm.toggle_link_rule(rid, checked)
            self.refresh(select_rule_id=rid)

    def _on_group_edited(self) -> None:
        rid = self._editing_rule_id or self._current_rule_id()
        if not rid:
            return
        if self._vm.update_link_rule_group(rid, self._group_edit.text()):
            self._group_edit.setModified(False)
            self.refresh(select_rule_id=self._current_rule_id() or rid)

    def _on_param_changed(self, rule_id: str, preset_id: str, key: str, val: float) -> None:
        self._vm.update_link_rule_params(rule_id, {key: val})
        rule = next((r for r in self._vm.list_link_rules() if r.id == rule_id), None)
        self._curve_preview.set_curve(preset_id, rule.params if rule else None)

    def _clear_param_rows(self) -> None:
        while self._params_layout.rowCount():
            self._params_layout.removeRow(0)
        self._param_widgets.clear()

    def _load_rule_into_editor(self, current: QListWidgetItem | None) -> None:
        self._clear_param_rows()
        if current is None:
            self._editing_rule_id = ""
            self._pairing_lbl.setText("-")
            self._on_preset_combo_changed()
            return
        rid = str(current.data(Qt.ItemDataRole.UserRole) or "")
        rule = next((r for r in self._vm.list_link_rules() if r.id == rid), None)
        if rule is None:
            self._editing_rule_id = ""
            return
        self._editing_rule_id = rule.id
        with QSignalBlocker(self._group_edit):
            self._group_edit.setText(rule.group_label)
        self._group_edit.setModified(False)
        self._pairing_lbl.setText(f"{', '.join(rule.src_channels)} → {', '.join(rule.dst_channels)}")
        with QSignalBlocker(self._rule_enable):
            self._rule_enable.setChecked(rule.enabled)
        self._curve_preview.set_curve(rule.preset_id, rule.params)

        preset = LINK_PRESET_BY_ID.get(rule.preset_id)
        if preset is None:
            return
        for pspec in preset.params_def:
            spin = QDoubleSpinBox(self._params_box)
            spin.setRange(pspec.minimum, pspec.maximum)
            spin.setValue(float(rule.params.get(pspec.key, pspec.default)))
            spin.valueChanged.connect(
                lambda val, k=pspec.key, r_id=rule.id, p_id=rule.preset_id: self._on_param_changed(r_id, p_id, k, val)
            )
            self._params_layout.addRow(pspec.label, spin)
            self._param_widgets[pspec.key] = spin

    def _on_rule_selected(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if self._editing_rule_id and self._group_edit.isModified():
            self._vm.update_link_rule_group(self._editing_rule_id, self._group_edit.text())
            self._group_edit.setModified(False)
            prev_id = self._editing_rule_id
            prev_rule = next((r for r in self._vm.list_link_rules() if r.id == prev_id), None)
            if prev_rule is not None:
                for i in range(self._rule_list.count()):
                    it = self._rule_list.item(i)
                    if it is not None and str(it.data(Qt.ItemDataRole.UserRole) or "") == prev_id:
                        state = "●" if prev_rule.enabled else "○"
                        src = ",".join(prev_rule.src_channels)
                        dst = ",".join(prev_rule.dst_channels)
                        it.setText(f"{state} [{prev_rule.group_label}] {prev_rule.name} ({src}→{dst})")
                        break
        self._load_rule_into_editor(current)
