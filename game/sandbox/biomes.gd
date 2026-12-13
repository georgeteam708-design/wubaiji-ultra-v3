extends RefCounted
## Dress only the detached brush template. Placed copies share its overrides and trim mesh.
## Dimensions follow tools/generate_landscape.py in local space, including the two unit hexes.

const KEYS := ["land", "water", "bridge", "house", "tower", "tree"]
const TITLES := {
    "tide":   ["潮岸台", "潮池", "悬索桥", "观潮屋", "日晷塔", "暮枫"],
    "forest": ["苔屿", "睡莲池", "藤萝桥", "花圃屋", "藤亭塔", "溪谷枫"],
    "cloud":  ["云礁", "碧潭", "风帆桥", "帆篷屋", "风标塔", "迎风枫"],
    "ember":  ["玄岩台", "熔纹池", "锻铁桥", "铸坊", "熔炉塔", "火枫"],
    "aurora": ["霜原", "浮冰池", "垂冰桥", "覆雪屋", "星钟塔", "雾凇枫"],
    "quay":   ["石岸", "镜池", "铜廊桥", "商亭", "港灯塔", "行道枫"],
    "aether": ["天庭台", "金环池", "白拱桥", "拱廊屋", "浑天仪", "金庭枫"],
}
# Stone, turf, enamel, tile, foliage, window light and architectural trim.
const FINISH := {
    "tide":   ["fff0dc", "ffdf98", "26768a", "aa563c", "ffab50", "ffb462", "c88043"],
    "forest": ["d5e6c0", "b5da95", "21625b", "31665b", "9fd285", "ffcf83", "609444"],
    "cloud":  ["e0fbfa", "b0ecd8", "249d9a", "348b92", "9de6c4", "fff0b4", "ffefca"],
    "ember":  ["938397", "776573", "422d4b", "483949", "f36c39", "ff6d1c", "ab6947"],
    "aurora": ["cfecff", "e4f6ff", "316f9a", "6199b6", "9edbf7", "68f8f6", "b4edff"],
    "quay":   ["b9b6b4", "8b9778", "285976", "423844", "ca974f", "ffce91", "ac7542"],
    "aether": ["fffbeb", "f5efab", "397ec0", "dcb56d", "ffb540", "8dcfff", "dfad56"],
}


static func title(key: String, world: String) -> String:
    var i := KEYS.find(key)
    if i < 0:
        return key
    return TITLES.get(world, ["地块", "水面", "桥梁", "房屋", "钟塔", "林木"])[i]


static func decorate(root: Node3D, key: String, world: String) -> void:
    if not root or not world in FINISH or not key in KEYS or root.has_node("BiomeTrim") or root.has_meta(&"solid_maple"):
        return
    var palette: Array = FINISH[world]
    var overrides := {}
    var parts := root.find_children("*", "MeshInstance3D", true, false)
    if root is MeshInstance3D:
        parts.append(root)
    for part: MeshInstance3D in parts:
        if not part.mesh:
            continue
        for i in part.mesh.get_surface_count():
            var source := part.get_active_material(i) as BaseMaterial3D
            if source:
                if key == "tree" and source.resource_name == "Maple foliage" \
                        and source.transparency == BaseMaterial3D.TRANSPARENCY_DISABLED:
                    root.set_meta(&"solid_maple", true)
                if not overrides.has(source):
                    overrides[source] = _finish(source, world, palette)
                part.set_surface_override_material(i, overrides[source])
    # The solid brush has its own spreading roots. No legacy cone clumps at its foot.
    if root.has_meta(&"solid_maple"):
        return
    var trim := Trim.new()
    var accent := Color(palette[6])
    match key:
        "land", "water":
            _shore(trim, world, key == "land", accent)
        "bridge":
            _bridge(trim, world, accent)
        "house":
            _house(trim, world, accent)
        "tower":
            _tower(trim, world, accent)
        "tree":
            _undergrowth(trim, world, accent)
    root.add_child(trim.build())


