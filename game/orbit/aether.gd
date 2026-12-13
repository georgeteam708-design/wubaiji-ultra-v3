extends Node3D
## The terraced islands belong to the rotating globe, independent of the stage.
## Share three instanced building materials and a single waterfall surface.
const STREAM := preload("res://orbit/cascade.gdshader")
const RIPPLE := preload("res://orbit/bath.gdshader")
const MARBLE := Color(0.99, 0.926, 0.791)
const BRONZE := Color(0.92, 0.60, 0.27)
const BATH := Color(0.12, 0.735, 0.831)
var _blocks: Array[Transform3D] = []
var _metal: Array[Transform3D] = []
var _water: Array[Transform3D] = []
var _garden := SurfaceTool.new()
var _falls := SurfaceTool.new()
var _armillary := Node3D.new()


func _ready() -> void:
    name = "AetherTerraces"
    _garden.begin(Mesh.PRIMITIVE_TRIANGLES)
    _falls.begin(Mesh.PRIMITIVE_TRIANGLES)
    # Each archipelago is anchored at a longitude, with its own local vertical.
    for i in 2:
        var meridian := Basis(Vector3.UP, PI * i)
        var frame := Transform3D(meridian.rotated(meridian.x, 0.39), meridian * Vector3(0, 0.56, 6.36))
        _archipelago(frame, i)
    var cliff := StandardMaterial3D.new()
    cliff.vertex_color_use_as_albedo = true
    cliff.cull_mode = BaseMaterial3D.CULL_DISABLED
    cliff.roughness = 0.91
    _surface(_garden, cliff, "Basalt")
    var spray := ShaderMaterial.new()
    spray.shader = STREAM
    _surface(_falls, spray, "Veils")
    _batch("Travertine", _blocks, BoxMesh.new(), MARBLE, 0.1, 0.63)
    _batch("Brass", _metal, BoxMesh.new(), BRONZE, 0.65, 0.31)
    var cylinder := CylinderMesh.new()
    cylinder.top_radius = 1.0
    cylinder.bottom_radius = 1.0
    cylinder.height = 1.0
    cylinder.radial_segments = 48
    _batch("Cisterns", _water, cylinder, BATH, 0.22, 0.23)


func _surface(geometry: SurfaceTool, material: Material, label: String) -> void:
    var piece := MeshInstance3D.new()
    piece.name = label
    geometry.set_material(material)
    piece.mesh = geometry.commit()
    geometry.clear()
    piece.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    add_child(piece)


func _batch(label: String, parts: Array[Transform3D], mesh: PrimitiveMesh, color: Color, metal: float, roughness: float) -> void:
    var finish := StandardMaterial3D.new()
    finish.albedo_color = color
    finish.metallic = metal
    finish.roughness = roughness
    finish.emission_enabled = true
    finish.emission = color
    finish.emission_energy_multiplier = 0.085
    mesh.material = finish
    if label == "Cisterns":
        var ripple := ShaderMaterial.new()
        ripple.shader = RIPPLE
        mesh.material = ripple
    var batch := MultiMesh.new()
    batch.transform_format = MultiMesh.TRANSFORM_3D
    batch.mesh = mesh
    batch.instance_count = parts.size()
    for i in parts.size():
        batch.set_instance_transform(i, parts[i])
    var piece := MultiMeshInstance3D.new()
    piece.name = label
    piece.multimesh = batch
    piece.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    add_child(piece)


func _archipelago(frame: Transform3D, sector: int) -> void:
    var centre := frame.translated_local(Vector3(-0.47, 0.0, -0.28))
    _basin(centre, 1.64, sector)
    _gallery(centre, 1.39, 9)
    if sector == 0:
        _instrument(centre.translated_local(Vector3(0.0, 1.09, -0.14)))
    for step in 3:
        var raised := frame.translated_local(Vector3(1.39 + step * 0.42, -0.62 - 0.58 * step, 0.45 + 0.54 * step))
        var radius := 0.70 - 0.11 * step
        _basin(raised, radius, 6 + step)
        _pour(raised.rotated_local(Vector3.UP, 0.56), radius, 0.77 if step < 2 else 1.52, 0.47)
    for branch in [-0.55, -0.43, -0.18, 0.055, 0.17, 0.30]:
        _pour(centre.rotated_local(Vector3.UP, branch), 1.64, 2.51 + branch, 0.42)
    var outcrop := frame.translated_local(Vector3(-2.74, -0.91, 0.77))
    _basin(outcrop, 0.61, 10)
    _pour(outcrop, 0.61, 1.62, 0.40)
    var perch := frame.translated_local(Vector3(2.52, 0.98, -0.9))
    _basin(perch, 0.84, 13)
    _gallery(perch, 0.75, 5)
    _pour(perch, 0.84, 1.99, 0.54)
    _aqueduct(frame, Vector3(0.38, 0.06, -1.19), Vector3(2.51, 1.0, -1.00))
    _aqueduct(frame, Vector3(-1.68, 0.08, 0.0), Vector3(-2.74, -0.88, 0.75))


func _aqueduct(frame: Transform3D, start: Vector3, end: Vector3) -> void:
    var direction := end - start
    var bridge := frame * Transform3D(Basis.looking_at(direction, Vector3.UP), start.lerp(end, 0.5))
    _blocks.append(bridge.scaled_local(Vector3(0.149, 0.069, direction.length())))
    for side in [-1.0, 1.0]:
        var rail := bridge.translated_local(Vector3(side * 0.073, 0.10, 0))
        _metal.append(rail.scaled_local(Vector3(0.016, 0.016, direction.length())))
        for j in 13:
            var strut := rail.translated_local(Vector3(0, -0.043, (j / 12.0 - 0.5) * direction.length()))
            _metal.append(strut.scaled_local(Vector3(0.015, 0.094, 0.015)))


