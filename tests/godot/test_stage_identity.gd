extends SceneTree
## Exercise real storage and workshop state with run-specific user:// files.
const Identity := preload("res://rig/stage_identity.gd")
const Storage := preload("res://sandbox/storage.gd")
const Workshop := preload("res://sandbox/workshop.gd")
const ITEM := {"key":"jet", "x":1.0, "z":2.0, "yaw":0.0, "scale":1.0}
const DRAFT := {"key":"jet", "mode":"path", "points":[[-1.0, 0.0],[3.0, 4.0]], "smooth":true,
    "radius":5.0, "scale":1.0, "count":5, "gap":0.8, "yaw":0.0}

class StageStub:
    extends Node
    var data: Dictionary
    var root := ProjectSettings.globalize_path("res://content")
    var input_path := "user://inbox/temp.json"
    var camera := Camera3D.new()
    var face: Font
    var workshop := Workshop.new()
    var _custom: Node3D
    var hud := {"screen":Control.new()}

    func _ready() -> void:
        add_child(camera)
        add_child(workshop)
        add_child(hud.screen)
        camera.position = Vector3(0, 20, 20)
        camera.look_at(Vector3.ZERO)

    func enter(world: String) -> String:
        var id := Identity.resolve(self, world)
        workshop.setup(camera, 0, root, id, face)
        return id


var _checks := 0
var _failures := 0
var _paths := PackedStringArray()


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(label)


func _keys() -> void:
    var data := {"name":"same/name", "fixtures":[{"id":"one"},{"id":"two"}], "devices":[{"id":"lamp"}]}
    var other := data.duplicate(true)
    other.fixtures[1].id = "three"
    var first := Identity.project(data, "user://inbox/ticket-a.json")
    _check(first != Identity.project(other, "user://inbox/ticket-b.json"), "same name and count, different fixtures")
    other = data.duplicate(true)
    other.devices[0].id = "lamp-b"
    _check(first != Identity.project(other, "user://inbox/ticket-b.json"), "lamp identities")
    data.fixtures.reverse()
    data.revision = "another marker"
    data.samples = "another recording"
    data.fixtures[0].position = [1,2,3]
    _check(first == Identity.project(data, "user://inbox/ticket-c.json"), "transient tickets and timeline edits")
    _check(first == Identity.project(data, "/tmp/wbj-stage-123/stage.json"), "linked preview temp directory")
    _check(Identity.project(data, "/a/stage.json") != Identity.project(data, "/b/stage.json"), "distinct explicit snapshots")
    data.sandbox_id = "saved".sha256_text()
    other = data.duplicate(true)
    other.fixtures.clear()
    other.name = "renamed"
    _check(Identity.project(data, "a") == Identity.project(other, "b"), "saved project survives edits")
    other.sandbox_id = "save-as".sha256_text()
    _check(Identity.project(data, "a") != Identity.project(other, "a"), "save-as with identical objects")
    data.sandbox_id = ""
    _check(first == Identity.project(data, ""), "empty optional ID uses snapshot fallback")
    _check(Identity.project(data, "/old/demo.json", true) == Identity.project(other, "/new/demo.json", true),
        "bundled demo survives relocation")
    var blank := {"name":"untitled", "fixtures":[]}
    _check(Identity.project(blank, "user://inbox/a.json") != Identity.project(blank, "user://inbox/b.json"),
        "unidentified blank previews stay isolated")


func _store(id: String) -> Storage:
    var result := Storage.new()
    result.setup(id)
    _paths.append(result._path)
    return result


