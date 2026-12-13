extends SceneTree
## Headless. Exercise actual lamps and the shared stream material across cues.
const Spots := preload("res://rig/follow_spots.gd")
const Streams := preload("res://water/streams.gdshader")
const X := [-1.0, 1.0, -2.0, 2.0, -3.0, 3.0]
const EMPTY := Vector4(-1, -1, -1, -1)
const LAYERS := 1 | (1 << 18) | (1 << 19)
var camera := Camera3D.new()
var rig := Spots.new()
var streams := ShaderMaterial.new()
var checks := 0
var failures := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    checks += 1
    if not ok:
        failures += 1
        push_error(label)


func _setup(high: bool) -> void:
    var fixtures := []
    var flow := Image.create_empty(X.size(), 4, false, Image.FORMAT_RGBA8)
    var axes := Image.create_empty(X.size(), 4, false, Image.FORMAT_RGB8)
    axes.fill(Color8(128, 255, 128))
    flow.fill(Color8(255, 0, 0, 0))
    for slot in X.size():
        var lenses := []
        for dx in [-0.25, 0.25]:
            for dz in [-0.25, 0.25]:
                lenses.append([X[slot] + dx, 0.25, dz])
        fixtures.append({"equipment_id": "jet_dual_rig", "lamp_mount":"frame", "direction_index": slot,
            "position": [X[slot], 0, 0], "lamp_positions": lenses})
        var rgb := Color8(0, 16 + slot, 0, 175)
        flow.set_pixel(slot, 0 if slot >= 3 else 1, rgb)
        flow.set_pixel(slot, 2, rgb)
    root.add_child(rig)
    rig.setup(fixtures, streams, flow, axes, high)


func _state(expected: Array) -> Dictionary:
    var heads: Vector4 = streams.get_shader_parameter("cluster_heads")
    var weights: Vector4 = streams.get_shader_parameter("cluster_weights")
    _check(heads.w == -1 and weights.w == 0, "reserved fourth component")
    var seen := {}
    var nearest := -1
    var closest := INF
    var caster := -1
    var shadows := 0
    for i in 3:
        var slot := int(heads[i])
        if slot >= 0:
            _check(not seen.has(slot) and weights[i] > 0.0 and weights[i] <= 1.0, "unique active slot")
            seen[slot] = weights[i]
            var d := camera.position.distance_to(Vector3(X[slot], 0, 0))
            if d < closest:
                nearest = slot
                closest = d
        else:
            _check(slot == -1 and weights[i] == 0.0, "empty slot has no weight")
        for k in 4:
            var lamp := rig.get_child(i * 4 + k) as SpotLight3D
            _check(lamp.visible == (slot >= 0), "all four lenses follow the material slot")
            if lamp.shadow_enabled:
                shadows += 1
                caster = slot
            if slot >= 0:
                _check(is_equal_approx(lamp.light_energy, 5.4 * weights[i]), "weight excludes RGB")
                _check(lamp.light_color.is_equal_approx(Color8(16 + slot, 0, 175)), "per-slot colour")
                _check(lamp.light_cull_mask & LAYERS == LAYERS, "illuminate solids and streams")
                _check(lamp.spot_range == 15.0 and lamp.shadow_bias > 0.0, "shadow frustum and bias")
    _check(shadows == (4 if nearest >= 0 else 0) and caster == nearest, "nearest emitting quartet casts")
    if not expected.is_empty():
        var actual := seen.keys()
        actual.sort()
        _check(actual == expected, "expected %s got %s" % [expected, actual])
    return seen


