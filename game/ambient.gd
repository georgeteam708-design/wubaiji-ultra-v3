extends AudioStreamPlayer
## Local ambience never owns the show clock or changes the programme soundtrack.
signal changed
signal notice(reason: String)

const Soundtrack := preload("res://soundtrack.gd")
const SONGS := ["sleep", "hymn", "unraveling"]
const TITLES := ["Sleep", "Hymn to the Dawn", "Unraveling"]
const FORMATS := ["wav", "mp3", "ogg"]
enum Request { NONE, BUILTIN, LOCAL, PREVIEW }


# Enumerate names only. Opening the card never decodes or plays a recording.
class LibraryScan:
    extends RefCounted
    signal completed(files: PackedStringArray)

    var _task: int

    func start(folder: String) -> void:
        _task = WorkerThreadPool.add_task(_read.bind(self, folder), false, "Ambient library")

    static func open_folder(folder: String) -> DirAccess:
        var parent := DirAccess.open(folder.get_base_dir()) if not folder.is_empty() else null
        return DirAccess.open(folder) if parent and not parent.is_link(folder.get_file()) else null

    func _read(keep_alive: LibraryScan, folder: String) -> void:
        var files := PackedStringArray()
        var dir := open_folder(folder)
        if dir and dir.list_dir_begin() == OK:
            var item := dir.get_next()
            while not item.is_empty():
                if not dir.current_is_dir() and item.get_extension().to_lower() == "wav" and not dir.is_link(item):
                    files.append(folder.path_join(item))
                item = dir.get_next()
            dir.list_dir_end()
            # ACE embeds sortable local timestamps in the filenames.
            files.sort()
            files.reverse()
        _finish.call_deferred(keep_alive, files)

    func _finish(_job: LibraryScan, files: PackedStringArray) -> void:
        WorkerThreadPool.wait_for_task_completion(_task)
        completed.emit(files)


var selected := ""
var candidate := ""
var _prefs: ConfigFile
var _track: Soundtrack
var _muted := false
var _provided := false
var _enabled := false
var _folder := ""
var _last := -1
var _pending := ""
var _request := Request.NONE
var _busy := false
var _playing_local := false
var _saved: AudioStream
var _resume := 0.0


static func music_directory() -> String:
    var base := OS.get_system_dir(OS.SYSTEM_DIR_MUSIC).replace("\\", "/")
    if not base.is_absolute_path() or base.begins_with("//") or base.contains("://"):
        return ""
    return base


static func default_library_folder() -> String:
    var base := music_directory()
    return base.path_join("Wubaiji") if not base.is_empty() else ""


func library_folder() -> String:
    return default_library_folder()


func setup(folder: String, prefs: ConfigFile, track: Soundtrack, provided: bool, muted: bool) -> void:
    _folder = folder.path_join("Ambient")
    _prefs = prefs
    _track = track
    _muted = muted
    _provided = provided
    selected = _local(str(prefs.get_value("ambient", "file", "")))
    volume_db = -15.0
    finished.connect(_ended)
    track.loaded.connect(_silence)
    track.failed.connect(func(_reason: String): changed.emit())
    # A missing original in a transferred show must never start substitute audio.
    _enabled = not provided and bool(prefs.get_value("display", "music", true))
    if enabled():
        _start()


func blocked() -> String:
    if _muted:
        return "已静音"
    if is_instance_valid(_track) and _track.has_source():
        return "正在使用工程音轨"
    return ""


func enabled() -> bool:
    return _enabled and blocked().is_empty()


func listening() -> bool:
    return _request == Request.PREVIEW or not candidate.is_empty()


func loading() -> bool:
    return _request == Request.PREVIEW


func builtin_title() -> String:
    if _last < 0 or _playing_local or not stream or not candidate.is_empty():
        return ""
    return TITLES[_last]


func skip_builtin() -> void:
    if enabled() and not listening() and not builtin_title().is_empty():
        _shuffle()


func set_enabled(on: bool) -> void:
    if not blocked().is_empty():
        return
    _remember(on)
    if not on:
        _silence()
        return
    if not playing and _request == Request.NONE:
        _start()
    changed.emit()


