extends Node3D
## A transparent shell follows its parent; only the opaque GLB rotates underneath.

const AIR := preload("res://orbit/atmosphere.gdshader")
const GROUND := preload("res://orbit/planet.gdshader")
const CLOUDS := preload("res://orbit/clouds.gdshader")
const RADIUS := 5.5
const TOP := 1.075
# Relative scattering per channel in linear space, then density per planet radius.
const AIR_PROFILES := {
    "quay": Vector4(0.77, 0.42, 0.31, 2.24),
    "tide": Vector4(0.13, 0.47, 1.00, 2.65),
    "cloud": Vector4(0.46, 0.64, 1.00, 3.20),
    "aurora": Vector4(0.14, 0.73, 1.00, 2.45),
    "forest": Vector4(0.15, 0.56, 0.91, 2.85),
    "ember": Vector4(1.00, 0.29, 0.09, 2.15),
    "free": Vector4(0.11, 0.57, 0.96, 1.95),
    "aether": Vector4(0.18, 0.90, 0.89, 3.18),
}
# Seed, optical depth, meridional stretch and rotation rate.
const WEATHER := {
    "quay": Vector4(9.0, 0.47, 2.18, 0.005),
    "tide": Vector4(4.0, 0.80, 1.55, 0.006),
    "forest": Vector4(8.0, 0.76, 1.82, 0.004),
    "cloud": Vector4(3.0, 0.59, 2.48, 0.012),
    "aurora": Vector4(2.0, 0.49, 2.12, 0.005),
    "ember": Vector4(7.0, 0.32, 1.35, 0.007),
    "aether": Vector4(5.0, 0.81, 1.95, 0.008),
}

var _air := ShaderMaterial.new()
var _clouds: ShaderMaterial
var _surfaces: Array[ShaderMaterial] = []


func setup(key: String, body: Node3D, sun_direction: Vector3, meshes: Dictionary[float, SphereMesh]) -> void:
    var world := "free" if key.is_empty() else key
    _prepare_surface(body, world)
    _air.shader = AIR
    _air.set_shader_parameter("profile", AIR_PROFILES.get(world, AIR_PROFILES.tide))
    _air.set_shader_parameter("ground_radius", RADIUS)
    _air.set_shader_parameter("outer_radius", TOP)
    if WEATHER.has(world):
        _clouds = ShaderMaterial.new()
        _clouds.shader = CLOUDS
        _clouds.render_priority = -2
        _clouds.set_shader_parameter("weather", WEATHER[world])
        _clouds.set_shader_parameter("ash", world == "ember")
        _clouds.set_shader_parameter("aether", world == "aether")
        body.add_child(_shell("CloudDeck", 1.019, _clouds, meshes))
    add_child(_shell("Limb", TOP, _air, meshes))
    set_sun_direction(sun_direction)


func _shell(label: String, height: float, material: ShaderMaterial, meshes: Dictionary[float, SphereMesh]) -> MeshInstance3D:
    # Geometry lives for one selector visit. Weather and scattering stay local.
    if not meshes.has(height):
        var sphere := SphereMesh.new()
        sphere.radius = RADIUS * height
        sphere.height = 2.0 * sphere.radius
        sphere.radial_segments = 96
        sphere.rings = 48
        meshes[height] = sphere
    var shell := MeshInstance3D.new()
    shell.name = label
    shell.mesh = meshes[height]
    shell.material_override = material
    shell.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    shell.gi_mode = GeometryInstance3D.GI_MODE_DISABLED
    return shell


func set_sun_direction(direction: Vector3) -> void:
    _air.set_shader_parameter("to_sun", direction.normalized())
    if _clouds:
        _clouds.set_shader_parameter("to_sun", direction.normalized())
    for material in _surfaces:
        material.set_shader_parameter("to_sun", direction.normalized())


func _prepare_surface(node: Node, world: String) -> void:
    if node is MeshInstance3D and node.mesh:
        for surface in node.mesh.get_surface_count():
            var pbr := node.get_active_material(surface) as BaseMaterial3D
            # Leave the survey instrument and other vertex-colour meshes intact.
            if not pbr or not pbr.albedo_texture or not pbr.normal_texture:
                continue
            var material := ShaderMaterial.new()
            material.shader = GROUND
            material.set_shader_parameter("terrain", pbr.albedo_texture)
            material.set_shader_parameter("relief", pbr.normal_texture)
            material.set_shader_parameter("base_roughness", pbr.roughness)
            material.set_shader_parameter("base_metallic", pbr.metallic)
            material.set_shader_parameter("volcanic", world == "ember")
            material.set_shader_parameter("survey", world == "free")
            material.set_shader_parameter("quay", world == "quay")
            material.set_shader_parameter("aether", world == "aether")
            material.set_shader_parameter("weather", WEATHER.get(world, Vector4.ZERO))
            _surfaces.append(material)
            node.set_surface_override_material(surface, material)
    for child in node.get_children():
        _prepare_surface(child, world)
