"""Headless 8-sector Liquid Glass radial menu geometry and state machine (zero Qt)."""

from __future__ import annotations

import math
from dataclasses import dataclass

from ._vm_types import (
    DEAD_ZONE_PX,
    DIRECTION_SECTORS,
    DIRECTION_SUBRING_TRIGGER_RADIUS_PX,
    EDGE_CENTER_ADOPT_MS,
    GROUP_COUNT_CHOICES,
    OBJECT_NAME_DIRECTION,
    OBJECT_NAME_PRIMARY,
    PRESS_HOLD_OPEN_MS,
    PRIMARY_SECTORS,
    TILE_HEIGHT_PX,
    TILE_ORBIT_PX,
    TILE_WIDTH_PX,
    WHEEL_CUSHION_PX,
    WHEEL_DIAMETER_PX,
    RadialSector,
)

# ── 1. Exact 8-Sector Liquid Glass Radial Menu Math & State Machine ─────────


@dataclass(frozen=True)
class Rect2D:
    """Lightweight pure-Python 2D rectangle (zero Qt)."""

    x: float
    y: float
    width: float
    height: float

    @property
    def left(self) -> float:
        return self.x

    @property
    def top(self) -> float:
        return self.y

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    @property
    def center(self) -> tuple[float, float]:
        return (self.x + self.width * 0.5, self.y + self.height * 0.5)

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px <= self.x + self.width and self.y <= py <= self.y + self.height


@dataclass(frozen=True)
class RadialHitResult:
    """Pure hit-test verdict for pointer offset `(dx, dy)` from wheel origin."""

    sector: RadialSector | None
    radius_px: float
    angle_deg: float
    in_dead_zone: bool
    triggers_direction_subring: bool
    preview_caption: str = ""
    measured_rate: float | None = None
    measured_group_count: int | None = None


def angular_distance_deg(a_deg: float, b_deg: float) -> float:
    """Shortest unsigned angular separation in `[0, 180]` degrees."""
    diff = (float(a_deg) - float(b_deg) + 180.0) % 360.0 - 180.0
    return abs(diff)


def radial_rate_from_distance(distance_px: float) -> float:
    """Map drag distance `>= 44px` on the Rate sector into `[0.25, 4.0]` with detent snaps."""
    norm = max(0.0, min(1.0, (float(distance_px) - 44.0) / 115.0))
    rate = 0.25 * (16.0**norm)
    for snap in (0.5, 1.0, 2.0):
        if abs(rate - snap) / snap <= 0.12:
            return snap
    return round(rate, 2)


def radial_group_from_distance(distance_px: float) -> int | None:
    """Map drag distance `>= 58px` on the Groups sector to `GROUP_COUNT_CHOICES`."""
    if distance_px < 58.0:
        return None
    idx = min(len(GROUP_COUNT_CHOICES) - 1, int((float(distance_px) - 58.0) / 20.0))
    return GROUP_COUNT_CHOICES[idx]


