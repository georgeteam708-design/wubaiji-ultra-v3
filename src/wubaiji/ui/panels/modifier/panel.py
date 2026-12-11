"""ModifierStudioPanel view and `register_panels(registry, ctx)` entrypoint."""

from __future__ import annotations

from typing import Any, override

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSplitter, QVBoxLayout, QWidget

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets import SimplePanelRegistration

from .chain_view import ModifierChainView
from .node_inspector import ModifierNodeInspector
from .viewmodel import ModifierStudioViewModel

MODIFIER_PANEL_DESCRIPTOR = PanelDescriptor(
    panel_id="modifier_studio",
    title="信号修改器工坊",
    icon_name="git-merge",
    default_dock_zone="right",
    shortcut="",
    supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
    workspace_presets=("arrangement", "quad"),
    closable=True,
    singleton=True,
    order=60,
)


class ModifierStudioPanel(QWidget):
    """Thin PySide6 view for the 5-in-1 Modifier Studio."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_modifier_studio")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._vm = ModifierStudioViewModel(ctx)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)

        self._chain_view = ModifierChainView(splitter)
        self._chain_view.domain_selected.connect(self._vm.set_domain_filter)
        self._chain_view.add_node_requested.connect(self._vm.add_node)
        self._chain_view.node_selected.connect(self._vm.select_node)
        self._chain_view.bypass_toggled.connect(self._vm.set_bypass)
        self._chain_view.solo_toggled.connect(self._vm.set_solo)
        self._chain_view.move_requested.connect(self._vm.move_node)
        self._chain_view.remove_requested.connect(self._vm.remove_node)
        splitter.addWidget(self._chain_view)

        self._inspector = ModifierNodeInspector(splitter)
        self._inspector.target_channel_changed.connect(self._vm.set_target_channel)
        self._inspector.param_changed.connect(self._vm.update_node_param)
        self._inspector.preset_saved.connect(self._vm.save_preset)
        self._inspector.preset_loaded.connect(self._vm.load_preset)
        self._inspector.apply_clip_requested.connect(self._vm.apply_to_selected_clip)
        splitter.addWidget(self._inspector)
        splitter.setSizes([380, 320])

        root.addWidget(splitter, 1)

        self._unsub = self._vm.subscribe(self._refresh)
        self._refresh()

    @property
    def view_model(self) -> ModifierStudioViewModel:
        return self._vm

    @override
    def closeEvent(self, event: object) -> None:
        self._unsub()
        self._vm.dispose()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _refresh(self) -> None:
        self._chain_view.set_state(
            self._vm.domain_filter(),
            self._vm.nodes(),
            self._vm.selected_node_id(),
        )
        self._inspector.set_state(
            target_channel=self._vm.target_channel(),
            node=self._vm.selected_node(),
            curve=self._vm.preview_transfer_curve(),
            compiled=self._vm.compile_post_program(),
            preset_names=self._vm.preset_names(),
        )


def register_panels(registry: Any, ctx: Any) -> None:
    """Register the `modifier_studio` panel into an `IWorkspaceRegistry` / factory registry."""
    entry = SimplePanelRegistration(
        MODIFIER_PANEL_DESCRIPTOR,
        ctx,
        vm_factory=lambda _svc: ModifierStudioViewModel(ctx),
        widget_factory=lambda c, p=None: ModifierStudioPanel(ctx=c, parent=p),
    )
    if hasattr(registry, "register_panel"):
        registry.register_panel(entry)
    elif hasattr(registry, "register"):
        registry.register(entry)
    if hasattr(registry, "register_factory"):
        registry.register_factory("modifier_studio", entry.create_widget)