static func _finish(source: BaseMaterial3D, world: String, colors: Array) -> BaseMaterial3D:
    # Preserve authored relief, UVs and leaf alpha. Only the instance owns this finish.
    var mat := source.duplicate(false) as BaseMaterial3D
    match source.resource_name:
        "Mineral", "Maple bark", "Aged brass":
            mat.albedo_color = Color(colors[0])
        "Meadow":
            mat.albedo_color = Color(colors[1])
            if world in ["aurora", "ember"]:
                mat.albedo_texture = null
                mat.roughness = 0.74 if world == "aurora" else 0.87
        "Lagoon enamel", "Weathered ceramic":
            # The original clay vertex tint is red. Keep the baked grain for other glazes.
            mat.vertex_color_use_as_albedo = false
            mat.albedo_color = Color(colors[2] if source.resource_name == "Lagoon enamel" else colors[3])
        "Maple foliage":
            mat.albedo_color = Color(colors[4])
            # Warm backlighting through the canopy at low sun angles.
            mat.backlight_enabled = true
            mat.backlight = mat.albedo_color.darkened(0.58)
            if world in ["aurora", "aether", "ember"]:
                mat.emission_enabled = true
                mat.emission = Color(colors[4])
                mat.emission_energy_multiplier = 0.09 if world == "aurora" else 0.045
        "Amber panes", "Frosted panes":
            mat.emission_enabled = true
            mat.emission = Color(colors[5])
            mat.emission_energy_multiplier = 1.15 if world in ["ember", "aurora"] else 0.44
    return mat


class Trim:
    # One indexed, opaque, vertex-coloured surface. All coordinates are brush-local.
    var tool := SurfaceTool.new()

    func _init() -> void:
        tool.begin(Mesh.PRIMITIVE_TRIANGLES)

    func face(a: Vector3, b: Vector3, c: Vector3, color: Color) -> void:
        tool.set_normal((c - a).cross(b - a).normalized())
        tool.set_color(color)
        tool.add_vertex(a)
        tool.add_vertex(b)
        tool.add_vertex(c)

    func beam(a: Vector3, b: Vector3, radius: float, color: Color, tip := -1.0, sides := 5) -> void:
        var axis := (b - a).normalized()
        var u := axis.cross(Vector3.UP if absf(axis.y) < 0.9 else Vector3.RIGHT).normalized()
        var v := axis.cross(u)
        var r := radius if tip < 0 else tip
        var last := u
        for i in range(1, sides + 1):
            var t := TAU * i / sides
            var next := u * cos(t) + v * sin(t)
            var p := a + last * radius
            var q := a + next * radius
            face(a, p, q, color)
            face(p, b + next * r, q, color)
            if r > 0:
                face(p, b + last * r, b + next * r, color)
                face(b, b + next * r, b + last * r, color)
            last = next

    func arc(center: Vector3, u: Vector3, v: Vector3, radius: float, color: Color, angle := TAU) -> void:
        # Parallel sections make one continuous metal band, with no caps between segments.
        var count := ceili(24 * angle / TAU)
        var normal := u.cross(v).normalized() * radius
        var previous := PackedVector3Array()
        for i in count + 1:
            var t := angle * i / count
            var point := center + u * cos(t) + v * sin(t)
            var radial := (v * cos(t) - u * sin(t)).cross(normal).normalized() * radius
            var section := PackedVector3Array([point + radial, point - normal, point - radial, point + normal])
            if i:
                for j in 4:
                    face(previous[j-1], section[j-1], section[j], color)
                    face(previous[j-1], section[j], previous[j], color)
            if angle < TAU and (i == 0 or i == count):
                var cap := section.duplicate()
                if i:
                    cap.reverse()
                face(cap[0], cap[1], cap[2], color)
                face(cap[0], cap[2], cap[3], color)
            previous = section

    func build() -> MeshInstance3D:
        var mat := StandardMaterial3D.new()
        mat.vertex_color_use_as_albedo = true
        mat.vertex_color_is_srgb = true
        mat.roughness = 0.57
        mat.metallic = 0.16
        tool.set_material(mat)
        tool.index()
        var part := MeshInstance3D.new()
        part.name = "BiomeTrim"
        part.mesh = tool.commit()
        part.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
        return part


