extends CanvasLayer
## Add this layer after the probe, then setup(stage). The host owns routing
## between workspaces. This editor never starts playback or writes the show.
const UI := preload("res://topview/chrome.gd")
const Style := preload("res://hud/style.gd")
const Navigation := preload("res://hud/navigation_layout.gd")
const Drawing := preload("res://topview/canvas.gd")
const Backdrop := preload("res://topview/backdrop.gd")
const Roster := preload("res://topview/roster.gd")
const ProjectedSelection := preload("res://topview/projection.gd")
const Commands := preload("res://topview/commands.gd")
const TOP := 64.0
const RIGHT := 124.0
const BOTTOM := 104.0
const BAR := 42.0

signal closed
signal selection_changed(ids: PackedInt32Array)
signal draft_changed

var plan := preload("res://topview/plan.gd").new()
var canvas: Drawing
var search: LineEdit
var sheet: Control
var linked := false
var _stage: Node
var _commands: Commands
var _roster: Roster
var _projection: ProjectedSelection
var _image: Backdrop
var _header: HBoxContainer
var _search_bar: HBoxContainer
var _filters: HBoxContainer
var _toolbar: ScrollContainer
var _options: ScrollContainer
var _footer: HBoxContainer
var _title: Label
var _stats: Label
var _status: Label
var _live: Label
var _link: Button
var _locate: Button
var _commit: Button
var _undo: Button
var _redo: Button
var _categories := {}
var _tools := {}
var _sections := {}
var _primary: int:
    get:
        return plan.primary
    set(value):
        plan.primary = value
var _observed := -1
var _frame := -1
var _last_size := Vector2.ZERO
var _previous_focus: WeakRef
var _feedback_until := 0
var _reveal: Tween
var _card_hidden := false
var _return_view := {}
var _before_click := PackedInt32Array()


func _init() -> void:
    # This overlay is constructed before the stage has a valid snapshot.
    hide()


func setup(app: Node) -> void:
    _stage = app
    name = "TopView"
    layer = 7
    _processing(false)
    get_viewport().size_changed.connect(_layout)


func _processing(enabled: bool) -> void:
    set_process(enabled)
    set_process_input(enabled)
    set_process_unhandled_key_input(enabled)


func open() -> void:
    if visible or not _stage:
        return
    if _stage.probe.get("searching"):
        _stage.probe.cancel_search()
    if not sheet:
        _build()
    var owner := get_viewport().gui_get_focus_owner()
    _previous_focus = weakref(owner) if owner else null
    var fresh := plan.stale(_stage.probe.index)
    if fresh:
        _bind()
    if linked:
        _toggle_link()
    linked = false
    _layout()
    show()
    _processing(true)
    _follow()
    if fresh:
        canvas.fit()
    elif _primary >= 0:
        canvas.reveal(_primary)
    _sync()
    canvas.grab_focus()
    if _reveal:
        _reveal.kill()
    _reveal = create_tween().set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_OUT)
    _reveal.tween_property(sheet, "modulate:a", 1.0, 0.12).from(0.72)


func close() -> void:
    if not visible:
        return
    if _reveal:
        _reveal.kill()
    canvas.cancel()
    _image.cancel()
    var focused := get_viewport().gui_get_focus_owner()
    if focused and sheet.is_ancestor_of(focused):
        focused.release_focus()
    _processing(false)
    hide()
    _card_visibility()
    if _previous_focus:
        var owner := _previous_focus.get_ref() as Control
        if owner and owner.is_visible_in_tree() and owner.focus_mode != Control.FOCUS_NONE:
            owner.grab_focus()
        _previous_focus = null
    closed.emit()


func selected_ids() -> PackedInt32Array:
    return plan.selected.duplicate()


func export_edits() -> Array[Dictionary]:
    # Draft points and unnamed rows are local. The stage only receives
    # indexed device edits with an existing workbench identity.
    return plan.export_edits(true)


func _bind() -> void:
    _primary = -1
    _observed = -1
    _frame = -1
    plan.bind(_stage.probe.index)
    search.clear()
    _commands.project_key = str(_stage.data.get("sandbox_id", _stage.data.get("name", "stage")))
    _image.reset()
    _set_tool("box")
    _section("")
    _status.text = ""
    _feedback_until = 0
    _return_view = {}


