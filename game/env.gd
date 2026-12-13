extends WorldEnvironment
## Environment values are in scene linear space. The HDR is also the IBL source.
const PRESETS := {
    "tide": ["kloppenheim_06_puresky", 0.54, 3.0, Color(1,0.69,0.44), 0.133, -0.42, 0.0026],
    "forest": ["kloofendal_48d_partly_cloudy_puresky", 0.98, 2.4, Color(1,0.93,0.80), 0.83, 0.6, 0.004],
    "aether": ["kloofendal_48d_partly_cloudy_puresky", 1.16, 3.65, Color(1,0.90,0.75), 0.65, -0.78, 0.0033],
    "cloud": ["kloofendal_48d_partly_cloudy_puresky", 1.23, 2.5, Color(1,0.94,0.88), 0.83, -0.72, 0.005],
    "ember": ["qwantani_dusk_2_puresky", 0.4, 1.25, Color(1,0.52,0.28), 0.16, 0.4, 0.0028],
    "aurora": ["rogland_clear_night", 0.56, 1.3, Color(0.51,0.68,1), 0.42, -0.74, 0.002],
    "quay": ["qwantani_dusk_2_puresky", 0.42, 0.08, Color(0.71,0.77,0.94), 0.36, 0.42, 0.00054],
}
var sun := DirectionalLight3D.new()
const ATMOSPHERE := preload("res://sky.gdshader")
var _night:ImageTexture
var _vapor:=NoiseTexture2D.new()
var _sky_path := ""
var _azimuth:=0.0
var _latitude:=0.0
var _key:=""
var _day_power:=1.0
var _dusk := false

func _ready() -> void:
    # One seamless density field for the whole stage, prepared off the main
    # thread by NoiseTexture2D and shared with reflections.
    var field:=FastNoiseLite.new()
    field.noise_type=FastNoiseLite.TYPE_SIMPLEX_SMOOTH
    field.seed=705
    field.frequency=0.019
    field.fractal_octaves=6
    field.fractal_gain=0.51
    _vapor.width=512
    _vapor.height=512
    _vapor.seamless=true
    _vapor.noise=field
    environment = Environment.new()
    environment.sky = Sky.new()
    environment.sky.radiance_size = Sky.RADIANCE_SIZE_256
    environment.sky.process_mode = Sky.PROCESS_MODE_INCREMENTAL
    environment.background_mode = Environment.BG_SKY
    environment.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
    # Diffuse bounce in shaded areas. Specular reflections still use the HDR sky.
    environment.ambient_light_color = Color(0.265, 0.333, 0.427)
    environment.reflected_light_source = Environment.REFLECTION_SOURCE_SKY
    environment.tonemap_mode = Environment.TONE_MAPPER_AGX
    environment.tonemap_exposure = 1.0
    environment.glow_enabled = true
    environment.glow_intensity = 0.36
    environment.adjustment_enabled = true
    environment.adjustment_contrast = 1.13
    environment.adjustment_saturation = 1.09
    environment.glow_bloom = 0.045
    environment.glow_hdr_threshold = 1.25
    environment.glow_blend_mode = Environment.GLOW_BLEND_MODE_ADDITIVE
    environment.ssao_radius = 1.6
    environment.ssao_intensity = 2.9
    environment.ssao_power = 1.4
    environment.ssao_detail = 0.66
    environment.ssil_radius = 3.0
    environment.ssil_intensity = 1.5
    environment.volumetric_fog_length = 260.0
    environment.volumetric_fog_anisotropy = 0.47
    environment.volumetric_fog_ambient_inject = 0.24
    environment.volumetric_fog_sky_affect = 0.16
    sun.name = "Sun"
    add_child(sun)
    sun.add_to_group("sun")
    sun.shadow_enabled = true
    sun.shadow_bias = 0.025
    sun.shadow_normal_bias = 0.65
    sun.light_angular_distance = 0.62
    sun.directional_shadow_blend_splits = true
    sun.directional_shadow_split_1 = 0.08
    sun.directional_shadow_split_2 = 0.21
    sun.directional_shadow_split_3 = 0.49

