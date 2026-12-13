extends SceneTree
## Standalone visual-player benchmark. See stage_benchmark.md for invocation and scope.
const Scene := preload("res://stage.tscn")
const Assets := preload("res://assets.gd")
const WORLDS := ["tide", "quay", "forest", "cloud", "aether", "ember", "aurora"]
const VIEWS := ["concert", "overview", "spectator"]
const LIMITS := {
    "--frames":[120, 1, 3600], "--warmup":[60, 1, 600],
    "--hz":[30, 1, 120], "--max-rays":[4096, 0, 32768]
}
const FLAGS := ["--mute", "--balanced"]
const OPTIONS := ["--out", "--stage", "--world", "--view", "--time", "--hour", "--pixels"]
var _args := {}
var _app
var _cam: Camera3D


# Inspect the main camera only. Collect once after timing to keep the readback
# and construction of the compositor's own render pipeline out of the samples.
class PixelProbe extends CompositorEffect:
    var _lock := Mutex.new()
    var _result := {}

    func _init() -> void:
        effect_callback_type = EFFECT_CALLBACK_TYPE_POST_TRANSPARENT

    func _render_callback(_type: int, data: RenderData) -> void:
        var buffers := data.get_render_scene_buffers() as RenderSceneBuffersRD
        if not buffers:
            return
        var fmt := RenderingServer.get_rendering_device().texture_get_format(buffers.get_color_layer(0))
        var internal := buffers.get_internal_size()
        var target := buffers.get_target_size()
        _lock.lock()
        _result = {"internal":[internal.x, internal.y], "target":[target.x, target.y],
            "texture":[fmt.width, fmt.height]}
        _lock.unlock()

    func read() -> Dictionary:
        _lock.lock()
        var result := _result.duplicate()
        _lock.unlock()
        return result


func _initialize() -> void:
    _run.call_deferred()


func _parse() -> bool:
    var args := OS.get_cmdline_user_args()
    var i := 0
    while i < args.size():
        var key := args[i]
        i += 1
        if _args.has(key):
            return false
        if key in FLAGS:
            _args[key] = true
            continue
        if (key not in OPTIONS and not LIMITS.has(key)) or i >= args.size() or args[i].begins_with("--"):
            return false
        _args[key] = args[i]
        i += 1
    if not _args.has_all(["--out", "--mute"]):
        return false
    for key in LIMITS:
        var limits: Array = LIMITS[key]
        var raw := str(_args.get(key, limits[0]))
        if not raw.is_valid_int() or int(raw) < limits[1] or int(raw) > limits[2]:
            return false
        _args[key] = int(raw)
    for key in ["--time", "--hour"]:
        if _args.has(key):
            var raw: String = _args[key]
            if not raw.is_valid_float() or not is_finite(float(raw)) or float(raw) < 0:
                return false
            _args[key] = float(raw)
    if _args.get("--hour", 0.0) >= 24.0 or _args.get("--view", "concert") not in VIEWS:
        return false
    if _args.has("--world") and _args["--world"] not in WORLDS:
        return false
    if _args.has("--stage"):
        var path: String = _args["--stage"]
        if path.get_extension().to_lower() != "json" or not FileAccess.file_exists(path):
            return false
    var out: String = _args["--out"]
    return out.is_absolute_path() and out.get_extension().to_lower() == "json" and not FileAccess.file_exists(out)


func _finish(status: int, message: String = "") -> void:
    if status:
        printerr("STAGE_BENCHMARK: ", message)
    if is_instance_valid(_app):
        _app.queue_free()
    quit(status)


func _configure(view: String) -> bool:
    _cam = _app.camera
    _app.playing = false
    _app.hud.hide()
    _app.set_weather_auto(false)
    _app.set_day(_args.get("--hour", _app.day_hour), 0)
    if view == "overview":
        _cam.toggle_area()
        _cam.reset_view(true)
    elif view == "spectator":
        if not _cam.can_watch():
            return false
        _cam.toggle_spectator()
        _cam._compose_spectator(true)
    _cam.set_process(false)
    return true


