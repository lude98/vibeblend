"""hardsurface: per part workflow, as modifiers on the source.

midpoly: smooth (no sharp edges) + size-dependent bevel (segments from the silhouette error unless given) + weighted
normals with face strength (the bevel marks its own faces weaker than the original ones, so the flat faces keep
exactly flat normals however wide the chamfer is; only the chamfer shades round). bevelbake / highlow: smooth by
angle only (the rounding comes from a baked normal map; bevelbake records its radius for the stage-3 bake). The
source mesh itself is never touched; the modifiers are owned by this step (hand-edited values are adopted; ones a
workflow no longer needs are removed, rollback brings them back)."""
import json
import math

import numpy as np

import bpy

from .. import ids, profile, protect, realize, step
from ..step import Finding

EXPECTED = {"midpoly": ["BEVEL", "NODES", "WEIGHTED_NORMAL"], "bevelbake": ["NODES"], "highlow": ["NODES"]}
# modifier settings the step sets and marks; a hand edit of one is adopted and kept (width and segments are params)
BEVEL_OWN = ("limit_method", "angle_limit", "harden_normals", "face_strength_mode")
NORMALS_OWN = ("keep_sharp", "mode", "weight", "use_face_influence")

SMOOTH_GROUP = "VB_SmoothByAngle"


def smooth_group(angle_deg=30.0):
    """Geometry-nodes group: faces smooth, edges sharper than the angle stay sharp (smooth by angle without assets).
    One group per angle with the value inside: modifier inputs cannot be set uniformly across Blender 4.2-5.3."""
    name = f"{SMOOTH_GROUP}_{angle_deg:g}"
    ng = bpy.data.node_groups.get(name)
    if ng is not None and ng.get("vb_version") == 1:
        return ng
    if ng is not None:
        ng.name = name + "_old"
    ng = bpy.data.node_groups.new(name, "GeometryNodeTree")
    ng["vb_version"] = 1
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n = ng.nodes
    gi, go = n.new("NodeGroupInput"), n.new("NodeGroupOutput")
    faces = n.new("GeometryNodeSetShadeSmooth")
    faces.domain = "FACE"
    edges = n.new("GeometryNodeSetShadeSmooth")
    edges.domain = "EDGE"
    angle = n.new("GeometryNodeInputMeshEdgeAngle")
    cmp = n.new("FunctionNodeCompare")
    cmp.data_type, cmp.operation = "FLOAT", "LESS_EQUAL"
    cmp.inputs[1].default_value = math.radians(angle_deg)
    l = ng.links
    l.new(gi.outputs["Geometry"], faces.inputs["Geometry"])
    faces.inputs["Shade Smooth"].default_value = True
    l.new(faces.outputs["Geometry"], edges.inputs["Geometry"])
    l.new(angle.outputs["Unsigned Angle"], cmp.inputs[0])
    l.new(cmp.outputs["Result"], edges.inputs["Shade Smooth"])
    l.new(edges.outputs["Geometry"], go.inputs["Geometry"])
    return ng


EDGE_PX = 4.0       # a chamfer this many px wide at the design camera catches a readable highlight
EDGE_FRAC = 0.015   # ... or this share of the part's middle bounding-box edge (a manufactured radius), if larger
EDGE_THIN = 0.3     # never more than this share of the part's thinnest edge (thin plates keep their faces)
#                     ... nor of its shortest sharp edge between two corners (a plate joined to thicker parts)
EDGE_ANGLE = 30.0   # an edge is sharp above this angle (the step's default bevel limit)
EDGE_MM = (1.0, 25.0)


