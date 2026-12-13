extends Control
## Immutable snapshot with shared undo for timing, strokes and sculpt batches.
signal changed()
signal selection_changed()
signal timing_previewed(start: float, duration: float)

const Style := preload("res://hud/style.gd")
const TC := preload("res://cues/timecode.gd")
const Ruler := preload("res://cues/track.gd")
const ClipPaint := preload("res://studio/clip_paint.gd")
const NONE := Vector2i(-1, -1)
const HEADER := 28.0
const MIN_TRIM := 0.024
const PROJECT_END := 86400.0
const HISTORY := 128
const MAX_STROKES := 256
const MAX_BYTES := 2 * 1024 * 1024
enum Gesture { IDLE, SEEK, MOVE, LEFT, RIGHT, PAN, PAINT }

var dragging := false
var _host: Node
var _face: Font
var _tracks: Array = []
var _lanes := {}
var _edits := {}
var _saved := {}
var _unsaved := {}
var _strokes: Array[Dictionary] = []
var _saved_strokes: Array[Dictionary] = []
var _bytes := 2
var _drag_bytes := 0
var _painter := ClipPaint.new()
var _brush: RefCounted
var _vault: Control
var _alt := false
var _fixtures := []
var _blank := false
var _paint_row := -1
var _paint_end := 0.0
var _undo: Array[Dictionary] = []
var _redo: Array[Dictionary] = []
var _selected := NONE
var _marks := {}
var _identities := {}
var _rows_by_id := {}
var _minimal := false
var _first := 0
var _origin := 0.0
var _length := 1.0
var _left := 0.0
var _span := 1.0
var _gesture := Gesture.IDLE
var _press := Vector2.ZERO
var _pan_start := 0.0
var _last_seek_x := -INF
var _before := {}
var _preview := {}
var _head := Control.new()
var _last_clock := -1.0

func setup(app: Node) -> void:
    cancel_drag()
    _host = app
    _face = app.face if "face" in app and app.face else ThemeDB.fallback_font
    _painter.setup(self, _face)
    var data: Dictionary = app.data
    var score: Variant = data.get("arrangement")
    _tracks = score.tracks if score is Dictionary and score.get("tracks") is Array else []
    _origin = float(data.get("start_s", 0.0))
    _length = maxf(0.001, app.duration if "duration" in app else data.get("duration", 1.0))
    _span = _length
    _left = _origin
    _first = 0
    _selected = NONE
    for cache in [_marks, _identities, _rows_by_id, _lanes, _edits, _saved, _unsaved]:
        cache.clear()
    for history in [_undo, _redo, _strokes, _saved_strokes]:
        history.clear()
    _bytes = 2
    set_brush(null)
    if not _head.get_parent():
        focus_mode = FOCUS_CLICK
        mouse_filter = MOUSE_FILTER_STOP
        mouse_force_pass_scroll_events = false
        clip_contents = true
        _head.name = "Playhead"
        _head.mouse_filter = MOUSE_FILTER_IGNORE
        _head.draw.connect(_draw_head)
        add_child(_head)
        resized.connect(_resize)
        visibility_changed.connect(_visibility)
        focus_exited.connect(cancel_drag)
    _visibility()
    _resize()

func _enter_tree() -> void:
    get_window().focus_exited.connect(cancel_drag)

func _exit_tree() -> void:
    get_window().focus_exited.disconnect(cancel_drag)
    cancel_drag()

func _notification(what: int) -> void:
    if what == NOTIFICATION_DRAG_BEGIN and is_visible_in_tree():
        var data: Variant = get_viewport().gui_get_drag_data()
        if data is Dictionary and data.get("kind") == "vault":
            _drag_bytes = _size_bytes(data)
    elif what == NOTIFICATION_DRAG_END:
        _drag_bytes = 0

func _size_bytes(value: Dictionary) -> int:
    return JSON.stringify(value, "", true, true).to_utf8_buffer().size()

func set_minimal(value: bool) -> void:
    if value == _minimal:
        return
    cancel_drag()
    _minimal = value
    _resize()
    _reveal_selection()

func dirty() -> bool:
    return not _unsaved.is_empty()

func export_edits() -> Array:
    var keys := _edits.keys()
    keys.sort()
    var output := []
    for key in keys:
        var edit: Dictionary = _edits[key].duplicate()
        var source := _clip(key)
        for field in ["fade_in", "fade_out", "curve"]:
            if edit.get(field) == source.get(field):
                edit.erase(field)
        output.append(edit)
    return output

