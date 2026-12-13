extends SceneTree
## Synthetic display samples. Run headless with --path game and an absolute
## --script path. No installed content, user settings or editor process needed.
const Production := preload("res://studio/production.gd")
const Index := preload("res://probe/device_index.gd")

var checks := 0
var failures := 0


class CountedIndex extends Index:
    var reads := 0

    func read(i: int) -> Dictionary:
        reads += 1
        return super.read(i)


class Fixtures extends Node:
    var _latest := PackedByteArray()
    var _prior_axes := PackedByteArray()
    var _rgb := PackedByteArray()
    var _lift := PackedByteArray()
    var _last := 0
    var _hoist: Node
    var lamps: Node = self


class Stage extends Node:
    var face := ThemeDB.fallback_font
    var clock := 0.0
    var duration := 2.0
    var data := {"fixtures": [], "water_y": 0.0, "fps": 1, "frame_count": 2}
    var basin := Fixtures.new()
    var lamps := Fixtures.new()
    var probe := {"selected": -1, "index": CountedIndex.new()}

    func _init() -> void:
        add_child(basin)
        add_child(lamps)


func _initialize() -> void:
    run.call_deferred()


func check(ok: bool, label: String) -> void:
    checks += 1
    if not ok:
        failures += 1
        push_error(label)


func run() -> void:
    var stage := Stage.new()
    root.add_child(stage)
    var panel := Production.new()
    stage.add_child(panel)
    panel.hide()
    panel.setup(stage)
    var index: CountedIndex = stage.probe.index
    index.setup(stage)
    panel.show()
    check(not panel.is_processing() and panel.cursor == -1, "empty index is idle")
    check(panel._focus.disabled and panel._previous.disabled and panel._next.disabled, "no invalid actions")
    check(index.reads == 0, "empty index never reads -1")
    panel.hide()
    stage.data.fixtures = [{"name": "首台", "position": [1, 0, 2], "family": "two_axis_jet"}]
    stage.data.lamp_count = 2
    stage.data.lift_count = 1
    stage.data.devices = [
        {"name": "水底灯", "position": [3, -1, 0], "lamp_index": 0},
        {"name": "升降灯", "position": [0, 3, 1], "lamp_index": 1, "lift_index": 0,
            "lift_axis": [0, -1, 0], "lift_min_m": 0, "lift_max_m": 5}
    ]
    stage.lamps._rgb = PackedByteArray([0, 0, 0, 255, 0, 0, 255, 0, 0, 0, 255, 0])
    stage.lamps._lift = PackedByteArray([0, 255])
    index.setup(stage)
    panel.show()
    check(panel.cursor == 0 and stage.probe.selected == -1, "preview starts on first without changing selection")
    check(panel._live.status == "无采样" and panel._live.color.a == 0, "missing differs from zero")
    stage.basin._latest = PackedByteArray([0, 0, 0, 0])
    stage.clock = 1.25
    panel._process(0)
    check(panel._live.status.contains("水压 0%") and panel._live.color == Color.BLACK, "explicit zero jet")
    for i in 20:
        panel._process(0)
    check(index.reads == 2, "no repeat reads at stationary clock")
    panel._next.pressed.emit()
    check(panel.cursor == 1 and panel._live.status.contains("亮度 0%"), "lamp black is a valid sample")
    panel._previous.pressed.emit()
    panel._previous.pressed.emit()
    check(panel.cursor == 2 and panel._point.y == 3, "previous wraps, zero travel preserved")
    check(panel._live.color == Color.RED and panel._live.level == 0, "independent colour and motion")
    var before := index.reads
    panel._header.pressed.emit()
    check(not panel.is_processing() and not panel._body.visible, "collapsed preview stops")
    stage.lamps._last = 1
    await process_frame
    check(index.reads == before, "no hidden reads")
    panel._header.pressed.emit()
    check(panel.cursor == 2 and panel._point.y == -2, "reopen reads the moving position at the same clock")
    check(panel._live.color == Color.GREEN and panel._live.level == 1, "maximum travel")
    panel._next.pressed.emit()
    check(panel.cursor == 0 and stage.probe.selected == -1, "next wraps without selecting")
    stage.clock = 2.01
    stage.basin._latest = PackedByteArray([255, 0, 0, 255])
    panel._process(0)
    check(panel._live.level == 1 and panel._live.color == Color.BLUE, "playback wrap")
    panel.hide()
    before = index.reads
    await process_frame
    check(not panel.is_processing() and index.reads == before, "closed preview stops")
    stage.probe.selected = 1
    panel.show()
    check(panel.cursor == 1 and panel._live.color == Color.RED, "reopen follows selection")
    panel.focus_filter()
    panel.query.text = "升降灯"
    panel.query.text_changed.emit(panel.query.text)
    check(panel.cursor == 2 and panel._matches.size() == 1, "exact name uses the device index")
    check(stage.probe.selected == 1 and panel._next.disabled, "a filter has no selection side effects")
    panel.query.text = "missing"
    panel.query.text_changed.emit(panel.query.text)
    check(panel.cursor == -1 and not panel.is_processing() and panel._focus.disabled, "no fallback to an unrelated device")
    var escape := InputEventKey.new()
    escape.keycode = KEY_ESCAPE
    check(panel.handle_filter_key(escape) and panel.cursor == 1, "cancel a failed search and restore original preview")
    panel.query.text = "灯"
    panel.query.text_changed.emit(panel.query.text)
    panel._next.pressed.emit()
    check(panel.query.has_focus() and panel.cursor == 2, "filtered navigation retains focus")
    panel.hide()
    stage.probe.selected = -1
    panel.show()
    check(panel.cursor == 2 and panel.query.text == "灯", "cue handoff preserves temporary preview")
    panel.hide()
    stage.probe.selected = 99
    panel.show()
    check(panel.cursor == 0 and stage.probe.selected == 99, "invalid selection falls back locally")
    stage.free()
    print("STUDIO_PRODUCTION checks=", checks, " failures=", failures)
    quit(1 if failures else 0)
