"""unwrap: seams (source seams, sharp edges, angle, box charts), unwrap, joint packing per texture set.

Reports the achieved texel density. The layout version (uv_layout_hash per texture set) binds paint layers: a new
layout under existing paint layers is a conflict unless paint='transfer' is given for that run; then every bound layer
moves through the mesh surface onto the new layout (paint.transfer), checked before the layers and UVs are released
together (vb.rollback restores both)."""
import math

import bmesh
import bpy
import numpy as np

from .. import facets, ids, paint, profile, step, uvpack
from ..step import Finding

LAYOUTS = {}  # name -> callable(objs) assigning UVs (named reference layouts, e.g. from the test crate)
UV = "UVMap"
TOLERANCE = 0.9  # achieved texel density counts as on target from 90% (UV use varies 50-75%)


TUBE_TURN = math.radians(180.0)  # a tube piece turns at most this much (measured on the stage-3c ropes and
# the hasp wire: more pieces cost more margin than their straighter strips save in packing)


def _box_chart(f):
    n = f.normal
    ax = max(range(3), key=lambda i: abs(n[i]))
    return ax * 2 + (n[ax] > 0)


def _components(faces, linked):
    """Connected components of faces; linked(face) -> neighbour faces."""
    seen, out = set(), []
    for f in faces:
        if f in seen:
            continue
        comp, stack = [], [f]
        seen.add(f)
        while stack:
            g = stack.pop()
            comp.append(g)
            for h in linked(g):
                if h not in seen:
                    seen.add(h)
                    stack.append(h)
        out.append(comp)
    return out


def _topology(faces, fset, hard):
    """(boundary loops as (vertex list, length), genus) of a face set: boundary edges are hard or border the rest."""
    verts, edges, adj = set(), set(), {}
    for f in faces:
        verts.update(f.verts)
        for e in f.edges:
            if e in edges:
                continue
            edges.add(e)
            if hard[e.index] or sum(g in fset for g in e.link_faces) != 2:
                a, b = e.verts
                adj.setdefault(a, []).append((b, e))
                adj.setdefault(b, []).append((a, e))
    loops, seen = [], set()
    for v in adj:
        if v in seen:
            continue
        comp, stack, ln = [], [v], set()
        seen.add(v)
        while stack:
            u = stack.pop()
            comp.append(u)
            for w, e in adj[u]:
                ln.add(e)
                if w not in seen:
                    seen.add(w)
                    stack.append(w)
        loops.append((comp, math.fsum(e.calc_length() for e in ln)))
    chi = len(verts) - len(edges) + len(faces)
    return loops, (2 - chi - len(loops)) // 2


def _dijkstra(sources, adj, stop=None):
    """Shortest distances (and predecessors) over adj {vert: {vert: (cost, edge)}} from the source verts."""
    import heapq
    dist, prev = {v: 0.0 for v in sources}, {}
    heap = [(0.0, v.index, v) for v in sources]
    heapq.heapify(heap)
    while heap:
        d, _i, v = heapq.heappop(heap)
        if d > dist.get(v, math.inf):
            continue
        if stop is not None and v in stop:
            return dist, prev, v
        for u, (w, e) in adj.get(v, {}).items():
            nd = d + w
            if nd < dist.get(u, math.inf):
                dist[u], prev[u] = nd, (v, e)
                heapq.heappush(heap, (nd, u.index, u))
    return dist, prev, None


def _graph(faces, fset, hard, cost):
    """Vertex graph over the inner edges of a face set; cost(edge) -> weight."""
    adj = {}
    for f in faces:
        for e in f.edges:
            if hard[e.index] or sum(g in fset for g in e.link_faces) != 2:
                continue
            a, b = e.verts
            w = cost(e)
            adj.setdefault(a, {})[b] = (w, e)
            adj.setdefault(b, {})[a] = (w, e)
    return adj