func mark_saved() -> void:
    _saved = _edits.duplicate()
    _saved_strokes = _strokes.duplicate()
    _unsaved.clear()
    changed.emit()

func set_brush(model: RefCounted, fixture_ids: Array = [], blank := false) -> void:
    if _gesture == Gesture.PAINT:
        cancel_drag()
    _brush = model
    _vault = null
    _fixtures = fixture_ids.duplicate()
    _blank = blank

func bind_vault(vault: Control) -> void:
    set_brush(null)
    _vault = vault

func export_strokes() -> Array:
    var output := []
    for item in _strokes:
        output.append(item.stroke.duplicate(true))
    return output

func references_scene(id: String) -> bool:
    if id.is_empty():
        return false
    for item in _strokes:
        if item.stroke.payload.get("id") == id:
            return true
    for stack in [_undo, _redo]:
        for step in stack:
            if step.key != NONE and step.key.y < 0 and step.after.stroke.payload.get("id") == id:
                return true
    return false

func _dmx(row: int) -> bool:
    if row < 0 or row >= _tracks.size():
        return false
    var track: Dictionary = _tracks[row]
    return track.get("kind") == "dmx" and not track.get("is_folder", false) \
        and not track.get("is_audio_mod", false) and not str(track.get("id", "")).strip_edges().is_empty()

func _drop_row(point: Vector2) -> int:
    if not point.is_finite() or point.x < _gutter() or point.x >= size.x - 10 or point.y < HEADER or point.y >= size.y:
        return -1
    var row := _first + floori((point.y - HEADER) / _row_height())
    return row if _dmx(row) else -1

func _valid_payload(payload: Variant, at: Variant) -> bool:
    if not payload is Dictionary or not (at is float or at is int) or not is_finite(at) or at < 0:
        return false
    var duration: Variant = payload.get("duration")
    if not (duration is float or duration is int) or not is_finite(duration) \
            or duration < MIN_TRIM or duration > PROJECT_END - at:
        return false
    if payload.get("kind") == "brush":
        return payload.get("fixture_ids") is Array and not payload.get("id")
    if payload.get("kind") != "vault" or not payload.get("id") is String or payload.id.strip_edges().is_empty():
        return false
    return not is_instance_valid(_vault) or not _vault.model.scene(payload.id).is_empty()

func _can_drop_data(point: Vector2, data: Variant) -> bool:
    var row := _drop_row(point)
    if dragging or _strokes.size() >= MAX_STROKES or row < 0:
        return false
    var at := _time(point.x)
    if not _valid_payload(data, at) or data.kind != "vault":
        return false
    # Count the large, constant payload once per native drag. Only the track
    # and timestamp change while hovering. Replace the four bytes of JSON null.
    var bytes := _drag_bytes if _drag_bytes else _size_bytes(data)
    var envelope := _size_bytes({"track": _tracks[row].id, "start": at, "payload": null}) - 4
    return _bytes + envelope + bytes + int(not _strokes.is_empty()) <= MAX_BYTES

func _drop_data(point: Vector2, data: Variant) -> void:
    if _can_drop_data(point, data):
        insert_stroke({"track": _tracks[_drop_row(point)].id, "start": _time(point.x), "payload": data})

func insert_stroke(stroke: Dictionary) -> bool:
    if dragging or _strokes.size() >= MAX_STROKES or not stroke.get("track") is String \
            or not _valid_payload(stroke.get("payload"), stroke.get("start")):
        return false
    var row := _row_of(stroke.track)
    if not _dmx(row):
        return false
    var item := {"track": stroke.track, "start": stroke.start, "payload": stroke.payload.duplicate(true)}
    return _record_stroke(Vector2i(row, -1 - _strokes.size()), {}, item)

# A negative display index references the insertion order, never a project clip ID.
func _record_stroke(key: Vector2i, before: Dictionary, stroke: Dictionary) -> bool:
    var bytes := _size_bytes(stroke) + int(key.y < -1)
    if _bytes + bytes - before.get("bytes", 0) > MAX_BYTES:
        return false
    var timing := {"track": stroke.track, "clip": "", "start": stroke.start,
        "duration": stroke.payload.duration, "rate": 1.0}
    _record(key, before, {"stroke": stroke, "timing": timing, "bytes": bytes, "row": key.x})
    return true

