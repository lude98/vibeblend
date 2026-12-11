"""UV checks for vb.qa (spec 16), registered with checks; they wait for unwrap.

Islands are UV-connected faces of one bake mesh, numbered by their smallest corner (loop) index, so an id like
'uv.overlap:Body_bake#0/Body_bake#3' stays stable while islands move. Overlap is counted on a 1024 px raster per
UDIM tile; an exactly stacked mirrored copy (opposite winding, IoU > 0.9) is intended and stays silent."""
import math

import numpy as np

from . import ledger, lightmap, profile, step
from .checks import F, check, regions
from .step import Action

RASTER = 1024
OVERLAP_MIN_PX = 4
MIRROR_IOU = 0.9
MARGIN_FACTOR = 0.9
MARGIN_ALARM_PX = 2.5  # up to 1024 px: islands this close bleed by mip 1; above, scaled (docs/kalibrierung.md)
MIN_USE = 0.45
MIN_DENSITY = 0.85
DENSITY_AIM = 0.9  # the res fix aims here (unwrap's TOLERANCE): packing varies a few percent
ASPECT_PACK = 0.9  # a size of another aspect packs worse (unwrap rotates islands only on square maps)
LM_SPREAD = (0.6, 1.67)  # same band for the lightmap UV2 islands (uv2.lightmap)
SPREAD = (0.6, 1.67)  # island density / median (calibrated, docs/kalibrierung.md)
MIN_OFF_SHARE = 0.02  # islands off SPREAD count when they cover this share of the texture set's surface
COLLAPSED_PX = 0.5    # an island with less UV area than this many pixels picks one colour on purpose


class Island:
    __slots__ = ("obj", "index", "loops", "tris", "signed", "geo", "lo", "hi", "segs")

    @property
    def name(self):
        return f"{self.obj.name}#{self.index}"


def _uv(me):
    d = me.uv_layers.active.data
    a = np.empty(len(d) * 2, dtype=np.float64)
    d.foreach_get("uv", a)
    return a.reshape(-1, 2)


def _islands(ctx, o):
    cache = ctx.__dict__.setdefault("_uv_islands", {})
    if o.name in cache:
        return cache[o.name]
    me = o.data
    uv = _uv(me)
    A = ctx.arrays(o)
    nxt = A.nxt(np.arange(len(A.lv)))
    me.calc_loop_triangles()
    nt = len(me.loop_triangles)
    tl = np.empty(nt * 3, dtype=np.int64)
    me.loop_triangles.foreach_get("loops", tl)
    tl = tl.reshape(-1, 3)
    tp = np.empty(nt, dtype=np.int64)
    me.loop_triangles.foreach_get("polygon_index", tp)
    # faces sharing a corner (same vertex, same UV) form an island; bpy_extras' mesh_linked_uv_islands links by UV
    # alone and would merge exactly stacked copies, the case the overlap check must tell apart
    keys = np.column_stack([A.lv, np.round(uv * 1e6).astype(np.int64)])
    order = np.lexsort((keys[:, 2], keys[:, 1], keys[:, 0]))
    ks = keys[order]
    same = (ks[1:] == ks[:-1]).all(axis=1)
    lab = regions(A.np, A.lp[order[:-1][same]], A.lp[order[1:][same]])
    groups = []
    for root in np.unique(lab):
        polys = np.nonzero(lab == root)[0]
        loops = np.nonzero(np.isin(A.lp, polys))[0]
        groups.append((int(loops.min()), polys, loops))
    groups.sort(key=lambda g: g[0])
    poly_isl = np.full(A.np, -1, dtype=np.int64)
    out = []
    for k, (_m, polys, loops) in enumerate(groups):
        poly_isl[polys] = k
        isl = Island()
        isl.obj, isl.index, isl.loops = o, k, loops
        isl.geo = float(A.pa[polys].sum())
        pts = uv[loops]
        isl.lo, isl.hi = pts.min(axis=0), pts.max(axis=0)
        a, b = uv[loops], uv[nxt[loops]]
        q = np.round(np.hstack([np.minimum(a, b), np.maximum(a, b)]) * 1e6).astype(np.int64)
        _u, inv, cnt = np.unique(q, axis=0, return_inverse=True, return_counts=True)
        edge = cnt[inv.ravel()] == 1  # used by one face of the island: its UV border
        isl.segs = (a[edge], b[edge])
        out.append(isl)
    tri_uv = uv[tl]
    for isl in out:
        t = tri_uv[poly_isl[tp] == isl.index]
        isl.tris = t
        d1, d2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
        isl.signed = float(0.5 * (d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]).sum())
    cache[o.name] = (out, uv, nxt)
    return cache[o.name]


