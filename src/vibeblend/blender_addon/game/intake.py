"""AI mesh intake: import a GLB / OBJ / FBX file as an asset, normalise scale, up axis and pivot (front -Y only with front=), and keep
the provenance. Reads files only; never starts a generator.

The result: collection '#<Name>' with one mesh object <Name>. All transforms are applied to the mesh data (the
object matrix stays identity); the pivot is the centre of the bottom of the robust box. The provenance is a JSON
custom property on the collection (RECORD), separate from the asset config, so the config hash is unchanged.
"""
import hashlib
import json
import os
import re

import bpy
import numpy as np

from . import asset as _asset
from . import bakemaps, calibrate, orient, sizes
from .steps import fmt_count

RECORD = "vb_intake"
KINDS = ("hardsurface", "organic")
FORMATS = {"gltf": "gltf", "fbx": "fbx", "obj": "obj"}
TOOLS = {
    "trellis": "MIT",
    "trellis2": "MIT; nvdiffrast parts have their own licence",
    "meshy": "Free plan: CC BY 4.0, credit Meshy; paid plans: yours",
    "tripo": "free-tier terms unclear: check before shipping",
    "rodin": "free-tier terms unclear: check before shipping",
    "hunyuan3d": "licence excludes the EU, UK and South Korea",
    "pixal3d": "terms not checked",
}
_SUFFIX = re.compile(r"_(low|high|cage|bake|clean|reduced)$")
_MAPS = (("basecolor", "Base Color"), ("roughness", "Roughness"), ("metallic", "Metallic"), ("normal", "Normal"))


def record(a):
    """The intake record of asset a (dict) or None."""
    try:
        d = json.loads(a.holder.get(RECORD) or "null")
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def manifest_source(a):
    """{'file', 'sha256', 'tool', 'license'} of an intake asset's import (for the export manifest), else None."""
    rec = record(a)
    if rec is None:
        return None
    return {k: rec.get(k) for k in ("file", "sha256", "tool", "license")}


def is_intake(a):
    return RECORD in a.holder


def upstream(after, a):
    """A step's `after` tuple for asset a: an AI mesh gets no bevel stage (hardsurface), so it is not waited for."""
    return tuple(s for s in after if not (s == "hardsurface" and is_intake(a)))


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def _name(name, path):
    base = name if name else os.path.splitext(os.path.basename(path))[0]
    base = _SUFFIX.sub("", re.sub(r"[^0-9A-Za-z_-]", "_", base))
    return base or "intake"


def _config(a):
    """Merge the intake settings into the asset config, keeping the user's other step_params."""
    sp = dict(a.explicit.get("step_params", {}))
    hp = dict(sp.get("highpoly", {}))
    star = dict(hp.get("*", {}))
    star["method"] = "intake"
    hp["*"] = star
    sp["highpoly"] = hp
    bk = dict(sp.get("bake", {}))
    bstar = dict(bk.get("*", {}))
    if not bstar.get("maps"):  # a re-intake keeps the user's own map list
        bstar["maps"] = list(bakemaps.INTAKE_MAPS)
    bstar.setdefault("delight", "auto")
    bk["*"] = bstar
    sp["bake"] = bk
    a.set(workflow="highlow", step_params=sp)


def _check_args(kind, dims, height_m):
    if kind not in KINDS:
        raise ValueError("kind must be 'hardsurface' or 'organic'")
    if dims is not None:
        try:
            d = np.asarray(dims, float)
        except (TypeError, ValueError):
            d = None
        if d is None or d.shape not in ((), (3,)) or not np.all(d > 0) or not np.all(np.isfinite(d)):
            raise ValueError("dims must be a number or 3 numbers > 0 (x, y, z in m)")
    if height_m is not None and not (np.isscalar(height_m) and height_m > 0):
        raise ValueError("height_m must be a number > 0")


