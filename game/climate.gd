extends Node3D
## Rain, snow, wind and haze share the same eased vector in every scene shader.
signal changed
const STATES := [
    Vector4(0,0,0.10,0), Vector4(0.70,0,0.31,0.26), Vector4(0,0.87,0.19,0.33),
    Vector4(0,0,0.08,1), Vector4(0,0,1,0.08), Vector4(1,0,0.92,0.51)
]
var weather: WorldEnvironment
var camera: Camera3D
var _rain: GPUParticles3D
var _snow: GPUParticles3D
var _env: Environment
var _base: Dictionary
var _sun: DirectionalLight3D
var _wind := Vector4(0,0,0.1,0)
var _fade: Tween
var _scale := 1.0
var _index := 0
var _daylight := 1.0

func current_weather() -> Vector4:
    return _wind


func _ready() -> void:
    set_process(false)

func bind(atmosphere: WorldEnvironment, eye: Camera3D, scale_factor: float) -> void:
    weather=atmosphere
    camera=eye
    _scale=scale_factor
    _env=weather.environment
    _sun=weather.get("sun")
    _base={"fog":_env.fog_density, "volume":_env.volumetric_fog_density, "light":_sun.light_energy,
        "tint":_env.fog_light_color, "sky":_env.background_energy_multiplier}
    _apply(_wind)

func illuminate(strength:float,energy:float,tint:Color,daylight:float=1.0) -> void:
    _daylight=daylight
    _base.light=strength
    _base.sky=energy
    _base.tint=tint
    _lighting(_wind)

func select(index: int, instant: bool=false, seconds:float=2.3) -> void:
    if _fade: _fade.kill()
    _index=index
    if instant:
        _apply(STATES[index])
    else:
        _fade=create_tween()
        _fade.tween_method(_apply,_wind,STATES[index],seconds).set_trans(Tween.TRANS_SINE)

func _apply(v: Vector4) -> void:
    _wind=v
    RenderingServer.global_shader_parameter_set("stage_weather", v)
    _lighting(v)
    _particles(v)
    changed.emit()

func _lighting(v:Vector4) -> void:
    var cloud:=clampf(v.x*0.8+v.y*0.5+v.w*0.55,0,1)
    # Rain has lower extinction than suspended fog. Keep the key silhouette
    # behind the show, even in large stages with the camera pulled back.
    var density:float=lerpf(0.63,1.0,_daylight)*(v.w*0.0054+v.x*0.00036)
    # The stage already scales the base densities for the venue. Preserve
    # close-range contrast while long sightlines pick up the sky colour.
    var low_sun:float=1.0-smoothstep(0.02,0.68,_sun.global_basis.z.y)
    # Keep clear daytime air distinct from rain and fog. The lit volume
    # and distance fog both contribute in Forward+, especially into the sun.
    var clear_day := _daylight * (1.0 - cloud)
    var path:float=1.0+_daylight*(0.22+0.22*low_sun)
    _env.fog_density=_base.fog*path*(1.0-0.64*clear_day)+density/_scale
    var shafts := (1.0+low_sun*_daylight*0.18)*(1.0-0.62*clear_day)
    _env.volumetric_fog_density=_base.volume*shafts+density*0.118/_scale
    _env.fog_aerial_perspective=lerpf(0.5,0.32+0.22*cloud,_daylight)
    var overcast:=Color(0.18,0.25,0.35).lerp(Color(0.60,0.69,0.78),_daylight)
    _env.fog_light_color=_base.tint.lerp(overcast,cloud)
    var linear:=_env.fog_light_color.srgb_to_linear()
    RenderingServer.global_shader_parameter_set("stage_haze",Vector4(linear.r,linear.g,linear.b,_env.fog_density))
    _env.fog_sky_affect=0.04+v.w*0.30
    _env.fog_sun_scatter=(0.07+0.06*low_sun*_daylight)*(1.0-cloud)
    _env.background_energy_multiplier=_base.sky*(1.0-0.45*cloud)
    _sun.light_energy=_base.light*(1.0-cloud*lerpf(0.56,0.84,_daylight))

