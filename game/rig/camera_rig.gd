extends Camera3D

var target := Vector3(0, 6, -4.5)
var yaw := 0.0
var pitch := 0.113
var radius := 60.0
var water_y := 0.0
var _drag := 0
var _input_blocked := false
var _unfocused := false
var _held: Dictionary[Key, bool] = {}
var home := Vector3(0,6,-4.5)
var distance := 60.0
var tilt := 0.113
var bearing := 0.0

var overview := false
var _concert: PackedVector3Array
var _all: PackedVector3Array
var scenery_center := Vector3.ZERO
var scenery_radius := 75.0
var scenery_yaw := 0.0
var _transition := 0.0
var _construction := false
var _return_pose: Dictionary = {}
var _spectator_pose: Dictionary = {}
var _spectator_follow := false
var _has_show := false
var _start_pose := Transform3D.IDENTITY
var _start_target := Vector3.ZERO
var _start_radius := 0.0
const FLIGHT := 0.76
const STAGE_AZIMUTH := -0.31

func fit(fixtures: Array, devices: Array) -> void:
    for item in fixtures:
        var pos := preload("res://assets.gd").vec(item.position)
        var peak := pos + Vector3.UP * minf(item.max_height_m,250.0)
        _all.append(pos)
        _all.append(peak)
        if item.get("active",true):
            _concert.append(pos)
            _concert.append(peak)
    for dev in devices:
        var base := preload("res://assets.gd").vec(dev.position)
        _all.append(base)
        if dev.has("lift_index"):
            var axis := preload("res://assets.gd").vec(dev.lift_axis)
            _all.append(base+axis*dev.lift_min_m)
            _all.append(base+axis*dev.lift_max_m)
    if _all.is_empty(): return
    _has_show = not _concert.is_empty()
    if not _has_show: _concert = _all
    # Centre the bay on installed hardware, not on the furthest camera pose.
    # A distant maintenance row must not multiply cliff height twice.
    var envelope := AABB(_all[0],Vector3.ZERO)
    for point in _all: envelope=envelope.expand(point)
    _compose(_concert,false)
    scenery_yaw = bearing - STAGE_AZIMUTH
    scenery_center = envelope.get_center()
    scenery_center.y = water_y
    for pt in _all:
        var dx := pt - scenery_center
        scenery_radius = maxf(scenery_radius,Vector2(dx.x,dx.z).length()+12.0)
    var eye := home+Basis.from_euler(Vector3(-tilt,bearing,0)).z*distance
    var offset := eye - scenery_center
    scenery_radius=maxf(scenery_radius, Vector2(offset.x, offset.z).length()+4.0)
    far = maxf(far,scenery_radius*9.0)
    get_viewport().size_changed.connect(_resize)

func _compose(points: PackedVector3Array, wide: bool) -> void:
    if points.is_empty(): return
    var bounds := AABB(points[0],Vector3.ZERO)
    for p in points:
        bounds = bounds.expand(p)
    if not wide and bounds.size.length() < 46 and bounds.get_center().length()<25:
        home=Vector3(0,water_y+6,-4.5)
        tilt=0.15
        bearing=STAGE_AZIMUTH
        distance=60
        return
    home=bounds.get_center()
    bearing=PI/2 if bounds.size.z > bounds.size.x*1.28 else 0.0
    if not wide: bearing+=STAGE_AZIMUTH
    tilt=0.86 if wide else 0.164
    var rot:=Basis.from_euler(Vector3(-tilt,bearing,0))
    var view := get_viewport().get_visible_rect().size
    var slope := tan(deg_to_rad(fov/2))
    var sx := slope*view.x/maxf(1.0,view.y)*0.885
    var sy := slope*0.748
    # Fit the four perspective planes independently. Centring an AABB at
    # an oblique angle leaves dead space at one side and clips the near row.
    var right := -INF
    var left := -INF
    var upper := -INF
    var lower := -INF
    var inv := rot.transposed()
    for p in points:
        var local:=inv*(p-home)
        right=maxf(right,local.z+local.x/sx)
        left=maxf(left,local.z-local.x/sx)
        upper=maxf(upper,local.z+local.y/sy)
        lower=maxf(lower,local.z-local.y/sy)
    distance=maxf(15.0,0.5*maxf(right+left,upper+lower))
    var bias:=minf(0.042*distance,0.42*sy*maxf(0.0,distance-0.5*(upper+lower))) if not wide else 0.0
    home+=rot.x*((right-left)*sx*0.5)+rot.y*((upper-lower)*sy*0.5+bias)
    distance*=1.015
    near=clampf(distance/3100.0,0.065,0.32)

func _resize() -> void:
    var follow := is_equal_approx(radius,distance) and target.is_equal_approx(home)
    _compose(_all if overview else _concert,overview)
    if _spectator_follow and not _construction:
        _compose_spectator(true)
    elif follow:
        reset_view(true)


signal viewpoint_changed


func can_watch() -> bool:
    return _has_show and not _construction


func watching() -> bool:
    return not _spectator_pose.is_empty() and not _construction


