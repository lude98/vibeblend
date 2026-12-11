"""Compare an asset with a reference prop (stage 3c, docs/referenz.md), measured without rendering.

vb.ref_compare('#Crate', 'wooden_crate_01') imports the reference (a Poly Haven id or a .glb/.gltf/.fbx/.obj file)
for the measurement only and answers with one line, every ratio ours / reference:
- silhouette: IoU of the orthographic outlines front (x-z), side (y-z) and top (x-y), both in their own coordinates
- size: bounding box per axis; tris: triangle count
- texel: px/m from UV area, surface and image size
- normal: detail of the tangent-space normal maps, structure (after a 9 px blur at 1024) / fine (the rest)
- albedo: base colour brightness (mean of the stored sRGB channels), mean / spread over the surface
- rough: mean roughness
  (both from the image that feeds the Principled BSDF, through Separate Color for packed maps, or its constant;
  per object over its UV-covered texels, then weighted by surface area)
Nothing stays in the file: every data block the import made is removed again."""
import math
import os

import bpy
import numpy as np

from . import asset as _asset
from . import calibrate, checks, raster

VIEWS = (("f", 0, 2), ("s", 1, 2), ("t", 0, 1))  # name, horizontal axis, vertical axis
SIL_PX = 384       # silhouette raster: pixels on the longer side of the common frame
NORMAL_PX = 1024   # normal maps are compared at this width
TEX_PX = 512       # base colour and roughness images are measured at this width
BLUR_PX = 9        # box blur that separates structure (grooves, nails, roundings) from fine detail (grain, scratches)


def _rid(ref):
    return os.path.splitext(os.path.basename(ref))[0] if os.path.splitext(ref)[1] else ref


def load(ref, res="4k"):
    """-> (reference id, imported mesh objects); raises ValueError(reason). Remove them with calibrate._clear()."""
    if os.path.splitext(ref)[1].lower() in calibrate.IMPORTERS:
        path = ref
    else:
        from .. import assets
        try:
            path = assets.model_file(ref, res)[1]
        except Exception as e:  # offline without cache, unknown id
            raise ValueError(f"not available ({str(e).splitlines()[0][:60] or type(e).__name__})") from None
    return _rid(ref), calibrate._import(path)


def _ours(a):
    """('merge'|'bake'|'parts', mesh objects): what the asset has got furthest (LOD levels left out: LOD0 is the
    asset)."""
    gen = [o for o in a.generated() if o.type == "MESH" and not o.get("vb_lod_of")]
    merged = [o for o in gen if o.name.startswith(_asset.EXPORT_PREFIXES)]
    if merged:
        return "merge", merged
    bake = [o for o in gen if o.name.endswith("_bake")]
    if bake:
        return "bake", bake
    return "parts", [p for p in a.parts if p.type == "MESH"]


def _world(o):
    """(triangles (n, 3, 3) in world space, uv triangles (n, 3, 2) or None) of the evaluated object."""
    dg = bpy.context.evaluated_depsgraph_get()
    e = o.evaluated_get(dg)
    me = e.to_mesh()
    try:
        me.calc_loop_triangles()
        n = len(me.loop_triangles)
        co = np.empty(len(me.vertices) * 3, dtype=np.float64)
        me.vertices.foreach_get("co", co)
        mw = np.array(o.matrix_world, dtype=np.float64)
        co = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
        vi = np.empty(n * 3, dtype=np.int64)
        me.loop_triangles.foreach_get("vertices", vi)
        uv = None
        if me.uv_layers.active is not None:
            li = np.empty(n * 3, dtype=np.int64)
            me.loop_triangles.foreach_get("loops", li)
            u = np.empty(len(me.loops) * 2, dtype=np.float64)
            me.uv_layers.active.data.foreach_get("uv", u)
            uv = u.reshape(-1, 2)[li].reshape(-1, 3, 2)
        return co[vi].reshape(-1, 3, 3), uv
    finally:
        e.to_mesh_clear()


def _area3(t):
    return 0.5 * np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1)


def _area2(t):
    d1, d2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
    return 0.5 * np.abs(d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0])


def _images(o):
    """(largest image, normal-map image or None) of the object's materials."""
    big, nrm = None, None
    for slot in o.material_slots:
        m = slot.material
        if m is None or not m.node_tree:
            continue
        for n in m.node_tree.nodes:
            if n.type != "TEX_IMAGE" or n.image is None or not n.image.size[0]:
                continue
            if big is None or n.image.size[0] * n.image.size[1] > big.size[0] * big.size[1]:
                big = n.image
            if any(l.to_node.type == "NORMAL_MAP" for out in n.outputs for l in out.links):
                nrm = n.image
    return big, nrm


