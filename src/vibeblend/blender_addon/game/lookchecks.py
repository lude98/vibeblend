"""Realism checks for vb.qa (look.*): per material of the finished asset, the cues that make a textured surface read
as a real object rather than a toy (thresholds and corpus distributions: docs/kalibrierung.md, 'Realismus').

Measured per material on its texels (maps pooled to at most WORK_SIDE texels per side), with each texel's world size
and distance to the nearest convex edge from the bake meshes; distances in px are pixels at the design camera
(QaCtx.ppm). Materials under MIN_TEXELS texels or with texels coarser than COARSE_MM are not judged.
look.gloss: roughness even at small scale: the median over the surface of the local spread of roughness / its median
(within 5 mm, pre-blurred 0.5 mm) under GLOSS_MIN; judged where highlights show (median roughness 0.15..0.55).
look.color: flat colour: the local spread of luminance / its median within 25 and 100 mm (pre-blurred 2 and 8 mm)
both under COLOR_MIN, and the chromaticity spread within 25 mm under HUE_MIN (polished and emissive materials not).
look.edges: no visible edge wear: 0.5-2 px from convex edges (> EDGE_DEG) the base colour and roughness differ from
the nearby flat surface (> FLAT_MM from edges) by no more than they differ there (excess under EDGE_L sRGB levels
and EDGE_R roughness); judged where the preset asks for wear (wear or edge_dirt > 0).
look.cavity: clean cavities: texels with baked AO under 0.7 against open ones (AO over 0.95) nearby: less than 5 %
darker or lighter (dust lightens a dark material) and under 0.03 rougher; judged where the preset asks for dirt (dirt
or rust > 0) and AO was baked.
look.sharp: razor-sharp form edges: of the form edge length (convex, > FEATURE_DEG, at least 2 px long, not buried in
another part; design_line) the share without a rounding of at least 1 px at the design camera, SHARP_SHARE or more: a
chamfer narrower than VIS_PX, or a sharp edge (> SHARP_DEG) whose normal map tilts less than NM_DEG on average 1-2 px
away from it."""
import numpy as np

from .checks import F, check

LUM = np.array([0.2126, 0.7152, 0.0722])
WORK_SIDE = 1024          # maps are pooled to at most this many texels per side (bounded work)
MIN_TEXELS = 2000         # fewer texels (after pooling) give no stable local statistics
COARSE_MM = 6.0           # texels coarser than this resolve no surface detail (corpus: a tiling shelf at 36 mm)
EDGE_DEG = 25.0           # convex edges bending more than this carry wear
FEATURE_DEG, SHARP_DEG = 20.0, 75.0  # as qaview.design_line: form-giving edges; of those the ones without a chamfer
FLAT_MM = 12.0            # texels this far from any convex edge are flat surface (the reference)
REACH_MM = 20.0           # edge distances are followed this far
REF_MM = 15.0             # the flat (or open) reference: a Gaussian of this sigma over the flat texels
# thresholds, calibrated on the CC0 corpus (docs/kalibrierung.md: 14 materials of 12 assets judged, 3 extra assets)
GLOSS_BAND = (0.15, 0.55)  # median roughness: polished below (one value reads as a mirror), matte above (broad
#                           highlights: cardboard 0.60 at 1.3 %, crate 0.65, the armchair fabric 0.65)
GLOSS_MIN = 0.022         # corpus 0.028 (lamp glass) .. 0.17, extra 0.024 (armchair cushion); examples 0.017-0.019
COLOR_MIN = 0.045         # corpus 0.051 (cardboard), 0.062 (wet floor sign) .. 0.90; examples 0.003 (steel) .. 0.039
HUE_MIN = 20.0            # chromaticity spread * 1000 that alone counts as colour life (corpus up to 56: barrel)
EDGE_L, EDGE_R = 5.0, 0.04  # worn corpus materials 9.8 (lantern) .. 45 sRGB levels; unworn: table 2.2, sign -10
CAVITY_L, CAVITY_R = 0.05, 0.03  # dirty corpus cavities -8 % (TV) .. -108 %, cassette +13 %, the lantern +0.04
#                                  rougher; clean: the sign (0 %, -0.02); the gas canister's rubber +9 % (dust)
VIS_PX = 1.0              # a rounding narrower than this many pixels at the design camera reads as a sharp edge
NM_DEG = 6.0              # normal-map tilt (excess over the flat surface) 1-2 px off a sharp edge: rounded
SHARP_SHARE = 0.7         # corpus 0 .. 0.49 (lantern: sheet metal); the toolbox (bevelbake, 2.4 mm radius) 1.0
SHARP_MIN_PX = 50.0       # less form edge length than this (px at the design camera) is not judged