func _basin(frame: Transform3D, size: float, seed_index: int) -> void:
    _water.append(frame.scaled_local(Vector3(size * 0.82, 0.065, size * 0.82)))
    # Basalt ledges, broken flutes beneath the ledge and a weathered turf crown.
    var last := PackedVector3Array()
    var steps := 88
    for band in 6:
        var ring := PackedVector3Array()
        for i in steps:
            var a := TAU * i / steps
            var ridge := 0.51 * sin(7.0 * a + seed_index) + 0.32 * cos(13.0 * a - seed_index)
            ridge += 0.26 * sin(26.0 * a + band * 0.29) + 0.12 * cos(37.0 * a)
            var s := float([0.79, 1.02, 1.0, 0.81, 0.47, 0.0][band])
            var h := float([0.01, -0.025, -0.15, -0.33, -0.54, -0.78][band])
            var noise := ridge * 0.23 if band > 0 and band < 5 else 0.0
            var point := Vector3(sin(a) * s, h + noise * 0.58, cos(a) * s)
            ring.append(frame * (point * size * (1.0 + noise)))
        if band:
            for i in steps:
                var j := (i + 1) % steps
                var color := Color(0.115, 0.18, 0.17) if band == 1 else Color(0.12, 0.097, 0.079)
                color *= 0.9 + 0.27 * cos(i * 1.75 + seed_index) - 0.105 * band
                color.a = 1.0
                _garden.set_color(color)
                _triangle(last[i], last[j], ring[i])
                if band != 5:
                    _triangle(ring[i], last[j], ring[j])
        last = ring
    for i in 44:
        var a := TAU * i / 44
        var edge := frame.rotated_local(Vector3.UP, a).translated_local(Vector3(0, 0.021, 0.82 * size))
        _blocks.append(edge.scaled_local(Vector3(size * 0.12, 0.083, size * 0.10)))


func _triangle(a: Vector3, b: Vector3, c: Vector3) -> void:
    _garden.set_normal((c - a).cross(b - a).normalized())
    _garden.add_vertex(a)
    _garden.add_vertex(c)
    _garden.add_vertex(b)


func _gallery(frame: Transform3D, radius: float, count: int) -> void:
    var arc := 2.90 / count
    var half := radius * sin(arc * 0.5)
    for i in count + 1:
        var a := (i - count * 0.5) * arc
        var foot := frame.rotated_local(Vector3.UP, a).translated_local(Vector3(0, 0, -radius))
        _blocks.append(foot.translated_local(Vector3.UP * half).scaled_local(Vector3(0.095, half * 2.1, 0.117)))
        for y in [0.11, 1.92]:
            _metal.append(foot.translated_local(Vector3.UP * y * half).scaled_local(Vector3(0.141, 0.06, 0.162)))
        if i == count:
            break
        var mid := frame.rotated_local(Vector3.UP, a + arc * 0.5)
        var centre := mid.translated_local(Vector3(0, 2.0 * half, -radius * cos(arc * 0.5)))
        for j in 10:
            var angle := (j - 4.5) * PI / 10
            var voussoir := centre.rotated_local(Vector3.BACK, angle).translated_local(Vector3.UP * half)
            _blocks.append(voussoir.scaled_local(Vector3(half * 0.36, 0.11, 0.138)))
        _metal.append(centre.translated_local(Vector3.UP * (half + 0.09)).scaled_local(Vector3(2.06 * half, 0.053, 0.16)))


func _instrument(frame: Transform3D) -> void:
    _armillary.name = "Orrery"
    _armillary.transform = frame
    add_child(_armillary)
    var material := StandardMaterial3D.new()
    material.albedo_color = BRONZE
    material.metallic = 0.72
    material.roughness = 0.24
    material.emission_enabled = true
    material.emission = BRONZE
    material.emission_energy_multiplier = 0.35
    for j in 3:
        var hoop := TorusMesh.new()
        hoop.outer_radius = 0.93 - 0.113 * j
        hoop.inner_radius = hoop.outer_radius - 0.052
        hoop.rings = 80
        hoop.ring_segments = 8
        hoop.material = material
        var circle := MeshInstance3D.new()
        circle.mesh = hoop
        circle.rotation = Vector3(0.46 + 0.48 * j, 0.42 * j, 0.56 - 0.68 * j)
        _armillary.add_child(circle)
    var core := SphereMesh.new()
    core.radius = 0.152
    core.height = 0.304
    var pearl := StandardMaterial3D.new()
    pearl.emission_enabled = true
    pearl.emission = Color(1.0, 0.67, 0.27)
    pearl.emission_energy_multiplier = 3.2
    core.material = pearl
    var pin := MeshInstance3D.new()
    pin.mesh = core
    _armillary.add_child(pin)


func _pour(frame: Transform3D, radius: float, drop: float, width: float) -> void:
    for i in 12:
        for k in [0, 1, 2, 2, 1, 3]:
            var u := float(k % 2)
            var t := (i + (1 if k > 1 else 0)) / 12.0
            var v := 0.03 * t + 0.97 * t * t
            var pos := Vector3((u - 0.5) * width * (1.0 + v * 0.78), 0.072 - v * drop, 0.75 * radius + 0.84 * t * radius)
            _falls.set_uv(Vector2(u, v))
            _falls.set_normal(frame.basis.z)
            _falls.add_vertex(frame * pos)


func _process(delta: float) -> void:
    _armillary.rotate_object_local(Vector3.UP, delta * 0.31)