def _read(o):
    """World-space arrays of one mesh object: verts, loop vertex ids, loop starts, material ids, smooth, uv, loop
    normals, custom normals flag, sharp edge keys."""
    me = o.data
    mw = np.array(o.matrix_world, float)
    nv, nl, npoly, ne = len(me.vertices), len(me.loops), len(me.polygons), len(me.edges)
    co = np.empty(nv * 3, np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3).astype(float) @ mw[:3, :3].T + mw[:3, 3]
    vid = np.empty(nl, np.int64)
    me.loops.foreach_get("vertex_index", vid)
    start = np.empty(npoly, np.int64)
    me.polygons.foreach_get("loop_start", start)
    counts = np.diff(np.append(start, nl))
    mi = np.zeros(npoly, np.int64)
    me.polygons.foreach_get("material_index", mi)
    smooth = np.zeros(npoly, bool)
    me.polygons.foreach_get("use_smooth", smooth)
    uv = None
    if me.uv_layers.active is not None:
        uv = np.empty(nl * 2, np.float32)
        me.uv_layers.active.uv.foreach_get("vector", uv)
        uv = uv.reshape(-1, 2)
    nrm = np.empty(nl * 3, np.float32)
    me.corner_normals.foreach_get("vector", nrm)
    nrm = nrm.reshape(-1, 3).astype(float) @ np.linalg.inv(mw[:3, :3])   # inverse transpose acting on rows
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-30)
    sharp = np.zeros((0, 2), np.int64)
    attr = me.attributes.get("sharp_edge")
    if attr is not None and ne:
        s = np.zeros(ne, bool)
        attr.data.foreach_get("value", s)
        ev = np.empty(ne * 2, np.int64)
        me.edges.foreach_get("vertices", ev)
        sharp = ev.reshape(-1, 2)[s]
    slots = [s.material for s in o.material_slots]
    cols, dropped = {}, []
    handled = {"position", "sharp_face", "sharp_edge", "material_index", "custom_normal"}
    for i, l in enumerate(me.uv_layers):
        handled.add(l.name)
        if l != me.uv_layers.active:
            dropped.append("UV%d" % (i + 1))
    for at in me.attributes:
        if at.data_type in ("FLOAT_COLOR", "BYTE_COLOR") and at.domain in ("POINT", "CORNER"):
            n = len(me.vertices) if at.domain == "POINT" else nl
            v = np.empty(n * 4, np.float32)
            at.data.foreach_get("color", v)
            cols[at.name] = (at.domain, at.data_type, v.reshape(-1, 4).astype(float))
        elif not at.name.startswith(".") and at.name not in handled:
            dropped.append(at.name)
    shapes = max(len(me.shape_keys.key_blocks) - 1, 0) if me.shape_keys is not None else 0
    return {"cols": cols, "dropped": dropped, "shapes": shapes, "co": co, "vid": vid, "start": start,
            "counts": counts, "mi": mi, "smooth": smooth, "uv": uv, "nrm": nrm,
            "custom": bool(me.has_custom_normals), "sharp": sharp, "slots": slots,
            "flip": float(np.linalg.det(mw[:3, :3])) < 0.0}


