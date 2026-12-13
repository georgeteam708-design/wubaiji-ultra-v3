extends CanvasLayer
## Route choices are read from the editor's shipped catalog, never from a DMXT.
const Style:=preload("res://hud/style.gd")
var app:Node
var source:=""
var linked:=false
var busy:=""
var _card:=Control.new()
var _poll:=Timer.new()
var _pid:=-1
var _started:=0
var _pending:=""
var _caption:=Label.new()
var _load:Button
var _icons:Dictionary={}
var _groups:Dictionary={}
var _tabs:Array[Button]=[]
var _tiles:Array[Button]=[]
var _active:=""
var _fade:Tween
var _find:=LineEdit.new()
var _flat:Array[Dictionary]=[]
var _results:Array[Dictionary]=[]
var _cursor:=-1
const SHORT={"工作区":"布局","编曲与演出":"编排","平面与配接":"控制","独立视口":"视口","脚本与助手":"工具","三维舞台":"场景"}
const TITLES={"viewer":"独立视口","scene3d_view":"场景视口","oarsmen_stage":"平面编排","modifier_studio":"信号工坊","audio_mod_draw":"音频绘制","audio_mod_editor":"音频调制","processor":"关联器","control":"接入与输出","topview":"平面视图","arrangement":"编曲时间线"}

func setup(host:Node,path:String,attached:bool) -> void:
    app=host
    source=path
    linked=attached
    layer=8
    add_child(_poll)
    _poll.wait_time=0.25
    _poll.timeout.connect(_check)
    hide()
    add_child(_card)
    _card.theme=app.hud.screen.theme
    _card.mouse_filter=Control.MOUSE_FILTER_STOP
    _card.mouse_force_pass_scroll_events=false
    _card.set_anchors_preset(Control.PRESET_TOP_RIGHT)
    _card.draw.connect(_paint)
    var raw:=FileAccess.get_file_as_string(app.root.path_join("studio.json"))
    var routes=JSON.parse_string(raw)
    if routes is Array:
        for route in routes:
            var group:String=route.group if route.group!="独立视口" else "三维舞台"
            if not _groups.has(group): _groups[group]=[]
            _groups[group].append(route)
            _flat.append(route)
    var left:=14.0
    if not linked:
        _load=_button("打开工程","folder-open",Rect2(left,8,121,35),_pick.bind(false))
        left+=125
    _button("关联音轨","link",Rect2(left,8,121,35),_pick.bind(true))
    _button("定位设备","search",Rect2(left+125,8,121,35),_search_devices)
    _button("","x",Rect2(388,8,32,35),close)
    _find.placeholder_text="查找工作区或工具"
    _find.position=Vector2(15,55)
    _find.size=Vector2(402,34)
    _find.clear_button_enabled=true
    var fill:=StyleBoxFlat.new()
    fill.bg_color=Color(Style.INK,0.05)
    fill.set_content_margin(SIDE_LEFT,10.0)
    _find.add_theme_stylebox_override("normal",fill)
    _find.add_theme_stylebox_override("focus",StyleBoxEmpty.new())
    _find.add_theme_font_size_override("font_size",16)
    _find.add_theme_color_override("font_color",Style.INK)
    _find.add_theme_color_override("font_placeholder_color",Color(Style.INK,0.59))
    _find.add_theme_color_override("caret_color",Style.ORANGE)
    _find.text_changed.connect(_filter)
    _find.text_submitted.connect(func(_value):
        if _results.size()>0: _go(_results[maxi(0,_cursor)]))
    _card.add_child(_find)
    for group in _groups:
        var tab:=_button(SHORT.get(group,group),"",Rect2(14+_tabs.size()*81,99,79,34),_switch.bind(group))
        _tabs.append(tab)
    _caption.add_theme_color_override("font_color",Style.INK)
    _caption.add_theme_font_size_override("font_size",16)
    _caption.text_overrun_behavior=TextServer.OVERRUN_TRIM_ELLIPSIS
    _caption.size=Vector2(393,25)
    _card.add_child(_caption)
    _caption.text=app.data.name
    _switch("工作区")
    get_viewport().size_changed.connect(_layout)

func _layout() -> void:
    _card.size=Vector2(432,184+ceilf(_tiles.size()/2.0)*42)
    _card.position=Vector2(get_viewport().get_visible_rect().size.x-448,68)
    _caption.position=Vector2(19,_card.size.y-35)
    _card.queue_redraw()

func _paint() -> void:
    var area:=Rect2(Vector2.ZERO,_card.size)
    _card.draw_rect(Rect2(Vector2(0,4),area.size),Color(Style.INK,0.18))
    _card.draw_rect(area,Color(Style.IVORY,0.96))
    _card.draw_line(Vector2(0,0),Vector2(82,0),Style.ORANGE,2.0)
    _card.draw_line(Vector2(14,49),Vector2(418,49),Color(Style.INK,0.18))
    var y:=_card.size.y-41
    _card.draw_line(Vector2(14,y),Vector2(418,y),Color(Style.INK,0.16))