static func _stats(values: PackedFloat64Array) -> Dictionary:
    var n := values.size()
    var sum := 0.0
    for x in values:
        sum += x
    var sorted := values.duplicate()
    sorted.sort()
    return {"mean":sum/n, "p50":sorted[ceili(n*0.50)-1], "p95":sorted[ceili(n*0.95)-1],
        "p99":sorted[ceili(n*0.99)-1], "max":sorted[n-1]}


func _measure(first: float, hz: int, count: int) -> Dictionary:
    var warm: int = _args["--warmup"]
    var ms := PackedFloat64Array()
    var calls := PackedFloat64Array()
    var primitives := PackedFloat64Array()
    ms.resize(count)
    calls.resize(count)
    primitives.resize(count)
    for k in range(-warm, 0):
        _app.seek_to(maxf(0.0, first + float(k)/hz) + 0.000001)
        await RenderingServer.frame_post_draw
    var previous := Time.get_ticks_usec()
    for k in count:
        _app.seek_to(first + float(k)/hz + 0.000001)
        await RenderingServer.frame_post_draw
        var current := Time.get_ticks_usec()
        ms[k] = (current - previous) / 1000.0
        previous = current
        calls[k] = Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME)
        primitives[k] = Performance.get_monitor(Performance.RENDER_TOTAL_PRIMITIVES_IN_FRAME)
    return {"samples":count, "warmup":warm, "step_hz":hz, "first_s":first,
        "frame_ms":_stats(ms), "draw_calls":_stats(calls), "primitives":_stats(primitives),
        "video_memory_bytes":int(Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED))}


func _pixels() -> Dictionary:
    var probe := PixelProbe.new()
    var previous := _cam.compositor
    var stack := Compositor.new()
    if previous:
        stack.compositor_effects = previous.compositor_effects
    var effects := stack.compositor_effects.duplicate()
    effects.append(probe)
    stack.compositor_effects = effects
    _cam.compositor = stack
    for k in 3:
        await RenderingServer.frame_post_draw
        if not probe.read().is_empty():
            break
    var image := root.get_texture().get_image()
    var result := probe.read()
    _cam.compositor = previous
    if not image or result.is_empty():
        return {}
    result.window = [root.size.x, root.size.y]
    result.readback = [image.get_width(), image.get_height()]
    result.native_3d = result.internal == result.target
    result.consistent = result.window == result.readback and result.window == result.target \
        and result.internal == result.texture
    return result


# Triangles come only from the built-in venue, never from animated water,
# fixture bodies or arbitrary project nodes. No physics world or per-ray node.
func _obstacles() -> Array:
    var items := []
    if not _app.landscape:
        return items
    for node: MeshInstance3D in _app.landscape.find_children("*", "MeshInstance3D", true, false):
        if not node.mesh is ArrayMesh or not node.is_visible_in_tree() or (node.layers & _cam.cull_mask) == 0:
            continue
        var pose := node.global_transform
        if is_zero_approx(pose.basis.determinant()):
            continue
        items.append({"bounds":pose * node.mesh.get_aabb(), "inverse":pose.affine_inverse(),
            "mesh":node.mesh, "triangles":null})
    return items


func _blocked(items: Array, point: Vector3) -> bool:
    var eye := _cam.global_position
    for item in items:
        var box: AABB = item.bounds
        if box.intersects_segment(eye, point) == null:
            continue
        if not item.triangles:
            item.triangles = item.mesh.generate_triangle_mesh()
        var tree: TriangleMesh = item.triangles
        if tree and not tree.intersect_segment(item.inverse * eye, item.inverse * point).is_empty():
            return true
    return false


