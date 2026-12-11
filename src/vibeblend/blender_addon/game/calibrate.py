"""Calibration of the threshold checks on a CC0 corpus (spec 16): false-alarm rate per check.

Each corpus asset is imported (glTF/GLB/FBX/OBJ; glTF with merged vertices), every mesh object becomes triangulated,
evaluated copies (bake meshes), one per texture set (materials sharing their images form one set; a set with a normal
map counts as workflow 'highlow', else 'midpoly'), and the checks of CALIB_CHECKS run on a context with the attributes
of QaCtx.
The PBR checks (PBR_CHECKS) judge each material's own maps (texture_data: base colour, ARM channels, normal map);
transparent materials and cutouts whose file lost its alpha are not judged.
A finding counts as a false alarm unless the manifest's 'known' list marks it as a real defect of that asset (each
with a reason, from looking at it). Bake and render checks are calibrated on synthetic cases only: corpus assets have
no highs and no bake inputs."""
import hashlib
import json
import os

import bpy
import numpy as np

from . import checks, profile
from .checks import MeshArrays

PBR_CHECKS = ("pbr.albedo", "pbr.metal", "pbr.rough", "tex.normal")  # on the asset's own maps (texture_data)
# realism (lookchecks): edges and cavity judge only materials whose preset asks for wear / dirt, which an author's
# material has none of: their thresholds come from the corpus distributions (docs/kalibrierung.md)
LOOK_CHECKS = ("look.gloss", "look.color", "look.edges", "look.cavity", "look.sharp")
CALIB_CHECKS = ("topo.nonmanifold", "topo.degenerate", "topo.loose", "shade.flat", "shade.faceted", "uv.overlap",
                "uv.outside", "uv.margin", "uv.use", "uv.density", "uv.hard_seam") + PBR_CHECKS + LOOK_CHECKS
CONST_RES = 256  # map size for a material without images (its constants)
CHANNEL = {"Red": 0, "R": 0, "Green": 1, "G": 1, "Blue": 2, "B": 2}
MAX_TRIS = 2_000_000
PROFILE = {"camera": "first_person", "platform": "pc_high", "importance": "standard", "engine": "unreal"}
WELD_M = 1e-6
IMPORTERS = {".gltf": "gltf", ".glb": "gltf", ".fbx": "fbx", ".obj": "obj"}


class _Asset:
    """The parts of game.asset.Asset the calibrated checks read."""

    def __init__(self, name, parts):
        self.name, self.parts = name, parts
        self.explicit = {}
        self.config = profile.resolve(dict(PROFILE))
        self.uid = "calib-" + name

    def generated(self):
        return []


class CalibCtx:
    """QaCtx for imported meshes: a, cfg, plan, uv, pivots, bake, bake_recs, compare, ppm, texel, workflow(),
    bakes(), arrays(). parts: [(bake mesh, texture set, workflow, (w, h))]."""

    def __init__(self, name, parts):
        self.a = _Asset(name, [p[0] for p in parts])
        self.cfg = self.a.config
        self.bake, self.plan, self.uv = {}, {"parts": {}, "meshes": {}}, {}
        for o, texset, workflow, res in parts:
            uid = hashlib.sha1(o.name.encode("utf-8")).hexdigest()[:12]
            o["vb_part"] = uid
            self.bake[uid] = o
            self.plan["parts"][uid] = {"workflow": workflow, "texset": texset}
            self.uv.setdefault(texset, {"res": list(res), "margin": profile.margin_px(None, res), "tiles": 1,
                                        "hash": ""})
        self.pivots, self.bake_recs, self.compare = {}, {}, {}
        self.ppm = profile.px_per_m(profile.camera(self.cfg))
        self.texel = None  # the absolute density of a foreign asset says nothing about our thresholds
        self._arrays = {}

    def workflow(self, part_uid):
        return self.plan["parts"].get(part_uid, {}).get("workflow")

    def bakes(self):
        return sorted(self.bake.items(), key=lambda kv: kv[1].name)

    def arrays(self, o):
        if o.name not in self._arrays:
            self._arrays[o.name] = MeshArrays(o.data)
        return self._arrays[o.name]