def _texsets(ctx):
    out = {}
    for u, o in ctx.bakes():
        if o.type == "MESH" and o.data.uv_layers.active is not None:
            out.setdefault(ctx.plan.get("parts", {}).get(u, {}).get("texset", "main"), []).append(o)
    return out


def _rec(ctx, t):
    return ctx.uv.get(t) or {}


def _raster(tris, w, h):
    """Pixel-centre coverage of UV triangles (scaled by w, h) -> (x0, y0, mask) on their bounding window."""
    p = tris * (w, h)
    lo = np.maximum(np.floor(p.reshape(-1, 2).min(axis=0) - 0.5).astype(int), 0)
    hi = np.minimum(np.ceil(p.reshape(-1, 2).max(axis=0) - 0.5).astype(int), (w - 1, h - 1))
    if (hi < lo).any():
        return 0, 0, np.zeros((0, 0), dtype=bool)
    mask = np.zeros((hi[1] - lo[1] + 1, hi[0] - lo[0] + 1), dtype=bool)
    for (x0, y0), (x1, y1), (x2, y2) in p:
        den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(den) < 1e-12:
            continue
        a0 = np.maximum(np.floor(np.array([min(x0, x1, x2), min(y0, y1, y2)]) - 0.5).astype(int), lo)
        a1 = np.minimum(np.ceil(np.array([max(x0, x1, x2), max(y0, y1, y2)]) - 0.5).astype(int), hi)
        if (a1 < a0).any():
            continue
        ys, xs = np.mgrid[a0[1]:a1[1] + 1, a0[0]:a1[0] + 1]
        cx, cy = xs + 0.5, ys + 0.5
        a = ((y1 - y2) * (cx - x2) + (x2 - x1) * (cy - y2)) / den
        b = ((y2 - y0) * (cx - x2) + (x0 - x2) * (cy - y2)) / den
        inside = (a > 1e-9) & (b > 1e-9) & (1.0 - a - b > 1e-9)
        mask[a0[1] - lo[1]:a1[1] - lo[1] + 1, a0[0] - lo[0]:a1[0] - lo[0] + 1] |= inside
    return int(lo[0]), int(lo[1]), mask


def _overlaps(ctx, t, objs):
    """{(i, j): (pixels, iou, mirrored)} for island pairs sharing raster pixels (i before j)."""
    cache = ctx.__dict__.setdefault("_uv_overlaps", {})
    if t in cache:
        return cache[t]
    tiles = int(_rec(ctx, t).get("tiles") or 1)
    w, h = RASTER * tiles, RASTER
    label = np.full((h, w), -1, dtype=np.int64)
    isls = [i for o in objs for i in _islands(ctx, o)[0]]
    area, pairs = [], {}
    for k, isl in enumerate(isls):
        x0, y0, m = _raster(isl.tris * (RASTER / w, 1.0), w, h)  # u in [0, tiles) -> pixels across the tiles
        area.append(int(m.sum()))
        win = label[y0:y0 + m.shape[0], x0:x0 + m.shape[1]]
        under = win[m]
        js, cs = np.unique(under[under >= 0], return_counts=True)
        for j, c in zip(js.tolist(), cs.tolist()):
            pairs[(j, k)] = c
        win[m & (win < 0)] = k
    out = {}
    for (j, k), c in pairs.items():
        if c < OVERLAP_MIN_PX:
            continue
        iou = c / float(area[j] + area[k] - c)
        mirrored = (isls[j].signed > 0) != (isls[k].signed > 0) and iou > MIRROR_IOU
        out[(isls[j].name, isls[k].name)] = (c, iou, mirrored)
    cache[t] = out
    return out


@check("uv.overlap", "uv", "unwrap")
def _overlap(ctx):
    for t, objs in sorted(_texsets(ctx).items()):
        for (a, b), (c, iou, mirrored) in sorted(_overlaps(ctx, t, objs).items()):
            if not mirrored:
                yield F("uv.overlap", "error", f"{a}/{b}", f"{c} px overlap (IoU {iou:.2f})",
                        "unwrap again; mirrored copies stack exactly")


def _crosses(lo, hi, tol=1e-6):
    """An island spans two UDIM tiles: its tile is the one of its middle (an island on a border is not crossing)."""
    t = np.floor((lo + hi) / 2.0)
    return lo < t - tol or hi > t + 1.0 + tol


