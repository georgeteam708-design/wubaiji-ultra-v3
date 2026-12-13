"""Build the Aether tree variant or re-export its packed master in Blender.

blender --background --factory-startup --disable-autoexec --threads 2 --python-exit-code 1
    --python tools/asset_pipeline/blender/aether_tree_export.py -- --out <build> [--masters <folder>]

Use a separate output directory. The checked-in Aether model supplies reference tangents
only for the unchanged glacier. A separate reference GLB can be given with --reference.
No reference is needed for a new layout, but Blender may round its tangents differently.
Only plants without normal maps may omit tangents. Verify every indexed corner.
https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html#meshes
"""

from __future__ import annotations

import argparse
import copy
import json
import struct
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LIMIT = 60 * 1024**2
DTYPES = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4", 5120: "i1", 5122: "<i2"}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
TREES = ("Maple / ", "Terraces / ")


class Scene:
    def __init__(self, path):
        raw = path.read_bytes()
        magic, version, size, length, tag = struct.unpack_from("<4sIII4s", raw)
        if (magic, version, size, tag) != (b"glTF", 2, len(raw), b"JSON"):
            raise ValueError("Invalid GLB header")
        self.doc = json.loads(raw[20 : 20 + length])
        size, tag = struct.unpack_from("<I4s", raw, 20 + length)
        self.bin = memoryview(raw)[28 + length :]
        if tag != b"BIN\x00" or size != len(self.bin) or len(self.doc["buffers"]) != 1:
            raise ValueError("Expected a single embedded BIN chunk")

    def view(self, index):
        spec = self.doc["bufferViews"][index]
        start = spec.get("byteOffset", 0)
        end = start + spec["byteLength"]
        if spec["buffer"] or start < 0 or end > len(self.bin) or "extensions" in spec:
            raise ValueError("Invalid or compressed buffer view")
        return self.bin[start:end]

    def accessor(self, index):
        entry = self.doc["accessors"][index]
        if "sparse" in entry:
            raise ValueError("Sparse accessors unsupported")
        view = entry["bufferView"]
        dtype = np.dtype(DTYPES[entry["componentType"]])
        width = WIDTH[entry["type"]]
        step = self.doc["bufferViews"][view].get("byteStride", width * dtype.itemsize)
        return np.ndarray(
            (entry["count"], width), dtype, self.view(view), entry.get("byteOffset", 0), (step, dtype.itemsize)
        )


def check(ok, message):
    if not ok:
        raise ValueError(message)


def primitives(doc):
    for index, mesh in enumerate(doc["meshes"]):
        names = [node.get("name", "") for node in doc["nodes"] if node.get("mesh") == index]
        tree = mesh["name"].startswith(TREES) and bool(names) and all(name.startswith(TREES) for name in names)
        for prim in mesh["primitives"]:
            check(set(prim) <= {"attributes", "indices", "mode", "material"}, "Expected static mesh")
            material = doc["materials"][prim["material"]]
            eligible = tree and "normalTexture" not in material and not material.get("extensions")
            yield mesh["name"], prim, eligible


def compact(scene, primitive):
    attrs = {key: scene.accessor(i) for key, i in primitive["attributes"].items() if key != "TANGENT"}
    indices = scene.accessor(primitive["indices"]).ravel()
    check(primitive.get("mode", 4) == 4 and indices.size % 3 == 0, "Expected triangles")
    check(indices.dtype.kind == "u" and indices.max() < len(attrs["POSITION"]), "Bad index")
    rows = np.concatenate([v.view("u1") for v in attrs.values()], axis=1)
    # Opaque byte keys preserve signed zero, normalized integer colors and UV seams.
    _, first, inverse = np.unique(rows.view(f"V{rows.shape[1]}").ravel(), return_index=True, return_inverse=True)
    order = first.argsort()
    ids = np.empty_like(order)
    ids[order] = np.arange(len(order))
    # glTF reserves primitive restart values, so 65535 cannot be a uint16 index.
    packed = ids[inverse.ravel()[indices]].astype("<u2" if len(order) <= 65535 else "<u4")
    return {key: value[first[order]] for key, value in attrs.items()}, packed.reshape(-1, 1)


