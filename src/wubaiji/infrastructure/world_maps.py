"""Project-owned world choice. Only a stable map key is saved, never the installation path."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import msgspec

from wubaiji.application.landscape import MODELS
from wubaiji.domain.project import ProjectDocument

from .native_adapters import resolve_engine3d_resource_root
from .world_environments import WORLDS


def world_key(doc: ProjectDocument) -> str:
    raw = doc.substores.engine3d_state.environment_art.get("world_map")
    return next((entry.key for entry in WORLDS if entry.key == raw), "")


def with_world(doc: ProjectDocument, key: str) -> ProjectDocument:
    if key and not any(w.key == key for w in WORLDS):
        raise ValueError("未知的舞台地图")
    state = doc.substores.engine3d_state
    art = dict(state.environment_art)
    if key:
        art["world_map"] = key
    else:
        art.pop("world_map", None)
    updated = msgspec.structs.replace(state, environment_art=art)
    return msgspec.structs.replace(doc, substores=msgspec.structs.replace(doc.substores, engine3d_state=updated))


def piece_uri(piece: str) -> str:
    if piece not in MODELS:
        raise ValueError("unknown-landscape-piece")
    root = resolve_engine3d_resource_root()
    if not root:
        raise FileNotFoundError("缺少地形模型目录")
    return (Path(root) / "assets" / "worlds" / "brush" / f"{piece}.glb").resolve(strict=True).as_uri()


def scenery(key: str) -> dict[str, Any]:
    world = next(w for w in WORLDS if w.key == key)
    root = resolve_engine3d_resource_root()
    if not root:
        raise FileNotFoundError("缺少世界资源目录")
    path = (Path(root) / "assets" / "worlds" / f"{key}.glb").resolve(strict=True)
    return {
        "id": f"wbj.world/{key}",
        "name": world.name,
        "asset_path": path.as_uri(),
        "scale": (1.0,) * 3,
        "visible": True,
        "locked": True,
        "position": (0.0,) * 3,
        "rotation_deg": (0.0,) * 3,
    }