func _particles(v:Vector4) -> void:
    if v.x>0.01 and not _rain: _rain=_make(false)
    if v.y>0.01 and not _snow: _snow=_make(true)
    _rate(_rain,v.x)
    _rate(_snow,v.y)
    set_process(v.x+v.y>0.005)

func _rate(node: GPUParticles3D, amount: float) -> void:
    if node==null: return
    node.visible=amount>0.005
    node.emitting=node.visible
    node.amount_ratio=amount
    var mat:=node.process_material as ParticleProcessMaterial
    mat.gravity=Vector3(_wind.z*4.5,-1.2,0.55)

func _process(_dt: float) -> void:
    global_position=camera.global_position-camera.global_basis.z*9.0
    global_position.y=camera.global_position.y

func _make(snow: bool) -> GPUParticles3D:
    var particles:=GPUParticles3D.new()
    particles.name="Snow" if snow else "Rain"
    particles.visibility_aabb=AABB(Vector3(-36,-35,-36),Vector3(82,68,72))
    particles.amount=12400 if snow else 12800
    particles.lifetime=5.0 if snow else 1.45
    particles.preprocess=particles.lifetime
    particles.local_coords=true
    particles.fixed_fps=30
    particles.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    var mat:=ParticleProcessMaterial.new()
    mat.emission_shape=ParticleProcessMaterial.EMISSION_SHAPE_BOX
    mat.emission_box_extents=Vector3(18,3,18)
    mat.emission_shape_offset=Vector3(-3,11,0)
    mat.direction=Vector3(0,-1,0)
    mat.spread=16.0 if snow else 1.8
    mat.initial_velocity_min=1.9 if snow else 16
    mat.initial_velocity_max=3.0 if snow else 19
    mat.scale_min=0.43
    mat.scale_max=1.25
    mat.turbulence_enabled=snow
    mat.turbulence_noise_strength=1.8
    particles.process_material=mat
    var quad:=QuadMesh.new()
    quad.size=Vector2(0.054,0.054) if snow else Vector2(0.019,0.34)
    var look:=StandardMaterial3D.new()
    look.transparency=BaseMaterial3D.TRANSPARENCY_ALPHA
    look.shading_mode=BaseMaterial3D.SHADING_MODE_UNSHADED
    look.billboard_mode=BaseMaterial3D.BILLBOARD_PARTICLES
    look.particles_anim_h_frames=1
    look.albedo_color=Color(0.94,0.96,1.0,0.83 if snow else 0.29)
    # Cull precipitation that would otherwise fill the lens with bright strips.
    look.distance_fade_mode=BaseMaterial3D.DISTANCE_FADE_PIXEL_ALPHA
    look.distance_fade_min_distance=1.75 if snow else 3.1
    look.distance_fade_max_distance=4.2 if snow else 6.3
    look.proximity_fade_enabled=true
    look.proximity_fade_distance=0.55
    var grad:=GradientTexture2D.new()
    grad.gradient=Gradient.new()
    grad.gradient.colors=PackedColorArray([Color.WHITE,Color(1,1,1,0)])
    grad.fill=GradientTexture2D.FILL_RADIAL
    grad.fill_from=Vector2(0.5,0.5)
    grad.fill_to=Vector2(0.5,0.0)
    grad.width=32
    grad.height=32
    look.albedo_texture=grad
    if not snow:
        # Align the streak with the actual crosswind, keeping it camera facing.
        mat.particle_flag_align_y=true
        particles.transform_align=GPUParticles3D.TRANSFORM_ALIGN_Z_BILLBOARD_Y_TO_VELOCITY
        look.billboard_mode=BaseMaterial3D.BILLBOARD_DISABLED
    quad.material=look
    particles.draw_pass_1=quad
    add_child(particles)
    return particles
