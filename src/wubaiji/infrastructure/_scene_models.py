"""Translate packaged device appearances to WB3D's shared model table.

Only the installed manifest may supply paths. Project records select identifiers,
never mesh URLs or shader parameters. A family fallback is a visual approximation.
"""

from __future__ import annotations

import logging
import math
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

import msgspec

from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile

_LOG = logging.getLogger(__name__)
type Row = dict[str, Any]

FAMILY_DEFAULT_MODEL: Final[dict[str, str]] = {
    "two_axis_jet": "numeric2d_short_neck_upright_lamps_v9c_rigid_display_no_hose_candidate",
    "fan_jet": "duckbill3d_direct_mount_upright_lamps_v9c_fullrange_follow_candidate",
    "three_axis_fan": "phoenix3d_direct_mount_upright_lamps_v9c_fullrange_follow_candidate",
    "axial_vario": "vario_six_fixed_lamps_visual_freeze_v3_candidate",
    "airburst": "airburst_four_fixed_lamps_visual_freeze_v3_candidate",
    "luminaire": "authored_rgbw_lamp_v1",
    "lift_luminaire": "authored_winch_tube_v1",
    "pump": "authored_pump_body_v1",
    "water_film": "duckbill_single_axis_source_range_authored_supports_v1_candidate",
    "hollow_jet": "fixed_hollowjet_three_disk_lamps_candidate",
    "mdd_three_axis": "authored_three_axis_jet_v1",
    "reversible_vario": "reversible_vario_seven_fixed_source_lamps_authored_v1_candidate",
}
DEMO_MODEL: Final = "authored_dual_axis_jet_v1"
DEMO_SOURCE: Final = "original-film-two-axis-demo-v1"
_GROUPS = ("whole-rig-models", "integrated_devices_candidate", "authored_devices", "patent_devices")
_LODS = ("high", "medium", "far")
# The manifest counts unindexed vertices. Allow for GPU attributes, indexing,
# auxiliary LOD buffers and the load-time copy. Native screen LOD still applies.
_SHARED_BUDGET = 160 * 1024 * 1024
_BYTES_PER_VERTEX = 96
_DRAW_BUDGET = 8_000_000
_SOURCES = {
    "motor_x_rad": "motor_x",
    "motor_y_rad": "motor_y",
    "device_z_rad": "motor_z",
    "yaw_rad": "motor_z",
    "height_m": "motor_z",
}
# Lens centres and radii measured from the bundled authored optical surfaces.
# These two meshes have no model.lamps entries for the native light pass.
_LENSES = {
    "authored_rgbw_lamp_v1": (0, 0.115, 0.059),
    "authored_winch_tube_v1": (1, -0.65, 0.025),
}


def _read(path: Path) -> Row:
    return msgspec.json.decode(path.read_bytes().removeprefix(b"\xef\xbb\xbf"), type=dict[str, Any])


