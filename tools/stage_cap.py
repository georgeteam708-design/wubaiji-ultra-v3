"""Bake the four-lamp airburst's hinged upper barrel for stage playback.

Derived from native/wubaiji_engine3d/src/scene/airburst_cap_mesh.cpp, connector
and prepare_airburst_cap. Split the known authored parts offline instead of
discarding fragments in the live body, reflection and shadow passes. The original
closed equipment asset remains available for the workshop and older players.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

import numpy as np
from numpy.typing import NDArray

from tools.generate_worlds import ZERO, Paint, World, Y, Z, lathe, orbit
from tools.stage_equipment import _ENGINE, _optical_faces, _reference_mesh, _vertices
from tools.stage_fittings import _case, dress
from wubaiji.infrastructure._scene_models import FAMILY_DEFAULT_MODEL, _meshes

_METAL: Final[Paint] = ("Hinge", 0.70, 0.35, ZERO), (154, 161, 168)
_SEAL: Final[Paint] = ("Gasket", 0.0, 0.80, ZERO), (36, 40, 44)
_BORE: Final[Paint] = ("Bore", 0.0, 1.0, ZERO), (7, 9, 11)
_LINER: Final[Paint] = ("Liner", 0.60, 0.45, ZERO), (109, 116, 122)
# In this assembly the first unobstructed sector is +X and the pivot lies on +Z.
# The C++ solver chooses a 0.2 m shoulder clearance and a 68 mm pipe radius.
_CUT: Final = 0.068
_REACH: Final = (0.2 + _CUT) / 2 + 0.016
_PIN_RISE: Final = 0.02
_KEY: Final = "jet_air_rig"


def _fixed(body: World, split: float, detail: bool) -> None:
    n = 32 if detail else 12
    pin = split + _PIN_RISE
    bottom = split - 0.028
    for side in (-1, 1):
        z = side * 0.0195
        _case(body, ((_REACH + _CUT) / 2, bottom, z), (_REACH - _CUT, 0.018, 0.016), _METAL)
        _case(body, (_REACH, (pin + bottom) / 2, z), (0.0192, pin - bottom, 0.016), _METAL)
        lathe(body, (_REACH, pin, z), [(-0.008, 0.012), (0.008, 0.012)], _METAL, 20 if detail else 8, Z)
        if detail:
            lathe(body, (_REACH, pin, side * 0.0295), [(-0.002, 0.0096), (0.002, 0.0096)], _METAL, 20, Z)
    lathe(body, (_REACH, pin, 0), [(-0.0315, 0.005), (0.0315, 0.005)], _SEAL, 12, Z)
    # The conical skirt ends at the split plane. Bridge its wall to the open seat.
    orbit(body, (0, split - 0.005, 0), Y, 0.066, 0.047, 0.01, _METAL, n=n)
    lathe(
        body, (0, split, 0), [(0, _CUT * 1.04), (0.01, _CUT * 1.04), (0.01, _CUT * 0.8), (0.04, _CUT * 0.8)], _METAL, n
    )
    orbit(body, (0, split + 0.028, 0), Y, _CUT * 0.8, 0.008, 0.008, _SEAL, n=n, bevel=detail)
    lathe(body, (0, split, 0), [(0.0401, _CUT * 0.48), (0.0405, _CUT * 0.48)], _BORE, n)


def _moving(cap: World) -> None:
    # This whole mesh is pin-local. Godot rotates the instance about Z with no
    # per-frame mesh edits, including the cap arm, knuckle, liner and dark bore.
    y = -_PIN_RISE
    orbit(cap, (-_REACH, y + 0.0225, 0), Y, _CUT * 0.9, 0.003, 0.045, _LINER, n=24)
    lathe(cap, (-_REACH, y, 0), [(0.045, _CUT * 0.9), (0.046, _CUT * 0.9)], _BORE, 24)
    orbit(cap, (-_REACH, y + 0.07, 0), Y, 0.059, 0.032, 0.024, _METAL, n=24, bevel=True)
    _case(cap, ((_CUT - _REACH) / 2, y + 0.07, 0), (_REACH - _CUT, 0.018, 0.02), _METAL)
    _case(cap, (0, 0.025, 0), (0.0192, 0.05, 0.02), _METAL)
    lathe(cap, ZERO, [(-0.01, 0.012), (0.01, 0.012)], _METAL, 20, Z)


def _parts(directory: Path, lod: str, split: float) -> tuple[World, World | None]:
    data = _vertices(directory, lod)
    optical = _optical_faces(directory, lod, len(data))
    ranges = json.loads((directory / f"{lod}.parts.json").read_bytes())["part_ranges"]
    # The source regulator occupies the hinge's swept volume. Its authored group
    # is more precise than the native side-stub bounding-box approximation.
    stub = np.zeros(len(data), dtype=bool)
    for part in ranges:
        if part["part_id"].startswith("top_regulator."):
            start = part["first_vertex"] // 3
            stub[start : start + part["vertex_count"] // 3] = True
    points = data[:, :, :3]
    high = points[:, :, 1].max(axis=1) > split
    inside = np.hypot(points[:, :, 0], points[:, :, 2]).max(axis=1) < _CUT * 1.35
    mobile = high & inside & ~stub
    retained = ~(mobile | stub)
    if not mobile.any() or not stub.any() or optical[mobile | stub].any():
        raise ValueError("Incompatible airburst cap segmentation")
    stationary = data[retained]
    _trim_shoulder(stationary, split)
    body = _reference_mesh(stationary, optical[retained], _KEY)
    detail = lod == "high"
    if detail:
        dress(body, _KEY)
    _fixed(body, split - float(points[:, :, 1].min()), detail)
    if not detail:
        return body, None
    cap = _reference_mesh(data[mobile], optical[mobile], "Airburst cap", origin=(_REACH, split + _PIN_RISE, 0))
    _moving(cap)
    return body, cap


def _trim_shoulder(data: NDArray[np.float32], split: float) -> None:
    # This lathed section has exactly one conical span through the seam.
    # Shorten the two matching rings without opening cracks between faces.
    p = data[:, :, :3]
    crossing = (p[:, :, 1].min(axis=1) < split) & (p[:, :, 1].max(axis=1) > split)
    section = p[crossing].reshape(-1, 3)
    levels = np.unique(section[:, 1])
    if len(levels) != 2 or p[~crossing, :, 1].max() > split:
        raise ValueError("Unexpected airburst shoulder topology")
    lo, hi = levels
    lower = section[section[:, 1] == lo][0]
    upper = section[section[:, 1] == hi][0]
    r0, r1 = np.hypot(lower[0], lower[2]), np.hypot(upper[0], upper[2])
    target = r0 + (r1 - r0) * (split - lo) / (hi - lo)
    top = p[:, :, 1] > split
    p[top] *= (target / r1, 1.0, target / r1)
    p[:, :, 1][top] = split


def build(content: Path) -> None:
    """Emit two fixed LODs and one pivot-local cap shared by all airburst instances."""
    target = content / "equipment" / "live"
    (target / "lod").mkdir(parents=True, exist_ok=True)
    directory = _meshes(_ENGINE)[FAMILY_DEFAULT_MODEL["airburst"]].directory
    meta = json.loads((directory / "model.json").read_bytes())
    top = float(meta["outlets"][0]["position_bind"][1])
    # Last shoulder sample below the native 1.35 * tip reach, after stub removal.
    split = round(2.85 + (top - 2.85) * 0.2, 4)
    high, cap = _parts(directory, "high", split)
    low, _ = _parts(directory, "far", split)
    if not cap:
        raise ValueError("Missing airburst cap")
    (target / f"{_KEY}.glb").write_bytes(high.binary())
    (target / "lod" / f"{_KEY}.glb").write_bytes(low.binary())
    pin = (_REACH, split + _PIN_RISE - top, 0)
    (target / "pin.json").write_text(json.dumps(pin, allow_nan=False), encoding="utf-8")
    (target / "airburst_cap.glb").write_bytes(cap.binary())
