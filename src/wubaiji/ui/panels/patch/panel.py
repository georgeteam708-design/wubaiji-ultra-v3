"""Warm-Ivory PatchPanel (profiles + 11,382-fixture QAbstractTableModel + QPainter 512-ch grid)."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE
from wubaiji.ui.dialogs.fixture_profile_dialog import FixtureProfileDialog
from wubaiji.ui.panels.patch.channel_controller import ChannelControllerPanel
from wubaiji.ui.panels.patch.groups_panel import FixtureGroupPanel
from wubaiji.ui.panels.patch.patch_table import PatchTableWidget
from wubaiji.ui.panels.patch.viewmodel import PatchViewModel, UniverseSlotCell
from wubaiji.ui.theme.painting import mono_font, paint_canvas_bed
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import (
    GLASS_TOKENS,
    GROUP_SWATCH_PALETTE,
    RHINE_PALETTE,
)
from wubaiji.ui.widgets.common_chrome import BadgeLabel


def _fixture_swatch_color(fixture_id: str) -> QColor:
    idx = sum(ord(ch) for ch in fixture_id) % len(GROUP_SWATCH_PALETTE)
    return QColor(GROUP_SWATCH_PALETTE[idx])


def _adaptive_ink(bg: QColor) -> QColor:
    lum = 0.299 * bg.redF() + 0.587 * bg.greenF() + 0.114 * bg.blueF()
    return QColor(RHINE_PALETTE["ink"] if lum > 0.56 else GLASS_TOKENS["active_ink"])


class _UniversePatchGrid(QWidget):
    """High-speed Warm-Ivory QPainter 32x16 DMX 512-channel occupancy grid."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._slots: tuple[UniverseSlotCell, ...] = ()
        self.setMinimumHeight(240)

    def set_slots(self, slots: tuple[UniverseSlotCell, ...]) -> None:
        self._slots = slots
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        _ = event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = max(1, self.width())
        h = max(1, self.height())
        paint_canvas_bed(painter, QRectF(0.0, 0.0, float(w), float(h)), style="monitor", top_rim=False)

        cols, rows = 32, 16
        cell_w = w / cols
        cell_h = h / rows
        unassigned_fill = QColor(RHINE_PALETTE["surface"])
        unassigned_border = QColor(RHINE_PALETTE["hairline"])
        unassigned_fg = QColor(RHINE_PALETTE["disabled"])
        conflict_fill = QColor(RHINE_PALETTE["status_err"])
        conflict_fg = QColor(GLASS_TOKENS["active_ink"])
        assigned_border = QColor(RHINE_PALETTE["border"])
        painter.setFont(mono_font(8))

        for idx in range(DMX_CHANNELS_PER_UNIVERSE):
            r = idx // cols
            c = idx % cols
            rect = QRectF(c * cell_w + 1.0, r * cell_h + 1.0, max(1.0, cell_w - 2.0), max(1.0, cell_h - 2.0))
            slot = self._slots[idx] if idx < len(self._slots) else None
            if slot is not None and slot.fixture_id is not None:
                if slot.conflict:
                    fill = conflict_fill
                    fg = conflict_fg
                    border = conflict_fill
                else:
                    fill = _fixture_swatch_color(slot.fixture_id)
                    fg = _adaptive_ink(fill)
                    border = assigned_border
            else:
                fill = unassigned_fill
                fg = unassigned_fg
                border = unassigned_border

            painter.setPen(QPen(border, 1.0))
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, 3.0, 3.0)
            if cell_w >= 20 and cell_h >= 14:
                painter.setPen(fg)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(idx + 1))
        painter.end()


