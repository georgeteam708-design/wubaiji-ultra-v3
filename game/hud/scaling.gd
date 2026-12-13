extends RefCounted
## Per-stage 3D scaling. The host owns settings.cfg and the full-resolution HUD.

const IDS := ["native", "fsr2_aa", "fsr2_quality", "fsr2_balanced", "ssaa_125"]
const TITLES := ["原生", "FSR 2 · 原生 AA", "FSR 2 · 高画质", "FSR 2 · 均衡", "超采样 125%"]
const SCALES := [1.0, 1.0, 1.0 / 1.5, 1.0 / 1.7, 1.25]
const WINDOW_WIDTHS := [960, 1280, 1440, 1600, 1920, 2560, 3200, 3840]

var index := 0
var available := false
var native_taa := false
var sharpen := true
var _viewport: Viewport
var _prefs: ConfigFile
var _base_sharpness: float
var _frame := Vector2i.ZERO
var _windowed := Vector2i(1600, 900)
var _fullscreen: Callable


func setup(viewport: Viewport, prefs: ConfigFile) -> void:
    _viewport = viewport
    _prefs = prefs
    _base_sharpness = ProjectSettings.get_setting("rendering/scaling_3d/fsr_sharpness", 0.2)
    available = (not viewport.disable_3d and RenderingServer.get_current_rendering_method() == "forward_plus"
        and RenderingServer.get_rendering_device() != null)
    if not available:
        return
    # On exit the host records the live use_taa, which is always false under FSR 2.
    native_taa = _prefs.get_value("display", "native_taa", _prefs.get_value("display", "taa", false)) != false
    sharpen = _prefs.get_value("display", "fsr2_sharpen", true) != false
    select(IDS.find(_prefs.get_value("display", "scaling", "native")))


func uses_fsr() -> bool:
    return index in [1, 2, 3]


func select(choice: int) -> void:
    if not available:
        return
    index = choice if choice >= 0 and choice < IDS.size() else 0
    var fsr := uses_fsr()
    # Never enable a temporal upscaler at >100% or layer it with viewport TAA.
    if fsr:
        _viewport.use_taa = false
        _viewport.scaling_3d_scale = SCALES[index]
        _viewport.scaling_3d_mode = Viewport.SCALING_3D_MODE_FSR2
    else:
        _viewport.scaling_3d_mode = Viewport.SCALING_3D_MODE_BILINEAR
        _viewport.scaling_3d_scale = SCALES[index]
        _viewport.use_taa = native_taa
    _viewport.screen_space_aa = (Viewport.SCREEN_SPACE_AA_DISABLED if fsr or native_taa
        else Viewport.SCREEN_SPACE_AA_SMAA)
    _viewport.fsr_sharpness = (0.2 if sharpen else 2.0) if fsr else _base_sharpness
    _prefs.set_value("display", "scaling", IDS[index])
    _prefs.set_value("display", "native_taa", native_taa)
    _prefs.set_value("display", "fsr2_sharpen", sharpen)


func set_filter(enabled: bool) -> void:
    if uses_fsr():
        sharpen = enabled
    else:
        native_taa = enabled
    select(index)


func resolution_text() -> String:
    # canvas_items + expand: the Window size is physical, while ViewportTexture applies stretch again.
    var output := _viewport.get_window().size
    var ratio := _viewport.scaling_3d_scale
    var pixels := Vector2i(Vector2(output) * ratio).clampi(1, 16384)
    var percent := String.num(ratio * 100.0, 1).trim_suffix(".0")
    var text := "%s%%    %d × %d" % [percent, pixels.x, pixels.y]
    if pixels != output:
        text += "  →  %d × %d" % [output.x, output.y]
    return text


func desktop_size() -> Vector2i:
    return DisplayServer.screen_get_size(_viewport.get_window().current_screen)


func is_fullscreen() -> bool:
    return _viewport.get_window().mode in [Window.MODE_FULLSCREEN, Window.MODE_EXCLUSIVE_FULLSCREEN]