def _length_seam(faces, fset, hard, loops):
    """Edges of the cheapest path between the two boundary loops of an annulus over its inner edges: cost = length,
    lower underneath, so the seam runs along the hidden side where it can."""
    adj = _graph(faces, fset, hard,
                 lambda e: e.calc_length() * (1.25 + 0.75 * sum(g.normal.z for g in e.link_faces) / 2.0))
    start = set(loops[0][0])
    for v in start:  # rays leave loop 0 only through inner edges, never along it
        adj[v] = {u: we for u, we in adj.get(v, {}).items() if u not in start}
    _dist, prev, end = _dijkstra(start, adj, stop=set(loops[1][0]))
    if end is None:
        return None
    path, v = [], end
    while v in prev:
        v, e = prev[v]
        path.append(e)
    return path


def _tube_pieces(region, rset, hard, loops):
    """Split a tube (an annulus) along its length wherever it has turned TUBE_TURN since the start of the piece:
    the position along the tube is d0 / (d0 + d1) from the distances to both end loops; the axis runs through the
    centroids of slices one tube radius long."""
    adj = _graph(region, rset, hard, lambda e: e.calc_length())
    d0 = _dijkstra(set(loops[0][0]), adj)[0]
    d1 = _dijkstra(set(loops[1][0]), adj)[0]
    circ = max(ln for _v, ln in loops)
    length = sum(f.calc_area() for f in region) / max(circ, 1e-9)
    nbin = max(1, int(length / max(circ / (2.0 * math.pi), 1e-9)))

    def pos(f):
        t = [d0.get(v, 0.0) / max(d0.get(v, 0.0) + d1.get(v, 0.0), 1e-12) for v in f.verts]
        return min(nbin - 1, int(sum(t) / len(t) * nbin))

    slot = {f: pos(f) for f in region}
    cent, wsum = [None] * nbin, [0.0] * nbin
    for f in region:
        a, k = f.calc_area(), slot[f]
        c = f.calc_center_median() * a
        cent[k] = c if cent[k] is None else cent[k] + c
        wsum[k] += a
    pts = [cent[k] / wsum[k] for k in range(nbin) if wsum[k] > 0.0]
    keys = [k for k in range(nbin) if wsum[k] > 0.0]
    piece_of_bin, piece, ref = {}, 0, None
    for j, k in enumerate(keys):
        d = pts[min(j + 1, len(pts) - 1)] - pts[max(j - 1, 0)]
        if d.length > 1e-12:
            d = d.normalized()
            if ref is None:
                ref = d
            elif ref.angle(d, 0.0) > TUBE_TURN:
                piece, ref = piece + 1, d
        piece_of_bin[k] = piece
    label = {f: piece_of_bin.get(slot[f], 0) for f in region}
    return _components(region, lambda f: [g for e in f.edges if not hard[e.index] for g in e.link_faces
                                          if g is not f and g in rset and label[g] == label[f]])


THIN_USE = 0.7  # UV use expected after packing (uvpack), for the density the thin-chart width is measured in
THIN_STRAIGHT = 0.98  # a hinge is straight when its end points are this close to its length apart
THIN_FOLD = math.radians(120.0)  # no hinge folds back further than this (the strip would land on its neighbour)


def _chain_ends(edges):
    """End vertices of a single open chain of edges, else None (branches, loops or several pieces)."""
    deg = {}
    for e in edges:
        for v in e.verts:
            deg[v] = deg.get(v, 0) + 1
    ends = [v for v, k in deg.items() if k == 1]
    if len(ends) != 2 or any(k > 2 for k in deg.values()):
        return None
    adj = {}
    for e in edges:
        a, b = e.verts
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    seen, stack = {ends[0]}, [ends[0]]
    while stack:
        for w in adj[stack.pop()]:
            if w not in seen:
                seen.add(w)
                stack.append(w)
    return ends if len(seen) == len(deg) else None


