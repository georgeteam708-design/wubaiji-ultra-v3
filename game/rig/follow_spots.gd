extends Node3D
## Four lenses with a common power channel and four independent gimbals.
## The complete show uses the same cone geometry in streams.gdshader. Only
## nearby fixtures also need clustered lights to illuminate other surfaces.
const Assets := preload("res://assets.gd")
const CELL := 16.0
const RANGE := 24.0
const COUNT := 3
const HEADS := ["jet_dual_rig","jet_duckbill","jet_phoenix","jet_oase"]
var _cells := {}
var _lights:Array[SpotLight3D]=[]
var _selected:Array[Dictionary]=[]
var _last_eye:=Vector3(INF,INF,INF)
var _elapsed:=1.0
var _emission:Image
var _orientation:Image
var _row:=-1
var _dirty:=true


func setup(fixtures:Array, material:ShaderMaterial, flow:Image, orientation:Image, high:bool) -> void:
    _emission=flow
    _orientation=orientation
    var pivots:=Image.create_empty(fixtures.size(),4,false,Image.FORMAT_RGBAF)
    for index in fixtures.size():
        var item:Dictionary=fixtures[index]
        var lenses:Array=item.get("lamp_positions",[])
        if lenses.size()!=4 or item.get("equipment_id","") not in HEADS: continue
        var motor:=int(item.get("direction_index",-1))
        if not orientation or motor<0 or motor>=orientation.get_width(): continue
        var up:=Basis.from_euler(Assets.vec(item.get("rotation_deg",[0,0,0]))*PI/180.0).y
        var arm:=0.224 if item.equipment_id=="jet_oase" else 0.25
        var base:=Assets.vec(item.position)
        var points:=PackedVector3Array()
        for k in 4:
            var point:=Assets.vec(lenses[k])-up*arm
            points.append(point)
            pivots.set_pixel(index,k,Color(point.x,point.y,point.z,arm))
        var cell:=Vector2i(floori(base.x/CELL),floori(base.z/CELL))
        if not _cells.has(cell): _cells[cell]=[]
        _cells[cell].append({"base":base,"index":index,"motor":motor,"up":up,"points":points,"arm":arm})
    material.set_shader_parameter("lamp_pivots",ImageTexture.create_from_image(pivots))
    material.set_shader_parameter("has_lamp_rigs",not _cells.is_empty())
    set_process(high and not _cells.is_empty())
    if not is_processing(): return
    for i in COUNT*4:
        var lamp:=SpotLight3D.new()
        lamp.spot_range=15.0
        lamp.spot_angle=23.5
        lamp.spot_angle_attenuation=1.4
        lamp.spot_attenuation=1.55
        lamp.light_volumetric_fog_energy=0.035
        lamp.shadow_enabled=false
        lamp.visible=false
        add_child(lamp)
        _lights.append(lamp)


func sample(row:int) -> void:
    _row=row
    _dirty=true


func _refresh(eye:Vector3) -> void:
    # Only visit local bins, even in a project with thousands of moving heads.
    var center:=Vector2i(floori(eye.x/CELL),floori(eye.z/CELL))
    var shortlist:Array[Dictionary]=[]
    for x in range(-2,3):
        for z in range(-2,3):
            var address:=center+Vector2i(x,z)
            if not _cells.has(address): continue
            for item:Dictionary in _cells[address]:
                var d:=eye.distance_squared_to(item.base)
                if d>=RANGE*RANGE: continue
                item.dist=d
                var slot:=shortlist.size()
                while slot>0 and shortlist[slot-1].dist>d: slot-=1
                if slot<COUNT:
                    shortlist.insert(slot,item)
                    if shortlist.size()>COUNT: shortlist.pop_back()
    _selected=shortlist
    _last_eye=eye
    _dirty=true


func _process(delta:float) -> void:
    if _row<0: return
    var viewer:=get_viewport().get_camera_3d()
    if not viewer: return
    _elapsed+=delta
    var eye:=viewer.global_position
    if _elapsed>=0.10 and eye.distance_squared_to(_last_eye)>0.16:
        _elapsed=0.0
        _refresh(eye)
    if not _dirty: return
    _dirty=false
    for i in COUNT:
        var first:=4*i
        if i>=_selected.size():
            for k in 4: _lights[first+k].visible=false
            continue
        var head:=_selected[i]
        var rgb:=_emission.get_pixel(head.index,_row)
        var color:=Color(rgb.g,rgb.b,rgb.a)
        var active:=color.v>0.005
        var packed:=_orientation.get_pixel(head.motor,_row)
        var axis:=Vector3(packed.r,packed.g,packed.b)*255.0-Vector3.ONE*128.0
        if axis.length_squared()<=0.1: axis=head.up
        axis=axis.normalized()
        var rot:=Basis.looking_at(axis,Vector3.RIGHT if absf(axis.y)>0.98 else Vector3.UP)
        var weight:=1.0-smoothstep(13.0,RANGE,eye.distance_to(head.base))
        for k in 4:
            var light:=_lights[first+k]
            light.visible=active
            if active:
                light.transform=Transform3D(rot,head.points[k]+axis*head.arm)
                light.light_color=color
                light.light_energy=5.4*weight
