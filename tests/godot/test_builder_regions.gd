extends SceneTree
## godot --headless --disable-crash-handler --log-file <temporary log> --path game --script <absolute script path>
const Bar := preload("res://sandbox/bar.gd")
const Arrangement := preload("res://sandbox/arrangement.gd")
const SCREENS := [Vector2i(1600,900), Vector2i(1920,1080), Vector2i(1536,864),
    Vector2i(1440,810), Vector2i(1366,768), Vector2i(1280,720), Vector2i(1152,648),
    Vector2i(1024,768), Vector2i(1024,576), Vector2i(820,400),
    Vector2i(692,390), Vector2i(691,390), Vector2i(640,360), Vector2i(480,400),
    Vector2i(375,667), Vector2i(320,320), Vector2i(320,240), Vector2i(320,220), Vector2i(1600,900)]
var _view := SubViewport.new()
var _bar := Bar.new()
var _panel := Arrangement.new()
var _commands := []
var _checks := 0
var _failures := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, message: String) -> void:
    _checks += 1
    if not ok:
        if _failures < 8:
            push_error("%s %s %s" % [_view.size, _panel.mode(), message])
        _failures += 1


func _run() -> void:
    _view.size = SCREENS[0]
    root.add_child(_view)
    var layer := CanvasLayer.new()
    _view.add_child(layer)
    layer.add_child(_bar)
    layer.add_child(_panel)
    var catalog: Array[Dictionary] = []
    for category: String in Bar.GROUPS:
        if category == "common":
            continue
        for i in (17 if category == "jet" else 2):
            var key := category if i == 0 else category + str(i)
            catalog.append({"kind":"terrain" if category == "terrain" else "device",
                "key":key, "title":key, "category":category})
    _bar.setup(null, catalog)
    _bar.sync("jet", 330, 0.0, 1.0, true, true, true)
    _panel.setup(null)
    _panel.command.connect(_commands.append)
    _panel.sync(true, "双轴喷头", null, Vector3.ONE, 0.0, 1.0)
    _check(Bar.HUD == 62.0, "HUD reserved")
    _check(_panel.position == Vector2(1310, 72), "desktop single placement preserved")
    _check(_bar._dock.get_rect() == Rect2(164,774,1272,116), "desktop shelf preserved")
    var paused := ["circle", "path"]
    _panel.set_paused(paused)
    paused.clear()
    _check(_panel._paused == ["circle","path"], "paused modes use an independent snapshot")
    _panel._show_metric = true
    for screen: Vector2i in SCREENS:
        _view.size = screen
        await process_frame
        _test_shelf()
        for key in ["jet", "light"]:
            _panel.set_item(key, 330)
            _panel._show_metric = key == "jet"
            _panel.sync(true, key, null, Vector3.ONE, 0.0, 1.0)
            for button in ["Curve", "Circle", "Path", "Single"]:
                _click(_panel.get_node(button))
                var index := ["Single","Curve","Circle","Path"].find(button)
                _check(_panel.mode() == Arrangement.MODES[index], "mode " + button)
                if screen.x >= 1280:
                    _check(_panel._expanded == (key == "jet"), "restored metric view")
                    for field in Arrangement.ROWS[index]:
                        _check(_panel._edits[field].is_visible_in_tree(), "full-size parameter")
                if screen.y >= 320 and index >= 2:
                    var primary: Array = [5, 6] if index == 2 else [7]
                    for field in primary:
                        _check(_panel._edits[field].is_visible_in_tree(), "primary geometry parameter")
                _regions()
                if index >= 2 and screen.y >= 240:
                    _click(_panel.get_node("Clear"))
                    _click(_panel.get_node("Apply"))
                    _check(_commands == ["clear", "apply"], "both draft actions reached")
                    _commands.clear()
    _panel.set_paused([])
    _check(_panel._paused.is_empty(), "paused indicators cleared")
    print("Builder regions sizes=", SCREENS.size(), " checks=", _checks, " failures=", _failures)
    quit(1 if _failures else 0)


func _test_shelf() -> void:
    _click(_bar._dock.get_node("tab_jet"))
    var reached := {}
    for page in 10:
        _children(_bar._dock)
        for key in _bar.visible_keys():
            reached[key] = true
        if not _bar._arrows[1].visible:
            break
        _click(_bar._arrows[1])
        if _bar._offset == 0:
            break
    _check(reached.size() == 17, "all pages reachable")
    _bar.sync("jet16", 330, 0.0, 1.0, true, true, true)
    _check("jet16" in _bar.visible_keys(), "selection revealed")
    _bar.sync("@edit", 330, 0.0, 1.0, true, true, true)
    _check(_bar.visible_keys().is_empty(), "collapsed")
    _children(_bar._dock)
    _click(_bar._dock.get_node("tab_light"))
    _check(_bar._group == "light" and _bar.visible_keys().size() == 2, "reopen from edit")
    _bar.sync("jet", 330, 0.0, 1.0, true, true, true)


func _regions() -> void:
    var screen := Vector2(_view.size)
    var dock := _bar._dock.get_global_rect()
    var panel := _panel.get_global_rect()
    _check(_panel.is_visible_in_tree() and panel.position.y >= Bar.HUD, "visible below HUD")
    _check(panel.size.x <= 300 and panel.end.x <= screen.x, "right region")
    if screen.x >= 1024:
        var regions := Bar.Navigation.regions(screen)
        var area := Bar.navigation_area(screen)
        var camera: Rect2 = regions.Area
        var baseline := Rect2(Vector2(screen.x - 290, 72), panel.size)
        if not baseline.intersects(camera.merge(regions.Photo).grow(8.0)):
            _check(panel == baseline, "no shift without obstruction")
        _check(area.position.x == Bar.Navigation.INSET and area.end.x == regions.Area.position.x,
            "lateral navigation clearance")
        _check(area.position.y == 0 and area.end.y == screen.y, "full-height navigation area")
        for id in regions:
            _check(not dock.intersects(regions[id]), "shelf clear of " + id)
            _check(not panel.intersects(regions[id]), "panel clear of " + id)
    _check(dock.position.y >= screen.y - 160 and dock.end.y <= screen.y, "bottom region")
    _check(panel.end.y <= dock.position.y, "regions separated")
    _check(screen.y - dock.position.y == Bar.bottom_reserve(screen), "reservation matches shelf")
    _children(_panel)


func _children(parent: Control) -> void:
    var boxes: Array[Rect2] = []
    for child: Control in parent.get_children():
        if not child.is_visible_in_tree():
            continue
        var box := child.get_global_rect()
        _check(parent.get_global_rect().encloses(box), "enclosed " + child.name)
        for other in boxes:
            _check(not other.intersects(box), "no overlap " + child.name)
        boxes.append(box)
        _hover(child)


func _hover(control: Control) -> void:
    var motion := InputEventMouseMotion.new()
    motion.position = control.get_global_rect().get_center()
    motion.global_position = motion.position
    _view.push_input(motion, true)
    _check(_view.gui_get_hovered_control() == control, "hit " + control.name)


func _click(button: Button) -> void:
    _check(button.is_visible_in_tree(), "visible " + button.name)
    if not button.is_visible_in_tree():
        return
    _hover(button)
    for down in [true, false]:
        var event := InputEventMouseButton.new()
        event.position = button.get_global_rect().get_center()
        event.global_position = event.position
        event.button_index = MOUSE_BUTTON_LEFT
        event.pressed = down
        _view.push_input(event, true)
