extends Control
## A second face of the existing options card, sharing its scale and theme.
signal closed

const Style := preload("res://hud/style.gd")
const Ambient := preload("res://ambient.gd")
const BUILTIN := "内置随机播放"
const PLAYHEAD := Rect2(21, 314, 328, 28)
const PAGE_SIZE := 3

var _music: Ambient
var _face: Font
var _display: Font
var _digits: Font
var _title := Label.new()
var _back: Button
var _pick: Button
var _listen: Button
var _restore: Button
var _adopt: Button
var _buttons: Array[Button] = []
var _paper := StyleBoxFlat.new()
var _intro: Tween
var _drag := false
var _elapsed := 0.0
var _start_dir := ""
var _scan: Ambient.LibraryScan
var _rescan := false
var _files := PackedStringArray()
var _first := 0
var _rows: Array[Button] = []
var _prev: Button
var _next: Button
var _refresh: Button


func setup(host: Node) -> void:
    name = "Music"
    hide()
    set_process(false)
    mouse_filter = MOUSE_FILTER_STOP
    mouse_force_pass_scroll_events = false
    set_anchors_and_offsets_preset(PRESET_FULL_RECT)
    _music = host.music
    _face = host.face
    _display = host.hud.display_face if host.hud.display_face else _face
    _digits = host.hud.latin_face if host.hud.latin_face else _face
    _paper.bg_color = Style.IVORY
    _paper.set_corner_radius_all(5)
    _title.position = Vector2(18, 272)
    _title.size = Vector2(334, 34)
    _title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
    _title.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
    _title.add_theme_font_size_override("font_size", 19)
    _title.add_theme_color_override("font_color", Style.INK)
    add_child(_title)
    _pick = _button("导入本地音乐", Rect2(20, 383, 195, 43), _choose)
    _pick.tooltip_text = "WAV · MP3 · Ogg Vorbis"
    _listen = _button("试听", Rect2(225, 383, 125, 43), _toggle)
    for i in PAGE_SIZE:
        var row := _button("", Rect2(20, 134 + 43 * i, 330, 37), _select_song.bind(i))
        row.alignment = HORIZONTAL_ALIGNMENT_LEFT
        row.clip_text = true
        row.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
        row.auto_translate_mode = AUTO_TRANSLATE_MODE_DISABLED
        _rows.append(row)
    _prev = _button("上页", Rect2(224, 96, 60, 31), _page.bind(-1))
    _next = _button("下页", Rect2(290, 96, 60, 31), _page.bind(1))
    _refresh = _button("刷新", Rect2(275, 444, 75, 37), _refresh_library)
    _refresh.tooltip_text = "重新查找系统音乐目录下 Wubaiji 文件夹中的 WAV"
    _restore = _button("恢复内置", Rect2(20, 524, 128, 40), _builtin)
    _adopt = _button("采用配乐", Rect2(205, 524, 145, 40), _apply, true)
    _back = _button("返回", Rect2(279, 9, 71, 34), dismiss)
    _music.changed.connect(_sync)


func _button(caption: String, bounds: Rect2, action: Callable, strong := false) -> Button:
    var b := Button.new()
    b.text = caption
    b.position = bounds.position
    b.size = bounds.size
    b.focus_mode = FOCUS_CLICK
    b.mouse_default_cursor_shape = CURSOR_POINTING_HAND
    b.add_theme_font_size_override("font_size", 16)
    for state: String in ["normal", "hover", "pressed", "disabled", "focus"]:
        var box := StyleBoxFlat.new()
        box.set_corner_radius_all(3)
        var fill := Style.INK if strong else Color(Style.INK, 0.05)
        if state == "hover" or state == "pressed":
            fill = Style.ORANGE if strong else Color(Style.ORANGE, 0.15 if state == "hover" else 0.30)
        elif state == "disabled":
            fill = Color(Style.INK, 0.04)
        elif state == "focus":
            fill = Color.TRANSPARENT
            box.border_color = Style.ORANGE
            box.border_width_left = 3
        box.bg_color = fill
        b.add_theme_stylebox_override(state, box)
    b.add_theme_color_override("font_color", Style.IVORY if strong else Style.INK)
    b.add_theme_color_override("font_disabled_color", Color(Style.INK, 0.45))
    for state: String in ["hover", "pressed", "hover_pressed", "focus"]:
        b.add_theme_color_override("font_" + state + "_color", Style.IVORY if strong and state == "focus" else Style.INK)
    b.pressed.connect(action)
    add_child(b)
    _buttons.append(b)
    return b