def _absorb_thin(faces, cuttable, cut, thin_m):
    """Seams to drop so that thin charts (mean width 2 * area / perimeter under thin_m: steps, tabs, recess walls)
    join a neighbour chart over one straight hinge: they unfold flat with it, without distortion, and no longer pay
    a margin all around. cuttable(e): the seam may go (angle or box-chart seams, never shading seams or borders)."""
    owner, charts = {}, []
    for c in _components(faces, lambda f: [g for e in f.edges if e not in cut for g in e.link_faces if g is not f]):
        for f in c:
            owner[f] = len(charts)
        charts.append(set(c))
    keep = set()
    alive = list(range(len(charts)))

    def members(i):  # by index: sets of BMesh faces iterate in memory order, which differs from run to run
        return sorted(charts[i], key=lambda f: f.index)

    def width(i):
        fs = members(i)
        area = math.fsum(f.calc_area() for f in fs)
        per = math.fsum(e.calc_length() for f in fs for e in f.edges
                        if not any(g is not f and owner.get(g) == i for g in e.link_faces))
        return 2.0 * area / per if per > 0.0 else math.inf

    for i in sorted(alive, key=lambda i: (round(width(i), 9), i)):  # ties (symmetric parts) in a fixed order
        if not charts[i] or width(i) >= thin_m:  # merged away, or no longer thin after taking in a strip
            continue
        shared = {}
        for f in members(i):
            for e in f.edges:
                for g in e.link_faces:
                    j = owner.get(g)
                    if g is not f and j is not None and j != i:
                        shared.setdefault(j, []).append(e)
        best = None
        for j in sorted(shared):
            edges = shared[j]
            if not all(cuttable(e) for e in edges):
                continue
            ends = _chain_ends(edges)
            if ends is None:
                continue
            ln = math.fsum(e.calc_length() for e in edges)
            if (ends[0].co - ends[1].co).length < THIN_STRAIGHT * ln:
                continue
            if any(e.link_faces[0].normal.angle(e.link_faces[1].normal, 0.0) > THIN_FOLD for e in edges):
                continue
            if best is None or ln > best[0] + 1e-9:  # equal hinges: the first chart keeps it
                best = (ln, j, edges)
        if best is None:
            continue
        _ln, j, edges = best
        keep.update(edges)
        for f in charts[i]:
            owner[f] = j
        charts[j] |= charts[i]
        charts[i] = set()
    return keep


def _seams(obj, angle_deg, thin_m=0.0):
    """Mark seams: existing seams, sharp edges, edges sharper than angle; then per smooth region either box charts or,
    on tubes (ropes, wires, pipes, rings: the normal turns around one axis), pieces along the main axis with one
    length seam each, so a tube unrolls into a few strips instead of four thin box-chart strips per piece (every
    island costs a margin all around it). Last, charts thinner than thin_m (metres) join a neighbour over a straight
    hinge (_absorb_thin)."""
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()
    bm.edges.index_update()
    lim = math.radians(angle_deg)
    hard = [False] * len(bm.edges)
    bend = [0.0] * len(bm.edges)
    for e in bm.edges:
        lf = e.link_faces
        if e.seam or not e.smooth or len(lf) != 2:
            hard[e.index] = True
            continue
        bend[e.index] = lf[0].normal.angle(lf[1].normal, 0.0)
        hard[e.index] = bend[e.index] > lim
    cut = set()
    regions = _components(list(bm.faces), lambda f: [g for e in f.edges if not hard[e.index]
                                                     for g in e.link_faces if g is not f])
    for region in regions:
        rset, tube = set(region), set()
        loops, genus = _topology(region, rset, hard)
        thin = len(loops) == 2 and sum(f.calc_area() for f in region) >= max(ln for _v, ln in loops) ** 2
        if genus == 0 and thin:
            pieces = _tube_pieces(region, rset, hard, loops)
            owner = {f: i for i, p in enumerate(pieces) for f in p}
            for p in pieces:
                pset = set(p)
                plo, pg = _topology(p, pset, hard)
                path = _length_seam(p, pset, hard, plo) if pg == 0 and len(plo) == 2 else None
                if path is not None:
                    cut.update(path)
                    tube |= pset
            for f in tube:
                for e in f.edges:
                    if any(g is not f and owner.get(g) != owner[f] for g in e.link_faces):
                        cut.add(e)  # ring cut between pieces, or the border to a box-charted piece
        for f in region:
            if f in tube:
                continue
            for e in f.edges:
                if hard[e.index]:
                    continue
                g = next((g for g in e.link_faces if g is not f), None)
                if g is not None and g not in tube and _box_chart(g) != _box_chart(f):
                    cut.add(e)
    shading = [e.seam or not e.smooth or len(e.link_faces) != 2 for e in bm.edges]
    cut |= {e for e in bm.edges if hard[e.index]}
    if thin_m > 0.0:
        cut -= _absorb_thin(list(bm.faces), lambda e: not shading[e.index], cut, thin_m)
    for e in bm.edges:
        e.seam = e in cut
    bm.to_mesh(me)
    bm.free()


