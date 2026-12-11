"""Paint layers (spec 11): hand-made images (PNG with alpha) on a map of a texture set, each bound to the UV layout
version (uv_layout_hash) it was painted on, with a snapshot of that layout (per bake mesh its corner UVs and shape
digest) so it can move to a new one.

merge lays the layers over the game textures in order: BaseColor and ORM alpha over, Normal blended towards the RNM
of base and layer by alpha. A new UV layout under paint layers is a conflict; vb.unwrap(target, paint='transfer')
maps every layer through the mesh surface onto the new layout (transfer()): each new texel finds its triangle and
barycentric weights, the same point in the old layout and the old colour there. Normal layers turn their xy with the
triangle's UV rotation (mirrored islands mirror). Checked before release: same shape (freeze unchanged), every
painted texel of the old layer reaches the new layout, no stacked islands in the new layout that would merge
differently painted surfaces. The new layers are released with the UVs; vb.rollback restores both.

UDIM: a layer lies on one tile (tile k = UDIM 1001 + k, its image covers u in [k, k+1]). transfer() follows the painted
triangles to their tiles in the new layout: one layer per tile they land on."""
import os
import tempfile
from collections import namedtuple

import numpy as np

from . import facets, ledger

Layer = namedtuple("Layer", "name file map texset uv res snap tile", defaults=(None, 0))
MAPS = ("BaseColor", "Normal", "ORM")
UV = "UVMap"


def _objects(asset, texset):
    """Bake meshes of texset (plan order: by name)."""
    plan = (ledger.current().step(asset.uid, "plan") or {}).get("data") or {}
    parts = {u for u, p in plan.get("parts", {}).items() if p.get("texset", "main") == texset}
    return sorted((o for o in asset.generated() if o.get("vb_part") in parts and o.name.endswith("_bake")),
                  key=lambda o: o.name)


def corner_uvs(me):
    """(n, 3, 2) float64 UVs of the loop triangles of mesh me."""
    me.calc_loop_triangles()
    n = len(me.loop_triangles)
    loops = np.empty(n * 3, dtype=np.int32)
    me.loop_triangles.foreach_get("loops", loops)
    uv = np.empty(len(me.loops) * 2, dtype=np.float32)
    me.uv_layers[UV].data.foreach_get("uv", uv)
    return uv.reshape(-1, 2)[loops].reshape(n, 3, 2).astype(np.float64)


def snapshot(objs):
    """Store the layout of objs (corner UVs and shape digest per bake mesh); -> store hash."""
    L = ledger.current()
    arrays = {"names": np.array([o.name for o in objs]),
              "shapes": np.array([facets.geometry(o.data, seams=False) for o in objs])}
    for i, o in enumerate(objs):
        arrays[f"uv{i}"] = corner_uvs(o.data).astype(np.float32)
    fd, tmp = tempfile.mkstemp(suffix=".npz")
    os.close(fd)
    try:
        with open(tmp, "wb") as fh:
            np.savez_compressed(fh, **arrays)
        return L.store.put_file(tmp, ".npz")
    finally:
        os.remove(tmp)


def add_layer(asset, texset, map, path, uv_layout_hash, res, snap=None, tile=0):
    """Register an image file (copied into the store) as a paint layer of map on texset (UDIM tile 1001 + tile), bound
    to a UV layout; the layout's snapshot is taken from the current bake meshes unless given."""
    L = ledger.current()
    h = L.store.put_file(path)
    if snap is None:
        objs = _objects(asset, texset)
        snap = snapshot(objs) if objs and all(o.data.uv_layers.get(UV) for o in objs) else None
    name = os.path.splitext(os.path.basename(path))[0]
    rec = L.asset(asset.uid).setdefault("paint", {}).setdefault(texset, [])
    rec[:] = [r for r in rec if r["name"] != name]
    rec.append(dict({"name": name, "file": h, "map": map, "uv": uv_layout_hash, "res": res, "snap": snap},
                    **({"tile": int(tile)} if tile else {})))
    L.save()
    return Layer(name, h, map, texset, uv_layout_hash, res, snap, int(tile))


def width(res):
    """A layer's resolution (stored as the width, or [w, h] after a transfer) as its width."""
    return int(res[0] if isinstance(res, (list, tuple)) else res)


