extends SceneTree
## Dummy audio only. Pass -- local-ace to inspect one generated WAV without copying it.
const Page := preload("res://hud/music.gd")
const Soundtrack := preload("res://soundtrack.gd")


class TestMusic extends "res://ambient.gd":
    var folder := ""

    func library_folder() -> String:
        return folder if not folder.is_empty() else super.library_folder()


class Host extends Control:
    var music := TestMusic.new()
    var face := ThemeDB.fallback_font
    var hud := {"display_face": face, "latin_face": face}


var _host := Host.new()
var _page := Page.new()
var _track := Soundtrack.new()
var _prefs := ConfigFile.new()
var _checks := 0
var _failures := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(condition: bool, message: String) -> void:
    _checks += 1
    if not condition:
        _failures += 1
        push_error(message)


func _settle() -> void:
    var deadline := Time.get_ticks_msec() + 5000
    while (_page._scan or _host.music._busy or _track._loading) and Time.get_ticks_msec() < deadline:
        await process_frame
    _check(not _page._scan and not _host.music._busy and not _track._loading, "pending library job")


func _key(code: Key) -> void:
    var event := InputEventKey.new()
    event.keycode = code
    event.pressed = true
    _page.handle_key(event)


func _sample(path: String) -> void:
    var wav := AudioStreamWAV.new()
    wav.mix_rate = 8000
    wav.format = AudioStreamWAV.FORMAT_16_BITS
    var bytes := PackedByteArray()
    bytes.resize(32000)
    wav.data = bytes
    _check(wav.save_to_wav(path) == OK, "create synthetic WAV")


func _local_ace() -> void:
    _page.open()
    await _settle()
    var files := _page._files
    var slot := -1
    var count := 0
    for i in files.size():
        if files[i].get_file().begins_with("ACE-"):
            count += 1
            if slot < 0:
                slot = i
    _check(slot >= 0, "no generated WAV in system music directory")
    if slot < 0:
        return
    var source := files[slot]
    _check(source.get_base_dir() == Page.initial_directory(), "file picker and library agree")
    var digest := FileAccess.get_sha256(source)
    var stamp := FileAccess.get_modified_time(source)
    while slot >= _page._first + Page.PAGE_SIZE:
        _page._next.pressed.emit()
    _page._rows[slot - _page._first].pressed.emit()
    await _settle()
    var music := _host.music
    _check(music.candidate == source and music.playing and music.stream is AudioStreamWAV, "ACE playback")
    if music.stream is AudioStreamWAV:
        print("ACE songs=", count, " rate=", music.stream.mix_rate, " seconds=", music.stream.get_length())
    _page._listen.pressed.emit()
    _check(music.stream_paused, "pause local recording")
    _page._listen.pressed.emit()
    _check(not music.stream_paused and music.playing, "resume local recording")
    _page._back.pressed.emit()
    _check(not music.playing and not _track.has_source(), "preview return leaves programme alone")
    _check(not _prefs.has_section("ambient"), "no automatic adoption")
    _check(not digest.is_empty() and digest == FileAccess.get_sha256(source), "input unchanged")
    _check(stamp == FileAccess.get_modified_time(source), "modification time unchanged")


