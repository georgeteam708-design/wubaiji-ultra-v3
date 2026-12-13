extends SceneTree
## No 3D assets required. Drive the same property editor used by the 3D picker.
const Settings := preload("res://probe/settings.gd")

class Host extends Node:
    var face := ThemeDB.fallback_font
    var refreshes := 0
    var sent := 0
    var hud := self

    func notice(_reason: String) -> void:
        pass

    func refresh_equipment() -> void:
        refreshes += 1

    func commit_cues() -> void:
        sent += 1


var _errors := 0
var _checks := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        push_error(label)
        _errors += 1


func _run() -> void:
    var host := Host.new()
    root.add_child(host)
    var panel := Settings.new()
    host.add_child(panel)
    panel.setup(host)
    var nozzle := {"id":"nozzle", "position":[0.0,11.43991,-3.96307],
        "anchor_position":[-15.03983,9.08891,-3.96307], "max_height_m":15.0, "nozzle_radius_m":0.012345678901234}
    var original := nozzle.duplicate(true)
    var row := {"kind":"jet", "origin":Vector3(0,11.43991,-3.96307), "type":"喷口", "source":nozzle}
    panel.present(row)
    _check(panel.height.visible, "complete fixture is editable")
    panel.height.text = "250.000001"
    panel._sync()
    _check(panel._apply.disabled and panel._send.disabled, "just over upper height is not rounded down")
    panel.height.text = "250"
    panel.diameter.text = "1000.00001"
    panel._sync()
    _check(panel._apply.disabled and panel._send.disabled, "just over diameter is not rounded down")
    _check(not panel._commit() and host.refreshes == 0, "invalid value rejected before refresh")
    _check(panel._coordinates() == "X -15.04    Y 9.09    Z -3.96  m", "authored mounting coordinates")
    panel._revert()
    panel.height.text = "250"
    _check(panel._commit(), "accept maximum height")
    _check(nozzle.nozzle_radius_m == original.nozzle_radius_m, "keep untouched radius at source precision")
    _check(panel.export_edits() == [{"id":"nozzle", "height_m":250.0}], "height alone never authors diameter")
    panel.diameter.text = "1000"
    _check(panel._commit() and nozzle.nozzle_radius_m == 0.5, "accept maximum diameter")
    _check(panel.export_edits() == [{"id":"nozzle", "height_m":250.0, "nozzle_radius_m":0.5}],
        "retain both independent changes")
    panel.height.text = "15"
    _check(panel._commit() and panel.export_edits() == [{"id":"nozzle", "nozzle_radius_m":0.5}],
        "restoring height leaves a diameter edit")
    panel.diameter.text = String.num(original.nozzle_radius_m * 2000.0, 10)
    _check(panel._commit() and not panel.dirty() and nozzle == original,
        "retyping the original diameter preserves full precision and provenance")
    panel.diameter.text = "0"
    _check(panel._commit() and panel.export_edits() == [{"id":"nozzle", "nozzle_radius_m":0.0}],
        "explicit radius zero survives without a height override")
    panel._revert()
    _check(not panel.dirty() and nozzle == original, "revert missing authored flag exactly")
    panel.height.text = "0"
    panel.diameter.text = "0"
    panel._submit()
    _check(host.sent == 1 and panel.dirty(), "explicit zeros can be submitted")
    var pending := panel.export_edits().duplicate(true)
    _check(pending == [{"id":"nozzle", "height_m":0.0, "nozzle_radius_m":0.0}], "submit both zeros")
    for source in [
        {}, {"id":" ", "max_height_m":5, "nozzle_radius_m":0.1},
        {"id":"missing radius", "max_height_m":5}, {"id":"missing height", "nozzle_radius_m":0.1},
        {"id":"wrong type", "max_height_m":"5", "nozzle_radius_m":0.1},
        {"id":"nonfinite", "max_height_m":NAN, "nozzle_radius_m":0.1},
        {"id":"null", "max_height_m":0.0, "nozzle_radius_m":null}
    ]:
        panel.present({"kind":"jet","source":source,"origin":Vector3(1,2,3)})
        _check(not panel.height.visible and not panel.diameter.visible, "incomplete outlet is read only")
        _check(panel._coordinates() == "X 1.00    Y 2.00    Z 3.00  m", "missing anchor uses picked origin")
        panel._submit()
        panel._revert()
        _check(host.sent == 1 and panel.export_edits() == pending, "read-only object cannot submit another edit")
    panel.present({"kind":"lamp","source":{"position":[2,3,4]}})
    _check(not panel._apply.visible and panel._coordinates().contains("Y 3.00"), "legacy device position")
    panel.present(row)
    _check(panel.height.text.is_valid_float() and panel.height.text.to_float() == 0.0
        and panel.diameter.text.is_valid_float() and panel.diameter.text.to_float() == 0.0,
        "read-only fallback does not lose edits")
    panel._revert()
    _check(nozzle == original and panel.export_edits().is_empty(), "restore after switching selection")
    host.free()
    print("PROBE SETTINGS checks=",_checks," failures=",_errors)
    quit(1 if _errors else 0)
