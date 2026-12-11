"""Engine adapters: write the export files for one engine from the merged meshes (spec section 17).

Shared helpers: a scratch scene area whose temporary objects carry the exact names the engine needs (objects that
hold those names meanwhile are renamed for the export and renamed back), and selection handling."""
import contextlib

import bpy

TMP = "~vbexp~"


@contextlib.contextmanager
def scratch(names):
    """Yield make(name, data, matrix, parent=None) creating temporary objects with exactly these names.
    Existing holders of the names step aside during the export; everything is restored afterwards."""
    moved = []
    for n in names:
        o = bpy.data.objects.get(n)
        if o is not None:
            o.name = TMP + n
            moved.append((o, n))
    coll = bpy.data.collections.new(TMP + "export")
    bpy.context.scene.collection.children.link(coll)
    made = []
    sel = [(o, o.select_get()) for o in bpy.context.view_layer.objects]
    active = bpy.context.view_layer.objects.active

    def make(name, data, matrix, parent=None):
        o = bpy.data.objects.new(name, data)
        coll.objects.link(o)
        if data is None:
            o.empty_display_size = 0.05
        if parent is not None:
            o.parent = parent
        o.matrix_world = matrix
        made.append(o)
        return o

    try:
        yield make
    finally:
        for o in made:
            bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.collections.remove(coll)
        for o, n in moved:
            o.name = n
        for o, s in sel:
            try:
                o.select_set(s)
            except (ReferenceError, RuntimeError):
                pass
        bpy.context.view_layer.objects.active = active


@contextlib.contextmanager
def clip_scene(scene, frames, fps):
    """Frame range, current frame and fps of `scene` set to a clip (frames = [first, last]); everything as it was on exit."""
    r = scene.render
    keep = (scene.frame_start, scene.frame_end, scene.frame_current, scene.frame_subframe, r.fps, r.fps_base)
    whole = int(round(fps))
    try:
        scene.frame_start, scene.frame_end = int(frames[0]), int(frames[1])
        scene.frame_current = int(frames[0])
        r.fps, r.fps_base = whole, (whole / fps if abs(fps - whole) > 1e-6 else 1.0)
        yield
    finally:
        r.fps, r.fps_base = keep[4], keep[5]
        scene.frame_start, scene.frame_end = keep[0], keep[1]
        scene.frame_set(keep[2], subframe=keep[3])


def supported(op, args):
    """args without the keys this Blender version's operator does not know (exporter arguments differ by version)."""
    known = set(op.get_rna_type().properties.keys())
    return {k: v for k, v in args.items() if k in known}


def attach_skin(obj, arm):
    """Scratch mesh object `obj` deformed by armature object `arm` (the armature modifier; the vertex groups and weights
    live in the mesh data, which the scratch object shares)."""
    mod = obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm


@contextlib.contextmanager
def rest_pose(arm_obj):
    """The armature shows its rest pose (pose_position REST) and the depsgraph knows: a skinned mesh measures as bound."""
    data = arm_obj.data
    old = data.pose_position
    data.pose_position = "REST"
    bpy.context.view_layer.update()
    try:
        yield
    finally:
        data.pose_position = old
        bpy.context.view_layer.update()


def copy_rotation_modes(src, dst):
    """The scratch armature's pose bones turn in the same rotation mode as the user's (the clips key rotation_euler; a
    pose bone in quaternion mode would ignore it and bake a flat clip)."""
    bpy.context.view_layer.update()  # a new armature object gets its pose with the next evaluation
    for pb in dst.pose.bones:
        pb.rotation_mode = src.pose.bones[pb.name].rotation_mode


@contextlib.contextmanager
def posed(arm_obj):
    """The armature shows its pose (pose_position POSE) again, e.g. inside rest_pose(): a clip is baked from the pose."""
    data = arm_obj.data
    old = data.pose_position
    data.pose_position = "POSE"
    bpy.context.view_layer.update()
    try:
        yield
    finally:
        data.pose_position = old
        bpy.context.view_layer.update()


def select_only(objs):
    vl = bpy.context.view_layer
    for o in vl.objects:
        if o.select_get():
            o.select_set(False)
    for o in objs:
        o.select_set(True)
    vl.objects.active = objs[0] if objs else None


def collision_name(mesh_name, i, src_name):
    """UCX_<mesh>_NN (the prefix of the authored collision body is kept: UCX, UBX, USP, UCP)."""
    prefix = src_name.split("_", 1)[0] if src_name[:3] in ("UCX", "UBX", "USP", "UCP") else "UCX"
    return f"{prefix}_{mesh_name}_{i:02d}"


from . import godot, unreal  # noqa: E402

ADAPTERS = {"unreal": unreal, "godot": godot}
VERSION = 3  # bump when an adapter's output changes (part of the export input key); 3: Unreal SK_/AS_ in centimetres
