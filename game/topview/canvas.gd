extends Control
## Paper, grid and equipment are cached by CanvasItem. A separate, clipped
## gesture layer updates the handle or marquee without repainting the rig.
const Plan := preload("res://topview/plan.gd")
const Geometry := preload("res://topview/geometry.gd")
const Style := preload("res://hud/style.gd")
const INK := Style.INK
const ACCENT := Style.ORANGE
const PAPER := Style.IVORY
const SLOP := 4.0
const HIT := 10.0
const BAND := 9.0
const LIMIT := 6400
const BATCH_HALF := 1.75
const BATCH_SELECTED_HALF := 2.5
const SELECTED_EXTRA := 1.5
const DRAFT_STROKE := 1.7
var _wings := [ACCENT, Style.COPPER.darkened(0.28), INK.lightened(0.28), ACCENT.darkened(0.32)]

signal picked(ids: PackedInt32Array, add: bool, toggle: bool)
signal focus_requested(id: int)
signal moved(delta: Vector2)
signal placed(poses: PackedVector2Array)
signal view_changed
signal pointed(world: Vector2, id: int)

var plan: Plan
var backdrop: Control
var zoom := 1.0
var offset := Vector2.ZERO
var tool := "box"
var snap := false
var wings := 0
var shape := "line"
var count := 8
var rows := 2
var sides := 5
var sweep := 180.0
var primary := -1
var hover := -1
var _overlay := Control.new()
var dimensions_active := false
var dimension_bounds := Rect2():
    set(value):
        dimension_bounds = value
        _overlay.queue_redraw()
var _old_size := Vector2.ZERO
var _gesture := ""
var _start := Vector2.ZERO
var _pointer := Vector2.ZERO
var _trail := PackedVector2Array()
var _dragged := false
var _button := 0
var _add := false
var _toggle := false
var _hit := -1
var _last_click := -1
var _batches: Array[PackedVector2Array] = []
var _coverage := Rect2()
var _batch_zoom := 1.0
var _batch_origin := Vector2.ZERO


func setup(model: Plan, image: Control) -> void:
    plan = model
    backdrop = image
    name = "Drawing"
    focus_mode = FOCUS_CLICK
    mouse_filter = MOUSE_FILTER_STOP
    mouse_force_pass_scroll_events = false
    mouse_default_cursor_shape = CURSOR_CROSS
    clip_contents = true
    _overlay.mouse_filter = MOUSE_FILTER_IGNORE
    add_child(_overlay)
    _overlay.set_anchors_and_offsets_preset(PRESET_FULL_RECT)
    _overlay.draw.connect(_paint_tool)
    resized.connect(_resize)
    mouse_exited.connect(_leave)
    get_window().focus_exited.connect(cancel)
    visibility_changed.connect(_leave)


func _resize() -> void:
    if _old_size != Vector2.ZERO:
        offset += (size - _old_size) * 0.5
    _old_size = size
    cancel()
    refresh()


func screen(world: Vector2) -> Vector2:
    return world * zoom + offset


func world(pixel: Vector2) -> Vector2:
    return (pixel - offset) / zoom


func fit(selection := false) -> void:
    var bounds := plan.selected_bounds() if selection else plan.spatial.bounds
    var extent := bounds.size.max(Vector2(1.5, 1.5))
    var ratios := (size - Vector2(88, 80)).max(Vector2.ONE) / extent
    zoom = clampf(minf(ratios.x, ratios.y), 0.001, 400.0)
    offset = size * 0.5 - bounds.get_center() * zoom
    refresh()


func zoom_at(pixel: Vector2, factor: float) -> void:
    var anchor := world(pixel)
    zoom = clampf(zoom * factor, 0.001, 4000.0)
    offset = pixel - anchor * zoom
    refresh()


func reveal(id: int, center := false) -> void:
    if id >= 0 and (center or not Rect2(Vector2.ZERO, size).grow(-32).has_point(screen(plan.points[id]))):
        offset = size * 0.5 - plan.points[id] * zoom
        refresh()
    _overlay.queue_redraw()


func refresh() -> void:
    queue_redraw()
    _overlay.queue_redraw()
    view_changed.emit()