@lru_cache(maxsize=2)
def _catalogue(engine_dir: Path) -> tuple[dict[str, str], dict[str, tuple[int, ...]], dict[str, Any]]:
    result: dict[str, str] = {}
    groups: dict[str, tuple[int, ...]] = {}
    anchors: dict[str, Any] = {}
    for file, section, key in (
        ("whole-rig-defaults.json", "rules", "asset_id"),
        ("integrated-reference-displays.json", "records", "model_id"),
    ):
        try:
            for row in _read(engine_dir / file)[section]:
                signature, model = row["source_signature"], row[key]
                if not isinstance(signature, str) or not isinstance(model, str) or signature in result:
                    continue
                result[signature] = model
                if "reference_policy" in row:
                    policy = row["reference_policy"]
                    anchors[model] = policy["installation_anchor_bind"]
                    groups[signature] = tuple(entry["group_index"] for entry in policy["lamp_group_mapping"])
                else:
                    groups[signature] = tuple(row["lamp_group_indices"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            _LOG.warning("Missing or invalid device defaults in %s: %s", file, exc)
    return result, groups, anchors


def signature_models(engine_dir: Path) -> dict[str, str]:
    return _catalogue(engine_dir)[0].copy()


@dataclass(frozen=True, slots=True)
class _Mesh:
    directory: Path
    counts: dict[str, int]


@lru_cache(maxsize=2)
def _meshes(engine_dir: Path) -> dict[str, _Mesh]:
    result: dict[str, _Mesh] = {}
    try:
        rows = _read(engine_dir / "mesh_manifest.json")["models"]
        for row in rows:
            key, group = row["model_id"], row["group"]
            if group not in _GROUPS or not isinstance(key, str) or not key.replace("_", "").replace("-", "").isalnum():
                continue
            counts = {lod: int(row["lods"][lod]["vertex_count"]) for lod in _LODS if lod in row["lods"]}
            # The same display may be packaged both as a complete rig and as a reference.
            if counts and all(v > 0 for v in counts.values()) and (key not in result or group == "whole-rig-models"):
                result[key] = _Mesh(engine_dir / group / key, counts)
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        _LOG.warning("Missing or invalid packaged mesh manifest: %s", exc)
    return result


def _levels(meshes: dict[str, _Mesh], usage: Counter[str]) -> dict[str, str]:
    options = {key: list(meshes[key].counts) for key in usage}
    # Reduce the most expensive contributor until both budgets fit. This loop
    # is bounded by the number of installed variants, independent of rig size.
    while True:
        counts = {key: meshes[key].counts[lods[0]] for key, lods in options.items()}
        shared = sum(counts.values()) * _BYTES_PER_VERTEX
        draw = sum(count * usage[key] for key, count in counts.items())
        if shared <= _SHARED_BUDGET and draw <= _DRAW_BUDGET:
            break
        savings = {
            key: (counts[key] - meshes[key].counts[lods[1]]) * (usage[key] if draw > _DRAW_BUDGET else 1)
            for key, lods in options.items()
            if len(lods) > 1
        }
        if not savings:
            break
        # Keep each class at least medium before sacrificing close-up detail.
        options[max(savings, key=lambda key: (options[key][0] == "high", savings[key]))].pop(0)
    return {key: lods[0] for key, lods in options.items()}


@lru_cache(maxsize=64)
def _descriptor(directory: Path, lod: str) -> tuple[Row, tuple[str, ...]] | None:
    try:
        model = _read(directory / "model.json")
        parts = _read(directory / f"{lod}.parts.json")
        blob = (directory / parts["bin_ref"]).resolve(strict=True)
        if not blob.is_relative_to((directory.parent.parent / "_blobs").resolve()) or not blob.is_file():
            return None
        lamps = [lamp["lamp_id"] for lamp in model.get("lamps", ())]
        policy_file = directory / "admission_policy.json"
        policy = _read(policy_file).get("optical_parts_by_lod", {}) if policy_file.is_file() else {}
        optical: dict[str, str] = {r["part_id"]: r["lamp_id"] for r in policy.get(lod, ())}
        for part in parts["part_ranges"]:
            if part.get("material") != "lens":
                continue
            pid = part["part_id"]
            lamp = pid.partition(".")[0]
            if not lamps:
                lamps.append(lamp)
            optical.setdefault(pid, lamp if lamp in lamps else lamps[0])
        semantics = tuple(
            dict.fromkeys(n["control_semantic"] for n in model["nodes"] if n.get("control_semantic") in _SOURCES)
        )
        anchor = _catalogue(directory.parent.parent)[2].get(directory.name, (0.0, 0.0, 0.0))
        lights = []
        if directory.name in _LENSES:
            node, y, radius = _LENSES[directory.name]
            lights.append({"node_id": node, "position_bind": (0.0, y, 0.0), "source_radius_reference": radius})
        return {
            "kind": "whole" if directory.parent.name == "whole-rig-models" else "reference",
            "url": directory.resolve().as_uri() + "/",
            "lod": lod,
            "optical": optical,
            "lamps": lamps,
            "lights": lights,
            "anchor": anchor,
        }, semantics
    except (OSError, ValueError, KeyError, TypeError) as exc:
        _LOG.warning("Could not load packaged %s model %s: %s", lod, directory.name, exc)
        return None


@dataclass(frozen=True, slots=True)
class Appearance:
    asset: str
    substitute: bool = False
    groups: tuple[int, ...] = ()


def _object(value: Any) -> Row:
    return value if isinstance(value, dict) else {}


def _rows(value: Any) -> tuple[Row, ...]:
    return tuple(v for v in value if isinstance(v, dict)) if isinstance(value, (list, tuple)) else ()


def _instance(
    index: int, asset: str, descriptor: Row, semantics: tuple[str, ...], binding: Row, indices: dict[str, int]
) -> Row:
    requested = {
        row["rig_semantic"]: row for row in _rows(binding.get("joints")) if isinstance(row.get("rig_semantic"), str)
    }
    joints = []
    for name in semantics:
        row = requested.get(name, {})
        source = row.get("source_semantic", _SOURCES[name])
        if source in _SOURCES.values():
            joints.append({"semantic": name, "source": source, "sign": -1 if row.get("sign") == -1 else 1})
    scale = binding.get("authored_display_scale", 1.0)
    if not isinstance(scale, (int, float)) or not 0 < scale <= 1e4 or not math.isfinite(scale):
        scale = 1.0
    lamps = descriptor["lamps"]
    groups = binding.get("lamp_group_indices")
    if (
        not isinstance(groups, (list, tuple))
        or len(groups) != len(lamps)
        or not all(type(v) is int and 0 <= v < 512 for v in groups)
    ):
        groups = [0] * len(lamps)
    heads = _rows(_object(binding.get("package_lamps")).get("head_sources"))
    owners = {str(r.get("lamp_id")): indices.get(str(r.get("source_fixture_id")), -1) for r in heads}
    return {
        "fixture": index,
        "asset": asset,
        "scale": scale,
        "joints": joints,
        "groups": groups,
        "heads": [owners.get(lamp, -1) for lamp in lamps] if owners else [],
    }


class SceneModels:
    """Request only models referenced by admitted fixtures and share their descriptions."""

    def __init__(self, root: str, extra: Row) -> None:
        self._directory = Path(root) / "resources" / "engine3d"
        self._meshes = _meshes(self._directory) if root else {}
        self._whole = {
            str(b["fixture_id"]): b
            for b in _rows(_object(extra.get("whole_rigs")).get("bindings"))
            if "fixture_id" in b and isinstance(b.get("asset_id"), str)
        }
        self._requests: list[tuple[str, Appearance]] = []

    def resolve(self, profile: FixtureProfile, family: str, signature: str) -> Appearance:
        explicit = profile.device_library_id
        if explicit in (DEMO_MODEL, DEMO_SOURCE) or profile.id == f"lib:demo:{DEMO_SOURCE}":
            return Appearance(DEMO_MODEL, True)
        matched = _catalogue(self._directory)[0].get(signature) if signature and self._meshes else None
        if matched and (not explicit or explicit == matched or explicit not in self._meshes):
            return Appearance(matched, groups=_catalogue(self._directory)[1].get(signature, ()))
        fallback = FAMILY_DEFAULT_MODEL.get(family, "")
        if explicit in self._meshes:
            return Appearance(explicit, explicit == fallback and family != "three_axis_fan")
        if family == "three_axis_fan" and profile.id == f"lib:ref:{fallback[:18]}":
            return Appearance(fallback)
        # In old projects a water film may be an entire row of closely spaced
        # emitters. The wide single-axis display is only for a picked library card.
        if family == "water_film" and not (signature and profile.id.startswith("lib:water_film:")):
            return Appearance("")
        return Appearance(fallback, True)

    def add(self, fixture: FixtureInstance, appearance: Appearance) -> None:
        if fixture.id in self._whole:
            appearance = Appearance(self._whole[fixture.id]["asset_id"])
        elif "device_library" in fixture.preview_physical:
            library = _object(fixture.preview_physical["device_library"])
            reference = _object(library.get("integrated_reference"))
            if isinstance(reference.get("model_id"), str):
                appearance = Appearance(reference["model_id"])
        self._requests.append((fixture.id, appearance))

    def _packaged_heads(self, assets: dict[str, Row]) -> set[str]:
        # A lamp owned by a packaged rig still contributes its own channels.
        # Its body is already present in the parent mesh.
        owned: set[str] = set()
        for fid, appearance in self._requests:
            if fid not in self._whole or appearance.asset not in assets:
                continue
            package = _object(self._whole[fid].get("package_lamps"))
            lamps = assets[appearance.asset]["lamps"]
            for row in _rows(package.get("head_sources")):
                source = row.get("source_fixture_id")
                if isinstance(source, str) and source not in self._whole and row.get("lamp_id") in lamps:
                    owned.add(source)
        return owned

    def encode(self) -> str:
        if not self._requests:
            return ""
        usage = Counter(a.asset for _, a in self._requests if a.asset in self._meshes)
        levels = _levels(self._meshes, usage)
        assets: dict[str, Row] = {}
        semantics: dict[str, tuple[str, ...]] = {}
        for key, chosen in levels.items():
            mesh = self._meshes[key]
            for lod in _LODS[_LODS.index(chosen) :]:
                if lod in mesh.counts and (data := _descriptor(mesh.directory, lod)) is not None:
                    assets[key], semantics[key] = data
                    break
        indices = {fid: i for i, (fid, _) in enumerate(self._requests)} if self._whole else {}
        heads = self._packaged_heads(assets) & indices.keys() if indices else set()
        instances: list[Row] = []
        defaults: dict[Appearance, Row] = {}
        substitutes = 0
        for i, (fid, appearance) in enumerate(self._requests):
            key = appearance.asset
            if fid in heads or key not in assets:
                continue
            if fid in self._whole:
                instance = _instance(i, key, assets[key], semantics[key], self._whole[fid], indices)
            else:
                if appearance not in defaults:
                    binding = {"lamp_group_indices": appearance.groups}
                    defaults[appearance] = _instance(i, key, assets[key], semantics[key], binding, {})
                instance = {**defaults[appearance], "fixture": i}
            instances.append(instance)
            substitutes += int(appearance.substitute)
        used = {instance["asset"] for instance in instances}
        assets = {k: v for k, v in assets.items() if k in used}
        coverage = {
            "matched": len(instances) - substitutes,
            "substitutes": substitutes,
            "packaged_heads": len(heads),
            "unmatched": len(self._requests) - len(instances) - len(heads),
            "lods": dict(Counter(value["lod"] for value in assets.values())),
            "vertices": sum(self._meshes[k].counts[v["lod"]] for k, v in assets.items()),
        }
        return msgspec.json.encode({"assets": assets, "instances": instances, "coverage": coverage}).decode()
