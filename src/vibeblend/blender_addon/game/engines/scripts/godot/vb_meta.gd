extends SceneTree
## VibeBlend metadata check (headless): loads the imported GLB scene and compares every export mesh with the
## manifest values of the job (VB_JOB): placement, bounds, triangles, UV channels, tangents, material and ORM
## channels, alpha mode of see-through materials, collision bodies (bounds of the hull points), markers; a rotated
## pose checks that markers follow. A jointed prop (job["skeleton"]) is checked as a skeleton instead: bones and
## parents, rest heads, the root's scale, the clips (length, loop, sampled motions) and the sockets on their bones.
## Blender (x, y, z) = Godot (x, -z, y). Writes <out>/meta.json.

const TOL := 0.001
# thresholds of the skeleton check: same as skelcheck.py
const HEAD_TOL := 0.001  # bone head (translation of the rest transform), m
const POSE_TOL := 0.001  # translation of a sampled motion, m
const POSE_DEG := 0.5  # rotation of a sampled motion, degrees
const SCALE_TOL := 0.01  # scale of the root's rest basis
const FRAME_TOL := 1.0  # clip length, frames
const END_GAP := 0.0005  # s: a looping clip sampled at its length would wrap to its start
var findings: Array = []


func _init():
	var job: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("VB_JOB")))
	var values := {}
	var posed := {}
	var path: String = "%s/%s" % [job["dest"], job["meshes"][0]["file"]]
	var ps = load(path)
	if ps == null:
		findings.append("scene %s not imported" % path)
	else:
		var root: Node = ps.instantiate()
		var first_group = job["meshes"][0].get("group")
		var skeleton = job.get("skeleton")
		for m in job["meshes"]:
			if skeleton != null and m["name"] == skeleton["mesh"]:
				values[m["name"]] = _check_skeleton(job, root, m)
			else:
				values[m["name"]] = _check(m, root, first_group, posed)
		root.free()
	var out := {"engine": "godot", "engine_version": Engine.get_version_info()["string"],
		"meta": {"result": "pass" if findings.is_empty() else "fail", "findings": findings, "values": values},
		"posed": posed}
	var f := FileAccess.open(job["out"].path_join("meta.json"), FileAccess.WRITE)
	f.store_string(JSON.stringify(out, " "))
	f.close()
	quit()


func g(p) -> Vector3:  # Blender point/vector -> Godot
	return Vector3(p[0], p[2], -p[1])


func b(v: Vector3) -> Array:  # Godot -> Blender
	return [v.x, -v.z, v.y]


func xform(flat) -> Transform3D:  # Blender row-major 4x4 (rigid) -> Godot
	var bx := g([flat[0], flat[4], flat[8]])
	var by := g([flat[1], flat[5], flat[9]])
	var bz := g([flat[2], flat[6], flat[10]])
	# Godot basis columns are the images of Godot's x, y, z = Blender's x, z, -y
	return Transform3D(Basis(bx, bz, -by), g([flat[3], flat[7], flat[11]]))


func far(a: Array, c: Array, tol: float) -> bool:
	for i in range(a.size()):
		if absf(float(a[i]) - float(c[i])) > tol:
			return true
	return false


func _acmr(indices: PackedInt32Array, cache := 16) -> float:
	# average cache miss ratio of a FIFO vertex cache: misses per triangle (0 for no triangles)
	if indices.size() < 3:
		return 0.0
	var inserted := {}
	var count := 0
	for v in indices:
		if not inserted.has(v) or int(inserted[v]) < count - cache:
			inserted[v] = count
			count += 1
	return float(count) / (indices.size() / 3.0)


