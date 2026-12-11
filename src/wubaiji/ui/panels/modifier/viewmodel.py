"""Pure headless ViewModel for the 5-in-1 Modifier Studio (ZERO Qt imports).

Manages an ordered `SignalChainStep` pipeline covering all 11 Modifier Studio
node kinds across 5 domains, supports bypass/solo/reorder/preset actions, and
compiles live to a valid `ClipPostProgram`.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

import msgspec

from wubaiji.application.commands import get_document_tracks, with_document_tracks
from wubaiji.domain.effects import (
    VALID_POST_PARAM_KEYS,
    ClipPostProgram,
    CurveMapping,
    CurvePoint,
    SignalChainStep,
)
from wubaiji.domain.enums import PROGRAM_CHANNEL_CODES
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import ModifierStudioDoc, PostProcessProfilesDoc


@dataclass(frozen=True)
class ModifierNodeSpec:
    """Catalog specification for one of the 11 Modifier Studio node kinds."""

    kind: str
    title: str
    domain: str
    default_params: dict[str, Any] = field(default_factory=dict)


MODIFIER_DOMAINS: Final[tuple[tuple[str, str], ...]] = (
    ("all", "全部信号"),
    ("clip", "Clip 后处理"),
    ("audio_mod", "音频调制"),
    ("track_linker", "轨道联动"),
    ("modular", "模块化路由"),
)

MODIFIER_NODE_CATALOG: Final[tuple[ModifierNodeSpec, ...]] = (
    ModifierNodeSpec("clip_smooth", "Clip 平滑阻尼", "clip", {"window": 0.25, "damping": 0.6}),
    ModifierNodeSpec("clip_pump_precharge", "水泵预充补偿", "clip", {"precharge_ms": 500, "level": 13.0}),
    ModifierNodeSpec("clip_motor_force", "电机力度整形", "clip", {"accel": 0.2, "cruise": 0.6, "decel": 0.2}),
    ModifierNodeSpec("audio_envelope", "音频包络跟随", "audio_mod", {"attack": 0.08, "release": 0.22, "gain": 1.0}),
    ModifierNodeSpec("audio_band_split", "频段能量门限", "audio_mod", {"band": "bass", "threshold": 0.35, "gain": 1.2}),
    ModifierNodeSpec("linker_map", "跨轨比例映射", "track_linker", {"scale": 1.0, "offset": 0.0, "source_track": ""}),
    ModifierNodeSpec("modular_curve", "非线性传递曲线", "modular", {"gamma": 1.0, "bias": 0.0}),
    ModifierNodeSpec("signal_gain", "增益与偏移", "modular", {"gain": 1.0, "offset": 0.0}),
    ModifierNodeSpec("signal_invert", "反相混合", "modular", {"mix": 1.0}),
    ModifierNodeSpec("signal_limit", "范围钳位", "modular", {"min_val": 0.0, "max_val": 1.0}),
    ModifierNodeSpec("signal_quantize", "阶梯量化", "modular", {"steps": 8}),
)

_SPEC_BY_KIND: Final[dict[str, ModifierNodeSpec]] = {s.kind: s for s in MODIFIER_NODE_CATALOG}


@dataclass
class ModifierNodeState:
    """Editable node in the Modifier Studio ordered pipeline."""

    node_id: str
    kind: str
    title: str
    domain: str
    enabled: bool = True
    solo: bool = False
    params: dict[str, Any] = field(default_factory=dict)

    def to_signal_step(self) -> SignalChainStep:
        return SignalChainStep(kind=self.kind, params=dict(self.params))

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "kind": self.kind,
            "title": self.title,
            "domain": self.domain,
            "enabled": self.enabled,
            "solo": self.solo,
            "params": dict(self.params),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ModifierNodeState:
        kind = str(raw.get("kind") or "clip_smooth")
        spec = _SPEC_BY_KIND.get(kind)
        defaults = dict(spec.default_params) if spec is not None else {}
        raw_params = raw.get("params")
        if isinstance(raw_params, Mapping):
            defaults.update({str(k): v for k, v in raw_params.items()})
        return cls(
            node_id=str(raw.get("node_id") or uuid.uuid4().hex[:8]),
            kind=kind,
            title=str(raw.get("title") or (spec.title if spec else kind)),
            domain=str(raw.get("domain") or (spec.domain if spec else "modular")),
            enabled=bool(raw.get("enabled", True)),
            solo=bool(raw.get("solo", False)),
            params=defaults,
        )


def _apply_node_scalar(kind: str, params: Mapping[str, Any], x: float) -> float:
    """Evaluate a single node's normalized transfer `[0..1] -> [0..1]` for preview."""
    if kind == "clip_smooth":
        d = max(0.0, min(0.95, float(params.get("damping", 0.5))))
        return x * (1.0 - 0.35 * d) + 0.35 * d * (x * x * (3.0 - 2.0 * x))
    if kind == "clip_pump_precharge":
        lvl = max(0.0, min(1.0, float(params.get("level", 13.0)) / 255.0))
        return max(lvl, x) if x > 0.02 else 0.0
    if kind == "clip_motor_force":
        return x * x * (3.0 - 2.0 * x)
    if kind == "audio_envelope":
        gain = max(0.1, min(3.0, float(params.get("gain", 1.0))))
        return max(0.0, min(1.0, x * gain))
    if kind == "audio_band_split":
        thresh = max(0.0, min(0.99, float(params.get("threshold", 0.35))))
        gain = max(0.1, min(3.0, float(params.get("gain", 1.0))))
        return 0.0 if x < thresh else max(0.0, min(1.0, ((x - thresh) / (1.0 - thresh)) * gain))
    if kind in ("linker_map", "signal_gain"):
        gain = float(params.get("gain", params.get("scale", 1.0)))
        offset = float(params.get("offset", 0.0))
        return max(0.0, min(1.0, x * gain + offset))
    if kind == "modular_curve":
        gamma = max(0.1, min(5.0, float(params.get("gamma", 1.0))))
        bias = float(params.get("bias", 0.0))
        return max(0.0, min(1.0, (max(0.0, x) ** gamma) + bias))
    if kind == "signal_invert":
        mix = max(0.0, min(1.0, float(params.get("mix", 1.0))))
        return (1.0 - mix) * x + mix * (1.0 - x)
    if kind == "signal_limit":
        lo = max(0.0, min(1.0, float(params.get("min_val", 0.0))))
        hi = max(lo, min(1.0, float(params.get("max_val", 1.0))))
        return max(lo, min(hi, x))
    if kind == "signal_quantize":
        steps = max(2, min(64, int(params.get("steps", 8))))
        return round(x * (steps - 1)) / float(steps - 1)
    return x


