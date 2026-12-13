extends SceneTree
## All snapshot writes go to a new process-specific TEMP folder.
const Draft := preload("res://topview/draft.gd")
const Plan := preload("res://topview/plan.gd")
const Probe := preload("res://probe/device_index.gd")
const PROJECT := "../stage/示例工程"

var checks := 0
var failures := 0
var directory := ""
var path := ""


func _initialize() -> void:
    var temp := OS.get_environment("TEMP")
    if not temp.is_absolute_path() or not DirAccess.dir_exists_absolute(temp):
        push_error("TEMP directory required")
        quit(1)
        return
    directory = temp.path_join("topview-%d-%d" % [OS.get_process_id(), Time.get_ticks_usec()])
    if DirAccess.make_dir_absolute(directory) != OK:
        push_error("Failed to create private test directory")
        quit(1)
        return
    _round_trip()
    if not path.is_empty():
        _validation()
        _recovery()
    _large_draft()
    for file in DirAccess.get_files_at(directory):
        check(not file.ends_with(".tmp"), "no temporary file after writes")
        DirAccess.remove_absolute(directory.path_join(file))
    check(DirAccess.remove_absolute(directory) == OK, "release private test directory")
    print("TOPVIEW_DRAFT checks=", checks, " failures=", failures)
    quit(1 if failures else 0)


func check(ok: bool, label: String) -> void:
    checks += 1
    if not ok:
        failures += 1
        push_error(label)


func _plan(height := -2.8125) -> Plan:
    var probe := Probe.new()
    probe.rows.append({"name": "升降灯", "kind": "lift", "origin": Vector3.ZERO,
        "source": {"id": "fx_02", "anchor_position": [-2.25, height, 0.125]}})
    probe.rows.append({"name": "喷口", "kind": "jet", "origin": Vector3(3, 0, 0), "source": {}})
    var plan := Plan.new()
    plan.bind(probe)
    return plan


func _round_trip() -> void:
    var plan := _plan()
    check(not Draft.load_saved(plan, PROJECT, directory).is_empty(), "missing draft returns a message")
    check(not Draft.save(plan, "  ", directory).is_empty(), "missing project key")
    check(DirAccess.get_files_at(directory).is_empty(), "read-only load and invalid key never create a file")
    var signature := plan.signature()
    plan.select_ids(PackedInt32Array([1, 0]))
    plan.move(Vector2(2.25, 0.375))
    plan.save_group("翼组 B")
    plan.apply_positions(PackedVector2Array([Vector2(7.5, 0), Vector2(0, -0.5)]), true)
    plan.select_ids(PackedInt32Array([3, 1, 0]))
    plan.primary = 0
    plan.save_group("翼组 A")
    check(plan.signature() == signature, "local edits preserve the original rig identity")
    check(Draft.save(plan, PROJECT, directory).is_empty(), "save local edits")
    var files := DirAccess.get_files_at(directory)
    check(files.size() == 1 and files[0].ends_with(".json"), "hashed filename stays within TEMP")
    if files.size() != 1:
        return
    path = directory.path_join(files[0])
    var raw := FileAccess.get_file_as_string(path)
    check(not raw.contains(PROJECT), "project key is not persisted")
    check(Draft.save(plan, PROJECT, directory).is_empty() and not FileAccess.file_exists(path + ".bak"),
        "identical save does not displace a backup")
    var other := _plan()
    check(not Draft.load_saved(other, PROJECT + "2", directory).is_empty(), "same layout on different project")
    check(not Draft.load_saved(_plan(10.0), PROJECT, directory).is_empty(), "authored height is part of identity")
    check(Draft.load_saved(other, PROJECT, directory).is_empty(), "load saved edits")
    check(other.points == plan.points and other.export_edits() == plan.export_edits(), "authored + pending points")
    check(other.selected == plan.selected and other.rank.get(0) == 3, "ordered selection and rank")
    check(other.primary == 0, "restore the 3D primary independently from selection order")
    var legacy: Dictionary = JSON.parse_string(raw)
    legacy.erase("primary")
    check(Draft._decode(other, legacy).primary == 3, "older drafts default to the first selected device")
    check(other.groups == plan.groups and other.groups.keys() == plan.groups.keys(), "group contents and order")
    check(other.signature() == signature and other.heights[0] == -2.8125, "load preserves authored anchors")
    check(other.spatial.nearest(Vector2(7.5, 0), 0) == 2, "pending points indexed")
    check(other.history(false) and other.points == other.base and other.groups.is_empty(), "undo entire load")
    check(other.primary == -1 and other.undo_stack.is_empty() and other.history(true)
        and other.points == plan.points and other.primary == 0, "redo entire load with its primary")


func _put(text: String) -> void:
    var file := FileAccess.open(path, FileAccess.WRITE)
    file.store_string(text)
    file.close()


