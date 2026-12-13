"""Workspace panel catalog, 6 canonical layout specs, and `WorkspaceRegistry`.

Design invariants:
- Pure-Python metadata catalog (ZERO Qt imports at module load time) containing all
  **26 panel specs** (4 `PANEL_CATALOG` groups + standalone `viewer`) and all **6 workspace
  layouts** (5 Classic + Minimal Studio with exact title overrides) verified against
  `golden_baselines/feature_ui_parity_manifest.json`.
- Zero retired stubs (`_route_order_dock` / `route_order` is explicitly absent).
- `WorkspaceRegistry` implements `IWorkspaceRegistry` and cleanly binds pluggable panel
  factories contributed by `wubaiji.ui.panels.*`, falling back to a styled
  `PanelPlaceholderWidget` whenever a panel plugin is not yet registered so the shell
  ALWAYS boots cleanly in isolation.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from typing import Any, Final

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import IPanelDescriptor, PanelDescriptor

from ._builtin_registry_specs import (
    ALL_LAYOUT_IDS,
    CLASSIC_LAYOUT_IDS,
    DEFAULT_CLASSIC_WORKSPACE,
    MINIMAL_TITLE_OVERRIDES,
    MINIMAL_WORKSPACE_ID,
    PANEL_CATALOG_GROUPS,
    PANEL_SPECS,
    PANEL_SPECS_BY_ID,
    STANDALONE_VIEWPORT_GROUP,
    WORKSPACE_LAYOUT_SPECS,
    PanelSpec,
    PanelWidgetFactory,
    WorkspaceLayoutSpec,
    WorkspaceSplitSpec,
    WorkspaceTabSpec,
)

CHANNEL_CONTROLLER_DESCRIPTOR: Final = PanelDescriptor(
    panel_id="channel_controller",
    title="通道直接测试",
    icon_name="adjustments-horizontal",
    default_dock_zone="bottom",
    supported_ui_modes=(UiMode.CLASSIC,),
    workspace_presets=("control",),
    order=22,
)


def _extension_spec(desc: PanelDescriptor, group: str = "扩展面板") -> PanelSpec:
    return PanelSpec(
        panel_id=desc.panel_id,
        object_name=f"workspace_{desc.panel_id}",
        title=desc.title,
        icon_name=desc.icon_name or "layout-sidebar",
        catalog_group=group,
        in_panel_catalog=True,
        default_dock_zone=desc.default_dock_zone.capitalize() or "Right",
        closable=desc.closable,
        shortcut=desc.shortcut or None,
        order=desc.order,
    )


# Keep the original 26 dock specs and all shipped exit codes intact. Only
# explicitly named extensions can be addressed by the player or command line.
STUDIO_PANEL_SPECS: Final = (
    *PANEL_SPECS,
    _extension_spec(CHANNEL_CONTROLLER_DESCRIPTOR, PANEL_SPECS_BY_ID["patch"].catalog_group),
)

# =============================================================================
# Built-in Descriptor Adapter & Placeholder Widget
# =============================================================================


class SimplePanelRegistration:
    """Reusable `IPanelDescriptor`-compatible panel registration adapter (ZERO Qt imports).

    Replaces repeated `_XxxPanelRegistration` boilerplate across `wubaiji.ui.panels.*`.
    """

    def __init__(
        self,
        descriptor: PanelDescriptor,
        ctx: Any = None,
        *,
        vm_factory: Callable[[Any], Any] | None = None,
        widget_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._descriptor = descriptor
        self._ctx = ctx
        self._vm_factory = vm_factory
        self._widget_factory = widget_factory

    @property
    def descriptor(self) -> PanelDescriptor:
        return self._descriptor

    def create_view_model(self, services: Mapping[str, Any] | None = None) -> Any:
        if self._vm_factory is None:
            return None
        target = services if services is not None else self._ctx
        return self._vm_factory(target)

    def create_widget(self, parent: Any = None) -> Any:
        if self._widget_factory is None:
            return None
        try:
            return self._widget_factory(self._ctx, parent)
        except TypeError:
            return self._widget_factory(parent)


def register_simple_panel(
    registry: Any,
    descriptor: PanelDescriptor,
    ctx: Any = None,
    *,
    vm_factory: Callable[[Any], Any] | None = None,
    widget_factory: Callable[..., Any] | None = None,
) -> str:
    """Register one panel via `SimplePanelRegistration` and return its `panel_id`."""
    entry = SimplePanelRegistration(
        descriptor,
        ctx,
        vm_factory=vm_factory,
        widget_factory=widget_factory,
    )
    if hasattr(registry, "register_panel"):
        registry.register_panel(entry)
    elif hasattr(registry, "register"):
        registry.register(entry)
    return descriptor.panel_id


class BuiltinPanelDescriptor:
    """Default `IPanelDescriptor` wrapper backed by a `PanelSpec` and optional widget factory."""

    def __init__(
        self,
        spec: PanelSpec,
        *,
        widget_factory: PanelWidgetFactory | None = None,
        view_model_factory: Callable[[Mapping[str, Any]], Any] | None = None,
    ) -> None:
        self._spec = spec
        self._descriptor = spec.to_panel_descriptor()
        self._widget_factory = widget_factory
        self._view_model_factory = view_model_factory

    @property
    def spec(self) -> PanelSpec:
        return self._spec

    @property
    def descriptor(self) -> PanelDescriptor:
        return self._descriptor

    def create_view_model(self, services: Mapping[str, Any]) -> Any:
        if self._view_model_factory is not None:
            return self._view_model_factory(services)
        return None

    def create_widget(self, ctx: Any, parent: Any = None) -> Any:
        if self._widget_factory is not None:
            return self._widget_factory(ctx, parent)
        return build_panel_placeholder_widget(self._spec, parent=parent)


def build_panel_placeholder_widget(spec: PanelSpec, *, parent: Any = None) -> Any:
    """Create a clean themed PySide6 placeholder widget when a panel plugin is not installed yet."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

    from wubaiji.ui.theme.icons import load_tabler_pixmap
    from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

    container = QWidget(parent)
    container.setObjectName(f"placeholder_{spec.panel_id}")
    set_widget_semantic_props(container, role="placeholder", repolish=False)

    root_layout = QVBoxLayout(container)
    root_layout.setContentsMargins(16, 16, 16, 16)
    root_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

    card = QFrame(container)
    set_widget_semantic_props(card, role="card", repolish=False)
    card_layout = QVBoxLayout(card)
    card_layout.setContentsMargins(20, 16, 20, 16)
    card_layout.setSpacing(6)
    card_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

    icon_label = QLabel(card)
    icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    pix = load_tabler_pixmap(spec.icon_name, size=28)
    if not pix.isNull():
        icon_label.setPixmap(pix)
    card_layout.addWidget(icon_label)

    title_label = QLabel(spec.title, card)
    title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    card_layout.addWidget(title_label)

    meta_parts = [spec.catalog_group, f"id={spec.panel_id}"]
    if spec.shortcut:
        meta_parts.append(spec.shortcut)
    meta_label = QLabel(" · ".join(meta_parts), card)
    meta_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    set_widget_semantic_props(meta_label, role="badge", variant="info", repolish=False)
    card_layout.addWidget(meta_label)

    hint_label = QLabel("等待面板插件注册 (WorkspaceRegistry)", card)
    hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    card_layout.addWidget(hint_label)

    root_layout.addWidget(card)
    return container