class PatchPanel(QWidget):
    """Unified Warm-Ivory Fixture Patch Panel (Profiles, 512-ch Universe Grid, and PatchTable)."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = PatchViewModel(
            session=getattr(ctx, "session", None),
            commands=getattr(ctx, "commands", None),
            events=getattr(ctx, "events", None),
        )
        self.setObjectName("workspace_patch")
        self.setWindowTitle("配接")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._build_ui()
        self._unsub = self._vm.subscribe(self.refresh)
        self.refresh()

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self._unsub()
        self._vm.dispose()
        super().closeEvent(event)

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        root.addWidget(splitter, 1)

        # Left column: profile library + batch patch controls
        left = QWidget(splitter)
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(6)
        lib_hdr = QLabel("设备类型库", left)
        set_widget_semantic_props(lib_hdr, role="zone-header", repolish=False)
        left_lay.addWidget(lib_hdr)
        self._profile_list = QListWidget(left)
        left_lay.addWidget(self._profile_list, 1)

        prof_btns = QHBoxLayout()
        new_prof = QPushButton("新建类型", left)
        set_widget_semantic_props(new_prof, role="pill", repolish=False)
        new_prof.clicked.connect(self._create_profile)
        prof_btns.addWidget(new_prof)
        edit_prof = QPushButton("编辑类型", left)
        set_widget_semantic_props(edit_prof, role="pill", repolish=False)
        edit_prof.clicked.connect(self._edit_profile)
        prof_btns.addWidget(edit_prof)
        left_lay.addLayout(prof_btns)

        patch_bar = QHBoxLayout()
        patch_bar.addWidget(QLabel("宇宙:", left))
        self._uni_spin = QSpinBox(left)
        self._uni_spin.setRange(1, 63999)
        self._uni_spin.valueChanged.connect(self._on_universe_changed)
        patch_bar.addWidget(self._uni_spin)

        patch_bar.addWidget(QLabel("数量:", left))
        self._count_spin = QSpinBox(left)
        self._count_spin.setRange(1, 1024)
        patch_bar.addWidget(self._count_spin)

        add_fx_btn = QPushButton("自动配接", left)
        set_widget_semantic_props(add_fx_btn, role="pill", variant="primary", repolish=False)
        add_fx_btn.clicked.connect(self._batch_patch)
        patch_bar.addWidget(add_fx_btn)
        left_lay.addLayout(patch_bar)
        splitter.addWidget(left)

        # Right column: summary header + tabs (512 Universe Grid + Patch Table)
        right = QWidget(splitter)
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(6)

        summary_bar = QHBoxLayout()
        self._uni_summary_lbl = QLabel("U1 · 0/512 ch (0%) · 首空 CH1", right)
        set_widget_semantic_props(self._uni_summary_lbl, role="readout", repolish=False)
        summary_bar.addWidget(self._uni_summary_lbl, 1)
        self._conflict_badge = BadgeLabel("0 冲突", variant="success", parent=right)
        summary_bar.addWidget(self._conflict_badge)
        right_lay.addLayout(summary_bar)

        tabs = QTabWidget(right)
        set_widget_semantic_props(tabs, role="subtabs", repolish=False)
        self._grid = _UniversePatchGrid(tabs)
        tabs.addTab(self._grid, "配接网格")

        self._table = PatchTableWidget(tabs)
        self._table.filter_changed.connect(self._on_filter_changed)
        self._table.renumber_requested.connect(self._on_renumber)
        self._table.delete_requested.connect(self._on_delete)
        tabs.addTab(self._table, "表格")
        right_lay.addWidget(tabs, 1)

        splitter.addWidget(right)
        splitter.setSizes([260, 640])

    def _update_universe_summary(self, slots: tuple[UniverseSlotCell, ...], conflict_count: int) -> None:
        uni = self._uni_spin.value()
        used = sum(1 for s in slots if s.fixture_id is not None)
        first_free = next((s.channel for s in slots if s.fixture_id is None), None)
        pct = round(used * 100.0 / DMX_CHANNELS_PER_UNIVERSE)
        free_txt = f"首空 CH{first_free}" if first_free is not None else "已满"
        self._uni_summary_lbl.setText(f"U{uni} · {used}/512 ch ({pct}%) · {free_txt}")
        if conflict_count > 0:
            self._conflict_badge.setText(f"{conflict_count} 冲突")
            self._conflict_badge.set_variant("danger")
        else:
            self._conflict_badge.setText("0 冲突")
            self._conflict_badge.set_variant("success")

    def refresh(self) -> None:
        self._profile_list.clear()
        for prof in self._vm.list_profiles():
            it = QListWidgetItem(f"{prof.name} ({prof.effective_channel_count()}ch)")
            it.setData(Qt.ItemDataRole.UserRole, prof.id)
            self._profile_list.addItem(it)

        rows, conflicts = self._vm.build_rows()
        self._table.set_rows(rows, conflict_count=len(conflicts))
        slots = self._vm.build_universe_grid()
        self._grid.set_slots(slots)
        self._update_universe_summary(slots, len(conflicts))

    def _selected_profile_id(self) -> str:
        it = self._profile_list.currentItem()
        return str(it.data(Qt.ItemDataRole.UserRole) or "") if it is not None else ""

    def _create_profile(self) -> None:
        dlg = FixtureProfileDialog(parent=self)
        if dlg.exec():
            prof = dlg.build_profile()
            self._vm.upsert_profile(prof)
            self.refresh()

    def _edit_profile(self) -> None:
        pid = self._selected_profile_id()
        prof = self._vm.profiles_by_id().get(pid)
        if prof is None:
            return
        dlg = FixtureProfileDialog(prof, parent=self)
        if dlg.exec():
            self._vm.upsert_profile(dlg.build_profile())
            self.refresh()

    def _on_universe_changed(self, uni: int) -> None:
        self._vm.set_selected_universe(uni)
        slots = self._vm.build_universe_grid()
        self._grid.set_slots(slots)
        _, conflicts = self._vm.build_rows()
        self._update_universe_summary(slots, len(conflicts))

    def _on_filter_changed(self, query: str, conflicts_only: bool) -> None:
        self._vm.set_search_query(query)
        self._vm.set_conflicts_only(conflicts_only)
        rows, conflicts = self._vm.build_rows()
        self._table.set_rows(rows, conflict_count=len(conflicts))

    def _batch_patch(self) -> None:
        pid = self._selected_profile_id()
        if not pid:
            return
        self._vm.add_fixtures(pid, count=self._count_spin.value(), universe=self._uni_spin.value())
        self.refresh()

    def _on_renumber(self, fixture_ids: list[str]) -> None:
        if not fixture_ids:
            return
        uni, ok_u = QInputDialog.getInt(self, "重编号", "起始宇宙:", self._uni_spin.value(), 1, 63999)
        if not ok_u:
            return
        ch, ok_c = QInputDialog.getInt(self, "重编号", "起始通道:", 1, 1, 512)
        if not ok_c:
            return
        self._vm.renumber_fixtures(fixture_ids, start_universe=uni, start_channel=ch)
        self.refresh()

    def _on_delete(self, fixture_ids: list[str]) -> None:
        if fixture_ids and self._vm.remove_fixtures(fixture_ids):
            self.refresh()


__all__ = ["ChannelControllerPanel", "FixtureGroupPanel", "PatchPanel"]