DATA = ("objects", "meshes", "materials", "images", "node_groups", "textures", "cameras", "lights")


def _snapshot():
    return {k: set(getattr(bpy.data, k)) for k in DATA}


def _clear(before=None):
    """Remove the objects of an import (vb_calib), and with a snapshot every data block made since."""
    for o in list(bpy.data.objects):
        if o.get("vb_calib"):
            bpy.data.objects.remove(o, do_unlink=True)
    for k in DATA if before is not None else ():
        coll = getattr(bpy.data, k)
        for d in [d for d in coll if d not in before[k]]:
            coll.remove(d)


def _import(path):
    """Import a file -> new mesh objects (or raise ValueError with the reason)."""
    ext = os.path.splitext(path)[1].lower()
    kind = IMPORTERS.get(ext)
    if kind is None:
        raise ValueError(f"unsupported file {ext or path}")
    if not os.path.isfile(path):
        raise ValueError("file missing")
    before = set(bpy.data.objects)
    try:
        if kind == "gltf":  # glTF splits vertices at every normal or UV break: merge them back
            bpy.ops.import_scene.gltf(filepath=path, merge_vertices=True)
        elif kind == "fbx":
            bpy.ops.import_scene.fbx(filepath=path)
        else:
            bpy.ops.wm.obj_import(filepath=path)
    except RuntimeError as e:
        raise ValueError(f"import failed: {str(e).splitlines()[0][:80]}") from None
    new = [o for o in bpy.data.objects if o not in before]
    for o in new:
        o["vb_calib"] = True
    return [o for o in new if o.type == "MESH"]


def _slot_info(slot):
    """(texture set key, has normal map, image size) of a material slot."""
    m = slot.material
    nodes = m.node_tree.nodes if m is not None and m.node_tree is not None else []
    imgs = [n.image for n in nodes if n.type == "TEX_IMAGE" and n.image is not None]
    key = "|".join(sorted({i.name for i in imgs})) or (m.name if m is not None else "main")
    return key, any(n.type == "NORMAL_MAP" for n in nodes), max([i.size[0] for i in imgs] or [0])


def _weld(bm):
    """Join the vertices the file format split: same position and same UV (a hard edge without a UV seam).
    Vertices on a UV seam stay apart, and so do separate pieces that merely touch."""
    uvl = bm.loops.layers.uv.active
    groups = {}
    for v in bm.verts:
        uv = v.link_loops[0][uvl].uv if uvl is not None and v.link_loops else (0.0, 0.0)
        key = (round(v.co.x / WELD_M), round(v.co.y / WELD_M), round(v.co.z / WELD_M),
               round(uv[0] * 1e6), round(uv[1] * 1e6))
        groups.setdefault(key, []).append(v)
    targets = {v: g[0] for g in groups.values() if len(g) > 1 for v in g[1:]}
    if targets:
        import bmesh
        bmesh.ops.weld_verts(bm, targetmap=targets)