# =============================================================================
# WorkspaceRegistry (Implements L1 `IWorkspaceRegistry`)
# =============================================================================


class WorkspaceRegistry:
    """Authoritative registry of all 26 panel specs, 6 workspace layouts, and panel plugins.

    Satisfies `wubaiji.ports.registries.IWorkspaceRegistry`.
    """

    def __init__(self, *, preload_specs: bool = True) -> None:
        self._specs: dict[str, PanelSpec] = dict(PANEL_SPECS_BY_ID) if preload_specs else {}
        self._layouts: dict[str, WorkspaceLayoutSpec] = dict(WORKSPACE_LAYOUT_SPECS)
        self._panels: dict[str, IPanelDescriptor] = {}
        self._widget_factories: dict[str, PanelWidgetFactory] = {}
        if preload_specs:
            for spec in PANEL_SPECS:
                self._panels[spec.panel_id] = BuiltinPanelDescriptor(spec)

    # ── IWorkspaceRegistry protocol ───────────────────────────────────────

    def register_panel(
        self,
        panel: IPanelDescriptor,
        *,
        widget_factory: PanelWidgetFactory | None = None,
    ) -> None:
        """Register or override a panel contribution (plugin overrides placeholder cleanly)."""
        desc = panel.descriptor
        panel_id = desc.panel_id
        self._panels[panel_id] = panel
        if panel_id not in self._specs:
            self._specs[panel_id] = _extension_spec(desc)
        if widget_factory is not None:
            self._widget_factories[panel_id] = widget_factory
        else:
            # Support descriptors carrying `create_widget` / `create_view` / `widget_factory`
            factory_attr = getattr(panel, "widget_factory", None)
            if callable(factory_attr):
                self._widget_factories[panel_id] = factory_attr
            else:
                create_widget = getattr(panel, "create_widget", None)
                if callable(create_widget) and not isinstance(panel, BuiltinPanelDescriptor):
                    self._widget_factories[panel_id] = self._wrap_creator(create_widget)
                else:
                    create_view = getattr(panel, "create_view", None)
                    if callable(create_view):
                        self._widget_factories[panel_id] = self._wrap_creator(create_view)

    @staticmethod
    def _wrap_creator(fn: Callable[..., Any]) -> PanelWidgetFactory:
        try:
            sig = inspect.signature(fn)
            params = list(sig.parameters.values())
        except (TypeError, ValueError):
            params = []

        positional = [
            p for p in params if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        param_names = {p.name for p in params}

        def _factory(ctx: Any, parent: Any = None) -> Any:
            if len(positional) >= 2:
                return fn(ctx, parent)
            if len(positional) == 1:
                only = positional[0].name
                if only in ("parent", "owner", "container"):
                    return fn(parent)
                return fn(ctx)
            if "ctx" in param_names and "parent" in param_names:
                return fn(ctx=ctx, parent=parent)
            if "parent" in param_names:
                return fn(parent=parent)
            if "ctx" in param_names:
                return fn(ctx=ctx)
            return fn()

        return _factory

    def register_widget_factory(self, panel_id: str, factory: PanelWidgetFactory) -> None:
        """Attach a concrete widget factory to an existing catalog panel ID."""
        if panel_id not in self._specs:
            raise KeyError(f"Unknown panel_id {panel_id!r}; register PanelDescriptor first")
        self._widget_factories[panel_id] = factory

    def unregister_panel(self, panel_id: str) -> None:
        """Remove a panel plugin (reverting catalog panels to placeholder if still in specs)."""
        self._widget_factories.pop(panel_id, None)
        if panel_id in PANEL_SPECS_BY_ID:
            self._panels[panel_id] = BuiltinPanelDescriptor(PANEL_SPECS_BY_ID[panel_id])
        else:
            self._panels.pop(panel_id, None)
            self._specs.pop(panel_id, None)

    def get_panel(self, panel_id: str) -> IPanelDescriptor | None:
        return self._panels.get(panel_id)

    def list_panels(
        self,
        *,
        ui_mode: UiMode | None = None,
        workspace_preset: str | None = None,
    ) -> tuple[IPanelDescriptor, ...]:
        results: list[IPanelDescriptor] = []
        for panel in self._panels.values():
            desc = panel.descriptor
            if ui_mode is not None and ui_mode not in desc.supported_ui_modes:
                continue
            if workspace_preset is not None and workspace_preset not in desc.workspace_presets:
                continue
            results.append(panel)
        results.sort(key=lambda item: (item.descriptor.order, item.descriptor.panel_id))
        return tuple(results)

    # ── Shell metadata & widget instantiation helpers ─────────────────────

    def get_spec(self, panel_id: str) -> PanelSpec | None:
        return self._specs.get(panel_id)

    def list_specs(self, *, catalog_only: bool = False) -> tuple[PanelSpec, ...]:
        specs = [s for s in self._specs.values() if not catalog_only or s.in_panel_catalog]
        specs.sort(key=lambda s: (s.order, s.panel_id))
        return tuple(specs)

    def catalog_groups(self) -> tuple[tuple[str, tuple[PanelSpec, ...]], ...]:
        """Return the 4 canonical catalog groups with their resolved `PanelSpec` items."""
        out: list[tuple[str, tuple[PanelSpec, ...]]] = []
        for group_name, ids in PANEL_CATALOG_GROUPS:
            items = tuple(self._specs[pid] for pid in ids if pid in self._specs)
            out.append((group_name, items))
        return tuple(out)

    def get_layout(self, layout_id: str) -> WorkspaceLayoutSpec | None:
        return self._layouts.get(layout_id)

    def list_layouts(self, *, ui_mode: UiMode | None = None) -> tuple[WorkspaceLayoutSpec, ...]:
        ordered_ids = [lid for lid in ALL_LAYOUT_IDS if lid in self._layouts]
        extra_ids = [lid for lid in self._layouts if lid not in ordered_ids]
        layouts = [self._layouts[lid] for lid in (*ordered_ids, *extra_ids)]
        if ui_mode is not None:
            layouts = [layout for layout in layouts if layout.ui_mode == ui_mode]
        return tuple(layouts)

    def has_plugin_widget(self, panel_id: str) -> bool:
        """Return True if a concrete plugin widget factory is registered for `panel_id`."""
        return panel_id in self._widget_factories

    def get_widget_factory(self, panel_id: str) -> PanelWidgetFactory | None:
        """Return the registered widget factory for `panel_id`, or None if unbound."""
        return self._widget_factories.get(panel_id)

    def create_panel_widget(self, panel_id: str, ctx: Any, parent: Any = None) -> Any:
        """Instantiate the registered plugin widget or a graceful placeholder fallback."""
        factory = self._widget_factories.get(panel_id)
        if factory is not None:
            return factory(ctx, parent)
        spec = self._specs.get(panel_id)
        if spec is None:
            spec = PanelSpec(
                panel_id=panel_id,
                object_name=f"workspace_{panel_id}",
                title=panel_id,
                icon_name="layout-sidebar",
                catalog_group="扩展面板",
                in_panel_catalog=False,
                default_dock_zone="Right",
            )
        return build_panel_placeholder_widget(spec, parent=parent)


__all__ = [
    "ALL_LAYOUT_IDS",
    "CHANNEL_CONTROLLER_DESCRIPTOR",
    "CLASSIC_LAYOUT_IDS",
    "DEFAULT_CLASSIC_WORKSPACE",
    "MINIMAL_TITLE_OVERRIDES",
    "MINIMAL_WORKSPACE_ID",
    "PANEL_CATALOG_GROUPS",
    "PANEL_SPECS",
    "PANEL_SPECS_BY_ID",
    "STANDALONE_VIEWPORT_GROUP",
    "STUDIO_PANEL_SPECS",
    "WORKSPACE_LAYOUT_SPECS",
    "BuiltinPanelDescriptor",
    "PanelSpec",
    "PanelWidgetFactory",
    "SimplePanelRegistration",
    "WorkspaceLayoutSpec",
    "WorkspaceRegistry",
    "WorkspaceSplitSpec",
    "WorkspaceTabSpec",
    "build_panel_placeholder_widget",
    "register_simple_panel",
]