func _apply_stroke(key: Vector2i, item: Dictionary) -> void:
    var index := -1 - key.y
    if index < _strokes.size():
        _bytes -= _strokes[index].bytes
    if item.is_empty():
        _strokes.pop_back()
    else:
        _bytes += item.bytes
        if index == _strokes.size():
            _strokes.append(item)
        else:
            _strokes[index] = item
    var saved: Dictionary = _saved_strokes[index] if index < _saved_strokes.size() else {}
    if item == saved:
        _unsaved.erase(index)
    else:
        _unsaved[index] = true

func selection() -> Dictionary:
    if _selected == NONE:
        return {}
    return _timing(_selected).duplicate()

func selection_name() -> String:
    return "" if _selected == NONE else _caption(_selected)

func selected_clips() -> Array:
    var rows := []
    for key in _marks:
        var row := _timing(key).duplicate()
        row.name = _caption(key)
        rows.append(row)
    return rows

func _caption(key: Vector2i) -> String:
    return str(_clip(key).get("name", "制作效果" if key.y < 0 else ""))

func set_rate(value: float) -> bool:
    if _selected.y < 0 or dragging or not is_finite(value) or value < 0.05 or value > 16.0:
        return false
    var before := _timing(_selected)
    var after := before.duplicate()
    after.rate = value
    return _commit(before, after)

func can_undo() -> bool:
    return not _undo.is_empty()

func can_redo() -> bool:
    return not _redo.is_empty()

func undo() -> void:
    cancel_drag()
    if can_undo():
        var step: Dictionary = _undo.pop_back()
        _redo.append(step)
        _apply(step.key, step.before, step.prior)

func redo() -> void:
    cancel_drag()
    if can_redo():
        var step: Dictionary = _redo.pop_back()
        _undo.append(step)
        _apply(step.key, step.after, step.key)

func _clip(key: Vector2i) -> Dictionary:
    if key.y < 0:
        return _strokes[-1 - key.y].stroke.payload
    return _tracks[key.x].clips[key.y]

func _original(key: Vector2i) -> Dictionary:
    var item := _clip(key)
    var result := {"track": _tracks[key.x].id, "clip": item.id, "start": float(item.start),
        "duration": float(item.duration), "rate": float(item.get("rate", 1.0))}
    for field in ["fade_in", "fade_out", "curve"]:
        if item.has(field):
            result[field] = item[field]
    return result

func _timing(key: Vector2i) -> Dictionary:
    if key == _selected and not _preview.is_empty(): return _preview
    if key.y < 0: return _strokes[-1 - key.y].timing
    return _edits[key] if _edits.has(key) else _original(key)

func _apply(key: Vector2i, value: Dictionary, target: Vector2i) -> void:
    _marks.clear()
    if key == NONE:
        for member in value:
            _apply_timing(member, value[member])
            _marks[member] = true
            target = member
    elif key.y < 0:
        _apply_stroke(key, value)
    else:
        _apply_timing(key, value)
    _selected = target
    if target != NONE:
        _marks[target] = true
    _reveal_selection()
    queue_redraw()
    changed.emit()
    selection_changed.emit()

func _apply_timing(key: Vector2i, value: Dictionary) -> void:
    var original := _original(key)
    var previous: Dictionary = _edits.get(key, original)
    if value == original:
        _edits.erase(key)
    else:
        _edits[key] = value
    if value == _saved.get(key, original):
        _unsaved.erase(key)
    else:
        _unsaved[key] = true
    if value.start != previous.start or value.duration != previous.duration:
        _lanes.erase(key.x)

func _select(key: Vector2i, toggle: bool) -> void:
    if not toggle or key.y < 0 or _selected.y < 0:
        _marks.clear()
    if _marks.erase(key):
        _selected = _marks.keys().back() if _marks else NONE
    else:
        _marks[key] = true
        _selected = key
    queue_redraw()
    selection_changed.emit()

func _row_of(track: String) -> int:
    if _rows_by_id.is_empty():
        for i in _tracks.size():
            var id: String = _tracks[i].id
            _rows_by_id[id] = -1 if _rows_by_id.has(id) else i
    return _rows_by_id.get(track, -1)

