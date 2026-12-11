"""Boat Oarsmen Spatial Choreography Panel (92%+ stage footprint + SimplePanelRegistration)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, override

from PySide6.QtCore import QTimer
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QPushButton, QToolButton, QWidget

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.common_chrome import register_simple_panel

from .inspector import SpatialInspector
from .stage_canvas import SpatialStageCanvas
from .viewmodel import FORMATION_GENERATORS, FormationKind, SpatialChoreographyViewModel


class SpatialChoreographyPanel(QWidget):
    """Boat Oarsmen 2D/3D spatial choreography panel leaving >=92% area to stage canvas."""

    def __init__(
        self,
        ctx: Any = None,
        parent: QWidget | None = None,
        *,
        vm: SpatialChoreographyViewModel | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_oarsmen_stage")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self.ctx = ctx
        self._owns_vm = vm is None
        self.vm = vm or SpatialChoreographyViewModel(ctx)

        self.canvas = SpatialStageCanvas(self.vm, self)
        self.inspector = SpatialInspector(self.vm, self)
        self.inspector.setVisible(self.vm.inspector_open)

        # Floating top capsule toolbar matching v2_oarsmen.png (<=8% total area)
        self._pill_bar = QFrame(self.canvas)
        self._pill_bar.setObjectName("spatialFloatingChrome")
        set_widget_semantic_props(self._pill_bar, role="card", repolish=False)
        pill_layout = QHBoxLayout(self._pill_bar)
        pill_layout.setContentsMargins(8, 4, 8, 4)
        pill_layout.setSpacing(4)

        btn_formation = QToolButton(self._pill_bar)
        btn_formation.setText("阵型卡包")
        btn_formation.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        set_widget_semantic_props(btn_formation, role="pill", repolish=False)
        form_menu = QMenu(btn_formation)
        for kind in FORMATION_GENERATORS:
            act = form_menu.addAction(kind)
            act.triggered.connect(lambda _chk=False, k=kind: self._pick_formation(k))
        btn_formation.setMenu(form_menu)
        pill_layout.addWidget(btn_formation)

        self._btn_play = QPushButton("播放", self._pill_bar)
        self._btn_play.setCheckable(True)
        set_widget_semantic_props(self._btn_play, role="pill", repolish=False)
        self._btn_play.toggled.connect(self._on_play_toggled)
        pill_layout.addWidget(self._btn_play)

        self._btn_inspector = QPushButton("参数", self._pill_bar)
        self._btn_inspector.setCheckable(True)
        set_widget_semantic_props(self._btn_inspector, role="pill", repolish=False)
        self._btn_inspector.setChecked(self.vm.inspector_open)
        self._btn_inspector.toggled.connect(self._toggle_inspector)
        pill_layout.addWidget(self._btn_inspector)

        btn_bake = QPushButton("烘焙", self._pill_bar)
        set_widget_semantic_props(btn_bake, role="pill", repolish=False)
        btn_bake.clicked.connect(self.vm.bake_to_timeline)
        pill_layout.addWidget(btn_bake)
        self._pill_bar.adjustSize()

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(16)
        self._tick_timer.timeout.connect(self._on_tick)
        self.canvas.play_toggle_requested.connect(self._btn_play.toggle)

    def _pick_formation(self, kind: str) -> None:
        typed: FormationKind = kind  # type: ignore[assignment]
        self.vm.apply_formation(kind=typed)

    @override
    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._relayout()

    def _relayout(self) -> None:
        w, h = self.width(), self.height()
        if self.inspector.isVisible():
            insp_w = min(260, max(180, w // 4))
            self.canvas.setGeometry(0, 0, max(0, w - insp_w), h)
            self.inspector.setGeometry(max(0, w - insp_w), 0, insp_w, h)
        else:
            self.canvas.setGeometry(0, 0, w, h)
        pill_x = max(10, (self.canvas.width() - self._pill_bar.width()) // 2)
        self._pill_bar.move(pill_x, 10)

    def stage_viewport_ratio(self) -> float:
        """Compute active stage canvas ratio relative to panel footprint."""
        total = max(1, self.width() * self.height())
        chrome_area = self._pill_bar.width() * self._pill_bar.height()
        canvas_area = max(0, self.canvas.width() * self.canvas.height() - chrome_area)
        return canvas_area / float(total)

    def _toggle_inspector(self, open_drawer: bool) -> None:
        self.vm.inspector_open = bool(open_drawer)
        self.inspector.setVisible(bool(open_drawer))
        self._relayout()

    def _on_play_toggled(self, playing: bool) -> None:
        self.vm.playing = bool(playing)
        self._btn_play.setText("暂停" if playing else "播放")
        if playing:
            self._tick_timer.start()
        else:
            self._tick_timer.stop()

    def _on_tick(self) -> None:
        if self.vm.playing:
            self.vm.step(0.016)

    @override
    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self.vm.playing and not self._tick_timer.isActive():
            self._tick_timer.start()

    @override
    def hideEvent(self, event: QHideEvent) -> None:
        self._tick_timer.stop()
        super().hideEvent(event)

    @override
    def closeEvent(self, event: Any) -> None:
        self._tick_timer.stop()
        if self._owns_vm:
            self.vm.dispose()
        super().closeEvent(event)


def register_panels(registry: Any, ctx: Any) -> tuple[PanelDescriptor, ...]:
    """Register Boat Oarsmen Spatial Choreography panel on `registry`."""
    descriptor = PanelDescriptor(
        panel_id="oarsmen_stage",
        title="平面编排 Boat Oarsmen",
        icon_name="compass",
        default_dock_zone="center",
        shortcut="",
        supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
        workspace_presets=("oarsmen", "minimal_studio"),
        closable=True,
        singleton=True,
        order=30,
    )

    def _create_vm(services: Any) -> SpatialChoreographyViewModel:
        target = services.get("ctx", ctx) if isinstance(services, Mapping) else (services or ctx)
        return SpatialChoreographyViewModel(target)

    def _create_widget(c: Any = None, parent: QWidget | None = None) -> SpatialChoreographyPanel:
        return SpatialChoreographyPanel(ctx if c is None else c, parent)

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


__all__ = ["SpatialChoreographyPanel", "register_panels"]
