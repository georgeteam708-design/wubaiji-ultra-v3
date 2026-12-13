extends RefCounted
## Stage-space geometry, in logical canvas pixels. The camera stays clear of
## the inspector above it and the cue editor below it, even on a 4:3 monitor.
const EDGE := 16.0
const TOOLS := 110.0
const INSET := EDGE + TOOLS + 12.0
const TOP := 12.0
const ROW := 44.0

static func environment(width: float) -> Rect2:
    return Rect2(width - EDGE - 211, TOP, 118, ROW)


static func regions(view: Vector2) -> Dictionary:
    var right := view.x - EDGE
    var work_y := roundf(clampf(view.y * 0.30, 82, view.y - 485))
    var lens_y := roundf(minf(view.y - 385, view.y * 0.51))
    return {
        "Orbit": Rect2(EDGE, TOP, 218, ROW),
        "Options": Rect2(right - 92, TOP, 92, ROW),
        "Build": Rect2(EDGE, work_y, TOOLS, 54),
        "Find": Rect2(EDGE, work_y + 54, TOOLS, 54),
        "Score": Rect2(EDGE, work_y + 108, TOOLS, 54),
        "Plan": Rect2(EDGE, work_y + 162, TOOLS, 54),
        "Studio": Rect2(EDGE, work_y + 216, TOOLS, 54),
        "Area": Rect2(right - 102, lens_y, 102, ROW),
        "Reset": Rect2(right - 102, lens_y + ROW, 102, ROW),
        "Spectator": Rect2(right - 102, lens_y + ROW * 2, 102, ROW),
        "Photo": Rect2(right - 102, lens_y + ROW * 3, 102, ROW),
        "Park": Rect2(EDGE, view.y - 82, TOOLS, ROW),
        "Preview": Rect2(EDGE, work_y + 286, TOOLS, ROW),
        "Water": Rect2(EDGE, work_y + 286 + ROW, TOOLS, ROW)
    }


static func surface(on: Control, rect: Rect2, ink: Color, rim: Color) -> void:
    var a := rect.position
    var b := rect.end
    var shape := PackedVector2Array([a + Vector2(8, 0), Vector2(b.x, a.y),
        b - Vector2(0, 8), b - Vector2(8, 0), Vector2(a.x, b.y), a + Vector2(0, 8)])
    on.draw_colored_polygon(shape, ink)
    shape.append(shape[0])
    on.draw_polyline(shape, rim, 1.0, true)