class RadialMenuGeometry:
    """Exact geometry & hit-testing calculator matching `minimalTimelineWheel` parity."""

    diameter_px: int = WHEEL_DIAMETER_PX
    cushion_px: int = WHEEL_CUSHION_PX
    tile_orbit_px: float = TILE_ORBIT_PX
    tile_width_px: float = TILE_WIDTH_PX
    tile_height_px: float = TILE_HEIGHT_PX
    dead_zone_px: float = DEAD_ZONE_PX
    press_hold_open_ms: int = PRESS_HOLD_OPEN_MS
    edge_center_adopt_ms: int = EDGE_CENTER_ADOPT_MS
    direction_subring_trigger_px: float = DIRECTION_SUBRING_TRIGGER_RADIUS_PX

    @classmethod
    def radial_point(cls, angle_deg: float, radius_px: float) -> tuple[float, float]:
        theta = math.radians(float(angle_deg))
        return (math.cos(theta) * float(radius_px), math.sin(theta) * float(radius_px))

    @classmethod
    def tile_center(cls, angle_deg: float) -> tuple[float, float]:
        return cls.radial_point(angle_deg, cls.tile_orbit_px)

    @classmethod
    def tile_rect(cls, angle_deg: float) -> Rect2D:
        cx, cy = cls.tile_center(angle_deg)
        return Rect2D(
            x=cx - cls.tile_width_px * 0.5,
            y=cy - cls.tile_height_px * 0.5,
            width=cls.tile_width_px,
            height=cls.tile_height_px,
        )

    @classmethod
    def clamp_wheel_bounds(cls, bounds: Rect2D, center_x: float, center_y: float) -> Rect2D:
        """Fit a `394x394` square inside `bounds` respecting `8px` cushion."""
        max_w = bounds.width - 2.0 * cls.cushion_px
        max_h = bounds.height - 2.0 * cls.cushion_px
        size = max(1.0, min(float(cls.diameter_px), max_w, max_h))
        if size < 32.0:
            return Rect2D(0.0, 0.0, 0.0, 0.0)
        x = min(
            max(round(center_x - size * 0.5), bounds.left + cls.cushion_px),
            bounds.right - size - cls.cushion_px,
        )
        y = min(
            max(round(center_y - size * 0.5), bounds.top + cls.cushion_px),
            bounds.bottom - size - cls.cushion_px,
        )
        return Rect2D(float(x), float(y), float(size), float(size))

    @classmethod
    def hit_test(
        cls,
        dx: float,
        dy: float,
        *,
        subring: bool = False,
        wheel_group_count: int | None = None,
    ) -> RadialHitResult:
        """Determine active sector, dead-zone cancel, and 70px direction sub-ring trigger."""
        radius = math.hypot(float(dx), float(dy))
        angle = math.degrees(math.atan2(float(dy), float(dx))) if radius > 0.0 else 0.0
        if radius < cls.dead_zone_px:
            return RadialHitResult(
                sector=None,
                radius_px=radius,
                angle_deg=angle,
                in_dead_zone=True,
                triggers_direction_subring=False,
            )
        sectors = DIRECTION_SECTORS if subring else PRIMARY_SECTORS
        picked = min(sectors, key=lambda s: angular_distance_deg(s.angle_deg, angle))
        triggers_subring = (
            not subring and picked.action_id == "direction" and radius >= cls.direction_subring_trigger_px
        )
        measured_rate: float | None = None
        measured_groups: int | None = None
        caption = picked.label
        if not subring and picked.action_id == "rate" and radius >= 44.0:
            measured_rate = radial_rate_from_distance(radius)
            caption = f"{measured_rate:.2f}×"
        elif not subring and picked.action_id == "groups":
            measured_groups = wheel_group_count or radial_group_from_distance(radius)
            if measured_groups is not None:
                caption = f"{measured_groups} 组"
        return RadialHitResult(
            sector=picked,
            radius_px=radius,
            angle_deg=angle,
            in_dead_zone=False,
            triggers_direction_subring=triggers_subring,
            preview_caption=caption,
            measured_rate=measured_rate,
            measured_group_count=measured_groups,
        )