func _search_devices() -> void:
    close()
    app.find_device()

func _filter(text:String) -> void:
    var query:=text.strip_edges().to_lower()
    if query.is_empty():
        _show_routes(_groups[_active])
        return
    var found:=_flat.filter(func(r):return (r.name+" "+r.id+" "+TITLES.get(r.id,"")).to_lower().contains(query))
    _show_routes(found.slice(0,16))
    _cursor=0
    _caption.text=str(found.size()) + " 项"

func _switch(group:String) -> void:
    if not _groups.has(group): return
    _active=group
    _find.text=""
    _show_routes(_groups[group])

func _show_routes(routes:Array) -> void:
    _cursor=-1
    _results.assign(routes)
    _caption.text=app.data.name
    for btn in _tiles:
        btn.hide()
        btn.queue_free()
    _tiles.clear()
    for i in _tabs.size():
        var key:String=_groups.keys()[i]
        _tabs[i].set_meta("current",key==_active and _find.text.is_empty())
        _tabs[i].queue_redraw()
    for route in routes:
        var i:=_tiles.size()
        var pos:=Vector2(14+203*(i%2),142+42*floori(i/2.0))
        var b:=_button(TITLES.get(route.id,route.name),route.icon,Rect2(pos,Vector2(200,39)),_go.bind(route))
        b.tooltip_text=route.name
        b.set_meta("slot",i)
        _tiles.append(b)
        if visible:
            b.modulate.a=0
            create_tween().tween_property(b,"modulate:a",1.0,0.16).set_delay(0.019*i)
    _layout()

func _icon(name:String) -> Texture2D:
    if not _icons.has(name):
        var img:=Image.new()
        var svg:=FileAccess.get_file_as_string(app.root.path_join("icons/"+name+".svg"))
        if img.load_svg_from_string(svg.replace("currentColor","white"),3.0)!=OK: return null
        img.generate_mipmaps()
        _icons[name]=ImageTexture.create_from_image(img)
    return _icons[name]

func _button(title:String,icon:String,rect:Rect2,action:Callable) -> Button:
    var b:=Button.new()
    b.position=rect.position
    b.size=rect.size
    b.mouse_default_cursor_shape=Control.CURSOR_POINTING_HAND
    b.pressed.connect(action)
    for style in ["normal","hover","pressed","focus","disabled"]:
        b.add_theme_stylebox_override(style,StyleBoxEmpty.new())
    b.draw.connect(_draw_button.bind(b,title,icon))
    _card.add_child(b)
    return b

func _draw_button(b:Button,title:String,icon:String) -> void:
    var selected:bool=b.get_meta("current",false)
    var hot:bool=b.is_hovered() or b.has_focus() or (b.has_meta("slot") and b.get_meta("slot")==_cursor)
    var tile:=b.has_meta("slot")
    var color:=Style.IVORY if selected else Style.INK
    var face:=Color(Style.INK,0.045) if tile else Color.TRANSPARENT
    if selected or hot:
        face=Style.INK if selected else Color(Style.ORANGE,0.24)
        b.draw_line(Vector2(10,b.size.y),Vector2(b.size.x-10,b.size.y),Style.ORANGE,3)
    b.draw_rect(Rect2(Vector2.ZERO,b.size),face)
    var shift:=0
    if icon:
        var sz:=Vector2.ONE*(23 if tile else 20)
        var start:=(b.size-sz)/2
        if title:
            start.x=9
            shift=40 if tile else 24
        var tex:=_icon(icon)
        if tex: b.draw_texture_rect(tex,Rect2(start,sz),false,Style.ORANGE if hot else color)
    b.draw_string(app.face,Vector2(shift,b.size.y/2+6),title,HORIZONTAL_ALIGNMENT_LEFT if tile else HORIZONTAL_ALIGNMENT_CENTER,b.size.x-shift,16,color)

func open() -> void:
    if visible:
        close()
        return
    app.hud.panel.hide()
    show()
    _layout()
    if _fade: _fade.kill()
    _card.modulate.a=0
    _fade=create_tween().set_parallel()
    _fade.tween_property(_card,"modulate:a",1.0,0.14)
    _fade.tween_property(_card,"position:y",68,0.16).from(55).set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)

func close() -> void:
    _find.release_focus()
    hide()

func _input(event:InputEvent) -> void:
    if app.orbit or app.building: return
    if event is InputEventKey and event.pressed and event.ctrl_pressed and not event.echo:
        if event.keycode==KEY_K:
            if not visible: open()
            _find.grab_focus()
            _find.select_all()
            get_viewport().set_input_as_handled()
        if event.keycode==KEY_O and not linked and busy.is_empty():
            if not visible: open()
            _pick(false)
            get_viewport().set_input_as_handled()
    if not visible: return
    if event is InputEventKey and event.pressed and _find.has_focus() and event.keycode in [KEY_UP,KEY_DOWN] and _tiles.size()>0:
        _cursor=posmod(_cursor+(1 if event.keycode==KEY_DOWN else -1),_tiles.size())
        for b in _tiles: b.queue_redraw()
        get_viewport().set_input_as_handled()
    if event is InputEventKey and event.pressed and event.keycode==KEY_ESCAPE:
        close()
        get_viewport().set_input_as_handled()
    if event is InputEventMouseButton and event.pressed and not _card.get_global_rect().has_point(event.position):
        if event.position.y>65 or event.position.x<get_viewport().get_visible_rect().size.x-185:
            close()

