extends SceneTree
## Exercise culling with a mix of dry, unclassified and active outlets.
const Basin := preload("res://water/basin.gd")
const Bindings := preload("res://rig/waterline.gd")
var _failures := 0


func _check(value: bool, message: String) -> void:
    if not value:
        _failures += 1
        push_error(message)


func _initialize() -> void:
    _run.call_deferred()


func _run() -> void:
    var pool := Basin.new()
    var camera := Camera3D.new()
    root.add_child(camera)
    camera.position = Vector3(0, 2, 4)
    root.add_child(pool)
    var fixtures := [
        {"position": [0, 5, 1], "role": "curtain", "active": false},
        {"position": [1, 0, 0], "role": "jet", "active": false, "direction_index": 0},
        {"position": [2, 0, 0], "role": "jet", "active": true, "direction_index": 1},
        {"position": [3, 0, 0], "role": "fan"},
    ]
    pool.setup("tide", fixtures, 0.0, true)
    var jets: MultiMesh = pool.get_node("TurbulentJets").multimesh
    _check(jets.instance_count == 2, "dry outlets consume no spray instances")
    _check(not pool.has_node("FallingCurtains"), "dry curtain expands no mesh")
    var fine: MultiMeshInstance3D = pool.get_node("FineSpray")
    _check(fine.layers == Basin.SURFACE_LAYER, "mirror excludes unresolved secondary spray")
    _check(fine.multimesh.instance_count == 2, "secondary spray shares live slot count")
    var full := Basin.MESHES.make(true, 2, false)
    var a := (jets.mesh as ArrayMesh).surface_get_array_len(0)
    var b := (fine.multimesh.mesh as ArrayMesh).surface_get_array_len(0)
    _check(a+b == full.surface_get_array_len(0), "eye retains all samples exactly once")
    _check(a < b, "the reflected mesh has a smaller budget")
    _check(pool._emission.get_width() == 4, "all original lamp channels retained")
    _check(pool._moving == PackedInt32Array([4, 8]), "dry motor indices retained")
    var detail: Basin.Detail = pool.get_node("NearSpray")
    var local: Array = detail._cells[Vector3i.ZERO]
    _check(local[0][1].r == 2.0, "first flowing slot retains channel")
    _check(local[1][1].r == 3.0, "legacy record defaults to active")
    if RenderingServer.get_rendering_device():
        _check(jets.get_instance_custom_data(0).r == 2.0, "GPU slot matches detail batch")
        _check(jets.get_instance_custom_data(1).r == 3.0, "GPU preserves second slot")
    detail._process(0.2)
    _check(detail.multimesh.visible_instance_count == 2, "near detail follows visible entries")
    camera.position = Vector3(0, 5, 100)
    detail._process(0.2)
    _check(detail.multimesh.visible_instance_count == 0, "distant camera releases spray")
    pool.setup("tide", fixtures, 0.0, false)
    _check(not pool.has_node("NearSpray") and not pool.has_node("FineSpray"), "low quality allocates no second batch")
    var row := {"family":"two_axis_jet", "position":[1, 2, 3], "direction_index":0}
    var models := {
        "jet_oase": {"equipment_id":"jet_oase", "floor":0,"anchor":[0,0,0], "lamps":[]},
        "legacy": {"equipment_id":"jet_dual_rig", "floor":0, "anchor":[0,0,0], "lamps":[]},
    }
    var families := {"two_axis_jet":"legacy"}
    var auto := Bindings._bind(row, models, families, true)
    _check(auto.equipment_id == "jet_oase", "unassigned 2D uses OASE")
    row.device_library_id = "legacy"
    var explicit := Bindings._bind(row, models, families, true)
    _check(explicit.equipment_id == "jet_dual_rig", "explicit model has priority")
    _check(not row.has("equipment_id"), "authored fixture remains untouched")
    camera.free()
    pool.free()
    await process_frame
    print("SPRAY_BATCH failures=", _failures)
    quit(0 if _failures == 0 else 1)
