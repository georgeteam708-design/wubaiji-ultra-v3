"""Headless Scene Vault ViewModel and drop-placement contracts (zero Qt)."""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from wubaiji.domain.dmx import DmxMixRequest
from wubaiji.domain.enums import DmxLayerId, HoldMode
from wubaiji.domain.timeline import (
    Clip,
    ClipEffectRef,
    ClipFadeConfig,
    ClipMetadata,
    ClipTiming,
)
from wubaiji.ui.theme.tokens import BRAND_ORANGE

from ._vm_radial import Rect2D
from ._vm_types import (
    CLICK_VS_DRAG_THRESHOLD_PX,
    MIN_PLACEHOLDER_DURATION_S,
    SCENE_SETTINGS_PREFIX,
    _active_doc,
    _sparse_channels_to_dmx_bytes,
)

SLOTS_PER_PAGE: Final[int] = 15

# ── 2. SceneVault State Machine (Inline Non-Modal Drop + 6px / 70ms) ────────


@dataclass(frozen=True)
class ScenePlacementOptions:
    """Exact Minimal Mode SceneVault drop defaults matching `feature_ui_parity_manifest.json`."""

    duration: float = 4.0
    unit: str = "seconds"  # "seconds" | "beats"
    hold_mode: str = "none"  # "none" | "last_frame" | "last_cycle"
    fade_in: float = 0.3
    fade_out: float = 0.3
    live: bool = True

    @property
    def fade_out_editable(self) -> bool:
        return self.hold_mode == "none"

    def duration_seconds(self, bpm: float = 120.0) -> float:
        if self.unit == "beats":
            return max(MIN_PLACEHOLDER_DURATION_S, float(self.duration) * 60.0 / max(1.0, float(bpm)))
        return max(MIN_PLACEHOLDER_DURATION_S, float(self.duration))


@dataclass(frozen=True)
class SceneVaultItem:
    """Immutable view projection of one reusable scene/effect tile in SceneVault."""

    scene_id: str
    name: str
    category: str = "通用"
    trigger_mode: str = "latch"  # "flash" | "latch"
    color: str = BRAND_ORANGE
    preset_id: str = ""
    channels: tuple[tuple[int, int, int], ...] = ()  # optional (universe, channel, value) preview payload


@dataclass(frozen=True)
class SceneGestureOutcome:
    """Result of a SceneVault pointer interaction step."""

    action: str  # "none" | "start_drag" | "activate_click" | "flash_press" | "flash_release"
    scene_id: str = ""