func _build() -> void:
    sheet = Control.new()
    sheet.name = "Paper"
    sheet.theme = UI.theme(_stage.face)
    sheet.mouse_force_pass_scroll_events = false
    sheet.clip_contents = true
    sheet.draw.connect(_paint)
    add_child(sheet)
    canvas = Drawing.new()
    _image = Backdrop.new()
    _commands = Commands.new()
    _roster = Roster.new()
    _projection = ProjectedSelection.new()
    sheet.add_child(canvas)
    canvas.setup(plan, _image)
    canvas.picked.connect(_pick)
    canvas.focus_requested.connect(_double_click)
    canvas.moved.connect(_move)
    canvas.placed.connect(_place)
    canvas.pointed.connect(_pointed)
    canvas.view_changed.connect(_view_changed)
    sheet.add_child(_roster)
    _roster.setup(plan)
    _roster.chosen.connect(_row)
    _roster.focused.connect(_double_click)
    add_child(_projection)
    _projection.setup(plan)
    _projection.theme = sheet.theme
    _projection.camera = _stage.get("camera") as Camera3D
    _header = HBoxContainer.new()
    sheet.add_child(_header)
    _build_header()
    _toolbar = _scroll()
    _build_tools(_toolbar.get_child(0))
    _options = _scroll()
    _commands.setup(_options.get_child(0), plan, canvas)
    _commands.changed.connect(_changed)
    _commands.ordered.connect(_ordered)
    _commands.feedback.connect(_feedback)
    _image.changed.connect(canvas.queue_redraw)
    _build_footer()


func _scroll() -> ScrollContainer:
    var scroll := ScrollContainer.new()
    scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
    scroll.mouse_force_pass_scroll_events = false
    var bar := HBoxContainer.new()
    bar.size_flags_horizontal = Control.SIZE_EXPAND_FILL
    bar.size_flags_vertical = Control.SIZE_SHRINK_CENTER
    scroll.add_child(bar)
    sheet.add_child(scroll)
    return scroll


func _build_header() -> void:
    _title = UI.label(_header, "平面视图")
    _title.add_theme_font_size_override("font_size", 18)
    _filters = HBoxContainer.new()
    _header.add_child(_filters)
    UI.space(_filters)
    var kinds := {"":"全部", "jet":"喷口", "lamp":"灯具", "lift":"升降", "draft":"待配接"}
    for key in kinds:
        var b := UI.button(_filters, kinds[key], _category.bind(key))
        b.toggle_mode = true
        _categories[key] = b
    UI.space(_filters)
    _search_bar = HBoxContainer.new()
    _header.add_child(_search_bar)
    _search_bar.size_flags_horizontal = Control.SIZE_EXPAND_FILL
    search = LineEdit.new()
    search.name = "DeviceSearch"
    search.placeholder_text = "查找设备"
    search.accessibility_name = "搜索设备名称或类型"
    search.tooltip_text = "Ctrl+F 搜索，方向键浏览，回车选中"
    search.max_length = 180
    search.add_theme_constant_override("minimum_character_width", 1)
    search.size_flags_horizontal = Control.SIZE_EXPAND_FILL
    search.clear_button_enabled = true
    search.keep_editing_on_text_submit = true
    search.mouse_force_pass_scroll_events = false
    search.text_changed.connect(_search)
    search.text_submitted.connect(func(_text): _confirm_match())
    _search_bar.add_child(search)
    UI.button(_search_bar, "‹", _step.bind(-1), "上一项")
    UI.button(_search_bar, "›", _step.bind(1), "下一项")
    UI.button(_search_bar, "全选", _all, "选中全部筛选结果   Ctrl+A")
    UI.button(_search_bar, "清空", _clear_selection, "清空选区")
    UI.space(_search_bar)
    _link = UI.button(_header, "三维联看", _toggle_link, "在现场旁保留平面选区")
    _locate = UI.button(_header, "聚焦", _focus, "聚焦主设备   F")
    _commit = UI.button(_header, "送回工程", _submit, "送回已配接设备坐标及其他舞台编辑，退出预览")
    _commit.name = "Commit"
    UI.button(_header, "关闭", close, "关闭平面视图   Esc")


