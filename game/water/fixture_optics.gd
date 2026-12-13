extends RefCounted
## Static lens centres, once per installed stage. Gimbals with a live pivot
## texture take precedence in the shader. Keep the original bank indices.
const Assets := preload("res://assets.gd")
const MAX_LENSES := 8


# Preview photometry in scene units. Aim the rated column inside the soft
# part of the cone, keeping uncalibrated short rigs at the baseline setting.
static func photometry(mount: Dictionary) -> Vector2:
    var height := clampf(float(mount.get("max_height_m", 0.0)), 0.0, 80.0)
    var reach := maxf(15.0, 2.0 + height * 1.45)
    var intensity := 5.4 * pow(maxf(1.0, height / 8.0), 1.36)
    return Vector2(reach, intensity)


static func bind_lenses(material: ShaderMaterial, fixtures: Array) -> void:
    var rows := Image.create_empty(maxi(1, fixtures.size()), MAX_LENSES + 1, false, Image.FORMAT_RGBAF)
    var populated := false
    for slot in fixtures.size():
        var mount: Dictionary = fixtures[slot]
        var profile := photometry(mount)
        rows.set_pixel(slot, MAX_LENSES, Color(profile.x, profile.y, 0.0, 0.0))
        var lenses: Array = mount.get("lamp_positions", [])
        var count := mini(MAX_LENSES, lenses.size())
        if count == 0:
            continue
        populated = true
        for i in count:
            var lens := Assets.vec(lenses[i])
            rows.set_pixel(slot, i, Color(lens.x, lens.y, lens.z, count))
    material.set_shader_parameter("fixture_lenses", ImageTexture.create_from_image(rows))
    material.set_shader_parameter("has_fixture_lenses", populated)
