extends RefCounted
## Workshop reads the world from the penultimate segment. A non-numeric suffix
## keeps the new namespace disjoint from every old name/world/count identifier.
const Storage := preload("res://sandbox/storage.gd")
const OFFER := "LegacySandboxImport"
const PROJECT := &"_sandbox_project_key"


static func project(data: Dictionary, path: String, packaged := false) -> String:
    if packaged:
        return "demo"
    var saved: Variant = data.get("sandbox_id", "")
    if saved is String and saved.length() == 64 and saved.is_valid_hex_number(false) \
            and not saved.begins_with("+") and not saved.begins_with("-"):
        return "project-" + saved.to_lower()
    # Old snapshots and unsaved projects have no durable file identity. Ignore
    # export tickets, animation data, cue revisions and order of enumeration.
    var file := path.replace("\\", "/").simplify_path()
    if OS.get_name() == "Windows":
        file = file.to_lower()
    var members := PackedStringArray()
    for group in ["fixtures", "devices", "models", "visuals"]:
        for row: Dictionary in data.get(group, []):
            var id := str(row.get("id", ""))
            if id.is_empty():
                id = JSON.stringify([row.get("family"), row.get("name"), row.get("path"),
                    row.get("anchor_position", row.get("position"))], "", true, true)
            members.append(group + "/" + id)
    members.sort()
    # An empty unnamed layout carries no stable object identity. Keep its
    # ticket rather than attach another blank project's work automatically.
    if not members.is_empty() and (file.begins_with("user://inbox/") or file.get_base_dir().get_file().begins_with("wbj-stage-")):
        file = ""
    return "snapshot-" + JSON.stringify([file, data.name, members]).sha256_text()


static func _model_key(model: Node3D) -> String:
    # The free-map import is a transient GLTF scene with no scene_file_path.
    # Cache its layout signature without copying mesh buffers or hashing a GLB.
    const SIGNATURE := &"_sandbox_model_key"
    if not model.has_meta(SIGNATURE):
        var parts := PackedStringArray()
        var nodes := model.find_children("*", "MeshInstance3D", true, false)
        if model is MeshInstance3D:
            nodes.push_front(model)
        for item: MeshInstance3D in nodes:
            if item.mesh:
                parts.append(str(model.get_path_to(item), item.transform, item.get_aabb(),
                    item.mesh.resource_name, item.mesh.get_surface_count()))
        model.set_meta(SIGNATURE, JSON.stringify(parts).sha256_text())
    return model.get_meta(SIGNATURE)


static func resolve(stage: Node, world: String) -> String:
    var previous := stage.get_node_or_null(OFFER)
    if previous:
        previous.free()
    if not stage.has_meta(PROJECT):
        stage.set_meta(PROJECT, project(stage.data, stage.input_path,
            stage.input_path == stage.root.path_join("demo.json")))
    var prefix: String = stage.get_meta(PROJECT)
    if world.is_empty() and is_instance_valid(stage._custom):
        prefix += "-" + _model_key(stage._custom)
    var id := prefix + "/" + world + "/layout-v2"
    var legacy := Storage.new()
    legacy.setup(str(stage.data.name) + "/" + world + "/" + str(stage.data.fixtures.size()))
    if FileAccess.file_exists(legacy._path) or FileAccess.file_exists(legacy._path + ".bak"):
        var target := Storage.new()
        target.setup(id)
        if not LegacyImport.occupied(target):
            var prompt := LegacyImport.new()
            prompt.name = OFFER
            stage.add_child(prompt)
            prompt.watch.call_deferred(stage, legacy, target, id)
    return id


class LegacyImport:
    extends ConfirmationDialog

    var _stage: Node
    var _source: Storage
    var _target: Storage
    var _id: String
    var _items: Array
    var _draft: Dictionary

    static func occupied(store: Storage) -> bool:
        for suffix in ["", ".bak", ".tmp"]:
            var path: String = store._path + suffix
            if FileAccess.file_exists(path) or DirAccess.dir_exists_absolute(path):
                return true
        return false

    func watch(stage: Node, source: Storage, target: Storage, id: String) -> void:
        _stage = stage
        _source = source
        _target = target
        _id = id
        theme = stage.hud.screen.theme
        title = "旧版沙盘"
        ok_button_text = "导入副本"
        cancel_button_text = "暂不导入"
        confirmed.connect(_import)
        canceled.connect(queue_free)
        var layer: CanvasLayer = stage.workshop._layer
        if layer.visible:
            _offer()
        else:
            layer.visibility_changed.connect(_offer, CONNECT_ONE_SHOT)

    func _empty() -> bool:
        var tool = _stage.workshop
        return tool._store._path == _target._path and tool._active and not tool._dirty \
            and not tool._drawing and not tool._moving and tool._blocked.is_empty() \
            and tool.serialize().is_empty() and tool._pending.is_empty() and tool._draft.snapshot().is_empty() \
            and not occupied(_target)

    func _offer() -> void:
        if not _empty():
            queue_free()
            return
        _items = _source.load_items()
        _draft = _source.draft
        if not _source.last_error.is_empty():
            _stage.workshop.notice.emit("旧版沙盘无法读取，原件已保留")
            queue_free()
            return
        if _items.is_empty() and _draft.is_empty():
            queue_free()
            return
        var catalog = _stage.workshop._models
        if (not _draft.is_empty() and not catalog.is_device(_draft.key)) \
                or _items.any(func(row: Dictionary): return not catalog.has_item(row.key)):
            _stage.workshop.notice.emit("旧版沙盘有暂不可用的模型，原件已保留")
            queue_free()
            return
        var hint := "，含一份布置草稿" if not _draft.is_empty() else ""
        dialog_text = "发现同名旧沙盘，共 %d 件物品%s。\n无法确认所属工程。要复制到当前场地吗？" % [_items.size(), hint]
        popup_centered()

    func _import() -> void:
        queue_free()
        var tool = _stage.workshop
        # A second window might have saved either side while the prompt was open.
        if not _empty() or _source.load_items() != _items or _source.draft != _draft \
                or not _source.last_error.is_empty():
            tool.notice.emit("存档已变化，未导入旧版沙盘")
            return
        if not _target.save_items(_items, _draft):
            tool.notice.emit(_target.last_error)
            return
        tool.setup(_stage.camera, _stage.data.water_y, _stage.root, _id, _stage.face)
        tool.set_active(true)
        if tool._blocked.is_empty():
            tool.notice.emit("已导入旧版沙盘副本")