func _build_tools(row: HBoxContainer) -> void:
    var modes := {"box":["框选","向右框选完整点位，向左框选相交点位，Shift 追加，Ctrl 切换"],
        "move":["移动","拖动已选点位，中键或右键平移画布"], "lasso":["套索","沿选区外缘拖动"],
        "ring":["环选","从圆心拖到圆周，正上方起顺时针"], "line":["线选","沿线按拖动方向选择"],
        "spiral":["螺旋","从圆心向外选取并排序"]}
    for key in modes:
        var button := UI.button(row, modes[key][0], _set_tool.bind(key), modes[key][1])
        button.toggle_mode = true
        _tools[key] = button
    UI.space(row)
    var sections := {"order":"选序", "align":"排布", "dimensions":"尺寸", "layout":"布点", "position":"坐标", "group":"分组",
        "image":"底图", "draft":"草稿"}
    for key in sections:
        var button := UI.button(row, sections[key], _section.bind(key))
        button.toggle_mode = true
        _sections[key] = button
    UI.space(row).size_flags_horizontal = Control.SIZE_EXPAND_FILL
    var snap := UI.button(row, "吸附", _snap, "移动和布点时吸附至五分之一格")
    snap.toggle_mode = true
    _undo = UI.button(row, "撤销", _history.bind(false), "撤销   Ctrl+Z")
    _redo = UI.button(row, "重做", _history.bind(true), "重做   Ctrl+Shift+Z")


func _build_footer() -> void:
    _footer = HBoxContainer.new()
    sheet.add_child(_footer)
    _stats = UI.label(_footer, "", true)
    _status = UI.label(_footer, "", true)
    _live = UI.label(_footer, "", true)
    _status.size_flags_stretch_ratio = 1.4
    _live.size_flags_stretch_ratio = 1.55
    for text in [_status, _stats, _live]:
        text.add_theme_font_size_override("font_size", 14)
    UI.button(_footer, "−", _zoom.bind(1.0 / 1.3), "缩小")
    UI.button(_footer, "+", _zoom.bind(1.3), "放大")
    UI.button(_footer, "适配", canvas.fit, "适配筛选结果   Home")
    UI.button(_footer, "选区", canvas.fit.bind(true), "适配选区   Shift+F")


func _layout() -> void:
    if not sheet:
        return
    var view := get_viewport().get_visible_rect().size
    var available := view - Vector2(Navigation.INSET + RIGHT, TOP + BOTTOM)
    var width := minf(available.x, clampf(view.x * 0.29, 348, 480)) if linked else available.x
    sheet.position = Vector2(Navigation.INSET, TOP)
    sheet.size = Vector2(maxf(1, width), maxf(1, available.y))
    _filters.visible = width > 960 and not linked
    _title.size_flags_horizontal = Control.SIZE_EXPAND_FILL if linked else Control.SIZE_FILL
    _title.visible = linked or width >= 620
    _search_bar.visible = not linked
    _header.position = Vector2(14, 9)
    _header.size = Vector2(width - 26, 33)
    _link.text = "展开" if linked else "三维联看"
    _commit.visible = not linked and _stage.has_method("commit_cues")
    _toolbar.visible = not linked
    _options.visible = not linked and not _commands.active.is_empty()
    canvas.dimensions_active = not linked and _commands.active == "dimensions"
    var y := 50.0
    for strip in [_toolbar, _options]:
        if strip.visible:
            strip.position = Vector2(12, y)
            var overflow: bool = strip.get_child(0).get_combined_minimum_size().x > width - 24
            var height := BAR + (13 if overflow else 0)
            strip.size = Vector2(width - 24, height)
            y += height
    _footer.position = Vector2(12, sheet.size.y - 41)
    _footer.size = Vector2(width - 24, 32)
    _status.visible = width >= 660 and not linked
    _live.visible = width >= 860 and not linked
    _roster.visible = width >= 880 and not linked
    var list_width := clampf(roundf(width * 0.185), 202, 300) if _roster.visible else 0.0
    canvas.position = Vector2(0, y)
    canvas.size = Vector2(width - list_width, maxf(1, sheet.size.y - 50 - y))
    _roster.position = Vector2(width - list_width, y)
    _roster.size = Vector2(list_width, canvas.size.y)
    _projection.visible = linked
    _projection.position = sheet.position + Vector2(width, 0)
    _projection.size = Vector2(maxf(1, available.x - width), sheet.size.y)
    _projection.sync(_primary)
    if _last_size != view and visible:
        canvas.fit(not plan.selected.is_empty())
    _last_size = view
    sheet.queue_redraw()


