"""Native Win32 HWND 3D viewport container hosting `IRender3DHost` (DX12 ABI v3).

Design invariants:
- ZERO JS-string evaluation (`window.lite.*`), ZERO WebEngine/WebView2, ZERO debug strips
  (`DX12 Offline` / `DX12 Live` removed in favor of exact v2.0.0 commercial viewport chrome).
- Exact v2.0.0 Warm-Ivory viewport chrome matching `v2_construction.png` / `v2_quad.png`:
  - Top bar (`role="viewport_toolbar"`): Active Camera selector, Stage Presets & Bookmarks 1–8,
    `保存机位`, Grid/Angle Snap, Coordinate Space (`世界`/`局部`), Overlay toggles (`网格`/`视锥`/`HUD`),
    Category Visibility menu (`显示 ▾`), responsive `⋯ 更多` overflow at narrow widths, and
    3-pill Render Style segmented bar (`3A 幻想` | `2D 平面` | `原神卡通`) + `绘本笔触`.
  - Left vertical transform gizmo rail (`role="gizmo_rail"`): Select / Move / Rotate / Scale
    + `X`/`Y`/`Z` colored axis lock chips.
- Stable child native HWND (`WA_NativeWindow`) survives ADS dock reparenting and Classic <-> Minimal
  380ms FLIP transitions with 0 DX12 black frames.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QHideEvent, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.enums import RenderBackendKind, Visual3DMode
from wubaiji.ports.services import IRender3DHost
from wubaiji.ui.theme.icons import load_tabler_icon
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import EDITOR_IVORY

from ._dx12_viewport_helpers import (
    _VISUAL_MODE_PILL_SPECS,
    CAMERA_PRESET_WIRE_MAP,
    CAMERA_STAGE_PRESETS,
    CATEGORY_VISIBILITY_SPECS,
    GIZMO_TOOL_SPECS,
    INPUT_DROP,
    INPUT_FOCUS,
    INPUT_KEY,
    INPUT_POINTER_CANCEL,
    INPUT_POINTER_DOWN,
    INPUT_POINTER_MOVE,
    INPUT_POINTER_UP,
    INPUT_WHEEL,
    SNAP_PRESETS,
    VISUAL_MODE_ITEMS,
    ViewportInputPacket,
    _NativeHwndSurface,
    _ResponsiveToolbarBar,
    compute_category_visibility_mask,
    compute_overlays_mask,
    encode_cmd_set_camera_bookmark,
    encode_cmd_set_viewport_tools,
)

_LOG = logging.getLogger(__name__)


class Dx12ViewportWidget(QWidget):
    """Commercial-grade native DX12 viewport container with exact v2.0.0 Warm-Ivory chrome."""

    visual_mode_changed = Signal(int, bool)  # (Visual3DMode int, soft_kuwahara)
    input_forwarded = Signal(object)
    camera_preset_requested = Signal(str)
    camera_bookmark_saved = Signal(int)
    gizmo_mode_changed = Signal(str)
    axis_lock_changed = Signal(str)
    snap_changed = Signal(float, float)  # (grid_m, angle_deg)
    transform_space_changed = Signal(str)  # "world" | "local"
    overlays_changed = Signal(dict)
    category_visibility_changed = Signal(dict)
    native_bridge_activated = Signal()

    _COMPACT_WIDTH_PX = 990
    _ULTRA_COMPACT_WIDTH_PX = 700
    _NARROW_WIDTH_PX = 600
    _MINIMAL_WIDTH_PX = 500

    def __init__(
        self,
        render_host: IRender3DHost | None = None,
        *,
        initial_mode: Visual3DMode = Visual3DMode.FANTASY_AAA,
        soft_kuwahara: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("dx12_viewport_container")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        set_widget_semantic_props(self, role="viewport", repolish=False)

        self._host: IRender3DHost | None = render_host
        self._visual_mode: Visual3DMode = initial_mode
        self._soft_kuwahara: bool = bool(soft_kuwahara)
        self._transition_suspended: bool = False
        self._session_generation: int = 1
        self._viewport_resize_count: int = 0
        self._last_viewport: tuple[int, int, float, bool] | None = None
        self._native_activation_attempted: bool = False
        self._closed: bool = False
        self._gizmo_mode: str = "select"
        self._axis_lock: str = ""
        self._transform_space: str = "world"
        self._snap_grid_m: float = 0.0
        self._snap_angle_deg: float = 0.0
        self._command_seq: int = 0
        self._bookmark_keys: list[str] = []
        self._overlay_state: dict[str, bool] = {"grid": True, "frustums": True, "hud": True}
        self._category_state: dict[str, bool] = {k: True for k, _ in CATEGORY_VISIBILITY_SPECS}
        self._mode_buttons: dict[Visual3DMode, QPushButton] = {}
        self._mode_menu_actions: dict[Visual3DMode, QAction] = {}
        self._kuwahara_menu_action: QAction | None = None
        self._overlay_buttons: dict[str, QToolButton] = {}
        self._gizmo_buttons: dict[str, QToolButton] = {}
        self._axis_buttons: dict[str, QToolButton] = {}
        self._secondary_toolbar_widgets: list[QWidget] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._toolbar = self._build_viewport_toolbar()
        root.addWidget(self._toolbar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        self._gizmo_rail = self._build_gizmo_rail()
        body.addWidget(self._gizmo_rail)

        self._surface = _NativeHwndSurface(self)
        self._surface.viewport_resized.connect(self._on_surface_resized)
        self._surface.input_emitted.connect(self._on_surface_input)
        body.addWidget(self._surface, 1)
        root.addLayout(body, 1)

        self._sync_backend_status()
        self.set_visual_mode(initial_mode, soft_kuwahara=soft_kuwahara, instant=True)
        self._update_responsive_toolbar(self.width())

    # ── Commercial v2 Viewport Toolbar & Left Gizmo Rail ─────────────────────

    def _build_viewport_toolbar(self) -> QWidget:
        ink = EDITOR_IVORY["ink"]
        bar = _ResponsiveToolbarBar(height_px=34, parent=self)
        bar.setObjectName("dx12_viewport_toolbar")
        set_widget_semantic_props(bar, role="viewport_toolbar", density="compact", repolish=False)

        lay = QHBoxLayout(bar)
        lay.setContentsMargins(6, 3, 6, 3)
        lay.setSpacing(4)

        # Overflow button shown automatically at narrow widths (`quad`, `minimal_studio`)
        self._more_btn = QToolButton(bar)
        self._more_btn.setObjectName("Viewport_Toolbar_More")
        self._more_btn.setText("⋯ 更多")
        self._more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._more_btn.setToolTip("展开吸附、坐标系、叠加层与渲染选项")
        self._more_menu = QMenu(self._more_btn)
        self._more_btn.setMenu(self._more_menu)
        self._more_btn.setVisible(False)
        lay.addWidget(self._more_btn)

        # Active camera selector
        self._camera_combo = QComboBox(bar)
        self._camera_combo.setObjectName("Viewport_Active_Camera")
        self._camera_combo.setToolTip("选择当前 3D 视口机位")
        self._camera_combo.addItem(load_tabler_icon("eye", size=14, color=ink), "自由编辑视角", "")
        self._camera_combo.activated.connect(self._on_camera_combo_activated)
        lay.addWidget(self._camera_combo)

        # Stage presets & bookmarks 1-8
        self._preset_combo = QComboBox(bar)
        self._preset_combo.setObjectName("Viewport_Camera_Bookmarks")
        self._preset_combo.setToolTip("舞台视角预设与机位书签 1–8")
        for label, key in CAMERA_STAGE_PRESETS:
            self._preset_combo.addItem(label, key)
        for slot in range(1, 9):
            self._preset_combo.addItem(f"书签 {slot}", f"bookmark:{slot}")
        self._preset_combo.activated.connect(self._on_preset_activated)
        lay.addWidget(self._preset_combo)

        self._save_bm_btn = QToolButton(bar)
        self._save_bm_btn.setObjectName("Viewport_Save_Bookmark")
        self._save_bm_btn.setText("保存机位")
        self._save_bm_btn.setToolTip("保存当前 3D 视角到机位书签")
        self._save_bm_btn.clicked.connect(self._on_save_bookmark)
        lay.addWidget(self._save_bm_btn)
        self._secondary_toolbar_widgets.append(self._save_bm_btn)

        # Grid / Angle Snap selector
        self._snap_combo = QComboBox(bar)
        self._snap_combo.setObjectName("Viewport_Grid_Snap")
        self._snap_combo.setToolTip("网格吸附步长 (米) 与旋转角度吸附")
        for label, grid_m, ang_deg in SNAP_PRESETS:
            self._snap_combo.addItem(label, (grid_m, ang_deg))
        self._snap_combo.currentIndexChanged.connect(self._on_snap_changed)
        lay.addWidget(self._snap_combo)
        self._secondary_toolbar_widgets.append(self._snap_combo)

        # Coordinate space toggle (`世界` / `局部`)
        self._space_btn = QPushButton("世界", bar)
        self._space_btn.setObjectName("Viewport_Space_Toggle")
        self._space_btn.setCheckable(True)
        self._space_btn.setToolTip("切换变换坐标系：世界 (World) / 局部 (Local)")
        self._space_btn.toggled.connect(self._on_space_toggled)
        lay.addWidget(self._space_btn)
        self._secondary_toolbar_widgets.append(self._space_btn)

        # Overlay pills (`网格`, `视锥`, `HUD`)
        for key, label in (("grid", "网格"), ("frustums", "视锥"), ("hud", "HUD")):
            btn = QToolButton(bar)
            btn.setObjectName(f"Viewport_Overlay_{key}")
            btn.setText(label)
            btn.setCheckable(True)
            btn.setChecked(True)
            set_widget_semantic_props(btn, role="viewport_overlay_btn", repolish=False)
            btn.toggled.connect(lambda chk, k=key: self._on_overlay_toggled(k, chk))
            lay.addWidget(btn)
            self._overlay_buttons[key] = btn
            self._secondary_toolbar_widgets.append(btn)

        # Category visibility dropdown (`显示 ▾`)
        self._visibility_btn = QToolButton(bar)
        self._visibility_btn.setObjectName("Viewport_Category_Visibility")
        self._visibility_btn.setText("显示")
        self._visibility_btn.setIcon(load_tabler_icon("eye", size=14, color=ink))
        self._visibility_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._visibility_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._visibility_btn.setToolTip("按对象类型显隐：灯光 / 激光 / 无人机 / 烟火 / 投影 / 模型")
        vis_menu = QMenu(self._visibility_btn)
        vis_menu.setObjectName("Viewport_Category_Visibility_Menu")
        for key, label in CATEGORY_VISIBILITY_SPECS:
            act = vis_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(True)
            act.toggled.connect(lambda chk, k=key: self._on_category_toggled(k, chk))
        self._visibility_btn.setMenu(vis_menu)
        lay.addWidget(self._visibility_btn)

        lay.addStretch(1)

        # 3-Pill Visual Mode switcher (`3A 幻想` | `2D 平面` | `原神卡通`) + `绘本笔触`
        mode_wrap = QWidget(bar)
        mode_wrap.setObjectName("Viewport_Render_Mode_Pills")
        self._mode_wrap = mode_wrap
        mode_lay = QHBoxLayout(mode_wrap)
        mode_lay.setContentsMargins(0, 0, 0, 0)
        mode_lay.setSpacing(3)
        self._mode_group = QButtonGroup(mode_wrap)
        self._mode_group.setExclusive(True)
        for mode_enum, slug, label, icon_name, tip in _VISUAL_MODE_PILL_SPECS:
            btn = QPushButton(label, mode_wrap)
            btn.setObjectName(f"Viewport_RenderMode_{slug}")
            btn.setIcon(load_tabler_icon(icon_name, size=13, color=ink))
            btn.setIconSize(QSize(13, 13))
            btn.setToolTip(tip)
            btn.setCheckable(True)
            btn.setChecked(mode_enum == self._visual_mode)
            set_widget_semantic_props(
                btn,
                role="render_mode_pill",
                active=(mode_enum == self._visual_mode),
                repolish=False,
            )
            btn.clicked.connect(lambda _c=False, m=mode_enum: self.set_visual_mode(m))
            self._mode_group.addButton(btn)
            mode_lay.addWidget(btn)
            self._mode_buttons[mode_enum] = btn
        lay.addWidget(mode_wrap)

        self._kuwahara_btn = QToolButton(bar)
        self._kuwahara_btn.setObjectName("Viewport_Soft_Kuwahara")
        self._kuwahara_btn.setText("绘本笔触")
        self._kuwahara_btn.setIcon(load_tabler_icon("brush", size=13, color=ink))
        self._kuwahara_btn.setIconSize(QSize(13, 13))
        self._kuwahara_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._kuwahara_btn.setToolTip("原神卡通模式的绘本油画笔触 (Soft Kuwahara)")
        self._kuwahara_btn.setCheckable(True)
        self._kuwahara_btn.setChecked(self._soft_kuwahara)
        self._kuwahara_btn.setEnabled(self._visual_mode == Visual3DMode.ANIME_GENSHIN)
        set_widget_semantic_props(
            self._kuwahara_btn,
            role="render_mode_pill",
            active=self._soft_kuwahara,
            repolish=False,
        )
        self._kuwahara_btn.toggled.connect(self._on_kuwahara_toggled)
        lay.addWidget(self._kuwahara_btn)

        self._populate_more_menu()
        return bar

    def _populate_more_menu(self) -> None:
        menu = self._more_menu
        menu.clear()

        save_act = menu.addAction("保存当前机位")
        save_act.triggered.connect(self._on_save_bookmark)

        preset_sub = menu.addMenu("视角预设")
        for label, key in CAMERA_STAGE_PRESETS:
            act = preset_sub.addAction(label)
            act.triggered.connect(lambda _c=False, k=key: self._activate_camera_preset(k))

        snap_sub = menu.addMenu("网格吸附")
        snap_grp = QActionGroup(snap_sub)
        for idx, (label, _g, _a) in enumerate(SNAP_PRESETS):
            act = snap_sub.addAction(label)
            act.setCheckable(True)
            act.setChecked(idx == 0)
            act.triggered.connect(lambda _c=False, i=idx: self._snap_combo.setCurrentIndex(i))
            snap_grp.addAction(act)

        space_act = menu.addAction("局部坐标系 (Local)")
        space_act.setCheckable(True)
        space_act.toggled.connect(self._space_btn.setChecked)
        self._space_btn.toggled.connect(space_act.setChecked)

        menu.addSeparator()
        for key, label in (("grid", "显示网格"), ("frustums", "显示视锥"), ("hud", "显示 HUD")):
            act = menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(True)
            btn = self._overlay_buttons[key]
            act.toggled.connect(btn.setChecked)
            btn.toggled.connect(act.setChecked)

        menu.addSeparator()
        mode_grp = QActionGroup(menu)
        mode_grp.setExclusive(True)
        for mode_enum, _slug, label, _icon_name, _tip in _VISUAL_MODE_PILL_SPECS:
            act = menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(mode_enum == self._visual_mode)
            act.triggered.connect(lambda _c=False, m=mode_enum: self.set_visual_mode(m))
            mode_grp.addAction(act)
            self._mode_menu_actions[mode_enum] = act

        kuwahara_act = menu.addAction("绘本笔触 (Soft Kuwahara)")
        kuwahara_act.setCheckable(True)
        kuwahara_act.setChecked(self._soft_kuwahara)
        kuwahara_act.setEnabled(self._visual_mode == Visual3DMode.ANIME_GENSHIN)
        kuwahara_act.toggled.connect(self._on_kuwahara_toggled)
        self._kuwahara_menu_action = kuwahara_act

    def _build_gizmo_rail(self) -> QWidget:
        ink = EDITOR_IVORY["ink"]
        rail = QWidget(self)
        rail.setObjectName("dx12_gizmo_rail")
        rail.setFixedWidth(36)
        set_widget_semantic_props(rail, role="gizmo_rail", repolish=False)

        lay = QVBoxLayout(rail)
        lay.setContentsMargins(4, 6, 4, 6)
        lay.setSpacing(5)

        self._gizmo_group = QButtonGroup(rail)
        self._gizmo_group.setExclusive(True)
        for key, icon_name, tip in GIZMO_TOOL_SPECS:
            btn = QToolButton(rail)
            btn.setObjectName(f"Viewport_Gizmo_{key}")
            btn.setCheckable(True)
            btn.setChecked(key == self._gizmo_mode)
            btn.setIcon(load_tabler_icon(icon_name, size=15, color=ink))
            btn.setIconSize(QSize(15, 15))
            btn.setToolTip(tip)
            set_widget_semantic_props(btn, role="gizmo_tool", active=(key == self._gizmo_mode), repolish=False)
            btn.clicked.connect(lambda _c=False, g=key: self._set_gizmo_mode(g))
            self._gizmo_group.addButton(btn)
            lay.addWidget(btn)
            self._gizmo_buttons[key] = btn

        lay.addSpacing(6)

        for axis in ("x", "y", "z"):
            chip = QToolButton(rail)
            chip.setObjectName(f"Viewport_Axis_{axis.upper()}")
            chip.setText(axis.upper())
            chip.setCheckable(True)
            chip.setToolTip(f"锁定 {axis.upper()} 轴变换")
            chip.setProperty("axis", axis)
            set_widget_semantic_props(chip, role="axis_chip", repolish=False)
            chip.toggled.connect(lambda chk, ax=axis: self._on_axis_chip_toggled(ax, chk))
            lay.addWidget(chip)
            self._axis_buttons[axis] = chip

        lay.addStretch(1)
        return rail

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(220, 160)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(640, 420)

    def _update_responsive_toolbar(self, width_px: int) -> None:
        if width_px <= 0:
            return
        compact = width_px < self._COMPACT_WIDTH_PX
        ultra_compact = width_px < self._ULTRA_COMPACT_WIDTH_PX
        narrow = width_px < self._NARROW_WIDTH_PX
        minimal = width_px < self._MINIMAL_WIDTH_PX
        self._more_btn.setVisible(compact)
        for widget in self._secondary_toolbar_widgets:
            widget.setVisible(not compact)
        self._kuwahara_btn.setVisible(not ultra_compact)
        self._preset_combo.setVisible(not narrow)
        self._mode_wrap.setVisible(not minimal)

    # ── Public Properties & Control API ──────────────────────────────────────

    @property
    def render_host(self) -> IRender3DHost | None:
        return self._host

    @property
    def surface(self) -> _NativeHwndSurface:
        return self._surface

    @property
    def visual_mode(self) -> Visual3DMode:
        return self._visual_mode

    @property
    def soft_kuwahara(self) -> bool:
        return self._soft_kuwahara

    @property
    def gizmo_mode(self) -> str:
        return self._gizmo_mode

    @property
    def axis_lock(self) -> str:
        return self._axis_lock

    @property
    def transform_space(self) -> str:
        return self._transform_space

    @property
    def snap_settings(self) -> tuple[float, float]:
        return (self._snap_grid_m, self._snap_angle_deg)

    @property
    def overlay_state(self) -> dict[str, bool]:
        return dict(self._overlay_state)

    @property
    def category_visibility_state(self) -> dict[str, bool]:
        return dict(self._category_state)

    def set_camera_bookmarks(self, bookmarks: Mapping[str, Any] | None) -> None:
        """Populate `Viewport_Active_Camera` from persisted `camera_rig.bookmarks` without emitting."""
        cur_data = str(self._camera_combo.currentData() or "")
        self._camera_combo.blockSignals(True)
        try:
            while self._camera_combo.count() > 1:
                self._camera_combo.removeItem(1)
            self._bookmark_keys.clear()
            if bookmarks:
                ink = EDITOR_IVORY["ink"]
                for raw_key in sorted(bookmarks.keys(), key=lambda x: (len(str(x)), str(x))):
                    key = str(raw_key).strip()
                    if not key:
                        continue
                    entry = bookmarks.get(raw_key)
                    label = (
                        str(entry.get("name") or entry.get("label") or "").strip() if isinstance(entry, Mapping) else ""
                    )
                    if not label:
                        label = f"书签 {key}"
                    item_data = f"bookmark:{key}"
                    self._camera_combo.addItem(load_tabler_icon("camera", size=14, color=ink), label, item_data)
                    self._bookmark_keys.append(key)
            restored = self._camera_combo.findData(cur_data)
            self._camera_combo.setCurrentIndex(restored if restored >= 0 else 0)
        finally:
            self._camera_combo.blockSignals(False)

    @property
    def session_generation(self) -> int:
        return self._session_generation

    @property
    def viewport_resize_count(self) -> int:
        return self._viewport_resize_count

    @property
    def is_live_dx12(self) -> bool:
        return (
            self._host is not None
            and self._host.is_ready
            and self._host.backend_kind in (RenderBackendKind.DX12_HARDWARE, RenderBackendKind.DX12_WARP)
        )

    def hwnd(self) -> int:
        """Return the stable Win32 HWND backing this viewport."""
        return self._surface.native_hwnd()

    def attach_render_host(self, host: IRender3DHost | None) -> None:
        """Bind or replace `IRender3DHost` cleanly and push current viewport + visual mode."""
        self._host = host
        self._session_generation += 1
        self._sync_backend_status()
        self._push_viewport_config()
        self.set_visual_mode(self._visual_mode, soft_kuwahara=self._soft_kuwahara, instant=True)
        if host is not None and host.is_ready:
            self.native_bridge_activated.emit()

    def set_visual_mode(
        self,
        mode: Visual3DMode | int,
        *,
        soft_kuwahara: bool | None = None,
        instant: bool = False,
    ) -> None:
        """Switch Visual Mode 0/1/2 and optional `soft_kuwahara` (Mode 2) cleanly."""
        coerced = Visual3DMode(int(mode))
        kuwahara = self._soft_kuwahara if soft_kuwahara is None else bool(soft_kuwahara)
        self._visual_mode = coerced
        self._soft_kuwahara = kuwahara

        for m_enum, btn in self._mode_buttons.items():
            is_sel = m_enum == coerced
            btn.blockSignals(True)
            btn.setChecked(is_sel)
            btn.blockSignals(False)
            set_widget_semantic_props(btn, active=is_sel)
        for m_enum, act in self._mode_menu_actions.items():
            act.blockSignals(True)
            act.setChecked(m_enum == coerced)
            act.blockSignals(False)

        self._kuwahara_btn.blockSignals(True)
        self._kuwahara_btn.setChecked(kuwahara)
        self._kuwahara_btn.setEnabled(coerced == Visual3DMode.ANIME_GENSHIN)
        self._kuwahara_btn.blockSignals(False)
        if self._kuwahara_menu_action is not None:
            self._kuwahara_menu_action.blockSignals(True)
            self._kuwahara_menu_action.setChecked(kuwahara)
            self._kuwahara_menu_action.setEnabled(coerced == Visual3DMode.ANIME_GENSHIN)
            self._kuwahara_menu_action.blockSignals(False)
        set_widget_semantic_props(
            self._kuwahara_btn,
            active=(kuwahara and coerced == Visual3DMode.ANIME_GENSHIN),
        )

        if self._host is not None and self._host.is_ready:
            try:
                self._host.set_visual_mode(coerced, soft_kuwahara=kuwahara, instant=instant)
            except (RuntimeError, ValueError, OSError):
                _LOG.warning("Failed to apply Visual3DMode=%s on render host", coerced, exc_info=True)
        self._sync_backend_status()
        self.visual_mode_changed.emit(int(coerced), kuwahara)

    def apply_environment_state(self, *, instant: bool = False, **kwargs: Any) -> None:
        """Push 3D environment/Look v2/lighting updates to the host while preserving toolbar state."""
        if "visual_mode" in kwargs or "soft_kuwahara" in kwargs:
            mode = Visual3DMode(int(kwargs.get("visual_mode", self._visual_mode)))
            kuw = bool(kwargs.get("soft_kuwahara", self._soft_kuwahara))
            self._visual_mode = mode
            self._soft_kuwahara = kuw
            for m_enum, btn in self._mode_buttons.items():
                is_sel = m_enum == mode
                btn.blockSignals(True)
                btn.setChecked(is_sel)
                btn.blockSignals(False)
                set_widget_semantic_props(btn, active=is_sel)
            self._kuwahara_btn.blockSignals(True)
            self._kuwahara_btn.setChecked(kuw)
            self._kuwahara_btn.setEnabled(mode == Visual3DMode.ANIME_GENSHIN)
            self._kuwahara_btn.blockSignals(False)
        if self._host is not None and self._host.is_ready:
            try:
                self._host.set_environment_state(instant=instant, **kwargs)
            except (RuntimeError, ValueError, OSError):
                _LOG.warning("Failed to apply 3D environment state on render host", exc_info=True)

    def set_transition_suspended(self, suspended: bool) -> None:
        """Pause viewport resize churn during 380ms FLIP morph without destroying DX12 swapchain."""
        flag = bool(suspended)
        if self._transition_suspended == flag:
            return
        self._transition_suspended = flag
        if not flag:
            self._push_viewport_config()

    def surface_global_origin(self) -> QPoint:
        return self._surface.mapToGlobal(QPoint(0, 0))

    # ── Internal Slots ───────────────────────────────────────────────────────

    def _submit_wire(self, payload: bytes) -> None:
        if self._host is None or not self._host.is_ready:
            return
        submit_fn = getattr(self._host, "submit_command_fb", None)
        if callable(submit_fn):
            try:
                submit_fn(payload)
            except (RuntimeError, ValueError, OSError):
                _LOG.warning("Failed to submit 3D viewport wire command", exc_info=True)

    def _next_command_id(self) -> int:
        self._command_seq += 1
        return self._command_seq

    def _set_gizmo_mode(self, mode: str) -> None:
        self._gizmo_mode = mode
        for key, btn in self._gizmo_buttons.items():
            set_widget_semantic_props(btn, active=(key == mode))
        self._submit_wire(
            encode_cmd_set_viewport_tools(
                tool=mode,
                transform_space=self._transform_space,
                command_id=self._next_command_id(),
            )
        )
        self.gizmo_mode_changed.emit(mode)

    def _on_axis_chip_toggled(self, axis: str, checked: bool) -> None:
        if checked:
            for other, btn in self._axis_buttons.items():
                if other != axis and btn.isChecked():
                    btn.blockSignals(True)
                    btn.setChecked(False)
                    btn.blockSignals(False)
            self._axis_lock = axis
        elif self._axis_lock == axis:
            self._axis_lock = ""
        self._submit_wire(
            encode_cmd_set_viewport_tools(
                tool=self._gizmo_mode,
                transform_space=self._transform_space,
                command_id=self._next_command_id(),
            )
        )
        self.axis_lock_changed.emit(self._axis_lock)

    def show_edit_tools(self, visible: bool) -> None:
        self._toolbar.setVisible(visible)
        self._gizmo_rail.setVisible(visible)

    def camera_preset(self, key: str) -> None:
        self._activate_camera_preset(key)

    def _activate_camera_preset(self, key: str) -> None:
        if key.startswith("bookmark:"):
            slot = key.split(":", 1)[1].strip()
            self._submit_wire(
                encode_cmd_set_camera_bookmark(
                    recall_key=slot,
                    command_id=self._next_command_id(),
                )
            )
            idx = self._camera_combo.findData(key)
            if idx >= 0:
                self._camera_combo.blockSignals(True)
                self._camera_combo.setCurrentIndex(idx)
                self._camera_combo.blockSignals(False)
        else:
            preset, frame_all, frame_sel = CAMERA_PRESET_WIRE_MAP.get(key, (0, False, False))
            self._submit_wire(
                encode_cmd_set_camera_bookmark(
                    preset=preset,
                    frame_all=frame_all,
                    frame_selection=frame_sel,
                    command_id=self._next_command_id(),
                )
            )
            self._camera_combo.blockSignals(True)
            self._camera_combo.setCurrentIndex(0)
            self._camera_combo.blockSignals(False)
        self.camera_preset_requested.emit(key)

    def _on_camera_combo_activated(self, index: int) -> None:
        data = str(self._camera_combo.itemData(index) or "").strip()
        self._activate_camera_preset(data or "perspective")

    def _on_preset_activated(self, index: int) -> None:
        key = self._preset_combo.itemData(index)
        if isinstance(key, str) and key:
            self._activate_camera_preset(key)

    def _on_save_bookmark(self) -> None:
        idx = self._preset_combo.currentIndex()
        data = str(self._preset_combo.itemData(idx) or "")
        slot = int(data.split(":", 1)[1]) if data.startswith("bookmark:") else 1
        key_str = str(slot)
        self._submit_wire(
            encode_cmd_set_camera_bookmark(
                store_key=key_str,
                command_id=self._next_command_id(),
            )
        )
        if key_str not in self._bookmark_keys:
            existing = {k: {"label": f"书签 {k}"} for k in self._bookmark_keys}
            existing[key_str] = {"label": f"书签 {key_str}"}
            self.set_camera_bookmarks(existing)
        self.camera_bookmark_saved.emit(slot)

    def _on_snap_changed(self, index: int) -> None:
        pair = self._snap_combo.itemData(index)
        if isinstance(pair, tuple) and len(pair) == 2:
            grid_m = float(pair[0])
            ang_deg = float(pair[1])
            self._snap_grid_m = grid_m
            self._snap_angle_deg = ang_deg
            self._submit_wire(
                encode_cmd_set_viewport_tools(
                    cad_precision_m=grid_m,
                    command_id=self._next_command_id(),
                )
            )
            self.snap_changed.emit(grid_m, ang_deg)

    def _on_space_toggled(self, is_local: bool) -> None:
        self._transform_space = "local" if is_local else "world"
        self._space_btn.setText("局部" if is_local else "世界")
        self._submit_wire(
            encode_cmd_set_viewport_tools(
                transform_space=self._transform_space,
                command_id=self._next_command_id(),
            )
        )
        self.transform_space_changed.emit(self._transform_space)

    def _on_overlay_toggled(self, key: str, checked: bool) -> None:
        self._overlay_state[key] = bool(checked)
        self._submit_wire(
            encode_cmd_set_viewport_tools(
                overlays_mask=compute_overlays_mask(self._overlay_state),
                command_id=self._next_command_id(),
            )
        )
        self.overlays_changed.emit(dict(self._overlay_state))

    def _on_category_toggled(self, key: str, checked: bool) -> None:
        self._category_state[key] = bool(checked)
        self._submit_wire(
            encode_cmd_set_viewport_tools(
                category_visibility_mask=compute_category_visibility_mask(self._category_state),
                command_id=self._next_command_id(),
            )
        )
        self.category_visibility_changed.emit(dict(self._category_state))

    def _on_kuwahara_toggled(self, checked: bool) -> None:
        self.set_visual_mode(self._visual_mode, soft_kuwahara=checked)

    def _sync_backend_status(self) -> None:
        mode_label = VISUAL_MODE_ITEMS[int(self._visual_mode)][1]
        if self._host is None or not self._host.is_ready:
            headline = "三维视口 · 待命"
            detail = f"{mode_label} · 等待原生三维渲染引擎就绪"
            live = False
        elif self._host.backend_kind == RenderBackendKind.HEADLESS_NULL:
            headline = "三维视口 · 离屏模式"
            detail = f"{mode_label}{' · 绘本笔触' if self._soft_kuwahara else ''}"
            live = False
        else:
            headline = "三维视口"
            detail = mode_label
            live = True
        self._surface.set_live_dx12(live, headline=headline, detail=detail)

    def _push_viewport_config(self) -> None:
        if self._closed or self._transition_suspended:
            return
        phys_w, phys_h, dpr = self._surface.physical_metrics()
        visible = self.isVisible() and self._surface.isVisible()
        if self._host is None or not self._host.is_ready:
            return
        cfg = (phys_w, phys_h, round(dpr, 3), visible)
        if cfg == self._last_viewport:
            return
        self._last_viewport = cfg
        self._viewport_resize_count += 1
        try:
            self._host.configure_viewport(phys_w, phys_h, dpr, visible=visible)
        except (RuntimeError, ValueError, OSError):
            _LOG.warning("configure_viewport failed", exc_info=True)

    def _on_surface_resized(self, _phys_w: int, _phys_h: int, _dpr: float) -> None:
        self._push_viewport_config()

    def _on_surface_input(self, packet: ViewportInputPacket) -> None:
        self.input_forwarded.emit(packet)
        if self._host is None or not self._host.is_ready:
            return
        push_input = getattr(self._host, "push_input", None)
        if callable(push_input):
            try:
                push_input(
                    kind=packet.kind,
                    modifiers=packet.modifiers,
                    button_or_pressed=packet.button_or_pressed,
                    buttons_or_repeat=packet.buttons_or_repeat,
                    x=packet.x,
                    y=packet.y,
                    delta_x=packet.delta_x,
                    delta_y=packet.delta_y,
                    text_or_key=packet.text_or_key,
                )
            except (TypeError, RuntimeError, ValueError, OSError):
                _LOG.debug("push_input dispatch skipped", exc_info=True)

    def _try_activate_native_bridge(self) -> None:
        """Lazily attach `wubaiji_engine3d.dll` onto the Win32 HWND when shown on Windows desktop."""
        if self._closed or self._native_activation_attempted or self.is_live_dx12:
            return
        if self._host is None or not getattr(self._host, "has_native_dll", False):
            return
        activate_fn = getattr(self._host, "activate_native_bridge", None)
        if not callable(activate_fn):
            return
        from PySide6.QtGui import QGuiApplication

        if QGuiApplication.platformName().lower() != "windows":
            return
        self._native_activation_attempted = True
        phys_w, phys_h, dpr = self._surface.physical_metrics()
        try:
            activated = bool(
                activate_fn(
                    hwnd=self.hwnd(),
                    width=phys_w,
                    height=phys_h,
                    dpi_scale=dpr,
                    headless=False,
                )
            )
        except (RuntimeError, OSError, ValueError):
            _LOG.warning("Lazy DX12 native bridge activation failed; staying on standby", exc_info=True)
            return
        if activated:
            self._session_generation += 1
            self._sync_backend_status()
            self._push_viewport_config()
            self.set_visual_mode(self._visual_mode, soft_kuwahara=self._soft_kuwahara, instant=True)
            self.native_bridge_activated.emit()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_responsive_toolbar(event.size().width())

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        self._update_responsive_toolbar(self.width())
        self._try_activate_native_bridge()
        self._push_viewport_config()

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        super().hideEvent(event)
        self._push_viewport_config()

    def close_viewport(self) -> None:
        """Mark viewport closed and inform render host it is no longer visible."""
        if self._closed:
            return
        self._closed = True
        if self._host is not None and self._host.is_ready:
            # WB3D accepts 0x0 as visibility-only. Don't queue ResizeBuffers on a retiring HWND.
            dpr = self._last_viewport[2] if self._last_viewport else 1.0
            try:
                self._host.configure_viewport(0, 0, dpr, visible=False)
            except (RuntimeError, ValueError, OSError):
                _LOG.debug("Ignoring configure_viewport(visible=False) during teardown", exc_info=True)


__all__ = [
    "CAMERA_STAGE_PRESETS",
    "CATEGORY_VISIBILITY_SPECS",
    "GIZMO_TOOL_SPECS",
    "INPUT_DROP",
    "INPUT_FOCUS",
    "INPUT_KEY",
    "INPUT_POINTER_CANCEL",
    "INPUT_POINTER_DOWN",
    "INPUT_POINTER_MOVE",
    "INPUT_POINTER_UP",
    "INPUT_WHEEL",
    "SNAP_PRESETS",
    "VISUAL_MODE_ITEMS",
    "Dx12ViewportWidget",
    "ViewportInputPacket",
]