static func _shore(t: Trim, world: String, land: bool, accent: Color) -> void:
    var y := 0.45 if land else 0.08
    # Leave all six tile edges untouched and the centre open for buildings and jets.
    var p := Vector3(0.54, y, 0.28)
    if world == "aether":
        var radius := 0.795 if land else 0.69
        t.arc(Vector3.UP * (y + 0.002), Vector3.RIGHT * radius, Vector3.BACK * radius, 0.009, accent)
        if land:
            for i in 6:
                var at := Vector3.UP * y + Vector3.RIGHT.rotated(Vector3.UP, TAU * i / 6) * radius
                t.beam(at, at + Vector3.UP * 0.009, 0.046, accent, 0.031, 4)
    elif not land:
        _surface(t, p, world, accent)
    elif world == "forest":
        for base: Vector3 in [p, p + Vector3(0.18,0,-0.33)]:
            for i in 7:
                var lean := Vector3.RIGHT.rotated(Vector3.UP, TAU * i / 7)
                var tip := base + lean * (0.077 + 0.033 * sin(i * 2.6)) + Vector3.UP * 0.051
                t.beam(base, tip, 0.024, accent.lightened(0.06 * i), 0, 4)
    else:
        # Bedded sandstone, pale limestone, columnar basalt or frost splinters.
        var stone := Color("554450") if world == "ember" else accent.lightened(0.24)
        var cluster := [Vector3(0,0,0), Vector3(0.126,0,-0.064), Vector3(0.037,0,-0.141),
            Vector3(0.204,0,-0.231), Vector3(0.168,0,-0.38)]
        for i in cluster.size():
            var base: Vector3 = p + cluster[i] - Vector3.UP * 0.012
            var r := 0.09 - i * 0.009
            var height := 0.046 + 0.018 * sin(3.9 * i)
            var end := base + Vector3.UP * height
            if world == "ember":
                t.beam(base, base + Vector3.UP * 0.017, r + 0.004, Color("fb692d"), -1, 6)
                t.beam(base, end, r, stone, -1, 6)
            elif world == "aurora":
                t.beam(base, end + Vector3(0.03,0.044,0), r, stone, 0, 4)
            elif world == "cloud":
                t.beam(base, end + Vector3.UP * 0.04, r, Color("9ab3ad"), 0.39*r, 5)
            else:
                t.beam(base, end, r, stone.darkened(i * 0.06), 0.72*r, 7)


static func _surface(t: Trim, p: Vector3, world: String, accent: Color) -> void:
    match world:
        "forest":
            for offset: Vector3 in [Vector3.ZERO, Vector3(-0.17,0,0.07), Vector3(0.02,0,0.16)]:
                t.beam(p + offset, p + offset + Vector3.UP * 0.007, 0.077, Color("568558"), -1, 8)
            t.beam(p, p + Vector3.UP * 0.038, 0.014, Color("ffedce"), 0.036, 7)
        "aurora":
            for offset: Vector3 in [Vector3.ZERO, Vector3(-0.178,0,0.118), Vector3(0.04,0,-0.26)]:
                var at := p + offset
                var r := 0.145 - offset.length() * 0.4
                t.beam(at - Vector3.UP * 0.01, at + Vector3.UP * 0.014, r, accent, 0.86*r, 5)
        "ember":
            var prev := p + Vector3.UP * 0.002
            for i in 5:
                var next := prev + Vector3(0.016 + 0.092 * cos(i*2.6), 0, -0.13)
                t.beam(prev, next, 0.011, Color("e87842"), 0.005, 4)
                prev = next
        "cloud":
            for i in 3:
                var at := p + Vector3(0.16 - i * 0.07, 0.003, 0.06 * i)
                t.beam(at, at + Vector3(-0.25, 0, 0.12), 0.009, Color("a0e1d1"), 0, 4)
        _:
            for i in 2:
                var r := 0.13 + 0.065 * i
                t.arc(p + Vector3.UP * 0.003, Vector3.RIGHT * r, Vector3.BACK * r, 0.005,
                    Color("8bc1be"), PI * 0.88)


