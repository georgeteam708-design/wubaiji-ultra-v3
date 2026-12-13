"""Pure headless ViewModel for the Effect Browser panel (ZERO Qt imports).

Dynamically catalogs all presets from `ctx.effects` (`IEffectRegistry`, 1,060+ live
presets across 23 categories) alongside favorites, user custom presets, and
`effect_program/v3` 3–5 macros (`macro_1..macro_5`). Supports live DMX preview on
`DmxLayerId.EFFECT`, deterministic bake-to-timeline clip creation, SceneVault/Dispatch
export, and vertical-precision AI `effect_program/v3` generation via `ctx.ai`.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import msgspec

from wubaiji.application.commands import get_document_tracks, with_document_tracks
from wubaiji.domain.ai import AIModeRequest, AIPlanProposal
from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    DmxFrame,
    DmxMixRequest,
)
from wubaiji.domain.effects import (
    VALID_MACRO_KEYS,
    EffectMacroSpec,
    EffectPresetMeta,
    EffectProgramV3,
)
from wubaiji.domain.enums import DmxLayerId, MixMode, TrackKind
from wubaiji.domain.fixtures import FixtureInstance
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import (
    CustomEffectsDoc,
    DispatchDoc,
    EffectAiProgramsDoc,
    EffectBrowserDoc,
    EffectCacheDoc,
)
from wubaiji.domain.timeline import (
    Clip,
    ClipEffectRef,
    ClipMetadata,
    ClipSequentialConfig,
    ClipTiming,
    Track,
)
from wubaiji.ports.registries import EffectEvalContext

FAVORITES_CATEGORY: str = "__favorites__"
CUSTOM_CATEGORY: str = "自定义/我的效果"


@dataclass
class EffectPlaybackParams:
    """Mutable authorable parameters for active effect preview and baking."""

    speed_hz: float = 1.0
    bpm: float = 120.0
    bpm_sync: bool = False
    amplitude: float = 1.0
    phase: float = 0.0
    wings: int = 1
    block_size: int = 1
    mirror: bool = False
    reverse: bool = False
    custom_params: dict[str, Any] = field(default_factory=dict)
    macro_values: dict[str, float] = field(default_factory=dict)


class EffectBrowserViewModel:
    """Pure Python ViewModel for browsing, previewing, baking, and AI-creating effects."""

    def __init__(self, ctx: Any = None) -> None:
        self._ctx = ctx
        self._query: str = ""
        self._category: str = ""  # "" = all, FAVORITES_CATEGORY = favorites
        self._kind_filter: str | None = None
        self._selected_preset_id: str = ""
        self._selected_fixture_ids: tuple[str, ...] = ()
        self._preview_enabled: bool = False
        self._params = EffectPlaybackParams()
        self._favorites: list[str] = []
        self._custom_presets: dict[str, tuple[EffectPresetMeta, EffectProgramV3 | None]] = {}
        self._active_program_v3: EffectProgramV3 | None = None
        self._last_ai_proposal: AIPlanProposal | None = None
        self._last_ai_error: str = ""
        self._listeners: list[Callable[[], None]] = []
        self._catalog_revision = 0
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
        sel_store = getattr(self._ctx, "selection", None)
        if sel_store is not None and hasattr(sel_store, "subscribe"):
            unsub = sel_store.subscribe(self._on_selection_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def _on_session_changed(self, _doc: ProjectDocument) -> None:
        if self._in_self_commit:
            return
        self._load_from_session()
        self._notify()

    def _on_selection_changed(self, _snap: Any) -> None:
        sel_store = getattr(self._ctx, "selection", None)
        if sel_store is None:
            return
        raw_ids: Any = getattr(sel_store, "fixture_ids", None)
        if raw_ids is None:
            raw_ids = getattr(sel_store, "selected_fixture_ids", None)
        if isinstance(raw_ids, Sequence) and not isinstance(raw_ids, (str, bytes)):
            nxt = tuple(str(x) for x in raw_ids)
            if nxt != self._selected_fixture_ids:
                self._selected_fixture_ids = nxt
                self._notify()

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()

    # ── Observer & Context Helpers ───────────────────────────────────────────

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    @property
    def catalog_revision(self) -> int:
        """Include selection and filters, but keep parameter drags off the catalog path."""
        return self._catalog_revision

    def _notify(self, *, parameters_only: bool = False) -> None:
        if not parameters_only:
            self._catalog_revision += 1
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

    def _effects_registry(self) -> Any:
        return getattr(self._ctx, "effects", None)

    def _load_from_session(self) -> None:
        doc = self._document()
        self._favorites = list(doc.substores.effect_browser_state.favorites)
        self._category = doc.substores.effect_browser_state.active_category

        sel_store = getattr(self._ctx, "selection", None)
        if sel_store is not None:
            raw_ids: Any = getattr(sel_store, "fixture_ids", None)
            if raw_ids is None:
                raw_ids = getattr(sel_store, "selected_fixture_ids", None)
            if callable(raw_ids):
                raw_ids = raw_ids()
            if isinstance(raw_ids, Sequence) and not isinstance(raw_ids, (str, bytes)):
                self._selected_fixture_ids = tuple(str(x) for x in raw_ids)
        if not self._selected_fixture_ids and doc.fixtures:
            self._selected_fixture_ids = tuple(fx.id for fx in doc.fixtures)

        self._custom_presets.clear()
        for raw in doc.substores.custom_effects_data.effects:
            if not isinstance(raw, Mapping):
                continue
            pid = str(raw.get("preset_id") or raw.get("id") or "")
            if not pid:
                continue
            prog: EffectProgramV3 | None = None
            raw_prog = raw.get("effect_program_v3")
            if isinstance(raw_prog, Mapping):
                prog = EffectProgramV3.from_legacy_dict(dict(raw_prog))
            meta = EffectPresetMeta(
                preset_id=pid,
                name=str(raw.get("name") or pid),
                category=str(raw.get("category") or CUSTOM_CATEGORY),
                description=str(raw.get("description") or ""),
                kind=str(raw.get("kind") or "data"),
                channels=tuple(str(c) for c in (raw.get("channels") or ("dimmer",))),
                tags=tuple(str(t) for t in (raw.get("tags") or ("custom",))),
            )
            self._custom_presets[pid] = (meta, prog)

    # ── Catalog Browsing, Searching & Filtering ──────────────────────────────

    def all_presets(self) -> tuple[EffectPresetMeta, ...]:
        """Return all registered presets from `ctx.effects` plus user custom presets."""
        reg = self._effects_registry()
        by_id: dict[str, EffectPresetMeta] = {}
        if reg is not None and hasattr(reg, "search_presets"):
            for meta in reg.search_presets(""):
                by_id[meta.preset_id] = meta
        for pid, (meta, _prog) in self._custom_presets.items():
            by_id[pid] = meta
        return tuple(sorted(by_id.values(), key=lambda m: (m.category, m.name, m.preset_id)))

    def categories(self) -> dict[str, int]:
        """Return `{category_name: preset_count}` dynamically from catalog."""
        counts: dict[str, int] = {}
        for meta in self.all_presets():
            counts[meta.category] = counts.get(meta.category, 0) + 1
        return counts

    def query(self) -> str:
        return self._query

    def category(self) -> str:
        return self._category

    def set_search(
        self,
        *,
        query: str | None = None,
        category: str | None = None,
        kind: str | None = None,
    ) -> None:
        if query is not None:
            self._query = query
        if category is not None:
            self._category = category
        self._kind_filter = kind if kind is not None else self._kind_filter
        self._notify()

    def filtered_presets(self) -> tuple[EffectPresetMeta, ...]:
        q = self._query.strip().lower()
        fav_set = set(self._favorites)
        out: list[EffectPresetMeta] = []

        # Use registry search directly when category/kind/query match, then merge custom presets
        for meta in self.all_presets():
            if self._kind_filter and meta.kind != self._kind_filter:
                continue
            if self._category == FAVORITES_CATEGORY:
                if meta.preset_id not in fav_set:
                    continue
            elif self._category and meta.category != self._category:
                continue
            if q and (
                q not in meta.preset_id.lower()
                and q not in meta.name.lower()
                and q not in meta.description.lower()
                and q not in meta.category.lower()
                and not any(q in t.lower() for t in meta.tags)
            ):
                continue
            out.append(meta)
        return tuple(out)

    # ── Favorites ────────────────────────────────────────────────────────────

    def favorites(self) -> tuple[str, ...]:
        return tuple(self._favorites)

    def is_favorite(self, preset_id: str) -> bool:
        return preset_id in self._favorites

    def toggle_favorite(self, preset_id: str) -> bool:
        if preset_id in self._favorites:
            self._favorites.remove(preset_id)
            fav = False
        else:
            self._favorites.append(preset_id)
            fav = True
        doc = self._document()
        eb_doc = EffectBrowserDoc(
            favorites=tuple(self._favorites),
            recent_ids=doc.substores.effect_browser_state.recent_ids,
            active_category=self._category,
            extra=dict(doc.substores.effect_browser_state.extra),
        )
        new_sub = msgspec.structs.replace(doc.substores, effect_browser_state=eb_doc)
        self._commit_document(msgspec.structs.replace(doc, substores=new_sub), label="Toggle Effect Favorite")
        self._notify()
        return fav

    # ── Active Preset, Params & EffectProgramV3 Macros ───────────────────────

    def selected_preset_id(self) -> str:
        return self._selected_preset_id

    def selected_preset(self) -> EffectPresetMeta | None:
        if not self._selected_preset_id:
            return None
        if self._selected_preset_id in self._custom_presets:
            return self._custom_presets[self._selected_preset_id][0]
        reg = self._effects_registry()
        if reg is not None and hasattr(reg, "get_preset"):
            return reg.get_preset(self._selected_preset_id)
        return None

    def params(self) -> EffectPlaybackParams:
        return self._params

    def active_program_v3(self) -> EffectProgramV3 | None:
        return self._active_program_v3

    def select_preset(self, preset_id: str) -> EffectPresetMeta | None:
        self._selected_preset_id = preset_id
        meta = self.selected_preset()
        custom_defaults: dict[str, Any] = {}
        if meta is not None:
            for p in meta.params:
                key = str(p.get("key") or "")
                if key:
                    custom_defaults[key] = p.get("default", 0.0)
        self._params.custom_params = custom_defaults

        # Load associated EffectProgramV3 if custom preset has one
        if preset_id in self._custom_presets and self._custom_presets[preset_id][1] is not None:
            self.set_active_program_v3(self._custom_presets[preset_id][1])
        else:
            self._active_program_v3 = None
            self._params.macro_values.clear()
        self._notify()
        return meta

    def set_active_program_v3(self, program: EffectProgramV3 | None) -> None:
        self._active_program_v3 = program
        if program is not None:
            self._params.macro_values = {
                m.key: float(m.default_value) for m in program.macros if m.key in VALID_MACRO_KEYS
            }
        else:
            self._params.macro_values.clear()
        self._notify()

    def update_params(
        self,
        *,
        speed_hz: float | None = None,
        bpm: float | None = None,
        bpm_sync: bool | None = None,
        amplitude: float | None = None,
        phase: float | None = None,
        wings: int | None = None,
        block_size: int | None = None,
        mirror: bool | None = None,
        reverse: bool | None = None,
    ) -> None:
        if speed_hz is not None:
            self._params.speed_hz = max(0.01, min(32.0, float(speed_hz)))
        if bpm is not None:
            self._params.bpm = max(20.0, min(320.0, float(bpm)))
        if bpm_sync is not None:
            self._params.bpm_sync = bool(bpm_sync)
        if amplitude is not None:
            self._params.amplitude = max(0.0, min(2.0, float(amplitude)))
        if phase is not None:
            self._params.phase = float(phase)
        if wings is not None:
            self._params.wings = max(1, int(wings))
        if block_size is not None:
            self._params.block_size = max(1, int(block_size))
        if mirror is not None:
            self._params.mirror = bool(mirror)
        if reverse is not None:
            self._params.reverse = bool(reverse)
        self._notify(parameters_only=True)

    def set_custom_param(self, key: str, value: Any) -> None:
        self._params.custom_params[key] = value
        self._notify(parameters_only=True)

    def set_macro_value(self, macro_key: str, value: float) -> None:
        if macro_key not in VALID_MACRO_KEYS:
            raise ValueError(f"Invalid macro key: {macro_key!r}")
        if self._active_program_v3 is not None:
            spec: EffectMacroSpec | None = next(
                (m for m in self._active_program_v3.macros if m.key == macro_key),
                None,
            )
            if spec is not None:
                value = max(spec.min_value, min(spec.max_value, float(value)))
        self._params.macro_values[macro_key] = float(value)
        self._notify(parameters_only=True)

    # ── Selected Fixtures & Live Preview (DmxLayerId.EFFECT) ─────────────────

    def set_selected_fixtures(self, fixture_ids: Sequence[str]) -> None:
        self._selected_fixture_ids = tuple(str(fid) for fid in fixture_ids)
        self._notify()

    def _target_fixtures(self) -> tuple[FixtureInstance, ...]:
        doc = self._document()
        if not self._selected_fixture_ids:
            return doc.fixtures
        by_id = {fx.id: fx for fx in doc.fixtures}
        return tuple(by_id[fid] for fid in self._selected_fixture_ids if fid in by_id)

    def is_preview_enabled(self) -> bool:
        return self._preview_enabled

    def set_preview_enabled(self, enabled: bool) -> None:
        self._preview_enabled = bool(enabled)
        if not self._preview_enabled:
            mixer = getattr(self._ctx, "mixer", None)
            if mixer is not None and hasattr(mixer, "clear_layer"):
                mixer.clear_layer(DmxLayerId.EFFECT)
        else:
            self.tick_preview(0.0)
        self._notify()

    def _build_eval_context(self, time_s: float) -> EffectEvalContext:
        eff_speed = (self._params.bpm / 60.0) if self._params.bpm_sync else self._params.speed_hz
        phase = (float(time_s) * eff_speed + self._params.phase) % 1.0
        merged_params: dict[str, Any] = {
            **self._params.custom_params,
            **self._params.macro_values,
            "amplitude": self._params.amplitude,
            "wings": self._params.wings,
            "block_size": self._params.block_size,
            "wing_mirror": self._params.mirror,
            "wing_reverse": self._params.reverse,
        }
        return EffectEvalContext(
            phase=phase,
            time_seconds=float(time_s),
            bpm=self._params.bpm,
            params=merged_params,
        )

    def evaluate_fixture_values(self, time_s: float) -> Mapping[str, Mapping[str, int]]:
        fixtures = self._target_fixtures()
        if not fixtures or not self._selected_preset_id:
            return {}
        reg = self._effects_registry()
        eval_ctx = self._build_eval_context(time_s)
        if reg is not None and hasattr(reg, "get_preset") and reg.get_preset(self._selected_preset_id) is not None:
            if hasattr(reg, "get_plugin_for_preset"):
                plugin = reg.get_plugin_for_preset(self._selected_preset_id)
                if plugin is not None and hasattr(plugin, "evaluate"):
                    return plugin.evaluate(self._selected_preset_id, eval_ctx, fixtures)
            if hasattr(reg, "evaluate_preset"):
                return reg.evaluate_preset(self._selected_preset_id, eval_ctx, fixtures)
        return {}

    def _encode_universes(self, fx_values: Mapping[str, Mapping[str, int]]) -> dict[int, tuple[bytes, bytes]]:
        doc = self._document()
        fixtures = {fx.id: fx for fx in doc.fixtures}
        profiles = {fp.id: fp for fp in doc.fixture_profiles}
        bufs: dict[int, bytearray] = {}
        masks: dict[int, bytearray] = {}

        for fid, ch_vals in fx_values.items():
            fx = fixtures.get(fid)
            prof = profiles.get(fx.def_id) if fx is not None else None
            if fx is None or prof is None:
                continue
            offsets = {cd.channel_code: cd.offset for cd in prof.build_channel_defs()}
            buf = bufs.setdefault(fx.universe, bytearray(DMX_CHANNELS_PER_UNIVERSE))
            mask = masks.setdefault(fx.universe, bytearray(DMX_CHANNELS_PER_UNIVERSE))
            for ch_code, val in ch_vals.items():
                off = offsets.get(ch_code)
                if off is None:
                    continue
                idx = (fx.start_channel - 1) + off
                if 0 <= idx < DMX_CHANNELS_PER_UNIVERSE:
                    buf[idx] = max(0, min(255, int(val)))
                    mask[idx] = 1
        return {u: (bytes(buf), bytes(masks[u])) for u, buf in bufs.items()}

    def tick_preview(self, time_s: float) -> None:
        if not self._preview_enabled:
            return
        mixer = getattr(self._ctx, "mixer", None)
        if mixer is None:
            return
        fx_vals = self.evaluate_fixture_values(time_s)
        for uni, (data, mask) in self._encode_universes(fx_vals).items():
            mixer.submit_layer(
                DmxMixRequest(
                    layer=DmxLayerId.EFFECT,
                    universe=uni,
                    channels=data,
                    active_mask=mask,
                    mix_mode=MixMode.DIRECT,
                    source_id=f"effect_preview:{self._selected_preset_id}",
                )
            )

    # ── Bake to Timeline Clip & Save to SceneVault/Dispatch ──────────────────

    def bake_to_timeline(
        self,
        *,
        track_id: str | None = None,
        start_time: float = 0.0,
        duration: float = 4.0,
        sample_rate_hz: float = 40.0,
    ) -> Clip | None:
        """Bake selected effect preset into a `Clip` and commit to `ProjectDocument`."""
        meta = self.selected_preset()
        if meta is None and self._active_program_v3 is None:
            return None

        dur = max(0.2, float(duration))
        rate = max(1.0, float(sample_rate_hz))
        step_count = max(1, round(dur * rate))
        frames: list[DmxFrame] = []
        universes_seen: set[int] = set()

        for step in range(step_count):
            t_rel = step / rate
            fx_vals = self.evaluate_fixture_values(t_rel)
            for uni, (data, _mask) in self._encode_universes(fx_vals).items():
                universes_seen.add(uni)
                frames.append(DmxFrame(universe=uni, timestamp=t_rel, data=data))

        doc = self._document()
        existing_tracks = get_document_tracks(doc)
        target_track_id = track_id or (existing_tracks[0].id if existing_tracks else f"trk_{uuid.uuid4().hex[:8]}")
        v3_name = self._active_program_v3.name if self._active_program_v3 else "Effect"
        clip_name = meta.name if meta is not None else v3_name
        clip = Clip(
            id=f"clip_{uuid.uuid4().hex[:8]}",
            track_id=target_track_id,
            frames=tuple(frames),
            clip_universes=tuple(sorted(universes_seen)) or (1,),
            timing=ClipTiming(start_time=max(0.0, float(start_time)), duration=dur, source_duration=dur),
            sequential=ClipSequentialConfig(
                fade_groups=self._params.wings,
                fade_group_mirror=self._params.mirror,
                base_order_fixture_ids=self._selected_fixture_ids,
            ),
            effect=ClipEffectRef(
                preset_name=meta.preset_id if meta is not None else clip_name,
                is_preset_clip=True,
                effect_program_v3=self._active_program_v3,
                macro_values=dict(self._params.macro_values),
            ),
            metadata=ClipMetadata(label=clip_name),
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
                    name="Effect Track",
                    kind=TrackKind.DMX,
                    universes=clip.clip_universes,
                    clips=(clip,),
                )
            )

        self._commit_document(
            with_document_tracks(doc, tracks),
            label=f"Bake Effect {clip_name} to Timeline",
        )
        self._notify()
        return clip

    def save_to_scene_vault(self, *, name: str = "") -> dict[str, Any] | None:
        """Save active effect preset & params into `DispatchDoc.effect_cache` (SceneVault)."""
        meta = self.selected_preset()
        if meta is None and self._active_program_v3 is None:
            return None
        doc = self._document()
        entry_id = f"vault_{uuid.uuid4().hex[:8]}"
        entry: dict[str, Any] = {
            "id": entry_id,
            "name": name.strip() or (meta.name if meta is not None else self._active_program_v3.name),  # type: ignore[union-attr]
            "source_panel": "effects",
            "preset_id": meta.preset_id if meta is not None else "",
            "fixture_ids": list(self._selected_fixture_ids),
            "params": {
                "speed_hz": self._params.speed_hz,
                "bpm": self._params.bpm,
                "bpm_sync": self._params.bpm_sync,
                "amplitude": self._params.amplitude,
                "phase": self._params.phase,
                "wings": self._params.wings,
                "block_size": self._params.block_size,
                "mirror": self._params.mirror,
                "reverse": self._params.reverse,
                "custom_params": dict(self._params.custom_params),
                "macro_values": dict(self._params.macro_values),
            },
        }
        if self._active_program_v3 is not None:
            entry["effect_program_v3"] = self._active_program_v3.to_legacy_dict()

        cur_cache = doc.substores.dispatch_state.effect_cache
        new_cache = EffectCacheDoc(
            entries=(*cur_cache.entries, entry),
            active_ids=cur_cache.active_ids,
            extra=dict(cur_cache.extra),
        )
        new_dispatch: DispatchDoc = msgspec.structs.replace(
            doc.substores.dispatch_state,
            effect_cache=new_cache,
        )
        new_sub = msgspec.structs.replace(doc.substores, dispatch_state=new_dispatch)
        self._commit_document(
            msgspec.structs.replace(doc, substores=new_sub),
            label=f"Save {entry['name']} to SceneVault",
        )
        self._notify()
        return entry

    def save_custom_preset(self, program: EffectProgramV3, *, preset_id: str | None = None) -> EffectPresetMeta:
        pid = preset_id or f"custom_{uuid.uuid4().hex[:8]}"
        channels = tuple(program.outputs.keys()) or ("dimmer",)
        meta = EffectPresetMeta(
            preset_id=pid,
            name=program.name or pid,
            category=CUSTOM_CATEGORY,
            description=program.intent or "Custom EffectProgramV3",
            kind="data",
            channels=channels,
            tags=program.tags or ("custom", "v3"),
        )
        self._custom_presets[pid] = (meta, program)

        doc = self._document()
        custom_entry = {
            "preset_id": pid,
            "name": meta.name,
            "category": meta.category,
            "description": meta.description,
            "kind": meta.kind,
            "channels": list(meta.channels),
            "tags": list(meta.tags),
            "effect_program_v3": program.to_legacy_dict(),
        }
        existing = [
            row
            for row in doc.substores.custom_effects_data.effects
            if not (isinstance(row, Mapping) and str(row.get("preset_id") or "") == pid)
        ]
        new_custom = CustomEffectsDoc(
            effects=(*existing, custom_entry),
            extra=dict(doc.substores.custom_effects_data.extra),
        )
        ai_progs = dict(doc.substores.effect_ai_programs.programs)
        ai_progs[pid] = program.to_legacy_dict()
        new_ai = EffectAiProgramsDoc(
            programs=ai_progs,
            extra=dict(doc.substores.effect_ai_programs.extra),
        )
        new_sub = msgspec.structs.replace(
            doc.substores,
            custom_effects_data=new_custom,
            effect_ai_programs=new_ai,
        )
        self._commit_document(msgspec.structs.replace(doc, substores=new_sub), label=f"Save Custom Effect {meta.name}")
        self._selected_preset_id = pid
        self.set_active_program_v3(program)
        return meta

    # ── Vertical-Precision AI Effect Bar (NO one-click full-song!) ───────────

    def last_ai_proposal(self) -> AIPlanProposal | None:
        return self._last_ai_proposal

    def last_ai_error(self) -> str:
        return self._last_ai_error

    def generate_ai_effect_v3(self, prompt: str) -> AIPlanProposal | None:
        """Request a single vertical-precision `effect_program/v3` proposal via `ctx.ai`."""
        text = prompt.strip()
        if not text:
            self._last_ai_error = "请输入效果描述"
            self._notify()
            return None

        ai_svc = getattr(self._ctx, "ai", None)
        if ai_svc is None or not hasattr(ai_svc, "run_mode"):
            self._last_ai_error = "AI 服务不可用"
            self._notify()
            return None

        doc = self._document()
        req = AIModeRequest(
            request_id=f"fxv3_{uuid.uuid4().hex[:8]}",
            mode_id="effect_v3_create",
            prompt=text,
            target_fixture_ids=self._selected_fixture_ids,
            project_revision=doc.revision,
            grammar_id="effect_program_v3",
        )
        proposal: AIPlanProposal = ai_svc.run_mode(req, doc)
        self._last_ai_proposal = proposal
        self._last_ai_error = ""
        if proposal.effect_program is not None:
            self.set_active_program_v3(proposal.effect_program)
        else:
            self._notify()
        return proposal
