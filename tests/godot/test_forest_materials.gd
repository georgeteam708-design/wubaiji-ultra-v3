extends SceneTree
## Verify compatibility with the old Grove export and all non-forest venues.
const Living := preload("res://living_world.gd")
var failures := 0


func check(ok: bool, label: String) -> void:
    if not ok:
        failures += 1
        push_error(label)


func part(model: Node3D, source: StandardMaterial3D) -> MeshInstance3D:
    var node := MeshInstance3D.new()
    var mesh := BoxMesh.new()
    mesh.material = source
    node.mesh = mesh
    model.add_child(node)
    return node


func source(label: String) -> StandardMaterial3D:
    var mat := StandardMaterial3D.new()
    mat.resource_name = label
    mat.roughness = 0.26
    mat.metallic = 0.34
    return mat


func _initialize() -> void:
    var model := Node3D.new()
    var water := source("Tufa cascade")
    var falls := part(model, water)
    var spring := part(model, water)
    var old := part(model, source("Tufa spray"))
    var mineral := source("Mineral")
    var ordinary := part(model, mineral)
    var rock := part(model, mineral)
    rock.name = "Grove cascade beds"
    var mask := source("Palm House glass")
    mask.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA_SCISSOR
    var leaf := part(model, mask)
    var panes: Array[MeshInstance3D] = []
    for label: String in ["Palm House glass", "Palm House bronze", "Palm House stone"]:
        panes.append(part(model, source(label)))
    var other := model.duplicate() as Node3D
    Living.animate(model, "forest")
    var first := falls.get_active_material(0) as ShaderMaterial
    check(first and first.shader == Living.CASCADE, "Dedicated waterfall shader")
    check(first == spring.get_active_material(0), "Reuse a single flow material")
    check(old.get_active_material(0).shader == Living.MOVING, "Legacy water still moves")
    check(ordinary.get_active_material(0).shader == Living.SOLID, "Ordinary mineral is unchanged")
    check(rock.get_active_material(0).shader == Living.CASCADE_BED, "Wet rock is confined to the beds")
    check(leaf.get_active_material(0) == mask, "Cutouts preserve their original material")
    for i in panes.size():
        var mat := panes[i].get_active_material(0) as ShaderMaterial
        check(mat and mat.shader == Living.PALM_HOUSE, "Palm House shader")
        check(mat.get_shader_parameter("finish") == i, "Pane, metal and plinth are distinct")
        check(is_equal_approx(mat.get_shader_parameter("metal"), 0.34), "Metallic factor")
        check(is_equal_approx(mat.get_shader_parameter("rough"), 0.26), "Roughness factor")
    Living.animate(model, "forest")
    check(first == falls.get_active_material(0), "Repeat binding preserves the override")
    check(other.get_child(0).get_active_material(0) == water, "Shared resource remains intact")
    Living.animate(other, "tide")
    for node: MeshInstance3D in other.get_children():
        var override := node.get_surface_override_material(0) as ShaderMaterial
        if override:
            var dedicated := [Living.CASCADE, Living.PALM_HOUSE, Living.CASCADE_BED]
            check(override.shader not in dedicated, "Forest-only materials")
    # Keep sibling overrides alive while the shared mesh pair is released.
    var keep: Array[Material] = []
    for venue: Node3D in [model, other]:
        for part_node: MeshInstance3D in venue.get_children():
            keep.append(part_node.get_active_material(0))
        venue.free()
    keep.clear()
    print("FOREST_MATERIAL_FAILURES ", failures)
    quit(1 if failures else 0)