func _validation() -> void:
    var original := FileAccess.get_file_as_string(path)
    var data: Dictionary = JSON.parse_string(original)
    var plan := _plan()
    plan.select_ids(PackedInt32Array([1]))
    plan.move(Vector2(-1, 3))
    var before := plan.points.duplicate()
    for key in ["identity", "version", "selected", "groups", "edits"]:
        var damaged := data.duplicate(true)
        damaged.erase(key)
        _put(JSON.stringify(damaged))
        check(not Draft.load_saved(plan, PROJECT, directory).is_empty(), "missing " + key)
    var faults := [
        {"primary":2}, {"primary":-1}, {"primary":0.5}, {"primary":false}, {"primary":"0"},
        {"version": 100}, {"identity": "different"}, {"selected": [1, 1]}, {"selected": [0.25]},
        {"selected": [-1]}, {"selected": [false]}, {"selected": [4]}, {"selected": ["0"]},
        {"groups": [data.groups[0], data.groups[0]]}, {"groups": [{"name": " ", "ids": [0]}]},
        {"groups": [{"name": "组", "ids": []}]}, {"groups": [{"name": "组", "ids": [99]}]},
        {"edits": [data.edits[1], data.edits[0]]}, {"edits": [data.edits[0], data.edits[0]]},
    ]
    for fault in faults:
        var damaged := data.merged(fault, true)
        _put(JSON.stringify(damaged))
        check(not Draft.load_saved(plan, PROJECT, directory).is_empty(), "reject invalid " + str(fault.keys()))
    var nonfinite := data.duplicate(true)
    nonfinite.edits[0].position[0] = INF
    check(Draft._decode(plan, nonfinite).is_empty(), "non-finite coordinates rejected before applying edits")
    for fault in [{"position": [0, 1, 1]}, {"position": [null, -2.8125, 2]},
            {"position": [1, -2.8125, 1e100]}, {"row": 0.5}, {"row": -0.5}, {"id": "different"}]:
        var damaged := data.duplicate(true)
        damaged.edits[0].merge(fault, true)
        _put(JSON.stringify(damaged))
        check(not Draft.load_saved(plan, PROJECT, directory).is_empty(), "reject invalid edit")
    check(plan.points == before and plan.undo_stack.size() == 1, "failed reads preserve points and history")
    _put(JSON.stringify(data.merged({"version": 100}, true)))
    check(not Draft.save(plan, PROJECT, directory).is_empty(), "unsupported version protected on write")
    _put(original)


func _recovery() -> void:
    var original := FileAccess.get_file_as_string(path)
    var plan := _plan()
    check(Draft.save(plan, PROJECT, directory).is_empty(), "save empty selection and no edits")
    var backup := path + ".bak"
    check(FileAccess.get_file_as_string(backup) == original, "backup retains last known good file")
    _put("{")
    check(Draft.load_saved(plan, PROJECT, directory).is_empty() and plan.points.size() == 4,
        "truncated current file restores the previous good state")
    plan.move(Vector2(-1.25, -2.25))
    check(Draft.save(plan, PROJECT, directory).is_empty(), "replace damaged current with validated snapshot")
    check(FileAccess.get_file_as_string(backup) == original, "bad current cannot replace a good backup")
    plan.move(Vector2(2.5, -0.75))
    check(Draft.save(plan, PROJECT, directory).is_empty(), "rotate when both generations exist")
    DirAccess.remove_absolute(path)
    var restored := _plan()
    check(Draft.load_saved(restored, PROJECT, directory).is_empty(), "restore during interrupted rename")
    check(restored.points.size() == 4 and restored.points[3] == Vector2(-1.25, -2.75), "previous revision")


func _large_draft() -> void:
    var probe := Probe.new()
    var ids := PackedInt32Array()
    for i in 5000:
        probe.rows.append({"name": "喷口", "kind": "jet", "origin": Vector3(i % 100, -1.25, i * 0.02),
            "source": {"id": "fx_%d" % i}})
        ids.append(i)
    var plan := Plan.new()
    plan.bind(probe)
    ids.reverse()
    plan.select_ids(ids)
    plan.save_group("逆序")
    plan.move(Vector2(-4.75, 0.5))
    var start := Time.get_ticks_usec()
    check(Draft.save(plan, PROJECT, directory).is_empty(), "large draft with different signature")
    var saved := Time.get_ticks_usec()
    var restored := Plan.new()
    restored.bind(probe)
    var bound := Time.get_ticks_usec()
    check(Draft.load_saved(restored, PROJECT, directory).is_empty(), "load large draft")
    var loaded := Time.get_ticks_usec()
    check(restored.points == plan.points and restored.selected == ids and restored.groups.get("逆序") == ids,
        "all device positions and group order preserved across large draft")
    print("TOPVIEW_DRAFT rows=", ids.size(), " save_us=", saved - start, " load_us=", loaded - bound)