func _pick(audio:bool) -> void:
    var dialog:=FileDialog.new()
    dialog.access=FileDialog.ACCESS_FILESYSTEM
    dialog.file_mode=FileDialog.FILE_MODE_OPEN_FILE
    dialog.use_native_dialog=true
    dialog.title="关联音轨" if audio else "打开工程"
    dialog.add_filter("*.wav,*.ogg,*.mp3" if audio else "*.dmxt","音频" if audio else "雾白纪")
    add_child(dialog)
    dialog.file_selected.connect(func(path):
        if audio:
            close()
            if not app.track.relink(path): app.hud.notice("无法载入音轨")
        else: app.confirm_leave(prepare.bind(path))
        dialog.queue_free())
    dialog.canceled.connect(dialog.queue_free)
    dialog.popup_centered_ratio(0.7)

func _launch(args:PackedStringArray) -> int:
    var folder:=OS.get_executable_path().get_base_dir().get_base_dir()
    var program:=folder.path_join("雾白纪ULTRA/雾白纪ULTRA.exe")
    if OS.has_feature("editor"):
        folder=ProjectSettings.globalize_path("res://").trim_suffix("/").get_base_dir()
        program=folder.path_join(".venv/Scripts/pythonw.exe")
        args.insert(0,folder.path_join("main.py"))
    if not FileAccess.file_exists(program): return -1
    return OS.create_process(program,args,false)

func send_cues(changes:Dictionary) -> bool:
    if not busy.is_empty(): return false
    var id:=Crypto.new().generate_random_bytes(16).hex_encode()
    if linked:
        var args:=OS.get_cmdline_user_args()
        var i:=args.find("--return-id")
        if i<0 or i+1>=args.size(): return false
        id=args[i+1]
        if id.length()!=32 or not id.is_valid_hex_number(false) or id.contains("-") or id.contains("+"): return false
    elif not source or not FileAccess.file_exists(source): return false
    var folder:=ProjectSettings.globalize_path("user://inbox")
    if DirAccess.make_dir_recursive_absolute(folder)!=OK: return false
    var path:=folder.path_join(id+".cues")
    if FileAccess.file_exists(path): return false
    var body:=changes.duplicate()
    body.revision=app.data.revision
    var file:=FileAccess.open(path,FileAccess.WRITE)
    if not file: return false
    file.store_string(JSON.stringify(body,"",true,true))
    file.flush()
    var result:=file.get_error()
    file.close()
    if result!=OK: return false
    if linked:
        get_tree().quit(90)
    else:
        if _launch(["--project",source,"--workspace","arrangement","--focus-panel","timeline","--stage-cues",id])<0:
            DirAccess.remove_absolute(path)
            return false
        get_tree().quit()
    return true

func _go(route:Dictionary) -> void:
    if not busy.is_empty(): return
    app.confirm_leave(_editor.bind(route))

func _editor(route:Dictionary) -> void:
    if linked:
        get_tree().quit(int(route.code))
        return
    var args:=PackedStringArray(["--workspace",route.id if route.group=="工作区" else "arrangement"])
    if route.group!="工作区": args.append_array(["--focus-panel",route.id])
    if source: args.append_array(["--project",source])
    if _launch(args)<0:
        _caption.text="未找到配套工作台"
    else:
        get_tree().quit()

func prepare(path:String) -> void:
    if not busy.is_empty() or linked: return
    var id:=Crypto.new().generate_random_bytes(16).hex_encode()
    _pid=_launch(["--prepare-stage",path,"--stage-id",id])
    if _pid<0:
        _caption.text="未找到配套工作台"
        return
    _load.disabled=true
    busy="user://inbox/"+id
    _pending=path
    _started=Time.get_ticks_msec()
    _caption.text="正在读取  " + path.get_file()
    _poll.start()

func _check() -> void:
    var result:=busy+".json"
    var error:=busy+".error"
    if FileAccess.file_exists(result):
        get_tree().set_meta("stage_transfer",[result,_pending])
        _poll.stop()
        get_tree().reload_current_scene()
        return
    var problem:=""
    if FileAccess.file_exists(error):
        problem=FileAccess.get_file_as_string(error)
        DirAccess.remove_absolute(ProjectSettings.globalize_path(error))
    elif Time.get_ticks_msec()-_started > 300000 or not OS.is_process_running(_pid):
        problem="工程转换未完成"
    else:
        return
    _poll.stop()
    _load.disabled=false
    busy=""
    _caption.text=problem
    if not visible: app.hud.notice(problem)