func invalidate() -> void:
    _batches.clear()
    refresh()


func step() -> float:
    var approx := 90.0 / zoom
    var unit := pow(10.0, floorf(log(approx) / log(10.0)))
    var ratio := approx / unit
    return unit * (1.0 if ratio < 1.6 else 2.0 if ratio < 3.5 else 5.0 if ratio < 7.5 else 10.0)


func _grid() -> void:
    var metres := step()
    var pitch := metres * zoom
    var grid := PackedVector2Array()
    var font := get_theme_default_font()
    for axis in 2:
        var start := fposmod(offset[axis], pitch)
        for i in ceili((size[axis] - start) / pitch):
            var n := start + i * pitch
            var a := Vector2(n, 0) if axis == 0 else Vector2(0, n)
            var b := a + (Vector2(0, size.y) if axis == 0 else Vector2(size.x, 0))
            grid.append(a)
            grid.append(b)
            if absf(n - offset[axis]) < 0.01:
                draw_line(a, b, Color(INK, 0.20), 1.0)
            if n > 34 and (axis == 0 or n < size.y - 36):
                var value := roundf((n - offset[axis]) / pitch) * metres
                draw_string(font, a + Vector2(5, 15 if axis == 0 else -4),
                    String.num(value, 4).trim_suffix(".0"), 0, pitch - 6, 12, Color(INK, 0.60))
    if not grid.is_empty():
        draw_multiline(grid, Color(INK, 0.085), 1.0)
    var bar := Vector2(18, size.y - 18)
    draw_rect(Rect2(bar - Vector2(8, 20), Vector2(pitch + 16, 30)), Color(PAPER, 0.87))
    draw_line(bar, bar + Vector2(pitch, 0), INK, 1.5)
    for tick in [0.0, pitch]:
        draw_line(bar + Vector2(tick, -3), bar + Vector2(tick, 3), INK, 1.5)
    draw_string(font, bar + Vector2(0, -5), "%s m" % String.num(metres, 4).trim_suffix(".0"), 1, pitch, 12, INK)


func _draw() -> void:
    if not plan:
        return
    draw_rect(Rect2(Vector2.ZERO, size), PAPER)
    backdrop.paint(self, zoom, offset)
    _grid()
    if plan.matches.is_empty():
        var title := "没有匹配的设备" if not plan.points.is_empty() else "暂无设备"
        draw_string(get_theme_default_font(), Vector2(0, size.y * 0.5), title, 1, size.x, 17, INK)
        return
    var area := Rect2(world(Vector2.ZERO), size / zoom).grow(10 / zoom)
    var ratio := zoom / _batch_zoom
    if not _batches.is_empty() and ratio > 0.8 and ratio < 1.25 and _coverage.encloses(area):
        _draw_batches()
    else:
        _batches.clear()
        _coverage = area.grow(0.15 * area.size.y)
        var ids := plan.spatial.sample(_coverage, LIMIT)
        if ids.size() > 520:
            _batch(ids)
            _draw_batches()
        else:
            _detail(ids)
    draw_rect(Rect2(Vector2.ZERO, size), Color(INK, 0.12), false, 2.0)


func _batch(ids: PackedInt32Array) -> void:
    # Overscan absorbs short pans. Reuse whole drawing commands for nearby
    # scales and rebuild only when symbol size would visibly drift.
    _batch_zoom = zoom
    _batch_origin = offset
    for i in 7:
        _batches.append(PackedVector2Array())
    var delta := Vector2(BATCH_HALF, 0)
    for id in ids:
        var pos := screen(plan.points[id])
        var order: int = plan.rank.get(id, 0)
        var group := 0
        if order:
            group = 3 + (Geometry.wing(order - 1, plan.selected.size(), wings) % 4 if wings else 0)
        elif id >= plan.base.size():
            group = 2
        elif plan.index.rows[id].kind != "jet":
            group = 1
        _batches[group].append(pos - delta)
        _batches[group].append(pos + delta)


