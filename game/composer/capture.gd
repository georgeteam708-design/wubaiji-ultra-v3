extends RefCounted
## Consume the same sampled device values as the stage inspector. The patch
## index is built on demand. Only captured levels go into the return payload.
const Model := preload("res://composer/vault_model.gd")
var _patch := {}
var _fixtures := {}


func setup(snapshot: Dictionary) -> void:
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


static func _result(levels: Dictionary, sparse: Dictionary, ids: Array) -> Dictionary:
    if ids.size() > Model.LIMIT or (not levels and not sparse):
        return {}
    var triples := []
    var addresses := sparse.keys()
    addresses.sort()
    for address in addresses:
        triples.append([address.x, address.y, sparse[address]])
    return {"channel_values": levels, "channels": triples, "fixture_ids": ids}


func stage(index: RefCounted, targets: Array) -> Dictionary:
    _index()
    var wanted := {}
    for id in targets:
        wanted[id] = true
    var ids := []
    var levels := {}
    var sparse := {}
    for i in index.rows.size():
        var row: Dictionary = index.rows[i]
        var id: String = row.source.get("id", "")
        if not id or (wanted and not wanted.has(id)):
            continue
        var sample: Dictionary = index.read(i)
        var rgb: Color = sample.color
        if rgb.a <= 0.0:
            continue
        ids.append(id)
        # The game lamp colour is already dimmed. Using full dimmer preserves
        # its effective RGB, including black. Lift travel is not a dimmer.
        var values := {"R": rgb.r8, "G": rgb.g8, "B": rgb.b8}
        if row.kind == "jet":
            values.pump = roundi(clampf(sample.level, 0, 1) * 255)
        else:
            values.dimmer = 255
        _levels(id, values, sparse)
        _mixed(levels, values)
    return _result(levels, sparse, ids)


func active(model: Model) -> Dictionary:
    _index()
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
        if not ids and values:
            all = true
        for id in ids:
            targets[id] = true
            _levels(id, values, captured)
        if values and not ids:
            if scene.get("channels", []):
                for id in _fixtures:
                    _levels(id, values, captured)
            else:
                _mixed(global_levels, values)
        for triple in scene.get("channels", []):
            captured[Vector2i(int(triple[0]), int(triple[1]))] = int(triple[2])
        _mixed(sparse, captured)
        _mixed(levels, values)
    if global_levels:
        for id in _fixtures:
            _levels(id, global_levels, sparse)
    return _result(levels, sparse, [] if all else targets.keys())
