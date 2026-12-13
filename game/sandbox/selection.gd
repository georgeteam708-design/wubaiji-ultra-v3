extends Control
## Project just the selected object's world axes. Measurements stay in stage metres.
const Bar := preload("res://sandbox/bar.gd")
const Inspector := preload("res://sandbox/inspector.gd")
const BLUE := Color("5297e0")
const CREAM := Color("fff6e9")
const DARK := Color("32241df0")

var active := ""
var _font: Font
var _row := {}
var _origin := Vector2.ZERO
var _anchor := Vector2.ZERO
var _detail_size := Vector2.ZERO
var _detail_pos := Vector2.ZERO
var _navigation := Rect2()
var _editing_area := Rect2()
var _shifted := false
var _reach := 74.0
var _axis_x := Vector2.RIGHT
var _axis_z := Vector2.DOWN
var _basis_z := Vector2.DOWN
var _ring := Vector2.ZERO
var _scale := Vector2.ZERO
var _toolbar := Rect2()
var _bottom := 0.0
var _down := Vector2.ZERO
var _pivot := Vector2.ZERO
var _basis := Vector2.ZERO
var _hover := ""
var _rect := Rect2()
var _transform := Transform3D()
var _view := Transform3D()
var _projection := Projection()
var _bounds := AABB()
var _area := Vector2.ZERO


func _init() -> void:
    mouse_filter = MOUSE_FILTER_IGNORE
    set_anchors_and_offsets_preset(PRESET_FULL_RECT)


func setup(face: Font) -> void:
    _font = face if face else ThemeDB.fallback_font


func sync(row: Dictionary) -> void:
    _row = row
    if _shifted:
        _area = Vector2.ZERO
    queue_redraw()


func _project_box(camera: Camera3D) -> Rect2:
    var box := Rect2()
    var first := true
    var plane := Plane(-_view.basis.z, _view.origin - _view.basis.z * camera.near)
    var clipped := false
    var corners := PackedVector3Array()
    for i in 8:
        var corner := _transform * _bounds.get_endpoint(i)
        corners.append(corner)
        if plane.distance_to(corner) < 0:
            clipped = true
            continue
        var pixel := camera.unproject_position(corner)
        box = Rect2(pixel, Vector2.ZERO) if first else box.expand(pixel)
        first = false
    if first or not clipped:
        return box
    # Each bit flips one coordinate of an AABB endpoint.
    for bit: int in [1, 2, 4]:
        for i in 8:
            if not (i & bit):
                var cut: Variant = plane.intersects_segment(corners[i], corners[i ^ bit])
                if cut != null:
                    box = box.expand(camera.unproject_position(cut))
    return box


func _workspace() -> Rect2:
    return Rect2(6, Bar.HUD + 5, size.x - 12, _bottom - Bar.HUD - 10)


func follow(camera: Camera3D, model: Node3D, bounds: AABB, bottom: float) -> void:
    var project := camera.get_camera_projection()
    var eye := camera.get_camera_transform()
    if _bounds == bounds and _view == eye and project == _projection and _area == size \
            and _transform == model.global_transform and bottom == _bottom:
        return
    if size != _area:
        _navigation = Inspector.edit_area(size)
    _bottom = bottom
    _area = size
    _view = eye
    _bounds = bounds
    _projection = project
    _transform = model.global_transform
    _detail_size = Vector2.ZERO
    _shifted = false
    var area := _workspace()
    var box := _project_box(camera)
    _rect = box.grow(7).intersection(area) if box.has_area() else Rect2()
    queue_redraw()
    if not in_view():
        return
    var anchor := _transform.origin
    if camera.is_position_behind(anchor):
        anchor = camera.project_position(_rect.get_center(), camera.near * 2)
    _anchor = camera.unproject_position(anchor)
    var step := clampf((eye.origin - anchor).dot(eye.basis.z) * 0.25, 0.001, 1.0)
    _axis_x = (camera.unproject_position(anchor + Vector3.RIGHT * step) - _anchor) / step
    _axis_z = (camera.unproject_position(anchor + Vector3.BACK * step) - _anchor) / step
    if _axis_x.length() < 0.2:
        _axis_x = Vector2.RIGHT
    if _axis_z.length() < 0.2:
        _axis_z = Vector2.DOWN
    _basis_z = _axis_z
    # A visible model may extend into the side gutters. Keep it selectable,
    # but place its interactive handles inside the navigation rails.
    _editing_area = area.intersection(_navigation)
    _arrange(_editing_area)