static func _sail(t: Trim, base: Vector3, wind: float, cloth: Color) -> void:
    var tip := base + Vector3.UP * 1.04
    var aft := base + Vector3(wind * 0.77, 0.17, 0)
    var belly := base + Vector3(wind * 0.29, 0.32, 0.17)
    t.beam(base, tip, 0.044, Color("926442"), 0.025)
    var hem := [base + Vector3.UP * 0.1, tip - Vector3.UP * 0.09, aft]
    for i in 3:
        t.face(hem[i], hem[i-1], belly, cloth)
        t.face(hem[i-1], hem[i], belly, cloth)
    t.beam(hem[0], aft, 0.025, Color("bc864c"))


static func _vine(t: Trim, anchor: Vector3, n: int) -> void:
    for i in n:
        var a := anchor + Vector3(i * 0.16, 0, 0)
        var b := a + Vector3(0.06, -0.24 - 0.17 * sin(i * 1.9), 0.08 * signf(anchor.z))
        t.beam(a, b, 0.116, Color("547e3a").lightened(0.13 * (i % 2)), 0.022)
        if i % 3 == 1:
            t.beam(b, b - Vector3.UP * 0.14, 0.064, Color("c7a5cc"), 0.013)


static func _bridge(t: Trim, world: String, accent: Color) -> void:
    for sign_z in [-1.0, 1.0]:
        var z: float = 1.316 * sign_z
        match world:
            "tide":
                for side in [-1.0, 1.0]:
                    var p := Vector3(3.147 * side, 1.78, z)
                    var top := p + Vector3.UP * 1.57
                    t.beam(p, top, 0.086, accent, 0.051)
                    t.beam(top, Vector3(4.72 * side, 1.7, z), 0.03, accent)
                    t.beam(top, Vector3(0, 2.55, z), 0.036, accent)
                    t.beam(Vector3(side*1.574, 2.06, z), Vector3(side*1.574, 2.95, z), 0.021, accent)
            "cloud":
                _sail(t, Vector3(-3.147 * sign_z, 1.78, z), sign_z, accent)
            "aether":
                for side in [-1.0, 1.0]:
                    t.arc(Vector3(side * 1.574, 1.32, z), Vector3.RIGHT * 1.55, Vector3.UP * 0.78, 0.071, Color("f8e7c5"), PI)
            "forest":
                _vine(t, Vector3(-2.25, 2.05, z * 1.05), 7)
                _vine(t, Vector3(0.49, 2.15, z * 1.05), 6)
            _:
                for i in range(-4, 5):
                    var x := i * 0.81
                    var p := Vector3(x, 1.24 - 0.0344*x*x, 1.50 * sign_z)
                    if world == "aurora":
                        t.beam(p, p - Vector3.UP * (0.36 + 0.18 * cos(4.5 * i)), 0.083, accent, 0)
                    else:
                        t.beam(p, p + Vector3(0.23,-0.39,0), 0.055, accent, 0.073, 4)


