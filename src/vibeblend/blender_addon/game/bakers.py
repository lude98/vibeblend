"""Bake recipes, run inside the bake worker (loaded by file path like raster.py; no add-on import).

bake_unit(job, unit, raster) bakes one unit (see bakemaps) at res x ss on the worker's own copies of the bake
meshes: only the unit's objects are in the scene, each gets a temporary material, the baked pixels go into a float
image with margin 0; the UV coverage mask comes from raster.coverage (a new image has alpha 1 everywhere), then both
are reduced to the target resolution (coverage weighted). Returns (image (h, w, c), mask (h, w))."""
import numpy as np

import bpy

TILE_UV = "vb_bake_uv"   # tile k > 0: a copy of UVMap moved by -k, the bake target layer (the bake mesh is unchanged)
_UV = {"name": "UVMap"}  # the UV layer the bakes of the current tile write through


def isolate(objs, extra=()):
    """Only objs in the scene (render and selection), objs[0] active; extra objects (a cage) are linked, but neither
    selected nor rendered."""
    sc = bpy.context.scene
    coll = sc.collection
    keep = list(objs) + list(extra)
    for o in list(coll.objects):
        if o not in keep:
            coll.objects.unlink(o)
    for o in keep:
        if o.name not in coll.objects:
            coll.objects.link(o)
        o.hide_render = o not in objs
    for o in sc.objects:
        o.select_set(o in objs)
    bpy.context.view_layer.objects.active = objs[0]


def stage(render, selected, active):
    """Scene = the render objects (selected among them, active one); everything else leaves the scene."""
    sc = bpy.context.scene
    coll = sc.collection
    keep = list(dict.fromkeys(list(render) + list(selected)))
    for o in list(coll.objects):
        if o not in keep:
            coll.objects.unlink(o)
    for o in keep:
        if o.name not in coll.objects:
            coll.objects.link(o)
        o.hide_render = False
    for o in sc.objects:
        o.select_set(o in selected)
    bpy.context.view_layer.objects.active = active