class Writer:
    def __init__(self, scene):
        self.scene = scene
        self.doc = copy.deepcopy(scene.doc)
        check(not {"animations", "skins", "extensions"} & self.doc.keys(), "Expected static Aether scene")
        self.doc["accessors"] = []
        self.doc["bufferViews"] = []
        self.binary = bytearray()
        self.copied = {}

    def view(self, index, payload):
        spec = self.scene.doc["bufferViews"][index]
        check("byteStride" not in spec, "Expected separate arrays")
        self.binary.extend(bytes(-len(self.binary) % 4))
        views = self.doc["bufferViews"]
        views.append({**spec, "byteOffset": len(self.binary), "byteLength": len(payload)})
        self.binary.extend(payload)
        return len(views) - 1

    def stream(self, index, replacement=None):
        if replacement is None and index in self.copied:
            return self.copied[index]
        spec = self.scene.doc["accessors"][index].copy()
        check("sparse" not in spec, "Expected dense accessors")
        if replacement is None:
            payload = self.scene.view(spec["bufferView"])
        else:
            payload = replacement.tobytes()
            spec.update(count=len(replacement), byteOffset=0)
            if spec["type"] == "SCALAR":
                spec["componentType"] = 5123 if replacement.itemsize == 2 else 5125
            for key in ("min", "max"):
                if key in spec:
                    spec[key] = getattr(replacement, key)(axis=0).tolist()
        spec["bufferView"] = self.view(spec["bufferView"], payload)
        self.doc["accessors"].append(spec)
        result = len(self.doc["accessors"]) - 1
        if replacement is None:
            self.copied[index] = result
        return result

    def build(self):
        for _, prim, tree in primitives(self.doc):
            if tree:
                attrs, indices = compact(self.scene, prim)
                prim["attributes"].pop("TANGENT", None)
            else:
                attrs, indices = {}, None
            prim["attributes"] = {key: self.stream(i, attrs.get(key)) for key, i in prim["attributes"].items()}
            prim["indices"] = self.stream(prim["indices"], indices)
        for image in self.doc["images"]:
            i = image["bufferView"]
            image["bufferView"] = self.view(i, self.scene.view(i))
        self.binary.extend(bytes(-len(self.binary) % 4))
        self.doc["buffers"] = [{"byteLength": len(self.binary)}]

    def write(self, path):
        manifest = json.dumps(self.doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        manifest += b" " * (-len(manifest) % 4)
        size = 28 + len(manifest) + len(self.binary)
        with path.open("wb") as output:
            output.write(struct.pack("<4sIII4s", b"glTF", 2, size, len(manifest), b"JSON"))
            output.write(manifest)
            output.write(struct.pack("<I4s", len(self.binary), b"BIN\x00"))
            output.write(self.binary)


def verify(original, result):
    for key in ("nodes", "materials", "textures", "samplers", "scenes"):
        check(original.doc[key] == result.doc[key], f"Changed {key}")
    for old, new in zip(original.doc["images"], result.doc["images"], strict=True):
        check(original.view(old["bufferView"]) == result.view(new["bufferView"]), "Image mismatch")
    summary = []
    for (name, src, tree), (other, dst, flag) in zip(primitives(original.doc), primitives(result.doc), strict=True):
        check(name == other and tree == flag and src["material"] == dst["material"], "Primitive mismatch")
        before, after = original.accessor(src["indices"]), result.accessor(dst["indices"])
        check(before.shape == after.shape, "Index count changed")
        check(after.max() < np.iinfo(after.dtype).max, "Reserved index")
        check(tree or before.tobytes() == after.tobytes(), "Index stream changed outside trees")
        expected = set(src["attributes"]) - ({"TANGENT"} if tree else set())
        check(expected == dst["attributes"].keys(), "Unexpected attribute set")
        for key in expected:
            a = original.accessor(src["attributes"][key])
            b = result.accessor(dst["attributes"][key])
            if tree:
                a, b = a[before.ravel()], b[after.ravel()]
            check(a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes(), f"{name}: {key}")
        if tree:
            summary.append(
                {
                    "mesh": name,
                    "before": len(original.accessor(src["attributes"]["POSITION"])),
                    "after": len(result.accessor(dst["attributes"]["POSITION"])),
                    "triangles": len(after) // 3,
                    "index_bits": after.itemsize * 8,
                }
            )
    check(summary, "No eligible primitives")
    return summary


def _terrain(scene):
    for mesh in scene.doc["meshes"]:
        if mesh["name"] == "Glacial basin":
            (part,) = mesh["primitives"]
            streams = {**part["attributes"], "indices": part["indices"]}
            return {key: scene.accessor(i) for key, i in streams.items()}
    return {}


def _preserve_terrain(scene, reference):
    """Reuse only a numerically equivalent tangent stream on an identical terrain mesh."""
    before, after = _terrain(Scene(reference)), _terrain(scene)
    if "TANGENT" not in before or before.keys() != after.keys():
        return
    for key, old in before.items():
        new = after[key]
        if old.dtype != new.dtype or old.shape != new.shape:
            return
        if key != "TANGENT" and old.tobytes() != new.tobytes():
            return
    old, new = before["TANGENT"], after["TANGENT"]
    if not np.allclose(old, new, rtol=0, atol=0.00011):
        return
    scene.bin = memoryview(bytearray(scene.bin))
    _terrain(scene)["TANGENT"][:] = old


def pack(source, output, reference=None):
    """Pack a private raw export and publish it only after the size and attribute checks."""
    check(source.resolve() != output.resolve(), "Use a separate output")
    scene = Scene(source)
    if reference and reference.is_file():
        _preserve_terrain(scene, reference)
    writer = Writer(scene)
    writer.build()
    with TemporaryDirectory(dir=output.parent) as temp:
        path = Path(temp) / "aether.glb"
        writer.write(path)
        check(path.stat().st_size <= LIMIT, "Aether exceeds the 60 MiB runtime limit")
        summary = verify(scene, Scene(path))
        check(len(summary) == 4, "Expected four plant batches")
        path.replace(output)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--masters", type=Path, help="Reopen the packed Aether master")
    parser.add_argument("--reference", type=Path, help="Override the unchanged glacier's reference GLB")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    output = args.out.resolve()
    if any(output.is_relative_to(ROOT / folder) for folder in ("assets", "game")):
        parser.error("Use a separate build directory")
    if args.reference and not args.reference.is_file():
        parser.error("Missing reference GLB")
    reference = args.reference or ROOT / "assets/stage/worlds/aether.glb"
    output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(HERE))
    from build import build, publish

    with TemporaryDirectory(dir=output) as temp:
        raw = Path(temp) / "aether.glb"
        if args.masters:
            publish(args.masters.resolve() / "aether.blend", raw)
        else:
            build("aether", raw.parent, False)
        result = pack(raw, output / raw.name, reference)
        if not args.masters:
            raw.with_suffix(".blend").replace(output / "aether.blend")
        sys.stdout.write(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
