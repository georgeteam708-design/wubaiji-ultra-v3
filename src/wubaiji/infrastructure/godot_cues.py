"""Reconcile one explicit timeline edit with the current editor session."""

from __future__ import annotations

import hashlib
import math
import re
from typing import Any

import msgspec

from wubaiji.application.commands import CompositeCommand, SetLoopRegionCommand, SetMarkersCommand
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import LoopRegion, TimelineMarker

from .godot_inbox import _inbox


class CueEdit(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    revision: str
    markers: tuple[TimelineMarker, ...]
    loop: LoopRegion | None


def revision(doc: ProjectDocument) -> str:
    """Reject conflicting timeline changes without depending on a local absolute path."""
    identity = (doc.metadata.name, tuple(f.id for f in doc.fixtures), doc.markers, doc.loop)
    return hashlib.sha256(msgspec.json.encode(identity)).hexdigest()


def edit_command(doc: ProjectDocument, payload: bytes) -> CompositeCommand:
    if len(payload) > 2 * 1024 * 1024:
        raise ValueError("标记文件超过 2 MiB")
    edit = msgspec.json.decode(payload, type=CueEdit)
    if edit.revision != revision(doc):
        raise ValueError("工程或时间线已经改变，无法合并标记")
    if len(edit.markers) > 10000 or any(
        not math.isfinite(m.t) or m.t < 0 or len(m.text) > 1024 or len(m.color) > 80 for m in edit.markers
    ):
        raise ValueError("时间线标记无效")
    loop = edit.loop
    if loop and not (0 <= loop.start < loop.end and math.isfinite(loop.end)):
        raise ValueError("时间线循环区间无效")
    return CompositeCommand((SetMarkersCommand(edit.markers), SetLoopRegionCommand(loop)), label="编辑舞台标记与循环")


def receive_cues(ctx: Any, ticket: str) -> None:
    """Apply one local, bounded cue edit to the undo stack. Never save or control outputs."""
    if not re.fullmatch("[a-f0-9]{32}", ticket):
        raise ValueError("时间线改动编号无效")
    path = _inbox() / f"{ticket}.cues"
    if path.is_symlink() or not path.is_file():
        raise ValueError("找不到时间线改动")
    with path.open("rb") as stream:
        payload = stream.read(2 * 1024 * 1024 + 1)
    command = edit_command(ctx.session.document, payload)
    ctx.commands.execute(command)
    path.unlink(missing_ok=True)