func _paint() -> void:
    sheet.draw_rect(Rect2(Vector2.ZERO, sheet.size), Style.IVORY)
    sheet.draw_rect(Rect2(0, 14, 4, 23), Style.ORANGE)
    if not linked:
        sheet.draw_line(Vector2(12, 49), Vector2(sheet.size.x - 12, 49), Color(Style.INK, 0.16))


func _toggle_link() -> void:
    canvas.cancel()
    _image.cancel()
    linked = not linked
    if linked:
        _return_view = {"zoom":canvas.zoom, "center":canvas.world(canvas.size * 0.5),
            "tool":canvas.tool, "count":plan.points.size()}
        canvas.tool = "box"
    _layout()
    _card_visibility()
    if not linked and not _return_view.is_empty() and _return_view.count == plan.points.size():
        canvas.tool = _return_view.tool
        canvas.zoom = _return_view.zoom
        canvas.offset = canvas.size * 0.5 - _return_view.center * canvas.zoom
        canvas.reveal(_primary)
        canvas.refresh()
    else:
        canvas.fit(not plan.selected.is_empty())
    canvas.grab_focus()


func _card_visibility() -> void:
    # Only suppress the overlapping device card. Keep the existing probe
    # selection and inspector values intact for the return to the stage.
    var card := _stage.probe.get("panel") as Control
    if not card:
        return
    if _stage.probe.selected < 0:
        _card_hidden = false
    elif visible and not linked:
        if card.visible:
            _card_hidden = true
            card.hide()
    elif _card_hidden:
        _card_hidden = false
        card.show()


func _category(key: String) -> void:
    plan.kind = key
    _search(search.text)


func _search(text: String) -> void:
    canvas.cancel()
    plan.filter(text, plan.kind)
    _sync(true)
    if not plan.matches.is_empty():
        canvas.fit()


func _step(direction: int) -> void:
    if not plan.matches.is_empty():
        plan.cursor = posmod(plan.cursor + direction, plan.matches.size())
        _roster.reveal()
        canvas.reveal(plan.current())
        _stats_text()


func _confirm_match() -> void:
    if plan.current() >= 0:
        _row(plan.current(), false, false)


func _all() -> void:
    _pick(plan.matches, false, false)


func _clear_selection() -> void:
    _pick(PackedInt32Array(), false, false)


func _row(id: int, add: bool, toggle: bool) -> void:
    _pick(PackedInt32Array([id]), add or canvas.selects_pivot(id), toggle)
    canvas.reveal(id, true)


func _ordered(ids: PackedInt32Array) -> void:
    if not plan.query.is_empty() or not plan.kind.is_empty():
        plan.filter("", "")
    _pick(ids, false, false)
    canvas.fit(true)


func _pick(ids: PackedInt32Array, add: bool, toggle: bool) -> void:
    var candidate := ids[0] if not ids.is_empty() else -1
    var previous := PackedInt32Array()
    if not add and not toggle and ids.size() == 1 and plan.selected.size() > 1 \
            and plan.rank.has(candidate) and not plan.hidden_selection():
        previous = plan.selected
    plan.select_ids(ids, add, toggle)
    if plan.rank.has(candidate):
        _primary = candidate
    _publish()
    _sync()
    _before_click = previous


func _publish() -> void:
    if _primary >= 0 and _primary < plan.base.size():
        if _stage.probe.selected != _primary:
            _stage.probe.select_device(_primary)
    elif _stage.probe.selected >= 0:
        _stage.probe.clear()
    _observed = _stage.probe.selected
    selection_changed.emit(selected_ids())


