"""Rectangle packing for UV islands (unwrap): each island turned into its smallest bounding rectangle (rotating
calipers over the convex hull), then MaxRects (best short side fit, 90 degree turns allowed) with a binary search
for the largest common scale. Blender's AABB packer leaves a quarter of the texture empty on props with a few large
panels and many small parts; this one is tried after it and kept when it reaches more texels.

pack(rects, margin) works on plain (w, h) sizes and needs no Blender; islands()/apply() read and write the UVs."""
import math

import numpy as np

# pack() is about cubic in the island count (256 islands 3 s, 512 21 s, 1024 212 s): with more, Blender's layout stays.
# An AI mesh kept at 400k triangles unwraps into thousands of islands, and the 1M-triangle intake ran into a timeout.
MAX_ISLANDS = 400


def _hull(pts):
    """Convex hull (monotone chain) of n x 2 points, counter-clockwise, without repeating the first point."""
    p = np.unique(np.round(np.asarray(pts, dtype=np.float64), 12), axis=0)
    if len(p) < 3:
        return p
    p = p[np.lexsort((p[:, 1], p[:, 0]))]

    def half(seq):
        out = []
        for q in seq:
            while len(out) >= 2:
                (ax, ay), (bx, by) = out[-2], out[-1]
                if (bx - ax) * (q[1] - ay) - (by - ay) * (q[0] - ax) > 1e-15:
                    break
                out.pop()
            out.append((q[0], q[1]))
        return out
    lower, upper = half(p), half(p[::-1])
    return np.array(lower[:-1] + upper[:-1])


def min_rect(pts):
    """(angle, (x0, y0), w, h): rotating the points by -angle puts them into the box x0..x0+w, y0..y0+h of least
    area (ties: the first hull edge, so axis-aligned islands stay as they are)."""
    h = _hull(pts)
    if len(h) < 3:
        q = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
        lo, hi = q.min(axis=0), q.max(axis=0)
        return 0.0, (float(lo[0]), float(lo[1])), float(hi[0] - lo[0]), float(hi[1] - lo[1])
    best = None
    edges = np.roll(h, -1, axis=0) - h
    angles = [0.0] + [math.atan2(e[1], e[0]) % (math.pi / 2.0) for e in edges]
    for a in angles:
        c, s = math.cos(a), math.sin(a)
        r = h @ np.array([[c, -s], [s, c]])  # rotate by -a
        lo, hi = r.min(axis=0), r.max(axis=0)
        area = float((hi[0] - lo[0]) * (hi[1] - lo[1]))
        if best is None or area < best[0] * (1.0 - 1e-9):
            best = (area, a, (float(lo[0]), float(lo[1])), float(hi[0] - lo[0]), float(hi[1] - lo[1]))
    return best[1:]


def _place(sizes, size):
    """MaxRects-BSSF into a size x size square: [(x, y, turned)] in the order of sizes, or None when one does not fit.
    sizes: padded (w, h); larger ones first is the caller's job."""
    free = [(0.0, 0.0, size, size)]
    out = []
    eps = 1e-12
    for w, h in sizes:
        best = None
        for fx, fy, fw, fh in free:
            for tw, th, turned in ((w, h, False), (h, w, True)):
                if tw <= fw + eps and th <= fh + eps:
                    a, b = fw - tw, fh - th
                    key = (min(a, b), max(a, b))
                    if best is None or key < best[0]:
                        best = (key, fx, fy, tw, th, turned)
        if best is None:
            return None
        _k, x, y, tw, th, turned = best
        out.append((x, y, turned))
        nxt = []
        for fx, fy, fw, fh in free:
            if x >= fx + fw - eps or x + tw <= fx + eps or y >= fy + fh - eps or y + th <= fy + eps:
                nxt.append((fx, fy, fw, fh))
                continue
            if x > fx + eps:
                nxt.append((fx, fy, x - fx, fh))
            if x + tw < fx + fw - eps:
                nxt.append((x + tw, fy, fx + fw - x - tw, fh))
            if y > fy + eps:
                nxt.append((fx, fy, fw, y - fy))
            if y + th < fy + fh - eps:
                nxt.append((fx, y + th, fw, fy + fh - y - th))
        nxt.sort(key=lambda r: -r[2] * r[3])
        free = []
        for r in nxt:  # drop rectangles inside another one
            if not any(o[0] <= r[0] + eps and o[1] <= r[1] + eps and o[0] + o[2] >= r[0] + r[2] - eps
                       and o[1] + o[3] >= r[1] + r[3] - eps for o in free):
                free.append(r)
    return out


