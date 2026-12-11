"""collision: collision bodies per export mesh (spec 9, 12, 17), unless the source holds authored ones (UCX_/UBX_/
USP_/UCP_<mesh>…, or Godot's <part or mesh>-col / -colonly / -convcolonly), which always win. Runs when the asset
asks for it: collision='auto'|'box'|'convex'|'parts' or a dict per export mesh ('none' leaves a mesh without).

- box: the smallest box among the pivot axes and the frames of the convex hull's faces (8 corners, convex);
- convex: the convex hull of the mesh; above coll_max_verts corners the hull of the support points in k directions
  (the six axes, the eight corners and a Fibonacci sphere; k grows while the corners fit), its error (the farthest
  mesh vertex outside) is reported;
- parts: one convex hull per part of the mesh;
- decompose: convex pieces of a concave mesh (a table built as one mesh): the parts are voxelized (each on its own,
  so overlapping parts stay solid); the piece with the most empty hull volume is cut at the axis plane that makes the
  two hulls smallest, until every piece is 85 % solid or there are 8, then pieces whose joint hull adds under 5 %
  air join again; each piece is the hull of the mesh clipped to its box, so no surface sticks out;
- auto: convex, unless the hulls of the parts fill less than 60 % of the mesh's hull (an L, a frame): parts; and
  when the bodies chosen fill less than 60 % of their hulls with the mesh's volume: decompose.

The bodies are working objects <mesh>_col_NN at the pivot (hidden in VB_Generated); export names them UCX_<mesh>_NN.
"""
import math

import bmesh
import bpy
import numpy as np

from .. import ids, step
from ..step import Finding
from .pivot import matrix as pivot_matrix

MODES = ("auto", "box", "convex", "parts", "decompose", "none")
AUTO_FILL = 0.6
MAX_DIRS = 4096
DECOMP_FILL, DECOMP_PIECES, DECOMP_RES, DECOMP_MERGE = 0.85, 8, 32, 0.05  # solid share per piece, pieces at most,
# voxels on the long side, air a merge may add
HULL_EXACT = 400  # points up to which a cut's hull volume is exact


def requested(a):
    """The collision the asset asks for: a mode, a dict per export mesh, or None."""
    return step.resolve_params(step.REGISTRY["collision"], a)[0].get("collision")


def _mode_for(v, m):
    if isinstance(v, dict):
        return v.get(m, v.get("*", "none"))
    return v or "none"


# --- geometry (numpy) ------------------------------------------------------------------------------------------
def hull(points):
    """Convex hull of points (n, 3) -> (verts (k, 3), faces [tuple]) with faces wound outwards, or None when the
    points span no volume."""
    pts = np.asarray(points, dtype=np.float64)
    if len(pts) < 4:
        return None
    bm = bmesh.new()
    try:
        for p in pts:
            bm.verts.new(p)
        res = bmesh.ops.convex_hull(bm, input=list(bm.verts), use_existing_faces=False)
        gone = set(res["geom_interior"]) | set(res["geom_unused"])
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if v in gone or not v.link_faces], context="VERTS")
        if len(bm.faces) < 4:
            return None
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.verts.index_update()
        verts = np.array([v.co for v in bm.verts], dtype=np.float64)
        faces = [tuple(v.index for v in f.verts) for f in bm.faces]
        if bm.calc_volume(signed=False) < 1e-12:
            return None
        return verts, faces
    finally:
        bm.free()


def planes(verts, faces):
    """Outward unit normals and offsets of the faces (n·x <= d inside)."""
    nrm, off = [], []
    c = verts.mean(0)
    for f in faces:
        p = verts[list(f)]
        n = np.zeros(3)
        for i in range(len(p)):  # Newell
            a, b = p[i], p[(i + 1) % len(p)]
            n += np.array([(a[1] - b[1]) * (a[2] + b[2]), (a[2] - b[2]) * (a[0] + b[0]), (a[0] - b[0]) * (a[1] + b[1])])
        ln = np.linalg.norm(n)
        if ln < 1e-15:
            continue
        n /= ln
        d = float(p.mean(0) @ n)
        if c @ n > d:  # inward: flip
            n, d = -n, -d
        nrm.append(n)
        off.append(d)
    return np.array(nrm), np.array(off)