func _draw_batches() -> void:
    var ratio := zoom / _batch_zoom
    draw_set_transform(offset - _batch_origin * ratio, 0, Vector2.ONE * ratio)
    var colors := [Color(INK, 0.66), Style.COPPER.darkened(0.19), INK.lightened(0.53)]
    colors.append_array(_wings)
    for i in _batches.size():
        if not _batches[i].is_empty():
            var half := BATCH_SELECTED_HALF if i >= 3 else BATCH_HALF
            draw_multiline(_batches[i], colors[i], 2.0 * half / ratio)
    draw_set_transform(Vector2.ZERO)


func _detail_radius() -> float:
    return clampf(zoom * 0.095, 3.5, 7.0)


func _detail(ids: PackedInt32Array) -> void:
    var radius := _detail_radius()
    var labels := PackedInt32Array()
    var occupied := {}
    for id in ids:
        var pos := screen(plan.points[id])
        var order: int = plan.rank.get(id, 0)
        var kind := plan.family(id)
        var tint := INK if kind == "jet" else Style.COPPER.darkened(0.26)
        if order:
            tint = _wings[Geometry.wing(order - 1, plan.selected.size(), wings) % 4] if wings else ACCENT
        var r := radius + (SELECTED_EXTRA if order else 0.0)
        if kind == "jet":
            draw_circle(pos, r, tint, true, -1, true)
            draw_circle(pos, r * 0.42, PAPER, true, -1, true)
        elif kind == "lift":
            draw_colored_polygon(PackedVector2Array([pos + Vector2.UP * r, pos + Vector2.RIGHT * r,
                pos + Vector2.DOWN * r, pos + Vector2.LEFT * r]), tint)
        else:
            draw_rect(Rect2(pos - Vector2.ONE * r, Vector2.ONE * r * 2), tint, kind != "draft",
                -1.0 if kind != "draft" else DRAFT_STROKE)
        var cell := Vector2i((pos / Vector2(32, 19)).floor())
        occupied[cell] = -1 if occupied.has(cell) else id
        if order or ids.size() <= 42:
            labels.append(id)
    _labels(labels, occupied, radius)


func _labels(ids: PackedInt32Array, occupied: Dictionary, radius: float) -> void:
    var font := get_theme_default_font()
    var cell := Vector2(32, 19)
    var stride := maxi(1, ceili(ids.size() / 56.0))
    for i in range(0, ids.size(), stride):
        var id := ids[i]
        var tag := str(plan.rank[id]) if plan.rank.has(id) else plan.label(id)
        var width := minf(115, font.get_string_size(tag, 0, -1, 13).x + 2)
        var pos := screen(plan.points[id]) + Vector2(radius + 7, 0)
        if pos.x < 0 or pos.x + width > size.x or pos.y < 26 or pos.y > size.y - 24:
            continue
        var first := Vector2i((pos / cell).floor())
        var last := Vector2i(((pos + Vector2(width, 0)) / cell).floor())
        var own := Vector2i((screen(plan.points[id]) / cell).floor())
        var free := true
        for x in range(first.x, last.x + 1):
            if occupied.has(Vector2i(x, first.y)) and (x != own.x or occupied[own] != id):
                free = false
                break
        if free:
            for x in range(first.x, last.x + 1):
                occupied[Vector2i(x, first.y)] = -1
            draw_string(font, pos + Vector2(0, 4), tag, 0, width, 13, INK)


func _leave() -> void:
    hover = -1
    cancel()


func cancel() -> bool:
    var busy := not _gesture.is_empty()
    _gesture = ""
    _button = 0
    _trail.clear()
    _overlay.queue_redraw()
    return busy


func _gui_input(event: InputEvent) -> void:
    if event is InputEventMouseMotion:
        _motion(event.position)
        accept_event()
    elif event is InputEventMouseButton:
        if event.canceled:
            cancel()
        elif event.pressed:
            _begin(event)
        elif event.button_index == _button:
            _finish(event.position)
        accept_event()
    elif event is InputEventMagnifyGesture:
        zoom_at(event.position, event.factor)
        accept_event()
    elif event is InputEventPanGesture:
        offset -= event.delta * 12.0
        refresh()
        accept_event()


