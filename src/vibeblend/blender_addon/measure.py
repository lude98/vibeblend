"""vb.measure: exact distances in world space on the evaluated surfaces, as one line of text.

Two objects: the gap with the closest points, touching, overlap depth (plus how far to move to clear the boxes) or
containment. One object: dims, volume, area, box. Reuses the scene doctor's geometry (_world, _crosses, _inside_solid).
"""
import heapq
import math

import bpy
import numpy as np
from mathutils import Vector

from . import doctor

TOUCH = 1e-4            # m: surfaces closer than this touch
MAX_POLYS = 2_000_000   # per object
SAMPLE = 50_000         # strided vertices per side for the closest-point search
REFINE = 64             # alternating projections per candidate pair
KEEP = 8                # candidate pairs refined


def _len(v):
    mm = float(f"{v * 1000:.3g}")
    return f"{mm:.3g} mm" if v < 1 and mm < 1000 else f"{v:.3g} m"


def _pt(p):
    return "(" + ", ".join(f"{round(float(c), 3) + 0.0:.3f}" for c in p) + ")"


class _Side:
    """One measured object: a mesh (g = doctor._Geo, lazy tree) or a point (g None, one vertex)."""

    def __init__(self, o, g, loc):
        self.o, self.name, self.g = o, o.name, g
        if g is None:
            self.co = np.array([[loc[0], loc[1], loc[2]]], np.float64)
            self.lo = self.hi = self.co[0]
        else:
            self.co, self.lo, self.hi = g.co, g.lo, g.hi

    @property
    def tree(self):
        return None if self.g is None else self.g.tree

    def closed(self):
        return self.g is not None and self.g.closed()


class _TooBig(Exception):
    pass


def _side(o, dg):
    if o.type in doctor._GEOM:
        ev = o.evaluated_get(dg)
        try:
            me = ev.to_mesh()
        except Exception:
            me = None
        try:
            if me is not None and len(me.polygons):
                if len(me.polygons) > MAX_POLYS:
                    raise _TooBig(len(me.polygons))
                return _Side(o, doctor._world(me, ev.matrix_world), None)
        finally:
            try:
                ev.to_mesh_clear()
            except Exception:
                pass
    return _Side(o, None, o.evaluated_get(dg).matrix_world.translation)


def _area_volume(g):
    """(area, volume or None if open) from the fan triangles of the world polygons."""
    pv, ps, lt, co = g.pv, g.ps, g.lt, g.co
    area = vol = 0.0
    for j in range(1, int(lt.max()) - 1):
        m = lt > j + 1
        s = ps[m]
        v0, v1, v2 = co[pv[s]], co[pv[s + j]], co[pv[s + j + 1]]
        area += float(np.linalg.norm(np.cross(v1 - v0, v2 - v0), axis=1).sum()) / 2
        vol += float(np.einsum("ij,ij->i", v0, np.cross(v1, v2)).sum()) / 6
    return area, (abs(vol) if g.closed() else None)


def _one(s):
    if s.g is None:
        return f"measure {s.name}: {s.o.type} at {_pt(s.co[0])}, no geometry"
    d = s.hi - s.lo
    area, vol = _area_volume(s.g)
    if vol is None:
        v = "volume - (open)"
    else:
        v = f"volume {vol:.3g} m3"
        if float(f"{vol:.3g}") < 1:
            v += f" ({vol * 1000:.4g} l)"
    return (f"measure {s.name}: dims {d[0]:.3g} x {d[1]:.3g} x {d[2]:.3g} m | {v} | area {area:.3g} m2 | "
            f"box {_pt(s.lo)} .. {_pt(s.hi)}")


