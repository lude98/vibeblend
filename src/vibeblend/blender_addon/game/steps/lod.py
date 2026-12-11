"""lod: level-of-detail meshes per export mesh with a bounded image error (spec 9, 12). Runs when the asset asks for
it (lods='auto' = up to 3 levels, a number = up to that many, 'none') or when the source holds authored levels
<mesh>_LOD1, _LOD2 … (these replace the automatic ones for that mesh).

Each generated level halves the previous one (lod_ratio): a copy of the export mesh decimated (collapse) with the
vertices on UV seams, normal splits (hard edges) and open borders locked, so islands, hard edges and borders keep
their corners. Corner normals then come from LOD0 (the surface the normal map was baked on): each corner takes the
normal interpolated on the nearest LOD0 triangle, searched from a point just inside its own triangle (so a corner on
a hard edge reads its own side).

Error e (metres): the largest distance between the level and LOD0, both ways (vertices and triangle centres).
Switch size (Unreal screen size: bounding-sphere diameter / screen height): the level shows its error with sil_px
pixels at s = 2 r sil_px / (e image_px), the same for perspective and ortho cameras; capped at 1.0 and kept
falling. Godot's visibility range (perspective): d = e image_px / (2 tan(fov/2) sil_px). The UV of each triangle
centre is looked up on LOD0 (the point with the same UV): texture that swims more than 2 e (and 2 texels) is
reported.
The chain stops below lod_min_tris or when a level saves under 20 %. A level whose switch size would fall under 0.02
(collapse overshoots where little is left to remove) is retried with half the reduction, twice, then dropped.

Each reduction with its measurement goes to the store as soon as it is made (ledger: asset["lod_cache"], the newest
CACHE_KEEP): a run that broke off resumes at the level it was on; more levels, other switch sizes or a rollback and
redo take the finished ones from there (spec 13: LODs resumable per level)."""
import math
import os
import tempfile

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .. import ids, profile, step
from ..step import Finding
from . import fmt_count

LIGHTMAP = "UVLightmap"   # = lightmap.LAYER
AUTO_LEVELS = 3
MIN_SAVING = 0.2
MIN_SCREEN = 0.02
LOCK_FACTOR = 1000.0
INSIDE = 1e-3          # corners look for their LOD0 triangle this far (share of the way) towards their centre
SPLIT_DEG = 1.0
MIN_AREA_M2 = 1e-12    # a level drops triangles smaller than this (a square micrometre: none to see)
CACHE = "lod_cache"    # ledger: asset[CACHE] = {key: store hash of an .npz with a reduction and its measurement}
CACHE_KEEP = 24        # reductions kept per asset (newest)


def requested(a):
    return step.resolve_params(step.REGISTRY["lod"], a)[0].get("lods")


def levels_for(v):
    if v in (None, "none", 0, False):
        return 0
    if v == "auto":
        return AUTO_LEVELS
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise step.txn.TxnFailed(f"lods must be 'auto', 'none' or a number, not {v!r}") from None
    if n < 0 or n > 8:
        raise step.txn.TxnFailed("lods must be between 0 and 8")
    return n


# --- mesh arrays -----------------------------------------------------------------------------------------------
def arrays(me):
    """Triangles of mesh me: positions (V, 3), tri vertex ids (T, 3), tri corner UVs (T, 3, 2), tri corner normals
    (T, 3, 3), tri material index (T,)."""
    me.calc_loop_triangles()
    nv, nt, nl = len(me.vertices), len(me.loop_triangles), len(me.loops)
    co = np.empty(nv * 3, np.float64)
    me.vertices.foreach_get("co", co)
    loops = np.empty(nt * 3, np.int32)
    me.loop_triangles.foreach_get("loops", loops)
    vi = np.empty(nl, np.int32)
    me.loops.foreach_get("vertex_index", vi)
    uv = np.zeros(nl * 2, np.float32)
    if me.uv_layers.get("UVMap"):
        me.uv_layers["UVMap"].data.foreach_get("uv", uv)
    nrm = np.empty(nl * 3, np.float64)
    me.corner_normals.foreach_get("vector", nrm)
    mat = np.empty(nt, np.int32)
    me.loop_triangles.foreach_get("material_index", mat)
    loops = loops.reshape(-1, 3)
    out = {"co": co.reshape(-1, 3), "tri": vi[loops], "uv": uv.reshape(-1, 2)[loops].astype(np.float64),
           "nrm": nrm.reshape(-1, 3)[loops], "mat": mat}
    if me.uv_layers.get(LIGHTMAP):
        uv2 = np.zeros(nl * 2, np.float32)
        me.uv_layers[LIGHTMAP].data.foreach_get("uv", uv2)
        out["uv2"] = uv2.reshape(-1, 2)[loops].astype(np.float64)
    return out


