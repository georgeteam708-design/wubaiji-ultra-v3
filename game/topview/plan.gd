extends RefCounted
## The probe owns device identity and live state. Only local X/Z edits and
## selection order live here. Placement points have no slot on the stage.
const Geometry := preload("res://topview/geometry.gd")
const Spatial := preload("res://topview/spatial.gd")
const HISTORY := 48
const MAX_PENDING := 4096
const MAX_GROUPS := 1024
const MAX_METRES := 1000000.0

var index: RefCounted
var spatial := Spatial.new()
var points := PackedVector2Array()
var base := PackedVector2Array()
var heights := PackedFloat64Array()
var matches := PackedInt32Array()
var selected := PackedInt32Array()
var primary := -1
var rank := {}
var groups := {}
var query := ""
var kind := ""
var cursor := -1
var undo_stack: Array[Dictionary] = []
var redo_stack: Array[Dictionary] = []
var _first := {}
var _last := {}
var _names := PackedStringArray()
var _edits: Array[Dictionary] = []
var _layout: Array[Dictionary] = []
var _edits_valid := false


func stale(other: RefCounted) -> bool:
    if index != other or base.size() != other.rows.size():
        return true
    return not base.is_empty() and (not is_same(_first, other.rows.front()) \
        or not is_same(_last, other.rows.back()))


func bind(other: RefCounted) -> void:
    index = other
    var rows: Array = other.rows
    _first = {} if rows.is_empty() else rows.front()
    _last = {} if rows.is_empty() else rows.back()
    base = PackedVector2Array()
    base.resize(rows.size())
    heights.resize(rows.size())
    _names.resize(rows.size())
    for i in rows.size():
        var row: Dictionary = rows[i]
        var anchor: Array = row.source.get("anchor_position", [])
        if anchor.size() == 3:
            base[i] = Vector2(anchor[0], anchor[2])
            heights[i] = anchor[1]
        else:
            base[i] = Vector2(row.origin.x, row.origin.z)
            heights[i] = row.origin.y
        _names[i] = str(row.source.get("id", i))
    points = base
    _edits.clear()
    _layout.clear()
    _edits_valid = true
    undo_stack.clear()
    redo_stack.clear()
    groups = {}
    select_ids(PackedInt32Array())
    filter("", "")


func signature() -> String:
    return (JSON.stringify(_names) + base.to_byte_array().hex_encode() \
        + heights.to_byte_array().hex_encode()).sha256_text()


func label(id: int) -> String:
    return index.rows[id].name if id < base.size() else "待配接 %d" % (id - base.size() + 1)


func family(id: int) -> String:
    return index.rows[id].kind if id < base.size() else "draft"


func filter(text: String, category: String) -> void:
    query = text.strip_edges()
    kind = category
    matches = PackedInt32Array()
    if query.is_empty() and kind.is_empty():
        matches = PackedInt32Array(range(points.size()))
    else:
        var ids: PackedInt32Array = index.find(query, base.size())
        for i in ids:
            if kind.is_empty() or family(i) == kind:
                matches.append(i)
        if kind in ["", "draft"]:
            for i in range(base.size(), points.size()):
                if query.is_empty() or label(i).contains(query):
                    matches.append(i)
    spatial.build(points, matches)
    cursor = 0 if not matches.is_empty() else -1


func current() -> int:
    return matches[cursor] if cursor >= 0 and cursor < matches.size() else -1


func hidden_selection() -> bool:
    if kind.is_empty() and query.is_empty():
        return false
    for id in selected:
        if not spatial.contains(id):
            return true
    return false


func select_ids(ids: PackedInt32Array, add := false, toggle := false) -> void:
    var next := rank.duplicate() if add or toggle else {}
    for id in ids:
        if id < 0 or id >= points.size():
            continue
        if toggle and next.has(id):
            next.erase(id)
        else:
            next[id] = true
    selected = PackedInt32Array(next.keys())
    rank = next
    if not rank.has(primary):
        primary = -1 if selected.is_empty() else selected[0]
    for i in selected.size():
        rank[selected[i]] = i + 1


func selected_bounds() -> Rect2:
    if selected.is_empty():
        return spatial.bounds
    var bounds := Rect2(points[selected[0]], Vector2.ZERO)
    for id in selected:
        bounds = bounds.expand(points[id])
    return bounds


func _snapshot() -> Dictionary:
    # Edits detach positions and group membership before changing them.
    # History never copies the probe rows or samples.
    return {"points": points, "groups": groups, "selected": selected, "primary": primary}