def _select_only(objs, active):
    vl = bpy.context.view_layer
    for o in vl.objects:
        if o.select_get():
            o.select_set(False)
    for o in objs:
        o.hide_set(False)
        o.select_set(True)
    vl.objects.active = active


def _edit(objs, fn):
    _select_only(objs, objs[0])
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.select_all(action="SELECT")
        fn()
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")


UNFOLD_GAP = 0.002  # islands apart after unfolding: two that touch along a seam with equal UVs would pack as one


def _unfold(angle_based=False):
    # margin 0 let the unwrapper lay a box's side right against its front (same height): identical UVs on the seam
    # joined the islands, the pack kept them so, and the hard edge lost its seam (uv.hard_seam).
    # Angle based for midpoly parts: a box chart holds the corner patches of its chamfers (curved, so the chart cannot
    # lie flat without distortion). The angle-based unwrapper keeps the error at those corners; the minimum-stretch
    # one spread it along the long thin triangles of the chamfer strips and flat faces that end there (crate, 9 mm
    # chamfers: strips anisotropic 4:1 in the median, the 42 mm sides of the lid 3:2; angle based: 1.04:1 and at most
    # 1.05:1). bevelbake and highlow bake meshes have no chamfers and keep minimum stretch (Blender 4.3+): angle based
    # lost seams on hard edges of the reference crate's ropes (uv.hard_seam), and a rope island deviated from its
    # high on 15% instead of at most 7% (bake.compare, an error)
    if not angle_based:
        try:
            bpy.ops.uv.unwrap(method="MINIMUM_STRETCH", margin=UNFOLD_GAP)
            return
        except TypeError:  # Blender 4.2: no minimum-stretch unwrapper
            pass
    bpy.ops.uv.unwrap(method="ANGLE_BASED", margin=UNFOLD_GAP)


def _average_scale():
    bpy.ops.uv.average_islands_scale()  # one texel density for all islands (33% -> 57% UV use on the crate)


def _pack(margin, rotate, scale=True, pin=False):
    # AABB: instant and near-optimal for hard-surface islands; CONVEX/CONCAVE take 10-20 s even for 18 islands
    def fn():
        kw = {"pin": True, "pin_method": "LOCKED"} if pin else {}
        bpy.ops.uv.pack_islands(rotate=rotate, scale=scale, margin_method="FRACTION", margin=margin,
                                shape_method="AABB", **kw)
    return fn


def _pin(objs, value):
    """Pin (or unpin and drop the pin layer again) every UV of the objects."""
    _edit(objs, lambda: bpy.ops.uv.pin(clear=not value))
    if value:
        return
    for o in objs:
        a = o.data.attributes.get(".pn." + UV)
        if a is not None:
            try:
                o.data.attributes.remove(a)
            except (RuntimeError, TypeError):  # internal layer: an all-False pin layer changes nothing
                pass


def _uv_map(objs, fn):
    """Apply fn(uv array n x 2) -> array to the active UV layer of every object."""
    for o in objs:
        data = o.data.uv_layers.active.data
        uv = np.empty(len(data) * 2, dtype=np.float64)
        data.foreach_get("uv", uv)
        data.foreach_set("uv", fn(uv.reshape(-1, 2)).ravel())
        o.data.update()