func _begin(event: InputEventMouseButton) -> void:
    var key := event.button_index
    grab_focus()
    if key in [MOUSE_BUTTON_WHEEL_DOWN, MOUSE_BUTTON_WHEEL_UP]:
        if _gesture.is_empty():
            var direction := 1 if key == MOUSE_BUTTON_WHEEL_UP else -1
            zoom_at(event.position, pow(1.19, direction * (event.factor if event.factor > 0 else 1.0)))
        return
    if key not in [MOUSE_BUTTON_LEFT, MOUSE_BUTTON_RIGHT, MOUSE_BUTTON_MIDDLE]:
        return
    if key == MOUSE_BUTTON_RIGHT and (cancel() or backdrop.active()):
        backdrop.cancel()
        return
    if key == MOUSE_BUTTON_LEFT and backdrop.active():
        backdrop.pick(world(event.position))
        return
    _add = event.shift_pressed
    _toggle = event.ctrl_pressed or event.meta_pressed
    _start = event.position
    _pointer = _start
    _dragged = false
    _hit = plan.spatial.nearest(world(_start), HIT / zoom, _last_click)
    if event.double_click and key == MOUSE_BUTTON_LEFT and tool != "layout":
        var chosen := _last_click if _last_click >= 0 and _last_click < plan.points.size() \
            and screen(plan.points[_last_click]).distance_to(_start) <= HIT else _hit
        if chosen >= 0:
            focus_requested.emit(chosen)
        return
    _button = key
    _gesture = tool if key == MOUSE_BUTTON_LEFT else "pan"
    if _gesture == "move" and not plan.rank.has(_hit):
        _gesture = "box"
    _trail = PackedVector2Array([_start])
    _overlay.queue_redraw()


func _motion(pixel: Vector2) -> void:
    if not Rect2(Vector2.ZERO, size).has_point(pixel):
        _leave()
        return
    if _gesture == "pan":
        offset += pixel - _pointer
        refresh()
    elif _gesture.is_empty():
        var next := plan.spatial.nearest(world(pixel), HIT / zoom)
        if hover != next:
            hover = next
            _overlay.queue_redraw()
    else:
        if _start.distance_squared_to(pixel) >= SLOP * SLOP:
            _dragged = true
        if (_gesture == "lasso" or (_gesture == "layout" and shape == "polyline")) \
                and pixel.distance_squared_to(_trail[-1]) >= 16.0 and _trail.size() < 1024:
            _trail.append(pixel)
        _overlay.queue_redraw()
    _pointer = pixel
    pointed.emit(world(pixel), hover if _gesture.is_empty() else -1)


func _target(pixel: Vector2) -> Vector2:
    var p := world(pixel)
    return p.snappedf(step() * 0.2) if snap else p


func _move_delta() -> Vector2:
    var delta := world(_pointer) - world(_start)
    if snap:
        var anchor := plan.points[_hit]
        return (anchor + delta).snappedf(step() * 0.2) - anchor
    return delta


func _placement() -> PackedVector2Array:
    var path := PackedVector2Array()
    for pixel in _trail:
        path.append(_target(pixel))
    path.append(_target(_pointer))
    return Geometry.layout(shape, path, count if plan.selected.is_empty() else plan.selected.size(), rows, sweep, sides)


func selects_pivot(id: int) -> bool:
    return dimensions_active and plan.rank.has(id) and not plan.hidden_selection()


func _finish(pixel: Vector2) -> void:
    if not Rect2(Vector2.ZERO, size).has_point(pixel) or _gesture == "pan":
        cancel()
        return
    _pointer = pixel
    if not _dragged and _start.distance_to(pixel) < SLOP:
        if _gesture == "layout":
            if count == 1 and plan.selected.is_empty():
                placed.emit(PackedVector2Array([_target(pixel)]))
        else:
            _last_click = _hit
            var ids := PackedInt32Array([_hit]) if _hit >= 0 else PackedInt32Array()
            picked.emit(ids, _add or selects_pivot(_hit), _toggle)
    elif _gesture == "move":
        moved.emit(_move_delta())
    elif _gesture == "layout":
        placed.emit(_placement())
    elif _gesture != "lasso" or _trail.size() >= 3:
        picked.emit(_hits(), _add, _toggle)
    cancel()


