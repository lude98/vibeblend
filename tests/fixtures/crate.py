"""Deterministic test crate (spec section 23), loaded inside Blender with exec(open(path).read()).

build_crate()              scene: collection Crate with Body, Bracket, Lid, Hinge, collision, sockets, materials, config
crate_uvs(objs, layout)    reference UV layouts 'A' / 'B' on (triangulated, world-space) bake meshes
crate_textures(dir, ...)   reference BaseColor / Normal (OpenGL) / ORM and a paint layer, written as PNG

Units: metres, Z up, front = -Y. Body x[-0.5, 0.5] y[-0.3, 0.3] z[0, 0.5]; Lid z[0.5, 0.56]; Bracket on the front.
"""
import os

import numpy as np

import bmesh
import bpy

PARTS = ("Body", "Bracket", "Lid")
DIRS = ("+X", "-X", "+Y", "-Y", "+Z", "-Z")
COLS, ROWS, CELL_MARGIN = 5, 4, 0.02
LOGO = {"part": "Body", "dir": "-Y", "st": (0.75, 0.24), "world": (0.25, -0.3, 0.12)}
GROOVE_ST = (0.3, 0.6)  # L-groove in the Body front island (normal map)


def _mat(name, color, metal, rough):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.use_nodes = True
    b = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    b.inputs["Base Color"].default_value = (*color, 1.0)
    b.inputs["Metallic"].default_value = metal
    b.inputs["Roughness"].default_value = rough
    return m


def _box(name, dims, loc, coll, mat=None, parent=None):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=dims, verts=bm.verts)
    bm.to_mesh(me)
    bm.free()
    if mat is not None:
        me.materials.append(mat)
    o = bpy.data.objects.new(name, me)
    coll.objects.link(o)
    _place(o, loc, parent)
    return o


def _empty(name, loc, coll, parent):
    o = bpy.data.objects.new(name, None)
    o.empty_display_size = 0.05
    coll.objects.link(o)
    _place(o, loc, parent)
    return o


def _place(o, world_loc, parent):
    if parent is None:
        o.location = world_loc
    else:  # parents carry no rotation: local = world - parent location (parent inverse stays identity)
        o.parent = parent
        o.location = tuple(w - p for w, p in zip(world_loc, parent.location))


