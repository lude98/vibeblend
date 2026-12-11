"""Synthetic AI-generated-looking mesh with known truth (Runde 3c-1, spec 2026-12-09-runde-3c-entwurf section 7),
loaded inside Blender after crate.py with exec(open(path).read()). Nothing here talks to a generator: the "AI" file
is the test crate, voxel-remeshed, noised, turned into a triangle soup and written as .glb / .obj / .fbx.

build_ki_crate(path, scale=37.0, rot="yup", seed=0, unit=False, noise=0.0003, tris=20000,
               atlas=True, light_k=1.5, fragments=3, sheet=True, hole=True, screw=False,
               fin=False, flip=0.0, spikes=0) -> truth dict

Truth keys (metres, truth frame: Z up, front -Y, unless noted):
  box [lo, hi]    remeshed crate before the faults       dims            hi - lo
  base_centre     [(lo.x+hi.x)/2, (lo.y+hi.y)/2, lo.z]   body_box [lo, hi]  the Body part
  R               3x3, truth -> file                     s, offset       p_file = s * R @ p + offset (file units)
  up_file, front_file  axis names in Blender import coordinates, e.g. '+Y', '+Z'
  tris            triangles in the file                  outer_area      crate + screw area before the hole was cut
  sheet_tris      triangles of the hidden sheet          fragment_area   area of the floating specks
  hole_extent     bbox diagonal of the hole's border     flipped         number of reversed faces
  light_k         exponent of the baked-in light         albedo          {'Wood': [...], 'Steel': [...]}, linear

Light model: ao_t = mean over AO_RAYS rays of (1 if the ray escapes within AO_DIST else hit_distance / AO_DIST);
file colour = albedo * ao_t ** light_k (per triangle, baked into the atlas).

rot: "none", "yup" ((x, y, z) -> (x, z, -y)) or ("random", n). The scene is left as it was found.
"""
import os

import numpy as np

import bmesh
import bpy
from mathutils.bvhtree import BVHTree

VOXEL = 0.008
AO_DIST = 0.3
AO_RAYS = 32
FRAG_SIZE = 0.01
FRAG_AT = ((0.7, 0.0, 0.1), (-0.7, 0.1, 0.4), (0.0, -0.325, 0.45))
SCREW_AT = (0.3, -0.305, 0.1)
HOLE_AT, HOLE = (0.2, 0.3, 0.2), 0.04
SHEET = {"x": (-0.4, 0.4), "y": (-0.2, 0.2), "z": 0.25, "nx": 16, "ny": 8}
OFFSET = (0.3, -0.2, 0.5)
ALBEDO = {"Wood": (0.45, 0.30, 0.18), "Steel": (0.55, 0.56, 0.58)}  # same as crate.py, linear
_KINDS = ("bpy.data.objects", "bpy.data.meshes", "bpy.data.materials", "bpy.data.images", "bpy.data.collections")


def _datablocks():
    return {k: set(getattr(bpy.data, k.split(".")[-1])) for k in _KINDS}


def _release(before):
    """Remove every datablock created since `before` (objects first, so nothing stays in use)."""
    for k in _KINDS:
        coll = getattr(bpy.data, k.split(".")[-1])
        for d in [d for d in coll if d not in before[k]]:
            coll.remove(d)


def _rotation(rot, rng_seed):
    if rot == "none":
        return np.eye(3)
    if rot == "yup":
        return np.array([[1.0, 0, 0], [0, 0, 1.0], [0, -1.0, 0]])
    w, x, y, z = np.random.default_rng(rng_seed).normal(size=4)
    w, x, y, z = np.array([w, x, y, z]) / np.linalg.norm([w, x, y, z])
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def _axis_name(v):
    i = int(np.argmax(np.abs(v)))
    return ("+" if v[i] > 0 else "-") + "XYZ"[i]


def _world_mesh(o, dg):
    """Evaluated mesh of o in world space -> (verts (n, 3), faces (m, k) as lists)."""
    ev = o.evaluated_get(dg)
    me = ev.to_mesh()
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    mw = np.array(ev.matrix_world)
    v = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
    f = [tuple(p.vertices) for p in me.polygons]
    ev.to_mesh_clear()
    return v, f


def _tri_normals(V, F):
    n = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    return n


def _volume(V, F):
    return float(np.einsum("ij,ij->i", V[F[:, 0]], np.cross(V[F[:, 1]], V[F[:, 2]])).sum() / 6.0)


def _outward(V, F):
    return F if _volume(V, F) >= 0 else F[:, ::-1].copy()


def _area(V, F):
    return float(np.linalg.norm(_tri_normals(V, F), axis=1).sum() / 2.0)