func _audit(view: String) -> Dictionary:
    var groups := {"outlet":PackedVector3Array(), "vertical_tip":PackedVector3Array(),
        "lamp_anchor":PackedVector3Array()}
    for jet in _app.data.fixtures:
        if view != "overview" and not jet.get("active", true):
            continue
        var point := Assets.vec(jet.position)
        groups.outlet.append(point)
        groups.vertical_tip.append(point + Vector3.UP * clampf(float(jet.max_height_m), 0.0, 250.0))
    for device in _app.data.get("devices", []):
        if device.has("lamp_index"):
            groups.lamp_anchor.append(Assets.vec(device.position))

    # Keep categories contiguous: systematic sampling over interleaved pairs can
    # select only outlets and miss every tip when a large rig hits the ray cap.
    var inside := PackedVector3Array()
    var counts := {}
    var total := 0
    for key in groups:
        var list: PackedVector3Array = groups[key]
        var metrics := {"points":list.size(), "below_water":0, "outside":0,
            "inside":0, "tested":0, "blocked":0}
        for point in list:
            if point.y < _app.data.water_y:
                metrics.below_water += 1
            if _cam.is_position_in_frustum(point):
                metrics.inside += 1
                inside.append(point)
            else:
                metrics.outside += 1
        counts[key] = metrics
        total += list.size()

    var items := _obstacles()
    var limit := mini(_args["--max-rays"], inside.size()) if not items.is_empty() else 0
    var blocked := 0
    for j in limit:
        var i := floori((j + 0.5) * inside.size() / limit)
        var group: Dictionary = counts.outlet
        if i >= counts.outlet.inside:
            group = counts.vertical_tip if i < counts.outlet.inside + counts.vertical_tip.inside else counts.lamp_anchor
        group.tested += 1
        if _blocked(items, inside[i]):
            group.blocked += 1
            blocked += 1
    for group in counts.values():
        group.untested = group.inside - group.tested
    return {"scope":"static_landscape_array_meshes", "meshes":items.size(), "blocked":blocked,
        "points":total, "outside":total-inside.size(), "tested":limit,
        "untested":inside.size()-limit, "groups":counts}


func _run() -> void:
    if not _parse():
        _finish(2, "Invalid options, missing --mute, missing input or existing output")
        return
    if not RenderingServer.get_rendering_device() or RenderingServer.get_current_rendering_method() != "forward_plus":
        _finish(3, "Requires a real Forward+ renderer")
        return
    _app = Scene.instantiate()
    root.add_child(_app)
    current_scene = _app
    var view: String = _args.get("--view", "concert")
    if _app.data.is_empty() or not _app.catalog.missing.is_empty() or not _configure(view):
        _finish(4, "Stage, model or requested camera unavailable")
        return
    if _args.has("--world") and not _app.landscape:
        _finish(4, "Requested landscape unavailable")
        return
    var count: int = _args["--frames"]
    var hz: int = _args["--hz"]
    var span := float(count) / hz
    var first: float = _args["--time"] - span * 0.5 if _args.has("--time") else maxf(0.0, (_app.duration - span)*0.5)
    if first < 0.0 or first + span > _app.duration:
        _finish(5, "Measurement window outside the programme")
        return
    var stats := await _measure(first, hz, count)
    var pixels := await _pixels()
    if pixels.is_empty() or not pixels.consistent:
        _finish(6, "Physical render buffers do not match")
        return
    if _args.has("--pixels") and _args["--pixels"] != "%dx%d" % [root.size.x, root.size.y]:
        _finish(6, "Physical window differs from requested dimensions")
        return
    var world: String = _app._location
    var report := {"schema":1, "world":world if world in WORLDS else "custom", "view":view,
        "fixtures":_app.data.fixtures.size(), "lamps":_app.data.get("lamp_count", 0),
        "source_fps":_app.data.fps, "source_start_s":_app.data.get("start_s", 0),
        "hour":_app.day_hour, "weather":_app.climate_index, "high":_app.high,
        "gpu":RenderingServer.get_video_adapter_name(), "driver":RenderingServer.get_current_rendering_driver_name(),
        "engine":Engine.get_version_info().string, "vsync":DisplayServer.window_get_vsync_mode(),
        "taa":root.use_taa, "scale":root.scaling_3d_scale, "pixels":pixels,
        "performance":stats, "static_probes":_audit(view)}
    var output := FileAccess.open(_args["--out"], FileAccess.WRITE)
    if not output or not output.store_string(JSON.stringify(report, "  ", true)) or output.get_error() != OK:
        _finish(7, "Cannot write benchmark report")
        return
    output.close()
    print("STAGE_BENCHMARK frame ms ", stats.frame_ms, " samples ", count)
    _finish(0)
