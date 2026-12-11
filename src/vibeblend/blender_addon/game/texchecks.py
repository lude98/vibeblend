"""Texture checks for vb.qa (spec 16, stage 4): registered with checks, they wait for texture and read its maps.

pbr.albedo: per material, more than 5 % of its texels with a base colour outside the PBR range: a non-metal below
sRGB 30 or above 240, a metal below sRGB 180.
pbr.metal: per material, more than 10 % of its texels with metallic between 0.15 and 0.85 (no real material).
pbr.rough: per material, one roughness everywhere (spread under 0.01): reads as flat CG.
pbr.colorspace: an image of a part's source material that feeds a data input (roughness, metallic, normal; through
a Normal Map or Separate Color node too) in a colour space, or a colour input (base colour, emission) as data.
tex.normal: per texture set, more than 0.5 % of the normal map's texels pointing into the surface (z < 0) or along it
(x^2 + y^2 > 1: an engine that rebuilds z from red and green, BC5, cannot), or the median length of its normals
outside 0.9..1.1 (an sRGB-encoded or colour image): error. Single short or long vectors do not count: JPEG and
filtering shorten them, shaders renormalise (calibration: 1.6-10.7 % of a CC0 corpus map's texels off by 0.1).
tex.seam: per part, base colour patterns that break at the UV seams: along every seam the colour a texel and a half
inside either side (perpendicular to the seam in UV), each side minus its mean (layers that differ by side, dirt on
top faces, shift a whole side); the two profiles correlate below 0.3 over the part's seams, and 0.3 worse than two
profiles on one side as far apart (a pattern finer than three texels decorrelates over that distance anyway and is not
judged), while they vary by more than 2.5 sRGB levels. Seams where wood turns its fibres by design (a box's end
face against its long face, texgen's fibre frame) are left out. On smoothly shaded seams, the world normals of both
sides (in the MikkTSpace frame the bake used) count too: the share of their length more than 20 degrees apart, beyond
the share the map turns as far within one side over the same distance (strand and grain detail), above 25 %.
qa_view marks the breaking seams."""
import numpy as np

from . import ids, ledger, paint, raster, texcomp, texgen, texset
from .checks import F, check
from .step import REGISTRY, Action, resolve_params

ALBEDO_LO, ALBEDO_HI, METAL_LO = 30.0, 240.0, 180.0
ALBEDO_SHARE = 0.05
MIXED = (0.15, 0.85)
MIXED_SHARE = 0.10
NORMAL_SHARE = 0.005
NORMAL_LEN = (0.9, 1.1)  # median length of a set's normals outside: not a linear tangent-space normal map
ROUGH_FLAT = 0.01    # roughness spread (std) under this over a whole material: one value everywhere
SEAM_CORR, SEAM_SIGNAL = 0.3, 2.5 / 255  # breaks: correlation across seams below, variation above (a pattern of
# under 2.5 sRGB levels along the seams is at the edge of visibility; a rope's 1-2 levels broke there unseen)
SEAM_DROP = 0.3      # ... and this much below the correlation within one side over the same distance
SEAM_DEG, SEAM_SHARE = 20.0, 0.25    # normal jumps on smoothly shaded seams
SMOOTH_DEG = 5.0     # corner normals closer than this on both sides: smooth shading (the normal is compared)
SEAM_IN = 1.5        # texels from the seam into either side
ALONG = tuple((i + 0.5) / 8 for i in range(8))


def _tris(o):
    """Loop triangles of a bake mesh: corner UVs (n, 3, 2), loops (n, 3), vertices (n, 3), material index (n,)."""
    me = o.data
    cu = paint.corner_uvs(me)
    n = len(me.loop_triangles)
    loops = np.empty(n * 3, dtype=np.int64)
    me.loop_triangles.foreach_get("loops", loops)
    verts = np.empty(n * 3, dtype=np.int64)
    me.loop_triangles.foreach_get("vertices", verts)
    mi = np.empty(n, dtype=np.int64)
    me.loop_triangles.foreach_get("material_index", mi)
    return cu, loops.reshape(n, 3), verts.reshape(n, 3), mi


