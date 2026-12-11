"""qa_view (spec 16): a small marked crop of the spot a finding names (crop), and the check sheet (Prüfbogen).

Finding ids come from the last vb.qa of the assets (asset['qa']['last']). Ways by prefix:
- bake.compare: the view of bake_compare with most of the island's counted pixels; the low shaded grey, counted
  pixels > 15 deg red, island border yellow
- bake.miss: UV space; the baked normal map, missed rays red, island border yellow
- uv.overlap / uv.margin: UV space; the two islands red and blue, overlap magenta
- bake.overlap: the map with its conflict mask red
- tex.seam: UV space; the textured base colour, seam samples yellow, jumps red
- tex.normal / pbr.albedo / pbr.metal: UV space; the textured map, offending texels of the set or material red
- anything else: a persp view of the objects the finding names (capture.view)
The crop is the box of the marked pixels plus 25 % (at least 32 px), squared and scaled (nearest) to size."""
import os
import re

import numpy as np

from .. import capture
from . import asset as _asset
from . import bakechecks, bakecompare, bakemaps, checks, ids, ledger, raster, uvchecks

SIZE = 256
RED, YELLOW, BLUE, MAGENTA = (1.0, 0.08, 0.08), (1.0, 0.9, 0.1), (0.15, 0.35, 1.0), (1.0, 0.1, 1.0)
UV_MAX = 1024  # UV-space pictures are rasterised at most this large per side


def _no(fid):
    return {"text": f"qa_view: no finding '{fid}' in the last qa (run vb.qa first)"}


def _holders(fid, target):
    L = ledger.current()
    want = _asset.resolve(target).uid if target else None
    return [uid for uid, rec in L.data["assets"].items()
            if (want is None or uid == want) and fid in (((rec.get("qa") or {}).get("last")) or {})]


def asset_of(uid):
    holder = ids.find(uid, "collections") or ids.find(uid)
    return _asset.resolve(holder) if holder is not None else None


def _part_uid(a, name):
    for p in a.parts:
        if p.name == name:
            return ids.uid(p)
    raise KeyError(f"part {name}")


def _border(m):
    """Pixels of mask m with a 4-neighbour outside m."""
    p = np.pad(m, 1, constant_values=False)
    inner = p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:]
    return m & ~inner


def _paint(img, m, colour):
    img[m] = colour


