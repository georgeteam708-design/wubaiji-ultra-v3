extends RefCounted
## The strip is drawn into the arranger's cached canvas. Keep even tiny clips
## selectable without allocating per-clip Controls or a sampled waveform.
const Style := preload("res://hud/style.gd")
const TC := preload("res://cues/timecode.gd")
enum State { NORMAL, EDITED, MARKED, ACTIVE }

var _canvas: CanvasItem
var _font: Font
var _label := TextLine.new()


func setup(canvas: CanvasItem, face: Font) -> void:
    _canvas = canvas
    _font = face


static func _seconds(value: float) -> String:
    return String.num(value, 3).trim_suffix(".0") + " s"


static func _edges(item: Dictionary) -> String:
    var result := ""
    if item.get("fade_in", 0.0) > 0:
        result = "入 " + _seconds(item.fade_in)
    if item.get("fade_out", 0.0) > 0:
        if not result.is_empty(): result += "   "
        result += "出 " + _seconds(item.fade_out)
        if item.get("curve") == "exp": result += " 指数"
        elif item.get("curve") == "linear": result += " 线性"
    return result


static func tooltip(track: String, name: String, timing: Dictionary, fades: Dictionary) -> String:
    var times := "%s – %s    %s    %s×" % [TC.format_time(timing.start),
        TC.format_time(timing.start + timing.duration), _seconds(timing.duration), String.num(timing.rate, 3)]
    var edges := _edges(fades)
    return track + "   ·   " + name + "\n" + times + ("\n" + edges if edges else "")


# Match proportional compression of overlapping fade wings in playback_service.
# Always work in full clip coordinates. Cropping the visible strip cannot move
# a transition or create a new edge at the viewport boundary.
static func spans(width: float, duration: float, fades: Dictionary) -> Vector2:
    if width <= 0.0 or duration <= 0.0: return Vector2.ZERO
    var incoming := clampf(fades.get("fade_in", 0.0), 0.0, duration)
    var outgoing := clampf(fades.get("fade_out", 0.0), 0.0, duration)
    return Vector2(incoming, outgoing) * (width / maxf(duration, incoming + outgoing))


func _slope(edge: float, length: float, rect: Rect2, top: float, bottom: float,
        exponential: bool, tint: Color) -> void:
    if is_zero_approx(length): return
    var x0 := maxf(rect.position.x + 0.8, minf(edge, edge + length))
    var x1 := minf(rect.end.x - 0.8, maxf(edge, edge + length))
    if x1 <= x0: return
    var steps := clampi(ceili((x1 - x0) / 6.0), 2, 12) if exponential else 1
    var path := PackedVector2Array()
    for i in steps + 1:
        var x := lerpf(x0, x1, float(i) / steps)
        var t := (x - edge) / length
        if edge >= rect.position.x and edge <= rect.end.x and i == (0 if length > 0 else steps):
            t = 0.0
        # Icon for the outgoing exponential shape, never a sampled channel.
        if exponential: t = (exp(3.0 * t) - 1.0) / (exp(3.0) - 1.0)
        path.append(Vector2(x, lerpf(bottom, top, t)))
    _canvas.draw_polyline(path, tint, 1.45, true)


func _envelope(area: Rect2, rect: Rect2, item: Dictionary, fades: Dictionary, color: Color) -> void:
    var wings := spans(area.size.x, item.duration, fades)
    var bottom := rect.end.y - 2.0
    var top := bottom - clampf(rect.size.y * 0.21, 4.0, 7.0)
    var left := maxf(rect.position.x + 1, area.position.x + wings.x)
    var right := minf(rect.end.x - 1, area.end.x - wings.y)
    if right > left:
        _canvas.draw_line(Vector2(left, top), Vector2(right, top), Color(color, 0.36), 1.0)
    _slope(area.position.x, wings.x, rect, top, bottom, false, color)
    _slope(area.end.x, -wings.y, rect, top, bottom, fades.get("curve") == "exp", color)


func _detail(text: String, right: float, reserve: float, y: float, ink: Color) -> float:
    var width := _font.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, 12).x
    if right - width - 7 < reserve: return right
    _canvas.draw_string(_font, Vector2(right - width, y + 4.0), text, 0, -1, 12, ink)
    return right - width - 7