class ModifierStudioViewModel:
    """Pure Python ViewModel for the 5-in-1 Modifier Studio signal pipeline."""

    def __init__(self, ctx: Any = None) -> None:
        self._ctx = ctx
        self._domain_filter: str = "all"
        self._target_channel: str = "dimmer"
        self._program_name: str = "Modifier Chain"
        self._reference_track: str = ""
        self._nodes: list[ModifierNodeState] = []
        self._selected_node_id: str = ""
        self._presets: dict[str, list[dict[str, Any]]] = {}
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

    def _load_from_session(self) -> None:
        doc = self._document()
        ms_doc = doc.substores.modifier_studio_state
        self._nodes.clear()
        if ms_doc.graphs:
            active_id = ms_doc.active_graph_id
            graph = next(
                (g for g in ms_doc.graphs if str(g.get("id") or "") == active_id),
                ms_doc.graphs[0],
            )
            self._program_name = str(graph.get("name") or "Modifier Chain")
            ch = str(graph.get("target_channel") or "dimmer")
            if ch in PROGRAM_CHANNEL_CODES:
                self._target_channel = ch
            self._reference_track = str(graph.get("reference_track") or "")
            for raw_node in graph.get("nodes") or ():
                if isinstance(raw_node, Mapping):
                    self._nodes.append(ModifierNodeState.from_dict(raw_node))
        if self._nodes and not self._selected_node_id:
            self._selected_node_id = self._nodes[0].node_id

        self._presets.clear()
        for name, raw_prof in doc.substores.clip_postprocess_profiles.profiles.items():
            raw_nodes = raw_prof.get("nodes") if isinstance(raw_prof, Mapping) else None
            if isinstance(raw_nodes, list):
                self._presets[name] = [dict(n) for n in raw_nodes if isinstance(n, Mapping)]

    def _persist_graph(self, *, label: str) -> None:
        doc = self._document()
        graph = {
            "id": "default_modifier_graph",
            "name": self._program_name,
            "target_channel": self._target_channel,
            "reference_track": self._reference_track,
            "nodes": [n.to_dict() for n in self._nodes],
            "compiled_post": self.compile_post_program().to_legacy_dict(),
        }
        ms_doc = ModifierStudioDoc(
            graphs=(graph,),
            active_graph_id="default_modifier_graph",
            extra=dict(doc.substores.modifier_studio_state.extra),
        )
        new_sub = msgspec.structs.replace(doc.substores, modifier_studio_state=ms_doc)
        self._commit_document(msgspec.structs.replace(doc, substores=new_sub), label=label)

    # ── Catalog & Domain Filtering ───────────────────────────────────────────

    @staticmethod
    def domains() -> tuple[tuple[str, str], ...]:
        return MODIFIER_DOMAINS

    @staticmethod
    def catalog_for_domain(domain: str = "all") -> tuple[ModifierNodeSpec, ...]:
        if domain == "all" or not domain:
            return MODIFIER_NODE_CATALOG
        return tuple(spec for spec in MODIFIER_NODE_CATALOG if spec.domain == domain)

    def domain_filter(self) -> str:
        return self._domain_filter

    def set_domain_filter(self, domain: str) -> None:
        valid = {d[0] for d in MODIFIER_DOMAINS}
        self._domain_filter = domain if domain in valid else "all"
        self._notify()

    # ── Chain Operations ─────────────────────────────────────────────────────

    def nodes(self) -> tuple[ModifierNodeState, ...]:
        return tuple(self._nodes)

    def selected_node_id(self) -> str:
        return self._selected_node_id

    def selected_node(self) -> ModifierNodeState | None:
        return next((n for n in self._nodes if n.node_id == self._selected_node_id), None)

    def select_node(self, node_id: str) -> None:
        self._selected_node_id = node_id
        self._notify()

    def target_channel(self) -> str:
        return self._target_channel

    def set_target_channel(self, channel_code: str) -> None:
        if channel_code not in PROGRAM_CHANNEL_CODES:
            raise ValueError(f"Unsupported channel code: {channel_code!r}")
        self._target_channel = channel_code
        self._persist_graph(label=f"Set Modifier Target {channel_code}")
        self._notify()

    def program_name(self) -> str:
        return self._program_name

    def set_program_name(self, name: str) -> None:
        cleaned = name.strip()[:64] or "Modifier Chain"
        self._program_name = cleaned
        self._persist_graph(label="Rename Modifier Chain")
        self._notify()

    def add_node(self, kind: str) -> ModifierNodeState:
        spec = _SPEC_BY_KIND.get(kind)
        if spec is None:
            raise ValueError(f"Unknown modifier node kind: {kind!r}")
        node = ModifierNodeState(
            node_id=f"mod_{uuid.uuid4().hex[:8]}",
            kind=spec.kind,
            title=spec.title,
            domain=spec.domain,
            enabled=True,
            solo=False,
            params=dict(spec.default_params),
        )
        self._nodes.append(node)
        self._selected_node_id = node.node_id
        self._persist_graph(label=f"Add Modifier {spec.title}")
        self._notify()
        return node

    def remove_node(self, node_id: str) -> bool:
        idx = next((i for i, n in enumerate(self._nodes) if n.node_id == node_id), None)
        if idx is None:
            return False
        removed = self._nodes.pop(idx)
        if self._selected_node_id == node_id:
            self._selected_node_id = self._nodes[min(idx, len(self._nodes) - 1)].node_id if self._nodes else ""
        self._persist_graph(label=f"Remove Modifier {removed.title}")
        self._notify()
        return True

    def move_node(self, node_id: str, delta: int) -> bool:
        idx = next((i for i, n in enumerate(self._nodes) if n.node_id == node_id), None)
        if idx is None:
            return False
        new_idx = max(0, min(len(self._nodes) - 1, idx + int(delta)))
        if new_idx == idx:
            return False
        node = self._nodes.pop(idx)
        self._nodes.insert(new_idx, node)
        self._persist_graph(label=f"Reorder Modifier {node.title}")
        self._notify()
        return True

    def set_bypass(self, node_id: str, bypassed: bool) -> bool:
        node = next((n for n in self._nodes if n.node_id == node_id), None)
        if node is None:
            return False
        node.enabled = not bool(bypassed)
        self._persist_graph(label=f"{'Bypass' if bypassed else 'Enable'} {node.title}")
        self._notify()
        return True

    def set_solo(self, node_id: str, solo: bool) -> bool:
        node = next((n for n in self._nodes if n.node_id == node_id), None)
        if node is None:
            return False
        node.solo = bool(solo)
        self._persist_graph(label=f"Solo {node.title}")
        self._notify()
        return True

    def update_node_param(self, node_id: str, key: str, value: Any) -> bool:
        node = next((n for n in self._nodes if n.node_id == node_id), None)
        if node is None:
            return False
        node.params[key] = value
        self._persist_graph(label=f"Edit {node.title}.{key}")
        self._notify()
        return True

    # ── Effective Active Steps & Live Compilation to ClipPostProgram ─────────

    def active_nodes(self) -> tuple[ModifierNodeState, ...]:
        """Return steps that participate after applying bypass (`enabled`) and `solo`."""
        has_solo = any(n.solo and n.enabled for n in self._nodes)
        if has_solo:
            return tuple(n for n in self._nodes if n.enabled and n.solo)
        return tuple(n for n in self._nodes if n.enabled)

    def compile_post_program(self) -> ClipPostProgram:
        """Compile active `ModifierNodeState` chain live into a validated `ClipPostProgram`."""
        steps = tuple(n.to_signal_step() for n in self.active_nodes())

        # Derive bounded param_1..param_5 from chain gain/mix/gamma knobs
        params: dict[str, float] = {}
        gain_val = 1.0
        offset_val = 0.0
        precharge_ms: int | None = None
        for idx, n in enumerate(self.active_nodes()):
            if "gain" in n.params:
                gain_val *= float(n.params["gain"])
            if "scale" in n.params:
                gain_val *= float(n.params["scale"])
            if "offset" in n.params:
                offset_val += float(n.params["offset"])
            if n.kind == "clip_pump_precharge":
                raw_ms = round(float(n.params.get("precharge_ms", 500)))
                precharge_ms = max(1, min(5000, raw_ms))
            if idx < len(VALID_POST_PARAM_KEYS):
                first_num = next(
                    (float(v) for v in n.params.values() if isinstance(v, (int, float)) and not isinstance(v, bool)),
                    None,
                )
                if first_num is not None:
                    params[VALID_POST_PARAM_KEYS[idx]] = max(-10000.0, min(10000.0, first_num))

        gain_val = max(-10000.0, min(10000.0, gain_val))
        offset_val = max(-10000.0, min(10000.0, offset_val))
        expr = f"clamp(val * {gain_val:.4f} + {offset_val:.4f}, 0.0, 255.0)"

        return ClipPostProgram(
            name=self._program_name,
            outputs={self._target_channel: expr},
            reference_track=self._reference_track,
            enabled=bool(steps) or True,
            parameters=params,
            precharge_ms=precharge_ms,
            intent=f"ModifierStudio({len(steps)} steps)",
            signal_chain=steps,
        )

    def preview_transfer_curve(self, *, points: int = 17) -> CurveMapping:
        """Sample the effective modifier pipeline `[0..1] -> [0..1]` into a `CurveMapping`."""
        n_pts = max(2, int(points))
        active = self.active_nodes()
        pts: list[CurvePoint] = []
        for idx in range(n_pts):
            x = idx / float(n_pts - 1)
            y = x
            for node in active:
                y = _apply_node_scalar(node.kind, node.params, y)
            pts.append(CurvePoint(x=x, y=max(0.0, min(1.0, y))))
        return CurveMapping(points=tuple(pts), source="preset")

    # ── Presets Save / Recall ────────────────────────────────────────────────

    def preset_names(self) -> tuple[str, ...]:
        return tuple(sorted(self._presets.keys()))

    def save_preset(self, name: str) -> str:
        cleaned = name.strip() or self._program_name
        snapshot = [n.to_dict() for n in self._nodes]
        self._presets[cleaned] = snapshot
        doc = self._document()
        profs = dict(doc.substores.clip_postprocess_profiles.profiles)
        profs[cleaned] = {
            "name": cleaned,
            "target_channel": self._target_channel,
            "nodes": snapshot,
            "compiled_post": self.compile_post_program().to_legacy_dict(),
        }
        pp_doc = PostProcessProfilesDoc(
            profiles=profs,
            extra=dict(doc.substores.clip_postprocess_profiles.extra),
        )
        new_sub = msgspec.structs.replace(doc.substores, clip_postprocess_profiles=pp_doc)
        self._commit_document(msgspec.structs.replace(doc, substores=new_sub), label=f"Save Modifier Preset {cleaned}")
        self._notify()
        return cleaned

    def load_preset(self, name: str) -> bool:
        raw_nodes = self._presets.get(name)
        if raw_nodes is None:
            return False
        self._nodes = [ModifierNodeState.from_dict(r) for r in raw_nodes]
        self._program_name = name[:64]
        self._selected_node_id = self._nodes[0].node_id if self._nodes else ""
        self._persist_graph(label=f"Load Modifier Preset {name}")
        self._notify()
        return True

    def apply_to_selected_clip(self) -> bool:
        """Attach the compiled `ClipPostProgram` onto currently selected timeline clip(s)."""
        sel = getattr(self._ctx, "selection", None)
        clip_ids: tuple[str, ...] = ()
        if sel is not None:
            raw: Any = getattr(sel, "clip_ids", None)
            if raw is None:
                raw = getattr(sel, "selected_clip_ids", None)
            if callable(raw):
                raw = raw()
            if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
                clip_ids = tuple(str(cid) for cid in raw)
        if not clip_ids:
            return False

        compiled = self.compile_post_program()
        doc = self._document()
        changed = False
        new_tracks = []
        for trk in get_document_tracks(doc):
            new_clips = []
            for clip in trk.clips:
                if clip.id in clip_ids:
                    new_post = msgspec.structs.replace(
                        clip.post,
                        post_process_programs=(compiled,),
                    )
                    new_clips.append(msgspec.structs.replace(clip, post=new_post))
                    changed = True
                else:
                    new_clips.append(clip)
            new_tracks.append(msgspec.structs.replace(trk, clips=tuple(new_clips)))
        if not changed:
            return False
        self._commit_document(
            with_document_tracks(doc, new_tracks),
            label="Apply Modifier Chain to Clip",
        )
        self._notify()
        return True
