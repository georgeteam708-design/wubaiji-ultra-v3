extends RefCounted
## Explicit local snapshots only. No stage path, hardware state, live samples
## or project writes. A successful load is one undoable plan command.
const Plan := preload("res://topview/plan.gd")
const DIRECTORY := "user://topview"
const VERSION := 1
const MAX_BYTES := 32 * 1024 * 1024
const MISSING_KEY := "未识别当前工程"
const CORRUPT := "平面草稿损坏"


static func _identity(plan: Plan, project_key: String) -> String:
    return JSON.stringify([project_key, plan.signature()]).sha256_text()


static func _encode(plan: Plan, identity: String) -> PackedByteArray:
    var groups := []
    for key in plan.groups:
        groups.append({"name": key, "ids": Array(plan.groups[key])})
    var data := {"version": VERSION, "identity": identity, "edits": plan.export_edits(),
        "groups": groups, "selected": Array(plan.selected), "primary": plan.primary}
    return JSON.stringify(data, "", false, true).to_utf8_buffer()


static func _number(value: Variant) -> bool:
    return typeof(value) in [TYPE_INT, TYPE_FLOAT] and is_finite(value)


static func _valid_ids(values: Variant, count: int) -> bool:
    if not values is Array or values.size() > count:
        return false
    var seen := {}
    for value in values:
        if not _number(value) or value < 0 or value >= count or value != int(value) or seen.has(int(value)):
            return false
        seen[int(value)] = true
    return true


static func _apply_edits(plan: Plan, edits: Variant, points: PackedVector2Array) -> bool:
    var limit := plan.base.size() + Plan.MAX_PENDING
    if not edits is Array or edits.size() > limit:
        return false
    var previous := -1
    for edit in edits:
        if not edit is Dictionary or not edit.get("id") is String or not _number(edit.get("row")):
            return false
        if edit.row <= previous or edit.row >= limit or edit.row > points.size() or edit.row != int(edit.row):
            return false
        var xyz: Variant = edit.get("position")
        if not xyz is Array or xyz.size() != 3 or not xyz.all(_number):
            return false
        var point := Vector2(xyz[0], xyz[2])
        if not point.is_finite() or absf(point.x) > Plan.MAX_METRES or absf(point.y) > Plan.MAX_METRES:
            return false
        previous = int(edit.row)
        if previous == points.size():
            if not edit.id.is_empty() or xyz[1] != 0:
                return false
            points.append(point)
        else:
            var source: Dictionary = plan.index.rows[previous].source
            if edit.id != str(source.get("id", previous)) or not is_equal_approx(xyz[1], plan.heights[previous]):
                return false
            points[previous] = point
    return true


static func _decode(plan: Plan, data: Dictionary) -> Dictionary:
    var points := plan.base.duplicate()
    if not _apply_edits(plan, data.get("edits"), points) or not _valid_ids(data.get("selected"), points.size()):
        return {}
    if not data.get("groups") is Array or data.groups.size() > Plan.MAX_GROUPS:
        return {}
    var groups := {}
    for group in data.groups:
        if not group is Dictionary or not group.get("name") is String:
            return {}
        var title: String = group.name
        if title.is_empty() or title.length() > 40 or title.strip_edges() != title or groups.has(title):
            return {}
        if not _valid_ids(group.get("ids"), points.size()) or group.ids.is_empty():
            return {}
        groups[title] = PackedInt32Array(group.ids)
    var ids := PackedInt32Array(data.selected)
    # v1 drafts without an explicit anchor used the first selected device.
    var primary: Variant = data.get("primary", -1 if ids.is_empty() else ids[0])
    if not _number(primary) or primary != int(primary) or primary < -1 or primary >= points.size():
        return {}
    if (ids.is_empty() and primary != -1) or (not ids.is_empty() and not ids.has(int(primary))):
        return {}
    return {"points": points, "selected": ids, "groups": groups, "primary": int(primary)}