def _material(name, img, build=None):
    """Temporary material: an active image node as bake target (img None: none, a high's shader only);
    build(nodes, links, output) adds the shader."""
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    if img is not None:
        node = nt.nodes.new("ShaderNodeTexImage")
        node.image = img
        nt.nodes.active = node
    if build is not None:
        out = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
        for n in [n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"]:
            nt.nodes.remove(n)
        build(nt.nodes, nt.links, out)
    return mat


def emission(build_color):
    """build() for EMIT bakes: build_color(nodes, links) -> colour socket, emitted with strength 1."""
    def build(nodes, links, out):
        e = nodes.new("ShaderNodeEmission")
        links.new(build_color(nodes, links), e.inputs["Color"])
        links.new(e.outputs["Emission"], out.inputs["Surface"])
    return build


def _assign(o, mats):
    """Put mats into o's material slots in place (one material fills every slot). Never clear(): in Blender 5.2
    that resets every face's material_index to 0, and multi-material parts would bake slot 0 only."""
    slots = o.data.materials
    for i in range(max(len(mats), len(slots))):
        m = mats[i] if i < len(mats) else mats[-1] if len(mats) == 1 else None
        if i < len(slots):
            slots[i] = m
        else:
            slots.append(m)


def _restore(objs, keep):
    """Give the objects their own material slots back (later units bake from them: basecolor, metallic, ...)."""
    for o in objs:
        slots, own = o.data.materials, keep[o.name]
        while len(slots) > max(len(own), 1):
            slots.pop(index=len(slots) - 1)
        if own:
            _assign(o, own)
        elif len(slots):
            slots.pop(index=0)


def bake_pixels(objs, size, kind, build=None, slots=None, make=None, **kw):
    """Bake kind into a new float image of size (w, h) through temporary materials (the worker's own copies of the
    bake meshes): one material with build() on every object, slots={object name: [build per material slot]}, or
    make(object, image) -> [material per slot]. Pixels the bake did not write stay NaN: Blender's rasterizer leaves
    out a few pixels whose centre lies on a UV edge that raster.coverage counts (about 5 per part), and a cleared
    image would hand them on as black texels (bake_unit drops them from the mask)."""
    w, h = size
    img = bpy.data.images.new("vb_bake", w, h, alpha=False, float_buffer=True)
    img.colorspace_settings.name = "Non-Color"
    img.pixels.foreach_set(np.full(w * h * 4, np.nan, dtype=np.float32))
    mats, keep = [], {o.name: list(o.data.materials) for o in objs}
    try:
        for o in objs:
            new = make(o, img) if make else [_material("vb_bake", img, b) for b in (slots or {}).get(o.name) or [build]]
            mats += new
            _assign(o, new)
        bpy.ops.object.bake(type=kind, margin=0, use_clear=False, target="IMAGE_TEXTURES", uv_layer=_UV["name"], **kw)
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        return px.reshape(h, w, 4)
    finally:
        _restore(objs, keep)
        for m in mats:
            bpy.data.materials.remove(m)
        bpy.data.images.remove(img)


def bake_pair(low, highs, size, kind, high_build=None, high_slots=None, high_make=None, extrusion=0.01, cage=None,
              averaged=False, **kw):
    """Project the highs (and floaters) onto the low: the low carries the target image, rays start extrusion
    outside it (or on the cage object) and reach 2 x extrusion inwards, along the low's split normals or, averaged,
    along its vertex normals averaged over hard edges (Blender's cage without an object). high_build / high_slots
    give the highs temporary shaders (EMIT maps); without them the highs keep their own materials (normal). Their
    own materials are restored afterwards, so a later normal bake still sees them."""
    w, h = size
    img = bpy.data.images.new("vb_bake", w, h, alpha=False, float_buffer=True)
    img.colorspace_settings.name = "Non-Color"
    mats, keep = [], {o.name: list(o.data.materials) for o in [low] + list(highs)}
    try:
        mats.append(_material("vb_bake", img))
        _assign(low, [mats[-1]])
        if high_build is not None or high_slots or high_make:
            for o in highs:
                new = high_make(o) if high_make else [_material("vb_high", None, b)
                                                      for b in (high_slots or {}).get(o.name) or [high_build]]
                mats += new
                _assign(o, new)
        bpy.ops.object.bake(type=kind, margin=0, use_clear=True, target="IMAGE_TEXTURES", use_selected_to_active=True,
                            cage_extrusion=extrusion, max_ray_distance=0.0 if cage else 2.0 * extrusion,
                            use_cage=bool(cage) or averaged, cage_object=cage or "", uv_layer=_UV["name"], **kw)
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        return px.reshape(h, w, 4)
    finally:
        _restore([low] + list(highs), keep)
        for m in mats:
            bpy.data.materials.remove(m)
        bpy.data.images.remove(img)


WHITE = (1.0, 1.0, 1.0)


def _position(lo, hi):
    """(Position - lo) / (hi - lo) in world space: the asset box maps to 0..1 (B = height)."""
    size = [max(b - a, 1e-6) for a, b in zip(lo, hi)]

    def color(nodes, links):
        g = nodes.new("ShaderNodeNewGeometry")
        sub = nodes.new("ShaderNodeVectorMath")
        sub.operation = "SUBTRACT"
        sub.inputs[1].default_value = lo
        div = nodes.new("ShaderNodeVectorMath")
        div.operation = "DIVIDE"
        div.inputs[1].default_value = size
        links.new(g.outputs["Position"], sub.inputs[0])
        links.new(sub.outputs["Vector"], div.inputs[0])
        return div.outputs["Vector"]
    return emission(color)


def _constant(rgb):
    def color(nodes, links):
        rgbn = nodes.new("ShaderNodeRGB")
        rgbn.outputs[0].default_value = (*rgb, 1.0)
        return rgbn.outputs[0]
    return emission(color)


def _math(nodes, links, op, a, b=None, c=None, clamp=False):
    n = nodes.new("ShaderNodeMath")
    n.operation = op
    n.use_clamp = clamp
    for i, v in enumerate((a, b, c)):
        if v is None:
            continue
        if isinstance(v, (int, float)):
            n.inputs[i].default_value = v
        else:
            links.new(v, n.inputs[i])
    return n.outputs[0]


EDGE_EPS = 1.0 / 255.0  # curvature: below this edge mask the sign's AO is not traced (see _curvature)
STRENGTH_ATTR = "__mod_weightednormals_faceweight"  # face strength from hardsurface's bevel (> 0: an original face)
FLAT_ATTR = "vb_flat_normal"  # per face: the normal the curvature measures against (see flat_normals)


def flat_normals(objs):
    """FLAT_ATTR (per face, world space) on every object whose faces carry the bevel's face strength: a face the
    bevel made (strip: medium, corner patch: weak) takes the normal of the nearest original face (fewest faces away;
    of several the one closest to its own normal), an original face its own. The bevel shader's normal is an average
    around the point: on the facet in the middle of a chamfer with an odd number of segments it equals the facet's
    own normal, so against the True Normal the middle of the edge read flat (9 mm chamfer, 3 segments, 1024 px:
    0.51 there, 0.54 at the kinks; 6 mm with 2 segments: 0.58 at the middle kink). Against the original face a
    chamfer reads like the sharp edge it rounds, strongest in its middle (0.96)."""
    for o in objs:
        me = o.data
        a = me.attributes.get(STRENGTH_ATTR)
        if a is None or a.domain != "FACE" or a.data_type != "INT" or me.attributes.get(FLAT_ATTR) is not None:
            continue
        n = len(me.polygons)
        fw = np.empty(n, dtype=np.int32)
        a.data.foreach_get("value", fw)
        done = fw > 0
        if done.all() or not done.any():
            continue
        nrm = np.empty(n * 3, dtype=np.float32)
        me.polygons.foreach_get("normal", nrm)
        nrm = nrm.reshape(n, 3)
        ref = nrm.copy()
        start = np.empty(n, dtype=np.int32)
        me.polygons.foreach_get("loop_start", start)
        total = np.empty(n, dtype=np.int32)
        me.polygons.foreach_get("loop_total", total)
        edge = np.empty(len(me.loops), dtype=np.int32)
        me.loops.foreach_get("edge_index", edge)
        face = np.empty(len(me.loops), dtype=np.int64)
        face[np.repeat(start, total) + np.arange(total.sum()) - np.repeat(np.cumsum(total) - total, total)] = \
            np.repeat(np.arange(n), total)
        order = np.argsort(edge, kind="stable")
        e, f = edge[order], face[order]
        pair = e[1:] == e[:-1]  # neighbours across an edge (every pair of consecutive faces around it)
        src = np.concatenate([f[:-1][pair], f[1:][pair]])
        dst = np.concatenate([f[1:][pair], f[:-1][pair]])
        while True:  # breadth first from the original faces, one ring of bevel faces per pass
            m = done[src] & ~done[dst]
            if not m.any():
                break
            s, d = src[m], dst[m]
            k = np.lexsort((-np.einsum("ij,ij->i", ref[s], nrm[d]), d))  # per face the closest normal first
            k = k[np.r_[True, d[k][1:] != d[k][:-1]]]
            ref[d[k]] = ref[s[k]]
            done[d[k]] = True
        ref = ref @ np.array(o.matrix_world.to_3x3().inverted_safe().transposed(), dtype=np.float32).T
        ref /= np.maximum(np.linalg.norm(ref, axis=1, keepdims=True), 1e-12)
        me.attributes.new(FLAT_ATTR, "FLOAT_VECTOR", "FACE").data.foreach_set("vector", ref.ravel())


def _curvature(radius):
    """0.5 + 0.5 * edge * sign, edge = clamp(4 * (1 - Bevel.Normal . flat normal)): rounded normals bend only near
    edges. The flat normal is the True Normal, on the faces of a bevel the normal of its nearest original face
    (FLAT_ATTR, see flat_normals). sign = 1 - 2 * clamp(32 * (1 - AO)) with the part's own AO within 2 * radius: only
    a concave edge occludes its neighbourhood (the vertex pointiness used before is wrong where a concave edge ends
    on convex corners). The AO hemisphere stands on the true face plane: around a smooth normal its rays dip into the
    part and leave it near convex edges, and only on that plane do convex and flat surfaces see no occlusion at all,
    so a weak hit (a smooth-shaded fillet wider than the radius) still means concave. Where edge <= EDGE_EPS (the
    flat faces, most of a part) a Mix Shader takes a plain 0.5 and Cycles skips the AO branch: at most half an 8-bit
    step off, and the sign's rays (a third of the bake) are traced only along the edges."""
    def build(nodes, links, out):
        bev = nodes.new("ShaderNodeBevel")
        bev.samples = 16
        bev.inputs["Radius"].default_value = radius
        geo = nodes.new("ShaderNodeNewGeometry")
        attr = nodes.new("ShaderNodeAttribute")
        attr.attribute_type = "GEOMETRY"
        attr.attribute_name = FLAT_ATTR
        # unit normals in world space, (0, 0, 0) on objects without it: with a Vector Transform and Normalize on
        # it, that (0, 0, 0) turned NaN and every pixel of such an object came out flat
        has = nodes.new("ShaderNodeVectorMath")
        has.operation = "LENGTH"
        links.new(attr.outputs["Vector"], has.inputs[0])
        dots = []
        for ref in (geo.outputs["True Normal"], attr.outputs["Vector"]):
            dot = nodes.new("ShaderNodeVectorMath")
            dot.operation = "DOT_PRODUCT"
            links.new(bev.outputs["Normal"], dot.inputs[0])
            links.new(ref, dot.inputs[1])
            dots.append(dot.outputs["Value"])
        dot = _math(nodes, links, "MULTIPLY_ADD", _math(nodes, links, "GREATER_THAN", has.outputs["Value"], 0.5),
                    _math(nodes, links, "SUBTRACT", dots[1], dots[0]), dots[0])
        edge = _math(nodes, links, "MULTIPLY", _math(nodes, links, "SUBTRACT", 1.0, dot), 4.0, clamp=True)
        ao = nodes.new("ShaderNodeAmbientOcclusion")
        ao.only_local = True
        ao.samples = 16
        ao.inputs["Distance"].default_value = 2.0 * radius
        links.new(geo.outputs["True Normal"], ao.inputs["Normal"])
        concave = _math(nodes, links, "MULTIPLY", _math(nodes, links, "SUBTRACT", 1.0, ao.outputs["AO"]), 32.0,
                        clamp=True)
        sign = _math(nodes, links, "MULTIPLY_ADD", concave, -2.0, 1.0)
        signed = nodes.new("ShaderNodeEmission")
        links.new(_math(nodes, links, "MULTIPLY_ADD", _math(nodes, links, "MULTIPLY", edge, sign), 0.5, 0.5),
                  signed.inputs["Color"])
        flat = nodes.new("ShaderNodeEmission")
        flat.inputs["Color"].default_value = (0.5, 0.5, 0.5, 1.0)
        mix = nodes.new("ShaderNodeMixShader")
        links.new(_math(nodes, links, "GREATER_THAN", edge, EDGE_EPS), mix.inputs["Fac"])
        links.new(flat.outputs["Emission"], mix.inputs[1])
        links.new(signed.outputs["Emission"], mix.inputs[2])
        links.new(mix.outputs["Shader"], out.inputs["Surface"])
    return build


def _thickness(distance):
    """Interior AO of the part alone (1 = thick): rays from inside that soon hit the opposite wall darken it."""
    def color(nodes, links):
        ao = nodes.new("ShaderNodeAmbientOcclusion")
        ao.inside = True
        ao.only_local = True
        ao.samples = 16
        ao.inputs["Distance"].default_value = distance
        return ao.outputs["AO"]
    return emission(color)


def bevel_normal(radius, samples=16):
    """build() for a TANGENT normal bake: the Bevel node rounds the shading normal within radius (metres) of every
    edge, so a sharp low poly gets the rounded edges of a bevel without the geometry."""
    def build(nodes, links, out):
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        bev = nodes.new("ShaderNodeBevel")
        bev.samples = samples
        bev.inputs["Radius"].default_value = radius
        links.new(bev.outputs["Normal"], bsdf.inputs["Normal"])
        links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return build


def _match_cage(cage, low):
    """Blender pairs cage and low face by face: triangulate the cage like freeze triangulated the low (BEAUTY)."""
    if len(cage.data.polygons) == len(low.data.polygons):
        return
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(cage.data)
    bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
    bm.to_mesh(cage.data)
    bm.free()


_HITS = {}  # (job folder, low, highs, extrusion, cage, size, tile) -> (straight hits (packed bits), part, fill pixels)
_BACK = {}  # same key -> pixels whose straight ray hit a back face of the high (packed bits)
FILL_RINGS, FILL_BLOCK = 64, 256   # colour fill of such pixels: rings grown inward, per block of the texture
_RASTER = {"mod": None}  # raster as bake_unit got it (the worker loads modules by path, not as a package)


def _missed_faces(me, miss, size):
    """Bool per polygon of the low: its UV triangles' boxes hold a missed pixel, or it shares a vertex with such a
    polygon (so the vertex normals of the first stay those of the whole low)."""
    w, h = size
    me.calc_loop_triangles()
    n = len(me.loop_triangles)
    loops = np.empty(n * 3, dtype=np.int32)
    me.loop_triangles.foreach_get("loops", loops)
    tri_poly = np.empty(n, dtype=np.int32)
    me.loop_triangles.foreach_get("polygon_index", tri_poly)
    uv = np.empty(len(me.loops) * 2, dtype=np.float32)
    me.uv_layers[_UV["name"]].data.foreach_get("uv", uv)
    tris = uv.reshape(-1, 2)[loops].reshape(n, 3, 2).astype(np.float64) * (w, h)
    sat = np.pad(miss.astype(np.int64).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    lo = np.clip(np.floor(tris.min(axis=1) - 0.5).astype(np.int64), 0, (w - 1, h - 1))
    hi = np.clip(np.ceil(tris.max(axis=1) - 0.5).astype(np.int64), 0, (w - 1, h - 1))
    x0, y0, x1, y1 = lo[:, 0], lo[:, 1], hi[:, 0] + 1, hi[:, 1] + 1
    cnt = sat[y1, x1] - sat[y0, x1] - sat[y1, x0] + sat[y0, x0]  # missed pixels in each triangle's box
    seed = np.zeros(len(me.polygons), dtype=bool)
    seed[tri_poly[cnt > 0]] = True
    lv = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", lv)
    tot = np.empty(len(me.polygons), dtype=np.int32)
    me.polygons.foreach_get("loop_total", tot)
    lp = np.repeat(np.arange(len(me.polygons)), tot)  # polygons keep their loops in order
    vin = np.zeros(len(me.vertices), dtype=bool)
    vin[lv[seed[lp]]] = True
    return np.bincount(lp, weights=vin[lv], minlength=len(me.polygons)) > 0


def _fill_part(low, keep):
    """A temporary copy of the low with only the polygons in keep (same placement, UVs, normals and slots)."""
    import bmesh
    me = low.data.copy()
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.faces.ensure_lookup_table()
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if not keep[f.index]], context="FACES")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("vb_fill_part", me)
    o.matrix_world = low.matrix_world.copy()
    bpy.context.scene.collection.objects.link(o)
    return o


