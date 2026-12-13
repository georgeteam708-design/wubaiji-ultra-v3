extends RefCounted
## Capture from the real scene instead of stretching the window's backing texture.
## Only the temporary viewport owns a second camera. No CanvasLayers are shared.
const LIMIT := Vector2i(3840, 2160)
const NAME := "StageStill"
const JOB := "StillEncoding"


static func busy(app: Node) -> bool:
    return app.has_node(NAME) or app.has_node(JOB)


static func _size(source: Vector2i) -> Vector2i:
    if source.x < 2 or source.y < 2:
        return Vector2i.ZERO
    var scale := minf(float(LIMIT.x) / source.x, float(LIMIT.y) / source.y)
    return Vector2i((Vector2(source) * scale).round()).max(Vector2i(2, 2)).min(LIMIT)


static func _camera(source: Camera3D) -> Camera3D:
    var eye := Camera3D.new()
    eye.keep_aspect = source.keep_aspect
    eye.projection = source.projection
    eye.fov = source.fov
    eye.size = source.size
    eye.frustum_offset = source.frustum_offset
    eye.near = source.near
    eye.far = source.far
    eye.cull_mask = source.cull_mask
    eye.environment = source.environment
    eye.attributes = source.attributes
    eye.compositor = source.compositor
    # This already includes the source's h_offset and v_offset.
    eye.transform = source.get_camera_transform()
    return eye


static func take(app: Node) -> Image:
    if not is_instance_valid(app) or not app.is_inside_tree() or busy(app):
        return null
    var main := app.get_viewport()
    var camera := main.get_camera_3d()
    var dims := _size(app.get_window().size)
    if not camera or dims == Vector2i.ZERO:
        return null
    var photo := SubViewport.new()
    photo.name = NAME
    photo.gui_disable_input = true
    photo.world_3d = main.find_world_3d()
    photo.size = dims
    photo.scaling_3d_mode = Viewport.SCALING_3D_MODE_BILINEAR
    photo.scaling_3d_scale = 1.0
    photo.use_taa = false
    photo.msaa_3d = Viewport.MSAA_DISABLED
    photo.screen_space_aa = Viewport.SCREEN_SPACE_AA_SMAA
    photo.positional_shadow_atlas_size = main.positional_shadow_atlas_size
    photo.render_target_update_mode = SubViewport.UPDATE_DISABLED
    var water: Node = app.basin
    var saved := Vector2i.ZERO
    if is_instance_valid(water) and "mirror_pixels" in water:
        saved = water.mirror_pixels
        water.mirror_pixels = dims / 2
    app.add_child(photo)
    # Give the shared reflection one draw at the new density. No camera,
    # playback or UI state in the main viewport is touched.
    await RenderingServer.frame_post_draw
    var image: Image
    if is_instance_valid(photo) and is_instance_valid(camera) and main.get_camera_3d() == camera:
        photo.add_child(_camera(camera))
        photo.render_target_update_mode = SubViewport.UPDATE_ONCE
        await RenderingServer.frame_post_draw
        if is_instance_valid(photo):
            image = photo.get_texture().get_image()
    if is_instance_valid(water) and "mirror_pixels" in water:
        water.mirror_pixels = saved
    if is_instance_valid(photo):
        photo.queue_free()
    if not image or image.get_size() != dims:
        return null
    return image


## PNG compression is substantially slower than the readback. Only the detached
## image and its destination cross threads. Join on scene teardown as well.
class Encoder extends Node:
    signal saved(filename: String)
    var task := -1
    var result := PackedStringArray([""])

    static func _write(image: Image, folder: String, output: PackedStringArray) -> void:
        if DirAccess.make_dir_recursive_absolute(folder) != OK:
            return
        var base := "WBJ_" + Time.get_datetime_string_from_system().replace(":", "-")
        var file := base + ".png"
        var count := 1
        while FileAccess.file_exists(folder.path_join(file)):
            file = "%s_%02d.png" % [base, count]
            count += 1
        if image.save_png(folder.path_join(file)) == OK:
            output[0] = file

    func start(image: Image, folder: String) -> void:
        task = WorkerThreadPool.add_task(_write.bind(image, folder, result), false, "Stage PNG")

    func _process(_delta: float) -> void:
        if task >= 0 and WorkerThreadPool.is_task_completed(task):
            WorkerThreadPool.wait_for_task_completion(task)
            task = -1
            saved.emit(result[0])
            queue_free()

    func _exit_tree() -> void:
        if task >= 0:
            WorkerThreadPool.wait_for_task_completion(task)


static func save(app: Node, image: Image, folder: String) -> String:
    if app.has_node(JOB) or not image:
        return ""
    var encoder := Encoder.new()
    encoder.name = JOB
    app.add_child(encoder)
    encoder.start(image, folder)
    return await encoder.saved
