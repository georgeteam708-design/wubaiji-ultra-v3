extends RefCounted
## One private pipe per linked preview. The editor supplies the accepted IDs.
## No processing hook, disk mailbox, command execution or wait for a reply.

static var _pipe: FileAccess
static var _routes := PackedStringArray()


static func _static_init() -> void:
    if OS.get_name() == "Windows" and OS.get_cmdline_user_args().has("--live-routes"):
        RenderingServer.frame_post_draw.connect(_attach, CONNECT_ONE_SHOT)


static func _argument(args: PackedStringArray, key: String) -> String:
    var index := args.find(key)
    return args[index + 1] if index >= 0 and index + 1 < args.size() else ""


static func _attach() -> void:
    var args := OS.get_cmdline_user_args()
    var ticket := _argument(args, "--return-id")
    if not args.has("--linked") or ticket.length() != 32:
        return
    if not ticket.is_valid_hex_number(false) or ticket.contains("-") or ticket.contains("+"):
        return
    _routes = _argument(args, "--live-routes").split(",", false)
    if _routes.is_empty():
        return
    var handle := 0
    if DisplayServer.get_name() == "Windows":
        handle = DisplayServer.window_get_native_handle(DisplayServer.WINDOW_HANDLE)
    _pipe = FileAccess.open("pipe://wbj-stage-" + ticket, FileAccess.READ_WRITE)
    if _pipe:
        _write(str(handle))


static func _write(line: String) -> bool:
    if _pipe.store_buffer((line + "\n").to_ascii_buffer()):
        return true
    _pipe.close()
    _pipe = null
    return false


static func request(route: Dictionary) -> bool:
    var id = route.get("id")
    if not _pipe or not id is String or not _routes.has(id):
        return false
    return _write(id)
