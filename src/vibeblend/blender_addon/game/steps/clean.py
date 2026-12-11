"""clean (AI-mesh intake assets): the cleaned high per part, <Part>_clean.

The import stays untouched (colour, roughness and metallic bake from it later). clean_mesh runs its stages in a fixed
order: weld, fragments, cap, holes, internal faces, normals, manifold count, remesh fallback (the cap runs again on
a remeshed result). The cap decimates the working high to max_tris and records the error (capped_from, cap_err).
Only assets with an intake record run this step."""
import time

import numpy as np

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .. import intake, ids, step
from . import fmt_count
from .freeze import evaluate, rigid_split
from .lowpoly import reduce

WELD_REL = 1e-5  # weld distance relative to the bounding-box diagonal
FRAG_GAP = 0.002  # small pieces count as loose only this far (x diagonal) from the rest
RAYS = 32  # Fibonacci view directions tried after the face normal and its opposite
EPS_REL = 1e-5  # view rays start this far (x diagonal) off the face centroid
HOLE_AUTO = 0.08  # holes_mm=None: fill border loops up to this x diagonal (the 40 mm hole yes, a hidden sheet no)
MAX_TRIS = 400000  # working-high cap: above this the mesh is decimated before the ray stages (cost)
PLANAR_TOL = 0.1  # triangle fill (loops with an ear) only when every loop point is this near the plane (x loop extent)
REMESH_VOXEL = 1.0 / 400.0  # remesh fallback voxel size, x diagonal (same as highpoly._voxel)

STATS = ("tris_in", "tris", "welded", "fragments", "fragment_area", "fragments_left", "fragments_left_area",
         "capped_from", "cap_err", "holes_filled", "holes_left", "longest_border_m", "internal", "internal_area",
         "internal_left", "internal_left_area", "flipped",
         "nonmanifold", "remeshed", "remesh_failed", "area_in", "area")


def components(bm):
    """Faces of bm joined across shared edges: [[BMFace]]."""
    bm.faces.index_update()  # deletions leave stale indices: the sets below are keyed by them
    seen, out = set(), []
    for f in bm.faces:
        if f.index in seen:
            continue
        seen.add(f.index)
        comp, stack = [f], [f]
        while stack:
            g = stack.pop()
            for e in g.edges:
                for h in e.link_faces:
                    if h.index not in seen:
                        seen.add(h.index)
                        comp.append(h)
                        stack.append(h)
        out.append(comp)
    return out


def _tree(comps):
    """BVH over the faces of the components comps (lists of BMFace)."""
    vi, polys, coords = {}, [], []
    for c in comps:
        for f in c:
            poly = []
            for v in f.verts:
                k = vi.get(v.index)
                if k is None:
                    k = vi[v.index] = len(coords)
                    coords.append(v.co.copy())
                poly.append(k)
            polys.append(tuple(poly))
    return BVHTree.FromPolygons(coords, polys)


def _near(tree, c, gap):
    """True if some vertex of component c lies within gap (m) of the faces in tree."""
    for v in {v for f in c for v in f.verts}:
        h = tree.find_nearest(v.co)[3]
        if h is not None and h <= gap:
            return True
    return False


def _fragments(bm, share, gap, st=None):
    """Loose small pieces of bm: components with an area below share x total, farther than gap (m) from every larger
    component and from every kept small piece (a washer on a screw head on the body stays: the pieces kept so far join
    the test until nothing changes). share > 0 deletes them -> (count, area, 0); share == 0 deletes nothing ->
    (0, 0.0, count); then st (a stats dict, when given) gets fragments_left_area."""
    comps = components(bm)
    if len(comps) < 2:
        return 0, 0.0, 0
    areas = [sum(f.calc_area() for f in c) for c in comps]
    limit = (share or Clean.params["fragments"]) * sum(areas)
    big = [c for c, a in zip(comps, areas) if a >= limit]
    small = [(c, a) for c, a in zip(comps, areas) if a < limit]
    if not big or not small:
        return 0, 0.0, 0
    tree, loose = _tree(big), list(range(len(small)))
    while loose:  # pieces kept in a round are the anchors of the next one: bounded by the number of pieces
        near = {i for i in loose if _near(tree, small[i][0], gap)}
        if not near:
            break
        loose = [i for i in loose if i not in near]
        tree = _tree([small[i][0] for i in sorted(near)])
    loose = [small[i] for i in loose]
    if not share:
        if st is not None:
            st["fragments_left_area"] = sum(a for _c, a in loose)
        return 0, 0.0, len(loose)
    bmesh.ops.delete(bm, geom=list({v for c, _a in loose for f in c for v in f.verts}), context="VERTS")
    return len(loose), sum(a for _c, a in loose), 0


