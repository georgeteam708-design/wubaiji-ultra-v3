extends RefCounted
## Detached workshop models. Callers own the returned nodes and share the mesh resources.

const Assets := preload("res://assets.gd")
const Biomes := preload("res://sandbox/biomes.gd")
const Nozzle := preload("res://water/nozzle.gd")
const TreeDetail := preload("res://sandbox/tree_detail.gd")
const TITLES := {
    "land": "地块",
    "water": "水面",
    "bridge": "桥梁",
    "house": "房屋",
    "tower": "钟塔",
    "tree": "林木",
    "jet": "双轴喷头",
    "jet_line": "直排喷头",
    "jet_ring": "环形喷头",
}
const JET_COUNTS := {"jet": 1, "jet_line": 5, "jet_ring": 12}
# The authored hexes have a unit radius. Match application/landscape.py in metres.
const TILE_RADIUS := 3.0

var _root := ""
var _assets := Assets.new()
var _templates: Dictionary[String, Node3D] = {}
var _reduced: Dictionary[String, Mesh] = {}
var _tree: TreeDetail
var _jet_mesh: Mesh
var _jet_checked := false
var _world := ""
var _equipment: Dictionary[String, Dictionary] = {}


func setup(content_root: String, world_key := "") -> void:
    clear()
    _root = content_root
    _world = world_key
    _read_equipment()


func _read_equipment() -> void:
    # A first-generation package only includes brushes and the hydraulic reference.
    var path := _root.path_join("equipment/catalog.json")
    if _root.is_empty() or not FileAccess.file_exists(path):
        return
    var source := FileAccess.open(path, FileAccess.READ)
    if not source or source.get_length() > 512 * 1024:
        return
    var parser := JSON.new()
    if parser.parse(source.get_as_text()) != OK or not parser.data is Array:
        return
    for entry: Variant in parser.data:
        if not entry is Dictionary or not entry.get("key") is String or not entry.get("title") is String:
            continue
        var key: String = entry.key
        if key.length() > 80 or not key.is_valid_ascii_identifier() or has_item(key):
            continue
        var relative := "equipment/" + key + ".glb"
        if entry.get("path") != relative or entry.title.is_empty():
            continue
        if entry.get("category") not in ["jet", "light", "laser", "projector", "utility"]:
            continue
        if FileAccess.file_exists(_root.path_join(relative)):
            _equipment[key] = {"key": key, "title": entry.title, "kind": "device",
                "category": entry.category, "path": relative}
            # A retired catalog card can still be referenced by a saved placement or show.
            if entry.get("hidden") is bool and entry.hidden:
                _equipment[key]["hidden"] = true
            var outlet: Variant = entry.get("outlet")
            if _valid_outlet(outlet):
                _equipment[key]["outlet"] = outlet


static func _valid_outlet(value: Variant) -> bool:
    if not value is Array or value.size() != 3:
        return false
    for axis in value:
        if typeof(axis) not in [TYPE_INT, TYPE_FLOAT] or not is_finite(float(axis)):
            return false
    return Assets.vec(value).is_finite()


func title(key: String) -> String:
    if _equipment.has(key):
        return _equipment[key].title
    if key in Biomes.KEYS:
        return Biomes.title(key, _world)
    return TITLES.get(key, key)


func is_device(key: String) -> bool:
    return key in JET_COUNTS or _equipment.has(key)


func catalog() -> Array[Dictionary]:
    var items: Array[Dictionary] = []
    # Slots 1–6 are terrain, slot 7 is the single nozzle. Legacy line/ring keys
    # still instantiate for saved layouts, but new arrays use the layout tools.
    for key: String in Biomes.KEYS:
        items.append({"key": key, "title": title(key), "kind": "terrain", "category": "terrain"})
    var preferred:="jet_oase" if _equipment.has("jet_oase") else "jet"
    if preferred=="jet_oase":
        items.append(_equipment.jet_oase.duplicate(true))
    items.append({"key": "jet", "title": title("jet"), "kind": "device", "category": "jet"})
    for entry: Dictionary in _equipment.values():
        if entry.key!=preferred and not entry.get("hidden", false):
            items.append(entry.duplicate(true))
    return items


func has_item(key: String) -> bool:
    return TITLES.has(key) or _equipment.has(key)


func instantiate_item(key: String) -> Node3D:
    if _root.is_empty() or not has_item(key):
        return null
    if not _templates.has(key):
        # Cache failures too, so a missing asset costs one attempt per content root.
        _templates[key] = _make_template(key)
    var template := _templates[key]
    return template.duplicate() as Node3D if template != null else null


