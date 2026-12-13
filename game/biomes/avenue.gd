extends RefCounted
## Baked soil bounds are the placement contract. The imported world stays
## editable in Blender and the game changes detail with the actual camera.

static func populate(venue: Node3D, make_tree: Callable) -> void:
    var scale := venue.global_basis.get_scale().y
    for well: MeshInstance3D in venue.find_children("Tree well *", "MeshInstance3D", true, false):
        if not well.mesh or well.has_meta(&"planted"): continue
        var box := well.get_aabb()
        var seed := int(well.name.get_slice(" ", 2))
        var size := 1.38 + 0.17 * sin(7.87 * seed)
        var tree: Node3D = make_tree.call(size * scale)
        if not tree: return
        var centre := box.get_center()
        tree.position = Vector3(centre.x, box.end.y - 0.008, centre.z)
        tree.rotation.y = 2.399963 * seed
        tree.scale = Vector3(size, size * (1.0 + 0.095 * cos(seed * 13.87)), size)
        well.add_child(tree)
        well.set_meta(&"planted", true)