func _synthetic() -> void:
    var music := _host.music
    var folder := ProjectSettings.globalize_path("user://library_%d_%d" % [OS.get_process_id(), Time.get_ticks_usec()])
    music.folder = folder
    _page.open()
    await _settle()
    _check(_page._files.is_empty() and not _page._pick.disabled, "manual import when folder absent")
    _check(not DirAccess.dir_exists_absolute(folder), "discovery never creates the folder")
    if DirAccess.make_dir_absolute(folder) != OK:
        _check(false, "create test folder")
        return
    var nested := folder.path_join("ignore.wav")
    DirAccess.make_dir_absolute(nested)
    var inner := nested.path_join("nested.wav")
    _sample(inner)
    var files := PackedStringArray()
    for i in 5:
        var path := folder.path_join("ACE-20260101-12000%d-000000-preview.wav" % i)
        _sample(path)
        files.append(path)
    var other := folder.path_join("other.mp3")
    var output := FileAccess.open(other, FileAccess.WRITE)
    output.close()
    _page._refresh.pressed.emit()
    _page.dismiss()
    _page.open()
    await _settle()
    _check(_page._files.size() == 5 and _page._files[0] == files[4], "direct WAV children in date order")
    _check(_page._rows[0].text.contains("12:00:04"), "readable timestamp")
    _check(_page._rows[0].get_rect().end.x <= _page.size.x, "timestamp fits card")
    _check(not music.playing and not music.listening(), "discovery alone is silent")
    _page._next.pressed.emit()
    _check(_page._first == 3 and not _page._rows[2].visible, "short last page")
    _check(_page._rows[0].has_focus(), "keyboard follows page")
    _key(KEY_DOWN)
    _key(KEY_DOWN)
    _check(_page._prev.has_focus(), "hidden row skipped by keyboard")
    _key(KEY_ENTER)
    _check(_page._first == 0 and _page._rows[0].has_focus(), "previous page by keyboard")
    _page._next.pressed.emit()
    _key(KEY_ENTER)
    await _settle()
    _check(music.candidate == files[1] and music.playing, "keyboard preview")
    _page._listen.pressed.emit()
    _check(music.stream_paused, "pause")
    _key(KEY_ESCAPE)
    _check(not _page.visible and not music.playing and not music.listening(), "escape restores initial silence")
    _check(not _prefs.has_section("ambient") and not _track.has_source(), "preview has no side effects")
    _page.open()
    await _settle()
    _page._rows[0].pressed.emit()
    _page._rows[1].pressed.emit()
    await _settle()
    _check(music.candidate == files[3] and not _page._adopt.disabled, "latest selection wins")
    music.stop()
    music.seek_preview(0.5)
    _check(music.playing and music.get_playback_position() >= 0.9, "seek after end restarts preview")
    _page._adopt.pressed.emit()
    _check(not _page.visible and music.selected == files[3], "adoption closes page")
    _check(_prefs.get_value("ambient", "file", "") == files[3], "only adopted ambience persists")
    var adopted := music.stream
    _page.open()
    await _settle()
    _page._rows[0].pressed.emit()
    await _settle()
    _page._back.pressed.emit()
    _check(music.playing and music.stream == adopted, "return resumes adopted stream")
    _page.open()
    await _settle()
    var removed := files[4]
    _check(DirAccess.remove_absolute(removed) == OK, "simulate a moved file")
    _page._rows[0].pressed.emit()
    await _settle()
    _check(music.stream == adopted and not music.listening(), "missing song leaves original audio alone")
    _page._refresh.pressed.emit()
    await _settle()
    _check(_page._files.size() == 4 and not _page._files.has(removed), "manual refresh removes stale choice")
    _page._rows[1].pressed.emit()
    _page.dismiss()
    await _settle()
    _check(music.stream == adopted and not music.listening(), "late load cannot replace adopted stream")
    _page.open()
    await _settle()
    _page._rows[1].pressed.emit()
    await _settle()
    _check(music.playing and music.listening(), "active library preview before show takes over")
    _track.setup({"audio_path": files[2]}, false)
    _track.sync(0.1, true)
    _page._adopt.pressed.emit()
    _check(music.selected == files[3] and _page.visible, "pending show prevents adoption")
    await _settle()
    _check(_track.playing and not music.playing and _page._rows[0].disabled, "show takes priority")
    _page._rows[0].pressed.emit()
    _check(not music.listening() and _track.playing and music.selected == files[3], "show remains independent")
    _page.dismiss()
    for path in files:
        if path != removed:
            DirAccess.remove_absolute(path)
    DirAccess.remove_absolute(other)
    DirAccess.remove_absolute(inner)
    DirAccess.remove_absolute(nested)
    DirAccess.remove_absolute(folder)


func _run() -> void:
    if AudioServer.get_driver_name() != "Dummy":
        quit(2)
        return
    root.add_child(_host)
    _host.size = Vector2(370, 586)
    _host.add_child(_track)
    _host.add_child(_host.music)
    _host.music.setup("", _prefs, _track, true, false)
    _host.add_child(_page)
    _page.setup(_host)
    if "local-ace" in OS.get_cmdline_user_args():
        await _local_ace()
    else:
        await _synthetic()
    _host.free()
    await create_timer(0.12).timeout
    print("MUSIC_LIBRARY checks=", _checks, " failures=", _failures)
    quit(0 if _failures == 0 else 1)
