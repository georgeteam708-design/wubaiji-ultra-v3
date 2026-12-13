"""Bake the workshop's static display meshes in metres, Y up and front towards +Z.

The engine library supplies the neutral authored meshes. Only geometry, vertex colour
and finishes travel to the sandbox. The reference models have illustrative proportions.
The four extra props are original generic geometry using public envelope dimensions:

https://files.support.epson.com/pdf/specs/specifications_ebpu2220series_en_r103.pdf
https://www.laserworld.com/en/laserworld-ds/laserworld-ds-1000rgb-mk5.html
https://www.roevisual.com/en/products/black-pearl-2v2
https://www.prolyte.com/getmedia/d41813c5-e5c5-46cf-982f-76c17ddea6fb/Product-Data-Sheet-H30V.pdf.aspx
"""

from __future__ import annotations

import hashlib
import json
import zlib
from pathlib import Path
from typing import Final

import numpy as np
from numpy.typing import NDArray

from tools import stage_hjc, stage_huaxin, stage_hydraulics, stage_leaper, stage_oase, stage_vario
from tools.generate_worlds import ZERO, Coat, V, World
from tools.stage_fittings import dress
from tools.stage_hardware import optics as _optics
from tools.stage_hardware import truss as _truss
from tools.stage_hardware import wall as _wall
from wubaiji.infrastructure._scene_models import FAMILY_DEFAULT_MODEL, _meshes

_ENGINE: Final = Path(__file__).resolve().parents[1] / "resources/engine3d"

# Retired standalone pieces still resolve for saved layouts and light animations.
_HIDDEN: Final = frozenset(
    ("light_winch", "pump", "light_rgbw", "jet_fan", "jet_axial", "jet_swirl", "jet_air", "jet_air_multi")
)

# New workshop mechanisms have no WB3D channel mappings. Keep the local outlet
# next to the geometry factory so placement and inspection share one origin.
_ASSEMBLIES: Final = (
    ("jet_huaxin", "滑环双轴", stage_huaxin.build, stage_huaxin.OUTLET),
    ("jet_oase", "欧亚瑟双轴", stage_oase.build, stage_oase.OUTLET),
    ("jet_leaper", "层流跳泉", stage_leaper.build, stage_leaper.OUTLET),
    ("jet_vario", "往复百变", stage_vario.build, stage_vario.OUTLET),
    ("jet_hjc", "旋转扇形", stage_hjc.build, stage_hjc.OUTLET),
)

# Restrict the curated display list to the project's active family references and
# five separately authored mechanisms. Never export the full candidate repository.
_MODELS: Final = (
    ("jet_three_axis", "三轴喷头", "jet", FAMILY_DEFAULT_MODEL["mdd_three_axis"]),
    ("jet_fan", "扇形喷头", "jet", "cn204220380u_fig1_fig2_fan"),
    ("jet_axial", "压制百变", "jet", "cn214717848u_axial_deflector_vario"),
    ("jet_swirl", "旋流百变", "jet", "us6250570b1_dual_supply_swirl_vario"),
    ("jet_air", "单孔气爆", "jet", "us4852801a_fig6_single_airburst"),
    ("jet_air_multi", "多孔气爆", "jet", "us4852801a_fig12_multipore_airburst"),
    ("jet_dual_rig", "双轴灯架", "jet", FAMILY_DEFAULT_MODEL["two_axis_jet"]),
    ("jet_duckbill", "鸭嘴灯架", "jet", FAMILY_DEFAULT_MODEL["fan_jet"]),
    ("jet_phoenix", "多孔凤凰", "jet", FAMILY_DEFAULT_MODEL["three_axis_fan"]),
    ("jet_vario_rig", "六灯百变", "jet", FAMILY_DEFAULT_MODEL["axial_vario"]),
    ("jet_air_rig", "四灯气爆", "jet", FAMILY_DEFAULT_MODEL["airburst"]),
    ("jet_film", "水膜喷头", "jet", FAMILY_DEFAULT_MODEL["water_film"]),
    ("jet_hollow", "中空射流", "jet", FAMILY_DEFAULT_MODEL["hollow_jet"]),
    ("jet_reversible", "七灯百变", "jet", FAMILY_DEFAULT_MODEL["reversible_vario"]),
    ("light_rgbw", "RGBW 灯", "light", FAMILY_DEFAULT_MODEL["luminaire"]),
    ("light_winch", "升降灯管", "light", FAMILY_DEFAULT_MODEL["lift_luminaire"]),
    ("pump", "水泵", "utility", FAMILY_DEFAULT_MODEL["pump"]),
)


def _vertices(directory: Path, lod: str) -> NDArray[np.float32]:
    source = json.loads((directory / "model.json").read_bytes())
    fmt = source["mesh_format"]
    if (
        fmt["stride_bytes"] != 48
        or fmt["byte_order"] != "little"
        or fmt["float32_fields"] != ["position3", "normal3", "sRGB3", "metallic", "roughness", "legacy_group_zero"]
        or source["classification"] == "USER_REJECTED"
    ):
        raise ValueError(f"Unsupported reference mesh: {directory.name}")
    spec = source["lods"][lod]
    digest = spec["sha256"]
    if len(digest) != 64 or not all(c in "0123456789abcdef" for c in digest):
        raise ValueError(f"Invalid reference hash: {directory.name}")
    raw = zlib.decompress((_ENGINE / "_blobs" / f"{digest}.bin.zlib").read_bytes())
    if hashlib.sha256(raw).hexdigest() != digest or len(raw) != spec["vertices"] * 48 or not raw:
        raise ValueError(f"Corrupt reference mesh: {directory.name}")
    data = np.frombuffer(raw, dtype="<f4").reshape(-1, 3, 12)
    if not np.isfinite(data).all() or not np.allclose(np.linalg.norm(data[:, :, 3:6], axis=2), 1.0, atol=0.001):
        raise ValueError(f"Invalid reference normals or positions: {directory.name}")
    return data