def _fibre(o, verts, preset_of, presets):
    """Per loop triangle of o the fibre axis texgen starts from (the piece's longest axis, or the preset's
    grain_axis) and the piece's second axis, for presets with grain; None when no triangle has grain."""
    grain = np.array([0 <= k < len(presets) and float(presets[k].get("grain", 0.0)) > 0.0 for k in preset_of], bool)
    if not grain.any():
        return None
    co = np.empty(len(o.data.vertices) * 3, dtype=np.float64)
    o.data.vertices.foreach_get("co", co)
    P = co.reshape(-1, 3)[verts] @ np.array(o.matrix_world, dtype=np.float64)[:3, :3].T
    label = texgen.components(verts)
    fr = texgen.frames(P, label)
    a1 = np.array([f["a1"] for f in fr], dtype=np.float64)[label]
    a2 = np.array([f["a2"] for f in fr], dtype=np.float64)[label]
    for i in np.nonzero(grain)[0]:
        ax = presets[preset_of[i]].get("grain_axis", "auto")
        if ax != "auto":
            a1[i] = np.eye(3)["xyz".index(ax)]
            a2[i] = np.roll(a1[i], 1)
    return {"grain": grain, "a1": a1, "a2": a2}


def data(ctx):
    """Per texture set the texture step's maps and, per texel, the index of its material key (-1 none); cached. UDIM
    tiles lie side by side (tile k from x = k * tile width; 'tw' is the tile width, the UVs map onto it unchanged).
    Texels with opacity < 0.5 (the Opacity map, else the BaseColor's alpha) leave 'mat' and 'mask'.
    For lookchecks also the rasterised corner UVs ('uv'), each triangle's material index ('tmat') and the presets."""
    if getattr(ctx, "_tex", None) is not None:
        return ctx._tex
    from .steps import texture
    L = ledger.current()
    rec = L.step(ctx.a.uid, "texture") or {}
    sets = (rec.get("data") or {}).get("sets") or {}
    mats = (rec.get("params") or {}).get("materials") or {}
    try:
        presets, mapping, _u = texture.resolve(ctx.a, mats)
    except ValueError:
        presets, mapping = [], {}
    out = {}
    for t, files in sorted(sets.items()):
        tiles = len(files["BaseColor"]) if isinstance(files.get("BaseColor"), list) else 1
        maps = {m: np.concatenate([raster.load(L.store.path(x)) for x in (hs if isinstance(hs, list) else [hs])], 1)
                for m, hs in files.items()}
        h, w = maps["BaseColor"].shape[:2]
        objs = paint._objects(ctx.a, t)
        uvs, mt, fibre = [], [], {}
        for o in objs:
            cu, _l, verts, mi = _tris(o)
            row = np.asarray(mapping.get(o.name) or [-1], dtype=np.int64)
            uvs.append(cu)
            mt.append(row[np.clip(mi, 0, len(row) - 1)])
            fibre[o.name] = _fibre(o, verts, mt[-1], presets)
        if not uvs:
            continue
        uv = np.concatenate(uvs) / np.array([tiles, 1.0])
        tri, _b = texgen.rasterize(uv, w, h)
        op = maps["Opacity"][..., 0] if "Opacity" in maps else maps["BaseColor"][..., 3]  # 1 = opaque
        seen = tri >= 0
        if float(op.min()) < 0.5:  # see-through texels carry no judgeable albedo, roughness or metal: out of the mask
            seen = seen & (op >= 0.5)
        out[t] = {"maps": maps, "mat": texgen.gather(np.where(seen, tri, -1), np.concatenate(mt), -1), "keys": sorted(mats),
                  "objs": objs, "mask": seen, "fibre": fibre, "tw": w // tiles,
                  "uv": uv, "tmat": np.concatenate(mt), "texset": t, "presets": presets}
    ctx._tex = out
    return out