func setup(key: String, folder: String, high: bool, bearing: float=0.0) -> void:
    var preset: Array = PRESETS.get(key, PRESETS.tide)
    _key=key
    _azimuth=float(preset[5])-bearing
    _latitude=0.594 if key in ["forest", "cloud", "aether","aurora"] else 0.606
    _day_power=1.0 if key=="aurora" else float(preset[1])
    var path := folder.path_join(("kloofendal_48d_partly_cloudy_puresky" if key=="aurora" else preset[0]) + ".hdr")
    if not _night:
        var stars:=Image.load_from_file(folder.path_join("rogland_clear_night.hdr"))
        if stars and not stars.is_empty():
            stars.resize(2048,1024,Image.INTERPOLATE_BILINEAR)
            _night=ImageTexture.create_from_image(stars)
    if _sky_path != path:
        var img := Image.load_from_file(path)
        if img and not img.is_empty():
            var mat := ShaderMaterial.new()
            mat.shader = ATMOSPHERE
            mat.set_shader_parameter("stars",_night)
            mat.set_shader_parameter("vapor",_vapor)
            mat.set_shader_parameter("panorama", ImageTexture.create_from_image(img))
            environment.sky.sky_material = mat
            _sky_path = path
        else:
            environment.sky.sky_material = ProceduralSkyMaterial.new()
            _sky_path = ""
    _dusk = key in ["aurora","ember","quay"]
    environment.background_energy_multiplier = preset[1]
    environment.ambient_light_energy = 0.53 if not _dusk else 1.55
    var mat := environment.sky.sky_material as ShaderMaterial
    var sun_yaw:=float(preset[5])-bearing
    if mat:
        mat.set_shader_parameter("sunset",key=="tide")
        var lon := 0.594 if key in ["forest", "cloud", "aether"] else 0.606
        mat.set_shader_parameter("longitude", lon - sun_yaw / TAU)
        mat.set_shader_parameter("sun_elevation", preset[4])
        mat.set_shader_parameter("sun_yaw", sun_yaw)
        mat.set_shader_parameter("warmth", preset[3])
        mat.set_shader_parameter("polar", key == "aurora")
        mat.set_shader_parameter("harbor", key == "quay")
        mat.set_shader_parameter("highland", key == "aether")
    sun.light_energy = preset[2]
    sun.light_color = preset[3]
    sun.rotation = Vector3(-preset[4], PI - sun_yaw, 0)
    # Keep the far banks in the last split, including the downtown towers.
    sun.directional_shadow_max_distance = (545.0 if key == "quay" else 310.0) if high else 160.0
    environment.ssao_enabled = true
    environment.ssil_enabled = high
    environment.volumetric_fog_enabled = high
    environment.volumetric_fog_density = preset[6] * 0.065
    environment.fog_enabled = true
    environment.fog_density = preset[6] * (0.19 if high else 0.29)
    environment.fog_light_color = Color(0.28,0.34,0.46) if _dusk else Color(0.82,0.82,0.84)
    environment.fog_sky_affect = 0.04
    environment.fog_aerial_perspective = 0.5
    environment.fog_sun_scatter = 0.10
    environment.fog_height_density = 0.0

func solar(hour:float, start:float, air:Node) -> float:
    var phase:float=sin((hour-6.0)*TAU/24.0)
    var day:=smoothstep(-0.20,0.12,phase)
    var noon:=smoothstep(0.025,0.72,phase)
    var altitude:=phase*0.99+0.022
    var beam:=smoothstep(-0.018,0.125,phase)
    var moon:=1.0-smoothstep(-0.23,-0.05,phase)
    var twilight:float=(1.0-smoothstep(-0.060,0.072,phase))*day
    var yaw:=_azimuth+(start-hour)*TAU/24.0
    var afternoon:=smoothstep(11.0,13.0,hour)
    var gold:=Color(1.0,0.77,0.58).lerp(Color(1.0,0.60,0.38),afternoon)
    # Moonlight should just separate the ridgeline from the sky. Show lights
    # retain their original energy through this transition.
    var direct:=Color(0.71,0.77,0.94).lerp(gold.lerp(Color(1,0.95,0.88),noon),day)
    var moon_power:=0.08 if _key=="quay" else (0.18 if _key=="aurora" else 0.11)
    var strength:=moon_power*moon+beam*lerpf(2.47,3.24,noon)
    var sky_power:=lerpf(0.42,lerpf(maxf(0.52,minf(0.64,_day_power)),maxf(0.92,_day_power),noon),day)
    # Both bodies reach the horizon before the key switches, with no second
    # disc rising at dusk. The sky and ground use this same world direction.
    var sun_height:=maxf(maxf(altitude,0.002),-phase*0.66*moon)
    sun.rotation=Vector3(-sun_height,PI-yaw,0)
    sun.light_color=direct
    # The sky at full weight ignores the ambient colour and energy.
    # Fade out the fill entirely in daylight, with less fill in the lit city.
    var bounce := 0.10 if _key == "quay" else 0.16
    environment.ambient_light_sky_contribution = 1.0 - bounce * (1.0 - day)
    environment.ambient_light_energy = 1.0
    # The contrast control is applied after tonemapping. A fixed daylight
    # grade used to crush the first few stops of the night image to black.
    environment.adjustment_contrast = lerpf(1.015, 1.13, day)
    environment.adjustment_saturation = lerpf(1.025, 1.09, day)
    environment.glow_intensity=lerpf(0.96,0.36,day)
    environment.glow_hdr_threshold=lerpf(0.51,1.25,day)
    environment.glow_bloom=0.013
    environment.set_glow_level(0,0.56)
    environment.set_glow_level(1,0.43)
    environment.set_glow_level(2,0.32)
    environment.set_glow_level(3,0.18)
    environment.set_glow_level(4,0.08)
    var sky:=environment.sky.sky_material as ShaderMaterial
    if sky:
        sky.set_shader_parameter("sun_yaw",yaw)
        sky.set_shader_parameter("longitude",_latitude-yaw/TAU)
        sky.set_shader_parameter("sun_elevation",sun_height)
        sky.set_shader_parameter("warmth",direct)
        sky.set_shader_parameter("day",day)
        sky.set_shader_parameter("noon",noon)
        sky.set_shader_parameter("solar_phase",phase)
        sky.set_shader_parameter("afternoon",afternoon)
        sky.set_shader_parameter("moon_visibility",moon)
    RenderingServer.global_shader_parameter_set("stage_daylight",day)
    var horizon:=Color(0.82,0.68,0.57).lerp(Color(0.70,0.795,0.94),noon)
    horizon=horizon.lerp(Color(0.54,0.31,0.46),clampf(twilight*2.35,0,1)*afternoon)
    var night_fog:=Color(0.105,0.155,0.22) if _key=="quay" else Color(0.14,0.16,0.21)
    air.illuminate(strength,sky_power,night_fog.lerp(horizon,day),day)
    return day
