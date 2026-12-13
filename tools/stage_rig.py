"""Export installed WB3D bind poses for Godot. No machine-specific paths or mesh copies."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import msgspec

from tools.stage_equipment import _ENGINE, _MODELS, _vertices
from wubaiji.infrastructure._scene_models import FAMILY_DEFAULT_MODEL, _descriptor, _meshes


def _outlet_pose(model: dict[str, Any]) -> dict[str, Any]:
    outlets = model.get("outlets", [])
    if not outlets:
        return {}
    first = outlets[0]
    position = first["position_bind"]
    slot = (
        "slot_width_reference" in first
        or "water-film" in first.get("flow_shape", "")
        or "duckbill" in first.get("outlet_id", "")
    )
    result = {"outlet": position, "slot": slot and len(outlets) == 1}
    # Match NozzleScreensaver::reset. A drive crank contributes to the water
    # level, but a stationary bore is not a moving nozzle on that crank.
    for node in model["nodes"]:
        axis = node.get("axis_bind", (0, 1, 0))
        if node.get("kind") != "revolute" or abs(axis[1]) >= 0.5:
            continue
        pivot = node["pivot_bind"]
        result["pivot"] = pivot
        if (
            len(outlets) == 1
            and first["node_id"] != 0
            and abs(position[0] - pivot[0]) < 1e-5
            and abs(position[2] - pivot[2]) < 1e-5
            and position[1] > pivot[1]
        ):
            result["radius"] = position[1] - pivot[1]
        break
    return result


def build(content: Path) -> None:
    """Read the same curated assets, installation anchors and lens data as the workbench."""
    meshes = _meshes(_ENGINE)
    models = {}
    for key, _title, _category, model_id in _MODELS:
        directory = meshes[model_id].directory
        lod = "medium" if directory.parent.name == "authored_devices" else "far"
        descriptor = _descriptor(directory, lod)
        if descriptor is None:
            raise ValueError(f"Missing stage binding for {model_id}")
        metadata, _ = descriptor
        model = msgspec.json.decode((directory / "model.json").read_bytes())
        lamps = [row["lens_center_bind"] for row in model.get("lamps", ())]
        if not lamps:
            lamps = [row["position_bind"] for row in metadata["lights"]]
        # stage_equipment bakes the mesh relative to its lowest point.
        models[model_id] = {
            "equipment_id": key,
            "anchor": metadata["anchor"],
            "floor": float(_vertices(directory, lod)[:, :, 1].min()),
            "lamps": lamps,
            **_outlet_pose(model),
        }
    payload = {"schema": 1, "families": FAMILY_DEFAULT_MODEL, "models": models}
    content.mkdir(parents=True, exist_ok=True)
    (content / "rig.json").write_bytes(msgspec.json.encode(payload))
