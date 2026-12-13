extends SceneTree
## Use --headless --audio-driver Dummy. Extra WAV / MP3 / Vorbis samples may follow --.
const Ambient := preload("res://ambient.gd")
const Soundtrack := preload("res://soundtrack.gd")
const Options := preload("res://hud/options.gd")

class Host:
    extends Node
    var music: Ambient
    var _prefs := ConfigFile.new()
    var face := ThemeDB.fallback_font
    var hud := {"display_face":face, "latin_face":face}
    var weather := {"environment":Environment.new()}
    var high := true
    var climate_index := 0

    func fullscreen(_on: bool) -> void:
        pass

    func photo() -> void:
        pass

    func sound(on: bool) -> void:
        music.set_enabled(on)

var _errors := 0
var _checks := 0
var _warnings := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        _errors += 1
        push_error(label)


func _wait(player: Ambient) -> void:
    var deadline := Time.get_ticks_msec() + 5000
    while player._busy and Time.get_ticks_msec() < deadline:
        await process_frame
    _check(not player._busy, "decode completed")


func _player(prefs: ConfigFile, track: Soundtrack, provided := false, muted := false) -> Ambient:
    var player := Ambient.new()
    root.add_child(player)
    player.notice.connect(func(_reason): _warnings += 1)
    var repo := ProjectSettings.globalize_path("res://").trim_suffix("/").get_base_dir()
    player.setup(repo.path_join("assets/ui_mode_audio"), prefs, track, provided, muted)
    return player


func _panel_test(source: String, track: Soundtrack) -> void:
    var host := Host.new()
    root.add_child(host)
    host.music = _player(host._prefs, track, true)
    var panel := Options.new()
    panel.hide()
    host.add_child(panel)
    panel.size = Vector2(1600, 900)
    panel.setup(host)
    panel.show()
    var page := panel._music_page
    panel._library.pressed.emit()
    _check(page.is_visible_in_tree() and page._pick.has_focus(), "focus import via settings")
    host.music.preview(source)
    await _wait(host.music)
    _check(not page._adopt.disabled and page._title.text == source.get_file().get_basename(), "preview name and actions")
    page._listen.pressed.emit()
    _check(host.music.stream_paused, "pause via preview page")
    var escape := InputEventKey.new()
    escape.keycode = KEY_ESCAPE
    escape.pressed = true
    panel._input(escape)
    _check(not page.visible and not host.music.playing and panel._library.has_focus(), "Escape cancels sample and restores focus")
    panel.open_music()
    host.music.preview(source)
    await _wait(host.music)
    page._adopt.pressed.emit()
    _check(not page.visible and panel._switches[4].button_pressed and host.music.playing, "adopt through UI")
    _check(not host._prefs.has_section_key("display", "music"), "external stage leaves demo toggle unchanged")
    var before := host.music.stream
    panel.open_music()
    host.music.preview(source)
    await _wait(host.music)
    panel.hide()
    _check(host.music.stream == before and not host.music.listening(), "closing entire settings card rolls back")
    host.music.free()
    host.free()