func _check(m: Dictionary, root: Node, first_group, posed: Dictionary) -> Dictionary:
	var name: String = m["name"]
	var ex: Dictionary = m["expect"]
	var v := {}
	var node = root.find_child(name, true, false)
	if not (node is MeshInstance3D):
		findings.append("%s: mesh node missing" % name)
		return v
	var want := xform(m["install"])
	if node.transform.origin.distance_to(want.origin) > TOL or not node.transform.basis.is_equal_approx(want.basis):
		findings.append("%s: placed at %s, expected %s" % [name, b(node.transform.origin), b(want.origin)])
	var bb: AABB = node.get_aabb()
	var lo: Array = ex["bbox"][0]
	var hi: Array = ex["bbox"][1]
	var got := [b(bb.position), b(bb.end)]
	var gl := [min(got[0][0], got[1][0]), min(got[0][1], got[1][1]), min(got[0][2], got[1][2])]
	var gh := [max(got[0][0], got[1][0]), max(got[0][1], got[1][1]), max(got[0][2], got[1][2])]
	v["bbox"] = [gl, gh]
	if far(gl, lo, TOL) or far(gh, hi, TOL):
		findings.append("%s: bounds %s, expected %s" % [name, v["bbox"], ex["bbox"]])
	var mesh: Mesh = node.mesh
	var tris := 0
	var uvs := 0
	var tangents := true
	var misses := 0.0
	for s in range(mesh.get_surface_count()):
		var arr: Array = mesh.surface_get_arrays(s)
		tris += (arr[Mesh.ARRAY_INDEX].size() if arr[Mesh.ARRAY_INDEX] != null else arr[Mesh.ARRAY_VERTEX].size()) / 3
		if arr[Mesh.ARRAY_INDEX] != null:
			misses += _acmr(arr[Mesh.ARRAY_INDEX]) * (arr[Mesh.ARRAY_INDEX].size() / 3.0)
		uvs = max(uvs, int(arr[Mesh.ARRAY_TEX_UV] != null) + int(arr[Mesh.ARRAY_TEX_UV2] != null))
		tangents = tangents and arr[Mesh.ARRAY_TANGENT] != null
	v["tris"] = tris
	v["uvs"] = uvs
	v["tangents"] = tangents
	v["acmr"] = misses / tris if tris > 0 else 0.0  # information only: no finding
	if tris != int(ex["tris"]):
		findings.append("%s: %d triangles, expected %d" % [name, tris, int(ex["tris"])])
	if uvs != int(ex["uvs"]):
		findings.append("%s: %d UV channels, expected %d" % [name, uvs, int(ex["uvs"])])
	if not tangents:
		findings.append("%s: no tangents" % name)
	var slots := []
	for s in range(mesh.get_surface_count()):
		var mat = node.get_active_material(s)
		slots.append(mat.resource_name if mat else null)
		if mat is BaseMaterial3D:
			var bm: BaseMaterial3D = mat
			var t := {"albedo": bm.albedo_texture != null, "normal": bm.normal_enabled and bm.normal_texture != null,
				"rough_ch": bm.roughness_texture_channel, "metal_ch": bm.metallic_texture_channel,
				"ao": bm.ao_enabled, "ao_ch": bm.ao_texture_channel}
			if bm.normal_texture != null and bm.normal_texture.resource_path != "":
				var cf := ConfigFile.new()
				if cf.load(bm.normal_texture.resource_path + ".import") == OK:
					t["normal_invert_y"] = cf.get_value("params", "process/normal_map_invert_y", false)
					t["normal_compress"] = cf.get_value("params", "compress/normal_map", 0)
			v["material"] = t
			if bm.roughness_texture != null and bm.roughness_texture_channel != BaseMaterial3D.TEXTURE_CHANNEL_GREEN:
				findings.append("%s: roughness from channel %d, expected green" % [name, bm.roughness_texture_channel])
			if bm.metallic_texture != null and bm.metallic_texture_channel != BaseMaterial3D.TEXTURE_CHANNEL_BLUE:
				findings.append("%s: metallic from channel %d, expected blue" % [name, bm.metallic_texture_channel])
	v["slots"] = slots
	var alpha_want: Dictionary = ex.get("alpha", {})
	var alpha_v := {}
	for s in range(mesh.get_surface_count()):
		var am = node.get_active_material(s)
		if not (am is BaseMaterial3D) or not alpha_want.has(am.resource_name):
			continue
		var abm: BaseMaterial3D = am
		var mode: String = alpha_want[am.resource_name][0]
		var av := {"transparency": abm.transparency, "threshold": abm.alpha_scissor_threshold}
		alpha_v[am.resource_name] = av
		if mode == "mask":
			var cut := float(alpha_want[am.resource_name][1])
			if abm.transparency != BaseMaterial3D.TRANSPARENCY_ALPHA_SCISSOR:
				findings.append("%s: %s transparency %d, expected alpha scissor (mask)" % [
					name, am.resource_name, abm.transparency])
			elif absf(abm.alpha_scissor_threshold - cut) > 0.01:
				findings.append("%s: %s alpha scissor threshold %.3f, expected %.3f" % [
					name, am.resource_name, abm.alpha_scissor_threshold, cut])
		elif abm.transparency != BaseMaterial3D.TRANSPARENCY_ALPHA \
				and abm.transparency != BaseMaterial3D.TRANSPARENCY_ALPHA_DEPTH_PRE_PASS:
			# the glTF importer maps alphaMode BLEND to ALPHA_DEPTH_PRE_PASS (4); accept plain ALPHA (1) as well
			findings.append("%s: %s transparency %d, expected alpha (blend)" % [name, am.resource_name, abm.transparency])
	if not alpha_want.is_empty():
		v["alpha"] = alpha_v
	if slots != ex.get("slots", []):
		findings.append("%s: materials %s, expected %s" % [name, slots, ex.get("slots", [])])
	# collision: Godot names the body after the node without the -convcolonly / -colonly suffix; its shape is a
	# convex hull for -convcolonly (UCX) and the mesh's triangles for -colonly (UBX, USP, UCP)
	var cols := {}
	for c in node.get_children():
		if c is CollisionObject3D:
			var pts := []
			for sh in c.get_children():
				if not (sh is CollisionShape3D):
					continue
				var hull := PackedVector3Array()
				if sh.shape is ConvexPolygonShape3D:
					hull = sh.shape.points
				elif sh.shape is ConcavePolygonShape3D:
					hull = sh.shape.get_faces()
				for p in hull:
					pts.append(b(c.transform * sh.transform * p))
			cols[String(c.name)] = pts
	v["collision"] = {}
	for cname in ex.get("collision", {}):
		var want_c: Dictionary = ex["collision"][cname]
		if not cols.has(cname) or cols[cname].is_empty():
			findings.append("%s: collision %s missing (found %s)" % [name, cname, cols.keys()])
			continue
		var pts: Array = cols[cname]
		var cl := [INF, INF, INF]
		var ch := [-INF, -INF, -INF]
		for p in pts:
			for i in range(3):
				cl[i] = min(cl[i], p[i])
				ch[i] = max(ch[i], p[i])
		v["collision"][cname] = [cl, ch]
		if far(cl, want_c["bbox"][0], TOL) or far(ch, want_c["bbox"][1], TOL):
			findings.append("%s: collision %s bounds %s, expected %s" % [name, cname, [cl, ch], want_c["bbox"]])
	if cols.size() != ex.get("collision", {}).size():
		findings.append("%s: %d collision bodies, expected %d" % [name, cols.size(), ex.get("collision", {}).size()])
	# markers (SOCKET_<Name> -> Marker3D <Name>)
	var marks := {}
	for c in node.get_children():
		if c is Marker3D:
			marks[String(c.name)] = c
	v["sockets"] = {}
	for sname in ex.get("sockets", {}):
		var short: String = sname.substr(7) if sname.begins_with("SOCKET_") else sname
		if not marks.has(short):
			findings.append("%s: marker %s missing (markers: %s)" % [name, short, marks.keys()])
			continue
		var p := b(marks[short].position)
		v["sockets"][short] = p
		if far(p, ex["sockets"][sname], TOL):
			findings.append("%s: marker %s at %s, expected %s" % [name, short, p, ex["sockets"][sname]])
	for k in marks:
		if not ("SOCKET_" + k) in ex.get("sockets", {}) and not k in ex.get("sockets", {}):
			findings.append("%s: unexpected marker %s" % [name, k])
	# LOD levels: <mesh>_LOD<n> with their triangles and visibility ranges (metres)
	var levels: Array = ex.get("lods", [])
	var lods_v := []
	for i in range(levels.size()):
		var lv: Dictionary = levels[i]
		var ln: String = lv["name"]
		var lnode = root.find_child(ln, true, false)
		if not (lnode is MeshInstance3D):
			findings.append("%s: LOD %s missing" % [name, ln])
			continue
		var lt := 0
		for s in range(lnode.mesh.get_surface_count()):
			var la: Array = lnode.mesh.surface_get_arrays(s)
			lt += (la[Mesh.ARRAY_INDEX].size() if la[Mesh.ARRAY_INDEX] != null else la[Mesh.ARRAY_VERTEX].size()) / 3
		var d0: float = float(lv["distance_m"]) if lv.get("distance_m") != null else 0.0
		var d1 := 0.0
		if i + 1 < levels.size() and levels[i + 1].get("distance_m") != null:
			d1 = float(levels[i + 1]["distance_m"])
		lods_v.append({"name": ln, "tris": lt, "begin": lnode.visibility_range_begin, "end": lnode.visibility_range_end})
		if lt != int(lv["tris"]):
			findings.append("%s: LOD %s has %d triangles, expected %d" % [name, ln, lt, int(lv["tris"])])
		if absf(lnode.visibility_range_begin - d0) > 0.01 or absf(lnode.visibility_range_end - d1) > 0.01:
			findings.append("%s: LOD %s shows %.2f-%.2f m, expected %.2f-%.2f m" % [name, ln,
				lnode.visibility_range_begin, lnode.visibility_range_end, d0, d1])
	if not levels.is_empty() and levels[0].get("distance_m") != null:
		if absf(node.visibility_range_end - float(levels[0]["distance_m"])) > 0.01:
			findings.append("%s: shows up to %.2f m, expected %.2f m" % [name, node.visibility_range_end,
				float(levels[0]["distance_m"])])
	v["lods"] = lods_v
	# pose: parts of a later rigid group turn 90 degrees about their pivot's X axis; markers must follow
	if m.get("group") != first_group and not ex.get("sockets", {}).is_empty():
		var rx := Transform3D(Basis(Vector3(1, 0, 0), deg_to_rad(90.0)), Vector3.ZERO)
		node.transform = want * rx
		var out := {}
		for sname in ex["sockets"]:
			var short: String = sname.substr(7) if sname.begins_with("SOCKET_") else sname
			if marks.has(short):
				var got_w := b(node.transform * marks[short].position)
				var want_w := b(want * rx * g(ex["sockets"][sname]))
				out[short] = {"got": got_w, "want": want_w}
				if far(got_w, want_w, TOL):
					findings.append("%s: posed marker %s at %s, expected %s" % [name, short, got_w, want_w])
		posed[name] = out
		node.transform = want
	return v