def _join(objs, name):
    """One mesh from the mesh objects in world space: parent transforms applied, faces flipped where the world
    matrix mirrors, loop normals carried (only when a source has custom ones), material slots merged."""
    parts = [_read(o) for o in objs]
    mats, cos, vids, starts, mis, smooth, uvs, nrms, sharps = [], [], [], [], [], [], [], [], []
    v0 = l0 = 0
    mixed = any(p["slots"] for p in parts) and any(not p["slots"] for p in parts)
    dropped, nomat_n, nomat_mat = [], 0, None
    for p in parts:
        dropped += [d for d in p["dropped"] if d not in dropped]
    shapes = sum(p["shapes"] for p in parts)
    if shapes:
        dropped.append("%d shape key%s" % (shapes, "" if shapes == 1 else "s"))
    colnames = sorted({k for p in parts for k in p["cols"]})
    coldom = {k: "CORNER" if any(p["cols"].get(k, ("",))[0] == "CORNER" for p in parts) else "POINT" for k in colnames}
    colvals = {k: [] for k in colnames}
    for p in parts:
        nl = len(p["vid"])
        poly = np.repeat(np.arange(len(p["start"])), p["counts"])
        perm = np.arange(nl)
        if p["flip"]:   # reverse each face's loop order (and what hangs on the loops with it)
            perm = p["start"][poly] + p["counts"][poly] - 1 - (perm - p["start"][poly])
        gmap = []
        for m in p["slots"]:
            if m not in mats:
                mats.append(m)
            gmap.append(mats.index(m))
        if gmap:
            mi = np.asarray(gmap, np.int64)[np.clip(p["mi"], 0, len(gmap) - 1)]
        elif mixed:      # a part without materials gets its own slot instead of borrowing slot 0
            if nomat_mat is None:       # one per join (materials.new may name it NoMaterial.001)
                nomat_mat = next((m for m in mats if m is not None and m.name == "NoMaterial"), None) \
                    or bpy.data.materials.new("NoMaterial")
                if nomat_mat not in mats:
                    mats.append(nomat_mat)
            mi = np.full(len(p["mi"]), mats.index(nomat_mat), np.int64)
            nomat_n += 1
        else:
            mi = np.zeros(len(p["mi"]), np.int64)
        for k in colnames:
            dom, _t, v = p["cols"].get(k, (None, None, None))
            n = len(p["co"]) if coldom[k] == "POINT" else nl
            if v is None:
                v = np.ones((n, 4))
            elif coldom[k] == "CORNER":
                v = v[p["vid"]] if dom == "POINT" else v
                v = v[perm]
            colvals[k].append(v)
        cos.append(p["co"])
        vids.append(p["vid"][perm] + v0)
        starts.append(p["start"] + l0)
        mis.append(mi)
        smooth.append(p["smooth"])
        uvs.append(p["uv"][perm] if p["uv"] is not None else np.zeros((nl, 2), np.float32))
        nrms.append(p["nrm"][perm])
        sharps.append(p["sharp"] + v0)
        v0 += len(p["co"])
        l0 += nl
    co = np.concatenate(cos)
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(co))
    me.vertices.foreach_set("co", co.astype(np.float32).ravel())
    vid = np.concatenate(vids)
    me.loops.add(len(vid))
    me.loops.foreach_set("vertex_index", vid)
    start = np.concatenate(starts)
    me.polygons.add(len(start))
    me.polygons.foreach_set("loop_start", start)
    me.polygons.foreach_set("material_index", np.concatenate(mis))
    me.polygons.foreach_set("use_smooth", np.concatenate(smooth))
    me.update(calc_edges=True)
    if any(p["uv"] is not None for p in parts):
        me.uv_layers.new(name="UVMap").uv.foreach_set("vector", np.concatenate(uvs).astype(np.float32).ravel())
    sharp = np.concatenate(sharps)
    if len(sharp) and len(me.edges):
        ev = np.empty(len(me.edges) * 2, np.int64)
        me.edges.foreach_get("vertices", ev)
        key = lambda e: np.sort(e, axis=1) @ np.array([len(co), 1])      # noqa: E731
        flag = np.isin(key(ev.reshape(-1, 2)), key(sharp))
        me.attributes.new("sharp_edge", "BOOLEAN", "EDGE").data.foreach_set("value", flag)
    for k in colnames:
        any_float = any(p["cols"].get(k, (0, ""))[1] == "FLOAT_COLOR" for p in parts)
        at = me.color_attributes.new(k, "FLOAT_COLOR" if any_float else "BYTE_COLOR", coldom[k])
        at.data.foreach_set("color", np.concatenate(colvals[k]).astype(np.float32).ravel())
    for m in mats:
        me.materials.append(m)
    if any(p["custom"] for p in parts):
        me.normals_split_custom_set([tuple(n) for n in np.concatenate(nrms)])
    return me, len(parts), dropped, nomat_n


def _triangles(me, co):
    """(n, 3, 3) world triangles of the mesh with the vertex array co."""
    nt = len(me.loop_triangles)
    tv = np.empty(nt * 3, np.int64)
    me.loop_triangles.foreach_get("vertices", tv)
    return co[tv.reshape(-1, 3)]


def _bsdf(m):
    nodes = m.node_tree.nodes if m is not None and m.use_nodes and m.node_tree is not None else []
    return next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)


def _reset_gltf_defaults(me):
    """glTF without metallic-roughness data imports as Metallic 1 / Roughness 1 (a chrome look): back to 0 / 0.5."""
    hit = False
    for m in me.materials:
        b = _bsdf(m)
        if b is None:
            continue
        mt, rg = b.inputs["Metallic"], b.inputs["Roughness"]
        if not mt.is_linked and not rg.is_linked and mt.default_value == 1.0 and rg.default_value == 1.0:
            mt.default_value, rg.default_value = 0.0, 0.5
            hit = True
    return hit


def _textured(me):
    got = set()
    for m in me.materials:
        b = _bsdf(m)
        if b is None:
            continue
        for key, sock in _MAPS:
            if calibrate._image_of(b.inputs[sock])[0] is not None:
                got.add(key)
    return [k for k, _ in _MAPS if k in got]


def _asset_object(coll, name):
    o = bpy.data.objects.get(name)
    if o is not None and o.type == "MESH" and o.name in coll.objects:
        return o
    return next((x for x in coll.objects if x.type == "MESH"), None)