def corner_edge(obj, angle=EDGE_ANGLE):
    """Length in m of obj's shortest sharp edge (faces meet at more than angle degrees) that joins two corners
    (vertices on three or more sharp edges), inf without one. Chamfers from both ends meet on such an edge: wider
    than half of it they collapse it into faces of no area. Smooth cylinders have no corners on their rims."""
    me = obj.data
    nv, ne, nl, npl = len(me.vertices), len(me.edges), len(me.loops), len(me.polygons)
    if not ne or not npl:
        return math.inf
    sc = np.array(obj.scale, dtype=np.float64)
    co = np.empty(nv * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3) * sc
    ev = np.empty(ne * 2, dtype=np.int64)
    me.edges.foreach_get("vertices", ev)
    ev = ev.reshape(-1, 2)
    le = np.empty(nl, dtype=np.int64)
    me.loops.foreach_get("edge_index", le)
    lt = np.empty(npl, dtype=np.int64)
    me.polygons.foreach_get("loop_total", lt)
    pn = np.empty(npl * 3, dtype=np.float64)
    me.polygons.foreach_get("normal", pn)
    pn = pn.reshape(-1, 3) / sc  # normals under a non-uniform object scale
    pn /= np.maximum(np.linalg.norm(pn, axis=1, keepdims=True), 1e-12)
    lp = np.repeat(np.arange(npl), lt)  # the face of each corner (corners are stored face by face)
    cnt = np.bincount(le, minlength=ne)
    order = np.argsort(le, kind="stable")
    first = np.concatenate(([0], np.cumsum(cnt)[:-1]))
    two = np.flatnonzero(cnt == 2)  # boundary and non-manifold edges are not bevelled by angle
    sharp = np.zeros(ne, dtype=bool)
    sharp[two] = np.einsum("ij,ij->i", pn[lp[order[first[two]]]], pn[lp[order[first[two] + 1]]]) \
        < math.cos(math.radians(angle))
    corner = np.bincount(ev[sharp].ravel(), minlength=nv) >= 3
    cand = sharp & corner[ev[:, 0]] & corner[ev[:, 1]]
    if not cand.any():
        return math.inf
    return float(np.linalg.norm(co[ev[cand, 0]] - co[ev[cand, 1]], axis=1).min())


def size_rule(obj, cfg=None):
    """Chamfer width in m: the larger of EDGE_FRAC of the middle bounding-box edge and EDGE_PX at the design camera
    of cfg (an asset config; without one only the size counts), at most EDGE_THIN of the thinnest edge and of the
    shortest sharp edge between two corners (corner_edge: a 6 mm plate joined to a thicker lever), 1..25 mm.
    A 0.46 x 0.22 x 0.18 m box at the first-person camera (1024 px/m): 3.9 mm; razor-thin edges read as CG."""
    co = np.empty(len(obj.data.vertices) * 3, dtype=np.float64)
    obj.data.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3) * np.array(obj.scale)
    dims = np.sort(co.max(axis=0) - co.min(axis=0)) if len(co) else np.zeros(3)
    w = EDGE_FRAC * float(dims[1])
    if cfg is not None:
        try:
            w = max(w, EDGE_PX / profile.px_per_m(profile.camera(cfg)))
        except ValueError:  # a broken camera setting is reported by the steps that read it
            pass
    lo, hi = EDGE_MM[0] / 1000.0, EDGE_MM[1] / 1000.0
    thin = EDGE_THIN * min(float(dims[0]), corner_edge(obj))
    return float(max(min(w, thin, hi), min(lo, thin)))


def _move_to_end(obj, mods):
    for m in mods:
        i = list(obj.modifiers).index(m)
        last = len(obj.modifiers) - 1
        if i != last:
            obj.modifiers.move(i, last)


def _tris(obj, dg):
    """Triangles of obj as evaluated, its geometry-nodes instances and instanced collections included."""
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    me.calc_loop_triangles()
    n = len(me.loop_triangles)
    ev.to_mesh_clear()
    return n + realize.tris(obj, dg) + realize.collection_tris(obj, dg)


