"""UV transfer over the surface (spec 15): the UVs of an old bake mesh onto its successor (freeze uv='transfer').

Per face of the new mesh and per corner, a probe point a tenth of the way from the corner to the face centre is looked
up on the old surface (so corners on a UV seam find the face's own side): the face takes the UV island its probes land
in, or the one under its centre when they land in several. The corner's UV comes from the barycentric coordinates of
the real corner in the triangle of that island nearest to it, once per vertex and island: every face around a vertex
that takes the same island gets the same UV, so the islands stay whole (looked up per probe, the two halves of a
quad got slightly different UVs at their shared corners wherever the corner lay beyond the old triangle, e.g. on a
narrower chamfer, and the layout fell apart into overlapping single faces). A face is ambiguous (a safe stop for the
caller) when the old surface is farther than tol, its normal turned (dot < 0.7), or its corners land in different UV
islands and the island under the face centre does not hold them all."""
from collections import Counter

import numpy as np
from mathutils import Vector, geometry
from mathutils.bvhtree import BVHTree

from .checks import regions

PROBE = 0.1
MIN_DOT = 0.7
WHY = {"moved": "moved > {mm} mm", "turned": "normals turned > 45 deg", "seams": "faces cross UV seams",
       "none": "no old surface"}


def _world(o):
    me = o.data
    co = np.empty(len(me.vertices) * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    mw = np.array(o.matrix_world, dtype=np.float64)
    return co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]


def _get(coll, prop, n, comps, dtype):
    a = np.empty(n * comps, dtype=dtype)
    if n:
        coll.foreach_get(prop, a)
    return a.reshape(-1, comps) if comps > 1 else a


def _islands(me, uv):
    """UV island label per polygon: faces sharing a corner (same vertex and same UV)."""
    lv = _get(me.loops, "vertex_index", len(me.loops), 1, np.int64)
    lt = _get(me.polygons, "loop_total", len(me.polygons), 1, np.int64)
    lp = np.repeat(np.arange(len(me.polygons)), lt)
    keys = np.column_stack([lv, np.round(uv * 1e6).astype(np.int64)])
    order = np.lexsort((keys[:, 2], keys[:, 1], keys[:, 0]))
    ks = keys[order]
    same = (ks[1:] == ks[:-1]).all(axis=1)
    return regions(len(me.polygons), lp[order[:-1][same]], lp[order[1:][same]])


def _newell(pts):
    n = np.zeros(3)
    for i in range(len(pts)):
        a, b = pts[i], pts[(i + 1) % len(pts)]
        n += ((a[1] - b[1]) * (a[2] + b[2]), (a[2] - b[2]) * (a[0] + b[0]), (a[0] - b[0]) * (a[1] + b[1]))
    ln = np.linalg.norm(n)
    return n / ln if ln else n


def uvs(src, dst, layer="UVMap", tol=None):
    """Write src's UVs onto dst (both placed in the world as they are) -> {"mapped", "ambiguous", "why"}."""
    sme, dme = src.data, dst.data
    sco, dco = _world(src), _world(dst)
    suv = _get(sme.uv_layers[layer].data, "uv", len(sme.loops), 2, np.float64)
    sme.calc_loop_triangles()
    nt = len(sme.loop_triangles)
    tv = _get(sme.loop_triangles, "vertices", nt, 3, np.int64)
    tl = _get(sme.loop_triangles, "loops", nt, 3, np.int64)
    tp = _get(sme.loop_triangles, "polygon_index", nt, 1, np.int64)
    tisl = _islands(sme, suv)[tp]
    verts = [Vector(c) for c in sco]
    tree = BVHTree.FromPolygons(verts, tv.tolist())
    trees = {}
    if tol is None:
        tol = max(0.001, 0.005 * float(np.linalg.norm(dco.max(axis=0) - dco.min(axis=0)))) if len(dco) else 0.001

    def island_tree(i):
        if i not in trees:
            idx = np.nonzero(tisl == i)[0]
            trees[i] = (BVHTree.FromPolygons(verts, tv[idx].tolist()), idx)
        return trees[i]

    dl = dme.uv_layers.get(layer) or dme.uv_layers.new(name=layer)
    duv = _get(dl.data, "uv", len(dme.loops), 2, np.float64)
    lv = _get(dme.loops, "vertex_index", len(dme.loops), 1, np.int64)
    ls = _get(dme.polygons, "loop_start", len(dme.polygons), 1, np.int64)
    lt = _get(dme.polygons, "loop_total", len(dme.polygons), 1, np.int64)
    corner = {}  # (vertex, island) -> uv

    def corner_uv(v, isl):
        if (v, isl) not in corner:
            sub, idx = island_tree(isl)
            t = int(idx[sub.find_nearest(Vector(dco[v]))[2]])
            a, b, e = tv[t]
            la, lb, le = tl[t]
            uv = geometry.barycentric_transform(Vector(dco[v]), verts[a], verts[b], verts[e], Vector((*suv[la], 0.0)),
                                                Vector((*suv[lb], 0.0)), Vector((*suv[le], 0.0)))
            corner[(v, isl)] = (uv.x, uv.y)
        return corner[(v, isl)]

    ambiguous, why = [], Counter()
    for f in range(len(dme.polygons)):
        loops = np.arange(ls[f], ls[f] + lt[f])
        cs = dco[lv[loops]]
        g = cs.mean(axis=0)
        hits = [tree.find_nearest(Vector(p)) for p in cs + PROBE * (g - cs)]
        bad, isl = None, None
        if any(h[0] is None for h in hits):
            bad = "none"
        elif max(h[3] for h in hits) > tol:
            bad = "moved"
        else:
            n = _newell(cs)
            isls = {int(tisl[h[2]]) for h in hits}
            if min(float(np.dot(n, h[1])) for h in hits) < MIN_DOT:
                bad = "turned"
            elif len(isls) > 1:
                isl = int(tisl[tree.find_nearest(Vector(g))[2]])
                sub, _idx = island_tree(isl)
                found = [sub.find_nearest(Vector(p)) for p in cs + PROBE * (g - cs)]
                if any(h[0] is None for h in found) or max(h[3] for h in found) > tol:
                    bad = "seams"
            else:
                isl = isls.pop()
        if bad:
            ambiguous.append(f)
            why[bad] += 1
            continue
        for li in loops:
            duv[li] = corner_uv(int(lv[li]), isl)
    dl.data.foreach_set("uv", duv.ravel())
    dme.update()
    top = why.most_common(1)[0][0] if why else None
    return {"mapped": len(dme.polygons) - len(ambiguous), "ambiguous": ambiguous,
            "why": WHY[top].format(mm=f"{tol * 1000:.2g}") if top else ""}