def _cube(centre, size):
    c = np.asarray(centre, float)
    h = size / 2.0
    V = np.array([[x, y, z] for z in (-h, h) for y in (-h, h) for x in (-h, h)]) + c
    quads = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))
    F = np.array([t for q in quads for t in ((q[0], q[1], q[2]), (q[0], q[2], q[3]))])
    return V, _outward(V, F)


def _sheet():
    nx, ny = SHEET["nx"], SHEET["ny"]
    xs, ys = np.linspace(*SHEET["x"], nx + 1), np.linspace(*SHEET["y"], ny + 1)
    V = np.array([[x, y, SHEET["z"]] for y in ys for x in xs])
    F = []
    for j in range(ny):
        for i in range(nx):
            a = j * (nx + 1) + i
            b, c, d = a + 1, a + nx + 1, a + nx + 2
            F += [(a, b, d), (a, d, c)]
    return V, np.array(F)


def _srgb(c):
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)


def _crate_surface(tris):
    """Voxel remesh of the joined crate parts -> (V, F triangles, per-face material 0 Wood / 1 Steel, body_box)."""
    dg = bpy.context.evaluated_depsgraph_get()
    parts = {n: _world_mesh(bpy.data.objects[n], dg) for n in ("Body", "Bracket", "Lid")}
    bvh = {}
    for n, (v, f) in parts.items():
        bvh[n] = BVHTree.FromPolygons([tuple(p) for p in v], f)
    body_v = parts["Body"][0]
    body_box = [body_v.min(axis=0).tolist(), body_v.max(axis=0).tolist()]
    verts, faces, off = [], [], 0
    for v, f in parts.values():
        verts.append(v)
        faces += [tuple(i + off for i in p) for p in f]
        off += len(v)
    me = bpy.data.meshes.new("KI_work")
    me.from_pydata(np.concatenate(verts).tolist(), [], faces)
    o = bpy.data.objects.new("KI_work", me)
    bpy.context.scene.collection.objects.link(o)
    for s in bpy.context.view_layer.objects:
        s.select_set(False)
    bpy.context.view_layer.objects.active = o
    o.select_set(True)
    me.remesh_voxel_size = VOXEL
    me.remesh_voxel_adaptivity = 0.0
    bpy.ops.object.voxel_remesh()
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    while len(bm.faces) < tris * 1.3:  # short of triangles: subdivide, then decimate down to the target
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=1, use_grid_fill=True)
    bm.to_mesh(o.data)
    n_now = len(bm.faces)
    bm.free()
    if tris < n_now:
        mod = o.modifiers.new("KI_dec", "DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = tris / n_now
        mod.use_collapse_triangulate = True
        bpy.context.view_layer.update()
    ev = o.evaluated_get(bpy.context.evaluated_depsgraph_get())
    m2 = ev.to_mesh()
    bm = bmesh.new()
    bm.from_mesh(m2)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    V = np.array([v.co[:] for v in bm.verts])
    F = np.array([[v.index for v in f.verts] for f in bm.faces])
    bm.free()
    ev.to_mesh_clear()
    F = _outward(V, F)
    cen = V[F].mean(axis=1)
    d = np.empty((len(F), 3))
    for k, n in enumerate(("Body", "Lid", "Bracket")):
        d[:, k] = [bvh[n].find_nearest(tuple(c))[3] for c in cen]
    mat = (np.argmin(d, axis=1) == 2).astype(int)
    return V, F, mat, body_box


def _vertex_normals(V, F):
    fn = _tri_normals(V, F)
    vn = np.zeros_like(V)
    for k in range(3):
        np.add.at(vn, F[:, k], fn)
    return vn / np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-12)


def _light(V, F, n_out, rng):
    """Open share of AO_RAYS cosine-weighted rays per triangle: a ray that escapes within AO_DIST counts 1, a ray
    that hits something at distance h counts h / AO_DIST (a hard 0/1 count gives only 33 levels, too few to tell
    a light gradient from two flat albedos)."""
    bvh = BVHTree.FromPolygons([tuple(p) for p in V], [tuple(int(i) for i in f) for f in F])
    cen = V[F].mean(axis=1)
    n = n_out / np.maximum(np.linalg.norm(n_out, axis=1, keepdims=True), 1e-12)
    helper = np.where(np.abs(n[:, :1]) < 0.9, np.array([[1.0, 0, 0]]), np.array([[0, 1.0, 0]]))
    t = np.cross(n, helper)
    t /= np.linalg.norm(t, axis=1, keepdims=True)
    b = np.cross(n, t)
    u1, u2 = rng.random((len(F), AO_RAYS)), rng.random((len(F), AO_RAYS))
    r, phi = np.sqrt(u1), 2 * np.pi * u2
    d = (t[:, None] * (r * np.cos(phi))[..., None] + b[:, None] * (r * np.sin(phi))[..., None]
         + n[:, None] * np.sqrt(1 - u1)[..., None])
    org = cen + n * 1e-4
    ao = np.empty(len(F))
    for i in range(len(F)):
        o, di, esc = tuple(org[i]), d[i], 0.0
        for j in range(AO_RAYS):
            hit = bvh.ray_cast(o, tuple(di[j]), AO_DIST)
            esc += 1.0 if hit[0] is None else hit[3] / AO_DIST
        ao[i] = esc / AO_RAYS
    return ao


