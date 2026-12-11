"""highpoly (highlow parts): the bake source per part.

Authored: <Part>_high (or pairs={...}) plus floaters are only registered and checked, never changed. Auto (best
effort, spec 9): 'subd' = the source without VibeBlend modifiers, a bevel as support edges (size-rule width,
2 segments, angle limit), then subdivision; 'remesh' = voxel remesh plus a light smooth as edge polish (always warns
with the measured rounding); 'source' = the source as it is (a sculpt or scan: lowpoly then reduces it;
an all flat-shaded source is shaded smooth by angle); 'intake' = the cleaned AI import <Part>_clean (vb.clean), smooth
(organic) or smooth plus sharp by angle (other kinds), reduced by lowpoly like 'source'.
method may also be {part: method} (others 'subd'). The result is an applied mesh <Part>_high, placed like freeze
places the bake mesh (scale/shear in the mesh, the rigid part as transform), hidden in VB_Generated.
Auto highs are measured against the source (spec 9: warnings on rounding loss): the largest distance of a source
vertex to the high, in mm and in pixels at the design camera; remesh always reports it, subd when it exceeds
SHRINK_WARN support-bevel widths (missing support edges: the shape melts)."""
import json
import math

import numpy as np

import bpy

from .. import facets, ids, intake, profile, step
from ..step import Finding
from . import fmt_count
from .freeze import evaluate, rigid_split
from .hardsurface import size_rule


def has_highlow(a):
    cfg = a.config
    return cfg.get("workflow") == "highlow" or "highlow" in (cfg.get("part_workflows") or {}).values()


METHODS = ("subd", "remesh", "source", "intake")
SOURCE_SMOOTH_DEG = 30.0  # a flat-shaded source as the high is shaded smooth by this angle
SHRINK_WARN = 2.0         # a subd high further off the source than this many support-bevel widths warns
DEV_SAMPLES = 20000       # source vertices measured against the high at most (strided)


def high_method(method, name):
    """The automatic high's method for part name: method is one name or {part: method} (others 'subd')."""
    return method.get(name, "subd") if isinstance(method, dict) else (method or "subd")


def tri_count(me):
    lt = np.empty(len(me.polygons), dtype=np.int64)
    me.polygons.foreach_get("loop_total", lt)
    return int((lt - 2).sum())


