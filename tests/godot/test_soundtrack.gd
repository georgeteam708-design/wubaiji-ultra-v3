extends SceneTree
## Run with --headless --path game --script <absolute path to this script>.
## Optional local Ogg Vorbis / MP3 samples can follow the -- separator.
const Soundtrack = preload("res://soundtrack.gd")

var _failures := 0
var _loaded := 0
var _errors := 0
var _checks := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(label)


func _wait_for_result(previous: int) -> void:
    var deadline := Time.get_ticks_msec() + 5000
    while _loaded + _errors == previous and Time.get_ticks_msec() < deadline:
        await process_frame
    _check(_loaded + _errors == previous + 1, "decode result timeout")


func _run() -> void:
    if AudioServer.get_driver_name() != "Dummy":
        push_error("Soundtrack checks require the headless Dummy audio driver")
        quit(2)
        return
    var source := ProjectSettings.globalize_path("user://probe_%s.wav" % OS.get_process_id())
    var wav := AudioStreamWAV.new()
    wav.mix_rate = 8000
    wav.format = AudioStreamWAV.FORMAT_16_BITS
    var silence := PackedByteArray()
    silence.resize(8000 * 2 * 4)
    wav.data = silence
    _check(wav.save_to_wav(source) == OK, "temporary WAV")
    var track := Soundtrack.new()
    root.add_child(track)
    track.loaded.connect(func(): _loaded += 1)
    track.failed.connect(func(_reason): _errors += 1)
    var data := {"audio_path": source, "audio_offset": 1.5, "start_s": 0.5,
                 "audio_fade_in": 1.0, "audio_fade_out": 1.0, "audio_gain_db": -6.0}
    track.setup(data, false)
    track.sync(0.5, true)
    _check(track.has_source(), "loading track should suppress ambient music")
    await _wait_for_result(0)
    _check(_loaded == 1 and not track.playing, "no sound before the timeline offset")
    track.sync(1.5, true)
    await create_timer(0.06).timeout
    _check(track.playing, "start")
    _check(absf(track.get_playback_position() - 0.56) < 0.11, "cut + programme offset")
    _check(absf(track.volume_db + 12.0206) < 0.01, "gain and fade-in")
    track.sync(1.8, false)
    _check(not track.playing, "pause")
    track.sync(4.5, false, true)
    _check(not track.playing, "silent seek")
    track.sync(4.5, true)
    await create_timer(0.06).timeout
    _check(absf(track.get_playback_position() - 3.56) < 0.11, "resume at new position")
    _check(absf(track.volume_db + 12.0206) < 0.01, "fade-out")
    track.sync(5.0, true)
    _check(not track.playing, "stop at audio end")
    track.sync(2.0, true)
    track.sync(3.0, true, true)
    await create_timer(0.06).timeout
    _check(absf(track.get_playback_position() - 2.06) < 0.11, "explicit seek")
    track.sync(1.25, true)
    await create_timer(0.06).timeout
    _check(absf(track.get_playback_position() - 0.31) < 0.11, "stage loop")
    await create_timer(0.25).timeout
    track.sync(3.0, true)
    await create_timer(0.06).timeout
    _check(absf(track.get_playback_position() - 2.06) < 0.12, "correct accumulated drift")
    _check(not track.relink("https://example.org/music.mp3"), "remote URI")
    _check(not track.relink(source + ".flac"), "unsupported codec")
    var previous := _loaded + _errors
    _check(track.relink(source + ".missing.wav"), "queue replacement")
    await _wait_for_result(previous)
    _check(_errors == 1 and track.stream is AudioStreamWAV, "failed relink keeps original")
    previous = _loaded + _errors
    track.relink(source + ".missing.wav")
    track.relink(source)
    track.sync(1.0, false)
    await _wait_for_result(previous)
    _check(_errors == 1 and not track.playing, "coalesced replacement and pause during decode")
    for local in OS.get_cmdline_user_args():
        previous = _loaded + _errors
        _check(track.relink(local), "compressed source")
        await _wait_for_result(previous)
        _check(_errors == 1 and track.stream.get_length() > 0.0, "compressed decode")
        track.sync(1.25, true)
        await create_timer(0.06).timeout
        _check(track.playing, "compressed playback")
        track.sync(1.5, false)
    for hard_mute in [true, false]:
        data.audio_muted = not hard_mute
        track.setup(data, hard_mute)
        track.sync(2.0, true)
        await create_timer(0.06).timeout
        _check(not track.playing, "command-line and programme mutes")
    track.setup({}, false)
    _check(not track.has_source(), "empty project")
    track.free()
    DirAccess.remove_absolute(source)
    print("SOUNDTRACK checks=", _checks, " failures=", _failures)
    quit(0 if _failures == 0 else 1)
