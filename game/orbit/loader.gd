extends RefCounted
## One independent decode at a time. Only the main thread creates scene nodes.
## The job owns no scene references. If the selector closes, the signal disconnects.
signal decoded(slot: int, job: RefCounted)

var _slot: int
var _task: int
var _document: GLTFDocument
var _state: GLTFState
var image: Image


func start(slot: int, path: String) -> void:
    _slot = slot
    _task = WorkerThreadPool.add_task(_read.bind(path), false, "Orbit " + path.get_file())


func _read(path: String) -> void:
    if FileAccess.file_exists(path):
        if path.get_extension() == "hdr":
            image = Image.load_from_file(path)
        else:
            _document = GLTFDocument.new()
            _state = GLTFState.new()
            _state.create_animations = false
            if _document.append_from_file(path, _state) != OK:
                _state = null
    # Closing the page can release the selector's reference before this call.
    # Carry a strong reference through wait_for_task_completion, which drops
    # the worker's own Callable and might otherwise destroy the job mid-call.
    _finish.call_deferred(self)


func _finish(keep_alive: RefCounted) -> void:
    WorkerThreadPool.wait_for_task_completion(_task)
    decoded.emit(_slot, keep_alive)


func scene() -> Node3D:
    if _state == null:
        return null
    return _document.generate_scene(_state) as Node3D
