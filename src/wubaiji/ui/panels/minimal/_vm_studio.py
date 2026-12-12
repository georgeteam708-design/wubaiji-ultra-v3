"""Headless UnifiedStudioViewModel and inline AI micro-sculpt preview contracts (zero Qt)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

import msgspec

from wubaiji.application.commands import find_clip_in_tracks, get_document_tracks, with_document_tracks
from wubaiji.domain.ai import AIModeRequest
from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, DmxMixRequest
from wubaiji.domain.effects import CurveMapping, CurvePoint
from wubaiji.domain.enums import DmxLayerId
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, Track
from wubaiji.ui.theme.tokens import clamp01

from ._vm_types import (
    _active_doc,
    _commit_doc,
    _sparse_channels_to_dmx_bytes,
)

# ── 5. UnifiedStudio ViewModel (Dynamic IAIRegistry + Inline Micro-Sculpt) ───

STUDIO_MACRO_SPECS: Final[tuple[tuple[str, str], ...]] = (
    ("macro_1", "幅度"),
    ("macro_2", "速度"),
    ("macro_3", "相位 / 宽度"),
)


@dataclass(frozen=True, slots=True)
class StudioStarterPreset:
    """Offline v2 starter effect recipe selectable in UnifiedStudio."""

    name: str
    intent: str
    macros: tuple[float, float, float]
    rgb: tuple[int, int, int]
    pump: int


STUDIO_STARTERS: Final[tuple[StudioStarterPreset, ...]] = (
    StudioStarterPreset(
        "涟漪",
        "由平面中心向外传播的青蓝环形水波，宽度可调。",
        (0.65, 0.65, 0.55),
        (40, 185, 255),
        220,
    ),
    StudioStarterPreset(
        "顺序追光",
        "沿保存组的设备顺序扫过金色前锋与蓝色尾迹。",
        (0.65, 0.65, 0.35),
        (255, 165, 48),
        240,
    ),
    StudioStarterPreset(
        "螺旋",
        "围绕平面中心旋转的双臂水波，可调旋向和径向扭转。",
        (0.65, 0.40, 0.72),
        (235, 175, 115),
        210,
    ),
)


_SCULPT_BOUNDS: Final[dict[str, tuple[int, int]]] = {
    "shift_ms": (-9_999_999, 9_999_999),
    "stagger_ms": (-9_999_999, 9_999_999),
    "fade_in_ms": (0, 999_999),
    "fade_out_ms": (0, 999_999),
    "rate_cent": (10, 800),
}


def validate_micro_sculpt_payload(raw: Mapping[str, Any]) -> None:
    """Validate structured `<1.5s` micro-sculpt JSON output matching legacy strict schema."""
    expected_keys = set(_SCULPT_BOUNDS) | {"alternate", "curve"}
    if set(raw.keys()) != expected_keys:
        raise ValueError("微雕所需字段不完整")
    if type(raw["alternate"]) is not bool or raw["curve"] not in (None, "linear", "exp"):
        raise ValueError("微雕选项无效")
    for key, (low, high) in _SCULPT_BOUNDS.items():
        val = raw[key]
        if val is None and key not in ("shift_ms", "stagger_ms"):
            continue
        if type(val) is not int or not (low <= val <= high):
            raise ValueError(f"微雕数值超出范围: {key}")


@dataclass(frozen=True)
class MicroSculptPreview:
    """Non-destructive diff preview held until `Enter` commit or `Esc` revert."""

    instruction: str
    provider_id: str
    before_document: ProjectDocument
    preview_document: ProjectDocument
    affected_clip_ids: tuple[str, ...]


@dataclass(frozen=True)
class AIProviderChoice:
    """Dynamic provider entry enumerated from `IAIRegistry` (zero hardcoded binary choice)."""

    provider_id: str
    supports_grammar: bool
    available: bool


class UnifiedStudioViewModel:
    """Pure headless ViewModel for `统一效果创作台`."""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self._selected_provider_id: str = ""
        self._quick_params: dict[str, int] = {
            "dimmer": 0,
            "R": 255,
            "G": 255,
            "B": 255,
            "pump": 0,
            "motor_x": 128,
            "motor_y": 128,
        }
        self._macro_values: dict[str, float] = {
            "macro_1": 0.5,
            "macro_2": 0.5,
            "macro_3": 0.5,
        }
        self._curve: CurveMapping = CurveMapping(points=(CurvePoint(0.0, 0.0), CurvePoint(1.0, 1.0)))
        self._active_curve_key: str = "macro_1"
        self._focused_clip_id: str = ""
        self._pending_focus_request: str = ""
        self._micro_sculpt_preview: MicroSculptPreview | None = None
        self._lock_base_pose: bool = False
        self._highlight_enabled: bool = False
        self._active_starter: str = ""
        self._status_text: str = ""
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._in_self_commit: bool = False
        self._bind_session()

    def _bind_session(self) -> None:
        session = getattr(self.ctx, "session", None)
        if session is not None and hasattr(session, "subscribe_changes"):
            unsub = session.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)
        sel = getattr(self.ctx, "selection", None)
        if sel is not None and hasattr(sel, "subscribe"):
            unsub = sel.subscribe(self._on_selection_changed)
            if callable(unsub):
                self._unsubs.append(unsub)
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "subscribe"):
            for topic, handler in (
                ("minimal.radial.studio", self._on_radial_studio_event),
                ("minimal.radial.post", self._on_radial_post_event),
            ):
                unsub = events.subscribe(topic, handler)
                if callable(unsub):
                    self._unsubs.append(unsub)
        self._sync_curve_from_selection()

    def _on_selection_changed(self, _sel: Any) -> None:
        self._sync_curve_from_selection()
        self._notify()

    def _on_radial_studio_event(self, payload: Any) -> None:
        clip_id = str(payload.get("clip_id", "")) if isinstance(payload, Mapping) else ""
        if clip_id:
            self.open_clip_for_studio(clip_id, mode="studio")

    def _on_radial_post_event(self, payload: Any) -> None:
        clip_id = str(payload.get("clip_id", "")) if isinstance(payload, Mapping) else ""
        if clip_id:
            self.open_clip_for_studio(clip_id, mode="post")

    def _sync_curve_from_selection(self) -> None:
        sel_ids = self.selected_clip_ids
        if not sel_ids:
            return
        _, clip = find_clip_in_tracks(get_document_tracks(_active_doc(self.ctx)), sel_ids[0])
        if clip is None:
            return
        self._focused_clip_id = clip.id
        envs = clip.effect.macro_envelopes
        if self._active_curve_key in envs:
            self._curve = envs[self._active_curve_key]
        elif envs:
            first_key = next(iter(envs))
            self._active_curve_key = first_key
            self._curve = envs[first_key]

    def _on_session_changed(self, _doc: ProjectDocument) -> None:
        if self._in_self_commit:
            return
        self._micro_sculpt_preview = None
        self._sync_curve_from_selection()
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

    # ── Dynamic Provider Enumeration via IAIRegistry ─────────────────────────

    def _ai_registry(self) -> Any:
        reg = getattr(self.ctx, "ai_registry", None)
        if reg is not None:
            return reg
        ai = getattr(self.ctx, "ai", None)
        if ai is not None and hasattr(ai, "list_providers"):
            return ai
        return None

    def available_providers(self) -> tuple[AIProviderChoice, ...]:
        reg = self._ai_registry()
        if reg is None or not hasattr(reg, "list_providers"):
            return ()
        choices = tuple(
            AIProviderChoice(
                provider_id=str(p.provider_id),
                supports_grammar=bool(p.supports_grammar),
                available=bool(p.is_available()),
            )
            for p in reg.list_providers()
        )
        if choices and not any(c.provider_id == self._selected_provider_id for c in choices):
            self._selected_provider_id = choices[0].provider_id
        return choices

    @property
    def selected_provider_id(self) -> str:
        if not self._selected_provider_id:
            providers = self.available_providers()
            if providers:
                self._selected_provider_id = providers[0].provider_id
        return self._selected_provider_id

    def select_provider(self, provider_id: str) -> bool:
        providers = self.available_providers()
        if not any(p.provider_id == provider_id for p in providers):
            return False
        self._selected_provider_id = provider_id
        self._notify()
        return True

    # ── Live Fixture Selection, Quick Parameter Sculpt & Macros ──────────────

    @property
    def selected_fixture_ids(self) -> tuple[str, ...]:
        sel = getattr(self.ctx, "selection", None)
        raw = getattr(sel, "fixture_ids", None) if sel is not None else None
        if raw is None and sel is not None:
            raw = getattr(sel, "selected_fixture_ids", ())
        return tuple(str(f) for f in (raw or ()))

    @property
    def selected_clip_ids(self) -> tuple[str, ...]:
        sel = getattr(self.ctx, "selection", None)
        raw = getattr(sel, "clip_ids", None) if sel is not None else None
        if raw is None and sel is not None:
            raw = getattr(sel, "selected_clip_ids", ())
        return tuple(str(c) for c in (raw or ()))

    @property
    def quick_params(self) -> Mapping[str, int]:
        return dict(self._quick_params)

    @property
    def macro_values(self) -> Mapping[str, float]:
        return dict(self._macro_values)

    @property
    def status_text(self) -> str:
        return self._status_text

    @property
    def lock_base_pose(self) -> bool:
        return self._lock_base_pose

    @property
    def highlight_enabled(self) -> bool:
        return self._highlight_enabled

    @property
    def active_starter(self) -> str:
        return self._active_starter

    @property
    def envelope_curve(self) -> CurveMapping:
        return self._curve

    @property
    def active_curve_key(self) -> str:
        return self._active_curve_key

    @property
    def focused_clip_id(self) -> str:
        return self._focused_clip_id

    @property
    def pending_focus_request(self) -> str:
        return self._pending_focus_request

    def consume_focus_request(self) -> str:
        req = self._pending_focus_request
        self._pending_focus_request = ""
        return req

    def open_clip_for_studio(self, clip_id: str, *, mode: str = "studio") -> bool:
        """Bind `clip_id` into UnifiedStudio (invoked by Minimal radial `studio` / `post`)."""
        _, clip = find_clip_in_tracks(get_document_tracks(_active_doc(self.ctx)), clip_id)
        if clip is None:
            return False
        self._focused_clip_id = clip.id
        self._pending_focus_request = mode
        sel = getattr(self.ctx, "selection", None)
        if sel is not None and clip.id not in self.selected_clip_ids:
            if hasattr(sel, "set_clips"):
                sel.set_clips((clip.id,))
            elif hasattr(sel, "selected_clip_ids"):
                sel.selected_clip_ids = (clip.id,)
        for mkey, mval in clip.effect.macro_values.items():
            if mkey in self._macro_values:
                self._macro_values[mkey] = clamp01(mval)
        envs = clip.effect.macro_envelopes
        if self._active_curve_key in envs:
            self._curve = envs[self._active_curve_key]
        elif envs:
            first_key = next(iter(envs))
            self._active_curve_key = first_key
            self._curve = envs[first_key]
        label = clip.metadata.label or clip.id
        self._status_text = f"已进入片段「{label}」AI 后处理" if mode == "post" else f"已在创作台载入片段「{label}」"
        self._notify()
        return True

    def set_envelope_curve(
        self,
        curve: CurveMapping,
        *,
        macro_key: str | None = None,
        commit: bool = True,
    ) -> CurveMapping:
        """Persist edited Bezier envelope curve to selected clip(s) and live macro state."""
        key = str(macro_key or self._active_curve_key or "macro_1")
        self._active_curve_key = key
        self._curve = curve
        if key in self._macro_values:
            self._macro_values[key] = clamp01(curve.evaluate(0.5))

        sel_ids = self.selected_clip_ids
        if commit and sel_ids:
            doc = _active_doc(self.ctx)
            tracks = get_document_tracks(doc)
            sel_set = set(sel_ids)
            changed = False
            updated_tracks: list[Track] = []
            for tr in tracks:
                new_clips: list[Clip] = []
                for cl in tr.clips:
                    updated_cl = cl
                    if cl.id in sel_set:
                        new_envs = {**cl.effect.macro_envelopes, key: curve}
                        updated_cl = msgspec.structs.replace(
                            cl,
                            effect=msgspec.structs.replace(cl.effect, macro_envelopes=new_envs),
                        )
                        changed = True
                    new_clips.append(updated_cl)
                updated_tracks.append(msgspec.structs.replace(tr, clips=tuple(new_clips)))
            if changed:
                self._in_self_commit = True
                try:
                    _commit_doc(
                        self.ctx,
                        with_document_tracks(doc, updated_tracks),
                        label=f"编辑创作台轨迹曲线: {key}",
                    )
                finally:
                    self._in_self_commit = False

        self._status_text = f"轨迹包络已更新（{len(curve.points)} 控制点）"
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "publish"):
            events.publish(
                "minimal.studio.curve_changed",
                {"key": key, "point_count": len(curve.points), "clip_ids": sel_ids},
            )
        self._notify()
        return curve

    def set_lock_base_pose(self, locked: bool) -> None:
        self._lock_base_pose = bool(locked)
        self._notify()

    def apply_starter(self, name: str) -> StudioStarterPreset | None:
        starter = next((s for s in STUDIO_STARTERS if s.name == name), None)
        if starter is None:
            return None
        self._active_starter = starter.name
        for (key, _lbl), val in zip(STUDIO_MACRO_SPECS, starter.macros, strict=True):
            self._macro_values[key] = clamp01(val)
        r, g, b = starter.rgb
        self._quick_params.update({"dimmer": 220, "R": r, "G": g, "B": b, "pump": starter.pump})
        self._status_text = f"已载入内置起稿「{starter.name}」· {starter.intent}"
        self._push_programmer_live_layer()
        self._notify()
        return starter

    def set_full_live(self) -> None:
        self._quick_params["dimmer"] = 255
        self._quick_params["pump"] = 220
        self._status_text = "临时编辑：Full 全亮已推送"
        self._push_programmer_live_layer()
        self._notify()

    def release_live(self) -> None:
        self._quick_params.update({"dimmer": 0, "pump": 0, "motor_x": 128, "motor_y": 128})
        self._highlight_enabled = False
        mixer = getattr(self.ctx, "mixer", None)
        if mixer is not None and hasattr(mixer, "clear_layer"):
            mixer.clear_layer(DmxLayerId.PROGRAMMER)
        self._status_text = "已释放临时编程层 (Release)"
        self._notify()

    def toggle_highlight(self) -> bool:
        self._highlight_enabled = not self._highlight_enabled
        if self._highlight_enabled:
            self._quick_params["dimmer"] = 255
            self._push_programmer_live_layer()
        self._notify()
        return self._highlight_enabled

    def set_quick_param(self, channel_code: str, value: int) -> None:
        clamped = max(0, min(255, int(value)))
        self._quick_params[channel_code] = clamped
        self._push_programmer_live_layer()
        self._notify()

    def set_macro_value(self, macro_key: str, normalized: float) -> None:
        self._macro_values[macro_key] = clamp01(normalized)
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "publish"):
            events.publish("minimal.studio.macro_changed", {"key": macro_key, "value": self._macro_values[macro_key]})
        self._notify()

    def _push_programmer_live_layer(self) -> None:
        mixer = getattr(self.ctx, "mixer", None)
        if mixer is None:
            return
        doc = _active_doc(self.ctx)
        selected_set = set(self.selected_fixture_ids)
        targets = [fx for fx in doc.fixtures if not selected_set or fx.id in selected_set]
        by_universe: dict[int, dict[int, int]] = {}
        for fx in targets:
            profile = doc.get_fixture_profile(fx.def_id)
            if profile is None:
                continue
            for idx, code in enumerate(profile.channels):
                if code in self._quick_params:
                    addr = fx.start_channel + idx
                    if 1 <= addr <= DMX_CHANNELS_PER_UNIVERSE:
                        by_universe.setdefault(fx.universe, {})[addr] = self._quick_params[code]
        for uni, ch_map in by_universe.items():
            ch_bytes, mask_bytes = _sparse_channels_to_dmx_bytes(ch_map)
            mixer.submit_layer(
                DmxMixRequest(
                    layer=DmxLayerId.PROGRAMMER,
                    universe=uni,
                    channels=ch_bytes,
                    active_mask=mask_bytes,
                    source_id="unified_studio",
                )
            )

    # ── <1.5s Inline AI Micro-Sculpt (Enter Commit Undo / Esc Revert) ────────

    @property
    def active_micro_sculpt(self) -> MicroSculptPreview | None:
        return self._micro_sculpt_preview

    def preview_micro_sculpt(
        self,
        instruction: str,
        *,
        payload: Mapping[str, Any] | None = None,
    ) -> MicroSculptPreview | None:
        """Compute non-destructive micro-sculpt preview on selected clips via `IAIRegistry` / `IAIService`."""
        text = str(instruction or "").strip()
        if not text:
            self._status_text = "请输入微雕指令"
            self._notify()
            return None

        doc = _active_doc(self.ctx)
        tracks = get_document_tracks(doc)
        sel_ids = self.selected_clip_ids
        if not sel_ids:
            self._status_text = "请先在时间线选择至少一个片段"
            self._notify()
            return None

        raw_payload = payload
        provider_id = self.selected_provider_id
        if raw_payload is None:
            ai_service = getattr(self.ctx, "ai", None)
            if ai_service is not None and hasattr(ai_service, "run_mode"):
                req = AIModeRequest(
                    request_id=f"sculpt_{uuid.uuid4().hex[:8]}",
                    mode_id="micro_sculpt",
                    prompt=text,
                    target_clip_id=sel_ids[0],
                    project_revision=doc.revision,
                    context={"selected_clip_ids": list(sel_ids)},
                )
                proposal = ai_service.run_mode(req, doc, provider_id=provider_id or None)
                if proposal.steps:
                    raw_payload = proposal.steps[0].arguments
        if raw_payload is None:
            self._status_text = "未获取到可用 AI 微雕提案"
            self._notify()
            return None

        validate_micro_sculpt_payload(raw_payload)
        sel_index = {cid: idx for idx, cid in enumerate(sel_ids)}
        updated_tracks: list[Track] = []
        changed_ids: list[str] = []
        for tr in tracks:
            new_clips: list[Clip] = []
            for cl in tr.clips:
                updated_cl = cl
                if cl.id in sel_index:
                    idx = sel_index[cl.id]
                    factor = (idx % 2) if raw_payload["alternate"] else idx
                    delta_s = (raw_payload["shift_ms"] + raw_payload["stagger_ms"] * factor) / 1000.0
                    new_start = max(0.0, min(86_400.0, cl.start_time + delta_s))
                    new_fi = (
                        min(cl.duration * 0.5, raw_payload["fade_in_ms"] / 1000.0)
                        if raw_payload["fade_in_ms"] is not None
                        else cl.fade.fade_in
                    )
                    new_fo = (
                        min(cl.duration * 0.5, raw_payload["fade_out_ms"] / 1000.0)
                        if raw_payload["fade_out_ms"] is not None
                        else cl.fade.fade_out
                    )
                    new_rate = (
                        raw_payload["rate_cent"] / 100.0
                        if raw_payload["rate_cent"] is not None
                        else cl.timing.playback_rate
                    )
                    new_curve = (
                        raw_payload["curve"] if raw_payload["curve"] is not None else cl.fade.transition_curve_out
                    )
                    updated_cl = msgspec.structs.replace(
                        cl,
                        timing=msgspec.structs.replace(cl.timing, start_time=new_start, playback_rate=new_rate),
                        fade=msgspec.structs.replace(
                            cl.fade, fade_in=new_fi, fade_out=new_fo, transition_curve_out=new_curve
                        ),
                    )
                    changed_ids.append(updated_cl.id)
                new_clips.append(updated_cl)
            updated_tracks.append(msgspec.structs.replace(tr, clips=tuple(new_clips)))

        preview_doc = with_document_tracks(doc, updated_tracks)
        preview = MicroSculptPreview(
            instruction=text,
            provider_id=provider_id,
            before_document=doc,
            preview_document=preview_doc,
            affected_clip_ids=tuple(changed_ids),
        )
        self._micro_sculpt_preview = preview
        self._status_text = f"微雕预览就绪（{len(changed_ids)} 片段）· Enter 提交 / Esc 撤销"
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "publish"):
            events.publish("minimal.micro_sculpt.preview", {"clip_ids": preview.affected_clip_ids})
        self._notify()
        return preview

    def commit_micro_sculpt(self) -> bool:
        """Commit active micro-sculpt preview as a single atomic Undo entry (`Enter`)."""
        preview = self._micro_sculpt_preview
        if preview is None:
            return False
        self._micro_sculpt_preview = None
        self._in_self_commit = True
        try:
            _commit_doc(self.ctx, preview.preview_document, label=f"AI 微雕: {preview.instruction[:24]}")
        finally:
            self._in_self_commit = False
        self._status_text = f"已提交微雕（{len(preview.affected_clip_ids)} 片段）"
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "publish"):
            events.publish("minimal.micro_sculpt.committed", {"clip_ids": preview.affected_clip_ids})
        self._notify()
        return True

    def revert_micro_sculpt(self) -> bool:
        """Discard active micro-sculpt preview cleanly without touching Undo history (`Esc`)."""
        if self._micro_sculpt_preview is None:
            return False
        self._micro_sculpt_preview = None
        self._status_text = "已取消微雕预览"
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "publish"):
            events.publish("minimal.micro_sculpt.reverted", {})
        self._notify()
        return True