def _fib(n):
    """n directions spread evenly over the whole sphere (Fibonacci spiral)."""
    i = np.arange(n) + 0.5
    z = 1.0 - 2.0 * i / n
    r = np.sqrt(1.0 - z * z)
    phi = i * np.pi * (3.0 - np.sqrt(5.0))
    return np.stack([r * np.cos(phi), r * np.sin(phi), z], axis=1)


def _internal(bm, remove, diag):
    """Faces no view ray from outside reaches (sheets inside the body). Per face centroid: the normal, its opposite,
    then RAYS Fibonacci directions; one free ray makes the face visible (reciprocity: a ray from outside reaches it).
    remove=True deletes the hidden faces -> (count, area); remove=False deletes nothing -> (count, area) as well, the
    caller reports it as internal_left."""
    faces = list(bm.faces)
    if not faces or diag <= 0:
        return 0, 0.0
    tree = BVHTree.FromBMesh(bm)
    cen = np.array([f.calc_center_median()[:] for f in faces], np.float64).reshape(-1, 3)
    nor = np.array([f.normal[:] for f in faces], np.float64).reshape(-1, 3)
    eps, reach = EPS_REL * diag, 2.0 * diag
    hidden = list(range(len(faces)))
    fib = _fib(RAYS)
    for k in range(2 + RAYS):
        if not hidden:
            break
        still = []
        for i in hidden:
            d = nor[i] if k == 0 else -nor[i] if k == 1 else fib[k - 2]
            if np.dot(d, d) < 0.5:  # degenerate face: no normal to try
                still.append(i)
                continue
            o = cen[i] + eps * d
            if tree.ray_cast(Vector(o), Vector(d), reach)[0] is not None:
                still.append(i)
        hidden = still
    area = float(sum(faces[i].calc_area() for i in hidden))
    if remove and hidden:
        bmesh.ops.delete(bm, geom=[faces[i] for i in hidden], context="FACES")
    return len(hidden), area


def _loops(bm):
    """Closed border loops of bm: [(edges, bbox diagonal)]. A chain of border edges that does not close on itself (a
    vertex with other than two border edges, e.g. the free edges of a fin) is not a hole; it is counted as nonmanifold."""
    bm.verts.index_update()
    bm.edges.index_update()
    by_v = {}
    for e in bm.edges:
        if len(e.link_faces) == 1:
            for v in e.verts:
                by_v.setdefault(v.index, []).append(e)
    seen, out = set(), []
    for e0 in [e for es in by_v.values() for e in es]:
        if e0.index in seen:
            continue
        seen.add(e0.index)
        comp, stack = [e0], [e0]
        while stack:
            e = stack.pop()
            for v in e.verts:
                for g in by_v[v.index]:
                    if g.index not in seen:
                        seen.add(g.index)
                        comp.append(g)
                        stack.append(g)
        verts = {v for e in comp for v in e.verts}
        if any(len(by_v[v.index]) != 2 for v in verts):
            continue
        co = np.array([v.co[:] for v in verts], np.float64)
        out.append((comp, float(np.linalg.norm(co.max(axis=0) - co.min(axis=0)))))
    return out


def _planar(edges):
    """True if the vertices of the border loop `edges` lie within PLANAR_TOL x extent of their best-fit plane."""
    co = np.array([v.co[:] for v in {v for e in edges for v in e.verts}], np.float64)
    c = co - co.mean(axis=0)
    ext = float(np.linalg.norm(co.max(axis=0) - co.min(axis=0)))
    if len(co) < 4 or ext <= 0:
        return True
    n = np.linalg.svd(c, full_matrices=False)[2][-1]
    return float(np.abs(c @ n).max()) <= PLANAR_TOL * ext


