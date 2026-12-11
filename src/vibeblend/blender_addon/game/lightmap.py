"""Lightmap UV2: the layer UVLightmap of an export mesh (opt-in: asset key lightmap).

It starts as a copy of UVMap (so the islands are the texture's islands, split at the same seams), gets one texel
density over all islands and is packed again with PAD_PX pixels of padding at the lightmap resolution; islands that
lie on top of each other in UVMap (mirrored or shared texture space) are pulled apart, as a lightmap needs every
surface its own texels. UVMap stays the active and the render layer: the game material and the bakes read it.

resolution() imports no bpy (loaded by path in tests and tools); the rest imports it when called."""
import math

import numpy as np

LAYER = "UVLightmap"
PAD_PX = 2        # padding between islands in lightmap pixels
OVERSAMPLE = 4    # stats() rasterizes at this many samples per pixel and side


def resolution(value, size_m):
    """Lightmap resolution in px for the asset value and the mesh's largest bounding-box edge: None when off; True
    picks 64 up to 1 m, 128 up to 4 m, else 256; a power of two 16..1024 is taken as it is."""
    if value is None or value is False:
        return None
    if value is True:
        return 64 if size_m <= 1.0 else 128 if size_m <= 4.0 else 256
    if isinstance(value, int) and not isinstance(value, bool) and 16 <= value <= 1024 and value & (value - 1) == 0:
        return int(value)
    raise ValueError(f"lightmap: False, True or a power of two 16..1024, not {value!r}")


def make(obj, res):
    """Give mesh object obj the layer UVLightmap: a copy of UVMap, one texel density, packed with PAD_PX px padding
    at res px. The object may sit in a collection that is excluded from the view layer (staging): it is linked to
    the scene collection while the operators run. Selection, active object and visibility stay as they were."""
    import bpy
    from .steps import unwrap
    me = obj.data
    old = me.uv_layers.get(LAYER)
    if old is not None:
        me.uv_layers.remove(old)
    base = me.uv_layers["UVMap"]
    me.uv_layers.active = base
    lay = me.uv_layers.new(name=LAYER, do_init=True)
    me.uv_layers.active = lay
    vl = bpy.context.view_layer
    scene_coll = bpy.context.scene.collection
    temp = obj.name not in scene_coll.objects and obj.name not in vl.objects
    if temp:
        scene_coll.objects.link(obj)
    vl.update()
    sel = [o.name for o in vl.objects if o.select_get()]
    act = vl.objects.active.name if vl.objects.active else None
    hidden = obj.hide_get()
    try:
        unwrap._edit([obj], unwrap._average_scale)
        unwrap._edit([obj], unwrap._pack(margin=(PAD_PX + 0.5) / res, rotate=True))
    finally:
        for o in vl.objects:
            if o.select_get():
                o.select_set(False)
        for n in sel:
            o = vl.objects.get(n)
            if o is not None:
                o.select_set(True)
        vl.objects.active = vl.objects.get(act) if act else None
        if hidden:
            obj.hide_set(True)
        if temp:
            scene_coll.objects.unlink(obj)
    me.uv_layers.active = me.uv_layers["UVMap"]
    for lay in me.uv_layers:
        lay.active_render = lay.name == "UVMap"


def _islands(me, uv):
    """Per polygon the island number: polygons that share a corner (same vertex, same UV) are one island."""
    npoly, nl = len(me.polygons), len(me.loops)
    vi = np.empty(nl, np.int64)
    me.loops.foreach_get("vertex_index", vi)
    total = np.empty(npoly, np.int64)
    me.polygons.foreach_get("loop_total", total)
    lp = np.repeat(np.arange(npoly), total)
    keys = np.column_stack([vi, np.round(uv * 1e6).astype(np.int64)])
    order = np.lexsort((keys[:, 2], keys[:, 1], keys[:, 0]))
    ks = keys[order]
    same = (ks[1:] == ks[:-1]).all(axis=1)
    a, b = lp[order[:-1][same]], lp[order[1:][same]]
    root = np.arange(npoly)
    while True:  # hook the larger root under the smaller one, then flatten the trees
        ra, rb = root[a], root[b]
        diff = ra != rb
        if not diff.any():
            break
        np.minimum.at(root, np.maximum(ra, rb)[diff], np.minimum(ra, rb)[diff])
        while True:
            up = root[root]
            if (up == root).all():
                break
            root = up
    roots = root
    return np.unique(roots, return_inverse=True)[1]


BAND_CELLS = 1 << 16    # _raster fills this many span cells at a time (cache-sized: counting is the hot spot)
BAND_PAIRS = 1 << 20    # ... from at most this many (triangle, row) spans