def outside(points, verts, faces):
    """Largest distance of points outside the convex body (0 when all are inside)."""
    n, d = planes(verts, faces)
    if not len(n):
        return 0.0
    return float(max(0.0, (np.asarray(points) @ n.T - d).max()))


def volume(verts, faces):
    c = verts.mean(0)
    v = 0.0
    for f in faces:
        p = verts[list(f)] - c
        for i in range(1, len(p) - 1):
            v += abs(np.dot(p[0], np.cross(p[i], p[i + 1]))) / 6.0
    return v


def directions(k):
    """Axes, box diagonals and a Fibonacci sphere: k + 14 unit directions, deterministic."""
    out = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
    out += [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    g = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(k):
        z = 1.0 - 2.0 * (i + 0.5) / k
        r = math.sqrt(max(0.0, 1.0 - z * z))
        out.append((r * math.cos(g * i), r * math.sin(g * i), z))
    d = np.array(out, dtype=np.float64)
    return d / np.linalg.norm(d, axis=1, keepdims=True)


def convex(points, max_verts):
    """Convex body over points with at most max_verts corners -> (verts, faces, error_m), or None."""
    pts = np.unique(np.round(np.asarray(points, dtype=np.float64), 7), axis=0)
    full = hull(pts)
    if full is None:
        return None
    if len(full[0]) <= max_verts:
        return full[0], full[1], 0.0
    cand = full[0]  # support points are hull corners: search those only
    best, k = None, max(4, max_verts - 14)
    while k <= MAX_DIRS:
        idx = np.unique(np.argmax(cand @ directions(k).T, axis=0))
        if len(idx) > max_verts:
            break
        h = hull(cand[idx])
        if h is not None:
            best = h
        k = int(k * 1.25) + 1
    if best is None:
        return None
    return best[0], best[1], outside(pts, *best)


def box(points):
    """Smallest box over points among the pivot axes and the frames of the hull faces -> (verts (8, 3), faces)."""
    pts = np.asarray(points, dtype=np.float64)
    full = hull(pts)
    cand = full[0] if full is not None else pts
    frames = [np.eye(3)]
    if full is not None:
        n, _d = planes(*full)
        for f, nn in zip(full[1], n):
            p = full[0][list(f)]
            for i in range(len(p)):
                e = p[(i + 1) % len(p)] - p[i]
                e -= nn * (e @ nn)
                ln = np.linalg.norm(e)
                if ln > 1e-9:
                    e /= ln
                    frames.append(np.array([nn, e, np.cross(nn, e)]))

    def fit(R):
        q = cand @ R.T
        lo, hi = q.min(0), q.max(0)
        return float(np.prod(np.maximum(hi - lo, 1e-9))), lo, hi
    vols = [fit(R) for R in frames]
    i = int(np.argmin([v[0] for v in vols]))
    if vols[0][0] <= vols[i][0] * 1.02:  # the pivot axes unless a turned box is clearly smaller
        i = 0
    _v, lo, hi = vols[i]
    R = frames[i]
    corners = np.array([[(hi if (c >> k) & 1 else lo)[k] for k in range(3)] for c in range(8)]) @ R
    faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    return corners, faces


def solid_volume(tris):
    """Volume enclosed by triangles (n, 3, 3) of closed meshes (divergence theorem; about 0 when open)."""
    t = np.asarray(tris, np.float64).reshape(-1, 3, 3)
    if not len(t):
        return 0.0
    return float(abs(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum()) / 6.0)


def voxelize(tris_list, lo, h, dims):
    """Solid voxels (bool dims) of closed meshes (each (n, 3, 3)): ray parity along z per column, each mesh on its
    own, then OR (overlapping parts stay solid)."""
    nx, ny, nz = dims
    xs = lo[0] + (np.arange(nx) + 0.5) * h + h * 1.3e-3  # off the grid lines: no ray through an axis-aligned edge
    ys = lo[1] + (np.arange(ny) + 0.5) * h + h * 1.7e-3
    zs = lo[2] + (np.arange(nz) + 0.5) * h
    grid = np.zeros(dims, bool)
    for tris in tris_list:
        t = np.asarray(tris, np.float64).reshape(-1, 3, 3)
        x0, y0, z0 = t[:, 0].T
        x1, y1, z1 = t[:, 1].T
        x2, y2, z2 = t[:, 2].T
        d = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        ok = np.abs(d) > 1e-18  # triangles seen edge-on from above have no area in xy
        bx0, bx1 = t[:, :, 0].min(1), t[:, :, 0].max(1)
        by0, by1 = t[:, :, 1].min(1), t[:, :, 1].max(1)
        for i, x in enumerate(xs):
            cx = ok & (bx0 <= x) & (x <= bx1)
            if not cx.any():
                continue
            for j, y in enumerate(ys):
                c = cx & (by0 <= y) & (y <= by1)
                if not c.any():
                    continue
                dd = d[c]
                l0 = ((y1[c] - y2[c]) * (x - x2[c]) + (x2[c] - x1[c]) * (y - y2[c])) / dd
                l1 = ((y2[c] - y0[c]) * (x - x2[c]) + (x0[c] - x2[c]) * (y - y2[c])) / dd
                l2 = 1.0 - l0 - l1
                hit = (l0 >= 0) & (l1 >= 0) & (l2 >= 0)
                if not hit.any():
                    continue
                z = np.sort((l0 * z0[c] + l1 * z1[c] + l2 * z2[c])[hit])
                grid[i, j] |= np.searchsorted(z, zs) % 2 == 1
    return grid


_DIRS = None


def _hull_volume(pts, exact=HULL_EXACT):
    """Volume of the hull of pts: exact up to `exact` points, else of the support points in 214 directions (a
    little under the full hull; an approximate cost would pick cuts beside the true corner)."""
    global _DIRS
    if pts is None or len(pts) < 4:
        return 0.0
    if len(pts) > exact:
        if _DIRS is None:
            _DIRS = directions(200)
        pts = pts[np.unique(np.argmax(pts @ _DIRS.T, axis=0))]
    h = hull(pts)
    return volume(*h) if h is not None else 0.0


def _clip_poly(poly, ax, sgn, b):
    out = []
    for i in range(len(poly)):
        p, q = poly[i], poly[(i + 1) % len(poly)]
        dp, dq = sgn * (p[ax] - b), sgn * (q[ax] - b)
        if dp >= 0:
            out.append(p)
        if (dp >= 0) != (dq >= 0) and dp != dq:
            out.append(p + (q - p) * (dp / (dp - dq)))
    return out


def _area(poly):
    p = np.asarray(poly)
    return 0.5 * float(np.linalg.norm(np.cross(p[1:-1] - p[0], p[2:] - p[0]).sum(0)))


def clip_points(t, bmin, bmax, eps=1e-9):
    """Corners of the triangles t (n, 3, 3) cut to the box [bmin, bmax] (infinite bounds allowed). A face lying on a
    box side goes to the side its solid is on (by its normal): a leg does not take the table top's underside, a
    column keeps its own flank; faces that only touch the box add nothing."""
    if not len(t):
        return np.zeros((0, 3))
    tmin, tmax = t.min(1), t.max(1)
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    flat = (tmax - tmin) <= eps
    out_ = (flat & (np.abs(tmin - bmin) <= eps) & (n > 0)) | (flat & (np.abs(tmax - bmax) <= eps) & (n < 0))
    touch = ~out_.any(1) & np.all(tmax >= bmin - eps, 1) & np.all(tmin <= bmax + eps, 1)
    inside = touch & np.all(tmin >= bmin - eps, 1) & np.all(tmax <= bmax + eps, 1)
    pts = [t[inside].reshape(-1, 3)]
    for tri in t[touch & ~inside]:
        poly = list(tri)
        for ax in range(3):
            for sgn, b in ((1.0, bmin[ax]), (-1.0, bmax[ax])):
                if np.isfinite(b) and len(poly) >= 3:
                    poly = _clip_poly(poly, ax, sgn, b)
        if len(poly) >= 3 and _area(poly) > eps * eps:
            pts.append(np.array(poly))
    return np.concatenate(pts)


def _candidates(pts, ax, n=24):
    """Cut positions along ax inside the points: vertex coordinates (a top's underside, a shelf) and an even grid."""
    v = np.unique(np.round(pts[:, ax], 6))
    if len(v) < 3:
        return []
    inner = v[1:-1]
    if len(inner) > n:
        inner = inner[np.linspace(0, len(inner) - 1, n).round().astype(int)]
    grid = np.linspace(v[0], v[-1], 14)[1:-1]
    return sorted(set(inner.tolist()) | set(np.round(grid, 6).tolist()))


def _merge(leaves, air_max=DECOMP_MERGE):
    """Join pieces again while the hull of a pair adds almost no air to their own hulls (greedy cuts can leave a
    table top in three strips)."""
    while len(leaves) > 1:
        best = None
        for i in range(len(leaves)):
            for j in range(i + 1, len(leaves)):
                a, b = leaves[i], leaves[j]
                pts = np.concatenate([a["pts"], b["pts"]])
                hv = _hull_volume(pts)
                air = hv - a["hull"] - b["hull"]
                if hv > 0 and air <= air_max * hv and (best is None or air < best[0]):
                    best = (air, i, j, {"pts": pts, "solid": a["solid"] + b["solid"], "hull": hv})
        if best is None:
            break
        _air, i, j, m = best
        leaves = [x for k, x in enumerate(leaves) if k not in (i, j)] + [m]
    return leaves


def decompose(tris_list, max_verts, max_pieces=DECOMP_PIECES, res=DECOMP_RES, fill=DECOMP_FILL):
    """Convex pieces of closed meshes (each (n, 3, 3)) -> ([(verts, faces)], error_m) or None (no solid inside:
    open meshes). Greedy: the piece with the most air in its hull is cut at the axis plane that makes the two hulls
    smallest, until each piece is fill solid (voxels at res on the long side) or there are max_pieces."""
    allt = np.concatenate([np.asarray(t, np.float64).reshape(-1, 3, 3) for t in tris_list])
    lo, hi = allt.reshape(-1, 3).min(0), allt.reshape(-1, 3).max(0)
    h = float((hi - lo).max()) / res
    if h <= 0:
        return None
    dims = tuple(int(max(1, math.ceil((hi[k] - lo[k]) / h - 1e-9))) for k in range(3))
    occ = voxelize(tris_list, lo, h, dims)
    if not occ.any():
        return None
    centres = lo + (np.argwhere(occ) + 0.5) * h
    cell = h ** 3

    def leaf(bmin, bmax):
        t = allt[np.all(allt.max(1) >= bmin, 1) & np.all(allt.min(1) < bmax, 1)]
        pts = clip_points(t, bmin, bmax)
        solid = float(np.count_nonzero(np.all((centres >= bmin) & (centres < bmax), 1))) * cell
        hv = _hull_volume(pts) if len(pts) >= 4 else 0.0
        return {"min": bmin, "max": bmax, "tris": t, "pts": pts, "solid": solid, "hull": hv,
                "air": max(0.0, hv - solid)}
    total = float(occ.sum()) * cell
    inf = np.full(3, np.inf)
    leaves = [leaf(-inf, inf)]
    while len(leaves) < max_pieces:
        open_ = [lf for lf in leaves if lf["hull"] > 0 and lf["solid"] < fill * lf["hull"] and lf["air"] > 0.02 * total]
        if not open_:
            break
        lf = max(open_, key=lambda x: x["air"])
        best = None
        for ax in range(3):
            for c in _candidates(lf["pts"], ax):
                up_min, lo_max = lf["min"].copy(), lf["max"].copy()
                lo_max[ax], up_min[ax] = c, c
                a_ = clip_points(lf["tris"], lf["min"], lo_max)
                b_ = clip_points(lf["tris"], up_min, lf["max"])
                cost = _hull_volume(a_) + _hull_volume(b_)
                if best is None or cost < best[0]:
                    best = (cost, lo_max, up_min)
        if best is None or best[0] >= lf["hull"] * 0.95:  # no cut makes the hulls clearly tighter
            lf["air"] = 0.0
            continue
        leaves = [x for x in leaves if x is not lf]
        leaves += [x for x in (leaf(lf["min"], best[1]), leaf(best[2], lf["max"])) if len(x["pts"]) >= 4]
    leaves = _merge(leaves)
    out, err = [], 0.0
    for lf in leaves:
        c = convex(lf["pts"], max_verts)
        if c is not None:
            out.append(c[:2])
            err = max(err, c[2])
    return (out, err) if out else None


def _local_tris(objs, inv):
    """Triangles (n, 3, 3) of each object in the frame inv."""
    out = []
    for o in objs:
        me = o.data
        me.calc_loop_triangles()
        n = len(me.loop_triangles)
        if not n:
            continue
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.vertices.foreach_get("co", co)
        m = np.array(inv @ o.matrix_world, np.float64)
        co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
        vi = np.empty(n * 3, np.int64)
        me.loop_triangles.foreach_get("vertices", vi)
        out.append(co[vi.reshape(-1, 3)])
    return out


def _local_points(objs, inv):
    out = []
    for o in objs:
        n = len(o.data.vertices)
        if not n:
            continue
        co = np.empty(n * 3, np.float64)
        o.data.vertices.foreach_get("co", co)
        m = np.array(inv @ o.matrix_world, np.float64)
        out.append(co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3])
    return out