func _resolve(track: String, clip: String) -> Vector2i:
    if not _identities.has(track):
        var row := _row_of(track)
        if row < 0:
            return NONE
        var ids := {}
        var clips: Array = _tracks[row].clips
        for i in clips.size():
            var id: String = clips[i].id
            ids[id] = NONE if ids.has(id) else Vector2i(row, i)
        _identities[track] = ids
    return _identities[track].get(clip, NONE)

func _valid_edit(edit: Dictionary, old: Dictionary) -> bool:
    for field in ["start", "duration", "rate", "fade_in", "fade_out"]:
        if field in ["fade_in", "fade_out"] and not edit.has(field):
            continue
        var n: Variant = edit.get(field)
        if not (n is float or n is int) or not is_finite(n) or n < 0:
            return false
        if field in ["fade_in", "fade_out"] and n != old.get(field) and n > edit.duration * 0.5:
            return false
    return edit.duration >= MIN_TRIM and edit.start + edit.duration <= PROJECT_END \
        and edit.rate >= 0.05 and edit.rate <= 16.0 and edit.get("curve", "linear") in ["linear", "exp"]

func apply_sculpt(edits: Array) -> bool:
    if dragging or edits.is_empty() or edits.size() > 4096:
        return false
    var before := {}
    var after := {}
    var videos := {}
    var total := _edits.size()
    for edit in edits:
        if not edit is Dictionary or not edit.get("track") is String or not edit.get("clip") is String or not edit.clip:
            return false
        var key := _resolve(edit.track, edit.clip)
        if key == NONE or before.has(key):
            return false
        var old := _timing(key)
        if not edit.has_all(["start", "duration", "rate"]):
            return false
        var next := old.duplicate()
        for field in ["start", "duration", "rate", "fade_in", "fade_out", "curve"]:
            if edit.has(field):
                next[field] = edit[field]
        if not _valid_edit(next, _clip(key)):
            return false
        before[key] = old
        after[key] = next
        total += int(next != _original(key)) - int(_edits.has(key))
        if _tracks[key.x].kind == "video" and (next.start != old.start or next.duration != old.duration):
            videos[key.x] = true
    if before == after or total > 4096:
        return false
    for row in videos:
        var lane := []
        for i in _tracks[row].clips.size():
            var key := Vector2i(row, i)
            lane.append(after[key] if after.has(key) else _timing(key))
        lane.sort_custom(func(a, b): return a.start < b.start)
        for i in range(1, lane.size()):
            if lane[i - 1].start + lane[i - 1].duration > lane[i].start:
                return false
    _record(NONE, before, after)
    return true

func _commit(before: Dictionary, after: Dictionary) -> bool:
    if before == after or after.is_empty():
        return false
    if _selected.y < 0:
        var old := _strokes[-1 - _selected.y]
        var stroke: Dictionary = old.stroke.duplicate()
        stroke.start = after.start
        stroke.payload = stroke.payload.duplicate()
        stroke.payload.duration = after.duration
        if not _valid_payload(stroke.payload, stroke.start):
            return false
        return _record_stroke(_selected, old, stroke)
    var moved: bool = before.start != after.start or before.duration != after.duration
    if moved and _tracks[_selected.x].get("kind") == "video":
        for index in _visible_clips(_selected.x, after.start, after.start + after.duration):
            if index != _selected.y:
                return false
    for field in ["fade_in", "fade_out"]:
        if after.has(field) and after[field] != _clip(_selected).get(field):
            after[field] = minf(after[field], after.duration * 0.5)
    if not _valid_edit(after, _clip(_selected)) or (not _edits.has(_selected) and _edits.size() >= 4096):
        return false
    _record(_selected, before, after)
    return true

func _record(key: Vector2i, before: Dictionary, after: Dictionary) -> void:
    _undo.append({"key": key, "prior": _selected, "before": before, "after": after})
    if _undo.size() > HISTORY:
        _undo.pop_front()
    _redo.clear()
    _apply(key, after, key)

