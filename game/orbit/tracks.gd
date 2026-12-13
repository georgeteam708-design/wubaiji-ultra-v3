extends MeshInstance3D
## Inclined rings in metre space. Only the three parent transforms change;
## depth tests, parallax and the relative angular velocities follow naturally.
const DUST := preload("res://orbit/tracks.gdshader")
const STONE := preload("res://orbit/tracks_stone.gdshader")
const ROUTE := preload("res://orbit/path.gd")
const DIVISIONS := 320
const SUN := Vector3(-0.84, 0.39, 0.34)
const INNER_RADIUS := 6.85
const OUTER_RADIUS := 9.55
# Radius, radial dispersion, vertical dispersion and solid particle count.
const BELTS := [
    Vector4(9.46, 0.28, 0.043, 510),
    Vector4(10.60, 0.39, 0.078, 742),
    Vector4(12.16, 0.68, 0.165, 272),
]

var _belts: Array[MultiMeshInstance3D] = []
var _rates := PackedFloat32Array()


func _ready() -> void:
    name = "OrbitalRings"
    position = ROUTE.center(0.0)
    basis = Basis(Vector3.BACK, 0.206) * Basis(Vector3.RIGHT, 0.307)
    cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    gi_mode = GeometryInstance3D.GI_MODE_DISABLED
    _dust_lanes()
    var rng := RandomNumberGenerator.new()
    rng.seed = 289041
    var fragment := SphereMesh.new()
    fragment.radius = 1.0
    fragment.height = 2.0
    fragment.radial_segments = 6
    fragment.rings = 2
    fragment.material = _finish(STONE)
    for band in BELTS:
        _spawn_belt(fragment, band, rng)


func _finish(shader: Shader) -> ShaderMaterial:
    var finish := ShaderMaterial.new()
    finish.shader = shader
    finish.set_shader_parameter("center", position)
    finish.set_shader_parameter("sun_dir", SUN.normalized())
    return finish


func _radius(lane: float) -> float:
    return remap(lane, 8.35, 13.30, INNER_RADIUS, OUTER_RADIUS)


func _dust_lanes() -> void:
    var path := SurfaceTool.new()
    path.begin(Mesh.PRIMITIVE_TRIANGLES)
    for i in DIVISIONS + 1:
        var angle := TAU * float(i) / DIVISIONS
        var outward := Vector3(cos(angle), 0.0, sin(angle))
        for radius in [8.35, 13.30]:
            path.set_uv(Vector2(radius, angle))
            path.set_normal(Vector3.UP)
            path.add_vertex(outward * _radius(radius))
        if i > 0:
            for corner in [0, 1, 2, 2, 1, 3]:
                path.add_index(2 * (i - 1) + corner)
    _ephemeris(path, 2 * (DIVISIONS + 1))
    var dust := _finish(DUST)
    dust.render_priority = 2
    path.set_material(dust)
    mesh = path.commit()


func _ephemeris(path: SurfaceTool, start: int) -> void:
    # A narrow tube around the same centreline as the travelling planets.
    const SIDES := 8
    var local := transform.affine_inverse()
    for i in DIVISIONS + 1:
        var angle := TAU * float(i) / DIVISIONS
        var point := ROUTE.center(angle)
        var tangent := (ROUTE.center(angle + 0.001) - ROUTE.center(angle - 0.001)).normalized()
        var right := tangent.cross(Vector3.UP).normalized()
        var up := right.cross(tangent)
        var thickness := 0.020 + 0.00051 * absf(point.z)
        for j in SIDES:
            var a := TAU * float(j) / SIDES
            var direction := right * cos(a) + up * sin(a)
            path.set_normal(local.basis * direction)
            path.set_uv(Vector2(-2.0, angle))
            path.add_vertex(local * (point + direction * thickness))
            if i > 0:
                var base := start + (i - 1) * SIDES
                var k := (j + 1) % SIDES
                for corner in [j, k, j + SIDES, k, k + SIDES, j + SIDES]:
                    path.add_index(base + corner)


func _spawn_belt(fragment: Mesh, band: Vector4, rng: RandomNumberGenerator) -> void:
    var batch := MultiMesh.new()
    batch.transform_format = MultiMesh.TRANSFORM_3D
    batch.use_custom_data = true
    batch.mesh = fragment
    batch.instance_count = int(band.w)
    for i in batch.instance_count:
        var a := rng.randf() * TAU
        var radius := minf(_radius(band.x + rng.randfn() * band.y), OUTER_RADIUS - 0.13)
        var point := Vector3(cos(a) * radius, rng.randfn() * band.z, sin(a) * radius)
        var size := 0.009 + 0.020 * rng.randf() + 0.046 * pow(rng.randf(), 16.0)
        var axis := Vector3(rng.randf(), rng.randf(), rng.randf()).normalized()
        var axes := Basis(axis, rng.randf() * TAU).scaled(Vector3(1.2, 0.76, 0.93) * size)
        batch.set_instance_transform(i, Transform3D(axes, point))
        batch.set_instance_custom_data(i, Color(rng.randf(), rng.randf(), rng.randf(), rng.randf()))
    var belt := MultiMeshInstance3D.new()
    belt.multimesh = batch
    belt.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    belt.gi_mode = GeometryInstance3D.GI_MODE_DISABLED
    add_child(belt)
    _belts.append(belt)
    _rates.append(0.038 * pow(_radius(10.0) / _radius(band.x), 1.5))


func _process(delta: float) -> void:
    for i in _belts.size():
        _belts[i].rotate_y(delta * _rates[i])