func _skel_finding(sk_name: String, text: String) -> void:
	findings.append("%s: %s" % [sk_name, text])


func _check_skeleton(job: Dictionary, root: Node, m: Dictionary) -> Dictionary:
	var skel: Dictionary = job["skeleton"]
	var sk_name: String = skel["mesh"]
	var v := {"bones": 0, "clips": {}, "physics_asset": null, "sockets": [], "poses": "checked"}
	var skeletons := root.find_children("*", "Skeleton3D", true, false)
	if skeletons.is_empty():
		_skel_finding(sk_name, "no Skeleton3D in the scene")
		return v
	var sk: Skeleton3D = skeletons[0]
	v["bones"] = sk.get_bone_count()
	var have := {}
	for i in range(sk.get_bone_count()):
		have[sk.get_bone_name(i)] = i
	_check_bones(sk_name, skel, sk, have)
	_check_mesh_frame(sk_name, root, m["expect"])
	get_root().add_child(root)  # the animations need the scene in a tree
	var anims: Dictionary = job.get("animations", {})
	var players := root.find_children("*", "AnimationPlayer", true, false)
	for c in anims:
		v["clips"][c] = _check_clip(sk_name, c, anims[c], sk, have, players)
	v["sockets"] = _check_sockets(sk_name, skel, root, sk, have)
	get_root().remove_child(root)
	return v