static func _house(t: Trim, world: String, accent: Color) -> void:
    var ridge := Vector3(-0.32, 3.9, 0)
    match world:
        "tide":
            var c := Vector3(-0.32, 2.91, 1.56)
            t.arc(c, Vector3.RIGHT * 0.34, Vector3.UP * 0.34, 0.048, accent)
            t.beam(c - Vector3.RIGHT * 0.34, c + Vector3.RIGHT * 0.34, 0.026, accent)
            t.beam(c - Vector3.BACK * 0.2, c + Vector3.UP * 0.22 + Vector3.BACK * 0.39, 0.062, accent, 0)
        "cloud":
            _sail(t, ridge, 1, accent)
        "forest":
            t.beam(Vector3(-1.8, 2.37, 1.525), Vector3(1.8, 2.37, 1.525), 0.085, Color("755133"), -1, 6)
            _vine(t, Vector3(-1.74, 2.37, 1.66), 7)
            _vine(t, Vector3(0.31, 2.37, 1.66), 10)
        "ember":
            var stack := Vector3(1.09, 3.89, -0.79)
            t.beam(stack, stack + Vector3.UP * 0.91, 0.26, Color("553e3c"), 0.19, 8)
            for y in [0.16, 0.63, 0.84]:
                t.beam(stack + Vector3.UP * y, stack + Vector3.UP * (y + 0.06), 0.26, accent, -1, 8)
        "aurora":
            t.beam(ridge + Vector3.FORWARD * 1.75, ridge + Vector3.BACK * 1.75, 0.136, Color("e8f8ff"))
            for side in [-1, 1]:
                for i in 7:
                    var p := Vector3(side * 1.98, 2.36, 1.49 - 0.41 * i)
                    t.beam(p, p - Vector3.UP * (0.44 + 0.21 * cos(2.5*i)), 0.07, accent, 0)
        "aether":
            var base := Vector3(-0.32, 0, 1.69)
            _cupola(t, ridge, accent)
            for side in [-1.0, 1.0]:
                var p: Vector3 = base + Vector3.RIGHT * (0.82 * side)
                t.beam(p, p + Vector3.UP * 1.94, 0.1, Color("f8e8c6"), 0.073, 8)
                t.beam(p + Vector3.UP * 1.89, p + Vector3.UP * 2.01, 0.128, accent, -1, 8)
            t.arc(base + Vector3.UP * 1.96, Vector3.RIGHT * 0.82, Vector3.UP * 0.74, 0.107, Color("ffedcf"), PI)
            t.beam(base + Vector3(0, 2.7, -0.35), base + Vector3(0, 2.7, 0.13), 0.104, accent, -1, 6)


static func _cupola(t: Trim, ridge: Vector3, accent: Color) -> void:
    # A stone drum sits into the roof; open columns carry the gold-ribbed observatory.
    var stone := Color("fff3d3")
    var center := ridge + Vector3.UP * 0.16
    var crown := center + Vector3.UP * 0.67
    t.beam(ridge - Vector3.UP * 0.66, center, 0.76, stone, 0.74, 12)
    t.beam(center, center + Vector3.UP * 0.10, 0.82, accent, 0.79, 12)
    for i in 8:
        var radial := Vector3.RIGHT.rotated(Vector3.UP, TAU*i/8) * 0.64
        t.beam(center + radial, crown + radial, 0.072, stone, 0.056, 5)
    t.beam(crown, crown + Vector3.UP * 0.09, 0.83, accent, 0.79, 12)
    var roof := crown + Vector3.UP * 0.09
    for i in 2:
        t.arc(roof, Vector3.RIGHT.rotated(Vector3.UP, PI*i*0.5)*0.75,
            Vector3.UP * 0.67, 0.048, accent, PI)
    t.beam(roof + Vector3.UP * 0.61, roof + Vector3.UP * 1.03, 0.097, accent, 0, 6)


