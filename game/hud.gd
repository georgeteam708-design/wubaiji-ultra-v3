extends CanvasLayer
## Stage overlay. The 3D viewport stays full size in performance and build mode.
const Style := preload("res://hud/style.gd")
const HEADER_HEIGHT := 58.0
const DECK_HEIGHT := 64.0
const DECK_MAX_WIDTH := 1350.0

var screen := Control.new()
var top := preload("res://hud/top_bar.gd").new()
var bottom := preload("res://hud/transport.gd").new()
var panel := preload("res://hud/options.gd").new()
var toast := Label.new()
var host: Node
var display_face: Font
var latin_face: Font
var _toast_tween: Tween


func setup(stage: Node) -> void:
    host = stage
    # The workshop's own canvas is at 4. Its controls remain interactive through
    # the unpainted area, while the options scrim sits above both toolbars.
    layer = 5
    display_face = Style.display_type(host.face)
    latin_face = Style.latin_type(host.face)
    screen.name = "PerformanceHUD"
    screen.mouse_filter = Control.MOUSE_FILTER_IGNORE
    screen.theme = Theme.new()
    screen.theme.default_font = host.face
    screen.theme.default_font_size = 16
    _tooltip_theme(screen.theme)
    add_child(screen)
    screen.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
    _shade()

    panel.hide()
    top.name = "Navigation"
    screen.add_child(top)
    top.set_anchors_and_offsets_preset(Control.PRESET_TOP_WIDE)
    top.offset_bottom = HEADER_HEIGHT
    top.setup(self)

    bottom.name = "Transport"
    screen.add_child(bottom)
    bottom.set_anchors_and_offsets_preset(Control.PRESET_CENTER_BOTTOM)
    _place_deck()
    screen.resized.connect(_place_deck)
    bottom.setup(host)

    panel.name = "Options"
    screen.add_child(panel)
    panel.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
    panel.setup(host)
    _setup_notice()
    visibility_changed.connect(_sync_visibility)
    refresh()


func _tooltip_theme(theme: Theme) -> void:
    var plate := StyleBoxFlat.new()
    plate.bg_color = Color(Style.INK, 0.94)
    plate.border_width_left = 2
    plate.border_color = Style.ORANGE
    plate.set_content_margin_all(6)
    plate.content_margin_left = 10
    plate.content_margin_right = 10
    theme.set_stylebox("panel", "TooltipPanel", plate)
    theme.set_font_size("font_size", "TooltipLabel", 15)
    theme.set_color("font_color", "TooltipLabel", Style.IVORY)


func _shade() -> void:
    var edge := Panel.new()
    edge.name = "HeaderContrast"
    var glass := StyleBoxFlat.new()
    glass.bg_color = Color(Style.INK, 0.79)
    glass.border_width_bottom = 1
    glass.border_color = Color(Style.IVORY, 0.20)
    edge.add_theme_stylebox_override("panel", glass)
    edge.mouse_filter = Control.MOUSE_FILTER_IGNORE
    screen.add_child(edge)
    edge.set_anchors_and_offsets_preset(Control.PRESET_TOP_WIDE)
    edge.offset_bottom = HEADER_HEIGHT


func _place_deck() -> void:
    var width := minf(DECK_MAX_WIDTH, maxf(900, screen.size.x * 0.80))
    width = maxf(1.0, minf(roundf(width), screen.size.x - 32))
    var margin := clampf(roundf(screen.size.y * 0.025), 12, 28)
    bottom.size = Vector2(width, DECK_HEIGHT)
    bottom.position = Vector2(roundf((screen.size.x - width) * 0.5), screen.size.y - margin - DECK_HEIGHT)


func _setup_notice() -> void:
    toast.name = "Notice"
    toast.hide()
    toast.mouse_filter = Control.MOUSE_FILTER_IGNORE
    toast.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
    toast.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
    toast.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
    toast.add_theme_color_override("font_color", Style.IVORY)
    toast.add_theme_font_size_override("font_size", 15)
    var plate := Control.new()
    plate.mouse_filter = Control.MOUSE_FILTER_IGNORE
    plate.show_behind_parent = true
    screen.add_child(toast)
    toast.set_anchors_and_offsets_preset(Control.PRESET_CENTER_TOP)
    toast.add_child(plate)
    plate.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
    plate.draw.connect(_draw_notice.bind(plate))
    screen.resized.connect(_notice_width)


func _draw_notice(plate: Control) -> void:
    plate.draw_rect(Rect2(Vector2.ZERO, plate.size).grow_individual(14, 0, 14, 0), Color(Style.INK, 0.91))
    plate.draw_rect(Rect2(-14, 0, 2, plate.size.y), Style.ORANGE)


func _notice_width() -> void:
    if toast.visible:
        var width: float = host.face.get_string_size(toast.text, HORIZONTAL_ALIGNMENT_LEFT, -1, 15).x
        var half := ceilf(clampf(width + 6, 100, maxf(100, screen.size.x - 100)) * 0.5)
        toast.offset_left = -half
        toast.offset_right = half


func notice(text: String) -> void:
    if _toast_tween:
        _toast_tween.kill()
    toast.text = text
    toast.show()
    _notice_width()
    toast.offset_top = HEADER_HEIGHT + 7
    toast.offset_bottom = toast.offset_top + 32
    toast.modulate.a = 0.0
    _toast_tween = create_tween()
    _toast_tween.tween_property(toast, "modulate:a", 1.0, 0.13)
    _toast_tween.parallel().tween_property(toast, "position:y", HEADER_HEIGHT + 12, 0.16).set_trans(Tween.TRANS_QUAD)
    _toast_tween.tween_interval(2.2)
    _toast_tween.tween_property(toast, "modulate:a", 0.0, 0.23)
    _toast_tween.tween_callback(toast.hide)


func _sync_visibility() -> void:
    if visible:
        refresh()
    else:
        panel.hide()
        toast.hide()


func toggle_options() -> void:
    panel.visible = not panel.visible


func refresh() -> void:
    top.refresh()
    bottom.visible = not host.building
    bottom.refresh()
