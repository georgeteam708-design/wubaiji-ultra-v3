extends RefCounted
## Stage snapshots are immutable. Edits replace one row at a time and history
## holds references to those rows, never a copy of the whole catalogue.
signal deletion_blocked(id: String)

const SLOTS := 15
const LIMIT := 8192
const HISTORY := 128
const DAY := 86400.0
const MIN_DURATION := 0.024
const HOLDS := ["none", "last_frame", "last_cycle"]
const MODES := ["latch", "flash", "solo"]

var options := {"duration": 4.0, "unit": "seconds", "hold_mode": "none",
    "fade_in": 0.3, "fade_out": 0.3, "live": true}
var bpm := 120.0
var master := 100
var selected := ""
var active := {}
var page := 0
var category := ""
var query := ""
var categories: Array[String] = []
var _rows := {}
var _order: Array[String] = []
var _filtered: Array[String] = []
var _search := {}
var _saved := {}
var _changed := {}
var _protected := {}
var _undo: Array[Dictionary] = []
var _redo: Array[Dictionary] = []
var reference_check: Callable


func load_snapshot(data: Dictionary) -> void:
    _order.clear()
    _rows.clear()
    _search.clear()
    _protected.clear()
    for id in data.get("protected_ids", []):
        _protected[id] = true
    _undo.clear()
    _redo.clear()
    active.clear()
    selected = ""
    var tempo := float(data.get("bpm", 120))
    bpm = tempo if is_finite(tempo) and tempo > 0.0 else 120.0
    for row in data.get("entries", []):
        if not row is Dictionary:
            continue
        var id := str(row.get("id", ""))
        if id.is_empty() or _rows.has(id):
            continue
        _order.append(id)
        _index(id, row)
    filter_by("", "")
    mark_saved()


func _index(id: String, row: Dictionary) -> void:
    _rows[id] = row
    _search[id] = ("%s\n%s\n%s" % [id, row.get("name", ""), row.get("category", "")]).to_lower()


func mark_saved() -> void:
    _saved = _rows.duplicate()
    _changed.clear()


func dirty() -> bool:
    return not _changed.is_empty()


func export_vault() -> Dictionary:
    var entries := []
    for id in _order:
        entries.append(_rows[id].duplicate(true))
    return {"entries": entries}


func export_changes() -> Dictionary:
    var upsert := []
    var remove := []
    for id in _order:
        if not _changed.has(id):
            continue
        var patch := {"id": id}
        var prior: Dictionary = _saved.get(id, {})
        for field in _rows[id]:
            if _rows[id][field] != prior.get(field):
                patch[field] = _rows[id][field]
        upsert.append(patch.duplicate(true))
    for id in _changed:
        if not _rows.has(id):
            remove.append(id)
    return {"upsert": upsert, "remove": remove}


func scene(id: String) -> Dictionary:
    return _rows.get(id, {})


func count() -> int:
    return _order.size()


func can_undo() -> bool:
    return not _undo.is_empty()


func can_redo() -> bool:
    return not _redo.is_empty()


func undo() -> bool:
    if not can_undo() or not _allow_transition(_undo.back(), false):
        return false
    var step: Dictionary = _undo.pop_back()
    _redo.append(step)
    _apply(step, false)
    return true


func redo() -> bool:
    if not can_redo() or not _allow_transition(_redo.back(), true):
        return false
    var step: Dictionary = _redo.pop_back()
    _undo.append(step)
    _apply(step, true)
    return true


func save(row: Dictionary, overwrite := false) -> String:
    var id := str(row.get("id", "")) if overwrite else ""
    if (overwrite and not _rows.has(id)) or (not overwrite and count() >= LIMIT):
        return ""
    if not overwrite:
        id = "vault_" + Crypto.new().generate_random_bytes(12).hex_encode()
    var value := (scene(id).merged(row, true) if overwrite else row).duplicate(true)
    value.merge({"solo_group": "default", "preset_id": "", "color": "", "channels": [],
        "fixture_ids": [], "channel_values": {}, "macro_values": {}, "macro_envelopes": {}, "duration_s": seconds()})
    value.id = id
    value.name = str(value.get("name", "")).strip_edges().left(256)
    if value.name.is_empty():
        value.name = "混合场景 %02d" % (count() + 1)
    value.category = str(value.get("category", "场景")).strip_edges().left(256)
    if value.category.is_empty():
        value.category = "场景"
    if value.get("trigger_mode") not in MODES:
        value.trigger_mode = MODES[0]
    if value != scene(id):
        _record(id, value)
    return id


func can_remove(id: String) -> bool:
    return _rows.has(id) and not _protected.has(id) and not (reference_check.is_valid() and reference_check.call(id))


func _allow_transition(step: Dictionary, forward: bool) -> bool:
    # Undoing creation or redoing deletion removes an identity, too. Check
    # before popping either stack so the exact same operation can be retried.
    var row: Dictionary = step.after if forward else step.before
    if not row and not can_remove(step.id):
        deletion_blocked.emit(step.id)
        return false
    return true


func remove(id: String) -> bool:
    if not _rows.has(id):
        return false
    if not can_remove(id):
        deletion_blocked.emit(id)
        return false
    _record(id, {})
    return true