func _record() -> void:
    undo_stack.append(_snapshot())
    if undo_stack.size() > HISTORY:
        undo_stack.pop_front()
    redo_stack.clear()


func _restore(state: Dictionary) -> void:
    var resized: bool = points.size() != state.points.size()
    points = state.points
    _edits_valid = false
    groups = state.groups
    primary = state.get("primary", -1)
    select_ids(state.selected)
    if resized or hidden_selection():
        filter("", "")
    else:
        spatial.build(points, matches)


func history(redo: bool) -> bool:
    var source := redo_stack if redo else undo_stack
    if source.is_empty():
        return false
    var dest := undo_stack if redo else redo_stack
    dest.append(_snapshot())
    _restore(source.pop_back())
    return true


func apply_positions(next: PackedVector2Array, create := false) -> bool:
    if next.is_empty() or (not create and selected.size() != next.size()):
        return false
    var changed := create
    for i in next.size():
        if not next[i].is_finite() or absf(next[i].x) > MAX_METRES or absf(next[i].y) > MAX_METRES:
            return false
        if not create and points[selected[i]] != next[i]:
            changed = true
    if not changed or (create and points.size() + next.size() > base.size() + MAX_PENDING):
        return false
    _record()
    points = points.duplicate()
    _edits_valid = false
    if create:
        var start := points.size()
        points.append_array(next)
        select_ids(PackedInt32Array(range(start, points.size())))
        filter("", "")
    else:
        for i in selected.size():
            points[selected[i]] = next[i]
        spatial.build(points, matches)
    return true


func move(delta: Vector2) -> bool:
    var values := PackedVector2Array()
    for id in selected:
        values.append(points[id] + delta)
    return apply_positions(values)


func remove_pending() -> bool:
    var remap := {}
    var remaining := points.slice(0, base.size())
    for id in range(base.size(), points.size()):
        if not rank.has(id):
            remap[id] = remaining.size()
            remaining.append(points[id])
    if remaining.size() == points.size():
        return false
    var retained := {}
    for key in groups:
        var members := _remap(groups[key], remap)
        if not members.is_empty():
            retained[key] = members
    replace_draft({"points":remaining, "groups":retained, "selected":_remap(selected, remap),
        "primary": primary if primary < base.size() else -1})
    return true


func _remap(ids: PackedInt32Array, remap: Dictionary) -> PackedInt32Array:
    var values := PackedInt32Array()
    for id in ids:
        if id < base.size():
            values.append(id)
        elif remap.has(id):
            values.append(remap[id])
    return values


func save_group(title: String) -> bool:
    var key := title.strip_edges()
    if key.is_empty() or key.length() > 40 or selected.is_empty() or groups.has(key) or groups.size() >= MAX_GROUPS:
        return false
    _record()
    groups = groups.duplicate()
    groups[key] = selected
    return true


func remove_group(key: String) -> bool:
    if not groups.has(key):
        return false
    _record()
    groups = groups.duplicate()
    groups.erase(key)
    return true


func cluster(gap: float) -> int:
    if not is_finite(gap) or gap <= 0:
        return 0
    var parts := Geometry.groups(points, matches if selected.is_empty() else selected, gap)
    if parts.is_empty() or groups.size() + parts.size() > MAX_GROUPS:
        return 0
    _record()
    groups = groups.duplicate()
    var number := 1
    for ids in parts:
        while groups.has("邻组 %d" % number):
            number += 1
        groups["邻组 %d" % number] = ids
        number += 1
    return parts.size()


func _collect() -> void:
    if _edits_valid:
        return
    _edits.clear()
    _layout.clear()
    for i in points.size():
        var drafted := i >= base.size()
        if not drafted and points[i] == base[i]:
            continue
        var edit := {"id": "" if drafted else _names[i], "row": i,
            "position": [points[i].x, 0.0 if drafted else heights[i], points[i].y]}
        _edits.append(edit)
        if not drafted and index.rows[i].source.get("id") is String \
                and not _names[i].strip_edges().is_empty() and _names[i].length() <= 256:
            _layout.append(edit)
    _edits_valid = true


func has_layout_edits() -> bool:
    _collect()
    return not _layout.is_empty()


func export_edits(patched_only := false) -> Array[Dictionary]:
    _collect()
    return (_layout if patched_only else _edits).duplicate(true)


func replace_draft(state: Dictionary) -> void:
    _record()
    _restore(state)
    filter("", "")
