"""Bake checks for vb.qa (spec 16), registered with checks; they wait for bake and read only stored results.

bake.miss: rays of a highlow part's normal bake that found no high, per UV island (numbered as in uvchecks).
bake.overlap: maps whose compose found units with different values on the same pixels (the stored conflict mask);
position is undefined on mirrored stacked islands and is not compared there.
bake.cage: an explicit cage (number or <Part>_cage object) that leaves high vertices outside it (a number:
vertices farther outside the low than the cage; those inside the low need no cage).
bake.compare: islands whose rendered normals (low + baked map) deviate from the reference (high or bevel shader),
from the bake_compare render (bakecompare); waits for it. Islands with missed rays get the cage correction;
islands that pass where seen frontally deviate only by parallax (the low bridges or skims relief of the high),
and the fix says so."""
import numpy as np

from . import bakemaps, ids, ledger, raster, step, uvchecks
from .checks import F, check
from .step import Action

MISS_WARN, MISS_ERROR = 0.005, 0.02
# bake.compare (calibrated on the synthetic cases of tests/test_game_qa.py, spec 16)
DEV_DEG = 15
MIN_DEV_PX = 12
WARN_SHARE = 0.03
ERROR_SHARE = 0.15
FRONT_MIN_PX = 50       # frontal pixels an island needs before bake.compare calls its deviation parallax
SOFT_DEG = (1.0, 30.0)  # an edge between two flat faces this far apart belongs to tessellated curvature
FLAT_SHARE = 0.05       # bake.high_flat warns from this share of a high's area


def _names(ctx):
    return {ids.uid(p): p.name for p in ctx.a.parts}


def _tile(isl):
    return int(np.floor((isl.lo[0] + isl.hi[0]) / 2.0))


def _island_mask(isl, tile, w, h):
    """Full-size pixel mask of an island on UDIM tile `tile` at w x h."""
    full = np.zeros((h, w), dtype=bool)
    x0, y0, m = uvchecks._raster(isl.tris - (tile, 0.0), w, h)
    full[y0:y0 + m.shape[0], x0:x0 + m.shape[1]] = m
    return full


def poly_islands(ctx, o, tile=None, tiles=None):
    """UV island number per polygon of bake mesh o (numbered as in uvchecks), -1 for faces without UVs and, with
    tile, for islands on another UDIM tile; with tiles (the layout's count), for islands outside tiles 0..tiles-1."""
    A = ctx.arrays(o)
    out = np.full(A.np, -1, dtype=np.int64)
    if o.data.uv_layers.active is None:
        return out
    for isl in uvchecks._islands(ctx, o)[0]:
        if (tile is None or _tile(isl) == tile) and (tiles is None or 0 <= _tile(isl) < tiles):
            out[np.unique(A.lp[isl.loops])] = isl.index
    return out


def miss_islands(ctx):
    """{(part uid, island): (missed px, covered px)} of the islands whose rays missed more than MISS_WARN, plus
    {part uid: (fix text, Action or None)} for them (cache on ctx: bake.miss and bake.compare share it)."""
    if "_miss" in ctx.__dict__:
        return ctx._miss
    L, names = ledger.current(), _names(ctx)
    found, fixes = {}, {}
    for k, rec in sorted(ctx.bake_recs.items()):
        if not (k.startswith("bake/normal/") and rec.get("miss") and rec["miss"][0]):
            continue
        uid = k.split("/")[2].split(":")[-1]
        o = ctx.bake.get(uid)
        if o is None or o.data.uv_layers.active is None:
            continue
        name = names.get(uid, uid)
        for t in rec.get("tiles", [0]):
            mask = raster.load(L.store.path(rec["files"][f"t{t}.mask"]))[..., 0] > 0.5
            bad = mask & ~(raster.load(L.store.path(rec["files"][f"t{t}.hit"]))[..., 0] > 0.5)
            h, w = mask.shape
            for isl in uvchecks._islands(ctx, o)[0]:
                if _tile(isl) != t:
                    continue
                m = _island_mask(isl, t, w, h)
                cov, miss = int((mask & m).sum()), int((bad & m).sum())
                if not cov or miss / cov <= MISS_WARN:
                    continue
                found[(uid, isl.index)] = (miss, cov)
                if uid not in fixes:  # 1.5 x the extrusion this bake used (an explicit cage may beat the automatic)
                    highs = bakemaps.high_objects(ctx.a, uid)
                    used = float((rec.get("unit") or {}).get("extrusion") or 0.0)
                    q = bakemaps.cage_quantile(ctx.a, uid)
                    cage = round(1.5 * max(bakemaps.auto_cage(o, highs, q), used), 4) if highs else None
                    fixes[uid] = ((f"cage={{'{name}': {cage}}} or a closer high", Action("bake", "cage", {name: cage}))
                                  if cage else ("a closer high", None))
    ctx._miss = (found, fixes)
    return ctx._miss