@check("pbr.albedo", "texture", "texture")
def _albedo(ctx):
    for d in data(ctx).values():
        lum = d["maps"]["BaseColor"][..., :3].mean(-1) * 255.0  # stored sRGB
        metal = d["maps"]["Metallic"][..., 0] > 0.5
        for i, k in enumerate(d["keys"]):
            m = d["mat"] == i
            n = int(m.sum())
            if not n:
                continue
            dark = m & ~metal & (lum < ALBEDO_LO)
            bright = m & ~metal & (lum > ALBEDO_HI)
            dull = m & metal & (lum < METAL_LO)
            worst = max((int(dark.sum()), "non-metal darker than sRGB 30", "raise color= (coal is about sRGB 50)"),
                        (int(bright.sum()), "non-metal brighter than sRGB 240", "lower color= (snow is about sRGB 240)"),
                        (int(dull.sum()), "metal darker than sRGB 180",
                         "raise color= (iron about sRGB 190) or metallic=0 for a dark coat"))
            share = (int(dark.sum()) + int(bright.sum()) + int(dull.sum())) / n
            if share > ALBEDO_SHARE:
                yield F("pbr.albedo", "warn", k, f"{share:.0%} of its texels outside the PBR range, mostly "
                        f"{worst[1]} (median sRGB {float(np.median(lum[m])):.0f})", worst[2])


@check("pbr.metal", "texture", "texture")
def _metal(ctx):
    for d in data(ctx).values():
        met = d["maps"]["Metallic"][..., 0]
        mixed = (met > MIXED[0]) & (met < MIXED[1])
        for i, k in enumerate(d["keys"]):
            m = d["mat"] == i
            n = int(m.sum())
            if n and (mixed & m).sum() / n > MIXED_SHARE:
                yield F("pbr.metal", "warn", k, f"{(mixed & m).sum() / n:.0%} of its texels with metallic between "
                        f"{MIXED[0]} and {MIXED[1]}", "metallic is 0 or 1; mix metal and coat by mask (wear=)")


@check("pbr.rough", "texture", "texture")
def _rough(ctx):
    """One roughness value over a whole material (spread under ROUGH_FLAT): reads as flat CG; real surfaces vary."""
    for d in data(ctx).values():
        r = d["maps"]["Roughness"][..., 0].astype(np.float64)
        for i, k in enumerate(d["keys"]):
            m = d["mat"] == i
            if int(m.sum()) < 64:
                continue
            sd = float(r[m].std())
            if sd < ROUGH_FLAT:
                yield F("pbr.rough", "warn", k, f"roughness {float(np.median(r[m])):.2f} everywhere (spread {sd:.3f}): "
                        "reads as flat CG", "rough_var=0.05, or wear/dirt/scratches in its preset (materials=)")


def normal_bad(nmap, mask):
    """(texels of the stored normal map nmap (h, w, >=3; 0..1) inside mask that point into the surface or along it,
    median length of its normals there). All of them when that median is off unit length (NORMAL_LEN)."""
    v = nmap[..., :3].astype(np.float64) * 2.0 - 1.0
    med = float(np.median(np.linalg.norm(v[mask], axis=-1))) if mask.any() else 1.0
    if not NORMAL_LEN[0] <= med <= NORMAL_LEN[1]:
        return mask.copy(), med
    return mask & ((v[..., 2] < 0.0) | (v[..., 0] ** 2 + v[..., 1] ** 2 > 1.0)), med