# --- image helpers --------------------------------------------------------------------------------------------------
def _box(a, r, axis):
    """Sum over a window of radius r along axis (zero outside)."""
    if r < 1:
        return a
    a = np.moveaxis(a, axis, 0)
    n = a.shape[0]
    c = np.concatenate([np.zeros((1,) + a.shape[1:]), np.cumsum(a, axis=0, dtype=np.float64)], 0)
    i = np.arange(n)
    out = c[np.minimum(i + r + 1, n)] - c[np.maximum(i - r, 0)]
    return np.moveaxis(out, 0, axis)


def blur(x, m, sigma):
    """Masked Gaussian of x (h, w) over mask m (three box passes): sum(G x m) / sum(G m); nan where no mask texel is
    near. sigma in texels."""
    r = max(0, int(round((-1.0 + np.sqrt(1.0 + 4.0 * float(sigma) ** 2)) / 2.0)))
    num = np.where(m, x, 0.0).astype(np.float64)
    den = m.astype(np.float64)
    for _ in range(3):
        for ax in (0, 1):
            num, den = _box(num, r, ax), _box(den, r, ax)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(den > 1e-9, num / np.maximum(den, 1e-12), np.nan)


def pool(img, f):
    """Mean of f x f blocks of img (h, w[, c])."""
    if f <= 1:
        return img
    h, w = img.shape[0] // f, img.shape[1] // f
    a = img[:h * f, :w * f].astype(np.float32)
    return a.reshape((h, f, w, f) + a.shape[2:]).mean(axis=(1, 3))


def _nearest(img, h, w):
    yi = np.minimum((np.arange(h) * img.shape[0] / h).astype(int), img.shape[0] - 1)
    xi = np.minimum((np.arange(w) * img.shape[1] / w).astype(int), img.shape[1] - 1)
    return img[yi][:, xi]


def spread_dist(d, step_m, mask, reach_m):
    """Chamfer propagation of distances d (h, w; metres, inf where unknown) through the mask: a texel takes its
    neighbour's distance plus its own texel size step_m (h, w; diagonals sqrt(2) times), up to reach_m."""
    d = np.where(mask, d, np.inf)
    if not mask.any():
        return d
    h, w = d.shape
    n = int(np.ceil(reach_m / max(float(np.min(step_m[mask])), 1e-9))) + 1
    offs = [(dy, dx, (2 ** 0.5 if dy and dx else 1.0)) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx]
    for _ in range(min(n, 64)):
        p = np.pad(d, 1, constant_values=np.inf)
        best = d.copy()
        for dy, dx, k in offs:
            best = np.minimum(best, p[1 + dy:1 + dy + h, 1 + dx:1 + dx + w] + k * step_m)
        best = np.where(mask, best, np.inf)
        if np.array_equal(best, d):
            break
        d = best
    return d


def local_spread(x, m, fine, window):
    """Median over the mask of the local standard deviation of x (pre-blurred with sigma `fine`) within a Gaussian
    window (sigmas in texels): how much x varies at that scale, robust against a few lines or patches. Pre-blurred
    detail is gone anyway: the work runs on blocks of about `fine` texels (masked means)."""
    f = max(1, int(fine))
    if f > 1:
        mw = pool(m.astype(np.float32), f)
        x = pool(np.where(m, x, 0.0), f) / np.maximum(mw, 1e-6)
        m, fine, window = mw > 0.5, fine / f, window / f
    xf = blur(x, m, fine)
    mu = blur(xf, m, window)
    sq = blur(xf * xf, m, window)
    sd = np.sqrt(np.maximum(sq - mu * mu, 0.0))
    ok = m & np.isfinite(sd)
    return float(np.median(sd[ok])) if ok.any() else float("nan")