func _make_template(key: String) -> Node3D:
    var model: Node3D
    if key == "jet" and _has_glb_header(_root.path_join("equipment/jet_dual_basic.glb")):
        model=_assets.load_glb(_root.path_join("equipment/jet_dual_basic.glb"),false)
        if model==null: model=_make_jets(key)
        if not model: return null
    elif key in JET_COUNTS:
        model = _make_jets(key)
        if model == null:
            return null
    else:
        var path := _root.path_join("brush").path_join(key + ".glb")
        if _equipment.has(key):
            path = _root.path_join(_equipment[key].path)
        if not _has_glb_header(path):
            return null
        # This cache owns the complete template, so skip a second cache of the source scene.
        model = _assets.load_glb(path, false)
        if model == null:
            return null
        if not _has_geometry(model):
            model.free()
            return null
        if key == "land" or key == "water":
            model.scale *= TILE_RADIUS
        if key in Biomes.KEYS:
            Biomes.decorate(model, key, _world)
    var item := Node3D.new()
    item.name = key
    # An outlet is a local reference point. The mesh base stays at the placement anchor.
    if _equipment.has(key) and _equipment[key].has("outlet"):
        item.set_meta("outlet", Assets.vec(_equipment[key].outlet))
    item.add_child(model)
    return item


## Local outlet transforms in metres. Also usable without a renderer for layout queries.
static func jet_layout(key: String) -> Array[Transform3D]:
    var count: int = JET_COUNTS.get(key, 0)
    var poses: Array[Transform3D] = []
    for i in count:
        var pose := Transform3D(Basis.IDENTITY, Nozzle.OUTLET)
        if key == "jet_ring":
            pose.basis = Basis(Vector3.UP, TAU * i / count)
            pose.origin += pose.basis.z * 2.0
        else:
            pose.origin.x = i - (count - 1) * 0.5
        poses.append(pose)
    return poses


func _make_jets(key: String) -> GeometryInstance3D:
    if not _jet_checked:
        _jet_checked = true
        var path := _root.path_join("jet.bin.zlib")
        if FileAccess.file_exists(path):
            _jet_mesh = Nozzle.load_reference(path)
    if not _jet_mesh:
        return null
    # The renderer pivots around the outlet. Lift each mesh to rest its base at Y=0.
    var poses := jet_layout(key)
    if poses.size() == 1:
        var nozzle := MeshInstance3D.new()
        nozzle.mesh = _jet_mesh
        nozzle.transform = poses[0]
        return nozzle

    # Keep both arrangements inside a single hex. One shared, immutable batch per shape.
    var batch := MultiMesh.new()
    batch.transform_format = MultiMesh.TRANSFORM_3D
    batch.mesh = _jet_mesh
    batch.instance_count = poses.size()
    var bounds := AABB()
    for i in poses.size():
        batch.set_instance_transform(i, poses[i])
        var box := poses[i] * _jet_mesh.get_aabb()
        bounds = box if i == 0 else bounds.merge(box)
    batch.custom_aabb = bounds
    batch.set_meta("layout_poses", poses)
    var group := MultiMeshInstance3D.new()
    group.multimesh = batch
    # The headless renderer has no GPU instance buffer from which to read the extents.
    group.custom_aabb = bounds
    return group


func _has_glb_header(path: String) -> bool:
    var file := FileAccess.open(path, FileAccess.READ)
    return file != null and file.get_length() >= 20 and file.get_32() == 0x46546C67 \
        and file.get_32() == 2 and file.get_32() == file.get_length()


func _has_geometry(node: Node) -> bool:
    if node is MeshInstance3D and node.mesh != null and node.mesh.get_surface_count() > 0:
        return true
    for child in node.get_children():
        if _has_geometry(child):
            return true
    return false


static func _free_templates(templates: Dictionary[String, Node3D]) -> void:
    for node: Node3D in templates.values():
        if node != null:
            node.free()
    templates.clear()


func clear() -> void:
    _free_templates(_templates)
    _reduced.clear()
    _tree = null
    _equipment.clear()
    _assets.clear()
    _jet_mesh = null
    _jet_checked = false


func _notification(what: int) -> void:
    if what == NOTIFICATION_PREDELETE:
        # A RefCounted with zero references can no longer call its own instance methods.
        _free_templates(_templates)


func measured(key: String, bounds_cache: Dictionary) -> Node3D:
    var model := instantiate_item(key)
    if model and not bounds_cache.has(key):
        var box := AABB()
        for part: GeometryInstance3D in model.find_children("*", "GeometryInstance3D", true, false):
            var local := part.transform
            var parent := part.get_parent()
            while parent != model:
                if parent is Node3D:
                    local = parent.transform * local
                parent = parent.get_parent()
            var bounds := part.custom_aabb if part.custom_aabb.has_volume() else part.get_aabb()
            box = box.merge(local * bounds)
        bounds_cache[key] = box
    return model