@check("tex.normal", "texture", "texture")
def _normal(ctx):
    for t, d in data(ctx).items():
        m = d["mask"]
        bad, med = normal_bad(d["maps"]["Normal"], m)
        n = int(m.sum())
        if n and bad.sum() / n > NORMAL_SHARE:
            what = (f"median length {med:.2f}: not a linear tangent-space normal map (sRGB-encoded?)"
                    if bad.sum() == n and not NORMAL_LEN[0] <= med <= NORMAL_LEN[1] else
                    f"{bad.sum() / n:.1%} of the normal map's texels point into the surface or along it")
            yield F("tex.normal", "error", t, what, "rebake the normal map (vb.bake(maps=['normal'])), then "
                    "vb.texture")


def _pixels(img):
    """The pixels of a Blender image as (h, w, 4) float32 (row 0 = bottom, which does not matter for block errors)."""
    w, h = img.size
    px = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    return px.reshape(h, w, 4)


@check("tex.compress", "texture", "merge", applies=lambda a: REGISTRY["texture"]().applies(a))
def _compress(ctx):
    """Per texture set, the estimated block-compression loss of the game maps: ORM under BC1 (only at compress quality
    "normal"; BC7 at "high" is not estimated) and the normal map under BC5."""
    import bpy
    # the export step's compress as it runs (an applied fix is a step parameter, not an asset key)
    q = texcomp.resolve(resolve_params(REGISTRY["export"](), ctx.a)[0].get("compress"))
    L = ledger.current()
    files = (L.step(ctx.a.uid, "merge") or {}).get("files") or {}
    tsets = ((L.step(ctx.a.uid, "plan") or {}).get("data") or {}).get("texsets", {})
    for t in tsets:
        def get(m):
            name = texset.image_name(ctx.a, t, m)
            img = bpy.data.images.get(name)
            if img is None or name not in files or isinstance(files[name], list) or not img.size[0]:  # UDIM: skipped
                return None
            return _pixels(img)
        orm = get("ORM") if q["ORM"] == "normal" else None
        if orm is not None:
            g, b = texcomp.orm_error(orm)
            if max(g, b) > texcomp.ORM_LEVELS:
                yield F("tex.compress", "warn", t, f"ORM loses {max(g, b):.0f} levels under BC1 (roughness/metallic "
                        "banding)", "compress={'ORM': 'high'} (BC7)", Action("export", "compress", {"ORM": "high"}))
        orm = None   # one 4k image at a time
        nm = get("Normal")
        if nm is not None:
            deg = texcomp.normal_error(nm)
            if deg > texcomp.NORMAL_DEG:
                yield F("tex.compress", "warn", t, f"normal map off by {deg:.1f} deg under BC5",
                        "a smoother normal bake (fewer high-frequency details) or a larger resolution")


def _mikk(me):
    """MikkTSpace tangents (n, 3) and bitangent signs (n,) per corner: the frame Blender bakes normal maps in and
    shades them with; None where Blender cannot compute them (n-gons, no UVs)."""
    try:
        me.calc_tangents(uvmap=paint.UV)
    except (RuntimeError, KeyError):
        return None
    n = len(me.loops)
    t = np.empty(n * 3, dtype=np.float64)
    me.loops.foreach_get("tangent", t)
    sign = np.empty(n, dtype=np.float64)
    me.loops.foreach_get("bitangent_sign", sign)
    me.free_tangents()
    return t.reshape(-1, 3), sign


def _edges(verts):
    """Edges shared by exactly two loop triangles: (tri A, corner a0, a1, tri B, corner b0, b1) with a0/b0 and a1/b1
    on the same vertices."""
    n = len(verts)
    c0, c1 = np.tile([0, 1, 2], n), np.tile([1, 2, 0], n)
    ti = np.repeat(np.arange(n), 3)
    va, vb = verts[ti, c0], verts[ti, c1]
    key = np.minimum(va, vb) * (int(verts.max()) + 1) + np.maximum(va, vb)
    order = np.argsort(key, kind="stable")
    ks = key[order]
    first = np.nonzero(ks[:-1] == ks[1:])[0]
    once = (first == 0) | (ks[np.maximum(first - 1, 0)] != ks[first])
    once &= (first + 2 >= len(ks)) | (ks[np.minimum(first + 2, len(ks) - 1)] != ks[first])
    A, B = order[first[once]], order[first[once] + 1]
    same = va[B] == va[A]
    return (ti[A], c0[A], c1[A], ti[B], np.where(same, c0[B], c1[B]), np.where(same, c1[B], c0[B]))