# Prefix maxima include long clips crossing the left edge.
func _index(row: int) -> Dictionary:
    if _lanes.has(row):
        return _lanes[row]
    var clips: Array = _tracks[row].get("clips", [])
    var order: Array[int] = []
    var starts := PackedFloat64Array()
    var ends := PackedFloat64Array()
    starts.resize(clips.size())
    ends.resize(clips.size())
    var ordered := true
    var previous := -INF
    for i in clips.size():
        var item: Dictionary = _edits.get(Vector2i(row, i), clips[i])
        var start := float(item.start)
        var duration := float(item.duration)
        if not is_finite(start) or not is_finite(duration) or start < 0 or duration <= 0:
            continue
        starts[i] = start
        ends[i] = start + duration
        if start < previous:
            ordered = false
        previous = start
        order.append(i)
    if not ordered:
        order.sort_custom(func(a, b): return starts[a] < starts[b] or (starts[a] == starts[b] and a < b))
    var prefix := PackedFloat64Array()
    var furthest := -INF
    for index in order:
        furthest = maxf(furthest, ends[index])
        prefix.append(furthest)
    var lane := {"order": order, "starts": starts, "ends": ends, "prefix": prefix}
    _lanes[row] = lane
    return lane

func _visible_clips(row: int, begin: float, end: float) -> PackedInt32Array:
    var lane := _index(row)
    var found := PackedInt32Array()
    var prefix: PackedFloat64Array = lane.prefix
    var start := prefix.bsearch(begin, false)
    var order: Array[int] = lane.order
    var starts: PackedFloat64Array = lane.starts
    var ends: PackedFloat64Array = lane.ends
    for pos in range(start, prefix.size()):
        var i := order[pos]
        if starts[i] >= end:
            break
        if ends[i] > begin:
            found.append(i)
    for i in _strokes.size():
        var entry := _strokes[i]
        if entry.row == row and entry.timing.start < end and entry.timing.start + entry.timing.duration > begin:
            found.append(-1 - i)
    return found

func _row_height() -> float:
    return maxf(1, size.y - HEADER) / _rows()

func _gutter() -> float:
    return 124.0 if _minimal else 166.0

func _width() -> float:
    return maxf(1, size.x - _gutter() - 10)

func _rows() -> int:
    return maxi(1, roundi((size.y - HEADER) / (42.0 if _minimal else 32.0)))

func _x(seconds: float) -> float:
    return _gutter() + (seconds - _left) * _width() / _span

func _time(x: float) -> float:
    return clampf(_left + (x - _gutter()) / _width() * _span, _origin, _origin + _length)

func clip_rect(row: int, index: int) -> Rect2:
    if row < 0 or row >= _tracks.size() or index < -_strokes.size() or index >= _tracks[row].clips.size():
        return Rect2()
    var key := Vector2i(row, index)
    var item: Dictionary = _timing(key) if index < 0 or key == _selected else _edits.get(key, _clip(key))
    var top := HEADER + (row - _first) * _row_height() + 3
    return Rect2(_x(item.start), top, maxf(1, item.duration * _width() / _span), _row_height() - 6)

func _resize() -> void:
    cancel_drag()
    _first = clampi(_first, 0, maxi(0, _tracks.size() - _rows()))
    _head.size = Vector2(1, size.y)
    _head.queue_redraw()
    _update_view(_left)

func _update_view(left: float) -> void:
    _left = clampf(left, _origin, maxf(_origin, _origin + _length - _span))
    _last_clock = -INF
    _position_head()
    queue_redraw()

func _reveal_selection() -> void:
    if _selected == NONE:
        return
    _first = clampi(_first, maxi(0, _selected.x - _rows() + 1), _selected.x)
    var item := _timing(_selected)
    if item.start + item.duration <= _left or item.start >= _left + _span:
        _update_view(item.start - _span * 0.15)

func _visibility() -> void:
    var active := is_visible_in_tree() and _host != null and "clock" in _host
    set_process(active)
    if not active:
        cancel_drag()
        return
    _position_head()

func _process(_delta: float) -> void:
    _position_head()

func _position_head() -> void:
    if not _host or not "clock" in _host or _host.clock == _last_clock:
        return
    _last_clock = _host.clock
    var at := _origin + _last_clock
    _head.visible = at >= _left and at <= _left + _span
    _head.position.x = roundf(_x(at))

func _draw_head() -> void:
    _head.draw_line(Vector2(0, 3), Vector2(0, size.y), Style.ORANGE, 1.5, true)
    _head.draw_colored_polygon(PackedVector2Array([Vector2(-5,0), Vector2(5,0),
        Vector2(5,5), Vector2(0,10), Vector2(-5,5)]), Style.ORANGE)