def _forget():
    for _g, part, _f in _HITS.values():
        if part is not None:
            me = part.data
            bpy.data.objects.remove(part)
            bpy.data.meshes.remove(me)
    _HITS.clear()
    _BACK.clear()


def _hits(job, low, highs, size, cov, kw, tile):
    """(straight hits, fill part, fill mask): where the straight rays (along the low's split normals) found the high;
    if they missed pixels of the low and no cage object steers the rays, a copy of the low with only the polygons
    around those pixels and the missed pixels where averaged rays from it found the high (else None, None). At a hard
    edge of the low the straight rays of both faces run apart and miss the high's rounded edge between them; averaged
    rays close that gap. Only the polygons around the misses bake twice. Shared by the units of a pair in a job."""
    key = (job.out, low.name, tuple(o.name for o in highs), kw["extrusion"], kw["cage"], size, tile)
    if key not in _HITS:
        if any(k[0] != job.out for k in _HITS):
            _forget()
        white = _constant(WHITE)
        got = bake_pair(low, highs, size, "EMIT", high_build=white, **kw)[..., 0] > 0.5
        part = fill = None
        miss = cov & ~got
        if not kw["cage"] and miss.any() and not low.modifiers:
            part = _fill_part(low, _missed_faces(low.data, miss, size))
            isolate([part] + highs)
            avg = bake_pair(part, highs, size, "EMIT", high_build=white, averaged=True, **kw)[..., 0] > 0.5
            isolate([low] + highs)
            fill = np.flatnonzero(miss & avg)
        _HITS[key] = (np.packbits(got), part, fill)
    packed, part, fill = _HITS[key]
    w, h = size
    got = np.unpackbits(packed, count=w * h).reshape(h, w).astype(bool)
    if fill is not None and len(fill):
        idx, fill = fill, np.zeros(w * h, dtype=bool)
        fill[idx] = True
        fill = fill.reshape(h, w)
    else:
        fill = None
    return got, part, fill