@check("uv.outside", "uv", "unwrap")
def _outside(ctx):
    for t, objs in sorted(_texsets(ctx).items()):
        tiles = int(_rec(ctx, t).get("tiles") or 1)
        for o in objs:
            out = cross = 0
            for isl in _islands(ctx, o)[0]:
                if (isl.lo < -1e-6).any() or isl.hi[0] > tiles + 1e-6 or isl.hi[1] > 1 + 1e-6:
                    out += 1
                elif _crosses(isl.lo[0], isl.hi[0]):
                    cross += 1
            if out or cross:
                txt = ", ".join(s for s in (f"{out} islands outside the 0-1 tile" if out and tiles == 1 else
                                            f"{out} islands outside tiles 0-{tiles - 1}" if out else "",
                                            f"{cross} islands cross a UDIM tile border" if cross else "") if s)
                yield F("uv.outside", "error", o.name, txt, "unwrap again")


def _pt_seg(p, a, b):
    """Distances (n, m) of points p (n, 2) to segments a-b (m, 2)."""
    ab = b - a
    ap = p[:, None, :] - a[None, :, :]
    t = np.clip((ap * ab[None]).sum(-1) / np.maximum((ab * ab).sum(-1), 1e-30)[None], 0.0, 1.0)
    return np.linalg.norm(ap - t[..., None] * ab[None], axis=-1)


@check("uv.margin", "uv", "unwrap")
def _margin(ctx):
    for t, objs in sorted(_texsets(ctx).items()):
        rec = _rec(ctx, t)
        if not rec.get("res") or not rec.get("margin"):
            continue
        scale = np.array(rec["res"], dtype=np.float64)
        thr = min(MARGIN_FACTOR * rec["margin"], MARGIN_ALARM_PX * max(1.0, max(rec["res"]) / 1024.0))
        over = _overlaps(ctx, t, objs)
        isls = [i for o in objs for i in _islands(ctx, o)[0] if abs(i.signed) * scale.prod() >= COLLAPSED_PX]
        for x in range(len(isls)):
            for y in range(x + 1, len(isls)):
                A, B = isls[x], isls[y]
                gap = np.maximum(0.0, np.maximum(A.lo - B.hi, B.lo - A.hi)) * scale
                if np.linalg.norm(gap) >= thr or (A.name, B.name) in over or not len(A.segs[0]) or not len(B.segs[0]):
                    continue
                a0, a1 = A.segs[0] * scale, A.segs[1] * scale
                b0, b1 = B.segs[0] * scale, B.segs[1] * scale
                d = min(_pt_seg(a0, b0, b1).min(), _pt_seg(b0, a0, a1).min())
                if d < thr:
                    m = int(rec["margin"])
                    yield F("uv.margin", "warn", f"{A.name}/{B.name}", f"{d:.1f} px apart (margin {m} px)",
                            "unwrap again", Action("unwrap", "margin_px", max(m + 2, math.ceil(1.5 * m))))


def _use(ctx, t, objs):
    tiles = int(_rec(ctx, t).get("tiles") or 1)
    return sum(abs(i.signed) for o in objs for i in _islands(ctx, o)[0]) / tiles


@check("uv.use", "uv", "unwrap")
def _use_check(ctx):
    for t, objs in sorted(_texsets(ctx).items()):
        use = _use(ctx, t, objs)
        if use < MIN_USE:
            # rounded down: 44.7 % read "45% < 45%"
            yield F("uv.use", "warn", t, f"UV use {math.floor(use * 100)}% < {MIN_USE:.0%}",
                    "unwrap again, or a smaller res=")


def _res_for(ctx, w, h, achieved, target):
    """[w, h] of the smallest power-of-two size (square or 2:1) above w x h whose density, scaled by the pixel
    count, reaches DENSITY_AIM of target (with ASPECT_PACK when the aspect changes); None when no size up to the
    platform maximum does: a round that cannot clear the warning is never proposed."""
    try:
        cands = [c for c in profile.res_candidates(ctx.cfg) if c[0] * c[1] > w * h]
    except (KeyError, ValueError):
        return None
    need = w * h * (DENSITY_AIM * target / max(achieved, 1e-6)) ** 2
    pick = next((c for c in cands
                 if c[0] * c[1] * (1.0 if c[0] * h == c[1] * w else ASPECT_PACK ** 2) >= need), None)
    return list(pick) if pick else None


