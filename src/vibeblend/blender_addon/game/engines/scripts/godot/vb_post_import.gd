@tool
extends EditorScenePostImport
## VibeBlend post-import script for GLB exports: SOCKET_<Name> empties become Marker3D nodes named <Name>
## (same name rule as Unreal); collision bodies (-convcolonly / -colonly) are created by Godot's importer. LOD levels
## <mesh>_LOD<n> (siblings of <mesh>) get visibility ranges in metres: from the node extras the export wrote
## (vb_lod_begin / vb_lod_end), else from the manifest values of the job (VB_JOB). Lightmap meshes get their manifest
## resolution as ArrayMesh.lightmap_size_hint (LightmapGI falls back to 64x64 without it). The clips of a jointed prop
## (job["animations"], by their name in the file) loop as the job says (test fault loop_off: none does).

func _post_import(scene):
	_markers(scene, scene)
	_apply_ranges(scene, _job_ranges())
	_lightmap_hints(scene, _job_lightmap())
	_loops(scene, _job_loops())
	if "no_normal" in OS.get_environment("VB_FAULTS").split(","):  # test fault: normal input disconnected
		_no_normal(scene)
	return scene


func _no_normal(node):
	for c in node.get_children():
		_no_normal(c)
	if node is MeshInstance3D:
		for s in range(node.mesh.get_surface_count()):
			var mat = node.mesh.surface_get_material(s)
			if mat is BaseMaterial3D:
				mat.normal_enabled = false


func _markers(node, owner):
	for c in node.get_children():
		_markers(c, owner)
		if c is Node3D and not (c is VisualInstance3D) and not (c is CollisionObject3D) \
				and not (c is CollisionShape3D) and String(c.name).begins_with("SOCKET_"):
			var m := Marker3D.new()
			m.name = String(c.name).substr(7)
			m.transform = c.transform
			node.add_child(m)
			m.owner = owner
			node.remove_child(c)
			c.free()


func _job_loops() -> Dictionary:
	var out := {}
	var path := OS.get_environment("VB_JOB")
	if path == "" or not FileAccess.file_exists(path):
		return out
	var job = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not (job is Dictionary):
		return out
	var anims = job.get("animations", {})
	if not (anims is Dictionary):
		return out
	var off: bool = "loop_off" in OS.get_environment("VB_FAULTS").split(",")  # test fault: no clip loops
	for c in anims:
		out[String(anims[c]["name"])] = bool(anims[c]["loop"]) and not off
	return out


func _loops(node, loops: Dictionary):
	for c in node.get_children():
		_loops(c, loops)
	if node is AnimationPlayer:
		for n in node.get_animation_list():
			if loops.has(String(n)):
				node.get_animation(n).loop_mode = Animation.LOOP_LINEAR if loops[String(n)] else Animation.LOOP_NONE


func _lightmap_hints(node, res: Dictionary):
	for c in node.get_children():
		_lightmap_hints(c, res)
	if node is MeshInstance3D and node.mesh is ArrayMesh and res.has(String(node.name)):
		var r := int(res[String(node.name)])
		node.mesh.lightmap_size_hint = Vector2i(r, r)


func _job_lightmap() -> Dictionary:
	var path := OS.get_environment("VB_JOB")
	if path == "" or not FileAccess.file_exists(path):
		return {}
	var job = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not (job is Dictionary):
		return {}
	var res = job.get("lightmap", {})
	return res if res is Dictionary else {}


func _job_ranges() -> Dictionary:
	var out := {}
	var path := OS.get_environment("VB_JOB")
	if path == "" or not FileAccess.file_exists(path):
		return out
	var job = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not (job is Dictionary):
		return out
	for m in job.get("meshes", []):
		var levels: Array = m.get("expect", {}).get("lods", [])
		if levels.is_empty():
			continue
		var names := [m["name"]]
		var dists := [0.0]
		for lv in levels:
			if lv.get("distance_m") == null:
				return {}
			names.append(lv["name"])
			dists.append(float(lv["distance_m"]))
		for i in range(names.size()):
			var end: float = float(dists[i + 1]) if i + 1 < dists.size() else 0.0
			out[names[i]] = [float(dists[i]), end]
	return out


func _apply_ranges(node, job_ranges: Dictionary):
	for c in node.get_children():
		_apply_ranges(c, job_ranges)
	if node is GeometryInstance3D:
		var r = null
		var ex = node.get_meta("extras", null)
		if ex is Dictionary and (ex.has("vb_lod_begin") or ex.has("vb_lod_end")):  # the base mesh: only an end
			r = [float(ex.get("vb_lod_begin", 0.0)), float(ex.get("vb_lod_end", 0.0))]
		elif job_ranges.has(String(node.name)):
			r = job_ranges[String(node.name)]
		if r != null:
			node.visibility_range_begin = r[0]
			node.visibility_range_end = r[1]
