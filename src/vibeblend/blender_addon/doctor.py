"""Scene doctor: spatial and setup mistakes that are hard to see in coordinates, reported as text.

check() looks for objects that float above or sink into the ground, interpenetrating meshes (exact,
triangle-level via BVH), objects resting on nothing, parts that touch nothing inside another object's bounding box
(contact by surface distance), loose pieces inside one mesh, coplanar faces of two objects facing the same way
(z-fighting), negative / non-uniform scale under scale-sensitive
modifiers, missing lights / camera / materials, camera inside geometry, suspicious sizes (unit
mistakes), materials that render magenta (missing images), black (nothing at the output), flat (no UVs) or
constant (texture Scale 0, unlinked Mapping, divide by 0), invisible (Alpha 0), wrong image colour spaces (also
inside nested node groups) and an estimate of the light at the subject. Each finding comes with a fix.
Bounding-box based where exactness does not matter.
"""
import math
import os
import re

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import compat
from .frameinfo import _is_flat_and_large

_GEOM = {"MESH", "CURVE", "SURFACE", "META", "FONT"}
_MAX_POLYS = 40000          # per object for exact intersection tests
_MAX_SURFACE = 3000         # surface contact tests per check (beyond: bounding boxes decide)
_MAX_ISLAND_POLYS = 20000   # loose-piece test per object
_SCALE_SENSITIVE = {"BEVEL", "SOLIDIFY", "WIREFRAME", "SCREW", "DISPLACE", "CAST"}


def _bbox(o, dg):
    ev = o.evaluated_get(dg)
    mw = ev.matrix_world
    pts = [mw @ Vector(c) for c in ev.bound_box]
    return Vector(tuple(min(p[i] for p in pts) for i in range(3))), Vector(tuple(max(p[i] for p in pts) for i in range(3)))


def _overlap(a, b):
    """Per-axis overlap of two (min, max) boxes (negative = gap)."""
    return [min(a[1][i], b[1][i]) - max(a[0][i], b[0][i]) for i in range(3)]


def _vol(b):
    return (b[1][0] - b[0][0]) * (b[1][1] - b[0][1]) * (b[1][2] - b[0][2])


class _Geo:
    """One evaluated mesh in world space: vertices (n, 3), polygon centres and unit normals (outward also under
    negative scale, where the BVH's winding normals point inward: flip -1), its box lo/hi, its corners (pv, ps, lt from
    _corners); the polygons as vertex index lists, the BVH and closedness are built on first use."""
    __slots__ = ("co", "cen", "nor", "flip", "lo", "hi", "pv", "ps", "lt", "_polys", "_tree", "_closed")

    @property
    def polys(self):
        if self._polys is None:
            pv, ps, lt = self.pv, self.ps, self.lt
            if (lt == lt[0]).all():
                self._polys = pv.reshape(len(ps), int(lt[0])).tolist()
            else:  # mixed sizes (triangle fans at poles, n-gons): one gather per size, kept in polygon order
                self._polys = [None] * len(ps)
                for k in np.unique(lt).tolist():
                    idx = np.flatnonzero(lt == k)
                    for j, r in zip(idx.tolist(), pv[ps[idx, None] + np.arange(k)].tolist()):
                        self._polys[j] = r
        return self._polys

    @property
    def tree(self):
        if self._tree is None:
            self._tree = BVHTree.FromPolygons(self.co.tolist(), self.polys, all_triangles=False)
        return self._tree

    def closed(self):
        """Every polygon edge used by exactly two polygons (computed on first use)."""
        if self._closed is None:
            nxt = np.arange(len(self.pv)) + 1
            nxt[self.ps + self.lt - 1] = self.ps   # each corner's next corner, wrapping round its polygon
            a, b = self.pv, self.pv[nxt]
            key = np.minimum(a, b).astype(np.int64) * len(self.co) + np.maximum(a, b)
            self._closed = bool(len(key)) and bool((np.unique(key, return_counts=True)[1] == 2).all())
        return self._closed


def _ints(me, name, domain, size, coll, prop):
    """Mesh me's int attribute `name` (Blender's own array: one copy) as C ints, else coll's prop (item by item)."""
    buf = np.empty(size, np.intc)
    at = me.attributes.get(name)
    if at is not None and at.domain == domain and at.data_type in ("INT", "INT32_2D"):
        at.data.foreach_get("value", buf)
    else:
        coll.foreach_get(prop, buf)
    return buf


def _corners(me):
    """(corner vertices in polygon order, polygon start offsets into them, polygon corner counts) of mesh me as int
    arrays. Reads the corner array itself where Blender exposes it (much faster than MeshLoop.vertex_index), and the
    counts from the offsets when polygons store their corners in order (always since Blender 3.6). The buffers are C
    ints (np.intc): foreach_get copies an array in one go only if the buffer's type code matches exactly, and np.int32
    is a C long ('l') on Windows, which drops it to a per-item copy (~150x slower)."""
    nl, n = len(me.loops), len(me.polygons)
    vi = _ints(me, ".corner_vert", "CORNER", nl, me.loops, "vertex_index")
    ls = np.empty(n, np.intc)
    me.polygons.foreach_get("loop_start", ls)
    if n and ls[0] == 0 and (ls[1:] > ls[:-1]).all():
        return vi, ls, np.diff(np.append(ls, nl)).astype(np.intc)
    lt = np.empty(n, np.intc)
    me.polygons.foreach_get("loop_total", lt)
    st = np.cumsum(lt) - lt
    return vi[np.repeat(ls, lt) + np.arange(int(lt.sum())) - np.repeat(st, lt)], st.astype(np.intc), lt


def _world(me, mw):
    """_Geo of mesh me (at least one polygon) under matrix mw."""
    g = _Geo()
    m = np.array(mw, np.float64)
    m3, t = m[:3, :3], m[:3, 3]
    n = len(me.polygons)
    co = np.empty(3 * len(me.vertices), np.float32)
    pos = me.attributes.get("position")
    if pos is not None and pos.domain == "POINT" and pos.data_type == "FLOAT_VECTOR":
        pos.data.foreach_get("vector", co)
    else:
        me.vertices.foreach_get("co", co)
    g.co = co.reshape(-1, 3) @ m3.T + t
    g.pv, g.ps, g.lt = pv, ps, lt = _corners(me)
    g.cen = np.add.reduceat(g.co[pv], ps, axis=0) / lt[:, None]   # the mean of the corners, as MeshPolygon.center
    nor = np.empty(3 * n, np.float32)
    pn = getattr(me, "polygon_normals", None)   # Blender 4.1+: the cached array, much faster than MeshPolygon.normal
    (pn if pn is not None else me.polygons).foreach_get("vector" if pn is not None else "normal", nor)
    det = np.linalg.det(m3)
    nor = nor.reshape(-1, 3) @ (np.linalg.inv(m3) if abs(det) > 1e-12 else m3.T)  # rows: n @ M^-1 = (M^-T n)^T
    g.nor = nor / np.maximum(np.linalg.norm(nor, axis=1), 1e-12)[:, None]
    g.flip = -1.0 if det < 0 else 1.0
    g.lo, g.hi = g.co.min(axis=0), g.co.max(axis=0)
    g._polys = g._tree = g._closed = None
    return g


def _geo(o, dg):
    """_Geo of o's evaluated mesh (None if it has no faces or more than _MAX_POLYS)."""
    ev = o.evaluated_get(dg)
    try:
        me = ev.to_mesh()
    except Exception:
        return None
    try:
        if me is None or not len(me.polygons) or len(me.polygons) > _MAX_POLYS:
            return None
        return _world(me, ev.matrix_world)
    finally:
        try:
            ev.to_mesh_clear()
        except Exception:
            pass


