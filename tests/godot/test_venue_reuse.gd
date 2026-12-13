extends SceneTree
## Exercise packaged scenery without reading or modifying a user's project.
const Assets := preload("res://assets.gd")
const Living := preload("res://living_world.gd")
var _failures := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(condition: bool, label: String) -> void:
    if not condition:
        _failures += 1
        push_error(label)


func _geometry(venue: Node3D) -> Array:
    var parts := []
    for node: MeshInstance3D in venue.find_children("*", "MeshInstance3D", true, false):
        var materials := []
        for i in node.mesh.get_surface_count():
            materials.append([node.get_active_material(i), node.get_surface_override_material(i)])
        parts.append([venue.get_path_to(node), node.transform, node.mesh, materials])
    return parts


func _venue(name_: String, assets: Assets, stage: Node3D) -> Node3D:
    var model := assets.load_glb(name_, false)
    if not model:
        _check(false, "cannot open " + name_)
        assets.clear()
        stage.free()
        quit(1)
        return null
    stage.add_child(model)
    return model


func _run() -> void:
    var folder := ProjectSettings.globalize_path("res://content")
    var a := folder.path_join("worlds/aurora.glb")
    var b := folder.path_join("worlds/forest.glb")
    var c := folder.path_join("worlds/ember.glb")
    for path: String in [a, b, c]:
        if not FileAccess.file_exists(path):
            push_error("Venue integration test needs generated game/content/worlds/" + path.get_file())
            quit(1)
            return
    var stage := Node3D.new()
    root.add_child(stage)
    var assets := Assets.new()
    assets.populate(stage, {"models": []}, folder)
    var first := _venue(a, assets, stage)
    if not first: return
    var shapes := _geometry(first)
    _check(not shapes.is_empty(), "empty model")
    var pose := first.transform
    first.scale *= 2.0
    first.add_child(Node3D.new())
    Living.animate(first, "aurora")
    var second := _venue(b, assets, stage)
    if not second: return
    Living.animate(second, "forest")
    var back := _venue(a, assets, stage)
    if not back: return
    _check(first != back and back.transform == pose, "local transforms leaked")
    _check(first.get_child_count() == back.get_child_count() + 1, "extra children leaked")
    _check(_geometry(back) == shapes, "mesh reuse, paths, transforms and original surfaces")
    first.free()
    second.free()
    back.free()
    var third := _venue(c, assets, stage)
    if not third: return
    _check(assets._worlds.keys() == [a, c], "least recently used venue evicted")
    var fresh := _geometry(third)
    third.free()
    set_meta("stage_transfer", [])
    assets.clear()
    remove_meta("stage_transfer")
    var next := Assets.new()
    next.populate(stage, {"models": []}, folder)
    _check(not has_meta(Assets.WORLD_HANDOFF), "handoff not consumed")
    _check(next._worlds.keys() == [c], "only last venue transferred")
    var restored := _venue(c, next, stage)
    if not restored: return
    _check(_geometry(restored) == fresh, "project reload")
    restored.free()
    scene_changed.emit()
    next.clear()
    _check(next._worlds.is_empty() and not has_meta(Assets.WORLD_HANDOFF), "normal exit")
    next.populate(stage, {"models": []}, folder)
    var interrupted := _venue(b, next, stage)
    if not interrupted: return
    interrupted.free()
    set_meta("stage_transfer", [])
    next.clear()
    remove_meta("stage_transfer")
    scene_changed.emit()
    _check(not has_meta(Assets.WORLD_HANDOFF), "invalid incoming project")
    stage.free()
    print("VENUE_REUSE meshes=", shapes.size(), " failures=", _failures)
    quit(0 if not _failures else 1)