func open() -> void:
    if _intro:
        _intro.kill()
    show()
    _refresh_library()
    _sync()
    _restore_focus()
    modulate.a = 0.0
    _intro = create_tween().set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
    _intro.tween_property(self, "modulate:a", 1.0, 0.14)


func dismiss() -> void:
    if not visible:
        return
    hide()
    set_process(false)
    _drag = false
    _rescan = _scan != null
    _files.clear()
    _first = 0
    _music.cancel()
    closed.emit()


func _sync() -> void:
    if not visible:
        return
    var blocked := not _music.blocked().is_empty()
    var ready := not _music.candidate.is_empty() and not _music.loading() and not blocked
    var file := _music.candidate if ready else _music.selected
    _title.text = BUILTIN if file.is_empty() else _song_title(file)
    _title.tooltip_text = file.get_file()
    var title := _music.builtin_title()
    if not title.is_empty():
        _title.text = title
        _title.tooltip_text = title + " · Scott Buckley"
    _back.text = "取消" if _music.listening() else "返回"
    _pick.disabled = blocked
    _sync_library(blocked)
    _restore.disabled = blocked or (_music.selected.is_empty() and not _music.listening())
    _adopt.disabled = not ready
    _listen.disabled = blocked or _music.loading()
    _listen.text = "试听"
    if ready:
        _listen.text = "继续试听" if _music.stream_paused else ("暂停试听" if _music.playing else "重新试听")
    elif not title.is_empty():
        _listen.text = "下一曲"
    elif file.is_empty():
        _listen.text = "播放内置"
    set_process(_music.playing and not _music.stream_paused)
    queue_redraw()


func _refresh_library() -> void:
    if _scan or not visible:
        return
    _scan = Ambient.LibraryScan.new()
    _scan.completed.connect(_library_ready, CONNECT_ONE_SHOT)
    _scan.start(_music.library_folder())
    _refresh.disabled = true
    queue_redraw()


func _library_ready(files: PackedStringArray) -> void:
    _scan = null
    if _rescan:
        _rescan = false
        if visible:
            _refresh_library()
        return
    if not visible:
        return
    _files = files
    _first = 0
    _sync()


func _sync_library(blocked: bool) -> void:
    _refresh.disabled = _scan != null
    _prev.visible = _files.size() > PAGE_SIZE
    _next.visible = _prev.visible
    _prev.disabled = _first == 0
    _next.disabled = _first + PAGE_SIZE >= _files.size()
    for i in _rows.size():
        var row := _rows[i]
        row.visible = _first + i < _files.size()
        row.disabled = blocked or not row.visible
        if not row.visible:
            row.text = ""
            row.tooltip_text = ""
            row.accessibility_name = ""
            continue
        var path := _files[_first + i]
        var caption := _song_title(path)
        var prefix := "%02d" % (_first + i + 1)
        if path == _music.candidate:
            prefix = "试听"
        elif path == _music.selected:
            prefix = "已选"
        row.text = "  %s    %s" % [prefix, caption]
        row.tooltip_text = path.get_file()
        row.accessibility_name = "试听 " + caption


static func _song_title(path: String) -> String:
    var stem := path.get_file().get_basename()
    var parts := stem.split("-")
    if parts.size() < 3 or parts[0] != "ACE":
        return stem
    var date := parts[1]
    var time := parts[2]
    if date.length() != 8 or time.length() != 6 or not date.is_valid_int() or not time.is_valid_int():
        return stem
    var day := "%s-%s-%s" % [date.left(4), date.substr(4, 2), date.right(2)]
    var clock := "%s:%s:%s" % [time.left(2), time.substr(2, 2), time.right(2)]
    if parts.size() >= 4 and parts[3].length() == 6 and parts[3].is_valid_int():
        clock += "." + parts[3].left(3)
    return "ACE   %s   %s" % [day, clock]