def _optical_faces(directory: Path, lod: str, count: int) -> NDArray[np.bool_]:
    ranges = json.loads((directory / f"{lod}.parts.json").read_bytes())["part_ranges"]
    optical = np.zeros(count, dtype=bool)
    cursor = 0
    for part in ranges:
        vertices = part["vertex_count"]
        if part["first_vertex"] != cursor or vertices <= 0 or vertices % 3:
            raise ValueError(f"Invalid face range in {directory.name}")
        end = cursor + vertices
        if part["material"] in {"lens", "glass"}:
            optical[cursor // 3 : end // 3] = True
        cursor = end
    if cursor != count * 3:
        raise ValueError(f"Incomplete face ranges in {directory.name}")
    return optical


def _reference(directory: Path, key: str, *, detail: bool = False) -> bytes:
    # Large assemblies retain their complete mechanism at the lighter tessellation.
    lod = "medium" if directory.parent.name == "authored_devices" else "far"
    if detail:
        lod = "high"
    data = _vertices(directory, lod)
    optical = _optical_faces(directory, lod, len(data))
    model = _reference_mesh(data, optical, key)
    if detail:
        dress(model, key)
    return model.binary()


def _reference_mesh(
    data: NDArray[np.float32], optical: NDArray[np.bool_], key: str, *, origin: V | None = None
) -> World:
    """Convert one authored mesh. A detached cap uses its pin instead of the floor."""
    # Some source cylinders carry collapsed end-cap triangles. Preserve all real faces
    # and correct reversed winding against the authored normals before glTF export.
    p = data[:, :, :3]
    cross = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    keep = np.linalg.norm(cross, axis=1) > 1e-13
    flip = np.sum(cross[keep] * data[keep, :, 3:6].mean(axis=1), axis=1) < 0
    triangles = data[keep]
    triangles[flip] = triangles[flip, ::-1]
    if origin is None:
        triangles[:, :, 1] -= triangles[:, :, 1].min()
    else:
        triangles[:, :, :3] -= origin
    colors = np.rint(triangles[:, :, 6:9] * 255).clip(0, 255).astype(np.uint8).tolist()
    positions = triangles[:, :, :3].tolist()
    normals = triangles[:, :, 3:6].tolist()
    model = World(0)
    model.part(key)
    finishes = np.column_stack((triangles[:, 0, 9:11], optical[keep])).tolist()
    for points, rgb, normal, (metal, rough, lens) in zip(positions, colors, normals, finishes, strict=True):
        # Static previews use reflective lenses. The live renderer owns light emission.
        label = "Reflective lens preview" if lens else "Housing"
        coat: Coat = (label, metal, rough, ZERO)
        model.surface(coat).face(points, rgb, normal)
    return model


def build(content: Path) -> None:
    """Emit only the named static models. Publish the catalog after all meshes succeed."""
    target = content / "equipment"
    target.mkdir(parents=True, exist_ok=True)
    lod = target / "lod"
    lod.mkdir(exist_ok=True)
    catalog: list[dict[str, object]] = []

    def add(key: str, title: str, category: str, payload: bytes, *, outlet: V | None = None) -> None:
        path = target / f"{key}.glb"
        path.write_bytes(payload)
        catalog.append(
            {
                "key": key,
                "title": title,
                "category": category,
                "kind": "device",
                **({"hidden": True} if key in _HIDDEN else {}),
                **({"outlet": outlet} if outlet is not None else {}),
                "path": path.relative_to(content).as_posix(),
            }
        )

    meshes = _meshes(_ENGINE)
    for key, title, category, model_id in _MODELS:
        path = meshes[model_id].directory
        (lod / f"{key}.glb").write_bytes(_reference(path, key))
        add(key, title, category, _reference(path, key, detail=True))
    basic = meshes["authored_dual_axis_jet_v1"].directory
    (target / "jet_dual_basic.glb").write_bytes(_reference(basic, "jet_dual_basic", detail=True))
    for key, title, _, height in stage_hydraulics.KITS:
        (lod / f"{key}.glb").write_bytes(stage_hydraulics.build(key, detail=False))
        add(key, title, "jet", stage_hydraulics.build(key, detail=True), outlet=(0.0, height, 0.0))
    for key, title, factory, outlet in _ASSEMBLIES:
        add(key, title, "jet", factory(), outlet=outlet)
    add("laser", "舞台激光", "laser", _optics(True))
    add("projector", "视频投影机", "projector", _optics(False))
    add("wall", "LED 屏墙", "projector", _wall())
    add("truss", "方形桁架", "utility", _truss())
    (target / "catalog.json").write_bytes(
        json.dumps(catalog, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
    )