func _remember(on: bool) -> void:
    _enabled = on
    if not _provided:
        _prefs.set_value("display", "music", on)


func _silence() -> void:
    _pending = ""
    _request = Request.NONE
    candidate = ""
    _saved = null
    stop()
    stream_paused = false
    stream = null
    changed.emit()


static func _local(path: String) -> String:
    var local := path.replace("\\", "/")
    if not local.is_absolute_path() or local.begins_with("//") or local.contains("://"):
        return ""
    return local if local.get_extension().to_lower() in FORMATS else ""


func _start() -> void:
    if selected.is_empty():
        _shuffle()
    else:
        _queue(selected, Request.LOCAL)


func _shuffle() -> void:
    var step := randi_range(1, SONGS.size() - 1) if _last >= 0 else randi_range(1, SONGS.size())
    var pick := posmod(_last + step, SONGS.size())
    _queue(_folder.path_join(SONGS[pick] + ".ogg"), Request.BUILTIN)


func preview(source: String) -> bool:
    var path := _local(source)
    if path.is_empty() or not blocked().is_empty():
        return false
    _queue(path, Request.PREVIEW)
    changed.emit()
    return true


func _queue(path: String, kind: Request) -> void:
    _pending = path
    _request = kind
    if _busy:
        return
    _busy = true
    var job := Soundtrack.Decode.new()
    job.completed.connect(_decoded)
    job.start(path)


func _decoded(job: Soundtrack.Decode) -> void:
    _busy = false
    if _pending.is_empty():
        return
    if not blocked().is_empty():
        _silence()
        return
    if job.path != _pending:
        _queue(_pending, _request)
        return
    var kind := _request
    _request = Request.NONE
    _pending = ""
    if not job.audio or job.audio.get_length() <= 0.0:
        if kind == Request.LOCAL:
            notice.emit("找不到已选配乐，暂用内置曲目")
            _shuffle()
        else:
            notice.emit("无法读取配乐，请检查音频文件")
            if kind == Request.PREVIEW and enabled() and not playing and candidate.is_empty():
                _start()
        changed.emit()
        return
    if kind == Request.PREVIEW:
        if candidate.is_empty():
            _saved = stream
            _resume = get_playback_position() if playing else 0.0
        candidate = job.path
    else:
        _playing_local = kind == Request.LOCAL
        if kind == Request.BUILTIN:
            _last = SONGS.find(job.path.get_file().get_basename())
    stream_paused = false
    stream = job.audio
    play()
    changed.emit()


func cancel() -> void:
    if not listening():
        return
    if loading():
        _request = Request.NONE
        _pending = ""
    if not candidate.is_empty():
        candidate = ""
        stop()
        stream_paused = false
        stream = _saved
        _saved = null
        if enabled() and stream:
            play(_resume)
    if enabled() and not playing:
        _start()
    changed.emit()


func adopt() -> bool:
    if candidate.is_empty() or loading() or not blocked().is_empty():
        return false
    _playing_local = true
    selected = candidate
    _prefs.set_value("ambient", "file", selected)
    _saved = null
    candidate = ""
    _remember(true)
    stream_paused = false
    if not playing:
        play()
    changed.emit()
    return true


func restore_builtin() -> void:
    if not blocked().is_empty():
        return
    _silence()
    selected = ""
    if _prefs.has_section_key("ambient", "file"):
        _prefs.erase_section_key("ambient", "file")
    _remember(true)
    _shuffle()
    changed.emit()


func toggle_preview() -> void:
    if candidate.is_empty() or loading() or not blocked().is_empty():
        return
    if stream_paused:
        stream_paused = false
    elif playing:
        stream_paused = true
    else:
        play()
    changed.emit()


func seek_preview(fraction: float) -> void:
    if candidate.is_empty() or loading() or not blocked().is_empty() or not stream:
        return
    var seconds := stream.get_length() * clampf(fraction, 0.0, 0.999)
    if playing:
        seek(seconds)
    else:
        play(seconds)
        changed.emit()


func _ended() -> void:
    if listening() or not enabled():
        changed.emit()
        return
    if not _playing_local:
        _shuffle()
    else:
        play()
