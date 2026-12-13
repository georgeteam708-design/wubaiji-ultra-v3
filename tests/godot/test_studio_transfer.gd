extends SceneTree
## Synthetic converter replies. Use a temporary directory when running
## outside the isolated desktop harness. No process, project or real dialog.

const PROJECT := "转换 样本.dmxt"
const ORIGINAL := "原始工程.dmxt"
var _checks := 0
var _failures := 0


class Studio extends "res://studio.gd":
    var launches: Array[PackedStringArray] = []
    var reloads: Array[Array] = []
    var launch_ok := true

    func _launch(args: PackedStringArray) -> int:
        launches.append(args)
        return OS.get_process_id() if launch_ok else -1

    func _reload_scene() -> Error:
        reloads.append(get_tree().get_meta("stage_transfer", []))
        return FAILED


class Workshop extends RefCounted:
    var attempts := 0
    var can_save := true

    func prepare_leave() -> bool:
        attempts += 1
        return can_save


class Hud extends CanvasLayer:
    var screen := Control.new()
    var panel := Control.new()
    var notices: Array[String] = []

    func notice(message: String) -> void:
        notices.append(message)


class Host extends Node:
    var hud := Hud.new()
    var root := "res://content"
    var data := {"name": "转换回归"}
    var workshop := Workshop.new()
    var prompt: ConfirmationDialog
    var dirty := true
    var prompts := 0
    var building := false
    var orbit: Node
    var probe := {"selected": -1, "index": {"rows": []}}

    func confirm_leave(callback: Callable) -> void:
        if not workshop.prepare_leave():
            return
        if not dirty:
            callback.call()
            return
        prompts += 1
        prompt = ConfirmationDialog.new()
        prompt.confirmed.connect(callback)
        add_child(prompt)


var _host := Host.new()
var _studio := Studio.new()
var _temporary: DirAccess


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(label)


func _reply(extension: String) -> String:
    var launched := _studio.launches.size()
    var prompts := _host.prompts
    var saves := _host.workshop.attempts
    _studio.prepare(PROJECT)
    var ticket := _studio.busy
    var id := ticket.get_file()
    var path := ticket + extension
    _studio.prepare("重复.dmxt")
    _check(_studio.launches.size() == launched + 1 and _studio.busy == ticket,
        "Only one conversion may run")
    _check(_studio.launches.back() == PackedStringArray(["--prepare-stage", PROJECT, "--stage-id", id]),
        "Converter receives the matching ticket")
    _check(_studio._load.disabled and not _studio._poll.is_stopped(), "Polling locks Open")
    _check(_host.prompts == prompts and _host.workshop.attempts == saves, "No early leave")
    if id.length() != 32 or not id.is_valid_hex_number(false) or ticket != "user://inbox/" + id \
            or FileAccess.file_exists(path):
        _check(false, "Unsafe or duplicate ticket")
        return ""
    if _temporary:
        _studio.busy = _temporary.get_current_dir().path_join(id)
        path = _studio.busy + extension
    var reply := FileAccess.open(path, FileAccess.WRITE)
    if not reply:
        _check(false, "Could not create synthetic converter reply")
        return ""
    reply.store_string("{}" if extension == ".json" else "转换失败")
    reply.close()
    _studio._check()
    return path


func _released(path: String) -> void:
    _check(_studio.busy.is_empty() and not _studio._load.disabled and _studio._poll.is_stopped(),
        "Conversion unlocks Open and stops polling")
    _check(not has_meta("stage_transfer") and _studio.source == ORIGINAL, "Original stage retained")
    if not path.is_empty():
        _check(not FileAccess.file_exists(path), "Reply removed")
        if FileAccess.file_exists(path):
            DirAccess.remove_absolute(ProjectSettings.globalize_path(path))


func _finish(action: String) -> void:
    var prompts := _host.prompts
    var saves := _host.workshop.attempts
    var reloads := _studio.reloads.size()
    _host.workshop.can_save = action != "save_failed"
    var path := _reply(".json")
    _check(_host.workshop.attempts == saves + 1, "Sandbox preflight once after conversion")
    if action == "save_failed":
        _check(_host.prompts == prompts and _studio.reloads.size() == reloads and _host.dirty,
            "Sandbox failure retains timeline without prompting")
        _released(path)
        return
    var dialog := _host.prompt
    _check(_host.prompts == prompts + 1 and is_instance_valid(dialog), "One prompt after conversion")
    if is_instance_valid(dialog):
        var launched := _studio.launches.size()
        _studio._check()
        _studio.prepare("重复.dmxt")
        _check(_host.prompts == prompts + 1 and _studio.launches.size() == launched
            and _studio._load.disabled and _studio._poll.is_stopped(),
            "Waiting for user choice keeps the ticket locked")
        if action == "cancel":
            dialog.canceled.emit()
            _released(path)
            _studio.prepare("重试.dmxt")
            var active := _studio.busy
            dialog.free()
            _check(not active.is_empty() and _studio.busy == active,
                "Late tree_exited from cancellation cannot discard a newer ticket")
            _studio._cancel_transfer(active)
        elif action == "exit":
            dialog.free()
        else:
            dialog.confirmed.emit()
            dialog.free()
    _released(path)
    _check(_host.workshop.attempts == saves + 1, "No repeated preflight")
    _check(_studio.reloads.size() == reloads + int(action == "reload_failed"), "Reload only after save")
    _check(_host.dirty, "No implicit cue commit")
    if action == "reload_failed":
        _check(not _studio.reloads.is_empty() and _studio.reloads.back() == [path, PROJECT],
            "Scene loader receives the intended project and ticket")


func _synchronous() -> void:
    _host.dirty = false
    var prompts := _host.prompts
    var loads := _studio.reloads.size()
    var path := _reply(".json")
    _released(path)
    _check(_host.prompts == prompts and _studio.reloads.size() == loads + 1,
        "A clean timeline accepts synchronously with no dialog")


func _run() -> void:
    var inbox := ProjectSettings.globalize_path("user://inbox").replace("\\", "/")
    var args := OS.get_cmdline_user_args()
    if args.is_empty() or not inbox.begins_with(args[0].path_join("app/")):
        _temporary = DirAccess.create_temp("studio_transfer")
        if not _temporary:
            quit(1)
            return
    elif DirAccess.make_dir_recursive_absolute(inbox) != OK:
        push_error("An isolated test inbox is required")
        quit(1)
        return
    root.add_child(_host)
    _host.add_child(_host.hud)
    _host.hud.add_child(_host.hud.screen)
    _host.hud.screen.add_child(_host.hud.panel)
    _host.hud.screen.theme = Theme.new()
    _host.add_child(_studio)
    _studio.setup(_host, ORIGINAL, false)
    _studio.launch_ok = false
    _studio.prepare(PROJECT)
    _released("")
    _studio.launch_ok = true
    _released(_reply(".error"))
    _check(_host.prompts == 0 and _host.workshop.attempts == 0 and _host.dirty,
        "Converter errors leave the sandbox and timeline untouched")
    for action in ["cancel", "exit", "save_failed", "reload_failed"]:
        _finish(action)
    _synchronous()
    _host.free()
    print("STUDIO_TRANSFER checks=", _checks, " failures=", _failures)
    quit(0 if _failures == 0 else 1)
