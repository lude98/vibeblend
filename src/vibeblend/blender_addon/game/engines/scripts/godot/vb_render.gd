extends SceneTree
## VibeBlend render capture (window on the hidden desktop, never on the user's): the imported GLB scene in a
## SubViewport (HDR 2D, black background, no ambient light, linear tonemap), one orthographic camera per view and
## one directional light per capture; images as linear float32 .f32 files (top row first).
## Like Blender's references every capture shows the export meshes themselves (LOD0): no
## visibility ranges, the job's LOD levels <mesh>_LOD<n> hidden (the camera stands farther away
## than their switch distances), no automatic mesh LOD of the importer. A jointed prop's scene stands at its mesh's
## install transform (its file holds the skinned mesh at the origin).
## Then the channel passes (spec 17 'channels'): every surface gets a substitute unshaded material with the imported
## textures (and their channel assignment) and the mesh's tangents; one capture per view and pass: 1, BaseColor,
## world normal (n * 0.5 + 0.5, Godot axes), roughness, metallic, AO.
## Env: VB_JOB (job.json), VB_RENDERER (name used for the output folder). Writes <out>/render_<renderer>.json.

var job: Dictionary
var vp: SubViewport
var cam: Camera3D
var light: DirectionalLight3D
var shots := []
var idx := -1
var wait := 0
var images := {}
var channels := {}
var renderer := ""
var scene: Node
var subs := []
const PASSES := ["one", "basecolor", "normal", "roughness", "metallic", "ao"]
const CH_SHADER := """
shader_type spatial;
render_mode unshaded, cull_back;
uniform int pass_id = 0;
uniform sampler2D tex_albedo : source_color, filter_linear_mipmap, repeat_enable;
uniform vec4 albedo_color = vec4(1.0);
uniform sampler2D tex_normal : hint_normal, filter_linear_mipmap, repeat_enable;
uniform bool has_normal = false;
uniform sampler2D tex_rough : hint_default_white, filter_linear_mipmap, repeat_enable;
uniform vec4 rough_ch = vec4(0.0, 1.0, 0.0, 0.0);
uniform float roughness_value = 1.0;
uniform sampler2D tex_metal : hint_default_white, filter_linear_mipmap, repeat_enable;
uniform vec4 metal_ch = vec4(0.0, 0.0, 1.0, 0.0);
uniform float metallic_value = 0.0;
uniform sampler2D tex_ao : hint_default_white, filter_linear_mipmap, repeat_enable;
uniform vec4 ao_ch = vec4(1.0, 0.0, 0.0, 0.0);
uniform bool has_ao = false;

void fragment() {
	vec3 c = vec3(1.0);
	if (pass_id == 1) {
		c = texture(tex_albedo, UV).rgb * albedo_color.rgb;
	} else if (pass_id == 2) {
		vec3 n = NORMAL;
		if (has_normal) {
			vec2 xy = texture(tex_normal, UV).rg * 2.0 - 1.0;
			float z = sqrt(max(0.0, 1.0 - dot(xy, xy)));
			n = normalize(TANGENT * xy.x + BINORMAL * xy.y + NORMAL * z);
		}
		c = (INV_VIEW_MATRIX * vec4(n, 0.0)).xyz * 0.5 + 0.5;
	} else if (pass_id == 3) {
		c = vec3(dot(texture(tex_rough, UV), rough_ch) * roughness_value);
	} else if (pass_id == 4) {
		c = vec3(dot(texture(tex_metal, UV), metal_ch) * metallic_value);
	} else if (pass_id == 5) {
		c = has_ao ? vec3(dot(texture(tex_ao, UV), ao_ch)) : vec3(1.0);
	}
	ALBEDO = c;
}
"""


func ch_vec(ch: int) -> Vector4:
	if ch == BaseMaterial3D.TEXTURE_CHANNEL_RED:
		return Vector4(1, 0, 0, 0)
	if ch == BaseMaterial3D.TEXTURE_CHANNEL_GREEN:
		return Vector4(0, 1, 0, 0)
	if ch == BaseMaterial3D.TEXTURE_CHANNEL_BLUE:
		return Vector4(0, 0, 1, 0)
	if ch == BaseMaterial3D.TEXTURE_CHANNEL_ALPHA:
		return Vector4(0, 0, 0, 1)
	return Vector4(1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0, 0)  # grayscale


func substitute():
	## the substitute material per surface, from the imported material: textures, channels, factors
	var shader := Shader.new()
	shader.code = CH_SHADER
	for mi in scene.find_children("*", "MeshInstance3D", true, false):
		for i in mi.mesh.get_surface_count():
			var src = mi.get_active_material(i)
			var sm := ShaderMaterial.new()
			sm.shader = shader
			if src is BaseMaterial3D:
				var b: BaseMaterial3D = src
				sm.set_shader_parameter("albedo_color", b.albedo_color)
				if b.albedo_texture:
					sm.set_shader_parameter("tex_albedo", b.albedo_texture)
				if b.normal_enabled and b.normal_texture:
					sm.set_shader_parameter("tex_normal", b.normal_texture)
					sm.set_shader_parameter("has_normal", true)
				if b.roughness_texture:
					sm.set_shader_parameter("tex_rough", b.roughness_texture)
				sm.set_shader_parameter("rough_ch", ch_vec(b.roughness_texture_channel))
				sm.set_shader_parameter("roughness_value", b.roughness)
				if b.metallic_texture:
					sm.set_shader_parameter("tex_metal", b.metallic_texture)
				sm.set_shader_parameter("metal_ch", ch_vec(b.metallic_texture_channel))
				sm.set_shader_parameter("metallic_value", b.metallic)
				if b.ao_enabled and b.ao_texture:
					sm.set_shader_parameter("tex_ao", b.ao_texture)
					sm.set_shader_parameter("ao_ch", ch_vec(b.ao_texture_channel))
					sm.set_shader_parameter("has_ao", true)
			mi.set_surface_override_material(i, sm)
			subs.append(sm)


