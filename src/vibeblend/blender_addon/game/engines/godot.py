"""Godot: one GLB per asset (y-up, textures embedded, tangents, OpenGL normal map). Each export mesh sits at its pivot
(assembled as in the scene); its collision bodies are children named <UCX_…>-convcolonly (convex; box/sphere/
capsule bodies -colonly), its sockets child empties SOCKET_<Name> (the post-import script of stage 1b turns
them into markers)."""
import json
import struct

import bpy
from mathutils import Matrix

from . import attach_skin, clip_scene, collision_name, copy_rotation_modes, posed, scratch, select_only, supported

GLTF_ARGS = dict(export_format="GLB", use_selection=True, export_yup=True, export_tangents=True,
                 export_normals=True, export_texcoords=True, export_materials="EXPORT", export_apply=False)
# jointed props: skin and the clips as animations (the armature is called "Armature", as in the Unreal adapter)
RIG_ARGS = dict(export_skins=True, export_def_bones=True, export_influence_nb=4, export_animations=True,
                export_animation_mode="ACTIONS", export_anim_single_armature=False, export_anim_slide_to_zero=True,
                export_force_sampling=True, export_optimize_animation_size=False, export_reset_pose_bones=True,
                export_rest_position_armature=True)
TEST_SKEL = {}  # test hook: {"drop_group": bone} deletes that vertex group on the scratch copy of the mesh


def _suffix(name):
    """Godot import hint for a collision body by its export name: UCX (convex) -convcolonly, else -colonly."""
    return "-convcolonly" if name.startswith("UCX") else "-colonly"


def _nla_clips(arm, actions):
    """One NLA track per action with a strip at the action's start (the glTF exporter writes each as an animation);
    no active action."""
    ad = arm.animation_data_create()
    ad.action = None
    for act in actions:
        track = ad.nla_tracks.new()
        track.name = act.name
        strip = track.strips.new(act.name, int(round(act.frame_range[0])), act)
        if getattr(strip, "action_slot", False) is None:  # 4.4+: the strip may come without its slot
            slot = next((x for x in act.slots if x.target_id_type == "OBJECT"), None)
            if slot is not None:
                strip.action_slot = slot


def export(meshes, collision, sockets, path, pivots=None, lods=None, data=None, rig=None):
    """meshes: export mesh objects; collision/sockets: {mesh name: [objects]}; pivots: {mesh name: world matrix};
    lods: {mesh name: [(object, switch distance m)]}. LOD levels are siblings <mesh>_LOD<n> in place; their visibility
    ranges travel as node extras vb_lod_begin / vb_lod_end (the post-import script applies them). data: object name ->
    Mesh written instead of the object's own mesh (the reordered copies). rig (jointed props, one mesh): {"armature":
    object, "actions": [Action], "socket_bones": {socket name: bone}, optional "frames": [first, last] and "fps" of the
    first clip}: the mesh is skinned to a scratch armature (both at the origin, in the mesh's pivot frame), every action becomes an animation, each socket
    hangs on its bone (its world matrix unchanged)."""
    pivots, lods, data = pivots or {}, lods or {}, data or {}
    plan = []  # names fixed before scratch: it renames the current holders of these names (the sources too)
    for m in meshes:
        cols = [(n + _suffix(n), c) for n, c in ((collision_name(m.name, i, c.name), c)
                                                  for i, c in enumerate(collision.get(m.name, [])))]
        socks = [(s.name, s) for s in sockets.get(m.name, [])]
        plan.append((m.name, m, cols, socks, [(o.name, o, d) for o, d in lods.get(m.name, [])]))
    names = [n for mn, _m, cols, socks, levels in plan
             for n in [mn] + [c[0] for c in cols] + [s[0] for s in socks] + [x[0] for x in levels]]
    extras = any(levels for *_rest, levels in plan)
    if rig is not None:
        names.append("Armature")
    copy = None
    try:
        with scratch(names) as make:
            objs = []
            arm = None
            if rig is not None:
                m0 = plan[0][1]
                inv = pivots.get(plan[0][0], m0.matrix_world).inverted()  # written in the mesh's pivot frame
                arm = make("Armature", rig["armature"].data, Matrix.Identity(4))
                copy_rotation_modes(rig["armature"], arm)
                _nla_clips(arm, rig["actions"])
                objs.append(arm)
                bpy.context.view_layer.update()  # the pose the bone-parented sockets are measured against
            for mn, m, cols, socks, levels in plan:
                root = make(mn, data.get(mn, m.data), Matrix.Identity(4) if arm else pivots.get(mn, m.matrix_world),
                            parent=arm)
                if arm is not None:
                    drop = TEST_SKEL.get("drop_group")
                    if drop:  # the copy keeps the real mesh's weights
                        copy = root.data = root.data.copy()
                    attach_skin(root, arm)
                    if drop and drop in root.vertex_groups:
                        root.vertex_groups.remove(root.vertex_groups[drop])
                objs.append(root)
                dists = [d for _n, _o, d in levels]
                if levels:
                    root["vb_lod_end"] = dists[0]
                for i, (n, o, d) in enumerate(levels):
                    lo = make(n, data.get(n, o.data), o.matrix_world)
                    lo["vb_lod_begin"], lo["vb_lod_end"] = d, dists[i + 1] if i + 1 < len(dists) else 0.0
                    objs.append(lo)
                for n, c in cols:
                    objs.append(make(n, c.data, c.matrix_world, root))
                for n, s in socks:
                    if arm is None:
                        objs.append(make(n, None, s.matrix_world, root))
                        continue
                    o = make(n, None, inv @ s.matrix_world, arm)
                    o.parent_type, o.parent_bone = "BONE", rig["socket_bones"][n]
                    o.matrix_world = inv @ s.matrix_world
                    objs.append(o)
            select_only(objs)
            args = dict(GLTF_ARGS, export_extras=extras)
            if rig is None:
                bpy.ops.export_scene.gltf(filepath=path, **args)
            else:
                first = rig["actions"][0].frame_range if rig["actions"] else (1, 1)
                sc = bpy.context.scene
                # animated from the pose; the bind pose is the exporter's export_rest_position_armature
                with posed(rig["armature"]), clip_scene(sc, rig.get("frames") or [first[0], first[1]],
                                                        rig.get("fps") or sc.render.fps / sc.render.fps_base):
                    bpy.ops.export_scene.gltf(filepath=path, **supported(bpy.ops.export_scene.gltf, dict(args, **RIG_ARGS)))
    finally:
        if copy is not None:
            bpy.data.meshes.remove(copy)
    return [path]


def alpha_modes(glb_path):
    """{material name: [alphaMode, alphaCutoff or None]} of a GLB file (header and JSON chunk, stdlib only);
    alphaMode defaults to OPAQUE, the cutoff is None where the material has no alphaCutoff."""
    with open(glb_path, "rb") as f:
        magic, _ver, _size = struct.unpack("<4sII", f.read(12))
        if magic != b"glTF":
            raise ValueError(f"{glb_path} is not a GLB file")
        length, kind = struct.unpack("<II", f.read(8))
        if kind != 0x4E4F534A:  # 'JSON'
            raise ValueError(f"{glb_path}: the first chunk is not JSON")
        doc = json.loads(f.read(length).decode("utf-8"))
    return {m.get("name", ""): [m.get("alphaMode", "OPAQUE"), m.get("alphaCutoff")] for m in doc.get("materials", [])}
