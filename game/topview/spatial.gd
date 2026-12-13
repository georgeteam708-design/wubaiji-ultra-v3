extends RefCounted
## Screen-independent index for the visible probe rows. Rebuild only when
## their XZ positions or filter change. Queries include all four edges.

const TARGET_PER_CELL := 8.0
const MAX_AXIS := 4096
const FLOAT32_EPSILON := 1.0 / (1 << 23)

var bounds := Rect2()
var _points := PackedVector2Array()
var _low := Vector2.ZERO
var _high := Vector2.ZERO
var _columns := 1
var _rows := 1
var _scale := Vector2.ONE
var _keys := PackedInt64Array()
var _ordered := PackedInt32Array()
var _rank := PackedInt32Array()


func build(points: PackedVector2Array, ids: PackedInt32Array) -> void:
    _points = points
    bounds = Rect2()
    _low = Vector2.INF
    _high = -Vector2.INF
    _keys.clear()
    _ordered.clear()
    _rank.resize(0 if ids.is_empty() else points.size())
    _rank.fill(-1)
    for id in ids:
        if id < 0 or id >= points.size() or _rank[id] >= 0:
            continue
        var point := points[id]
        if point.is_finite():
            _rank[id] = _ordered.size()
            _low = _low.min(point)
            _high = _high.max(point)
            _ordered.append(id)
    if _ordered.is_empty():
        return
    bounds = Rect2(_low, _high - _low)
    # Rect2 stores position and size as float32. If subtracting a negative
    # origin rounded down, the fitted view must still contain the last row.
    if bounds.end.x < _high.x:
        bounds.size.x *= 1.0 + FLOAT32_EPSILON
    if bounds.end.y < _high.y:
        bounds.size.y *= 1.0 + FLOAT32_EPSILON
    var cells := maxf(1.0, _ordered.size() / TARGET_PER_CELL)
    var ratio := bounds.size.x / maxf(0.000001, bounds.size.y)
    _columns = clampi(ceili(sqrt(cells * ratio)), 1, mini(MAX_AXIS, ceili(cells)))
    _rows = clampi(ceili(cells / _columns), 1, MAX_AXIS)
    _scale = Vector2(_columns, _rows) / bounds.size.max(Vector2.ONE * 0.000001)
    # High bits contain the row-major tile, low bits the original probe id.
    # Sort once in native code; no dictionaries or nodes per device or tile.
    _keys.resize(_ordered.size())
    for i in _ordered.size():
        var id := _ordered[i]
        var cell := _cell(points[id])
        _keys[i] = ((cell.y * _columns + cell.x) << 32) | id
    _keys.sort()
    for i in _keys.size():
        _ordered[i] = _keys[i] & 0xFFFFFFFF
        _rank[_ordered[i]] = i


func _cell(point: Vector2) -> Vector2i:
    var grid := (point - _low) * _scale
    return Vector2i(clampi(int(grid.x), 0, _columns - 1), clampi(int(grid.y), 0, _rows - 1))


func query(rect: Rect2) -> PackedInt32Array:
    var a := rect.position
    var b := rect.end
    return _between(a.min(b), a.max(b))


func contains(id: int) -> bool:
    return id >= 0 and id < _rank.size() and _rank[id] >= 0


func _between(low: Vector2, high: Vector2) -> PackedInt32Array:
    var hits := PackedInt32Array()
    if _ordered.is_empty() or low.x > _high.x or low.y > _high.y or high.x < _low.x or high.y < _low.y:
        return hits
    if low.x <= _low.x and low.y <= _low.y and high.x >= _high.x and high.y >= _high.y:
        return _ordered.duplicate()
    var first := _cell(low.max(_low))
    var last := _cell(high.min(_high))
    if low.x <= _low.x and high.x >= _high.x and first.y < last.y:
        # A long vertical rig may occupy thousands of rows but a single
        # column. Copy its entire interior as one contiguous slice.
        _span(hits, first.y * _columns, (last.y + 1) * _columns,
            _columns if low.y > _low.y else 0, _columns if high.y < _high.y else 0, low, high)
        return hits
    for y in range(first.y, last.y + 1):
        var left := y * _columns + first.x
        var right := y * _columns + last.x + 1
        var cut_y := (y == first.y and low.y > _low.y) or (y == last.y and high.y < _high.y)
        _span(hits, left, right, right - left if cut_y else int(low.x > _low.x), int(high.x < _high.x), low, high)
    return hits


func _span(hits: PackedInt32Array, left: int, right: int, trim_left: int, trim_right: int,
        low: Vector2, high: Vector2) -> void:
    var start := _keys.bsearch(left << 32)
    var end := _keys.bsearch(right << 32)
    if start == end:
        return
    if trim_left + trim_right >= right - left:
        _filter(hits, start, end, low, high)
        return
    # All interior tiles are fully inside, so only inspect the perimeter.
    var inner := _keys.bsearch((left + trim_left) << 32) if trim_left else start
    var outer := _keys.bsearch((right - trim_right) << 32) if trim_right else end
    _filter(hits, start, inner, low, high)
    hits.append_array(_ordered.slice(inner, outer))
    _filter(hits, outer, end, low, high)


func _filter(hits: PackedInt32Array, start: int, end: int, low: Vector2, high: Vector2) -> void:
    for i in range(start, end):
        var id := _ordered[i]
        var point := _points[id]
        if point.x >= low.x and point.x <= high.x and point.y >= low.y and point.y <= high.y:
            hits.append(id)


func nearest(world: Vector2, radius: float, after: int = -1) -> int:
    if _ordered.is_empty() or radius < 0.0 or not is_finite(radius) or not world.is_finite():
        return -1
    var reach := Vector2.ONE * radius
    if _low == _high:
        if world.distance_to(_low) > reach.x:
            return -1
        var cursor := _ordered.bsearch(after)
        if cursor + 1 < _ordered.size() and _ordered[cursor] == after:
            return _ordered[cursor + 1]
        return _ordered[0]
    var best := INF
    var first := -1
    var next := -1
    var tied := false
    for id in _between(world - reach, world + reach):
        var distance := world.distance_to(_points[id])
        if distance > reach.x:
            continue
        if first < 0 or not is_equal_approx(distance, best):
            if distance > best:
                continue
            first = id
            best = distance
            next = -1
            tied = false
        first = mini(first, id)
        tied = tied or id == after
        if id > after and (next < 0 or id < next):
            next = id
    return next if tied and next >= 0 else first


## Display only. Anchor samples to global spatial ranks, so a small pan
## doesn't replace every dot. Vary the phase across the stage to avoid
## regularly skipping the same columns on a rectangular rig.
func sample(rect: Rect2, budget: int = 4096) -> PackedInt32Array:
    if budget <= 0:
        return PackedInt32Array()
    var hits := query(rect)
    if hits.size() <= budget:
        return hits
    var stride := float(hits.size()) / budget
    var period := roundi(stride)
    var result := PackedInt32Array()
    result.resize(budget)
    var start := 0
    for i in budget:
        var end := int((i + 1) * stride)
        var rank := _rank[hits[start]]
        var block := floori(rank / (period * 4.0))
        var phase := int(fposmod(0.5 + block * 0.61803398875, 1.0) * period)
        var offset := posmod(phase - rank, period)
        result[i] = hits[mini(start + offset, end - 1)]
        start = end
    return result