def _holes(bm, max_extent, ears=True, made=None):
    """Fill the border loops whose bbox diagonal is <= max_extent (m); the new faces are triangulated -> count."""
    todo = [es for es, d in _loops(bm) if d <= max_extent]
    n = 0
    for es in todo:
        live = [e for e in es if e.is_valid]
        if not live:
            continue
        faces = bmesh.ops.holes_fill(bm, edges=live, sides=0)["faces"]
        if not faces and ears and _planar(live):  # a loop with an ear (a vertex of one face) is refused by holes_fill
            geom = bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=False, edges=live)["geom"]
            faces = [g for g in geom if isinstance(g, bmesh.types.BMFace)]
        if faces:
            res = bmesh.ops.triangulate(bm, faces=faces)
            if made is not None:
                made.extend(res["faces"])
            n += 1
    return n


def _remesh(me, diag):
    """Voxel-remeshed copy of me (new Mesh, the caller owns it). The temporary object and modifier are gone on every
    path; the scene is left as it was."""
    o = bpy.data.objects.new("vb_remesh_tmp", me)
    new = None
    try:
        bpy.context.scene.collection.objects.link(o)
        m = o.modifiers.new("vb_remesh", "REMESH")
        m.mode = "VOXEL"
        m.voxel_size = max(diag * REMESH_VOXEL, 1e-9)
        bpy.context.view_layer.update()
        ev = o.evaluated_get(bpy.context.evaluated_depsgraph_get())
        new = bpy.data.meshes.new_from_object(ev)
        return new
    finally:
        o.modifiers.clear()
        bpy.data.objects.remove(o)


def _cap(me, max_tris):
    """(new Mesh, error m): me decimated to about max_tris triangles (open borders kept; the caller owns the new mesh
    and calls this only above max_tris). The error is the larger one-sided distance between the two surfaces."""
    return reduce(me, target=max_tris)


def _cap_bm(bm, carrier, max_tris, st, tm):
    """Cap the triangles of bm to max_tris in place when above it, through the mesh carrier (its geometry is
    overwritten by bm.to_mesh later anyway). Fills capped_from (first value kept) and cap_err (errors add up)."""
    tris = sum(len(f.verts) - 2 for f in bm.faces)
    if tris <= max_tris:
        return
    t0 = time.perf_counter()
    bm.to_mesh(carrier)
    new, err = _cap(carrier, max_tris)
    try:
        bm.clear()
        bm.from_mesh(new)
    finally:
        bpy.data.meshes.remove(new)
    st["capped_from"] = st["capped_from"] or tris
    # cap_err bounds the deviation the cap adds (the sum over both runs); it does not include the remesh voxel error
    st["cap_err"] = round(st["cap_err"] + err, 6)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.verts.index_update()
    bm.faces.index_update()
    tm["cap"] = tm.get("cap", 0.0) + time.perf_counter() - t0


def _arrays(me):
    n = len(me.vertices)
    co = np.empty(n * 3, np.float64)
    me.vertices.foreach_get("co", co)
    lt = np.empty(len(me.polygons), np.int32)
    me.polygons.foreach_get("loop_total", lt)
    vi = np.empty(len(me.loops), np.int32)
    me.loops.foreach_get("vertex_index", vi)
    return co.reshape(-1, 3), lt, vi


def _tri_count(lt):
    return int((lt - 2).sum()) if len(lt) else 0


