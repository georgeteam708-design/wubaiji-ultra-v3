extends RefCounted
## Per-stage snapshots. Only validated snapshots may displace the last good backup.

const LIMIT := 512
const VERSION := 1
const MAX_BYTES := 2 * 1024 * 1024
const LIMIT_ERROR := "沙盘上限 %d 件"
const MISSING_ID := "缺少沙盘标识，存档不可用"
const FIELDS := {"x":"X 坐标", "z":"Z 坐标", "yaw":"朝向", "scale":"缩放"}

var last_error: String = ""
var draft := {}
var paused := {}
var _path := ""


func setup(save_id: String) -> void:
    # Hash the complete ID so separators, reserved names and case never alias on Windows.
    _path = "" if save_id.strip_edges().is_empty() else "user://sandbox-" + save_id.sha256_text() + ".json"
    last_error = "" if _path else MISSING_ID


func validate(items: Array) -> Array:
    last_error = ""
    if items.size() > LIMIT:
        last_error = LIMIT_ERROR % LIMIT
        return []
    var clean := []
    for index in items.size():
        var item: Variant = items[index]
        if not item is Dictionary or item.size() != 5 or not item.get("key") is String or item.key.strip_edges().is_empty():
            last_error = "第 %d 件的标识或字段无效" % (index + 1)
            return []
        for field: String in FIELDS:
            var value: Variant = item.get(field)
            if typeof(value) not in [TYPE_INT, TYPE_FLOAT] or not is_finite(float(value)):
                last_error = "第 %d 件的%s无效" % [index + 1, FIELDS[field]]
                return []
        if absf(item.x) > 10000.0 or absf(item.z) > 10000.0 or item.scale < 0.25 or item.scale > 4.0:
            last_error = "第 %d 件的坐标或缩放越界" % (index + 1)
            return []
        clean.append({"key": item.key, "x": float(item.x), "z": float(item.z),
            "yaw": float(item.yaw), "scale": float(item.scale)})
    return clean


func _valid_draft(data: Variant) -> bool:
    if not data is Dictionary:
        return false
    if data.is_empty():
        return true
    if data.get("mode") not in ["path","circle"] or not data.get("key") is String \
            or not data.get("points") is Array or not data.get("smooth") is bool:
        return false
    if data.points.is_empty() or data.points.size() > (1 if data.mode == "circle" else 128):
        return false
    var limits := {"radius":[0.5,1000],"scale":[0.25,4],"count":[3,256],"gap":[0.1,1000],"yaw":[0,360]}
    for field: String in limits:
        if not _bounded(data.get(field), limits[field][0], limits[field][1]):
            return false
    if int(data.count) != data.count:
        return false
    for point: Variant in data.points:
        if not point is Array or point.size() != 2 or not _bounded(point[0], -10000, 10000) \
                or not _bounded(point[1], -10000, 10000):
            return false
    return true


func _bounded(value: Variant, low: float, high: float) -> bool:
    return typeof(value) in [TYPE_FLOAT,TYPE_INT] and is_finite(value) and value >= low and value <= high


func _valid_sketches(active: Variant, others: Variant) -> bool:
    if not _valid_draft(active) or not others is Dictionary or others.size() > 2:
        return false
    for mode in others:
        if mode not in ["circle", "path"] or active.get("mode") == mode:
            return false
        if not _valid_draft(others[mode]) or others[mode].get("mode") != mode:
            return false
    return true


func _read(path: String) -> Dictionary:
    if DirAccess.dir_exists_absolute(path):
        return {"error": "存档路径被文件夹占用", "protected": true}
    if not FileAccess.file_exists(path):
        return {"missing": true}
    var file := FileAccess.open(path, FileAccess.READ)
    if not file:
        return {"error": "存档读取失败，请检查文件权限", "protected": true}
    var length := file.get_length()
    if length > MAX_BYTES:
        return {"error": "存档过大，已停止读取"}
    var bytes := file.get_buffer(length)
    file.close()
    var parser := JSON.new()
    if bytes.size() != length or parser.parse(bytes.get_string_from_utf8()) != OK or not parser.data is Dictionary:
        return {"error": "存档损坏，无法读取"}
    var data: Dictionary = parser.data
    if typeof(data.get("version")) not in [TYPE_FLOAT, TYPE_INT]:
        return {"error": "存档版本号无效"}
    if data.version != VERSION:
        return {"error": "存档版本不兼容", "protected": true}
    if not data.get("items") is Array:
        return {"error": "存档缺少物品列表"}
    var items := validate(data.items)
    var active: Variant = data.get("draft", {})
    var parked: Variant = data.get("paused", {})
    if not _valid_sketches(active, parked):
        return {"error":"草稿读取失败", "protected":true}
    return {"items": items, "draft":active, "paused":parked} if last_error.is_empty() else {"error": last_error}


func load_items() -> Array:
    draft = {}
    paused = {}
    last_error = ""
    if _path.is_empty():
        last_error = MISSING_ID
        return []
    var current := _read(_path)
    if current.has("items"):
        draft = current.draft
        paused = current.paused
        return current.items
    if current.get("protected", false):
        last_error = current.error
        return []
    var backup := _read(_path + ".bak")
    if backup.has("items"):
        draft = backup.draft
        paused = backup.paused
        return backup.items
    last_error = current.get("error", backup.get("error", ""))
    return []


func _write_verified(path: String, data: PackedByteArray) -> bool:
    var file := FileAccess.open(path, FileAccess.WRITE)
    if not file:
        return false
    var written := file.store_buffer(data)
    file.flush()
    var status := file.get_error()
    file.close()
    if not written or status != OK:
        return false
    var check := FileAccess.open(path, FileAccess.READ)
    return check != null and check.get_length() == data.size() and check.get_buffer(data.size()) == data


func save_items(items: Array, pending := {}, others := {}) -> bool:
    var clean := validate(items)
    if not last_error.is_empty():
        return false
    if _path.is_empty():
        last_error = MISSING_ID
        return false
    if not _valid_sketches(pending, others):
        last_error = "草稿无效，已保留原存档"
        return false
    var payload := {"version": VERSION, "items": clean}
    if not pending.is_empty():
        payload.draft = pending
    if not others.is_empty():
        payload.paused = others
    var data := JSON.stringify(payload, "", false, true).to_utf8_buffer()
    if data.size() > MAX_BYTES:
        last_error = "存档过大，请检查物品标识"
        return false
    var current := _read(_path)
    var backup := _path + ".bak"
    if not current.has("items"):
        var previous := _read(backup)
        if current.get("protected", false) or (not previous.has("items") and (current.has("error") or previous.has("error"))):
            last_error = current.get("error", previous.get("error", "无法保存"))
            return false
    var temporary := _path + ".tmp"
    if not _write_verified(temporary, data):
        last_error = "写入失败，请检查磁盘空间和权限"
        return false
    # A crash during the two renames leaves the previous snapshot readable via .bak.
    var rotate := current.has("items")
    if rotate and (DirAccess.dir_exists_absolute(backup) or DirAccess.rename_absolute(_path, backup) != OK):
        last_error = "备份失败，已保留原存档"
        DirAccess.remove_absolute(temporary)
        return false
    if DirAccess.rename_absolute(temporary, _path) != OK:
        if rotate:
            DirAccess.rename_absolute(backup, _path)
        last_error = "替换失败，请检查存档是否被占用"
        DirAccess.remove_absolute(temporary)
        return false
    last_error = ""
    return true
