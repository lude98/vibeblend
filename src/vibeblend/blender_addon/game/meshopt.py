"""Triangle and vertex order for the GPU: vertex-cache order (Tipsify), overdraw cluster order, vertex order.

Pure numpy, no bpy. Tipsify and the cluster idea follow Sander, Nehab, Barczak 2007, "Fast Triangle Reordering for
Vertex Locality and Reduced Overdraw".
"""
import numpy as np

CACHE = 16


def acmr(tri, cache=CACHE):
    """Average cache miss ratio: FIFO cache misses per triangle (0.0 for no triangles)."""
    tri = np.asarray(tri)
    if len(tri) == 0:
        return 0.0
    flat = tri.ravel().tolist()
    inserted = {}
    count = 0
    for v in flat:
        # a vertex is cached while fewer than `cache` insertions happened after it
        at = inserted.get(v)
        if at is None or at < count - cache:
            inserted[v] = count
            count += 1
    return count / len(tri)


def _adjacency(tri, nv):
    """CSR vertex -> triangles; a triangle with a repeated vertex lists once per distinct vertex."""
    t = len(tri)
    tid = np.repeat(np.arange(t), 3)
    vid = tri.ravel()
    keep = np.ones((t, 3), bool)
    keep[:, 1] = tri[:, 1] != tri[:, 0]
    keep[:, 2] = (tri[:, 2] != tri[:, 0]) & (tri[:, 2] != tri[:, 1])
    keep = keep.ravel()
    tid, vid = tid[keep], vid[keep]
    order = np.argsort(vid, kind="stable")
    tid, vid = tid[order], vid[order]
    start = np.zeros(nv + 1, np.int64)
    np.cumsum(np.bincount(vid, minlength=nv), out=start[1:])
    return start.tolist(), tid.tolist()


def tipsify(tri, nv, cache=CACHE):
    """Triangle order for the vertex cache and the start positions of its clusters in that order.

    A cluster starts at the first triangle and at every jump that is not to a neighbour of the last fan.
    """
    tri = np.asarray(tri, dtype=np.int64).reshape(-1, 3)
    t = len(tri)
    if t == 0:
        return np.zeros(0, np.int64), []
    start, adj = _adjacency(tri, nv)
    live = [start[v + 1] - start[v] for v in range(nv)]
    corners = tri.tolist()
    stamp = [0] * nv
    time_ = cache + 1  # every vertex starts out of the cache
    emitted = [False] * t
    out = []
    starts = [0]
    stack = []
    scan = 0
    fan = 0
    while fan >= 0:
        cand = []
        for k in range(start[fan], start[fan + 1]):
            tid = adj[k]
            if emitted[tid]:
                continue
            emitted[tid] = True
            out.append(tid)
            ca, cb, cc = corners[tid]
            for k2, v in enumerate((ca, cb, cc)):
                stack.append(v)
                if (k2 == 1 and v == ca) or (k2 == 2 and (v == ca or v == cb)):
                    continue  # repeated corner: adjacency lists the triangle once per distinct vertex
                cand.append(v)
                live[v] -= 1
                if time_ - stamp[v] > cache:
                    stamp[v] = time_
                    time_ += 1
        # next fanning vertex: best candidate that still has room in the cache after its remaining triangles
        best, best_p = -1, -1
        for v in cand:
            if live[v] > 0:
                p = 0
                age = time_ - stamp[v]
                if age + 2 * live[v] <= cache:
                    p = age
                if p > best_p:
                    best, best_p = v, p
        if best < 0:
            while stack:
                v = stack.pop()
                if live[v] > 0:
                    best = v
                    break
            if best < 0:
                while scan < nv and live[scan] == 0:
                    scan += 1
                if scan < nv:
                    best = scan
            if best >= 0:
                starts.append(len(out))
        fan = best
    return np.asarray(out, dtype=np.int64), starts


def cluster_keys(tri, co, starts):
    """Per cluster the overdraw sort key: dot(cluster centroid - mesh centroid, unit area-weighted normal).

    Large means the cluster faces outward from the mesh centre, so it should be drawn first. 0 for zero area.
    """
    tri = np.asarray(tri, dtype=np.int64).reshape(-1, 3)
    co = np.asarray(co, dtype=float)
    if len(tri) == 0 or not starts:
        return [0.0] * len(starts)
    a, b, c = co[tri[:, 0]], co[tri[:, 1]], co[tri[:, 2]]
    cross = np.cross(b - a, c - a)
    area = np.linalg.norm(cross, axis=1) * 0.5
    cen = (a + b + c) / 3.0
    total = float(area.sum())
    mesh = (cen * area[:, None]).sum(axis=0) / total if total > 0 else cen.mean(axis=0)
    bounds = list(starts) + [len(tri)]
    keys = []
    for i in range(len(starts)):
        s, e = bounds[i], bounds[i + 1]
        n = cross[s:e].sum(axis=0)
        length = float(np.linalg.norm(n))
        w = area[s:e]
        ws = float(w.sum())
        if length <= 0.0 or ws <= 0.0:
            keys.append(0.0)
            continue
        centre = (cen[s:e] * w[:, None]).sum(axis=0) / ws
        keys.append(float(np.dot(centre - mesh, n / length)))
    return keys


def _plan(tri, co, cache=CACHE):
    """Final triangle order, the cluster start positions in it and the cluster keys in that order."""
    tri = np.asarray(tri, dtype=np.int64).reshape(-1, 3)
    order, starts = tipsify(tri, len(co), cache)
    if not len(order):
        return order, [], []
    keys = cluster_keys(tri[order], co, starts)
    bounds = starts + [len(order)]
    ranked = sorted(range(len(starts)), key=lambda i: -keys[i])  # stable: ties keep Tipsify order
    order = np.concatenate([order[bounds[i]:bounds[i + 1]] for i in ranked])
    sizes = [bounds[i + 1] - bounds[i] for i in ranked]
    new_starts = [0]
    for n in sizes[:-1]:
        new_starts.append(new_starts[-1] + n)
    return order, new_starts, [keys[i] for i in ranked]


def optimize(tri, co, cache=CACHE):
    """Final triangle order and vertex remap.

    Returns (order, remap): `tri[order]` is the new triangle list, `remap[old vertex] = new vertex` numbers vertices
    by first use, unused vertices last in their old order. Triangles keep their own corner order (winding).
    Vertex indices must be < len(co).
    """
    tri = np.asarray(tri, dtype=np.int64).reshape(-1, 3)
    nv = len(co)
    order = _plan(tri, co, cache)[0]
    flat = tri[order].ravel()
    remap = np.zeros(nv, np.int64)
    used = np.zeros(nv, bool)
    uniq, first = np.unique(flat, return_index=True)
    seq = uniq[np.argsort(first, kind="stable")]
    used[uniq] = True
    rest = np.nonzero(~used)[0]
    remap[seq] = np.arange(len(seq))
    remap[rest] = len(seq) + np.arange(len(rest))
    return order, remap