func _hits() -> PackedInt32Array:
    if _gesture == "box":
        return _box_hits()
    var path := PackedVector2Array()
    var bounds := Rect2(world(_start), Vector2.ZERO)
    for p in _trail:
        path.append(world(p))
        bounds = bounds.expand(path[-1])
    path.append(world(_pointer))
    bounds = bounds.expand(path[-1])
    var width := BAND / zoom
    if _gesture in ["ring", "spiral"]:
        bounds = Rect2(path[0], Vector2.ZERO).grow(path[0].distance_to(path[-1]))
    return Geometry.select(plan.points, plan.spatial.query(bounds.grow(width)), _gesture, path, width)


func _symbol_half(selected: bool, draft: bool) -> Vector2:
    # Cached line segments scale in X. Their screen-space stroke is fixed.
    if not _batches.is_empty():
        return Vector2(BATCH_HALF * zoom / _batch_zoom, BATCH_SELECTED_HALF if selected else BATCH_HALF)
    var r := _detail_radius() + (SELECTED_EXTRA if selected else 0.0)
    return Vector2.ONE * (r + (DRAFT_STROKE * 0.5 if draft else 0.0))


func _crossing() -> bool:
    return _pointer.x < _start.x


func _box_hits() -> PackedInt32Array:
    var crossing := _crossing()
    var box := Rect2(_start, _pointer - _start).abs()
    var reach := _symbol_half(true, true)
    # Never hit-test the display sample. Pad the spatial query for symbols
    # whose centers lie just outside, including at large pan offsets.
    var padding := reach + Vector2.ONE + offset.abs() * Plan.Spatial.FLOAT32_EPSILON * 2.0
    var area := Rect2(world(box.position - padding), (box.size + 2.0 * padding) / zoom)
    var candidates := plan.spatial.query(area)
    var rig := plan.spatial.bounds
    var extent := Rect2(screen(rig.position) - reach, rig.size * zoom + 2.0 * reach)
    if box.encloses(extent):
        return Geometry.order(plan.points, candidates, "rows")
    var hits := PackedInt32Array()
    for id in candidates:
        var half := _symbol_half(plan.rank.has(id), id >= plan.base.size())
        var symbol := Rect2(screen(plan.points[id]) - half, half * 2.0)
        var hit := box.intersects(symbol, true) if crossing else box.encloses(symbol)
        if hit:
            hits.append(id)
    return Geometry.order(plan.points, hits, "rows")


func _box_label() -> String:
    var metres := (_pointer - _start).abs() / zoom
    var digits := 4 if zoom > 1000.0 else 3 if zoom > 100.0 else 2
    return "%s  %s × %s m" % ["交叉" if _crossing() else "全包含",
        String.num(metres.x, digits), String.num(metres.y, digits)]


func _paint_box(fill: Color) -> void:
    var box := Rect2(_start, _pointer - _start).abs()
    _overlay.draw_rect(box, fill)
    if _crossing():
        var corners := PackedVector2Array([box.position, Vector2(box.end.x, box.position.y),
            box.end, Vector2(box.position.x, box.end.y), box.position])
        for i in 4:
            if corners[i] != corners[i + 1]:
                _overlay.draw_dashed_line(corners[i], corners[i + 1], INK, 3.5, 7.0)
                _overlay.draw_dashed_line(corners[i], corners[i + 1], ACCENT, 2.0, 7.0)
    else:
        _overlay.draw_rect(box, INK, false, 3.5)
        _overlay.draw_rect(box, ACCENT, false, 2.0)
    var font := get_theme_default_font()
    var text := _box_label()
    var label_size := font.get_string_size(text, 0, -1, 13).ceil() + Vector2(16, 8)
    var pos := _pointer + Vector2(14, 14)
    if pos.x + label_size.x > size.x:
        pos.x = _pointer.x - label_size.x - 14
    if pos.y + label_size.y > size.y:
        pos.y = _pointer.y - label_size.y - 14
    pos = pos.max(Vector2.ZERO).round()
    _overlay.draw_rect(Rect2(pos, label_size), PAPER)
    _overlay.draw_string(font, pos + Vector2(8, 4 + font.get_ascent(13)), text, 0, -1, 13, INK)


