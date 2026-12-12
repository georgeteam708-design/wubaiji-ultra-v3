"""Headless Scene Vault ViewModel and drop-placement contracts (zero Qt)."""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

import msgspec

from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, DmxFrame, DmxMixRequest
from wubaiji.domain.enums import DmxLayerId, HoldMode
from wubaiji.domain.substores import DispatchDoc, EffectCacheDoc
from wubaiji.domain.timeline import (
    Clip,
    ClipEffectRef,
    ClipFadeConfig,
    ClipMetadata,
    ClipSequentialConfig,
    ClipTiming,
)
from wubaiji.ui.theme.tokens import BRAND_ORANGE

from ._vm_radial import Rect2D
from ._vm_types import (
    CLICK_VS_DRAG_THRESHOLD_PX,
    MIN_PLACEHOLDER_DURATION_S,
    SCENE_SETTINGS_PREFIX,
    _active_doc,
    _commit_doc,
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
    trigger_mode: str = "latch"  # "flash" | "latch" | "solo"
    color: str = BRAND_ORANGE
    preset_id: str = ""
    channels: tuple[tuple[int, int, int], ...] = ()  # optional (universe, channel, value) preview payload
    fixture_ids: tuple[str, ...] = ()
    channel_values: tuple[tuple[str, int], ...] = ()


def _parse_explicit_channels(raw: Any, resolved: dict[tuple[int, int], int]) -> None:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return
    for triple in raw:
        if not isinstance(triple, Sequence) or isinstance(triple, (str, bytes)) or len(triple) != 3:
            continue
        uni, ch, val = int(triple[0]), int(triple[1]), max(0, min(255, int(triple[2])))
        if uni >= 1 and 1 <= ch <= DMX_CHANNELS_PER_UNIVERSE:
            resolved[(uni, ch)] = max(resolved.get((uni, ch), 0), val)


def _resolve_entry_channels(
    doc: Any,
    entry: Mapping[str, Any],
) -> tuple[tuple[str, ...], tuple[tuple[str, int], ...], tuple[tuple[int, int, int], ...]]:
    """Resolve `fixture_ids`, `channel_values`, and concrete `(universe, channel, value)` triples."""
    fixture_ids = tuple(str(fid) for fid in (entry.get("fixture_ids") or ()) if fid)
    raw_ch = entry.get("channel_values")
    ch_vals: dict[str, int] = {}
    if isinstance(raw_ch, Mapping):
        for k, v in raw_ch.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                ch_vals[str(k)] = max(0, min(255, round(float(v))))

    resolved: dict[tuple[int, int], int] = {}
    _parse_explicit_channels(entry.get("channels"), resolved)

    if ch_vals:
        fixtures = {fx.id: fx for fx in doc.fixtures}
        profiles = {fp.id: fp for fp in doc.fixture_profiles}
        targets = tuple(fid for fid in fixture_ids if fid in fixtures) or tuple(fixtures.keys())
        for fid in targets:
            fx = fixtures.get(fid)
            prof = profiles.get(fx.def_id) if fx is not None else None
            if fx is None or prof is None:
                continue
            offsets = {cd.channel_code: cd.offset for cd in prof.build_channel_defs()}
            for code, val in ch_vals.items():
                off = offsets.get(code)
                if off is None:
                    continue
                addr = fx.start_channel + off
                if 1 <= addr <= DMX_CHANNELS_PER_UNIVERSE:
                    resolved[(fx.universe, addr)] = max(resolved.get((fx.universe, addr), 0), val)

    triples = tuple((u, ch, val) for (u, ch), val in sorted(resolved.items()))
    return (fixture_ids, tuple(ch_vals.items()), triples)


def _capture_live_scene_payload(
    ctx: Any,
) -> tuple[tuple[str, ...], dict[str, int], tuple[tuple[int, int, int], ...]]:
    """Snapshot active mixed DMX channels from `ctx.mixer` for SceneVault capture."""
    mixer = getattr(ctx, "mixer", None)
    if mixer is None or not hasattr(mixer, "mix_universe"):
        return ((), {}, ())
    doc = _active_doc(ctx)
    sel = getattr(ctx, "selection", None)
    raw_fids = getattr(sel, "fixture_ids", None) if sel is not None else None
    if raw_fids is None and sel is not None:
        raw_fids = getattr(sel, "selected_fixture_ids", ())
    fixtures = {fx.id: fx for fx in doc.fixtures}
    profiles = {fp.id: fp for fp in doc.fixture_profiles}
    targets = tuple(str(f) for f in (raw_fids or ()) if str(f) in fixtures) or tuple(fixtures.keys())

    uni_frames: dict[int, bytes] = {}
    ch_vals: dict[str, int] = {}
    resolved: dict[tuple[int, int], int] = {}
    for fid in targets:
        fx = fixtures.get(fid)
        prof = profiles.get(fx.def_id) if fx is not None else None
        if fx is None or prof is None:
            continue
        frame_bytes = uni_frames.get(fx.universe)
        if frame_bytes is None:
            frame_bytes = mixer.mix_universe(fx.universe).channels
            uni_frames[fx.universe] = frame_bytes
        for cd in prof.build_channel_defs():
            addr = fx.start_channel + cd.offset
            if 1 <= addr <= len(frame_bytes) and frame_bytes[addr - 1] > 0:
                val = int(frame_bytes[addr - 1])
                ch_vals[cd.channel_code] = max(ch_vals.get(cd.channel_code, 0), val)
                resolved[(fx.universe, addr)] = max(resolved.get((fx.universe, addr), 0), val)

    if not resolved:
        frame_bytes = mixer.mix_universe(1).channels
        for idx, val in enumerate(frame_bytes):
            if val > 0:
                resolved[(1, idx + 1)] = int(val)
    triples = tuple((u, ch, val) for (u, ch), val in sorted(resolved.items()))
    return (targets if ch_vals else (), ch_vals, triples)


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
        mixer = getattr(ctx, "mixer", None)
        init_gm = (
            max(0, min(100, round(float(mixer.grand_master()) * 100.0)))
            if mixer is not None and hasattr(mixer, "grand_master")
            else 100
        )
        self._master_level: int = init_gm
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
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "subscribe"):
            unsub = events.subscribe("mixer.grand_master_changed", self._on_grand_master_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def _on_grand_master_changed(self, gain: Any) -> None:
        if isinstance(gain, (int, float)) and not isinstance(gain, bool) and math.isfinite(gain):
            self._master_level = max(0, min(100, round(float(gain) * 100.0)))
            self._notify()

    def _on_session_changed(self, _doc: Any) -> None:
        self._pending_press = None
        existing = {s.scene_id for s in self.all_scenes()}
        self._flashing_ids.intersection_update(existing)
        self._active_scene_ids.intersection_update(existing)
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

    def capture_scene(
        self,
        name: str = "",
        *,
        category: str = "场景",
        trigger_mode: str = "latch",
    ) -> SceneVaultItem:
        """Capture live mixed DMX output and persist as a doc-backed SceneVault entry."""
        mode = trigger_mode if trigger_mode in ("flash", "latch", "solo") else "latch"
        idx = len(self.all_scenes()) + 1
        label = str(name or "").strip() or f"混合场景 {idx:02d}"
        scene_id = f"vault_{uuid.uuid4().hex[:8]}"
        fixture_ids, channel_values, channels = _capture_live_scene_payload(self.ctx)

        entry: dict[str, Any] = {
            "id": scene_id,
            "name": label,
            "category": category or "场景",
            "color": BRAND_ORANGE,
            "trigger_mode": mode,
            "solo_group": "default",
            "preset_id": "",
            "fixture_ids": list(fixture_ids),
            "channel_values": dict(channel_values),
            "duration_s": float(self._options.duration_seconds()),
            "channels": [list(t) for t in channels],
        }

        if getattr(self.ctx, "session", None) is not None or getattr(self.ctx, "commands", None) is not None:
            doc = _active_doc(self.ctx)
            disp = doc.substores.dispatch_state
            cache = disp.effect_cache
            new_cache = EffectCacheDoc(
                entries=(*cache.entries, entry),
                active_ids=cache.active_ids,
                extra=dict(cache.extra),
            )
            new_disp = DispatchDoc(
                effect_cache=new_cache,
                scene_grid=dict(disp.scene_grid),
                trigger_keys=dict(disp.trigger_keys),
                extra=dict(disp.extra),
            )
            new_sub = msgspec.structs.replace(doc.substores, dispatch_state=new_disp)
            _commit_doc(self.ctx, msgspec.structs.replace(doc, substores=new_sub), label=f"捕获场景: {label}")
            stored = self.get_scene(scene_id)
            if stored is not None:
                self._notify()
                return stored

        fallback = SceneVaultItem(
            scene_id=scene_id,
            name=label,
            category=category or "场景",
            trigger_mode=mode,
            color=BRAND_ORANGE,
            channels=channels,
            fixture_ids=fixture_ids,
            channel_values=tuple(channel_values.items()),
        )
        self.register_scene(fallback)
        return fallback

    def all_scenes(self) -> tuple[SceneVaultItem, ...]:
        items: list[SceneVaultItem] = list(self._extra_scenes)
        seen = {s.scene_id for s in items}
        doc = _active_doc(self.ctx)
        for entry in doc.substores.dispatch_state.effect_cache.entries:
            if not isinstance(entry, Mapping):
                continue
            sid = str(entry.get("id", "") or entry.get("scene_id", ""))
            if not sid or sid in seen:
                continue
            seen.add(sid)
            raw_mode = str(entry.get("trigger_mode") or entry.get("mode") or "latch").strip().lower()
            mode = raw_mode if raw_mode in ("flash", "latch", "solo") else "latch"
            fixture_ids, ch_val_pairs, channels = _resolve_entry_channels(doc, entry)
            items.append(
                SceneVaultItem(
                    scene_id=sid,
                    name=str(entry.get("name", sid)),
                    category=str(entry.get("category", "场景")),
                    trigger_mode=mode,
                    color=str(entry.get("color", BRAND_ORANGE)),
                    preset_id=str(entry.get("preset_id", "")),
                    channels=channels,
                    fixture_ids=fixture_ids,
                    channel_values=ch_val_pairs,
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
        clamped = max(0, min(100, int(percent)))
        self._master_level = clamped
        mixer = getattr(self.ctx, "mixer", None)
        if mixer is not None and hasattr(mixer, "set_grand_master"):
            mixer.set_grand_master(clamped / 100.0)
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
            active_ids = self._active_scene_ids | self._flashing_ids
            if not active and not active_ids:
                mixer.clear_layer(DmxLayerId.CLIP_PREVIEW)
            else:
                by_u: dict[int, dict[int, int]] = {}
                target_scenes = [s for s in self.all_scenes() if s.scene_id in active_ids]
                if active and not any(s.scene_id == scene.scene_id for s in target_scenes):
                    target_scenes.append(scene)
                for sc in target_scenes:
                    for uni, ch, val in sc.channels:
                        u_map = by_u.setdefault(int(uni), {})
                        u_map[int(ch)] = max(u_map.get(int(ch), 0), 0, min(255, int(val)))
                if not by_u:
                    if not active:
                        mixer.clear_layer(DmxLayerId.CLIP_PREVIEW)
                else:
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

        by_u: dict[int, dict[int, int]] = {}
        for uni, ch, val in scene.channels:
            by_u.setdefault(int(uni), {})[int(ch)] = max(0, min(255, int(val)))
        frames: list[DmxFrame] = []
        active_by_uni: dict[int, tuple[int, ...]] = {}
        for uni in sorted(by_u):
            ch_bytes, _mask = _sparse_channels_to_dmx_bytes(by_u[uni])
            frames.append(DmxFrame(universe=uni, timestamp=0.0, data=ch_bytes))
            active_by_uni[uni] = tuple(sorted(by_u[uni]))
        clip_unis = tuple(sorted(by_u)) if by_u else (universes or (1,))

        return Clip(
            id=f"clip_{uuid.uuid4().hex[:10]}",
            track_id=track_id,
            frames=tuple(frames),
            clip_universes=clip_unis,
            active_channels_by_universe=active_by_uni,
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
            sequential=ClipSequentialConfig(base_order_fixture_ids=scene.fixture_ids),
            effect=ClipEffectRef(
                preset_name=scene.preset_id or scene.name,
                is_preset_clip=opts.live,
            ),
            metadata=ClipMetadata(
                label=scene.name,
                scene_id=scene.scene_id,
            ),
        )