def layers(asset, texset):
    recs = ledger.current().asset(asset.uid).get("paint", {}).get(texset, [])
    return [Layer(r["name"], r["file"], r["map"], texset, r["uv"], r["res"], r.get("snap"), int(r.get("tile") or 0))
            for r in recs]


# --- pixels (numpy) -------------------------------------------------------------------------------------------------
def _unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)


def _rnm(base, detail):
    t = base + np.array([0.0, 0.0, 1.0], dtype=base.dtype)
    u = detail * np.array([-1.0, -1.0, 1.0], dtype=base.dtype)
    return _unit(t * (t * u).sum(-1, keepdims=True) / np.maximum(t[..., 2:3], 1e-9) - u)


def resize(img, h, w):
    """Bilinear resize (h, w, c) with alpha premultiplied (no dark fringes)."""
    if img.shape[:2] == (h, w):
        return img
    ys = (np.arange(h) + 0.5) * img.shape[0] / h - 0.5
    xs = (np.arange(w) + 0.5) * img.shape[1] / w - 0.5
    gy, gx = np.meshgrid(ys, xs, indexing="ij")
    return sample(img, gx, gy)


def sample(img, x, y):
    """Bilinear sample of img (h, w, 4) at pixel coordinates x, y (pixel centres at integers), alpha premultiplied;
    outside the image: transparent."""
    h, w = img.shape[:2]
    pre = img.astype(np.float64).copy()
    pre[..., :3] *= pre[..., 3:4]
    x0, y0 = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    fx, fy = (x - x0)[..., None], (y - y0)[..., None]
    out = np.zeros(x.shape + (4,))
    for dy, wy in ((0, 1.0 - fy), (1, fy)):
        for dx, wx in ((0, 1.0 - fx), (1, fx)):
            xi, yi = x0 + dx, y0 + dy
            ok = (xi >= 0) & (xi < w) & (yi >= 0) & (yi < h)
            v = pre[np.clip(yi, 0, h - 1), np.clip(xi, 0, w - 1)]
            out += np.where(ok[..., None], v, 0.0) * wx * wy
    a = out[..., 3:4]
    out[..., :3] = np.where(a > 1e-6, out[..., :3] / np.maximum(a, 1e-6), 0.0)
    return out.astype(np.float32)


def composite(base, layer, map):
    """base (h, w, 4) as loaded, layer (h, w, 4) the same size -> base with the layer on top: BaseColor and ORM alpha
    over (in the file's encoding); Normal: towards the RNM of base and layer by alpha, renormalised."""
    a = np.clip(layer[..., 3:4], 0.0, 1.0)
    out = base.copy()
    if map == "Normal":
        b = _unit(base[..., :3].astype(np.float64) * 2.0 - 1.0)
        d = _unit(layer[..., :3].astype(np.float64) * 2.0 - 1.0)
        n = _unit(b * (1.0 - a) + _rnm(b, d) * a)
        out[..., :3] = n * 0.5 + 0.5
    else:
        out[..., :3] = base[..., :3] * (1.0 - a) + layer[..., :3] * a
    return out


def _rotations(old, new):
    """Per triangle the rotation (or reflection) part of the UV map old -> new: (n, 2, 2) and the new UV area."""
    eo = np.stack([old[:, 1] - old[:, 0], old[:, 2] - old[:, 0]], -1)   # columns: edge vectors
    en = np.stack([new[:, 1] - new[:, 0], new[:, 2] - new[:, 0]], -1)
    det_o = np.linalg.det(eo)
    ok = np.abs(det_o) > 1e-14
    inv = np.zeros_like(eo)
    inv[ok] = np.linalg.inv(eo[ok])
    J = en @ inv
    U, _s, Vt = np.linalg.svd(J)
    return U @ Vt, np.abs(np.linalg.det(en)) * 0.5


