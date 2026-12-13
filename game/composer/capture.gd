extends RefCounted
## Consume the same sampled device values as the stage inspector. The patch
## index is built on demand. Only captured levels go into the return payload.
const Model := preload("res://composer/vault_model.gd")
var selection_error := ""
var _patch := {}
var _fixtures := {}


func setup(snapshot: Dictionary) -> void:
    selection_error = ""
    _patch = snapshot.get("capture", {})
    _fixtures.clear()


func _index() -> void:
    if _patch and not _fixtures:
        for item in _patch.get("fixtures", []):
            _fixtures[item[0]] = item


func _levels(id: String, values: Dictionary, sparse: Dictionary) -> void:
    if not _fixtures.has(id):
        return
    var item: Array = _fixtures[id]
    var offsets: Dictionary = _patch.profiles[int(item[3])]
    for code in offsets:
        if values.has(code):
            var address := Vector2i(int(item[1]), int(item[2]) + int(offsets[code]))
            sparse[address] = maxi(sparse.get(address, 0), values[code])


static func _mixed(dest: Dictionary, source: Dictionary) -> void:
    for key in source:
        dest[key] = maxi(dest.get(key, 0), source[key])


## A captured address overrides its logical control when the clip is built.
## Reconcile changed faders before assigning a new ID on Save As. Unedited
## controls retain their individual device levels, including explicit zeros.
func reconcile(source: Dictionary, target: Dictionary) -> void:
    if not source or not _patch or not target.get("channels", []):
        return
    var changed := {}
    var previous: Dictionary = source.get("channel_values", {})
    for code in target.channel_values:
        var level := int(target.channel_values[code])
        if previous.get(code) != level:
            changed[code] = level
    if not changed:
        return
    _index()
    var replacements := {}
    var targets: Array = target.get("fixture_ids", [])
    for id in (targets if targets else _fixtures):
        _levels(id, changed, replacements)
    var channels := []
    for triple in target.channels:
        var address := Vector2i(int(triple[0]), int(triple[1]))
        channels.append([address.x, address.y, replacements[address]] if replacements.has(address) else triple)
    target.channels = channels


static func _result(levels: Dictionary, sparse: Dictionary, ids: Array, master: int) -> Dictionary:
    if ids.size() > Model.LIMIT or (not levels and not sparse):
        return {}
    # Match LiveMixerService.build_grand_master_lut, after merging all layers.
    var gain := clampi(master, 0, 100) / 100.0
    for code in levels:
        levels[code] = floori(levels[code] * gain + 0.5)
    var triples := []
    var addresses := sparse.keys()
    addresses.sort()
    for address in addresses:
        triples.append([address.x, address.y, floori(sparse[address] * gain + 0.5)])
    return {"channel_values": levels, "channels": triples, "fixture_ids": ids}


func _sample(id: String, kind: String, sample: Dictionary) -> Dictionary:
    var rgb: Color = sample.color
    if rgb.a <= 0.0:
        return {}
    var values := {"R": rgb.r8, "G": rgb.g8, "B": rgb.b8}
    var offsets: Dictionary = _patch.profiles[int(_fixtures[id][3])] if _fixtures.has(id) else {}
    # _heads() renders a dimmer-only lamp as white modulated by its dimmer.
    # Lift travel is unrelated. RGB lamps already include dimming in the sample.
    if offsets.has("dimmer") and not (offsets.has("R") or offsets.has("G") or offsets.has("B")):
        values = {"dimmer": maxi(rgb.r8, maxi(rgb.g8, rgb.b8))}
    elif kind != "jet" or offsets.has("dimmer"):
        values.dimmer = 255
    if kind == "jet":
        values.pump = roundi(clampf(sample.level, 0, 1) * 255)
    return values


func stage(index: RefCounted, targets: Array, master := 100) -> Dictionary:
    selection_error = ""
    _index()
    var wanted := {}
    for id in targets:
        wanted[id] = false
    var ids := []
    var levels := {}
    var sparse := {}
    for i in index.rows.size():
        var row: Dictionary = index.rows[i]
        var id: String = row.source.get("id", "")
        if not id or (wanted and not wanted.has(id)):
            continue
        var values := _sample(id, row.kind, index.read(i))
        if not values:
            continue
        if wanted:
            wanted[id] = true
        else:
            ids.append(id)
        _levels(id, values, sparse)
        _mixed(levels, values)
    for id in wanted:
        if wanted[id]:
            ids.append(id)
    return _result(levels, sparse, ids, master)


func _addresses(ids: Array) -> Dictionary:
    var result := {}
    for id in ids:
        if not _fixtures.has(id):
            continue
        var item: Array = _fixtures[id]
        var offsets: Dictionary = _patch.profiles[int(item[3])]
        for code in offsets:
            result[Vector2i(int(item[1]), int(item[2]) + int(offsets[code]))] = code
    return result


static func _resolve(levels: Dictionary, sparse: Dictionary, addresses: Dictionary) -> void:
    # A logical fader applies to every matching head on replay. Fill only
    # missing counterparts, never replace an explicit level or invent a code.
    var maxima := {}
    for address in addresses:
        var code: String = addresses[address]
        if levels.has(code):
            maxima[code] = maxi(maxima.get(code, 0), sparse.get_or_add(address, 0))
    levels.merge(maxima, true)


static func _ordered_targets(wanted: Dictionary, targets: Dictionary, all: bool) -> Array:
    if all:
        return wanted.keys()
    if not wanted:
        return targets.keys()
    var ordered := []
    for id in wanted:
        if targets.has(id):
            ordered.append(id)
    return ordered


func active(model: Model, selection: Array = []) -> Dictionary:
    selection_error = ""
    _index()
    var wanted := {}
    for id in selection:
        if not _fixtures or _fixtures.has(id):
            wanted[id] = true
    if selection and not wanted:
        return {}
    var allowed := _addresses(wanted.keys())
    var targets := {}
    var all := false
    var global_levels := {}
    var levels := {}
    var sparse := {}
    for key in model.active:
        var scene := model.scene(key)
        var ids: Array = scene.get("fixture_ids", [])
        var values: Dictionary = scene.get("channel_values", {})
        var captured := {}
        var matched := 0
        for id in ids:
            if wanted and not wanted.has(id):
                continue
            matched += 1
            targets[id] = true
            _levels(id, values, captured)
        if ids and not matched:
            continue
        if values and not ids:
            all = true
            if scene.get("channels", []):
                for id in (wanted if wanted else _fixtures):
                    _levels(id, values, captured)
            else:
                _mixed(global_levels, values)
        # Without a patch we can retain raw addresses only for a whole scene.
        # An aggregate fader cannot recover the level of a single device.
        if wanted and not _fixtures and scene.get("channels", []) and (not ids or matched != ids.size()):
            selection_error = "缺少设备通道映射，请清空选区后捕获完整效果"
            return {}
        for triple in scene.get("channels", []):
            var addr := Vector2i(int(triple[0]), int(triple[1]))
            if not wanted or not _fixtures or allowed.has(addr):
                captured[addr] = int(triple[2])
        if wanted and not ids and captured:
            all = true
        _mixed(sparse, captured)
        _mixed(levels, values)
    if global_levels:
        for id in (wanted if wanted else _fixtures):
            _levels(id, global_levels, sparse)
    var ordered := _ordered_targets(wanted, targets, all)
    if wanted and not ordered:
        return {}
    if levels and (ordered or all):
        if not wanted or ordered.size() != wanted.size():
            allowed = _addresses(ordered if ordered else _fixtures.keys())
        _resolve(levels, sparse, allowed)
    return _result(levels, sparse, ordered, model.master)