func _work_area() -> Rect2i:
    var win := _viewport.get_window()
    var area := DisplayServer.screen_get_usable_rect(win.current_screen)
    if win.mode == Window.MODE_WINDOWED:
        _frame = (win.get_size_with_decorations() - win.size).max(Vector2i.ZERO)
    return area


func restore_display(toggle: Callable) -> void:
    _fullscreen = toggle
    var win := _viewport.get_window()
    if DisplayServer.get_name() == "headless" or win.is_embedded():
        return
    var area := _work_area()
    var saved: Variant = _prefs.get_value("display", "window_size", Vector2i.ZERO)
    var valid: bool = (saved is Vector2i and saved.x >= 640 and saved.y >= 360
        and saved.x <= 16384 and saved.y <= 16384)
    if valid:
        _windowed = saved
    elif win.mode == Window.MODE_WINDOWED:
        _windowed = win.size
    # The root Window survives a scene reload. Restore geometry once per application launch.
    if win.has_meta("stage_display_ready"):
        return
    win.set_meta("stage_display_ready", true)
    if win.mode != Window.MODE_WINDOWED or OS.get_cmdline_user_args().has("--mute"):
        return
    var full: Variant = _prefs.get_value("display", "fullscreen", false)
    if full is bool and full:
        _fullscreen.call(true)
    elif valid or not area.encloses(Rect2i(win.get_position_with_decorations(), win.get_size_with_decorations())):
        _fit_window(_windowed)


func remember_window() -> void:
    var win := _viewport.get_window()
    if win.mode == Window.MODE_WINDOWED and win.size.x >= 640 and win.size.y >= 360:
        _windowed = win.size
        _prefs.set_value("display", "window_size", _windowed)
        _prefs.set_value("display", "fullscreen", false)


func _fit_window(requested: Vector2i) -> void:
    var win := _viewport.get_window()
    var area := _work_area()
    if not area.has_area() or win.mode != Window.MODE_WINDOWED:
        return
    var limit := (area.size - _frame).max(Vector2i.ONE)
    var factor := minf(1.0, minf(float(limit.x) / requested.x, float(limit.y) / requested.y))
    win.size = Vector2i(Vector2(requested) * factor).clampi(1, 16384).min(limit)
    var origin := win.position - win.get_position_with_decorations()
    win.position = area.position + (area.size - win.get_size_with_decorations()) / 2 + origin
    _windowed = win.size


func set_fullscreen(enabled: bool, requested := Vector2i.ZERO) -> void:
    var win := _viewport.get_window()
    if enabled and win.mode == Window.MODE_WINDOWED:
        _windowed = win.size
        _work_area()
    if enabled != is_fullscreen() or win.mode == Window.MODE_MAXIMIZED:
        _fullscreen.call(enabled)
    if not enabled:
        _fit_window(requested if requested.x > 0 and requested.y > 0 else _windowed)
    _prefs.set_value("display", "window_size", _windowed)
    _prefs.set_value("display", "fullscreen", is_fullscreen())


func window_choices() -> Array[Vector2i]:
    var limit := _work_area().size - _frame
    var choices: Array[Vector2i] = []
    for width in WINDOW_WIDTHS:
        var pixels := Vector2i(width, width * 9 / 16)
        if pixels.x <= limit.x and pixels.y <= limit.y:
            choices.append(pixels)
    var units := mini(limit.x / 16, limit.y / 9)
    if units > 0:
        var largest := Vector2i(16, 9) * units
        if not choices.has(largest):
            choices.append(largest)
    return choices


func step_output(step: int) -> void:
    var choices := window_choices()
    if choices.is_empty():
        return
    if step < 0:
        choices.reverse()
    var current := _viewport.get_window().size
    for pixels in choices:
        if is_fullscreen() or (pixels.x * pixels.y - current.x * current.y) * step > 0:
            set_fullscreen(false, pixels)
            return
    set_fullscreen(true)