func _run() -> void:
    _keys()
    var token := Crypto.new().generate_random_bytes(16).hex_encode()
    var host := StageStub.new()
    host.data = {"name":"sandbox-test/" + token, "sandbox_id":token.sha256_text(), "fixtures":[{"id":token}], "water_y":0.0}
    root.add_child(host)
    var legacy := _store(host.data.name + "/tide/1")
    _check(legacy.save_items([ITEM], DRAFT), "seed legacy")
    var hash_before := FileAccess.get_sha256(legacy._path)
    var id := host.enter("tide")
    var target := _store(id)
    _check(id.rsplit("/", true, 2)[1] == "tide", "workshop can derive biome")
    _check(host.enter("forest") != id, "separate maps")
    _check(host.enter("").rsplit("/", true, 2)[1] == "", "free map")
    host._custom = MeshInstance3D.new()
    host.add_child(host._custom)
    host._custom.set_meta(&"_sandbox_model_key", "airport".sha256_text())
    var airport := Identity.resolve(host, "")
    host._custom.set_meta(&"_sandbox_model_key", "harbour".sha256_text())
    _check(Identity.resolve(host, "") != airport, "two imported sites under one project")
    host._custom.remove_meta(&"_sandbox_model_key")
    var box := BoxMesh.new()
    (host._custom as MeshInstance3D).mesh = box
    var shape_a := Identity.resolve(host, "")
    host._custom.remove_meta(&"_sandbox_model_key")
    box.size = Vector3(3, 5, 2)
    _check(Identity.resolve(host, "") != shape_a, "old imports with only a root mesh")
    _check(host.enter("tide") == id, "return to map")
    await process_frame
    _check(host.workshop.serialize().is_empty() and not FileAccess.file_exists(target._path),
        "no automatic reuse of an ambiguous save")
    var prompt := host.get_node_or_null(Identity.OFFER) as ConfirmationDialog
    _check(prompt != null and not prompt.visible, "no disruption during show")
    host.workshop.set_active(true)
    _check(prompt != null and prompt.visible, "explicit import on entering build")
    if prompt:
        prompt.canceled.emit()
    await process_frame
    _check(not FileAccess.file_exists(target._path) and FileAccess.get_sha256(legacy._path) == hash_before,
        "cancel does not write")
    host.enter("tide")
    await process_frame
    host.workshop.set_active(true)
    prompt = host.get_node_or_null(Identity.OFFER) as ConfirmationDialog
    if prompt:
        prompt.confirmed.emit()
    await process_frame
    _check(target.load_items() == legacy.load_items() and target.draft == legacy.draft and not target.draft.is_empty(),
        "new copy preserves stored layout")
    _check(host.workshop.serialize() == [ITEM] and host.workshop._draft.points.size() == 2, "visible copy and draft")
    _check(FileAccess.get_sha256(legacy._path) == hash_before and not FileAccess.file_exists(legacy._path + ".bak"),
        "old files are read-only")
    host.enter("tide")
    await process_frame
    _check(not host.has_node(Identity.OFFER) and host.workshop.serialize() == [ITEM], "new save takes precedence")
    var cloud := _store(host.data.name + "/cloud/1")
    _check(cloud.save_items([ITEM]), "another legacy save")
    var cloud_id := host.enter("cloud")
    var other := _store(cloud_id)
    await process_frame
    host.workshop.set_active(true)
    prompt = host.get_node_or_null(Identity.OFFER) as ConfirmationDialog
    _check(other.save_items([]), "a second window saved an empty layout")
    if prompt:
        prompt.confirmed.emit()
    await process_frame
    _check(other.load_items().is_empty() and not FileAccess.file_exists(other._path + ".bak"),
        "never rotate a competing save")
    _check(DirAccess.rename_absolute(other._path, other._path + ".bak") == OK, "simulate interrupted write")
    host.enter("cloud")
    await process_frame
    _check(not host.has_node(Identity.OFFER), "existing backup blocks migration")
    var forest := _store(host.data.name + "/forest/1")
    _check(forest.save_items([ITEM]), "prepare backup only")
    _check(DirAccess.rename_absolute(forest._path, forest._path + ".bak") == OK, "keep legacy backup")
    var forest_target := _store(host.enter("forest"))
    await process_frame
    host.workshop.set_active(true)
    prompt = host.get_node_or_null(Identity.OFFER) as ConfirmationDialog
    if prompt:
        prompt.confirmed.emit()
    await process_frame
    _check(forest_target.load_items() == [ITEM] and FileAccess.file_exists(forest._path + ".bak")
        and not FileAccess.file_exists(forest._path), "copy backup without promoting or moving original")
    var ember := _store(host.data.name + "/ember/1")
    _check(ember.save_items([ITEM]), "prepare mutable legacy")
    var destination := _store(host.enter("ember"))
    await process_frame
    host.workshop.set_active(true)
    prompt = host.get_node_or_null(Identity.OFFER) as ConfirmationDialog
    _check(prompt != null and ember.save_items([ITEM], DRAFT), "legacy save changed during confirmation")
    if prompt:
        prompt.confirmed.emit()
    await process_frame
    _check(not FileAccess.file_exists(destination._path), "changed source requires new review")
    host.free()
    for path in _paths:
        for suffix in ["", ".bak", ".tmp"]:
            if FileAccess.file_exists(path + suffix):
                _check(DirAccess.remove_absolute(path + suffix) == OK, "remove temporary fixture")
    print("STAGE_IDENTITY checks=", _checks, " failures=", _failures)
    quit(0 if _failures == 0 else 1)
