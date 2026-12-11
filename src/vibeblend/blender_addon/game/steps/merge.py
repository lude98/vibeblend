"""merge: the export meshes of the plan with the game material.

Each SM_<...> joins its parts' bake meshes WITHOUT welding: positions, loops (so the stored triangulation) and UVs
are copied with numpy, the corner normals are set as custom normals, so all of them stay exact. The data lives in
pivot space: pivot 'origin' = the first part's origin, otherwise the named empty's world matrix (location and
rotation only); the object sits at the pivot. One material slot per texture set with M_<Asset>_<texset>. Each map
comes from the first source that has it: authored (by hand), textured (the texture step, with materials), baked;
the ORM packs the baked AO with roughness/metallic from the authored ORM, the texture step, the bake or constants.
Opacity (authored, else the texture step's) is packed into the BaseColor's alpha for a see-through set (an opaque
set drops any alpha; data scales[set]['alpha'] = [mode, cutoff]).
Emissive and Height come authored or from the texture step only (with their scales: emission strength, height_m;
authored ones: strength 1, no height_m)."""
import json
import os
import shutil
import tempfile

import numpy as np

import bpy

from .. import facets, ids, lightmap, paint, step, texset, txn
from ..step import Finding
from . import fmt_count
from .pivot import matrix as pivot_matrix


def _get(coll, attr, n, dtype, width):
    a = np.empty(n * width, dtype=dtype)
    coll.foreach_get(attr, a)
    return a.reshape(-1, width) if width > 1 else a


def join(parts, pivot):
    """parts: [(mesh, matrix_world, material_slot)] -> new mesh in pivot space; nothing is welded."""
    inv = pivot.inverted()
    cos, vis, starts, uvs, nrms, mats = [], [], [], [], [], []
    vo = lo = 0
    for me, mw, slot in parts:
        t = np.array(inv @ mw, dtype=np.float64)
        rot = t[:3, :3]
        nv, nl, npoly = len(me.vertices), len(me.loops), len(me.polygons)
        cos.append(_get(me.vertices, "co", nv, np.float64, 3) @ rot.T + t[:3, 3])
        vis.append(_get(me.loops, "vertex_index", nl, np.int32, 1) + vo)
        starts.append(_get(me.polygons, "loop_start", npoly, np.int32, 1) + lo)
        uvs.append(_get(me.uv_layers["UVMap"].data, "uv", nl, np.float32, 2))
        nrms.append(_get(me.corner_normals, "vector", nl, np.float64, 3) @ rot.T)  # rigid: stays unit length
        mats.append(np.full(npoly, slot, dtype=np.int32))
        vo += nv
        lo += nl
    out = bpy.data.meshes.new("~vbtmp~merge")
    out.vertices.add(vo)
    out.loops.add(lo)
    out.polygons.add(sum(len(s) for s in starts))
    out.vertices.foreach_set("co", np.concatenate(cos).astype(np.float32).ravel())
    out.loops.foreach_set("vertex_index", np.concatenate(vis))
    out.polygons.foreach_set("loop_start", np.concatenate(starts))
    out.polygons.foreach_set("material_index", np.concatenate(mats))
    out.update(calc_edges=True)
    out.uv_layers.new(name="UVMap").data.foreach_set("uv", np.concatenate(uvs).ravel())
    out.polygons.foreach_set("use_smooth", np.ones(len(out.polygons), dtype=bool))
    out.normals_split_custom_set(np.concatenate(nrms).tolist())
    return out




def _rounded(mat):
    return [round(v, 5) + 0.0 for row in mat for v in row]


def placement(a, plan):
    """Per export mesh: the pivot and each bake mesh relative to it (join() bakes exactly this into the vertices;
    freeze's digest leaves placement out on purpose)."""
    bake = {o["vb_part"]: o for o in a.generated() if o.get("vb_part") and o.name.endswith("_bake")}
    out = []
    for m, rec in sorted(plan.get("meshes", {}).items()):
        piv = pivot_matrix(a, m)
        if piv is None:
            out.append(m + ":no pivot")
            continue
        inv = piv.inverted()
        rel = [_rounded(inv @ bake[u].matrix_world) if u in bake else u + ":missing" for u in rec["parts"]]
        out.append(json.dumps([m, _rounded(piv), rel]))
    return out


