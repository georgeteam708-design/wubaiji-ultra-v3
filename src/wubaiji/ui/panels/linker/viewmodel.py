"""Pure headless ViewModels for Track Linker (40 presets) & SelfMap (12 presets).

STRICTLY ZERO PySide6 / Qt imports. Delegates all preset catalogs and pure evaluators
to the canonical single-source `wubaiji.plugins.engines` package and persists cleanly to
`ProjectDocument.substores.processor_state` (`TrackLinkerDoc` and `SelfMapDoc`).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import msgspec

from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import SelfMapDoc, TrackLinkerDoc
from wubaiji.plugins.engines import (
    LINK_PRESET_BY_ID,
    LINK_PRESETS,
    SELFMAP_PRESET_BY_ID,
    SELFMAP_PRESETS,
    LinkPresetSpec,
    PresetParamSpec,
    SelfMapEngine,
    SelfMapPresetSpec,
)


@dataclass(frozen=True, slots=True)
class LinkRuleItem:
    """Typed UI view-item wrapping a persisted TrackLinker rule dict."""

    id: str
    name: str
    enabled: bool
    preset_id: str
    src_channels: tuple[str, ...]
    dst_channels: tuple[str, ...]
    params: dict[str, Any] = field(default_factory=dict)
    blend_mode: str = "ltp"
    group_label: str = "默认分组"
    stagger_delay_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class SelfMapRuleItem:
    """Typed UI view-item wrapping a persisted SelfMap rule dict."""

    id: str
    name: str
    enabled: bool
    fixture_ids: tuple[str, ...]
    ch_type: str
    preset_id: str
    params: dict[str, Any] = field(default_factory=dict)
    group_label: str = "默认分组"


class LinkerViewModel:
    """Headless ViewModel coordinating Track Linker (40 presets) & SelfMap (12 presets)."""

    def __init__(self, session: Any = None) -> None:
        self._session = session
        self._document: ProjectDocument = (
            session.document if session is not None and hasattr(session, "document") else ProjectDocument()
        )
        self._selfmap_engine = SelfMapEngine()
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._in_self_commit: bool = False
        if self._session is not None and hasattr(self._session, "subscribe_changes"):
            unsub = self._session.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def _notify(self) -> None:
        for fn in list(self._listeners):
            fn()

    def _on_session_changed(self, doc: ProjectDocument) -> None:
        self._document = doc
        if self._in_self_commit:
            return
        self._notify()

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()

    @property
    def document(self) -> ProjectDocument:
        if self._session is not None and hasattr(self._session, "document"):
            self._document = self._session.document
        return self._document

    @property
    def linker_doc(self) -> TrackLinkerDoc:
        return self.document.substores.processor_state

    @property
    def linker_enabled(self) -> bool:
        return self.linker_doc.enabled

    @property
    def self_map_enabled(self) -> bool:
        return self.linker_doc.self_map.enabled

    def list_link_presets(self) -> tuple[LinkPresetSpec, ...]:
        return LINK_PRESETS

    def list_selfmap_presets(self) -> tuple[SelfMapPresetSpec, ...]:
        return SELFMAP_PRESETS

    def list_link_rules(self) -> tuple[LinkRuleItem, ...]:
        items: list[LinkRuleItem] = []
        for raw in self.linker_doc.links:
            items.append(
                LinkRuleItem(
                    id=str(raw.get("id", "")),
                    name=str(raw.get("name", "未命名规则")),
                    enabled=bool(raw.get("enabled", True)),
                    preset_id=str(raw.get("preset_id", "passthrough")),
                    src_channels=tuple(str(c) for c in (raw.get("src_channels") or ())),
                    dst_channels=tuple(str(c) for c in (raw.get("dst_channels") or ())),
                    params=dict(raw.get("params") or {}),
                    blend_mode=str(raw.get("blend_mode", "ltp")),
                    group_label=str(raw.get("group_label", "默认分组")),
                    stagger_delay_ms=float(raw.get("stagger_delay_ms", 0.0) or 0.0),
                )
            )
        return tuple(items)

    def list_selfmap_rules(self) -> tuple[SelfMapRuleItem, ...]:
        items: list[SelfMapRuleItem] = []
        for raw in self.linker_doc.self_map.rules:
            items.append(
                SelfMapRuleItem(
                    id=str(raw.get("id", "")),
                    name=str(raw.get("name", "自映射规则")),
                    enabled=bool(raw.get("enabled", True)),
                    fixture_ids=tuple(str(f) for f in (raw.get("fixture_ids") or ())),
                    ch_type=str(raw.get("ch_type", "dimmer")),
                    preset_id=str(raw.get("preset_id", "selfmap_invert")),
                    params=dict(raw.get("params") or {}),
                    group_label=str(raw.get("group_label", "默认分组")),
                )
            )
        return tuple(items)

    def _save_linker_doc(self, new_linker: TrackLinkerDoc, label: str) -> None:
        doc = self.document
        new_sub = msgspec.structs.replace(doc.substores, processor_state=new_linker)
        new_doc = msgspec.structs.replace(doc, substores=new_sub)
        if self._session is not None and hasattr(self._session, "replace_document"):
            self._in_self_commit = True
            try:
                self._document = self._session.replace_document(new_doc, label=label, record_undo=True)
            finally:
                self._in_self_commit = False
        else:
            self._document = new_doc.with_bumped_revision()

    def set_linker_enabled(self, enabled: bool) -> None:
        new_doc = msgspec.structs.replace(self.linker_doc, enabled=bool(enabled))
        self._save_linker_doc(new_doc, "切换关联器总开关")

    def set_selfmap_enabled(self, enabled: bool) -> None:
        new_sm = msgspec.structs.replace(self.linker_doc.self_map, enabled=bool(enabled))
        new_doc = msgspec.structs.replace(self.linker_doc, self_map=new_sm)
        self._save_linker_doc(new_doc, "切换自映射总开关")

    def add_link_rule(
        self,
        preset_id: str,
        *,
        name: str = "",
        src_channels: Sequence[str] = (),
        dst_channels: Sequence[str] = (),
        group_label: str = "默认分组",
        params: Mapping[str, Any] | None = None,
    ) -> LinkRuleItem:
        preset = LINK_PRESET_BY_ID.get(preset_id)
        if preset is None:
            raise KeyError(f"Unknown Track Linker preset: {preset_id}")
        merged_params = preset.default_params()
        if params:
            merged_params.update(params)
        src = (
            tuple(src_channels) if src_channels else ((preset.src_type_hint,) if preset.src_type_hint else ("motor_x",))
        )
        dst = tuple(dst_channels) if dst_channels else ((preset.dst_type_hint,) if preset.dst_type_hint else ("pump",))
        raw = {
            "id": f"lnk_{uuid.uuid4().hex[:8]}",
            "name": name.strip() or preset.name,
            "enabled": True,
            "preset_id": preset.id,
            "src_channels": list(src),
            "dst_channels": list(dst),
            "params": merged_params,
            "blend_mode": "ltp",
            "group_label": group_label,
            "stagger_delay_ms": 0.0,
        }
        new_linker = msgspec.structs.replace(self.linker_doc, links=(*self.linker_doc.links, raw))
        self._save_linker_doc(new_linker, f"添加关联规则: {raw['name']}")
        return self.list_link_rules()[-1]

    def toggle_link_rule(self, rule_id: str, enabled: bool) -> bool:
        updated: list[dict[str, Any]] = []
        found = False
        for raw in self.linker_doc.links:
            row = dict(raw)
            if str(row.get("id", "")) == rule_id:
                row["enabled"] = bool(enabled)
                found = True
            updated.append(row)
        if not found:
            return False
        self._save_linker_doc(msgspec.structs.replace(self.linker_doc, links=tuple(updated)), "切换关联规则")
        return True

    def remove_link_rule(self, rule_id: str) -> bool:
        kept = tuple(r for r in self.linker_doc.links if str(r.get("id", "")) != rule_id)
        if len(kept) == len(self.linker_doc.links):
            return False
        self._save_linker_doc(msgspec.structs.replace(self.linker_doc, links=kept), "删除关联规则")
        return True

    def update_link_rule_params(self, rule_id: str, params: Mapping[str, Any]) -> bool:
        updated: list[dict[str, Any]] = []
        found = False
        for raw in self.linker_doc.links:
            row = dict(raw)
            if str(row.get("id", "")) == rule_id:
                cur_p = dict(row.get("params") or {})
                cur_p.update(params)
                row["params"] = cur_p
                found = True
            updated.append(row)
        if not found:
            return False
        self._save_linker_doc(msgspec.structs.replace(self.linker_doc, links=tuple(updated)), "更新关联规则参数")
        return True

    def update_link_rule_group(self, rule_id: str, group_label: str) -> bool:
        clean_group = group_label.strip() or "默认分组"
        updated: list[dict[str, Any]] = []
        found = False
        changed = False
        for raw in self.linker_doc.links:
            row = dict(raw)
            if str(row.get("id", "")) == rule_id:
                found = True
                if str(row.get("group_label", "默认分组")) != clean_group:
                    row["group_label"] = clean_group
                    changed = True
            updated.append(row)
        if not found:
            return False
        if not changed:
            return True
        self._save_linker_doc(msgspec.structs.replace(self.linker_doc, links=tuple(updated)), "更新关联规则分组")
        return True

    def add_selfmap_rule(
        self,
        preset_id: str,
        *,
        name: str = "",
        fixture_ids: Sequence[str] = (),
        ch_type: str = "dimmer",
        group_label: str = "默认分组",
        params: Mapping[str, Any] | None = None,
    ) -> SelfMapRuleItem:
        preset = SELFMAP_PRESET_BY_ID.get(preset_id)
        if preset is None:
            raise KeyError(f"Unknown SelfMap preset: {preset_id}")
        merged_params = preset.default_params()
        if params:
            merged_params.update(params)
        raw = {
            "id": f"sm_{uuid.uuid4().hex[:8]}",
            "name": name.strip() or preset.name,
            "enabled": True,
            "fixture_ids": list(fixture_ids),
            "ch_type": ch_type,
            "preset_id": preset.id,
            "params": merged_params,
            "group_label": group_label,
        }
        sm: SelfMapDoc = self.linker_doc.self_map
        new_sm = msgspec.structs.replace(sm, rules=(*sm.rules, raw))
        self._save_linker_doc(
            msgspec.structs.replace(self.linker_doc, self_map=new_sm), f"添加自映射规则: {raw['name']}"
        )
        return self.list_selfmap_rules()[-1]

    def toggle_selfmap_rule(self, rule_id: str, enabled: bool) -> bool:
        sm = self.linker_doc.self_map
        updated: list[dict[str, Any]] = []
        found = False
        for raw in sm.rules:
            row = dict(raw)
            if str(row.get("id", "")) == rule_id:
                row["enabled"] = bool(enabled)
                found = True
            updated.append(row)
        if not found:
            return False
        new_sm = msgspec.structs.replace(sm, rules=tuple(updated))
        self._save_linker_doc(msgspec.structs.replace(self.linker_doc, self_map=new_sm), "切换自映射规则")
        return True

    def remove_selfmap_rule(self, rule_id: str) -> bool:
        sm = self.linker_doc.self_map
        kept = tuple(r for r in sm.rules if str(r.get("id", "")) != rule_id)
        if len(kept) == len(sm.rules):
            return False
        new_sm = msgspec.structs.replace(sm, rules=kept)
        self._save_linker_doc(msgspec.structs.replace(self.linker_doc, self_map=new_sm), "删除自映射规则")
        return True

    def evaluate_link_preview(self, preset_id: str, src_value: float, params: Mapping[str, Any] | None = None) -> float:
        preset = LINK_PRESET_BY_ID.get(preset_id)
        if preset is None:
            raise KeyError(f"Unknown Track Linker preset: {preset_id}")
        merged = preset.default_params()
        if params:
            merged.update(params)
        return float(preset.evaluator(float(src_value), merged))

    def evaluate_selfmap_preview(
        self,
        preset_id: str,
        values: Sequence[float],
        params: Mapping[str, Any] | None = None,
    ) -> list[float]:
        return self._selfmap_engine.evaluate_values(preset_id, values, params)


__all__ = [
    "LINK_PRESETS",
    "LINK_PRESET_BY_ID",
    "SELFMAP_PRESETS",
    "SELFMAP_PRESET_BY_ID",
    "LinkPresetSpec",
    "LinkRuleItem",
    "LinkerViewModel",
    "PresetParamSpec",
    "SelfMapPresetSpec",
    "SelfMapRuleItem",
]