func _alternate_mounts() -> void:
    # One physical pool slot alternates between a frame, a sleeve and a fixed set.
    # The fourth emitter must release both energy and shadow ownership immediately.
    var quartet := [[-0.25,0.25,-0.25], [0.25,0.25,-0.25], [0.25,0.25,0.25], [-0.25,0.25,0.25]]
    var sleeve := [[0,0.239,0.149], [0.129037785,0.239,-0.0745], [-0.129037785,0.239,-0.0745]]
    var fixtures := [
        {"equipment_id":"jet_dual_rig", "lamp_mount":"frame", "direction_index":0,
            "position":[0,0,0], "lamp_positions":quartet},
        {"equipment_id":"jet_oase", "lamp_mount":"sleeve", "direction_index":0,
            "position":[0,0.645,0], "pivot_position":[0,0,0], "lamp_positions":sleeve},
        {"equipment_id":"jet_dual_rig", "lamp_mount":"fixed", "direction_index":0,
            "position":[0,0,0], "lamp_positions":quartet},
    ]
    var sequence := [0, 1, 0, 1, 2, 1, -1, 0]
    var flow := Image.create_empty(fixtures.size(), sequence.size(), false, Image.FORMAT_RGBA8)
    var axes := Image.create_empty(1, sequence.size(), false, Image.FORMAT_RGB8)
    axes.fill(Color8(128, 208, 188))
    flow.fill(Color8(255, 0, 0, 0))
    for row in sequence.size():
        if sequence[row] >= 0:
            flow.set_pixel(sequence[row], row, Color8(0, 50 + row, 80, 120))
    rig = Spots.new()
    root.add_child(rig)
    rig.setup(fixtures, streams, flow, axes, true)
    var pool := rig.get_children()
    if pool.size() != Spots.COUNT * 4:
        _check(false, "bounded pool for mixed mounts")
        rig.free()
        return
    for row in sequence.size():
        var slot: int = sequence[row]
        var count := 0 if slot < 0 else (3 if slot == 1 else 4)
        rig.sample(row)
        rig._process(0.001)
        _check(streams.get_shader_parameter("cluster_heads") == Vector4(slot, -1, -1, -1), "only current head")
        var weights := Vector4(1 if slot >= 0 else 0, 0, 0, 0)
        _check(streams.get_shader_parameter("cluster_weights") == weights, "no stale material weight")
        for k in pool.size():
            var light := pool[k] as SpotLight3D
            _check(light.visible == (k < count) and light.shadow_enabled == (k < count), "active lens set %d/%d" % [row,k])
            if k >= count:
                if k < 4:
                    _check(is_zero_approx(light.light_energy), "retired lens has no residual energy")
                continue
            _check(is_equal_approx(light.spot_angle, 15.5 if slot == 1 else 23.5), "cone follows the selected mount")
            _check(light.light_color.is_equal_approx(Color8(50 + row, 80, 120)), "latest cue colour")
            var axis := Vector3.UP if slot == 2 else Vector3(0, 0.8, 0.6)
            _check((-light.global_basis.z).distance_to(axis) < 0.00002, "no stale motor direction")
        _check(rig.get_children() == pool, "no pool churn between lens counts")
    rig.free()


func _run() -> void:
    streams.shader = Streams
    root.add_child(camera)
    camera.current = true
    camera.position = Vector3(-0.2, 1.0, 0)
    _setup(true)
    var pool := rig.get_children()
    _check(pool.size() == 12, "three quartets only")
    for lamp: SpotLight3D in pool:
        _check(is_equal_approx(lamp.spot_angle, 23.5)
            and is_equal_approx(lamp.spot_angle_attenuation, 1.4)
            and is_equal_approx(lamp.spot_attenuation, 1.55),
            "preserve cone and falloff through the real-light handoff")
    for row in [0, 1, 2]:
        rig.sample(row)
        rig._process(0.12)
        _state([3, 4, 5] if row == 0 else [0, 1, 2])
    for step in 8:
        camera.position.x = 0.2 if step % 2 == 0 else -0.2
        rig._process(0.12)
        _state([0, 1, 2])
    var previous := _state([0, 1, 2])
    camera.position.x = 0.85
    for frame in 24:
        rig._process(1.0 / 60.0)
        var current := _state([])
        for slot in X.size():
            var diff := absf(current.get(slot, 0.0) - previous.get(slot, 0.0))
            _check(diff <= 0.20, "paused playback still fades a moving camera handoff")
        previous = current
    _state([0, 1, 3])
    _check(pool == rig.get_children(), "handoff reuses all nodes")
    rig.sample(3)
    rig._process(0.001)
    _check(_state([]).is_empty(), "programmed blackout is immediate")
    rig.sample(1)
    camera.position.z = 19.0
    rig._process(0.12)
    var fade := _state([0, 1, 2])
    _check(fade[0] > 0 and fade[0] < 1, "distance fade reaches the material")
    camera.position.z = 26.0
    rig._process(0.12)
    _check(_state([]).is_empty(), "out of range")
    camera.position.z = 0.0
    rig._process(0.12)
    _state([0, 1, 2])
    camera.clear_current(false)
    rig._process(0.01)
    _check(_state([]).is_empty(), "lost camera")
    camera.current = true
    rig._process(0.01)
    _state([0, 1, 2])
    rig.free()
    rig = Spots.new()
    _setup(false)
    _check(rig.get_child_count() == 0, "no low-tier pool")
    _check(streams.get_shader_parameter("cluster_heads") == EMPTY, "reset reused material slots")
    _check(streams.get_shader_parameter("cluster_weights") == Vector4.ZERO, "reset reused weights")
    rig.free()
    _alternate_mounts()
    camera.free()
    print("FOLLOW_POOL checks=", checks, " failures=", failures)
    quit(1 if failures else 0)
