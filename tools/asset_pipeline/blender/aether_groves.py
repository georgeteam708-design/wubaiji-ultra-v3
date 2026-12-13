"""Closed branches and foliage for Aether's floating terraces. Four material batches."""

from __future__ import annotations

from itertools import pairwise
from math import cos, sin, tau
from random import Random

import bpy
import numpy as np
from estuary import UP, Geometry, radial
from mathutils import Vector


def _scale(paint, factor):
    return tuple(factor * value for value in paint)


def _leaf_grain():
    """Tile of overlapping pinnae with darker margins and a raised vein. The gaps open up the crown."""
    rng = np.random.default_rng(7518)
    n = 384
    values = np.zeros((n, n), np.float32)
    v, u = np.mgrid[-18:19, -18:19]
    for _ in range(820):
        x, y = rng.integers(n, size=2)
        a = rng.uniform(-2.9, 2.9)
        along = (u * cos(a) + v * sin(a)) / rng.uniform(7.0, 17.0)
        across = (v * cos(a) - u * sin(a)) / rng.uniform(3.0, 7.0) + along**2 * 0.35
        radius = along**2 + np.abs(across)
        mask = radius < 1
        ribs = 0.14 * np.maximum(0, 1.0 - np.abs(across) * 7.0)
        light = rng.uniform(0.67, 1.12) * (1.03 - 0.27 * radius + 0.14 * along + 0.19 * across + ribs)
        values[(y + v[mask]) % n, (x + u[mask]) % n] = light[mask]
    rgba = np.ones((n, n, 4), np.float32)
    rgba[:, :, :3] = np.clip(values, 0.1, 1.0)[:, :, None]
    rgba[:, :, 3] = values > 0
    image = bpy.data.images.new("Terrace leaf veins", width=n, height=n, alpha=True)
    image.pixels.foreach_set(rgba.ravel())
    image.update()
    image.pack()
    return image


def _bark():
    from surfaces import _field, _image

    rng = np.random.default_rng(11821)
    stripe = _field(rng, 21, 3) + 0.55 * _field(rng, 49, 8) + 0.31 * _field(rng, 116, 19)
    pores = _field(rng, 108, 73)
    shade = 0.57 + 0.23 * stripe + 0.13 * pores - 0.28 * np.maximum(0, 1 - np.abs(stripe + 0.69) * 5.1)
    return _image("Orchard bark", np.clip(shade, 0.17, 1.0)[:, :, None], srgb=True)


def _finish(batch, name, image=None):
    mesh = batch.output(name, 0.86).data
    mesh.shade_smooth()
    material = mesh.materials[0]
    material.use_backface_culling = True
    if not image:
        return
    tree = material.node_tree
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.location = (-740, -30)
    bsdf = tree.nodes["Principled BSDF"]
    tint = bsdf.inputs["Base Color"].links[0].from_socket
    tint.node.location = (-720, 210)
    mix = tree.nodes.new("ShaderNodeMixRGB")
    mix.location = (-320, 220)
    mix.blend_type = "MULTIPLY"
    mix.inputs[0].default_value = 1
    tree.links.new(tint, mix.inputs[1])
    tree.links.new(tex.outputs["Color"], mix.inputs[2])
    tree.links.new(mix.outputs[0], bsdf.inputs["Base Color"])
    if isinstance(batch, Whorls):
        material.name = "Maple foliage"
        cutout = tree.nodes.new("ShaderNodeMath")
        cutout.location = (-320, -90)
        cutout.operation = "GREATER_THAN"
        cutout.inputs[1].default_value = 0.36
        tree.links.new(tex.outputs["Alpha"], cutout.inputs[0])
        tree.links.new(cutout.outputs[0], bsdf.inputs["Alpha"])
        uv = np.asarray(batch.uv, np.float32)
    else:
        axes = ((0.98, -0.023), (0.68, 0.061), (0.021, 0.57))
        uv = np.asarray(batch.vertices, np.float32) @ np.asarray(axes, np.float32)
    idx = np.empty(len(mesh.loops), np.int32)
    mesh.loops.foreach_get("vertex_index", idx)
    mesh.uv_layers.new().data.foreach_set("uv", uv[idx].ravel())
    mesh.update()


