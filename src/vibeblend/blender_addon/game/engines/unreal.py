"""Unreal: one base FBX per export mesh (SM_X.fbx) with exactly one render mesh, its own UCX_SM_X_NN collision and
SOCKET_<Name> empties, all relative to the mesh's pivot (the mesh sits at the FBX origin: Unreal bakes node
transforms into the vertices). Textures lie next to the FBX files; the step adds T_X_Normal_DX.png once."""
import math
import os

import bpy
from mathutils import Matrix

from ... import compat
from . import attach_skin, clip_scene, collision_name, copy_rotation_modes, posed, scratch, select_only, supported

TEST_SCALE = None  # test hook: a wrong global scale must be caught by the reimport check

FBX_ARGS = dict(use_selection=True, apply_unit_scale=True, apply_scale_options="FBX_SCALE_NONE",
                mesh_smooth_type="FACE", use_tspace=True, use_mesh_modifiers=False, add_leaf_bones=False,
                bake_anim=False, object_types={"MESH", "EMPTY"}, path_mode="COPY", embed_textures=False)

# jointed props: SK_<Asset>.fbx (armature + skinned mesh, rest pose) and one AS_<Asset>_<Clip>.fbx per clip. The scratch
# armature is called "Armature" (an FBX armature node of another name would become an extra root bone in Unreal);
# sockets stay in the manifest (empty nodes below bones would become bones).
SK_ARGS = dict(FBX_ARGS, object_types={"ARMATURE", "MESH"}, use_armature_deform_only=True, add_leaf_bones=False,
               apply_scale_options="FBX_SCALE_ALL", armature_nodetype="NULL", bake_anim=False)
AS_ARGS = dict(SK_ARGS, object_types={"ARMATURE"}, bake_anim=True, bake_anim_use_all_actions=False,
               bake_anim_use_nla_strips=False, bake_anim_force_startend_keying=True, bake_anim_simplify_factor=0.0)
# test hooks (the reimport check must see each): {"armature_scale": s} scales the scratch armature before writing,
# {"drop_group": bone} deletes that vertex group on the scratch copy of the skinned mesh, {"limit_lid_deg": d} clamps
# the pose bone "lid" to -d..0 degrees about x while the clip is baked (a wrong pose in the AS_ file)
TEST_SKEL = {}


def _scaled(arm):
    s = TEST_SKEL.get("armature_scale")
    if s:
        arm.scale = (s, s, s)


def export_skeletal(mesh_obj, arm_obj, dir, pivot, data=None):
    """Write <dir>/<mesh name>.fbx: the rest-pose armature (bones of arm_obj's data) and the skinned mesh, both in the
    mesh's pivot frame (the caller keeps the armature in its rest pose). Returns the file name."""
    name = mesh_obj.name
    inv = pivot.inverted()
    file = name + ".fbx"
    with scratch(["Armature", name]) as make:
        arm = make("Armature", arm_obj.data, Matrix.Identity(4))
        _scaled(arm)
        sk = make(name, (data or {}).get(name, mesh_obj.data), inv @ pivot, parent=arm)
        attach_skin(sk, arm)
        drop, copy, orig = TEST_SKEL.get("drop_group"), None, sk.data
        keep = orig.name
        select_only([arm, sk])
        try:
            if drop:   # inside the try: whatever fails below, the real mesh gets its data and name back
                orig.name = keep + "~orig"
                copy = sk.data = orig.copy()   # the real mesh keeps its weights; the copy has its name in the file
                copy.name = keep
                if drop in sk.vertex_groups:
                    sk.vertex_groups.remove(sk.vertex_groups[drop])
            bpy.ops.export_scene.fbx(filepath=os.path.join(dir, file), **supported(bpy.ops.export_scene.fbx, SK_ARGS))
        finally:
            if copy is not None:
                sk.data = orig
                bpy.data.meshes.remove(copy)
            if drop:
                orig.name = keep
    return file


def export_animation(arm_obj, action, dir, file_name, frames, fps):
    """Write <dir>/<file_name>: the armature and the baked clip `action` over frames = [first, last] at fps (the armature
    shows its pose meanwhile: a rest pose would bake a flat clip)."""
    with scratch(["Armature"]) as make, posed(arm_obj):
        arm = make("Armature", arm_obj.data, Matrix.Identity(4))
        _scaled(arm)
        copy_rotation_modes(arm_obj, arm)
        compat.assign_action(arm, action)
        lim = TEST_SKEL.get("limit_lid_deg")
        if lim:
            c = arm.pose.bones["lid"].constraints.new("LIMIT_ROTATION")
            c.use_limit_x, c.min_x, c.max_x, c.owner_space = True, -math.radians(lim), 0.0, "LOCAL"
        select_only([arm])
        with clip_scene(bpy.context.scene, frames, fps):
            bpy.ops.export_scene.fbx(filepath=os.path.join(dir, file_name),
                                     **supported(bpy.ops.export_scene.fbx, AS_ARGS))
    return file_name


def export(mesh_obj, collision, sockets, dir, pivot=None, data=None):
    """Write <dir>/<mesh name>.fbx; pivot = the mesh's pivot world matrix (default: its object matrix); data: object
    name -> Mesh written instead of the object's own mesh (the reordered copies)."""
    name = mesh_obj.name
    inv = (pivot if pivot is not None else mesh_obj.matrix_world).inverted()
    path = os.path.join(dir, name + ".fbx")
    ucx = [collision_name(name, i, c.name) for i, c in enumerate(collision)]
    socket_names = [s.name for s in sockets]  # before scratch: it renames the holders of these names
    with scratch([name] + ucx + socket_names) as make:
        objs = [make(name, (data or {}).get(name, mesh_obj.data), inv @ (pivot if pivot is not None else mesh_obj.matrix_world))]
        for n, c in zip(ucx, collision):
            objs.append(make(n, c.data, inv @ c.matrix_world))
        for n, s in zip(socket_names, sockets):
            # child of the mesh node: Interchange attaches sockets to a mesh only through the hierarchy when the file
            # holds more than one mesh geometry (render mesh + UCX); it names the socket after the SOCKET_ prefix
            objs.append(make(n, None, inv @ s.matrix_world, parent=objs[0]))
        select_only(objs)
        args = dict(FBX_ARGS)
        if TEST_SCALE is not None:
            args["global_scale"] = TEST_SCALE
        bpy.ops.export_scene.fbx(filepath=path, **args)
    return [path]
