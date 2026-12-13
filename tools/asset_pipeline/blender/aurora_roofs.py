"""Static rolled metal panels for the polar stations, in Blender metres."""

from itertools import pairwise
from math import cos, pi, radians, sin, tau

from aether import _projection
from estuary import UP, Geometry, radial
from surfaces import _nodes

RIM = (0.29, 0.138, 0.055)
STEEL = (0.041, 0.062, 0.075)
EDGE = (0.51, 0.289, 0.118)
TARNISH = (0.092, 0.197, 0.176)


def _drum(mesh, center, profile, color, n=48):
    mesh.sweep([(center + UP * h, r) for h, r in profile], color, n)


def _kit(metal, base, front):
    # A rolled weather skirt, a dark roller race and a projecting drip edge.
    _drum(
        metal,
        base,
        ((-0.94, 6.01), (-0.77, 6.29), (-0.61, 6.29), (-0.54, 5.94), (-0.17, 5.94), (-0.12, 6.15), (0.07, 6.15)),
        STEEL,
    )
    _drum(metal, base, ((-0.55, 6.04), (-0.41, 6.08), (-0.38, 6.04)), RIM)
    _drum(metal, base, ((-0.1, 6.24), (0.055, 6.24), (0.165, 5.98)), TARNISH)
    for i in range(24):
        d = radial(i * tau / 24)
        p = base + 6 * d
        metal.sweep(((p - UP * 0.66, 0.135), (p - UP * 0.24, 0.119)), EDGE, 6)
    scope = front * cos(0.60) + UP * sin(0.60)
    # Couplings, dew shield, recessed objective and an equatorial trunnion.
    metal.sweep(
        [(base + scope * t, r) for t, r in ((-0.55, 1.18), (1.8, 1.12), (2.1, 0.89), (5.42, 0.74), (7.48, 0.68))],
        STEEL,
        24,
    )
    for t, r in ((3.68, 0.927), (5.52, 0.84), (6.22, 0.82), (7.45, 0.86)):
        metal.sweep(((base + scope * (t - 0.16), r), (base + scope * t, r)), RIM if t != 7.45 else EDGE, 24)
    metal.sweep(((base + scope * 7.45, 0.67), (base + scope * 7.55, 0.56)), (0.012, 0.034, 0.058), 24)
    metal.sweep(((base + scope * 7.53, 0.48), (base + scope * 7.565, 0.395)), (0.038, 0.134, 0.158), 24)


def _half(panels, uv, metal, base, front, sign):
    # Keep the shutter slot clear of the optical tube across the whole meridian.
    side = UP.cross(front) * sign
    angles = [(0.184, 1.025), (0.201, 1.025), (0.216, 1.0)]
    step = (pi / 2 - 0.216) / 9
    for i in range(1, 9):
        t = 0.216 + i * step
        angles.extend(((t - 0.013, 1), (t - 0.006, 1.014), (t + 0.006, 1.014), (t + 0.013, 1)))
    angles.extend(((pi / 2 - 0.05, 1), (pi / 2 - 0.012, 1)))
    rows = []
    for j in range(37):
        a = j * pi / 36
        rise = sin(a)
        bow = front * (5.96 * cos(a)) + UP * (4.80 * rise)
        row = []
        for b, factor in angles:
            # Each sheet bends around the meridian. Fade oxidation under the raised folds.
            p = base + (bow * cos(b) + side * (5.96 * sin(b))) * factor
            tint = (0.38, 0.45, 0.425) if factor > 1 else (0.91, 0.93, 0.89)
            index = panels.point(p, tint, 0.73 + 0.24 * rise + 0.06 * cos(24 * b + sign))
            uv[index] = (b / (step * 4), j / 10.0)
            row.append(index)
        rows.append(row)
    for a, b in pairwise(rows):
        for i in range(1, len(a)):
            panels.faces.append((a[i - 1], a[i], b[i], b[i - 1])[::sign])
    cap = tuple(row[-1] for row in rows)[::-sign]
    for a, b in pairwise(cap[1:]):
        panels.faces.append((cap[0], a, b))
    # Deep standing channels define both edges of the aperture at skyline scale.
    lip = []
    for row in rows:
        p = panels.vertices[row[0]]
        lip.append(p)

    def inner(v):
        return base + (v - base) * 0.895

    for j, (p, q) in enumerate(pairwise(lip)):
        if j % 2 == 0:
            metal.rail(p, lip[j + 2], 0.125, EDGE if j < 18 else RIM)
        metal.faces.append(tuple(metal.point(v, STEEL) for v in (p, q, inner(q), inner(p)))[::sign])
    for j in (1, 7, 13, 20, 26, 32, 35):
        v = lip[j]
        metal.rail(v - side * 0.17, v + side * 0.42, 0.11, TARNISH)