def _matrix(R, factor, base):
    M = np.eye(4)
    M[:3, :3] = factor * np.asarray(R)
    M[:3, 3] = -factor * np.asarray(base)
    return M


def _decide(co, me, up, front, dims, height_m, name):
    tri = _triangles(me, co)
    pts0 = orient.samples(tri)[0]
    unit = sizes.unit_cube(*orient.extents(pts0))
    f = orient.frame(tri, up, front)
    R = np.asarray(f["R"])
    lo, hi = orient.extents(pts0 @ R.T)
    dec = sizes.decide(hi - lo, dims, height_m, name, unit)
    base = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]]
    return f, dec, unit, _matrix(R, dec["factor"], base), float((hi - lo).max()) * dec["factor"], len(tri)


def _line(name, tris, n, dec, longest, f, tool, defaults, dropped=(), nomat=0):
    scaled = "scaled x%.3g to %.3g m" % (dec["factor"], longest) if abs(dec["factor"] - 1.0) > 1e-9 \
        else "%.3g m as in the file" % longest
    ups = "up +Z" if f["up"] == "+Z" else "up %s->+Z" % f["up"]
    return "intake %s: %s tris, %d %s, %s, %s, source %s%s" % (
        name, fmt_count(tris), n, "mesh" if n == 1 else "meshes", scaled, ups, tool or "unknown",
        ", metal/rough defaults reset" if defaults else "") + (", dropped: " + ", ".join(dropped) if dropped else "") + (
        ", NoMaterial slot for %d part%s" % (nomat, "" if nomat == 1 else "s") if nomat else "")


def _import(path, name):
    """Import the file -> (joined unlinked mesh, number of mesh objects). Everything the import made is removed
    again (objects, collections, orphan data), also on failure."""
    before = calibrate._snapshot()
    colls = set(bpy.data.collections)
    try:
        objs = calibrate._import(path)
        for o in objs:
            o.pop("vb_calib", None)
        if not objs:
            raise ValueError("no mesh in the file")
        me, n, dropped, nomat = _join(objs, name)
    except BaseException:
        _drop(before, colls, None)
        raise
    _drop(before, colls, me)
    return me, n, dropped, nomat


def _discard(me, obj=None, coll=None):
    """Remove a mesh that never became (or no longer is) an asset, with the materials, images and node groups only
    it used."""
    mats = list(me.materials)
    groups = set()
    for m in mats:
        if m is not None and m.node_tree is not None:
            groups |= {n.node_tree.name for n in m.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None}
    if obj is not None:
        bpy.data.objects.remove(obj, do_unlink=True)
    if coll is not None:
        bpy.data.collections.remove(coll)
    bpy.data.meshes.remove(me)
    for m in mats:
        if m is not None and m.users == 0:
            tree = m.node_tree
            imgs = [n.image for n in tree.nodes if n.type == "TEX_IMAGE" and n.image is not None] if tree else []
            bpy.data.materials.remove(m)
            for i in imgs:
                if i.users == 0:
                    bpy.data.images.remove(i)
    for name in sorted(groups):      # names: a group shared by several materials is handled once
        g = bpy.data.node_groups.get(name)
        if g is not None and g.users == 0:
            bpy.data.node_groups.remove(g)
    bpy.context.view_layer.update()


def _drop(before, colls, keep_me):
    """Remove what an import made, except the materials (and their images) the kept mesh uses."""
    for o in [o for o in bpy.data.objects if o not in before["objects"]]:
        bpy.data.objects.remove(o, do_unlink=True)
    for c in [c for c in bpy.data.collections if c not in colls and not c.objects and not c.children]:
        bpy.data.collections.remove(c)
    for k in ("meshes", "materials", "images", "node_groups", "textures", "cameras", "lights"):
        coll = getattr(bpy.data, k)
        for d in [d for d in coll if d not in before[k]]:
            if keep_me is not None and (d is keep_me or (k == "materials" and d in list(keep_me.materials))):
                continue
            if k in ("images", "node_groups") and keep_me is not None and d.users:
                continue
            coll.remove(d)
    bpy.context.view_layer.update()      # drop the removed objects from the view layer


