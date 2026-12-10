"""Cue store sub-page for saving, recalling, updating, and deleting Programmer cues."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets import ChamferCard, EmptyStateBanner, SearchFilterBar

from .viewmodel import CueEntry


class CueStorePage(QWidget):
    """Thin view for Programmer Cue Store bank."""

    save_requested = Signal(str)
    recall_requested = Signal(str)
    update_requested = Signal(str)
    delete_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        set_widget_semantic_props(self, role="subpage", repolish=False)
        self._all_cues: tuple[CueEntry, ...] = ()
        self._active_cue_id: str = ""
        self._query: str = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(4)
        self._name_edit = QLineEdit(self)
        self._name_edit.setPlaceholderText("输入新 Cue 名称...")
        bar.addWidget(self._name_edit, 1)

        save_btn = QPushButton("存为 Cue", self)
        set_widget_semantic_props(save_btn, role="pill", variant="primary", repolish=False)
        save_btn.clicked.connect(self._on_save)
        bar.addWidget(save_btn)
        root.addLayout(bar)

        self._filter_bar = SearchFilterBar("筛选 Cue…", show_count_badge=True, parent=self)
        self._filter_bar.text_changed.connect(self._on_filter_changed)
        root.addWidget(self._filter_bar)

        self._empty_banner = EmptyStateBanner(
            "暂无 Cue",
            "调整通道后输入名称并点击「存为 Cue」即可保存快照。",
            icon_name="bookmark",
            parent=self,
        )
        root.addWidget(self._empty_banner, 1)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._grid_host = QWidget(self._scroll)
        self._grid = QGridLayout(self._grid_host)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(6)
        self._scroll.setWidget(self._grid_host)
        root.addWidget(self._scroll, 1)

    def _on_save(self) -> None:
        name = self._name_edit.text().strip()
        self.save_requested.emit(name)
        self._name_edit.clear()

    def _on_filter_changed(self, text: str) -> None:
        self._query = str(text or "").strip().lower()
        self._rebuild_grid()

    def set_cues(self, cues: tuple[CueEntry, ...], active_cue_id: str) -> None:
        self._all_cues = cues
        self._active_cue_id = active_cue_id
        self._rebuild_grid()

    def _rebuild_grid(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.deleteLater()

        filtered = tuple(c for c in self._all_cues if not self._query or self._query in c.name.lower())
        self._filter_bar.set_count(len(filtered))
        has_cues = bool(filtered)
        self._empty_banner.setVisible(not has_cues)
        self._scroll.setVisible(has_cues)

        cols = 2
        for idx, cue in enumerate(filtered):
            card = ChamferCard(
                cue.name,
                subtitle=f"{len(cue.values)} 台设备",
                badge="ACTIVE" if cue.cue_id == self._active_cue_id else "CUE",
                accent_color=cue.color,
                clickable=True,
                parent=self._grid_host,
            )
            card.set_active(cue.cue_id == self._active_cue_id)
            card.clicked.connect(lambda cid=cue.cue_id: self.recall_requested.emit(cid))

            actions = QHBoxLayout()
            actions.setSpacing(4)
            upd_btn = QPushButton("更新", card)
            set_widget_semantic_props(upd_btn, role="pill", repolish=False)
            upd_btn.clicked.connect(lambda _=False, cid=cue.cue_id: self.update_requested.emit(cid))
            actions.addWidget(upd_btn)

            del_btn = QPushButton("删除", card)
            set_widget_semantic_props(del_btn, role="pill", variant="danger", repolish=False)
            del_btn.clicked.connect(lambda _=False, cid=cue.cue_id: self.delete_requested.emit(cid))
            actions.addWidget(del_btn)
            card.content_layout().addLayout(actions)

            self._grid.addWidget(card, idx // cols, idx % cols)