func _header(rect: Rect2, title: String, item: Dictionary, fades: Dictionary,
        y: float, ink: Color, accent: Color) -> void:
    var x := rect.position.x + 7.0
    var right := rect.end.x - 7.0
    var title_size := 14 if rect.size.y >= 29 else 13
    var title_width := _font.get_string_size(title, HORIZONTAL_ALIGNMENT_LEFT, -1, title_size).x
    var recording := title.begins_with("REC ") and title.length() > 4
    var reserve := x + minf(43.0 if recording else 60.0, title_width)
    var rate: float = item.get("rate", 1.0)
    if rect.size.x >= 74 and not is_equal_approx(rate, 1.0):
        right = _detail(String.num(rate, 3) + "×", right, reserve, y, accent)
    if right - reserve >= 28:
        var duration := _seconds(item.duration) if rect.size.x >= 160 else String.num(item.duration, 2) + "s"
        right = _detail(duration, right, reserve, y, Color(ink, 0.8))
    if right - x > maxf(110.0, title_width + 54.0):
        var text := _edges(fades)
        if text: right = _detail(text, right, x + title_width, y, Color(ink, 0.8))
    var width := right - x
    # The short suffix distinguishes adjacent recordings. Keep the full name
    # for the inspector and tooltip even at the narrowest zoom.
    if recording and title_width > width:
        title = title.substr(4)
        title_size = 12 if width < 52 else title_size
        title_width = _font.get_string_size(title, HORIZONTAL_ALIGNMENT_LEFT, -1, title_size).x
    if title_width <= width:
        _canvas.draw_string(_font, Vector2(x, y + 4.5), title, 0, -1, title_size, ink)
    elif width >= 32.0:
        _label.clear()
        _label.add_string(title, _font, title_size)
        _label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
        _label.width = width
        _label.draw(_canvas.get_canvas_item(), Vector2(x, y - _label.get_size().y * 0.5), ink)


func run(x: float, end: float, y: float, height: float, left: float, right: float) -> void:
    x = maxf(left, x)
    _canvas.draw_rect(Rect2(x, y, minf(end, right) - x, height), Color(Style.INK, 0.5))


func paint(area: Rect2, rect: Rect2, item: Dictionary, fades: Dictionary,
        title: String, state: State, alternate: bool) -> void:
    var selected := state >= State.MARKED
    var ink := Style.IVORY if selected else Style.INK
    var accent := Style.ORANGE if selected else Style.INK.lerp(Style.ORANGE, 0.38)
    var fill := Style.IVORY.lerp(Style.INK, 0.10) if alternate else Style.IVORY.lerp(Style.COPPER, 0.32)
    var line := Style.ORANGE if state == State.ACTIVE else Color(Style.INK, 0.31)
    if rect.size.x < 7 or rect.size.y < 8:
        _canvas.draw_rect(rect, line if state == State.ACTIVE else Color(Style.INK, 0.9 if selected else 0.5))
        return
    _canvas.draw_rect(rect, Style.INK if selected else fill)
    _canvas.draw_rect(rect.grow(-0.5), line, false, 1.0)
    var visible_fades: bool = rect.size.x >= 14 and rect.size.y >= 20 and (
        fades.get("fade_in", 0.0) > 0.0 or fades.get("fade_out", 0.0) > 0.0)
    var y := rect.get_center().y
    if visible_fades:
        _envelope(area, rect, item, fades, accent)
        y -= clampf(rect.size.y * 0.105, 2.0, 3.5)
    var grip := Style.ORANGE if state != State.NORMAL else Color(Style.INK, 0.42)
    var h := minf(13.0, rect.size.y * 0.45)
    if area.position.x >= rect.position.x:
        _canvas.draw_rect(Rect2(rect.position.x + 2, y - h * 0.5, 2, h), grip)
    if state == State.ACTIVE and rect.size.x > 11 and area.end.x <= rect.end.x:
        _canvas.draw_rect(Rect2(rect.end.x - 4, y - h * 0.5, 2, h), grip)
    if rect.size.x >= 34 and rect.size.y >= 17:
        _header(rect, title, item, fades, y, ink, accent)
