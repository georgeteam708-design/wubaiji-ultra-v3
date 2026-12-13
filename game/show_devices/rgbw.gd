extends RefCounted
## One shared catalogue mesh and one single-surface distant shell. The renderer
## culls cells per viewport, including mirrors. Nothing here ticks at playback.

const Assets := preload("res://assets.gd")
const LENS := preload("res://show_devices/rgbw.gdshader")
const SWITCH_M := 28.0
const CELL_M := 22.0
const LENS_Y := 0.115


static func _coating(colors: ImageTexture, water_y: float, proxy: bool) -> ShaderMaterial:
    var surface := ShaderMaterial.new()
    surface.shader = LENS
    surface.set_shader_parameter("colors", colors)
    surface.set_shader_parameter("water_y", water_y)
    surface.set_shader_parameter("proxy", proxy)
    return surface


static func install(parent: Node3D, body: Mesh, rows: Array, colors: ImageTexture, water_y: float) -> bool:
    var lens := -1
    for i in body.get_surface_count():
        var finish := body.surface_get_material(i)
        if finish and finish.resource_name.begins_with("Reflective lens preview"):
            lens = i
            break
    if lens < 0 or not colors:
        return false
    body.surface_set_material(lens, _coating(colors, water_y, false))
    var shell := CylinderMesh.new()
    shell.radial_segments = 12
    shell.rings = 0
    shell.top_radius = 0.09
    shell.bottom_radius = 0.09
    shell.height = 0.12
    shell.material = _coating(colors, water_y, true)
    var positions := AABB(Assets.vec(rows[0].position), Vector3.ZERO)
    for row: Dictionary in rows:
        positions = positions.expand(Assets.vec(row.position))
    # Bound even a sparse site to at most eight cells per horizontal axis.
    var step := maxf(CELL_M, maxf(positions.size.x, positions.size.z) / 8.0)
    var groups := {}
    for row: Dictionary in rows:
        var delta := (Assets.vec(row.position) - positions.position) / step
        var cell := Vector2i(mini(7, floori(delta.x)), mini(7, floori(delta.z)))
        if not groups.has(cell):
            groups[cell] = []
        groups[cell].append(row)
    for group: Array in groups.values():
        _cell(parent, body, shell, group)
    return true


static func _batch(mesh: Mesh, count: int) -> MultiMesh:
    var batch := MultiMesh.new()
    batch.transform_format = MultiMesh.TRANSFORM_3D
    batch.use_custom_data = true
    batch.mesh = mesh
    batch.instance_count = count
    return batch


static func _cell(parent: Node3D, body: Mesh, shell: Mesh, rows: Array) -> void:
    var batch := _batch(body, rows.size())
    var far_batch := _batch(shell, rows.size())
    var bounds := AABB()
    var local := body.get_aabb()
    for i in rows.size():
        var row: Dictionary = rows[i]
        var rotation := Basis.from_euler(Assets.vec(row.get("rotation_deg", [0,0,0])) * (PI / 180.0))
        var scale_m := float(row.get("model_scale", 1.0))
        var basis := rotation.scaled(Vector3.ONE * scale_m)
        var origin := Assets.vec(row.get("anchor_position", row.position))
        if row.has("model_position"):
            origin = Assets.vec(row.model_position)
        elif row.has("anchor_position"):
            origin = Assets.vec(row.position) - basis.y * LENS_Y
        var transform := Transform3D(basis, origin)
        var extent := transform * local
        bounds = extent if i == 0 else bounds.merge(extent)
        var payload := Color(float(row.lamp_index), 0, 0, 0)
        batch.set_instance_transform(i, transform)
        batch.set_instance_custom_data(i, payload)
        far_batch.set_instance_transform(i, transform)
        far_batch.set_instance_custom_data(i, payload)
    batch.custom_aabb = bounds
    # Identical bounds are important. The renderer measures range from their
    # centre, so independently centred batches could both disappear on a cut.
    far_batch.custom_aabb = bounds
    _attach(parent, batch, false)
    _attach(parent, far_batch, true)


static func _attach(parent: Node3D, batch: MultiMesh, distant: bool) -> void:
    var node := MultiMeshInstance3D.new()
    node.name = "RGBWFar" if distant else "RGBWNear"
    node.multimesh = batch
    node.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    if distant:
        node.visibility_range_begin = SWITCH_M
    else:
        node.visibility_range_end = SWITCH_M
    parent.add_child(node, true)
