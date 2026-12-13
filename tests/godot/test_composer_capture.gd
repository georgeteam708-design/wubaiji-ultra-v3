extends SceneTree
## Exercise the same capture action used by the embedded composer. No stage,
## real project, hardware, or user configuration is required.
const Vault := preload("res://composer/vault.gd")
const PATCH := {"profiles": [{"R": 0, "B": 1}, {"dimmer": 0}, {"R": 0, "B": 1, "dimmer": 2}],
    "fixtures": [["left", 2, 11, 0], ["right", 3, 11, 0], ["lamp", 3, 34, 1],
        ["lift", 4, 51, 1], ["rgb", 4, 60, 2]]}
const ENTRIES := [
    {"id": "red", "fixture_ids": ["left"], "channel_values": {"R": 201}},
    {"id": "blue", "fixture_ids": ["right"], "channel_values": {"B": 90}},
    {"id": "both", "fixture_ids": ["left", "right"], "channel_values": {"R": 255},
        "channels": [[2, 11, 0], [3, 11, 77]]},
    {"id": "all", "channel_values": {"B": 15}},
    {"id": "raw", "channels": [[2, 12, 180], [3, 12, 191]]},
]
var _checks := 0
var _failed := 0
var _panel := Vault.new()


class Samples extends RefCounted:
    var rows := [{"kind": "lamp", "source": {"id": "lamp"}}, {"kind": "lift", "source": {"id": "lift"}},
        {"kind": "lamp", "source": {"id": "rgb"}}]
    var reads := 0

    func read(i: int) -> Dictionary:
        reads += 1
        return {"color": [Color8(64, 64, 64), Color.BLACK, Color8(33, 0, 11)][i], "level": 1.0}


class Host extends Node:
    var face := ThemeDB.fallback_font
    var data := {}
    var probe := {"selected": -1, "index": Samples.new()}


func _check(ok: bool, message: String) -> void:
    _checks += 1
    if not ok:
        _failed += 1
        push_error(message)


func _store(ids: Array, gain: int, targets: Array) -> Dictionary:
    _panel.release_all()
    _panel.set_fixture_ids(targets)
    _panel.get_node("Library/Master").committed.emit(float(gain))
    for id in ids:
        _panel.trigger(id)
    var identity := _panel.capture()
    if not identity:
        return {}
    var entry := _panel.model.scene(identity)
    _check(_panel.export_changes().upsert == [entry], "single native upsert")
    _panel.undo()
    _check(not _panel.dirty(), "one undo removes only the capture")
    return entry


func _run() -> void:
    var host := Host.new()
    host.data = {"vault": JSON.parse_string(JSON.stringify({"capture": PATCH, "entries": ENTRIES}))}
    var original := host.data.duplicate(true)
    root.add_child(host)
    host.add_child(_panel)
    _panel.setup(host)
    await process_frame
    var mixed := _store(["red", "blue"], 100, [])
    _check(mixed.get("channels") == [[2, 11, 201], [2, 12, 0], [3, 11, 0], [3, 12, 90]],
        "red and blue cannot leak into one another on replay")
    _check(mixed.get("channel_values") == {"R": 201, "B": 90}, "logical edits remain available")
    if OS.get_cmdline_user_args().has("--emit-draft"):
        print("CAPTURE_DRAFT ", JSON.stringify(mixed))
    var scoped := _store(["red", "both", "blue"], 50, ["right"])
    _check(scoped.get("fixture_ids") == ["right"] and scoped.get("channels") == [[3, 11, 39], [3, 12, 45]],
        "selection isolates the intended universe, including half-up master rounding")
    _check(scoped.get("channel_values") == {"R": 39, "B": 45}, "knobs match effective selected levels")
    var zero := _store(["both"], 100, ["left"])
    _check(zero.get("channels") == [[2, 11, 0]] and zero.get("channel_values") == {"R": 0},
        "explicit zero overrides aggregate maximum")
    var combined := _store(["red", "both", "all"], 100, ["right", "left"])
    _check(combined.get("fixture_ids") == ["right", "left"], "ordered selection survives capture")
    _check(combined.get("channels") == [[2, 11, 201], [2, 12, 15], [3, 11, 77], [3, 12, 15]],
        "strongest level wins between scenes, after per-address overrides")
    _check(_store(["red"], 100, ["right"]).is_empty(), "no overlap never expands to another device")
    _check(_store(["all"], 100, ["stale"]).is_empty(), "stale selection never becomes global")
    var raw := _store(["raw"], 100, ["right"])
    _check(raw.get("fixture_ids") == ["right"] and raw.get("channels") == [[3, 12, 191]]
        and raw.get("channel_values") == {}, "address-only scene keeps explicit selection and active mask")
    _check(host.probe.index.reads == 0, "active effects never resample the stage")
    var dark := _store(["blue"], 0, ["right"])
    _check(dark.get("channels") == [[3, 12, 0]] and dark.get("channel_values") == {"B": 0},
        "zero master preserves explicit channels")
    var lamps := _store([], 100, ["lift", "lamp", "rgb"])
    _check(lamps.get("channels") == [[3, 34, 64], [4, 51, 0], [4, 60, 33], [4, 61, 11], [4, 62, 255]],
        "dimmer-only heads use sampled brightness, RGB uses already dimmed color, lift travel is ignored")
    _check(lamps.get("fixture_ids") == ["lift", "lamp", "rgb"], "stage preserves plan order")
    var half := _store([], 50, ["lamp"])
    _check(half.get("channels") == [[3, 34, 32]] and half.get("channel_values") == {"dimmer": 32},
        "stage master applied once, dimmer-only lamp never writes synthetic RGB")
    _check(host.probe.index.reads == 4 and host.data == original, "only target samples read, source immutable")
    host.data.vault.erase("capture")
    _panel.setup(host)
    var notices := []
    _panel.notice.connect(func(message): notices.append(message))
    _check(_store(["both"], 100, ["left"]).is_empty() and not _panel.dirty(),
        "cannot infer an individual level from an unmapped multi-device recording")
    _check(notices.size() == 1 and notices[0].contains("清空选区"), "offers an actionable recovery")
    var legacy := _store(["both"], 100, ["right", "left"])
    _check(legacy.get("channels") == [[2, 11, 0], [3, 11, 77]], "unmapped whole scenes retain raw addresses")
    var logical := _store(["red"], 50, ["left"])
    _check(logical.get("channel_values") == {"R": 101} and logical.get("channels") == [],
        "unmapped logical controls remain useful")
    host.free()
    await process_frame
    print("COMPOSER_CAPTURE checks=", _checks, " failures=", _failed)
    quit(1 if _failed else 0)


func _initialize() -> void:
    _run.call_deferred()