static func _tower(t: Trim, world: String, accent: Color) -> void:
    var base := Vector3.UP * 3.86
    match world:
        "tide":
            var center := base + Vector3.UP * 0.59
            t.beam(base, center + Vector3.UP * 0.55, 0.06, accent, 0.019)
            t.arc(center, Vector3.RIGHT * 0.36, Vector3.UP * 0.36, 0.041, accent)
            t.beam(center - Vector3.RIGHT * 0.62, center + Vector3.RIGHT * 0.62, 0.03, accent)
            t.beam(center + Vector3.RIGHT * 0.53, center + Vector3.RIGHT * 0.82, 0.116, accent, 0, 4)
        "cloud":
            _sail(t, base, -1.0, accent)
            _sail(t, base + Vector3.UP * 0.46, 1.0, Color("84d4cd"))
        "forest":
            for i in 8:
                var p := Vector3.BACK.rotated(Vector3.UP, TAU * i / 8)
                var stalk := p * 0.93 + Vector3.UP * 3.09
                t.beam(stalk, stalk * Vector3(1.04, 1, 1.04) - Vector3.UP * (0.36 + 0.21 * cos(i * 2.3)), 0.15, accent, 0.02)
                t.beam(stalk, p * 0.29 + Vector3.UP * 3.65, 0.061, Color("b99454"), 0.034)
        "aurora":
            var center := base + Vector3.UP * 0.52
            t.arc(center, Vector3.RIGHT * 0.58, Vector3.UP * 0.58, 0.054, accent)
            t.beam(base, center + Vector3.UP * 0.84, 0.057, Color("daefff"), 0)
            t.beam(center + Vector3(0.36,0.38,0), center - Vector3(0.19,0.2,0), 0.061, accent, 0.02)
            t.beam(center - Vector3.BACK * 0.08, center + Vector3.BACK * 0.17, 0.14, Color("fff6d1"), 0)
        "ember":
            for i in 6:
                var p := Vector3.BACK.rotated(Vector3.UP, TAU * i / 6)
                t.beam(p * 0.7 + Vector3.UP * 3.08, p * 0.49 + Vector3.UP * 4.39,
                    0.121, Color("583f42"), 0.065, 6)
            t.beam(base, base + Vector3.UP * 0.24, 0.27, accent, 0.34, 8)
            t.beam(base + Vector3.UP * 0.24, base + Vector3.UP * 0.84, 0.34, Color("ff8e34"), 0, 8)
        "aether":
            var center := base + Vector3.UP * 0.75
            t.arc(center, Vector3.RIGHT * 0.82, Vector3.UP * 0.82, 0.056, accent)
            t.arc(center, Vector3(0.61, 0.45, 0), Vector3.BACK * 0.76, 0.042, Color("885c37"))
            t.arc(center, Vector3.LEFT * 0.69, Vector3(0, 0.35, 0.59), 0.044, Color("fbd380"))
            t.beam(center, center - Vector3.UP * 0.26, 0.24, Color("2476ba"), 0, 8)
            t.beam(center, center + Vector3.UP * 0.26, 0.24, Color("83d9ff"), 0, 8)


static func _undergrowth(t: Trim, world: String, accent: Color) -> void:
    var offset := Vector3(0.57, 0.0, 0.38)
    for i in 5:
        var p := offset + Vector3.BACK.rotated(Vector3.UP, TAU * i / 5) * 0.34
        var height := 0.44 + 0.22 * sin(4.69 * i)
        var sun := accent.lightened(0.14 * (i % 2))
        match world:
            "aurora", "ember":
                var foot := p + Vector3.UP * height * 0.69
                t.beam(p, foot, 0.12, accent.darkened(0.25), 0.102, 6)
                t.beam(foot, p + Vector3.UP * height, 0.102, sun, 0 if world == "aurora" else 0.081, 6)
            "aether":
                # Slim cypress silhouettes beneath the gold maple canopy.
                var mid := p + Vector3.UP * height
                t.beam(p, mid, 0.11, Color("284c42"), 0.15, 6)
                t.beam(mid, mid + Vector3.UP * (1.7 * height), 0.15, Color("42705a"), 0, 6)
            _:
                for k in 3:
                    var lean := Vector3.RIGHT.rotated(Vector3.UP, TAU * k / 3 + i) * 0.21
                    var tip := p + lean + Vector3.UP * height
                    if world == "cloud":
                        tip.x += 0.25
                    t.beam(p, tip, 0.049, sun if world == "forest" else Color("899757"), 0, 4)
                    if k == 0 and world != "forest":
                        t.beam(tip, tip + Vector3.UP * 0.16, 0.042, sun, 0.012, 4)
