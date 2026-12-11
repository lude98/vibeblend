"""Unreal: one base FBX per export mesh (SM_X.fbx) with exactly one render mesh, its own UCX_SM_X_NN collision and
SOCKET_<Name> empties, all relative to the mesh's pivot (the mesh sits at the FBX origin: Unreal bakes node
transforms into the vertices). Textures lie next to the FBX files; the step adds T_X_Normal_DX.png once."""
import math
import os

import bpy
from mathutils import Matrix

from ... import compat
from . import attach_skin, clip_scene, collision_name, copy_rotation_modes, scratch, select_only, supported

TEST_SCALE = None  # test hook: a wrong global scale must be caught by the reimport check

FBX_ARGS = dict(use_selection=True, apply_unit_scale=True, apply_scale_options="FBX_SCALE_NONE",
                mesh_smooth_type="FACE", use_tspace=True, use_mesh_modifiers=False, add_leaf_bones=False,
                bake_anim=False, object_types={"MESH", "EMPTY"}, path_mode="COPY", embed_textures=False)

# jointed props: SK_<Asset>.fbx (armature + skinned mesh, rest pose) and one AS_<Asset>_<Clip>.fbx per clip. The scratch
# armature is called "Armature" (an FBX armature node of another name would become an extra root bone in Unreal);
# sockets stay in the manifest (empty nodes below bones would become bones).
# Both files are written in centimetres, Unreal's unit: unit scale 1, every node scale 1, the bones' rest positions,
# the skin and the clip's location keys scaled by CM on scratch copies. A file in metres (unit scale 100) is
# converted on import with a scale on its top node: Interchange keeps that as a scale of 100 on the skeleton's root
# bone with the bone translations in metres, and an animation-only import reads the root's track relative to that
# node, so the clip drops the factor and moves the bones by metres read as centimetres (measured in UE 5.9: lid
# reference pose 30 cm from the root, the clip's 0.3 cm). No exporter setting puts the factor into the bones: every
# scale option leaves it on the file's unit or the top node's scale. apply_unit_scale=False takes Blender units as
# metres whatever the scene's unit settings say (VibeBlend's convention), global_scale undoes the exporter's own
# metre -> centimetre factor of 100, so the file states centimetres (0.99999998: the operator keeps global_scale in
# single precision).
CM = 100.0
SK_ARGS = dict(FBX_ARGS, object_types={"ARMATURE", "MESH"}, use_armature_deform_only=True, add_leaf_bones=False,
               apply_unit_scale=False, global_scale=1.0 / CM, apply_scale_options="FBX_SCALE_ALL",
               armature_nodetype="NULL", bake_anim=False)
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


def _cm_bones(arm_obj, pose_position):
    """A copy of arm_obj's armature data with the bones' rest positions in centimetres; it shows `pose_position`
    (the copy, not the user's armature, is what the scratch object deforms and bakes with)."""
    bones = arm_obj.data.copy()
    bones.transform(Matrix.Scale(CM, 4))
    bones.pose_position = pose_position
    return bones


def _cm_action(action):
    """A copy of the clip with its location keys in centimetres (a bone's location is in its rest frame, which the
    scaled rest made 100 times larger; rotations and scales need nothing)."""
    act = action.copy()
    for fc in compat.action_fcurves(act):
        if fc.data_path.endswith("location"):   # pose.bones["x"].location, the object's location, delta_location
            for k in fc.keyframe_points:
                k.co[1] *= CM
                k.handle_left[1] *= CM
                k.handle_right[1] *= CM
    return act


def export_skeletal(mesh_obj, arm_obj, dir, pivot, data=None):
    """Write <dir>/<mesh name>.fbx in centimetres: the rest-pose armature (bones of arm_obj's data) and the skinned
    mesh, both in the mesh's pivot frame. Returns the file name."""
    name = mesh_obj.name
    inv = pivot.inverted()
    file = name + ".fbx"
    orig = (data or {}).get(name, mesh_obj.data)
    keep = orig.name
    bones, me = _cm_bones(arm_obj, "REST"), None
    try:   # whatever fails below, the real mesh gets its name back and the copies go
        orig.name = keep + "~orig"
        me = orig.copy()   # the real mesh keeps its size and weights; the copy has its name in the file
        me.name = keep
        me.transform(Matrix.Scale(CM, 4), shape_keys=True)
        with scratch(["Armature", name]) as make:
            arm = make("Armature", bones, Matrix.Identity(4))
            _scaled(arm)
            sk = make(name, me, inv @ pivot, parent=arm)
            attach_skin(sk, arm)
            drop = TEST_SKEL.get("drop_group")
            if drop and drop in sk.vertex_groups:
                sk.vertex_groups.remove(sk.vertex_groups[drop])
            select_only([arm, sk])
            bpy.ops.export_scene.fbx(filepath=os.path.join(dir, file), **supported(bpy.ops.export_scene.fbx, SK_ARGS))
    finally:
        if me is not None:
            bpy.data.meshes.remove(me)
        orig.name = keep
        bpy.data.armatures.remove(bones)
    return file


def export_animation(arm_obj, action, dir, file_name, frames, fps):
    """Write <dir>/<file_name> in centimetres: the armature and the baked clip `action` over frames = [first, last] at
    fps (the scratch armature shows its pose: a rest pose would bake a flat clip)."""
    bones, act = _cm_bones(arm_obj, "POSE"), _cm_action(action)
    try:
        with scratch(["Armature"]) as make:
            arm = make("Armature", bones, Matrix.Identity(4))
            _scaled(arm)
            copy_rotation_modes(arm_obj, arm)
            compat.assign_action(arm, act)
            lim = TEST_SKEL.get("limit_lid_deg")
            if lim:
                c = arm.pose.bones["lid"].constraints.new("LIMIT_ROTATION")
                c.use_limit_x, c.min_x, c.max_x, c.owner_space = True, -math.radians(lim), 0.0, "LOCAL"
            select_only([arm])
            with clip_scene(bpy.context.scene, frames, fps):
                bpy.ops.export_scene.fbx(filepath=os.path.join(dir, file_name),
                                         **supported(bpy.ops.export_scene.fbx, AS_ARGS))
    finally:
        bpy.data.actions.remove(act)
        bpy.data.armatures.remove(bones)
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