def _boundary_edges(F):
    e = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1)
    u, c = np.unique(e, axis=0, return_counts=True)
    return u[c == 1]


def _material(atlas, image):
    m = bpy.data.materials.new("KI_Mat")
    m.use_nodes = True
    nt = m.node_tree
    b = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    b.inputs["Metallic"].default_value = 0.0
    b.inputs["Roughness"].default_value = 0.5
    if atlas:
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = image
        tex.interpolation = "Closest"
        nt.links.new(tex.outputs["Color"], b.inputs["Base Color"])
    else:
        b.inputs["Base Color"].default_value = (*ALBEDO["Wood"], 1.0)
    return m


def build_ki_crate(path, scale=37.0, rot="yup", seed=0, unit=False, noise=0.0003, tris=20000, atlas=True,
                   light_k=1.5, fragments=3, sheet=True, hole=True, screw=False, fin=False, flip=0.0, spikes=0):
    before = _datablocks()
    vl = bpy.context.view_layer
    selected = {o.name for o in vl.objects if o.select_get()}
    active = vl.objects.active.name if vl.objects.active is not None else None
    try:
        return _build(path, scale, rot, seed, unit, noise, tris, atlas, light_k, fragments, sheet, hole, screw, fin,
                      flip, spikes)
    finally:
        _release(before)
        vl = bpy.context.view_layer
        vl.update()  # drop the removed objects from the view layer before walking it
        for o in [o for o in vl.objects if o is not None]:
            o.select_set(o.name in selected)
        vl.objects.active = vl.objects.get(active) if active is not None else None


