extends RefCounted
## Decorate authored world surfaces once. Resource overrides are per instance,
## so placing an imported copy of the same mesh never changes its materials.
const SOLID := preload("res://living/solid.gdshader")
const TWO_SIDED := preload("res://living/two_sided.gdshader")
const MOVING := preload("res://living/moving.gdshader")
const MOVING_TWO_SIDED := preload("res://living/moving_two_sided.gdshader")
const CASCADE := preload("res://living/cascade.gdshader")
const CASCADE_BED := preload("res://living/cascade_bed.gdshader")
const PALM_HOUSE := preload("res://living/palm_house.gdshader")
const PALM_FINISH := {"Palm House glass": 0, "Palm House bronze": 1, "Palm House stone": 2}
const WORLDS := ["tide", "forest", "cloud", "ember", "aurora", "aether", "quay"]
enum Detail { WEATHER, FOLIAGE, WINDOW, BEACON, FALLS, LAVA, CRYSTAL }
enum Finish { PLAIN, CLIFF, SUMMIT, CRAG, MASONRY, COPPER, GILT, GLACIER, DRUM, TOWER, ROAD }
# x = vegetation cover, y = summit snow line in unscaled metres, z = ocean exposure.
const TERRAIN := {
    "tide": Vector3(0.35, 48.0, 1.0),
    "cloud": Vector3(0.68, 99.0, 1.0),
    "aurora": Vector3(0.0, 11.0, 0.41),
    "forest": Vector3(1.0, 58.0, 1.0),
    "ember": Vector3(0.0, 160.0, 0.38),
    "quay": Vector3(0.0, 99.0, 0.0),
    "aether": Vector3(0.0, 22.0, 0.0),
}

static func animate(model: Node3D, key: String) -> void:
    if key not in WORLDS or not model:
        return
    var materials := {}
    for node: MeshInstance3D in model.find_children("*", "MeshInstance3D", true, false):
        if not node.mesh:
            continue
        for surface in node.mesh.get_surface_count():
            var source := node.get_active_material(surface) as StandardMaterial3D
            if not source or source.transparency != BaseMaterial3D.TRANSPARENCY_DISABLED:
                continue
            var bed := key == "forest" and node.name.ends_with("cascade beds") and source.resource_name == "Mineral"
            if bed or (key == "forest" and (source.resource_name == "Tufa cascade" or PALM_FINISH.has(source.resource_name))):
                var garden_key := [source, bed]
                if not materials.has(garden_key):
                    materials[garden_key] = _garden_surface(source, bed)
                node.set_surface_override_material(surface, materials[garden_key])
                continue
            var detail := _detail(source.resource_name, str(node.name))
            var finish := _finish(source.resource_name, str(node.name)) if detail == Detail.WEATHER else Finish.PLAIN
            if finish == Finish.SUMMIT:
                # The vertex shader moves only these outer peaks, by less than 14 metres.
                node.custom_aabb = node.mesh.get_aabb().grow(14.0)
            var index := [source, detail, finish]
            if not materials.has(index):
                var material := _surface(source, detail)
                material.set_shader_parameter("finish", finish)
                material.set_shader_parameter("terrain", TERRAIN[key])
                material.set_shader_parameter("quay", key == "quay")
                materials[index] = material
            node.set_surface_override_material(surface, materials[index])


static func _garden_surface(source: StandardMaterial3D, bed: bool) -> ShaderMaterial:
    var mat := ShaderMaterial.new()
    mat.resource_name = source.resource_name
    if bed:
        mat.shader = CASCADE_BED
        mat.set_shader_parameter("paint", source.albedo_texture)
        mat.set_shader_parameter("relief", source.normal_texture)
        mat.set_shader_parameter("orm", source.roughness_texture)
        mat.set_shader_parameter("tint", source.albedo_color)
        mat.set_shader_parameter("strength", source.normal_scale)
    elif source.resource_name == "Tufa cascade":
        mat.shader = CASCADE
    else:
        mat.shader = PALM_HOUSE
        mat.set_shader_parameter("finish", PALM_FINISH[source.resource_name])
        mat.set_shader_parameter("tint", source.albedo_color)
        mat.set_shader_parameter("rough", source.roughness)
        mat.set_shader_parameter("metal", source.metallic)
    return mat