func toggle_spectator() -> void:
    if not can_watch():
        return
    viewpoint_changed.emit()
    _drag = 0
    if not _spectator_pose.is_empty():
        _spectator_follow = false
        _fly(_spectator_pose.target, _spectator_pose.yaw, _spectator_pose.pitch, _spectator_pose.radius)
        _spectator_pose.clear()
        return
    _interrupt(true)
    _spectator_pose = {"target":target, "yaw":yaw, "pitch":pitch, "radius":radius}
    _spectator_follow = true
    _compose_spectator(false)


## A spectator stands by the performing bank. For a broad or curved installation
## frame a real group near its front centre, not the empty middle of the basin.
func _compose_spectator(immediate: bool) -> void:
    var azimuth: float = _spectator_pose.yaw
    var axes := Basis(Vector3.UP, azimuth)
    var inv := axes.transposed()
    var bounds := AABB(inv * _concert[0], Vector3.ZERO)
    for point in _concert:
        bounds = bounds.expand(inv * point)
    var height := maxf(2.0, bounds.end.y - water_y)
    var eye_y := clampf(height * 0.28, 0.75, 1.78)
    var focus_y := height * 0.36
    var view := get_viewport().get_visible_rect().size
    var sy := tan(deg_to_rad(fov * 0.5))
    var sx := sy * maxf(1.0, view.x) / maxf(1.0, view.y)
    # Keep headroom above the highest spray and room for its reflection below.
    var back := maxf(4.0, height / (1.32 * sy))
    back = maxf(back, minf(height * 2.35, bounds.size.x) / (1.8 * sx))
    var mid := bounds.get_center().x
    var front := bounds.end.z
    if bounds.size.x > back * sx * 1.8 or bounds.size.z > back:
        var best := INF
        var anchor := Vector3.ZERO
        for i in range(0, _concert.size(), 2):
            var p := inv * _concert[i]
            var cost := Vector2(p.x - mid, (front - p.z) * 0.74).length_squared()
            if cost < best:
                best = cost
                anchor = p
        mid = anchor.x
        front = anchor.z
        # Stay in front of nearer nozzles in this viewing cone.
        for i in range(0, _concert.size(), 2):
            var p := inv * _concert[i]
            if absf(p.x - mid) < sx * back:
                front = maxf(front, p.z)
    var aim := axes * Vector3(mid, water_y + focus_y, front)
    var lift := eye_y - focus_y
    _fly(aim, azimuth, atan2(lift, back), Vector2(lift, back).length(), immediate)

func toggle_area() -> void:
    overview=not overview
    _compose(_all if overview else _concert,overview)
    reset_view()

func _ready() -> void:
    fov = 42.0
    near = 0.08
    far = 1400.0
    reset_view(true)

func _fly(to:Vector3,azimuth:float,elevation:float,reach:float,immediate:=false) -> void:
    _start_pose=transform
    _start_radius=_live_radius()
    _start_target=position-basis.z*_start_radius
    _transition=0.0 if immediate else FLIGHT
    target=to
    pitch=elevation
    yaw=azimuth
    radius=reach
    if immediate: _place(1.0)


func _live_radius() -> float:
    if _transition <= 0.0:
        return radius
    return lerpf(_start_radius, radius, smoothstep(0.0, 1.0, 1.0 - _transition / FLIGHT))


## Rebase controls at the interpolated pose. Cancelling a flight must not leave
## the destination as the orbit centre and keep pulling a drag towards it.
func _interrupt(sync_current := false) -> void:
    if not _construction:
        _spectator_follow = false
    if _transition <= 0.0 and not sync_current:
        return
    radius = _live_radius()
    target = position - basis.z * radius
    pitch = asin(clampf(basis.z.y, -1.0, 1.0))
    yaw = atan2(basis.z.x, basis.z.z)
    _transition = 0.0

func reset_view(immediate:bool=false) -> void:
    _drag = 0
    if _construction:
        _fly(Vector3(home.x,water_y,home.z),bearing,1.02,distance*1.13,immediate)
    else:
        if watching(): viewpoint_changed.emit()
        _spectator_pose.clear()
        _spectator_follow = false
        _fly(home,bearing,tilt,distance,immediate)

func construction(active:bool) -> void:
    if active==_construction: return
    _drag = 0
    _construction=active
    if active:
        _return_pose={"target":target,"yaw":yaw,"pitch":pitch,"radius":radius,"wide":overview}
        var point:=Vector3(target.x,water_y,target.z)
        _fly(point,yaw,maxf(pitch,0.94),maxf(4.0,radius*1.12))
    elif not _return_pose.is_empty():
        if _return_pose.wide!=overview:
            overview=_return_pose.wide
            _compose(_all if overview else _concert,overview)
        if _spectator_follow:
            _compose_spectator(false)
        else:
            _fly(_return_pose.target,_return_pose.yaw,_return_pose.pitch,_return_pose.radius)
        _return_pose.clear()

func _cancel_navigation() -> void:
    _drag = 0
    _held.clear()

func set_input_blocked(value: bool) -> void:
    if value == _input_blocked:
        return
    _input_blocked = value
    _cancel_navigation()