func _record(id: String, row: Dictionary) -> void:
    var step := {"id": id, "index": _order.find(id) if _rows.has(id) else _order.size(),
        "selected": selected, "before": scene(id), "after": row}
    _undo.append(step)
    if _undo.size() > HISTORY:
        _undo.pop_front()
    _redo.clear()
    _apply(step, true)


func _apply(step: Dictionary, forward: bool) -> void:
    var id: String = step.id
    var row: Dictionary = step.after if forward else step.before
    active.erase(id)
    if row.is_empty():
        _order.remove_at(step.index)
        _rows.erase(id)
        _search.erase(id)
    else:
        if not _rows.has(id):
            _order.insert(step.index, id)
        _index(id, row)
    if row == _saved.get(id, {}):
        _changed.erase(id)
    else:
        _changed[id] = true
    selected = id if forward else step.selected
    if not _rows.has(selected):
        selected = ""
    _refilter()
    if not selected.is_empty():
        if not _filtered.has(selected):
            filter_by("", "")
        page = floori(float(_filtered.find(selected)) / SLOTS)


func filter_by(text: String, group: String) -> void:
    page = 0
    query = text.strip_edges().to_lower()
    category = group
    _refilter()


func _refilter() -> void:
    var groups := {}
    _filtered.clear()
    for id in _order:
        var group := str(_rows[id].get("category", "场景"))
        if group:
            groups[group] = true
        if (not category or category == group) and (not query or _search[id].contains(query)):
            _filtered.append(id)
    categories.assign(groups.keys())
    if category and not groups.has(category):
        filter_by(query, "")
    page = clampi(page, 0, pages() - 1)


func pages() -> int:
    return maxi(1, ceili(float(_filtered.size()) / SLOTS))


func slot(index: int) -> Dictionary:
    var row := page * SLOTS + index
    if index < 0 or index >= SLOTS or row >= _filtered.size():
        return {}
    return _rows[_filtered[row]]


func selection_visible() -> bool:
    if selected:
        for index in SLOTS:
            if slot(index).get("id") == selected:
                return true
    return false


func trigger(id: String, now_ms: int) -> void:
    var item := scene(id)
    if item.is_empty():
        return
    selected = id
    var mode: String = item.get("trigger_mode", "latch")
    if mode == "flash":
        active[id] = now_ms + 70
    elif active.has(id):
        active.erase(id)
    else:
        if mode == "solo":
            for key in active.keys():
                var other := scene(key)
                if other.get("trigger_mode") == "solo" and other.get("solo_group", "default") == item.get("solo_group", "default"):
                    active.erase(key)
        active[id] = 0


func expire(now_ms: int) -> int:
    var next_ms := 0
    for id in active.keys():
        var end: int = active[id]
        if end > 0 and end <= now_ms:
            active.erase(id)
        elif end > 0 and (not next_ms or end < next_ms):
            next_ms = end
    return next_ms


func preview() -> Dictionary:
    var values := {}
    var sparse := {}
    for id in active:
        var row := scene(id)
        var channels: Dictionary = row.get("channel_values", {})
        for code in channels:
            values[code] = maxi(values.get(code, 0), int(channels[code]))
        for item in row.get("channels", []):
            var addr := Vector2i(int(item[0]), int(item[1]))
            sparse[addr] = maxi(sparse.get(addr, 0), int(item[2]))
    var triples := []
    for addr in sparse:
        triples.append([addr.x, addr.y, sparse[addr]])
    return {"active_ids": active.keys(), "master": master, "channel_values": values, "channels": triples}


func set_option(key: String, value: Variant) -> bool:
    match key:
        "unit":
            if value not in ["seconds", "beats"]:
                return false
        "hold_mode":
            if value not in HOLDS:
                return false
        "live":
            if not value is bool:
                return false
        "duration", "fade_in", "fade_out":
            if not (value is float or value is int) or not is_finite(value):
                return false
            value = clampf(value, 0.025 if key == "duration" else 0.0, 120.0)
        _:
            return false
    options[key] = value
    return true


func seconds() -> float:
    var scale := 60.0 / maxf(1.0, bpm) if options.unit == "beats" else 1.0
    return maxf(MIN_DURATION, options.duration * scale)


func placement(row: Dictionary, length := -1.0) -> Dictionary:
    if row.is_empty():
        return {}
    var payload := row.duplicate(true)
    payload.kind = "vault"
    payload.duration = seconds() if length < 0.0 else length
    payload.hold_mode = options.hold_mode
    payload.fade_in = minf(payload.duration * 0.5, options.fade_in)
    payload.fade_out = minf(payload.duration * 0.5, options.fade_out) if options.hold_mode == "none" else 0.0
    payload.live = options.live
    return payload


func stroke(track: Dictionary, a: float, b: float, fixture_ids: Array, blank: bool) -> Dictionary:
    if track.get("kind") != "dmx" or not track.get("id") or track.get("is_folder", false) \
            or track.get("is_audio_mod", false) or not is_finite(a) or not is_finite(b):
        return {}
    var left := maxf(0.0, minf(a, b))
    var right := minf(DAY, maxf(a, b))
    var length := right - left
    if length + 1.0e-10 < MIN_DURATION:
        return {}
    length = maxf(length, MIN_DURATION)
    var payload := {} if blank else placement(scene(selected), length)
    if payload.is_empty():
        payload = {"kind": "brush", "name": "制作效果", "fixture_ids": fixture_ids.duplicate(), "duration": length}
    return {"track": track.id, "start": left, "payload": payload}