func _draw() -> void:
    if not _face: return
    draw_rect(Rect2(Vector2.ZERO, size), Style.IVORY)
    var gutter := _gutter()
    draw_rect(Rect2(0, 0, gutter, size.y), Color(Style.INK, 0.045))
    draw_rect(Rect2(0, 0, size.x, HEADER), Color(Style.INK, 0.06))
    var label := "%d 轨" % _tracks.size()
    if not _preview.is_empty():
        var edge: float = _preview.start
        if _gesture == Gesture.RIGHT:
            edge += _preview.duration
        label = TC.format_time(edge)
    draw_string(_face, Vector2(12, 19), label, 0, gutter - 18, 14, Style.INK)
    _draw_ruler()
    if _tracks.is_empty():
        draw_string(_face, Vector2(gutter, size.y * 0.56), "暂无轨道", 1, _width(), 16, Color(Style.INK, 0.6))
        return
    var last := mini(_tracks.size(), _first + _rows())
    for row in range(_first, last):
        _draw_lane(row)
    if _tracks.size() > _rows():
        var unit := (size.y - HEADER) / _tracks.size()
        var height := maxf(14, unit * _rows())
        var y := HEADER + (size.y - HEADER - height) * _first / (_tracks.size() - _rows())
        draw_rect(Rect2(size.x - 6, y, 4, height), Color(Style.INK, 0.4))

func _draw_ruler() -> void:
    var step := _span * (102.0 if _minimal else 88.0) / _width()
    for interval: float in Ruler.STEPS:
        if interval >= step:
            step = interval
            break
    for tick in range(ceili(_left / step), floori((_left + _span) / step) + 1):
        var t := tick * step
        var x := roundf(_x(t)) + 0.5
        draw_line(Vector2(x, HEADER - 5), Vector2(x, size.y), Color(Style.INK, 0.13))
        if x + 77 < size.x:
            var label := TC.format_time(t)
            if step >= 1.0:
                label = label.get_slice(".", 0)
            draw_string(_face, Vector2(x + 5, 18), label, 0, 78, 13, Color(Style.INK, 0.78))
    draw_line(Vector2(_gutter(), 0), Vector2(_gutter(), size.y), Color(Style.INK, 0.17))

func _draw_lane(row: int) -> void:
    var track: Dictionary = _tracks[row]
    var height := _row_height()
    var top := HEADER + (row - _first) * height
    var center := top + height * 0.5
    if row == _selected.x:
        draw_rect(Rect2(0, top, size.x, height), Color(Style.ORANGE, 0.08))
        draw_rect(Rect2(0, top, 3, height), Style.ORANGE)
    draw_line(Vector2(0, top), Vector2(size.x, top), Color(Style.INK, 0.10))
    var text := str(track.get("name", "")).strip_edges()
    if text.is_empty():
        text = str(track.get("kind", "轨道"))
    var left := 10 if _minimal else 39
    if not _minimal:
        draw_string(_face, Vector2(5, center + 4), "%02d" % (row + 1), 1, 31, 12, Color(Style.INK, 0.6))
    draw_string(_face, Vector2(left, center + 5), text, 0, _gutter() - left - 6, 14, Style.INK)
    _draw_strips(row, top + 3, height - 6)
    if _selected.x == row:
        _draw_clip(row, _selected.y, true)
    if _paint_row == row:
        var a := _time(_press.x)
        var rect := Rect2(_x(minf(a, _paint_end)), top + 3, maxf(1.0, absf(_x(a) - _x(_paint_end))), height - 6)
        draw_rect(rect, Color(Style.ORANGE, 0.35))
        draw_rect(rect, Style.ORANGE, false, 1.0)

# Merge touching one-pixel strips only on the canvas. Hit tests, marks and
# timings keep the complete source index, including coincident clips.
func _draw_strips(row: int, y: float, height: float) -> void:
    var lane := _index(row)
    var starts: PackedFloat64Array = lane.starts
    var ends: PackedFloat64Array = lane.ends
    var pixel := _span / _width()
    var first := -INF
    var last := -INF
    for i in _visible_clips(row, _left, _left + _span):
        var key := Vector2i(row, i)
        if key == _selected: continue
        var tiny := i >= 0 and ends[i] - starts[i] <= pixel and not _marks.has(key)
        if first != -INF and (not tiny or starts[i] > last):
            _painter.run(_x(first), _x(last), y, height, _gutter(), size.x - 10)
            first = -INF
        if tiny:
            if first == -INF: first = starts[i]
            last = starts[i] + pixel
        else:
            _draw_clip(row, i, false)
    if first != -INF:
        _painter.run(_x(first), _x(last), y, height, _gutter(), size.x - 10)