func _notification(what: int) -> void:
    match what:
        NOTIFICATION_WM_WINDOW_FOCUS_OUT:
            _unfocused = true
            _cancel_navigation()
        NOTIFICATION_WM_WINDOW_FOCUS_IN:
            _unfocused = false
        NOTIFICATION_DISABLED, NOTIFICATION_EXIT_TREE:
            _cancel_navigation()

func _editing() -> bool:
    var focused := get_viewport().gui_get_focus_owner()
    return focused is LineEdit or focused is TextEdit

# Only an unhandled press can start flying. Releases can be consumed by controls.
func _input(event: InputEvent) -> void:
    if event is InputEventMouseButton and not event.pressed and event.button_index == _drag:
        _drag = 0
    if event is InputEventKey and not _held.is_empty():
        if event.ctrl_pressed or event.alt_pressed or event.meta_pressed or event.keycode in [KEY_CTRL, KEY_ALT, KEY_META]:
            _held.clear()
        elif not event.pressed:
            _held.erase(event.keycode)

func _unhandled_input(event: InputEvent) -> void:
    if _input_blocked or _unfocused or not current:
        return
    if event is InputEventMouseButton:
        if event.button_index in [MOUSE_BUTTON_RIGHT, MOUSE_BUTTON_MIDDLE]:
            if event.pressed: _interrupt()
            _drag = event.button_index if event.pressed else 0
        elif event.pressed and event.button_index in [MOUSE_BUTTON_WHEEL_UP, MOUSE_BUTTON_WHEEL_DOWN]:
            _interrupt()
            var zoom := 0.87 if event.button_index == MOUSE_BUTTON_WHEEL_UP else 1.0/0.87
            var next := clampf(radius*zoom,0.5,maxf(distance*1.8,490.0))
            # Maintain the picked point on the focus plane throughout the dolly.
            var rot:=Basis.from_euler(Vector3(-pitch,yaw,0))
            var ray:=project_local_ray_normal(event.position)
            var offset:=Vector3(ray.x,ray.y,0.0)/maxf(-ray.z,0.001)
            target+=rot*offset*(radius-next)
            radius=next
    if event is InputEventMouseMotion:
        if _drag == MOUSE_BUTTON_RIGHT and event.button_mask & MOUSE_BUTTON_MASK_RIGHT:
            yaw -= event.relative.x * 0.004
            pitch = clampf(pitch + event.relative.y * 0.004, -1.27, 1.54)
        elif _drag == MOUSE_BUTTON_MIDDLE and event.button_mask & MOUSE_BUTTON_MASK_MIDDLE:
            target += (basis.y * event.relative.y - basis.x * event.relative.x) * radius / get_viewport().size.y
    if event is InputEventKey and event.pressed and not event.echo:
        if event.ctrl_pressed or event.alt_pressed or event.meta_pressed or _editing():
            return
        match event.keycode:
            KEY_W, KEY_A, KEY_S, KEY_D, KEY_Q, KEY_E:
                _held[event.keycode] = true
            KEY_HOME:
                reset_view()
            KEY_V:
                if not _construction and not event.shift_pressed and _has_show:
                    toggle_spectator()
                    get_viewport().set_input_as_handled()

func _movement() -> Vector3:
    if _held.is_empty():
        return Vector3.ZERO
    if not current or _editing() or Input.is_key_pressed(KEY_CTRL) or Input.is_key_pressed(KEY_ALT) or Input.is_key_pressed(KEY_META):
        _held.clear()
        return Vector3.ZERO
    return Vector3(int(_held.has(KEY_D)) - int(_held.has(KEY_A)),
        int(_held.has(KEY_E)) - int(_held.has(KEY_Q)),
        int(_held.has(KEY_S)) - int(_held.has(KEY_W)))

func _process(delta: float) -> void:
    var move := _movement()
    if move != Vector3.ZERO:
        _interrupt()
        var speed := clampf(radius * 0.45, 2.0, 80.0) * (2.0 if Input.is_key_pressed(KEY_SHIFT) else 1.0)
        target += move.normalized().rotated(Vector3.UP, yaw) * delta * speed
    if _transition>0.0:
        _transition=maxf(0.0,_transition-delta)
        var t:=smoothstep(0.0,1.0,1.0-_transition/FLIGHT)
        var angle:=Basis.from_euler(Vector3(-pitch,yaw,0))
        basis=_start_pose.basis.slerp(angle,t).orthonormalized()
        position=_start_target.lerp(target,t)+basis.z*lerpf(_start_radius,radius,t)
        position.y=maxf(position.y,water_y+0.22)
        return
    target.y = maxf(target.y, water_y)
    _place(1.0 - exp(-15.0 * delta))

func _place(blend: float) -> void:
    var rot := Basis.from_euler(Vector3(-pitch, yaw, 0))
    var eye := target + rot.z * radius
    eye.y = maxf(water_y + 0.22, eye.y)
    position = position.lerp(eye, blend)
    basis = basis.slerp(rot, blend).orthonormalized()
