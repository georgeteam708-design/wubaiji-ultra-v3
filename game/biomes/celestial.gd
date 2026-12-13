extends RefCounted
## Both paths are local to the authored world. Only the vertex shader advances time.

const Batch := preload("res://biomes/batch.gd")
const METEOR := preload("res://biomes/meteor.gdshader")
const SAIL := preload("res://biomes/sail.gdshader")


static func build(parent: Node3D, key: String, high: bool) -> void:
    if key == "aurora":
        _shower(parent, high)
    elif key == "aether":
        _regatta(parent, high)


static func _shower(parent: Node3D, high: bool) -> void:
    var ribbon := QuadMesh.new()
    ribbon.size = Vector2(70.0, 5.2)
    var batch := Batch.allocate(ribbon, 4 if high else 2)
    batch.custom_aabb = AABB(Vector3(-164, 24, -388), Vector3(319, 95, 117))
    var origins := [Vector3(-92, 67, -310), Vector3(75, 79, -327),
        Vector3(-48, 75, -370), Vector3(98, 89, -358)]
    var bearings := [-2.72, -0.61, -2.35, -0.53]
    # Phase, speed, brightness. The two fainter trails follow the same radiant.
    var pulses := [Color(17.2, 1.06, 1), Color(8.7, 1.28, 0.92),
        Color(13.1, 1.43, 0.58), Color(7.98, 1.34, 0.44)]
    for i in batch.instance_count:
        var basis := Basis(Vector3.BACK, bearings[i])
        batch.set_instance_transform(i, Transform3D(basis, origins[i]))
        batch.set_instance_custom_data(i, pulses[i])
    var mat := ShaderMaterial.new()
    mat.shader = METEOR
    Batch.attach(parent, "Perseids", batch, mat)


static func _regatta(parent: Node3D, high: bool) -> void:
    var tool := SurfaceTool.new()
    tool.begin(Mesh.PRIMITIVE_TRIANGLES)
    _fuselage(tool)
    for side: float in [-1.0, 1.0]:
        _wing(tool, side)
    tool.generate_normals()
    tool.index()
    var batch := Batch.allocate(tool.commit(), 2 if high else 1)
    batch.custom_aabb = AABB(Vector3(-80, 52, -307), Vector3(172, 28, 89))
    batch.set_instance_transform(0, Transform3D(Basis.from_scale(Vector3.ONE * 0.59), Vector3(-54, 63, -238)))
    batch.set_instance_custom_data(0, Color(TAU / 60.0, -0.28, 0))
    if high:
        batch.set_instance_transform(1, Transform3D(Basis.from_scale(Vector3.ONE * 0.43), Vector3(64, 67, -292)))
        batch.set_instance_custom_data(1, Color(TAU / 72.0, PI - 0.07, 0))
    var mat := ShaderMaterial.new()
    mat.shader = SAIL
    Batch.attach(parent, "Zephyr", batch, mat)


static func _fuselage(tool: SurfaceTool) -> void:
    # Taper the bronze keel to a forked, upward-swept tail.
    var shell := Color(0.135, 0.054, 0.021)
    var trim := Color(0.77, 0.34, 0.074)
    var lens := Color(0.21, 0.37, 0.64)
    var previous := PackedVector3Array()
    tool.set_uv(Vector2.ZERO)
    for i in 13:
        var u := i / 12.0
        var radius := 0.05 + sin(PI*u) * (0.32 + u * 1.37)
        var center := Vector3(-5.4 + 10.1*u, 1.42 * pow(1.0-u, 6) - 0.41, 0)
        var ring := PackedVector3Array()
        for j in 8:
            var a := j * TAU / 8.0
            ring.append(center + Vector3(0, sin(a), cos(a)) * radius)
        if i > 0:
            for j in ring.size():
                var k := (j + 1) % ring.size()
                var cockpit := i >= 7 and i <= 10 and (j == 1 or j == 2)
                tool.set_color(lens if cockpit else (trim if j == 0 or j == 3 or i == 11 else shell))
                for p in [previous[j], ring[j], previous[k], previous[k], ring[j], ring[k]]:
                    tool.add_vertex(p)
        previous = ring


static func _wing(tool: SurfaceTool, side: float) -> void:
    # Open ribs between the cambered leading foil and the narrow trailing spar.
    # Spanwise UVs drive the same deflection on both edges and the cutout braces.
    var brass := Color(0.57, 0.22, 0.042)
    var ivory := Color(0.97, 0.67, 0.29)
    var copper := Color(0.85, 0.34, 0.044)
    var prev := PackedVector3Array()
    for i in 13:
        var u := i / 12.0
        var tip := Vector3(-4.65*u*u, 4.65*u + 0.7*sin(TAU*u), side*(0.6 + 6.7*u))
        var chord := 0.12 + (1.0 - u*u) * (3.15 + 1.51*sin(PI*u))
        var section := PackedVector3Array()
        for t: float in [0.0, 0.09, 0.37, 0.91, 1.0]:
            section.append(tip + Vector3(chord*(0.62-t), chord*(0.105*sin(PI*t) - 0.19*t), 0))
        if i > 0:
            for j in 4:
                if j == 2 and i not in [1, 5, 9, 12]:
                    continue
                tool.set_color((ivory if i % 4 else copper) if j == 1 else brass)
                for index: int in [0, 2, 1, 1, 2, 3]:
                    var edge := j + (index & 1)
                    var current := index > 1
                    tool.set_uv(Vector2(side, u if current else (i-1)/12.0))
                    tool.add_vertex(section[edge] if current else prev[edge])
        prev = section
    tool.set_uv(Vector2.ZERO)
    tool.set_color(brass)
    tool.add_vertex(Vector3(-3.2, 0.15, 0))
    tool.add_vertex(Vector3(-6.3, 2.45, side * 2.25))
    tool.add_vertex(Vector3(-4.7, 0.56, 0))
