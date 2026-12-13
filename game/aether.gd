extends RefCounted

const WATER := preload("res://cascade.gdshader")
const STRATUS := preload("res://stratus.gdshader")
const FALLS := [[-47,22,-74,4.8,32],[-22,15,-117,2.8,25],[57,23,-73,5.5,33],[68,24,-87,2.7,34]]

static func populate(model: Node3D) -> void:
    var tex:=NoiseTexture2D.new()
    var noise:=FastNoiseLite.new()
    noise.noise_type=FastNoiseLite.TYPE_SIMPLEX_SMOOTH
    noise.fractal_octaves=5
    noise.frequency=0.031
    tex.seamless=true
    tex.noise=noise
    for i in FALLS.size():
        var f:Array=FALLS[i]
        var node:=_sheet(model,Vector2(f[3],f[4]),WATER,tex,float(i)*1.53)
        node.position=Vector3(f[0],f[1]-0.5*f[4],f[2]+0.35)
    for i in 25:
        var angle:=i*TAU/25.0
        var size:=Vector2(105+31*sin(i*8.0),22+sin(i*34.0)*7)
        var vapor:=_sheet(model,size,STRATUS,tex,i*0.57)
        vapor.position=Vector3(0,4.3+sin(i*3.7)*3.0,-168-(i%3)*24).rotated(Vector3.UP,angle)
        vapor.rotation.y=angle

static func _sheet(model:Node3D, span:Vector2, shader:Shader, texture:Texture2D, offset:float) -> MeshInstance3D:
    var node:=MeshInstance3D.new()
    var quad:=QuadMesh.new()
    quad.size=span
    if shader==WATER: quad.subdivide_depth=40
    var mat:=ShaderMaterial.new()
    mat.shader=shader
    mat.set_shader_parameter("noise_map",texture)
    mat.set_shader_parameter("offset",offset)
    quad.material=mat
    node.mesh=quad
    node.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    model.add_child(node)
    return node