def _reach(x, y):
    """Deepest strided vertex of x inside y's closed mesh: (depth, point) or (0.0, None)."""
    if y.g is None or not y.closed():
        return 0.0, None
    eps = 1e-6
    idx = np.flatnonzero(((x.co >= y.lo - eps) & (x.co <= y.hi + eps)).all(axis=1))
    idx = idx[::max(1, -(-len(idx) // SAMPLE))]
    best, at = 0.0, None
    tree = y.tree
    for i in idx.tolist():
        p = Vector(x.co[i].tolist())
        if doctor._inside_solid(tree, p):
            d = tree.find_nearest(p)[3]
            if d > best:
                best, at = d, p
    return best, at


def _gap(a, b):
    """(distance, point on a, point on b): the closest pair of surface points, refined between vertices."""
    if a.tree is None and b.tree is None:
        return float(np.linalg.norm(a.co[0] - b.co[0])), a.co[0], b.co[0]
    cands = []
    for s, t, flip in ((a, b, False), (b, a, True)):
        if t.tree is None:
            continue
        for p in doctor._sample(s.co, SAMPLE):
            loc, _n, _i, d = t.tree.find_nearest(p)
            if loc is not None:
                q = np.array(loc)
                cands.append((d, p, q) if not flip else (d, q, np.array(p)))
    best = heapq.nsmallest(KEEP, cands, key=lambda c: c[0])
    if a.tree is None or b.tree is None:
        d, p, q = best[0]
        return d, p, q
    out = None
    for d, p, q in best:
        p, q = Vector(p), Vector(q)
        for _ in range(REFINE):
            p2 = Vector(a.tree.find_nearest(q)[0])
            q2 = Vector(b.tree.find_nearest(p2)[0])
            d2 = (p2 - q2).length
            if d2 >= d:
                break
            gain, d, p, q = d - d2, d2, p2, q2
            if gain < 1e-9:
                break
        if out is None or d < out[0]:
            out = (d, p, q)
    return out


def _clear(a, b):
    """'boxes clear if a moves -X 100 mm': the shortest single-axis shift of a that separates the two boxes."""
    cands = []
    for k in range(3):
        cands.append((max(float(a.hi[k] - b.lo[k]), 0.0), k, "-"))   # a moves down the axis until a.hi meets b.lo
        cands.append((max(float(b.hi[k] - a.lo[k]), 0.0), k, "+"))   # a moves up the axis until a.lo meets b.hi
    d, k, sign = min(cands, key=lambda c: c[0])
    return f"boxes clear if {a.name} moves {sign}{'XYZ'[k]} {_len(d)}"


def _centre_in_both(a, b):
    """Boxes overlap by more than TOUCH on every axis and the overlap's centre lies inside both closed meshes."""
    ov = doctor._overlap((a.lo, a.hi), (b.lo, b.hi))
    if min(ov) <= TOUCH or not (a.closed() and b.closed()):
        return False
    c = Vector(((np.maximum(a.lo, b.lo) + np.minimum(a.hi, b.hi)) / 2).tolist())
    return doctor._inside_solid(a.tree, c) and doctor._inside_solid(b.tree, c)


def _two(a, b):
    head = f"measure {a.name} to {b.name}:"
    if a.g is None and b.g is None:
        return f"{head} distance {_len(float(np.linalg.norm(b.co[0] - a.co[0])))} | offset {_pt(b.co[0] - a.co[0])}"
    pairs = a.tree.overlap(b.tree) if a.g is not None and b.g is not None else []
    if pairs:
        crossing = doctor._crosses(a.g, b.g, pairs, 1e-6)
        (da, pa), (db, pb) = _reach(a, b), _reach(b, a)
        depth, at, x, y = (da, pa, a, b) if da >= db else (db, pb, b, a)
        if crossing or depth > TOUCH or _centre_in_both(a, b):
            if depth > TOUCH:
                return (f"{head} overlap {_len(depth)} deep ({x.name} reaches into {y.name} at {_pt(at)}) | "
                        f"{_clear(a, b)}")
            return f"{head} overlap, depth unknown ({_why(a, b)}) | {_clear(a, b)}"
    else:
        for x, y in ((a, b), (b, a)):   # no surfaces cross: is one inside the other?
            if y.closed() and doctor._inside_solid(y.tree, Vector(x.co[0].tolist())):
                return f"{head} {x.name} is inside {y.name}, {_len(_gap(a, b)[0])} from its surface"
        if a.g is not None and b.g is not None and _centre_in_both(a, b):   # coincident faces: no crossing pair
            return f"{head} overlap, depth unknown ({_why(a, b)}) | {_clear(a, b)}"
    d, p, q = _gap(a, b)
    if d <= TOUCH:
        return f"{head} touching at {_pt((np.asarray(p) + np.asarray(q)) / 2)}"
    return f"{head} gap {_len(d)} | closest {a.name} {_pt(p)} {b.name} {_pt(q)}"


def _why(a, b):
    return "open mesh" if not (a.closed() and b.closed()) else "shared faces"


def measure(a, b=None):
    """One line about object a, or about a and b (bpy.types.Object each)."""
    if b is not None and a == b:
        return f"measure: {a.name} given twice (measure two different objects)"
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    sides = []
    for o in (a,) if b is None else (a, b):
        try:
            sides.append(_side(o, dg))
        except _TooBig as e:
            return f"measure {o.name}: {e.args[0]:,} polygons is over the {MAX_POLYS:,} limit"
    return _one(sides[0]) if b is None else _two(*sides)