def _sample(a, k):
    """Up to k evenly strided rows of the array a, as lists."""
    return a[::max(1, -(-len(a) // k))].tolist()


def _surface_gap(a, b, ta, tb, tol, limit=2000):
    """Smallest distance between two mesh surfaces: 0 if they cross or touch (BVH overlap), else measured from up to
    `limit` evenly strided vertices of each (a, b: world-space (n, 3) arrays) to the other's BVH (ta, tb), so a vertex
    resting on a face counts either way round. Stops once within tol. Pass the smaller mesh first."""
    if ta.overlap(tb):
        return 0.0
    best = math.inf
    for pts, t in ((a, tb), (b, ta)):
        for p in _sample(pts, limit):
            hit = t.find_nearest(p, best)
            if hit[0] is not None and hit[3] < best:
                best = hit[3]
                if best <= tol:
                    return best
    return best


def _crosses(a, b, hits, eps, limit=2000):
    """True if a polygon pair from the BVH overlap of a and b (_Geo) really crosses: each has vertices on both sides
    of the other's plane. Surfaces that only touch (a shared plane, an edge or a vertex lying on a face) do not."""
    for i, j in hits[:limit]:
        pi, pj = a.co[a.polys[i]], b.co[b.polys[j]]
        di = (pi - pj[0]) @ b.nor[j]
        if di.min() < -eps and di.max() > eps:
            dj = (pj - pi[0]) @ a.nor[i]
            if dj.min() < -eps and dj.max() > eps:
                return True
    return False


def _sheet(ba, bb, tol):
    """Whether one of two boxes that only touch (min axis overlap <= tol) is a sheet (thinner than tol on an axis): only
    then can the pair hold coplanar faces facing the same way. Two solids resting on or beside each other meet face to
    face at the touching plane (a closed part's faces there point away from it: opposite normals), so a pair of
    non-sheets is not tested and needs no mesh reads. Limitation: an open or inside-out non-sheet whose faces in the
    touching plane face the same way as the other's (a single-sided shell with inward normals standing on a box) is
    not reported; inside-out closed meshes get their own line."""
    return min(min(b[1][k] - b[0][k] for k in range(3)) for b in (ba, bb)) <= tol


def _coplanar(a, b, ta, tb, tol, limit=2000):
    """How many polygons of the smaller of a, b (_Geo; up to `limit` evenly strided centres) lie on a face of the other
    that faces the same way (z-fighting). Faces touching face to face (opposite normals) are contact, and so is a
    closed part inside an open shell (bowl, box without a lid) whose outer faces it meets from the inside."""
    if np.linalg.norm(b.hi - b.lo) < np.linalg.norm(a.hi - a.lo):
        a, b, ta, tb = b, a, tb, ta
    # A closed part's coplanar same-facing face always lies on the back side of the other's face (its volume is behind
    # it). Behind a single-sided open shell that is the shell's inner side: a cup standing on a bowl's bottom meets it
    # face to face. Limitation: such a pair is skipped whole, so a closed part flush with the inside of any open mesh
    # whose box holds its centre (a thin-shell shelf, an open import) is not reported even where it would flicker from
    # outside. Open parts (decals, planes) are always tested.
    if a.closed() and not b.closed():
        c = (a.lo + a.hi) / 2
        if ((b.lo + tol < c) & (c < b.hi - tol)).all():
            return 0
    eps = max(1e-5, 0.01 * tol)
    step = max(1, -(-len(a.cen) // limit))
    n = 0
    for c, na in zip(a.cen[::step].tolist(), a.nor[::step].tolist()):
        loc, nb, _i, _d = tb.find_nearest(c, eps)
        if loc is not None and (na[0] * nb[0] + na[1] * nb[1] + na[2] * nb[2]) * b.flip > 0.9998:
            n += 1
    return n


def _labels(a, b, nv):
    """Vertex -> a root vertex of its component, for the graph on nv vertices with the edges a[i]-b[i] (int arrays).
    Union-find: plain Python for small graphs (numpy's per-call overhead), else numpy: roots hook to the smaller root,
    then pointer jumping."""
    if len(a) <= 512:
        par = list(range(nv))

        def find(x):
            while par[x] != x:
                par[x] = par[par[x]]
                x = par[x]
            return x

        for x, y in zip(a.tolist(), b.tolist()):
            rx, ry = find(x), find(y)
            if rx != ry:
                par[max(rx, ry)] = min(rx, ry)
        return np.array([find(x) for x in range(nv)])
    a, b, lab = a.astype(np.intp, copy=False), b.astype(np.intp, copy=False), np.arange(nv)  # intp: faster gathers
    while True:
        ra, rb = lab[a], lab[b]
        if (ra == rb).all():
            return lab
        m = np.minimum(ra, rb)
        np.minimum.at(lab, ra, m)
        np.minimum.at(lab, rb, m)
        while True:
            nxt = lab[lab]
            if (nxt == lab).all():
                break
            lab = nxt


def _island_count(me):
    """Number of islands (polygons connected over shared vertices) of mesh me, from the vertex pairs of its polygons'
    edges: two arrays copied in one go each, no polygon offsets needed; loose edges and vertices are left out."""
    ne = len(me.edges)
    ev = _ints(me, ".edge_verts", "EDGE", 2 * ne, me.edges, "vertices").astype(np.intp)
    a, b = ev[0::2], ev[1::2]
    used = np.zeros(ne, bool)
    used[_ints(me, ".corner_edge", "CORNER", len(me.loops), me.loops, "edge_index").astype(np.intp)] = True
    if not used.all():  # loose edges (in no polygon) join no islands
        keep = np.flatnonzero(used)
        a, b = a[keep], b[keep]
    if not len(a):
        return 0
    r = _labels(a, b, len(me.vertices))[a]
    return 1 if (r == r[0]).all() else len(np.unique(r))


def _islands(vi, ls, lt, nv):
    """(count, polygon -> island, vertex -> island or -1) of a mesh with nv vertices and the corners vi, ls, lt from
    _corners: polygons connected over shared vertices (every corner joined to its polygon's first)."""
    lab = _labels(vi, vi[np.repeat(ls, lt)], nv)
    roots, pisl = np.unique(lab[vi[ls]], return_inverse=True)
    idx = np.full(nv, -1)
    idx[roots] = np.arange(len(roots))
    visl = np.full(nv, -1)
    visl[vi] = idx[lab[vi]]
    return len(roots), pisl.reshape(-1), visl


def _loose(o, dg, tol, others, boxes, geo, mounted, under, adrift=False, known=None):
    """'{o}: k loose pieces (f faces) d mm off the rest' if islands of o's evaluated mesh (2-50 islands, up to
    _MAX_ISLAND_POLYS polygons) touch neither the main part (the group of touching islands holding the one with the
    biggest box) nor another object in `others`, nor rest on a floor / wall / ceiling; None otherwise. Islands or
    objects whose boxes only touch (min axis overlap <= tol) touch, like the model contacts in check().
    geo(q): _Geo of another object or None (box rule); mounted(mn, mx) / under(mn, mx): check()'s support tests.
    adrift: o's model already got a "floats" / "touches nothing" line; then a main part that is not held either
    means the whole object drifts, and that line says it. known: o's _Geo if check() already built it (no re-read)."""
    ev = o.evaluated_get(dg)
    try:  # the evaluated mesh as it is (no to_mesh): count islands from its edges, copy and label only for 2-50
        me = ev.data
        if not 2 <= len(me.polygons) <= _MAX_ISLAND_POLYS or not 2 <= _island_count(me) <= 50:
            return None
        g = known if known is not None else _world(me, ev.matrix_world)
    except Exception:
        return None
    k, pisl, visl = _islands(g.pv, g.ps, g.lt, len(g.co))
    if not 2 <= k <= 50:
        return None
    cl = g.co.tolist()
    isl = []  # (vertices, BVH, faces, box) per island
    for i in range(k):
        vs = g.co[visl == i]
        ps = np.flatnonzero(pisl == i).tolist()
        isl.append((vs, BVHTree.FromPolygons(cl, [g.polys[p] for p in ps], all_triangles=False), len(ps),
                    (Vector(vs.min(axis=0).tolist()), Vector(vs.max(axis=0).tolist()))))
    par = list(range(k))

    def find(i):
        while par[i] != i:
            par[i] = par[par[i]]
            i = par[i]
        return i

    for i in range(k):  # islands that touch each other form groups
        for j in range(i + 1, k):
            d = min(_overlap(isl[i][3], isl[j][3]))
            if find(i) != find(j) and d >= -tol and \
                    (d <= tol or _surface_gap(isl[i][0], isl[j][0], isl[i][1], isl[j][1], tol, 500) <= tol):
                par[find(i)] = find(j)
    main = find(max(range(k), key=lambda i: (_vol(isl[i][3]), (isl[i][3][1] - isl[i][3][0]).length)))
    ob = boxes[o.name]
    near = [q for q in others if q is not o and min(_overlap(boxes[q.name], ob)) >= -tol]

    def held(i):  # touches another object, or rests on a floor / wall / ceiling
        vs, t, _n, (mn, mx) = isl[i]
        u = under(mn, mx)
        if mounted(mn, mx) or (u is not None and u[0] <= u[1]):
            return True
        for q in near:
            d = min(_overlap(boxes[q.name], (mn, mx)))
            if -tol <= d <= tol:
                return True
            if d > tol:
                gq = geo(q)
                if gq is None or _surface_gap(vs, gq.co, t, gq.tree, tol, 500) <= tol:
                    return True
        return False

    groups = {}
    for i in range(k):
        groups.setdefault(find(i), []).append(i)
    loose = []
    for r, grp in groups.items():
        if r != main and not any(held(i) for i in grp):
            loose += grp
    mains = groups[main]
    if not loose or (adrift and not any(held(i) for i in mains)):
        return None
    mt = isl[mains[0]][1] if len(mains) == 1 else BVHTree.FromPolygons(
        cl, [g.polys[p] for p in np.flatnonzero(np.isin(pisl, mains)).tolist()], all_triangles=False)
    mv = g.co[np.isin(visl, mains)]
    gap = min(_surface_gap(isl[i][0], mv, isl[i][1], mt, 0.0, 500) for i in loose)
    n, faces = len(loose), sum(isl[i][2] for i in loose)
    return (f"{o.name}: {n} loose piece{'s' if n != 1 else ''} ({faces} face{'s' if faces != 1 else ''}) "
            f"{gap * 1000:.0f} mm off the rest -> close the gap or split it off")


def _root(o):
    while o.parent is not None:
        o = o.parent
    return o


def _is_terrain(o, box, ref):
    """Wide, low mesh much larger than the typical object: terrain, stage, slab floor, road."""
    if o.type != "MESH":
        return False
    e = box[1] - box[0]
    m = min(e.x, e.y)
    return m > 0 and e.z <= 0.2 * m and max(e.x, e.y) >= 4 * ref


def _horizontal(box):
    e = box[1] - box[0]
    return e.z <= 0.2 * min(e.x, e.y)


def _visible_geometry(sc):
    return [o for o in sc.objects if o.type in _GEOM and o.visible_get() and not o.hide_render and not o.get("vb_gen")]


def _grounds(vis, boxes, src):
    """(reference size, grounds) of the visible geometry vis: planes and backdrops much larger than the median
    object, and terrain. boxes: world boxes by name; src: instance templates (not counted for the median)."""
    dims = sorted(max(o.dimensions) for o in vis if o not in src) or [1.0]
    ref = dims[(len(dims) - 1) // 2]
    return ref, [o for o in vis if len(vis) > 1 and
                 (_is_flat_and_large(o.dimensions, ref) or _is_terrain(o, boxes[o.name], ref))]


def floor_z(sc=None, skip=()):
    """Lowest z of the floors check() finds (horizontal grounds; names in skip are no floor), None without one."""
    sc = sc or bpy.context.scene
    dg = bpy.context.evaluated_depsgraph_get()
    vis = _visible_geometry(sc)
    boxes = {o.name: _bbox(o, dg) for o in vis}
    _, grounds = _grounds(vis, boxes, _instance_sources())
    zs = [boxes[g.name][0].z for g in grounds if g.name not in skip and _horizontal(boxes[g.name])]
    return min(zs) if zs else None


def surface_z(t, x, y, dg=None):
    """(height, slope tan) of t's evaluated surface below (x, y) via a downward ray; None if it misses.

    Non-mesh objects fall back to their bounding-box top."""
    dg = dg or bpy.context.evaluated_depsgraph_get()
    ev = t.evaluated_get(dg)
    mw = ev.matrix_world
    top = max((mw @ Vector(c)).z for c in ev.bound_box)
    try:
        inv = mw.inverted()
        ok, loc, nor, _i = t.ray_cast(inv @ Vector((x, y, top + 1.0)),
                                      (inv.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized(), depsgraph=dg)
    except Exception:
        return (top, 0.0) if t.type != "MESH" else None
    if not ok:
        return None
    n = (inv.transposed().to_3x3() @ nor).normalized()
    nz = abs(n.z)
    return (mw @ loc).z, (max(0.0, 1.0 - nz * nz) ** 0.5) / max(nz, 1e-3)


def _inside_solid(tree, p):
    """p inside a closed, outward-facing mesh: rays leave through back faces (open bowls/rooms: no)."""
    for d in (Vector((0.0, 0.0, 1.0)), Vector((1.0, 0.0, 0.0))):
        loc, nor, _i, _d = tree.ray_cast(p, d)
        if loc is None or nor.dot(d) <= 0:
            return False
    return True


def _base(n):
    return re.sub(r"\.\d{3,}$", "", n)


def _first_colls():
    """Object name -> its first collection, like Object.users_collection[0] but O(n) for the whole scene
    (users_collection is pure Python and scans every collection on each call: O(n^2) over a scene)."""
    fc = {}
    for c in bpy.data.collections:
        for o in c.objects:
            fc.setdefault(o.name, c)
    for s in bpy.data.scenes:
        for o in s.collection.objects:
            fc.setdefault(o.name, s.collection)
    return fc


def _same_model(a, b, model_colls, fc):
    """Parts of one model built from primitives (legs + top, snowman balls), not two separate things.
    model_colls: collections small enough to stand for one model (not the default catch-all one)."""
    ba, bb = _base(a.name), _base(b.name)
    if ba == bb:
        return False  # copies (Chair, Chair.001) are separate things
    ca, cb = fc.get(a.name), fc.get(b.name)
    if ca is not None and ca == cb and ca in model_colls:
        return True
    return len(os.path.commonprefix([ba, bb])) >= 4


def _instance_sources():
    """Objects used as instance templates (GN Object/Collection Info, GN modifier inputs, particles): these
    are usually parked out of sight on purpose."""
    objs, colls = set(), set()
    for ng in bpy.data.node_groups:
        for n in getattr(ng, "nodes", ()):
            if n.bl_idname in ("GeometryNodeObjectInfo", "GeometryNodeCollectionInfo"):
                v = getattr(n.inputs[0], "default_value", None)
                (objs if isinstance(v, bpy.types.Object) else colls).add(v)
    for o in bpy.data.objects:
        for m in o.modifiers:
            if m.type == "NODES":
                try:
                    vals = [v for _it, v in compat.gn_inputs(m)]
                except Exception:
                    vals = []
                for v in vals:
                    if isinstance(v, bpy.types.Object):
                        objs.add(v)
                    elif isinstance(v, bpy.types.Collection):
                        colls.add(v)
            elif m.type == "PARTICLE_SYSTEM":
                st = m.particle_system.settings
                objs.add(st.instance_object)
                colls.add(st.instance_collection)
        if o.instance_type == "COLLECTION":
            colls.add(o.instance_collection)
    for c in colls:
        if isinstance(c, bpy.types.Collection):
            objs.update(c.all_objects)
    objs.discard(None)
    return objs


def _orientation(me, max_polys=20000):
    """'inside out' / 'flipped faces' for a closed mesh with wrong normals, '' if fine, None if open or too big."""
    n = len(me.polygons)
    if n < 4 or n > max_polys:
        return None
    vi = [0] * len(me.loops)
    me.loops.foreach_get("vertex_index", vi)
    ls = [0] * n
    me.polygons.foreach_get("loop_start", ls)
    lt = [0] * n
    me.polygons.foreach_get("loop_total", lt)
    und, seen, dup = {}, set(), False
    for p in range(n):
        s, t = ls[p], lt[p]
        for k in range(t):
            a, b = vi[s + k], vi[s + (k + 1) % t]
            e = (a, b) if a < b else (b, a)
            und[e] = und.get(e, 0) + 1
            if (a, b) in seen:
                dup = True
            seen.add((a, b))
    if any(c != 2 for c in und.values()):
        return None  # open or non-manifold: inside/outside is undefined
    if dup:
        return "flipped faces"
    co = [0.0] * (3 * len(me.vertices))
    me.vertices.foreach_get("co", co)
    vol = 0.0
    for p in range(n):
        s, t = ls[p], lt[p]
        i0 = 3 * vi[s]
        x0, y0, z0 = co[i0], co[i0 + 1], co[i0 + 2]
        for k in range(1, t - 1):
            i1, i2 = 3 * vi[s + k], 3 * vi[s + k + 1]
            x1, y1, z1 = co[i1] - x0, co[i1 + 1] - y0, co[i1 + 2] - z0
            x2, y2, z2 = co[i2] - x0, co[i2 + 1] - y0, co[i2 + 2] - z0
            vol += x0 * (y1 * z2 - z1 * y2) + y0 * (z1 * x2 - x1 * z2) + z0 * (x1 * y2 - y1 * x2)
    return "inside out" if vol < 0 else ""


def _closed(me, max_polys=20000):
    """True / False for meshes up to max_polys (every edge used by exactly two faces), None if too big."""
    if len(me.polygons) > max_polys:
        return None
    if not me.polygons:
        return False
    cnt = [0] * len(me.edges)
    ei = [0] * len(me.loops)
    me.loops.foreach_get("edge_index", ei)
    for e in ei:
        cnt[e] += 1
    return all(c == 2 for c in cnt if c)  # loose edges (no faces) do not open a surface


def _num(v):
    v = round(v, 4)
    return f"{v:.4g}" if v else "0"


def _names(ns, k=4):
    ns = sorted(ns)
    return ", ".join(ns[:k]) + (f" +{len(ns) - k}" if len(ns) > k else "")


INTENTS = ("overlap", "float", "inside")  # values of the custom property vb_ok (comma separated), set by vb.intend


def _intents(o, cache=None):
    """The known vb_ok values of o and all its ancestors (children inherit); cache: name -> result, per check()."""
    if cache is not None and o.name in cache:
        return cache[o.name]
    got, q = set(), o
    while q is not None:
        v = q.get("vb_ok")
        if v:
            got.update(k for k in re.split(r"[,\s]+", str(v).lower()) if k in INTENTS)
        q = q.parent
    got = frozenset(got)
    if cache is not None:
        cache[o.name] = got
    return got


def _at(v):
    return "(" + ", ".join(f"{round(c, 2) + 0.0:.2f}" for c in v) + ")"


def _same_geo(a, b):
    if a.type != "MESH" or b.type != "MESH":
        return False
    return a.data == b.data or (len(a.data.vertices) == len(b.data.vertices) and len(a.data.polygons) == len(b.data.polygons))


def check(objs=None, tol=None, quick=False, mats=None):
    """Return a text report of likely mistakes. objs: limit to these objects (names/globs/objects).

    quick: only spatial problems of `objs` plus material problems of `mats` (names), no notes
    (used after each exec for new / moved objects and new / edited materials)."""
    sc = bpy.context.scene
    dg = bpy.context.evaluated_depsgraph_get()
    src = _instance_sources()
    vis = _visible_geometry(sc)
    focus = None
    if objs is not None:
        from .capture import resolve_targets
        focus = {o.name for o in resolve_targets(objs)} if objs else set()
    boxes = {o.name: _bbox(o, dg) for o in vis}
    ref, grounds = _grounds(vis, boxes, src)
    tol = tol if tol is not None else max(0.002, 0.005 * ref)
    # instance templates parked out of sight are skipped, but a terrain that GN scatters on stays a ground
    allgeo = [o for o in vis if o not in src or o in grounds]
    gnames = {o.name for o in grounds}
    floors = [g for g in grounds if _horizontal(boxes[g.name])]
    walls = [g for g in grounds if g not in floors]
    things = [o for o in allgeo if o.name not in gnames]
    out, notes = [], []
    skipped = []  # lines dropped because the object says it is intended (vb_ok): listed in one note
    icache = {}

    def ok(kind, *os_):
        return any(kind in _intents(q, icache) for q in os_)

    trees = {}
    master = sc.collection
    ccount = {}
    fc = _first_colls()
    for o in things:
        c = fc.get(o.name)
        if c is not None:
            ccount[c] = ccount.get(c, 0) + 1
    # the default / catch-all collection is no model boundary
    models_colls = {c for c, k in ccount.items() if c != master and k <= max(2, 0.4 * len(things))}

    def root(o):  # nearest ancestor that is not a ground (things parented to the floor stay separate)
        while o.parent is not None and o.parent.name not in gnames:
            o = o.parent
        return o

    def want(o):
        return focus is None or o.name in focus

    def geo(o):
        if o.name not in trees:
            trees[o.name] = _geo(o, dg) if o.type == "MESH" else None
        return trees[o.name]

    def tree(o):
        g = geo(o)
        return g.tree if g is not None else None

    def mounted(mn, mx):  # on a wall / hanging from a ceiling
        return any(min(_overlap(boxes[w.name], (mn, mx))) >= -tol for w in walls) or \
            any(abs(mx.z - boxes[g.name][0].z) <= tol and min(_overlap(boxes[g.name], (mn, mx))[:2]) > 0 for g in floors)

    def under(mn, mx):
        """(gap, allowed gap, surface height, floor) of the floor under the box mn..mx, None if there is none."""
        cx, cy, h = (mn.x + mx.x) / 2, (mn.y + mx.y) / 2, mx.z - mn.z
        found = []
        for g in floors:
            gb = boxes[g.name]
            if not (gb[0].x - tol <= cx <= gb[1].x + tol and gb[0].y - tol <= cy <= gb[1].y + tol):
                continue
            r = surface_z(g, cx, cy, dg)
            if r is not None:
                found.append((r[0], r[1], g))
        if not found:
            return None
        below = [x for x in found if x[0] <= mn.z + 0.5 * h + tol]   # floors under the object (not ceilings)
        s, tan, g = max(below, key=lambda x: x[0]) if below else min(found, key=lambda x: x[0])
        return mn.z - s, tol + 0.5 * max(mx.x - mn.x, mx.y - mn.y) * min(tan, 2.0), s, g

    # -- contacts: parts that touch (or share a parent) form one model that rests or floats as a whole --
    uf = {}

    def find(k):
        uf.setdefault(k, k)
        while uf[k] != k:
            uf[k] = uf[uf[k]]
            k = uf[k]
        return k

    def union(a, b):
        uf[find(a)] = find(b)

    pairs, cand = [], []
    order = sorted(things, key=lambda o: boxes[o.name][0].x)  # sweep along x: O(n log n + contacts)
    for i, a in enumerate(order):
        ba = boxes[a.name]
        find(root(a).name)
        for b in order[i + 1:]:
            bb = boxes[b.name]
            if bb[0].x > ba[1].x + tol:
                break
            ov = _overlap(ba, bb)
            if min(ov) < -tol or root(a) is root(b):
                continue
            cand.append((a, b, ov))
            if min(ov) > tol and (want(a) or want(b)):
                pairs.append((a, b, ov))
    # Boxes that only touch (min axis overlap <= tol) are in contact, as before: crossed beams or a plank on a log
    # touch where no vertex comes near the other surface. Where boxes really overlap, meshes touch only if their
    # surfaces come within tol (a cup inside a bowl's box touches nothing). Non-mesh objects, meshes too big for a
    # BVH and pairs over budget keep the box rule; a quick / focused check only measures pairs with a wanted object.
    # contact: mesh pairs that may share faces (coplanar test below): touching boxes only with a sheet (_sheet)
    near, contact, nsurf = {}, [], _MAX_SURFACE
    for a, b, ov in cand:
        mesh = a.type == "MESH" and b.type == "MESH"
        if min(ov) <= tol:
            union(root(a).name, root(b).name)
            if mesh and _sheet(boxes[a.name], boxes[b.name], tol):
                contact.append((a, b))
            continue
        ga = gb = None
        if mesh and nsurf > 0 and (want(a) or want(b)):
            ga, gb = geo(a), geo(b)
        if ga is None or gb is None:
            union(root(a).name, root(b).name)
            continue
        nsurf -= 1
        sa, sb = (ga, gb) if np.linalg.norm(ga.hi - ga.lo) <= np.linalg.norm(gb.hi - gb.lo) else (gb, ga)
        gap = _surface_gap(sa.co, sb.co, sa.tree, sb.tree, tol)
        if gap <= tol:
            union(root(a).name, root(b).name)
            contact.append((a, b))
        else:
            near.setdefault(a.name, []).append((b, gap))
            near.setdefault(b.name, []).append((a, gap))

    # -- resting / floating / sinking against floors (raycast: works on terrain and slabs too) --
    models = {}
    live = None if focus is None else {find(root(o).name) for o in things if want(o)}
    for o in things:
        k = find(root(o).name)
        if live is not None and k not in live:
            continue  # quick / focused check: skip models without a wanted object
        m = models.setdefault(k, {"members": [], "rest": False, "gap": None})
        m["members"].append(o)
        mn, mx = boxes[o.name]
        if mounted(mn, mx):
            m["rest"] = True
        u = under(mn, mx)
        if u is None:
            continue
        gap, allow, s, g = u
        flat = (boxes[g.name][1].z - boxes[g.name][0].z) <= tol
        fix_to = f"z={_num(s)}" if flat else f"on='{g.name}'"
        if gap < -allow:
            m["rest"] = True
            if not want(o):
                continue
            if ok("overlap", o):
                skipped.append(f"{o.name} sinks into {g.name} at {_at(Vector(((mn.x + mx.x) / 2, (mn.y + mx.y) / 2, mn.z)))}")
                continue
            what = f"sinks {-gap:.3g}m into {g.name}" if mx.z > s else f"is entirely below {g.name}"
            out.append(f"{o.name} {what} -> vb.ground('{root(o).name}', {fix_to})"
                       + (" (moves its parent with all children)" if root(o) is not o else ""))
        elif gap <= allow:
            m["rest"] = True
        elif m["gap"] is None or gap < m["gap"][0]:
            m["gap"] = (gap, g.name, fix_to)
    adrift = set()  # models reported as floating / touching nothing
    for k, m in models.items():
        if m["rest"] or not any(want(o) for o in m["members"]):
            continue
        # a part inside another object's box that touches nothing (does not depend on a floor existing); one hidden
        # inside a closed solid is reported as "inside" below
        best, hidden = None, False
        for o in m["members"]:
            ob = boxes[o.name]
            c = (ob[0] + ob[1]) / 2
            vo = _vol(ob)
            for p, gap in near.get(o.name, ()):
                pb = boxes[p.name]
                if find(root(p).name) == k or _vol(pb) <= vo or not all(pb[0][i] < c[i] < pb[1][i] for i in range(3)):
                    continue
                if all(ob[0][i] >= pb[0][i] - tol and ob[1][i] <= pb[1][i] + tol for i in range(3)) \
                        and _inside_solid(tree(p), c):
                    hidden = True
                elif best is None or gap < best[0]:
                    best = (gap, o.name, p.name, o)
        if hidden:
            continue
        if best is not None and (m["gap"] is None or m["gap"][0] >= best[0] - tol):  # (a closer floor: "floats")
            gap, part, other, po = best
            adrift.add(k)
            if ok("float", po):
                skipped.append(f"{part} touches nothing at {_at((boxes[part][0] + boxes[part][1]) / 2)}")
                continue
            out.append(f"{part} touches nothing: {gap * 1000:.0f} mm from {other} (inside its bounding box) "
                       f"-> move it to touch {other}")
            continue
        if m["gap"] is None:
            continue
        adrift.add(k)
        gap, gname, fix_to = m["gap"]
        if ok("float", *m["members"]):
            low = min(m["members"], key=lambda q: boxes[q.name][0].z)
            lb = boxes[low.name]
            at = _at(Vector(((lb[0].x + lb[1].x) / 2, (lb[0].y + lb[1].y) / 2, lb[0].z)))
            skipped.append(f"{_names(o.name for o in m['members'])} float{'s' if len(m['members']) == 1 else ''} at {at}")
            continue
        mem = sorted({root(o).name for o in m["members"]})  # move roots; children follow
        if len(m["members"]) == 1:
            n = m["members"][0].name
            why = "ok if flying or supports come next" if quick else "fine if hanging/flying"
            out.append(f"{n} floats {gap:.3g}m above {gname} ({why}) -> vb.ground('{mem[0]}', {fix_to})"
                       + (" or vb.place_on(...)" if fix_to.startswith("z") else "") + f"; intended: vb.intend('{n}', 'float')")
        else:
            lst = ", ".join(repr(n) for n in sorted(mem)) if len(mem) <= 8 else None
            fix = f"vb.ground([{lst}], {fix_to}, group=True)" if lst else f"move them down {gap:.3g}m together"
            out.append(f"{_names(o.name for o in m['members'])} (touching each other) float {gap:.3g}m above {gname} -> {fix}")

    # -- interpenetration (exact where possible) --
    hits = []
    joints = 0
    copies = {}  # base name -> [pairs, size]: overlapping copies of one object (dense scatter)
    told = set()  # pairs reported as duplicates / overlaps: no coplanar line on top
    eps = max(1e-5, 0.01 * tol)
    pairs.sort(key=lambda x: _base(x[0].name) == _base(x[1].name))  # distinct objects get the exact tests first
    rest = pairs[400:]
    def ovmid(a, b):  # centre of the boxes' overlap
        ba, bb = boxes[a.name], boxes[b.name]
        return Vector(tuple((max(ba[0][k], bb[0][k]) + min(ba[1][k], bb[1][k])) / 2 for k in range(3)))

    def copies_skipped(a, b):  # overlapping copies the user marked as intended
        if not ok("overlap", a, b):
            return False
        skipped.append(("copies", _base(a.name), f"'{_base(a.name)}' copies overlap at {_at(ovmid(a, b))}"))
        return True

    for a, b, ov in pairs[:400]:
        ba, bb = boxes[a.name], boxes[b.name]
        if all(abs(ba[j][k] - bb[j][k]) <= tol for j in (0, 1) for k in range(3)) and _same_geo(a, b):
            told.add((a.name, b.name))
            if not quick:  # after an exec the diff already flags these with !overlaps
                old, new_ = sorted((a.name, b.name))
                out.append(f"{new_} is an exact duplicate of {old} at the same spot (z-fighting) -> vb.delete('{new_}')")
            continue
        hit = None
        if a.type == "MESH" and b.type == "MESH":
            ga, gb = geo(a), geo(b)
            if ga is not None and gb is not None:
                hit = _crosses(ga, gb, ga.tree.overlap(gb.tree), eps)  # touching surfaces do not intersect
        if hit is False:
            # no surface crossing: one may be hidden inside the other (closed solids only; bowls/rooms are fine)
            a_in_b = all(ba[0][k] >= bb[0][k] - tol and ba[1][k] <= bb[1][k] + tol for k in range(3))
            b_in_a = all(bb[0][k] >= ba[0][k] - tol and bb[1][k] <= ba[1][k] + tol for k in range(3))
            if a_in_b or b_in_a:
                small, big = (a, b) if a_in_b else (b, a)
                sb = boxes[small.name]
                if _inside_solid(tree(big), (sb[0] + sb[1]) / 2):
                    told.add((a.name, b.name))
                    if ok("inside", small, big):
                        skipped.append(f"{small.name} inside {big.name} at {_at((sb[0] + sb[1]) / 2)}")
                    else:
                        out.append(f"{small.name} is inside {big.name} (hidden?) -> intended: vb.intend('{small.name}', 'inside')")
                continue
            # coplanar faces / shared edges (equal boxes offset along one axis) defeat the triangle test:
            # the centre of the overlap region lying inside both solids means the volumes intersect
            mid = Vector(tuple((max(ba[0][k], bb[0][k]) + min(ba[1][k], bb[1][k])) / 2 for k in range(3)))
            if not (_inside_solid(tree(a), mid) and _inside_solid(tree(b), mid)):
                continue
            hit = True
        depth = min(ov)
        if _base(a.name) == _base(b.name):
            told.add((a.name, b.name))
            if copies_skipped(a, b):
                continue
            c = copies.setdefault(_base(a.name), [0, 0.0])
            c[0] += 1
            c[1] = max(c[1], max(a.dimensions), max(b.dimensions))
            continue
        if _same_model(a, b, models_colls, fc) and depth < 0.25 * min(max(a.dimensions), max(b.dimensions)):
            joints += 1
            continue
        told.add((a.name, b.name))
        if ok("overlap", a, b):
            x, y = sorted((a.name, b.name))
            skipped.append(f"{x} overlaps {y} at {_at(ovmid(a, b))}")
            continue
        hits.append((depth, a.name, "intersects" if hit else "bbox-overlaps", b.name))
    hits.sort(reverse=True)  # deepest first
    for depth, an, kind, bn in hits[:8]:
        out.append(f"{an} {kind} {bn} (overlap {depth:.3g}m) -> move apart or vb.place_on(); "
                   f"intended: vb.intend('{an}', 'overlap')")
    more = max(0, len(hits) - 8) + sum(1 for a, b, _ov in rest
                                       if _base(a.name) != _base(b.name) and not ok("overlap", a, b))
    if more > 0:
        out.append(f"... +{more} more overlapping pairs")
    for a, b, _ov in rest:
        if _base(a.name) == _base(b.name) and not copies_skipped(a, b):
            c = copies.setdefault(_base(a.name), [0, 0.0])
            c[0] += 1
            c[1] = max(c[1], max(a.dimensions), max(b.dimensions))
    for base, (n, size) in sorted(copies.items(), key=lambda x: -x[1][0]):
        out.append(f"{n} overlapping pair{'s' if n > 1 else ''} among '{base}' copies (dense scatter?) "
                   f"-> vb.scatter(..., spacing={size:.2g}) or fewer copies")
    if joints:
        notes.append(f"{joints} small overlap{'s' if joints > 1 else ''} between parts of the same model (joints, usually intended)")

    # -- coplanar faces of two touching meshes facing the same way (z-fighting) --
    zf = [(a, b) for a, b in contact if (a.name, b.name) not in told and (want(a) or want(b))]
    for a, b in zf[:400]:
        ga, gb = geo(a), geo(b)
        if ga is None or gb is None:
            continue
        n = _coplanar(ga, gb, ga.tree, gb.tree, tol)
        if n:
            x, y = sorted((a.name, b.name))
            out.append(f"{x} and {y} share coplanar faces facing the same way ({n} face{'s' if n != 1 else ''}, "
                       f"z-fighting) -> move one 0.5 mm or delete the hidden faces")

    # -- loose pieces inside one mesh (a joined part that touches neither the rest nor anything else) --
    # the island count costs ~0.15 us per polygon: the per-exec quick check spends at most one big mesh's worth
    ibudget = _MAX_ISLAND_POLYS if quick else None
    for o in things:
        if o.type == "MESH" and want(o):
            if ibudget is not None:
                np_ = len(o.evaluated_get(dg).data.polygons)
                if np_ > ibudget:
                    continue
                ibudget -= np_
            t = _loose(o, dg, tol, allgeo, boxes, geo, mounted, under, find(root(o).name) in adrift, trees.get(o.name))
            if t and ok("float", o):
                skipped.append(f"{o.name} loose pieces at {_at((boxes[o.name][0] + boxes[o.name][1]) / 2)}")
            elif t:
                out.append(t)

    # -- transforms and modifiers --
    orient, budget = {}, (15000 if quick else 200000)  # ~3 us per polygon
    for o in allgeo:
        if not want(o):
            continue
        if o.type == "MESH" and o.matrix_world.determinant() > 0 and not any(m.type == "NODES" for m in o.modifiers):
            if o.data.name not in orient:
                np_ = len(o.data.polygons)
                orient[o.data.name] = _orientation(o.data, 20000) if np_ <= budget else None
                budget -= min(np_, 20000)
            bad = orient[o.data.name]
            if bad == "inside out":  # a room / sky dome around the camera or other objects is meant to face inward
                mn, mx = boxes[o.name]
                cam = sc.camera.matrix_world.translation if sc.camera else None
                inside = lambda p: all(mn[k] < p[k] < mx[k] for k in range(3))
                if (cam is not None and inside(cam)) or any(
                        q is not o and inside(boxes[q.name][0]) and inside(boxes[q.name][1]) for q in allgeo):
                    bad = ""
            if bad:
                out.append(f"{o.name} is {bad} (normals point inward: breaks glass, volumes, booleans, backface culling) "
                           f"-> vb.fix_normals('{o.name}')" if bad == "inside out" else
                           f"{o.name} has {bad} (inconsistent normals: dark patches, broken glass/booleans) -> vb.fix_normals('{o.name}')")
        s = o.scale
        if s.x * s.y * s.z < 0:
            out.append(f"{o.name} has negative scale {tuple(round(v, 3) for v in s)} (flipped normals) -> vb.apply('{o.name}', 'transforms')")
        elif max(abs(v) for v in s) > 1e-9 and (max(abs(v) for v in s) / max(min(abs(v) for v in s), 1e-9)) > 1.01:
            mods = [m.type for m in o.modifiers if m.type in _SCALE_SENSITIVE and m.show_render]
            if mods:
                out.append(f"{o.name} has non-uniform scale with {','.join(mods)} (distorted) -> vb.apply('{o.name}', 'transforms') first")
        if min(abs(v) for v in s) < 1e-6:
            out.append(f"{o.name} has zero scale on an axis (invisible / broken normals)")
        mx = max(o.dimensions)
        if mx > 2000:
            out.append(f"{o.name} is {mx:.0f}m large (unit mistake? Blender units are metres)")
        elif 0 < mx < 0.001 and len(allgeo) > 1:
            out.append(f"{o.name} is only {mx * 1000:.2g}mm large (unit mistake?)")
        for m in o.modifiers:
            if m.type == "SUBSURF" and m.levels > 3:
                out.append(f"{o.name}: SUBSURF levels={m.levels} is heavy for the viewport (2 is usually enough)")
            if m.type == "BOOLEAN" and getattr(m, "operand_type", "OBJECT") == "OBJECT" and m.object is None:
                out.append(f"{o.name}: BOOLEAN '{m.name}' has no object")
            elif m.type == "BOOLEAN" and m.show_render and getattr(m, "operand_type", "OBJECT") == "OBJECT" \
                    and m.object.type == "MESH" and not getattr(m, "use_hole_tolerant", False):
                cut = m.object
                ev = cut.evaluated_get(dg) if cut.modifiers else None  # SOLIDIFY / MIRROR close a cutter
                me = ev.to_mesh() if ev is not None else cut.data
                try:
                    if _closed(me) is False:
                        out.append(f"{o.name}: BOOLEAN cutter {cut.name} is open (holes): the result will be wrong "
                                   f"-> use a closed mesh (a plane needs SOLIDIFY), or solver 'EXACT' with use_hole_tolerant")
                    elif cut.matrix_world.determinant() > 0 and _orientation(me) == "inside out":
                        out.append(f"{o.name}: BOOLEAN cutter {cut.name} is inside out (the cut inverts) -> vb.fix_normals('{cut.name}')")
                finally:
                    if ev is not None:
                        ev.to_mesh_clear()

    # -- materials / lights / camera --
    no_mat = [o.name for o in things if want(o) and not quick and o.type in ("MESH", "CURVE", "FONT", "SURFACE")
              and not any(s.material for s in o.material_slots)]
    with_mat = [o for o in things if any(s.material for s in o.material_slots)]
    if no_mat and with_mat:
        out.append("no material (renders default grey): " + ", ".join(no_mat[:10]) + (f" +{len(no_mat) - 10}" if len(no_mat) > 10 else ""))
    if quick:
        mused = {s.material for o in allgeo for s in o.material_slots if s.material and s.material.name in (mats or ())}
    else:
        mused = {s.material for o in allgeo if want(o) for s in o.material_slots if s.material}
    out += _material_issues(sorted(mused, key=lambda m: m.name), [o for o in allgeo if quick or want(o)])
    if focus is None and sc.world is not None and sc.world.node_tree is not None:
        out += [f"world {sc.world.name}: {t}" for t in _Shaders().report(sc.world.node_tree, "the world")[0]]
    if focus is None and allgeo:
        lights = [o for o in sc.objects if o.type == "LIGHT" and o.visible_get() and not o.hide_render]
        emissive = any(_emits(s.material) for o in things for s in o.material_slots if s.material)
        if not lights and _world_strength(sc) < 0.05 and not emissive:
            out.append("no light and a dark world: renders will be black -> vb.studio() or vb.world(sky=True)")
        for lo in lights:
            if getattr(lo.data, "energy", 1) <= 0:
                out.append(f"light {lo.name} has energy 0")
        if things and (lights or _world_strength(sc) >= 0.05):
            li, ln = _light_estimate(sc, things, boxes, tree, lights, emissive)
            out += li
            notes += ln
        ai, an = _anim_range(sc)
        out += ai
        notes += an
        cam = sc.camera
        if cam is None:
            out.append("no scene camera (renders fail) -> vb.camera(loc, target) / vb.frame_camera()")
        else:
            p = cam.matrix_world.translation
            for o in things:
                mn, mx = boxes[o.name]
                if all(mn[k] < p[k] < mx[k] for k in range(3)) and o.type == "MESH":
                    t = tree(o)
                    if t is not None and _inside_solid(t, p):
                        out.append(f"camera is inside {o.name} (sees only its inside) -> move it out or vb.frame_camera()")
                        break
            hs = [r[0] for r in (surface_z(g, p.x, p.y, dg) for g in floors
                                 if boxes[g.name][0].x <= p.x <= boxes[g.name][1].x
                                 and boxes[g.name][0].y <= p.y <= boxes[g.name][1].y) if r is not None]
            if hs and p.z < min(hs) - tol:
                out.append(f"camera is {min(hs) - p.z:.3g}m below the ground (sees its underside) -> raise it")
    if skipped and not quick:
        seen, ents = set(), []
        for e in skipped:  # overlapping copies of one base name: one entry, the first pair
            if isinstance(e, tuple):
                if e[1] in seen:
                    continue
                seen.add(e[1])
                e = e[2]
            ents.append(e)
        notes.append("intended (vb_ok), not reported: " + "; ".join(ents[:4]) + (f" +{len(ents) - 4} more" if len(ents) > 4 else ""))
    n = len([o for o in allgeo if want(o)])
    gtxt = f", ground: {_names(gnames)}" if gnames else ""
    tail = "" if quick else "".join("\nnote: " + x for x in notes)
    if not out:
        return f"check: no issues found ({n} objects{gtxt})" + tail
    head = f"check: {len(out)} issue{'s' if len(out) != 1 else ''} ({n} objects{gtxt})"
    return head + "\n" + "\n".join("- " + x for x in out[:40]) + (f"\n- ... {len(out) - 40} more" if len(out) > 40 else "") + tail


# -- materials: what renders magenta, black, flat or constant without a render --
_DATA_IN = {"Roughness", "Metallic", "Specular", "Specular IOR Level", "Alpha", "Transmission", "Transmission Weight",
            "Coat Weight", "Coat Roughness", "Sheen Weight", "Subsurface Weight", "Anisotropic", "Height", "Color"}
_DATA_NODES = {"ShaderNodeNormalMap", "ShaderNodeBump", "ShaderNodeDisplacement"}
_COLOR_IN = {("ShaderNodeBsdfPrincipled", "Base Color"), ("ShaderNodeBsdfPrincipled", "Emission Color"),
             ("ShaderNodeBsdfDiffuse", "Color"), ("ShaderNodeEmission", "Color")}
# procedural textures that multiply their coordinates by Scale: at 0 every point samples the same spot (Musgrave
# was merged into Noise in 4.1, Gabor exists from 4.3; all default to Scale 5)
_SCALED_TEX = {"ShaderNodeTexNoise", "ShaderNodeTexVoronoi", "ShaderNodeTexWave", "ShaderNodeTexMagic",
               "ShaderNodeTexBrick", "ShaderNodeTexChecker", "ShaderNodeTexGabor"}
_PLUMBING = {"NodeReroute", "NodeGroupInput", "NodeGroupOutput", "ShaderNodeGroup", "NodeFrame"}
_IMG_NODES = ("ShaderNodeTexImage", "ShaderNodeTexEnvironment")
_FLAT = " (renders one flat value)"
_ALL = frozenset((None,))  # the one tag of a material / world tree: reaches its output


def _img_missing(img):
    """Path of an image file that does not exist (None if packed, generated or present)."""
    if img.packed_file or img.source not in ("FILE", "SEQUENCE", "MOVIE") or not img.filepath:
        return None
    try:
        p = bpy.path.abspath(img.filepath, library=img.library)
    except Exception:
        return None
    if img.source == "SEQUENCE" or "<UDIM>" in p or os.path.exists(p):
        return None
    return p


def _graph(nt):
    """Non-muted links of nt by target socket and by target node (Socket.links scans all links per call)."""
    to, up = {}, {}
    for lk in nt.links:
        if not lk.is_muted:
            to[lk.to_socket] = lk
            up.setdefault(lk.to_node, []).append(lk)
    return to, up


def _sock(socks, ident):
    for s in socks:
        if s.identifier == ident:
            return s
    return None


def _zero(v):
    try:
        return all(x == 0 for x in v)
    except TypeError:
        return v == 0


def _nm(n):
    return f"node '{n.name}'" if n.name.startswith(n.bl_label) else f"node '{n.name}' ({n.bl_label})"


def _col_rule(t, ts):
    """Which colour-space rule an image's Color output linked to socket ts of a node of type t falls under."""
    if ts == "Normal":
        return "normal"
    if ts in _DATA_IN and (t in _DATA_NODES or (ts != "Color" and t.startswith("ShaderNodeBsdf"))):
        return "data"
    if (t, ts) in _COLOR_IN:
        return "color"
    return None


def _rec(head, tail, ipath=(), cpath=None, key=None):
    """A finding: text head + tail, the group path of the culprit (ipath) and of the node it affects (cpath)."""
    return (key, ipath, ipath if cpath is None else cpath, head, tail)


def _text(rec, top):
    key, ip, cp, head, tail = rec
    where = "group " + " > ".join(ip) + " > " if ip else ""
    also = "" if cp == ip else (" in group " + " > ".join(cp) if cp else " in " + top)
    return where + head + also + tail


class _Tree:
    """What a node tree contributes to the material check, independent of where it is used. Facts are tagged with
    the outputs their node feeds (group output identifiers; None for a material / world output)."""
    __slots__ = ("facts", "uv", "uses", "uv_ins", "outs", "uv_outs", "deps")

    def __init__(self):
        self.facts = []    # (tags, rec)
        self.uv = []       # (tags, image name): image mapped by UV
        self.uses = {}     # group input id -> [(tags, consumer)]: rule sockets fed by that input
        self.uv_ins = {}   # group input id -> [(tags, image name)]: images mapped by whatever that input carries
        self.outs = {}     # group output id -> upstream ends (see _Shaders.src)
        self.uv_outs = {}  # group output id -> [True (UV) | group input id]
        self.deps = {}     # group output id -> group input ids it depends on


class _Shaders:
    """Material / world node trees, followed into (nested) node groups; one cached summary per group."""

    def __init__(self):
        self.sums, self.busy, self.anims = {}, set(), {}

    def group(self, nt):
        if nt in self.sums:
            return self.sums[nt]
        if nt in self.busy:  # Blender forbids recursive groups, broken files can still have them
            return None
        self.busy.add(nt)
        try:
            s = self.sums[nt] = self.tree(nt, True)
        finally:
            self.busy.discard(nt)
        return s

    def animated(self, nt):
        """Names of nodes with keyframes or drivers (a value of 0 may be a fade-in), True if unknown (NLA)."""
        a = self.anims.get(nt)
        if a is None:
            ad = nt.animation_data
            if ad is None:
                a = ()
            elif len(ad.nla_tracks):
                a = True
            else:
                paths = [fc.data_path for fc in compat.id_fcurves(nt)] + [d.data_path for d in ad.drivers]
                a = {m.group(1) for m in (re.match(r'nodes\["(.+?)"\]', p) for p in paths) if m}
            self.anims[nt] = a
        return a

    def still(self, n):
        a = self.animated(n.id_data)
        return a is not True and n.name not in a

    def src(self, sock, g, depth=0):
        """Upstream ends of input socket `sock` through reroutes and group boundaries: ('out', path, node, socket)
        for a node output, ('in', (), None, id) for an input of the group being summarised, ('val', path,
        group node, socket) for an unlinked group node input whose value flows here."""
        lk = g[0].get(sock)
        if lk is None or depth > 64:
            return []
        fn, fs = lk.from_node, lk.from_socket
        t = fn.bl_idname
        if t == "NodeReroute":
            return self.src(fn.inputs[0], g, depth + 1)
        if t == "NodeGroupInput":
            return [("in", (), None, fs.identifier)]
        if t == "ShaderNodeGroup":
            s = self.group(fn.node_tree) if fn.node_tree is not None and not fn.mute else None
            if s is None:
                return []
            out, name = [], (fn.node_tree.name,)
            for k, p, n, x in s.outs.get(fs.identifier, ()):
                if k != "in":
                    out.append((k, name + p, n, x))
                    continue
                i = _sock(fn.inputs, x)
                if i is not None:
                    out += self.src(i, g, depth + 1) if i in g[0] else [("val", (), fn, i)]
            return out
        return [("out", (), fn, fs)]

    def uv(self, sock, g, depth):
        """Does a coordinate chain end in UVs (an unlinked image Vector is UV too)? [True], [group input id] or []."""
        lk = g[0].get(sock)
        if lk is None:
            return [True] if depth == 0 else []  # an unlinked Mapping / group input is a constant
        fn = lk.from_node
        t = fn.bl_idname
        if t == "ShaderNodeUVMap" or (t == "ShaderNodeTexCoord" and lk.from_socket.name == "UV"):
            return [True]
        if depth >= 6:
            return []
        if t in ("ShaderNodeMapping", "ShaderNodeVectorMath", "NodeReroute") and fn.inputs:
            return self.uv(fn.inputs[0], g, depth + 1)
        if t == "NodeGroupInput":
            return [lk.from_socket.identifier]
        if t == "ShaderNodeGroup" and fn.node_tree is not None and not fn.mute:
            s = self.group(fn.node_tree)
            out = []
            for x in (s.uv_outs.get(lk.from_socket.identifier, ()) if s else ()):
                i = True if x is True else _sock(fn.inputs, x)
                if i is True:
                    out.append(True)
                elif i is not None:
                    out += self.uv(i, g, depth + 1)
            return out
        return []

    def reach(self, nt, g, group, s):
        """node -> tags it feeds; group node -> {tag: its outputs used}. Group nodes pass on only the inputs the used
        output depends on. A material / world without an output counts as all reachable (as before)."""
        to, up = g
        reach, used = {}, {}
        if group:
            outs = [n for n in nt.nodes if n.bl_idname == "NodeGroupOutput"]
            act = ([n for n in outs if n.is_active_output] or outs)[:1]
            roots = [(x.identifier, [to[x]]) for n in act for x in n.inputs if x in to]
        else:
            outs = [n for n in nt.nodes if n.bl_idname in ("ShaderNodeOutputMaterial", "ShaderNodeOutputWorld")]
            act = [n for n in outs if getattr(n, "is_active_output", True)] or outs
            if not act:
                for n in nt.nodes:
                    reach[n] = _ALL
                    if n.bl_idname == "ShaderNodeGroup":
                        used[n] = {None: {o.identifier for o in n.outputs}}
                return reach, used
            roots = [(None, [lk for n in act for lk in up.get(n, ())])]
        for tag, todo in roots:
            seen, dep = set(), set()
            while todo:
                lk = todo.pop()
                fn = lk.from_node
                t = fn.bl_idname
                if t == "ShaderNodeGroup":
                    o = lk.from_socket.identifier
                    used.setdefault(fn, {}).setdefault(tag, set()).add(o)
                    key = (fn, o)
                    if key in seen:
                        continue
                    seen.add(key)
                    sub = self.group(fn.node_tree) if fn.node_tree is not None and not fn.mute else None
                    need = sub.deps.get(o, ()) if sub is not None else None
                    todo += [x for x in up.get(fn, ()) if need is None or x.to_socket.identifier in need]
                else:
                    if t == "NodeGroupInput":
                        dep.add(lk.from_socket.identifier)
                    if fn in seen:
                        continue
                    seen.add(fn)
                    todo += up.get(fn, ())
                reach.setdefault(fn, set()).add(tag)
            if group:
                s.deps[tag] = dep
        return {n: frozenset(t) for n, t in reach.items()}, used

    def tree(self, nt, group):
        g = _graph(nt)
        to = g[0]
        s = _Tree()
        reach, used = self.reach(nt, g, group, s)

        def lift(n, tags):  # tags of a fact inside group node n -> tags here
            return frozenset(t for t, o in used.get(n, {}).items() if not o.isdisjoint(tags))

        def consume(tags, cons, ends):
            for end in ends:
                if end[0] == "in":
                    s.uses.setdefault(end[3], []).append((tags, cons))
                else:
                    r = self.judge(cons, *end)
                    if r is not None:
                        s.facts.append((tags, r))

        def value(tags, n, sock, rule):  # a constant on a node's own socket, or one that flows in
            if sock is None:
                return
            if sock in to:
                consume(tags, (rule, (), n, sock.name), self.src(sock, g))
            elif _zero(sock.default_value) and self.still(n):
                if rule == "scale0":
                    s.facts.append((tags, _rec(f"{_nm(n)} has Scale 0", _FLAT + " -> set Scale (default 5)")))
                else:
                    s.facts.append((tags, _rec(f"{_nm(n)} divides by 0", " (outputs 0) -> set its second value")))

        tex_fed, cols = set(), []  # nodes linked straight into a texture's Vector; colour-space rule sockets
        for ts, lk in to.items():
            tn = lk.to_node
            tags = reach.get(tn)
            t = tn.bl_idname
            if not tags or t in _PLUMBING or tn.mute:
                continue
            name = ts.name
            if name == "Vector" and t.startswith("ShaderNodeTex"):
                tex_fed.add(lk.from_node)
            rule = _col_rule(t, name)
            if rule is not None:
                cols.append((tags, (rule, (), tn, name), ts))
        for n, tags in reach.items():
            t = n.bl_idname
            if n.mute:
                continue
            if t in _IMG_NODES:
                img = n.image
                if img is None:
                    s.facts.append((tags, _rec(f"image node '{n.name}' has no image",
                                               " (renders magenta in Cycles, black in EEVEE)")))
                    continue
                p = _img_missing(img)
                if p:
                    s.facts.append((tags, _rec(f"image '{img.name}' not found at {p}",
                                               " (renders magenta) -> fix image.filepath", key=("missing", img.name))))
                if t == "ShaderNodeTexImage":
                    for x in self.uv(n.inputs["Vector"], g, 0):
                        if x is True:
                            s.uv.append((tags, img.name))
                        else:
                            s.uv_ins.setdefault(x, []).append((tags, img.name))
            elif t in _SCALED_TEX:
                value(tags, n, n.inputs.get("Scale"), "scale0")
            elif t in ("ShaderNodeMath", "ShaderNodeVectorMath") and n.operation == "DIVIDE":
                value(tags, n, n.inputs[1], "div0")
            elif t == "ShaderNodeMapping" and n in tex_fed and self.still(n):
                vec, loc, scl = n.inputs["Vector"], n.inputs["Location"], n.inputs["Scale"]
                if not any(x in to for x in n.inputs):
                    s.facts.append((tags, _rec(f"{_nm(n)} has nothing linked to Vector",
                                               " (textures after it render one flat value) -> link a Texture "
                                               "Coordinate output (UV/Generated/Object) to it")))
                elif vec in to and loc not in to and scl not in to and _zero(scl.default_value):
                    s.facts.append((tags, _rec(f"{_nm(n)} has Scale (0, 0, 0)",
                                               " (textures after it render one flat value) -> Scale (1, 1, 1)")))
            elif t == "ShaderNodeGroup" and n.node_tree is not None:
                sub = self.group(n.node_tree)
                if sub is not None:
                    self.nested(n, sub, s, g, lift, consume)
        for tags, cons, ts in cols:
            consume(tags, cons, self.src(ts, g))
        if group:
            act = [n for n in nt.nodes if n.bl_idname == "NodeGroupOutput"]
            act = ([n for n in act if n.is_active_output] or act)[:1]
            for x in (x for n in act for x in n.inputs if x in to):
                s.outs[x.identifier] = self.src(x, g)
                s.uv_outs[x.identifier] = self.uv(x, g, 1)
        else:  # a reachable Principled BSDF with Alpha 0 straight at the Material Output: the material is invisible
            for n in (n for n in nt.nodes if n.bl_idname == "ShaderNodeOutputMaterial" and n.is_active_output):
                for k, p, b, x in self.src(n.inputs["Surface"], g):
                    if k != "out" or b.bl_idname != "ShaderNodeBsdfPrincipled" or b.mute:
                        continue
                    a = b.inputs.get("Alpha")
                    if a is not None and not a.is_linked and a.default_value == 0 and self.still(b):
                        s.facts.append((_ALL, _rec(f"{_nm(b)} has Alpha 0", " (renders invisible) -> Alpha 1 "
                                                   "(for glass: Transmission Weight 1)", p)))
        return s

    def nested(self, n, sub, s, g, lift, consume):
        """Bring the findings of group node n (summary sub) into the tree summary s."""
        name = (n.node_tree.name,)
        to = g[0]
        for tags, (k, ip, cp, head, tail) in sub.facts:
            t2 = lift(n, tags)
            if t2:
                s.facts.append((t2, (k, name + ip, name + cp, head, tail)))
        for tags, img in sub.uv:
            t2 = lift(n, tags)
            if t2:
                s.uv.append((t2, img))
        for i, lst in sub.uses.items():
            sock = _sock(n.inputs, i)
            if sock is None:
                continue
            ends = self.src(sock, g) if sock in to else [("val", (), n, sock)]
            for tags, (rule, cp, cn, cs) in lst:
                t2 = lift(n, tags)
                if t2:
                    consume(t2, (rule, name + cp, cn, cs), ends)
        for i, lst in sub.uv_ins.items():
            sock = _sock(n.inputs, i)
            ends = self.uv(sock, g, 1) if sock is not None and sock in to else ()
            for tags, img in lst:
                t2 = lift(n, tags)
                for x in ends if t2 else ():
                    if x is True:
                        s.uv.append((t2, img))
                    else:
                        s.uv_ins.setdefault(x, []).append((t2, img))

    def judge(self, cons, kind, p, n, x):
        """Finding for consumer cons = (rule, path, node, socket name) fed by the upstream end (kind, p, n, x)."""
        rule, cp, tn, ts = cons
        if rule in ("normal", "data", "color"):
            if kind != "out" or n.bl_idname != "ShaderNodeTexImage" or n.image is None or x.name != "Color":
                return None
            img = n.image
            cs = img.colorspace_settings
            data = getattr(cs, "is_data", cs.name == "Non-Color")
            linear = data or cs.name.startswith("Linear") or cs.name in ("Raw", "ACEScg", "ACES2065-1")  # e.g. EXR
            fix = f" -> bpy.data.images['{img.name}'].colorspace_settings.name = "
            if rule == "normal":
                return _rec(f"image '{img.name}' feeds {tn.name}'s Normal directly",
                            " (wrong shading) -> put a Normal Map node in between (Non-Color image)", p, cp)
            if rule == "data" and not linear:
                what = "the normal map" if tn.bl_idname == "ShaderNodeNormalMap" else ts
                return _rec(f"image '{img.name}' is {cs.name} but drives {what}",
                            f" (data, values come out wrong){fix}'Non-Color'", p, cp)
            if rule == "color" and data:
                return _rec(f"image '{img.name}' is Non-Color but drives {ts}", f" (washed-out colours){fix}'sRGB'",
                            p, cp)
            return None
        # scale0 / div0: a 0 that reaches the socket from a Value node or an unlinked group node input
        if kind == "out" and n.bl_idname == "ShaderNodeValue" and not n.mute:
            v, what = n.outputs[0].default_value, _nm(n)
        elif kind == "val":
            it = next((i for i in n.node_tree.interface.items_tree if getattr(i, "identifier", None) == x.identifier),
                      None) if n.node_tree is not None else None
            if getattr(it, "default_input", "VALUE") not in ("VALUE", ""):  # an implicit input, not a constant
                return None
            v, what = x.default_value, f"input '{x.name}' of group node '{n.name}'"
        else:
            return None
        if not _zero(v) or not self.still(n):
            return None
        if rule == "scale0":
            return _rec(f"{what} is 0 and drives the Scale of {_nm(tn)}", _FLAT + " -> set it (default 5)", p, cp)
        return _rec(f"{what} is 0 and is the divisor of {_nm(tn)}", " (outputs 0) -> set it", p, cp)

    def report(self, nt, top):
        """(problem texts, names of images mapped by UV) of a material or world node tree."""
        s = self.tree(nt, False)
        out, keys = [], set()
        for _, r in s.facts:
            t = _text(r, top)
            k = r[0] or t
            if k not in keys:
                keys.add(k)
                out.append(t)
        return out, list(dict.fromkeys(img for _, img in s.uv))


def mats_using(groups):
    """Names of materials whose node trees use one of the shader node groups `groups` (names), also nested."""
    groups = {g for g in groups if g in bpy.data.node_groups and bpy.data.node_groups[g].bl_idname == "ShaderNodeTree"}
    memo = {}

    def uses(nt, depth):
        if nt not in memo:
            memo[nt] = False  # recursion guard
            memo[nt] = depth < 32 and any(
                n.bl_idname == "ShaderNodeGroup" and n.node_tree is not None
                and (n.node_tree.name in groups or uses(n.node_tree, depth + 1)) for n in nt.nodes)
        return memo[nt]
    if not groups:
        return set()
    return {m.name for m in bpy.data.materials if m.node_tree is not None and uses(m.node_tree, 0)}


def _material_issues(mats, objs):
    """Broken node setups of `mats` (also inside node groups) and objects in `objs` that miss UVs an image texture
    needs. The same finding in several materials (a shared group or image) is one line."""
    sh, found, need_uv = _Shaders(), {}, {}
    for m in mats:
        nt = getattr(m, "node_tree", None)
        if nt is None or getattr(m, "is_grease_pencil", False) or (not compat.IS5 and not m.use_nodes):
            continue
        outs = [n for n in nt.nodes if n.bl_idname == "ShaderNodeOutputMaterial"]
        act = [n for n in outs if n.is_active_output] or outs
        lines = []
        if not any(n.inputs["Surface"].is_linked or n.inputs["Volume"].is_linked for n in act):
            lines.append("nothing is connected to the Material Output's Surface (renders black)")
        more, uv = sh.report(nt, "the material")
        for t in lines + more:
            found.setdefault(t, []).append(m.name)
        if uv:
            need_uv[m.name] = uv[0]
    out = [f"material {ms[0]}: {t}" if len(ms) == 1 else f"materials {_names(ms)}: {t}" for t, ms in found.items()]
    if need_uv:
        bare = {}
        for o in objs:
            if o.type == "MESH" and not o.data.uv_layers and not any(md.type == "NODES" for md in o.modifiers):
                for mn in dict.fromkeys(s.material.name for s in o.material_slots if s.material is not None):
                    if mn in need_uv:
                        bare.setdefault(mn, []).append(o.name)
        for mname, img in need_uv.items():
            b = bare.get(mname)
            if b:
                q = ", ".join(f"'{n}'" for n in b[:8])
                out.append(f"{_names(b)} {'has' if len(b) == 1 else 'have'} no UV map but material {mname} maps "
                           f"image '{img}' by UV (renders one flat colour) -> vb.uv([{q}])")
    return out


def _anim_range(sc):
    """Keyframes outside the scene's frame range (cut off in renders) or long static tails."""
    lo = hi = None
    for o in list(sc.objects) + [o.data for o in sc.objects if o.data is not None] + [sc.world]:
        for fc in compat.id_fcurves(o):
            if len(fc.keyframe_points) < 2 or len(fc.modifiers):  # static, or cycles / noise without an end
                continue
            a, b = fc.range()
            if b - a < 1e-6:
                continue
            lo = a if lo is None else min(lo, a)
            hi = b if hi is None else max(hi, b)
    if hi is None:
        return [], []
    fs, fe = sc.frame_start, sc.frame_end
    out, notes = [], []
    if hi > fe + 0.5:
        out.append(f"animation runs to frame {hi:g} but the scene ends at {fe} (cut off in renders) "
                   f"-> scene.frame_end = {math.ceil(hi)}")
    elif fe - hi > max(10, 0.2 * (fe - fs)):
        notes.append(f"animation ends at frame {hi:g}, the scene at {fe} ({fe - hi:g} still frames) "
                     f"-> scene.frame_end = {math.ceil(hi)} unless intended")
    if lo < fs - 0.5:
        out.append(f"animation starts at frame {lo:g}, before the scene start {fs} -> scene.frame_start = {math.floor(lo)}")
    return out, notes


def _lum(c):
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _world_irradiance(sc):
    """(E, exact) from the world, calibrated on Cycles renders: uniform colour pi*L, HDRI ~2.6/strength, sky ~40."""
    w = sc.world
    nt = getattr(w, "node_tree", None) if w else None
    if w is None:
        return 0.0, True
    if nt is None:
        return math.pi * _lum(w.color), True
    best, exact = 0.0, True
    for n in nt.nodes:
        if n.bl_idname != "ShaderNodeBackground":
            continue
        st, col = n.inputs["Strength"], n.inputs["Color"]
        sv = st.default_value if not st.is_linked else 1.0
        if col.is_linked:
            src = col.links[0].from_node.bl_idname if col.links else ""
            best, exact = max(best, (40.0 if src == "ShaderNodeTexSky" else 2.6) * sv), False
        else:
            best = max(best, math.pi * sv * _lum(col.default_value))
    return best, exact


def _light_estimate(sc, things, boxes, tree, lights, emissive):
    """Irradiance at the subject from lights + world, in the units of a sun lamp's strength (calibrated: a white
    plane under AgX renders mid-grey at ~1, bright at ~3-10, clips beyond ~30). Ignores shadows."""
    mn = Vector(tuple(min(boxes[o.name][0][k] for o in things) for k in range(3)))
    mx = Vector(tuple(max(boxes[o.name][1][k] for o in things) for k in range(3)))
    c = (mn + mx) / 2
    issues, parts = [], []
    spheres = [((boxes[o.name][0] + boxes[o.name][1]) / 2, (boxes[o.name][1] - boxes[o.name][0]).length / 2)
               for o in things[:500]]

    def aims_at_something(pos, axis, half):
        """Does a cone (half-angle in radians) from pos along axis touch any object's bounding sphere?"""
        for ctr, rad in spheres:
            v = ctr - pos
            dist = v.length
            if dist <= rad or axis.angle(v, 0.0) - math.asin(min(1.0, rad / dist)) <= half:
                return True
        return False

    for lo in lights:
        ld = lo.data
        mw = lo.matrix_world
        pos, axis = mw.translation, (mw.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
        to = c - pos
        d = max(to.length, 1e-3)
        e = 0.0
        lum = _lum(ld.color)
        if ld.type == "SUN":
            e = ld.energy * lum
            if axis.z > 0.05:
                issues.append(f"sun {lo.name} shines upward (from below) -> rotate it, e.g. rotation (40, 0, 30) degrees")
        elif ld.type in ("POINT", "SPOT"):
            e = ld.energy * lum / (4 * math.pi * d * d)
            if ld.type == "SPOT":
                ang = math.degrees(axis.angle(to.normalized(), 0.0))
                if ang > math.degrees(ld.spot_size) / 2 and not aims_at_something(pos, axis, ld.spot_size / 2):
                    issues.append(f"spot {lo.name} misses the subject by {ang - math.degrees(ld.spot_size) / 2:.0f} deg "
                                  f"-> vb.look_at('{lo.name}', {tuple(round(v, 2) for v in c)})")
                    e = 0.0
        elif ld.type == "AREA":
            cos = axis.dot(to.normalized())
            size = max(ld.size, getattr(ld, "size_y", 0.0) if ld.shape in ("RECTANGLE", "ELLIPSE") else 0.0)
            dd = max(d, 0.5 * size)
            e = ld.energy * lum * max(0.0, cos) / (math.pi * dd * dd)
            if cos <= 0 and not aims_at_something(pos, axis, math.pi / 2 - 1e-3):
                issues.append(f"area light {lo.name} faces away from the subject "
                              f"-> vb.look_at('{lo.name}', {tuple(round(v, 2) for v in c)})")
        for o in things:
            b = boxes[o.name]
            if o.type == "MESH" and all(b[0][k] < pos[k] < b[1][k] for k in range(3)):
                t = tree(o)
                if t is not None and _inside_solid(t, pos):
                    issues.append(f"light {lo.name} is inside {o.name} (its light is blocked)")
                    e = 0.0
                    break
        parts.append((e, lo.name))
    ew, exact = _world_irradiance(sc)
    if ew > 0:
        parts.append((ew, "world" if exact else "world~"))
    vs = sc.view_settings
    expo = 2.0 ** vs.exposure
    total = sum(e for e, _ in parts) * expo
    top = ", ".join(f"{n} {e * expo:.2g}" for e, n in sorted(parts, reverse=True)[:4])
    clip = 4.0 if vs.view_transform == "Standard" else 30.0
    what = "world strength" if parts and max(parts)[1].startswith("world") else "light energy"
    raise_what = "light energy" if lights else "world strength"
    if total < 0.2 and not emissive:
        f = 2.0 / max(total, 1e-3)
        issues.append(f"lighting at the subject is only ~{total:.2g} ({top}): renders will be dark "
                      f"-> raise {raise_what} ~x{f:.0f} or view_settings.exposure +{math.log2(f):.1f}")
    elif total > clip:
        f = total / 3.0
        issues.append(f"lighting at the subject is ~{total:.3g} ({top}): overexposed"
                      + (" with the Standard view transform (AgX handles more)" if clip < 30 else "")
                      + f" -> lower {what} ~x{f:.0f} or view_settings.exposure -{math.log2(f):.1f}")
    expo_issue = issues and issues[-1].startswith("lighting at the subject")
    notes = [] if expo_issue else [f"light at the subject ~{total:.2g} ({top}; good range 0.5-15, shadows ignored)"]
    return issues, notes


def _emits(mat):
    nt = getattr(mat, "node_tree", None)
    if nt is None:
        return False
    for n in nt.nodes:
        if n.bl_idname == "ShaderNodeEmission":
            return True
        if n.bl_idname == "ShaderNodeBsdfPrincipled":
            s = n.inputs.get("Emission Strength")
            if s is not None and not s.is_linked and s.default_value > 0:
                c = n.inputs.get("Emission Color") or n.inputs.get("Emission")
                if c is not None and (c.is_linked or max(c.default_value[:3]) > 0):
                    return True
    return False


def _world_strength(sc):
    w = sc.world
    if w is None:
        return 0.0
    nt = getattr(w, "node_tree", None)
    if nt is None:
        return max(w.color[:3]) if hasattr(w, "color") else 0.0
    best = 0.0
    for n in nt.nodes:
        if n.bl_idname == "ShaderNodeBackground":
            st = n.inputs["Strength"]
            col = n.inputs["Color"]
            v = st.default_value if not st.is_linked else 1.0
            c = max(col.default_value[:3]) if not col.is_linked else 1.0
            best = max(best, v * c)
        elif n.bl_idname in ("ShaderNodeTexSky", "ShaderNodeTexEnvironment"):
            best = max(best, 1.0)
    return best


def quick_check(names, mats=(), max_objects=500, max_lines=4):
    """One short block of problems for objects an exec added or moved and materials it created, edited
    or assigned ('' if none / scene too big)."""
    sc = bpy.context.scene
    obs = [sc.objects[n] for n in names if n in sc.objects]
    obs += [c for o in obs for c in o.children_recursive]  # a moved parent (e.g. an Empty) moves its children
    names = sorted({o.name for o in obs if o.type in _GEOM and o.name in sc.objects})
    mats = set(mats or ())
    if not names and not mats:
        return ""
    if len(names) > 60 or len(sc.objects) > max_objects:  # too big for the spatial check: materials only (cheap)
        if not mats:
            return ""
        vis = [o for o in sc.objects if o.type in _GEOM and o.visible_get() and not o.hide_render and not o.get("vb_gen")]
        used = {s.material for o in vis for s in o.material_slots if s.material and s.material.name in mats}
        lines = _material_issues(sorted(used, key=lambda m: m.name), vis)
    else:
        r = check(names, quick=True, mats=mats)
        lines = [x[2:] for x in r.split("\n")[1:] if x.startswith("- ")]
    if not lines:
        return ""
    more = f" (+{len(lines) - max_lines} more: inspect check)" if len(lines) > max_lines else ""
    return "check: " + "\n  ".join(lines[:max_lines]) + more