func _check_bones(sk_name: String, skel: Dictionary, sk: Skeleton3D, have: Dictionary) -> void:
	var bones: Dictionary = skel["bones"]
	var root_bone: String = skel["root"]
	var extra := ""
	if have.has(root_bone):
		var pi := sk.get_bone_parent(have[root_bone])
		if pi >= 0 and sk.get_bone_parent(pi) < 0 and not bones.has(sk.get_bone_name(pi)):
			extra = sk.get_bone_name(pi)
			_skel_finding(sk_name, "extra root bone '%s' above '%s'" % [extra, root_bone])
	for n in bones:
		if not have.has(n):
			_skel_finding(sk_name, "bone %s: missing" % n)
			continue
		var pi := sk.get_bone_parent(have[n])
		var got_parent := "None" if pi < 0 else sk.get_bone_name(pi)
		var want_parent := "None" if bones[n]["parent"] == null else String(bones[n]["parent"])
		if got_parent != want_parent and not (n == root_bone and extra != ""):
			_skel_finding(sk_name, "bone %s: parent %s, expected %s" % [n, got_parent, want_parent])
	for n in have:
		if not bones.has(n) and n != extra:
			_skel_finding(sk_name, "bone %s: not in the export" % n)
	for n in bones:
		if not have.has(n):
			continue
		var rest := sk.get_bone_global_rest(have[n])
		var d := rest.origin.distance_to(xform(bones[n]["rest"]).origin)
		if d > HEAD_TOL:
			_skel_finding(sk_name, "bone %s: rest head %.3f m off" % [n, d])
	if have.has(root_bone):
		var sc := sk.get_bone_global_rest(have[root_bone]).basis.get_scale()
		var s := maxf(sc.x, maxf(sc.y, sc.z))
		if absf(s - 1.0) > SCALE_TOL:
			_skel_finding(sk_name, "bone %s: scale %.0f, expected 1" % [root_bone, s])