@step.register
class Merge(step.Step):
    name = "merge"
    version = 2   # 2: lightmap UV2
    params = {"lightmap": False}
    pipeline = True
    order = 80
    after = ("plan", "pivot", "freeze", "unwrap", "bake")
    creates = True

    def requires(self, a):
        from .texture import Texture
        return self.after + (("texture",) if Texture().applies(a) else ())

    def input_key(self, ctx):
        plan = (ctx.upstream("plan") or {}).get("data", {})
        auth = {t: texset.authored(ctx.asset, t) for t in plan.get("texsets", {})}
        layers = {t: [list(l) for l in paint.layers(ctx.asset, t)] for t in plan.get("texsets", {})}
        return facets.combine(step.default_input_key(ctx), json.dumps(auth, sort_keys=True),
                              json.dumps(layers, sort_keys=True), *placement(ctx.asset, plan))

    @staticmethod
    def _baked(ctx, t, m, tiles=1):
        """Store path of baked map m (bakemaps name) of texture set t, with UDIM tiles the list of the tiles' paths;
        None when it (or a tile) is missing."""
        from .. import bakemaps
        from .bake import tile_image
        a, L = ctx.asset, ctx.ledger
        rec = L.step(a.uid, bakemaps.compose_key(m, t)) or {}
        if rec.get("state") != "done":
            return None
        base = texset.image_name(a, t, bakemaps.MAPS[m].image)
        hs = [rec.get("files", {}).get(tile_image(base, k, tiles)) for k in range(tiles)]
        if not all(hs):
            return None
        paths = [L.store.path(h) for h in hs]
        return paths[0] if tiles == 1 else paths

    def _textures(self, ctx, plan, tmpd):
        """Game textures per texture set: Normal and BaseColor authored, else textured, else baked (else none); ORM
        with R from the baked AO (else 1) and G/B from the authored ORM, else the textured, else the baked
        roughness/metallic, else constants. An authored ORM without baked AO is used as it is. With UDIM tiles every
        map is one tiled image (tile 1001 + k from tile k of its sources); authored maps (one file) are left out,
        paint layers go on their own tile."""
        from .texture import scales, textured
        a, L = ctx.asset, ctx.ledger
        uvdata = ctx.upstream("unwrap")["data"]["uv"]
        tex, scl = textured(a), scales(a)
        ctx.data["scales"] = {}
        for t in plan["texsets"]:
            uv = uvdata.get(t, {})
            n = int(uv.get("tiles") or 1)
            auth = texset.authored(a, t)
            if n > 1 and auth:
                ctx.findings.append(Finding("authored_udim", "warn", t, f"authored maps ({', '.join(sorted(auth))}) "
                                            f"are one file each, the layout has {n} UDIM tiles: left out", None))
                auth = {}
            made = tex.get(t, {})
            mode, cutoff = (scl.get(t) or {}).get("alpha") or ("opaque", 0.5)
            ctx.data["scales"].setdefault(t, {})["alpha"] = [mode, cutoff]

            def tile(src, k):
                return (src[k] if isinstance(src, list) else src) if src else None

            def stage(m, paths, cs):
                name = texset.image_name(a, t, m)
                if n == 1:
                    self._image(ctx, name, paths[0], cs)
                else:
                    ctx.txn.new_tiled_image_files(name, paths, cs)
                    ctx.data.setdefault("images", []).append(name)

            for m, key in (("Emissive", "emission"), ("Height", "height_m")):
                rec = auth.get(m)
                src = L.store.path(rec["file"]) if rec is not None else made.get(m)
                if src:
                    stage(m, [tile(src, k) for k in range(n)], texset.COLORSPACE[m])
                    if rec is None and key in scl.get(t, {}):
                        ctx.data["scales"].setdefault(t, {})[key] = scl[t][key]
            for m, baked in (("BaseColor", "basecolor"), ("Normal", "normal")):
                rec = auth.get(m)
                if rec is not None:
                    if rec["uv"] != uv.get("hash"):
                        ctx.findings.append(Finding("authored_uv", "warn", t, f"{m} was made for another UV layout",
                                                    None))
                    src = L.store.path(rec["file"])
                else:
                    src = made.get(m) or self._baked(ctx, t, baked, n)
                paths = [self._painted(ctx, t, m, tile(src, k), tmpd, uv, k) for k in range(n)]
                if m == "BaseColor" and all(paths):
                    op = auth.get("Opacity")
                    paths = self._alpha(paths, mode, tile(L.store.path(op["file"]), 0) if op else made.get("Opacity"),
                                        tmpd, t)
                if all(paths):
                    stage(m, paths, texset.COLORSPACE[m])
            ao = self._baked(ctx, t, "ao", n)
            rm = auth.get("ORM")
            rm_path = L.store.path(rm["file"]) if rm else None
            rough = made.get("Roughness") or self._baked(ctx, t, "roughness", n)
            metal = made.get("Metallic") or self._baked(ctx, t, "metallic", n)
            orm_name = texset.image_name(a, t, "ORM")
            if rm_path and not ao:
                stage("ORM", [rm_path], "Non-Color")
            elif ao or rough or metal or rm_path:
                res = tuple(uv.get("res") or (1024, 1024))
                paths = []
                for k in range(n):
                    p = texset.assemble_orm(os.path.join(tmpd, f"{orm_name}.{1001 + k}.png"), ao=tile(ao, k),
                                            orm=rm_path, roughness=tile(rough, k), metallic=tile(metal, k), size=res)
                    paths.append(self._painted(ctx, t, "ORM", p, tmpd, uv, k))
                stage("ORM", paths, "Non-Color")

    @staticmethod
    def _alpha(paths, mode, opacity, tmpd, t):
        """BaseColor tile files with the alpha of the set: a see-through set (mode not opaque) takes its Opacity
        (one file, or the list of its tiles; none = 1), an opaque one drops any alpha the colour carries."""
        out = []
        for k, p in enumerate(paths):
            op = (opacity[k] if isinstance(opacity, list) else opacity) if mode != "opaque" else None
            if op is None and not texset.has_alpha(p):
                out.append(p)  # nothing to pack: the file stays as it is
            else:
                out.append(texset.pack_alpha(p, op, os.path.join(tmpd, f"{t}_BaseColor_alpha.{1001 + k}.png")))
        return out

    @staticmethod
    def _image(ctx, name, path, colorspace):
        """Stage image name from path; after_commit builds the materials from the images staged in this run."""
        ctx.txn.new_image_file(name, path, colorspace)
        ctx.data.setdefault("images", []).append(name)

    BLANK = {"BaseColor": (0.906, 0.906, 0.906, 1.0), "Normal": (0.5, 0.5, 1.0, 1.0)}  # sRGB of 0.8 grey; flat

    def _painted(self, ctx, t, m, path, tmpd, uv, k=0):
        """path (UDIM tile k) with the paint layers of map m on that tile on top (a new file in tmpd), or path as it
        is without layers. Layers bound to another UV layout are left out with a finding."""
        from .. import raster
        a = ctx.asset
        lays = [l for l in paint.layers(a, t) if l.map == m and l.tile == k]
        for l in lays:
            if l.uv != uv.get("hash"):
                ctx.findings.append(Finding("paint_layout", "warn", t, f"paint layer {l.name} ({m}) is bound to "
                                            "another UV layout: left out", None))
        lays = [l for l in lays if l.uv == uv.get("hash")]
        if not lays:
            return path
        w, h = uv.get("res") or (1024, 1024)
        img = raster.load(path) if path else np.tile(np.float32(self.BLANK.get(m, (1.0, 0.5, 0.0, 1.0))), (h, w, 1))
        for l in lays:
            img = paint.composite(img, paint.resize(raster.load(ctx.ledger.store.path(l.file)), *img.shape[:2]), m)
        return raster.save(os.path.join(tmpd, f"{t}_{m}_painted.{1001 + k}.png"), img, bits=16 if m == "Normal" else 8)

    def on_edited(self, ctx, names):
        """Painted into a merged map: its pixels are backed up; vb.paint(adopt=True) makes them layers."""
        paint.backup(ctx.asset)
        maps = paint.painted(ctx.asset)
        if not maps:
            return ""
        return (f"the painting in {', '.join(maps)} is backed up, vb.paint('{ctx.asset.name}', adopt=True) keeps it as "
                f"layer{'s' if len(maps) != 1 else ''}, ")

    def run(self, ctx):
        a = ctx.asset
        saved = paint.backup(a)  # force replaces painted maps: their pixels stay in the store for vb.paint(adopt=True)
        if saved:
            ctx.findings.append(Finding("paint_backup", "warn", a.name, f"painting in {', '.join(saved)} replaced; "
                                        f"backed up: vb.paint('{a.name}', adopt=True) makes it a layer", None))
        plan = ctx.upstream("plan")["data"]
        bake = {o["vb_part"]: o for o in a.generated() if o.get("vb_part") and o.name.endswith("_bake")}
        tmpd = tempfile.mkdtemp(prefix="vb_merge_")
        names, tris, lm = [], 0, {}
        try:
            self._textures(ctx, plan, tmpd)
            for m, rec in plan["meshes"].items():
                tsets, parts, rng, at = [], [], [], 0
                for u in rec["parts"]:
                    t = plan["parts"][u]["texset"]
                    if t not in tsets:
                        tsets.append(t)
                    parts.append((bake[u].data, bake[u].matrix_world, tsets.index(t)))
                    rng.append([u, at, len(bake[u].data.vertices)])
                    at += len(bake[u].data.vertices)
                pivot = pivot_matrix(a, m)
                me = join(parts, pivot)
                co = np.empty(len(me.vertices) * 3, np.float64)
                me.vertices.foreach_get("co", co)
                try:
                    res = lightmap.resolution(ctx.params.get("lightmap"), float(np.ptp(co.reshape(-1, 3), axis=0).max()))
                except ValueError as e:
                    raise txn.TxnFailed(str(e)) from None
                o = ctx.txn.new_object(m, me, working=False)
                o.matrix_world = pivot
                o["vb_texsets"] = tsets
                if res:
                    lightmap.make(o, res)
                    lm[m] = res
                if a.kind == "jointed":  # vertex ranges per part (skin); static assets keep their records as they were
                    ctx.data.setdefault("ranges", {})[m] = rng
                ctx.txn.replace(ctx.previous(m), o)
                ctx.output(m, ("geometry", "uv", "materials"))  # game material: links, pixels
                names.append(m)
                tris += len(me.polygons)
        finally:
            shutil.rmtree(tmpd, ignore_errors=True)
        ctx.data["meshes"] = names
        ctx.data["lightmap"] = lm
        nm = len(plan["texsets"])
        return f"{' + '.join(names)}, {fmt_count(tris)} tris, {nm} mat{'s' if nm != 1 else ''}"

    def after_commit(self, ctx):
        """The images exist now: build the game materials and fill the slots."""
        for m in ctx.data.get("meshes", []):
            o = bpy.data.objects.get(m)
            if o is None:
                continue
            o.data.materials.clear()
            for t in o.get("vb_texsets", []):
                sc = (ctx.data.get("scales") or {}).get(t, {})
                o.data.materials.append(texset.game_material(ctx.asset, t, sc.get("emission", 1.0), sc.get("height_m"),
                                                             images=ctx.data.get("images", []), alpha=sc.get("alpha")))
        made = set(ctx.data.get("images", []))
        for t in (ctx.upstream("plan") or {}).get("data", {}).get("texsets", {}):  # optional maps of an earlier run
            for m in ("Emissive", "Height"):
                img = bpy.data.images.get(texset.image_name(ctx.asset, t, m))
                if img is not None and img.name not in made and img.get("vb_gen") and img.users == 0:
                    bpy.data.images.remove(img)