def locked(me):
    """Vertices to keep: on a UV seam (corners with different UVs), a normal split (corners whose normals differ
    by more than 1 degree) or an open border (an edge with one face)."""
    nv, nl = len(me.vertices), len(me.loops)
    vi = np.empty(nl, np.int32)
    me.loops.foreach_get("vertex_index", vi)
    out = np.zeros(nv, bool)
    for layer in ("UVMap", LIGHTMAP):  # the lightmap layer keeps its seams too
        if me.uv_layers.get(layer):
            uv = np.empty(nl * 2, np.float32)
            me.uv_layers[layer].data.foreach_get("uv", uv)
            q = np.round(uv.reshape(-1, 2).astype(np.float64) * 1e5).astype(np.int64)
            keys = np.unique(np.c_[vi, q], axis=0)
            cnt = np.bincount(keys[:, 0], minlength=nv)
            out |= cnt > 1
    nrm = np.empty(nl * 3, np.float64)
    me.corner_normals.foreach_get("vector", nrm)
    nrm = nrm.reshape(-1, 3)
    mean = np.zeros((nv, 3))
    np.add.at(mean, vi, nrm)
    mean /= np.maximum(np.linalg.norm(mean, axis=1, keepdims=True), 1e-12)
    dev = (nrm * mean[vi]).sum(1) < math.cos(math.radians(SPLIT_DEG))
    out[vi[dev]] = True
    ei = np.empty(nl, np.int32)
    me.loops.foreach_get("edge_index", ei)
    border = np.bincount(ei, minlength=len(me.edges)) == 1
    if border.any():
        ev = np.empty(len(me.edges) * 2, np.int32)
        me.edges.foreach_get("vertices", ev)
        out[ev.reshape(-1, 2)[border].ravel()] = True
    return out


def decimated_mesh(me, ratio, lock):
    """A decimated copy of mesh me (collapse, triangulated) with the locked vertices kept: a new mesh datablock."""
    tmp_me = me.copy()
    tmp = bpy.data.objects.new("~vbtmp~lod", tmp_me)
    bpy.context.scene.collection.objects.link(tmp)
    try:
        free = np.flatnonzero(~lock).tolist()
        vg = tmp.vertex_groups.new(name="vb_free")
        if free:
            vg.add(free, 1.0, "REPLACE")
        mod = tmp.modifiers.new("VB_Decimate", "DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = ratio
        mod.use_collapse_triangulate = True
        mod.vertex_group = "vb_free"  # cost grows with (2 - w1 - w2): edges at a locked vertex stay
        mod.vertex_group_factor = LOCK_FACTOR
        dg = bpy.context.evaluated_depsgraph_get()
        ev = tmp.evaluated_get(dg)
        return bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=dg)
    finally:
        bpy.data.objects.remove(tmp, do_unlink=True)
        bpy.data.meshes.remove(tmp_me)


def decimate(me, ratio, lock):
    """A decimated copy of mesh me (collapse, triangulated) with the locked vertices kept -> arrays(), without
    triangles that have no area: the triangulation leaves them where a quad has three corners in a line (a
    chamfer's corner), the collapse zeroes their normals, and an exporter writes those as it likes."""
    out = decimated_mesh(me, ratio, lock)
    try:
        d = arrays(out)
    finally:
        bpy.data.meshes.remove(out)
    p = d["co"][d["tri"]]
    keep = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1) > 2.0 * MIN_AREA_M2
    return d if keep.all() else {k: (v if k == "co" else v[keep]) for k, v in d.items()}