def _blade(mesh, base, axis, wing, arch, paint):
    """A closed, folded leaf with a raised midrib, tapered root and distinct underside."""
    mid = base + axis * 0.46
    root = mesh.point(base, paint, 0.52)
    right = mesh.point(mid - wing, paint, 0.84)
    tip = mesh.point(base + axis, paint, 1.25)
    left = mesh.point(mid + wing, paint, 0.95)
    ridge = mesh.point(mid + arch, paint, 1.18)
    belly = mesh.point(mid - arch * 0.46, paint, 0.44)
    for a, b in pairwise((root, right, tip, left, root)):
        mesh.faces.extend(((a, b, ridge), (b, a, belly)))


def _palmate(mesh, base, axis, wing, arch, color):
    """Three pointed lobes and two lateral teeth around a thick raised vein."""
    mid = base + axis * 0.41
    ridge = mesh.point(mid + arch, color, 1.24)
    underside = mesh.point(mid - arch * 0.29, color, 0.46)
    outline = [
        (0, 0),
        (0.29, -1.1),
        (0.4, -0.67),
        (0.79, -0.91),
        (0.62, -0.31),
        (1, 0),
        (0.62, 0.31),
        (0.79, 0.91),
        (0.4, 0.67),
        (0.29, 1.1),
    ]
    rim = [mesh.point(base + axis * a + wing * b + arch * (a * b), color, 0.64 + 0.61 * a) for a, b in outline]
    for i, edge in enumerate(rim):
        mesh.faces.extend(((rim[i - 1], edge, ridge), (edge, rim[i - 1], underside)))


def _bough(wood, rng, path, paint, sides):
    """Taper along the fork, keeping a continuous bark grain on its shaded side."""
    first = len(wood.vertices)
    wood.sweep(path, paint, sides)
    for i in range(sides):
        grain = rng.uniform(0.63, 1.3)
        for j in range(len(path)):
            value = grain * (0.64 + 0.45 * j / (len(path) - 1))
            wood.colors[first + j * sides + i] = (*_scale(paint, value), 1.0)


class Whorls(Geometry):
    """Closed pairs of fluted surfaces with leaf grain mapped in the local plane of each twig."""

    def __init__(self):
        super().__init__()
        self.uv = []

    def bud(self, pos, color, gain, u, v):
        self.uv.append((u, v))
        return self.point(pos, color, gain)


def _fan(mesh, rng, base, outward, size, tint, lobes):
    """Irregular radial folds, broad at the stem and broken up towards the tip."""
    axis = outward.normalized()
    side = UP.cross(axis).normalized()
    rise = axis.cross(side)
    center = base + axis * (0.28 * size)
    u, v = rng.random(), rng.random()
    density = min(0.86, size * 0.82)
    lower = mesh.bud(center - rise * (0.53 * size), tint, 0.47, u, v)
    upper = mesh.bud(center + rise * (0.55 * size), tint, 1.31, u, v)
    ring = []
    turn = rng.random() * tau
    count = lobes * 2
    for i in range(count):
        angle = (i + rng.uniform(-0.2, 0.2)) * tau / count + turn
        reach = rng.uniform(0.87, 1.41) if i % 2 else rng.uniform(0.49, 0.92)
        x, y = cos(angle) * reach, sin(angle) * reach * 0.91
        z = rng.uniform(-0.36, 0.38)
        pos = center + (axis * x + side * y + rise * z) * size
        gain = (1.09 + z + x * 0.14) * rng.uniform(0.69, 1.32)
        ring.append(mesh.bud(pos, tint, gain, u + density * x, v + density * y))
    for i, b in enumerate(ring):
        mesh.faces.extend(((ring[i - 1], b, upper), (b, ring[i - 1], lower)))


