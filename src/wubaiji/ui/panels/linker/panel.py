"""Combined LinkerPanel hosting TrackLinkerPanel (40 presets) & SelfMapPanel (12 presets)."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget

from wubaiji.ui.panels.linker.self_map_panel import SelfMapPanel
from wubaiji.ui.panels.linker.track_linker_panel import TrackLinkerPanel
from wubaiji.ui.panels.linker.viewmodel import LinkerViewModel
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props


class LinkerPanel(QWidget):
    """Unified `processor` dock widget hosting Track Linker and SelfMap tabs."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = LinkerViewModel(session=getattr(ctx, "session", None))
        self.setObjectName("workspace_processor")
        self.setWindowTitle("关联器 Linker")
        set_widget_semantic_props(self, role="panel", repolish=False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        tabs = QTabWidget(self)
        set_widget_semantic_props(tabs, role="subtabs", repolish=False)
        self.track_linker = TrackLinkerPanel(self._vm, tabs)
        self.self_map = SelfMapPanel(self._vm, tabs)
        tabs.addTab(self.track_linker, "通道关联 (40 预设)")
        tabs.addTab(self.self_map, "自映射处理 (12 预设)")
        lay.addWidget(tabs, 1)
        self._unsub = self._vm.subscribe(self._refresh)

    def _refresh(self) -> None:
        self.track_linker.refresh()
        self.self_map.refresh()

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self._unsub()
        self._vm.dispose()
        super().closeEvent(event)


__all__ = ["LinkerPanel", "SelfMapPanel", "TrackLinkerPanel"]
