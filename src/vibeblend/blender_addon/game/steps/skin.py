"""skin (jointed props, 13.1, mode 'rigid'): every part of SK_<Asset> is weighted 1.0 to the bone of its rigid group.

merge records the vertex range of each part (data['ranges']); the plan says which group a part belongs to and the
rig step which bone a group became. The mesh is changed in place: vertex groups named like the bones and the
modifier VB_Armature (SKEL_<Asset>). The weights are the facet 'weights'; vertex groups lie outside the geometry
facet, so merge stays done."""
import bpy

from .. import step
from ..txn import TxnFailed

TEST_FAIL = False  # tests: fail after the weights are written, to see the rollback bring the old ones back


@step.register
class Skin(step.Step):
    name = "skin"
    version = 1
    params = {"mode": "rigid", "max_influences": 4, "smooth": 1}
    pipeline = True
    order = 83
    after = ("merge", "rig")
    asset_kinds = ("jointed",)

    def applies(self, a):
        return a.kind in self.asset_kinds

    def run(self, ctx):
        a, p = ctx.asset, ctx.params
        if p["mode"] != "rigid":
            raise TxnFailed(f"mode={p['mode']!r}: only 'rigid' (mode='authored'|'transfer' arrives in 13.2)")
        mi = p["max_influences"]
        if not isinstance(mi, int) or isinstance(mi, bool) or not 1 <= mi <= 8:
            raise TxnFailed(f"max_influences {mi!r} must be 1..8")
        plan, rig = ctx.upstream("plan")["data"], ctx.upstream("rig")["data"]
        mesh = rig["mesh"]
        ranges = (ctx.upstream("merge")["data"].get("ranges") or {}).get(mesh)
        o = bpy.data.objects.get(mesh)
        arm = bpy.data.objects.get(rig["armature"])
        if ranges is None or o is None or arm is None:
            raise TxnFailed(f"skin needs {mesh} (vb.merge) and {rig['armature']} (vb.rig)")
        bone_of = {b["group"]: n for n, b in rig["bones"].items()}
        want, n = [], len(o.data.vertices)
        for uid, start, count in ranges:
            bone = bone_of.get(plan["parts"][uid]["group"])
            if bone is None:
                raise TxnFailed(f"part {uid} is in group {plan['parts'][uid]['group']!r}, which has no bone")
            want.append((bone, start, count))
        if sum(c for _b, _s, c in want) != n:
            raise TxnFailed(f"{mesh} has {n} vertices, the merge ranges cover {sum(c for _b, _s, c in want)}")
        ctx.txn.backup_weights(o)
        ctx.txn.backup_modifiers(o)
        o.vertex_groups.clear()
        counts = {name: 0 for name in rig["bones"]}
        for bone, start, count in want:
            vg = o.vertex_groups.get(bone) or o.vertex_groups.new(name=bone)
            vg.add(list(range(start, start + count)), 1.0, "REPLACE")
            counts[bone] += count
        mod = next((m for m in o.modifiers if m.type == "ARMATURE" and m.name == "VB_Armature"), None)
        if mod is None:
            mod = o.modifiers.new("VB_Armature", "ARMATURE")
        mod.object = arm
        if TEST_FAIL:
            raise TxnFailed("test")
        ctx.output(mesh, ("weights",))
        ctx.data.update({"bones": counts, "max_influences": 1, "unweighted": 0})
        return f"{len(counts)} bones, 1 influence per vertex, 0 unweighted"