def _auto(objs, margin, aspect=1.0, tiles=None, locked=(), angle_based=()):
    """Unwrap, then pack. aspect = w / h: V is stretched first and islands keep their orientation (isotropic texels
    in a non-square texture). tiles: lists of objects packed into UDIM tiles 0..n-1 at one common scale. locked:
    adopted objects; their UVs stay as they are and the others are packed around them. angle_based: the objects
    unwrapped angle based (midpoly, see _unfold)."""
    free = [o for o in objs if o not in locked]
    if not free:
        return
    for abf in (False, True):
        group = [o for o in free if (o in angle_based) == abf]
        if group:
            _edit(group, lambda: _unfold(abf))
    _edit(free, _average_scale)
    if aspect != 1.0:
        _uv_map(free, lambda uv: uv * (1.0, aspect))
    rotate = aspect == 1.0
    if locked:
        _pin(locked, True)
        try:
            _edit(objs, _pack(margin, rotate, pin=True))
        finally:
            _pin(locked, False)
        return
    if not tiles or len(tiles) < 2:
        _edit(objs, _pack(margin, rotate))
        if rotate:
            _repack_if_better(objs, margin)
        return
    before = [_areas(t)[0] for t in tiles]
    _edit(tiles[0], _pack(margin, rotate))
    fs = [math.sqrt(_areas(tiles[0])[0] / before[0])]
    for t, b in zip(tiles[1:], before[1:]):
        _edit(t, _pack(margin, rotate))
        fs.append(math.sqrt(_areas(t)[0] / b))
    f = min(fs)
    for i, t in enumerate(tiles):
        if fs[i] > f * 1.0001:  # same texel density in every tile: shrink, then place again without scaling
            _uv_map(t, lambda uv, k=f / fs[i]: uv * k)
            _edit(t, _pack(margin, rotate, scale=False))
        if i:
            _uv_map(t, lambda uv, d=float(i): uv + (d, 0.0))


def _repack_if_better(objs, margin):
    """Blender's AABB packer leaves gaps between a few large panels: pack the same islands with uvpack (square
    maps only) and keep that layout when it reaches more UV area."""
    before = []
    for o in objs:
        d = o.data.uv_layers.active.data
        a = np.empty(len(d) * 2, dtype=np.float64)
        d.foreach_get("uv", a)
        before.append(a)
    area0 = _areas(objs)[0]
    if uvpack.repack(objs, UV, margin) is not None and _areas(objs)[0] > area0 * 1.0001:
        return True
    for o, a in zip(objs, before):
        o.data.uv_layers.active.data.foreach_set("uv", a)
        o.data.update()
    return False


def _geo_area(objs):
    tot = 0.0
    for o in objs:
        a = np.empty(len(o.data.polygons), dtype=np.float64)
        o.data.polygons.foreach_get("area", a)
        tot += float(a.sum())
    return tot


def _tiles(objs, n):
    """Greedy: parts by area (largest first) onto the tile with the least area so far."""
    tiles = [[] for _ in range(n)]
    load = [0.0] * n
    for o in sorted(objs, key=lambda o: (-_geo_area([o]), o.name)):
        i = load.index(min(load))
        tiles[i].append(o)
        load[i] += _geo_area([o])
    return [sorted(t, key=lambda o: o.name) for t in tiles if t]


def _areas(objs):
    uv_area = geo_area = 0.0
    for o in objs:
        me = o.data
        uv = me.uv_layers.active.data
        for p in me.polygons:
            geo_area += p.area
            pts = [uv[i].uv for i in p.loop_indices]
            s = 0.0
            for i in range(len(pts)):
                x1, y1 = pts[i]
                x2, y2 = pts[(i + 1) % len(pts)]
                s += x1 * y2 - x2 * y1
            uv_area += abs(s) * 0.5
    return uv_area, geo_area


def _islands(objs):
    from bpy_extras import mesh_utils
    return sum(len(mesh_utils.mesh_linked_uv_islands(o.data)) for o in objs)


EPS = 1e-4


def _outside(o, tiles):
    """True when o's bake UVs leave [0, tiles] x [0, 1]."""
    d = o.data.uv_layers.get(UV)
    if d is None or not len(d.data):
        return False
    x = np.empty(len(d.data) * 2)
    d.data.foreach_get("uv", x)
    x = x.reshape(-1, 2)
    return bool(x.min() < -EPS or x[:, 0].max() > tiles + EPS or x[:, 1].max() > 1 + EPS)


