"""freeze: the bake mesh per part = evaluated source (with hardsurface), stored triangulation.

Placement: scale and shear are applied to the mesh, location and rotation stay the object transform (rigid): the
part's own modifiers run in its local units (as the viewport shows them), the VibeBlend ones (VB_*) after the shape is
applied, so bevel widths and weighted normals are in metres whatever the object scale. So a
rigid group that moves (the lid opening) keeps identical mesh data: freeze keeps those bake meshes (their UVs
too) and only re-places them, and nothing downstream goes stale. These exact mesh data are baked and exported;
nobody welds vertices or changes normals afterwards."""
import bpy
from mathutils import Matrix

from .. import facets, ids, protect, realize, step, transfer
from ..step import Finding
from . import fmt_count


def _uv_edited(o):
    """True when a step's uv stamp on o no longer matches: islands placed by hand (or by other code)."""
    for e in protect.provenance(o).values():
        if "uv" in e["fp"] and protect.fingerprint(o, ("uv",))["uv"] != e["fp"]["uv"]:
            return True
    return False


def rigid_split(m):
    """matrix_world -> (rigid: location + rotation, shape: the rest, i.e. scale and shear) with rigid @ shape == m."""
    loc, rot, _scale = m.decompose()
    rigid = Matrix.Translation(loc) @ rot.to_matrix().to_4x4()
    return rigid, rigid.inverted() @ m


def _is_identity(m, tol=1e-6):
    return all(abs(m[i][j] - (1.0 if i == j else 0.0)) <= tol for i in range(4) for j in range(4))


def _tmp(p, label):
    t = p.copy()  # shares the mesh, copies the modifier stack
    for k in list(t.keys()):
        del t[k]
    t.name = f"~vbtmp~{label}_{p.name}"
    bpy.context.scene.collection.objects.link(t)
    return t


def _mesh_of(t):
    dg = bpy.context.evaluated_depsgraph_get()
    return bpy.data.meshes.new_from_object(t.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)


def evaluate(p, label, finish=None, drop_vb=False):
    """(mesh, rigid): p evaluated with its shape (scale, shear) in the mesh, to be placed at rigid.

    Modifiers before the first VibeBlend one (VB_*) run in p's local units, the rest after the shape is applied, so
    an object scale does not shrink a bevel width or bend weighted normals. Geometry-nodes instances and the
    collections instanced by empties below p are realized (realize.py) before finish. drop_vb: leave the VibeBlend
    modifiers out; finish(tmp): adds modifiers at the end (triangulation, highpoly's support bevel and subdivision)."""
    rigid, shape = rigid_split(p.matrix_world)
    mods = [m.name for m in p.modifiers]
    cut = next((i for i, n in enumerate(mods) if n.startswith("VB_")), len(mods))
    staged = cut < len(mods) or finish is not None
    first = None
    if staged and not _is_identity(shape):  # the part's own stack in local units, then the shape, then the rest
        t = _tmp(p, label + "1")
        try:
            for n in mods[cut:]:
                t.modifiers.remove(t.modifiers[n])
            realize.add(t)
            first = _mesh_of(t)
        finally:
            bpy.data.objects.remove(t, do_unlink=True)
        first.transform(shape)
        if shape.determinant() < 0:
            first.flip_normals()  # mirrored by negative scale: restore outward winding
    t = _tmp(p, label)
    coll_group = None
    try:
        if first is not None:
            t.data = first
            t.matrix_world = rigid
            for n in mods[:cut]:
                t.modifiers.remove(t.modifiers[n])
        if drop_vb:
            for m in list(t.modifiers):
                if m.name.startswith("VB_"):
                    t.modifiers.remove(m)
        realize.add(t)  # geometry-nodes instances (bolts on points) become part of the mesh
        coll_group = realize.add_collections(t, p)  # and so do collections instanced by empties below the part
        if finish is not None:
            finish(t)
        me = _mesh_of(t)
    finally:
        bpy.data.objects.remove(t, do_unlink=True)
        if coll_group is not None:
            bpy.data.node_groups.remove(coll_group)
        if first is not None:
            bpy.data.meshes.remove(first)
    if first is None and not _is_identity(shape):  # a rigid move leaves float noise (1e-7) in shape: skip it, or
        me.transform(shape)                        # the mesh differs from the one it re-places (Blender 4.2)
        if shape.determinant() < 0:
            me.flip_normals()
    return me, rigid


