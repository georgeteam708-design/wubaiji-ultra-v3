extends SceneTree
## Headless viewport geometry. No input injection, assets, or stage file access.
const Selection := preload("res://sandbox/selection.gd")
const Inspector := preload("res://sandbox/inspector.gd")
const Bar := preload("res://sandbox/bar.gd")
const Navigation := preload("res://hud/navigation_layout.gd")
const ROW := {"key":"jet", "x":0.0, "z":0.0, "yaw":0.0, "scale":1.0}
var checks := 0
var failed := 0


func _initialize() -> void:
    run.call_deferred()


func verify(ok: bool, label: String) -> void:
    checks += 1
    if not ok:
        failed += 1
        if failed <= 5:
            push_error(label)


func layout(marker: Selection, panel: Inspector, bottom: float, details: bool) -> void:
    var area := Rect2(0, Bar.HUD, marker.size.x, bottom - Bar.HUD)
    if marker.size.x >= 750:
        var right: Rect2 = Navigation.regions(marker.size).Area
        area.position.x = Navigation.INSET
        area.size.x = right.position.x - area.position.x
    var inspector := Rect2()
    if details:
        inspector = Rect2(marker.details_position(panel.size), panel.size)
        verify(area.encloses(inspector), "panel outside work area")
        verify(not marker._toolbar.intersects(inspector), "panel covers toolbar")
    verify(area.encloses(marker._toolbar), "toolbar outside work area")
    for command: String in ["details","duplicate","delete"]:
        var centre := marker._toolbar.position + Vector2({"details":144,"duplicate":176,"delete":208}[command],16)
        verify(marker.hit(centre) == command, command + " not reachable")
    var handles := {"x":marker._axis_end(marker._axis_x), "z":marker._axis_end(marker._axis_z),
        "scale":marker._scale, "yaw":marker._ring, "move":marker._origin}
    for key: String in handles:
        var point: Vector2 = handles[key]
        var pad := Rect2(point, Vector2.ZERO).grow(17 if key in ["x", "z"] else 16)
        verify(area.encloses(pad), key + " outside " + str(marker.size))
        verify(not pad.intersects(inspector) and not pad.intersects(marker._toolbar), key + " covered")
        verify(marker.hit(point) == key, key + " not reachable")
        if key != "move":
            marker.begin(key, point)
            var delta := point - marker._origin
            var drag := delta.rotated(0.5) if key == "yaw" else delta * 0.75
            var changed := marker.transformed(ROW, marker._origin + drag, false)
            verify(not is_equal_approx(changed[key], ROW[key]), key + " stuck")
            marker.finish()


func run() -> void:
    var view := SubViewport.new()
    root.add_child(view)
    var cam := Camera3D.new()
    var model := Node3D.new()
    var marker := Selection.new()
    var panel := Inspector.new()
    view.add_child(cam)
    view.add_child(model)
    view.add_child(marker)
    view.add_child(panel)
    marker.setup(null)
    panel.setup(null)
    var box := AABB(-Vector3.ONE, Vector3.ONE * 2)
    for dims: Vector2i in [Vector2i(1600,900), Vector2i(1366,768), Vector2i(1024,576),
            Vector2i(1024,768), Vector2i(900,540), Vector2i(750,530),
            Vector2i(692,390), Vector2i(691,390), Vector2i(640,420), Vector2i(480,400),
            Vector2i(480,360), Vector2i(340,560)]:
        view.size = dims
        await process_frame
        if dims.x >= 750:
            for region: Rect2 in Navigation.regions(Vector2(dims)).values():
                verify(not panel.get_rect().intersects(region), "initial inspector over navigation")
        var used: Array[Rect2] = []
        for child: Control in panel.get_children():
            if not child.visible:
                continue
            verify(Rect2(Vector2.ZERO, panel.size).encloses(child.get_rect()), "field outside inspector")
            for previous in used:
                verify(not previous.intersects(child.get_rect()), "%s %s overlaps %s %s" % [dims,previous,child.name,child.get_rect()])
            used.append(child.get_rect())
        var bottom := dims.y - (69.0 if dims.x < 692 else 44.0)
        for tilt: float in [0.06, 0.82, 1.5]:
            cam.rotation = Vector3(-tilt, 0.71, 0.0)
            var samples := [2.0, dims.x / 2.0, dims.x - 2.0]
            if dims.x >= 750:
                samples.append_array([Navigation.INSET + 1, dims.x - Navigation.INSET - 1])
            for x: float in samples:
                for y: float in [Bar.HUD + 2.0, (Bar.HUD + bottom) / 2.0, bottom - 2.0]:
                    model.position = cam.project_position(Vector2(x,y), 10.0)
                    marker.sync(ROW)
                    marker.follow(cam, model, box, bottom)
                    verify(marker.in_view(), "edge selection lost")
                    layout(marker, panel, bottom, false)
                    layout(marker, panel, bottom, true)
                    var expanded := dims.y - Bar.bottom_reserve(Vector2(dims))
                    model.position = cam.project_position(Vector2(x, minf(y, expanded - 2)), 10.0)
                    marker.follow(cam, model, box, expanded)
                    verify(marker.in_view(), "expanded shelf edge selection lost")
                    layout(marker, panel, expanded, false)
                    layout(marker, panel, expanded, true)
        model.position = -cam.basis.z * 0.8
        marker.follow(cam, model, box, bottom)
        verify(marker.in_view(), "near plane slicing a visible model")
        model.position = cam.basis.z * 5.0
        marker.follow(cam, model, box, bottom)
        verify(not marker.in_view(), "object behind camera")
    view.free()
    print("BUILDER_HANDLES checks=", checks, " failed=", failed)
    quit(1 if failed else 0)