func show_lod0():
	## visibility ranges off on every geometry node, the job's LOD levels (meshes[].expect.lods) hidden
	var lods := []
	for m in job["meshes"]:
		for lv in m["expect"].get("lods", []):
			lods.append(lv["name"])
	for gi in scene.find_children("*", "GeometryInstance3D", true, false):
		gi.visibility_range_begin = 0.0
		gi.visibility_range_end = 0.0
		if String(gi.name) in lods:
			gi.visible = false


func place_rig():
	## a jointed prop's file holds the skinned mesh in its pivot frame, at the file origin (vb_meta.gd checks that):
	## the scene goes to the mesh's install transform, where Blender's references and the views have it (Unreal
	## places its actor the same way); a static mesh's node carries its install in the file
	var skel = job.get("skeleton")
	if skel == null or not (scene is Node3D):
		return
	for m in job["meshes"]:
		if m["name"] == skel["mesh"]:
			(scene as Node3D).transform = xform(m["install"])


func g(p) -> Vector3:
	return Vector3(p[0], p[2], -p[1])


func xform(flat) -> Transform3D:  # Blender row-major 4x4 (rigid) -> Godot, as in vb_meta.gd
	var bx := g([flat[0], flat[4], flat[8]])
	var by := g([flat[1], flat[5], flat[9]])
	var bz := g([flat[2], flat[6], flat[10]])
	# Godot basis columns are the images of Godot's x, y, z = Blender's x, z, -y
	return Transform3D(Basis(bx, bz, -by), g([flat[3], flat[7], flat[11]]))


func _init():
	job = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("VB_JOB")))
	renderer = OS.get_environment("VB_RENDERER")
	DirAccess.make_dir_recursive_absolute(job["out"].path_join(renderer))
	var res := int(job["res"])
	vp = SubViewport.new()
	vp.size = Vector2i(res, res)
	vp.own_world_3d = true
	vp.use_hdr_2d = true
	vp.transparent_bg = false
	vp.msaa_3d = Viewport.MSAA_DISABLED
	vp.mesh_lod_threshold = 0.0  # the full mesh, not the importer's generated LODs
	vp.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	root.add_child(vp)
	var env := WorldEnvironment.new()
	var e := Environment.new()
	e.background_mode = Environment.BG_COLOR
	e.background_color = Color(0, 0, 0)
	e.ambient_light_source = Environment.AMBIENT_SOURCE_DISABLED
	e.reflected_light_source = Environment.REFLECTION_SOURCE_DISABLED
	e.tonemap_mode = Environment.TONE_MAPPER_LINEAR
	e.tonemap_exposure = 1.0
	env.environment = e
	vp.add_child(env)
	scene = load("%s/%s" % [job["dest"], job["meshes"][0]["file"]]).instantiate()
	place_rig()
	show_lod0()
	vp.add_child(scene)
	cam = Camera3D.new()
	cam.projection = Camera3D.PROJECTION_ORTHOGONAL
	cam.keep_aspect = Camera3D.KEEP_HEIGHT
	vp.add_child(cam)
	cam.current = true
	light = DirectionalLight3D.new()
	light.shadow_enabled = true
	vp.add_child(light)
	for view in job["views"]:
		images[view["name"]] = {}
		for l in view["lights"]:
			shots.append([view, l])
	for view in job["views"]:
		channels[view["name"]] = {}
		for p in PASSES:
			shots.append([view, "ch:" + p])


func _process(_delta):
	if wait > 0:
		wait -= 1
		if wait == 0:
			_save()
		return false
	idx += 1
	if idx >= shots.size():
		var f := FileAccess.open(job["out"].path_join("render_%s.json" % renderer), FileAccess.WRITE)
		f.store_string(JSON.stringify({"images": images, "channels": channels}))
		f.close()
		quit()
		return false
	var view: Dictionary = shots[idx][0]
	var size := float(view["size"])
	var c := g(view["center"])
	var fwd := g(view["forward"])
	cam.size = size
	cam.near = 0.01
	cam.far = size * 10.0 + 10.0
	cam.look_at_from_position(c - fwd * (size * 4.0 + 2.0), c, g(view["up"]))
	var shot: String = shots[idx][1]
	if shot.begins_with("ch:"):
		if subs.is_empty():
			substitute()
			light.visible = false
		for sm in subs:
			sm.set_shader_parameter("pass_id", PASSES.find(shot.substr(3)))
		wait = 4
		return false
	var travel := g(view["lights"][shot])
	var up_hint := Vector3.UP if absf(travel.normalized().y) < 0.99 else Vector3.FORWARD
	light.look_at_from_position(Vector3.ZERO, travel, up_hint)
	wait = 4
	return false


func _save():
	var view: Dictionary = shots[idx][0]
	var lname: String = shots[idx][1]
	var img := vp.get_texture().get_image()
	img.convert(Image.FORMAT_RGBAF)
	var is_ch := lname.begins_with("ch:")
	var fn := "%s/%s_%s.f32" % [renderer, view["name"], ("ch_" + lname.substr(3)) if is_ch else lname]
	var f := FileAccess.open(job["out"].path_join(fn), FileAccess.WRITE)
	f.store_buffer("VBF1".to_ascii_buffer())
	f.store_32(img.get_width())
	f.store_32(img.get_height())
	f.store_32(4)
	f.store_buffer(img.get_data())
	f.close()
	if is_ch:
		channels[view["name"]][lname.substr(3)] = fn
	else:
		images[view["name"]][lname] = fn