func _follow() -> void:
    var current: int = _stage.probe.selected
    if current == _observed:
        return
    _observed = current
    if current >= plan.base.size():
        return
    canvas.cancel()
    if current >= 0 and not plan.matches.has(current):
        plan.filter("", "")
    if not plan.rank.has(current):
        plan.select_ids(PackedInt32Array([current]) if current >= 0 else PackedInt32Array())
    _primary = current
    _sync()
    canvas.reveal(current)
    selection_changed.emit(selected_ids())


func _double_click(id: int) -> void:
    # The first click has already selected one row. A double click on
    # a member focuses it in 3D without discarding the ordered selection.
    if id < plan.base.size() and id == _primary and not _before_click.is_empty():
        plan.select_ids(_before_click)
    _focus_id(id)


func _focus_id(id: int) -> void:
    if id < 0 or id >= plan.base.size():
        _feedback("待配接点尚无三维设备")
        return
    if not plan.rank.has(id):
        _pick(PackedInt32Array([id]), false, false)
    else:
        _primary = id
        _publish()
        _sync()
    if _stage.probe.selected == id:
        if not linked:
            _toggle_link()
        _stage.probe.focus()


func _focus() -> void:
    _focus_id(_primary)


func _set_tool(key: String) -> void:
    if _commands.active == "layout" or _image.active():
        _section("")
    canvas.cancel()
    canvas.tool = key
    for id in _tools:
        _tools[id].set_pressed_no_signal(id == key)


func _section(key: String) -> void:
    canvas.cancel()
    _image.cancel()
    var chosen := key if key != _commands.active else ""
    _commands.show_strip(chosen)
    if chosen == "layout" or canvas.tool == "layout":
        canvas.tool = "layout" if chosen == "layout" else "box"
    for id in _tools:
        _tools[id].set_pressed_no_signal(id == canvas.tool)
    for id in _sections:
        _sections[id].set_pressed_no_signal(id == chosen)
    _layout()


func _move(delta: Vector2) -> void:
    if _commands.can_edit() and plan.move(delta):
        _changed()


func _place(poses: PackedVector2Array) -> void:
    if not _commands.can_edit():
        return
    if plan.apply_positions(poses, plan.selected.is_empty()):
        _changed()
    else:
        _feedback("布点未改变或超出待配接上限")


func _history(redo: bool) -> void:
    canvas.cancel()
    if plan.history(redo):
        _changed()
        canvas.reveal(_primary)


func _changed() -> void:
    _publish()
    _sync()
    _feedback("平面草稿已更新")
    draft_changed.emit()


func _snap() -> void:
    canvas.snap = not canvas.snap


func _zoom(factor: float) -> void:
    canvas.zoom_at(canvas.size * 0.5, factor)


func _sync(keep_cursor := false) -> void:
    _before_click = PackedInt32Array()
    _card_visibility()
    canvas.hover = -1
    if plan.query != search.text.strip_edges():
        search.text = plan.query
    for key in _categories:
        _categories[key].set_pressed_no_signal(key == plan.kind)
    _categories.draft.visible = plan.points.size() > plan.base.size()
    _locate.disabled = _primary < 0 or _primary >= plan.base.size()
    _commit.disabled = not plan.has_layout_edits() or not _stage.data.has("revision")
    _undo.disabled = plan.undo_stack.is_empty()
    _redo.disabled = plan.redo_stack.is_empty()
    var index := plan.matches.find(_primary) if _primary >= 0 else -1
    if index >= 0 and not keep_cursor:
        plan.cursor = index
    canvas.primary = _primary if index >= 0 else -1
    _frame = -1
    if _primary >= 0:
        var point := plan.points[_primary]
        _status.text = "X %.2f    Z %.2f m" % [point.x, point.y]
    else:
        _status.text = ""
    _live.text = ""
    _live.tooltip_text = ""
    _commands.sync()
    _roster.reveal()
    _projection.sync(_primary)
    _stats_text()
    canvas.invalidate()


func _submit() -> void:
    if not _commit.disabled and plan.has_layout_edits() and _stage.has_method("commit_cues") \
            and not plan.stale(_stage.probe.index):
        _stage.commit_cues()