def deviation(src, high, limit=DEV_SAMPLES):
    """Largest distance (m) of the vertices of mesh src to the surface of mesh high (both in the same space)."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    co = np.empty(len(high.vertices) * 3, np.float64)
    high.vertices.foreach_get("co", co)
    high.calc_loop_triangles()
    tv = np.empty(len(high.loop_triangles) * 3, np.int64)
    high.loop_triangles.foreach_get("vertices", tv)
    if not len(tv):
        return math.inf
    tree = BVHTree.FromPolygons(co.reshape(-1, 3).tolist(), tv.reshape(-1, 3).tolist(), all_triangles=True)
    sc = np.empty(len(src.vertices) * 3, np.float64)
    src.vertices.foreach_get("co", sc)
    sc = sc.reshape(-1, 3)
    if len(sc) > limit:
        sc = sc[::int(math.ceil(len(sc) / limit))]
    best = 0.0
    for q in sc:
        hit = tree.find_nearest(Vector(q))
        if hit[0] is not None:
            best = max(best, hit[3])
    return best


def _voxel(p, cfg=None):
    return max(size_rule(p, cfg) / 2.0, p.dimensions.length / 400.0)


def _box(o):
    pts = [o.matrix_world @ v.co for v in o.data.vertices] if o.type == "MESH" and o.data.vertices else [
        o.matrix_world.translation]
    lo = [min(p[i] for p in pts) for i in range(3)]
    hi = [max(p[i] for p in pts) for i in range(3)]
    return lo, hi


def _center_diag(o):
    lo, hi = _box(o)
    c = [(x + y) / 2 for x, y in zip(lo, hi)]
    return c, math.dist(lo, hi)


@step.register
class Highpoly(step.Step):
    name = "highpoly"
    adoptable = True
    version = 3  # 2: support bevel readable at the design camera (size_rule v2); 3: thin features (size_rule v3)
    pipeline = True
    order = 30
    after = ("plan",)
    reads = ("geometry", "modifiers", "arrangement")
    creates = True
    params = {"method": "subd", "level": 2, "angle": 30.0}

    def applies(self, a):
        return has_highlow(a)

    def requires(self, a):  # an intake asset's high may be the cleaned import
        return self.after + (("clean",) if step.REGISTRY["clean"]().applies(a) else ())

    def input_key(self, ctx):
        plan = (ctx.upstream("plan") or {}).get("data", {})
        pieces = []
        for u, r in sorted(plan.get("parts", {}).items()):
            for ou in ([r.get("high")] if r.get("high") else []) + list(r.get("floaters") or []):
                o = ids.find(ou)
                pieces.append(ou + (facets.geometry(o.data) + facets.arrangement([o]) if o is not None else ":missing"))
        rec = intake.record(ctx.asset)
        if rec is not None:  # 'intake' highs take their sharp edges from the record's kind
            pieces.append("kind:%s" % rec.get("kind"))
        try:  # the support-bevel width follows the design camera (size_rule)
            pieces.append(round(profile.px_per_m(profile.camera(ctx.asset.config)), 3))
        except ValueError as e:
            pieces.append(str(e))
        return facets.combine(step.default_input_key(ctx), json.dumps(pieces))

    def _auto(self, ctx, p, prm, method):
        if method == "intake":  # the cleaned import is the high (normal and AO bake from it)
            name = ctx.asset.part_name(p)
            c = bpy.data.objects.get(f"{name}_clean")
            if c is None or c.type != "MESH":
                raise step.txn.TxnFailed(f"highpoly {name}: method 'intake' needs vb.clean (no {name}_clean)")
            me, rigid = c.data.copy(), c.matrix_world.copy()
            me.polygons.foreach_set("use_smooth", np.ones(len(me.polygons), dtype=bool))
            if (intake.record(ctx.asset) or {}).get("kind") != "organic":
                me.set_sharp_from_angle(angle=math.radians(SOURCE_SMOOTH_DEG))
            return me, rigid
        if method == "source":  # the source is the high: its own modifiers applied, the VibeBlend ones left out
            me, rigid = evaluate(p, "high", drop_vb=True)
            sm = np.zeros(len(me.polygons), dtype=bool)
            me.polygons.foreach_get("use_smooth", sm)
            if len(sm) and not sm.any():  # all flat (an import without normals): its facets would bake in
                me.shade_smooth()
                me.set_sharp_from_angle(angle=math.radians(SOURCE_SMOOTH_DEG))
            return me, rigid

        def support(t):  # the source without the VibeBlend modifiers, then support edges or a remesh
            if method == "remesh":
                rm = t.modifiers.new("VB_Remesh", "REMESH")
                rm.mode, rm.voxel_size = "VOXEL", _voxel(p, ctx.asset.config)
                sm = t.modifiers.new("VB_Polish", "SMOOTH")
                sm.factor, sm.iterations = 0.5, 2
            else:
                bv = t.modifiers.new("VB_Support", "BEVEL")
                bv.width, bv.segments = size_rule(p, ctx.asset.config), 2
                bv.limit_method, bv.angle_limit = "ANGLE", math.radians(prm["angle"])
                sd = t.modifiers.new("VB_Subd", "SUBSURF")
                sd.levels = sd.render_levels = int(prm["level"])
        me, rigid = evaluate(p, "high", finish=support, drop_vb=True)
        me.polygons.foreach_set("use_smooth", np.ones(len(me.polygons), dtype=bool))
        return me, rigid

    def _measure(self, ctx, p, name, me, method, prm):
        """Largest distance (m, rounded) of the source (its own modifiers, no VibeBlend ones) to the auto high me;
        findings on rounding loss (remesh always, subd beyond SHRINK_WARN support-bevel widths)."""
        src, _rigid = evaluate(p, "src", drop_vb=True)
        try:
            d = deviation(src, me)
        finally:
            bpy.data.meshes.remove(src)
        if not math.isfinite(d):
            return None
        try:
            ppm = profile.px_per_m(profile.camera(ctx.asset.config))
        except ValueError:
            ppm = None
        px = f", {d * ppm:.2g}px at the design camera" if ppm else ""
        width = size_rule(p, ctx.asset.config)
        if method == "remesh":
            vox = _voxel(p, ctx.asset.config)
            ctx.findings.append(Finding("high_remesh", "warn", name, f"{name}: remesh rounds edges by up to "
                                        f"{d * 1000:.2g}mm (voxel {vox * 1000:.2g}mm{px})", None))
        elif d > SHRINK_WARN * width:
            ctx.findings.append(Finding("high_shrink", "warn", name,
                                        f"{name}: the subd high is up to {d * 1000:.2g}mm off the source "
                                        f"(support bevel {width * 1000:.2g}mm{px}): edges flatter than "
                                        f"angle={prm['angle']:g} get no support and melt", None))
        return round(d, 6)

    def run(self, ctx):
        a = ctx.asset
        plan = ctx.upstream("plan")["data"]
        auto, authored, floaters, tris = {}, 0, 0, 0
        highs = {}
        for p in a.parts:
            u = ids.uid(p)
            r = plan["parts"].get(u, {})
            if r.get("workflow") != "highlow":
                continue
            name = a.part_name(p)
            ngons = sum(1 for poly in p.data.polygons if len(poly.vertices) > 4)
            fl = [o for o in (ids.find(x) for x in r.get("floaters") or []) if o is not None]
            floaters += len(fl)
            if r.get("high_source") == "authored":
                h = ids.find(r["high"])
                if h is None:
                    ctx.findings.append(Finding("high_missing", "error", name, f"{name}: authored high is gone", None))
                    continue
                c0, diag = _center_diag(p)
                c1, _d = _center_diag(h)
                if math.dist(c0, c1) > 0.05 * diag:
                    ctx.findings.append(Finding("high_far", "warn", h.name,
                                                f"{h.name} is {math.dist(c0, c1):.2g} m from {name}", None))
                n = sum(tri_count(o.data) for o in [h] + fl if o.type == "MESH")
                highs[u] = {"source": "authored", "objects": [ids.uid(o) for o in [h] + fl], "tris": n}
                authored += 1
            else:
                prm = ctx.params_for(p)
                method = high_method(prm["method"], name)
                if method not in METHODS:
                    raise step.txn.TxnFailed(f"highpoly {name}: method must be one of {', '.join(METHODS)}, "
                                             f"not {method!r}")
                final = f"{name}_high"
                prev = ctx.previous(final)
                if ctx.is_adopted(final) and prev is not None:  # authored by hand: keep it, only re-place it
                    prev.matrix_world = rigid_split(p.matrix_world)[0]
                    ctx.output(final, ("geometry",))
                    n = tri_count(prev.data) + sum(tri_count(x.data) for x in fl if x.type == "MESH")
                    highs[u] = {"source": "adopted", "objects": [final] + [ids.uid(x) for x in fl], "tris": n}
                    authored += 1
                    tris += n
                    continue
                if ngons and method == "subd":
                    ctx.findings.append(Finding("high_ngons", "warn", name,
                                                f"{name}: {ngons} ngons, subd may ripple", None))
                me, rigid = self._auto(ctx, p, prm, method)
                dev = self._measure(ctx, p, name, me, method, prm) if method in ("subd", "remesh") else None
                o = ctx.txn.new_object(final, me, working=True)
                o["vb_part"] = u
                o.matrix_world = rigid
                ctx.txn.replace(prev, o)
                ctx.output(final, ("geometry",))
                n = tri_count(me) + sum(tri_count(x.data) for x in fl if x.type == "MESH")
                highs[u] = {"source": method, "objects": [final] + [ids.uid(x) for x in fl], "tris": n}
                if method == "intake":
                    highs[u]["color"] = [u]  # the import part: colour, roughness and metallic bake from it later
                if dev is not None:
                    highs[u]["deviation"] = dev
                auto[method] = auto.get(method, 0) + 1
            tris += n
        ctx.data["highs"] = highs
        if not highs:
            return "no highlow parts"
        pieces = []
        for m, k in sorted(auto.items()):
            how = (f"subd L{ctx.params['level']}" if m == "subd" else "as the high" if m == "source"
                   else "from the cleaned import" if m == "intake" else m)
            pieces.append(f"{k} part{'s' if k != 1 else ''} {how}")
        if authored:
            pieces.append(f"{authored} authored")
        if floaters:
            pieces.append(f"{floaters} floater{'s' if floaters != 1 else ''}")
        return ", ".join(pieces) + f", {fmt_count(tris)} tris"
