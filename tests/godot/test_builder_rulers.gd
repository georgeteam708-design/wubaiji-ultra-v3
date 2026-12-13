extends SceneTree
## Keep projected marks and their four-pixel outlines out of the shared navigation rails.
const Grid := preload("res://sandbox/metric_grid.gd")
const Bar := preload("res://sandbox/bar.gd")
const Layout := preload("res://hud/navigation_layout.gd")
var checks := 0
var failed := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, message: String) -> void:
    checks += 1
    if not ok:
        failed += 1
        if failed < 5:
            push_error(message)


func _run() -> void:
    var view := SubViewport.new()
    root.add_child(view)
    var camera := Camera3D.new()
    view.add_child(camera)
    camera.make_current()
    var grid := Grid.new()
    view.add_child(grid)
    grid.setup(camera, 0, null)
    grid.set_active(true)
    for size_: Vector2i in [Vector2i(1600,900), Vector2i(1280,720), Vector2i(1024,576),
            Vector2i(750,530), Vector2i(640,400), Vector2i(320,240), Vector2i(1920,1080)]:
        view.size = size_
        await process_frame
        var screen := Vector2(size_)
        var allowed := Rect2(Layout.INSET, 62, screen.x - Layout.INSET - 118,
            screen.y - 62 - Bar.bottom_reserve(screen))
        for turn in 8:
            camera.position = Vector3(0, 18, 15).rotated(Vector3.UP, turn * TAU / 8)
            camera.look_at(Vector3.ZERO)
            grid._refresh()
            var axes := {}
            for mark: Dictionary in grid._marks.ticks:
                axes[mark.text.left(1)] = true
                _check(allowed.encloses(mark.box.grow(4)), "label intersects navigation")
                _check(allowed.has_point(mark.point) and allowed.has_point(mark.end), "tick under HUD")
            if size_.x >= 1024:
                _check(axes.size() == 2, "both projected axes must remain readable")
    view.queue_free()
    await process_frame
    print("builder_rulers checks=", checks, " failed=", failed)
    quit(1 if failed else 0)
