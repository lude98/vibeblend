"""rig (jointed props, 13.1): SKEL_<Asset>, an armature with one bone per rigid group of the user, never auto-rigged.

The root group becomes the bone params['root'] (identity at the pivot of SK_<Asset>), every joint group a bone named
like the group at the joint's pivot (an empty, or origin/base/center of the group), parented to the bone of the
joint's parent group. The object sits at the pivot, so bone matrices are relative to it. Poses are no edit (the
armature facet covers the rest bones only); a re-run keeps the active action of the previous SKEL_<Asset>."""
import contextlib
import json

import bpy
from mathutils import Matrix

from ... import compat
from .. import facets, ids, step
from ..txn import TxnFailed
from .pivot import compute, matrix as pivot_matrix

BONE_LEN = 0.1


@contextlib.contextmanager
def _keep_context():
    """Active object and selection as they were (the edit-mode round trip needs its own active object)."""
    vl = bpy.context.view_layer
    active = vl.objects.active
    selected = [o for o in vl.objects if o.select_get(view_layer=vl)]
    try:
        yield
    finally:
        for o in vl.objects:
            o.select_set(o in selected, view_layer=vl)
        vl.objects.active = active


def build_armature(name, bones):
    """New armature data `name` from bones = {name: {"parent": str | None, "matrix": Matrix}} (matrices in armature
    space); a temporary object goes through edit mode, then everything is put back as it was."""
    if bpy.context.mode != "OBJECT":
        raise TxnFailed(f"rig needs object mode (now {bpy.context.mode})")
    arm = bpy.data.armatures.new(name)
    tmp = bpy.data.objects.new("~vbtmp~rig", arm)
    bpy.context.scene.collection.objects.link(tmp)
    try:
        with _keep_context():
            vl = bpy.context.view_layer
            vl.objects.active = tmp
            with bpy.context.temp_override(active_object=tmp, object=tmp, selected_objects=[tmp]):
                bpy.ops.object.mode_set(mode="EDIT")
                try:
                    for n, rec in bones.items():
                        eb = arm.edit_bones.new(n)
                        eb.head, eb.tail = (0.0, 0.0, 0.0), (0.0, BONE_LEN, 0.0)
                        eb.matrix = rec["matrix"]
                        eb.length = BONE_LEN
                        eb.use_connect = False
                        eb.use_deform = True
                    for n, rec in bones.items():
                        if rec["parent"] is not None:
                            arm.edit_bones[n].parent = arm.edit_bones[rec["parent"]]
                finally:
                    bpy.ops.object.mode_set(mode="OBJECT")
    except BaseException:
        bpy.data.objects.remove(tmp)
        bpy.data.armatures.remove(arm)
        raise
    bpy.data.objects.remove(tmp)
    return arm


def _flat(m):
    return [round(v, 5) + 0.0 for row in m for v in row]


def _order(root, joints):
    """Groups parents first: the root group, then joints in spec order as soon as their parent is placed."""
    out, todo = [root], list(joints)
    while todo:
        nxt = [g for g in todo if joints[g]["parent"] in out]
        if not nxt:
            raise TxnFailed("jointed: joints do not lead to the root group: " + ", ".join(todo))
        out += nxt
        todo = [g for g in todo if g not in nxt]
    return out


