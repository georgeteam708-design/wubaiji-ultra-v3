extends Node
## One offscreen studio for the visible page. No viewport updates after the queue drains.
signal ready_image(key: String, texture: Texture2D)

# 192 x 144 RGBA8 including mip levels costs at most 144 KiB per image.
const MAX_IMAGES := 96
const THEMED := preload("res://sandbox/biomes.gd").KEYS

var _studio: SubViewport
var _lens: Camera3D
var _subject: Node3D
var _factory: Callable
var _bounds: Dictionary
var _queue: Array[String] = []
var _cache: Dictionary[String, Texture2D] = {}
var _rendering := ""
var _shared_root := ""
var _page := []
var _replay := {}
var _missing := {}


func _ready() -> void:
    set_process(not _queue.is_empty())


func _exit_tree() -> void:
    stop()


## Pass the same content root to reuse unchanged equipment. Omit it for a full refresh.
func setup(factory: Callable, bounds: Dictionary, shared_root := "") -> void:
    stop()
    _factory = factory
    _bounds = bounds
    _missing.clear()
    _replay.clear()
    if shared_root.is_empty() or shared_root != _shared_root:
        _cache.clear()
    else:
        # The same equipment catalog survives switching planets. Their brush finishes do not.
        for key in THEMED:
            _cache.erase(key)
        for key in _cache:
            _replay[key] = true
    _shared_root = shared_root


func stop() -> void:
    _page = []
    _queue.clear()
    set_process(false)
    if _studio:
        _studio.render_target_update_mode = SubViewport.UPDATE_DISABLED
    if RenderingServer.frame_post_draw.is_connected(_capture):
        RenderingServer.frame_post_draw.disconnect(_capture)
    _remove_subject()


func request(keys: Array) -> void:
    if DisplayServer.get_name() == "headless":
        return
    _plan(keys)


func _plan(keys: Array) -> void:
    if keys == _page:
        return
    # Disconnect stale post-draw work before it can pull the old viewport back from the GPU.
    if not _rendering.is_empty() and _rendering not in keys:
        stop()
    var planned := keys.duplicate()
    _page = planned
    _queue.clear()
    var seen := {}
    for key: String in keys:
        if key.is_empty() or key in seen or key in _missing or key == _rendering:
            continue
        seen[key] = true
        var cached := get_image(key)
        if not cached:
            _queue.append(key)
        elif _replay.erase(key):
            ready_image.emit(key, cached)
            # A signal handler may synchronously close the shelf or choose another page.
            if not is_same(_page, planned):
                return
    set_process(not _queue.is_empty() and _rendering.is_empty())


func get_image(key: String) -> Texture2D:
    var cached: Texture2D = _cache.get(key)
    if cached:
        # Dictionary preserves insertion order. Move hits to its most recent end.
        _cache.erase(key)
        _cache[key] = cached
    return cached


func _publish(key: String, texture: Texture2D) -> void:
    if _cache.size() >= MAX_IMAGES and key not in _cache:
        var oldest: String = _cache.keys()[0]
        _cache.erase(oldest)
        _replay.erase(oldest)
        # The shelf also references textures and removes an entry when handed null.
        ready_image.emit(oldest, null)
    _cache[key] = texture
    ready_image.emit(key, texture)


func _make_studio() -> void:
    _studio = SubViewport.new()
    _studio.name = "CatalogStudio"
    _studio.own_world_3d = true
    _studio.gui_disable_input = true
    _studio.transparent_bg = true
    _studio.size = Vector2i(192, 144)
    _studio.msaa_3d = Viewport.MSAA_4X
    _studio.render_target_update_mode = SubViewport.UPDATE_DISABLED
    add_child(_studio)
    var env := Environment.new()
    env.background_mode = Environment.BG_COLOR
    env.background_color = Color(0.85, 0.83, 0.78)
    env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
    env.ambient_light_color = Color(0.94, 0.97, 1.0)
    env.ambient_light_energy = 0.46
    env.sky = Sky.new()
    env.sky.radiance_size = Sky.RADIANCE_SIZE_64
    var softbox := ProceduralSkyMaterial.new()
    softbox.sky_top_color = Color(0.13, 0.16, 0.22)
    softbox.sky_horizon_color = Color(1.0, 0.94, 0.87)
    softbox.ground_horizon_color = Color(0.84, 0.82, 0.80)
    softbox.ground_bottom_color = Color(0.18, 0.13, 0.12)
    softbox.ground_curve = 0.28
    softbox.sky_curve = 0.32
    env.sky.sky_material = softbox
    env.reflected_light_source = Environment.REFLECTION_SOURCE_SKY
    env.tonemap_mode = Environment.TONE_MAPPER_AGX
    _lens = Camera3D.new()
    _lens.environment = env
    _lens.projection = Camera3D.PROJECTION_ORTHOGONAL
    _studio.add_child(_lens)
    _lens.current = true
    _light(Vector3(-38,-32,0), 1.5, Color(1.0,0.95,0.90))
    _light(Vector3(-24,135,0), 2.9, Color(0.89,0.93,1.0))


func _light(angles: Vector3, energy: float, tint: Color) -> void:
    var light := DirectionalLight3D.new()
    light.rotation_degrees = angles
    light.light_energy = energy
    light.light_color = tint
    _studio.add_child(light)


func _process(_delta: float) -> void:
    set_process(false)
    if _queue.is_empty() or _rendering != "":
        return
    _rendering = _queue.pop_front()
    _subject = _factory.call(_rendering)
    if not _subject or not _bounds.get(_rendering) is AABB:
        if _missing.size() >= MAX_IMAGES:
            _missing.erase(_missing.keys()[0])
        _missing[_rendering] = true
        _remove_subject()
        set_process(not _queue.is_empty())
        return
    if not _studio:
        _make_studio()
    _studio.add_child(_subject)
    var box: AABB = _bounds[_rendering]
    var center := box.get_center()
    var normal := Vector3(0.56, 0.51, 1).normalized()
    _lens.position = center + normal * (box.size.length() + 2.0)
    _lens.look_at(center)
    var frame := _lens.transform.affine_inverse() * box
    _lens.size = maxf(0.05, maxf(frame.size.y, frame.size.x * 0.75) * 1.04)
    _studio.render_target_update_mode = SubViewport.UPDATE_ONCE
    RenderingServer.frame_post_draw.connect(_capture, CONNECT_ONE_SHOT)


func _remove_subject() -> void:
    if _subject:
        if _subject.get_parent():
            _subject.get_parent().remove_child(_subject)
        _subject.queue_free()
        _subject = null
    _rendering = ""


func _capture() -> void:
    if _rendering == "" or not is_inside_tree():
        return
    var key := _rendering
    var img := _studio.get_texture().get_image()
    _remove_subject()
    set_process(not _queue.is_empty())
    if img and not img.is_empty():
        var used := img.get_used_rect()
        if used.has_area():
            if used.size != img.get_size():
                img = img.get_region(used)
            img.generate_mipmaps()
            _publish(key, ImageTexture.create_from_image(img))