def bake_copies(objs):
    """Triangulated, evaluated world-space copies of the mesh objects, one per texture set:
    [(object, texture set, workflow, (w, h))] (the checks read bake meshes)."""
    import bmesh
    dg = bpy.context.evaluated_depsgraph_get()
    names, out = {}, []
    for o in objs:
        me = bpy.data.meshes.new_from_object(o.evaluated_get(dg), depsgraph=dg)
        me.transform(o.matrix_world)
        # glTF keeps vertices split at hard edges (the importer merges only equal normals): weld them (_weld) and keep
        # the shading as custom normals, so islands and topology are the author's, not the file format's
        cn = np.empty(len(me.loops) * 3, dtype=np.float32)
        me.corner_normals.foreach_get("vector", cn)
        me.attributes.new("vb_cn", "FLOAT_VECTOR", "CORNER").data.foreach_set("vector", cn)
        info = [_slot_info(s) for s in o.material_slots] or [("main", False, 0)]
        groups = {}
        for mi, (key, _n, _s) in enumerate(info):
            groups.setdefault(key, set()).add(mi)
        for key, mats in groups.items():
            first = o.material_slots[min(mats)].material if o.material_slots else None
            name = names.setdefault(key, first.name if first is not None else "main")
            bm = bmesh.new()
            bm.from_mesh(me)
            _weld(bm)
            drop = [f for f in bm.faces if (f.material_index if f.material_index < len(info) else 0) not in mats]
            bmesh.ops.delete(bm, geom=drop, context="FACES")
            if not bm.faces:
                bm.free()
                continue
            bmesh.ops.triangulate(bm, faces=bm.faces[:])
            part = bpy.data.meshes.new(f"{o.name}_{len(out)}")
            bm.to_mesh(part)
            bm.free()
            for m in me.materials:  # the slots keep their indices (texture_data reads the materials)
                part.materials.append(m)
            a = part.attributes.get("vb_cn")
            if a is not None:
                v = np.empty(len(part.loops) * 3, dtype=np.float32)
                a.data.foreach_get("vector", v)
                part.attributes.remove(a)
                part.normals_split_custom_set(v.reshape(-1, 3).tolist())
            c = bpy.data.objects.new(o.name + ("_bake" if len(groups) == 1 else f"_{name}_bake"), part)
            c["vb_calib"] = True
            bpy.context.scene.collection.objects.link(c)
            size = max(info[mi][2] for mi in mats) or 1024
            out.append((c, name, "highlow" if any(info[mi][1] for mi in mats) else "midpoly", (size, size)))
        bpy.data.meshes.remove(me)
    return out


def _image_of(sock, depth=6):
    """(image, channel or None) that feeds socket sock: through Separate Color (its output names the channel), a
    Normal Map and other nodes (their first linked input); an image's Alpha output is channel 3."""
    if depth <= 0 or not sock.is_linked:
        return None, None
    link = sock.links[0]
    n = link.from_node
    if n.type == "TEX_IMAGE":
        return n.image, (3 if link.from_socket.name == "Alpha" else None)
    if n.type in ("SEPARATE_COLOR", "SEPRGB"):
        return _image_of(n.inputs[0], depth - 1)[0], CHANNEL.get(link.from_socket.name)
    for i in n.inputs:
        if i.is_linked:
            img, ch = _image_of(i, depth - 1)
            if img is not None:
                return img, ch
    return None, None


def _sources(mat):
    """{map: (image, channel) | constant} the material's Principled BSDF reads (Alpha only when an image cuts it out;
    AO from the red channel of an ARM texture that feeds roughness by its green), None without one or for a
    transparent material (glTF BLEND: glass; the PBR ranges hold for opaque surfaces and vb.texture makes no
    others)."""
    nodes = mat.node_tree.nodes if mat is not None and mat.node_tree is not None else []
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None or getattr(mat, "surface_render_method", "") == "BLENDED" or \
            getattr(mat, "blend_method", "") == "BLEND":
        return None
    from . import raster
    out = {}
    for m, sock in (("BaseColor", "Base Color"), ("Roughness", "Roughness"), ("Metallic", "Metallic"),
                    ("Normal", "Normal")):
        s = bsdf.inputs[sock]
        img, ch = _image_of(s)
        if img is not None:
            out[m] = (img, ch)
        elif m == "Normal":
            out[m] = (0.5, 0.5, 1.0)
        elif m == "BaseColor":
            out[m] = tuple(float(x) for x in raster.to_srgb(np.asarray(s.default_value[:3])))  # maps store sRGB
        else:
            out[m] = (float(s.default_value),) * 3
    img, ch = _image_of(bsdf.inputs["Alpha"])
    if img is not None:
        out["Alpha"] = (img, 0 if ch is None else ch)
    r = out["Roughness"]
    if isinstance(r[0], bpy.types.Image) and r[1] == 1 and "_arm" in os.path.basename(r[0].filepath).lower():
        out["AO"] = (r[0], 0)  # Poly Haven's ARM texture: R is the ambient occlusion (glTF occlusionTexture)
    return out