func _marker(id: int, tint: Color, radius: float) -> void:
    if id < 0 or id >= plan.points.size():
        return
    var p := screen(plan.points[id])
    _overlay.draw_circle(p, radius, PAPER, false, 4.5, true)
    _overlay.draw_circle(p, radius, tint, false, 2.0, true)


func _dimension_lines() -> void:
    var box := Rect2(screen(dimension_bounds.position), dimension_bounds.size * zoom)
    var font := get_theme_default_font()
    for axis in 2:
        var length := box.size[axis]
        if length < 16 or box.position[axis] < 0 or box.end[axis] > size[axis]:
            continue
        var along := Vector2.RIGHT if axis == 0 else Vector2.DOWN
        var normal := Vector2.DOWN if axis == 0 else Vector2.RIGHT
        var start := box.position - normal * 24
        if start[1 - axis] < 14:
            start = box.position + normal * (box.size[1 - axis] + 24)
        if start[1 - axis] > size[1 - axis] - 14:
            continue
        var end := start + length * along
        _overlay.draw_line(start, end, ACCENT, 1.5)
        for tip in [start, end]:
            _overlay.draw_line(tip - 5 * normal, tip + 5 * normal, ACCENT, 2)
        var text := String.num(dimension_bounds.size[axis], 4) + " m"
        var extent := font.get_string_size(text, 0, -1, 13).ceil() + Vector2(10, 4)
        if length < extent[axis] + 12:
            continue
        var pos := ((start + end - extent) * 0.5).round()
        pos.x = clampf(pos.x, 2, maxf(2, size.x - extent.x - 2))
        _overlay.draw_rect(Rect2(pos, extent), PAPER)
        _overlay.draw_string(font, pos + Vector2(5, 2 + font.get_ascent(13)), text, 0, -1, 13, INK)


func _paint_tool() -> void:
    if not plan:
        return
    if dimensions_active and _gesture.is_empty() and dimension_bounds.size != Vector2.ZERO:
        _dimension_lines()
    _marker(primary, ACCENT, 11)
    if _gesture.is_empty():
        _marker(hover, INK, 9)
        if not plan.query.is_empty() and plan.current() != primary:
            _marker(plan.current(), Style.COPPER.darkened(0.27), 13)
        return
    if not _dragged:
        return
    var a := _start
    var b := _pointer
    var fill := Color(ACCENT, 0.19)
    var radius := a.distance_to(b)
    match _gesture:
        "box":
            _paint_box(fill)
        "line":
            _overlay.draw_line(a, b, fill, 2 * BAND, true)
            _overlay.draw_line(a, b, ACCENT, 2, true)
        "lasso":
            var outline := _trail.duplicate()
            outline.append(b)
            outline.append(a)
            _overlay.draw_polyline(outline, INK, 3.5, true)
            _overlay.draw_polyline(outline, ACCENT, 2, true)
        "ring", "spiral":
            if radius > 0:
                _overlay.draw_circle(a, radius, fill, _gesture == "spiral", -1.0 if _gesture == "spiral" else 2 * BAND, true)
                _overlay.draw_circle(a, radius, ACCENT, false, 2, true)
                _overlay.draw_line(a, b, INK, 1.0, true)
                if _gesture == "spiral":
                    var turns := PackedVector2Array()
                    for i in 129:
                        turns.append(a + Vector2.RIGHT.rotated(TAU * i / 64.0) * radius * i / 128.0)
                    _overlay.draw_polyline(turns, ACCENT, 1.5, true)
        "layout", "move":
            _preview()


func _preview() -> void:
    var poses := PackedVector2Array()
    var stride := maxi(1, ceili(plan.selected.size() / 720.0))
    if _gesture == "move":
        var delta := _move_delta()
        for i in range(0, plan.selected.size(), stride):
            poses.append(plan.points[plan.selected[i]] + delta)
        stride = 1
    else:
        poses = _placement()
        stride = maxi(1, ceili(poses.size() / 720.0))
    for i in range(0, poses.size(), stride):
        var p := screen(poses[i])
        _overlay.draw_circle(p, 5, PAPER, true, -1, true)
        _overlay.draw_circle(p, 5, ACCENT, false, 2.5, true)