def _mesh(name, verts, faces):
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(map(float, v)) for v in verts], [], [tuple(f) for f in faces])
    me.validate()
    me.update()
    return me


@step.register
class Collision(step.Step):
    name = "collision"
    version = 1
    pipeline = True
    order = 86
    after = ("plan", "pivot", "merge")
    creates = True
    params = {"collision": None, "coll_max_verts": 32}

    def applies(self, a):
        if a.kind == "jointed":
            return False  # Unreal builds a Physics Asset for the skeleton
        v = requested(a)
        return isinstance(v, dict) or (v or "none") != "none"

    def run(self, ctx):
        a = ctx.asset
        plan = ctx.upstream("plan")["data"]
        want = ctx.params.get("collision")
        maxv = int(ctx.params.get("coll_max_verts") or 32)
        if maxv < 8:
            raise step.txn.TxnFailed("coll_max_verts must be >= 8")
        bake = {o["vb_part"]: o for o in a.generated() if o.get("vb_part") and o.name.endswith("_bake")}
        words, bodies = [], {}
        for m, rec in sorted(plan["meshes"].items()):
            mode = _mode_for(want, m)
            if mode not in MODES:
                raise step.txn.TxnFailed(f"collision {m}: unknown mode {mode!r} ({', '.join(MODES)})")
            if rec.get("collision"):
                words.append(f"{m} {len(rec['collision'])} authored")
                continue
            if mode == "none":
                continue
            piv = pivot_matrix(a, m)
            if piv is None:
                raise step.txn.TxnFailed(f"needs pivot ({m})")
            inv = piv.inverted()
            parts = [bake[u] for u in rec["parts"] if u in bake]
            per_part = _local_points(parts, inv)
            if not per_part:
                continue
            allp = np.concatenate(per_part)
            tris = _local_tris(parts, inv) if mode in ("auto", "decompose") else None
            made = self._bodies(m, mode, allp, per_part, maxv, ctx, tris)
            if not made:
                ctx.findings.append(Finding("collision_flat", "warn", m, f"{m}: no volume for a collision body", None))
                continue
            names = []
            for i, (verts, faces) in enumerate(made["bodies"]):
                final = f"{m}_col_{i:02d}"
                o = ctx.txn.new_object(final, _mesh(final, verts, faces), working=True)
                o.matrix_world = piv
                o["vb_collision_of"] = m
                ctx.txn.replace(ctx.previous(final), o)
                ctx.output(final, ("geometry",))
                names.append(final)
            bodies[m] = names
            words.append(f"{m} {made['text']}")
        ctx.data["bodies"] = bodies
        return "; ".join(words) if words else "nothing to do (collision='none')"

    @staticmethod
    def _bodies(m, mode, allp, per_part, maxv, ctx, tris=None):
        if mode == "auto":
            whole = hull(allp)
            if whole is None:
                return None
            hv = volume(*whole)
            hulls = [h for h in (hull(p) for p in per_part) if h is not None]
            pv = sum(volume(*h) for h in hulls)
            mode = "convex" if len(per_part) == 1 or hv <= 0 or pv / hv >= AUTO_FILL else "parts"
            used = hv if mode == "convex" else pv
            solid = sum(solid_volume(t) for t in tris or [])
            if used > 0 and solid / used < AUTO_FILL:  # even the chosen hulls are mostly air (a table as one mesh)
                d = Collision._decomposed(tris, maxv, solid)
                if d is not None and len(d["bodies"]) > (1 if mode == "convex" else len(hulls)):
                    return d
        if mode == "decompose":
            d = Collision._decomposed(tris, maxv, sum(solid_volume(t) for t in tris or []))
            if d is not None:
                return d
            mode = "parts"  # open meshes have no inside to cut: a hull per part
        if mode == "box":
            return {"bodies": [box(allp)], "text": "1 box"}
        if mode == "convex":
            c = convex(allp, maxv)
            if c is None:
                return None
            return {"bodies": [c[:2]], "text": f"1 convex ({len(c[0])} verts{_mm(c[2])})"}
        out, err = [], 0.0
        for p in per_part:
            c = convex(p, maxv)
            if c is not None:
                out.append(c[:2])
                err = max(err, c[2])
        if not out:
            return None
        return {"bodies": out, "text": f"{len(out)} convex (parts{_mm(err)})"}

    @staticmethod
    def _decomposed(tris, maxv, solid):
        if not tris:
            return None
        d = decompose(tris, maxv)
        if d is None:
            return None
        bodies, err = d
        hv = sum(volume(*b) for b in bodies)
        share = f", {min(1.0, solid / hv):.0%} solid" if hv > 0 and solid > 0 else ""
        return {"bodies": bodies, "text": f"{len(bodies)} convex (decomposed{share}{_mm(err)})"}

    def verify(self, ctx):
        out = []
        for final, o in ctx.txn.staged.items():
            if len(o.data.vertices) > max(8, int(ctx.params.get("coll_max_verts") or 32)):
                out.append(Finding("collision_verts", "error", final,
                                   f"{final}: {len(o.data.vertices)} corners", None))
        return out


def _mm(e):
    return f", {e * 1000:.0f}mm" if e >= 0.0005 else ""


def bodies(a, m):
    """The collision objects this step made for export mesh m (in order), [] when it made none."""
    from .. import ledger
    rec = ledger.current().step(a.uid, "collision") or {}
    if rec.get("state") != "done":
        return []
    outs = rec.get("outputs", {})
    names = (rec.get("data") or {}).get("bodies", {}).get(m, [])
    return [o for o in (ids.find(outs[n]["uid"]) for n in names if n in outs) if o is not None]
