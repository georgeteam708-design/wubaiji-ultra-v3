"""Headless Dispatch runtime: ChaseRunner, SceneStatePool, and read-only EffectStateProjection.

Zero Qt imports, zero global mutable singletons, thread-safe instance-owned projections.
"""

from __future__ import annotations

import json
import random
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

ORDERS: Final[tuple[str, ...]] = ("loop", "single", "pingpong", "random")
FINISHED: Final[int] = -1
MIN_STEP_SECONDS: Final[float] = 0.05
MAX_STEP_SECONDS: Final[float] = 60.0

CellKey = tuple[str, str, str]


# ---------------------------------------------------------------------------
# Chase Runner (chase_runner.py parity)
# ---------------------------------------------------------------------------


def normalize_order(order: Any) -> str:
    raw = str(order or "loop").strip().lower()
    if raw == "forward":
        return "loop"
    if raw in ORDERS:
        return raw
    return "loop"


def _clean_steps(raw: Any) -> list[str]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return []
    return [str(s) for s in raw if str(s or "")]


def _clean_seconds(raw: Any) -> float:
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return 1.0
    if v != v:  # NaN
        return 1.0
    return max(MIN_STEP_SECONDS, min(MAX_STEP_SECONDS, v))


def normalize_chase(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    src = raw if isinstance(raw, Mapping) else {}
    return {
        "steps": _clean_steps(src.get("steps")),
        "order": normalize_order(src.get("order", "loop")),
        "step_seconds": _clean_seconds(src.get("step_seconds", 1.0)),
    }


class ChaseState:
    """Deterministic step cursor across `loop`, `single`, `pingpong`, and `random` orders."""

    def __init__(
        self,
        steps: Sequence[str] = (),
        order: str = "loop",
        rng: random.Random | None = None,
    ) -> None:
        self._steps: list[str] = [str(s) for s in (steps or ()) if str(s or "")]
        self._order: str = normalize_order(order)
        self._rng: random.Random = rng if rng is not None else random.Random(189)
        self._direction: int = 1
        self._idx: int = -1
        self._shuffle: list[int] = []
        self._finished: bool = False

    @property
    def steps(self) -> list[str]:
        return list(self._steps)

    @property
    def order(self) -> str:
        return self._order

    @property
    def index(self) -> int:
        return self._idx

    def current(self) -> str | None:
        if 0 <= self._idx < len(self._steps):
            return self._steps[self._idx]
        return None

    def is_finished(self) -> bool:
        return bool(self._finished)

    def reset(self) -> None:
        self._idx = -1
        self._direction = 1
        self._shuffle = []
        self._finished = False

    def next_index(self) -> int:
        n = len(self._steps)
        if n <= 0 or self._finished:
            return FINISHED
        if self._idx < 0:
            self._idx = 0
            return self._scene_of(0)
        nxt = self._idx + self._direction
        if 0 <= nxt < n:
            self._idx = nxt
            return self._scene_of(nxt)
        return self._wrap_index(n)

    def _wrap_index(self, n: int) -> int:
        if self._order == "single":
            self._finished = True
            return FINISHED
        if self._order == "loop":
            self._idx = 0 if self._direction > 0 else n - 1
        elif self._order == "random":
            self._idx = 0
            self._shuffle = []
            self._ensure_shuffle()
        else:
            if n <= 1:
                self._finished = True
                return FINISHED
            self._direction = -self._direction
            self._idx = max(0, min(n - 1, (n - 2) if self._direction < 0 else 1))
        return self._scene_of(self._idx)

    def _ensure_shuffle(self) -> None:
        if self._order != "random" or self._shuffle:
            return
        order = list(range(len(self._steps)))
        self._rng.shuffle(order)
        self._shuffle = order

    def _scene_of(self, pos: int) -> int:
        if self._order != "random":
            return pos
        self._ensure_shuffle()
        if 0 <= pos < len(self._shuffle):
            return self._shuffle[pos]
        return pos


def step_index_of(
    order: str,
    current: int,
    count: int,
    rng: random.Random | None = None,
    shuffle: Sequence[int] | None = None,
) -> int:
    st = ChaseState(steps=[str(i) for i in range(max(0, count))], order=order, rng=rng)
    st._idx = current if current >= 0 else -1
    if shuffle:
        st._shuffle = [int(x) for x in shuffle]
    return st.next_index()


class ChaseRunner:
    """Headless BPM/step-seconds timed runner around `ChaseState` (zero QTimer)."""

    def __init__(
        self,
        steps: Sequence[str] = (),
        *,
        order: str = "loop",
        step_seconds: float = 1.0,
        bpm: float | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self._state = ChaseState(steps=steps, order=order, rng=rng)
        self._step_seconds = _clean_seconds(60.0 / bpm if (bpm is not None and bpm > 0.0) else step_seconds)
        self._elapsed: float = 0.0
        self._running: bool = False
        self._current_scene_id: str | None = None

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def current_scene_id(self) -> str | None:
        return self._current_scene_id

    @property
    def current_index(self) -> int:
        return self._state.index

    def start(self) -> str | None:
        self._running = True
        self._elapsed = 0.0
        idx = self._state.next_index()
        self._current_scene_id = self._state.steps[idx] if 0 <= idx < len(self._state.steps) else None
        if idx == FINISHED:
            self._running = False
        return self._current_scene_id

    def stop(self) -> None:
        self._running = False
        self._elapsed = 0.0
        self._state.reset()
        self._current_scene_id = None

    def tick(self, dt: float) -> str | None:
        if not self._running:
            return self._current_scene_id
        self._elapsed += max(0.0, float(dt))
        while self._elapsed >= self._step_seconds:
            self._elapsed -= self._step_seconds
            idx = self._state.next_index()
            if idx == FINISHED:
                self._running = False
                self._current_scene_id = None
                break
            self._current_scene_id = self._state.steps[idx]
        return self._current_scene_id


# ---------------------------------------------------------------------------
# Scene State Pool (scene_state_pool.py parity)
# ---------------------------------------------------------------------------


def _pool_key(state: Any) -> str:
    if not isinstance(state, Mapping):
        return ""
    try:
        return json.dumps(state, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return f"noid-{id(state)}"


def pool_states(nodes: Sequence[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Deduplicate identical node `state` dictionaries into `(entries, pool)` using `s` indices."""
    entries: list[dict[str, Any]] = []
    pool: list[dict[str, Any]] = []
    index: dict[str, int] = {}
    for entry in nodes:
        item = {k: v for k, v in dict(entry).items() if k != "state"}
        st = entry.get("state")
        key = _pool_key(st)
        idx = index.get(key)
        if idx is None:
            idx = len(pool)
            index[key] = idx
            pool.append(dict(st) if isinstance(st, Mapping) else {})
        item["s"] = idx
        entries.append(item)
    return entries, pool


def resolve_state(entry: Mapping[str, Any], pool: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Resolve an entry's state dict cleanly (returning an independent mutable copy)."""
    st = entry.get("state")
    if st is None and "s" in entry:
        try:
            idx = int(entry["s"])
        except (TypeError, ValueError):
            return {}
        st = pool[idx] if 0 <= idx < len(pool) else None
    return dict(st) if isinstance(st, Mapping) else {}


def restore_nodes(
    raw_nodes: Sequence[Mapping[str, Any]],
    states: Sequence[Mapping[str, Any]],
    node_from_dict: Callable[[dict[str, Any]], Any],
) -> list[dict[str, Any]]:
    """Restore pooled/inline saved nodes into `[{'node': ..., 'state': ...}, ...]`."""
    out: list[dict[str, Any]] = []
    for raw in raw_nodes:
        if not isinstance(raw, Mapping):
            continue
        state = resolve_state(raw, states)
        node_raw = raw.get("node")
        node_dict = dict(node_raw) if isinstance(node_raw, Mapping) else dict(raw)
        out.append({"node": node_from_dict(node_dict), "state": state})
    return out


class SceneStatePool:
    """Object-oriented content-addressed scene state deduplicator & resolver."""

    def __init__(self, initial_pool: Sequence[Mapping[str, Any]] = ()) -> None:
        self._pool: list[dict[str, Any]] = [dict(s) for s in initial_pool]
        self._index: dict[str, int] = {_pool_key(s): i for i, s in enumerate(self._pool)}

    @property
    def pool(self) -> tuple[dict[str, Any], ...]:
        return tuple(dict(s) for s in self._pool)

    def intern(self, state: Mapping[str, Any]) -> int:
        key = _pool_key(state)
        hit = self._index.get(key)
        if hit is not None:
            return hit
        idx = len(self._pool)
        self._index[key] = idx
        self._pool.append(dict(state))
        return idx

    def resolve(self, idx: int) -> dict[str, Any]:
        if 0 <= idx < len(self._pool):
            return dict(self._pool[idx])
        return {}


# ---------------------------------------------------------------------------
# EffectStateProjection & EffectStateHub (zero-singleton effect_bus.py parity)
# ---------------------------------------------------------------------------


@dataclass
class EffectNode:
    """Single live effect monitor slot reported into an instance-owned `EffectStateHub`."""

    panel: str = ""
    track_type: str = ""
    group_key: str = ""
    group_name: str = ""
    fixture_ids: list[str] = field(default_factory=list)
    effect_id: str = ""
    effect_name: str = ""
    category: str = ""
    layers: list[str] = field(default_factory=list)
    summary: str = ""
    live: bool = True
    group_id: str = ""
    parent_group_id: str = ""
    parent_group_name: str = ""
    base_ids: list[str] = field(default_factory=list)
    subset_ids: list[str] = field(default_factory=list)
    selected: bool = False
    tag: str = ""
    level: float = -1.0
    ch_types: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)
    updated_at: float = field(default_factory=time.time)

    def cell_key(self) -> CellKey:
        return (str(self.panel), str(self.track_type), str(self.group_key))

    def content_signature(self) -> tuple[Any, ...]:
        return (
            self.panel,
            self.track_type,
            self.group_key,
            self.effect_id,
            self.effect_name,
            tuple(self.fixture_ids),
            tuple(self.ch_types),
        )

    def display_tag(self) -> str:
        if self.tag.strip():
            return self.tag.strip()
        if self.panel == "programmer":
            if self.track_type.strip() == "mixed":
                return "混合通道"
            return self.track_type.strip() or "静态通道"
        return self.effect_name

    def to_dict(self) -> dict[str, Any]:
        return {
            "panel": self.panel,
            "track_type": self.track_type,
            "group_key": self.group_key,
            "group_name": self.group_name,
            "fixture_ids": list(self.fixture_ids),
            "effect_id": self.effect_id,
            "effect_name": self.effect_name,
            "category": self.category,
            "layers": list(self.layers),
            "summary": self.summary,
            "live": bool(self.live),
            "group_id": self.group_id,
            "parent_group_id": self.parent_group_id,
            "parent_group_name": self.parent_group_name,
            "base_ids": list(self.base_ids),
            "subset_ids": list(self.subset_ids),
            "selected": bool(self.selected),
            "tag": self.tag,
            "level": float(self.level),
            "ch_types": list(self.ch_types),
            "extra": dict(self.extra),
            "updated_at": float(self.updated_at),
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> EffectNode:
        return cls(
            panel=str(d.get("panel", "") or ""),
            track_type=str(d.get("track_type", "") or ""),
            group_key=str(d.get("group_key", "") or ""),
            group_name=str(d.get("group_name", "") or ""),
            fixture_ids=[str(x) for x in (d.get("fixture_ids") or ()) if str(x)],
            effect_id=str(d.get("effect_id", "") or ""),
            effect_name=str(d.get("effect_name", "") or ""),
            category=str(d.get("category", "") or ""),
            layers=[str(x) for x in (d.get("layers") or ()) if str(x)],
            summary=str(d.get("summary", "") or ""),
            live=bool(d.get("live", True)),
            group_id=str(d.get("group_id", "") or ""),
            parent_group_id=str(d.get("parent_group_id", "") or ""),
            parent_group_name=str(d.get("parent_group_name", "") or ""),
            base_ids=[str(x) for x in (d.get("base_ids") or ()) if str(x)],
            subset_ids=[str(x) for x in (d.get("subset_ids") or ()) if str(x)],
            selected=bool(d.get("selected", False)),
            tag=str(d.get("tag", "") or ""),
            level=float(d.get("level", -1.0) if d.get("level") is not None else -1.0),
            ch_types=[str(x) for x in (d.get("ch_types") or ()) if str(x)],
            extra=dict(d.get("extra") or {}) if isinstance(d.get("extra"), Mapping) else {},
            updated_at=float(d.get("updated_at", time.time()) or time.time()),
        )


@dataclass(frozen=True, slots=True)
class EffectStateProjection:
    """Immutable read-only projection snapshot of active effect nodes."""

    revision: int
    nodes: tuple[EffectNode, ...]

    @property
    def count(self) -> int:
        return len(self.nodes)

    @property
    def live_count(self) -> int:
        return sum(1 for n in self.nodes if n.live)

    def cells_by_panel(self) -> dict[str, tuple[EffectNode, ...]]:
        grouped: dict[str, list[EffectNode]] = {}
        for node in self.nodes:
            grouped.setdefault(node.panel, []).append(node)
        return {k: tuple(v) for k, v in grouped.items()}

    def for_fixture(self, fixture_id: str, *, channel: str | None = None) -> tuple[EffectNode, ...]:
        fid = str(fixture_id)
        out: list[EffectNode] = []
        for node in self.nodes:
            if not node.live:
                continue
            if node.fixture_ids and fid not in node.fixture_ids:
                continue
            if channel is not None and node.ch_types and channel not in node.ch_types:
                continue
            out.append(node)
        return tuple(out)


class EffectStateHub:
    """Thread-safe, instance-owned effect state hub producing immutable `EffectStateProjection` snapshots."""

    def __init__(self) -> None:
        self._nodes: dict[CellKey, EffectNode] = {}
        self._lock = threading.RLock()
        self._revision: int = 0

    def revision(self) -> int:
        with self._lock:
            return self._revision

    def report(self, node: EffectNode) -> None:
        node.updated_at = time.time()
        key = node.cell_key()
        sig = node.content_signature()
        with self._lock:
            old = self._nodes.get(key)
            self._nodes[key] = node
            if old is None or old.content_signature() != sig:
                self._revision += 1

    def remove(self, panel: str, track_type: str, group_key: str) -> bool:
        with self._lock:
            removed = self._nodes.pop((str(panel), str(track_type), str(group_key)), None) is not None
            if removed:
                self._revision += 1
            return removed

    def clear_panel(self, panel: str) -> int:
        with self._lock:
            keys = [k for k in self._nodes if k[0] == str(panel)]
            for k in keys:
                self._nodes.pop(k, None)
            if keys:
                self._revision += 1
            return len(keys)

    def clear(self) -> None:
        with self._lock:
            self._nodes.clear()
            self._revision += 1

    def projection(self) -> EffectStateProjection:
        with self._lock:
            ordered = tuple(sorted(self._nodes.values(), key=lambda n: n.cell_key()))
            return EffectStateProjection(revision=self._revision, nodes=ordered)


__all__: Final[list[str]] = [
    "FINISHED",
    "MAX_STEP_SECONDS",
    "MIN_STEP_SECONDS",
    "ORDERS",
    "CellKey",
    "ChaseRunner",
    "ChaseState",
    "EffectNode",
    "EffectStateHub",
    "EffectStateProjection",
    "SceneStatePool",
    "normalize_chase",
    "normalize_order",
    "pool_states",
    "resolve_state",
    "restore_nodes",
    "step_index_of",
]
