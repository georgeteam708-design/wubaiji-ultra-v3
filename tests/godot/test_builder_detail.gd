extends SceneTree
## Requires the generated equipment catalogue in game/content.

const Models := preload("res://sandbox/models.gd")
var failures := 0
var checks := 0


func _check(condition: bool, message: String) -> void:
    checks += 1
    if not condition:
        failures += 1
        push_error(message)


func _verify(key: String, preview: Node3D, placed: Node3D, reference: Node3D) -> void:
    if not preview or not placed or not reference:
        _check(false, "Missing generated equipment " + key)
        return
    var original := Models._single_mesh(reference)
    var reduced := Models._single_mesh(preview)
    if not original or not reduced:
        _check(false, "Expected a rigid mesh for " + key)
        return
    var paired := key in ["jet_oase", "jet_dual_rig"]
    _check(placed.has_meta(&"detail_pair") == paired, key + " detail selection")
    _check((original.mesh != reduced.mesh) == paired, key + " preview")
    if not placed.has_meta(&"detail_pair"):
        return
    var pair: Array = placed.get_meta(&"detail_pair")
    var high: MeshInstance3D = pair[0]
    var low: MeshInstance3D = pair[1]
    _check(high.mesh == original.mesh and low.mesh == reduced.mesh, key + " mesh reuse")
    _check(high.custom_aabb == low.custom_aabb, key + " aligned centres")
    _check(high.visibility_range_end == low.visibility_range_begin, key + " ranges")
    _check(high.visibility_range_end_margin == low.visibility_range_begin_margin, key + " margins")
    var initial := high.visibility_range_end
    Models.update_detail(placed, 2.0)
    _check(initial > 0 and high.visibility_range_end == initial * 2, key + " scale")
    _check(high.visibility_range_end == low.visibility_range_begin, key + " scaled ranges")
    _check(not reduced.visibility_range_begin and not original.visibility_range_end, key + " template")


func _initialize() -> void:
    var models := Models.new()
    models.setup(ProjectSettings.globalize_path("res://content"))
    var boxes := {}
    for key in ["jet_oase", "jet_dual_rig", "jet_vario_rig", "projector"]:
        var preview := models.ghost(key, boxes)
        var placed := models.placed(key, boxes, 1.0)
        var reference := models.measured(key, {})
        _verify(key, preview, placed, reference)
        _check(models._reduced.has(key), key + " result cached")
        for node in [preview, placed, reference]:
            if node:
                node.free()
    models.clear()
    _check(models._reduced.is_empty(), "clear cache")
    print("builder_detail checks=", checks, " failures=", failures)
    quit(1 if failures else 0)
