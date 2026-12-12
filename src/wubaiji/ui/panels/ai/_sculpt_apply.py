"""Pure headless proposal-to-ProjectDocument diff application helpers for AI Panel & Micro-Sculpt.

STRICTLY ZERO PySide6 / Qt imports, ZERO IO, ZERO global mutable state.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, TypeIs

import httpx
import msgspec

from wubaiji.application.commands import get_document_tracks, with_document_tracks
from wubaiji.domain.ai import AIPlanProposal, AIPlanStep, LocalModelManifest
from wubaiji.domain.effects import ClipPostProgram
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, Track
from wubaiji.infrastructure.ai.providers import (
    OpenAICompatibleProvider,
    ProviderConfig,
    is_loopback_host,
    validate_provider_base_url,
)

_READ_ONLY_PREFIXES: Final[tuple[str, ...]] = (
    "get_",
    "list_",
    "inspect_",
    "read_",
    "query_",
    "search_",
    "describe_",
)
_SCULPT_OPS: Final[frozenset[str]] = frozenset({"set", "add", "scale"})


def is_read_only_action(action: str) -> bool:
    """Return True when an AI/MCP step action is purely read-only."""
    norm = str(action or "").strip().lower()
    return bool(norm) and norm.startswith(_READ_ONLY_PREFIXES)


def _is_rejected_proposal(proposal: AIPlanProposal) -> bool:
    if proposal.mode_id == "full_song_auto_choreography":
        return True
    return any(str(step.arguments.get("decision") or "").strip().lower() == "reject" for step in proposal.steps)


def _is_num(val: object) -> TypeIs[int | float]:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _apply_timing_args(timing: Any, args: Mapping[str, Any]) -> Any:
    shift_ms = args.get("shift_ms")
    if _is_num(shift_ms):
        new_start = max(0.0, min(86_400.0, timing.start_time + float(shift_ms) / 1000.0))
        timing = msgspec.structs.replace(timing, start_time=new_start)

    rate_cent = args.get("rate_cent")
    playback_rate = args.get("playback_rate")
    if _is_num(rate_cent) and float(rate_cent) > 0:
        timing = msgspec.structs.replace(timing, playback_rate=max(0.001, float(rate_cent) / 100.0))
    elif _is_num(playback_rate) and float(playback_rate) > 0:
        timing = msgspec.structs.replace(timing, playback_rate=max(0.001, float(playback_rate)))

    duration = args.get("duration")
    if _is_num(duration) and float(duration) >= 0.0:
        timing = msgspec.structs.replace(timing, duration=float(duration))
    return timing


def _apply_fade_args(fade: Any, args: Mapping[str, Any]) -> Any:
    fade_in_ms = args.get("fade_in_ms")
    fade_in_s = args.get("fade_in")
    if _is_num(fade_in_ms):
        fade = msgspec.structs.replace(fade, fade_in=max(0.0, float(fade_in_ms) / 1000.0))
    elif _is_num(fade_in_s):
        fade = msgspec.structs.replace(fade, fade_in=max(0.0, float(fade_in_s)))

    fade_out_ms = args.get("fade_out_ms")
    fade_out_s = args.get("fade_out")
    if _is_num(fade_out_ms):
        fade = msgspec.structs.replace(fade, fade_out=max(0.0, float(fade_out_ms) / 1000.0))
    elif _is_num(fade_out_s):
        fade = msgspec.structs.replace(fade, fade_out=max(0.0, float(fade_out_s)))

    curve = args.get("curve")
    if isinstance(curve, str) and curve.strip():
        fade = msgspec.structs.replace(fade, transition_curve_out=curve.strip())
    return fade


def _apply_step_to_clip(clip: Clip, step: AIPlanStep) -> Clip:
    args = step.arguments
    if not args:
        return clip
    timing = _apply_timing_args(clip.timing, args)
    fade = _apply_fade_args(clip.fade, args)
    post = clip.post
    raw_post = args.get("post_program")
    if isinstance(raw_post, Mapping):
        prog = ClipPostProgram.from_legacy_dict(dict(raw_post))
        post = _upsert_clip_post_program(post, prog)
    return msgspec.structs.replace(clip, timing=timing, fade=fade, post=post)


def _upsert_clip_post_program(post: Any, program: ClipPostProgram) -> Any:
    existing = [p for p in post.post_process_programs if p.name != program.name]
    existing.append(program)
    return msgspec.structs.replace(post, post_process_programs=tuple(existing))


def _apply_clip_updates(
    doc: ProjectDocument,
    proposal: AIPlanProposal,
    target_clip_id: str,
) -> ProjectDocument:
    target_ids: set[str] = set()
    if target_clip_id:
        target_ids.add(target_clip_id)
    for step in proposal.steps:
        if step.target_id:
            target_ids.add(step.target_id)
        arg_cid = step.arguments.get("clip_id")
        if isinstance(arg_cid, str) and arg_cid.strip():
            target_ids.add(arg_cid.strip())
    if not target_ids:
        return doc

    tracks = get_document_tracks(doc)
    changed = False
    new_tracks: list[Track] = []
    for tr in tracks:
        new_clips: list[Clip] = []
        for clip in tr.clips:
            updated = clip
            if clip.id in target_ids:
                if proposal.post_program is not None:
                    updated = msgspec.structs.replace(
                        updated,
                        post=_upsert_clip_post_program(updated.post, proposal.post_program),
                    )
                if proposal.effect_program is not None:
                    updated = msgspec.structs.replace(
                        updated,
                        effect=msgspec.structs.replace(updated.effect, effect_program_v3=proposal.effect_program),
                    )
                for step in proposal.steps:
                    if not step.target_id or step.target_id == clip.id:
                        updated = _apply_step_to_clip(updated, step)
                if updated != clip:
                    changed = True
            new_clips.append(updated)
        new_tracks.append(msgspec.structs.replace(tr, clips=tuple(new_clips)))

    return with_document_tracks(doc, new_tracks) if changed else doc


def _iter_channel_edits(step: AIPlanStep) -> list[tuple[str, str, int]]:
    args = step.arguments
    out: list[tuple[str, str, int]] = []
    raw_list = args.get("edits") if "edits" in args else args.get("e")
    if isinstance(raw_list, Sequence) and not isinstance(raw_list, (str, bytes)):
        for item in raw_list:
            parsed = _parse_edit_item(item)
            if parsed is not None:
                out.append(parsed)
    raw_channels = args.get("channels")
    if isinstance(raw_channels, Mapping):
        for ch, val in raw_channels.items():
            if _is_num(val):
                out.append((str(ch), "set", round(val)))
    raw_val = args.get("value")
    if "channel" in args and _is_num(raw_val):
        out.append((str(args["channel"]), str(args.get("op") or "set"), round(float(raw_val))))
    raw_v = args.get("v")
    if "ch" in args and "op" in args and _is_num(raw_v):
        out.append((str(args["ch"]), str(args["op"]), round(float(raw_v))))
    return out


def _parse_edit_item(item: Any) -> tuple[str, str, int] | None:
    if isinstance(item, Sequence) and not isinstance(item, (str, bytes)) and len(item) == 3:
        ch, op, val = item[0], item[1], item[2]
        if str(op) in _SCULPT_OPS and _is_num(val):
            return str(ch), str(op), round(val)
        return None
    if not isinstance(item, Mapping):
        return None
    ch_raw = item.get("ch", item.get("c"))
    if not isinstance(ch_raw, str) or not ch_raw:
        return None
    if "op" in item and "v" in item and str(item["op"]) in _SCULPT_OPS:
        val = item["v"]
        if _is_num(val):
            return ch_raw, str(item["op"]), round(val)
    for op_key in _SCULPT_OPS:
        raw_op_val = item.get(op_key)
        if op_key in item and _is_num(raw_op_val):
            return ch_raw, op_key, round(float(raw_op_val))
    return None


def _apply_channel_edits(
    doc: ProjectDocument,
    proposal: AIPlanProposal,
    target_fixture_ids: Sequence[str],
) -> ProjectDocument:
    edits: list[tuple[str, str, int]] = []
    for step in proposal.steps:
        edits.extend(_iter_channel_edits(step))
    if not edits:
        return doc

    fids = tuple(str(f) for f in target_fixture_ids if str(f).strip()) or ("selection",)
    prog_extra = dict(doc.substores.programmer_state.extra)
    cells: dict[str, int] = dict(prog_extra.get("sculpted_cells") or {})
    changed = False
    for fid in fids:
        for ch, op, val in edits:
            key = f"{fid}:{ch}"
            before = int(cells.get(key, 0))
            if op == "set":
                raw_after = val
            elif op == "add":
                raw_after = before + val
            else:
                raw_after = round(before * (val / 100.0))
            after = max(0, min(255, int(raw_after)))
            if cells.get(key) != after:
                cells[key] = after
                changed = True
    if not changed:
        return doc
    prog_extra["sculpted_cells"] = cells
    new_prog = msgspec.structs.replace(doc.substores.programmer_state, extra=prog_extra)
    new_sub = msgspec.structs.replace(doc.substores, programmer_state=new_prog)
    return msgspec.structs.replace(doc, substores=new_sub)


def _apply_effect_program_store(doc: ProjectDocument, proposal: AIPlanProposal) -> ProjectDocument:
    if proposal.effect_program is None:
        return doc
    programs = dict(doc.substores.effect_ai_programs.programs)
    key = proposal.proposal_id or proposal.effect_program.name or "ai_effect"
    programs[key] = proposal.effect_program.to_legacy_dict()
    new_store = msgspec.structs.replace(doc.substores.effect_ai_programs, programs=programs)
    new_sub = msgspec.structs.replace(doc.substores, effect_ai_programs=new_store)
    return msgspec.structs.replace(doc, substores=new_sub)


def apply_proposal_to_document(
    doc: ProjectDocument,
    proposal: AIPlanProposal,
    *,
    prompt: str = "",
    target_fixture_ids: Sequence[str] = (),
    target_clip_id: str = "",
    target_track_id: str = "",
    record_fallback: bool = True,
) -> tuple[ProjectDocument, bool]:
    """Apply an `AIPlanProposal` immutably onto `doc`, returning `(new_doc, mutated)`."""
    if _is_rejected_proposal(proposal):
        return doc, False

    has_programs = proposal.effect_program is not None or proposal.post_program is not None
    if proposal.steps and not has_programs and all(is_read_only_action(s.action) for s in proposal.steps):
        return doc, False

    updated = _apply_clip_updates(doc, proposal, target_clip_id)
    updated = _apply_channel_edits(updated, proposal, target_fixture_ids)
    updated = _apply_effect_program_store(updated, proposal)

    if updated == doc and record_fallback and (proposal.steps or proposal.summary.strip()):
        prog_extra = dict(updated.substores.programmer_state.extra)
        prog_extra["last_ai_sculpt"] = {
            "proposal_id": proposal.proposal_id,
            "mode_id": proposal.mode_id,
            "prompt": prompt.strip(),
            "summary": proposal.summary,
            "target_fixture_ids": list(target_fixture_ids),
            "target_clip_id": target_clip_id,
            "target_track_id": target_track_id,
            "actions": [s.action for s in proposal.steps],
        }
        new_prog = msgspec.structs.replace(updated.substores.programmer_state, extra=prog_extra)
        new_sub = msgspec.structs.replace(updated.substores, programmer_state=new_prog)
        updated = msgspec.structs.replace(updated, substores=new_sub)

    return updated, updated != doc


@dataclass(frozen=True, slots=True)
class AIProviderOption:
    """Normalized selectable AI provider entry (no binary local/deepseek hardcoding)."""

    provider_id: str
    display_name: str
    kind: str  # local_vulkan | deepseek | openai_compatible | custom
    base_url: str
    model_id: str
    available: bool = True
    supports_grammar: bool = False
    is_custom: bool = False


def build_custom_openai_provider(
    base_url: str,
    model_id: str,
    api_key: str = "",
) -> tuple[OpenAICompatibleProvider, AIProviderOption]:
    """Validate endpoint URL, construct `OpenAICompatibleProvider`, and build its UI option."""
    raw_url = base_url.strip() or "http://127.0.0.1:8080/v1"
    normalized_url = validate_provider_base_url(
        raw_url,
        require_loopback=False,
        allow_insecure_local_http=True,
    )
    model_clean = model_id.strip() or "custom-model"
    key_clean = api_key.strip()
    host = httpx.URL(normalized_url).host or ""
    use_loopback = (not key_clean) and is_loopback_host(host)

    cfg = ProviderConfig(
        provider_id="custom_openai",
        base_url=normalized_url,
        default_model=model_clean,
        api_key=key_clean,
        supports_grammar=False,
        require_loopback=use_loopback,
        allow_insecure_local_http=True,
    )
    provider = OpenAICompatibleProvider(cfg)
    opt = AIProviderOption(
        provider_id="custom_openai",
        display_name=f"自定义 OpenAI 兼容 ({model_clean})",
        kind="openai_compatible",
        base_url=normalized_url,
        model_id=model_clean,
        available=provider.is_available(),
        supports_grammar=provider.supports_grammar,
        is_custom=True,
    )
    return provider, opt


def collect_provider_options(
    registry: Any,
    *,
    default_qwen_model_id: str,
    custom_endpoint_url: str,
    custom_model_id: str,
) -> list[AIProviderOption]:
    """Enumerate registered providers from `registry` plus baseline discoverable options."""
    items: list[AIProviderOption] = []
    seen: set[str] = set()
    if registry is not None and hasattr(registry, "list_providers"):
        for prov in registry.list_providers():
            pid = str(getattr(prov, "provider_id", "unknown"))
            seen.add(pid)
            manifest: LocalModelManifest | None = (
                prov.active_local_manifest() if hasattr(prov, "active_local_manifest") else None
            )
            cfg = getattr(prov, "config", None)
            is_custom = pid == "custom_openai"
            base_url = (
                manifest.base_url
                if manifest is not None
                else (str(getattr(cfg, "base_url", "") or "") if cfg is not None else "")
            )
            model_id = (
                manifest.identity
                if manifest is not None
                else (str(getattr(cfg, "default_model", "") or pid) if cfg is not None else pid)
            )
            display_name = (
                f"自定义 OpenAI 兼容 ({model_id})" if is_custom else (manifest.label if manifest is not None else pid)
            )
            items.append(
                AIProviderOption(
                    provider_id=pid,
                    display_name=display_name,
                    kind="local_vulkan" if manifest is not None else "openai_compatible",
                    base_url=base_url,
                    model_id=model_id,
                    available=bool(prov.is_available()) if hasattr(prov, "is_available") else True,
                    supports_grammar=bool(getattr(prov, "supports_grammar", False)),
                    is_custom=is_custom,
                )
            )

    defaults = (
        AIProviderOption(
            provider_id="local_qwen4",
            display_name="本机 Vulkan · Qwen4 35B-A3B UD-IQ4_XS",
            kind="local_vulkan",
            base_url="http://127.0.0.1:8080/v1",
            model_id=default_qwen_model_id,
            available="local_qwen4" in seen,
            supports_grammar=True,
        ),
        AIProviderOption(
            provider_id="deepseek",
            display_name="DeepSeek API",
            kind="deepseek",
            base_url="https://api.deepseek.com/v1",
            model_id="deepseek-chat",
            available="deepseek" in seen,
            supports_grammar=False,
        ),
        AIProviderOption(
            provider_id="custom_openai",
            display_name=f"自定义 OpenAI 兼容 ({custom_model_id})",
            kind="openai_compatible",
            base_url=custom_endpoint_url,
            model_id=custom_model_id,
            available=True,
            supports_grammar=False,
            is_custom=True,
        ),
    )
    for opt in defaults:
        if opt.provider_id not in seen:
            items.append(opt)
            seen.add(opt.provider_id)
    return items


__all__ = [
    "AIProviderOption",
    "apply_proposal_to_document",
    "build_custom_openai_provider",
    "collect_provider_options",
    "is_read_only_action",
]