def _leafy_shoot(leaves, rng, start, tip, scale, color, count):
    """Alternate leaf stalks along the terminal shoot, then fan out at its tip."""
    aim = (tip - start).normalized()
    side = UP.cross(aim).normalized()
    for j in range(count):
        turn = (j % 2 * 2 - 1) * rng.uniform(0.44, 1.37) if j else 0
        heading = aim * cos(turn) + side * sin(turn)
        axis = (heading + UP * rng.uniform(-0.88, 0.41)).normalized()
        cross = UP.cross(axis).normalized()
        roll = rng.uniform(-0.85, 0.85)
        wing = cross * cos(roll) + axis.cross(cross) * sin(roll)
        arch = axis.cross(wing)
        length = rng.uniform(0.24, 0.47) * scale
        node = tip.lerp(start, j * 0.71 / count)
        tint = _scale(color, rng.uniform(0.69, 1.41) * (1.22 - 0.39 * j / count))
        _palmate(leaves, node, axis * length, wing * (0.52 * length), arch * (0.064 * length), tint)


def _sprig(leaves, whorls, rng, fork, axis, scale, color, bark, detail):
    end = fork + axis
    elbow = fork.lerp(end, 0.55) - UP * (0.21 * scale)
    leaves.sweep([(fork, scale * 0.066), (elbow, scale * 0.046), (end, scale * 0.016)], bark, 3)
    d = Vector((axis.x, axis.y, 0)).normalized()
    side = UP.cross(d)
    if detail > 1:
        _leafy_shoot(leaves, rng, elbow, end, scale, color, 6)
    else:
        _fan(whorls, rng, end, d + UP * rng.uniform(-0.45, 0.95), scale, color, 6 if detail else 4)
    for i in range(detail):
        across = side * ((-1.0 if i % 2 else 1.0) * rng.uniform(0.45, 1.04))
        start = elbow.lerp(end, (i + 1) / (detail + 1))
        tip = start + (across + d * rng.uniform(0.41, 1.23) + UP * rng.uniform(-0.77, 0.89)) * scale
        leaves.sweep([(start, scale * 0.029), (tip, scale * 0.008)], bark, 3)
        if detail > 1:
            _leafy_shoot(leaves, rng, start, tip, scale, color, 8)
            continue
        for j in range(3):
            angle = rng.uniform(-0.32, 0.32) + (j % 3 - 1) * 1.11
            aim = (tip - start).normalized()
            heading = aim * cos(angle) + UP.cross(aim) * sin(angle)
            length = scale * rng.uniform(0.18, 0.46)
            wing = UP.cross(heading).normalized() * length * rng.uniform(0.25, 0.41)
            leaf = heading + UP * rng.uniform(-0.63, 0.53)
            node = tip.lerp(start, 0.145 * (j // 3))
            _blade(leaves, node, leaf * length, wing, UP * (length * 0.09), _scale(color, rng.uniform(0.88, 1.53)))


def _maple(wood, leaves, whorls, rng, base, h, detail):
    bark = rng.choice(((0.146, 0.065, 0.037), (0.21, 0.111, 0.061), (0.168, 0.086, 0.049)))
    pigment = rng.choice(((0.93, 0.14, 0.026), (0.79, 0.054, 0.024), (0.985, 0.269, 0.03)))
    wind = radial(rng.random() * tau)
    turn = UP.cross(wind)
    trunk = [
        (base + (UP * z + wind * x + turn * y) * h, width * h)
        for z, x, y, width in (
            (0, 0, 0, 0.059),
            (0.056, 0.004, 0, 0.037),
            (0.21, 0.034, 0.012, 0.031),
            (0.34, 0.037, -0.013, 0.028),
            (0.52, 0.002, -0.026, 0.021),
            (0.66, -0.027, 0.027, 0.016),
            (0.82, 0.025, 0.045, 0.009),
            (0.924, 0.048, 0.025, 0.003),
        )
    ]
    _bough(wood, rng, trunk, bark, 9 if detail else 6)
    for i in range(5):
        ray = radial(i * tau / 5 + rng.uniform(0, 0.45))
        root = base + h * ray * rng.uniform(0.084, 0.145)
        wood.sweep([(base + UP * h * 0.079, h * 0.027), (root, h * 0.008)], bark, 4)
    if detail > 1:
        _leafy_shoot(leaves, rng, trunk[-2][0], trunk[-1][0], h * 0.089, pigment, 8)
    else:
        _fan(whorls, rng, trunk[-1][0], wind, h * 0.088, pigment, 6)
    phase = rng.random() * tau
    count = 12 if detail else 9
    for i in range(count):
        t = i / (count - 1)
        direction = radial(phase + 2.39996 * i + rng.uniform(-0.21, 0.21))
        along = UP.cross(direction)
        z = 2.8 + 3.46 * t
        fork = trunk[int(z)][0].lerp(trunk[int(z) + 1][0], z % 1)
        run = h * (0.298 - 0.21 * t**1.55) * rng.uniform(0.82, 1.1)
        shoulder = fork + direction * (0.48 * run) + (UP * 0.083 + along * rng.uniform(-0.058, 0.058)) * h
        tip = fork + direction * run + UP * h * rng.uniform(0.105, 0.181)
        width = h * (0.018 - 0.01 * t)
        _bough(wood, rng, [(fork, width), (shoulder, width * 0.69), (tip, width * 0.21)], bark, 5)
        for j in range(5 if detail else 4):
            side = (1 if j % 2 else -1) * (0.52 + rng.random() * 0.68)
            branch = shoulder.lerp(tip, 0.23 * j)
            azimuth = direction * rng.uniform(0.26, 1.09) + along * side
            lift = rng.uniform(-0.04, 0.63) if j < 4 else 0.94
            scale = h * rng.uniform(0.072, 0.119) * (1.0 - t * 0.17)
            color = _scale(pigment, (0.58 + t * 0.52) * rng.uniform(0.68, 1.23))
            _sprig(leaves, whorls, rng, branch, (azimuth + UP * lift) * scale, scale, color, bark, detail)


def _cypress(wood, leaves, whorls, rng, base, h, near):
    bark = (0.125, 0.074, 0.046)
    pigment = rng.choice(((0.064, 0.155, 0.061), (0.118, 0.195, 0.054), (0.045, 0.123, 0.087)))
    wind = radial(rng.random() * tau) * rng.uniform(0.017, 0.064)
    crown = base + h * (UP * 0.943 + wind)
    _bough(wood, rng, [(base, 0.029 * h), (base.lerp(crown, 0.18), 0.019 * h), (crown, 0.003 * h)], bark, 6)
    phase = rng.random() * tau
    count = 31 if near else 17
    for j in range(count):
        t = j / count
        d = radial(phase + j * 2.39996 + rng.uniform(-0.23, 0.23))
        side = UP.cross(d)
        root = base.lerp(crown, 0.115 + 0.86 * t)
        radius = h * (0.026 + 0.093 * (1 - t) ** 0.74) * rng.uniform(0.74, 1.26)
        stem = (d * radius + UP * h * (0.07 + 0.056 * t)) * (1.0 - 0.32 * t)
        tip = root + stem * 0.66
        leaves.sweep([(root, radius * 0.059), (tip, radius * 0.016)], bark, 3)
        color = _scale(pigment, rng.uniform(0.57, 1.25) * (0.71 + 0.44 * t))
        _fan(whorls, rng, tip, d * rng.uniform(0.48, 1.09) + UP, radius * 1.07, color, 5 if near else 4)
        for k in (-1, 1) if near else (1,):
            start = root.lerp(tip, 0.87)
            heading = (d * 0.39 + UP * rng.uniform(0.55, 1.18) + side * (k * 0.71)).normalized()
            axis = heading * radius * rng.uniform(0.81, 1.31)
            wing = UP.cross(axis).normalized() * radius * 0.13
            _blade(leaves, start, axis, wing, axis.cross(wing).normalized() * radius * 0.065, color)


def _pendant(flowers, rng, start, axis, width, color):
    """Individual florets spiral down the stem, becoming smaller near the tip."""
    tangent = axis.cross(Vector((1, 0, 0))).normalized()
    normal = axis.cross(tangent).normalized()
    phase = rng.random() * tau
    for i in range(10):
        t = i * 0.104
        a = phase + i * 2.39996
        ray = tangent * cos(a) + normal * sin(a)
        size = width * (1.37 - 0.71 * t)
        reach = axis.normalized() * (1.66 * size) + ray * (size * rng.uniform(0.65, 1.27))
        wing = axis.cross(ray).normalized() * (0.64 * size)
        ridge = reach.cross(wing).normalized() * (0.56 * size)
        shade = _scale(color, rng.uniform(0.63, 1.12) + 0.23 * t)
        _blade(flowers, start + axis * t, reach, wing, ridge, shade)


def _vine(whorls, leaves, flowers, rng, p, d, scale, bloom):
    pigment = rng.choice(((0.069, 0.207, 0.053), (0.164, 0.264, 0.047), (0.092, 0.171, 0.062)))
    tangent = UP.cross(d)
    center = p + d * (0.13 * scale)
    for j in range(-1, 2):
        root = center + tangent * (j * 0.52 * scale)
        _fan(
            whorls, rng, root + UP * 0.16, d + UP * rng.uniform(0.17, 0.66), rng.uniform(0.49, 0.81) * scale, pigment, 6
        )
        length = rng.uniform(1.13, 3.46) * scale
        end = root + (d * 0.25 + tangent * rng.uniform(-0.24, 0.24)) * scale - UP * length
        leaves.sweep([(root, 0.018 * scale), (end, 0.01 * scale)], pigment, 3)
        for k in range(7):
            t = (k + rng.uniform(0, 0.41)) / 7
            side = tangent * (1.0 if k % 2 else -1.0)
            size = (0.27 - 0.13 * t) * scale * rng.uniform(0.67, 1.29)
            axis = d * rng.uniform(0.22, 0.77) + side * rng.uniform(0.49, 0.89) - UP * rng.uniform(0.31, 1.16)
            wing = UP.cross(axis).normalized() * 0.32
            _blade(leaves, root.lerp(end, t), axis * size, wing * size, axis.cross(wing) * (0.12 * size), pigment)
        if bloom:
            tint = rng.choice(((0.68, 0.34, 0.91), (0.47, 0.244, 0.79), (0.89, 0.67, 1.0)))
            _pendant(flowers, rng, root.lerp(end, 0.45), (end - root) * 0.51, 0.12 * scale, tint)


def _stand(rng, p, radius, index):
    """Irregular spacing between trees, keeping the gallery, spouts and brass pillars open."""
    points = []
    if index == 0:
        points.extend(((Vector((-42.38, 82.85, 21.92)), 5.45, True), (Vector((-37.1, 89.5, 21.92)), 7.92, False)))
    for maple in (True, False):
        count = (4 if index < 3 else 1) if maple else (8 if index < 4 else 4)
        for _ in range(count - (1 if index == 0 else 0)):
            for _attempt in range(48):
                theta = rng.uniform(-1.06, 4.14)
                offset = radial(theta) * radius * rng.uniform(0.68, 0.927)
                q = p + offset - UP * 0.08
                if index < 4 and q.y < p.y and abs(q.x - (-47, -22, 57, 68)[index]) < 3.0:
                    continue
                if index == 0 and offset.length < 0.75 * radius:
                    continue
                if any(
                    (q - other).length < radius * (0.139 + 0.069 * maple + 0.069 * other_maple)
                    for other, _, other_maple in points
                ):
                    continue
                h = rng.uniform(4.1, 5.72) if maple else rng.uniform(0.275, 0.553) * radius
                points.append((q, h, maple))
                break
    return points


def orchards(_layouts, islands):
    wood, leaves, whorls, flowers = Geometry(), Geometry(), Whorls(), Geometry()
    for index, (x, y, h, r) in enumerate(islands):
        p = Vector((x, y, h))
        rng = Random(183 + index * 911)
        for j, (q, height, maple) in enumerate(_stand(rng, p, r, index)):
            if maple:
                detail = 5 if index == 0 and j == 0 else int(index < 4)
                _maple(wood, leaves, whorls, rng, q, height, detail)
            else:
                _cypress(wood, leaves, whorls, rng, q, height, index < 4)
        n = 17 if index < 4 else 7
        for k in range(n):
            d = radial((k + rng.random()) * tau / n)
            q = p + d * r
            if index < 4 and q.y < y and abs(q.x - (-47, -22, 57, 68)[index]) < 4:
                continue
            _vine(whorls, leaves, flowers, rng, q, d, rng.uniform(0.83, 1.59), rng.random() < 0.64)
    _finish(whorls, "Maple / leaf whorls", _leaf_grain())
    _finish(wood, "Maple / orchard limbs", _bark())
    _finish(leaves, "Terraces / wisteria and cypresses")
    _finish(flowers, "Terraces / wisteria blossoms")
