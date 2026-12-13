extends RefCounted
## Small spatial hash for occupied sites and the tops of rotated terrain tiles.
const Models := preload("res://sandbox/models.gd")
const TILES := ["land", "water"]
const CELL := Models.TILE_RADIUS * 2.0
const SQRT3 := 1.7320508075688772
const TRUNK_RADIUS := 0.25

var _cells: Dictionary[Vector2i, Dictionary] = {}
var _trunks: Dictionary[Vector2i, Dictionary] = {}
var _sites: Dictionary[Vector2, Dictionary] = {}
var _levels: Dictionary[float, int] = {}


func clear() -> void:
    _cells.clear()
    _trunks.clear()
    _sites.clear()
    _levels.clear()


func slot(key: String, at: Vector2) -> int:
    var stack: Dictionary = _sites.get(at, {})
    return stack.get("tile" if key in TILES else key, -1)


func available(key: String, at: Vector2, except_index: int = -1, factor: float = 1.0) -> bool:
    if not at.is_finite() or absf(at.x) > 10000 or absf(at.y) > 10000:
        return false
    var existing := slot(key, at)
    if existing >= 0 and existing != except_index:
        return false
    if key in TILES:
        return true
    if key != "tree":
        # Device previews only visit trunks in their own cell, even in a dense array.
        return _trunks.is_empty() or not _overlaps(_trunks.get(_cell(at), {}), at, 0.0, except_index)
    if not is_finite(factor) or factor < 0.25 or factor > 4.0:
        return false
    var radius := TRUNK_RADIUS * factor
    var extent := Vector2.ONE * radius
    var first := _cell(at - extent)
    var last := _cell(at + extent)
    for x in range(first.x, last.x + 1):
        for z in range(first.y, last.y + 1):
            if _overlaps(_cells.get(Vector2i(x, z), {}), at, radius, except_index):
                return false
    return true


func _overlaps(cell: Dictionary, at: Vector2, radius: float, except_index: int) -> bool:
    for index: int in cell:
        if index == except_index:
            continue
        var row: Dictionary = cell[index]
        if row.key in TILES:
            continue
        var reach := radius
        if row.key == "tree":
            reach += TRUNK_RADIUS * float(row.scale)
        if at.distance_squared_to(Vector2(row.x, row.z)) < reach * reach:
            return true
    return false


func _cell(at: Vector2) -> Vector2i:
    return Vector2i((at / CELL).floor())


func index_item(index: int, row: Dictionary, remove := false) -> void:
    var at := Vector2(row.x, row.z)
    var kind: String = "tile" if row.key in TILES else row.key
    if row.key == "land":
        var level := 0.45 * Models.TILE_RADIUS * float(row.scale)
        _levels[level] = _levels.get(level, 0) + (-1 if remove else 1)
        if _levels[level] == 0:
            _levels.erase(level)
    if remove:
        if slot(row.key, at) == index:
            _sites[at].erase(kind)
            if _sites[at].is_empty():
                _sites.erase(at)
    else:
        if not _sites.has(at):
            _sites[at] = {}
        _sites[at][kind] = index
    var extent := Vector2.ZERO
    if kind == "tile":
        extent = Vector2.ONE * Models.TILE_RADIUS * float(row.scale)
    elif kind == "tree":
        extent = Vector2.ONE * TRUNK_RADIUS * float(row.scale)
    var first := _cell(at - extent)
    var last := _cell(at + extent)
    for x in range(first.x, last.x + 1):
        for z in range(first.y, last.y + 1):
            var cell := Vector2i(x, z)
            _index_cell(_cells, cell, index, row, remove)
            if kind == "tree":
                _index_cell(_trunks, cell, index, row, remove)


func _index_cell(buckets: Dictionary[Vector2i, Dictionary], cell: Vector2i,
        index: int, row: Dictionary, remove: bool) -> void:
    if remove:
        buckets[cell].erase(index)
        if buckets[cell].is_empty():
            buckets.erase(cell)
    else:
        if not buckets.has(cell):
            buckets[cell] = {}
        buckets[cell][index] = row


func dependents(row: Dictionary, result: Dictionary) -> void:
    var at := Vector2(row.x, row.z)
    var extent := Vector2.ONE * Models.TILE_RADIUS * float(row.scale)
    var first := _cell(at - extent)
    var last := _cell(at + extent)
    for x in range(first.x, last.x + 1):
        for z in range(first.y, last.y + 1):
            var cell: Dictionary = _cells.get(Vector2i(x, z), {})
            for index: int in cell:
                if cell[index].key not in TILES:
                    result[index] = true


func on_surface(water_hit: Vector3, ray: Vector3) -> Vector3:
    if ray.y >= -0.0001:
        return water_hit
    var top := water_hit
    # Normal terrain uses one level, no matter how many hexes are present.
    for level: float in _levels:
        if water_hit.y + level <= top.y:
            continue
        var point := water_hit + ray * (level / ray.y)
        if is_equal_approx(height(Vector2(point.x, point.z)), level):
            top = point
    return top


func height(at: Vector2) -> float:
    var cell: Dictionary = _cells.get(_cell(at), {})
    var height_m := 0.0
    for row: Dictionary in cell.values():
        if row.key != "land":
            continue
        var radius := Models.TILE_RADIUS * float(row.scale)
        var p := (at - Vector2(row.x, row.z)).rotated(deg_to_rad(row.yaw)).abs()
        if p.y <= radius * SQRT3 * 0.5 and SQRT3 * p.x + p.y <= SQRT3 * radius:
            height_m = maxf(height_m, 0.45 * radius)
    return height_m


static func snap_tile(hit: Vector3, water: float, key: String, factor: float) -> Vector3:
    # Match the flat-top axial lattice of application/landscape.py.
    var radius := Models.TILE_RADIUS * (factor if key in TILES else 1.0)
    var q := 2.0 * hit.x / (3.0 * radius)
    var r := (hit.z / SQRT3 - hit.x / 3.0) / radius
    var x := roundi(q)
    var z := roundi(r)
    var y := roundi(-q - r)
    var dx := absf(q - x)
    var dz := absf(r - z)
    var dy := absf(-q - r - y)
    if dx > dz and dx > dy:
        x = -y - z
    elif dz > dy:
        z = -x - y
    return Vector3(1.5 * radius * x, water, SQRT3 * radius * (z + x * 0.5))
