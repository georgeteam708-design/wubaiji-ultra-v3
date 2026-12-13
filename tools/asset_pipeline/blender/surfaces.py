"""Bake seamless tiles into the Blender master. No generated shader is needed in Godot."""

from __future__ import annotations

from math import atan2, hypot, tau

import bpy
import numpy as np

SIZE = 512


def _field(rng, count, rows=None):
    rows = rows or count
    lattice = rng.uniform(-1, 1, (rows, count)).astype(np.float32)

    def blend(size):
        t = np.arange(SIZE, dtype=np.float32) * (size / SIZE)
        i = t.astype(int)
        frac = t - i
        return i, (i + 1) % size, frac * frac * (3.0 - 2.0 * frac)

    u, u1, s = blend(count)
    v, v1, t = blend(rows)
    along = lattice[:, u] * (1.0 - s) + lattice[:, u1] * s
    return (along[v] * (1.0 - t[:, None]) + along[v1] * t[:, None]).astype(np.float32)


def _tile(metal):
    rng = np.random.default_rng(8717 if metal else 6521)
    v, u = np.mgrid[0:SIZE, 0:SIZE].astype(np.float32) / SIZE
    grain = rng.uniform(-1, 1, u.shape).astype(np.float32)
    flow = _field(rng, 24, 4) + 0.58 * _field(rng, 64, 7) + 0.34 * _field(rng, 128, 6)
    pores = _field(rng, 84) + 0.57 * _field(rng, 176) + 0.34 * grain
    salts = _field(rng, 6) + 0.6 * _field(rng, 13) + 0.28 * _field(rng, 27) + 0.19 * _field(rng, 52)
    lines = 6 if metal else 10
    y = lines * v + (0.0 if metal else 0.016 * pores + 0.012 * salts)
    x = (4 if metal else 5) * u + np.floor(y) * 0.5
    cell = rng.uniform(-1, 1, (lines, 5))[np.floor(y).astype(int) % lines, np.floor(x).astype(int) % 5]
    joint = np.minimum(np.abs(y - np.round(y)), np.abs(x - np.round(x)) * 1.6)
    bevel = np.clip((0.041 - joint) / 0.034, 0, 1)
    if metal:
        oxide = np.clip(0.69 + 0.54 * salts + 0.21 * flow + 0.15 * pores + 0.13 * cell, 0, 1)
        sheet = np.array([0.69, 0.395, 0.216])
        salt = np.array([0.18, 0.453, 0.398])
        rgb = sheet + oxide[:, :, None] * (salt - sheet)
        gain = 0.99 + 0.087 * grain + 0.078 * pores + 0.089 * cell + 0.076 * flow - 0.34 * bevel
        depth = 0.41 * bevel + 0.044 * pores - 0.016 * flow
        roughness = 0.28 + 0.41 * oxide + 0.085 * pores
        metallic = 0.92 - 0.55 * oxide
    else:
        pits = np.clip(2.6 * (pores - 0.81), 0, 1)
        rgb = np.array([0.97, 0.965, 0.94])
        gain = (
            0.91
            + 0.039 * grain
            + 0.062 * pores
            + 0.072 * cell
            + 0.047 * flow
            + 0.084 * salts
            - 0.27 * bevel
            - 0.19 * pits
        )
        depth = -0.54 * bevel + 0.056 * pores - 0.13 * pits
        roughness = 0.81 + 0.08 * pores
        metallic = np.zeros_like(depth)
    pigment = np.clip(rgb * gain[:, :, None], 0, 1)
    slope = [np.roll(depth, 1, axis) - np.roll(depth, -1, axis) for axis in (1, 0)]
    normal = np.stack([*slope, np.ones_like(depth)], axis=-1)
    normal = 0.5 + 0.5 * normal / np.linalg.norm(normal, axis=2, keepdims=True)
    rm = np.stack([np.ones_like(depth), np.clip(roughness, 0.12, 1.0), metallic], axis=-1)
    return pigment, normal, rm


def _image(name, data, srgb=False):
    image = bpy.data.images.new(name, width=SIZE, height=SIZE, alpha=False)
    image.colorspace_settings.name = "sRGB" if srgb else "Non-Color"
    pixels = np.ones((SIZE, SIZE, 4), dtype=np.float32)
    pixels[:, :, :3] = data
    image.pixels.foreach_set(pixels.ravel())
    image.update()
    image.pack()
    return image


def _nodes(mat, metal):
    tree = mat.node_tree
    shader = tree.nodes.get("Principled BSDF")
    shader.inputs["Emission Strength"].default_value = 0
    pigment, normal_map, rm = _tile(metal)

    def tile(kind, data, y, srgb=False):
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = _image(f"{mat.name} {kind}", data, srgb)
        node.location = (-950, y)
        return node.outputs["Color"]

    texture = tile("Pigment", pigment, 310, True)
    base = shader.inputs["Base Color"]
    if not metal:
        mul = tree.nodes.new("ShaderNodeMixRGB")
        mul.blend_type = "MULTIPLY"
        mul.location = (-330, 300)
        mul.inputs[0].default_value = 1
        tree.links.new(base.links[0].from_socket, mul.inputs[2])
        tree.links.new(texture, mul.inputs[1])
        texture = mul.outputs[0]
    tree.links.new(texture, base)
    split = tree.nodes.new("ShaderNodeSeparateColor")
    split.location = (-350, -100)
    tree.links.new(tile("Roughness and metal", rm, -40), split.inputs[0])
    for channel, label in ((1, "Roughness"), (2, "Metallic")):
        tree.links.new(split.outputs[channel], shader.inputs[label])
    normal = tree.nodes.new("ShaderNodeNormalMap")
    normal.location = (-340, -410)
    tree.links.new(tile("Normal", normal_map, -370), normal.inputs["Color"])
    tree.links.new(normal.outputs["Normal"], shader.inputs["Normal"])


def _map(obj, drums):
    mesh = obj.data
    uv = mesh.uv_layers.active or mesh.uv_layers.new()
    colors = mesh.color_attributes.active_color
    for face in mesh.polygons:
        name = mesh.materials[face.material_index].name
        if name not in ("Weathered copper", "Porcelain", "Limestone voussoirs"):
            continue
        cx, cy, _ = face.center
        ox, oy, oz, r, _ = min(drums, key=lambda p: hypot(p[0] - cx, p[1] - cy))
        copper = name == "Weathered copper"
        theta = atan2(cy - oy, cx - ox) / tau
        for loop in face.loop_indices:
            x, y, z = mesh.vertices[mesh.loops[loop].vertex_index].co
            turn = atan2(y - oy, x - ox) / tau
            turn -= round(turn - theta)
            if abs(face.normal.z) > 0.91:
                coords = (x / 3, y / 3)
            elif name == "Limestone voussoirs":
                u = x if abs(face.normal.y) > abs(face.normal.x) else y
                coords = u / 3.2, z / 3.2
            elif copper:
                coords = turn * round(2 * r), (z - oz) / 2.8
            else:
                coords = turn * round(tau * r / 4.2), z / 4.2
            uv.data[loop].uv = coords
            if copper:
                colors.data[loop].color = (1, 1, 1, 1)


def weather(drums):
    for obj in bpy.context.scene.objects:
        if obj.name.endswith((" / meridian dome", " / western transit", " / suspension bridge", "Limestone voussoirs")):
            _map(obj, drums)
    _nodes(bpy.data.materials["Weathered copper"], True)
    limestone = bpy.data.materials["Porcelain"]
    _nodes(limestone, False)
    bpy.data.objects["Limestone voussoirs"].data.materials[0] = limestone
