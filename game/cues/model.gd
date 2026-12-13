extends RefCounted
## Cue records are immutable. History stores one changed record per committed edit,
## including both indices when dragging a marker past another one.

const MAX_HISTORY := 128
# Match the editor's CueEdit contract (infrastructure/godot_cues.py).
const MAX_MARKERS := 10000
const MAX_TEXT := 1024
const MAX_COLOR := 80

var markers: Array = []
var loop: Variant = null
var selected := -1
var _duration := 0.0
var _undo: Array[Dictionary] = []
var _redo: Array[Dictionary] = []
var _saved_markers: Array = []
var _saved_loop: Variant = null
var _dirty := false


func setup(data: Dictionary, duration: float) -> void:
    _duration = maxf(0.0, duration) if is_finite(duration) else 0.0
    selected = -1
    _undo.clear()
    _redo.clear()
    markers = []
    loop = null
    var source: Variant = data.get("markers", [])
    if source is Array:
        var ordered := true
        for i in mini(source.size(), MAX_MARKERS):
            var item: Variant = source[i]
            if not item is Dictionary or not _number(item.get("t")):
                continue
            var t := float(item.t)
            var text: Variant = item.get("text", "")
            var color: Variant = item.get("color", "")
            if t < 0.0 or not text is String or not color is String:
                continue
            if text.length() > MAX_TEXT or color.length() > MAX_COLOR:
                continue
            if not markers.is_empty() and t < markers.back().t:
                ordered = false
            markers.append(_marker(t, text, color))
        if not ordered:
            # Sort an index permutation so simultaneous cues retain their input order.
            var order := range(markers.size())
            order.sort_custom(_earlier)
            var sorted: Array = []
            for index in order:
                sorted.append(markers[index])
            markers = sorted
    var region: Variant = data.get("loop")
    if region is Dictionary and _number(region.get("start")) and _number(region.get("end")):
        var enabled: Variant = region.get("enabled", true)
        if enabled is bool and region.start >= 0.0 and region.end > region.start:
            loop = _region(region.start, region.end, enabled)
    mark_saved()


static func _number(value: Variant) -> bool:
    return (value is int or value is float) and is_finite(float(value))


static func _marker(t: float, text: String, color: String) -> Dictionary:
    var record := {"t": t, "text": text, "color": color}
    record.make_read_only()
    return record


static func _region(start: float, end: float, enabled: bool) -> Dictionary:
    var record := {"start": start, "end": end, "enabled": enabled}
    record.make_read_only()
    return record


func _earlier(a: int, b: int) -> bool:
    if markers[a].t == markers[b].t:
        return a < b
    return markers[a].t < markers[b].t


func can_undo() -> bool:
    return not _undo.is_empty()


func can_redo() -> bool:
    return not _redo.is_empty()


func dirty() -> bool:
    return _dirty


func mark_saved() -> void:
    _saved_markers = markers.duplicate()
    _saved_loop = loop
    _dirty = false


func export_changes() -> Dictionary:
    if not _dirty:
        return {}
    return {"markers": markers, "loop": loop}.duplicate(true)


func select(index: int) -> void:
    selected = index if index >= 0 and index < markers.size() else -1


func _has_selection() -> bool:
    return selected >= 0 and selected < markers.size()


func add(t: float) -> bool:
    if markers.size() >= MAX_MARKERS or not is_finite(t):
        return false
    var item := _marker(clampf(t, 0.0, _duration), "标记 %02d" % (markers.size() + 1), "")
    return _edit(-1, _index_for(item.t, markers.size()), null, item)


func _index_for(t: float, source: int) -> int:
    # Upper bound on (time, prior index), then account for removing the old row.
    var low := 0
    var high := markers.size()
    while low < high:
        var mid := (low + high) >> 1
        var at: float = markers[mid].t
        if at < t or (at == t and mid < source):
            low = mid + 1
        else:
            high = mid
    return low - 1 if source < low else low


func move_selected(t: float) -> bool:
    if not _has_selection() or not is_finite(t):
        return false
    t = clampf(t, 0.0, _duration)
    var old: Dictionary = markers[selected]
    return _edit(selected, _index_for(t, selected), old, _marker(t, old.text, old.color))


func rename(text: String) -> bool:
    if not _has_selection() or text.length() > MAX_TEXT:
        return false
    var old: Dictionary = markers[selected]
    return _edit(selected, selected, old, _marker(old.t, text, old.color))


func recolor(color: String) -> bool:
    if not _has_selection() or color.length() > MAX_COLOR:
        return false
    var old: Dictionary = markers[selected]
    return _edit(selected, selected, old, _marker(old.t, old.text, color))


func remove_selected() -> bool:
    if not _has_selection():
        return false
    return _edit(selected, -1, markers[selected], null)


func set_loop(start: float, end: float, enabled: bool = true) -> bool:
    if not is_finite(start) or not is_finite(end):
        return false
    start = clampf(start, 0.0, _duration)
    end = clampf(end, 0.0, _duration)
    if end <= start:
        return false
    return _edit(-1, -1, loop, _region(start, end, enabled))


func clear_loop() -> bool:
    return _edit(-1, -1, loop, null)


func toggle_loop() -> bool:
    if loop == null:
        return false
    return _edit(-1, -1, loop, _region(loop.start, loop.end, not loop.enabled))


func _edit(source: int, target: int, before: Variant, after: Variant) -> bool:
    if before == after:
        return false
    var next_selection := selected if source == -1 and target == -1 else target
    var change := {
        "source": source, "target": target, "before": before, "after": after,
        "old_selection": selected, "new_selection": next_selection,
    }
    _apply(change, false)
    _undo.append(change)
    if _undo.size() > MAX_HISTORY:
        _undo.pop_front()
    _redo.clear()
    return true


func _apply(change: Dictionary, reverse: bool) -> void:
    var source: int = change.target if reverse else change.source
    var target: int = change.source if reverse else change.target
    var record: Variant = change.before if reverse else change.after
    if source == -1 and target == -1:
        loop = record
    elif source == target:
        markers[target] = record
    else:
        if source >= 0:
            markers.remove_at(source)
        if target >= 0:
            markers.insert(target, record)
    selected = change.old_selection if reverse else change.new_selection
    _dirty = loop != _saved_loop or markers != _saved_markers


func undo() -> bool:
    if not can_undo():
        return false
    var change: Dictionary = _undo.pop_back()
    _apply(change, true)
    _redo.append(change)
    return true


func redo() -> bool:
    if not can_redo():
        return false
    var change: Dictionary = _redo.pop_back()
    _apply(change, false)
    _undo.append(change)
    return true


func advance(old_clock: float, delta: float, duration: float) -> float:
    if not is_finite(duration) or duration <= 0.0:
        return 0.0
    var now := old_clock if is_finite(old_clock) else 0.0
    if is_finite(delta) and delta > 0.0 and is_finite(now + delta):
        now += delta
    # Same half-open loop and overshoot rule as PlaybackService.step_tick.
    if loop != null and loop.enabled and loop.end <= duration and now >= loop.end:
        return loop.start + fposmod(now - loop.start, loop.end - loop.start)
    return fposmod(now, duration)