@check("bake.miss", "bake", "bake")
def _miss(ctx):
    names = _names(ctx)
    found, fixes = miss_islands(ctx)
    for (uid, k), (miss, cov) in sorted(found.items(), key=lambda kv: (names.get(kv[0][0], ""), kv[0][1])):
        fix, act = fixes[uid]
        yield F("bake.miss", "error" if miss / cov > MISS_ERROR else "warn", f"{names.get(uid, uid)}#{k}",
                f"{miss / cov:.1%} of the rays found no high ({miss} px)", fix, act)


def parallax(v):
    """True when a compare island (bakecompare.stats) passes where seen frontally: at least FRONT_MIN_PX
    frontal pixels, under WARN_SHARE of them deviating. A normal map shows no parallax, so relief the low bridges or
    skims deviates only at a slant; a wrong map (flipped green, bad smoothing, UV stretch) deviates frontally too."""
    n = v.get("front_px", 0)
    return n >= FRONT_MIN_PX and v.get("front_dev", 0) / n < WARN_SHARE


@check("bake.compare", "bake", "bake_compare")
def _compare(ctx):
    rec = ledger.current().step(ctx.a.uid, "bake_compare") or {}
    if rec.get("state") == "failed":
        yield F("bake.compare", "warn", "render", f"comparison failed: {str(rec.get('error'))[:80]}",
                "fix the cause; a new bake compares again (the same bake is retried once)")
        return
    names = _names(ctx)
    found, fixes = miss_islands(ctx)
    for key, v in sorted((ctx.compare.get("islands") or {}).items()):
        uid, _s, k = key.partition("#")
        if not v["px"] or v["dev"] < MIN_DEV_PX or v["dev"] / v["px"] < WARN_SHARE:
            continue
        share = v["dev"] / v["px"]
        ref = "high" if ctx.workflow(uid) == "highlow" else "bevel shader"
        if (uid, int(k)) in found:
            fix, act = fixes[uid]
        elif parallax(v):
            fix, act = ("parallax only (fine where seen frontally): a low closer to the high's relief, or "
                        "vb.qa_waive if it reads well"), None
        else:
            fix, act = "check the low's smoothing (hardsurface angle=) or UV stretch", None
        yield F("bake.compare", "error" if share >= ERROR_SHARE else "warn", f"{names.get(uid, uid)}#{k}",
                f"{share:.0%} of the island deviates > {DEV_DEG:g}° from the {ref} (p95 {v['p95']:.0f}°)", fix, act)


def _mirrored(ctx, t, tile, w, h):
    """Pixels of mirrored stacked island pairs of texture set t on one tile (position is undefined there)."""
    objs = uvchecks._texsets(ctx).get(t, [])
    isls = {i.name: i for o in objs for i in uvchecks._islands(ctx, o)[0]}
    out = np.zeros((h, w), dtype=bool)
    for (i, j), (_c, _iou, mirrored) in uvchecks._overlaps(ctx, t, objs).items():
        if mirrored:
            for n in (i, j):
                if _tile(isls[n]) == tile:
                    out |= _island_mask(isls[n], tile, w, h)
    return out


@check("bake.overlap", "bake", "bake")
def _overlap(ctx):
    L = ledger.current()
    for k, rec in sorted(ctx.bake_recs.items()):
        if k.count("/") != 1 or not rec.get("conflicts"):
            continue
        m, _sep, t = k.split("/", 1)[1].partition("@")
        conf = sorted((f, h) for f, h in rec.get("files", {}).items() if f.startswith("conflict:"))
        n = 0
        for f, h in conf:
            cm = raster.load(L.store.path(h))[..., 0] > 0.5
            if m == "position":
                tail = f.rsplit(".", 1)[-1]
                tile = int(tail) - 1001 if len(conf) > 1 and tail.isdigit() else 0
                cm &= ~_mirrored(ctx, t or "main", tile, cm.shape[1], cm.shape[0])
            n += int(cm.sum())
        if n:
            yield F("bake.overlap", "warn", m + (f"@{t}" if t else ""),
                    f"{n} px where parts with different {m} share UV space",
                    "move the islands apart (unwrap again); stack only mirrored copies")


