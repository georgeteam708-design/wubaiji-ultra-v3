"""Project a document into WB3D FixtureRigEntry tables at scene configuration time.

The catalogue only supplies virtual display metadata. Control addresses always
come from the project. Nothing here opens a transport or changes the patch.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import msgspec

from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile, resolve_fixture_position_m
from wubaiji.domain.project import ProjectDocument

from ._scene_models import Appearance, SceneModels
from ._wb3d_wire_tables import as_vec3, clamp_finite
from .native_adapters import resolve_engine3d_resource_root

_LOG = logging.getLogger(__name__)
_CONTROL_FIELDS = (
    "channel_count",
    "channels",
    "function_channel_names",
    "function_channel_defaults",
    "channel_modes",
    "motor_ranges",
)
_WATER_ROLES = frozenset(
    (
        "jet",
        "fan",
        "airburst",
        "curtain",
        "film",
        "mist",
        "pump",
        "swirl",
        "vario",
        "water_flame",
        "waterscreen",
        "mist_curtain",
    )
)
_WATER_FIELDS = (
    ("height_m", "height"),
    ("nozzle_radius_m", "nozzle_radius_m"),
    ("shot_seconds", "shot"),
    ("refill_seconds", "refill"),
)


class _Joint(msgspec.Struct, frozen=True):
    semantic: str
    role: str
    axis: tuple[float, float, float]
    range: tuple[float, float]
    motion: dict[str, Any] = msgspec.field(default_factory=dict)


class _Binding(msgspec.Struct, frozen=True):
    source_definition: dict[str, Any]
    source_names_for_binding: tuple[str, ...]
    physical_family: str
    virtual_display: dict[str, Any]
    joints: tuple[_Joint, ...]
    bindings: tuple[dict[str, Any], ...]
    source_signature: str = ""


class _Catalogue(msgspec.Struct, frozen=True):
    profiles: tuple[_Binding, ...]


@lru_cache(maxsize=1)
def _catalogue(root: str) -> tuple[_Binding, ...]:
    if not root:
        return ()
    path = Path(root) / "resources" / "engine3d" / "real-device-display-bindings.json"
    try:
        return msgspec.json.decode(path.read_bytes(), type=_Catalogue).profiles
    except (OSError, msgspec.DecodeError) as exc:
        _LOG.warning("Could not load 3D display bindings, using project metadata: %s", exc)
        return ()


def _match(profile: FixtureProfile, catalogue: tuple[_Binding, ...]) -> _Binding | None:
    # Legacy definitions omit empty control maps. Never match an ID or a name fragment.
    definition = profile.to_legacy_dict()
    match = None
    for row in catalogue:
        if profile.name not in row.source_names_for_binding:
            continue
        if any(row.source_definition.get(k, {}) != definition[k] for k in _CONTROL_FIELDS):
            continue
        if match is not None and (
            match.physical_family != row.physical_family
            or match.virtual_display != row.virtual_display
            or match.joints != row.joints
            or match.bindings != row.bindings
        ):
            return None
        match = row
    return match


def _card_match(profile: FixtureProfile, catalogue: tuple[_Binding, ...]) -> _Binding | None:
    """Earlier built-in cards persisted only the channels, not every display metadata map."""
    if not profile.id.startswith("lib:"):
        return None
    for row in catalogue:
        if row.physical_family != profile.family or profile.name not in row.source_names_for_binding:
            continue
        index = row.source_names_for_binding.index(profile.name)
        key = f"lib:{row.physical_family}:{row.source_signature[:10]}:{index}"
        definition = row.source_definition
        if (
            profile.id == key
            and profile.channels == tuple(definition.get("channels", ()))
            and profile.effective_channel_count() == definition.get("channel_count")
        ):
            return row
    return None


def _joints(profile: FixtureProfile, binding: _Binding | None) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    authored = {j.semantic: j for j in binding.joints} if binding else {}
    for kind, axis in (("motor_x", (1, 0, 0)), ("motor_y", (0, 0, 1)), ("motor_z", (0, 1, 0))):
        if kind not in profile.channels:
            continue
        joint = authored.get(kind) or (authored.get("height") if kind == "motor_z" else None)
        limits = joint.range if joint else profile.motor_ranges.get(kind)
        if limits is None:
            continue
        lift = joint is not None and joint.role == "translate"
        low, high = limits
        result.append(
            {
                "kind": kind,
                "role": "lift" if lift else "rotate",
                "axis": joint.axis if joint else axis,
                "min": clamp_finite(low, -1e6, 1e6, 0),
                "max": clamp_finite(high, -1e6, 1e6, 0),
                "speed": clamp_finite(joint.motion.get("constant_speed") if joint else None, 0, 1e6, 1 if lift else 90),
            }
        )
    return result


def _water_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1e6


def _display_values(physical: dict[str, Any]) -> dict[str, Any] | None:
    override = physical.get("real_display_override")
    if isinstance(override, dict) and isinstance(values := override.get("values"), dict):
        return values
    return None


def _radius_authored(physical: dict[str, Any], values: dict[str, Any] | None) -> bool:
    water = physical.get("water")
    if isinstance(water, dict) and _water_number(water.get("nozzle_radius_m")):
        return True
    return values is not None and _water_number(values.get("nozzle_radius_m"))


def _water_values(target: dict[str, Any], source: dict[str, Any]) -> None:
    for key, native in _WATER_FIELDS:
        value = source.get(key)
        if _water_number(value):
            target[native] = value


def _default_water(profile: FixtureProfile, binding: _Binding | None) -> dict[str, Any]:
    display = binding.virtual_display if binding else {}
    # Uncatalogued pump channels use the legacy relative preview, never a measured height.
    role = display.get("water_role", "jet" if "pump" in profile.channels else "none")
    if not isinstance(role, str) or role not in _WATER_ROLES:
        return {}
    water: dict[str, Any] = {"role": role, "height": 3.0}
    _water_values(water, display)
    return water


def _source_height(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        height = float(value)
    except (OverflowError, ValueError):
        return None
    return height if math.isfinite(height) and height > 0 else None


def _instance_water(defaults: dict[str, Any], physical: dict[str, Any], kinematics: object) -> dict[str, Any]:
    water = defaults.copy()
    imported = kinematics.get("water") if isinstance(kinematics, dict) else None
    if isinstance(imported, dict):
        # A bare supply can still feed other devices, but has no outlet of its own.
        if imported.get("emitter") is False:
            return {}
        if (height := _source_height(imported.get("height"))) is not None:
            water["height"] = height
    source = physical.get("water")
    if isinstance(source, dict):
        role = source.get("role")
        if role == "none" or source.get("emitter") is False:
            return {}
        if isinstance(role, str) and role in _WATER_ROLES:
            water["role"] = role
        _water_values(water, {"height_m": source.get("relative_display_height", source.get("max_height_m"))})
        _water_values(water, source)
        for key in ("pump", "valve", "gate"):
            code = source.get(f"{key}_channel")
            if isinstance(code, str) and code:
                water[key] = code
        ranges = source.get("open_ranges")
        if isinstance(ranges, (tuple, list)):
            water["open"] = [
                [lo, hi]
                for r in ranges
                if isinstance(r, dict)
                and isinstance(lo := r.get("dmx_min", 0), int)
                and isinstance(hi := r.get("dmx_max", 255), int)
                and 0 <= lo <= hi <= 255
            ]
    if "role" not in water:
        return {}
    if values := _display_values(physical):
        _water_values(water, values)
    return water


@dataclass(slots=True)
class _ProfileRig:
    """Share static data and same-address specifications across universes for this build only."""

    family: str
    channels: tuple[tuple[int, int, str], ...]
    joints: list[dict[str, Any]]
    water: dict[str, Any]
    appearance: Appearance
    by_offset: dict[tuple[int, str], str] = field(default_factory=dict)

    def spec(self, base: int, fixture: FixtureInstance, kinematics: dict[str, Any]) -> str:
        physical = fixture.preview_physical
        key = fixture.def_id
        reference = physical.get("source_profile")
        # An explicitly scoped cohort must never borrow the definition's fallback.
        if isinstance(reference, str) and reference.startswith(key + "@"):
            key = reference
        cache_key = (base, key)
        custom = "water" in physical or "real_display_override" in physical
        if not custom and cache_key in self.by_offset:
            return self.by_offset[cache_key]
        # RigDecoder indexes the universe directly. Both slots are absolute within it.
        slots = [(base + i, base + fine if fine >= 0 else -1, kind) for i, fine, kind in self.channels]
        body: dict[str, Any] = {"channels": slots}
        if self.joints:
            body["joints"] = self.joints
        water = _instance_water(self.water, physical, kinematics.get(key))
        if water:
            body["water"] = water
        encoded = msgspec.json.encode(body).decode()
        if not custom:
            self.by_offset[cache_key] = encoded
        return encoded


def _compile(profile: FixtureProfile, catalogue: tuple[_Binding, ...], models: SceneModels | None) -> _ProfileRig:
    binding = _match(profile, catalogue)
    visual = _card_match(profile, catalogue) or binding
    if binding is None and not (
        profile.motor_ranges
        or profile.channel_modes
        or profile.function_channel_defaults
        or profile.function_channel_names
    ):
        # Restore only preview metadata for exact built-in card identities.
        # Never populate or modify the project's control definition.
        binding = visual
    family = binding.physical_family if binding else profile.family
    appearance = Appearance("")
    if models is not None:
        appearance = models.resolve(profile, family, visual.source_signature if visual else "")
    channels = tuple(
        (c.offset, c.fine_offset if c.fine_offset is not None else -1, c.channel_code.partition("#")[0])
        for c in profile.build_channel_defs()
    )
    return _ProfileRig(
        family,
        channels,
        _joints(profile, binding),
        _default_water(profile, binding),
        appearance,
    )


def _entry(
    fixture: FixtureInstance,
    doc: ProjectDocument,
    profile: FixtureProfile,
    rig: _ProfileRig,
    kinematics: dict[str, Any],
) -> dict[str, Any]:
    env = doc.substores.engine3d_state
    physical = fixture.preview_physical
    anchor = resolve_fixture_position_m(fixture, env.owned_positions)
    if "anchor_m" in physical:
        offset = as_vec3(physical["anchor_m"], (0, 0, 0))
        anchor = (anchor[0] + offset[0], anchor[1] + offset[1], anchor[2] + offset[2])
    rotation = env.owned_orientations.get(fixture.id)
    if rotation is None:
        rotation = as_vec3(physical.get("rotation_deg"), (fixture.rot_x, fixture.rot_y, fixture.rot_z))
    base = fixture.start_channel - 1
    values = _display_values(physical)
    row = {
        "id": fixture.id,
        "name": fixture.name,
        "family": rig.family,
        "device_library_id": profile.device_library_id,
        "universe": fixture.universe,
        "base_offset": base,
        "anchor": anchor,
        "rotation_deg": rotation,
        "nozzle_radius_authored": _radius_authored(physical, values),
        "spec_json": rig.spec(base, fixture, kinematics),
    }
    # Only an explicit installation choice may override the renderer's mount defaults.
    for source in (values, physical):
        if source and isinstance(mount := source.get("lamp_mount"), str) and mount in ("fixed", "frame", "sleeve"):
            row["lamp_mount"] = mount
            break
    upstream = physical.get("source_water_pump")
    if fixture.hydraulic is not None:
        row.update(fixture.hydraulic.to_legacy_dict())
    elif isinstance(upstream, str) and upstream:
        row["water_input_ids"] = (upstream,)
    return row


def _rows(document: ProjectDocument, root: str, models: SceneModels | None) -> tuple[dict[str, Any], ...]:
    if not document.fixtures:
        return ()
    catalogue = _catalogue(root)
    imported = document.substores.engine3d_state.extra.get("depence_kinematics")
    kinematics = imported if isinstance(imported, dict) else {}
    profiles = {p.id: p for p in document.fixture_profiles}
    rigs: dict[str, _ProfileRig] = {}
    rows: list[dict[str, Any]] = []
    for fixture in document.fixtures:
        profile = profiles.get(fixture.def_id)
        if not fixture.id or not profile or not profile.channels or not 1 <= fixture.universe <= 63999:
            continue
        if not 0 <= fixture.start_channel - 1 <= DMX_CHANNELS_PER_UNIVERSE - profile.effective_channel_count():
            continue
        if profile.id not in rigs:
            rigs[profile.id] = _compile(profile, catalogue, models)
        rows.append(_entry(fixture, document, profile, rigs[profile.id], kinematics))
        if models is not None:
            models.add(fixture, rigs[profile.id].appearance)
    return tuple(rows)


def build_scene_fixtures(document: ProjectDocument) -> tuple[dict[str, Any], ...]:
    """Build the WB3D rig in patch order, skipping missing or cross-universe definitions."""
    return _rows(document, resolve_engine3d_resource_root(), None)


def build_scene_rig(document: ProjectDocument) -> tuple[tuple[dict[str, Any], ...], str]:
    """Build fixtures and the corresponding model indices in a single admission pass."""
    if not document.fixtures:
        return (), ""
    root = resolve_engine3d_resource_root()
    models = SceneModels(root, document.substores.engine3d_state.extra)
    rows = _rows(document, root, models)
    return rows, models.encode()