def transfer(img, map, old, new, res, margin, texgen, dilate, tile=0, tiles=1):
    """Move a layer (h, w, 4) on UDIM tile `tile` of the layout old (n, 3, 2) onto new (n, 3, 2, `tiles` tiles),
    triangle by triangle, at res (w, h) per tile. -> ({new tile: image}, None) or (None, reason): painted texels without
    a place in the new layout, or new texels where stacked triangles would show differently painted surfaces."""
    ho, wo = img.shape[:2]
    w, h = res
    old = old - np.array([float(tile), 0.0])
    rot, area = _rotations(old, new)
    tri_o, bary_o = texgen.rasterize(old, wo, ho)
    painted = (img[..., 3] > 1.0 / 255.0) & (tri_o >= 0)
    of_tri = np.clip(np.floor(new[:, :, 0].mean(1)).astype(np.int64), 0, max(tiles - 1, 0))  # the tile of each
    dest = [min(tile, tiles - 1)]
    if painted.any():
        k = tri_o[painted]
        b = bary_o[painted]
        nuv = (b[:, :, None] * new[k]).sum(1)
        lost = ((area[k] < 1e-12) | (nuv[:, 0] < -1e-6) | (nuv[:, 0] > tiles + 1e-6) | (nuv[:, 1] < -1e-6)
                | (nuv[:, 1] > 1.0 + 1e-6))
        if lost.any():
            return None, f"{int(lost.sum())} painted texels have no place in the new layout"
        dest = sorted({int(x) for x in of_tri[np.unique(k)]})
    out = {}
    for kd in dest:
        nk = new - np.array([float(kd), 0.0])
        tri, bary = texgen.rasterize(nk, w, h)
        tri = np.where((tri >= 0) & (of_tri[np.maximum(tri, 0)] == kd), tri, -1)
        img_k, why = _fill(img, map, old, nk, rot, tri, bary, texgen, w, h, wo, ho)
        if why is not None:
            return None, why
        out[kd] = dilate(img_k[0], img_k[1], margin)
    return out, None


def _fill(img, map, old, new, rot, tri, bary, texgen, w, h, wo, ho):
    """The new tile's texels from the old layer: ((image, mask), None) or (None, reason) for stacked triangles."""
    last, bary_l = texgen.rasterize(new[::-1], w, h)
    last = np.where(last >= 0, len(new) - 1 - last, -1)

    def fetch(t, bb):
        sel = t >= 0
        ouv = (bb[sel][:, :, None] * old[t[sel]]).sum(1)
        v = sample(img, ouv[:, 0] * wo - 0.5, ouv[:, 1] * ho - 0.5)
        if map == "Normal":
            n = v[:, :3].astype(np.float64) * 2.0 - 1.0
            xy = np.einsum("kij,kj->ki", rot[t[sel]], n[:, :2])
            v[:, :3] = (_unit(np.concatenate([xy, n[:, 2:3]], -1)) * 0.5 + 0.5).astype(np.float32)
        out = np.zeros(t.shape + (4,), np.float32)
        out[sel] = v
        return out, sel
    out, mask = fetch(tri, bary)
    both = mask & (last >= 0) & (last != tri)
    if both.any():
        alt, _m = fetch(np.where(both, last, -1), bary_l)  # the corners keep their order: weights apply as they are
        diff = np.abs(alt - out).max(-1) > 2.0 / 255.0
        paint = (alt[..., 3] > 1.0 / 255.0) | (out[..., 3] > 1.0 / 255.0)
        clash = both & diff & paint
        if clash.any():
            return None, (f"ambiguous: {int(clash.sum())} texels of the new layout cover differently painted "
                          "surfaces (stacked islands)")
    return (out, mask), None


# --- painting straight into the merged maps -------------------------------------------------------------------------
EDITS = "paint_edits"  # ledger: asset[EDITS][image name] = [{file, base, texset, map, uv[, tile]}] (oldest first)
EDIT_TOL = 2e-4        # a texel counts as painted beyond this (8 bit: any step; 16 bit: above the round trip)


def merged(asset):
    """[(texset, map, image name, stored hash or [tile hashes])] of the maps merge made that paint layers cover."""
    from . import texset as ts
    L = ledger.current()
    files = (L.step(asset.uid, "merge") or {}).get("files") or {}
    tsets = ((L.step(asset.uid, "plan") or {}).get("data") or {}).get("texsets", {})
    return [(t, m, ts.image_name(asset, t, m), files[ts.image_name(asset, t, m)])
            for t in tsets for m in MAPS if ts.image_name(asset, t, m) in files]


def _tile_paths(img, n):
    """The files of a tiled image's n tiles (1001 + k)."""
    import bpy
    p = bpy.path.abspath(img.filepath)
    return [p.replace("<UDIM>", str(1001 + k)) for k in range(n)]