@check("bake.cage", "bake", "bake")
def _cage(ctx):
    st = step.REGISTRY["bake"]()
    params = step.resolve_params(st, ctx.a)[0]
    names = _names(ctx)
    for uid, o in ctx.bakes():
        if ctx.workflow(uid) != "highlow":
            continue
        name = names.get(uid, uid)
        c = params.get("cage")
        explicit = c.get(name) if isinstance(c, dict) else c
        highs, cage_obj, ext = st.pair_of(ctx.a, uid, params, ctx.bake)
        if not highs:
            continue
        if cage_obj is not None:
            n = bakemaps.outside_cage(cage_obj, highs)
            if n:
                yield F("bake.cage", "warn", name, f"{n} high vertices lie outside {cage_obj.name}",
                        f"grow {cage_obj.name}, or delete it for the automatic cage")
        elif explicit:  # only what lies outside: rays reach the inside anyway, and bake.miss names what they miss
            d = bakemaps.high_offsets(o, highs)
            n = int((d > ext).sum())
            if n:
                auto = bakemaps.auto_cage(o, highs, bakemaps.cage_quantile(ctx.a, uid))  # as the bake measures it
                yield F("bake.cage", "warn", name,
                        f"{n} high vertices farther than cage {ext} m outside the low (max {float(d.max()):.4f} m)",
                        f"cage={{'{name}': {auto}}}, or leave cage out", Action("bake", "cage", {name: auto}))


def flat_curved_share(o):
    """Area share of o (evaluated) on flat-shaded faces with at least two soft edges (SOFT_DEG): a curved surface
    drawn as facets. A flat face with one soft edge (a V-groove wall, a single bevel) is hard surface."""
    import bpy
    e = o.evaluated_get(bpy.context.evaluated_depsgraph_get())
    me = e.to_mesh()
    try:
        n = len(me.polygons)
        if not n:
            return 0.0
        smooth = np.empty(n, dtype=bool)
        me.polygons.foreach_get("use_smooth", smooth)
        if smooth.all():
            return 0.0
        nrm = np.empty(n * 3)
        me.polygons.foreach_get("normal", nrm)
        nrm = nrm.reshape(-1, 3)
        area = np.empty(n)
        me.polygons.foreach_get("area", area)
        tot = np.empty(n, dtype=np.int64)
        me.polygons.foreach_get("loop_total", tot)
        le = np.empty(len(me.loops), dtype=np.int64)
        me.loops.foreach_get("edge_index", le)
        face = np.repeat(np.arange(n), tot)
        order = np.argsort(le, kind="stable")
        le, face = le[order], face[order]
        pair = np.flatnonzero((le[1:] == le[:-1]) & ((np.r_[le[2:], -1] != le[1:]) & (np.r_[-1, le[:-2]] != le[1:])))
        f0, f1 = face[pair], face[pair + 1]  # edges with exactly two faces
        ang = np.degrees(np.arccos(np.clip((nrm[f0] * nrm[f1]).sum(-1), -1.0, 1.0)))
        soft = (ang > SOFT_DEG[0]) & (ang < SOFT_DEG[1])
        count = np.bincount(np.r_[f0[soft], f1[soft]], minlength=n)
        bad = ~smooth & (count >= 2)
        return float(area[bad].sum() / max(area.sum(), 1e-12))
    finally:
        e.to_mesh_clear()


@check("bake.high_flat", "bake", "plan")  # without a highpoly record there is no high to check
def _high_flat(ctx):
    seen = set()
    for uid in sorted(u for u, r in ctx.plan.get("parts", {}).items() if r.get("workflow") == "highlow"):
        for h in bakemaps.high_objects(ctx.a, uid):
            if h.name in seen:
                continue
            seen.add(h.name)
            share = flat_curved_share(h)
            if share >= FLAT_SHARE:
                yield F("bake.high_flat", "warn", h.name,
                        f"{share:.0%} of {h.name} is curvature drawn flat-shaded: its facets bake into the normal map",
                        f"shade {h.name} smooth (by angle); VibeBlend never changes an authored high")