@step.register
class Unwrap(step.Step):
    name = "unwrap"
    adoptable = True
    # 3: islands apart after unfolding (a seam between touching islands got lost); 4: midpoly parts angle based
    version = 4
    pipeline = True
    order = 60
    after = ("plan", "freeze")
    reads = ("config",)
    # None: from the asset configuration (texel/res 'auto' = from the design camera, importance and platform)
    params = {"layout": "auto", "angle": 60.0, "margin_px": None, "texel": None, "res": None, "udim": False}

    def _texsets(self, ctx):
        plan = ctx.upstream("plan")["data"]
        out = {}
        for t, rec in plan["texsets"].items():
            parts = [u for u, p in plan["parts"].items() if p["texset"] == t]
            objs = [o for o in ctx.asset.generated() if o.get("vb_part") in parts and o.name.endswith("_bake")]
            out[t] = (sorted(objs, key=lambda o: o.name), rec["res"])
        return out

    def _resolution(self, ctx, spec, area, target, n_objs):
        """-> ((w, h), tiles, capped)."""
        cfg, prm = ctx.asset.config, ctx.params
        spec = prm["res"] if prm["res"] is not None else spec
        if spec in (None, "auto"):
            w, h, capped = profile.auto_res(area, target, cfg)
        else:
            w, h = (spec[0], spec[1]) if isinstance(spec, (list, tuple)) else (spec, spec)
            w, h, capped = int(w), int(h), False
        tiles = 1
        if prm["udim"] and (capped or spec not in (None, "auto")):
            if spec in (None, "auto"):
                w = h = profile.max_res(cfg)
            need = area * target * target / 0.6
            tiles = max(1, min(math.ceil(need / (w * h)), n_objs))
            capped = False
        return (w, h), tiles, capped

    def _layout(self, ctx, objs, layout, res, margin, tiles):
        locked = [o for o in objs if ctx.is_adopted(o.name)]
        if layout != "auto":
            free = [o for o in objs if o not in locked]
            if free:
                LAYOUTS[layout](free)
            return
        # seams exist only while unwrapping: the bake mesh geometry (freeze's output) stays untouched
        geo = _geo_area([o for o in objs if o not in locked])
        dens = min(res) * math.sqrt(THIN_USE / geo) if geo > 0.0 else 0.0
        thin = 2.0 * margin / dens if dens else 0.0  # a chart narrower than two margins (at the expected density)
        kept = []
        for o in objs:
            if o in locked:
                continue
            s = np.zeros(len(o.data.edges), dtype=bool)
            o.data.edges.foreach_get("use_seam", s)
            kept.append((o, s))
            _seams(o, ctx.params["angle"], thin)
        parts = ctx.upstream("plan")["data"]["parts"]
        midpoly = [o for o in objs if parts.get(o.get("vb_part"), {}).get("workflow") == "midpoly"]
        try:
            _auto(objs, margin / float(min(res)), res[0] / float(res[1]), None if locked else tiles, locked, midpoly)
        finally:
            for o, s in kept:
                o.data.edges.foreach_set("use_seam", s)
                o.data.update()

    def run(self, ctx):
        layout = ctx.params["layout"]
        if layout != "auto" and layout not in LAYOUTS:
            raise step.txn.TxnFailed(f"layout {layout!r} is not registered in this session: pass layout=<function> "
                                     "or layout='auto'")
        cfg = ctx.asset.config
        engine = cfg.get("engine", "unreal")
        if ctx.params["udim"] and engine != "unreal":
            raise step.txn.TxnFailed(f"udim: {engine.capitalize()} has no UDIM; use more texsets or a lower texel "
                                     "density")
        named = set(ctx.force) if isinstance(ctx.force, (list, tuple, set)) else set()
        for f in ((ctx.upstream("freeze") or {}).get("data") or {}).get("uv_transfer", ()):
            if f not in named:  # transferred UVs count as authored: pinned, the rest packs around them
                ctx.adopted.setdefault(f, None)
        tcfg = dict(cfg, texel=ctx.params["texel"]) if ctx.params["texel"] is not None else cfg
        target = profile.texel_target(tcfg)
        sel = [(o, o.select_get()) for o in bpy.context.view_layer.objects]
        active = bpy.context.view_layer.objects.active
        lines = []
        try:
            for t, (objs, spec) in self._texsets(ctx).items():
                if not objs:
                    continue
                for o in objs:
                    ctx.txn.backup_uv(o.data, UV)
                    if o.data.uv_layers.get(UV) is None:
                        o.data.uv_layers.new(name=UV)
                    o.data.uv_layers.active = o.data.uv_layers[UV]
                geo = _geo_area(objs)
                res, ntiles, capped = self._resolution(ctx, spec, geo, target, len(objs))
                auto_res = (ctx.params["res"] if ctx.params["res"] is not None else spec) in (None, "auto")
                for _attempt in range(3):
                    margin = profile.margin_px(ctx.params["margin_px"] or cfg.get("margin_px"), res)
                    tiles = _tiles(objs, ntiles) if ntiles > 1 else None
                    self._layout(ctx, objs, layout, res, margin, tiles)
                    uv_area, geo_area = _areas(objs)
                    density = math.sqrt(uv_area * res[0] * res[1] / geo_area) if geo_area else 0.0
                    if not auto_res or tiles or capped or density >= TOLERANCE * target:
                        break
                    # the packer reached less than auto_res assumed: size again with the efficiency it reached
                    w, h, capped = profile.auto_res(geo, target, cfg, efficiency=max(uv_area * 0.98, 0.05))
                    if w * h <= res[0] * res[1]:
                        break
                    res = (w, h)
                ntiles = len(tiles) if tiles else 1
                capped = capped or (auto_res and not tiles and density < TOLERANCE * target
                                    and max(res) >= profile.max_res(cfg))
                out = [o.name for o in objs if _outside(o, ntiles)]
                if out:  # never publish such a layout; adopted UVs are the usual cause (the rest packs around them)
                    out = [n for n in out if ctx.is_adopted(n)] or out
                    one = len(out) == 1
                    where = "the 0-1 tile" if ntiles == 1 else f"its {ntiles} UDIM tiles"
                    ctx.findings.append(Finding("uv_outside", "error", t, (
                        f"{', '.join(out)} {'has' if one else 'have'} UVs outside {where}; move them back or "
                        f"force={out!r} re-unwraps {'it' if one else 'them'}"), None))
                for o in objs:
                    o.hide_set(True)
                    ctx.output(o.name, ("uv",))
                if capped:
                    alt = "lower texel, more texsets, udim=True (unreal) or tiling materials" if engine == "unreal" \
                        else "lower texel, more texsets or tiling materials"
                    ctx.findings.append(Finding("res_capped", "warn", t, (
                        f"res capped at {profile.max_res(cfg)} (max for {cfg.get('platform')}): {round(density)} px/m "
                        f"< target {round(target)}; {alt}"), None))
                h = facets.combine(*(facets.uv_layout(o.data, UV) for o in objs))
                ctx.data.setdefault("uv", {})[t] = {
                    "hash": h, "islands": _islands(objs), "density": round(density), "use": round(uv_area / ntiles, 4),
                    "res": list(res), "margin": margin, "target": round(target), "tiles": ntiles, "capped": capped}
                lines.append(t)
        finally:
            for o, s in sel:
                try:
                    o.select_set(s)
                except (ReferenceError, RuntimeError):
                    pass
            bpy.context.view_layer.objects.active = active
        main = ctx.data["uv"][lines[0]] if lines else None
        if main is None:
            return "no bake meshes"
        moved = self._transfer_paint(ctx) if ctx.call.get("paint") == "transfer" else []
        extra = f" (+{len(lines) - 1} texsets)" if len(lines) > 1 else ""
        udim = f", {main['tiles']} UDIM tiles" if main["tiles"] > 1 else ""
        return (f"{main['islands']} islands, {main['density']} px/m (target {main['target']}), "
                f"UV use {round(main['use'] * 100)}%, {main['res'][0]}x{main['res'][1]}, "
                f"margin {main['margin']}px{udim}{extra}" + (f"; paint moved: {', '.join(moved)}" if moved else ""))

    def _transfer_paint(self, ctx):
        """Move the paint layers bound to an older layout onto the new one (paint='transfer'): staged in
        ctx.asset_set (released with the UVs); a layer that cannot move stops the run with a conflict."""
        import json
        import os
        import tempfile
        from .. import ledger, raster, texgen
        L = ledger.current()
        allp = json.loads(json.dumps(L.asset(ctx.asset.uid).get("paint") or {}))
        moved = []
        sets = self._texsets(ctx)
        for t, rec in ctx.data.get("uv", {}).items():
            recs = allp.get(t) or []
            w, h = (int(v) for v in rec["res"])
            for r in recs:  # the same layout at another resolution: resampled (spec 11)
                if r["uv"] == rec["hash"] and paint.width(r["res"]) != w:
                    img = paint.resize(raster.load(L.store.path(r["file"])), h, w)
                    fd, tmp = tempfile.mkstemp(suffix=".png")
                    os.close(fd)
                    try:
                        raster.save(tmp, img, bits=16 if r["map"] == "Normal" else 8)
                        r.update(file=L.store.put_file(tmp, ".png"), res=[w, h])
                    finally:
                        os.remove(tmp)
                    moved.append(f"{r['name']} resampled to {w}x{h}")
            if not any(r["uv"] != rec["hash"] for r in recs):
                continue
            objs = sets[t][0]
            new = np.concatenate([paint.corner_uvs(o.data) for o in objs]) if objs else np.zeros((0, 3, 2))
            snap = paint.snapshot(objs)
            for r in list(recs):
                if r["uv"] == rec["hash"]:
                    continue
                why = None
                path = L.store.path(r["snap"]) if r.get("snap") else None
                if path is None:
                    why = "no layout snapshot (painted before stage 4): repaint it on the new layout"
                else:
                    with np.load(path) as z:
                        names, shapes = [str(x) for x in z["names"]], [str(x) for x in z["shapes"]]
                        old = [z[f"uv{i}"].astype(np.float64) for i in range(len(names))]
                    if names != [o.name for o in objs]:
                        why = f"bake meshes changed ({', '.join(sorted(set(names) ^ {o.name for o in objs}))})"
                    else:
                        changed = [o.name for o, sh, u in zip(objs, shapes, old)
                                   if sh != facets.geometry(o.data, seams=False) or len(u) != len(o.data.polygons)]
                        if changed:
                            why = f"shape of {', '.join(changed)} changed since it was painted (freeze ran)"
                if why is None:
                    img = raster.load(L.store.path(r["file"]))
                    out, why = paint.transfer(img, r["map"], np.concatenate(old), new, tuple(rec["res"]),
                                              rec["margin"], texgen, raster.dilate, tile=int(r.get("tile") or 0),
                                              tiles=int(rec.get("tiles") or 1))
                if why is not None:
                    raise step.txn.TxnFailed(f"conflict: paint transfer {t}: layer {r['name']} ({r['map']}): {why}; "
                                             "the layer stays on the old layout")
                for i, (kd, tile_img) in enumerate(sorted(out.items())):  # one layer per tile the paint lands on
                    fd, tmp = tempfile.mkstemp(suffix=".png")
                    os.close(fd)
                    try:
                        raster.save(tmp, tile_img, bits=16 if r["map"] == "Normal" else 8)
                        q = r if i == 0 else dict(r, name=f"{r['name']}_{1001 + kd}")
                        q.update(file=L.store.put_file(tmp, ".png"), uv=rec["hash"], res=list(rec["res"]), snap=snap)
                        q.pop("tile", None)
                        if kd:
                            q["tile"] = kd
                        if i:
                            recs[:] = [x for x in recs if x["name"] != q["name"]] + [q]
                    finally:
                        os.remove(tmp)
                    moved.append(q["name"] + (f"@{1001 + kd}" if int(rec.get("tiles") or 1) > 1 else ""))
        if moved:
            ctx.asset_set["paint"] = allp
        return moved

    def verify(self, ctx):
        out = []
        if ctx.call.get("paint") == "transfer":
            return out  # run() moved every bound layer (staged in ctx.asset_set) or stopped with a conflict
        for t, rec in ctx.data.get("uv", {}).items():
            lays = paint.layers(ctx.asset, t)
            bound = [l for l in lays if l.uv != rec["hash"]]
            if bound:
                names = ", ".join(f"{l.name} ({l.map})" for l in bound)
                out.append(Finding("conflict_paint", "error", t,
                                   f"conflict: texset {t}: new UV layout under paint layers {names} bound to the "
                                   "current one; keep the layout, or paint='transfer' moves the layers", None))
                continue
            w = int(rec["res"][0])
            other = [l for l in lays if paint.width(l.res) != w]
            if other:  # same layout, another resolution: never resampled silently (spec 11)
                names = ", ".join(f"{l.name} ({l.map}, {paint.width(l.res)})" for l in other)
                out.append(Finding("conflict_paint", "error", t,
                                   f"conflict: texset {t}: resolution {w} under paint layers {names}; keep the "
                                   "resolution, or paint='transfer' resamples the layers", None))
        return out