def _build(path, scale, rot, seed, unit, noise, tris, atlas, light_k, fragments, sheet, hole, screw, fin, flip,
           spikes):
    rng = np.random.default_rng(seed)
    build_crate()  # noqa: F821 (exec namespace: crate.py)
    n_extra = (256 if sheet else 0) + 12 * fragments + (12 if screw else 0) + (1 if fin else 0)
    V, F, mat, body_box = _crate_surface(max(tris - n_extra, 100))
    lo, hi = V.min(axis=0), V.max(axis=0)
    truth = {"box": [lo.tolist(), hi.tolist()], "dims": (hi - lo).tolist(),
             "base_centre": [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]], "body_box": body_box,
             "light_k": light_k, "albedo": {k: list(v) for k, v in ALBEDO.items()}}
    outer_area = _area(V, F) + (4e-4 if screw else 0.0)  # screw: five exposed faces minus the covered Body patch
    # noise along the vertex normals, then spikes
    vn = _vertex_normals(V, F)
    V = V + vn * rng.normal(0.0, noise, len(V))[:, None]
    if spikes:
        idx = rng.choice(len(V), spikes, replace=False)
        V[idx] += vn[idx] * 0.03
    # faults
    hole_extent = 0.0
    if hole:
        c = V[F].mean(axis=1)
        inside = ((np.abs(c[:, 0] - HOLE_AT[0]) < HOLE / 2) & (np.abs(c[:, 2] - HOLE_AT[2]) < HOLE / 2)
                  & (np.abs(c[:, 1] - HOLE_AT[1]) < 0.02))
        F, mat = F[~inside], mat[~inside]
        be = _boundary_edges(F)
        bv = np.unique(be)
        bv = bv[np.linalg.norm(V[bv] - np.array(HOLE_AT), axis=1) < 0.1]
        hole_extent = float(np.linalg.norm(V[bv].max(axis=0) - V[bv].min(axis=0))) if len(bv) else 0.0
    Vs, Fs, Ms = [V], [F], [mat]
    off = len(V)
    sheet_tris = 0
    if sheet:
        sv, sf = _sheet()
        Vs.append(sv), Fs.append(sf + off), Ms.append(np.zeros(len(sf), int))
        off += len(sv)
        sheet_tris = len(sf)
    frag_area = 0.0
    for at in FRAG_AT[:fragments]:
        cv, cf = _cube(at, FRAG_SIZE)
        Vs.append(cv), Fs.append(cf + off), Ms.append(np.zeros(len(cf), int))
        off += len(cv)
        frag_area += _area(cv, cf)
    if screw:
        cv, cf = _cube(SCREW_AT, 0.01)
        Vs.append(cv), Fs.append(cf + off), Ms.append(np.ones(len(cf), int))
        off += len(cv)
    if fin:
        e = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1)
        _, inv, cnt = np.unique(e, axis=0, return_inverse=True, return_counts=True)
        inv = np.asarray(inv).reshape(-1)
        inner = np.flatnonzero(cnt[inv[:len(F)]] == 2)  # first edge of each face, shared by exactly two faces
        k = int(inner[rng.integers(len(inner))])
        a, b = F[k][0], F[k][1]
        nv_ = (V[a] + V[b]) / 2 + vn[a] * 0.02
        Vs.append(nv_[None]), Fs.append(np.array([[b, a, off]])), Ms.append(np.zeros(1, int))
        off += 1
    V, F, mat = np.concatenate(Vs), np.concatenate(Fs), np.concatenate(Ms)
    # baked light per triangle (before the winding is spoiled: it uses the outward normals)
    n_out = _tri_normals(V, F)
    albedo = np.array([ALBEDO["Wood"], ALBEDO["Steel"]])[mat]
    if atlas:
        ao = _light(V, F, n_out, rng)
        col = albedo * (ao ** light_k)[:, None]
    else:
        col = np.tile(np.array(ALBEDO["Wood"]), (len(F), 1))
    flipped = 0
    if flip:
        idx = rng.choice(len(F), int(round(flip * len(F))), replace=False)
        F = F.copy()
        F[idx] = F[idx][:, ::-1]
        flipped = len(idx)
    # transform: p' = s R p + offset
    R = _rotation(rot, rot[1] if isinstance(rot, tuple) else 0)
    if unit:
        s = 2.0 / float(max(truth["dims"]))
        centre = (lo + hi) / 2
        offset = -s * (R @ centre)
    else:
        s = float(scale)
        offset = np.array(OFFSET) * s
    P = s * (V @ R.T) + offset
    truth.update({"R": R.tolist(), "s": s, "offset": offset.tolist(), "up_file": _axis_name(R @ [0, 0, 1.0]),
                  "front_file": _axis_name(R @ [0, -1.0, 0]), "tris": int(len(F)), "outer_area": outer_area,
                  "sheet_tris": sheet_tris, "fragment_area": frag_area, "hole_extent": hole_extent,
                  "flipped": flipped})
    # triangle soup: every triangle owns its three vertices
    n = len(F)
    me = bpy.data.meshes.new("KI_soup")
    me.from_pydata(P[F].reshape(-1, 3).tolist(), [], [(3 * i, 3 * i + 1, 3 * i + 2) for i in range(n)])
    image = None
    if atlas:
        cols = int(np.ceil(np.sqrt(n)))
        rows = int(np.ceil(n / cols))
        px = int(min(8, max(4, 4096 // max(cols, rows)))) if max(cols, rows) * 8 > 4096 else 8
        grid = np.zeros((rows * cols, 4), np.float32)
        grid[:, 3] = 1.0
        grid[:n, :3] = _srgb(col)
        img = np.repeat(np.repeat(grid.reshape(rows, cols, 4), px, axis=0), px, axis=1)
        image = bpy.data.images.new("KI_Atlas", cols * px, rows * px, alpha=False)
        image.colorspace_settings.name = "sRGB"
        image.pixels.foreach_set(np.ascontiguousarray(img, np.float32).ravel())
        i = np.arange(n)
        c0, r0 = (i % cols)[:, None], (i // cols)[:, None]
        corner = np.array([[0.15, 0.15], [0.85, 0.15], [0.15, 0.85]])[None]
        uv = np.stack([(c0 + corner[..., 0]) / cols, (r0 + corner[..., 1]) / rows], axis=-1)
        layer = me.uv_layers.new(name="UVMap")
        layer.data.foreach_set("uv", uv.reshape(-1).astype(np.float32))
    me.materials.append(_material(atlas, image))
    o = bpy.data.objects.new("KI_Soup", me)
    bpy.context.scene.collection.objects.link(o)
    for s_ in bpy.context.view_layer.objects:
        s_.select_set(False)
    bpy.context.view_layer.objects.active = o
    o.select_set(True)
    ext = os.path.splitext(path)[1].lower()
    if image is not None and ext != ".glb":  # glb embeds the atlas; obj / fbx point at a file next to them
        image.filepath_raw = os.path.splitext(path)[0] + "_atlas.png"
        image.file_format = "PNG"
        image.save()
    if ext == ".glb":
        bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True)
    elif ext == ".obj":
        bpy.ops.wm.obj_export(filepath=path, export_selected_objects=True)
    elif ext == ".fbx":
        bpy.ops.export_scene.fbx(filepath=path, use_selection=True)
    else:
        raise ValueError("ki crate: extension must be .glb, .obj or .fbx")
    return truth
