"""lowpoly (highlow parts): the low per part, compared with the profile's triangle recommendation (never a lock).

From source (default): the cleaned source with its hardsurface modifiers. Authored: a part named <Part>_low.
Reduced from the high (spec 9, reduce=True or {part: tris}, always for highpoly method='source' where the source is
the high): a collapse decimation of the high (<Part>_high) as <Part>_reduced, smooth by angle (REDUCED_SMOOTH_DEG).
Without a triangle count it is the coarsest mesh whose distance to the high (both ways, vertices and triangle
centres) stays within max_px pixels at the design camera (default: the platform's silhouette error, as sil.facets
checks it); freeze then takes it instead of the source."""
import math

import numpy as np

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .. import ids, intake, ledger, profile, step
from ..step import Finding
from . import fmt_count
from .hardsurface import _tris
from .highpoly import has_highlow, high_method
from .lod import decimated_mesh

MIN_TRIS = 12
REDUCED_SMOOTH_DEG = 30.0
SAMPLES = 40000      # high points measured against the low at most (strided)
SEARCH_STEPS = 4     # bisection steps between the last ratio within the error and the first beyond it


def _points(me, limit=None):
    """Vertices and triangle centres of a mesh (strided down to about limit)."""
    me.calc_loop_triangles()
    co = np.empty(len(me.vertices) * 3, np.float64)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    tv = np.empty(len(me.loop_triangles) * 3, np.int64)
    me.loop_triangles.foreach_get("vertices", tv)
    tv = tv.reshape(-1, 3)
    pts = np.concatenate([co, co[tv].mean(1)]) if len(tv) else co
    if limit and len(pts) > limit:
        pts = pts[::int(math.ceil(len(pts) / limit))]
    return co, tv, pts


def _tree(co, tv):
    return BVHTree.FromPolygons([Vector(v) for v in co], [tuple(map(int, t)) for t in tv])


def _dist(tree, pts):
    best = 0.0
    for p in pts:
        hit = tree.find_nearest(Vector(p))
        if hit[0] is not None:
            best = max(best, hit[3])
    return best


def _borders(me):
    """Vertices on open borders (an edge with one face): kept by the decimation."""
    ei = np.empty(len(me.loops), np.int64)
    me.loops.foreach_get("edge_index", ei)
    out = np.zeros(len(me.vertices), bool)
    border = np.bincount(ei, minlength=len(me.edges)) == 1
    if border.any():
        ev = np.empty(len(me.edges) * 2, np.int64)
        me.edges.foreach_get("vertices", ev)
        out[ev.reshape(-1, 2)[border].ravel()] = True
    return out


def reduce(high, target=None, max_err=None):
    """(mesh, error m) from mesh high: decimated to about target triangles, else the coarsest of halving ratios
    (then SEARCH_STEPS bisections) whose error stays within max_err; the high's count when even half is beyond."""
    n0 = max(1, _count(high))
    lock = _borders(high)
    hco, htv, hpts = _points(high, SAMPLES)
    htree = _tree(hco, htv)

    def attempt(ratio):
        me = decimated_mesh(high, ratio, lock)
        co, tv, pts = _points(me)
        return me, (max(_dist(htree, pts), _dist(_tree(co, tv), hpts)) if len(tv) else math.inf)

    if target:
        return attempt(min(1.0, max(float(target), MIN_TRIS) / n0))
    best, bad, ratio = None, None, 0.5  # best: (ratio, mesh, error) within max_err; bad: the first ratio beyond
    while ratio * n0 >= MIN_TRIS:
        me, err = attempt(ratio)
        if err > max_err:
            bpy.data.meshes.remove(me)
            bad = ratio
            break
        if best is not None:
            bpy.data.meshes.remove(best[1])
        best, ratio = (ratio, me, err), ratio / 2.0
    if best is None:
        return attempt(1.0)
    if bad is not None:
        lo, hi = bad, best[0]
        for _i in range(SEARCH_STEPS):
            mid = math.sqrt(lo * hi)
            me, err = attempt(mid)
            if err > max_err:
                lo = mid
                bpy.data.meshes.remove(me)
            else:
                hi = mid
                bpy.data.meshes.remove(best[1])
                best = (mid, me, err)
    return best[1], best[2]


def reduce_wanted(a, params=None):
    """{part uid: target tris or True} of the highlow parts whose low is reduced from the high (params: this call's
    lowpoly params, else the persisted ones)."""
    plan = (ledger.current().step(a.uid, "plan") or {}).get("data", {}).get("parts", {})
    prm = (params if params is not None else step.resolve_params(step.REGISTRY["lowpoly"], a)[0]).get("reduce")
    hprm = step.resolve_params(step.REGISTRY["highpoly"], a)[0].get("method")
    out = {}
    for p in a.parts:
        u = ids.uid(p)
        if plan.get(u, {}).get("workflow") != "highlow":
            continue
        name = a.part_name(p)
        want = prm.get(name) if isinstance(prm, dict) else prm
        if not want and plan.get(u, {}).get("high_source") != "authored" \
                and high_method(hprm, name) in ("source", "intake"):
            want = True
        if want:
            out[u] = want
    return out