def source_key(src, lock):
    """What a reduction of a mesh depends on: its triangles (positions, UVs, normals, materials), the locked
    vertices, the step and Blender version (the collapse)."""
    from .. import facets
    return facets.combine("lod", str(Lod.version), bpy.app.version_string,
                          *(facets.array(src[k]) for k in ("co", "tri", "uv", "nrm", "mat", "uv2") if k in src),
                          facets.array(lock))


def reduce(asset, me, src, key, ratio, lock, trees):
    """decimate() of me at ratio and measure() against LOD0, kept in the store: -> (arrays, error, normals, swim,
    reused)."""
    from .. import facets, ledger
    L = ledger.current()
    k = facets.combine(key, f"{ratio:.9f}")
    rec = L.asset(asset.uid).setdefault(CACHE, {})
    p = L.store.path(rec[k]) if k in rec else None
    if p is not None:
        with np.load(p) as z:
            return ({n: z[n] for n in ("co", "tri", "uv", "nrm", "mat", "uv2") if n in z.files}, float(z["err"]),
                    z["lnrm"], z["sw"],
                    True)
    d = decimate(me, ratio, lock)
    err, nrm, sw = measure(src, d, *trees)
    fd, tmp = tempfile.mkstemp(suffix=".npz")
    os.close(fd)
    try:
        np.savez(tmp, err=np.float64(err), lnrm=nrm, sw=sw, **d)
        rec.pop(k, None)
        rec[k] = L.store.put_file(tmp)
    finally:
        os.remove(tmp)
    for old in list(rec)[:-CACHE_KEEP]:
        h = rec.pop(old)
        if h not in rec.values():
            L.store.discard(h)  # only this cache holds reductions (another asset's equal one is made again)
    L.save()
    return d, err, nrm, sw, False


def _tree(d):
    return BVHTree.FromPolygons([Vector(v) for v in d["co"]], [tuple(map(int, t)) for t in d["tri"]])


def _bary(p, a, b, c):
    v0, v1, v2 = b - a, c - a, p - a
    d00, d01, d11 = (v0 * v0).sum(-1), (v0 * v1).sum(-1), (v1 * v1).sum(-1)
    d20, d21 = (v2 * v0).sum(-1), (v2 * v1).sum(-1)
    den = d00 * d11 - d01 * d01
    den = np.where(np.abs(den) < 1e-30, 1.0, den)
    v = (d11 * d20 - d01 * d21) / den
    w = (d00 * d21 - d01 * d20) / den
    b = np.clip(np.stack([1.0 - v - w, v, w], -1), 0.0, 1.0)
    return b / np.maximum(b.sum(-1, keepdims=True), 1e-12)  # weights of absolute positions: they must sum to 1


def nearest(tree, d, pts):
    """For each point: (distance, triangle index, barycentric weights on that triangle of d)."""
    dist = np.empty(len(pts))
    idx = np.empty(len(pts), np.int64)
    loc = np.empty((len(pts), 3))
    for i, p in enumerate(pts):
        hit = tree.find_nearest(Vector(p))
        loc[i], idx[i], dist[i] = hit[0], hit[2], hit[3]
    t = d["co"][d["tri"][idx]]
    return dist, idx, _bary(loc, t[:, 0], t[:, 1], t[:, 2])


def uv_tree(d):
    """BVH over the UV triangles of d (u, v, 0)."""
    uv = d["uv"].reshape(-1, 2)
    return BVHTree.FromPolygons([Vector((u, v, 0.0)) for u, v in uv], [(3 * i, 3 * i + 1, 3 * i + 2)
                                                                       for i in range(len(d["tri"]))])


def swim(src, lod, src_uv_tree):
    """Per lod triangle: how far (m) the texel at its centre lies from where LOD0 shows the same UV (texture that
    swims). Stacked islands: the closest of the LOD0 points with that UV. A centre in a UV gap of LOD0 takes the
    nearest point of the nearest UV triangle."""
    tri = lod["co"][lod["tri"]]
    cen, uvc = tri.mean(1), lod["uv"].mean(1)
    out = np.empty(len(cen))
    st = src["co"][src["tri"]]
    for i, (c, uv) in enumerate(zip(cen, uvc)):
        q = Vector((uv[0], uv[1], 0.0))
        hits = src_uv_tree.find_nearest_range(q, 1e-7) or [src_uv_tree.find_nearest(q)]
        best = np.inf
        for loc, _n, k, _d in hits:
            if k is None:
                continue
            u = src["uv"][k]
            b = _bary(np.array([[loc[0], loc[1], 0.0]]), *(np.c_[u, np.zeros(3)][j][None] for j in range(3)))[0]
            best = min(best, float(np.linalg.norm(b @ st[k] - c)))
        out[i] = best if np.isfinite(best) else 0.0
    return out