def _lantern(panels, metal, glass, high):
    # Hollow belfry, folded down-swept skirt and a standing seam needle roof.
    base = high + UP * 9.55
    _drum(panels, base, ((0, 4.19), (0.26, 4.16), (0.97, 2.66), (1.32, 1.58)), (0.52, 0.67, 0.63), 16)
    _drum(metal, base, ((-0.17, 4.21), (0.08, 4.26), (0.14, 4.13)), STEEL, 32)
    _drum(metal, base, ((1.18, 1.65), (1.35, 1.78), (1.47, 1.76)), RIM, 16)
    _drum(glass, base, ((1.32, 0.94), (2.96, 0.94)), (0.99, 0.63, 0.30), 16)
    _drum(
        panels,
        base,
        ((2.88, 2.12), (3.04, 2.1), (3.63, 1.47), (4.81, 0.95), (6.47, 0.35), (6.78, 0.19)),
        (0.63, 0.79, 0.69),
        16,
    )
    _drum(metal, base, ((2.78, 2.02), (2.91, 2.15), (3.02, 2.07)), STEEL, 16)
    _drum(metal, base, ((6.34, 0.24), (6.68, 0.42), (7.02, 0.22), (8.51, 0.056)), EDGE, 12)
    for i in range(8):
        d = radial(i * pi / 4)
        foot = base + d * 1.37
        metal.sweep(
            [(foot + UP * h, r) for h, r in ((1.41, 0.17), (1.64, 0.102), (2.62, 0.102), (2.84, 0.17))], STEEL, 6
        )
        for z in (1.58, 2.59):
            metal.rail(foot + UP * z, base + radial((i + 1) * pi / 4) * 1.37 + UP * z, 0.066, RIM)
        for z0, r0, z1, r1 in ((0.21, 4.14, 0.98, 2.67), (3.02, 2.13, 3.63, 1.5), (3.63, 1.5, 6.48, 0.34)):
            metal.rail(base + d * r0 + UP * z0, base + d * r1 + UP * z1, 0.065, EDGE)


def _finish(panels, uv):
    obj = panels.output("Weathered copper", 0.54, 0.58)
    obj.name = obj.data.name = "Sidereal clock / standing seam roofs"
    mesh = obj.data
    mesh.shade_smooth()
    mesh.set_sharp_from_angle(angle=radians(29))
    _projection(mesh, 3.75)
    # Preserve metric box projection on horizontal caps and the tower. Unroll curved faces.
    layer = mesh.uv_layers.active
    for face in mesh.polygons:
        if len(face.vertices) == 4 and face.vertices[0] in uv:
            for loop in face.loop_indices:
                layer.data[loop].uv = uv[mesh.loops[loop].vertex_index]
    mat = mesh.materials[0]
    _nodes(mat, True)
    tree = mat.node_tree
    base = tree.nodes.get("Principled BSDF").inputs["Base Color"]
    mix = tree.nodes.new("ShaderNodeMixRGB")
    mix.location = (-330, 300)
    mix.blend_type = "MULTIPLY"
    mix.inputs[0].default_value = 1
    tree.links.new(base.links[0].from_socket, mix.inputs[1])
    tree.links.new(next(n for n in tree.nodes if n.type == "VERTEX_COLOR").outputs["Color"], mix.inputs[2])
    tree.links.new(mix.outputs[0], base)
    mesh.update()


def station_roofs(low, high, metal, glass):
    base = low + UP * 4.38
    front = radial(-2.36)
    panels, uv = Geometry(), {}
    _kit(metal, base, front)
    for sign in (-1, 1):
        _half(panels, uv, metal, base, front, sign)
    _lantern(panels, metal, glass, high)
    _finish(panels, uv)