def intake(path, name=None, dims=None, height_m=None, up=None, front=None, kind=None, tool=None, license=None):
    """Import an AI-generated GLB / OBJ / FBX as asset '#<Name>': one mesh in metres, upright, front -Y, pivot at
    the centre of the bottom, transforms applied. One line back. None = not given: a first import uses 'auto' /
    'hardsurface', a re-import the values of the record; dims='file' takes the file's own size back."""
    base = os.path.basename(str(path))
    ext = os.path.splitext(base)[1].lower()
    if ext not in calibrate.IMPORTERS:
        return "intake: %s: unsupported file %s" % (base, ext or path)
    if not os.path.isfile(path):
        return "intake: %s: file missing" % base
    nm = _name(name, path)
    try:
        return _intake(str(path), nm, dims, height_m, up, front, kind, tool, license, ext)
    except ValueError as e:
        return "intake %s: %s" % (nm, e)
    except OSError as e:
        return "intake %s: %s" % (nm, e.strerror or e)


def _intake(path, nm, dims, height_m, up, front, kind, tool, license, ext):
    file_size = isinstance(dims, str) and dims == "file"
    if file_size:
        dims = None
    _check_args(kind or "hardsurface", dims, height_m)
    sha = _sha256(path)
    coll = bpy.data.collections.get(nm)
    old_rec = None
    a = None
    if coll is not None and RECORD in coll:
        a = _asset.resolve("#" + nm)
        old_rec = record(a)
        if old_rec is None:
            raise ValueError("#%s has an unreadable %s record: pass name=" % (nm, RECORD))
        if old_rec.get("sha256") != sha:
            raise ValueError("#%s holds another file (sha256 %s): pass name=" % (nm, str(old_rec.get("sha256"))[:8]))
    elif coll is not None or bpy.data.objects.get(nm) is not None:
        raise ValueError("an object or collection %s exists: pass name=" % nm)
    stored = (old_rec or {}).get("args") or {}   # what the earlier call asked for: omitted values stay
    if not (file_size or dims is not None or height_m is not None):
        dims, height_m = stored.get("dims"), stored.get("height_m")
    up = up or stored.get("up") or "auto"
    front = front or stored.get("front") or "auto"
    kind = kind or stored.get("kind") or (old_rec or {}).get("kind") or "hardsurface"
    fmt = calibrate.IMPORTERS[ext]
    if old_rec:        # same file again: normalise the existing data in place
        obj = _asset_object(coll, nm)
        if obj is None:
            raise ValueError("#%s has no mesh to normalise" % nm)
        me, n_meshes, dropped, nomat = obj.data, old_rec.get("meshes", 1), old_rec.get("dropped", []), \
            old_rec.get("nomaterial_parts", 0)
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3).astype(float)
        Mold = np.asarray(old_rec["matrix"], float)
        inv = np.linalg.inv(Mold)
        co = co @ inv[:3, :3].T + inv[:3, 3]
    else:
        me, n_meshes, dropped, nomat = _import(path, nm)
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3).astype(float)
        inv, obj = np.eye(4), None
    try:
        defaults = bool(old_rec and old_rec.get("gltf_defaults"))
        if fmt == "gltf":
            defaults = _reset_gltf_defaults(me) or defaults
        f, dec, unit, M, longest, tris = _decide(co, me, up, front, dims, height_m, nm)
        import mathutils
        me.transform(mathutils.Matrix((M @ inv).tolist()))
        me.update()
        if obj is None:
            obj = bpy.data.objects.new(nm, me)
            coll = bpy.data.collections.new(nm)
            bpy.context.scene.collection.children.link(coll)
            coll.objects.link(obj)
            bpy.context.view_layer.update()
            a = _asset.resolve("#" + nm)
        rec = dict(old_rec or {})
        rec.update({
            "file": os.path.basename(path), "path": os.path.abspath(path), "sha256": sha, "format": fmt,
            "tool": tool if tool is not None else rec.get("tool"),
            "license": license if license is not None else rec.get("license"),
            "kind": kind, "matrix": M.tolist(), "up": f["up"], "front": f["front"], "ties": f["ties"],
            "front_hint": f["front_hint"], "size": dec, "unit": unit, "tris_in": tris, "meshes": n_meshes,
            "textured": _textured(me), "gltf_defaults": defaults, "dropped": dropped,
            "nomaterial_parts": nomat,
            "args": {"dims": None if dims is None else np.asarray(dims, float).tolist(), "height_m": height_m,
                     "up": up, "front": front, "kind": kind}})
        a.holder[RECORD] = json.dumps(rec, sort_keys=True)
        _config(a)
    except BaseException:
        if not old_rec:
            _discard(me, obj, coll if obj is not None else None)
        raise
    return _line(nm, tris, n_meshes, dec, longest, f, rec.get("tool"), defaults, dropped, nomat)