@step.register
class Hardsurface(step.Step):
    name = "hardsurface"
    version = 6  # 4: chamfer width readable at the design camera (size_rule v2); 5: weighted normals by face strength
    #             6: chamfers no wider than 0.3 of the shortest edge between corners (size_rule v3)
    pipeline = True
    order = 20
    reads = ("shape", "modifiers")  # seams cannot change bevel or smoothing
    writes = ("modifiers",)
    after = ("plan",)  # on intake assets it still runs (VB_Smooth on the import); its angle edits stale clean..freeze
    params = {"segments": None, "angle": 30.0, "width": None, "radius": None}

    def input_key(self, ctx):
        cfg = ctx.asset.config
        try:  # automatic segments follow the design camera and the platform's silhouette error
            sil = [round(profile.px_per_m(profile.camera(cfg)), 3), profile.silhouette_px(cfg)]
        except ValueError as e:
            sil = [str(e)]
        return step.facets.combine(step.default_input_key(ctx), json.dumps(sil))

    def run(self, ctx):
        plan = ctx.upstream("plan")["data"]
        cfg = ctx.asset.config
        done, widths, segs, before = [], [], [], 0
        other = {"bevelbake": [], "highlow": []}
        n = 0
        for p in ctx.asset.parts:
            u = ids.uid(p)
            wf = plan["parts"].get(u, {}).get("workflow")
            if wf not in EXPECTED:
                continue
            n += 1
            prm = ctx.params_for(p)
            sm = ctx.own_modifier(p, "VB_Smooth", "NODES")
            # midpoly: no sharp marks at all; the bevel takes every edge above the angle and a mark before it would
            # move to the bevel borders and show as a shading step there. The others: smooth by angle
            sm.node_group = smooth_group(180.0 if wf == "midpoly" else prm["angle"])
            keep = [sm]
            if wf == "midpoly":
                w = prm["width"] if prm["width"] is not None else size_rule(p, cfg)
                before += sum(len(poly.vertices) - 2 for poly in p.data.polygons)
                bv = ctx.own_modifier(p, "VB_Bevel", "BEVEL")
                bv.width = w
                bv.segments = (prm["segments"] if prm["segments"] is not None
                               else profile.segments_for(w, math.pi / 2, cfg))
                bv.limit_method = "ANGLE"
                bv.angle_limit = math.radians(prm["angle"])
                # weighted normals keep the flat faces flat; harden normals would mark the bevel borders sharp
                # (Blender 5.x) and show a shading step there
                bv.harden_normals = False
                # face strength: original faces strong, chamfer strips medium, corner patches weak. With face
                # influence a vertex takes its normal from its strongest faces only, so a flat face stays exactly
                # flat at its border; by area alone a 4 mm chamfer tilted the 32 mm faces of a 40 mm bar by 1.9 deg
                bv.face_strength_mode = "FSTR_ALL"
                wn = ctx.own_modifier(p, "VB_WeightedNormal", "WEIGHTED_NORMAL")
                wn.keep_sharp = True
                wn.use_face_influence = True
                po = ctx.per_obj.get(u, {})  # hand-set values adopted earlier win over the defaults
                for mod, names in ((bv, BEVEL_OWN), (wn, NORMALS_OWN)):
                    for k in names:
                        if k in po:
                            setattr(mod, k, po[k])
                keep += [bv, wn]
                done.append(p)
                widths.append(bv.width)
                segs.append(bv.segments)
            else:
                other[wf].append(p)
                if wf == "bevelbake":
                    ctx.data.setdefault("bevel", {})[u] = prm["radius"] if prm["radius"] else size_rule(p, cfg)
            for k in list(protect.own_modifiers(p, ctx.key)):  # a workflow change: drop what is no longer used
                m = protect.find_modifier(p, k)
                if m is not None and m not in keep:
                    p.modifiers.remove(m)
            protect.drop_marks(p, ctx.key)
            _move_to_end(p, keep)
            ctx.mark(p, sm, ())
            if wf == "midpoly":
                ctx.mark(p, bv, ("width", "segments") + BEVEL_OWN)
                ctx.mark(p, wn, NORMALS_OWN)
        dg = bpy.context.evaluated_depsgraph_get()
        after = sum(_tris(p, dg) for p in done)
        if not n:
            return "no parts"
        pieces = []
        if done:
            pieces.append(f"bevel {_span(widths, 1000, '{:.3g}')}mm x{_span(segs, 1, '{:d}')}")
        if other["bevelbake"]:
            radii = [ctx.data["bevel"][ids.uid(p)] for p in other["bevelbake"]]
            pieces.append(f"{len(radii)} bevelbake r {_span(radii, 1000, '{:.3g}')}mm")
        if other["highlow"]:
            pieces.append(f"{len(other['highlow'])} highlow smooth")
        return f"{n} parts, " + ", ".join(pieces) + (f", +{after - before} tris" if done else "")

    def verify(self, ctx):
        plan = ctx.upstream("plan")["data"]
        out = []
        for p in ctx.asset.parts:
            wf = plan["parts"].get(ids.uid(p), {}).get("workflow")
            kinds = sorted(m.type for m in p.modifiers if m.name.startswith("VB_"))
            if kinds and kinds != EXPECTED.get(wf, kinds):
                out.append(Finding("hs_stack", "error", p.name, f"unexpected VibeBlend modifiers {kinds} for {wf}", None))
        return out


def _span(values, scale, fmt):
    lo, hi = (fmt.format(type(v)(v * scale) if scale != 1 else v) for v in (min(values), max(values)))
    return lo if lo == hi else f"{lo}-{hi}"
