"""Matrix Slideshow Panel (PySide6 view + SimplePanelRegistration)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, override

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QPushButton,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.common_chrome import register_simple_panel

from .pixel_params import MatrixPixelParamsPanel
from .preview_grid import MatrixPreviewGrid
from .slide_editor import MatrixSlideEditor
from .viewmodel import MatrixSlideshowViewModel


class MatrixSlideshowPanel(QWidget):
    """Matrix Slideshow & Pixel Engine panel with live DMX layer output & bake."""

    def __init__(
        self,
        ctx: Any = None,
        parent: QWidget | None = None,
        *,
        vm: MatrixSlideshowViewModel | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_matrix")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self.ctx = ctx
        self._owns_vm = vm is None
        self.vm = vm or MatrixSlideshowViewModel(ctx)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        bar = QHBoxLayout()
        self._btn_play = QPushButton("播放", self)
        self._btn_play.setCheckable(True)
        set_widget_semantic_props(self._btn_play, role="pill", repolish=False)
        self._btn_play.toggled.connect(self._on_play_toggled)
        bar.addWidget(self._btn_play)

        self._btn_live = QPushButton("实时输出 (Matrix)", self)
        self._btn_live.setCheckable(True)
        set_widget_semantic_props(self._btn_live, role="pill", repolish=False)
        self._btn_live.setChecked(self.vm.live_output_enabled)
        self._btn_live.toggled.connect(self.vm.set_live_output)
        bar.addWidget(self._btn_live)

        btn_rebuild = QPushButton("重建网格", self)
        set_widget_semantic_props(btn_rebuild, role="pill", repolish=False)
        btn_rebuild.clicked.connect(self.vm.rebuild_grid)
        bar.addWidget(btn_rebuild)

        btn_bake = QPushButton("烘焙到时间线", self)
        set_widget_semantic_props(btn_bake, role="pill", repolish=False)
        btn_bake.clicked.connect(self.vm.bake_to_timeline)
        bar.addWidget(btn_bake)
        bar.addStretch(1)
        root.addLayout(bar)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.preview_grid = MatrixPreviewGrid(self.vm, splitter)
        self.tabs = QTabWidget(splitter)
        set_widget_semantic_props(self.tabs, role="subtabs", repolish=False)
        self.slide_editor = MatrixSlideEditor(self.vm, self.tabs)
        self.pixel_params = MatrixPixelParamsPanel(self.vm, self.tabs)
        self.tabs.addTab(self.slide_editor, "幻灯片 (427)")
        self.tabs.addTab(self.pixel_params, "像素与媒体 (51)")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        splitter.addWidget(self.preview_grid)
        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        root.addWidget(splitter, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(max(10, round(1000.0 / max(1.0, self.vm.fps))))
        self._timer.timeout.connect(self._on_tick)

    def _on_tab_changed(self, idx: int) -> None:
        if idx == 0:
            self.vm.source_mode = "slide"
        elif self.pixel_params.current_media_kind() != "none":
            self.vm.source_mode = "media"
        else:
            self.vm.source_mode = "pixel"

    def _on_play_toggled(self, playing: bool) -> None:
        self.vm.playing = bool(playing)
        self._btn_play.setText("暂停" if playing else "播放")
        if playing:
            self._timer.start()
        else:
            self._timer.stop()

    def _on_tick(self) -> None:
        if self.vm.playing:
            if self.vm.source_mode == "media" and self.vm.media_input.kind in ("screen_capture", "video"):
                self.pixel_params.sample_current_media()
            self.vm.step(1.0 / max(1.0, self.vm.fps))

    @override
    def closeEvent(self, event: Any) -> None:
        self._timer.stop()
        self.vm.set_live_output(False)
        if self._owns_vm:
            self.vm.dispose()
        super().closeEvent(event)


def register_panels(registry: Any, ctx: Any) -> tuple[PanelDescriptor, ...]:
    """Register Matrix Slideshow panel on `registry`."""
    descriptor = PanelDescriptor(
        panel_id="matrix",
        title="矩阵幻灯片",
        icon_name="layout-grid",
        default_dock_zone="bottom",
        shortcut="Ctrl+7",
        supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
        workspace_presets=("arrangement",),
        closable=True,
        singleton=True,
        order=60,
    )

    def _create_vm(services: Any) -> MatrixSlideshowViewModel:
        target = services.get("ctx", ctx) if isinstance(services, Mapping) else (services or ctx)
        return MatrixSlideshowViewModel(target)

    def _create_widget(c: Any = None, parent: QWidget | None = None) -> MatrixSlideshowPanel:
        return MatrixSlideshowPanel(ctx if c is None else c, parent)

    register_simple_panel(
        registry,
        descriptor,
        ctx,
        vm_factory=_create_vm,
        widget_factory=_create_widget,
    )
    if hasattr(registry, "register_widget_factory"):
        registry.register_widget_factory(descriptor.panel_id, _create_widget)
    return (descriptor,)


__all__ = ["MatrixSlideshowPanel", "register_panels"]