def _backfacing():
    """Emission 1 where the bake ray met a back face of the high."""
    def color(nodes, links):
        return nodes.new("ShaderNodeNewGeometry").outputs["Backfacing"]
    return emission(color)


def _back(job, low, highs, size, kw, tile):
    """Pixels whose straight ray hit a back face of the high: it entered through a hole of the high (an AI import
    whose hole clean closed on the low; a ray that finds nothing behind the hole is a miss) or started inside it; the
    colour found there is the inner wall's."""
    key = (job.out, low.name, tuple(o.name for o in highs), kw["extrusion"], kw["cage"], size, tile)
    if key not in _BACK:
        _BACK[key] = np.packbits(bake_pair(low, highs, size, "EMIT", high_build=_backfacing(), **kw)[..., 0] > 0.5)
    w, h = size
    return np.unpackbits(_BACK[key], count=w * h).reshape(h, w).astype(bool)


def _fill_from_around(arr, keep, bad):
    """Pixels in bad take the colour grown in from the known pixels (keep) around them, up to FILL_RINGS rings,
    block by block (the texture can be large; holes are small)."""
    raster = _RASTER["mod"]
    out = arr.copy()
    h, w = bad.shape
    ys, xs = np.nonzero(bad)
    r, bs = FILL_RINGS, FILL_BLOCK
    for by in range(ys.min() // bs * bs, ys.max() + 1, bs):
        for bx in range(xs.min() // bs * bs, xs.max() + 1, bs):
            sb = bad[by:by + bs, bx:bx + bs]
            if not sb.any():
                continue
            y0, x0 = max(by - r, 0), max(bx - r, 0)
            sub = raster.dilate(arr[y0:min(by + bs + r, h), x0:min(bx + bs + r, w)],
                                keep[y0:min(by + bs + r, h), x0:min(bx + bs + r, w)], r)
            sub = sub.reshape(sub.shape[:2] + arr.shape[2:])
            win = sub[by - y0:by - y0 + sb.shape[0], bx - x0:bx - x0 + sb.shape[1]]
            out[by:by + bs, bx:bx + bs][sb] = win[sb]
    return out


def _projected(job, low, highs, size, cov, tile, kw, kind, n, **b):
    """(array, hits) of bake_pair from the highs onto the low (n channels): rays along the low's split normals, the
    pixels they missed filled from averaged rays where those found the high (see _hits). A tangent-space normal that
    points into the surface came from a back face of the high: the ray started inside it (in a tight inner corner of
    the low the cage reaches into the high beyond the corner), and those pixels take the low's own normal."""
    got, part, fill = _hits(job, low, highs, size, cov, kw, tile)
    arr = bake_pair(low, highs, size, kind, **b, **kw)[..., :n]
    if fill is not None:  # never with a cage object
        isolate([part] + highs)
        alt = bake_pair(part, highs, size, kind, averaged=True, **b, **kw)[..., :n]
        isolate([low] + highs)
        arr, got = np.where(fill[..., None], alt, arr), got | fill
    if kind == "NORMAL" and b.get("normal_space") == "TANGENT":
        arr = np.where((got & (arr[..., 2] < 0.5))[..., None], np.array([0.5, 0.5, 1.0], arr.dtype), arr)
    return arr, got


def _pair(job, u, objs, size, cov, tile=0):
    """A pair unit: returns (image, hit) where hit is 1 where a ray found the high (normal only, else None). Rays run
    along the low's split normals; pixels where they found nothing but the averaged rays did take the averaged
    projection, baked on a copy with only the polygons around them (cov: the low's UV coverage at size)."""
    m, prm = u["map"], u["params"]
    low, highs = objs[0], [job.objects[n] for n in prm["highs"]]
    cage = prm.get("cage_object")
    if cage:
        _match_cage(job.objects[cage], low)
    isolate([low] + highs, extra=[job.objects[cage]] if cage else [])
    kw = {"extrusion": float(prm["extrusion"]), "cage": cage}

    def proj(kind, n, **b):
        return _projected(job, low, highs, size, cov, tile, kw, kind, n, **b)[0]
    if m == "normal":
        img, hit = _projected(job, low, highs, size, cov, tile, kw, "NORMAL", 3, normal_space="TANGENT")
        return img, hit.astype(np.float32)
    if m == "curvature":
        flat_normals(highs)
        return proj("EMIT", 1, high_build=_curvature(prm["radius"])), None
    if m == "thickness":
        return proj("EMIT", 1, high_build=_thickness(prm["distance"])), None
    if m == "id":
        slots = {o.name: [_constant(c) for c in cols] for o, cols in zip(highs, prm["colors"])}
        return proj("EMIT", 3, high_slots=slots), None
    if m in CHANNEL:  # texels whose ray found no high, or met a back face of it, take the colour around them
        arr, got = _projected(job, low, highs, size, cov, tile, kw, "EMIT", 3 if m == "basecolor" else 1,
                              high_make=lambda o: channel_materials(o, m))
        bad = cov & (~got | _back(job, low, highs, size, kw, tile))
        return (_fill_from_around(arr, cov & ~bad, bad) if bad.any() and (cov & ~bad).any() else arr), None
    if m == "height":
        return _height(job, low, highs, size, cov, tile, kw, prm), None
    raise ValueError(f"map {m!r} has no projection recipe yet")


def _shading_normal():
    """The surface's shading normal (smooth, custom split normals included), world space, encoded 0..1."""
    def color(nodes, links):
        g = nodes.new("ShaderNodeNewGeometry")
        mad = nodes.new("ShaderNodeVectorMath")
        mad.operation = "MULTIPLY_ADD"
        mad.inputs[1].default_value = (0.5, 0.5, 0.5)
        mad.inputs[2].default_value = (0.5, 0.5, 0.5)
        links.new(g.outputs["Normal"], mad.inputs[0])
        return mad.outputs["Vector"]
    return emission(color)


def _height(job, low, highs, size, cov, tile, kw, prm):
    """Height bake (bakemaps): the high point each bake ray hit and the low point it started from, both as positions
    over the box lo..hi, and the low's shading normal; d = (high - low) . normal in metres, 0 where no ray found the
    high. -> (h, w, 1) encoded 0.5 + d / span."""
    lo, hi = np.asarray(prm["lo"], np.float64), np.asarray(prm["hi"], np.float64)
    span = np.maximum(hi - lo, 1e-6)
    box = (list(prm["lo"]), list(prm["hi"]))
    hp, got = _projected(job, low, highs, size, cov, tile, kw, "EMIT", 3, high_build=_position(*box))
    isolate([low])
    lp = bake_pixels([low], size, "EMIT", _position(*box))[..., :3]
    nv = bake_pixels([low], size, "EMIT", _shading_normal())[..., :3].astype(np.float64) * 2.0 - 1.0
    isolate([low] + highs)
    nv /= np.maximum(np.linalg.norm(nv, axis=-1, keepdims=True), 1e-9)
    d = (((hp.astype(np.float64) - lp) * span) * nv).sum(-1)
    d = np.where(got, d, 0.0)
    return (0.5 + np.clip(d / float(prm["span"]), -0.5, 0.5))[..., None].astype(np.float32)


CHANNEL = {"basecolor": "Base Color", "metallic": "Metallic", "roughness": "Roughness"}
CHANNEL_DEFAULT = {"basecolor": (0.8, 0.8, 0.8), "metallic": 0.0, "roughness": 0.5}


def channel_materials(o, m, img=None):
    """Per material slot of o: a copy of the material that emits what feeds its Principled input for map m (the
    linked socket, else its value); with img an active image node as bake target."""
    out = []
    for src in list(o.data.materials) or [None]:
        mat = src.copy() if src is not None else bpy.data.materials.new("vb_channel")
        mat.use_nodes = True
        nt = mat.node_tree
        outn = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None) \
            or nt.nodes.new("ShaderNodeOutputMaterial")
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        e = nt.nodes.new("ShaderNodeEmission")
        sock = bsdf.inputs[CHANNEL[m]] if bsdf is not None else None
        if sock is not None and sock.is_linked:
            nt.links.new(sock.links[0].from_socket, e.inputs["Color"])
        else:
            v = sock.default_value if sock is not None else CHANNEL_DEFAULT[m]
            e.inputs["Color"].default_value = (*tuple(v)[:3], 1.0) if m == "basecolor" else (v, v, v, 1.0)
        nt.links.new(e.outputs["Emission"], outn.inputs["Surface"])
        if img is not None:
            node = nt.nodes.new("ShaderNodeTexImage")
            node.image = img
            nt.nodes.active = node
        out.append(mat)
    return out


AO_ATTR = "vb_ao"


def _no_bsdf(nodes, links, out):
    """build() for AO bakes of the bake meshes: an emission instead of the default Principled BSDF. The AO pass reads
    only the shading normal, which is the same either way; shading the BSDF (and tracing its path on) for every
    sample cost about 40% of the bake."""
    e = nodes.new("ShaderNodeEmission")
    links.new(e.outputs["Emission"], out.inputs["Surface"])


def _attr_color(name):
    def color(nodes, links):
        n = nodes.new("ShaderNodeAttribute")
        n.attribute_name = name
        n.attribute_type = "GEOMETRY"
        return n.outputs["Color"]
    return emission(color)


def _ao_group(job, u, objs, size, raster, tile):
    """AO of a rigid group in installed position. Every part has one occluder: its bake mesh (midpoly,
    bevelbake) or its high with floaters (highlow; the low leaves the scene). The bake meshes get AO into the image,
    the highs into the vertex colour attribute vb_ao; then each highlow part projects its highs' vb_ao alone onto
    its low (cage as for its normal map) into the same buffer."""
    prm = u["params"]
    bpy.context.scene.world.light_settings.distance = float(prm["distance"])
    pairs = prm.get("pairs") or []
    if not pairs:
        isolate(objs)
        return bake_pixels(objs, size, "AO", _no_bsdf)[..., :1]
    lows = {p["low"] for p in pairs}
    selfs = [o for o in objs if o.name not in lows]
    highs = [job.objects[n] for p in pairs for n in p["highs"]]
    w, h = size
    out = np.zeros((h, w, 1), dtype=np.float32)
    if selfs:
        stage(selfs + highs, selfs, selfs[0])
        img = bake_pixels(selfs, size, "AO", _no_bsdf)[..., :1]
        cov = np.zeros((h, w), dtype=bool)
        for o in selfs:
            cov |= raster.coverage(o.data, size, "UVMap", tile=tile)
        out[cov] = img[cov]
    for o in highs:
        attr = o.data.color_attributes.get(AO_ATTR) or o.data.color_attributes.new(AO_ATTR, "FLOAT_COLOR", "POINT")
        o.data.color_attributes.active_color = attr
    stage(selfs + highs, highs, highs[0])
    bpy.ops.object.bake(type="AO", target="VERTEX_COLORS", margin=0)
    for p in pairs:
        low, ph, cage = job.objects[p["low"]], [job.objects[n] for n in p["highs"]], p.get("cage_object")
        if cage:
            _match_cage(job.objects[cage], low)
        isolate([low] + ph, extra=[job.objects[cage]] if cage else [])
        cov = raster.coverage(low.data, size, "UVMap", tile=tile)
        img = _projected(job, low, ph, size, cov, tile, {"extrusion": float(p["extrusion"]), "cage": cage}, "EMIT", 1,
                         high_build=_attr_color(AO_ATTR))[0]
        out[cov] = img[cov]
    return out


def _self(job, u, objs, size, raster, tile):
    """A self unit: the bake meshes, baked from their own surface (AO: from the group's occluders)."""
    m, prm = u["map"], u.get("params") or {}
    if m == "ao":
        return _ao_group(job, u, objs, size, raster, tile)
    isolate(objs)
    if m == "position":
        return bake_pixels(objs, size, "EMIT", _position(prm["lo"], prm["hi"]))[..., :3]
    if m == "id":
        slots = {o.name: [_constant(c) for c in cols] for o, cols in zip(objs, prm["colors"])}
        return bake_pixels(objs, size, "EMIT", slots=slots)[..., :3]
    if m == "curvature":
        flat_normals(objs)
        return bake_pixels(objs, size, "EMIT", _curvature(prm["radius"]))[..., :1]
    if m == "thickness":
        return bake_pixels(objs, size, "EMIT", _thickness(prm["distance"]))[..., :1]
    if m == "normal":
        return bake_pixels(objs, size, "NORMAL", bevel_normal(prm["radius"]), normal_space="TANGENT")[..., :3]
    if m in CHANNEL:
        arr = bake_pixels(objs, size, "EMIT", make=lambda o, img: channel_materials(o, m, img))
        return arr[..., :3] if m == "basecolor" else arr[..., :1]
    raise ValueError(f"map {m!r} has no recipe yet")


def _tile_uv(objs, k):
    """Bake through UVMap (tile 0) or through a copy moved by -k, so tile k lands in 0..1."""
    if k == 0:
        _UV["name"] = "UVMap"
        return
    for o in objs:
        me = o.data
        src = me.uv_layers["UVMap"]
        dst = me.uv_layers.get(TILE_UV) or me.uv_layers.new(name=TILE_UV, do_init=False)
        uv = np.empty(len(src.data) * 2, dtype=np.float32)
        src.data.foreach_get("uv", uv)
        uv[0::2] -= k
        dst.data.foreach_set("uv", uv)
    _UV["name"] = TILE_UV


def bake_unit(job, u, raster):
    """Per UDIM tile of the unit: (tile, image, mask, hit or None) at the target resolution."""
    _RASTER["mod"] = raster
    objs = [job.objects[n] for n in u["objects"]]
    w, h = u["res"]
    ss = int(u.get("ss", 1))
    size = (w * ss, h * ss)
    bpy.context.scene.cycles.samples = int(u["samples"])
    out = []
    for k in u.get("tiles") or [0]:
        _tile_uv(objs, k)
        mask = np.zeros((size[1], size[0]), dtype=bool)
        for o in objs:
            mask |= raster.coverage(o.data, size, "UVMap", tile=k)
        if u["way"] == "pair":
            arr, hit = _pair(job, u, objs, size, mask, k)
        else:
            arr, hit = _self(job, u, objs, size, raster, k), None
        unwritten = np.isnan(arr).any(axis=-1)  # see bake_pixels
        if unwritten.any():
            mask &= ~unwritten
            arr = np.where(unwritten[..., None], np.float32(0.0), arr)
        if ss > 1:
            if hit is not None:
                hit = raster.downsample(hit, mask, ss)[0]
            arr, mask = raster.downsample(arr, mask, ss, normal=u["map"] == "normal")
        out.append((k, arr, mask, hit))
    _UV["name"] = "UVMap"
    return out