def _grid_weld(me, tol):
    """Merge vertices that fall in the same grid cell (cell = tol, mean position); degenerate faces go. Returns the
    number of vertices merged away. Leftovers at cell borders are left to remove_doubles."""
    co, lt, vi = _arrays(me)
    n = len(co)
    if not n:
        return 0
    key = np.floor(co / tol).astype(np.int64)
    _u, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    inv = inv.reshape(-1)
    m = len(first)
    if m == n:
        return 0
    cnt = np.bincount(inv, minlength=m).astype(np.float64)
    new = np.empty((m, 3), np.float64)
    for k in range(3):
        new[:, k] = np.bincount(inv, weights=co[:, k], minlength=m) / cnt
    start = np.concatenate([[0], np.cumsum(lt)[:-1]]).astype(np.int64)
    nvi = inv[vi].astype(np.int32)
    keep = np.ones(len(lt), bool)
    tri = lt == 3
    if tri.any():
        s = start[tri]
        a, b, c = nvi[s], nvi[s + 1], nvi[s + 2]
        keep[np.flatnonzero(tri)] = (a != b) & (b != c) & (a != c)
    for i in np.flatnonzero(~tri):  # quads and ngons: rare in AI meshes
        loop = nvi[start[i]:start[i] + lt[i]]
        keep[i] = len(set(loop.tolist())) == lt[i]
    lkeep = np.repeat(keep, lt)
    flt, fvi = lt[keep], nvi[lkeep]
    smooth = np.zeros(len(lt), bool)
    me.polygons.foreach_get("use_smooth", smooth)
    smooth = smooth[keep]
    me.clear_geometry()
    me.vertices.add(m)
    me.vertices.foreach_set("co", new.ravel())
    me.loops.add(len(fvi))
    me.loops.foreach_set("vertex_index", fvi)
    me.polygons.add(len(flt))
    me.polygons.foreach_set("loop_total", flt)
    me.polygons.foreach_set("loop_start", np.concatenate([[0], np.cumsum(flt)[:-1]]).astype(np.int32))
    me.polygons.foreach_set("use_smooth", smooth)
    me.update(calc_edges=True)
    return n - m


def _pinched(bm):
    """Vertices whose faces form more than one fan (two pieces touching in a point)."""
    k = 0
    for v in bm.verts:
        if v.is_manifold or not v.link_faces:
            continue
        faces = list(v.link_faces)
        if len(faces) < 2:
            continue
        ids_ = {f.index for f in faces}
        seen = {faces[0].index}
        stack = [faces[0]]
        while stack:
            f = stack.pop()
            for e in f.edges:
                if v not in e.verts:
                    continue
                for g in e.link_faces:
                    if g.index in ids_ and g.index not in seen:
                        seen.add(g.index)
                        stack.append(g)
        if len(seen) < len(ids_):
            k += 1
    return k


def _bad_edges(bm):
    return sum(1 for e in bm.edges if len(e.link_faces) > 2)


def _count(bm):
    """Edges with more than two faces plus pinched vertices."""
    return _bad_edges(bm) + _pinched(bm)


def _fans(v):
    """The faces around vertex v grouped into fans joined across edges at v: [[BMFace]]."""
    todo, out = {f.index: f for f in v.link_faces}, []
    while todo:
        _i, f = todo.popitem()
        fan, stack = [f], [f]
        while stack:
            g = stack.pop()
            for e in g.edges:
                if v in e.verts:
                    for h in e.link_faces:
                        if h.index in todo:
                            del todo[h.index]
                            fan.append(h)
                            stack.append(h)
        out.append(fan)
    return out


def _split_pinched(bm):
    """Give every extra face fan of a pinched vertex its own copy of the vertex (two pieces touching in a point
    become two pieces; no geometry changes) -> number of vertices split."""
    bm.faces.index_update()
    n = 0
    for v in [v for v in bm.verts if not v.is_manifold and len(v.link_faces) > 1]:
        fans = _fans(v)
        if len(fans) < 2:
            continue
        old = []
        for fan in fans[1:]:
            nv = bm.verts.new(v.co)
            for f in fan:
                try:
                    g = bm.faces.new([nv if x is v else x for x in f.verts], f)
                except ValueError:  # the same face already exists: leave this fan pinched, the count reports it
                    continue
                for a, b in zip(g.loops, [l for l in f.loops]):
                    a.copy_from(b)
                old.append(f)
        if old:
            bmesh.ops.delete(bm, geom=old, context="FACES")
            n += 1
        bm.faces.index_update()
    return n