def measure(src, lod, src_tree=None, src_uv_tree=None):
    """Error of lod against src (metres, both ways), LOD normals from src, texture swim per lod triangle (m)."""
    src_tree = src_tree or _tree(src)
    lod_tree = _tree(lod)
    tri = lod["co"][lod["tri"]]
    cen = tri.mean(1)
    d1, _i1, _b1 = nearest(src_tree, src, np.concatenate([lod["co"], cen]))
    stri = src["co"][src["tri"]]
    d2, _i, _b = nearest(lod_tree, lod, np.concatenate([src["co"], stri.mean(1)]))
    err = float(max(d1.max(initial=0.0), d2.max(initial=0.0)))
    sw = swim(src, lod, src_uv_tree or uv_tree(src))
    # corner normals: from a point just inside the corner's own triangle
    q = tri + (cen[:, None, :] - tri) * INSIDE
    _d, ic, bc = nearest(src_tree, src, q.reshape(-1, 3))
    n = (bc[:, :, None] * src["nrm"][ic]).sum(1)
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    own = lod["nrm"].reshape(-1, 3)  # where LOD0's normals cancel out (a folded corner): the level's own
    own = own / np.maximum(np.linalg.norm(own, axis=1, keepdims=True), 1e-12)
    n = np.where(ln > 1e-6, n / np.maximum(ln, 1e-12), own)
    return err, n.reshape(-1, 3, 3), sw


def build(name, d, normals, materials):
    """Mesh from arrays (triangles, UVs, materials, custom corner normals)."""
    me = bpy.data.meshes.new(name)
    nt = len(d["tri"])
    me.vertices.add(len(d["co"]))
    me.loops.add(nt * 3)
    me.polygons.add(nt)
    me.vertices.foreach_set("co", d["co"].astype(np.float32).ravel())
    me.loops.foreach_set("vertex_index", d["tri"].astype(np.int32).ravel())
    me.polygons.foreach_set("loop_start", np.arange(0, nt * 3, 3, dtype=np.int32))
    me.polygons.foreach_set("material_index", d["mat"].astype(np.int32))
    me.update(calc_edges=True)
    me.uv_layers.new(name="UVMap").data.foreach_set("uv", d["uv"].astype(np.float32).ravel())
    if "uv2" in d:
        me.uv_layers.new(name=LIGHTMAP).data.foreach_set("uv", d["uv2"].astype(np.float32).ravel())
        me.uv_layers.active = me.uv_layers["UVMap"]
        me.uv_layers["UVMap"].active_render = True
    me.polygons.foreach_set("use_smooth", np.ones(nt, bool))
    me.normals_split_custom_set(normals.reshape(-1, 3).tolist())
    for m in materials:
        me.materials.append(m)
    return me


def radius(co):
    """Bounding-sphere radius around the bounds centre (Unreal's bounds)."""
    if not len(co):
        return 0.0
    c = (co.min(0) + co.max(0)) / 2.0
    return float(np.linalg.norm(co - c, axis=1).max())


def switch(err, r, cfg, prev):
    """(screen size, distance in m or None) at which the error shows with sil_px pixels."""
    cam = profile.camera(cfg)
    sil, img = profile.silhouette_px(cfg), float(cam["image_px"])
    s = 1.0 if err <= 0 else min(1.0, 2.0 * r * sil / (err * img))
    if prev is not None:
        s = min(s, prev * 0.9)
    dist = None
    if cam.get("type") != "ortho":
        dist = err * img / (2.0 * math.tan(math.radians(float(cam["fov_v_deg"])) / 2.0) * sil)
    return s, dist