def touched(img, h):
    """img (a merged map stored as h, or a list of UDIM tile hashes) was painted: unsaved pixels, or its file (a
    tile's file) is not the stored one any more (saved over or saved elsewhere)."""
    import bpy
    if img.is_dirty:
        return True
    if isinstance(h, list):
        return any(not os.path.isfile(p) or facets.file(p) != hk for p, hk in zip(_tile_paths(img, len(h)), h))
    p = bpy.path.abspath(img.filepath)
    return not os.path.isfile(p) or facets.file(p) != h


def painted(asset):
    """Names of the merged maps painted by hand (no pixel comparison: cheap enough for the status)."""
    import bpy
    out = []
    for _t, _m, name, h in merged(asset):
        img = bpy.data.images.get(name)
        if img is not None and touched(img, h):
            out.append(name)
    return out


def _pixels(img):
    """img's pixels (h, w, 4) in its file's encoding (a float buffer of an sRGB image is linear in memory)."""
    from . import raster
    w, h = img.size
    px = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(px)
    px = px.reshape(h, w, 4)
    if img.is_float and img.colorspace_settings.name == "sRGB":
        px[..., :3] = raster.to_srgb(px[..., :3])
    return px


def _tiles_now(img, n, tmpd):
    """The pixels of a tiled image's n tiles as files: unsaved strokes are written to tmpd (Python reads the first
    tile only; Image.save to another path writes every tile and keeps the image's path), else the tiles' files."""
    if not img.is_dirty:
        return _tile_paths(img, n)
    px = np.empty(len(img.pixels), np.float32)
    img.pixels.foreach_get(px)
    img.save(filepath=os.path.join(tmpd, f"{img.name}.<UDIM>.png"))
    img.pixels.foreach_set(px)  # the save marked the image clean: unsaved it stays, the status keeps seeing it
    return [os.path.join(tmpd, f"{img.name}.{1001 + k}.png") for k in range(n)]


def _keep(L, asset, name, f, base, t, m, uv, tile=0):
    """Record backup f of image name (tile) painted on stored original base; -> False if it is recorded already."""
    recs = L.asset(asset.uid).setdefault(EDITS, {}).setdefault(name, [])
    if any(r["file"] == f for r in recs):
        return False
    last = next((r for r in recs if r["base"] == base and int(r.get("tile") or 0) == tile), None)
    if last is not None:  # painted further on the same original: the newer pixels hold the older strokes
        last["file"] = f
    else:
        recs.append(dict({"file": f, "base": base, "texset": t, "map": m, "uv": uv},
                         **({"tile": tile} if tile else {})))
    return True


def backup(asset):
    """Store the pixels of every merged map painted by hand (one file per map, UDIM tile and stored original): they
    outlive an unsaved image, a forced merge and an undo until adopt() makes them layers. A stored original that was
    saved over (the store is content-addressed) leaves the store: the next merge writes it again. A UDIM image's
    tiles are copies outside the store: each tile whose pixels changed is kept. -> names backed up now."""
    import bpy
    from . import raster
    L = ledger.current()
    uvs = ((L.step(asset.uid, "unwrap") or {}).get("data") or {}).get("uv", {})
    out = []
    tmpd = tempfile.mkdtemp(prefix="vb_paint_tiles_")
    try:
        for t, m, name, h in merged(asset):
            img = bpy.data.images.get(name)
            if img is None or not touched(img, h):
                continue
            uv = (uvs.get(t) or {}).get("hash")
            if isinstance(h, list):
                kept = False
                for k, p in enumerate(_tiles_now(img, len(h), tmpd)):
                    if not os.path.isfile(p) or facets.file(p) == h[k]:
                        continue
                    bp = L.store.path(h[k])
                    if bp is not None and edit_layer(raster.load(bp), raster.load(p), m)[1] == 0:
                        continue  # written again unchanged (Image > Save writes every tile)
                    kept = _keep(L, asset, name, L.store.put_file(p), h[k] if bp else None, t, m, uv, k) or kept
                if kept:
                    out.append(name)
                continue
            fd, tmp = tempfile.mkstemp(suffix=".png")
            os.close(fd)
            try:
                raster.save(tmp, _pixels(img), bits=16 if img.is_float else 8)
                f = L.store.put_file(tmp)
            finally:
                os.remove(tmp)
            base = h
            p = L.store.path(h)
            if p is not None and facets.file(p) != h:  # Image > Save wrote into the store: the original is gone
                L.store.discard(h)
                base = None
            if _keep(L, asset, name, f, base, t, m, uv):
                out.append(name)
    finally:
        import shutil
        shutil.rmtree(tmpd, ignore_errors=True)
    if out:
        L.save()
    return out


