"""Create an editable, metre-scale Blender asset per stage device or publish edited masters.

Run with Blender's background interpreter. Sources are the local stage_equipment
bakes, never raw third-party assets. Keep the one-mesh convention used by the live
instancers and preserve the material names used for the active glass in the rig.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[3]
EQUIPMENT = ROOT / "game" / "content" / "equipment"


def _metadata(folder: Path):
    catalog = json.loads((folder / "catalog.json").read_bytes())
    records = {row["key"]: row for row in catalog}
    # The neutral mechanism is only used as a fallback by the show renderer.
    records.setdefault("jet_dual_basic", {"title": "基础双轴", "category": "jet"})
    bindings = folder.parent / "rig.json"
    if bindings.is_file():
        rig = json.loads(bindings.read_bytes())
        if rig.get("schema") != 1:
            raise ValueError("Unknown stage rig schema")
        for spec in rig["models"].values():
            if spec["equipment_id"] in records:
                records[spec["equipment_id"]].update(spec)
    return records


def _markers(record, scale):
    """Match rig/waterline.gd. Baked vertices already had their floor subtracted."""
    positions = {name: record[name] for name in ("anchor", "outlet", "pivot") if name in record}
    for index, lamp in enumerate(record.get("lamps", []), 1):
        positions[f"lamp.{index:02}"] = lamp
    if not positions:
        return
    refs = bpy.data.collections.new("Rig | 安装参考")
    bpy.context.scene.collection.children.link(refs)
    refs.hide_render = True
    refs.hide_viewport = True
    for name, (x, y, z) in positions.items():
        point = bpy.data.objects.new(name, None)
        refs.objects.link(point)
        point.empty_display_type = "SPHERE" if "lamp" in name else "ARROWS"
        point.empty_display_size = max(0.007, scale * 0.035)
        point.show_in_front = True
        point.show_name = True
        point.location = (x, -z, y - float(record.get("floor", 0)))
        point.hide_select = True


def _mesh():
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    if len(meshes) != 1 or not meshes[0].data.polygons:
        raise ValueError("Stage instancing requires a single, non-empty equipment mesh")
    obj = meshes[0]
    if not obj.data.color_attributes.active_color or not obj.material_slots:
        raise ValueError(f"Missing active colour attribute or material on {obj.name}")
    if obj.parent or not obj.matrix_world.is_identity:
        raise ValueError(f"Apply the transform and retain the equipment origin on {obj.name}")
    return obj


def _display(obj):
    """Frame even the smallest parts and show vertex colours in solid view."""
    size = max(obj.dimensions)
    center = sum((Vector(corner) for corner in obj.bound_box), Vector()) / 8
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type != "VIEW_3D":
                continue
            space = area.spaces.active
            space.clip_start = min(0.001, size * 0.001)
            space.shading.color_type = "VERTEX"
            space.shading.show_cavity = True
            space.shading.cavity_type = "BOTH"
            space.overlay.show_floor = False
            view = space.region_3d
            view.view_location = center
            view.view_distance = 1.8 * size
            view.view_rotation = Vector((-0.55, 1, -0.48)).to_track_quat("-Z", "Y")


def build(source: Path, target: Path, record):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    scene.name = record["title"]
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(source), merge_vertices=True):
        raise RuntimeError(f"Could not import {source.name}")
    bpy.context.view_layer.update()
    obj = _mesh()
    obj.name = source.stem
    obj.data.name = record["title"]
    obj["source_sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
    obj.asset_mark()
    obj.asset_data.description = record["title"] + " · Wubaiji ULTRA"
    obj.asset_data.tags.new(record["category"])
    _markers(record, max(obj.dimensions))
    _display(obj)
    bpy.context.preferences.filepaths.save_version = 0
    if "FINISHED" not in bpy.ops.wm.save_as_mainfile(filepath=str(target), compress=True):
        raise RuntimeError(f"Could not save {target.name}")


def publish(source: Path, target: Path):
    if "FINISHED" not in bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False):
        raise RuntimeError(f"Could not open {source.name}")
    if bpy.data.libraries or any(img.type == "IMAGE" and not img.packed_file for img in bpy.data.images):
        raise ValueError(f"Pack images and localize linked assets in {source.name}")
    if bpy.context.scene.unit_settings.scale_length != 1:
        raise ValueError(f"Expected the original metre scale in {source.name}")
    obj = _mesh()
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    status = bpy.ops.export_scene.gltf(
        filepath=str(target),
        export_format="GLB",
        use_selection=True,
        export_yup=True,
        export_animations=False,
        export_vertex_color="ACTIVE",
        export_lights=False,
        export_cameras=False,
        export_apply=True,
    )
    if "FINISHED" not in status:
        raise RuntimeError(f"Could not export {target.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--source", type=Path, default=EQUIPMENT, help="Baked equipment directory")
    mode.add_argument("--masters", type=Path, help="Reopen this folder of .blend files and publish GLBs")
    parser.add_argument("--device", help="Limit to one asset key, for example jet_dual_rig")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    folder = (args.masters or args.source).resolve()
    output = args.out.resolve()
    if output == folder or any(output.is_relative_to(ROOT / name) for name in ("assets", "game")):
        parser.error("Use a separate build folder outside assets and game")
    files = sorted(folder.glob("*.blend" if args.masters else "*.glb"))
    if args.device:
        files = [path for path in files if path.stem == args.device]
    if not files:
        parser.error(f"No matching devices in {folder}")
    output.mkdir(exist_ok=True, parents=True)
    records = {} if args.masters else _metadata(folder)
    for source in files:
        if args.masters:
            publish(source, output / (source.stem + ".glb"))
        else:
            build(source, output / (source.stem + ".blend"), records[source.stem])
    sys.stdout.write(f"Prepared {len(files)} equipment assets in {output}\n")


if __name__ == "__main__":
    main()