def _short(s):
    return "1.0" if s >= 0.995 else f"{s:.2f}".lstrip("0")


@step.register
class Lod(step.Step):
    name = "lod"
    version = 3   # 2: levels without triangles of no area; 3: the lightmap layer
    pipeline = True
    order = 84
    after = ("plan", "pivot", "merge")
    creates = True
    params = {"lods": None, "lod_ratio": 0.5, "lod_min_tris": 64}

    def applies(self, a):
        if a.kind == "jointed":
            return False  # plan says "LODs are not made for jointed props yet"
        try:
            if levels_for(requested(a)) > 0:
                return True
        except step.txn.TxnFailed:
            return True  # an invalid value: the step runs and says so
        from .. import ledger
        plan = ((ledger.current().step(a.uid, "plan") or {}).get("data") or {}).get("meshes", {})
        return any(rec.get("lods") for rec in plan.values())

    def input_key(self, ctx):
        from .. import facets
        plan = (ctx.upstream("plan") or {}).get("data", {})
        pieces = [step.default_input_key(ctx), json_profile(ctx.asset)]
        for m, rec in sorted(plan.get("meshes", {}).items()):
            for u in rec.get("lods", []):
                o = ids.find(u)
                pieces.append(u + (facets.geometry(o.data) + str(list(o.matrix_world)) if o else ":missing"))
        return facets.combine(*pieces)

    def run(self, ctx):
        a = ctx.asset
        plan = ctx.upstream("plan")["data"]
        n = levels_for(ctx.params.get("lods"))
        ratio = float(ctx.params.get("lod_ratio") or 0.5)
        if not 0.05 <= ratio <= 0.9:
            raise step.txn.TxnFailed("lod_ratio must be between 0.05 and 0.9")
        min_tris = int(ctx.params.get("lod_min_tris") or 64)
        cfg = a.config
        out, words, reused = {}, [], [0]
        for m, rec in sorted(plan["meshes"].items()):
            sm = bpy.data.objects.get(m)
            if sm is None:
                raise step.txn.TxnFailed(f"needs merge ({m} is missing)")
            src = arrays(sm.data)
            tree, utree = _tree(src), uv_tree(src)
            r = radius(src["co"])
            res = self._uv_res(ctx, plan, m)
            levels, prev_s, prev_t = [], None, len(src["tri"])
            authored = [ids.find(u) for u in rec.get("lods", [])]
            if authored:
                inv = sm.matrix_world.inverted()
                for k, o in enumerate(authored, 1):
                    if o is None:
                        raise step.txn.TxnFailed(f"authored LOD {k} of {m} is missing")
                    d = arrays(o.data)
                    mw = np.array(inv @ o.matrix_world)
                    d["co"] = d["co"] @ mw[:3, :3].T + mw[:3, 3]
                    err, _nrm, uvd = measure(src, d, tree, utree)
                    s, dist = switch(err, r, cfg, prev_s)
                    levels.append({"name": o.name, "uid": ids.uid(o), "source": "authored", "tris": len(d["tri"]),
                                   "error_m": round(err, 6), "screen": round(s, 4),
                                   "distance_m": None if dist is None else round(dist, 3)})
                    self._uv_finding(ctx, o.name, uvd, err, res)
                    if len(o.data.materials) != len(sm.data.materials):
                        ctx.findings.append(Finding("lod_slots", "warn", o.name, f"{o.name}: {len(o.data.materials)} "
                                                    f"material slots, {m} has {len(sm.data.materials)}", None))
                    prev_s = s
            else:
                lock = locked(sm.data)
                key = source_key(src, lock)

                def red(frac, me=sm.data, src=src, key=key, lock=lock, trees=(tree, utree)):
                    *made, hit = reduce(a, me, src, key, frac, lock, trees)
                    reused[0] += hit
                    return made

                for k in range(1, n + 1):
                    made = self._level(src, red, prev_t, ratio, min_tris, r, cfg, prev_s)
                    if made is None:
                        break
                    d, err, nrm, uvd, s, dist = made
                    final = f"{m}_LOD{k}"
                    o = ctx.txn.new_object(final, build(final, d, nrm, list(sm.data.materials)), working=True)
                    o.matrix_world = sm.matrix_world  # the export mesh sits at its pivot, its data in pivot space
                    o["vb_lod_of"] = m
                    ctx.txn.replace(ctx.previous(final), o)
                    ctx.output(final, ("geometry", "uv"))
                    levels.append({"name": final, "source": "generated", "tris": len(d["tri"]),
                                   "error_m": round(err, 6), "screen": round(s, 4),
                                   "distance_m": None if dist is None else round(dist, 3)})
                    self._uv_finding(ctx, final, uvd, err, res)
                    prev_s, prev_t = s, len(d["tri"])
            out[m] = {"radius_m": round(r, 5), "tris": len(src["tri"]), "levels": levels}
            if levels:
                tris = "/".join(fmt_count(x) for x in [len(src["tri"])] + [lv["tris"] for lv in levels])
                scr = "/".join(_short(x) for x in [1.0] + [lv["screen"] for lv in levels])
                words.append(f"{m} {tris}, screen {scr}" + (" (authored)" if authored else ""))
            else:
                words.append(f"{m} no level saves {int(MIN_SAVING * 100)}%")
        ctx.data["meshes"] = out
        ctx.data["reused"] = reused[0]  # reductions taken from the store
        return "; ".join(words)

    @staticmethod
    def _level(src, red, prev_t, ratio, min_tris, r, cfg, prev_s):
        """The next level below prev_t triangles, or None. Collapse can overshoot where little is left to remove (a
        vertex placed off the surface): a level whose switch size falls under MIN_SCREEN is retried twice with half
        the reduction, then dropped."""
        target = prev_t * ratio
        for _attempt in range(3):
            if target < min_tris:
                return None
            d, err, nrm, uvd = red(min(1.0, target / len(src["tri"])))
            t = len(d["tri"])
            if t > prev_t * (1.0 - MIN_SAVING) or t < 4:
                return None
            s, dist = switch(err, r, cfg, prev_s)
            if s >= MIN_SCREEN:
                return d, err, nrm, uvd, s, dist
            target = (prev_t + target) / 2.0
        return None

    @staticmethod
    def _uv_res(ctx, plan, m):
        """(texture width in px, achieved density px/m) of the mesh's first texture set."""
        uv = (ctx.upstream("unwrap") or {}).get("data", {}).get("uv", {})
        parts = plan["meshes"][m]["parts"]
        t = plan["parts"][parts[0]]["texset"] if parts else "main"
        rec = uv.get(t) or {}
        return (rec.get("res") or [1024])[0], rec.get("density")

    @staticmethod
    def _uv_finding(ctx, name, sw, err, res):
        """Texture that swims further than twice the geometric error (and two texels) on over 1 % of the triangles."""
        _w, dens = res
        lim = max(2.0 * err, 2.0 / dens if dens else 0.0)
        bad = sw > lim
        if bad.mean() > 0.01:
            ctx.findings.append(Finding("lod_uv", "warn", name, f"{name}: texture swims up to {sw.max() * 1000:.0f} mm "
                                        f"on {bad.mean() * 100:.0f}% of the triangles", None))

    def verify(self, ctx):
        out = []
        for final, o in ctx.txn.staged.items():
            if not len(o.data.polygons):
                out.append(Finding("lod_empty", "error", final, f"{final} has no faces", None))
        return out


def json_profile(a):
    """The profile values the switch sizes depend on (camera, platform)."""
    import json
    cfg = a.config
    try:
        return json.dumps([profile.camera(cfg), profile.silhouette_px(cfg)], sort_keys=True, default=str)
    except ValueError as e:
        return str(e)


def levels(a, m):
    """[(object, level record)] of export mesh m from the published lod step ([] without)."""
    from .. import ledger
    rec = ledger.current().step(a.uid, "lod") or {}
    if rec.get("state") != "done":
        return []
    outs = rec.get("outputs", {})
    out = []
    for lv in ((rec.get("data") or {}).get("meshes", {}).get(m) or {}).get("levels", []):
        o = ids.find(lv["uid"]) if lv.get("uid") else (ids.find(outs[lv["name"]]["uid"]) if lv["name"] in outs else None)
        if o is not None:
            out.append((o, lv))
    return out