func _draw_clip(row: int, index: int, active: bool) -> void:
    var area := clip_rect(row, index)
    var rect := area.intersection(Rect2(_gutter(), HEADER, _width(), size.y - HEADER))
    if not rect.has_area(): return
    var key := Vector2i(row, index)
    var state := ClipPaint.State.NORMAL
    if active: state = ClipPaint.State.ACTIVE
    elif _marks.has(key): state = ClipPaint.State.MARKED
    elif index < 0 or _edits.has(key): state = ClipPaint.State.EDITED
    var source := _clip(key)
    var timing: Dictionary = _timing(key) if active or index < 0 else _edits.get(key, source)
    var title := _caption(key) if rect.size.x >= 34 else ""
    _painter.paint(area, rect, timing, source if index < 0 else timing, title, state, row % 2 == 1)

func _hit(p: Vector2) -> Vector2i:
    var row := _first + floori((p.y - HEADER) / _row_height())
    if p.y < HEADER or p.y >= size.y or p.x < _gutter() or p.x >= size.x - 10 or row >= _tracks.size():
        return NONE
    if _selected.x == row and clip_rect(row, _selected.y).has_point(p):
        return _selected
    var time := _time(p.x)
    var hits := _visible_clips(row, time - _span / _width(), time + 0.000001)
    for i in range(hits.size() - 1, -1, -1):
        if clip_rect(row, hits[i]).has_point(p):
            return Vector2i(row, hits[i])
    return NONE

func _zone(key: Vector2i, x: float) -> Gesture:
    if key == NONE:
        return Gesture.SEEK
    var rect := clip_rect(key.x, key.y)
    var handle := minf(7, rect.size.x * 0.25)
    if x - rect.position.x < handle:
        return Gesture.LEFT
    if rect.end.x - x <= handle:
        return Gesture.RIGHT
    return Gesture.MOVE

func _gui_input(event: InputEvent) -> void:
    if event is InputEventKey:
        if event.pressed and has_focus() and _key(event):
            accept_event()
        return
    if not event is InputEventMouse:
        return
    accept_event()
    if event is InputEventMouseMotion:
        _motion(event.position)
    elif event is InputEventMouseButton:
        if event.canceled:
            cancel_drag()
        elif event.button_index in [MOUSE_BUTTON_WHEEL_UP, MOUSE_BUTTON_WHEEL_DOWN]:
            if event.pressed and not dragging:
                _scroll(event)
        elif event.button_index in [MOUSE_BUTTON_LEFT, MOUSE_BUTTON_MIDDLE]:
            if event.pressed and not dragging:
                _begin(event)
            elif not event.pressed and dragging and (event.button_index == MOUSE_BUTTON_MIDDLE) == (_gesture == Gesture.PAN):
                _finish(event.position.x)

func _scroll(event: InputEventMouseButton) -> void:
    var direction := -1 if event.button_index == MOUSE_BUTTON_WHEEL_UP else 1
    if event.ctrl_pressed:
        var fraction := clampf((event.position.x - _gutter()) / _width(), 0, 1)
        var anchor := _left + fraction * _span
        _span = clampf(_span * pow(1.30, direction), minf(0.25, _length), _length)
        _update_view(anchor - fraction * _span)
    elif event.shift_pressed:
        _update_view(_left + direction * _span * 0.15)
    else:
        _first = clampi(_first + direction * maxi(1, roundi(event.factor * 2)), 0, maxi(0, _tracks.size() - _rows()))
        queue_redraw()

func _begin(event: InputEventMouseButton) -> void:
    grab_focus()
    _press = event.position
    if event.button_index == MOUSE_BUTTON_MIDDLE:
        _pan_start = _left
        _gesture = Gesture.PAN
    elif _press.x < _gutter() or _press.x >= size.x - 10:
        return
    else:
        var item := _hit(_press)
        _gesture = _zone(item, _press.x)
        if item != NONE:
            _select(item, event.is_command_or_control_pressed())
            if event.is_command_or_control_pressed():
                _gesture = Gesture.IDLE
                return
            _before = _timing(item)
            if event.double_click:
                _seek(_before.start)
        elif _minimal and _drop_row(_press) >= 0 and (_brush or (is_instance_valid(_vault) and (_vault.brush_enabled or event.alt_pressed))):
            _gesture = Gesture.PAINT
            _alt = event.alt_pressed
            _paint_row = _drop_row(_press)
            _paint_end = _time(_press.x)
        else:
            _last_seek_x = _press.x
            _seek(_time(_press.x))
    dragging = true

