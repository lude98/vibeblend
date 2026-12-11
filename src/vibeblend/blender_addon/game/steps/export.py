"""export: an engine adapter writes into a staging folder; the reimport check (bake worker, fresh scene: dimensions,
triangles, slots, UV channels, collision, sockets) and the file check (normals and tangents per corner straight
from the files, bitangent sign included) must pass; then the files go to the export folder with manifest.json.
A failed check publishes nothing (the step rolls back). Keys: export/<engine>."""
import contextlib
import json
import os
import shutil
import time

import bpy
import numpy as np
from mathutils import Matrix

from .. import engines, facets, filecheck, ids, ledger, meshopt, raster, skelcheck, step, texcomp, texset, txn, worker
from ..step import Finding
from ..worker_main import file_hash, read_json, write_json
from . import collision
from . import lod as lodstep
from .pivot import matrix as pivot_matrix

REIMPORT_BUDGET_S = 120.0
TOL_DIMS_M, TOL_NORMAL_DEG, TOL_TANGENT_DEG = 0.001, 1.0, 2.0
COLLISION_PREFIXES = ("UCX_", "UBX_", "USP_", "UCP_")


class _FileUnreadable(Exception):
    """A file reader (filecheck) raised on parse: the original is the __cause__."""


def _read_file(fn, *args):
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001 - whatever a parser raises on a broken file
        raise _FileUnreadable() from e


def _m(mat):
    return [round(v, 5) + 0.0 for row in mat for v in row]


def _r(v):
    return [round(float(x), 5) for x in v]


def _local_coords(obj, inv):
    me = obj.data
    co = np.empty(len(me.vertices) * 3, np.float64)
    me.vertices.foreach_get("co", co)
    m = np.array(inv @ obj.matrix_world, np.float64)
    co = co.reshape(-1, 3)
    return co @ m[:3, :3].T + m[:3, 3]


AXES = {"+x": (0, 1.0), "-x": (0, -1.0), "+y": (1, 1.0), "-y": (1, -1.0), "+z": (2, 1.0), "-z": (2, -1.0)}


