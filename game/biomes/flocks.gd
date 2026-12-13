extends RefCounted
## Local-space flight paths stay in front of the arch and below the hanging islands.
const Batch := preload("res://biomes/batch.gd")
## Per bird: angle at start, orbit radius, wing half-span, and wingbeat phase.
const FORMATION := [
    Color(0.15, 13.5, 1.16, 0.6), Color(-0.21, 15.6, 1.02, 3.1),
    Color(-0.45, 11.8, 1.09, 5.5), Color(-0.72, 16.7, 0.94, 1.9),
    Color(2.75, 14.7, 1.08, 4.4), Color(2.44, 12.1, 1.03, 2.2),
]
const FLIGHT := preload("res://biomes/gulls.gdshader")

static func build(parent: Node3D, key: String, high: bool) -> void:
    var alpine := key == "cloud"
    var mat := ShaderMaterial.new()
    mat.shader = FLIGHT
    mat.set_shader_parameter("alpine", alpine)
    var flock := Batch.allocate(_bird(alpine), FORMATION.size() if high else 3)
    for i in flock.instance_count:
        var far_group := i >= 4
        var anchor := Vector3(-24, 24, -47) if alpine else Vector3(-36.75, 15.8, -43)
        if far_group:
            anchor = Vector3(8, 19, -63) if alpine else Vector3(18, 25, -57)
        anchor.y += sin(float(i) * 2.13) * 1.7
        flock.set_instance_transform(i, Transform3D(Basis.IDENTITY, anchor))
        flock.set_instance_custom_data(i, FORMATION[i])
    flock.custom_aabb = AABB(Vector3(-62, 8, -80), Vector3(102, 25, 54))
    Batch.attach(parent, "Forktails" if alpine else "Gulls", flock, mat)
    if alpine and high:
        _drifts(parent)


static func _bird(alpine: bool) -> ArrayMesh:
    var bird := SurfaceTool.new()
    bird.begin(Mesh.PRIMITIVE_TRIANGLES)
    var ink := Color(0.034, 0.041, 0.062)
    var ivory := Color(0.92, 0.83, 0.68)
    var mantle := Color(0.07, 0.093, 0.16) if alpine else Color(0.36, 0.40, 0.45)
    # Ring sections along the spine, listed as depth, height and width.
    var body := [
        Vector3(-0.43, 0.045, 0.002), Vector3(-0.31, 0.06, 0.046),
        Vector3(-0.235, 0.056, 0.075), Vector3(-0.08, 0, 0.113),
        Vector3(0.10, -0.009, 0.096), Vector3(0.31, 0.014, 0.027),
    ]
    bird.set_uv(Vector2.ZERO)
    for i in body.size() - 1:
        for j in 8:
            var tint := ivory if j >= 4 else mantle
            if i == 0:
                tint = ink if alpine else Color(0.91, 0.41, 0.07)
            bird.set_color(tint)
            var a := _ring(body[i], j)
            var b := _ring(body[i], j + 1)
            var c := _ring(body[i + 1], j)
            var d := _ring(body[i + 1], j + 1)
            for point: Vector3 in [a, c, b, b, c, d]:
                bird.add_vertex(point)
    for side: float in [-1.0, 1.0]:
        bird.set_uv(Vector2.ZERO)
        bird.set_color(ink if alpine else ivory)
        bird.add_vertex(Vector3(0, 0.01, 0.20))
        bird.add_vertex(Vector3(side * 0.19, 0.029, 0.68 if alpine else 0.46))
        bird.add_vertex(Vector3(0, 0.031, 0.375 if alpine else 0.49))
        bird.set_uv(Vector2.RIGHT)
        # Wing strips from shoulder through carpal joint to swept primaries.
        var sections := [
            Vector3(0.0, -0.137, 0.16), Vector3(0.24, -0.154, 0.17),
            Vector3(0.46, -0.219, 0.092), Vector3(0.68, -0.14, 0.081),
            Vector3(0.86, -0.012, 0.145), Vector3(1.0, 0.137, 0.149),
        ]
        for i in sections.size() - 1:
            var a: Vector3 = sections[i]
            var b: Vector3 = sections[i + 1]
            bird.set_color(mantle if i < 3 else ink)
            var sweep := 0.21 if alpine else 0.0
            for point: Vector2 in [Vector2(a.x, a.y), Vector2(a.x, a.z), Vector2(b.x, b.y),
                    Vector2(b.x, b.y), Vector2(a.x, a.z), Vector2(b.x, b.z)]:
                bird.add_vertex(Vector3(side * point.x, 0.028 - point.y * 0.13,
                    point.y + sweep * point.x * point.x))
    bird.generate_normals()
    bird.index()
    return bird.commit()


static func _ring(section: Vector3, index: int) -> Vector3:
    var angle := index * TAU / 8.0
    return Vector3(cos(angle) * section.z, section.y + sin(angle) * section.z, section.x)


static func _drifts(parent: Node3D) -> void:
    # All three cloud banks share a small seamless field.
    var noise := FastNoiseLite.new()
    noise.frequency = 0.065
    noise.fractal_octaves = 4
    var texture := NoiseTexture2D.new()
    texture.width = 192
    texture.height = 192
    texture.seamless = true
    texture.noise = noise
    var mat := ShaderMaterial.new()
    mat.shader = preload("res://biomes/vapor.gdshader")
    mat.set_shader_parameter("noise_map", texture)
    # A sunlit shelf below the gardens, valley haze and a high lee-side streamer.
    var layers := [Vector3(-56, 16.4, -95), Vector3(-14, 23.4, -125), Vector3(43, 32, -149)]
    var spans := [Vector3(64, 11, 1), Vector3(105, 23, 1), Vector3(74, 9, 1)]
    var slopes := [0.075, -0.11, 0.16]
    var tints := [Color(1.0, 0.96, 0.88, 0.45), Color(0.8, 0.87, 1.0, 0.33),
        Color(0.97, 0.99, 1.0, 0.37)]
    var clouds := Batch.allocate(QuadMesh.new(), layers.size())
    for i in layers.size():
        var shape := Basis(Vector3.BACK, slopes[i]) * Basis.from_scale(spans[i])
        clouds.set_instance_transform(i, Transform3D(shape, layers[i]))
        clouds.set_instance_custom_data(i, tints[i])
    clouds.custom_aabb = AABB(Vector3(-100, 0, -151), Vector3(195, 48, 58))
    Batch.attach(parent, "RidgeMist", clouds, mat)