def _box(mark, h, w):
    """Square crop box (y0, y1, x0, x1, zoomed) around the marked pixels plus 25 %, at least 32 px, inside the image.
    Marks spread over more than a quarter of a large image (seam breaks across a 2048 px atlas): the window of an
    eighth of it, at least 64 px, that holds the most of them (zoomed True), so the 256 px crop still shows the spot."""
    if not mark.any():
        return 0, h, 0, w, False
    ys, xs = np.nonzero(mark)
    span = max(ys.max() - ys.min() + 1, xs.max() - xs.min() + 1)
    if span > max(h, w) / 4.0 and max(h, w) >= 512:
        side = min(max(64, max(h, w) // 8), h, w)
        sat = np.zeros((h + 1, w + 1), dtype=np.int64)
        sat[1:, 1:] = mark.astype(np.int64).cumsum(0).cumsum(1)
        step = max(1, side // 4)
        y0 = np.unique(np.r_[np.arange(0, h - side + 1, step), h - side])
        x0 = np.unique(np.r_[np.arange(0, w - side + 1, step), w - side])
        Y, X = np.meshgrid(y0, x0, indexing="ij")
        n = sat[Y + side, X + side] - sat[Y, X + side] - sat[Y + side, X] + sat[Y, X]
        i, j = np.unravel_index(int(np.argmax(n)), n.shape)
        return int(y0[i]), int(y0[i]) + side, int(x0[j]), int(x0[j]) + side, True
    cy, cx = (ys.min() + ys.max() + 1) / 2.0, (xs.min() + xs.max() + 1) / 2.0
    side = max(32.0, 1.25 * span)
    side = min(side, max(h, w))
    y0 = int(round(min(max(cy - side / 2, 0), max(h - side, 0))))
    x0 = int(round(min(max(cx - side / 2, 0), max(w - side, 0))))
    return y0, min(h, y0 + int(round(side))), x0, min(w, x0 + int(round(side))), False


def _emit(fid, img, mark, caption, size):
    """img (h, w, 3) top row first -> JPEG crop of size x size: {text, image, mime, path}."""
    h, w = img.shape[:2]
    y0, y1, x0, x1, zoomed = _box(mark, h, w)
    if zoomed:
        caption += " (the densest spot)"
    c = img[y0:y1, x0:x1]
    yi = np.minimum((np.arange(size) * c.shape[0] / size).astype(int), c.shape[0] - 1)
    xi = np.minimum((np.arange(size) * c.shape[1] / size).astype(int), c.shape[1] - 1)
    out = np.clip(c[yi][:, xi], 0.0, 1.0)
    rgba = np.concatenate([out[::-1], np.ones((size, size, 1))], axis=-1).astype(np.float32)
    path = os.path.join(capture._TMP, "qa_" + re.sub(r"[^A-Za-z0-9]+", "_", fid).strip("_")[:80] + ".jpg")
    capture._save_pixels(rgba.ravel(), size, size, path, 80)
    b64, mime, _n = capture._encode(path)
    return {"text": f"{caption} {size}x{size} ~{size * size // 750} img-tokens file:{path}", "image": b64,
            "mime": mime, "path": path}


# --- ways --------------------------------------------------------------------------------------------------------
def _compare(a, where):
    L = ledger.current()
    part, _s, k = where.partition("#")
    uid = _part_uid(a, part)
    data = (L.step(a.uid, "bake_compare") or {}).get("data") or {}
    isl = data["islands"][f"{uid}#{k}"]
    view = isl["view"]
    fr = bakecompare.load(L.store.path(data["files"][view]))
    pidx = data["parts"].index(uid)
    m = (fr["part"] == pidx) & (fr["isl"] == int(k))
    cm = bakecompare.counted(fr, {pidx}) & m
    good = cm & (fr["facing"].astype(np.float32) >= bakecompare.FACING_COUNT)
    img = np.repeat((fr["shade"].astype(np.float32) / 255.0)[..., None], 3, axis=-1)
    _paint(img, _border(m), YELLOW)
    _paint(img, (good if good.any() else cm) & (fr["angle"].astype(np.float32) > bakecompare.DEV_DEG), RED)
    ref = "high" if checks.QaCtx(a).workflow(uid) == "highlow" else "bevel shader"
    return img, m, f"qa_view {part}#{k}: {view} view, red = normal > {bakecompare.DEV_DEG:g}° off the {ref}"


def _normal_image(L, a, t):
    rec = L.step(a.uid, bakemaps.compose_key("normal", t)) or {}
    names = bakemaps.map_names(rec.get("files", {}))
    return raster.load(L.store.path(rec["files"][names[0]]))[..., :3] if names else None


def _miss(a, where):
    L = ledger.current()
    part, _s, k = where.partition("#")
    uid = _part_uid(a, part)
    ctx = checks.QaCtx(a)
    o = ctx.bake[uid]
    isl = uvchecks._islands(ctx, o)[0][int(k)]
    tile = bakechecks._tile(isl)
    rec = next(r for key, r in ctx.bake_recs.items()
               if key.startswith("bake/normal/") and key.split("/")[2].split(":")[-1] == uid)
    mask = raster.load(L.store.path(rec["files"][f"t{tile}.mask"]))[..., 0] > 0.5
    bad = mask & ~(raster.load(L.store.path(rec["files"][f"t{tile}.hit"]))[..., 0] > 0.5)
    h, w = mask.shape
    m = bakechecks._island_mask(isl, tile, w, h)
    t = ctx.plan.get("parts", {}).get(uid, {}).get("texset", "main")
    base = _normal_image(L, a, t) if tile == 0 else None
    img = base.copy() if base is not None and base.shape[:2] == (h, w) else np.full((h, w, 3), 0.3)
    _paint(img, _border(m), YELLOW)
    _paint(img, bad & m, RED)
    return img[::-1], m[::-1], f"qa_view {part}#{k}: UV, red = rays that found no high"


def _uv_pair(a, where):
    ctx = checks.QaCtx(a)
    names = where.split("/")
    isls = {i.name: i for _u, o in ctx.bakes() if o.data.uv_layers.active is not None
            for i in uvchecks._islands(ctx, o)[0]}
    pair = [isls[n] for n in names]
    t = ctx.plan.get("parts", {}).get(pair[0].obj.get("vb_part"), {}).get("texset", "main")
    res = (ctx.uv.get(t) or {}).get("res") or [512, 512]
    s = min(1.0, UV_MAX / max(res))
    w, h = max(1, int(res[0] * s)), max(1, int(res[1] * s))
    tile = bakechecks._tile(pair[0])
    ms = [bakechecks._island_mask(i, tile, w, h) for i in pair]
    img = np.full((h, w, 3), 0.12)
    _paint(img, ms[0], RED)
    if len(ms) > 1:
        _paint(img, ms[1], BLUE)
        _paint(img, ms[0] & ms[1], MAGENTA)
    mark = ms[0] | (ms[1] if len(ms) > 1 else False)
    return img[::-1], mark[::-1], f"qa_view {where}: UV, red/blue islands, magenta = overlap"


def _bake_overlap(a, where):
    L = ledger.current()
    m, _s, t = where.partition("@")
    rec = L.step(a.uid, bakemaps.compose_key(m, t or "main")) or {}
    files = rec.get("files", {})
    base = bakemaps.map_names(files)[0]
    img = raster.load(L.store.path(files[base]))[..., :3].copy()
    conf = sorted(n for n in files if n.startswith("conflict:"))
    cm = raster.load(L.store.path(files[conf[0]]))[..., 0] > 0.5 if conf else np.zeros(img.shape[:2], dtype=bool)
    _paint(img, cm, RED)
    return img[::-1], cm[::-1], f"qa_view {where}: map, red = parts with different values"


def _generic(a, fid, where, size):
    import bpy
    tok = re.split(r"[#/]", where)[0]
    plan = checks.QaCtx(a).plan
    if bpy.data.objects.get(tok) is not None:
        names = [tok]
    elif tok in plan.get("meshes", {}):
        names = [o.name for o in (ids.find(u) for u in plan["meshes"][tok].get("parts", [])) if o is not None]
    else:
        names = [o.name for o in a.generated() if o.name.endswith("_bake")] or [p.name for p in a.parts]
    r = capture.view("persp", size, "solid", None, 80, target=names)
    r["text"] = f"qa_view {fid}: " + r["text"]
    return r


# --- check sheet --------------------------------------------------------------------------------------------------
TILE = 300
DENSITY_BANDS = (0.85, 1.33)  # achieved / target: below blue, inside green, above red
HEAT_MAX_DEG = 30.0


def _tile_px(path, w, h):
    px, pw, ph = capture._load_pixels(path)
    a = np.asarray(px, dtype=np.float32).reshape(ph, pw, 4)[::-1, :, :3]
    return _fit(a, w, h)


def _fit(img, w, h):
    """Nearest-neighbour resize of img (top row first) to w x h."""
    yi = np.minimum((np.arange(h) * img.shape[0] / h).astype(int), img.shape[0] - 1)
    xi = np.minimum((np.arange(w) * img.shape[1] / w).astype(int), img.shape[1] - 1)
    return img[yi][:, xi]


def _meshes(a):
    """Merge meshes (without LOD levels) when merged, else the bake meshes, else the parts."""
    import bpy
    gen = list(a.generated())
    merged = [o for o in gen if o.type == "MESH" and o.name.startswith(_asset.EXPORT_PREFIXES) and o.name in bpy.data.objects
              and not o.get("vb_lod_of")]
    return merged or [o for o in gen if o.name.endswith("_bake")] or list(a.parts)


def _beauty(objs):
    path, _w, _h = capture._render_view("persp", TILE, TILE, "material", os.path.join(capture._TMP, "qa_beauty.jpg"),
                                        objs, only=True)
    return _tile_px(path, TILE, TILE)


def _wire(objs):
    """Solid render with the edges of camera-facing faces drawn black (same camera as capture's persp view)."""
    import math
    from mathutils import Matrix, Vector
    path, _w, _h = capture._render_view("persp", TILE, TILE, "solid", os.path.join(capture._TMP, "qa_wire.jpg"), objs,
                                        only=True)
    img = _tile_px(path, TILE, TILE).copy()
    sc = capture.bpy.context.scene
    pts = capture.bounds_points(sc, objs)
    d, up = capture._DIRS["persp"]
    c, dist = capture.fit_view(pts, d, up, math.radians(40), 1.0)
    inv = Matrix(capture._view_matrix(d, up, c, dist)).inverted()
    eye = Vector(c) + Vector(d) * dist
    f = 1.0 / math.tan(math.radians(20))
    for o in objs:
        if o.type != "MESH":
            continue
        me, mw = o.data, o.matrix_world
        co = [mw @ v.co for v in me.vertices]
        cam = [inv @ p for p in co]
        scr = [((f * q.x / max(-q.z, 1e-6) + 1) * TILE / 2, (1 - f * q.y / max(-q.z, 1e-6)) * TILE / 2) for q in cam]
        nm = mw.to_3x3().inverted().transposed()
        edges = set()
        for poly in me.polygons:
            if (nm @ poly.normal).dot(eye - mw @ poly.center) <= 0:
                continue
            vs = list(poly.vertices)
            edges.update(tuple(sorted((vs[i], vs[(i + 1) % len(vs)]))) for i in range(len(vs)))
        for i, j in edges:
            (x0, y0), (x1, y1) = scr[i], scr[j]
            n = int(max(abs(x1 - x0), abs(y1 - y0))) + 2
            xs = np.rint(np.linspace(x0, x1, n)).astype(int)
            ys = np.rint(np.linspace(y0, y1, n)).astype(int)
            ok = (xs >= 0) & (xs < TILE) & (ys >= 0) & (ys < TILE)
            img[ys[ok], xs[ok]] = 0.0
    return img


def _density(a):
    """UV atlas (main texture set) with islands coloured by achieved / target density; grey without a target."""
    ctx = checks.QaCtx(a)
    img = np.full((TILE, TILE, 3), 0.12)
    sets = uvchecks._texsets(ctx)
    if not sets:
        return img, None
    t = "main" if "main" in sets else sorted(sets)[0]
    rec = ctx.uv.get(t) or {}
    w, h = rec.get("res") or (TILE, TILE)
    target = rec.get("target") or ctx.texel
    ratios = []
    for o in sets[t]:
        for isl in uvchecks._islands(ctx, o)[0]:
            if isl.geo <= 1e-12 or bakechecks._tile(isl) != 0:
                continue
            m = bakechecks._island_mask(isl, 0, TILE, TILE)[::-1]
            if not target:
                img[m] = (0.6, 0.6, 0.6)
                continue
            r = (abs(isl.signed) * w * h / isl.geo) ** 0.5 / target
            ratios.append((isl.geo, r))
            img[m] = BLUE if r < DENSITY_BANDS[0] else ((0.15, 0.85, 0.2) if r <= DENSITY_BANDS[1] else RED)
    if not ratios:
        return img, None
    ratios.sort(key=lambda gr: gr[1])
    half, acc = sum(g for g, _r in ratios) / 2.0, 0.0
    for g, r in ratios:
        acc += g
        if acc >= half:
            return img, r
    return img, ratios[-1][1]


def _heat(v):
    """0..HEAT_MAX_DEG -> black, red, yellow."""
    x = np.clip(v / HEAT_MAX_DEG, 0.0, 1.0)
    return np.stack([np.clip(2 * x, 0, 1), np.clip(2 * x - 1, 0, 1), np.zeros_like(x)], axis=-1)


def _deviation(a):
    """Heat map of the view with the most deviating pixels (bake_compare), else the baked normal map; caption."""
    L = ledger.current()
    data = (L.step(a.uid, "bake_compare") or {}).get("data") or {}
    names = {ids.uid(p): p.name for p in a.parts}
    isl = data.get("islands") or {}
    if isl:
        by_view = {}
        for v in isl.values():
            by_view[v["view"]] = by_view.get(v["view"], 0) + v["dev"]
        view = max(sorted(by_view), key=lambda k: by_view[k])
        fr = bakecompare.load(L.store.path(data["files"][view]))
        img = np.repeat((fr["shade"].astype(np.float32) / 255.0 * 0.6)[..., None], 3, axis=-1)
        hot = fr["valid"] & (fr["isl"] >= 0)
        heat = _heat(fr["angle"].astype(np.float32))
        lift = hot & (fr["angle"].astype(np.float32) > 2.0)
        img[lift] = heat[lift]
        key, worst = max(isl.items(), key=lambda kv: (kv[1]["dev"] / max(1, kv[1]["px"]), kv[0]))
        part = names.get(key.split("#")[0], "?") + "#" + key.split("#")[1]
        return _fit(img, TILE, TILE), f"bake {view}: worst {part} {worst['dev'] / max(1, worst['px']):.0%} > 15°"
    for t in ("main",):
        n = _normal_image(L, a, t)
        if n is not None:
            return _fit(n[::-1], TILE, TILE), "bake: normal map (no render comparison)"
    return np.full((TILE, TILE, 3), 0.3), "no bake"


def sheet(target, size=2 * TILE):
    """Check sheet of an asset (spec 16): beauty | wireframe / UV density | bake deviation, 2 x 2 tiles of 300 px
    -> {text, image, mime, path}."""
    a = _asset.resolve(target)
    objs = _meshes(a)
    tl = _beauty(objs)
    tr = _wire(objs)
    bl, med = _density(a)
    br, dev = _deviation(a)
    img = np.concatenate([np.concatenate([tl, tr], axis=1), np.concatenate([bl, br], axis=1)], axis=0)
    dens = f"density median {med:.2f}x target" if med is not None else "density: no target"
    caption = f"check sheet {a.name}: beauty | wire / UV {dens} | {dev}"
    out = _emit(f"sheet_{a.name}", img, np.zeros(img.shape[:2], dtype=bool), caption, size)
    out["text"] += "\n" + look_line(tl) + "\n" + design_line(a)
    return out


LOOK_DARK, LOOK_BRIGHT = 0.08, 0.85   # median value of the asset's pixels under the sheet light
LOOK_FLAT = 0.10                      # p95 - p5 below this: parts and materials hard to tell apart
LOOK_CLIP = 0.05                      # share of the asset's pixels with a channel at 1


def look_line(img):
    """Exposure and readability of the asset on the beauty tile (spec 16 'Belichtung und Lesbarkeit'): the value
    range of the pixels that differ from the background (the corners), with hints when it reads dark, bright, flat
    or clipped. img: (h, w, 3) display values, top row first."""
    corners = np.array([img[0, 0], img[0, -1], img[-1, 0], img[-1, -1]])
    bg = np.median(corners, axis=0)
    mask = np.abs(img - bg).max(axis=2) > 0.03
    if mask.sum() < 50:
        return "look: the asset is not visible on the beauty tile"
    px = img[mask]
    lum = px @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    p5, p50, p95 = (float(v) for v in np.percentile(lum, (5, 50, 95)))
    clip = float((px.max(axis=1) >= 0.995).mean())
    hints = []
    if p50 < LOOK_DARK:
        hints.append("reads dark: lighter base colours, or the scene will lose it")
    elif p50 > LOOK_BRIGHT:
        hints.append("reads bright: darker base colours")
    if p95 - p5 < LOOK_FLAT:
        hints.append("flat values: parts and materials are hard to tell apart (vary value, not only hue)")
    if clip > LOOK_CLIP:
        hints.append(f"{clip * 100:.0f}% clipped")
    return (f"look: values {p5:.2f}-{p95:.2f} (median {p50:.2f}) under the sheet light"
            + (": " + "; ".join(hints) if hints else ", ok"))


DETAIL_SPREAD = 3.0          # a part's triangles per m^2 this far above or below the asset's median is named
FEATURE_DEG, SHARP_DEG = 20.0, 75.0   # edges that shape the form; of those, the ones left without a chamfer


def _part_geometry(o):
    """(triangles, area m^2, world bbox lo, hi, edge lengths, dihedral angles in degrees) of a mesh's two-face edges,
    in world space (area scaled by the transform's mean factor)."""
    A = checks.MeshArrays(o.data)
    M = np.array(o.matrix_world, dtype=np.float64)
    P = A.co @ M[:3, :3].T + M[:3, 3]
    pn = A.pn @ np.linalg.inv(M[:3, :3])  # rows: (M^-T n)^T
    pn /= np.maximum(np.linalg.norm(pn, axis=-1, keepdims=True), 1e-12)
    e2, i1, i2, _c = A.edge_faces()
    ang = checks.angle(pn[A.lp[i1]], pn[A.lp[i2]])
    el = np.linalg.norm(P[A.ev[e2, 0]] - P[A.ev[e2, 1]], axis=-1)
    area = float(A.pa.sum()) * abs(np.linalg.det(M[:3, :3])) ** (2.0 / 3.0)
    lo, hi = (P.min(0), P.max(0)) if len(P) else (np.zeros(3), np.zeros(3))
    return int((A.lt - 2).sum()), area, lo, hi, el, ang


def design_line(a):
    """Measurable hints for the design checklist (spec 16 'Gestaltung', worked through on the check sheet): size, the
    design camera's scale, parts whose triangles per m^2 lie DETAIL_SPREAD times above or below the asset's median
    (detail distribution), and the share of the form-giving edge length (dihedral > FEATURE_DEG) that stays sharp
    (> SHARP_DEG, no chamfer). Edges shorter than 2 px at the design camera are left out."""
    import bpy
    bpy.context.view_layer.update()  # matrix_world of objects moved since the last evaluation
    gen = [o for o in a.generated() if o.type == "MESH" and o.name.endswith("_bake") and o.name in bpy.data.objects]
    objs = gen or [o for o in a.parts if o.type == "MESH"]
    if not objs:
        return "design: no meshes"
    ppm = checks.QaCtx(a).ppm
    geo = {(o.name[:-len("_bake")] if o in gen else o.name): _part_geometry(o) for o in objs}
    lo = np.min([g[2] for g in geo.values()], axis=0)
    hi = np.max([g[3] for g in geo.values()], axis=0)
    out = [f"design: {' x '.join(f'{d:.2f}' for d in hi - lo)} m"
           + (f", 1 px = {1000.0 / ppm:.1f} mm at the design camera" if ppm else "")]
    dens = {n: g[0] / g[1] for n, g in geo.items() if g[1] > 1e-9}
    if len(dens) > 1:
        med = float(np.median(list(dens.values())))
        far = sorted(((d / med, n) for n, d in dens.items()
                      if d / med >= DETAIL_SPREAD or d / med <= 1 / DETAIL_SPREAD),
                     key=lambda x: -abs(np.log(x[0])))[:3]
        out.append("detail even (tris/m2 within 3x of the median)" if not far else
                   "detail tris/m2 vs median: " + ", ".join(f"{n} {r:.1f}x" for r, n in far))
    el = np.concatenate([g[4] for g in geo.values()])
    ang = np.concatenate([g[5] for g in geo.values()])
    seen = el >= 2.0 / ppm if ppm else np.ones(len(el), bool)
    feat = float(el[seen & (ang > FEATURE_DEG)].sum())
    if feat > 0:
        out.append(f"sharp edges without chamfer {el[seen & (ang > SHARP_DEG)].sum() / feat:.0%} of the form edges")
    return "; ".join(out) + " (design checklist: game-assets.md)"


def _tex(a, where):
    from . import texchecks
    return texchecks.data(checks.QaCtx(a))


def _tex_seam(a, where):
    from . import texchecks
    for d in _tex(a, where).values():
        o = next((o for o in d["objs"] if o.get("vb_part") == _part_uid(a, where)), None)
        if o is None:
            continue
        img = d["maps"]["BaseColor"][..., :3].copy()
        h, w = img.shape[0], d["tw"]  # UDIM: the tiles side by side, w one tile's
        sm = texchecks.seams(o, d["maps"], w, h, (d.get("fibre") or {}).get(o.name))
        _r, _s, _ri, brk = texchecks.breaks(sm)
        nj = texchecks.jumps(sm)
        jump = brk[:, None] | nj
        px = np.clip((sm["uv"] * (w, h)).astype(np.int64), 0, (img.shape[1] - 1, h - 1))
        ok, bad = np.zeros(img.shape[:2], dtype=bool), np.zeros(img.shape[:2], dtype=bool)
        ok[px[..., 1][~jump], px[..., 0][~jump]] = True
        bad[px[..., 1][jump], px[..., 0][jump]] = True
        bad = bad | _border(~bad)  # one pixel wider
        _paint(img, ok & ~bad, YELLOW)
        _paint(img, bad, RED)
        return img[::-1], bad[::-1], f"qa_view {where}: base colour, seams yellow, red = the pattern breaks there"
    raise KeyError(where)


def _tex_map(fid):
    def way(a, where):
        from . import texchecks
        for t, d in _tex(a, where).items():
            mp = d["maps"]
            if fid == "tex.normal":
                if t != where:
                    continue
                bad = texchecks.normal_bad(mp["Normal"], d["mask"])[0]
                img, what = mp["Normal"][..., :3].copy(), "normal map, red = into the surface or along it"
            else:
                if where not in d["keys"]:
                    continue
                m = d["mat"] == d["keys"].index(where)
                met = mp["Metallic"][..., 0]
                if fid == "pbr.metal":
                    bad = m & (met > texchecks.MIXED[0]) & (met < texchecks.MIXED[1])
                    img, what = mp["Metallic"][..., :3].copy(), "metallic, red = between metal and not"
                else:
                    lum = mp["BaseColor"][..., :3].mean(-1) * 255.0
                    metal = met > 0.5
                    bad = m & np.where(metal, lum < texchecks.METAL_LO,
                                       (lum < texchecks.ALBEDO_LO) | (lum > texchecks.ALBEDO_HI))
                    img, what = mp["BaseColor"][..., :3].copy(), "base colour, red = outside the PBR range"
            _paint(img, bad, RED)
            return img[::-1], bad[::-1], f"qa_view {where}: {what}"
        raise KeyError(where)
    return way


def _look_map(fid):
    """The map a realism finding judges, at the working resolution, with what it compared marked: the edge band
    (edges), the occluded texels (cavity), the sharp edges' 1-2 px band (sharp), the whole material (gloss, colour)."""
    def way(a, where):
        from . import lookchecks as lk
        ctx = checks.QaCtx(a)
        for d in lk.data(ctx).values():
            if where not in d["keys"]:
                continue
            m = d["mat"] == d["keys"].index(where)
            px = 1.0 / float(ctx.ppm or 1024.0)
            tm = float(np.median(d["step"][m])) if m.any() else px
            mp = d["maps"]
            img = (mp["Roughness"] if fid == "look.gloss" else mp["Normal"] if fid == "look.sharp"
                   else mp["BaseColor"])[..., :3].copy()
            if fid == "look.edges":
                mark = m & (d["dist"] >= 0.5 * px) & (d["dist"] < max(2.0 * px, 1.5 * tm))
                what = "base colour, red = 0.5-2 px off the edges (the wear band)"
            elif fid == "look.cavity":
                mark = m & (d["ao"] < 0.7) if d["ao"] is not None else m
                what = "base colour, red = cavities (AO under 0.7)"
            elif fid == "look.sharp":
                mark = m & (d["sharp"] < max(2.0 * px, 2.0 * tm))
                what = "normal map, red = 2 px along the sharp edges"
            else:
                mark = _border(m)
                what = ("roughness" if fid == "look.gloss" else "base colour") + ", red = the material's outline"
            _paint(img, mark, RED)
            return img[::-1], mark[::-1], f"qa_view {where}: {what}"
        raise KeyError(where)
    return way


WAYS = {"bake.compare": _compare, "bake.miss": _miss, "uv.overlap": _uv_pair, "uv.margin": _uv_pair,
        "bake.overlap": _bake_overlap, "tex.seam": _tex_seam, "tex.normal": _tex_map("tex.normal"),
        "pbr.albedo": _tex_map("pbr.albedo"), "pbr.metal": _tex_map("pbr.metal"),
        **{f"look.{n}": _look_map(f"look.{n}") for n in ("gloss", "color", "edges", "cavity", "sharp")}}


def crop(fid, target=None, size=SIZE):
    """Marked crop of the spot finding `fid` names -> {text, image, mime, path}; one text line when the id is
    unknown, already fixed, or found in several assets."""
    found = [(u, asset_of(u)) for u in _holders(fid, target)]
    found = [(u, a) for u, a in found if a is not None]  # ledger entries of deleted assets stay behind
    if not found:
        return _no(fid)
    if len(found) > 1:
        names = ", ".join(sorted(a.name for _u, a in found))
        return {"text": f"qa_view: '{fid}' in several assets: {names} (pass target=)"}
    a = found[0][1]
    name, _s, where = fid.partition(":")
    fn = WAYS.get(name)
    if fn is None:
        return _generic(a, fid, where, size)
    try:
        img, mark, caption = fn(a, where)
    except (KeyError, IndexError, ValueError, StopIteration, TypeError) as e:
        return {"text": f"qa_view {fid}: nothing to show ({type(e).__name__}: {e})"}
    return _emit(fid, img, mark, caption, size)