@check("uv.density", "uv", "unwrap")
def _density(ctx):
    for t, objs in sorted(_texsets(ctx).items()):
        rec = _rec(ctx, t)
        if not rec.get("res"):
            continue
        w, h = rec["res"]
        isls = [i for o in objs for i in _islands(ctx, o)[0]
                if i.geo > 1e-9 and abs(i.signed) * w * h >= COLLAPSED_PX]
        geo = sum(i.geo for i in isls)
        if not geo:
            continue
        target = rec.get("target") or ctx.texel
        achieved = (sum(abs(i.signed) for i in isls) * w * h / geo) ** 0.5
        if target and achieved < MIN_DENSITY * target:
            up = _res_for(ctx, w, h, achieved, target)
            yield F("uv.density", "warn", t, f"{achieved:.0f} px/m < {MIN_DENSITY:.0%} of target {target:.0f}",
                    "a larger res=, more texsets, or a lower texel=", Action("unwrap", "res", up) if up else None)
        dens = np.array([(abs(i.signed) * w * h / i.geo) ** 0.5 for i in isls])
        wts = np.array([i.geo for i in isls])
        order = np.argsort(dens)
        cum = np.cumsum(wts[order])
        med = float(dens[order][np.searchsorted(cum, cum[-1] / 2.0)])
        ratio = dens / med if med else np.ones_like(dens)
        offk = np.nonzero((ratio < SPREAD[0]) | (ratio > SPREAD[1]))[0]
        if len(offk) and wts[offk].sum() >= MIN_OFF_SHARE * geo:  # a few small detail islands are a choice
            off = sorted(((abs(np.log(ratio[k])), isls[k].name, ratio[k]) for k in offk), reverse=True)
            names = ", ".join(f"{n} {r:.2g}x" for _d, n, r in off[:3])
            more = f" (+{len(off) - 3})" if len(off) > 3 else ""
            yield F("uv.density", "warn", f"{t}/islands", f"{len(off)} islands off the median {med:.0f} px/m: "
                    f"{names}{more}", "unwrap again (one island scale)")


@check("uv.hard_seam", "uv", "unwrap")
def _hard_seam(ctx):
    for u, o in ctx.bakes():
        if ctx.workflow(u) not in ("bevelbake", "highlow") or o.data.uv_layers.active is None:
            continue
        A = ctx.arrays(o)
        _isl, uv, nxt = _islands(ctx, o)
        e2, i1, i2, _c = A.edge_faces()
        _e, _f1, _f2, _dih, split = A.manifold_info()
        j1, j2 = nxt[i1], nxt[i2]
        same = A.lv[i2] == A.lv[i1]  # face 2 runs the edge the same way (inconsistent normals)
        u2a = np.where(same[:, None], uv[i2], uv[j2])
        u2b = np.where(same[:, None], uv[j2], uv[i2])
        cont = (np.abs(uv[i1] - u2a).max(axis=1) < 1e-6) & (np.abs(uv[j1] - u2b).max(axis=1) < 1e-6)
        n = int((split & cont).sum())
        if n:
            yield F("uv.hard_seam", "warn", o.name, f"{n} hard edges without a UV seam",
                    "unwrap again (seams follow sharp edges)")


def _lightmap_on(a):
    """The effective merge parameter: the asset setting or the merge call's own (stored in step_params)."""
    return bool(step.resolve_params(step.REGISTRY["merge"], a)[0].get("lightmap"))


@check("uv2.lightmap", "uv", "merge", applies=lambda a: _lightmap_on(a))
def _lightmap(ctx):
    rec = ((ledger.current().step(ctx.a.uid, "merge") or {}).get("data") or {}).get("lightmap") or {}
    if not rec:
        return
    import bpy
    for name, res in sorted(rec.items()):
        o = bpy.data.objects.get(name)
        if o is None or o.type != "MESH" or lightmap.LAYER not in o.data.uv_layers:
            continue
        st = lightmap.stats(o.data, res)
        lo, hi = st["spread"]
        fix = f"vb.merge('#{ctx.a.name}', force=True)"
        if st["overlap_px"] > 0:
            yield F("uv2.lightmap", "error", name, f"{st['overlap_px']} lightmap px overlap: static light bleeds "
                    f"between faces", fix)
        elif st["close"] > 0:
            yield F("uv2.lightmap", "warn", name, f"{st['close']} island pairs closer than {lightmap.PAD_PX} "
                    f"lightmap px", fix)
        elif lo < LM_SPREAD[0] or hi > LM_SPREAD[1]:
            yield F("uv2.lightmap", "warn", name, f"lightmap texel ratio {lo:.2f}-{hi:.2f}x of the median", fix)