class SceneVaultViewModel:
    """Pure headless state machine for `效果存储台` (SceneVault)."""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self._options = self._load_options()
        self._search_query: str = ""
        self._active_category: str = ""
        self._extra_scenes: list[SceneVaultItem] = []
        self._pending_press: tuple[str, float, float, Rect2D] | None = None
        self._flashing_ids: set[str] = set()
        self._active_scene_ids: set[str] = set()
        self._master_level: int = 100
        self._page_index: int = 0
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._bind_session()

    def _bind_session(self) -> None:
        session = getattr(self.ctx, "session", None)
        if session is not None and hasattr(session, "subscribe_changes"):
            unsub = session.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def _on_session_changed(self, _doc: Any) -> None:
        self._pending_press = None
        self._flashing_ids.clear()
        self._active_scene_ids.clear()
        self._notify()

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    # ── Drop Options Persistence (exact defaults) ────────────────────────────

    def _load_options(self) -> ScenePlacementOptions:
        settings = getattr(self.ctx, "settings", None)
        if settings is None or not hasattr(settings, "get"):
            return ScenePlacementOptions()
        dur = float(settings.get(SCENE_SETTINGS_PREFIX + "duration", 4.0))
        unit = str(settings.get(SCENE_SETTINGS_PREFIX + "unit", "seconds"))
        hold = str(settings.get(SCENE_SETTINGS_PREFIX + "hold_mode", "none"))
        fi = float(settings.get(SCENE_SETTINGS_PREFIX + "fade_in", 0.3))
        fo = float(settings.get(SCENE_SETTINGS_PREFIX + "fade_out", 0.3))
        live = bool(settings.get(SCENE_SETTINGS_PREFIX + "live", True))
        return ScenePlacementOptions(
            duration=max(0.025, min(120.0, dur)),
            unit=unit if unit in ("seconds", "beats") else "seconds",
            hold_mode=hold if hold in ("none", "last_frame", "last_cycle") else "none",
            fade_in=max(0.0, min(120.0, fi)),
            fade_out=max(0.0, min(120.0, fo)),
            live=live,
        )

    @property
    def options(self) -> ScenePlacementOptions:
        return self._options

    def update_options(
        self,
        *,
        duration: float | None = None,
        unit: str | None = None,
        hold_mode: str | None = None,
        fade_in: float | None = None,
        fade_out: float | None = None,
        live: bool | None = None,
    ) -> ScenePlacementOptions:
        cur = self._options
        nxt = ScenePlacementOptions(
            duration=cur.duration if duration is None else max(0.025, min(120.0, float(duration))),
            unit=cur.unit if unit is None else (unit if unit in ("seconds", "beats") else cur.unit),
            hold_mode=(
                cur.hold_mode
                if hold_mode is None
                else (hold_mode if hold_mode in ("none", "last_frame", "last_cycle") else cur.hold_mode)
            ),
            fade_in=cur.fade_in if fade_in is None else max(0.0, min(120.0, float(fade_in))),
            fade_out=cur.fade_out if fade_out is None else max(0.0, min(120.0, float(fade_out))),
            live=cur.live if live is None else bool(live),
        )
        self._options = nxt
        settings = getattr(self.ctx, "settings", None)
        if settings is not None and hasattr(settings, "set"):
            settings.set(SCENE_SETTINGS_PREFIX + "duration", nxt.duration)
            settings.set(SCENE_SETTINGS_PREFIX + "unit", nxt.unit)
            settings.set(SCENE_SETTINGS_PREFIX + "hold_mode", nxt.hold_mode)
            settings.set(SCENE_SETTINGS_PREFIX + "fade_in", nxt.fade_in)
            settings.set(SCENE_SETTINGS_PREFIX + "fade_out", nxt.fade_out)
            settings.set(SCENE_SETTINGS_PREFIX + "live", nxt.live)
            if hasattr(settings, "flush"):
                settings.flush()
        self._notify()
        return nxt

    # ── Scene Catalog, Search & Category Chips ───────────────────────────────

    def register_scene(self, item: SceneVaultItem) -> None:
        self._extra_scenes = [s for s in self._extra_scenes if s.scene_id != item.scene_id]
        self._extra_scenes.append(item)
        self._notify()

    def all_scenes(self) -> tuple[SceneVaultItem, ...]:
        items: list[SceneVaultItem] = list(self._extra_scenes)
        seen = {s.scene_id for s in items}
        doc = _active_doc(self.ctx)
        for entry in doc.substores.dispatch_state.effect_cache.entries:
            sid = str(entry.get("id", "") or entry.get("scene_id", ""))
            if not sid or sid in seen:
                continue
            seen.add(sid)
            items.append(
                SceneVaultItem(
                    scene_id=sid,
                    name=str(entry.get("name", sid)),
                    category=str(entry.get("category", "场景")),
                    trigger_mode=str(entry.get("mode", "latch")),
                    color=str(entry.get("color", BRAND_ORANGE)),
                    preset_id=str(entry.get("preset_id", "")),
                )
            )
        return tuple(items)

    def categories(self) -> tuple[str, ...]:
        cats: list[str] = []
        for s in self.all_scenes():
            if s.category and s.category not in cats:
                cats.append(s.category)
        return tuple(cats)

    @property
    def search_query(self) -> str:
        return self._search_query

    @property
    def active_category(self) -> str:
        return self._active_category

    def set_search_query(self, query: str) -> None:
        self._search_query = str(query or "").strip()
        self._notify()

    def set_active_category(self, category: str) -> None:
        self._active_category = str(category or "").strip()
        self._notify()

    def filtered_scenes(self) -> tuple[SceneVaultItem, ...]:
        q = self._search_query.lower()
        cat = self._active_category
        out: list[SceneVaultItem] = []
        for scene in self.all_scenes():
            if cat and scene.category != cat:
                continue
            if (
                q
                and q not in scene.name.lower()
                and q not in scene.category.lower()
                and q not in scene.scene_id.lower()
            ):
                continue
            out.append(scene)
        return tuple(out)

    def get_scene(self, scene_id: str) -> SceneVaultItem | None:
        return next((s for s in self.all_scenes() if s.scene_id == scene_id), None)

    @property
    def flashing_scene_ids(self) -> frozenset[str]:
        return frozenset(self._flashing_ids)

    @property
    def active_scene_ids(self) -> frozenset[str]:
        return frozenset(self._active_scene_ids)

    @property
    def master_level(self) -> int:
        return self._master_level

    @property
    def page_index(self) -> int:
        return self._page_index

    def set_master_level(self, percent: int) -> None:
        self._master_level = max(0, min(100, int(percent)))
        self._notify()

    def set_page_index(self, page: int) -> None:
        self._page_index = max(0, int(page))
        self._notify()

    def release_all(self) -> None:
        self._active_scene_ids.clear()
        self._flashing_ids.clear()
        mixer = getattr(self.ctx, "mixer", None)
        if mixer is not None and hasattr(mixer, "clear_layer"):
            mixer.clear_layer(DmxLayerId.CLIP_PREVIEW)
        self._notify()

    def slot_entries(self, page: int | None = None) -> tuple[tuple[int, SceneVaultItem | None], ...]:
        """Return 15 numbered visual slots (`1..15` on page 1) populated with matching scenes."""
        p = self._page_index if page is None else max(0, int(page))
        scenes = self.filtered_scenes()
        start = p * SLOTS_PER_PAGE
        return tuple(
            (start + idx + 1, scenes[start + idx] if (start + idx) < len(scenes) else None)
            for idx in range(SLOTS_PER_PAGE)
        )

    # ── 6px Click-vs-Drag & 70ms Flash State Machine ─────────────────────────

    def pointer_press(self, scene_id: str, x: float, y: float, item_rect: Rect2D) -> None:
        self._pending_press = (str(scene_id), float(x), float(y), item_rect)

    def pointer_move(self, x: float, y: float, *, left_button_held: bool = True) -> SceneGestureOutcome:
        if self._pending_press is None or not left_button_held:
            return SceneGestureOutcome("none")
        scene_id, ox, oy, rect = self._pending_press
        dist = math.hypot(float(x) - ox, float(y) - oy)
        if dist < CLICK_VS_DRAG_THRESHOLD_PX or rect.contains(float(x), float(y)):
            return SceneGestureOutcome("none")
        self._pending_press = None
        return SceneGestureOutcome("start_drag", scene_id=scene_id)

    def pointer_release(self, x: float, y: float) -> SceneGestureOutcome:
        if self._pending_press is None:
            return SceneGestureOutcome("none")
        scene_id, ox, oy, rect = self._pending_press
        self._pending_press = None
        dist = math.hypot(float(x) - ox, float(y) - oy)
        if dist < CLICK_VS_DRAG_THRESHOLD_PX and rect.contains(float(x), float(y)):
            scene = self.get_scene(scene_id)
            if scene is not None and scene.trigger_mode == "flash":
                self._flashing_ids.add(scene_id)
                self._trigger_live_preview(scene, active=True)
                self._notify()
                return SceneGestureOutcome("flash_press", scene_id=scene_id)
            if scene_id in self._active_scene_ids:
                self._active_scene_ids.remove(scene_id)
                if scene is not None:
                    self._trigger_live_preview(scene, active=False)
            else:
                self._active_scene_ids.add(scene_id)
                if scene is not None:
                    self._trigger_live_preview(scene, active=True)
            self._notify()
            return SceneGestureOutcome("activate_click", scene_id=scene_id)
        return SceneGestureOutcome("none")

    def on_flash_timeout(self, scene_id: str) -> SceneGestureOutcome:
        if scene_id not in self._flashing_ids:
            return SceneGestureOutcome("none")
        self._flashing_ids.remove(scene_id)
        scene = self.get_scene(scene_id)
        if scene is not None:
            self._trigger_live_preview(scene, active=False)
        self._notify()
        return SceneGestureOutcome("flash_release", scene_id=scene_id)

    def _trigger_live_preview(self, scene: SceneVaultItem, *, active: bool) -> None:
        mixer = getattr(self.ctx, "mixer", None)
        if mixer is not None:
            if not active:
                mixer.clear_layer(DmxLayerId.CLIP_PREVIEW)
            elif scene.channels:
                by_u: dict[int, dict[int, int]] = {}
                for uni, ch, val in scene.channels:
                    by_u.setdefault(int(uni), {})[int(ch)] = max(0, min(255, int(val)))
                for uni, ch_map in by_u.items():
                    ch_bytes, mask_bytes = _sparse_channels_to_dmx_bytes(ch_map)
                    mixer.submit_layer(
                        DmxMixRequest(
                            layer=DmxLayerId.CLIP_PREVIEW,
                            universe=uni,
                            channels=ch_bytes,
                            active_mask=mask_bytes,
                            source_id=f"scene_vault:{scene.scene_id}",
                        )
                    )
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "publish"):
            events.publish("scene_vault.preview", {"scene_id": scene.scene_id, "active": active})

    def build_drop_clip(
        self,
        scene: SceneVaultItem,
        *,
        track_id: str,
        start_time_s: float,
        bpm: float = 120.0,
        universes: tuple[int, ...] = (1,),
    ) -> Clip:
        """Construct an immutable `Clip` honoring all inline `ScenePlacementOptions`."""
        opts = self._options
        dur = opts.duration_seconds(bpm)
        hold_enum = HoldMode(opts.hold_mode)
        fade_out = opts.fade_out if hold_enum == HoldMode.NONE else 0.0
        return Clip(
            id=f"clip_{uuid.uuid4().hex[:10]}",
            track_id=track_id,
            clip_universes=universes or (1,),
            timing=ClipTiming(
                start_time=max(0.0, float(start_time_s)),
                duration=dur,
                source_duration=dur,
                hold_mode=hold_enum,
                hold_last_frame=hold_enum != HoldMode.NONE,
            ),
            fade=ClipFadeConfig(
                fade_in=min(dur * 0.5, opts.fade_in),
                fade_out=min(dur * 0.5, fade_out),
            ),
            effect=ClipEffectRef(
                preset_name=scene.preset_id or scene.name,
                is_preset_clip=opts.live,
            ),
            metadata=ClipMetadata(
                label=scene.name,
                scene_id=scene.scene_id,
            ),
        )