def _silhouette(ta, tb):
    """IoU of the orthographic outlines per view, the reference moved onto ours: bounding-box centres in x and y,
    bottoms in z (a model built around the origin and one standing on it compare by shape)."""
    pa_, pb_ = ta.reshape(-1, 3), tb.reshape(-1, 3)
    lo_a, hi_a, lo_b, hi_b = pa_.min(axis=0), pa_.max(axis=0), pb_.min(axis=0), pb_.max(axis=0)
    shift = (lo_a + hi_a - lo_b - hi_b) / 2.0
    shift[2] = lo_a[2] - lo_b[2]
    tb = tb + shift
    out = {}
    for name, i, j in VIEWS:
        pa, pb = ta[:, :, [i, j]], tb[:, :, [i, j]]
        both = np.concatenate([pa.reshape(-1, 2), pb.reshape(-1, 2)])
        lo, hi = both.min(axis=0), both.max(axis=0)
        s = SIL_PX / max(float((hi - lo).max()), 1e-9)
        w, h = (np.ceil((hi - lo) * s).astype(int) + 1).tolist()
        ma, mb = raster.fill((pa - lo) * s, w, h), raster.fill((pb - lo) * s, w, h)
        out[name] = round(float((ma & mb).sum()) / max(float((ma | mb).sum()), 1.0), 3)
    return out


def _box(a, k):
    """Box blur of width k along both image axes (edges repeat)."""
    r = k // 2
    for ax in (0, 1):
        pad = [(0, 0)] * a.ndim
        pad[ax] = (r + 1, r)
        c = np.cumsum(np.pad(a, pad, mode="edge"), axis=ax)
        a = (np.take(c, range(k, c.shape[ax]), axis=ax) - np.take(c, range(0, c.shape[ax] - k), axis=ax)) / k
    return a


def normal_detail(img, mask):
    """(structure, fine) RMS degrees of a tangent-space normal image (h, w, >=3, 0..1) over mask, None if empty."""
    if not mask.any():
        return None
    n = img[..., :3].astype(np.float64) * 2.0 - 1.0
    n /= np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-9)
    m = mask.astype(np.float64)
    b = _box(n * m[..., None], BLUR_PX) / np.maximum(_box(m, BLUR_PX), 1e-9)[..., None]
    b /= np.maximum(np.linalg.norm(b, axis=-1, keepdims=True), 1e-9)
    s = np.degrees(np.arccos(np.clip(b[..., 2], -1.0, 1.0)))[mask]
    f = np.degrees(np.arccos(np.clip((n * b).sum(-1), -1.0, 1.0)))[mask]
    return round(float(np.sqrt((s ** 2).mean())), 2), round(float(np.sqrt((f ** 2).mean())), 2)


def _pixels(img, w, h):
    """(h, w, 3) floats of image img resampled to w x h; img itself stays untouched."""
    cp = img.copy()
    try:
        if tuple(cp.size) != (w, h):
            cp.scale(w, h)
        px = np.empty(w * h * 4, dtype=np.float32)
        cp.pixels.foreach_get(px)
        return px.reshape(h, w, 4)[..., :3]
    finally:
        bpy.data.images.remove(cp)


def _normal(objs):
    """(structure, fine) over every normal map of objs, weighted by covered pixels; None without normal maps."""
    groups = {}
    for o in objs:
        img = _images(o)[1]
        if img is not None:
            groups.setdefault(img.name, (img, []))[1].append(o)
    acc, wsum = np.zeros(2), 0.0
    for img, os_ in groups.values():
        w = NORMAL_PX
        h = max(1, round(NORMAL_PX * img.size[1] / img.size[0]))
        mask = np.zeros((h, w), dtype=bool)
        for o in os_:
            mask |= raster.coverage(o.data, (w, h))
        d = normal_detail(_pixels(img, w, h), mask)
        if d is not None:
            k = float(mask.sum())
            acc += k * np.array(d)
            wsum += k
    return tuple(acc / wsum) if wsum else None


def _texel(objs, res_hint=None):
    uvpx, area = 0.0, 0.0
    for o in objs:
        tri, uv = _world(o)
        big = _images(o)[0]
        wh = tuple(big.size) if big is not None else res_hint
        if uv is None or not wh:
            continue
        uvpx += float(_area2(uv).sum()) * wh[0] * wh[1]
        area += float(_area3(tri).sum())
    return math.sqrt(uvpx / area) if area and uvpx else None


def _feed(sock):
    """(image, channel or None) that feeds the socket through links, Separate Color picking a channel; (None, None)
    for a constant socket or one fed by something else."""
    chan = None
    for _ in range(8):
        if not sock.is_linked:
            return None, None
        link = sock.links[0]
        n = link.from_node
        if n.type == "TEX_IMAGE":
            return (n.image, chan) if n.image is not None and n.image.size[0] else (None, None)
        if n.type in ("SEPARATE_COLOR", "SEPRGB"):
            chan = [o.identifier for o in n.outputs].index(link.from_socket.identifier)
        sock = next((i for i in n.inputs if i.is_linked), None)
        if sock is None:
            return None, None
    return None, None


