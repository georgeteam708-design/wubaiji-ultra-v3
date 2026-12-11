"""Pure headless ViewModel for Live Console Dispatch (ZERO Qt imports).

Manages SceneVault / cue buttons with flash/latch/solo-group trigger semantics,
deterministic Chase Runner state (BPM, direction, crossfade, tap tempo),
read-only `EffectStateProjection` live monitor feedback, and drag-to-timeline
clip payload generation.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

import msgspec

from wubaiji.application.commands import get_document_tracks, with_document_tracks
from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    DmxMixRequest,
    DmxUniverseFrame,
)
from wubaiji.domain.enums import DmxLayerId, MixMode, TrackKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import DispatchDoc, EffectCacheDoc
from wubaiji.domain.timeline import Clip, ClipMetadata, ClipTiming, Track
from wubaiji.ui.theme.tokens import BRAND_ORANGE_TEXT

CHASE_DIRECTIONS: Final[tuple[str, ...]] = ("forward", "reverse", "pingpong", "random")
TRIGGER_MODES: Final[tuple[str, ...]] = ("latch", "flash", "solo")
CORNER_KEYS: Final[tuple[str, ...]] = ("tl", "tr", "bl", "br")
CORNER_LABELS: Final[dict[str, str]] = {
    "tl": "左上 A",
    "tr": "右上 B",
    "bl": "左下 C",
    "br": "右下 D",
}


def bilinear_corner_weights(
    nx: float,
    ny: float,
    occupied: set[str] | frozenset[str] | None = None,
) -> dict[str, float]:
    """Compute normalized bilinear weights `(w_tl, w_tr, w_bl, w_br)` summing to `1.0`."""
    u = max(0.0, min(1.0, float(nx)))
    v = max(0.0, min(1.0, float(ny)))
    raw = {
        "tl": (1.0 - u) * (1.0 - v),
        "tr": u * (1.0 - v),
        "bl": (1.0 - u) * v,
        "br": u * v,
    }
    active = set(occupied) if occupied is not None else set(CORNER_KEYS)
    filtered = {k: raw[k] for k in CORNER_KEYS if k in active}
    if not filtered:
        return {}
    total = sum(filtered.values())
    if total <= 1e-9:
        even = 1.0 / float(len(filtered))
        return dict.fromkeys(filtered, even)
    return {k: val / total for k, val in filtered.items()}


def _blend_scene_id(scene: Any) -> str:
    if isinstance(scene, Mapping):
        return str(scene.get("id") or scene.get("scene_id") or "")
    return str(getattr(scene, "scene_id", None) or getattr(scene, "id", "") or "")


def _blend_scene_entries(scene: Any) -> list[dict[str, Any]]:
    raw = (
        scene.get("entries") or scene.get("nodes") or ()
        if isinstance(scene, Mapping)
        else getattr(scene, "entries", None) or getattr(scene, "nodes", None) or ()
    )
    return [dict(item) for item in raw if isinstance(item, Mapping)]


def _blend_scene_channels(scene: Any) -> Mapping[str, Any]:
    if isinstance(scene, Mapping):
        chs = scene.get("channel_values")
        return chs if isinstance(chs, Mapping) else {}
    chs = getattr(scene, "channel_values", None)
    return chs if isinstance(chs, Mapping) else {}


def _blend_scene_fixtures(scene: Any) -> tuple[str, ...]:
    raw = scene.get("fixture_ids") if isinstance(scene, Mapping) else getattr(scene, "fixture_ids", None)
    return tuple(str(fid) for fid in (raw or ()) if fid)


def blend_scene_corners(corners: Mapping[str, Any], nx: float, ny: float) -> dict[str, Any]:
    """Smoothly blend 1..4 assigned Dispatch/spatial scenes via bilinear corner interpolation."""
    present = {k: v for k, v in (corners or {}).items() if k in CORNER_KEYS and v is not None}
    if not present:
        return {
            "weights": {},
            "blended_channels": {},
            "blended_params": {},
            "spatial_motion": [],
            "fixture_ids": [],
            "source_scene_ids": [],
            "puck": (round(max(0.0, min(1.0, float(nx))), 4), round(max(0.0, min(1.0, float(ny))), 4)),
            "dmx_write": False,
        }
    weights = bilinear_corner_weights(nx, ny, occupied=set(present.keys()))
    blended_params: dict[str, float] = {}
    blended_channels_f: dict[str, float] = {}
    spatial_layers: list[dict[str, Any]] = []
    fixture_ids: list[str] = []

    for slot, scene in present.items():
        w = weights.get(slot, 0.0)
        fixture_ids.extend(_blend_scene_fixtures(scene))
        for ch_code, val in _blend_scene_channels(scene).items():
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                blended_channels_f[str(ch_code)] = blended_channels_f.get(str(ch_code), 0.0) + float(val) * w
        for entry in _blend_scene_entries(scene):
            node = entry.get("node") or {}
            state = entry.get("state") or {}
            if isinstance(node, Mapping):
                fixture_ids.extend(str(fid) for fid in (node.get("fixture_ids") or ()) if fid)
                if str(node.get("panel") or "") == "spatial_motion" and isinstance(state, Mapping):
                    spatial_layers.append({"scene_id": _blend_scene_id(scene), "weight": w, "state": dict(state)})
            if isinstance(state, Mapping):
                for key, val in state.items():
                    if isinstance(val, (int, float)) and not isinstance(val, bool):
                        blended_params[str(key)] = blended_params.get(str(key), 0.0) + float(val) * w

    blended_channels = {k: max(0, min(255, round(v))) for k, v in blended_channels_f.items()}
    return {
        "weights": weights,
        "blended_channels": blended_channels,
        "blended_params": {k: round(v, 4) for k, v in blended_params.items()},
        "spatial_motion": spatial_layers,
        "fixture_ids": list(dict.fromkeys(fixture_ids)),
        "source_scene_ids": [_blend_scene_id(s) for s in present.values()],
        "puck": (round(max(0.0, min(1.0, float(nx))), 4), round(max(0.0, min(1.0, float(ny))), 4)),
        "dmx_write": False,
    }


@dataclass
class DispatchSceneItem:
    """One SceneVault / cue slot in the Dispatch grid."""

    scene_id: str
    name: str
    color: str = BRAND_ORANGE_TEXT
    trigger_mode: str = "latch"  # latch | flash | solo
    solo_group: str = "default"
    preset_id: str = ""
    fixture_ids: tuple[str, ...] = ()
    channel_values: dict[str, int] = field(default_factory=dict)  # {channel_code: 0..255}
    duration_s: float = 4.0
    active: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.scene_id,
            "name": self.name,
            "color": self.color,
            "trigger_mode": self.trigger_mode,
            "solo_group": self.solo_group,
            "preset_id": self.preset_id,
            "fixture_ids": list(self.fixture_ids),
            "channel_values": dict(self.channel_values),
            "duration_s": float(self.duration_s),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> DispatchSceneItem:
        raw_chs = raw.get("channel_values")
        chs = {str(k): max(0, min(255, int(v))) for k, v in raw_chs.items()} if isinstance(raw_chs, Mapping) else {}
        mode = str(raw.get("trigger_mode") or "latch")
        if mode not in TRIGGER_MODES:
            mode = "latch"
        return cls(
            scene_id=str(raw.get("id") or uuid.uuid4().hex[:8]),
            name=str(raw.get("name") or "Scene"),
            color=str(raw.get("color") or BRAND_ORANGE_TEXT),
            trigger_mode=mode,
            solo_group=str(raw.get("solo_group") or "default"),
            preset_id=str(raw.get("preset_id") or ""),
            fixture_ids=tuple(str(fid) for fid in (raw.get("fixture_ids") or ())),
            channel_values=chs,
            duration_s=max(0.25, float(raw.get("duration_s", 4.0) or 4.0)),
        )


@dataclass
class ChaseRunnerState:
    """Deterministic Chase Runner configuration and playback cursor."""

    steps: tuple[str, ...] = ()
    bpm: float = 120.0
    direction: str = "forward"  # forward | reverse | pingpong | random
    crossfade: float = 0.0  # 0.0 .. 1.0
    running: bool = False
    current_step_index: int = 0
    pingpong_dir: int = 1
    active_scene_id: str = ""
    tick_count: int = 0


@dataclass(frozen=True)
class EffectStateProjectionRow:
    """Read-only live feedback row describing one active channel output."""

    fixture_id: str
    fixture_name: str
    universe: int
    dmx_address: int
    channel_code: str
    value: int
    percent: float
    source_layer: str


@dataclass(frozen=True)
class EffectStateProjection:
    """Read-only snapshot projection of live active DMX state across monitored universes."""

    rows: tuple[EffectStateProjectionRow, ...] = ()
    active_scene_ids: tuple[str, ...] = ()
    total_active_channels: int = 0


class DispatchViewModel:
    """Pure Python ViewModel for Live Console Dispatch (scenes, chase, projection, drag-to-timeline)."""

    def __init__(self, ctx: Any = None) -> None:
        self._ctx = ctx
        self._scenes: dict[str, DispatchSceneItem] = {}
        self._chase = ChaseRunnerState()
        self._tap_timestamps: list[float] = []
        self._projection = EffectStateProjection()
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._in_self_commit: bool = False

        self._load_from_session()
        self._bind_session()

    def _bind_session(self) -> None:
        sess = self._session()
        if sess is not None and hasattr(sess, "subscribe_changes"):
            unsub = sess.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def _on_session_changed(self, _doc: ProjectDocument) -> None:
        if self._in_self_commit:
            return
        self._load_from_session()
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
        for fn in list(self._listeners):
            fn()

    def _session(self) -> Any:
        return getattr(self._ctx, "session", None)

    def _document(self) -> ProjectDocument:
        sess = self._session()
        if sess is not None and hasattr(sess, "document"):
            return sess.document
        return ProjectDocument()

    def _commit_document(self, doc: ProjectDocument, *, label: str) -> None:
        sess = self._session()
        if sess is not None and hasattr(sess, "replace_document"):
            self._in_self_commit = True
            try:
                sess.replace_document(doc, label=label, record_undo=True)
            finally:
                self._in_self_commit = False

    def _clock_s(self) -> float:
        clk = getattr(self._ctx, "clock", None)
        if clk is not None and hasattr(clk, "monotonic_s"):
            return float(clk.monotonic_s())
        return 0.0

    def _load_from_session(self) -> None:
        doc = self._document()
        cache = doc.substores.dispatch_state.effect_cache
        active_set = set(cache.active_ids)
        self._scenes.clear()
        for raw in cache.entries:
            if isinstance(raw, Mapping):
                item = DispatchSceneItem.from_dict(raw)
                item.active = item.scene_id in active_set
                self._scenes[item.scene_id] = item
        self.refresh_projection()

    def _persist_dispatch(self, *, label: str) -> None:
        doc = self._document()
        active_ids = tuple(s.scene_id for s in self._scenes.values() if s.active)
        cache = EffectCacheDoc(
            entries=tuple(s.to_dict() for s in self._scenes.values()),
            active_ids=active_ids,
            extra=dict(doc.substores.dispatch_state.effect_cache.extra),
        )
        disp = DispatchDoc(
            effect_cache=cache,
            scene_grid=dict(doc.substores.dispatch_state.scene_grid),
            trigger_keys=dict(doc.substores.dispatch_state.trigger_keys),
            extra=dict(doc.substores.dispatch_state.extra),
        )
        sub = msgspec.structs.replace(doc.substores, dispatch_state=disp)
        self._commit_document(msgspec.structs.replace(doc, substores=sub), label=label)

    # ── Scene Vault / Cue Buttons (Latch / Flash / Solo) ─────────────────────

    def scenes(self) -> tuple[DispatchSceneItem, ...]:
        return tuple(self._scenes.values())

    def get_scene(self, scene_id: str) -> DispatchSceneItem | None:
        return self._scenes.get(scene_id)

    def _capture_live_channels(self) -> tuple[tuple[str, ...], dict[str, int]]:
        mixer = getattr(self._ctx, "mixer", None)
        doc = self._document()
        if mixer is None or not hasattr(mixer, "mix_universe") or not doc.fixtures:
            return ((), {})
        sel = getattr(self._ctx, "selection", None)
        raw_fids = getattr(sel, "fixture_ids", None) if sel is not None else None
        if raw_fids is None and sel is not None and hasattr(sel, "snapshot"):
            snap = sel.snapshot()
            raw_fids = getattr(snap, "fixture_ids", ())
        fixtures = {fx.id: fx for fx in doc.fixtures}
        profiles = {fp.id: fp for fp in doc.fixture_profiles}
        target_fids = tuple(str(fid) for fid in (raw_fids or ()) if str(fid) in fixtures) or tuple(fixtures.keys())
        uni_frames: dict[int, bytes] = {}
        captured: dict[str, int] = {}
        for fid in target_fids:
            fx = fixtures.get(fid)
            prof = profiles.get(fx.def_id) if fx is not None else None
            if fx is None or prof is None:
                continue
            channels = uni_frames.get(fx.universe)
            if channels is None:
                channels = mixer.mix_universe(fx.universe).channels
                uni_frames[fx.universe] = channels
            for cd in prof.build_channel_defs():
                idx = (fx.start_channel - 1) + cd.offset
                if 0 <= idx < len(channels) and channels[idx] > 0:
                    captured[cd.channel_code] = max(captured.get(cd.channel_code, 0), int(channels[idx]))
        return (target_fids if captured else (), captured)

    def add_scene(
        self,
        name: str,
        *,
        trigger_mode: str = "latch",
        solo_group: str = "default",
        color: str = BRAND_ORANGE_TEXT,
        fixture_ids: tuple[str, ...] = (),
        channel_values: Mapping[str, int] | None = None,
        duration_s: float = 4.0,
        capture_live: bool = False,
    ) -> DispatchSceneItem:
        mode = trigger_mode if trigger_mode in TRIGGER_MODES else "latch"
        fids = fixture_ids
        ch_vals = channel_values
        if ch_vals is None and capture_live:
            live_fids, live_chs = self._capture_live_channels()
            ch_vals = live_chs
            if not fids:
                fids = live_fids
        item = DispatchSceneItem(
            scene_id=f"scene_{uuid.uuid4().hex[:8]}",
            name=name.strip() or f"Scene {len(self._scenes) + 1}",
            color=color,
            trigger_mode=mode,
            solo_group=solo_group or "default",
            fixture_ids=fids,
            channel_values={str(k): max(0, min(255, int(v))) for k, v in (ch_vals or {}).items()},
            duration_s=max(0.25, float(duration_s)),
        )
        self._scenes[item.scene_id] = item
        self._persist_dispatch(label=f"Add Dispatch Scene {item.name}")
        self._notify()
        return item

    def set_scene_trigger_mode(self, scene_id: str, trigger_mode: str, *, solo_group: str | None = None) -> bool:
        item = self._scenes.get(scene_id)
        if item is None or trigger_mode not in TRIGGER_MODES:
            return False
        item.trigger_mode = trigger_mode
        if solo_group is not None:
            item.solo_group = solo_group or "default"
        self._persist_dispatch(label=f"Set Scene Mode {item.name}")
        self._notify()
        return True

    def delete_scene(self, scene_id: str) -> bool:
        removed = self._scenes.pop(scene_id, None)
        if removed is None:
            return False
        if scene_id in self._chase.steps:
            self._chase.steps = tuple(s for s in self._chase.steps if s != scene_id and s in self._scenes)
        if self._chase.active_scene_id == scene_id:
            self._chase.active_scene_id = ""
        if not self._scenes or not self._chase.steps:
            self._chase.running = False
            self._chase.active_scene_id = ""
        self._push_active_scenes_dmx()
        self._persist_dispatch(label=f"Delete Dispatch Scene {removed.name}")
        self.refresh_projection()
        self._notify()
        return True

    def activate_scene(self, scene_id: str) -> bool:
        item = self._scenes.get(scene_id)
        if item is None:
            return False
        if item.trigger_mode == "solo":
            for other in self._scenes.values():
                if other.scene_id != scene_id and other.trigger_mode == "solo" and other.solo_group == item.solo_group:
                    other.active = False
        item.active = True
        self._push_active_scenes_dmx()
        self.refresh_projection()
        self._notify()
        return True

    def deactivate_scene(self, scene_id: str) -> bool:
        item = self._scenes.get(scene_id)
        if item is None:
            return False
        item.active = False
        self._push_active_scenes_dmx()
        self.refresh_projection()
        self._notify()
        return True

    def toggle_scene(self, scene_id: str) -> bool:
        """Toggle latch/solo scene on or off."""
        item = self._scenes.get(scene_id)
        if item is None:
            return False
        if item.active:
            return self.deactivate_scene(scene_id)
        return self.activate_scene(scene_id)

    def press_scene(self, scene_id: str) -> bool:
        """Mouse-down handler: flash activates immediately; latch/solo toggles."""
        item = self._scenes.get(scene_id)
        if item is None:
            return False
        if item.trigger_mode == "flash":
            return self.activate_scene(scene_id)
        return self.toggle_scene(scene_id)

    def release_scene(self, scene_id: str) -> bool:
        """Mouse-up handler: flash releases on mouse-up."""
        item = self._scenes.get(scene_id)
        if item is None or item.trigger_mode != "flash":
            return False
        return self.deactivate_scene(scene_id)

    def grand_master_percent(self) -> int:
        mixer = getattr(self._ctx, "mixer", None)
        if mixer is not None and hasattr(mixer, "grand_master"):
            return max(0, min(100, round(float(mixer.grand_master()) * 100.0)))
        return 100

    def set_grand_master_percent(self, percent: int) -> None:
        gain = max(0.0, min(1.0, float(percent) / 100.0))
        mixer = getattr(self._ctx, "mixer", None)
        if mixer is not None and hasattr(mixer, "set_grand_master"):
            mixer.set_grand_master(gain)
        self._notify()

    def release_all_scenes(self) -> None:
        for item in self._scenes.values():
            item.active = False
        mixer = getattr(self._ctx, "mixer", None)
        if mixer is not None and hasattr(mixer, "clear_layer"):
            mixer.clear_layer(DmxLayerId.EFFECT)
        self.refresh_projection()
        self._notify()

    def _push_active_scenes_dmx(self) -> None:
        mixer = getattr(self._ctx, "mixer", None)
        if mixer is None:
            return
        active_items = [s for s in self._scenes.values() if s.active]
        if not active_items:
            if hasattr(mixer, "clear_layer"):
                mixer.clear_layer(DmxLayerId.EFFECT)
            return

        doc = self._document()
        fixtures = {fx.id: fx for fx in doc.fixtures}
        profiles = {fp.id: fp for fp in doc.fixture_profiles}

        uni_bufs: dict[int, bytearray] = {}
        uni_masks: dict[int, bytearray] = {}

        for item in active_items:
            target_fids = item.fixture_ids or tuple(fixtures.keys())
            for fid in target_fids:
                fx = fixtures.get(fid)
                prof = profiles.get(fx.def_id) if fx is not None else None
                if fx is None or prof is None:
                    continue
                offsets = {cd.channel_code: cd.offset for cd in prof.build_channel_defs()}
                buf = uni_bufs.setdefault(fx.universe, bytearray(DMX_CHANNELS_PER_UNIVERSE))
                mask = uni_masks.setdefault(fx.universe, bytearray(DMX_CHANNELS_PER_UNIVERSE))
                for ch_code, val in item.channel_values.items():
                    off = offsets.get(ch_code)
                    if off is None:
                        continue
                    idx = (fx.start_channel - 1) + off
                    if 0 <= idx < DMX_CHANNELS_PER_UNIVERSE:
                        # HTP merge across concurrently latched scenes
                        buf[idx] = max(buf[idx], 0, min(255, int(val)))
                        mask[idx] = 1

        if not uni_bufs:
            if hasattr(mixer, "clear_layer"):
                mixer.clear_layer(DmxLayerId.EFFECT)
            return

        for uni, buf in uni_bufs.items():
            mixer.submit_layer(
                DmxMixRequest(
                    layer=DmxLayerId.EFFECT,
                    universe=uni,
                    channels=bytes(buf),
                    active_mask=bytes(uni_masks[uni]),
                    mix_mode=MixMode.DIRECT,
                    source_id="dispatch_scenes",
                )
            )

    # ── 4-Corner Scene Look Blend Pad Live Mixer Integration ─────────────────

    def apply_blend_preview(self, blend_payload: Mapping[str, Any]) -> bool:
        """Submit blended 4-corner DMX channel values live into `ctx.mixer` (`DmxLayerId.EFFECT`)."""
        mixer = getattr(self._ctx, "mixer", None)
        channels = blend_payload.get("blended_channels")
        if mixer is None or not isinstance(channels, Mapping) or not channels:
            return False

        doc = self._document()
        fixtures = {fx.id: fx for fx in doc.fixtures}
        profiles = {fp.id: fp for fp in doc.fixture_profiles}
        raw_fids = blend_payload.get("fixture_ids") or ()
        target_fids = tuple(str(fid) for fid in raw_fids if str(fid) in fixtures) or tuple(fixtures.keys())

        uni_bufs: dict[int, bytearray] = {}
        uni_masks: dict[int, bytearray] = {}
        for fid in target_fids:
            fx = fixtures.get(fid)
            prof = profiles.get(fx.def_id) if fx is not None else None
            if fx is None or prof is None:
                continue
            offsets = {cd.channel_code: cd.offset for cd in prof.build_channel_defs()}
            buf = uni_bufs.setdefault(fx.universe, bytearray(DMX_CHANNELS_PER_UNIVERSE))
            mask = uni_masks.setdefault(fx.universe, bytearray(DMX_CHANNELS_PER_UNIVERSE))
            for ch_code, val in channels.items():
                off = offsets.get(str(ch_code))
                if off is None:
                    continue
                idx = (fx.start_channel - 1) + off
                if 0 <= idx < DMX_CHANNELS_PER_UNIVERSE:
                    buf[idx] = max(0, min(255, round(float(val))))
                    mask[idx] = 1

        if not uni_bufs:
            return False
        for uni, buf in uni_bufs.items():
            mixer.submit_layer(
                DmxMixRequest(
                    layer=DmxLayerId.EFFECT,
                    universe=uni,
                    channels=bytes(buf),
                    active_mask=bytes(uni_masks[uni]),
                    mix_mode=MixMode.DIRECT,
                    source_id="dispatch_blend_pad",
                )
            )
        self.refresh_projection()
        self._notify()
        return True

    def clear_blend_preview(self) -> None:
        """Restore active scene output (or clear `DmxLayerId.EFFECT`) when leaving blend preview."""
        self._push_active_scenes_dmx()
        self.refresh_projection()
        self._notify()

    def capture_blend_as_scene(self, blend_payload: Mapping[str, Any], *, name: str = "") -> DispatchSceneItem:
        """Capture current 4-corner blended output as a new persisted SceneVault card."""
        raw_chs = blend_payload.get("blended_channels")
        chs = (
            {str(k): max(0, min(255, round(float(v)))) for k, v in raw_chs.items()}
            if isinstance(raw_chs, Mapping)
            else {}
        )
        raw_fids = blend_payload.get("fixture_ids") or ()
        fids = tuple(str(fid) for fid in raw_fids if fid)
        label = name.strip() or f"混合场景 {len(self._scenes) + 1}"
        return self.add_scene(label, trigger_mode="latch", fixture_ids=fids, channel_values=chs)

    # ── Chase Runner (BPM / Direction / Crossfade / Tap) ─────────────────────

    def chase(self) -> ChaseRunnerState:
        return self._chase

    def set_chase_steps(self, scene_ids: tuple[str, ...]) -> None:
        valid = tuple(sid for sid in scene_ids if sid in self._scenes)
        self._chase.steps = valid
        self._chase.current_step_index = 0
        self._notify()

    def set_chase_params(
        self,
        *,
        bpm: float | None = None,
        direction: str | None = None,
        crossfade: float | None = None,
    ) -> None:
        if bpm is not None:
            self._chase.bpm = max(20.0, min(300.0, float(bpm)))
        if direction is not None and direction in CHASE_DIRECTIONS:
            self._chase.direction = direction
        if crossfade is not None:
            self._chase.crossfade = max(0.0, min(1.0, float(crossfade)))
        self._notify()

    def tap_tempo(self, *, timestamp_s: float | None = None) -> float:
        now = float(timestamp_s) if timestamp_s is not None else self._clock_s()
        if self._tap_timestamps and (now - self._tap_timestamps[-1]) > 3.0:
            self._tap_timestamps.clear()
        self._tap_timestamps.append(now)
        if len(self._tap_timestamps) > 6:
            self._tap_timestamps = self._tap_timestamps[-6:]
        if len(self._tap_timestamps) >= 2:
            intervals = [
                self._tap_timestamps[i + 1] - self._tap_timestamps[i]
                for i in range(len(self._tap_timestamps) - 1)
                if (self._tap_timestamps[i + 1] - self._tap_timestamps[i]) > 0.05
            ]
            if intervals:
                avg = sum(intervals) / len(intervals)
                self._chase.bpm = round(max(20.0, min(300.0, 60.0 / avg)), 2)
                self._notify()
        return self._chase.bpm

    def start_chase(self) -> bool:
        if not self._chase.steps:
            # Default to all available scenes if user didn't curate a subset
            self._chase.steps = tuple(self._scenes.keys())
        if not self._chase.steps:
            return False
        self._chase.running = True
        self._chase.current_step_index = 0 if self._chase.direction != "reverse" else len(self._chase.steps) - 1
        self._chase.pingpong_dir = 1
        self._activate_chase_step(self._chase.current_step_index)
        self._notify()
        return True

    def stop_chase(self) -> None:
        self._chase.running = False
        if self._chase.active_scene_id:
            self.deactivate_scene(self._chase.active_scene_id)
            self._chase.active_scene_id = ""
        self._notify()

    def advance_chase_step(self) -> str | None:
        steps = tuple(s for s in self._chase.steps if s in self._scenes)
        if not steps:
            self._chase.steps = ()
            self._chase.running = False
            self._chase.active_scene_id = ""
            self._notify()
            return None
        self._chase.steps = steps
        n = len(steps)
        if n == 1:
            idx = 0
        elif self._chase.direction == "reverse":
            idx = (self._chase.current_step_index - 1) % n
        elif self._chase.direction == "pingpong":
            nxt = self._chase.current_step_index + self._chase.pingpong_dir
            if nxt >= n:
                self._chase.pingpong_dir = -1
                nxt = max(0, n - 2)
            elif nxt < 0:
                self._chase.pingpong_dir = 1
                nxt = min(n - 1, 1)
            idx = nxt
        elif self._chase.direction == "random":
            digest = hashlib.sha256(f"{self._chase.tick_count}:{self._chase.current_step_index}".encode()).digest()
            idx = digest[0] % n
        else:
            idx = (self._chase.current_step_index + 1) % n

        self._chase.current_step_index = idx
        self._chase.tick_count += 1
        scene_id = self._activate_chase_step(idx)
        self._notify()
        return scene_id

    def _activate_chase_step(self, idx: int) -> str | None:
        if not (0 <= idx < len(self._chase.steps)):
            return None
        prev_id = self._chase.active_scene_id
        nxt_id = self._chase.steps[idx]
        if prev_id and prev_id != nxt_id and prev_id in self._scenes:
            self._scenes[prev_id].active = False
        self._chase.active_scene_id = nxt_id
        if nxt_id in self._scenes:
            self._scenes[nxt_id].active = True
        self._push_active_scenes_dmx()
        self.refresh_projection()
        return nxt_id

    # ── Read-Only Live EffectStateProjection Feedback ────────────────────────

    def projection(self) -> EffectStateProjection:
        return self._projection

    def refresh_projection(self) -> EffectStateProjection:
        """Compute a read-only `EffectStateProjection` from `ctx.mixer.mix_universe()`."""
        doc = self._document()
        mixer = getattr(self._ctx, "mixer", None)
        profiles = {fp.id: fp for fp in doc.fixture_profiles}

        uni_frames: dict[int, DmxUniverseFrame] = {}
        if mixer is not None and hasattr(mixer, "mix_universe"):
            universes = {fx.universe for fx in doc.fixtures} or {1}
            for uni in universes:
                uni_frames[uni] = mixer.mix_universe(uni)

        rows: list[EffectStateProjectionRow] = []
        for fx in doc.fixtures:
            prof = profiles.get(fx.def_id)
            if prof is None:
                continue
            frame = uni_frames.get(fx.universe)
            if frame is None:
                continue
            for cd in prof.build_channel_defs():
                dmx_idx = (fx.start_channel - 1) + cd.offset
                if not (0 <= dmx_idx < DMX_CHANNELS_PER_UNIVERSE):
                    continue
                val = frame.channels[dmx_idx]
                active_bit = frame.active_mask[dmx_idx] if frame.active_mask is not None else (1 if val > 0 else 0)
                if active_bit or val != cd.default_value:
                    rows.append(
                        EffectStateProjectionRow(
                            fixture_id=fx.id,
                            fixture_name=fx.name,
                            universe=fx.universe,
                            dmx_address=dmx_idx + 1,
                            channel_code=cd.channel_code,
                            value=val,
                            percent=round((val / 255.0) * 100.0, 1),
                            source_layer="live_mix",
                        )
                    )

        active_scenes = tuple(s.scene_id for s in self._scenes.values() if s.active)
        self._projection = EffectStateProjection(
            rows=tuple(rows),
            active_scene_ids=active_scenes,
            total_active_channels=len(rows),
        )
        return self._projection

    # ── Drag-to-Timeline Support ─────────────────────────────────────────────

    def build_drag_payload(self, scene_id: str) -> dict[str, Any] | None:
        item = self._scenes.get(scene_id)
        if item is None:
            return None
        return {
            "kind": "wubaiji.dispatch_scene",
            "scene_id": item.scene_id,
            "name": item.name,
            "duration_s": item.duration_s,
            "preset_id": item.preset_id,
            "fixture_ids": list(item.fixture_ids),
            "channel_values": dict(item.channel_values),
        }

    def drop_scene_to_timeline(
        self,
        scene_id: str,
        *,
        track_id: str | None = None,
        start_time: float = 0.0,
    ) -> Clip | None:
        """Create a timeline `Clip` from a Dispatch scene drop and commit to `ProjectDocument`."""
        item = self._scenes.get(scene_id)
        if item is None:
            return None
        doc = self._document()
        existing_tracks = get_document_tracks(doc)
        target_track_id = track_id or (existing_tracks[0].id if existing_tracks else f"trk_{uuid.uuid4().hex[:8]}")
        clip = Clip(
            id=f"clip_{uuid.uuid4().hex[:8]}",
            track_id=target_track_id,
            timing=ClipTiming(
                start_time=max(0.0, float(start_time)),
                duration=item.duration_s,
                source_duration=item.duration_s,
            ),
            metadata=ClipMetadata(label=item.name, scene_id=item.scene_id),
        )
        tracks = list(existing_tracks)
        placed = False
        for i, trk in enumerate(tracks):
            if trk.id == target_track_id:
                tracks[i] = msgspec.structs.replace(trk, clips=(*trk.clips, clip))
                placed = True
                break
        if not placed:
            tracks.append(
                Track(
                    id=target_track_id,
                    name="Dispatch Clips",
                    kind=TrackKind.DMX,
                    clips=(clip,),
                )
            )
        self._commit_document(
            with_document_tracks(doc, tracks),
            label=f"Drop Scene {item.name} to Timeline",
        )
        self._notify()
        return clip