def _fit(img, w, h):
    yi = np.minimum((np.arange(h) * img.shape[0] / h).astype(int), img.shape[0] - 1)
    xi = np.minimum((np.arange(w) * img.shape[1] / w).astype(int), img.shape[1] - 1)
    return img[yi][:, xi]


def _pixels(img):
    """Stored values (h, w, 4) of an image: from its file, else packed (GLB embeds its images); None without data."""
    from . import raster
    path = bpy.path.abspath(img.filepath, library=img.library)
    if os.path.isfile(path):
        return raster.load(path)
    if img.packed_file is None:
        return None
    img.colorspace_settings.name = "Non-Color"  # a calibration copy: cleared with the asset
    w, h = img.size
    px = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    return px.reshape(h, w, 4)


def _maps(src):
    """The texture step's maps (BaseColor, Roughness, Metallic, Normal; float (h, w, 4), stored values) from the
    asset's images: a channel (an ARM texture's G and B) fills all four channels; constants fill a whole map."""
    loaded = {}
    for m, v in src.items():
        if isinstance(v[0], bpy.types.Image):
            a = _pixels(v[0])
            if a is None:
                return None
            loaded[m] = a if v[1] is None else np.repeat(a[..., v[1]:v[1] + 1], 4, axis=-1)
    h, w = max((a.shape[:2] for a in loaded.values()), key=lambda s: s[0] * s[1]) if loaded else (CONST_RES,) * 2
    out = {}
    for m, v in src.items():
        if m in loaded:
            out[m] = _fit(loaded[m], w, h)
        else:
            out[m] = np.empty((h, w, 4), np.float32)
            out[m][...] = tuple(v[:3]) + (1.0,)
    return out


def _corner_uvs(me):
    me.calc_loop_triangles()
    n = len(me.loop_triangles)
    loops = np.empty(n * 3, dtype=np.int64)
    me.loop_triangles.foreach_get("loops", loops)
    mi = np.empty(n, dtype=np.int64)
    me.loop_triangles.foreach_get("material_index", mi)
    uv = np.empty(len(me.loops) * 2, dtype=np.float32)
    me.uv_layers.active.data.foreach_get("uv", uv)
    return uv.reshape(-1, 2)[loops].reshape(n, 3, 2).astype(np.float64), mi


def texture_data(parts):
    """texchecks.data for corpus assets: one entry per material (an author's materials may read their own images,
    unlike our texture sets that share one atlas) with the maps it reads and the texels its triangles cover. The PBR
    checks then judge the author's maps like ours. Constants fill a CONST_RES map. A cutout (alpha mask) leaves out
    the texels it cuts; a material whose cutout the file lost (alpha 1 everywhere: the 1k JPEGs) is not judged."""
    from . import texgen
    tris, users, sel = {}, {}, {}
    for o, _t, _wf, _res in parts:
        if not o.data.uv_layers or not len(o.data.polygons):
            continue
        cu, mi = _corner_uvs(o.data)
        mi = np.clip(mi, 0, max(len(o.material_slots) - 1, 0))
        for i, s in enumerate(o.material_slots):
            if s.material is not None and (mi == i).any():
                tris.setdefault(s.material.name, []).append(cu[mi == i])
                users.setdefault(s.material.name, []).append(o)
                sel.setdefault(s.material.name, []).append(np.nonzero(mi == i)[0])
    out = {}
    for k, uvs in sorted(tris.items()):
        src = _sources(bpy.data.materials[k])
        maps = _maps(src) if src else None
        if maps is None:
            continue
        h, w = maps["BaseColor"].shape[:2]
        uv = np.concatenate(uvs)
        tri, _b = texgen.rasterize(uv, w, h)
        mask = tri >= 0
        if "Alpha" in maps:
            cut = maps.pop("Alpha")[..., 0] < 0.5
            if not cut.any():
                continue
            mask &= ~cut
        ao = maps.pop("AO", None)
        out[k] = {"maps": maps, "mat": np.where(mask, 0, -1), "keys": [k], "objs": users[k], "mask": mask,
                  "fibre": {}, "tw": w, "uv": uv, "tmat": np.zeros(len(uv), np.int64), "sel": sel[k],
                  "ao": None if ao is None else ao[..., 0], "texset": k}
    return out


