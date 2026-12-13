"""EffectBrowserPanel view and `register_panels(registry, ctx)` entrypoint."""

from __future__ import annotations

from typing import Any, override

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QScrollArea, QSplitter, QVBoxLayout, QWidget

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets import SimplePanelRegistration

from .ai_effect_bar import AIEffectBar
from .macro_editor import EffectMacroEditor
from .param_inspector import EffectParamInspector
from .preset_grid import PresetGridWidget
from .viewmodel import EffectBrowserViewModel

EFFECTS_PANEL_DESCRIPTOR = PanelDescriptor(
    panel_id="effects",
    title="效果预设库",
    icon_name="sparkles",
    default_dock_zone="bottom",
    shortcut="Ctrl+3",
    supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
    workspace_presets=("arrangement", "quad"),
    closable=True,
    singleton=True,
    order=30,
)


class EffectBrowserPanel(QWidget):
    """Thin PySide6 view for Effect Browser (1,060+ presets, inspector, V3 macros, AI bar)."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_effects")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._vm = EffectBrowserViewModel(ctx)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)

        self._grid = PresetGridWidget(splitter)
        self._grid.search_changed.connect(lambda q, cat: self._vm.set_search(query=q, category=cat))
        self._grid.preset_selected.connect(self._vm.select_preset)
        self._grid.favorite_toggled.connect(self._vm.toggle_favorite)
        splitter.addWidget(self._grid)

        # Keep the preset list and the filter bar in place even in a shallow dock.
        scroll = QScrollArea(splitter)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        # Reserve a two-column form plus the vertical scrollbar for V3 macros.
        scroll.setMinimumWidth(364)
        right = QWidget(scroll)
        set_widget_semantic_props(right, role="subpage", repolish=False)
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(6)

        self._inspector = EffectParamInspector(right)
        self._inspector.params_changed.connect(lambda kw: self._vm.update_params(**kw))
        self._inspector.preview_toggled.connect(self._vm.set_preview_enabled)
        self._inspector.bake_requested.connect(lambda d: self._vm.bake_to_timeline(duration=d))
        self._inspector.save_vault_requested.connect(self._vm.save_to_scene_vault)
        rv.addWidget(self._inspector)

        self._macro_editor = EffectMacroEditor(right)
        self._macro_editor.macro_changed.connect(self._vm.set_macro_value)
        rv.addWidget(self._macro_editor)
        rv.addStretch()

        scroll.setWidget(right)
        splitter.addWidget(scroll)
        splitter.setSizes([580, 440])
        root.addWidget(splitter, 1)

        self._ai_bar = AIEffectBar(self)
        self._ai_bar.generate_requested.connect(self._on_ai_generate)
        self._ai_bar.save_custom_requested.connect(self._on_save_custom)
        root.addWidget(self._ai_bar)

        self._catalog_revision = -1
        self._unsub = self._vm.subscribe(self._refresh)
        self._refresh()

    @property
    def view_model(self) -> EffectBrowserViewModel:
        return self._vm

    @override
    def closeEvent(self, event: object) -> None:
        self._unsub()
        self._vm.dispose()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _on_ai_generate(self, prompt: str) -> None:
        self._vm.generate_ai_effect_v3(prompt)

    def _on_save_custom(self) -> None:
        prog = self._vm.active_program_v3()
        if prog is not None:
            self._vm.save_custom_preset(prog)

    def _refresh(self) -> None:
        if self._catalog_revision != self._vm.catalog_revision:
            self._catalog_revision = self._vm.catalog_revision
            self._grid.set_catalog(
                self._vm.filtered_presets(),
                self._vm.categories(),
                self._vm.favorites(),
                self._vm.category(),
                self._vm.selected_preset_id(),
            )
        self._inspector.sync_state(
            self._vm.selected_preset(),
            self._vm.params(),
            preview_enabled=self._vm.is_preview_enabled(),
        )
        prog = self._vm.active_program_v3()
        self._macro_editor.set_program(prog, self._vm.params().macro_values)
        proposal = self._vm.last_ai_proposal()
        err = self._vm.last_ai_error()
        msg = err or (proposal.summary if proposal is not None else "")
        self._ai_bar.set_status(msg, has_program=(prog is not None))


def register_panels(registry: Any, ctx: Any) -> None:
    """Register the `effects` panel into an `IWorkspaceRegistry` / factory registry."""
    entry = SimplePanelRegistration(
        EFFECTS_PANEL_DESCRIPTOR,
        ctx,
        vm_factory=lambda _svc: EffectBrowserViewModel(ctx),
        widget_factory=lambda c, p=None: EffectBrowserPanel(ctx=c, parent=p),
    )
    if hasattr(registry, "register_panel"):
        registry.register_panel(entry)
    elif hasattr(registry, "register"):
        registry.register(entry)
    if hasattr(registry, "register_factory"):
        registry.register_factory("effects", entry.create_widget)