func _page(step: int) -> void:
    var start := _first + step * PAGE_SIZE
    if start < 0 or start >= _files.size():
        return
    _first = start
    _sync()
    if not _rows[0].disabled:
        _rows[0].grab_focus()


func _select_song(slot: int) -> void:
    if not visible or slot < 0 or slot + _first >= _files.size():
        return
    _drag = false
    var path := _files[_first + slot]
    if path == _music.candidate and not _music.loading():
        _music.toggle_preview()
    else:
        _music.preview(path)


static func initial_directory() -> String:
    var folder := Ambient.default_library_folder()
    return folder if Ambient.LibraryScan.open_folder(folder) else Ambient.music_directory()


func _choose() -> void:
    var picker := FileDialog.new()
    picker.access = FileDialog.ACCESS_FILESYSTEM
    picker.file_mode = FileDialog.FILE_MODE_OPEN_FILE
    picker.use_native_dialog = true
    picker.title = "选择配乐"
    picker.add_filter("*.wav,*.mp3,*.ogg", "音频")
    add_child(picker)
    var folder := _start_dir
    if folder.is_empty() or not DirAccess.dir_exists_absolute(folder):
        folder = initial_directory()
    if not folder.is_empty() and DirAccess.dir_exists_absolute(folder):
        picker.current_dir = folder
    picker.file_selected.connect(func(path: String):
        if is_visible_in_tree():
            if _music.preview(path):
                _start_dir = path.get_base_dir()
            elif _music.blocked().is_empty():
                _music.notice.emit("请选择本机 WAV、MP3 或 Ogg Vorbis 文件")
            _restore_focus()
        picker.queue_free())
    picker.canceled.connect(func():
        _restore_focus()
        picker.queue_free())
    picker.popup_centered_ratio(0.7)


func _restore_focus() -> void:
    if is_visible_in_tree():
        (_back if _pick.disabled else _pick).grab_focus()


func _toggle() -> void:
    if not _music.candidate.is_empty():
        _music.toggle_preview()
    elif not _music.builtin_title().is_empty():
        _music.skip_builtin()
    elif _music.selected.is_empty():
        _music.set_enabled(true)
    else:
        _music.preview(_music.selected)


func _apply() -> void:
    if _music.adopt():
        dismiss()


func _builtin() -> void:
    _music.restore_builtin()
    dismiss()


func handle_key(event: InputEventKey) -> void:
    var focus := get_viewport().gui_get_focus_owner()
    var index := _buttons.find(focus)
    match event.keycode:
        KEY_ESCAPE:
            dismiss()
        KEY_UP, KEY_DOWN, KEY_LEFT, KEY_RIGHT, KEY_TAB:
            var delta := -1 if event.keycode in [KEY_LEFT, KEY_UP] or event.shift_pressed else 1
            for i in _buttons.size():
                index = posmod(index + delta, _buttons.size())
                if _buttons[index].is_visible_in_tree() and not _buttons[index].disabled:
                    _buttons[index].grab_focus()
                    break
        KEY_ENTER, KEY_KP_ENTER, KEY_SPACE:
            if not event.echo and index >= 0 and _buttons[index].is_visible_in_tree() and not _buttons[index].disabled:
                _buttons[index].pressed.emit()
        _:
            return
    get_viewport().set_input_as_handled()


func _gui_input(event: InputEvent) -> void:
    if _music.candidate.is_empty() or _music.loading():
        return
    if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT:
        _drag = event.pressed and PLAYHEAD.has_point(event.position)
    if _drag and event is InputEventMouse:
        var fraction: float = (event.position.x - PLAYHEAD.position.x) / PLAYHEAD.size.x
        _music.seek_preview(fraction)
        queue_redraw()
        accept_event()