func _check_mesh_frame(sk_name: String, root: Node, ex: Dictionary) -> void:
	# the file puts the skinned mesh in its pivot frame: relative to the scene root it sits at the origin
	var node = root.find_child(sk_name, true, false)
	if not (node is MeshInstance3D):
		_skel_finding(sk_name, "mesh node missing")
		return
	var rel: Transform3D = node.transform
	var up = node.get_parent()
	while up != null and up != root:
		rel = up.transform * rel
		up = up.get_parent()
	if rel.origin.length() > TOL or not rel.basis.is_equal_approx(Basis.IDENTITY):
		_skel_finding(sk_name, "mesh placed at %s, expected the file origin" % [b(rel.origin)])
	# triangles and material slots as in the manifest (UVs and tangents are not checked on the skinned mesh)
	var tris := 0
	var slots := []
	for i in range(node.mesh.get_surface_count()):
		var arr: Array = node.mesh.surface_get_arrays(i)
		tris += (arr[Mesh.ARRAY_INDEX].size() if arr[Mesh.ARRAY_INDEX] != null else arr[Mesh.ARRAY_VERTEX].size()) / 3
		var mat = node.get_active_material(i)
		slots.append(mat.resource_name if mat else null)
	if tris != int(ex["tris"]):
		_skel_finding(sk_name, "%d triangles, expected %d" % [tris, int(ex["tris"])])
	if slots != ex["slots"]:
		_skel_finding(sk_name, "materials %s, expected %s" % [slots, ex["slots"]])