def excess(x, m, near, ref_mask, sigma):
    """(mean |x - reference| over `near` minus its mean over ref_mask, mean signed difference over `near`): the
    reference is x blurred over ref_mask (sigma in texels). None without enough texels."""
    ref = blur(x, ref_mask, sigma)
    dx = x - ref
    ok = np.isfinite(dx)
    b, f = near & ok & m, ref_mask & ok
    if b.sum() < 20 or f.sum() < 50:
        return None
    base = float(np.abs(dx[f]).mean())
    return float(np.abs(dx[b]).mean()) - base, float(dx[b].mean())


# --- geometry -------------------------------------------------------------------------------------------------------
def tri_geometry(o):
    """Per loop triangle of mesh object o: world corners P (n, 3, 3), per corner the convex dihedral angle in degrees
    of the opposite edge (n, 3; 0 where it is concave, flat or open), and the edges shared by two triangles: {'ta',
    'tb' (triangles), 'len' (m), 'deg', 'convex', 's' (m: the lower of the two triangles' heights over the edge, the
    width of a bevel strip)}. Adjacency by position: UV seams split vertices but not edges."""
    from . import texchecks
    me = o.data
    me.calc_loop_triangles()
    n = len(me.loop_triangles)
    verts = np.empty(n * 3, dtype=np.int64)
    me.loop_triangles.foreach_get("vertices", verts)
    verts = verts.reshape(n, 3)
    co = np.empty(len(me.vertices) * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    M = np.array(o.matrix_world, dtype=np.float64)
    co = co.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3]
    P = co[verts]
    ang = np.zeros((n, 3))
    E = {k: np.zeros(0, dt) for k, dt in (("ta", np.int64), ("tb", np.int64), ("len", float), ("deg", float),
                                          ("convex", bool), ("s", float))}
    E["mid"] = np.zeros((0, 3))
    if not n:
        return P, ang, E
    key = np.round(co / max(1e-6, 1e-6 * float(np.abs(co).max()))).astype(np.int64)
    _u, canon = np.unique(key, axis=0, return_inverse=True)
    canon = canon.reshape(-1)
    nrm = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    a2 = np.linalg.norm(nrm, axis=-1)
    nrm /= np.maximum(a2[:, None], 1e-30)
    ta, a0, a1, tb, b0, b1 = texchecks._edges(canon[verts])
    dih = np.degrees(np.arccos(np.clip((nrm[ta] * nrm[tb]).sum(-1), -1.0, 1.0)))
    ob = P[tb, 3 - b0 - b1]
    convex = ((ob - P[ta, a0]) * nrm[ta]).sum(-1) < 0.0
    val = np.where(convex, dih, 0.0)
    ang[ta, 3 - a0 - a1] = val
    ang[tb, 3 - b0 - b1] = val
    length = np.linalg.norm(P[ta, a1] - P[ta, a0], axis=-1)
    s = np.minimum(a2[ta], a2[tb]) / np.maximum(length, 1e-12)
    mid = 0.5 * (P[ta, a0] + P[ta, a1])
    return P, ang, {"ta": ta, "tb": tb, "len": length, "deg": dih, "convex": convex, "s": s, "mid": mid}


def buried(P, E):
    """Per edge of E (tri_geometry over the triangles P): it lies inside a closed part of the same set, where nobody
    sees it (a handle end in the eye of a head, a striking face set into it): a ray out along the edge's normal leaves
    through a back face first. Only convex edges over FEATURE_DEG are tested; the others are False."""
    out = np.zeros(len(E["ta"]), bool)
    idx = np.flatnonzero(E["convex"] & (E["deg"] > FEATURE_DEG))
    if not len(idx):
        return out
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    n = len(P)
    tree = BVHTree.FromPolygons([Vector(v) for v in P.reshape(-1, 3)], np.arange(3 * n).reshape(n, 3).tolist(),
                                all_triangles=True)
    nrm = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    nrm /= np.maximum(np.linalg.norm(nrm, axis=-1, keepdims=True), 1e-30)
    d = nrm[E["ta"][idx]] + nrm[E["tb"][idx]]
    d /= np.maximum(np.linalg.norm(d, axis=-1, keepdims=True), 1e-30)
    for j, o, v in zip(idx.tolist(), (E["mid"][idx] + 1e-5 * d).tolist(), d.tolist()):
        v = Vector(v)
        _co, hn, _i, _dist = tree.ray_cast(Vector(o), v)
        out[j] = hn is not None and hn.dot(v) > 0.0
    return out


