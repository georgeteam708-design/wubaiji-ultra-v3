extends RefCounted
## The grove and caldera anchors are in the same metres as tools/generate_worlds.py.
## INSTANCE_CUSTOM stores phase, size, turbulence seed and vertical travel.
const Batch := preload("res://biomes/batch.gd")
const LEAF := preload("res://biomes/leaf.gdshader")
const SPARK := preload("res://biomes/spark.gdshader")
const CANOPY := [
    Vector3(-62, 27, -63), Vector3(47, 20, -79),
    Vector3(-51, 16, -66), Vector3(63, 29, -61),
]
const VENTS := [
    Vector3(30.7, 18.0, -119), Vector3(29, 18, -110),
    Vector3(30.7, 18.0, -119), Vector3(28, 11, -103),
    Vector3(40, 2, -88), Vector3(33, 9, -97),
]


static func build(parent: Node3D, key: String, high: bool) -> void:
    match key:
        "forest":
            _scatter(parent, "Autumn", _blade(), 54 if high else 28)
            if high:
                _scatter(parent, "Fireflies", _light(false), 36)
        "ember":
            _scatter(parent, "Cinders", _light(true), 96 if high else 38)


static func _scatter(parent: Node3D, label: String, mesh: Mesh, count: int) -> void:
    var rng := RandomNumberGenerator.new()
    rng.seed = label.hash()
    var batch := Batch.allocate(mesh, count)
    var bounds := AABB()
    for i in count:
        var origin: Vector3
        var travel: float
        if label == "Cinders":
            origin = VENTS[i % VENTS.size()]
            var crater := origin.z < -114.0
            origin.x += rng.randf_range(-1, 1) * (4.5 if crater else 0.65)
            origin.z += rng.randf_range(-2, 2) if crater else rng.randf_range(0, 1)
            travel = rng.randf_range(10, 24) if crater else rng.randf_range(2.5, 9.5)
        else:
            origin = CANOPY[i % CANOPY.size()]
            origin.x += rng.randf_range(-8, 8)
            origin.z += rng.randf_range(-2, 11)
            if label == "Fireflies":
                # Lift alternate groups clear of the fountains and glasshouse.
                if i % 4 < 2:
                    origin.x *= 0.86
                    origin.y = rng.randf_range(11.5, 18.0)
                else:
                    origin.y = rng.randf_range(2.0, 8.0)
            else:
                origin.y += rng.randf_range(-5, 4)
            travel = -origin.y + 0.75
        batch.set_instance_transform(i, Transform3D(Basis.IDENTITY, origin))
        batch.set_instance_custom_data(i, Color(rng.randf(), rng.randf(), rng.randf(), travel))
        if i == 0:
            bounds = AABB(origin, Vector3.ZERO)
        bounds = bounds.expand(origin).expand(origin + Vector3.UP * travel)
    # Include the strongest crosswind, not only the static emission points.
    batch.custom_aabb = bounds.grow(12.0)
    Batch.attach(parent, label, batch)


static func _light(cinder: bool) -> QuadMesh:
    var material := ShaderMaterial.new()
    material.shader = SPARK
    material.set_shader_parameter("cinder", cinder)
    var mesh := QuadMesh.new()
    mesh.size = Vector2.ONE
    mesh.material = material
    return mesh


static func _blade() -> ArrayMesh:
    # Curled edges, raised midrib, a narrow stem. Both faces catch the sun.
    var arrays := []
    arrays.resize(Mesh.ARRAY_MAX)
    arrays[Mesh.ARRAY_VERTEX] = PackedVector3Array([
        Vector3(0, -0.36, 0), Vector3(-0.21, -0.17, 0.02), Vector3(0.19, -0.17, 0),
        Vector3(0, -0.17, 0.09), Vector3(-0.18, 0.12, -0.04), Vector3(0.16, 0.12, -0.02),
        Vector3(0, 0.12, 0.05), Vector3(0.04, 0.49, -0.08),
        Vector3(-0.06, -0.52, -0.02), Vector3(0.025, -0.34, 0),
    ])
    arrays[Mesh.ARRAY_INDEX] = PackedInt32Array([
        0, 1, 3, 0, 3, 2, 1, 4, 3, 3, 4, 6, 3, 6, 5, 3, 5, 2, 4, 7, 6, 6, 7, 5, 8, 0, 9,
    ])
    var mesh := ArrayMesh.new()
    mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
    var material := ShaderMaterial.new()
    material.shader = LEAF
    mesh.surface_set_material(0, material)
    return mesh