func _seek(seconds: float) -> void:
    _host.seek_to(clampf(seconds - _origin, 0, _length))
    _position_head()

func _motion(p: Vector2) -> void:
    if dragging:
        _slide(p.x)
        return
    match _zone(_hit(p), p.x):
        Gesture.LEFT, Gesture.RIGHT: mouse_default_cursor_shape = CURSOR_HSIZE
        Gesture.MOVE: mouse_default_cursor_shape = CURSOR_DRAG
        _: mouse_default_cursor_shape = CURSOR_ARROW

func _slide(x: float) -> void:
    var delta := (x - _press.x) * _span / _width()
    if _gesture == Gesture.PAINT:
        _paint_end = _time(x)
        queue_redraw()
        return
    if _gesture == Gesture.SEEK:
        if _last_seek_x != x:
            _last_seek_x = x
            _seek(_time(x))
        return
    if _gesture == Gesture.PAN:
        _update_view(_pan_start - delta)
        return
    if absf(x - _press.x) < 2.0:
        if not _preview.is_empty():
            _preview = {}
            timing_previewed.emit(_before.start, _before.duration)
            queue_redraw()
        return
    var start: float = _before.start
    var duration: float = _before.duration
    var end := start + duration
    var least := minf(MIN_TRIM, duration)
    var last := minf(PROJECT_END, maxf(_origin + _length, end))
    match _gesture:
        Gesture.MOVE: start = clampf(start + delta, 0.0, last - duration)
        Gesture.LEFT:
            start = clampf(start + delta, 0.0, end - least)
            duration = maxf(least, end - start)
        Gesture.RIGHT: duration = clampf(duration + delta, least, last - start)
    if _preview.is_empty(): _preview = _before.duplicate()
    elif _preview.start == start and _preview.duration == duration: return
    _preview.start = start
    _preview.duration = duration
    timing_previewed.emit(start, duration)
    queue_redraw()

func _finish(x: float) -> void:
    _slide(x)
    if _gesture == Gesture.PAINT:
        var a := _time(_press.x)
        var track: Dictionary = _tracks[_paint_row]
        cancel_drag()
        if absf(x - _press.x) < 2:
            _seek(a)
        elif is_instance_valid(_vault):
            insert_stroke(_vault.make_stroke(track, a, _paint_end, _alt))
        elif _brush:
            insert_stroke(_brush.stroke(track, a, _paint_end, _fixtures, _blank or _alt))
        return
    var after := _preview
    var before := _before
    _preview = {}
    cancel_drag()
    if not _commit(before, after) and not after.is_empty():
        timing_previewed.emit(before.start, before.duration)

func cancel_drag() -> void:
    dragging = false
    _paint_row = -1
    _gesture = Gesture.IDLE
    if not _preview.is_empty(): timing_previewed.emit(_before.start, _before.duration)
    _preview = {}
    _before = {}
    mouse_default_cursor_shape = CURSOR_ARROW
    queue_redraw()

func _key(event: InputEventKey) -> bool:
    if event.alt_pressed:
        return false
    if event.keycode == KEY_ESCAPE and dragging:
        cancel_drag()
        return true
    if event.is_command_or_control_pressed() and event.keycode in [KEY_Z, KEY_Y]:
        if not event.echo:
            if event.shift_pressed or event.keycode == KEY_Y:
                redo()
            else:
                undo()
        return true
    if not dragging and not event.is_command_or_control_pressed() and event.keycode in [KEY_LEFT, KEY_RIGHT]:
        var step := 0.1 if event.shift_pressed else 1.0
        _seek(_origin + _host.clock + (step if event.keycode == KEY_RIGHT else -step))
        return true
    return false

func _get_tooltip(at_position: Vector2) -> String:
    if dragging: return ""
    if at_position.x < _gutter() and at_position.y >= HEADER:
        var row := _first + floori((at_position.y - HEADER) / _row_height())
        if row < _tracks.size():
            return str(_tracks[row].get("name", ""))
    var key := _hit(at_position)
    if key == NONE: return ""
    var item := _timing(key)
    return ClipPaint.tooltip(_tracks[key.x].name, _caption(key), item, _clip(key) if key.y < 0 else item)