def _bilinear(img, x, y):
    """Bilinear sample of img (h, w, c) at pixel coordinates x, y (centres at integers), clamped at the border."""
    h, w = img.shape[:2]
    x = np.clip(x, 0.0, w - 1.0)
    y = np.clip(y, 0.0, h - 1.0)
    x0, y0 = np.minimum(x.astype(np.int64), w - 2 if w > 1 else 0), np.minimum(y.astype(np.int64), h - 2 if h > 1 else 0)
    x1, y1 = np.minimum(x0 + 1, w - 1), np.minimum(y0 + 1, h - 1)
    fx, fy = (x - x0)[..., None], (y - y0)[..., None]
    top = img[y0, x0].astype(np.float64) * (1 - fx) + img[y0, x1] * fx
    bot = img[y1, x0].astype(np.float64) * (1 - fx) + img[y1, x1] * fx
    return top * (1 - fy) + bot * fy


def seams(o, maps, w, h, fibre=None):
    """The UV seams of one bake mesh, each sampled at ALONG points a little inside either side: {uv (e, k, 2) on side
    A, length (e,) in metres, a, b (e, k) base colour luminance (sRGB) on side A and B, normal (e, k) degrees between
    the world normals of the two sides (nan where the shading is not smooth there), a2 (e, k) side A three times as
    far in (as far from a as b is), turn (e, k): wood turns its fibres there by design (fibre from data())}."""
    cu, loops, verts, _mi = _tris(o)
    me = o.data
    k = len(ALONG)
    empty = {"uv": np.zeros((0, k, 2)), "length": np.zeros(0), "a": np.zeros((0, k)), "b": np.zeros((0, k)),
             "a2": np.zeros((0, k)), "normal": np.zeros((0, k)), "turn": np.zeros((0, k), bool)}
    if not len(cu):
        return empty
    cn = np.empty(len(me.loops) * 3, dtype=np.float64)
    me.corner_normals.foreach_get("vector", cn)
    cn = cn.reshape(-1, 3)
    co = np.empty(len(me.vertices) * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    rot = np.array(o.matrix_world, dtype=np.float64)[:3, :3]
    P = co.reshape(-1, 3)[verts] @ rot.T
    ta, a0, a1, tb, b0, b1 = _edges(verts)
    seam = (np.abs(cu[ta, a0] - cu[tb, b0]).max(-1) > 1e-6) | (np.abs(cu[ta, a1] - cu[tb, b1]).max(-1) > 1e-6)
    ta, a0, a1, tb, b0, b1 = (x[seam] for x in (ta, a0, a1, tb, b0, b1))
    if not len(ta):
        return empty
    px = np.array([w, h], dtype=np.float64)
    mikk = _mikk(me)

    def frame(tt):
        eu = np.stack([cu[tt, 1] - cu[tt, 0], cu[tt, 2] - cu[tt, 0]], -1)
        ep = np.stack([P[tt, 1] - P[tt, 0], P[tt, 2] - P[tt, 0]], -1)
        inv = np.zeros_like(eu)
        ok = np.abs(np.linalg.det(eu)) > 1e-14
        inv[ok] = np.linalg.inv(eu[ok])
        D = ep @ inv
        return paint._unit(D[..., 0])[:, None], paint._unit(D[..., 1])[:, None]
    s = np.asarray(ALONG)[None, :, None]

    def side(tt, c0, c1):
        u0, u1 = cu[tt, c0][:, None], cu[tt, c1][:, None]
        p = u0 + (u1 - u0) * s                                             # (e, k, 2)
        e = (u1 - u0) * px  # inwards: perpendicular to the seam, towards the third corner (thin triangles too)
        d = np.stack([-e[..., 1], e[..., 0]], -1) / np.maximum(np.linalg.norm(e, axis=-1, keepdims=True), 1e-12)
        d = d * np.where(((cu[tt, 3 - c0 - c1][:, None] - u0) * px * d).sum(-1, keepdims=True) < 0, -1.0, 1.0)
        q = p * px + d * SEAM_IN - 0.5
        col = _bilinear(maps["BaseColor"][..., :3], q[..., 0], q[..., 1])   # stored sRGB: as the eye sees it
        q2 = q + d * 2.0 * SEAM_IN
        far = _bilinear(maps["BaseColor"][..., :3], q2[..., 0], q2[..., 1]).mean(-1)
        g = _bilinear(maps["Normal"][..., :3], q[..., 0], q[..., 1]) * 2.0 - 1.0
        n0, n1 = cn[loops[tt, c0]] @ rot.T, cn[loops[tt, c1]] @ rot.T
        N = paint._unit(n0[:, None] + (n1 - n0)[:, None] * s)
        if mikk is None:  # per triangle from the UV derivatives
            T, B = frame(tt)
        else:  # the bake's own frame, interpolated along the seam as the shader does
            t0, t1 = mikk[0][loops[tt, c0]] @ rot.T, mikk[0][loops[tt, c1]] @ rot.T
            T = t0[:, None] + (t1 - t0)[:, None] * s
            T = paint._unit(T - (T * N).sum(-1, keepdims=True) * N)
            B = mikk[1][loops[tt, c0]][:, None, None] * np.cross(N, T)
        world = paint._unit(g[..., :1] * T + g[..., 1:2] * B + g[..., 2:3] * N)
        g2 = _bilinear(maps["Normal"][..., :3], q2[..., 0], q2[..., 1]) * 2.0 - 1.0  # same frame: the map's own change
        world2 = paint._unit(g2[..., :1] * T + g2[..., 1:2] * B + g2[..., 2:3] * N)
        return p, col.mean(-1), world, N, far, world2
    pa, ca, wa, NA, ca2, wa2 = side(ta, a0, a1)
    _p, cb, wb, NB, _f, _w = side(tb, b0, b1)
    smooth = (NA * NB).sum(-1) > np.cos(np.radians(SMOOTH_DEG))
    dn = np.degrees(np.arccos(np.clip((wa * wb).sum(-1), -1.0, 1.0)))
    d_in = np.degrees(np.arccos(np.clip((wa * wa2).sum(-1), -1.0, 1.0)))
    length = np.linalg.norm(P[ta, a1] - P[ta, a0], axis=-1)
    turn = np.zeros(smooth.shape, bool)
    if fibre is not None:  # texgen._fibre_frame: faces within 30 degrees of across the fibre axis take the second
        g = fibre["grain"]
        acr_a = np.abs((fibre["a1"][ta][:, None] * NA).sum(-1)) > 0.866
        acr_b = np.abs((fibre["a1"][tb][:, None] * NB).sum(-1)) > 0.866
        turn = (g[ta] & g[tb])[:, None] & (acr_a != acr_b)
    return {"uv": pa, "length": length, "a": ca, "b": cb, "a2": ca2, "normal": np.where(smooth, dn, np.nan),
            "normal_in": d_in, "turn": turn}


def continuity(sm):
    """How well the base colour pattern runs on across the seams: (correlation of the two sides' profiles along the
    seams, each side minus its mean per seam, weighted by seam length; their variation in sRGB units; per seam
    correlation). Layers that differ by side (dirt on top faces) shift a whole side and do not count."""
    if not len(sm["length"]):
        return 1.0, 0.0, np.zeros(0)
    a = sm["a"] - sm["a"].mean(1, keepdims=True)
    b = sm["b"] - sm["b"].mean(1, keepdims=True)
    w = sm["length"][:, None] / a.shape[1]
    ab, aa, bb = (w * a * b).sum(), (w * a * a).sum(), (w * b * b).sum()
    signal = float(np.sqrt((aa + bb) / (2.0 * np.broadcast_to(w, a.shape).sum())))
    r = float(ab / np.sqrt(max(aa * bb, 1e-30)))
    per = (a * b).sum(1) / np.sqrt(np.maximum((a * a).sum(1) * (b * b).sum(1), 1e-30))
    return r, signal, per


def within(sm):
    """continuity() of two profiles inside side A as far apart as the two sides: what a pattern that does run on keeps
    over that distance (about 0 for patterns finer than three texels, which the seam check cannot judge)."""
    return continuity({"a": sm["a"], "b": sm["a2"], "length": sm["length"]})


def breaks(sm):
    """(correlation across the seams, variation, correlation within one side, per seam: breaks there). Seams where
    wood turns its fibres by design count neither way."""
    keep = ~sm["turn"].any(1) if "turn" in sm else np.ones(len(sm["length"]), bool)
    sub = {k: sm[k][keep] for k in ("a", "b", "a2", "length")}
    r, signal, _p = continuity(sub)
    r_in, _s, _q = within(sub)
    _r, _s2, per = continuity(sm)
    _r2, _s3, per_in = within(sm)
    return r, signal, r_in, keep & (per < SEAM_CORR) & (per < per_in - SEAM_DROP)


def jumps(sm):
    """(e, k) True where the world normals of the two sides differ > SEAM_DEG on smooth shading, and by SEAM_DEG / 2
    more than the map turns them within one side over the same distance: the places qa_view marks (whether the seams
    break at all, normal_jumps judges over all samples)."""
    dn = np.nan_to_num(sm["normal"], nan=0.0)
    d_in = sm.get("normal_in")
    d_in = np.zeros_like(dn) if d_in is None else d_in
    return (dn > SEAM_DEG) & (dn > d_in + SEAM_DEG / 2)


def normal_jumps(sm):
    """Share of the smooth seam length whose normal breaks: the share of samples whose world normals differ more than
    SEAM_DEG across the seam, beyond the share that differ as much within one side over the same distance, scaled to
    the samples left to break. As distributions, not per sample: a strongly varying detail (rope strands, grain turn
    the normal 20-40 degrees over three texels) differs across a seam as often as within a side, but two draws of it
    differ by chance (the reference crate's rope: 27 % per sample, 34.6 % across against 34.7 % within)."""
    ok = ~np.isnan(sm["normal"])
    w = np.repeat(sm["length"][:, None], sm["normal"].shape[1], 1)[ok]
    if not w.sum():
        return 0.0
    across = float(w[sm["normal"][ok] > SEAM_DEG].sum() / w.sum())
    d_in = sm.get("normal_in")
    within = 0.0 if d_in is None else float(w[d_in[ok] > SEAM_DEG].sum() / w.sum())
    return max(0.0, (across - within) / max(1.0 - within, 1e-6))


@check("tex.seam", "texture", "texture")
def _seam(ctx):
    names = {ids.uid(p): p.name for p in ctx.a.parts}
    for d in data(ctx).values():
        h, w = d["maps"]["BaseColor"].shape[0], d["tw"]
        for o in d["objs"]:
            sm = seams(o, d["maps"], w, h, (d.get("fibre") or {}).get(o.name))
            part = names.get(o.get("vb_part"), o.name)
            r, signal, r_in, _per = breaks(sm)
            jump = normal_jumps(sm)
            if signal > SEAM_SIGNAL and r < SEAM_CORR and r < r_in - SEAM_DROP:
                yield F("tex.seam", "warn", part, f"the base colour pattern breaks at its UV seams (correlation "
                        f"{r:.2f} across them, {r_in:.2f} within a side)",
                        "patterns must follow the surface: vb.texture computes them in 3D; check paint layers and "
                        "authored maps at the seams")
            elif jump > SEAM_SHARE:
                yield F("tex.seam", "warn", part, f"{jump:.0%} of its smooth UV seams show a normal jump > "
                        f"{SEAM_DEG:.0f} deg", "rebake the normal map with the current UVs, then vb.texture")


# --- colour spaces of the source materials' images (spec 16 "Farbräume") --------------------------------------------
DATA_INPUTS = ("Roughness", "Metallic", "Normal", "Specular IOR Level", "Specular", "Alpha", "Coat Roughness",
               "Coat Normal", "Transmission Weight", "Transmission", "Sheen Roughness", "Anisotropic",
               "Displacement", "Height", "Strength", "Distance")
COLOR_INPUTS = ("Base Color", "Emission Color", "Emission", "Subsurface Color", "Coat Tint", "Sheen Tint", "Color")
DATA_NODES = ("NORMAL_MAP", "BUMP", "SEPRGB", "SEPARATE_COLOR", "SEPXYZ", "SEPARATE_XYZ", "MATH", "VECTOR_MATH",
              "DISPLACEMENT", "VECTOR_DISPLACEMENT", "MAP_RANGE")
PASS_NODES = ("REROUTE", "MIX_RGB", "MIX", "GAMMA", "BRIGHTCONTRAST", "HUE_SAT", "INVERT", "CURVE_RGB", "VALTORGB")
SHADERS = ("BSDF_PRINCIPLED", "OUTPUT_MATERIAL", "EMISSION", "BSDF_DIFFUSE", "BSDF_GLOSSY")


def _image_uses(tree, depth=6):
    """(image node, the shader input it ends in, through a data node such as Normal Map or Separate Color) for each
    image texture of a node tree."""
    out = []
    for n in tree.nodes:
        if n.type != "TEX_IMAGE" or n.image is None:
            continue
        todo = [(lk, False, 0) for s in n.outputs if s.name == "Color" for lk in s.links]
        while todo:
            lk, data, d = todo.pop()
            to = lk.to_node
            if to.type in SHADERS:
                out.append((n, lk.to_socket.name, data))
                continue
            if d >= depth:
                continue
            if to.type == "GROUP" or to.type not in DATA_NODES + PASS_NODES:
                continue  # node groups and other nodes: not judged
            data = data or to.type in DATA_NODES
            todo += [(k, data, d + 1) for s in to.outputs for k in s.links]
    return out


def _is_data(img):
    cs = img.colorspace_settings
    return bool(getattr(cs, "is_data", False)) or cs.name in ("Non-Color", "Raw", "Generic Data", "Utility - Raw")


@check("pbr.colorspace", "texture", "plan")
def _colorspace(ctx):
    """An image of a part's material that feeds a data input (roughness, metallic, normal: through a Normal Map or a
    Separate Color node too) in a colour space, or a colour input (base colour, emission) as data: the bake and the
    texture step read wrong values."""
    seen = set()
    for p in ctx.a.parts:
        for slot in p.material_slots:
            m = slot.material
            if m is None or not m.use_nodes or m.node_tree is None or m.name in seen:
                continue
            seen.add(m.name)
            for node, socket, via_data in _image_uses(m.node_tree):
                img = node.image
                want_data = via_data or socket in DATA_INPUTS
                if not want_data and socket not in COLOR_INPUTS:
                    continue
                if want_data != _is_data(img):
                    cs = img.colorspace_settings.name
                    to = "Non-Color" if want_data else "sRGB"
                    yield F("pbr.colorspace", "warn", img.name,
                            f"{img.name} feeds {socket} of {m.name} in {cs}: the bake and texture read wrong values",
                            f"bpy.data.images['{img.name}'].colorspace_settings.name = '{to}'")
