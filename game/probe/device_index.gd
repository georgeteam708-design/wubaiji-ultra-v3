extends RefCounted
## Snapshot metadata and read-only views of the samples already used by the
## renderer. No second unpack, GPU readback, timeline clock or scene traversal.

const Assets := preload("res://assets.gd")
const TYPES := {
    "two_axis_jet": "双轴喷口", "valve_jet": "阀控喷口", "water_curtain": "水帘喷口",
    "axial_vario": "变频喷口", "airburst": "气爆喷口", "fan_jet": "扇形喷口",
    "mist": "雾森喷口", "water_flame": "水火喷口",
}
const ALIASES := {"jet": "喷头 喷泉", "lamp": "灯光", "lift": "升降器 灯具 灯光"}
# The authored tube runs from 0.35 to 0.95 m below the moving attachment.
const TUBE_CENTER := 0.65

var rows: Array[Dictionary] = []
var _keys := PackedStringArray()
var _basin: Node
var _lamps: Node
var _travel: Node
var _lift_count := 0
var _lamp_count := 0
var _water_y := 0.0


func setup(app: Node) -> void:
    rows.clear()
    _keys.clear()
    _basin = app.basin
    _lamps = app.lamps.lamps
    _travel = app.lamps._hoist if app.lamps._hoist else _lamps
    _lift_count = int(app.data.get("lift_count", 0))
    _lamp_count = int(app.data.get("lamp_count", 0))
    _water_y = app.data.water_y
    var fixtures: Array = app.data.fixtures
    for i in fixtures.size():
        var source: Dictionary = fixtures[i]
        _add(source, "jet", TYPES.get(source.get("family"), "喷口"), i)
    for device: Dictionary in app.data.get("devices", []):
        var slot := int(device.get("lamp_index", -1))
        if slot < 0 or slot >= _lamp_count:
            continue
        if device.has("lift_index"):
            _add(device, "lift", "升降灯", slot)
        else:
            _add(device, "lamp", "灯具", slot)


func _add(source: Dictionary, kind: String, label: String, slot: int) -> void:
    var title := str(source.get("name", ""))
    if title.strip_edges().is_empty():
        title = "%s %d" % [label, slot + 1]
    var row := {
        "name": title, "kind": kind, "type": label, "slot": slot,
        "origin": Assets.vec(source.position), "source": source,
    }
    if kind == "lift":
        var axis := Assets.vec(source.lift_axis)
        row.axis = axis.normalized() if _travel != _lamps else axis
    rows.append(row)


func find(query: String, limit: int = 64) -> PackedInt32Array:
    var text := query.strip_edges().to_lower()
    var exact := PackedInt32Array()
    var numbered := PackedInt32Array()
    var matches := PackedInt32Array()
    if limit <= 0:
        return exact
    # Opening the search card asks for the unfiltered list. Prepare compact
    # case-folded keys then, off the stage load and before the first keystroke.
    if _keys.is_empty():
        _prepare_keys()
    if text.is_empty():
        for i in mini(limit, rows.size()):
            exact.append(i)
        return exact
    var terms := text.split(" ", false)
    var suffix := " " + terms[-1] if terms[-1].is_valid_int() else ""
    var first := terms[0]
    for i in _keys.size():
        var key := _keys[i]
        if not key.contains(first) or (terms.size() > 1 and not _matches_rest(key, terms)):
            continue
        var title: String = rows[i].name
        if title.nocasecmp_to(text) == 0:
            exact.append(i)
            if exact.size() == limit:
                return exact
        elif not suffix.is_empty() and title.ends_with(suffix) and numbered.size() < limit:
            numbered.append(i)
        elif matches.size() < limit:
            matches.append(i)
    exact.append_array(numbered.slice(0, limit - exact.size()))
    exact.append_array(matches.slice(0, limit - exact.size()))
    return exact


func _prepare_keys() -> void:
    var tags := {}
    _keys.resize(rows.size())
    for i in rows.size():
        var row := rows[i]
        var label: String = row.type
        if not tags.has(label):
            tags[label] = " %s %s %s" % [label, row.kind, ALIASES[row.kind]]
        _keys[i] = row.name.to_lower() + tags[label]


func _matches_rest(key: String, terms: PackedStringArray) -> bool:
    for i in range(1, terms.size()):
        if not key.contains(terms[i]):
            return false
    return true