def build_crate():
    old = bpy.data.collections.get("Crate")
    if old is not None:
        for o in list(old.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.collections.remove(old)
    coll = bpy.data.collections.new("Crate")
    bpy.context.scene.collection.children.link(coll)
    wood = _mat("Wood", (0.45, 0.30, 0.18), 0.0, 0.65)
    steel = _mat("Steel", (0.55, 0.56, 0.58), 1.0, 0.35)
    body = _box("Body", (1.0, 0.6, 0.5), (0.0, 0.0, 0.25), coll, wood)
    _box("Bracket", (0.9, 0.04, 0.08), (0.0, -0.32, 0.25), coll, steel)
    lid = _box("Lid", (1.0, 0.6, 0.06), (0.0, 0.0, 0.53), coll, wood)
    _empty("Hinge", (0.0, 0.3, 0.5), coll, lid)
    for name, dims, loc in (("UCX_SM_Crate_Body_00", (1.0, 0.64, 0.5), (0.0, -0.02, 0.25)),
                            ("UCX_SM_Crate_Lid_00", (1.0, 0.6, 0.06), (0.0, 0.0, 0.53))):
        c = _box(name, dims, loc, coll)
        c.display_type = "WIRE"
        c.hide_render = True
    _empty("SOCKET_Handle", (0.0, -0.36, 0.35), coll, body)
    _empty("SOCKET_Hinge", (0.0, 0.3, 0.5), coll, lid)
    groups = {"body": ["Body", "Bracket"], "lid": ["Lid"]}
    meshes = {"SM_Crate_Body": ["Body", "Bracket"], "SM_Crate_Lid": ["Lid"]}
    vb.asset("#Crate", rigid_groups=groups, merge=meshes, pivots={"SM_Crate_Lid": "Hinge"})  # noqa: F821 (exec namespace)
    bpy.context.view_layer.update()
    return {"parts": list(PARTS), "groups": groups, "meshes": meshes, "hinge": (0.0, 0.3, 0.5),
            "logo_world": LOGO["world"]}


# ---------------------------------------------------------------- reference UV layouts
def _cell_uv(index, s, t):
    col, row = index % COLS, index // COLS
    w, h = 1.0 / COLS, 1.0 / ROWS
    return (col * w + CELL_MARGIN + s * (w - 2 * CELL_MARGIN), row * h + CELL_MARGIN + t * (h - 2 * CELL_MARGIN))


def _st(d, p, lo, hi):
    n = [(p[i] - lo[i]) / ((hi[i] - lo[i]) or 1.0) for i in range(3)]
    return {"+X": (n[1], n[2]), "-X": (1 - n[1], n[2]), "+Y": (1 - n[0], n[2]), "-Y": (n[0], n[2]),
            "+Z": (n[0], n[1]), "-Z": (n[0], 1 - n[1])}[d]


def _layout_map(part_idx, d, s, t, layout):
    """Island placement. A: one cell per part and direction; the Lid +X island is mirrored (tangent handedness).
    B: like A, but the Body front island moves to cell 18 and turns 90 degrees."""
    if PARTS[part_idx] == "Lid" and d == "+X":
        s = 1.0 - s
    if layout == "B" and PARTS[part_idx] == "Body" and d == "-Y":
        return _cell_uv(18, t, 1.0 - s)
    return _cell_uv(part_idx * 6 + DIRS.index(d), s, t)


def _part_of(name):
    return next(i for i, p in enumerate(PARTS) if name.startswith(p))


def crate_uvs(objs, layout="A"):
    """Write layout A or B into the active UV layer of the given (triangulated, world-space) meshes."""
    for o in objs:
        me = o.data
        pi = _part_of(o.name)
        co = np.empty(len(me.vertices) * 3, dtype=np.float64)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        mw = np.array(o.matrix_world, dtype=np.float64)
        co = co @ mw[:3, :3].T + mw[:3, 3]
        lo, hi = co.min(axis=0), co.max(axis=0)
        uv = me.uv_layers.active or me.uv_layers.new(name="UVMap")
        for poly in me.polygons:
            nrm = np.array(o.matrix_world.to_3x3() @ poly.normal)
            ax = int(np.argmax(np.abs(nrm)))
            d = ("+" if nrm[ax] > 0 else "-") + "XYZ"[ax]
            for li in poly.loop_indices:
                s, t = _st(d, co[me.loops[li].vertex_index], lo, hi)
                uv.data[li].uv = _layout_map(pi, d, s, t, layout)
    return {"logo_uv": logo_uv(layout)}


def logo_uv(layout="A"):
    return _layout_map(PARTS.index(LOGO["part"]), LOGO["dir"], *LOGO["st"], layout)


# ---------------------------------------------------------------- reference textures
def _save(path, rgba, colorspace):
    res_y, res_x = rgba.shape[:2]
    img = bpy.data.images.new("vb_fixture_tmp", res_x, res_y, alpha=True)
    img.colorspace_settings.name = colorspace
    img.pixels.foreach_set(np.ascontiguousarray(rgba, dtype=np.float32).ravel())
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    return path


def _arrow(a, b, size):
    """Off-centre arrow pointing to +t in island coordinates (stem, head, foot to one side): orientation and
    mirroring errors are visible."""
    stem = (np.abs(a) < size * 0.18) & (b > -size) & (b < size * 0.2)
    head = (b >= size * 0.2) & (b < size) & (np.abs(a) < (size - b) * 0.7)
    foot = (a > size * 0.18) & (a < size * 0.6) & (b > -size) & (b < -size * 0.7)
    return stem | head | foot


def _island_offsets(layout, du, dv):
    """Texture offset (du, dv) on the Body front island -> island offset (ds, dt); B turns the island 90 degrees."""
    return (-dv, du) if layout == "B" else (du, dv)


def crate_textures(out_dir, res=512, layout="A"):
    os.makedirs(out_dir, exist_ok=True)
    v, u = np.mgrid[0:res, 0:res] / float(res)
    w, h = 1.0 / COLS, 1.0 / ROWS
    cell = (np.floor(v / h) * COLS + np.floor(u / w)).astype(int)
    steel = (cell >= 6) & (cell < 12)
    base = np.empty((res, res, 4), dtype=np.float32)
    base[...] = (0.45, 0.30, 0.18, 1.0)
    base[steel] = (0.55, 0.56, 0.58, 1.0)
    lc = logo_uv(layout)
    logo = _arrow(*_island_offsets(layout, u - lc[0], v - lc[1]), 0.03)
    base[logo] = (0.95, 0.95, 0.92, 1.0)
    paint = np.zeros((res, res, 4), dtype=np.float32)
    paint[logo] = (0.95, 0.95, 0.92, 1.0)
    # normal map (OpenGL, +green = +v): height field of an asymmetric L-groove, normals by finite differences
    gc = _layout_map(0, "-Y", *GROOVE_ST, layout)
    du, dv = u - gc[0], v - gc[1]
    a, b = _island_offsets(layout, du, dv)
    groove = ((np.abs(a) < 0.006) & (b > -0.03) & (b < 0.03)) | ((a > -0.006) & (a < 0.03) & (np.abs(b + 0.03) < 0.006))
    height = np.where(groove, -1.0, 0.0).astype(np.float32)
    k = np.ones(5, dtype=np.float32) / 5.0
    height = np.apply_along_axis(lambda r: np.convolve(r, k, mode="same"), 1, height)
    height = np.apply_along_axis(lambda c: np.convolve(c, k, mode="same"), 0, height)
    gy, gx = np.gradient(height * 2.0)
    n = np.stack([-gx, -gy, np.ones_like(gx)], axis=-1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    normal = np.concatenate([n * 0.5 + 0.5, np.ones((res, res, 1), dtype=np.float32)], axis=-1)
    orm = np.empty((res, res, 4), dtype=np.float32)
    orm[...] = (1.0, 0.65, 0.0, 1.0)
    orm[steel] = (1.0, 0.35, 1.0, 1.0)
    files = {
        "BaseColor": _save(os.path.join(out_dir, "T_Crate_BaseColor.png"), base, "sRGB"),
        "Normal": _save(os.path.join(out_dir, "T_Crate_Normal.png"), normal, "Non-Color"),
        "ORM": _save(os.path.join(out_dir, "T_Crate_ORM.png"), orm, "Non-Color"),
        "paint_logo": _save(os.path.join(out_dir, "paint_logo.png"), paint, "sRGB"),
    }
    return {"files": files, "logo_uv": lc, "groove_uv": gc, "res": res, "layout": layout}
