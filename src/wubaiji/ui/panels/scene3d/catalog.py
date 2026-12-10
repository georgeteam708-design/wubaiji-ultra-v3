"""Pure-Python 3D device library & stage auxiliary component catalog (ZERO Qt).

Loads real device bindings, whole-rig defaults, verified visual registry, and SHA-256
verified PNG thumbnails from `resources/engine3d/` (all project-authored reference assets).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from wubaiji.ui.theme.icons import resolve_repo_root

SHELF_CATEGORIES: Final[tuple[tuple[str, str], ...]] = (
    ("all", "全部"),
    ("nozzle", "喷嘴"),
    ("light", "灯具"),
    ("camera", "机位"),
    ("projection", "投影"),
    ("waterscreen", "水幕"),
)

AUX_CATEGORIES: Final[tuple[tuple[str, str], ...]] = (
    ("all", "全部组件"),
    ("camera", "机位与运镜"),
    ("projection", "投影与屏幕"),
    ("laser_pyro", "激光与特效"),
    ("drone_light", "无人机与灯光"),
)

FAMILY_LABELS: Final[dict[str, str]] = {
    "two_axis_jet": "二维喷头",
    "fan_jet": "三维扇形喷头",
    "three_axis_fan": "三维扇形喷头",
    "axial_vario": "顶部压制百变",
    "airburst": "气爆",
    "hollow_jet": "中空射流",
    "luminaire": "水下灯具",
    "lift_luminaire": "升降灯具",
    "water_film": "水膜喷头",
    "water_curtain": "水帘",
    "water_flame": "水火交融",
    "valve_jet": "电磁阀直喷",
    "pump": "独立水泵",
    "mist": "冷雾雾森",
    "mdd_three_axis": "三轴数控",
    "axis_controller": "一维数控",
    "reversible_vario": "百变喷头",
}

FAMILY_DEFAULT_MODEL: Final[dict[str, str]] = {
    "two_axis_jet": "numeric2d_short_neck_upright_lamps_v9c_rigid_display_no_hose_candidate",
    "fan_jet": "duckbill3d_direct_mount_upright_lamps_v9c_fullrange_follow_candidate",
    "three_axis_fan": "phoenix3d_direct_mount_upright_lamps_v9c_fullrange_follow_candidate",
    "axial_vario": "vario_six_fixed_lamps_visual_freeze_v3_candidate",
    "airburst": "airburst_four_fixed_lamps_visual_freeze_v3_candidate",
}

FAMILY_SHELF_MAP: Final[dict[str, str]] = {
    "luminaire": "light",
    "lift_luminaire": "light",
    "water_curtain": "waterscreen",
    "water_film": "waterscreen",
    "mist": "waterscreen",
}

FAMILY_ICON_MAP: Final[dict[str, str]] = {
    "two_axis_jet": "droplet",
    "fan_jet": "wave-sine",
    "three_axis_fan": "wave-sine",
    "axial_vario": "sparkles",
    "airburst": "bolt",
    "hollow_jet": "droplet",
    "luminaire": "bulb",
    "lift_luminaire": "bulb",
    "water_film": "wave-sine",
    "water_curtain": "wave-sine",
    "water_flame": "flame",
    "valve_jet": "droplet",
    "pump": "gauge",
    "mist": "cloud",
}

DEMO_MODEL_IDS: Final[frozenset[str]] = frozenset({"original-film-two-axis-demo-v1"})


@dataclass(frozen=True, slots=True)
class Scene3DDeviceCard:
    """Single physical fountain or lighting device entry in `三维组件库`."""

    card_id: str
    name: str
    family_id: str
    family_label: str
    shelf_category: str
    channel_count: int
    channels: tuple[str, ...]
    model_id: str
    thumbnail_path: str
    status_badge: str  # 实景 | 演示 | 待建模
    icon_name: str
    description: str


@dataclass(frozen=True, slots=True)
class AuxiliaryComponentCard:
    """Single draggable 3D stage auxiliary component entry in 「配套组件」."""

    key: str
    label: str
    category_id: str
    category_label: str
    shelf_category: str
    op: str
    icon_name: str
    badge: str
    accent_token: str
    tooltip: str


AUXILIARY_COMPONENTS: Final[tuple[AuxiliaryComponentCard, ...]] = (
    AuxiliaryComponentCard(
        "projector",
        "视频投影机",
        "projection",
        "投影与屏幕",
        "projection",
        "projector_add",
        "video",
        "投影",
        "status_info",
        "舞台视频投影机：支持投射比、流明、软边融合与四角校正",
    ),
    AuxiliaryComponentCard(
        "waterscreen_arc",
        "弧形雾化水幕",
        "projection",
        "投影与屏幕",
        "waterscreen",
        "projector_add",
        "droplet",
        "水幕",
        "rhine_code",
        "弧形水幕半圆掩膜投影配置：自动匹配水幕接收面与边缘羽化",
    ),
    AuxiliaryComponentCard(
        "wall",
        "透明 LED 冰屏",
        "projection",
        "投影与屏幕",
        "projection",
        "wall_add",
        "layout-grid",
        "冰屏",
        "camera_accent",
        "透明网架视频墙：支持像素间距、通透镂空率与 Alpha 遮罩",
    ),
    AuxiliaryComponentCard(
        "laser",
        "BEYOND 激光仪",
        "laser_pyro",
        "激光与特效",
        "projection",
        "laser_add",
        "bolt",
        "激光",
        "status_ok",
        "Pangolin BEYOND / IDN / ILDA 虚拟激光投影仪位置",
    ),
    AuxiliaryComponentCard(
        "firework",
        "烟火发射阵位",
        "laser_pyro",
        "激光与特效",
        "nozzle",
        "firework_add",
        "sparkles",
        "烟火",
        "rhine_amber",
        "QFPYRO / Finale 烟火发射阵位：39 类礼花弹型与物理参数",
    ),
    AuxiliaryComponentCard(
        "stage_pyro",
        "冷焰 / 喷火器",
        "laser_pyro",
        "激光与特效",
        "nozzle",
        "firework_add",
        "flame",
        "舞台焰",
        "record_red",
        "舞台地效冷烟花 / 喷火器 / 焰火喷泉视觉阵位",
    ),
    AuxiliaryComponentCard(
        "drone",
        "无人机编队点",
        "drone_light",
        "无人机与灯光",
        "light",
        "drone_add",
        "plane",
        "无人机",
        "switcher_accent",
        "DDSF / Skybrush (.skyc) / VVIZ 无人机集群编队原点",
    ),
    AuxiliaryComponentCard(
        "fill",
        "虚拟补光点",
        "drone_light",
        "无人机与灯光",
        "light",
        "fill_add",
        "bulb",
        "补光",
        "status_warn",
        "3D 场景无配接氛围补光光源（实时色温/范围/亮度）",
    ),
    AuxiliaryComponentCard(
        "scene_model",
        "3D 场景模型",
        "projection",
        "投影与屏幕",
        "projection",
        "import_prompt",
        "cube",
        "模型",
        "muted",
        "拖放或双击从本地导入 .glb / .gltf / .fbx / .obj 舞台 3D 模型",
    ),
    AuxiliaryComponentCard(
        "camera",
        "3D 摄像头",
        "camera",
        "机位与运镜",
        "camera",
        "camera_add",
        "camera",
        "机位",
        "camera_accent",
        "3D 航拍摄像头：支持接管视角、关键帧运镜曲线与目标跟踪",
    ),
    AuxiliaryComponentCard(
        "camera_switcher",
        "摄像头选择器",
        "camera",
        "机位与运镜",
        "camera",
        "camera_switcher_add",
        "arrows-exchange",
        "切机位",
        "switcher_accent",
        "多机位导演选择器：按时间线关键帧自动硬切或平滑运镜切换场景摄像头",
    ),
)

AUXILIARY_BY_KEY: Final[dict[str, AuxiliaryComponentCard]] = {c.key: c for c in AUXILIARY_COMPONENTS}


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _load_thumbnail_map(engine3d_dir: Path) -> dict[str, str]:
    thumb_dir = engine3d_dir / "library-thumbnails"
    raw = _read_json(thumb_dir / "library-thumbnails.json")
    out: dict[str, str] = {}
    for row in raw.get("records", ()):
        if not isinstance(row, dict):
            continue
        model_id = str(row.get("model_id", "")).strip()
        filename = str(row.get("file", "")).strip()
        expected_sha = str(row.get("sha256", "")).strip().lower()
        if not model_id or not filename:
            continue
        file_path = thumb_dir / filename
        if not file_path.is_file():
            continue
        if expected_sha:
            try:
                digest = hashlib.sha256(file_path.read_bytes()).hexdigest().lower()
            except OSError:
                continue
            if digest != expected_sha:
                continue
        out[model_id] = str(file_path)
    return out


def _load_signature_model_map(engine3d_dir: Path) -> dict[str, str]:
    sig_map: dict[str, str] = {}
    defaults = _read_json(engine3d_dir / "whole-rig-defaults.json")
    for rule in defaults.get("rules", ()):
        if isinstance(rule, dict):
            sig = str(rule.get("source_signature", "")).strip()
            asset = str(rule.get("asset_id", "")).strip()
            if sig and asset:
                sig_map[sig] = asset
    integrated = _read_json(engine3d_dir / "integrated-reference-displays.json")
    for rec in integrated.get("records", ()):
        if isinstance(rec, dict):
            sig = str(rec.get("source_signature", "")).strip()
            model_id = str(rec.get("model_id", "")).strip()
            if sig and model_id and sig not in sig_map:
                sig_map[sig] = model_id
    return sig_map


def _build_cards_from_bindings(
    engine3d_dir: Path,
    thumbs: dict[str, str],
    sig_models: dict[str, str],
    family_reqs: dict[str, str],
) -> list[Scene3DDeviceCard]:
    bindings = _read_json(engine3d_dir / "real-device-display-bindings.json")
    cards: list[Scene3DDeviceCard] = []
    seen_keys: set[tuple[str, str, int]] = set()
    for profile in bindings.get("profiles", ()):
        if not isinstance(profile, dict):
            continue
        family = str(profile.get("physical_family", "two_axis_jet")).strip() or "two_axis_jet"
        sig = str(profile.get("source_signature", "")).strip()
        src_def = profile.get("source_definition") or {}
        channels = tuple(str(ch) for ch in (src_def.get("channels") or ()) if str(ch))
        ch_count = int(src_def.get("channel_count") or len(channels) or 1)
        names = [str(n).strip() for n in (profile.get("source_names_for_binding") or ()) if str(n).strip()]
        if not names:
            names = [FAMILY_LABELS.get(family, family)]
        model_id = sig_models.get(sig) or FAMILY_DEFAULT_MODEL.get(family, "")
        thumb = thumbs.get(model_id, "")
        status = "演示" if model_id in DEMO_MODEL_IDS else ("实景" if thumb else "待建模")
        for idx, disp_name in enumerate(names):
            dedup_key = (disp_name, family, ch_count)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            card_id = f"lib:{family}:{sig[:10] or 'builtin'}:{idx}"
            cards.append(
                Scene3DDeviceCard(
                    card_id=card_id,
                    name=disp_name,
                    family_id=family,
                    family_label=FAMILY_LABELS.get(family, family),
                    shelf_category=FAMILY_SHELF_MAP.get(family, "nozzle"),
                    channel_count=ch_count,
                    channels=channels or ("dimmer",),
                    model_id=model_id,
                    thumbnail_path=thumb,
                    status_badge=status,
                    icon_name=FAMILY_ICON_MAP.get(family, "package"),
                    description=family_reqs.get(family, f"{FAMILY_LABELS.get(family, family)} · {ch_count} 通道"),
                )
            )
    return cards


def _append_registry_demo_cards(
    cards: list[Scene3DDeviceCard],
    engine3d_dir: Path,
    thumbs: dict[str, str],
) -> None:
    registry = _read_json(engine3d_dir / "verified_visual_registry.json")
    existing_models = {c.model_id for c in cards}
    for model in registry.get("models", ()):
        if not isinstance(model, dict):
            continue
        mid = str(model.get("model_id", "")).strip()
        if not mid or mid in existing_models:
            continue
        family = str(model.get("physical_family", "two_axis_jet")).strip()
        thumb = thumbs.get(mid, "")
        cards.append(
            Scene3DDeviceCard(
                card_id=f"lib:demo:{mid}",
                name="二维数控演示机",
                family_id=family,
                family_label=FAMILY_LABELS.get(family, family),
                shelf_category=FAMILY_SHELF_MAP.get(family, "nozzle"),
                channel_count=8,
                channels=("R", "G", "B", "pump", "motor_x", "motor_y", "placeholder", "placeholder"),
                model_id=mid,
                thumbnail_path=thumb,
                status_badge="演示",
                icon_name=FAMILY_ICON_MAP.get(family, "droplet"),
                description="原版二维数控示教模型（Rx 外框 / Rz 内框）",
            )
        )
    phoenix_id = "phoenix3d_direct_mount_upright_lamps_v9c_fullrange_follow_candidate"
    if phoenix_id in thumbs and phoenix_id not in existing_models:
        cards.append(
            Scene3DDeviceCard(
                card_id=f"lib:ref:{phoenix_id[:18]}",
                name="凤凰三维扇形喷头",
                family_id="three_axis_fan",
                family_label="三维扇形喷头",
                shelf_category="nozzle",
                channel_count=10,
                channels=(
                    "R",
                    "G",
                    "B",
                    "pump",
                    "motor_x",
                    "motor_y",
                    "motor_z",
                    "dimmer",
                    "placeholder",
                    "placeholder",
                ),
                model_id=phoenix_id,
                thumbnail_path=thumbs[phoenix_id],
                status_badge="实景",
                icon_name="wave-sine",
                description="多孔凤凰参考模型（X/Y/自转三轴一体灯架）",
            )
        )


@lru_cache(maxsize=2)
def load_builtin_device_cards(engine3d_dir: str | None = None) -> tuple[Scene3DDeviceCard, ...]:
    """Load and sort canonical physical fountain & light device cards from `resources/engine3d/`."""
    base = Path(engine3d_dir) if engine3d_dir else (resolve_repo_root() / "resources" / "engine3d")
    thumbs = _load_thumbnail_map(base)
    sig_models = _load_signature_model_map(base)
    registry = _read_json(base / "verified_visual_registry.json")
    family_reqs = {
        str(f.get("id", "")): str(f.get("requirement", "")) for f in registry.get("families", ()) if isinstance(f, dict)
    }

    cards = _build_cards_from_bindings(base, thumbs, sig_models, family_reqs)
    _append_registry_demo_cards(cards, base, thumbs)

    # Sort verified thumbnail cards first so the opening construction gallery matches v2_construction.png
    priority_order = ("airburst", "two_axis_jet", "fan_jet", "axial_vario", "three_axis_fan", "luminaire")

    def _sort_key(card: Scene3DDeviceCard) -> tuple[int, int, int, str]:
        has_thumb = 0 if card.thumbnail_path else 1
        is_demo = 1 if card.status_badge == "演示" else 0
        fam_rank = priority_order.index(card.family_id) if card.family_id in priority_order else len(priority_order)
        return (has_thumb, is_demo, fam_rank, card.name)

    cards.sort(key=_sort_key)
    return tuple(cards)


__all__ = [
    "AUXILIARY_BY_KEY",
    "AUXILIARY_COMPONENTS",
    "AUX_CATEGORIES",
    "DEMO_MODEL_IDS",
    "FAMILY_DEFAULT_MODEL",
    "FAMILY_ICON_MAP",
    "FAMILY_LABELS",
    "FAMILY_SHELF_MAP",
    "SHELF_CATEGORIES",
    "AuxiliaryComponentCard",
    "Scene3DDeviceCard",
    "load_builtin_device_cards",
]