class RadialMenuStateMachine:
    """Headless state machine driving press-hold 8-sector radial wheel + direction sub-ring."""

    def __init__(self) -> None:
        self.is_open: bool = False
        self.in_subring: bool = False
        self.target_clip_id: str = ""
        self.origin: tuple[float, float] = (0.0, 0.0)
        self.pointer: tuple[float, float] = (0.0, 0.0)
        self.active_hit: RadialHitResult | None = None
        self.checked_action: str = ""
        self.checked_direction: str = ""
        self.wheel_group_count: int | None = None

    @property
    def active_sectors(self) -> tuple[RadialSector, ...]:
        return DIRECTION_SECTORS if self.in_subring else PRIMARY_SECTORS

    @property
    def active_object_name(self) -> str:
        return OBJECT_NAME_DIRECTION if self.in_subring else OBJECT_NAME_PRIMARY

    def open_primary(
        self,
        clip_id: str,
        origin_x: float,
        origin_y: float,
        *,
        checked_action: str = "",
        checked_direction: str = "",
    ) -> None:
        self.is_open = True
        self.in_subring = False
        self.target_clip_id = str(clip_id)
        self.origin = (float(origin_x), float(origin_y))
        self.pointer = self.origin
        self.checked_action = checked_action
        self.checked_direction = checked_direction
        self.wheel_group_count = None
        self.active_hit = RadialMenuGeometry.hit_test(0.0, 0.0, subring=False)

    def move_pointer(self, x: float, y: float) -> RadialHitResult:
        self.pointer = (float(x), float(y))
        dx = self.pointer[0] - self.origin[0]
        dy = self.pointer[1] - self.origin[1]
        hit = RadialMenuGeometry.hit_test(dx, dy, subring=self.in_subring, wheel_group_count=self.wheel_group_count)
        if hit.in_dead_zone and self.in_subring:
            self.in_subring = False
            hit = RadialMenuGeometry.hit_test(dx, dy, subring=False, wheel_group_count=self.wheel_group_count)
        elif hit.triggers_direction_subring:
            self.in_subring = True
            hit = RadialMenuGeometry.hit_test(dx, dy, subring=True, wheel_group_count=self.wheel_group_count)
        self.active_hit = hit
        return hit

    def scroll_group_count(self, delta_steps: int, *, current_clip_groups: int = 1) -> int | None:
        if not self.is_open or self.in_subring:
            return None
        if self.active_hit is None or self.active_hit.sector is None or self.active_hit.sector.action_id != "groups":
            return None
        cur = self.wheel_group_count or current_clip_groups
        idx = min(range(len(GROUP_COUNT_CHOICES)), key=lambda i: abs(GROUP_COUNT_CHOICES[i] - cur))
        step = 1 if delta_steps > 0 else -1
        self.wheel_group_count = GROUP_COUNT_CHOICES[max(0, min(len(GROUP_COUNT_CHOICES) - 1, idx + step))]
        dx = self.pointer[0] - self.origin[0]
        dy = self.pointer[1] - self.origin[1]
        self.active_hit = RadialMenuGeometry.hit_test(dx, dy, subring=False, wheel_group_count=self.wheel_group_count)
        return self.wheel_group_count

    def navigate_key(self, key_name: str) -> RadialSector | None:
        """Keyboard navigation (`up`/`right`/`down`/`left`/`tab`/`backtab`/`escape`)."""
        if not self.is_open:
            return None
        key = str(key_name).lower()
        if key == "escape":
            if self.in_subring:
                self.in_subring = False
                self.active_hit = RadialMenuGeometry.hit_test(0.0, 0.0, subring=False)
                return None
            self.close()
            return None
        sectors = self.active_sectors
        cardinals = {"up": -90, "right": 0, "down": 90, "left": 180}
        if key in cardinals:
            picked = min(sectors, key=lambda s: angular_distance_deg(s.angle_deg, cardinals[key]))
        elif key in ("tab", "backtab"):
            step = -1 if key == "backtab" else 1
            cur = self.active_hit.sector if self.active_hit is not None else None
            idx = sectors.index(cur) if cur in sectors else (-1 if step > 0 else 0)
            picked = sectors[(idx + step) % len(sectors)]
        else:
            return None
        self.active_hit = RadialHitResult(
            sector=picked,
            radius_px=TILE_ORBIT_PX,
            angle_deg=float(picked.angle_deg),
            in_dead_zone=False,
            triggers_direction_subring=False,
            preview_caption=picked.label,
        )
        return picked

    def commit_and_close(self) -> tuple[bool, RadialHitResult | None]:
        """Return `(was_subring, final_hit)` and close the menu."""
        was_subring = self.in_subring
        hit = self.active_hit
        self.close()
        return (was_subring, hit)

    def close(self) -> None:
        self.is_open = False
        self.in_subring = False
        self.target_clip_id = ""
        self.active_hit = None
        self.wheel_group_count = None