def check_asset(name, path, look=None):
    """-> ({check: [(finding id, text)]}, None) or (None, reason to skip). look: a dict that gets
    {material: lookchecks measures (None: not judged)} under the asset's name."""
    _clear()
    snap = _snapshot()
    try:
        objs = _import(path)
    except ValueError as e:
        _clear(snap)
        return None, str(e)
    if not objs:
        _clear(snap)
        return None, "no mesh"
    tris = sum(sum(len(p.vertices) - 2 for p in o.data.polygons) for o in objs)
    if tris > MAX_TRIS:
        _clear(snap)
        return None, f"{tris} triangles > {MAX_TRIS}"
    if not any(o.data.uv_layers for o in objs):
        _clear(snap)
        return None, "no UVs"
    parts = bake_copies([o for o in objs if o.data.uv_layers])
    ctx = CalibCtx(name, parts)
    ctx._tex = texture_data(parts)  # texchecks.data reads this instead of the texture step's record
    out = {}
    try:
        for cname in CALIB_CHECKS:
            out[cname] = sorted((f.id, f.text) for f in (checks.REGISTRY[cname].fn(ctx) or []))
        if look is not None:
            from . import lookchecks
            look[name] = {k: m for k, _p, m in lookchecks.stats(ctx)}
    finally:
        _clear(snap)
    return out, None


def entry_path(e, fetch=False):
    """Local file of a manifest entry (cache only, or downloaded with fetch=True) or None."""
    if e.get("path"):
        return e["path"]
    if e.get("source") == "polyhaven":
        from .. import assets
        base = assets.cache_dir("models", e["id"])
        if os.path.isdir(base):
            for root, _d, files in os.walk(base):
                for f in files:
                    if f.lower().endswith((".gltf", ".glb")):
                        return os.path.join(root, f)
        if fetch:
            return assets.model_file(e["id"], e.get("res", "1k"))[1]
    return None


def run(manifest, fetch=False, look=None):
    """{check: {'assets', 'fired', 'false', 'rate'}, 'skipped': [[asset, reason]], 'assets': n} over the corpus;
    look (a dict) collects the realism measures per asset and material (check_asset)."""
    if isinstance(manifest, str):
        with open(manifest, encoding="utf-8") as f:
            manifest = json.load(f)
    known = {}
    for k in manifest.get("known", []):  # [asset, finding id prefix (or check name), reason]
        known.setdefault(k[0], []).append(k[1])
    rep = {c: {"assets": 0, "fired": [], "false": 0, "rate": 0.0} for c in CALIB_CHECKS}
    skipped, n = [], 0
    for e in manifest.get("assets", []):
        name = e.get("id") or os.path.splitext(os.path.basename(e.get("path", "?")))[0]
        path = entry_path(e, fetch)
        if path is None:
            skipped.append([name, "not in cache (fetch=True downloads)"])
            continue
        found, why = check_asset(name, path, look)
        if found is None:
            skipped.append([name, why])
            continue
        n += 1
        for c, fs in found.items():
            r = rep[c]
            r["assets"] += 1
            fids = [i for i, _t in fs]
            if fids:
                r["fired"].append([name, fids, fs[0][1]])
                if not all(any(fid.startswith(p) for p in known.get(name, ())) for fid in fids):
                    r["false"] += 1
    for r in rep.values():
        r["rate"] = round(r["false"] / r["assets"], 3) if r["assets"] else 0.0
    rep["skipped"], rep["assets"] = skipped, n
    return rep