def _normals(bm):
    """Orient the faces outward -> number of faces whose normal turned over."""
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    before = np.array([f.normal[:] for f in bm.faces], np.float64).reshape(-1, 3)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    after = np.array([f.normal[:] for f in bm.faces], np.float64).reshape(-1, 3)
    return int((np.einsum("ij,ij->i", before, after) < 0).sum()) if len(before) else 0


def _finish(bm, st):
    """Count what is left of the finished mesh: manifold faults, open loops, the longest one, triangles, area."""
    st["nonmanifold"] = _count(bm)
    left = _loops(bm)
    st["holes_left"] = len(left)
    st["longest_border_m"] = round(max((d for _e, d in left), default=0.0), 6)
    st["tris"] = sum(len(f.verts) - 2 for f in bm.faces)
    st["area"] = float(sum(f.calc_area() for f in bm.faces))


def clean_mesh(me, prm, diag):
    """Clean mesh me in place (stages in a fixed order, see the module doc); returns the stats dict."""
    st = {k: 0 for k in STATS}
    st["remeshed"] = False
    tm, t0 = {}, time.perf_counter()

    def lap(name):  # seconds since the last lap, summed per stage name
        nonlocal t0
        t1 = time.perf_counter()
        tm[name] = tm.get(name, 0.0) + t1 - t0
        t0 = t1

    lt = np.empty(len(me.polygons), np.int32)
    me.polygons.foreach_get("loop_total", lt)
    st["tris_in"] = _tri_count(lt)
    ar = np.empty(len(me.polygons), np.float64)
    me.polygons.foreach_get("area", ar)
    st["area_in"] = float(ar.sum())
    nv0 = len(me.vertices)
    tol = max(WELD_REL * diag, 1e-9)
    _grid_weld(me, tol)  # weld (numpy grid first: no bmesh on a raw soup)
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=tol)
        bm.faces.ensure_lookup_table()
        st["welded"] = nv0 - len(bm.verts)
        bm.verts.index_update()
        bm.faces.index_update()
        _split_pinched(bm)
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.verts.index_update()
        bm.faces.index_update()
        lap("weld")
        st["fragments"], st["fragment_area"], st["fragments_left"] = _fragments(bm, prm["fragments"], FRAG_GAP * diag, st)
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        lap("fragments")
        _cap_bm(bm, me, prm["max_tris"], st, tm)
        t0 = time.perf_counter()  # the cap times itself
        hm = prm["holes_mm"]
        st["holes_filled"] = _holes(bm, HOLE_AUTO * diag if hm is None else hm / 1000.0)
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        lap("holes")
        n_hid, a_hid = _internal(bm, prm["internal"], diag)
        lap("internal")
        if prm["internal"]:
            st["internal"], st["internal_area"] = n_hid, a_hid
        else:
            st["internal_left"], st["internal_left_area"] = n_hid, a_hid
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        st["flipped"] = _normals(bm)
        if _split_pinched(bm):  # the cap and the hole fill can pinch again; a split can open small loops: one more pass
            before, made = _bad_edges(bm), []
            more = _holes(bm, HOLE_AUTO * diag if hm is None else hm / 1000.0, ears=False, made=made)
            if more and _bad_edges(bm) > before:  # the fill folded onto existing faces: leave the loops open
                bmesh.ops.delete(bm, geom=[f for f in made if f.is_valid], context="FACES")
                more = 0
            if more:
                st["holes_filled"] += more
                bm.faces.ensure_lookup_table()
                bm.normal_update()
                st["flipped"] += _normals(bm)
        edges = _bad_edges(bm)
        _finish(bm, st)
        lap("normals+finish")
        bm.to_mesh(me)
    finally:
        bm.free()
    me.update()
    if prm["remesh"] is True or (prm["remesh"] == "auto" and edges > 0):
        new = _remesh(me, diag)
        lap("remesh")
        if not len(new.polygons):  # nothing came out of the voxels (a sheet, a degenerate mesh): keep the cleaned mesh
            bpy.data.meshes.remove(new)
            st["remesh_failed"] = 1
            print("clean: remesh gave an empty mesh, kept the cleaned mesh")
        else:
            bm = bmesh.new()
            try:
                bm.from_mesh(new)
                _cap_bm(bm, new, prm["max_tris"], st, tm)  # a fine voxel size can bring the count up again
                t0 = time.perf_counter()
                _normals(bm)
                _finish(bm, st)
                bm.to_mesh(me)
            finally:
                bm.free()
                bpy.data.meshes.remove(new)
            me.update()
            st["remeshed"] = True
    print("clean stages: " + ", ".join(f"{k} {v:.2f}s" for k, v in tm.items()) + f" ({st['tris_in']} tris in)")
    st["area_in"], st["area"] = round(st["area_in"], 6), round(st["area"], 6)
    st["fragment_area"] = round(st["fragment_area"], 6)
    st["internal_area"] = round(st["internal_area"], 6)
    st["fragments_left_area"] = round(st["fragments_left_area"], 6)
    st["internal_left_area"] = round(st["internal_left_area"], 6)
    return st