def geometry(objs, sel=None):
    """tri_geometry of several objects, concatenated in order (sel: per object the triangles to keep, in order)."""
    Ps, angs, Es, off = [], [], [], 0
    for i, o in enumerate(objs):
        P, ang, E = tri_geometry(o)
        keep = np.arange(len(P)) if sel is None else np.asarray(sel[i])
        new = np.full(len(P), -1, np.int64)
        new[keep] = np.arange(len(keep)) + off
        k = (new[E["ta"]] >= 0) & (new[E["tb"]] >= 0)
        Es.append({**{x: v[k] for x, v in E.items()}, "ta": new[E["ta"][k]], "tb": new[E["tb"][k]]})
        Ps.append(P[keep])
        angs.append(ang[keep])
        off += len(keep)
    E = {x: np.concatenate([e[x] for e in Es]) for x in Es[0]}
    return np.concatenate(Ps), np.concatenate(angs), E


def texel_geometry(tri, bary, P, ang, uv, w, h, degs, reach_m):
    """Per texel of a rasterised layout (tri, bary from texgen.rasterize; uv (n, 3, 2) the corner UVs in 0..1): the
    texel size in metres (h, w) and per angle of degs the distance in metres to the nearest convex edge bending more
    (h, w; exact within a triangle, propagated through the layout beyond it; inf past reach_m)."""
    m = tri >= 0
    e = P[:, [1, 2, 0]] - P[:, [2, 0, 1]]            # edge opposite corner k
    length = np.linalg.norm(e, axis=-1)
    a2 = np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=-1)
    hk = a2[:, None] / np.maximum(length, 1e-12)     # height of corner k over its opposite edge
    du = (uv[:, 1] - uv[:, 0]) * (w, h)
    dv = (uv[:, 2] - uv[:, 0]) * (w, h)
    uva2 = np.abs(du[:, 0] * dv[:, 1] - du[:, 1] * dv[:, 0])
    tm = np.sqrt(a2 / np.maximum(uva2, 1e-12))
    t = tri[m]
    step = np.zeros(tri.shape)
    step[m] = tm[t]
    out = []
    for deg in degs:
        dk = bary[m].astype(np.float64) * hk[t]
        dk[ang[t] < deg] = np.inf
        d = np.full(tri.shape, np.inf)
        d[m] = dk.min(-1)
        out.append(spread_dist(d, step, m, reach_m))
    return step, out


# --- per texture set: the maps and the geometry at the working resolution ------------------------------------------
def _baked_ao(ctx, t, tiles):
    """The baked AO of texture set t (tiles side by side), or None."""
    from . import raster
    from .steps import texture
    rec = (texture._composes(ctx.a).get(t) or {}).get("ao")
    if rec is None:
        return None
    path = texture._compose_path(ctx.a, t, "ao", rec, tiles)
    if path is None:
        return None
    return np.concatenate([raster.load(p)[..., 0] for p in (path if isinstance(path, list) else [path])], 1)


