extends AudioStreamPlayer
## Original programme soundtrack. The stage clock owns transport and looping.
signal loaded
signal failed(reason: String)

const PROBE_MS := 250
const MAX_DRIFT_S := 0.075

# A decode job owns no player or scene references. Repeated file choices collapse
# to the most recent request without decoding several long recordings in parallel.
class Decode:
    extends RefCounted
    signal completed(job: Decode)

    var path: String
    var audio: AudioStream
    var _task: int

    func start(source: String) -> void:
        path = source
        # Keep this RefCounted alive through both queues, even if its player
        # is freed while decoding. A plain Callable does not retain the target.
        _task = WorkerThreadPool.add_task(_read.bind(self), false, "Programme audio")

    func _read(keep_alive: Decode) -> void:
        if FileAccess.file_exists(path):
            match path.get_extension().to_lower():
                "wav":
                    var wav := AudioStreamWAV.load_from_file(path)
                    if wav:
                        wav.loop_mode = AudioStreamWAV.LOOP_DISABLED
                    audio = wav
                "ogg":
                    var ogg := AudioStreamOggVorbis.load_from_file(path)
                    if ogg:
                        ogg.loop = false
                    audio = ogg
                "mp3":
                    var mp3 := AudioStreamMP3.load_from_file(path)
                    if mp3:
                        mp3.loop = false
                    audio = mp3
        _finish.call_deferred(keep_alive)

    func _finish(job: Decode) -> void:
        WorkerThreadPool.wait_for_task_completion(_task)
        completed.emit(job)


var _pending := ""
var _loading := false
var _disabled := false
var _offset := 0.0
var _gain := 0.0
var _fade_in := 0.0
var _fade_out := 0.0
var _length := 0.0
var _clock := 0.0
var _active := false
var _started := false
var _next_probe := 0
var _latency := 0.0


func setup(data: Dictionary, muted: bool) -> void:
    stop()
    stream = null
    _active = false
    _started = false
    _pending = ""
    _clock = 0.0
    _disabled = muted or bool(data.get("audio_muted", false))
    _offset = float(data.get("audio_offset", 0.0)) - float(data.get("start_s", 0.0))
    _gain = float(data.get("audio_gain_db", 0.0))
    _fade_in = float(data.get("audio_fade_in", 0.0))
    _fade_out = float(data.get("audio_fade_out", 0.0))
    relink(str(data.get("audio_path", "")))


func has_source() -> bool:
    return stream != null or not _pending.is_empty()


func relink(path: String) -> bool:
    var local := path.replace("\\", "/")
    if not local.is_absolute_path() or local.begins_with("//") or local.contains("://"):
        return false
    if local.get_extension().to_lower() not in ["wav", "mp3", "ogg"]:
        return false
    _pending = local
    if not _loading and not _disabled:
        _load_pending()
    return true


func _load_pending() -> void:
    _loading = true
    var job := Decode.new()
    job.completed.connect(_decoded)
    job.start(_pending)


func _decoded(job: Decode) -> void:
    _loading = false
    if _disabled or _pending.is_empty():
        return
    if job.path != _pending:
        _load_pending()
        return
    _pending = ""
    if not job.audio or job.audio.get_length() <= 0.0:
        failed.emit("无法读取音轨，请选择有效的 WAV、MP3 或 Ogg Vorbis 文件")
        return
    stop()
    stream = job.audio
    _length = stream.get_length()
    _latency = AudioServer.get_output_latency()
    _started = false
    sync(_clock, _active, true)
    loaded.emit()


func sync(clock: float, active: bool, discontinuity: bool = false) -> void:
    # Keep the latest request while I/O runs, including seeks made before load.
    var restart := discontinuity or clock < _clock or not _active
    _clock = clock
    _active = active
    if not stream or _disabled:
        return
    var target := clock - _offset
    if target < 0.0 or target >= _length or not active:
        # Resume from the stage clock. A paused voice must never resume when a
        # parent toggles process mode during a world change.
        if _started:
            stop()
            _started = false
        return
    var amplitude := 1.0
    if _fade_in > 0.0:
        amplitude = minf(amplitude, target / _fade_in)
    if _fade_out > 0.0:
        amplitude = minf(amplitude, (_length - target) / _fade_out)
    var level := maxf(-80.0, _gain + linear_to_db(maxf(amplitude, 0.00001)))
    if not is_equal_approx(level, volume_db):
        volume_db = level
    var now := Time.get_ticks_msec()
    if restart or not _started:
        play(target)
        _started = true
        _next_probe = now + PROBE_MS
    elif now >= _next_probe:
        _next_probe = now + PROBE_MS
        var audible := get_playback_position() + AudioServer.get_time_since_last_mix() - _latency
        if playing and absf(audible - target) > MAX_DRIFT_S:
            seek(minf(_length, target + _latency))
