extends RefCounted
## WB3D bind poses, in metres. Keep project anchors and model origins separate
## from the positions used for water and light. Never mutate the source stage.
const Assets := preload("res://assets.gd")
const StreamMesh := preload("res://water/stream_mesh.gd")
const LEGACY := -0.02
const CURVED_SLOT := 11


static func stream_type(role: String, equipment_id: String) -> int:
    var family := StreamMesh.family(role)
    if family == 1 and equipment_id in ["jet_duckbill", "jet_film"]:
        return CURVED_SLOT
    return family


static func _pool(heights: Array[float], margin: float) -> float:
    if heights.is_empty():
        return LEGACY
    var cutoff := float(heights.min()) + 3.0
    var counts := {}
    var winner := 0
    var maximum := 0
    for y in heights:
        if y > cutoff:
            continue
        var band := floori(y * 10.0 + 0.5)
        var count := int(counts.get(band, 0)) + 1
        counts[band] = count
        if count > maximum or (count == maximum and band < winner):
            winner = band
            maximum = count
    var total := 0.0
    for y in heights:
        if floori(y * 10.0 + 0.5) == winner:
            total += y
    return maxf(LEGACY, total / maximum - margin)


static func _xyz(v: Vector3) -> Array:
    return [v.x, v.y, v.z]


static func _bind(row: Dictionary, models: Dictionary, families: Dictionary, jet: bool) -> Dictionary:
    var copy := row.duplicate()
    var anchor := Assets.vec(row.position)
    copy.anchor_position = row.position
    var model_id := str(row.get("device_library_id", ""))
    # Only unassigned two-axis instances use the new integrated appearance.
    # Keep explicit choices and preserve the authored equipment anchor.
    if model_id.is_empty() and row.get("family") == "two_axis_jet" and models.has("jet_oase") and row.get("lamp_mount", "") not in ["fixed", "frame"]:
        model_id="jet_oase"
    if not models.has(model_id):
        model_id = families.get(row.get("family", ""), "")
    var spec: Dictionary = models.get(model_id, {})
    var outlet := anchor if row.get("family")=="water_curtain" else anchor + Vector3.UP * 0.26
    var stream := stream_type(row.get("role", "jet"), spec.get("equipment_id", ""))
    # A curved sheet starts on its actual lip. The shader bows both ends along
    # the moving axis, so a separate world-Y offset would shear it off the head.
    var drop := 0.0
    if stream != CURVED_SLOT and (stream == 1 or spec.get("slot", false)):
        drop = 0.12
    if not spec.is_empty():
        var rotation := Basis.from_euler(Assets.vec(row.get("rotation_deg", [0, 0, 0])) * (PI / 180.0))
        var origin := anchor - rotation * Assets.vec(spec.anchor)
        copy.model_id = model_id
        copy.model_scale = 1.0
        copy.equipment_id = spec.equipment_id
        copy.lamp_mount = preload("res://rig/park_pose.gd").lamp_mount(copy)
        copy.model_position = _xyz(origin + rotation.y * float(spec.floor))
        if spec.has("outlet"):
            outlet = origin + rotation * Assets.vec(spec.outlet)
        if spec.has("pivot"):
            var pivot := origin + rotation * Assets.vec(spec.pivot)
            copy.pivot_y = pivot.y
            if spec.has("radius") and row.has("direction_index"):
                copy.pivot_position = _xyz(pivot - Vector3.UP * drop)
                copy.pivot_radius = spec.radius
        if not spec.lamps.is_empty():
            var lamps := []
            for lamp in spec.lamps:
                lamps.append(_xyz(origin + rotation * Assets.vec(lamp)))
            copy.lamp_positions = lamps
            # The winch shader already applies its travelling tube's lens offset.
            if not jet and row.get("family") == "luminaire":
                copy.position = lamps[0]
    elif not jet and row.get("family") == "luminaire":
        copy.position = _xyz(anchor + Vector3.UP * 0.12)
    if jet:
        copy.upright_y = outlet.y
        copy.position = _xyz(outlet - Vector3.UP * drop)
    return copy


static func _automatic(fixtures: Array) -> float:
    var bases: Array[float] = []
    var lenses: Array[float] = []
    var pivots: Array[float] = []
    var outlets: Array[float] = []
    var posed := false
    for row in fixtures:
        # Plain "mist" uses a hydraulic jet too. WB3D excludes only fixtures
        # carrying a separate puff emitter, which are not in this stream.
        var y := float(row.anchor_position[1])
        bases.append(y)
        var lowest := INF
        for lamp in row.get("lamp_positions", []):
            lowest = minf(lowest, lamp[1])
        if is_finite(lowest):
            posed = true
        lenses.append(lowest if is_finite(lowest) else y + 0.26)
        if row.has("pivot_y") and row.get("role", "") != "airburst":
            pivots.append(row.pivot_y)
            outlets.append(row.upright_y)
    var level := _pool(lenses, 0.10) if posed else _pool(bases, 0.15)
    if not pivots.is_empty():
        pivots.sort()
        outlets.sort()
        var mid := pivots.size() >> 1
        level = minf(outlets[mid] - 0.15, maxf(level, pivots[mid] + 0.20))
    return level


static func resolve(data: Dictionary, root: String) -> Dictionary:
    var path := root.path_join("rig.json")
    var catalog := {}
    if FileAccess.file_exists(path):
        var parsed = JSON.parse_string(FileAccess.get_file_as_string(path))
        if parsed is Dictionary and parsed.get("schema") == 1:
            catalog = parsed
    var models: Dictionary = catalog.get("models", {})
    var families: Dictionary = catalog.get("families", {})
    var fixtures := []
    var devices := []
    for row in data.get("fixtures", []):
        fixtures.append(_bind(row, models, families, true))
    for row in data.get("devices", []):
        devices.append(_bind(row, models, families, false))
    var level := float(data.get("water_y", LEGACY))
    if not is_finite(level) or absf(level) < 0.000001 or absf(level - LEGACY) < 0.000001:
        level = _automatic(fixtures)
    return {"level": level, "fixtures": fixtures, "devices": devices}