def backups(asset):
    return {n: list(r) for n, r in (ledger.current().asset(asset.uid).get(EDITS) or {}).items() if r}


def edit_layer(base, edit, map):
    """The layer that composite() lays over base to give edit: alpha 1 on the texels whose colour changed, 0 elsewhere;
    BaseColor/ORM: the painted colour; Normal: the detail whose RNM blend with base is the painted normal (the
    inverse rotation). Without base (saved over) the whole map. -> (layer, texels painted)."""
    lay = np.zeros(edit.shape[:2] + (4,), np.float32)
    if base is None or base.shape != edit.shape:
        mask = np.ones(edit.shape[:2], bool)
    else:
        mask = (np.abs(edit[..., :3] - base[..., :3]) > EDIT_TOL).any(-1)
    if map == "Normal" and base is not None and base.shape == edit.shape:
        b = _unit(base[..., :3].astype(np.float64) * 2.0 - 1.0)
        n = _unit(edit[..., :3].astype(np.float64) * 2.0 - 1.0)
        lay[..., :3] = _rnm(b * np.array([-1.0, -1.0, 1.0]), n) * 0.5 + 0.5
    else:
        lay[..., :3] = edit[..., :3]
    lay[..., 3] = mask
    lay[~mask] = 0.0
    return lay, int(mask.sum())


def adopt_edits(asset):
    """Turn the painting in the merged maps (backed up first) into paint layers on top, bound to the UV layout it was
    painted on; the painted images go back to their stored originals and the backups are dropped: the next merge
    lays the layers over the same base and gives the painted maps again. -> (made: [(image, layer, texels)], notes)."""
    import bpy
    from . import raster
    backup(asset)
    L = ledger.current()
    rec = L.asset(asset.uid)
    uvs = ((L.step(asset.uid, "unwrap") or {}).get("data") or {}).get("uv", {})
    made, notes = [], []
    tmpd = tempfile.mkdtemp(prefix="vb_paint_edit_")
    try:
        for name, recs in sorted(backups(asset).items()):
            for r in recs:
                edit = raster.load(L.store.path(r["file"]))
                bp = L.store.path(r["base"]) if r.get("base") else None
                lay, n = edit_layer(raster.load(bp) if bp else None, edit, r["map"])
                if n == 0:
                    continue
                if bp is None:
                    notes.append(f"{name}: its stored original was saved over: the layer is the whole map")
                k = 1 + max([int(l.name[len(name) + 5:]) for l in layers(asset, r["texset"])
                             if l.name.startswith(name + "_edit") and l.name[len(name) + 5:].isdigit()] or [0])
                if r["uv"] != (uvs.get(r["texset"]) or {}).get("hash"):
                    notes.append(f"{name}: painted on an earlier UV layout: merge leaves the layer out")
                path = raster.save(os.path.join(tmpd, f"{name}_edit{k}.png"), lay, bits=16 if r["map"] == "Normal"
                                   else 8)
                lay_rec = add_layer(asset, r["texset"], r["map"], path, r["uv"], edit.shape[1],
                                    tile=int(r.get("tile") or 0))
                made.append((name, lay_rec.name, n))
    finally:
        import shutil
        shutil.rmtree(tmpd, ignore_errors=True)
    rec.pop(EDITS, None)
    L.save()
    for _t, _m, name, h in merged(asset):
        img = bpy.data.images.get(name)
        if img is None or not touched(img, h):
            continue
        if isinstance(h, list):  # the tiles' copies back to the stored originals
            from . import txn
            txn.restore_tiles(L.store, _tile_paths(img, len(h)), h)
            img.reload()
        elif L.store.path(h) is not None:
            img.filepath = L.store.path(h)
            img.reload()
    return made, notes