func _process(delta: float) -> void:
    _elapsed += delta
    if _elapsed >= 0.05:
        _elapsed = 0.0
        queue_redraw()


func _stamp(seconds: float) -> String:
    return "%d:%02d" % [floori(seconds / 60.0), int(seconds) % 60]


func _draw() -> void:
    draw_style_box(_paper, Rect2(Vector2.ZERO, size))
    draw_string(_display, Vector2(20, 33), "氛围音乐", HORIZONTAL_ALIGNMENT_LEFT, -1, 20, Style.INK)
    for y in [51, 502]:
        draw_rect(Rect2(20, y, 330, 1), Color(Style.INK, 0.16))
    draw_rect(Rect2(20, 51, 40, 1), Style.ORANGE)
    var status := _music.blocked()
    if status.is_empty():
        if _music.loading():
            status = "正在读取音频"
        elif not _music.candidate.is_empty():
            status = "已暂停" if _music.stream_paused else ("正在试听" if _music.playing else "试听结束")
        elif not _music.builtin_title().is_empty():
            status = "内置随机播放   ·   Scott Buckley"
        else:
            status = "当前配乐" if _music.enabled() else "氛围音乐已关闭"
    draw_string(_face, Vector2(20, 85), status, HORIZONTAL_ALIGNMENT_CENTER, 330, 15, Style.INK)
    var length := _music.stream.get_length() if _music.stream else 0.0
    var point := _music.get_playback_position() if _music.playing else length
    if _files.is_empty():
        _draw_record(point)
    else:
        draw_string(_face, Vector2(20, 117), "本机曲库  ·  %d 首" % _files.size(), HORIZONTAL_ALIGNMENT_LEFT, 200, 16, Style.INK)
    var x := 328 * clampf(point / maxf(length, 0.001), 0, 1)
    draw_rect(Rect2(21, 327, 328, 2), Color(Style.INK, 0.18))
    draw_rect(Rect2(21, 327, x, 2), Style.ORANGE)
    if not _music.candidate.is_empty():
        draw_circle(Vector2(21 + x, 328), 5, Style.ORANGE, true, -1, true)
    draw_string(_digits, Vector2(20, 356), _stamp(point), HORIZONTAL_ALIGNMENT_LEFT, 330, 15, Style.INK)
    draw_string(_digits, Vector2(20, 356), _stamp(length), HORIZONTAL_ALIGNMENT_RIGHT, 330, 15, Style.INK)
    var hint := "点选曲目试听，采用后保存"
    if _scan:
        hint = "正在查找本机音乐…"
    elif _files.is_empty():
        hint = "暂无 WAV，可导入本地音乐"
    elif not _music.blocked().is_empty():
        hint = "当前无法试听氛围音乐"
    draw_string(_face, Vector2(20, 456), "音乐 / Wubaiji", HORIZONTAL_ALIGNMENT_LEFT, 248, 15, Style.INK)
    draw_string(_face, Vector2(20, 480), hint, HORIZONTAL_ALIGNMENT_LEFT, 248, 14, Color(Style.INK, 0.73))


func _draw_record(point: float) -> void:
    var center := Vector2(185, 180)
    draw_circle(center + Vector2(0, 3), 78, Color(Style.INK, 0.13), true, -1, true)
    draw_circle(center, 78, Style.INK, true, -1, true)
    for i in 12:
        draw_arc(center, 33 + i * 3.5, 0.0, TAU, 96, Color(Style.IVORY, 0.11), 0.7, true)
    for angle in [0.0, PI]:
        draw_arc(center, 52, angle - 1.04, angle - 0.7, 16, Color(Style.IVORY, 0.06), 42.0, true)
    draw_circle(center, 28, Style.ORANGE, true, -1, true)
    draw_circle(center + Vector2.RIGHT.rotated(point * 0.95) * 20.0, 3, Style.IVORY, true, -1, true)
    draw_circle(center, 5, Style.INK, true, -1, true)