func position(i: int) -> Vector3:
    var row := rows[i]
    if row.kind != "lift":
        return row.origin
    var amount := _amount(row.source)
    if amount < 0.0:
        return row.origin
    return _lift_position(row, _payout(row.source, amount))


func _lift_position(row: Dictionary, distance: float) -> Vector3:
    if _travel != _lamps:
        distance += TUBE_CENTER
    return row.origin + row.axis * distance


func _amount(device: Dictionary) -> float:
    var slot := int(device.lift_index)
    var offset: int = _travel._last * _lift_count + slot
    var samples: PackedByteArray = _travel._lift
    if slot < 0 or slot >= _lift_count or offset < 0 or offset >= samples.size():
        return -1.0
    return samples[offset] / 255.0


func _payout(device: Dictionary, amount: float) -> float:
    return lerpf(device.lift_min_m, device.lift_max_m, amount)


func read(i: int) -> Dictionary:
    var row := rows[i]
    if row.kind == "jet":
        return _jet(row)
    var rgb: PackedByteArray = _lamps._rgb
    var offset: int = (_lamps._last * _lamp_count + row.slot) * 3
    if offset < 0 or offset + 2 >= rgb.size():
        return _missing()
    var color := Color8(rgb[offset], rgb[offset + 1], rgb[offset + 2])
    var channels := "RGB %d %d %d" % [color.r8, color.g8, color.b8]
    if row.kind == "lift":
        var device: Dictionary = row.source
        var amount := _amount(device)
        if amount < 0.0:
            return _missing()
        var payout := _payout(device, amount)
        var depth := _depth(_lift_position(row, payout).y)
        return {
            "detail": "行程 %s–%s m" % [device.lift_min_m, device.lift_max_m] + depth,
            "status": "下放 %.2f m · %s" % [payout, channels],
            "level": amount, "color": color,
        }
    return {
        "detail": "安装标高 %.2f m" % row.origin.y + _depth(row.origin.y),
        "status": "亮度 %d%% · %s" % [roundi(color.v * 100.0), channels],
        "level": color.v, "color": color,
    }


func _jet(row: Dictionary) -> Dictionary:
    var fixture: Dictionary = row.source
    var offset: int = row.slot * 4
    var samples: PackedByteArray = _basin._latest
    if offset + 3 >= samples.size():
        return _missing()
    var pressure := samples[offset] / 255.0
    var height := float(fixture.get("max_height_m", 12.0))
    var diameter := float(fixture.get("nozzle_radius_m", 0.05)) * 2000.0
    var detail := "喷高上限 %s m · 口径 %s mm" % [height, diameter]
    var status := "水压 %d%%" % roundi(pressure * 100.0)
    if fixture.get("role") == "curtain":
        detail = "落差 %.2f m · 口径 %s mm" % [maxf(0.0, row.origin.y - _water_y), diameter]
    else:
        status += " · 仰角 %.1f°" % _elevation(fixture)
        if row.origin.y < _water_y - 0.1:
            detail = "上限 %s m · 口径 %s mm" % [String.num(height, 2), String.num(diameter, 2)] + _depth(row.origin.y)
    return {
        "detail": detail, "status": status, "level": pressure,
        "color": Color8(samples[offset + 1], samples[offset + 2], samples[offset + 3]),
    }


func _depth(y: float) -> String:
    return " · 水下 %.2f m" % (_water_y - y) if y < _water_y - 0.1 else ""


func _elevation(fixture: Dictionary) -> float:
    var offset := int(fixture.get("direction_index", -1)) * 3
    var axes: PackedByteArray = _basin._prior_axes
    if offset >= 0 and offset + 2 < axes.size():
        var axis := Vector3(axes[offset], axes[offset + 1], axes[offset + 2]) - Vector3.ONE * 128.0
        if not axis.is_zero_approx():
            return rad_to_deg(asin(axis.normalized().y))
    var angles := Assets.vec(fixture.get("rotation_deg", [0, 0, 0])) * (PI / 180.0)
    return rad_to_deg(asin(clampf(Basis.from_euler(angles).y.y, -1.0, 1.0)))


func _missing() -> Dictionary:
    return {"detail": "", "status": "无采样", "level": 0.0, "color": Color.TRANSPARENT}