def surface(objs, name):
    """(mean, spread) of a Principled BSDF input over objs, weighted by surface area: 'Base Color' as the mean of
    the stored sRGB channels, 'Roughness' as is; None without a Principled BSDF."""
    stats = []
    for o in objs:
        bsdf = next((n for sl in o.material_slots if sl.material and sl.material.node_tree
                     for n in sl.material.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            continue
        sock = bsdf.inputs[name]
        img, chan = _feed(sock)
        if img is not None and o.data.uv_layers.active is not None:
            w = TEX_PX
            h = max(1, round(TEX_PX * img.size[1] / img.size[0]))
            mask = raster.coverage(o.data, (w, h))
            if not mask.any():
                continue
            px = _pixels(img, w, h)[mask].astype(np.float64)
            v = px[:, chan] if chan is not None else (px.mean(-1) if name == "Base Color" else px[:, 0])
        elif img is not None:
            continue
        elif name == "Base Color":
            v = np.array([float(raster.to_srgb(np.array(sock.default_value[:3], np.float64)).mean())])
        else:
            v = np.array([float(sock.default_value)])
        stats.append((float(_area3(_world(o)[0]).sum()), float(v.mean()), float(v.var())))
    wsum = sum(a for a, _m, _v in stats)
    if not wsum:
        return None
    mean = sum(a * m for a, m, _v in stats) / wsum
    var = sum(a * (v + (m - mean) ** 2) for a, m, v in stats) / wsum
    return mean, math.sqrt(var)


def _ratio(x, y):
    return x / y if x is not None and y else None


def metrics(ours, refs, res_hint=None):
    """Ratios ours / reference: {'iou': {f, s, t}, 'size': [x, y, z], 'tris', 'texel', 'normal': (structure, fine),
    'albedo': (mean, spread), 'rough'}, a value None when it cannot be measured."""
    ta = np.concatenate([_world(o)[0] for o in ours])
    tb = np.concatenate([_world(o)[0] for o in refs])
    ea = ta.reshape(-1, 3).max(axis=0) - ta.reshape(-1, 3).min(axis=0)
    eb = tb.reshape(-1, 3).max(axis=0) - tb.reshape(-1, 3).min(axis=0)
    na, nb = _normal(ours), _normal(refs)
    ca, cb = surface(ours, "Base Color"), surface(refs, "Base Color")
    ra, rb = surface(ours, "Roughness"), surface(refs, "Roughness")
    return {"iou": _silhouette(ta, tb), "size": [round(float(x / y), 3) if y else None for x, y in zip(ea, eb)],
            "tris": round(len(ta) / max(len(tb), 1), 3), "texel": _ratio(_texel(ours, res_hint), _texel(refs)),
            "normal": None if na is None or nb is None else (_ratio(na[0], nb[0]), _ratio(na[1], nb[1])),
            "albedo": None if ca is None or cb is None else (_ratio(ca[0], cb[0]),
                                                             1.0 if max(ca[1], cb[1]) < 1e-4 else _ratio(ca[1], cb[1])),
            "rough": None if ra is None or rb is None else _ratio(ra[0], rb[0])}


def _res_hint(a):
    res = [r.get("res") for r in checks.QaCtx(a).uv.values() if r.get("res")]
    return tuple(max(res, key=lambda r: r[0] * r[1])) if res else None


def _x(v, fmt="{:.2f}x"):
    return "-" if v is None else fmt.format(v)


def line(rid, kind, m):
    i, s, nrm = m["iou"], m["size"], m["normal"]
    sizes = " ".join(_x(v, "{:.2f}") for v in s)
    normal = "-" if nrm is None else f"{_x(nrm[0])}/{_x(nrm[1])}"
    alb = m.get("albedo")
    albedo = "-" if alb is None else f"{_x(alb[0])}/{_x(alb[1])}"
    return (f"ref {rid} vs {kind}: silhouette f {i['f']:.2f} s {i['s']:.2f} t {i['t']:.2f} | size {sizes} | "
            f"tris {m['tris']:.2f}x | texel {_x(m['texel'])} | normal {normal} | albedo {albedo} | "
            f"rough {_x(m.get('rough'))}")


def compare(target, ref, res="4k"):
    """The vb.ref_compare line; the asset is not changed."""
    a = _asset.resolve(target)
    kind, ours = _ours(a)
    before = calibrate._snapshot()
    try:
        try:
            rid, refs = load(ref, res)
        except ValueError as e:
            return f"ref {_rid(ref)}: {e}"
        if not refs:
            return f"ref {rid}: no meshes"
        if not ours:
            return f"ref {rid}: the asset has no meshes"
        return line(rid, kind, metrics(ours, refs, _res_hint(a)))
    finally:
        calibrate._clear(before)
