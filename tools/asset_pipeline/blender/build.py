"""Build self-contained art masters and runtime scenes for the stage worlds.

Run from the repository via Blender's isolated background interpreter. No Blender API
is imported by the desktop application or the Godot runtime.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import bpy
import mathutils

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LAYOUTS = ROOT / "assets" / "worlds"
WORLDS = tuple(sorted({path.stem for path in LAYOUTS.glob("*.glb")} | {"aether"}))


BRUSHES = ("land", "tree", "house")


def studio(path, preview, brush=False):
    scene = bpy.context.scene
    camera = bpy.data.objects.new("Lagoon", bpy.data.cameras.new("Survey camera"))
    scene.collection.objects.link(camera)
    camera.location = (0, -55, 12)
    camera.rotation_euler = (mathutils.Vector((0, 4.5, 6)) - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.lens = 28
    if brush:
        scale = 0.44 if path.stem == "land" else 1.27
        camera.location = mathutils.Vector((2.9, -5.8, 3.43)) * scale
        focus = mathutils.Vector((0, 0, 0 if path.stem == "land" else 1.83))
        camera.rotation_euler = (focus - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.clip_end = 1500
    scene.camera = camera
    world = bpy.data.worlds.new("Coastal afternoon")
    scene.world = world
    # Blender 5.3 creates the default node tree.
    nodes = world.node_tree.nodes
    background = nodes.get("Background")
    background.inputs["Color"].default_value = (0.43, 0.58, 0.81, 1)
    background.inputs["Strength"].default_value = 0.49
    sun = bpy.data.objects.new("Key", bpy.data.lights.new("Grazing daylight", type="SUN"))
    sun.data.energy = 4.1
    sun.data.color = (1, 0.795, 0.579)
    sun.data.angle = 0.038
    sun.rotation_euler = mathutils.Vector((1, 0.47, -0.54)).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(sun)
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 12
    scene.cycles.use_denoising = True
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.filepath = "//" + path.stem + ".png"
    scene.view_settings.view_transform = "AgX"
    bpy.context.preferences.filepaths.save_version = 0
    if "FINISHED" not in bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=True):
        raise RuntimeError(f"Could not save {path.name}")
    if preview:
        bpy.ops.render.render(write_still=True)


def build(name: str, output: Path, preview: bool):
    if name == "tree":
        from brush_tree import build_tree

        build_tree(output, preview)
        return

    from geology import finish_rock

    # Aether reuses only the packed basalt material of the tide layout.
    source_name = "tide" if name == "aether" else name
    source = (LAYOUTS / "brush" if name in BRUSHES else LAYOUTS) / (source_name + ".glb")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(source)):
        raise RuntimeError(f"Could not load {source.name}")
    for obj in list(bpy.context.scene.objects):
        if name == "aether":
            bpy.data.objects.remove(obj, do_unlink=True)
        elif obj.type == "MESH":
            finish_rock(obj)
    if name == "aether":
        from aether import build_gardens

        build_gardens(LAYOUTS)
    bpy.context.view_layer.update()
    if name in BRUSHES:
        from gardens import build_brush

        build_brush(name)
        bpy.context.view_layer.update()
    if name == "tide":
        from coast import carve, suspension
        from estuary import DRUMS, architecture, grove
        from surfaces import weather

        carve()
        bpy.context.view_layer.update()
        architecture()
        grove()
        weather(DRUMS)
        suspension()
        bpy.context.view_layer.update()
    export(output / (name + ".glb"))
    studio(output / (name + ".blend"), preview, name in BRUSHES)


def export(path: Path):
    result = bpy.ops.export_scene.gltf(
        filepath=str(path),
        export_format="GLB",
        export_copyright="Wubaiji ULTRA. Surface maps by Poly Haven, CC0. See LICENSES.md.",
        export_yup=True,
        export_animations=False,
        export_vertex_color="ACTIVE",
        export_tangents=True,
        export_lights=False,
        export_cameras=False,
    )
    if "FINISHED" not in result:
        raise RuntimeError(f"Could not export {path.name}")


def publish(path: Path, target: Path):
    """Reload edited files without running bundled scripts, lighting or modifying the sources."""
    if not path.is_file():
        raise FileNotFoundError(path)
    if "FINISHED" not in bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False):
        raise RuntimeError(f"Could not open {path.name}")
    scene = bpy.context.scene
    bad_images = [img.name for img in bpy.data.images if img.type == "IMAGE" and not img.packed_file]
    if bad_images or bpy.data.libraries:
        raise ValueError(f"Pack all textures and make linked data local before publishing {path.name}: {bad_images}")
    for obj in list(scene.objects):
        if obj.type in {"LIGHT", "CAMERA"}:
            bpy.data.objects.remove(obj, do_unlink=True)
    if not any(obj.type == "MESH" for obj in scene.objects):
        raise ValueError(f"No meshes in {path.name}")
    if path.stem == "tree":
        from brush_tree import export_lod, validate_master

        validate_master(scene)
        export(target)
        export_lod(target.parent)
        return
    export(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", choices=(*WORLDS, *BRUSHES, "brush", "all"), default="tide")
    parser.add_argument("--out", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true", help="Render the studio view in Cycles")
    mode.add_argument(
        "--masters", type=Path, help="Export packed .blend files from this directory instead of rebuilding"
    )
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    output = args.out.resolve()
    if output.is_relative_to(ROOT / "assets"):
        parser.error("Use a separate build folder to preserve the input worlds")
    output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(HERE))
    for name in {"all": WORLDS, "brush": BRUSHES}.get(args.scene, (args.scene,)):
        if args.masters:
            publish(args.masters.resolve() / (name + ".blend"), output / (name + ".glb"))
        else:
            build(name, output, args.preview)


if __name__ == "__main__":
    main()
