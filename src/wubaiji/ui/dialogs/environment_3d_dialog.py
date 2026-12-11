"""Environment3DDialog: Visual Mode 0/1/2, soft_kuwahara, Look v2 sliders, fog, fill lights."""

from __future__ import annotations

from typing import Any

import msgspec
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.enums import Visual3DMode
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import Environment3DDoc


class Environment3DDialog(QDialog):
    """3D Environment, Look v2, fog source, virtual fill lights, and water reflection control."""

    def __init__(
        self,
        ctx: Any = None,
        parent: QWidget | None = None,
        *,
        viewport: Any = None,
    ) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._render = getattr(ctx, "render3d", None) or getattr(ctx, "render_3d", None)
        self._session = getattr(ctx, "session", None)
        self._viewport = viewport if viewport is not None else getattr(parent, "dx12_viewport", None)
        self.setObjectName("environment_3d_dialog")
        self.setWindowTitle("三维环境与画面 Look v2")
        self.setMinimumSize(460, 440)
        self._build_ui()
        self._load_from_document()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        mode_box = QGroupBox("渲染模式与风格化", self)
        mode_form = QFormLayout(mode_box)
        self._mode_combo = QComboBox(mode_box)
        self._mode_combo.addItem("Mode 0 · 写实幻想 AAA (FANTASY_AAA)", Visual3DMode.FANTASY_AAA)
        self._mode_combo.addItem("Mode 1 · 风格化二维插画 (STYLIZED_2D_GRAPHIC)", Visual3DMode.STYLIZED_2D_GRAPHIC)
        self._mode_combo.addItem("Mode 2 · 笔触二次元 (ANIME_GENSHIN)", Visual3DMode.ANIME_GENSHIN)
        mode_form.addRow("视觉模式 (0/1/2):", self._mode_combo)

        self._kuwahara_chk = QCheckBox("启用 Soft Kuwahara 笔触平滑", mode_box)
        mode_form.addRow(self._kuwahara_chk)

        self._water_refl_chk = QCheckBox("启用实时水面反射", mode_box)
        self._water_refl_chk.setChecked(True)
        mode_form.addRow(self._water_refl_chk)
        root.addWidget(mode_box)

        look_box = QGroupBox("Look v2 大气与海面参数", self)
        look_form = QFormLayout(look_box)

        self._cloud_cov = QDoubleSpinBox(look_box)
        self._cloud_cov.setRange(-0.3, 0.3)
        self._cloud_cov.setSingleStep(0.02)
        self._cloud_cov.setDecimals(3)
        look_form.addRow("云量偏移 (cloud_coverage_bias):", self._cloud_cov)

        self._cloud_alt = QDoubleSpinBox(look_box)
        self._cloud_alt.setRange(0.6, 4.0)
        self._cloud_alt.setSingleStep(0.1)
        self._cloud_alt.setValue(1.4)
        look_form.addRow("云层高度 km (cloud_altitude_km):", self._cloud_alt)

        self._wave_scale = QDoubleSpinBox(look_box)
        self._wave_scale.setRange(0.25, 3.0)
        self._wave_scale.setSingleStep(0.05)
        self._wave_scale.setValue(1.0)
        look_form.addRow("波纹幅度 (wave_scale):", self._wave_scale)

        self._aerial_chk = QCheckBox("启用远景空气透视 (aerial)", look_box)
        self._aerial_chk.setChecked(True)
        look_form.addRow(self._aerial_chk)

        self._aerial_dist = QDoubleSpinBox(look_box)
        self._aerial_dist.setRange(300.0, 20000.0)
        self._aerial_dist.setSingleStep(250.0)
        self._aerial_dist.setValue(4200.0)
        look_form.addRow("远景空气透视 m (aerial_distance_m):", self._aerial_dist)

        self._fog_source = QComboBox(look_box)
        self._fog_source.addItems(["atmosphere_auto", "manual_exponential", "stage_haze", "disabled"])
        look_form.addRow("雾效来源 (fog_source):", self._fog_source)

        self._fill_lights_spin = QSpinBox(look_box)
        self._fill_lights_spin.setRange(0, 32)
        self._fill_lights_spin.setValue(0)
        look_form.addRow("虚拟补光点数量 (virtual_fill_lights):", self._fill_lights_spin)
        root.addWidget(look_box)

        btns = QHBoxLayout()
        apply_btn = QPushButton("应用至 3D 引擎", self)
        apply_btn.clicked.connect(self.apply_changes)
        btns.addWidget(apply_btn)
        btns.addStretch(1)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        box.accepted.connect(self._accept_and_apply)
        box.rejected.connect(self.reject)
        btns.addWidget(box)
        root.addLayout(btns)

    def _load_from_document(self) -> None:
        if self._session is None or not hasattr(self._session, "document"):
            return
        env: Environment3DDoc = self._session.document.substores.engine3d_state
        idx = self._mode_combo.findData(env.visual_mode)
        if idx >= 0:
            self._mode_combo.setCurrentIndex(idx)
        self._kuwahara_chk.setChecked(env.soft_kuwahara)
        art = env.environment_art
        self._water_refl_chk.setChecked(bool(art.get("water_reflection", True)))
        self._cloud_cov.setValue(float(art.get("cloud_coverage_bias", 0.0)))
        self._cloud_alt.setValue(float(art.get("cloud_altitude_km", 1.4)))
        self._wave_scale.setValue(float(art.get("wave_scale", 1.0)))
        self._aerial_chk.setChecked(bool(art.get("aerial", True)))
        self._aerial_dist.setValue(float(art.get("aerial_distance_m", 4200.0)))
        self._fog_source.setCurrentText(str(art.get("fog_source", "atmosphere_auto")))
        self._fill_lights_spin.setValue(len(env.virtual_fill_points))

    def build_environment_state(self) -> dict[str, Any]:
        mode = self._mode_combo.currentData()
        if not isinstance(mode, Visual3DMode):
            mode = Visual3DMode.FANTASY_AAA
        return {
            "visual_mode": mode,
            "soft_kuwahara": self._kuwahara_chk.isChecked(),
            "water_reflection": self._water_refl_chk.isChecked(),
            "cloud_coverage_bias": self._cloud_cov.value(),
            "cloud_altitude_km": self._cloud_alt.value(),
            "wave_scale": self._wave_scale.value(),
            "aerial": self._aerial_chk.isChecked(),
            "aerial_distance_m": self._aerial_dist.value(),
            "fog_source": self._fog_source.currentText(),
            "virtual_fill_lights": self._fill_lights_spin.value(),
        }

    def apply_changes(self) -> None:
        state = self.build_environment_state()
        mode: Visual3DMode = state["visual_mode"]
        soft_k = bool(state["soft_kuwahara"])
        art_live = {
            "cloud_coverage_bias": float(state["cloud_coverage_bias"]),
            "cloud_altitude_km": float(state["cloud_altitude_km"]),
            "wave_scale": float(state["wave_scale"]),
            "aerial": bool(state["aerial"]),
            "aerial_distance_m": float(state["aerial_distance_m"]),
        }
        vp = self._viewport
        if vp is not None and hasattr(vp, "apply_environment_state"):
            vp.apply_environment_state(
                visual_mode=mode,
                soft_kuwahara=soft_k,
                reflection_enabled=bool(state["water_reflection"]),
                art=art_live,
                fog_source=str(state["fog_source"]),
                instant=False,
            )
        elif self._render is not None:
            set_env = getattr(self._render, "set_environment_state", None)
            if callable(set_env):
                set_env(
                    visual_mode=mode,
                    soft_kuwahara=soft_k,
                    reflection_enabled=bool(state["water_reflection"]),
                    art=art_live,
                    fog_source=str(state["fog_source"]),
                    instant=False,
                )
            elif hasattr(self._render, "set_visual_mode"):
                self._render.set_visual_mode(mode, soft_kuwahara=soft_k, instant=False)
        if self._session is not None and hasattr(self._session, "document"):
            doc: ProjectDocument = self._session.document
            env = doc.substores.engine3d_state
            art = dict(env.environment_art)
            art.update(
                {
                    "water_reflection": state["water_reflection"],
                    "cloud_coverage_bias": state["cloud_coverage_bias"],
                    "cloud_altitude_km": state["cloud_altitude_km"],
                    "wave_scale": state["wave_scale"],
                    "aerial": state["aerial"],
                    "aerial_distance_m": state["aerial_distance_m"],
                    "fog_source": state["fog_source"],
                }
            )
            target_fills = max(0, int(state["virtual_fill_lights"]))
            existing_fills = [dict(pt) for pt in env.virtual_fill_points]
            if target_fills <= len(existing_fills):
                fills = tuple(existing_fills[:target_fills])
            else:
                extra = [
                    {"id": f"fill_{i}", "index": i, "enabled": True} for i in range(len(existing_fills), target_fills)
                ]
                fills = (*existing_fills, *extra)
            new_env = msgspec.structs.replace(
                env,
                visual_mode=mode,
                soft_kuwahara=soft_k,
                environment_art=art,
                virtual_fill_points=fills,
            )
            new_sub = msgspec.structs.replace(doc.substores, engine3d_state=new_env)
            new_doc = msgspec.structs.replace(doc, substores=new_sub)
            self._session.replace_document(new_doc, label="更新三维环境参数", record_undo=True)

    def _accept_and_apply(self) -> None:
        self.apply_changes()
        self.accept()
