"""Bake the workshop's four-light OASE adaptation into the live motion catalog.

Run after stage_rig.build. The reference project places the traditional dual
assembly by its anchor, 2.351 m below the outlet. Only the replacement anchor
changes; the GLBs and all bearings use the workshop's local base datum.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any, Final

import msgspec
import numpy as np

from tools import stage_oase as geometry
from tools.generate_worlds import ZERO, X, Y, Z, add, aligned, mul
from tools.stage_rig import _outlet_pose

_KEY: Final = "jet_oase"


def _bindings() -> dict[str, Any]:
    hub = geometry.PIVOT
    nodes: list[dict[str, Any]] = [{"node_id": 0, "name": "skid", "kind": "fixed", "parent_id": None}]
    lamps = []
    followers = []
    for axis, semantic, node in ((X, "motor_x_rad", 1), (Z, "motor_y_rad", 2)):
        nodes.append(
            {
                "node_id": node,
                "name": semantic,
                "parent_id": node - 1,
                "kind": "revolute",
                "axis_bind": axis,
                "pivot_bind": hub,
                "control_semantic": semantic,
            }
        )
    for i, pivot in enumerate(geometry.LAMP_PIVOTS):
        outer = 10 + i * 4
        for node, driver, axis in ((outer, 1, X), (outer + 1, 2, Z)):
            nodes.append(
                {
                    "node_id": node,
                    "name": f"lamp_{i + 1}_{'outer' if driver == 1 else 'inner'}",
                    "parent_id": 0,
                    "kind": "authored_frame_follow",
                    "pivot_bind": pivot,
                    "axis_bind": axis,
                }
            )
            followers.append(
                {"node_id": node, "driver_node_id": driver, "target_pivot_bind": pivot, "driver_pivot_bind": hub}
            )
        lamps.append(
            {
                "lamp_id": f"lamp_{i + 1}",
                "mount_node_id": outer + 1,
                "lens_center_bind": add(pivot, mul(Y, geometry.LAMP_ARM)),
                "front_normal_bind": Y,
                "source_radius_reference": geometry.LENS_RADIUS,
            }
        )
    return {
        "schema": 1,
        "nodes": nodes,
        "lamps": lamps,
        "frame_follow": followers,
        "hose_weights": False,
        "outlets": [
            {
                "outlet_id": "comet_30_30",
                "node_id": 2,
                "position_bind": geometry.OUTLET,
                "direction_bind": Y,
                "bore_radius_reference": 0.015,
            }
        ],
    }


def _motion(*, detail: bool, nodes: set[int]) -> bytes:
    model, groups = geometry.assembly(detail=detail)
    source = model.binary()
    size = struct.unpack_from("<I", source, 12)[0]
    doc = json.loads(source[20 : 20 + size])
    chunk = bytearray(source[28 + size :])
    views = doc["bufferViews"]
    accessors = doc["accessors"]
    parts = doc["meshes"][0]["primitives"]
    found: set[int] = set()
    # Separate indices at all bearings mean the static and live meshes share
    # every vertex byte. Only an additional float2 accessor is needed per finish.
    for primitive, owners in zip(parts, groups.values(), strict=True):
        attrs = primitive["attributes"]
        n = accessors[attrs["POSITION"]]["count"]
        if n != len(owners):
            raise ValueError("Incomplete OASE vertex ownership")
        found.update(owners)
        uv = np.zeros((n, 2), "<f4")
        uv[:, 0] = np.frombuffer(owners, np.uint8)
        attrs["TEXCOORD_0"] = len(accessors)
        accessors.append({"bufferView": len(views), "count": n, "componentType": 5126, "type": "VEC2"})
        views.append({"buffer": 0, "byteOffset": len(chunk), "byteLength": uv.nbytes, "target": 34962})
        chunk.extend(uv.tobytes())
    if found != nodes:
        raise ValueError("OASE motion groups disagree with the stage description")
    doc["buffers"][0]["byteLength"] = len(chunk)
    meta = aligned(json.dumps(doc, separators=(",", ":"), allow_nan=False).encode(), b" ")
    return (
        struct.pack("<4sIII4s", b"glTF", 2, 28 + len(meta) + len(chunk), len(meta), b"JSON")
        + meta
        + struct.pack("<I4s", len(chunk), b"BIN\0")
        + bytes(chunk)
    )


def build(content: Path) -> None:
    """Append the replacement model without overriding existing family choices."""
    path = content / "rig.json"
    rig = msgspec.json.decode(path.read_bytes())
    if rig.get("schema") != 1:
        raise ValueError("Unsupported stage bindings")
    previous = rig["models"][rig["families"]["two_axis_jet"]]
    target = content / "equipment" / "motion"
    (target / "lod").mkdir(parents=True, exist_ok=True)
    data = _bindings()
    nodes = {node["node_id"] for node in data["nodes"]}
    for detail, folder in ((True, target), (False, target / "lod")):
        (folder / f"{_KEY}.glb").write_bytes(_motion(detail=detail, nodes=nodes))
    (target / f"{_KEY}.json").write_bytes(msgspec.json.encode(data))
    # Preserve placement of the original hydraulic outlet, not the pump feet.
    anchor = [
        new - old + base
        for new, old, base in zip(geometry.OUTLET, previous["outlet"], previous.get("anchor", ZERO), strict=True)
    ]
    rig["models"][_KEY] = {
        "equipment_id": _KEY,
        "anchor": anchor,
        "floor": 0.0,
        "lamps": [lamp["lens_center_bind"] for lamp in data["lamps"]],
        **_outlet_pose(data),
    }
    path.write_bytes(msgspec.json.encode(rig))