func _run() -> void:
    if AudioServer.get_driver_name() != "Dummy":
        quit(2)
        return
    var local := ProjectSettings.globalize_path("user://配乐试听_%s.wav" % OS.get_process_id())
    var wav := AudioStreamWAV.new()
    wav.mix_rate = 8000
    wav.format = AudioStreamWAV.FORMAT_16_BITS
    var silence := PackedByteArray()
    silence.resize(8000 * 2 * 4)
    wav.data = silence
    _check(wav.save_to_wav(local) == OK, "temporary WAV")
    var track := Soundtrack.new()
    root.add_child(track)
    var prefs := ConfigFile.new()
    var player := _player(prefs, track)
    await _wait(player)
    _check(player.playing and player.stream is AudioStreamOggVorbis, "built-in shuffle")
    var title := player.builtin_title()
    player.skip_builtin()
    await _wait(player)
    _check(not title.is_empty() and title != player.builtin_title(), "next ambient selection")
    var first := player._last
    player.finished.emit()
    await _wait(player)
    _check(first != player._last, "consecutive tracks differ")
    var original := player.stream
    player.play(1.0)
    await create_timer(0.06).timeout
    for bad in ["https://example.org/song.mp3", "//server/song.wav", "res://song.mp3", "song.wav", local + ".exe"]:
        _check(not player.preview(bad), "local audio only")
    _check(player.preview(local), "queued")
    await _wait(player)
    _check(player.candidate == local and player.playing, "preview")
    _check(not prefs.has_section_key("ambient", "file") and not track.has_source(), "isolated preview")
    player.toggle_preview()
    _check(player.stream_paused, "pause sample")
    player.cancel()
    await create_timer(0.05).timeout
    _check(player.stream == original and player.playing and not player.stream_paused, "same stream after cancellation")
    _check(absf(player.get_playback_position() - 1.1) < 0.3, "resume position")
    player.preview(local)
    player.cancel()
    await _wait(player)
    _check(player.stream == original and not player.listening(), "late completion ignored")
    player.preview(local + ".missing.wav")
    player.preview(local)
    await _wait(player)
    _check(_warnings == 0 and player.adopt(), "latest selection wins")
    _check(prefs.get_value("ambient", "file") == local and player.playing, "adopt current stream")
    original = player.stream
    player.preview(local + ".missing.wav")
    await _wait(player)
    _check(_warnings == 1 and player.stream == original and player.selected == local, "failed preview keeps selection")
    player.free()
    player = _player(prefs, track)
    await _wait(player)
    _check(player.stream is AudioStreamWAV and player.playing, "reopen selected local song")
    for path in OS.get_cmdline_user_args():
        _check(player.preview(path), "compressed preview")
        await _wait(player)
        _check(player.candidate == path.replace("\\", "/") and player.playing, "compressed playback")
        player.cancel()
    player.restore_builtin()
    await _wait(player)
    _check(player.stream is AudioStreamOggVorbis and not prefs.has_section_key("ambient", "file"), "restore shuffle")
    player.set_enabled(false)
    player.preview(local)
    await _wait(player)
    player.cancel()
    _check(not player.playing and not prefs.get_value("display", "music"), "cancel restores silence")
    player.free()
    prefs.set_value("display", "music", true)
    prefs.set_value("ambient", "file", local + ".missing.wav")
    player = _player(prefs, track)
    await _wait(player)
    _check(player.stream is AudioStreamOggVorbis and _warnings == 2, "missing local fallback")
    _check(prefs.get_value("ambient", "file") == local + ".missing.wav", "keep missing path for next launch")
    player.free()
    player = _player(prefs, track, true)
    _check(not player._busy and not player.playing, "external shows never auto-start music")
    player.preview(local)
    await _wait(player)
    track.setup({"audio_path":local}, false)
    track.sync(1.0, true)
    _check(not player.adopt() and not player.preview(local), "pending programme takes priority")
    var deadline := Time.get_ticks_msec() + 5000
    while not track.playing and Time.get_ticks_msec() < deadline:
        await process_frame
    _check(track.playing and not player.playing and not player.listening(), "programme owns playback")
    player.set_enabled(true)
    _check(not player.enabled() and not player._busy, "cannot override programme")
    player.free()
    track.setup({}, false)
    player = _player(prefs, track, false, true)
    _check(not player.preview(local) and not player._busy and not player.playing, "hard mute")
    player.free()
    await _panel_test(local, track)
    track.free()
    # Let the Dummy mixer release the voices from the rapid switch sequence.
    await create_timer(0.25).timeout
    DirAccess.remove_absolute(local)
    print("AMBIENT checks=", _checks, " failures=", _errors)
    quit(0 if _errors == 0 else 1)