def reducing(a):
    return has_highlow(a) and bool(reduce_wanted(a))


@step.register
class Lowpoly(step.Step):
    name = "lowpoly"
    adoptable = True
    version = 2  # 2: reduction from the high
    pipeline = True
    order = 40
    after = ("plan", "hardsurface")
    reads = ("geometry", "modifiers", "config")
    creates = True
    params = {"reduce": None, "max_px": None}

    def applies(self, a):
        return has_highlow(a)

    def requires(self, a):  # reduced lows are made from the high
        up = intake.upstream(self.after, a)
        return up + (("highpoly",) if reducing(a) else ())

    def input_key(self, ctx):  # authored or not depends on the object name (<Part>_low)
        return step.facets.combine(step.default_input_key(ctx), *sorted(p.name for p in ctx.asset.parts))

    def run(self, ctx):
        a = ctx.asset
        plan = ctx.upstream("plan")["data"]
        highs = ((ctx.upstream("highpoly") or {}).get("data") or {}).get("highs") or {}
        want = reduce_wanted(a, ctx.params)
        dg = bpy.context.evaluated_depsgraph_get()
        lows, src, auth, red, total = {}, 0, [], [], 0
        for p in a.parts:
            u = ids.uid(p)
            if plan["parts"].get(u, {}).get("workflow") != "highlow":
                continue
            name = a.part_name(p)
            if u in want:
                r = self._reduced(ctx, p, name, highs.get(u), want[u])
                if r is not None:
                    lows[u] = r
                    total += r["tris"]
                    red.append(r)
                    continue
            n = _tris(p, dg)
            authored = p.name != name
            lows[u] = {"source": "authored" if authored else "source", "tris": n}
            total += n
            if authored:
                auth.append(p.name)
            else:
                src += 1
        ctx.data["lows"] = lows
        if not lows:
            return "no highlow parts"
        budget = profile.tri_budget(a.config)
        if total > budget:
            ctx.findings.append(Finding("low_budget", "warn", a.name, f"lows {fmt_count(total)} tris > budget "
                                        f"{fmt_count(budget)} (recommendation)", None))
        pieces = []
        if src:
            pieces.append(f"{src} part{'s' if src != 1 else ''} from source")
        if auth:
            pieces.append(f"{len(auth)} authored ({', '.join(auth[:3])})")
        if red:
            ppm = _ppm(a)
            pieces.append(f"{len(red)} reduced from high (" + ", ".join(
                f"{r['part']} {fmt_count(r['high_tris'])}->{fmt_count(r['tris'])}"
                + (f" {r['error'] * ppm:.2g}px" if ppm and r.get("error") is not None else "")
                for r in red[:3]) + ")")
        return ", ".join(pieces) + f", {fmt_count(total)} tris"

    def _reduced(self, ctx, p, name, high, want):
        final = f"{name}_reduced"
        prev = ctx.previous(final)
        x = high["objects"][0] if high and high.get("objects") else None
        h = ids.find(x) or bpy.data.objects.get(x or "")  # uids for authored highs, names for built ones
        if h is None or h.type != "MESH":
            ctx.findings.append(Finding("low_no_high", "error", name, f"{name}: reduce needs a high (vb.highpoly)",
                                        None))
            return None
        if ctx.is_adopted(final) and prev is not None:  # edited by hand: keep it, only re-place it
            prev.matrix_world = h.matrix_world.copy()
            ctx.output(final, ("geometry",))
            return {"source": "reduced", "object": final, "tris": _count(prev.data), "high_tris": _count(h.data),
                    "part": name, "adopted": True}
        cfg = ctx.asset.config
        ppm = _ppm(ctx.asset)
        target = None if want is True else int(want)
        max_px = ctx.params_for(p)["max_px"] or profile.silhouette_px(cfg)
        max_err = float(max_px) / ppm if ppm else 0.001
        me, err = reduce(h.data, target=target, max_err=None if target else max_err)
        me.name = final
        me.shade_smooth()
        me.set_sharp_from_angle(angle=math.radians(REDUCED_SMOOTH_DEG))
        o = ctx.txn.new_object(final, me, working=True)
        o["vb_part"] = ids.uid(p)
        o.matrix_world = h.matrix_world.copy()
        ctx.txn.replace(prev, o)
        ctx.output(final, ("geometry",))
        if target and ppm and err * ppm > profile.silhouette_px(cfg) * 4:
            ctx.findings.append(Finding("low_reduced_error", "warn", name,
                                        f"{name}: reduced to {fmt_count(_count(me))} tris, {err * ppm:.2g} px from "
                                        f"the high at the design camera", None))
        return {"source": "reduced", "object": final, "tris": _count(me), "high_tris": _count(h.data), "part": name,
                "error": round(float(err), 6) if math.isfinite(err) else None, "max_px": None if target else max_px}


def _count(me):
    lt = np.empty(len(me.polygons), np.int64)
    me.polygons.foreach_get("loop_total", lt)
    return int((lt - 2).sum())


def _ppm(a):
    try:
        return profile.px_per_m(profile.camera(a.config))
    except ValueError:
        return None