def _raster(tri_uv, size):
    """Samples (pixel centres of a size x size grid over 0..1) covered by the triangles (n, 3, 2): (x0, y0, mask).
    Scanline fill: per (triangle, sample row) the x span is computed for all of them at once and entered into a
    difference array (+1 at the start, -1 after the end) per band of rows; a running sum along x gives the mask."""
    p = np.clip(tri_uv, 0.0, 1.0) * size
    x0, y0 = int(np.floor(p[..., 0].min())), int(np.floor(p[..., 1].min()))
    x1, y1 = min(size, int(np.ceil(p[..., 0].max())) + 1), min(size, int(np.ceil(p[..., 1].max())) + 1)
    w, h = x1 - x0, y1 - y0
    mask = np.zeros((h, w), bool)
    den = (p[:, 1, 1] - p[:, 2, 1]) * (p[:, 0, 0] - p[:, 2, 0]) + (p[:, 2, 0] - p[:, 1, 0]) * (p[:, 0, 1] - p[:, 2, 1])
    p = p[np.abs(den) >= 1e-12]  # triangles without area cover nothing
    if not len(p):
        return x0, y0, mask
    p = np.take_along_axis(p, np.argsort(p[..., 1], axis=1, kind="stable")[..., None], axis=1)  # top, middle, bottom
    (xt, yt), (xm, ym), (xb, yb) = p[:, 0].T, p[:, 1].T, p[:, 2].T
    zero = np.zeros(len(p))
    s_long = np.divide(xb - xt, yb - yt, out=zero.copy(), where=yb > yt)   # x per row of the edge top-bottom
    s_up = np.divide(xm - xt, ym - yt, out=zero.copy(), where=ym > yt)     # ... top-middle
    s_low = np.divide(xb - xm, yb - ym, out=zero.copy(), where=yb > ym)    # ... middle-bottom
    # two halves per triangle, split at the middle vertex's row; each is bounded by two edges, given as the x at the
    # half's first row y_ref and the slope, ordered left edge first
    x_mid_long = xt + (ym - yt) * s_long
    half_y = np.concatenate([yt, ym])
    xa = np.concatenate([xt, x_mid_long])            # long edge at y_ref
    sa = np.concatenate([s_long, s_long])
    xc = np.concatenate([xt, xm])                    # short edge at y_ref
    sc = np.concatenate([s_up, s_low])
    swap = np.where(xc != xa, xc < xa, sc < sa)
    xl0, sl = np.where(swap, xc, xa), np.where(swap, sc, sa)
    xr0, sr = np.where(swap, xa, xc), np.where(swap, sa, sc)
    row_mid = np.ceil(ym - 0.5)                      # first row at or below the middle vertex
    ylo = np.maximum(np.concatenate([np.ceil(yt - 0.5), row_mid]), y0).astype(np.int64)
    yhi = np.minimum(np.concatenate([row_mid - 1, np.floor(yb - 0.5)]), y1 - 1).astype(np.int64)
    rows = max(1, BAND_CELLS // (w + 1))
    eps = 1e-9
    for by in range(y0, y1, rows):
        be = min(by + rows, y1)
        sel = np.nonzero((yhi >= by) & (ylo < be) & (yhi >= ylo))[0]
        if not len(sel):
            continue
        lo, hi = np.maximum(ylo[sel], by), np.minimum(yhi[sel], be - 1)
        cnt = hi - lo + 1
        ends = np.cumsum(cnt)
        diff = np.zeros((be - by) * (w + 1), np.int64)
        a = 0
        while a < len(sel):  # chunks of halves bound the temporaries; the sums just add up
            done = int(ends[a - 1]) if a else 0
            b = max(a + 1, int(np.searchsorted(ends, done + BAND_PAIRS, side="right")))
            c, s = cnt[a:b], sel[a:b]
            y = np.repeat(lo[a:b] - (np.cumsum(c) - c), c) + np.arange(int(c.sum()))   # sample row of each span
            dy = y + 0.5 - np.repeat(half_y[s], c)
            left = np.ceil(np.repeat(xl0[s], c) + dy * np.repeat(sl[s], c) - (0.5 + eps)).astype(np.int64)
            right = np.floor(np.repeat(xr0[s], c) + dy * np.repeat(sr[s], c) - (0.5 - eps)).astype(np.int64)
            base = (y - by) * (w + 1) - x0
            diff += np.bincount(base + left, minlength=len(diff))        # an empty span (right = left - 1) cancels
            diff -= np.bincount(base + right + 1, minlength=len(diff))
            a = b
        band = diff.reshape(be - by, w + 1)
        np.cumsum(band, axis=1, out=band)
        mask[by - y0:be - y0] = band[:, :w] > 0
    return x0, y0, mask


def _grow(m, d, axis, forward):
    """m OR-ed with itself shifted by 1..d samples along axis (forward: towards higher indices): doubling steps."""
    reach = 1
    while reach <= d:
        s = min(reach, d + 1 - reach)
        new = m.copy()
        src, dst = [slice(None)] * 2, [slice(None)] * 2
        src[axis], dst[axis] = (slice(None, -s), slice(s, None)) if forward else (slice(s, None), slice(None, -s))
        new[tuple(dst)] |= m[tuple(src)]
        m, reach = new, reach + s
    return m


def _dilate(mask, d):
    """mask grown by d samples in every direction (square), same shape."""
    for axis in (0, 1):
        mask = _grow(_grow(mask, d, axis, True), d, axis, False)
    return mask


def _measure(tuv, tisl, area3, area2, n, res):
    """The numbers of stats() from the triangles' UVs (nt, 3, 2), island numbers (nt), 3D and UV areas."""
    size = OVERSAMPLE * res
    over = None                                   # covered by two or more islands (made when there is one)
    label = np.full((size, size), -1, np.int32 if n > 32000 else np.int16)
    order = np.argsort(tisl, kind="stable")
    cut = np.searchsorted(tisl[order], np.arange(n + 1))
    boxes = []
    for k in range(n):
        x0, y0, m = _raster(tuv[order[cut[k]:cut[k + 1]]], size)
        boxes.append((x0, y0, m))
        lw = label[y0:y0 + m.shape[0], x0:x0 + m.shape[1]]
        if k:
            hit = m & (lw >= 0)
            if hit.any():
                if over is None:
                    over = np.zeros((size, size), bool)
                over[y0:y0 + m.shape[0], x0:x0 + m.shape[1]] |= hit
        lw[m] = k
    overlap = int(math.ceil(int(over.sum()) / float(OVERSAMPLE * OVERSAMPLE))) if over is not None else 0
    del over
    d = OVERSAMPLE * PAD_PX - 1
    pairs = set()
    for k, (x0, y0, m) in enumerate(boxes if n > 1 else ()):
        wx0, wy0 = max(0, x0 - d), max(0, y0 - d)
        wx1, wy1 = min(size, x0 + m.shape[1] + d), min(size, y0 + m.shape[0] + d)
        lw = label[wy0:wy1, wx0:wx1]
        foreign = (lw >= 0) & (lw != k)
        if not foreign.any():
            continue
        grown = np.zeros(lw.shape, bool)
        grown[y0 - wy0:y0 - wy0 + m.shape[0], x0 - wx0:x0 - wx0 + m.shape[1]] = m
        foreign &= _dilate(grown, d)
        pairs.update((min(k, int(j)), max(k, int(j))) for j in np.unique(lw[foreign]))
    s3 = np.bincount(tisl, weights=area3, minlength=n)
    s2 = np.bincount(tisl, weights=area2, minlength=n)
    live = s3 > 1e-12
    dens = s2[live] * res * res / s3[live]
    if len(dens):
        med = float(np.median(dens))
        spread = (float(dens.min()) / med, float(dens.max()) / med)
    else:
        spread = (1.0, 1.0)
    return {"islands": n, "overlap_px": overlap, "close": len(pairs), "spread": spread}


def stats(me, res, layer=LAYER):
    """How the islands of UV layer layer lie in a res x res lightmap: islands, overlap_px (pixels covered by two or
    more islands), close (island pairs nearer than PAD_PX pixels) and spread = (lo, hi) of the islands' texel
    density (island px^2 per m^2) over their median. Cheap enough for every qa run (30k triangles at 1024 px:
    a fraction of a second, well under 200 MB)."""
    uv_layer = me.uv_layers[layer]
    nl = len(me.loops)
    uv = np.empty(nl * 2, np.float64)
    uv_layer.data.foreach_get("uv", uv)
    uv = uv.reshape(-1, 2)
    isl = _islands(me, uv)
    n = int(isl.max()) + 1 if len(isl) else 0
    me.calc_loop_triangles()
    nt = len(me.loop_triangles)
    tl = np.empty(nt * 3, np.int64)
    me.loop_triangles.foreach_get("loops", tl)
    tl = tl.reshape(-1, 3)
    tp = np.empty(nt, np.int64)
    me.loop_triangles.foreach_get("polygon_index", tp)
    vi = np.empty(nl, np.int64)
    me.loops.foreach_get("vertex_index", vi)
    co = np.empty(len(me.vertices) * 3, np.float64)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)[vi[tl]]
    tuv = uv[tl]
    area3 = np.linalg.norm(np.cross(co[:, 1] - co[:, 0], co[:, 2] - co[:, 0]), axis=1) / 2.0
    d1, d2 = tuv[:, 1] - tuv[:, 0], tuv[:, 2] - tuv[:, 0]
    area2 = np.abs(d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]) / 2.0
    return _measure(tuv, isl[tp], area3, area2, n, res)