def _summary(tris_in, tris, s):
    parts = [f"{fmt_count(tris_in)}->{fmt_count(tris)} tris"]
    if s["welded"]:
        parts.append(f"welded {fmt_count(s['welded'])} verts")
    if s["fragments"]:
        parts.append(f"{s['fragments']} fragments")
    if s["capped_from"]:
        parts.append(f"capped ({s['cap_err'] * 1000:.2g} mm)")
    if s["holes_filled"]:
        parts.append(f"{s['holes_filled']} holes filled")
    if s["internal"]:
        parts.append(f"{fmt_count(s['internal'])} hidden faces")
    if s["flipped"]:
        parts.append(f"{s['flipped']} faces flipped")
    if s["remeshed"]:
        parts.append("remeshed")
    if s["remesh_failed"]:
        parts.append("remesh failed, kept")
    return ", ".join(parts)


@step.register
class Clean(step.Step):
    name = "clean"
    version = 1
    pipeline = True
    creates = True
    adoptable = True
    order = 25
    after = ("plan",)
    reads = ("geometry", "modifiers", "arrangement")
    params = {"fragments": 0.001, "internal": True, "holes_mm": None, "remesh": "auto", "max_tris": MAX_TRIS}
    doc_page = "intake"

    def applies(self, a):
        return intake.is_intake(a)

    def run(self, ctx):
        a = ctx.asset
        parts, tin, tout = {}, 0, 0
        agg = {k: 0 for k in STATS}
        agg["remeshed"] = False
        for p in a.parts:
            u = ids.uid(p)
            name = a.part_name(p)
            final = f"{name}_clean"
            prev = ctx.previous(final)
            if ctx.is_adopted(final) and prev is not None:  # authored by hand: keep it, only re-place it
                prev.matrix_world = rigid_split(p.matrix_world)[0]
                ctx.output(final, ("geometry",))
                continue
            me, rigid = evaluate(p, "clean", drop_vb=True)
            co = _arrays(me)[0]
            diag = float(np.linalg.norm(co.max(axis=0) - co.min(axis=0))) if len(co) else 0.0
            try:
                stats = clean_mesh(me, ctx.params_for(p), diag)
            except BaseException:  # me is not registered with the transaction yet: do not orphan it
                bpy.data.meshes.remove(me)
                raise
            o = ctx.txn.new_object(final, me, working=True)
            o["vb_part"] = u
            o.matrix_world = rigid
            ctx.txn.replace(prev, o)
            ctx.output(final, ("geometry",))
            parts[u] = stats
            for k, v in stats.items():
                agg[k] = (agg[k] or v if isinstance(v, bool) else max(agg[k], v) if k in ("longest_border_m", "cap_err")
                          else agg[k] + v)
            tin += stats["tris_in"]
            tout += stats["tris"]
        ctx.data["parts"] = parts
        rec = intake.record(a) or {}
        ctx.data["source"] = {k: rec.get(k) for k in ("file", "sha256", "tool", "license", "kind")}
        return _summary(tin, tout, agg)
