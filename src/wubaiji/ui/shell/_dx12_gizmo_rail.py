"""Transform and axis controls shared by the dock and the stage viewport."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, QSize, Signal
from PySide6.QtWidgets import QButtonGroup, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from wubaiji.ui.theme.icons import load_tabler_icon
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import EDITOR_IVORY

from ._dx12_viewport_helpers import GIZMO_TOOL_SPECS


class GizmoRail(QWidget):
    """Style-sized transform rail with exclusive tools and an optional axis lock."""

    tool_selected = Signal(str)
    axis_changed = Signal(str)

    def __init__(self, mode: str, parent: QWidget) -> None:
        super().__init__(parent)
        self._tools: dict[str, QToolButton] = {}
        self._axes: dict[str, QToolButton] = {}
        ink = EDITOR_IVORY["ink"]
        self.setObjectName("dx12_gizmo_rail")
        # Include the theme's button padding and the layout's side gutters.
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        set_widget_semantic_props(self, role="gizmo_rail", repolish=False)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 6, 4, 6)
        lay.setSpacing(5)

        self._gizmo_group = QButtonGroup(self)
        self._gizmo_group.setExclusive(True)
        for key, icon_name, tip in GIZMO_TOOL_SPECS:
            btn = QToolButton(self)
            btn.setObjectName(f"Viewport_Gizmo_{key}")
            btn.setCheckable(True)
            btn.setChecked(key == mode)
            btn.setIcon(load_tabler_icon(icon_name, size=15, color=ink))
            btn.setIconSize(QSize(15, 15))
            btn.setToolTip(tip)
            btn.setAccessibleName(tip)
            set_widget_semantic_props(btn, role="gizmo_tool", active=(key == mode), repolish=False)
            btn.clicked.connect(lambda _c=False, g=key: self._select_tool(g))
            self._gizmo_group.addButton(btn)
            lay.addWidget(btn)
            self._tools[key] = btn

        lay.addSpacing(6)

        for axis in ("x", "y", "z"):
            chip = QToolButton(self)
            chip.setObjectName(f"Viewport_Axis_{axis.upper()}")
            chip.setText(axis.upper())
            chip.setCheckable(True)
            chip.setToolTip(f"锁定 {axis.upper()} 轴变换")
            chip.setAccessibleName(chip.toolTip())
            chip.setProperty("axis", axis)
            set_widget_semantic_props(chip, role="axis_chip", repolish=False)
            chip.toggled.connect(lambda chk, ax=axis: self._toggle_axis(ax, chk))
            lay.addWidget(chip)
            self._axes[axis] = chip

        lay.addStretch(1)

    def _select_tool(self, mode: str) -> None:
        for key, button in self._tools.items():
            set_widget_semantic_props(button, active=(key == mode))
        self.tool_selected.emit(mode)

    def _toggle_axis(self, axis: str, checked: bool) -> None:
        if checked:
            for other, button in self._axes.items():
                if other != axis and button.isChecked():
                    with QSignalBlocker(button):
                        button.setChecked(False)
        self.axis_changed.emit(axis if checked else "")