func _check_clip(sk_name: String, c: String, a: Dictionary, sk: Skeleton3D, have: Dictionary,
		players: Array) -> Dictionary:
	var rec := {"length": 0.0, "loop": null}
	var an_name: String = a["name"]
	if players.is_empty() or not players[0].has_animation(an_name):
		_skel_finding(sk_name, "clip %s: missing" % c)
		return rec
	var player: AnimationPlayer = players[0]
	var anim: Animation = player.get_animation(an_name)
	rec["length"] = anim.length
	rec["loop"] = anim.loop_mode == Animation.LOOP_LINEAR
	var tol := FRAME_TOL / float(a["fps"])
	if absf(anim.length - float(a["length"])) > tol:
		_skel_finding(sk_name, "clip %s: %.3f s, expected %.3f s" % [c, anim.length, float(a["length"])])
	if rec["loop"] != bool(a["loop"]):
		_skel_finding(sk_name, "clip %s: loop %s, expected %s" % [c, "on" if rec["loop"] else "off",
			"on" if a["loop"] else "off"])
	player.play(an_name)
	var samples: Dictionary = a["samples"]
	for key in samples:
		player.seek(minf(float(key), anim.length - END_GAP), true)
		player.advance(0.0)  # apply the seek now, outside the frame loop
		var bones: Dictionary = samples[key]
		for n in bones:
			if not have.has(n):
				continue
			var i: int = have[n]
			var got := _global_pose(sk, i) * sk.get_bone_global_rest(i).affine_inverse()
			var want := xform(bones[n])
			var deg := rad_to_deg(got.basis.get_rotation_quaternion().angle_to(want.basis.get_rotation_quaternion()))
			var dist := got.origin.distance_to(want.origin)
			if deg > POSE_DEG or dist > POSE_TOL:
				_skel_finding(sk_name, "clip %s at %s s: %s off by %.1f deg, %.3f m" % [c, key, n, deg, dist])
	player.stop()
	return rec


func _global_pose(sk: Skeleton3D, i: int) -> Transform3D:
	# get_bone_global_pose stays at the rest pose after an animation seek (even after force_update_all_bone_transforms),
	# so chain the local poses, which the AnimationPlayer sets correctly
	var t := sk.get_bone_pose(i)
	var p := sk.get_bone_parent(i)
	while p >= 0:
		t = sk.get_bone_pose(p) * t
		p = sk.get_bone_parent(p)
	return t


func _check_sockets(sk_name: String, skel: Dictionary, root: Node, sk: Skeleton3D, have: Dictionary) -> Array:
	# SOCKET_<Name> empties hang on their bone (BoneAttachment3D) and become markers named <Name>
	var out := []
	var socks: Dictionary = skel["sockets"]
	for sname in socks:
		var short: String = sname.substr(7) if sname.begins_with("SOCKET_") else sname
		var mk = root.find_child(short, true, false)
		if mk == null:
			mk = root.find_child(sname, true, false)
		if not (mk is Node3D):
			_skel_finding(sk_name, "socket %s missing" % short)
			continue
		var att = mk.get_parent()
		if not (att is BoneAttachment3D) or not have.has(att.bone_name):
			_skel_finding(sk_name, "socket %s: not on a bone" % short)
			continue
		out.append(short)
		var want_bone = socks[sname]["bone"]
		if want_bone != null and String(att.bone_name) != String(want_bone):
			_skel_finding(sk_name, "socket %s: on bone %s, expected %s" % [short, att.bone_name, want_bone])
		var at: Vector3 = (sk.get_bone_global_rest(have[att.bone_name]) * mk.transform).origin
		var want: Vector3 = xform(socks[sname]["matrix"]).origin
		if at.distance_to(want) > HEAD_TOL:
			_skel_finding(sk_name, "socket %s at %s, expected %s" % [short, b(at), b(want)])
	return out