static func _finish(label: String, feature: String) -> Finish:
    if feature.ends_with("ridgeline") or feature.ends_with("watershed") or feature == "Glacial basin":
        return Finish.SUMMIT
    if feature == "Suspended basalt":
        return Finish.CRAG
    if feature.ends_with("ice") or feature.ends_with("glacier") or feature.ends_with("snowfields"):
        return Finish.GLACIER
    match label:
        "Harbour curtain walls":
            return Finish.TOWER
        "Harbour asphalt":
            return Finish.ROAD
        "Weathered copper":
            return Finish.COPPER
        "Brushed Brass", "Patinated silver", "Bronze gallery", "Aqueduct bronze", "Armillary / engraved brass":
            return Finish.GILT
        "Porcelain":
            if feature.ends_with("meridian dome") or feature.ends_with("western transit"):
                return Finish.DRUM
            return Finish.MASONRY
        "Promenade limestone", "Ivory arcade":
            return Finish.MASONRY
        "Mineral", "Volcanic ash", "Ice bounce", "Vitreous basalt", "Golden mist", "Marine haze":
            if feature.ends_with("turbine houses") or feature.ends_with("aqueduct"):
                return Finish.MASONRY
            return Finish.CLIFF
    return Finish.PLAIN


static func _detail(label: String, feature: String) -> Detail:
    match label:
        "Sea pines / crowns", "Terraces / wisteria and cypresses":
            return Detail.FOLIAGE
        "Mineral":
            if "windward grove" in feature or "old growth" in feature:
                return Detail.FOLIAGE
        "Promenade lighting", "Causeway lanterns":
            return Detail.WINDOW
        "Solstice":
            return Detail.BEACON if "station" in feature or "observatory" in feature else Detail.WINDOW
        "Tufa spray":
            return Detail.FALLS
        "Fire opal", "Basalt fissure":
            return Detail.WINDOW if "turbine houses" in feature else Detail.LAVA
        "Armillary / blue crystal", "Armillary / stellar marks":
            return Detail.CRYSTAL
    return Detail.WEATHER


static func _surface(source: StandardMaterial3D, detail: Detail) -> ShaderMaterial:
    var mat := ShaderMaterial.new()
    var double_sided := source.cull_mode == BaseMaterial3D.CULL_DISABLED
    # Do not mark all stationary terrain as time-dependent geometry.
    if detail == Detail.WEATHER:
        mat.shader = TWO_SIDED if double_sided else SOLID
    else:
        mat.shader = MOVING_TWO_SIDED if double_sided else MOVING
    mat.resource_name = source.resource_name
    mat.set_shader_parameter("detail", detail)
    mat.set_shader_parameter("tint", source.albedo_color)
    mat.set_shader_parameter("glow_color", source.emission)
    mat.set_shader_parameter("power", source.emission_energy_multiplier if source.emission_enabled else 0.0)
    mat.set_shader_parameter("rough", source.roughness)
    mat.set_shader_parameter("metal", source.metallic)
    if source.albedo_texture:
        mat.set_shader_parameter("paint", source.albedo_texture)
        mat.set_shader_parameter("painted", true)
    # Blender packs glTF occlusion, roughness and metallic in R, G and B.
    if source.roughness_texture:
        mat.set_shader_parameter("orm", source.roughness_texture)
        mat.set_shader_parameter("packed_pbr", true)
        mat.set_shader_parameter("occlusion", source.ao_enabled)
        mat.set_shader_parameter("ao_light", source.ao_light_affect)
    if source.normal_enabled and source.normal_texture:
        mat.set_shader_parameter("relief", source.normal_texture)
        mat.set_shader_parameter("depth_scale", source.normal_scale)
    return mat