func _arrange(area: Rect2) -> void:
    # Short work areas shrink the arms, keeping the clickable circles full size.
    var lane := 38.0
    _reach = clampf(floorf((area.size.y - lane) * 0.5) - 17, 36, 74)
    var radius := _reach + 17
    var above := _anchor.y >= area.position.y + radius + lane or _anchor.y >= area.get_center().y
    var inner := area.grow(-radius)
    if above:
        inner.position.y += lane
    inner.size.y -= lane
    _origin = _anchor.clamp(inner.position, inner.end.max(inner.position))
    # At grazing angles use the opposite end of Z, keeping the signed drag basis.
    _axis_z = _basis_z
    if _axis_end(_axis_x).distance_to(_axis_end(_axis_z)) < 35:
        _axis_z = -_axis_z
    # Put the dial and scale square in the two free quadrants opposite the axes.
    var away := -(_axis_x.normalized() + _axis_z.normalized()).normalized()
    if away.length_squared() < 0.5:
        away = _axis_x.normalized().orthogonal()
    _ring = _origin + away.rotated(-0.58) * minf(58, _reach)
    _scale = _origin + away.rotated(0.61) * minf(72, _reach)
    var x := clampf(_origin.x - 112, area.position.x, area.end.x - 224)
    var y := minf(_rect.position.y - 40, _origin.y - radius - lane) if above else maxf(_rect.end.y + 8, _origin.y + radius + 6)
    _toolbar = Rect2(Vector2(x, clampf(y, area.position.y, area.end.y - 32)).round(), Vector2(224,32))


func details_position(extent: Vector2) -> Vector2:
    if not in_view() or extent == _detail_size:
        return _detail_pos
    _detail_size = extent
    var area := _editing_area
    var right := _anchor.x < area.get_center().x
    if area.size.x >= 224 + 8 + extent.x:
        var x := maxf(_toolbar.end.x, _rect.end.x) + 8 if right else minf(_toolbar.position.x, _rect.position.x) - extent.x - 8
        _detail_pos = Vector2(x, _toolbar.position.y).clamp(area.position, area.end - extent).round()
        if _toolbar.grow(7).intersects(Rect2(_detail_pos, extent)):
            area.size.x -= extent.x + 8
            if not right:
                area.position.x += extent.x + 8
            _shifted = true
    else:
        var below := _anchor.y < area.get_center().y
        _detail_pos = Vector2(area.get_center().x - extent.x / 2, area.end.y - extent.y if below else area.position.y).round()
        area.size.y -= extent.y + 8
        if not below:
            area.position.y += extent.y + 8
        _shifted = true
    if _shifted:
        _arrange(area)
        queue_redraw()
    return _detail_pos


func _axis_end(axis: Vector2) -> Vector2:
    return _origin + axis.normalized() * _reach


func hit(point: Vector2) -> String:
    if not visible or not in_view() or point.y < Bar.HUD or point.y >= _bottom:
        return ""
    if _toolbar.has_point(point):
        var dx := point.x - _toolbar.position.x
        return "delete" if dx >= 192 else ("duplicate" if dx >= 160 else "details")
    if point.distance_to(_scale) <= 15:
        return "scale"
    if point.distance_to(_ring) <= 16:
        return "yaw"
    if point.distance_to(_axis_end(_axis_x)) <= 17:
        return "x"
    if point.distance_to(_axis_end(_axis_z)) <= 17:
        return "z"
    return "move" if point.distance_to(_origin) < 13 else ""


func hover(point: Vector2) -> void:
    var tool := hit(point)
    if _hover != tool:
        _hover = tool
        queue_redraw()


func begin(tool: String, point: Vector2) -> void:
    active = tool
    _down = point
    _pivot = _origin
    _basis = _axis_x if tool == "x" else _basis_z
    queue_redraw()


func transformed(source: Dictionary, point: Vector2, snap: bool) -> Dictionary:
    var row := source.duplicate()
    if active in ["x","z"]:
        var amount := (point - _down).dot(_basis) / maxf(1.0, _basis.length_squared())
        row[active] = source[active] + (snappedf(amount, 0.5) if snap else amount)
    elif active == "yaw":
        var angle := rad_to_deg((_pivot - point).angle_to(_pivot - _down))
        row.yaw = wrapf(source.yaw + (snappedf(angle, 15.0) if snap else angle), 0.0, 360.0)
    elif active == "scale":
        var factor := point.distance_to(_pivot) / maxf(1.0, _down.distance_to(_pivot))
        row.scale = clampf(snappedf(source.scale * factor, 0.05 if snap else 0.01), 0.25, 4.0)
    return row


func finish() -> void:
    active = ""
    queue_redraw()


func in_view() -> bool:
    return _rect.has_area() and _rect.intersects(Rect2(0,Bar.HUD,size.x,_bottom-Bar.HUD))