def data(ctx):
    """Per texture set (texchecks.data) at most WORK_SIDE texels per side: 'maps', 'mat' (h, w) material index (-1
    none), 'step' texel size in metres, 'dist' / 'sharp' metres to the nearest convex edge above EDGE_DEG / SHARP_DEG,
    'ao' (or None), the edges 'E' (with 'mat'), 'keys', 'presets', 'objs', 'pool' (texels per working texel);
    cached on ctx."""
    if getattr(ctx, "_look", None) is not None:
        return ctx._look
    from . import texchecks, texgen
    out = {}
    for t, d in texchecks.data(ctx).items():
        if "uv" not in d or not len(d["uv"]):
            continue
        maps = d["maps"]
        h, w = maps["BaseColor"].shape[:2]
        f = max(1, int(np.ceil(max(h, w) / WORK_SIDE)))
        hh, ww = h // f, w // f
        pm = {k: pool(maps[k], f) for k in ("BaseColor", "Roughness", "Metallic", "Normal") if k in maps}
        if len(pm) < 4:
            continue
        tri, bary = texgen.rasterize(d["uv"], ww, hh)
        P, ang, E = geometry(d["objs"], d.get("sel"))
        step, (dist, sharp) = texel_geometry(tri, bary, P, ang, d["uv"], ww, hh, (EDGE_DEG, SHARP_DEG),
                                             REACH_MM / 1000.0)
        tmat = np.asarray(d["tmat"])
        mat = texgen.gather(tri, tmat, -1)
        if d.get("mask") is not None:  # cutouts, see-through texels (opacity < 0.5) and the like leave texels out
            keep = d["mask"] if d["mask"].shape == (hh, ww) else pool(d["mask"].astype(np.float32), f) > 0.5
            mat = np.where(keep, mat, -1)
        E["mat"] = tmat[E["ta"]] if len(E["ta"]) else np.zeros(0, np.int64)
        E["buried"] = buried(P, E)
        ao = d["ao"] if "ao" in d else _baked_ao(ctx, d.get("texset", t), max(1, w // max(d.get("tw") or w, 1)))
        if ao is not None:
            ao = pool(ao, f) if ao.shape[:2] == (h, w) else _nearest(ao, hh, ww)
        out[t] = {"maps": pm, "mat": mat, "step": step, "dist": dist, "sharp": sharp, "ao": ao, "E": E,
                  "keys": d["keys"], "presets": d.get("presets") or [], "objs": d["objs"], "pool": f}
    ctx._look = out
    return out


# --- measures per material --------------------------------------------------------------------------------------------
def measure(d, i, ppm):
    """The look measures of material i of texture set d (data()); None when it is too small or too coarse."""
    m = d["mat"] == i
    if int(m.sum()) < MIN_TEXELS:
        return None
    step = d["step"]
    tm = float(np.median(step[m]))
    if tm * 1000.0 > COARSE_MM:
        return None
    ppm = float(ppm or 1024.0)
    mp = d["maps"]
    rgb = mp["BaseColor"][..., :3].astype(np.float64)
    L = rgb @ LUM * 255.0
    R = mp["Roughness"][..., 0].astype(np.float64)
    nv = mp["Normal"][..., :3].astype(np.float64) * 2.0 - 1.0
    tilt = np.degrees(np.arccos(np.clip(nv[..., 2] / np.maximum(np.linalg.norm(nv, axis=-1), 1e-9), -1.0, 1.0)))

    def tx(mm):  # millimetres in texels
        return mm / 1000.0 / tm
    px_mm = 1000.0 / ppm
    Rm, Lm = float(np.median(R[m])), max(float(np.median(L[m])), 1.0)
    out = {"texels": int(m.sum()), "texel_mm": tm * 1000.0, "bake_mm": tm * 1000.0 / d.get("pool", 1),
           "rough": Rm, "lum": Lm,
           "metal": float((mp["Metallic"][..., 0][m] > 0.5).mean()),
           "gloss": local_spread(R / max(Rm, 0.02), m, tx(0.5), tx(5.0)),
           "gloss25": local_spread(R / max(Rm, 0.02), m, tx(2.0), tx(25.0)),
           "color": max(local_spread(L / Lm, m, tx(2.0), tx(25.0)), local_spread(L / Lm, m, tx(8.0), tx(100.0)))}
    tot = np.maximum(rgb.sum(-1), 1e-6)
    out["hue"] = max(local_spread(rgb[..., c] / tot * 1000.0, m, tx(2.0), tx(25.0)) for c in (0, 1))
    # edges: base colour and roughness 0.5-2 px off convex edges against the flat surface nearby
    dist, sharp = d["dist"], d["sharp"]
    flat = m & (dist > FLAT_MM / 1000.0)
    band = m & (dist >= 0.5 * px_mm / 1000.0) & (dist < max(2.0 * px_mm / 1000.0, 1.5 * tm))
    eL, eR = excess(L, m, band, flat, tx(REF_MM)), excess(R, m, band, flat, tx(REF_MM))
    out["edge_L"], out["edge_R"] = (eL[0] if eL else None), (eR[0] if eR else None)
    # cavities: baked AO under 0.7 against open texels (AO over 0.95) nearby
    ao = d["ao"]
    out["cav_L"] = out["cav_R"] = None
    if ao is not None:
        occ, opn = m & (ao < 0.7), m & (ao > 0.95)
        cL, cR = excess(L, m, occ, opn, tx(REF_MM)), excess(R, m, occ, opn, tx(REF_MM))
        if cL and cR:
            out["cav_L"], out["cav_R"] = cL[1] / max(float(np.median(L[opn])), 1.0), cR[1]
    # form edges: chamfers narrower than VIS_PX, sharp edges the normal map does not round
    E = d["E"]
    k = (E["mat"] == i) if len(E["ta"]) else np.zeros(0, bool)
    seen = E["len"][k] * ppm >= 2.0
    if "buried" in E:  # inside another part of the set: hidden
        seen &= ~E["buried"][k]
    deg, ln = E["deg"][k], E["len"][k]
    form = seen & E["convex"][k] & (deg > FEATURE_DEG)
    hard = form & (deg > SHARP_DEG)
    width = E["s"][k] * np.maximum(1.0, 90.0 / np.maximum(deg, 1e-3) - 1.0)  # a strip of n segments: about (n-1) s
    thin = form & ~hard & (width * ppm < VIS_PX)
    out["form_px"] = float(ln[form].sum()) * ppm
    out["nm_tilt"] = None
    if hard.any():
        near = m & (sharp >= max(px_mm / 1000.0, tm)) & (sharp < max(2.0 * px_mm / 1000.0, 2.0 * tm))
        ref = m & (sharp > 4.0 * max(px_mm / 1000.0, tm))
        if near.sum() >= 20 and ref.sum() >= 50:
            out["nm_tilt"] = float(tilt[near].mean()) - float(np.median(tilt[ref]))
    rounded = out["nm_tilt"] is not None and out["nm_tilt"] >= NM_DEG
    tot_len = float(ln[form].sum())
    out["sharp_share"] = (float(ln[thin].sum()) + (0.0 if rounded else float(ln[hard].sum()))) / tot_len \
        if tot_len > 0 else 0.0
    out["hard_share"] = float(ln[hard].sum()) / tot_len if tot_len > 0 else 0.0
    return out


def stats(ctx):
    """[(material key, its preset or None, measure or None)] over the texture sets (a key in several sets: the set
    where it covers the most texels); cached on ctx."""
    if getattr(ctx, "_look_stats", None) is not None:
        return ctx._look_stats
    best = {}
    for d in data(ctx).values():
        for i, k in enumerate(d["keys"]):
            n = int((d["mat"] == i).sum())
            if n and n > best.get(k, (0, None, None))[0]:
                best[k] = (n, d, i)
    out = []
    for k in sorted(best):
        _n, d, i = best[k]
        pr = d["presets"][i] if i < len(d["presets"]) else None
        out.append((k, pr, measure(d, i, ctx.ppm)))
    ctx._look_stats = out
    return out


def _num(x):
    return f"{x:.2g}"


def _pct(x):
    return f"{x * 100:.1f} %"


def _sgn(x, nd=0):
    """x with its sign and nd decimals; a value that rounds to zero is +0 (not -0, which depends on float noise)."""
    v = round(float(x), nd)
    return f"{(v if v else 0.0):+.{nd}f}"


@check("look.gloss", "texture", "texture")
def _gloss(ctx):
    for k, pr, s in stats(ctx):
        if s is None or not GLOSS_BAND[0] <= s["rough"] <= GLOSS_BAND[1] or s["gloss"] >= GLOSS_MIN:
            continue
        rv = float((pr or {}).get("rough_var", 0.05))
        yield F("look.gloss", "warn", k, f"roughness {s['rough']:.2f} even: spread {_pct(s['gloss'])} in 5 mm "
                f"(corpus 2.8-17 %)", f"rough_var={_num(max(0.1, 2.0 * rv))}")


@check("look.color", "texture", "texture")
def _color(ctx):
    for k, pr, s in stats(ctx):
        if s is None or s["rough"] < GLOSS_BAND[0] or s["color"] >= COLOR_MIN or s["hue"] >= HUE_MIN:
            continue
        if pr and max(pr.get("emission") or (0.0,)) > 0.0:  # a display or lamp: its glow is the look
            continue
        if s["metal"] > 0.5:  # bare metal: no corpus asset; sRGB 180-255 (pbr.albedo) leaves no room for colour life
            continue
        cv = float((pr or {}).get("color_var", 0.15))
        yield F("look.color", "warn", k, f"flat colour: spread {_pct(s['color'])} at 25-100 mm (corpus 5.1-90 %)",
                f"color_var={_num(max(0.15, 2.0 * cv))}")


def _wants(pr, keys):
    return bool(pr) and any(float(pr.get(x) or 0.0) > 0.0 for x in keys)


@check("look.edges", "texture", "texture")
def _edges(ctx):
    for k, pr, s in stats(ctx):
        if s is None or s["edge_L"] is None or not _wants(pr, ("wear", "edge_dirt")):
            continue
        if s["edge_L"] >= EDGE_L or s["edge_R"] >= EDGE_R:
            continue
        # texgen (version 5) wears along the mesh's own convex edges out to wear_width (m), so the lever is wear;
        # wear_width only when it is narrower than the 2 px band measured here (3 texels of the texture)
        w = float(pr.get("wear") or 0.0)
        fix = f"wear={_num(min(1.0, max(0.6, w + 0.2)))}"
        tex = s["texel_mm"] / 1000.0
        if float(pr.get("wear_width") or 0.005) < 3.0 * tex:
            fix += f", wear_width={_num(round(3.0 * tex, 4))}"
        yield F("look.edges", "warn", k, f"edge wear 0.5-2 px: {_sgn(s['edge_L'])} sRGB (corpus 9.8-45)", fix)


@check("look.cavity", "texture", "texture")
def _cavity(ctx):
    for k, pr, s in stats(ctx):
        if s is None or s["cav_L"] is None or not _wants(pr, ("dirt", "rust")):
            continue
        if abs(s["cav_L"]) >= CAVITY_L or s["cav_R"] >= CAVITY_R:
            continue
        dv = float(pr.get("dirt") or 0.0)
        yield F("look.cavity", "warn", k, f"clean cavities: AO<0.7 {_sgn(s['cav_L'] * 100)} %, R {_sgn(s['cav_R'], 2)} "
                f"(dirty corpus 8-108 %)", f"dirt={_num(min(1.0, max(0.5, dv + 0.3)))}")


def _bevels(ctx, k):
    """(workflows, widest bevel in m) of the parts whose slots use material key k (or the part named k): the
    midpoly bevel modifier's width, bevelbake's recorded radius; (set(), 0.0) outside a pipeline."""
    from . import ids, ledger
    from .steps import texture
    if not hasattr(ctx.a, "part_name"):
        return set(), 0.0
    rec = ((ledger.current().step(ctx.a.uid, "hardsurface") or {}).get("data") or {}).get("bevel") or {}
    wfs, widest = set(), 0.0
    for u, _o, pn, ms in texture._slots(ctx.a):
        if pn != k and not any(m is not None and m.name == k for m in ms):
            continue
        wf = ctx.workflow(u) or "midpoly"
        wfs.add(wf)
        p = ids.find(u)
        bv = p.modifiers.get("VB_Bevel") if p is not None else None
        w = float(rec.get(u) or 0.0) if wf == "bevelbake" else float(bv.width) if bv is not None else 0.0
        widest = max(widest, w)
    return wfs, widest


@check("look.sharp", "texture", "texture")
def _sharp(ctx):
    px = 1.0 / float(ctx.ppm or 1024.0)  # metres per pixel at the design camera
    for k, _pr, s in stats(ctx):
        if s is None or s["form_px"] < SHARP_MIN_PX or s["sharp_share"] < SHARP_SHARE:
            continue
        wf, now = _bevels(ctx, k)
        # a chamfer of 3 px; a baked rounding of 5 px (bevelbake at 2 mm tilts the map 1 mm far: corpus 2-4 mm)
        w = round(max(3.0 * px, 2.0 * now) * 1000.0) / 1000.0
        r = round(max(5.0 * px, 2.0 * now) * 1000.0) / 1000.0
        fix = (f"hardsurface radius={r:g}" if wf == {"bevelbake"} else f"bevelbake, radius={r:g}"
               if "highlow" in wf else f"hardsurface width={w:g}")
        yield F("look.sharp", "warn", k, f"edges sharp: {s['sharp_share'] * 100:.0f} % under 1 px (corpus 0-49 %)",
                fix)