@step.register
class Rig(step.Step):
    name = "rig"
    version = 1
    params = {"mode": "rigid", "root": "root"}
    reads = ("shape", "arrangement", "config")
    pipeline = True
    order = 82
    after = ("plan", "pivot")
    creates = True
    asset_kinds = ("jointed",)

    def applies(self, a):
        return a.kind in self.asset_kinds

    def input_key(self, ctx):
        plan = (ctx.upstream("plan") or {}).get("data", {})
        names = sorted({j["pivot"] for j in plan.get("joints", {}).values()
                        if j["pivot"] not in ("origin", "base", "center")})
        objs = [bpy.data.objects.get(n) for n in names]
        return facets.combine(step.default_input_key(ctx), facets.arrangement([o for o in objs if o is not None]),
                              json.dumps(names))

    def run(self, ctx):
        a = ctx.asset
        mode, root = ctx.params["mode"], ctx.params["root"]
        if mode != "rigid":
            raise TxnFailed(f"mode={mode!r}: only 'rigid' (mode='authored' arrives in 13.2)")
        plan = ctx.upstream("plan")["data"]
        joints, root_group = plan.get("joints") or {}, plan.get("root_group")
        mesh = next(iter(plan["meshes"]), None)
        if mesh is None or root_group is None:
            raise TxnFailed("rig needs a plan with one skeletal mesh and one root group (vb.plan)")
        if not isinstance(root, str) or not root or root in joints:
            raise TxnFailed(f"root bone name {root!r} must be a name no joint group uses")
        P = pivot_matrix(a, mesh)
        if P is None:
            raise TxnFailed("rig needs the pivot step (vb.pivot)")
        Pi = P.inverted()
        bone_of = {root_group: root, **{g: g for g in joints}}
        bones, data_bones = {}, {}
        for g in _order(root_group, joints):
            parts = [p for p in (ids.find(u) for u in plan["groups"][g]) if p is not None]
            if not parts:
                raise TxnFailed(f"rigid group {g} has no parts")
            if g == root_group:
                M, parent = Matrix.Identity(4), None
            else:
                M, parent = Pi @ compute(joints[g]["pivot"], parts), bone_of[joints[g]["parent"]]
            bones[bone_of[g]] = {"parent": parent, "matrix": M}
        name = f"SKEL_{a.name}"
        arm = build_armature(name, bones)
        o = ctx.txn.new_object(name, arm, working=False)
        o.matrix_world = P
        for g, b in zip(_order(root_group, joints), bones):
            m = arm.bones[b].matrix_local
            data_bones[b] = {"parent": bones[b]["parent"], "group": g, "rest": _flat(m)}
        old = ctx.previous(name)
        ad = old.animation_data if old is not None else None
        if ad is not None and ad.action is not None:  # the user animated it: the new rig keeps the action
            compat.assign_action(o, ad.action, getattr(ad, "action_slot", None))
        ctx.txn.replace(old, o)
        ctx.output(name, ("armature", "arrangement"))
        ctx.data.update({
            "mesh": mesh, "armature": name, "root": root, "bones": data_bones,
            "joints": {g: {"axis": j["axis"], "limits": list(j["limits"])} for g, j in joints.items()},
            "sockets": self._sockets(plan, mesh, bone_of)})
        return f"{len(bones)} bones ({', '.join(bones)}), rigid weights"

    def after_commit(self, ctx):
        """The published object has its pose now: Euler XYZ, no moving, rotation only about the joint axis."""
        o = bpy.data.objects.get(ctx.data["armature"])
        axes = {g: j["axis"] for g, j in ctx.data["joints"].items()}  # a joint's bone is named like its group
        if o.pose is None:  # a new armature object gets its pose with the next depsgraph evaluation
            bpy.context.view_layer.update()
        if o.pose is None:  # not in the view layer (its collection is hidden or excluded): no pose to lock
            raise RuntimeError(f"{o.name} has no pose (is its collection excluded or hidden in the view layer?)")
        for pb in o.pose.bones:
            pb.rotation_mode = "XYZ"
            pb.lock_location = (True, True, True)
            ax = axes.get(pb.name)
            if ax is not None:
                pb.lock_rotation = tuple(i != "xyz".index(ax) for i in range(3))

    @staticmethod
    def _sockets(plan, mesh, bone_of):
        """Socket name -> bone of the rigid group of the part it hangs under (root bone when under none)."""
        group_of = {u: r["group"] for u, r in plan["parts"].items()}
        out = {}
        for u in plan["meshes"][mesh].get("sockets", []):
            s = ids.find(u)
            if s is None:
                continue
            p, g = s.parent, None
            while p is not None and g is None:
                g = group_of.get(ids.uid(p, create=False))
                p = p.parent
            out[s.name] = bone_of.get(g, bone_of[plan["root_group"]])
        return out