func _stats_text() -> void:
    var n := plan.matches.size()
    var prefix := "%d / %d" % [plan.cursor + 1, n] if n and not plan.query.is_empty() else "%d 台" % n
    _stats.text = "%s   选中 %d" % [prefix, plan.selected.size()]


func _feedback(text: String) -> void:
    _status.text = text
    _feedback_until = Time.get_ticks_msec() + 1800


func _view_changed() -> void:
    _image.set_view(canvas.world(canvas.size * 0.5), canvas.size.x / canvas.zoom)


func _pointed(world: Vector2, id: int) -> void:
    if Time.get_ticks_msec() < _feedback_until:
        return
    if id >= 0:
        _status.text = plan.label(id)
    else:
        _status.text = "X %.2f    Z %.2f m" % [world.x, world.y]


func _process(_delta: float) -> void:
    if not visible:
        return
    if plan.stale(_stage.probe.index):
        _bind()
        _sync()
        canvas.fit()
    _follow()
    if _primary == -1 and not linked:
        return
    var frame := floori(_stage.clock * _stage.data.get("fps", 1.0))
    if linked:
        _projection.update_view(frame != _frame)
    if _frame == frame:
        return
    _frame = frame
    if _live.visible and _primary >= 0 and _primary < plan.base.size():
        var sample: Dictionary = plan.index.read(_primary)
        _live.text = sample.status
        _live.tooltip_text = sample.get("detail", "")


func _input(event: InputEvent) -> void:
    if not visible or not event is InputEventKey or not event.pressed:
        return
    if _key(event):
        get_viewport().set_input_as_handled()


func _key(event: InputEventKey) -> bool:
    var owner := get_viewport().gui_get_focus_owner()
    if owner and not sheet.is_ancestor_of(owner):
        return false
    if owner is LineEdit and owner.has_ime_text():
        if event.keycode == KEY_ESCAPE:
            owner.cancel_ime()
            return true
        return false
    var ctrl := event.ctrl_pressed or event.meta_pressed
    if event.keycode == KEY_ESCAPE:
        if not event.echo:
            _escape(owner)
        return true
    if ctrl and event.keycode == KEY_F:
        if linked:
            _toggle_link()
        search.grab_focus()
        search.select_all()
        return true
    if owner == search and event.keycode in [KEY_UP, KEY_DOWN]:
        _step(1 if event.keycode == KEY_DOWN else -1)
        return true
    if owner is LineEdit or event.alt_pressed:
        return false
    if linked and event.keycode in [KEY_M, KEY_L]:
        return false
    if event.echo and event.keycode not in [KEY_LEFT, KEY_RIGHT, KEY_UP, KEY_DOWN]:
        return true
    if ctrl:
        match event.keycode:
            KEY_A: _all()
            KEY_Z: _history(event.shift_pressed)
            KEY_Y: _history(true)
            _: return false
        return true
    match event.keycode:
        KEY_HOME: canvas.fit()
        KEY_F:
            if event.shift_pressed: canvas.fit(true)
            else: _focus()
        KEY_B: _set_tool("box")
        KEY_M: _set_tool("move")
        KEY_L: _set_tool("lasso")
        KEY_ENTER, KEY_KP_ENTER: _confirm_match()
        KEY_DELETE: _commands.remove_pending()
        KEY_UP, KEY_DOWN: _step(1 if event.keycode == KEY_DOWN else -1)
        _: return false
    return true


func _escape(owner: Control) -> void:
    if canvas.cancel():
        return
    if _image.active():
        _image.cancel()
    elif owner == search and not search.text.is_empty():
        search.clear()
        _search("")
    elif owner is LineEdit:
        if _commands.active == "dimensions":
            _commands.sync()
        canvas.grab_focus()
    elif linked:
        _toggle_link()
    elif not _commands.active.is_empty():
        _section("")
    else:
        close()


func _unhandled_key_input(event: InputEvent) -> void:
    if visible and event is InputEventKey and event.pressed:
        var owner := get_viewport().gui_get_focus_owner()
        if owner and sheet.is_ancestor_of(owner) and (owner is LineEdit or not linked):
            get_viewport().set_input_as_handled()
