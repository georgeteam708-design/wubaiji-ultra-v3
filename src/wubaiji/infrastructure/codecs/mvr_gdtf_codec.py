"""Headless MVR 1.6, GDTF 1.2, and MVR-xchange (DIN SPEC 15801) codecs.

Zero Qt imports, zero UI dialogs. Coordinate round-trip preserves sub-0.1 mm
precision between Y-up scene metres, legacy centimetres and MVR Z-up millimetres.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import tempfile
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import pygdtf

from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile, resolve_fixture_position_m
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.infrastructure.codecs.depence_codec import parse_xml_bytes_safe, validate_zip_member_info
from wubaiji.ports.registries import CodecDescriptor, CodecExportResult, CodecImportResult

_PROFILE_NAMESPACE: Final[uuid.UUID] = uuid.UUID("b1c63e2c-f459-4926-8940-91003572b965")
_OBJECT_NAMESPACE: Final[uuid.UUID] = uuid.UUID("a8f5ad66-4973-48fd-88aa-cc64fe37455c")
_ROOT_GSD: Final[str] = "GeneralSceneDescription.xml"
_MAX_DESCRIPTION_BYTES: Final[int] = 16 * 1024 * 1024
_BASIS: Final[np.ndarray] = np.array(((1.0, 0.0, 0.0), (0.0, 0.0, -1.0), (0.0, 1.0, 0.0)), dtype=np.float64)

XCHANGE_TYPES: Final[tuple[str, ...]] = (
    "MVR_JOIN",
    "MVR_JOIN_RET",
    "MVR_COMMIT",
    "MVR_REQUEST",
    "MVR_LEAVE",
)


# ──────────────────────────────────────────────────────────────────────────────
#  MVR 1.6 Matrix & Coordinate Helpers
# ──────────────────────────────────────────────────────────────────────────────


def identity_matrix_4x4() -> tuple[tuple[float, ...], ...]:
    return (
        (1.0, 0.0, 0.0, 0.0),
        (0.0, 1.0, 0.0, 0.0),
        (0.0, 0.0, 1.0, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    )


def compose_transform_4x4(
    parent: Sequence[Sequence[float]],
    local: Sequence[Sequence[float]],
) -> tuple[tuple[float, ...], ...]:
    prod = np.asarray(parent, dtype=np.float64) @ np.asarray(local, dtype=np.float64)
    return tuple(tuple(float(v) for v in row) for row in prod)


def mvr_matrix_to_4x4(raw_text: str | None) -> tuple[tuple[float, ...], ...]:
    """Parse MVR `{u0,u1,u2}{v0,v1,v2}{w0,w1,w2}{o0,o1,o2}` into a 4x4 matrix."""
    text = str(raw_text or "").strip()
    if not text:
        return identity_matrix_4x4()
    groups = [g.strip() for g in text.replace("}{", "|").strip("{}").split("|") if g.strip()]
    if len(groups) != 4:
        return identity_matrix_4x4()
    cols = [[float(v) for v in grp.split(",")[:3]] for grp in groups]
    mat = np.eye(4, dtype=np.float64)
    for col_idx in range(4):
        mat[:3, col_idx] = cols[col_idx]
    return tuple(tuple(float(v) for v in row) for row in mat)


def matrix_4x4_to_mvr_text(matrix: Sequence[Sequence[float]]) -> str:
    arr = np.asarray(matrix, dtype=np.float64)
    if arr.shape != (4, 4):
        arr = np.eye(4, dtype=np.float64)
    return "".join(f"{{{arr[0, c]:.6f},{arr[1, c]:.6f},{arr[2, c]:.6f}}}" for c in range(4))


def _fixture_uuid(value: str) -> str:
    if not value:
        raise ValueError("Fixture missing persistent ID")
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return str(uuid.uuid5(_OBJECT_NAMESPACE, f"fixture:{value}"))


def _fixture_quaternion(fixture: FixtureInstance) -> tuple[float, float, float, float]:
    from scipy.spatial.transform import Rotation

    raw = fixture.installation_quaternion
    if raw is not None and len(raw) == 4:
        arr = np.asarray(raw, dtype=np.float64)
        norm = float(np.linalg.norm(arr))
        if norm > 1e-9 and np.all(np.isfinite(arr)):
            q = arr / norm
            return (float(q[0]), float(q[1]), float(q[2]), float(q[3]))
    q = Rotation.from_euler("XYZ", [fixture.rot_x, fixture.rot_y, fixture.rot_z], degrees=True).as_quat()
    return (float(q[0]), float(q[1]), float(q[2]), float(q[3]))


def _fixture_to_mvr_matrix(
    fixture: FixtureInstance,
    owned_positions: Mapping[str, tuple[float, float, float]],
) -> tuple[tuple[float, ...], ...]:
    from scipy.spatial.transform import Rotation

    x_m, height_m, depth_m = resolve_fixture_position_m(fixture, owned_positions)
    tx_mm = x_m * 1000.0
    ty_mm = -depth_m * 1000.0
    tz_mm = height_m * 1000.0
    if not all(math.isfinite(v) for v in (tx_mm, ty_mm, tz_mm)):
        raise ValueError(f"Non-finite fixture position for {fixture.name!r}")

    quat = _fixture_quaternion(fixture)
    r_native = Rotation.from_quat(quat).as_matrix()
    r_mvr = _BASIS @ r_native @ _BASIS.T
    mat = np.eye(4, dtype=np.float64)
    mat[:3, :3] = r_mvr
    mat[:3, 3] = [tx_mm, ty_mm, tz_mm]
    return tuple(tuple(float(v) for v in row) for row in mat)


def _mvr_matrix_to_fixture_pose(
    world_matrix: Sequence[Sequence[float]],
) -> tuple[float, float, float, tuple[float, float, float], tuple[float, float, float, float]]:
    from scipy.spatial.transform import Rotation

    arr = np.asarray(world_matrix, dtype=np.float64)
    tx_mm, ty_mm, tz_mm = float(arr[0, 3]), float(arr[1, 3]), float(arr[2, 3])
    x_cm = tx_mm / 10.0
    z_depth_cm = -ty_mm / 10.0
    y_elev_cm = tz_mm / 10.0

    r_mvr = arr[:3, :3]
    u, _, vt = np.linalg.svd(_BASIS.T @ r_mvr @ _BASIS)
    r_native = u @ vt
    if np.linalg.det(r_native) < 0:
        u[:, -1] *= -1
        r_native = u @ vt
    rot = Rotation.from_matrix(r_native)
    rx, ry, rz = rot.as_euler("XYZ", degrees=True)
    qx, qy, qz, qw = rot.as_quat()
    return (
        x_cm,
        y_elev_cm,
        z_depth_cm,
        (float(rx), float(ry), float(rz)),
        (float(qx), float(qy), float(qz), float(qw)),
    )


# ──────────────────────────────────────────────────────────────────────────────
#  GDTF 1.2 Domain Summaries & Codec
# ──────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class DmxAddressSegment:
    universe: int
    address: int
    dmx_break: int = 0

    def to_absolute(self) -> int:
        return (int(self.universe) - 1) * 512 + int(self.address)


@dataclass(frozen=True, slots=True)
class GdtfModeSummary:
    name: str
    footprint: int
    breaks: dict[int, tuple[int, ...]]
    channel_count: int


@dataclass(frozen=True, slots=True)
class GdtfProfileSummary:
    fixture_type_id: str
    name: str
    manufacturer: str
    description: str
    modes: tuple[GdtfModeSummary, ...]
    geometries: tuple[str, ...]


def _parse_dmx_address_text(raw: str, dmx_break: int = 0) -> DmxAddressSegment:
    text = str(raw or "").strip()
    if "." in text:
        u_str, c_str = text.split(".", 1)
        return DmxAddressSegment(max(1, int(u_str)), max(1, int(c_str)), int(dmx_break))
    abs_addr = max(1, int(text))
    univ, chan = divmod(abs_addr - 1, 512)
    return DmxAddressSegment(univ + 1, chan + 1, int(dmx_break))


def _summarize_gdtf_mode(mode: Any) -> GdtfModeSummary:
    breaks: dict[int, list[int]] = {}
    for ch in mode.dmx_channels:
        if not ch.offset:
            continue
        raw_brk = getattr(ch, "dmx_break", 1)
        brk = int(raw_brk) if raw_brk else 1
        breaks.setdefault(brk, []).extend(int(o) for o in ch.offset)
    norm_breaks = {k: tuple(sorted(set(v))) for k, v in sorted(breaks.items())}
    footprint = sum(max(v) for v in norm_breaks.values()) if norm_breaks else 0
    return GdtfModeSummary(str(mode.name or "Default"), footprint, norm_breaks, len(mode.dmx_channels))


def _slot_channel_names(mode_obj: Any) -> list[str]:
    if not mode_obj.dmx_channels:
        return ["dimmer"]
    max_offset = max((max(ch.offset) for ch in mode_obj.dmx_channels if ch.offset), default=0)
    slot_names = [f"ch_{i}" for i in range(1, max(1, max_offset) + 1)]
    for ch in mode_obj.dmx_channels:
        raw_attr = str(getattr(getattr(ch, "attribute", None), "name", "") or "")
        if not raw_attr and getattr(ch, "logical_channels", None):
            lc_attr = getattr(ch.logical_channels[0], "attribute", None)
            raw_attr = str(getattr(lc_attr, "name", "") or getattr(lc_attr, "str_link", "") or (lc_attr or ""))
        attr_name = _map_gdtf_attr_to_channel(raw_attr or str(ch.name or ""))
        for idx_off, off in enumerate(ch.offset or ()):
            if 1 <= int(off) <= len(slot_names):
                slot_names[int(off) - 1] = (
                    f"{attr_name}_fine" if idx_off > 0 and attr_name in ("motor_x", "motor_y") else attr_name
                )
    return slot_names


def inspect_gdtf_12_bytes(source: bytes) -> tuple[GdtfProfileSummary, list[FixtureProfile]]:
    """Inspect GDTF 1.2 archive bytes and extract `FixtureProfile` per DMX mode."""
    with ZipFile(io.BytesIO(source), "r") as archive:
        if "description.xml" not in archive.namelist():
            raise ValueError("GDTF archive missing description.xml")
        info = archive.getinfo("description.xml")
        validate_zip_member_info(info, max_bytes=_MAX_DESCRIPTION_BYTES)
        parse_xml_bytes_safe(archive.read(info), max_bytes=_MAX_DESCRIPTION_BYTES)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir) / "fixture.gdtf"
        tmp_path.write_bytes(source)
        with pygdtf.FixtureType(tmp_path) as fixture:
            modes = tuple(_summarize_gdtf_mode(mode) for mode in fixture.dmx_modes)
            gdtf_files = tuple(str(getattr(g, "name", "")) for g in (fixture.geometries or ()))
            summary = GdtfProfileSummary(
                fixture_type_id=str(fixture.fixture_type_id or ""),
                name=str(fixture.name or "GDTF Fixture"),
                manufacturer=str(fixture.manufacturer or ""),
                description=str(fixture.description or ""),
                modes=modes,
                geometries=gdtf_files,
            )
            profiles: list[FixtureProfile] = []
            for idx, m_sum in enumerate(modes):
                channels = _slot_channel_names(fixture.dmx_modes[idx])
                pid = f"gdtf:{summary.fixture_type_id or summary.name}:{m_sum.name}"
                profiles.append(
                    FixtureProfile(
                        id=pid,
                        name=f"{summary.name} ({m_sum.name})",
                        channel_count=len(channels),
                        channels=tuple(channels),
                        gdtf_type_id=summary.fixture_type_id,
                        family="generic",
                    )
                )
            if not profiles:
                profiles.append(
                    FixtureProfile(
                        id=f"gdtf:{summary.fixture_type_id or summary.name}",
                        name=summary.name,
                        channel_count=1,
                        channels=("dimmer",),
                        gdtf_type_id=summary.fixture_type_id,
                    )
                )
            return summary, profiles


def _map_gdtf_attr_to_channel(attr: str) -> str:
    low = attr.lower()
    if low == "dimmer":
        return "dimmer"
    if "coloradd_r" in low or low == "red":
        return "R"
    if "coloradd_g" in low or low == "green":
        return "G"
    if "coloradd_b" in low or low == "blue":
        return "B"
    if "coloradd_w" in low or low == "white":
        return "W"
    if low == "pan":
        return "motor_x"
    if low == "tilt":
        return "motor_y"
    return f"function_{attr}" if attr else "dimmer"


def build_proxy_gdtf_bytes(profile: FixtureProfile) -> tuple[str, bytes]:
    """Generate a valid GDTF 1.2 proxy archive for a `FixtureProfile` via `pygdtf`."""
    footprint = max(1, min(512, int(profile.channel_count)))
    identity = uuid.uuid5(_PROFILE_NAMESPACE, str(profile.id))
    fixture = pygdtf.FixtureType()
    fixture.name = fixture.short_name = fixture.long_name = profile.name
    fixture.manufacturer = "Qascade"
    fixture.description = "Qascade layout and patch proxy."
    fixture.fixture_type_id = str(identity)
    fixture.geometries = [pygdtf.Geometry(name="Body")]
    fixture.feature_groups = [
        pygdtf.FeatureGroup(name="Layout", pretty="Layout", features=[pygdtf.Feature(name="Patch")]),
    ]
    channels: list[pygdtf.DmxChannel] = []
    for offset in range(1, footprint + 1):
        attr_name = f"PatchChannel{offset}"
        fixture.attributes.append(
            pygdtf.Attribute(
                name=attr_name,
                pretty=f"Patch {offset}",
                feature=pygdtf.NodeLink("FeatureGroups", "Layout.Patch"),
            )
        )
        attr_link = pygdtf.NodeLink("Attributes", attr_name)
        channels.append(
            pygdtf.DmxChannel(
                offset=[offset],
                geometry="Body",
                logical_channels=[
                    pygdtf.LogicalChannel(
                        attribute=attr_link,
                        channel_functions=[pygdtf.ChannelFunction(name=f"Patch {offset}", attribute=attr_link)],
                    )
                ],
            )
        )
    fixture.dmx_modes = [pygdtf.DmxMode(name="Layout Patch", geometry="Body", dmx_channels=channels)]
    filename = f"Qascade@Layout-{identity.hex}.gdtf"
    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = Path(tmpdir) / filename
        pygdtf.FixtureTypeWriter(fixture).write_gdtf(out_path)
        return filename, out_path.read_bytes()


class GdtfCodec:
    """Headless GDTF 1.2 fixture definition codec implementing `IFormatCodec`."""

    _DESCRIPTOR: Final[CodecDescriptor] = CodecDescriptor(
        codec_id="gdtf",
        display_name="GDTF 1.2 Fixture Profile (.gdtf)",
        extensions=(".gdtf",),
        can_import=True,
        can_export=True,
        media_type="application/x-gdtf",
    )

    @property
    def descriptor(self) -> CodecDescriptor:
        return self._DESCRIPTOR

    def sniff(self, header_bytes: bytes, filename: str = "") -> bool:
        return filename.lower().endswith(".gdtf") and header_bytes[:4] == b"PK\x03\x04"

    def decode(
        self,
        source: bytes,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecImportResult:
        summary, profiles = inspect_gdtf_12_bytes(source)
        doc = ProjectDocument(
            metadata=ProjectMetadata(name=summary.name),
            fixture_profiles=tuple(profiles),
        )
        return CodecImportResult(
            document=doc,
            metadata={
                "diagnostics": [f"Parsed GDTF 1.2 {summary.name!r} with {len(profiles)} mode(s)"],
                "format": "gdtf",
                "version": "1.2",
                "manufacturer": summary.manufacturer,
                "fixture_type_id": summary.fixture_type_id,
                "geometries": list(summary.geometries),
            },
        )

    def encode(
        self,
        document: ProjectDocument,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecExportResult:
        if not document.fixture_profiles:
            raise ValueError("Cannot export GDTF 1.2 from ProjectDocument with zero fixture_profiles")
        _fname, raw = build_proxy_gdtf_bytes(document.fixture_profiles[0])
        return CodecExportResult(
            payload=raw,
            byte_count=len(raw),
            sha256_hex=hashlib.sha256(raw).hexdigest(),
        )


# ──────────────────────────────────────────────────────────────────────────────
#  MVR 1.6 Scene Codec
# ──────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class MvrFixtureNode:
    uuid: str
    name: str
    gdtf_spec: str
    gdtf_mode: str
    local_matrix: tuple[tuple[float, ...], ...]
    world_matrix: tuple[tuple[float, ...], ...]
    addresses: tuple[DmxAddressSegment, ...]
    fixture_id: str = ""
    parent_uuid: str = ""


@dataclass(frozen=True, slots=True)
class StageGeometryNode:
    uuid: str
    name: str
    kind: str
    local_matrix: tuple[tuple[float, ...], ...]
    world_matrix: tuple[tuple[float, ...], ...]
    gdtf_spec: str = ""
    mesh_file: str = ""
    parent_uuid: str = ""


def _index_mvr_gdtf_profiles(
    archive: ZipFile,
    warnings: list[str],
) -> tuple[dict[tuple[str, str], FixtureProfile], dict[str, FixtureProfile]]:
    by_spec_mode: dict[tuple[str, str], FixtureProfile] = {}
    fallback_by_spec: dict[str, FixtureProfile] = {}
    for name in archive.namelist():
        if not name.lower().endswith(".gdtf"):
            continue
        try:
            summary, profs = inspect_gdtf_12_bytes(archive.read(name))
        except (ValueError, KeyError, ET.ParseError) as exc:
            warnings.append(f"Skipped invalid GDTF {name!r}: {exc}")
            continue
        if profs:
            fallback_by_spec[name] = profs[0]
            for mode_sum, prof in zip(summary.modes, profs, strict=False):
                by_spec_mode[(name, mode_sum.name)] = prof
    return by_spec_mode, fallback_by_spec


def _resolve_gdtf_mode_profile(
    spec: str,
    mode_name: str,
    by_spec_mode: Mapping[tuple[str, str], FixtureProfile],
    fallback_by_spec: Mapping[str, FixtureProfile],
) -> FixtureProfile | None:
    if not spec:
        return None
    clean_mode = mode_name.strip()
    if clean_mode:
        exact = by_spec_mode.get((spec, clean_mode))
        if exact is not None:
            return exact
        lower_mode = clean_mode.casefold()
        for (s_name, m_name), prof in by_spec_mode.items():
            if s_name == spec and m_name.casefold() == lower_mode:
                return prof
    return fallback_by_spec.get(spec)


class MvrCodec:
    """Headless MVR 1.6 (`.mvr`) scene import & export codec implementing `IFormatCodec`."""

    _DESCRIPTOR: Final[CodecDescriptor] = CodecDescriptor(
        codec_id="mvr",
        display_name="My Virtual Rig 1.6 (.mvr)",
        extensions=(".mvr",),
        can_import=True,
        can_export=True,
        media_type="application/x-mvr",
    )

    @property
    def descriptor(self) -> CodecDescriptor:
        return self._DESCRIPTOR

    def sniff(self, header_bytes: bytes, filename: str = "") -> bool:
        return filename.lower().endswith(".mvr") and header_bytes[:4] == b"PK\x03\x04"

    def decode(
        self,
        source: bytes,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecImportResult:
        warnings: list[str] = []
        with ZipFile(io.BytesIO(source), "r") as archive:
            for info in archive.infolist():
                validate_zip_member_info(info)
            if _ROOT_GSD not in archive.namelist():
                raise ValueError(f"MVR archive missing {_ROOT_GSD}")
            gsd_bytes = archive.read(_ROOT_GSD)
            root = parse_xml_bytes_safe(gsd_bytes, max_bytes=_MAX_DESCRIPTION_BYTES)
            gdtf_profiles_by_spec_mode, gdtf_fallback_by_spec = _index_mvr_gdtf_profiles(archive, warnings)

        ver_major = int(root.attrib.get("verMajor", "1") or 1)
        ver_minor = int(root.attrib.get("verMinor", "6") or 6)
        provider = str(root.attrib.get("provider", ""))

        mvr_fixtures: list[MvrFixtureNode] = []
        stage_nodes: list[StageGeometryNode] = []

        def _walk_child_list(
            container: ET.Element | None,
            parent_world: tuple[tuple[float, ...], ...],
            parent_uuid: str,
        ) -> None:
            if container is None:
                return
            for elem in list(container):
                tag = elem.tag.rsplit("}", 1)[-1]
                if tag in ("Layer", "Layers", "ChildList"):
                    sub = elem.find("ChildList") if tag == "Layer" else elem
                    _walk_child_list(sub, parent_world, parent_uuid)
                    continue
                local = mvr_matrix_to_4x4(elem.findtext("Matrix"))
                world = compose_transform_4x4(parent_world, local)
                uid = str(
                    elem.attrib.get("uuid")
                    or uuid.uuid5(_OBJECT_NAMESPACE, f"node:{len(mvr_fixtures)}:{len(stage_nodes)}")
                )
                node_name = str(elem.attrib.get("name") or tag)
                if tag == "Fixture":
                    segs: list[DmxAddressSegment] = []
                    for addr in elem.findall("./Addresses/Address"):
                        txt = (addr.text or "").strip()
                        if txt:
                            segs.append(_parse_dmx_address_text(txt, int(addr.attrib.get("break", "0") or 0)))
                    mvr_fixtures.append(
                        MvrFixtureNode(
                            uuid=uid,
                            name=node_name,
                            gdtf_spec=str(elem.findtext("GDTFSpec") or ""),
                            gdtf_mode=str(elem.findtext("GDTFMode") or ""),
                            local_matrix=local,
                            world_matrix=world,
                            addresses=tuple(segs),
                            fixture_id=str(elem.findtext("FixtureID") or ""),
                            parent_uuid=parent_uuid,
                        )
                    )
                elif tag in ("GroupObject", "Truss", "SceneObject"):
                    kind_map = {"GroupObject": "group", "Truss": "truss", "SceneObject": "scene_object"}
                    geom = elem.find("./Geometries/Geometry3D")
                    mesh = str(geom.attrib.get("fileName", "")) if geom is not None else ""
                    stage_nodes.append(
                        StageGeometryNode(
                            uuid=uid,
                            name=node_name,
                            kind=kind_map[tag],
                            local_matrix=local,
                            world_matrix=world,
                            gdtf_spec=str(elem.findtext("GDTFSpec") or ""),
                            mesh_file=mesh,
                            parent_uuid=parent_uuid,
                        )
                    )
                    _walk_child_list(elem.find("ChildList"), world, uid)

        scene = root.find("Scene")
        if scene is not None:
            for layer in scene.findall("./Layers/Layer"):
                _walk_child_list(layer.find("ChildList"), identity_matrix_4x4(), "")

        profiles_map: dict[tuple[str, str], FixtureProfile] = {}
        fixtures: list[FixtureInstance] = []
        for idx, node in enumerate(mvr_fixtures):
            resolved = _resolve_gdtf_mode_profile(
                node.gdtf_spec,
                node.gdtf_mode,
                gdtf_profiles_by_spec_mode,
                gdtf_fallback_by_spec,
            )
            spec_key = node.gdtf_spec or f"generic_mvr_{idx}"
            mode_key = resolved.id if resolved is not None else node.gdtf_mode.strip()
            profile_key = (spec_key, mode_key)
            if profile_key not in profiles_map:
                if resolved is not None:
                    profiles_map[profile_key] = resolved
                else:
                    seed_key = f"{spec_key}:{mode_key}" if mode_key else spec_key
                    profiles_map[profile_key] = FixtureProfile(
                        id=f"mvr:{hashlib.sha1(seed_key.encode('utf-8')).hexdigest()[:12]}",
                        name=Path(node.gdtf_spec).stem if node.gdtf_spec else (node.name or "MVR Fixture"),
                        channel_count=1,
                        channels=("dimmer",),
                    )
            prof = profiles_map[profile_key]
            x_cm, y_elev_cm, z_depth_cm, (rx, ry, rz), quat = _mvr_matrix_to_fixture_pose(node.world_matrix)
            univ = node.addresses[0].universe if node.addresses else 1
            start_ch = node.addresses[0].address if node.addresses else 1
            fixtures.append(
                FixtureInstance(
                    id=node.uuid,
                    def_id=prof.id,
                    name=node.name,
                    universe=univ,
                    start_channel=start_ch,
                    pos_x=x_cm,
                    pos_y=z_depth_cm,
                    pos_z=y_elev_cm,
                    world_x=x_cm,
                    world_z=z_depth_cm,
                    rot_x=rx,
                    rot_y=ry,
                    rot_z=rz,
                    installation_quaternion=quat,
                    preview_physical={"source_world_position_valid": True},
                )
            )

        doc = ProjectDocument(
            metadata=ProjectMetadata(name="MVR 1.6 Import"),
            fixture_profiles=tuple(profiles_map.values()),
            fixtures=tuple(fixtures),
        )
        return CodecImportResult(
            document=doc,
            warnings=tuple(warnings),
            imported_fixtures=len(fixtures),
            metadata={
                "diagnostics": [
                    f"Imported MVR {ver_major}.{ver_minor} ({len(fixtures)} fixtures, {len(stage_nodes)} stage nodes)"
                ],
                "format": "mvr",
                "ver_major": ver_major,
                "ver_minor": ver_minor,
                "provider": provider,
                "stage_node_count": len(stage_nodes),
            },
        )

    def encode(
        self,
        document: ProjectDocument,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecExportResult:
        opts = options or {}
        include_gdtf = bool(opts.get("include_gdtf", True))

        gdtf_files: dict[str, bytes] = {}
        spec_by_profile_id: dict[str, str] = {}
        if include_gdtf:
            for prof in document.fixture_profiles:
                fname, gbytes = build_proxy_gdtf_bytes(prof)
                gdtf_files[fname] = gbytes
                spec_by_profile_id[prof.id] = fname

        root = ET.Element(
            "GeneralSceneDescription",
            {"verMajor": "1", "verMinor": "6", "provider": "WubaijiULTRA"},
        )
        scene = ET.SubElement(root, "Scene")
        layers = ET.SubElement(scene, "Layers")
        layer = ET.SubElement(
            layers,
            "Layer",
            {"name": "Stage", "uuid": str(uuid.uuid5(_PROFILE_NAMESPACE, "mvr16:stage"))},
        )
        child_list = ET.SubElement(layer, "ChildList")

        owned = document.substores.engine3d_state.owned_positions
        for idx, fx in enumerate(document.fixtures):
            el = ET.SubElement(
                child_list,
                "Fixture",
                {"name": fx.name, "uuid": _fixture_uuid(fx.id)},
            )
            ET.SubElement(el, "Matrix").text = matrix_4x4_to_mvr_text(_fixture_to_mvr_matrix(fx, owned))
            gdtf_spec = spec_by_profile_id.get(fx.def_id, f"Qascade@Layout-{idx + 1}.gdtf")
            ET.SubElement(el, "GDTFSpec").text = gdtf_spec
            ET.SubElement(el, "GDTFMode").text = "Layout Patch"
            ET.SubElement(el, "FixtureID").text = str(idx + 1)
            addrs = ET.SubElement(el, "Addresses")
            ET.SubElement(addrs, "Address", {"break": "0"}).text = f"{fx.universe}.{fx.start_channel}"

        xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        buf = io.BytesIO()
        with ZipFile(buf, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr(_ROOT_GSD, xml_bytes)
            for fname, raw in gdtf_files.items():
                archive.writestr(fname, raw)

        payload = buf.getvalue()
        return CodecExportResult(
            payload=payload,
            byte_count=len(payload),
            sha256_hex=hashlib.sha256(payload).hexdigest(),
        )


# ──────────────────────────────────────────────────────────────────────────────
#  MVR-xchange Protocol Framing & Hub (DIN SPEC 15801)
# ──────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class MvrXchangeCommit:
    file_uuid: str
    station_uuid: str
    comment: str = ""
    file_name: str = "scene.mvr"
    file_size: int = 0
    sha256_hex: str = ""
    ver_major: int = 1
    ver_minor: int = 6
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "FileUUID": self.file_uuid,
            "StationUUID": self.station_uuid,
            "Comment": self.comment,
            "FileName": self.file_name,
            "FileSize": int(self.file_size),
            "Sha256": self.sha256_hex,
            "VerMajor": int(self.ver_major),
            "VerMinor": int(self.ver_minor),
            "CreatedAt": float(self.created_at),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> MvrXchangeCommit:
        raw_id = data.get("FileUUID")
        return cls(
            file_uuid=str(raw_id) if raw_id else str(uuid.uuid4()),
            station_uuid=str(data.get("StationUUID", "")),
            comment=str(data.get("Comment", "")),
            file_name=str(data.get("FileName", "scene.mvr")),
            file_size=int(data.get("FileSize", 0)),
            sha256_hex=str(data.get("Sha256", "")),
            ver_major=int(data.get("VerMajor", 1)),
            ver_minor=int(data.get("VerMinor", 6)),
            created_at=float(data.get("CreatedAt", 0.0)),
        )


@dataclass(frozen=True, slots=True)
class MvrXchangeStation:
    station_uuid: str
    station_name: str
    provider: str = "Qascade"
    group_name: str = "WubaijiShow"
    host: str = "127.0.0.1"
    port: int = 9900
    ver_major: int = 1
    ver_minor: int = 6
    last_seen: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "StationUUID": self.station_uuid,
            "StationName": self.station_name,
            "Provider": self.provider,
            "GroupName": self.group_name,
            "Host": self.host,
            "Port": int(self.port),
            "VerMajor": int(self.ver_major),
            "VerMinor": int(self.ver_minor),
        }


def build_xchange_message(msg_type: str, payload: Mapping[str, Any]) -> bytes:
    """Encode a length-prefixed MVR-xchange JSON frame (`b'MVRX'` + 4B big-endian length)."""
    kind = str(msg_type or "").strip().upper()
    if kind not in XCHANGE_TYPES:
        raise ValueError(f"Unsupported MVR-xchange message type: {kind}")
    body = json.dumps({"Type": kind, **payload}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return b"MVRX" + len(body).to_bytes(4, "big") + body


def parse_xchange_message(frame: bytes) -> tuple[str, dict[str, Any]]:
    """Decode a framed MVR-xchange JSON packet into `(msg_type, payload)`."""
    if not isinstance(frame, (bytes, bytearray)) or len(frame) < 8 or frame[:4] != b"MVRX":
        raise ValueError("Invalid MVR-xchange frame header")
    size = int.from_bytes(frame[4:8], "big")
    if size <= 0 or len(frame) < 8 + size:
        raise ValueError("Truncated MVR-xchange frame payload")
    parsed = json.loads(frame[8 : 8 + size].decode("utf-8"))
    if not isinstance(parsed, dict) or parsed.get("Type") not in XCHANGE_TYPES:
        raise ValueError("Unknown MVR-xchange message type")
    kind = str(parsed.pop("Type"))
    return kind, parsed


class MvrXchangeHub:
    """In-process MVR-xchange discovery registry & commit transfer hub."""

    def __init__(self, group_name: str = "WubaijiShow") -> None:
        self.group_name = str(group_name or "WubaijiShow")
        self._lock = threading.RLock()
        self._stations: dict[str, MvrXchangeStation] = {}
        self._commits: dict[str, tuple[MvrXchangeCommit, bytes]] = {}

    def join(self, station: MvrXchangeStation) -> bytes:
        with self._lock:
            self._stations[station.station_uuid] = station
            commits = [c.to_dict() for c, _ in self._commits.values()]
        return build_xchange_message(
            "MVR_JOIN_RET",
            {
                "OK": True,
                "StationUUID": station.station_uuid,
                "Provider": "Qascade",
                "VerMajor": 1,
                "VerMinor": 6,
                "Commits": commits,
            },
        )

    def leave(self, station_uuid: str) -> bool:
        with self._lock:
            return self._stations.pop(str(station_uuid), None) is not None

    def discover_stations(self) -> list[MvrXchangeStation]:
        with self._lock:
            return list(self._stations.values())

    def publish_commit(self, commit: MvrXchangeCommit, mvr_bytes: bytes) -> bytes:
        digest = hashlib.sha256(mvr_bytes).hexdigest()
        if commit.sha256_hex and commit.sha256_hex != digest:
            raise ValueError("MVR commit SHA-256 mismatch")
        verified = MvrXchangeCommit(
            file_uuid=commit.file_uuid,
            station_uuid=commit.station_uuid,
            comment=commit.comment,
            file_name=commit.file_name,
            file_size=len(mvr_bytes),
            sha256_hex=digest,
            ver_major=commit.ver_major,
            ver_minor=commit.ver_minor,
            created_at=commit.created_at,
        )
        with self._lock:
            self._commits[verified.file_uuid] = (verified, bytes(mvr_bytes))
        return build_xchange_message("MVR_COMMIT", verified.to_dict())

    def list_commits(self) -> list[MvrXchangeCommit]:
        with self._lock:
            return [c for c, _ in self._commits.values()]

    def request_commit_bytes(self, file_uuid: str) -> bytes:
        with self._lock:
            entry = self._commits.get(str(file_uuid))
            if entry is None:
                raise KeyError(f"Unknown MVR commit UUID: {file_uuid}")
            return entry[1]


__all__ = [
    "XCHANGE_TYPES",
    "DmxAddressSegment",
    "GdtfCodec",
    "GdtfModeSummary",
    "GdtfProfileSummary",
    "MvrCodec",
    "MvrFixtureNode",
    "MvrXchangeCommit",
    "MvrXchangeHub",
    "MvrXchangeStation",
    "StageGeometryNode",
    "build_proxy_gdtf_bytes",
    "build_xchange_message",
    "compose_transform_4x4",
    "identity_matrix_4x4",
    "inspect_gdtf_12_bytes",
    "matrix_4x4_to_mvr_text",
    "mvr_matrix_to_4x4",
    "parse_xchange_message",
]