static func _read(path: String, plan: Plan, identity: String) -> Dictionary:
    if DirAccess.dir_exists_absolute(path):
        return {"error": "草稿路径被占用", "protected": true}
    if not FileAccess.file_exists(path):
        return {"error": "当前工程暂无平面草稿", "missing": true}
    var file := FileAccess.open(path, FileAccess.READ)
    if not file:
        return {"error": "无法读取平面草稿", "protected": true}
    var length := file.get_length()
    if length > MAX_BYTES:
        return {"error": "平面草稿过大", "protected": true}
    var bytes := file.get_buffer(length)
    file.close()
    var parser := JSON.new()
    if bytes.size() != length or parser.parse(bytes.get_string_from_utf8()) != OK or not parser.data is Dictionary:
        return {"error": CORRUPT}
    var data: Dictionary = parser.data
    if not _number(data.get("version")) or data.version != VERSION:
        return {"error": "平面草稿版本不兼容", "protected": true}
    if not data.get("identity") is String or data.identity != identity:
        return {"error": "草稿与当前工程不匹配", "protected": true}
    var state := _decode(plan, data)
    return {"state": state, "bytes": bytes} if not state.is_empty() else {"error": CORRUPT}


static func load_saved(plan: Plan, project_key: String, directory: String = DIRECTORY) -> String:
    if project_key.strip_edges().is_empty() or not plan.index:
        return MISSING_KEY
    var identity := _identity(plan, project_key)
    var path := directory.path_join(identity + ".json")
    var current := _read(path, plan, identity)
    if not current.has("state") and not current.get("protected", false):
        var backup := _read(path + ".bak", plan, identity)
        if not backup.get("missing", false):
            current = backup
    if current.has("error"):
        return current.error
    plan.replace_draft(current.state)
    return ""


static func _write(path: String, bytes: PackedByteArray) -> bool:
    var file := FileAccess.open(path, FileAccess.WRITE)
    if not file:
        return false
    var complete := file.store_buffer(bytes)
    file.flush()
    var status := file.get_error()
    file.close()
    return complete and status == OK


static func _replace(path: String, temp: String, rotate: bool) -> String:
    var backup := path + ".bak"
    if rotate and (DirAccess.dir_exists_absolute(backup) or DirAccess.rename_absolute(path, backup) != OK):
        return "备份失败，原草稿已保留"
    if DirAccess.rename_absolute(temp, path) != OK:
        if rotate and not FileAccess.file_exists(path):
            DirAccess.rename_absolute(backup, path)
        return "草稿替换失败，请检查文件权限"
    return ""


static func save(plan: Plan, project_key: String, directory: String = DIRECTORY) -> String:
    if project_key.strip_edges().is_empty() or not plan.index:
        return MISSING_KEY
    var identity := _identity(plan, project_key)
    var bytes := _encode(plan, identity)
    if bytes.size() > MAX_BYTES:
        return "平面草稿过大"
    if DirAccess.make_dir_recursive_absolute(directory) != OK:
        return "无法创建草稿目录"
    var path := directory.path_join(identity + ".json")
    var current := _read(path, plan, identity)
    if current.get("protected", false):
        return current.error
    if current.has("state") and current.bytes == bytes:
        return ""
    if not current.has("state"):
        var backup := _read(path + ".bak", plan, identity)
        if not backup.has("state") and not (current.get("missing", false) and backup.get("missing", false)):
            return backup.error if current.get("missing", false) else current.error
    # Verify a complete round-trip before a known-good version moves.
    var temp := path + ".%d.%d.tmp" % [OS.get_process_id(), Time.get_ticks_usec()]
    var error := "草稿写入失败，请检查磁盘和权限"
    if _write(temp, bytes):
        var check := _read(temp, plan, identity)
        if check.has("state") and check.bytes == bytes:
            error = _replace(path, temp, current.has("state"))
        else:
            error = "草稿校验失败，原草稿已保留"
    if not error.is_empty() and FileAccess.file_exists(temp):
        DirAccess.remove_absolute(temp)
    return error