def pack(rects, margin, iters=22):
    """Largest scale s with every island (w * s, h * s) plus margin around it in the unit square: (s, [(x, y,
    turned)]) with (x, y) the island's corner (margin / 2 inside its padded cell), or (0, None), also above
    MAX_ISLANDS."""
    if not rects or len(rects) > MAX_ISLANDS:
        return 0.0, None
    area = sum(w * h for w, h in rects)
    if area <= 0.0:
        return 0.0, None
    order = sorted(range(len(rects)), key=lambda i: (-max(rects[i]), -min(rects[i]), i))
    hi = 1.0 / math.sqrt(area)
    hi = min(hi, (1.0 - margin) / max(max(r) for r in rects))
    lo, best = 0.0, None
    for _ in range(iters):
        s = (lo + hi) / 2.0
        res = _place([(rects[i][0] * s + margin, rects[i][1] * s + margin) for i in order], 1.0)
        if res is None:
            hi = s
        else:
            lo, best = s, (s, res)
        if hi - lo <= hi * 1e-4:
            break
    if best is None:
        return 0.0, None
    s, res = best
    out = [None] * len(rects)
    for k, i in enumerate(order):
        x, y, turned = res[k]
        out[i] = (x + margin / 2.0, y + margin / 2.0, turned)
    return s, out


def uv_islands(uv, start, total):
    """Polygon index arrays of the UV islands (polygons that share a UV coordinate), in the order of their first
    polygon, like bpy_extras.mesh_utils.mesh_linked_uv_islands but in linear time (union-find): Blender's version
    walks each island again until nothing is added and ran for over 20 minutes on a 400k-triangle low.
    uv: loops x 2 (float32, as Blender stores it); start, total: loop_start and loop_total per polygon."""
    n = len(start)
    if not n:
        return []
    poly = np.empty(len(uv), dtype=np.int64)
    for_loops = np.repeat(np.arange(n), total)
    poly[np.concatenate([np.arange(s, s + t) for s, t in zip(start.tolist(), total.tolist())])] = for_loops
    inv = np.unique(np.asarray(uv, dtype=np.float32), axis=0, return_inverse=True)[1].ravel()
    order = np.argsort(inv, kind="stable")
    si, sp = inv[order], poly[order]
    same = (si[1:] == si[:-1]) & (sp[1:] != sp[:-1])
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for a, b in zip(sp[:-1][same].tolist(), sp[1:][same].tolist()):
        ra, rb = find(a), find(b)
        if ra != rb:  # the smaller index is the root: every island's root is its first polygon
            parent[max(ra, rb)] = min(ra, rb)
    root = np.array([find(i) for i in range(n)], dtype=np.int64)
    by = np.argsort(root, kind="stable")
    cuts = np.flatnonzero(np.diff(root[by])) + 1
    return np.split(by, cuts)


def mesh_uv_islands(me, uv_name=None):
    """(uv loops x 2, loop_start, loop_total, uv_islands) of mesh me, active UV layer unless uv_name (object mode)."""
    uvl = (me.uv_layers[uv_name] if uv_name else me.uv_layers.active).data
    uv = np.empty(len(uvl) * 2, dtype=np.float32)
    uvl.foreach_get("uv", uv)
    uv = uv.reshape(-1, 2)
    start = np.empty(len(me.polygons), dtype=np.int64)
    total = np.empty(len(me.polygons), dtype=np.int64)
    me.polygons.foreach_get("loop_start", start)
    me.polygons.foreach_get("loop_total", total)
    return uv, start, total, uv_islands(uv, start, total)


def islands(objs, uv_name):
    """[(object, loop indices array, min_rect)] of every UV island of the objects (object mode)."""
    out = []
    for o in objs:
        uv, start, total, isl = mesh_uv_islands(o.data, uv_name)
        uv = uv.astype(np.float64)
        for faces in isl:
            loops = np.concatenate([np.arange(start[f], start[f] + total[f]) for f in faces.tolist()])
            out.append((o, loops, min_rect(uv[loops])))
    return out


def apply(objs, uv_name, isl, scale, places):
    """Move every island into its place: rotate by -angle, to the origin, turn 90 degrees if placed turned, scale."""
    by_obj = {}
    for (o, loops, (a, (x0, y0), w, h)), (px, py, turned) in zip(isl, places):
        if o.name not in by_obj:
            uvl = o.data.uv_layers[uv_name].data
            arr = np.empty(len(uvl) * 2, dtype=np.float64)
            uvl.foreach_get("uv", arr)
            by_obj[o.name] = (o, arr.reshape(-1, 2))
        uv = by_obj[o.name][1]
        c, s_ = math.cos(a), math.sin(a)
        q = uv[loops] @ np.array([[c, -s_], [s_, c]]) - (x0, y0)
        if turned:
            q = np.stack([h - q[:, 1], q[:, 0]], axis=1)
        uv[loops] = q * scale + (px, py)
    for o, uv in by_obj.values():
        o.data.uv_layers[uv_name].data.foreach_set("uv", uv.ravel())
        o.data.update()


def repack(objs, uv_name, margin):
    """Pack the islands of objs with pack(); returns the UV area reached, or None when nothing was placed."""
    isl = islands(objs, uv_name)
    s, places = pack([(w, h) for _o, _l, (_a, _c, w, h) in isl], margin)
    if places is None:
        return None
    apply(objs, uv_name, isl, s, places)
    return s