static func _single_mesh(node: Node3D) -> MeshInstance3D:
    # The equipment bake produces one rigid mesh at the placement origin.
    while node and node.transform.is_equal_approx(Transform3D.IDENTITY):
        if node is MeshInstance3D:
            if node.get_child_count() == 0 and node.mesh and not node.skin \
                    and node.mesh.get_surface_count() and not node.mesh.get_blend_shape_count():
                return node
            return null
        if node.get_child_count() != 1:
            return null
        node = node.get_child(0) as Node3D
    return null


func _load_reduced(key: String, box: AABB) -> Mesh:
    # Motion exports use the same neutral bind pose. The extra UV data is inert here.
    for folder in ["equipment/lod", "equipment/motion/lod"]:
        var path := _root.path_join(folder).path_join(key + ".glb")
        if not FileAccess.file_exists(path) or not _has_glb_header(path):
            continue
        var source := _assets.load_glb(path, false)
        if not source:
            continue
        var part := _single_mesh(source)
        var mesh: Mesh = part.mesh if part else null
        source.free()
        if not mesh:
            continue
        var other := mesh.get_aabb()
        if other.has_volume() and absf(other.position.y - box.position.y) <= 0.001 \
                and other.get_center().distance_to(box.get_center()) <= 0.01 \
                and (other.size - box.size).abs().length() <= minf(0.025, box.get_longest_axis_size() * 0.03):
            return mesh
    return null


func _detail_pair(body: Node3D, key: String) -> MeshInstance3D:
    if not body or not _equipment.has(key):
        return null
    var high := _single_mesh(body)
    if not high:
        return null
    if not _reduced.has(key):
        _reduced[key] = _load_reduced(key, high.mesh.get_aabb())
    return high if _reduced[key] else null


func _load_tree_lod() -> Node3D:
    var path := _root.path_join("brush/tree_lod.glb")
    if not FileAccess.file_exists(path) or not _has_glb_header(path):
        return null
    return _assets.load_glb(path, false)


func _tree_detail(body: Node3D) -> TreeDetail:
    if not _tree:
        _tree = TreeDetail.new()
        _tree.setup(body, _load_tree_lod)
    return _tree


func tree_hit(origin: Vector3, direction: Vector3, box_hit: Vector3) -> Variant:
    return _tree.hit(origin, direction.normalized(), box_hit) if _tree else box_hit


func ghost(key: String, bounds_cache: Dictionary) -> Node3D:
    var body := measured(key, bounds_cache)
    if body and key == "tree":
        _tree_detail(body).preview(body)
        return body
    var high := _detail_pair(body, key)
    if high:
        high.mesh = _reduced[key]
    return body


func placed(key: String, bounds_cache: Dictionary, factor: float) -> Node3D:
    var body := measured(key, bounds_cache)
    if body and key == "tree":
        var pairs := _tree_detail(body).place(body)
        if not pairs.is_empty():
            body.set_meta(&"detail_pair", pairs)
            update_detail(body, factor)
        return body
    var high := _detail_pair(body, key)
    if high:
        var low := MeshInstance3D.new()
        low.mesh = _reduced[key]
        high.custom_aabb = high.mesh.get_aabb().merge(low.mesh.get_aabb())
        low.custom_aabb = high.custom_aabb
        body.add_child(low)
        body.set_meta(&"detail_pair", [high, low])
        update_detail(body, factor)
    return body


static func update_detail(body: Node3D, factor: float) -> void:
    if not body or not body.has_meta(&"detail_pair"):
        return
    var pairs: Array = body.get_meta(&"detail_pair")
    for i in range(0, pairs.size(), 2):
        var high: MeshInstance3D = pairs[i]
        var low: MeshInstance3D = pairs[i + 1]
        var distance := maxf(2.0, high.custom_aabb.get_longest_axis_size() * 6.0) * factor
        high.visibility_range_end = distance
        low.visibility_range_begin = distance
        high.visibility_range_end_margin = distance * 0.04
        low.visibility_range_begin_margin = distance * 0.04


static func preview(ghost: Node3D, accent: Color) -> void:
    ghost.name = "PlacementPreview"
    ghost.visible = false
    var tint := StandardMaterial3D.new()
    tint.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
    tint.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
    tint.albedo_color = Color(accent, 0.19)
    tint.depth_draw_mode = BaseMaterial3D.DEPTH_DRAW_DISABLED
    for mesh: GeometryInstance3D in ghost.find_children("*","GeometryInstance3D",true,false):
        mesh.material_overlay = tint
        mesh.transparency = 0.28
        mesh.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
        mesh.gi_mode = GeometryInstance3D.GI_MODE_DISABLED