func _draw() -> void:
    if not in_view() or _row.is_empty():
        return
    var length := clampf(minf(_rect.size.x, _rect.size.y) * 0.18, 4, 12)
    for d: Vector2 in [Vector2.ONE, Vector2(-1,1), Vector2(1,-1), -Vector2.ONE]:
        var p := (_rect.get_center() - _rect.size * d * 0.5).round()
        if p.y < Bar.HUD + 3:
            continue
        var a := Vector2(d.x, 0)
        var b := Vector2(0, d.y)
        var line := PackedVector2Array([p + a * length, p + a * 4, p + b * 4, p + b * length])
        draw_polyline(line, Color(Bar.INK, 0.65), 3.5, true)
        draw_polyline(line, Bar.PAPER, 1.9, true)
    _draw_gizmo()
    _draw_toolbar()


func _handle(point: Vector2, id: String, tint: Color) -> void:
    var selected := id in [_hover, active]
    var radius := 13.0 if selected else 11.0
    draw_circle(point, radius + 1.5, DARK, true, -1, true)
    draw_circle(point, radius, CREAM, true, -1, true)
    draw_circle(point, radius - 1.6, tint.lightened(0.15) if selected else tint, true, -1, true)


func _draw_gizmo() -> void:
    var pivot := _anchor.clamp(_rect.position, _rect.end)
    if pivot.distance_to(_origin) > 12.0:
        draw_dashed_line(pivot, _origin, CREAM, 1.5, 5)
    for key in ["x","z"]:
        var axis := _axis_x if key == "x" else _axis_z
        var end := _axis_end(axis)
        if end.y < Bar.HUD + 14:
            continue
        var tint := Bar.ORANGE if key == "x" else BLUE
        draw_line(_origin, end, DARK, 5, true)
        draw_line(_origin, end, tint, 3, true)
        _handle(end, key, tint)
        draw_string(_font,end+Vector2(-9,4),key.to_upper(),HORIZONTAL_ALIGNMENT_CENTER,18,13,Color.WHITE)
    draw_circle(_origin, 7.0, DARK, true,-1,true)
    draw_circle(_origin, 5.2, CREAM, true,-1,true)
    if _ring.y > Bar.HUD + 14:
        var angle := (_ring-_origin).angle()
        var radius := _ring.distance_to(_origin)
        draw_arc(_origin,radius,angle-0.52,angle+0.52,22,DARK,5,true)
        draw_arc(_origin,radius,angle-0.52,angle+0.52,22,Bar.ORANGE,3,true)
        _handle(_ring, "yaw", DARK)
        draw_arc(_ring,5,-1.8,2.86,18,CREAM,1.6,true)
        draw_colored_polygon([_ring+Vector2(-6,-5),_ring+Vector2(0,-8),_ring+Vector2(-1,-2)],CREAM)
    if _scale.y > Bar.HUD + 14:
        _handle(_scale, "scale", DARK)
        draw_rect(Rect2(_scale-Vector2(4,4),Vector2(8,8)),CREAM,false,1.5)


func _draw_toolbar() -> void:
    var p := _toolbar.position
    draw_rect(_toolbar, DARK)
    draw_rect(Rect2(p,Vector2(3,32)), Bar.ORANGE)
    var readout := "%.1f°    ×%.2f" % [_row.yaw, _row.scale]
    if active in ["move","x","z"]:
        readout = "X %.2f  Z %.2f" % [_row.x, _row.z]
    elif _hover == "duplicate":
        readout = "等距复制  Ctrl+D"
    draw_string(_font,p+Vector2(5,21),readout,HORIZONTAL_ALIGNMENT_CENTER,124,13,CREAM)
    for i in 3:
        var center := p + Vector2(144+i*32,16)
        if ["details","duplicate","delete"][i] == _hover:
            draw_rect(Rect2(center-Vector2(15,15),Vector2(30,30)),Bar.ORANGE)
        match i:
            0:
                for j in 2:
                    var a := center + Vector2(0, j*7-3)
                    draw_line(a-Vector2(7,0),a+Vector2(7,0),CREAM,1.5)
                    draw_circle(a+Vector2(j*7-4,0),2.6,CREAM,true,-1,true)
            1:
                draw_rect(Rect2(center-Vector2(6,6),Vector2(9,9)),CREAM,false,1.5)
                draw_rect(Rect2(center-Vector2(2,2),Vector2(9,9)),CREAM,false,1.5)
            2:
                draw_rect(Rect2(center-Vector2(4,3),Vector2(9,10)),CREAM,false,1.4)
                draw_line(center+Vector2(-6,-6),center+Vector2(7,-6),CREAM,1.5)
                draw_line(center+Vector2(-2,-8),center+Vector2(3,-8),CREAM,1.5)