def expect(m, sm, cols, socks, pivot, lods=(), alpha=None):
    """What the engine must show for mesh m, pivot-relative in Blender coordinates (metres, Z up): bounds, triangles,
    UV channels, slots, socket positions, LOD levels (name, triangles, bounds, screen size, distance), and per
    collision body its bounds, its centre and the first hit of a ray from outside along each axis line through that
    centre, against all bodies of the mesh (what an engine trace meets); the hit is the coordinate on that axis,
    pivot-relative (None when the line misses). alpha: {slot material: [mode, cutoff]} of the see-through sets; the
    key 'alpha' lists the non-opaque slots of this mesh and is left out when there are none."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    inv = pivot.inverted()
    co = _local_coords(sm, inv)
    me = sm.data
    me.calc_loop_triangles()
    out = {"bbox": [_r(co.min(0)), _r(co.max(0))], "tris": len(me.loop_triangles), "uvs": len(me.uv_layers),
           "slots": [s.material.name for s in sm.material_slots if s.material],
           "sockets": {s.name: _r(inv @ s.matrix_world.translation) for s in socks}, "collision": {}, "lods": []}
    see = {s: v for s, v in (alpha or {}).items() if s in out["slots"] and v and v[0] != "opaque"}
    if see:
        out["alpha"] = {s: list(v) for s, v in see.items()}
    for o, lv in lods:
        lc = _local_coords(o, inv)
        out["lods"].append({"name": o.name, "tris": sum(len(p.vertices) - 2 for p in o.data.polygons),
                            "bbox": [_r(lc.min(0)), _r(lc.max(0))], "screen": lv["screen"],
                            "distance_m": lv.get("distance_m"), "error_m": lv["error_m"]})
    verts, polys, bodies = [], [], []
    for c in cols:
        cc = _local_coords(c, inv)
        polys += [tuple(len(verts) + i for i in p.vertices) for p in c.data.polygons]
        verts += [Vector(v) for v in cc]
        bodies.append(cc)
    if not bodies:
        return out
    tree = BVHTree.FromPolygons(verts, polys)
    far = 2.0 * max(float(np.abs(b).max()) for b in bodies) + 1.0
    for i, (c, cc) in enumerate(zip(cols, bodies)):
        centre = (cc.min(0) + cc.max(0)) / 2.0
        rays = {}
        for name, (ax, sign) in AXES.items():
            o = Vector(centre)
            o[ax] = sign * far
            d = Vector((0.0, 0.0, 0.0))
            d[ax] = -sign
            hit = tree.ray_cast(o, d)[0]
            rays[name] = None if hit is None else round(float(hit[ax]), 5)
        out["collision"][engines.collision_name(m, i, c.name)] = {"bbox": [_r(cc.min(0)), _r(cc.max(0))],
                                                                 "center": _r(centre), "rays": rays}
    return out


def digest(files):
    """Identity of a published export: blake2b over the sorted file names and hashes."""
    import hashlib
    h = hashlib.blake2b(digest_size=16)
    for f in sorted(files):
        h.update(f"{f}:{files[f]}\n".encode())
    return h.hexdigest()


def default_out(a, engine):
    """<blend dir>/export/<engine>/<Asset>/, for an unsaved file inside its (temporary) ledger folder."""
    base = os.path.dirname(bpy.data.filepath) if bpy.data.filepath else ledger.current().root
    return os.path.join(base, "export", engine, a.name)


def out_folder(a, engine, call, rec):
    """Where an export call publishes: the call's out, else the one an earlier call gave (kept in the step record),
    else the default (recomputed: it follows a save). Export._out and the permission guard both use it."""
    data = (rec or {}).get("data") or {}
    if (call or {}).get("out"):
        return call["out"]
    if data.get("out_explicit") and data.get("out"):
        return data["out"]
    return default_out(a, engine)


def _images(objs):
    out = []
    for o in objs:
        for s in o.material_slots:
            nt = s.material.node_tree if s.material else None
            for n in (nt.nodes if nt else []):
                if n.type == "TEX_IMAGE" and n.image is not None and n.image not in out:
                    out.append(n.image)
    return out


@contextlib.contextmanager
def _named_textures(images, stage):
    """Copies of the images' files named <image name>.<ext> in stage, a tiled (UDIM) image's tiles as
    <image name>.<1001 + k>.<ext> (Unreal's UDIM naming); the images point at them during the export (store files
    are named by hash, and the exporters name textures after the file). Yields (files, missing)."""
    old, files, missing = [], [], []
    try:
        for img in images:
            src = bpy.path.abspath(img.filepath)
            ext = os.path.splitext(src)[1].lower()
            if img.source == "TILED":
                tiles = [(t.number, src.replace("<UDIM>", str(t.number))) for t in img.tiles]
                lost = [p for _n, p in tiles if not os.path.isfile(p)]
                if lost:
                    missing.append((img.name, lost[0]))
                    continue
                for num, p in tiles:
                    files.append(os.path.join(stage, f"{img.name}.{num}{ext}"))
                    shutil.copyfile(p, files[-1])
                old.append((img, img.filepath))
                img.filepath = os.path.join(stage, f"{img.name}.<UDIM>{ext}")
                continue
            if not os.path.isfile(src):
                missing.append((img.name, src))
                continue
            dst = os.path.join(stage, img.name + ext)
            shutil.copyfile(src, dst)
            old.append((img, img.filepath))
            img.filepath = dst
            files.append(dst)
        yield files, missing
    finally:
        for img, fp in old:
            img.filepath = fp


# attribute data type -> (Blender data field, components, numpy dtype)
_ATTR = {"FLOAT": ("value", 1, np.float32), "INT": ("value", 1, np.int32), "FLOAT_VECTOR": ("vector", 3, np.float32),
         "FLOAT_COLOR": ("color", 4, np.float32), "BYTE_COLOR": ("color", 4, np.float32),
         "BOOLEAN": ("value", 1, np.bool_), "INT8": ("value", 1, np.int8), "FLOAT2": ("vector", 2, np.float32),
         "INT32_2D": ("value", 2, np.int32), "QUATERNION": ("value", 4, np.float32),
         "FLOAT4X4": ("value", 16, np.float32)}
# custom normals re-encoded per fan (_set_normals without free normals) move by up to ~0.2 deg
NORMAL_COPY_DEG, TANGENT_COPY_DEG, COPY_TOL = 0.5, 0.5, 1e-6


class Optimized(dict):
    """{object name: reordered temporary Mesh}; .acmr: {object name: (before, after)} for every mesh object,
    .skipped: {object name: reason} where the own mesh is exported."""

    def __init__(self):
        super().__init__()
        self.acmr = {}
        self.skipped = {}  # object name -> why its own mesh is exported


def _get(coll, field, comps, dtype, n):
    a = np.empty(n * comps, dtype)
    coll.foreach_get(field, a)
    return a.reshape(n, comps) if comps > 1 else a


def _set(coll, field, arr):
    coll.foreach_set(field, np.ascontiguousarray(arr).ravel())


def _set_normals(new, cn):
    """Corner normals cn (float32, in new's corner order) as new's custom normals, bit for bit: as free normals (a
    FLOAT_VECTOR custom_normal on the corners). MikkTSpace then gets the mesh's own input at every corner and gives
    its tangents. normals_split_custom_set would re-encode them per fan (int16 angles in the copy's own fan spaces):
    some thousandths of a degree off, which a fan whose triangle tangents almost cancel (a decimated level) turns
    into a degree of tangent. That stays the fallback where this Blender has no free normals."""
    nl = len(new.loops)
    try:
        at = new.attributes.new("custom_normal", "FLOAT_VECTOR", "CORNER")
    except RuntimeError:  # a reserved name
        at = None
    if at is not None:
        _set(at.data, "vector", cn)
        new.update()
        if new.has_custom_normals and np.array_equal(_get(new.corner_normals, "vector", 3, np.float32, nl), cn):
            return
        new.attributes.remove(new.attributes["custom_normal"])  # a plain attribute here: no free normals
    new.normals_split_custom_set(cn.tolist())


def _copy_attributes(me, new, vperm, poly_order, loop_perm, remap, uv_names):
    """Every attribute of me on new (not the custom normals: set separately), permuted by its domain; "" or why something cannot be carried over."""
    nv, ne = len(me.vertices), len(me.edges)
    old_e = _get(me.edges, "vertices", 2, np.int32, ne).astype(np.int64)
    new_e = _get(new.edges, "vertices", 2, np.int32, len(new.edges)).astype(np.int64)

    def key(vs):
        return np.minimum(vs[:, 0], vs[:, 1]) * nv + np.maximum(vs[:, 0], vs[:, 1])
    old_k = key(remap[old_e])
    idx = np.argsort(old_k, kind="stable")
    pos = np.searchsorted(old_k[idx], key(new_e))
    eperm = idx[np.minimum(pos, max(ne - 1, 0))] if ne else idx
    if len(new_e) != ne or (ne and (old_k[eperm] != key(new_e)).any()):
        return "edges differ"
    perms = {"POINT": vperm, "EDGE": eperm, "FACE": poly_order, "CORNER": loop_perm}
    counts = {"POINT": nv, "EDGE": ne, "FACE": len(me.polygons), "CORNER": len(me.loops)}
    for at in me.attributes:
        if at.name.startswith(".") or at.name in ("position", "sharp_face", "custom_normal") or at.domain not in perms:
            continue
        if at.domain == "CORNER" and at.name in uv_names:
            continue
        if at.data_type not in _ATTR:
            return f"attribute {at.name} ({at.data_type}) cannot be carried over"
        field, comps, dtype = _ATTR[at.data_type]
        got = new.attributes.get(at.name)
        if got is None or got.domain != at.domain or got.data_type != at.data_type:
            if got is not None:
                new.attributes.remove(got)
            got = new.attributes.new(at.name, at.data_type, at.domain)
        arr = _get(at.data, field, comps, dtype, counts[at.domain])
        _set(got.data, field, arr[perms[at.domain]])
    return ""


def _reorder(obj, name, skinned=False):
    """(reordered copy of obj.data or None, ACMR before, ACMR after, why not). None: nothing to gain or the mesh cannot be
    carried over attribute for attribute (the original is exported). Polygons stay polygons with their own corner
    order (windings and normals keep their meaning; the exporters triangulate as before): the polygons go in the order
    of their first triangle, vertices by first use."""
    me = obj.data
    me.calc_loop_triangles()
    nt, nv, npoly, nl = len(me.loop_triangles), len(me.vertices), len(me.polygons), len(me.loops)
    if nt == 0:
        return None, 0.0, 0.0, "no triangles"
    tri = _get(me.loop_triangles, "vertices", 3, np.int32, nt).astype(np.int64)
    if me.shape_keys:  # the copy would lose the morph targets
        return None, meshopt.acmr(tri), meshopt.acmr(tri), "shape keys"
    if skinned and obj.vertex_groups:  # a jointed prop's mesh: the copy would lose the weights
        return None, meshopt.acmr(tri), meshopt.acmr(tri), "vertex groups"
    tp = _get(me.loop_triangles, "polygon_index", 1, np.int32, nt).astype(np.int64)
    before = meshopt.acmr(tri)
    co = _get(me.vertices, "co", 3, np.float32, nv).astype(np.float64)
    order, remap = meshopt.optimize(tri, co)
    uniq, first = np.unique(tp[order], return_index=True)
    poly_order = np.concatenate([uniq[np.argsort(first, kind="stable")], np.setdiff1d(np.arange(npoly), uniq)])
    vperm = np.argsort(remap, kind="stable")  # new vertex -> old vertex
    start = _get(me.polygons, "loop_start", 1, np.int32, npoly).astype(np.int64)
    total = np.diff(np.append(start, nl))  # polygons own consecutive corner ranges
    ts, tt = start[poly_order], total[poly_order]
    off = np.cumsum(tt) - tt
    loop_perm = np.repeat(ts - off, tt) + np.arange(nl)
    old_vi = _get(me.loops, "vertex_index", 1, np.int32, nl).astype(np.int64)
    new_vi = remap[old_vi[loop_perm]].tolist()
    offs = off.tolist()
    faces = [new_vi[o:o + n] for o, n in zip(offs, tt.tolist())]
    new = bpy.data.meshes.new(name)
    try:
        new.from_pydata(co[vperm].tolist(), [], faces)
        new.update(calc_edges=True)
        if len(new.loops) != nl or len(new.polygons) != npoly or len(new.edges) != len(me.edges):
            raise ValueError("topology differs")
        for m in me.materials:
            new.materials.append(m)
        smooth = _get(me.polygons, "use_smooth", 1, np.bool_, npoly)
        _set(new.polygons, "use_smooth", smooth[poly_order])
        uv_names = [u.name for u in me.uv_layers]
        for u in me.uv_layers:
            nu = new.uv_layers.new(name=u.name)
            _set(nu.data, "uv", _get(u.data, "uv", 2, np.float32, nl)[loop_perm])
        for k, u in enumerate(me.uv_layers):
            if u.active:
                new.uv_layers.active_index = k
            if u.active_render:
                new.uv_layers[k].active_render = True
        why = _copy_attributes(me, new, vperm, poly_order, loop_perm, remap, uv_names)
        if why:
            raise ValueError(why)
        ca = me.color_attributes
        if ca.active_color_name:
            new.color_attributes.active_color_name = ca.active_color_name
        if ca.render_color_index >= 0 and len(new.color_attributes):
            new.color_attributes.render_color_index = ca.render_color_index
        if me.has_custom_normals:
            _set_normals(new, _get(me.corner_normals, "vector", 3, np.float32, nl)[loop_perm])
        new.update()
        new.calc_loop_triangles()
        ntri = _get(new.loop_triangles, "vertices", 3, np.int32, len(new.loop_triangles)).astype(np.int64)
        after = meshopt.acmr(ntri)
        if after > before:
            raise ValueError("no gain")
        if "UVMap" in me.uv_layers:
            _verify_copy(me, new, loop_perm, name)
    except ValueError as e:
        bpy.data.meshes.remove(new)
        return None, before, before, str(e)
    except Exception:
        bpy.data.meshes.remove(new)
        raise
    return new, before, after, ""


def _verify_copy(me, new, loop_perm, name):
    """The copy shows the same position, UV, normal, tangent and bitangent sign at every corner as the mesh."""
    a, b = filecheck.mesh_corners(me), filecheck.mesh_corners(new)
    bad = []
    if np.abs(a["pos"][loop_perm] - b["pos"]).max() > COPY_TOL or np.abs(a["uv"][loop_perm] - b["uv"]).max() > COPY_TOL:
        bad.append("positions or UVs")
    if filecheck._angles(a["n"][loop_perm], b["n"]).max() > NORMAL_COPY_DEG:
        bad.append("normals")
    td, flips = filecheck._tangent_check(a["t"][loop_perm], b["t"], a["sign"][loop_perm], b["sign"])
    if td > TANGENT_COPY_DEG or flips:
        bad.append("tangents")
    if bad:
        raise txn.TxnFailed(f"reordered copy of {name} differs from the mesh in its {', '.join(bad)}")


@contextlib.contextmanager
def _optimized(objs, skinned=False):
    """Yield {object name: reordered temporary Mesh copy} (vertex-cache and overdraw order, see game/meshopt.py) for
    the mesh objects; objects without a gain are left out. The copies are removed on exit, the objects' own meshes
    stay untouched. Yields an Optimized dict; .acmr holds (before, after) per object."""
    out = Optimized()
    made, aside = [], []
    done = {}  # original data block -> (copy or None, before, after, why): objects sharing a mesh share its copy
    try:
        for o in objs:
            if o.type != "MESH" or o.name in out.acmr:
                continue
            if o.data not in done:
                new, before, after, why = _reorder(o, "~vbopt~" + o.name, skinned)
                done[o.data] = (new, before, after, why)
                if new is not None:
                    made.append(new)
                    # the files name a mesh by its data block: the copy takes the original's name while exporting
                    orig, name = o.data, o.data.name
                    orig.name = "~vbaside~" + name
                    aside.append((orig, name))
                    new.name = name
            new, before, after, why = done[o.data]
            out.acmr[o.name] = (before, after)
            if new is None:
                out.skipped[o.name] = why
            else:
                out[o.name] = new
        yield out
    finally:
        for me in made:
            bpy.data.meshes.remove(me)
        for orig, name in aside:
            orig.name = name


@step.register
class Export(step.Step):
    name = "export"
    version = 1
    pipeline = True
    order = 90
    after = ("merge",)
    params = {"engine": None, "out": None, "compress": None}

    def requires(self, a):
        from .collision import Collision
        from .lod import Lod
        return (self.after + tuple(s for s, c in (("lod", Lod), ("collision", Collision)) if c().applies(a)) +
                (("rig", "skin", "animation") if a.kind == "jointed" else ()))

    def keys(self, a):
        found = {k.split("/", 1)[1] for k in ledger.current().asset(a.uid)["steps"] if k.startswith("export/")}
        found.add(a.config.get("engine") or "unreal")
        return [f"export/{e}" for e in sorted(found)]

    def call_keys(self, a, call):
        return [f"export/{call.get('engine') or a.config.get('engine') or 'unreal'}"]

    def _out(self, ctx, engine):
        """The caller's out, else the one an earlier call gave, else the default (recomputed: it follows a save)."""
        return out_folder(ctx.asset, engine, ctx.call, ctx.rec)

    def input_key(self, ctx):
        a, L = ctx.asset, ctx.ledger
        engine = ctx.key.split("/", 1)[1]
        plan = (L.step(a.uid, "plan") or {}).get("data") or {}
        out = self._out(ctx, engine)
        pieces = [self.name, self.version, engines.VERSION, "%d.%d" % tuple(bpy.app.version[:2]), engine,
                  os.path.normcase(os.path.abspath(out))]
        pieces += [(L.step(a.uid, up) or {}).get("output_digest", "-") for up in self.requires(a)]
        published = ctx.data if ctx.data.get("files") is not None else (ctx.rec.get("data") or {})
        for f in sorted(published.get("files", {})):  # the published files themselves (deleted, replaced by hand)
            p = os.path.join(out, f)
            pieces.append(f + ":" + (facets.file(p) if os.path.isfile(p) else "missing"))
        for m, rec in sorted(plan.get("meshes", {}).items()):
            piv = pivot_matrix(a, m)
            if piv is None:
                pieces.append(m + ":no pivot")
                continue
            inv = piv.inverted()
            pieces.append(json.dumps(_m(piv)))
            for u in rec.get("collision", []) + rec.get("sockets", []):
                o = ids.find(u)
                if o is None:
                    pieces.append(u + ":missing")
                    continue
                pieces += [o.name, facets.geometry(o.data) if o.type == "MESH" else "", json.dumps(_m(inv @ o.matrix_world))]
        if engine == "unreal" and a.config.get("nanite"):  # the manifest tells the import to build Nanite
            pieces.append("nanite")
        try:  # the resolved table: {'ORM': 'normal'} and None give the same files
            table = texcomp.resolve(ctx.params.get("compress"))
        except ValueError:
            table = ctx.params.get("compress")   # run refuses it
        pieces.append("compress:%s:%s" % (json.dumps(table, sort_keys=True, default=str),
                                         a.config.get("platform")))  # the manifest carries both
        prov = _provenance(a)  # an intake asset's record (licence, tool) is in the manifest: a change republishes
        if prov is not None:
            pieces.append("provenance:" + json.dumps(prov, sort_keys=True))
        return facets.combine(*pieces)

    # run ---------------------------------------------------------------------------------------------------
    def run(self, ctx):
        a, L = ctx.asset, ctx.ledger
        engine = ctx.key.split("/", 1)[1]
        adapter = engines.ADAPTERS.get(engine)
        if adapter is None:
            raise txn.TxnFailed(f"unknown engine {engine!r} (unreal, godot)")
        try:
            compress = texcomp.resolve(ctx.params.get("compress"))
        except ValueError as e:
            raise txn.TxnFailed(f"compress: {e}") from None
        plan = ctx.upstream("plan")["data"]
        sms, cols, socks, pivots, lods = {}, {}, {}, {}, {}
        jointed = a.kind == "jointed"
        rig = anim = arm = acts = None
        if jointed:
            rig, anim = ctx.upstream("rig")["data"], ctx.upstream("animation")["data"]
            arm = bpy.data.objects.get(rig["armature"])
            if arm is None:
                raise txn.TxnFailed(f"needs {rig['armature']} (vb.rig)")
            acts = {}
            for clip, c in anim["clips"].items():
                acts[clip] = bpy.data.actions.get(c["action"])
                if acts[clip] is None:
                    raise txn.TxnFailed(f"needs action {c['action']} of clip {clip} (vb.animation)")
        for m, rec in plan["meshes"].items():
            sm = bpy.data.objects.get(m)
            if sm is None:
                raise txn.TxnFailed(f"needs merge ({m} is missing)")
            sms[m] = sm
            cols[m] = [] if jointed else \
                [o for o in (ids.find(u) for u in rec["collision"]) if o is not None] or collision.bodies(a, m)
            socks[m] = [o for o in (ids.find(u) for u in rec["sockets"]) if o is not None]
            pivots[m] = pivot_matrix(a, m)
            lods[m] = lodstep.levels(a, m) if "lod" in self.requires(a) else []
            if engine == "godot" and any(lv.get("distance_m") is None for _o, lv in lods[m]):
                ctx.findings.append(Finding("lod_ortho", "warn", m, f"{m}: LODs left out for Godot (it switches by "
                                            "distance; the camera is orthographic)", None))
                lods[m] = []
        stage_root = os.path.join(L.root, "export_stage")
        shutil.rmtree(stage_root, ignore_errors=True)  # leftovers of a failed export
        stage = os.path.join(stage_root, engine)
        os.makedirs(stage)
        images = _images(sms.values())
        uvd = ((L.step(a.uid, "unwrap") or {}).get("data") or {}).get("uv") or {}
        udim = {t: int(r["tiles"]) for t, r in uvd.items() if int(r.get("tiles") or 1) > 1}  # texset -> UDIM tiles
        scales = ((L.step(a.uid, "merge") or {}).get("data") or {}).get("scales") or {}
        alpha = {f"M_{a.name}_{t}": r["alpha"] for t, r in scales.items() if (r.get("alpha") or ["opaque"])[0] != "opaque"}
        reorder = list(sms.values()) + [o for m in sms for o, _lv in lods[m]]
        # a jointed asset is exported and measured in its rest pose, whatever frame the scene shows
        with _optimized(reorder, jointed) as data, _named_textures(images, stage) as (tex_files, missing), \
                (engines.rest_pose(arm) if jointed else contextlib.nullcontext()):
            for name, path in missing:
                ctx.findings.append(Finding("export_texture", "error", name, f"texture file missing: {path}", None))
            if engine == "unreal":
                models = []
                if jointed:
                    m, sm = next(iter(sms.items()))
                    models.append(os.path.join(stage, adapter.export_skeletal(sm, arm, stage, pivots[m], data=data)))
                    for clip, c in anim["clips"].items():
                        models.append(os.path.join(stage, adapter.export_animation(
                            arm, acts[clip], stage, f"AS_{a.name}_{clip}.fbx", c["frames"], c["fps"])))
                for m, sm in ({} if jointed else sms).items():
                    models += adapter.export(sm, cols[m], socks[m], stage, pivots[m], data=data)
                    for o, _lv in lods[m]:  # one file per level: <mesh>_LOD<n>.fbx, the same pivot
                        models += adapter.export(o, [], [], stage, pivots[m], data=data)
                extra = tex_files + self._dx_normals(a, plan, stage, udim)
            else:
                skel = {}
                if jointed:
                    first = next(iter(anim["clips"].values()), None)
                    skel = {"rig": {"armature": arm, "actions": list(acts.values()), "socket_bones": rig["sockets"],
                                    **({"frames": first["frames"], "fps": first["fps"]} if first else {})}}
                models = adapter.export(list(sms.values()), cols, socks, os.path.join(stage, f"{a.name}.glb"), pivots,
                                        lods={m: [(o, lv["distance_m"]) for o, lv in v] for m, v in lods.items()},
                                        data=data, **skel)
                # textures are embedded; glTF has no height map: Height lies next to the GLB
                extra = [p for p in tex_files if os.path.splitext(os.path.basename(p))[0].endswith("_Height")]
            # the files are checked inside: the FBX check compares corner by corner and needs the copies
            # Unreal sockets of a skeletal mesh live in the manifest only (the FBX has no nodes for them)
            seen = {m: [] for m in sms} if jointed and engine == "unreal" else socks
            checks = self._check(ctx, engine, sms, cols, seen, models, stage, pivots, lods, alpha, data,
                                 (rig, anim) if jointed else None)
            fileacmr = self._file_acmr(models[0]) if engine == "godot" else {}
            for n, (b, af) in data.acmr.items():
                if n in checks:  # [before, after] over Blender vertices; godot: + the GLB's index buffers (split vertices)
                    checks[n]["acmr"] = [round(b, 3), round(af, 3)] + ([round(fileacmr[n], 3)] if n in fileacmr else [])
        if any(f.severity == "error" for f in ctx.findings):
            shutil.rmtree(stage_root, ignore_errors=True)  # the step rolls back: nothing is published
            return f"{engine} reimport fail"
        files = {os.path.basename(p): file_hash(p) for p in models + extra}
        meshes = {}
        for m, sm in sms.items():
            rec = plan["meshes"][m]
            own = {m + ".fbx"} | {o.name + ".fbx" for o, _lv in lods[m]}
            mine = [os.path.basename(p) for p in models if engine != "unreal" or os.path.basename(p) in own]
            meshes[ids.uid(sm)] = {
                "name": m, "files": {f: files[f] for f in mine}, "pivot": rec["pivot"], "install": _m(pivots[m]),
                "group": rec.get("group"), "materials": [s.material.name for s in sm.material_slots if s.material],
                "collision": [engines.collision_name(m, i, c.name) for i, c in enumerate(cols[m])],
                "sockets": [s.name for s in seen[m]], "checks": dict(checks.get(m, {}), reimport="pass",
                              **({"meshopt": "skipped: " + data.skipped[m]} if jointed and m in data.skipped else {})),
                "expect": expect(m, sm, cols[m], seen[m], pivots[m], lods[m], alpha),
                "lods": [{"name": o.name, "file": o.name + ".fbx" if engine == "unreal" else os.path.basename(models[0]),
                          "tris": lv["tris"], "error_m": lv["error_m"], "screen": lv["screen"],
                          "distance_m": lv.get("distance_m"), "source": lv["source"]} for o, lv in lods[m]]}
        explicit = bool(ctx.call.get("out")) or bool((ctx.rec.get("data") or {}).get("out_explicit"))
        ctx.data.update(engine=engine, out=self._out(ctx, engine), out_explicit=explicit, stage=stage, files=files,
                        checks=checks, scales=scales,
                        meshes=meshes, textures={os.path.basename(p): files[os.path.basename(p)] for p in extra},
                        nanite=bool(engine == "unreal" and a.config.get("nanite")), udim=udim, compress=compress,
                        platform=a.config.get("platform"),
                        lightmap=dict(((L.step(a.uid, "merge") or {}).get("data") or {}).get("lightmap") or {}))
        if jointed:
            m = next(iter(sms))
            inv = pivots[m].inverted()
            ctx.data["skeleton"] = {
                "mesh": rig["mesh"], "root": rig["root"], "bones": rig["bones"], "joints": rig["joints"],
                "sockets": {s.name: {"bone": rig["sockets"].get(s.name), "matrix": _m(inv @ s.matrix_world)}
                            for s in socks[m]}}
            ctx.data["animations"] = {
                clip: {"name": c["action"], "file": f"AS_{a.name}_{clip}.fbx" if engine == "unreal" else None,
                       "frames": c["frames"], "fps": c["fps"], "length": round((c["frames"][1] - c["frames"][0]) / c["fps"], 4),
                       "loop": c["loop"], "samples": c["samples"]} for clip, c in anim["clips"].items()}
        n_col = sum(len(v) for v in cols.values())
        n_sock = sum(len(v) for v in socks.values())
        n_lod = sum(len(v) for v in lods.values())
        if jointed:
            n_anim = len(anim["clips"])
            if engine == "unreal":
                return (f"unreal {next(iter(sms))}.fbx, {n_anim} AS_ FBX, {n_sock} sockets, reimport pass")
            return (f"godot 1 GLB, 1 skeletal mesh, {len(rig['bones'])} bones, {n_anim} animation{'s' if n_anim != 1 else ''}, "
                    f"{n_sock} sockets, reimport pass")
        if engine == "unreal":
            return (f"unreal {len(sms)} base FBX, " + (f"{n_lod} LOD FBX, " if n_lod else "") +
                    f"{n_col} UCX, {n_sock} sockets, reimport pass")
        return (f"godot 1 GLB, {len(sms)} meshes, " + (f"{n_lod} LODs, " if n_lod else "") +
                f"{n_col} collision, {n_sock} sockets, reimport pass")

    def _dx_normals(self, a, plan, stage, tiles=None):
        """Unreal reads normal maps DirectX-style: one copy per texture set (per UDIM tile: <name>_DX.<1001 + k>)
        with the green channel inverted."""
        out = []
        for t in plan["texsets"]:
            name = texset.image_name(a, t, "Normal")
            n = int((tiles or {}).get(t) or 1)
            for suffix in ([""] if n == 1 else [f".{1001 + k}" for k in range(n)]):
                src = os.path.join(stage, name + suffix + ".png")
                if os.path.isfile(src):
                    arr = raster.load(src)
                    arr[..., 1] = 1.0 - arr[..., 1]
                    out.append(raster.save(os.path.join(stage, name + "_DX" + suffix + ".png"), arr, bits=8))
        return out

    @staticmethod
    def _file_acmr(glb_path):
        """{mesh name: ACMR of the GLB's index buffers}: per primitive, triangle-weighted, over the file's vertices (what
        vb_meta.gd measures in Godot)."""
        out = {}
        for name, bufs in filecheck.glb_indices(glb_path).items():
            tris = sum(len(b) // 3 for b in bufs)
            if tris:
                out[name] = sum(meshopt.acmr(b.reshape(-1, 3)) * (len(b) // 3) for b in bufs) / tris
        return out

    def _check(self, ctx, engine, sms, cols, socks, models, stage, pivots, lods=None, alpha=None, opt=None, skel=None):
        a = ctx.asset
        opt = opt or {}

        def err(where, text):
            ctx.findings.append(Finding("reimport", "error", where, "reimport: " + text, None))

        payload = {"files": models}
        if skel:  # the skeleton is read in the same job: the SK_ file and the AS_ files (GLB: the one file)
            rig, anim = skel
            fps = next((c["fps"] for c in anim["clips"].values()), bpy.context.scene.render.fps)
            payload["rig"] = {"files": models, "fps": fps,
                              "clips": {c["action"]: list(c["samples"]) for c in anim["clips"].values()},
                              "names": {p: c["action"] for p in models[1:] for k, c in anim["clips"].items()
                                        if os.path.basename(p) == f"AS_{a.name}_{k}.fbx"}}
        try:
            jid = worker.submit("reimport", payload, set(), a.uid,
                                facets.combine(*(file_hash(p) for p in models), *([json.dumps(payload["rig"], sort_keys=True)] if skel else [])),
                                "read")
        except worker.JobConflict as e:
            err(a.name, str(e))
            return {}
        s = worker.wait(jid, REIMPORT_BUDGET_S)
        if s["state"] != "ready":
            err(a.name, f"job {jid} {s['state']} {s.get('error') or ''}".strip())
            return {}
        report = read_json(worker.output_path(s, "report"), {})
        worker.mark(jid, "done")
        checks = {}
        if skel:
            why = []
            try:
                self._check_skeleton(engine, skel, models, report.get("rig"), a.name, lambda _where, text: why.append(text))
            except _FileUnreadable as e:   # a file reader raised: the file is the finding
                why.append(f"file unreadable: {type(e.__cause__).__name__}: {e.__cause__}")
            except Exception as e:  # noqa: BLE001 - a bug of the check is a finding too, not a crash of the step
                why.append(f"check error: {type(e).__name__}: {e}")
            ctx.data["skeleton_check"] = "fail" if why else "pass"
            if why:
                err(a.name, f"reimport fail ({'; '.join(why[:2])}{'; ...' if len(why) > 2 else ''})")
        glb = filecheck.glb_corners(models[0]) if engine == "godot" else None
        if engine == "godot":  # the GLB's alphaMode of every material of the meshes
            got = engines.godot.alpha_modes(models[0])
            for m, sm in sms.items():
                for s in sm.material_slots:
                    n = s.material.name if s.material else None
                    mode, cut = (alpha or {}).get(n) or ("opaque", 0.5)
                    glb_cut = got.get(n, [None, None])[1]
                    glb_cut = 0.5 if glb_cut is None else glb_cut     # glTF's default alphaCutoff
                    want = {"opaque": "OPAQUE", "mask": "MASK", "blend": "BLEND"}.get(mode, "OPAQUE")
                    if n and n in got and got[n][0] != want:
                        err(m, f"{n}: glTF alphaMode {got[n][0]}, expected {want}")
                    elif want == "MASK" and n in got and abs(glb_cut - cut) > 0.01:
                        err(m, f"{n}: glTF alphaCutoff {glb_cut}, expected {cut}")
        for m, sm in sms.items():
            fname = f"{m}.fbx" if engine == "unreal" else os.path.basename(models[0])
            frame = pivots[m].inverted() if engine == "unreal" or a.kind == "jointed" else Matrix.Identity(4)  # where the file puts things
            self._check_objects(engine, m, sm, report.get(fname, []), cols[m], socks[m], err, frame)
            if engine == "unreal":
                data = filecheck.fbx_corners(os.path.join(stage, fname)).get(m)
                c = filecheck.compare(opt.get(m, sm.data), data, None, "corner") if data else None
            else:
                data = glb.get(m)
                c = filecheck.compare(sm.data, data, filecheck.YUP, "vertex") if data else None
            if c is None:
                err(m, "no mesh data in the file")
                continue
            checks[m] = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in c.items()}
            if c["normal_deg"] > TOL_NORMAL_DEG:
                err(m, f"normals differ by {c['normal_deg']:.2f} deg")
            if c["tangent_deg"] > TOL_TANGENT_DEG:
                err(m, f"tangents differ by {c['tangent_deg']:.2f} deg")
            if c["sign_errors"]:
                err(m, f"{c['sign_errors']} corners with a flipped bitangent sign")
            if c["unmatched"]:
                err(m, f"{c['unmatched']} file vertices match no corner")
            for o, _lv in (lods or {}).get(m, []):
                self._check_lod(engine, m, o, stage, models, report, glb, frame, err, checks, opt)
        return checks

    @staticmethod
    def _check_skeleton(engine, skel, models, got, name, err):
        """Skeleton, weights and clips of the files: the file level (units, node scales, takes; joints, influences,
        animations) and the reimport (bone hierarchy, rest heads, sampled motions) against the rig and clips."""
        rig, anim = skel
        clips = {c: {"name": r["action"], "length": round((r["frames"][1] - r["frames"][0]) / r["fps"], 4),
                     "loop": r["loop"], "samples": r["samples"], "fps": r["fps"]} for c, r in anim["clips"].items()}
        if engine == "unreal":
            base = os.path.basename(models[0])
            files = {f: _read_file(filecheck.fbx_skeleton, f) for f in models}
            want_clusters = sum(1 for b in rig["bones"].values() if b.get("group"))
            if files[models[0]]["clusters"] != want_clusters:
                err(name, f"{base}: {files[models[0]]['clusters']} skin clusters, expected {want_clusters} (a bone lost its weights)")
            for f, sk in files.items():   # centimetres: Unreal imports a skeleton in metres badly (engines/unreal.py)
                if abs(sk["unit_scale"] - 1.0) > 1e-6:
                    err(name, f"{os.path.basename(f)}: unit scale {sk['unit_scale']}, expected 1.0 (centimetres)")
                for n, node in sk["nodes"].items():
                    worst = max(node["scale"], key=lambda v: abs(v - 1.0))
                    if abs(worst - 1.0) > 1e-4:
                        err(name, f"{os.path.basename(f)}: node {n} scale {float(worst)}, expected 1")
                if f != models[0] and len(sk["takes"]) != 1:
                    err(name, f"{os.path.basename(f)}: {len(sk['takes'])} takes, expected 1")
            for c, want in clips.items():
                f = next((p for p in models[1:] if os.path.basename(p) == f"AS_{name}_{c}.fbx"), None)
                takes = files[f]["takes"] if f else {}
                if len(takes) == 1 and abs(next(iter(takes.values())) - want["length"]) > 1.0 / want["fps"]:
                    err(name, f"{os.path.basename(f)}: take {next(iter(takes.values())):.3f} s, expected {want['length']:.3f} s")
        else:
            base = os.path.basename(models[0])
            sk = _read_file(filecheck.glb_skins, models[0])
            if sk["unweighted"]:
                err(name, f"{base}: {sk['unweighted']} vertices without weight")
            if sorted(sk["joints"]) != sorted(rig["bones"]):
                err(name, f"{base}: joints {sorted(sk['joints'])}, expected {sorted(rig['bones'])}")
            if sk["max_influences"] != 1:  # 13.1 skins rigidly (and a glTF reader keeps at most 4)
                err(name, f"{base}: {sk['max_influences']} influences per vertex, expected 1 (rigid)")
            an = _read_file(filecheck.glb_animations, models[0])
            for c, want in clips.items():
                if want["name"] not in an:
                    err(name, f"{base}: animation {want['name']} missing")
                elif abs(an[want["name"]]["duration"] - want["length"]) > 1.0 / want["fps"]:
                    err(name, f"{base}: animation {want['name']} {an[want['name']]['duration']:.3f} s, expected {want['length']:.3f} s")
        for line in skelcheck.compare({"root": rig["root"], "bones": rig["bones"]}, clips, got or {"bones": {}, "clips": {}},
                                      scale=False, loop=False):
            err(name, f"{base}: {line}")

    def _check_lod(self, engine, m, o, stage, models, report, glb, frame, err, checks, opt=None):
        """A level as the importer sees it: one render mesh (Unreal: its own file), triangles, slots, UV channels,
        bounds of the level itself, normals and tangents per corner."""
        n = o.name
        fname = f"{n}.fbx" if engine == "unreal" else os.path.basename(models[0])
        objs = report.get(fname, [])
        by = {x["name"]: x for x in objs}
        mesh = by.get(n)
        if mesh is None or mesh["type"] != "MESH":
            err(m, f"LOD {n} missing")
            return
        if engine == "unreal":
            renders = [x for x in objs if x["type"] == "MESH"]
            if len(renders) != 1:
                err(m, f"{len(renders)} meshes in {fname} (expected 1)")
        tris = sum(len(p.vertices) - 2 for p in o.data.polygons)
        if mesh["tris"] != tris:
            err(m, f"LOD {n}: {mesh['tris']} tris vs {tris}")
        if mesh["slots"] != len(o.material_slots):
            err(m, f"LOD {n}: {mesh['slots']} material slots vs {len(o.material_slots)}")
        if mesh["uvs"] != len(o.data.uv_layers):
            err(m, f"LOD {n}: {mesh['uvs']} UV channels vs {len(o.data.uv_layers)}")
        if mesh.get("bbox") and len(o.data.vertices):
            co = np.empty(len(o.data.vertices) * 3, dtype=np.float64)
            o.data.vertices.foreach_get("co", co)
            mw = np.array(frame @ o.matrix_world, dtype=np.float64)
            w = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
            if (np.abs(np.array(mesh["bbox"][0]) - w.min(0)).max() > TOL_DIMS_M
                    or np.abs(np.array(mesh["bbox"][1]) - w.max(0)).max() > TOL_DIMS_M):
                err(m, f"LOD {n}: placement differs")
        if engine == "unreal":
            data = filecheck.fbx_corners(os.path.join(stage, fname)).get(n)
            c = filecheck.compare((opt or {}).get(n, o.data), data, None, "corner") if data else None
        else:
            data = glb.get(n)
            c = filecheck.compare(o.data, data, filecheck.YUP, "vertex") if data else None
        if c is None:
            err(m, f"LOD {n}: no mesh data in the file")
            return
        checks[n] = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in c.items()}
        if c["normal_deg"] > TOL_NORMAL_DEG:
            err(m, f"LOD {n}: normals differ by {c['normal_deg']:.2f} deg")
        if c["tangent_deg"] > TOL_TANGENT_DEG:
            err(m, f"LOD {n}: tangents differ by {c['tangent_deg']:.2f} deg")
        if c["sign_errors"] or c["unmatched"]:
            err(m, f"LOD {n}: {c['sign_errors']} flipped bitangent signs, {c['unmatched']} unmatched vertices")

    def _check_objects(self, engine, m, sm, objs, cols, socks, err, frame):
        by = {o["name"]: o for o in objs}

        def far(got, want):
            return max(abs(x - y) for x, y in zip(got, want)) > TOL_DIMS_M

        def fmt(v):
            return "(" + ", ".join(f"{x:.3f}" for x in v) + ")"
        mesh = by.get(m)
        if mesh is None or mesh["type"] != "MESH":
            err(m, "render mesh missing")
            return
        if engine == "unreal":
            renders = [o for o in objs if o["type"] == "MESH" and not o["name"].startswith(COLLISION_PREFIXES)]
            if len(renders) != 1:
                err(m, f"{len(renders)} render meshes in {m}.fbx (expected 1)")
        want = [round(v, 6) for v in sm.dimensions]
        if max(abs(x - y) for x, y in zip(mesh["dims"], want)) > TOL_DIMS_M:
            err(m, f"dims {tuple(round(v, 4) for v in mesh['dims'])} vs {tuple(round(v, 4) for v in want)}")
        tris = sum(len(p.vertices) - 2 for p in sm.data.polygons)
        if mesh["tris"] != tris:
            err(m, f"{mesh['tris']} tris vs {tris}")
        if mesh["slots"] != len(sm.material_slots):
            err(m, f"{mesh['slots']} material slots vs {len(sm.material_slots)}")
        if mesh["uvs"] != len(sm.data.uv_layers):
            err(m, f"{mesh['uvs']} UV channels vs {len(sm.data.uv_layers)}")
        if mesh.get("bbox") and len(sm.data.vertices):
            co = np.empty(len(sm.data.vertices) * 3, dtype=np.float64)
            sm.data.vertices.foreach_get("co", co)
            mw = np.array(frame @ sm.matrix_world, dtype=np.float64)
            w = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
            lo, hi = w.min(0), w.max(0)
            if far(mesh["bbox"][0], lo) or far(mesh["bbox"][1], hi):
                err(m, f"placement: bounds {fmt(mesh['bbox'][0])}-{fmt(mesh['bbox'][1])} vs {fmt(lo)}-{fmt(hi)}")
        for i, c in enumerate(cols):
            n = engines.collision_name(m, i, c.name)
            if engine == "godot":
                n += engines.godot._suffix(n)
            if n not in by:
                err(m, f"collision {n} missing")
            elif far(by[n]["loc"], (frame @ c.matrix_world).translation):
                err(m, f"collision {n} at {fmt(by[n]['loc'])} vs {fmt((frame @ c.matrix_world).translation)}")
        for s in socks:
            if s.name not in by:
                err(m, f"socket {s.name} missing")
            elif far(by[s.name]["loc"], (frame @ s.matrix_world).translation):
                err(m, f"socket {s.name} at {fmt(by[s.name]['loc'])} vs {fmt((frame @ s.matrix_world).translation)}")

    def undo_files(self, r):
        """vb.rollback of an export: the folder's files and this export's manifest entry as they were before it."""
        L = ledger.current()
        out = r["out"]
        for f, h in r["files"].items():
            p = os.path.join(out, f)
            src = L.store.path(h) if h else None
            if h is None:
                if os.path.isfile(p):
                    os.remove(p)
            elif src is not None and os.path.isfile(src):
                os.makedirs(out, exist_ok=True)  # the folder may be gone since
                tmp = p + ".vbtmp"
                shutil.copyfile(src, tmp)
                os.replace(tmp, p)
        man_path = os.path.join(out, "manifest.json")
        if r["entry"] is None and not os.path.isfile(man_path):
            return
        man = read_manifest(man_path)
        if r["entry"] is None:
            man["exports"].pop(r["key"], None)
        else:
            man["exports"][r["key"]] = r["entry"]
        if man["exports"]:
            os.makedirs(out, exist_ok=True)
            write_json(man_path, man)
        elif os.path.isfile(man_path):
            os.remove(man_path)

    def after_commit(self, ctx):
        """Checks passed: publish the staged files (temp names, then os.replace) and this export's entry in
        manifest.json. Only files the previous export of the same asset and engine listed, and no other entry
        lists, are removed; other files in the folder stay. A failure raises (the step records 'failed')."""
        d = ctx.data
        out, stage = d["out"], d.pop("stage")
        key = f"{d['engine']}/{ctx.asset.uid}"
        man_path = os.path.join(out, "manifest.json")
        man = read_manifest(man_path)
        prev = man["exports"].get(key, {})
        others = set()
        for k, e in man["exports"].items():
            if k != key:
                others |= entry_files(e)
        try:
            clash = sorted(set(d["files"]) & others)
            if clash:
                raise RuntimeError(f"{', '.join(clash[:3])} belong to another export in that folder; choose another out")
            os.makedirs(out, exist_ok=True)
            names = set(d["files"]) | (entry_files(prev) - others)
            ctx.restore = _previous(out, names, key, prev)
            tmps, done = [], 0
            try:
                for f in d["files"]:
                    t = os.path.join(out, f + ".vbtmp")
                    shutil.copyfile(os.path.join(stage, f), t)
                    tmps.append((t, os.path.join(out, f)))
                for t, dst in tmps:
                    os.replace(t, dst)
                    done += 1
            except OSError as e:
                for t, _dst in tmps:
                    if os.path.exists(t):
                        try:
                            os.remove(t)
                        except OSError:
                            pass
                where = "the folder keeps the previous export" if not done else \
                    f"{done} files were replaced, manifest.json still describes the previous export"
                raise RuntimeError(f"{os.path.basename(e.filename or '') or e}: {e.strerror or e} ({where})") from None
            for f in entry_files(prev) - set(d["files"]) - others:
                p = os.path.join(out, f)
                if _plain(f) and os.path.isfile(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass  # a locked leftover stays; it is no longer listed
            man["exports"][key] = {
                "asset": ctx.asset.name, "asset_uid": ctx.asset.uid, "engine": d["engine"], "source": bpy.data.filepath,
                "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "meshes": d["meshes"], "textures": d["textures"],
                "texture_scales": d.get("scales") or {}, **({"nanite": True} if d.get("nanite") else {}),
                **({"udim": d["udim"]} if d.get("udim") else {}),
                **({"lightmap": d["lightmap"]} if d.get("lightmap") else {}),
                **({"skeleton": d["skeleton"], "animations": d["animations"]} if d.get("skeleton") else {}),
                **({"provenance": src} if (src := _provenance(ctx.asset)) else {}),  # AI imports only; "source" is the .blend
                "compress": d["compress"], "platform": d["platform"],
                "export": {"files": dict(d["files"]), "digest": digest(d["files"])},
                "checks": {"reimport": "pass", "meta": "not_run", "material": "not_run", "channels": "not_run",
                           **({"skeleton": d["skeleton_check"]} if d.get("skeleton_check") else {})}}
            write_json(man_path, man)
        except RuntimeError as e:
            raise RuntimeError(f"publish to {out} failed: {e}") from None
        finally:
            shutil.rmtree(os.path.dirname(stage), ignore_errors=True)


def _provenance(asset):
    from .. import intake  # late: intake imports the steps package
    return intake.manifest_source(asset)


def _previous(out, names, key, entry):
    """The files a publish replaces or removes (kept in the store; None: not there before) and the manifest entry it
    replaces: what vb.rollback writes back (Export.undo_files)."""
    L = ledger.current()
    files = {}
    for f in sorted(names):
        p = os.path.join(out, f)
        if _plain(f):
            files[f] = L.store.put_file(p) if os.path.isfile(p) else None
    return {"out": out, "key": key, "files": files, "entry": entry or None}


def _plain(f):
    return bool(f) and f not in (".", "..") and os.path.basename(f) == f and "/" not in f and "\\" not in f


def read_manifest(path):
    """{'schema': 2, 'exports': {'<engine>/<asset uid>': entry}}; a schema-1 file (one export) is converted."""
    m = read_json(path, {}) or {}
    if "exports" in m:
        return m
    if m.get("engine") and m.get("asset_uid"):
        return {"schema": 2, "exports": {f"{m['engine']}/{m['asset_uid']}": m}}
    return {"schema": 2, "exports": {}}


def entry_files(e):
    files = set(e.get("textures", {}))
    for mrec in e.get("meshes", {}).values():
        files |= set(mrec.get("files", {}))
    files |= {c["file"] for c in e.get("animations", {}).values() if c.get("file")}
    return files