def _triangulate(t):
    tri = t.modifiers.new("VB_Triangulate", "TRIANGULATE")
    tri.quad_method, tri.ngon_method, tri.min_vertices = "BEAUTY", "BEAUTY", 4
    if hasattr(tri, "keep_custom_normals"):
        tri.keep_custom_normals = True


def _previous_of_part(ctx, part_uid):
    for info in ctx.rec.get("outputs", {}).values():
        o = ids.find(info["uid"])
        if o is not None and o.get("vb_part") == part_uid:
            return o
    return None


@step.register
class Freeze(step.Step):
    name = "freeze"
    adoptable = True
    version = 2  # 2: VibeBlend modifiers after the object scale (bevel and normals in metres)
    pipeline = True
    order = 50
    reads = ("geometry", "modifiers", "arrangement")
    creates = True
    after = ("plan", "hardsurface")

    def requires(self, a):  # a low reduced from the high replaces the source (lowpoly)
        from .lowpoly import reducing
        from .. import intake
        up = intake.upstream(self.after, a)
        return up + (("lowpoly",) if reducing(a) else ())

    def run(self, ctx):
        a = ctx.asset
        tris, n, kept, adopted = 0, 0, 0, 0
        lows = (((ctx.upstream("lowpoly") or {}).get("data") or {}).get("lows") or {}) if "lowpoly" in \
            self.requires(a) else {}
        named = set(ctx.force) if isinstance(ctx.force, (list, tuple, set)) else set()
        carry = ctx.call.get("uv") == "transfer"
        moved, fresh = [], []
        for p in a.parts:
            final = f"{a.part_name(p)}_bake"
            prev = ctx.previous(final) or _previous_of_part(ctx, ids.uid(p))  # found by part after a rename
            if ctx.is_adopted(final) and prev is not None:  # authored by hand: keep it, only re-place it
                prev.matrix_world = rigid_split(p.matrix_world)[0]
                ctx.output(final, ("geometry",))
                tris += len(prev.data.polygons)
                n += 1
                adopted += 1
                continue
            lo = lows.get(ids.uid(p)) or {}
            red = bpy.data.objects.get(lo["object"]) if lo.get("source") == "reduced" else None
            me, rigid = evaluate(red if red is not None else p, "freeze", finish=_triangulate)
            if (prev is not None and prev.name == final and prev.data is not None
                    and facets.geometry(prev.data) == facets.geometry(me)):
                bpy.data.meshes.remove(me)  # same mesh (a rigid move): keep it with its UVs, only re-place it
                prev.matrix_world = rigid
                me = prev.data
                kept += 1
            else:
                o = ctx.txn.new_object(final, me, working=True)
                o["vb_part"] = ids.uid(p)
                o.matrix_world = rigid
                if carry and prev is not None and prev.data.uv_layers.get("UVMap") and final not in named:
                    res = transfer.uvs(prev, o, "UVMap")
                    if not res["ambiguous"]:
                        moved.append(final)
                    elif _uv_edited(prev) or step.adopted_by(ctx.asset, prev, skip=ctx.key):  # hand work: stop
                        raise step.txn.TxnFailed(
                            f"conflict: uv transfer {final}: {len(res['ambiguous'])} faces without a unique match "
                            f"({res['why']}); force=['{final}'] re-unwraps")
                    else:
                        fresh.append(final)  # automatic UVs only: unwrap makes new ones
                ctx.txn.replace(prev, o)
            ctx.output(final, ("geometry",))
            tris += len(me.polygons)
            n += 1
        if moved:
            ctx.data["uv_transfer"] = moved
        notes = [s for s in (f"{kept} re-placed" if kept else "", f"{adopted} adopted" if adopted else "",
                             f"uv transferred: {', '.join(moved)}" if moved else "",
                             f"re-unwrap: {', '.join(fresh)}" if fresh else "") if s]
        return f"{n} bake meshes, {fmt_count(tris)} tris" + (f" ({', '.join(notes)})" if notes else "")

    def verify(self, ctx):
        out = []
        for final, o in ctx.txn.staged.items():
            polys = o.data.polygons
            if not polys:
                out.append(Finding("freeze_empty", "error", final, "bake mesh has no faces", None))
            elif any(len(p.vertices) != 3 for p in polys):
                out.append(Finding("freeze_ngon", "error", final, "bake mesh is not fully triangulated", None))
        return out
