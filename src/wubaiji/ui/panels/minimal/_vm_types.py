"""Minimal Mode ViewModel constants, sector descriptors, and pure document helpers (zero Qt)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE
from wubaiji.domain.project import ProjectDocument

# ── Exact Parity Constants (from feature_ui_parity_manifest.json) ────────────

SCENE_MIME: Final[str] = "application/x-wubaiji-dispatch-scene"
SCENE_SETTINGS_PREFIX: Final[str] = "minimal_scene_drop/"
CLICK_VS_DRAG_THRESHOLD_PX: Final[float] = 6.0
FLASH_RELEASE_MS: Final[int] = 70
DRAG_GHOST_SIZE_PX: Final[tuple[int, int]] = (156, 33)

HOLD_MODES: Final[tuple[tuple[str, str], ...]] = (
    ("不保持", "none"),
    ("末帧", "last_frame"),
    ("末周期", "last_cycle"),
)

PLACEHOLDER_LABEL: Final[str] = "制作效果"
MIN_PLACEHOLDER_DURATION_S: Final[float] = 0.024
POST_CAPSULE_ACTIONS: Final[tuple[str, ...]] = ("menu", "toggle", "compile", "remove")

OBJECT_NAME_PRIMARY: Final[str] = "minimalTimelineWheel"
OBJECT_NAME_DIRECTION: Final[str] = "minimalTimelineDirectionWheel"
WHEEL_DIAMETER_PX: Final[int] = 394
WHEEL_CUSHION_PX: Final[int] = 8
TILE_ORBIT_PX: Final[float] = 126.0
TILE_WIDTH_PX: Final[float] = 121.0
TILE_HEIGHT_PX: Final[float] = 34.0
DEAD_ZONE_PX: Final[float] = 18.0
PRESS_HOLD_OPEN_MS: Final[int] = 120
EDGE_CENTER_ADOPT_MS: Final[int] = 110
DIRECTION_SUBRING_TRIGGER_RADIUS_PX: Final[float] = 70.0
SPRING_RATE: Final[float] = 26.0
SPRING_ZETA: Final[float] = 0.92
SPRING_INITIAL: Final[float] = 0.91
SPRING_TARGET: Final[float] = 1.0

WHEEL_ANGLES_DEG: Final[tuple[int, ...]] = (-90, -45, 0, 45, 90, 135, 180, -135)
GROUP_COUNT_CHOICES: Final[tuple[int, ...]] = (1, 2, 3, 4, 6, 8)
RATE_CHOICES: Final[tuple[float, ...]] = (0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0)

UNIFIED_STUDIO_SPLITTER_OBJECT_NAME: Final[str] = "studioProgrammerSplit"
UNIFIED_STUDIO_INITIAL_SIZES: Final[tuple[int, int]] = (220, 300)
UNIFIED_STUDIO_STRETCH_FACTORS: Final[tuple[int, int]] = (2, 3)


@dataclass(frozen=True)
class RadialSector:
    """Single sector descriptor in the 8-way Liquid Glass radial menu."""

    angle_deg: int
    action_id: str
    label: str
    icon: str


PRIMARY_SECTORS: Final[tuple[RadialSector, ...]] = (
    RadialSector(-90, "post", "AI 后处理", "wand"),
    RadialSector(-45, "direction", "过渡方向", "arrows-diagonal"),
    RadialSector(0, "groups", "分组与翼块", "layout-grid"),
    RadialSector(45, "rate", "调速", "gauge"),
    RadialSector(90, "tracking", "灯跟踪", "bulb"),
    RadialSector(135, "lanes", "参数动画", "wave-sine"),
    RadialSector(180, "studio", "制作效果", "sparkles"),
    RadialSector(-135, "edit", "剪辑常用", "scissors"),
)

DIRECTION_SECTORS: Final[tuple[RadialSector, ...]] = (
    RadialSector(-90, "ltr", "左 → 右", "arrow-right"),
    RadialSector(-45, "rtl", "右 → 左", "arrow-left"),
    RadialSector(0, "ftb", "前 → 后", "arrow-down"),
    RadialSector(45, "btf", "后 → 前", "arrow-up"),
    RadialSector(90, "cw", "顺时针", "rotate-clockwise"),
    RadialSector(135, "ccw", "逆时针", "rotate"),
    RadialSector(180, "ctr", "中间 → 两边", "arrows-maximize"),
    RadialSector(-135, "rtc", "两边 → 中间", "arrows-minimize"),
)


# ── Shared Document Helpers (Zero Sibling Imports) ───────────────────────────


@dataclass(frozen=True)
class MinimalDocumentMutationCommand:
    """Typed `Command` payload dispatched by Minimal Mode helpers through `CommandBus`."""

    label: str
    document: ProjectDocument
    bump_patch_rev: bool = False

    def apply(self, document: ProjectDocument) -> ProjectDocument:
        """Return the updated immutable `ProjectDocument` for `CommandBus` execution."""
        _ = document
        return self.document


def _commit_doc(ctx: Any, new_doc: ProjectDocument, *, label: str) -> ProjectDocument:
    commands = getattr(ctx, "commands", None)
    if commands is not None and hasattr(commands, "execute"):
        result = commands.execute(MinimalDocumentMutationCommand(label=label, document=new_doc))
        if isinstance(result, ProjectDocument):
            return result
    session = getattr(ctx, "session", None)
    if session is not None and hasattr(session, "replace_document"):
        return session.replace_document(new_doc, label=label, record_undo=True)
    return new_doc


def _sparse_channels_to_dmx_bytes(ch_map: Mapping[int, int]) -> tuple[bytes, bytes]:
    """Encode 1-based `{channel: value}` map into exact 512B `(channels, active_mask)`."""
    data = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    mask = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    for ch, val in ch_map.items():
        if 1 <= ch <= DMX_CHANNELS_PER_UNIVERSE:
            data[ch - 1] = max(0, min(255, int(val)))
            mask[ch - 1] = 1
    return (bytes(data), bytes(mask))


def _active_doc(ctx: Any) -> ProjectDocument:
    session = getattr(ctx, "session", None)
    if session is not None and getattr(session, "document", None) is not None:
        return session.document
    return ProjectDocument()
