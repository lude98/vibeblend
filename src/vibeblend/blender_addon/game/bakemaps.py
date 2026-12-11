"""Bake maps and bake units (spec 10).

A map says how it is baked and stored (arrangement, channels, bits, fill value outside the islands, colour space,
fixed render samples or None for the samples parameter). An asset splits into units, one ledger key each, so a
change rebakes only what it touches: per map and part ('bake/<map>/<part uid>'), AO per map and rigid group
('bake/ao/<group>'); texture sets other than 'main' add '<texset>:' before the unit. Per map and texture set a
compose key ('bake/<map>', 'bake/<map>@<texset>') joins the unit buffers into the image T_<Asset>[_<set>]_<Image>.
Maps that are also game textures carry _Baked (T_<Asset>_Normal_Baked, _BaseColor_Baked): T_<Asset>_Normal,
_BaseColor and _ORM belong to merge, which builds them from authored or baked maps.

height: the signed distance (m) from a highlow low to the high point its bake ray hit, along the low's shading normal
(positive: the high lies above), stored 0.5 + metres / HEIGHT_SPAN_M; parts without a high have no unit (0.5, flat).
vb.texture(height=True) adds the material's detail height and writes T_<Asset>_Height."""
from collections import namedtuple

MapSpec = namedtuple("MapSpec", "name image arrange channels bits fill colorspace samples")
MAPS = {m.name: m for m in (
    MapSpec("normal", "Normal_Baked", "part", 3, 16, (0.5, 0.5, 1.0), "Non-Color", 16),
    MapSpec("ao", "AO", "group", 1, 8, 1.0, "Non-Color", None),
    MapSpec("curvature", "Curvature", "part", 1, 8, 0.5, "Non-Color", 8),
    MapSpec("thickness", "Thickness", "part", 1, 8, 1.0, "Non-Color", 32),
    MapSpec("position", "Position", "part", 3, 16, 0.0, "Non-Color", 1),
    MapSpec("id", "ID", "part", 3, 8, 0.0, "sRGB", 1),
    MapSpec("basecolor", "BaseColor_Baked", "part", 3, 8, 0.8, "sRGB", 1),
    MapSpec("metallic", "Metallic", "part", 1, 8, 0.0, "Non-Color", 1),
    MapSpec("roughness", "Roughness", "part", 1, 8, 0.5, "Non-Color", 1),
    MapSpec("height", "Height_Baked", "part", 1, 16, 0.5, "Non-Color", 1),
)}
HEIGHT_SPAN_M = 0.5  # the height bake's range: 0..1 stands for -0.25..+0.25 m (16 bits: 8 micrometre steps)
DEFAULT = ("normal", "ao", "curvature", "thickness", "position", "id")
INTAKE_MAPS = ("basecolor", "roughness", "metallic", "normal", "ao")  # the bake set of an AI import (vb.intake)
CAGE_Q = 0.995  # intake cage: this quantile of the high-to-low distances, so stray spikes do not set the extrusion
MAX_BAKE_PX = 8192   # longest side of a supersampled bake (memory: one float map at a time)
SS_AUTO_MAX = 2048   # supersample=None: 2x up to this resolution, else 1x
# self units of these maps bake at 1x with ONE_X[map] x ss^2 samples instead of ss x ss sub-pixels (see sampling)
ONE_X = {"thickness": 16}

Unit = namedtuple("Unit", "key map texset unit parts way")


def resolve_maps(value):
    """maps parameter -> tuple of map names (None: DEFAULT). Unknown names raise ValueError with a suggestion."""
    if value is None:
        return DEFAULT
    names = (value,) if isinstance(value, str) else tuple(value)
    from .asset import _suggest
    for n in names:
        if n not in MAPS:
            raise ValueError(f"unknown map {n!r}{_suggest(str(n), list(MAPS))}")
    return tuple(dict.fromkeys(names))


def unit_key(m, texset, unit):
    return f"bake/{m}/{unit}" if texset == "main" else f"bake/{m}/{texset}:{unit}"


def compose_key(m, texset):
    return f"bake/{m}" if texset == "main" else f"bake/{m}@{texset}"


def map_names(files):
    """The image files of a compose record, sorted: without the conflict masks and the 'lit:' before-images."""
    return sorted(n for n in files if not n.startswith(("conflict:", "lit:")))


def texsets(plan):
    ts = sorted(plan.get("texsets") or {"main": {}})
    return ["main"] + [t for t in ts if t != "main"] if "main" in ts else ts


def units(plan, maps):
    """Units in key order: per map its units (texset by texset), compose keys are not included."""
    parts, groups = plan.get("parts") or {}, plan.get("groups") or {}
    by_name = sorted(parts, key=lambda u: (parts[u].get("name", ""), u))
    out = []
    for m in maps:
        spec = MAPS[m]
        for t in texsets(plan):
            if spec.arrange == "group":
                for g in sorted(groups):
                    members = [u for u in sorted(groups[g]) if parts.get(u, {}).get("texset", "main") == t]
                    if members:
                        out.append(Unit(unit_key(m, t, g), m, t, g, members, "group"))
                continue
            for u in by_name:
                rec = parts[u]
                if rec.get("texset", "main") != t:
                    continue
                wf = rec.get("workflow", "midpoly")
                if (m == "normal" and wf == "midpoly") or (m == "height" and wf != "highlow"):
                    continue  # weighted normals: flat in tangent space; no high: no relief. The compose fills it
                way = "pair" if wf == "highlow" and m != "position" else "self"
                out.append(Unit(unit_key(m, t, u), m, t, u, [u], way))
    return out


def uncovered(plan, maps, m, texset):
    """Parts of the texture set without a unit of map m (normal: midpoly parts); the compose fills their islands
    with the map's fill value (flat normal) so padding never bleeds into them."""
    have = {p for u in units(plan, (m,)) if u.texset == texset for p in u.parts}
    parts = plan.get("parts") or {}
    return sorted(p for p in parts if parts[p].get("texset", "main") == texset and p not in have)


def keys(plan, maps):
    """Ledger keys of the bake step: per map its units, then its compose key per texture set."""
    out = []
    us = units(plan, maps)
    for m in maps:
        for t in texsets(plan):
            mine = [u.key for u in us if u.map == m and u.texset == t]
            if mine:  # no units (normal on midpoly only): no image either
                out += mine + [compose_key(m, t)]
    return out


def supersample(res, requested=None):
    """Supersampling factor: None -> 2 up to SS_AUTO_MAX, else 1; explicit values are capped to MAX_BAKE_PX."""
    side = max(res)
    if requested is None:
        return 2 if side <= SS_AUTO_MAX else 1
    ss = max(1, int(requested))
    while ss > 1 and side * ss > MAX_BAKE_PX:
        ss -= 1
    return ss


def sampling(m, way, ss, samples):
    """(supersampling factor, samples) of a unit of map m: as given, but a self unit of a map in ONE_X bakes at 1x
    with max(samples, ONE_X[m] * ss^2) samples. The thickness AO's rays are stratified within one pixel, not across
    sub-pixels: at ss 2, 64 samples at 1x came as close to a 4x reference as 4 x 32 sub-pixel samples (AmmoBox lid:
    rmse 1.0 against 1.1 /255; less noise inside the islands, up to 2/255 more along thin bevel strips, where one
    pixel filter replaces four) for half the rays. Pair units keep the sub-pixels: there an unwritten pixel is a
    miss, which stays black (bakers.bake_pair)."""
    if way == "self" and ss > 1 and m in ONE_X:
        return 1, max(int(samples), ONE_X[m] * ss * ss)
    return ss, int(samples)


# pairs (highlow) ------------------------------------------------------------------------------------------------
_CAGE_CACHE = {}
CAGE_SAMPLES = 100000  # high vertices measured for the automatic cage (strided above; the factor 1.25 covers it)
PARITY_SAMPLES = 20000  # high vertices tested against an explicit cage object (bake.cage)


def high_record(a, uid):
    """The highpoly record of a highlow part ({} when there is none): source, objects, optional color."""
    from . import ledger
    highs = (((ledger.current().step(a.uid, "highpoly") or {}).get("data") or {}).get("highs") or {}).get(uid) or {}
    return highs


def cage_quantile(a, uid):
    """The quantile the automatic cage of a part uses: CAGE_Q for an intake part, None (the largest) otherwise."""
    return CAGE_Q if high_record(a, uid).get("source") == "intake" else None


def high_objects(a, uid, color=False):
    """The high and floaters of a highlow part from the highpoly record (uids for authored, names for built ones).
    color=True: the record's "color" objects (the untouched import of an intake part) when it has them."""
    import bpy
    from . import ids
    highs = high_record(a, uid)
    out = []
    for x in (highs.get("color") if color and highs.get("color") else highs.get("objects", [])):
        o = ids.find(x) or bpy.data.objects.get(x)
        if o is not None and o.type == "MESH":
            out.append(o)
    return out


def high_points(highs):
    """World-space vertices of the evaluated highs (geometry-nodes instances included), strided down to about
    CAGE_SAMPLES."""
    import bpy
    import numpy as np
    from . import realize
    dg = bpy.context.evaluated_depsgraph_get()
    out = []

    def world(me, mw):
        co = np.empty(len(me.vertices) * 3, dtype=np.float64)
        me.vertices.foreach_get("co", co)
        hm = np.array(mw, dtype=np.float64)
        return co.reshape(-1, 3) @ hm[:3, :3].T + hm[:3, 3]
    for h in highs:
        ev = h.evaluated_get(dg)
        me = ev.to_mesh()
        try:
            co = [world(me, h.matrix_world)]
        finally:
            ev.to_mesh_clear()
        co += [world(ob.data, mw) for ob, mw in realize.instances(h, dg) if ob.type == "MESH"]  # bolts on points
        co = np.concatenate(co)
        if len(co) > CAGE_SAMPLES:
            co = co[::int(np.ceil(len(co) / CAGE_SAMPLES))]
        out.append(co)
    return np.concatenate(out) if out else np.zeros((0, 3))


def high_offsets(low, highs):
    """Signed distance of every (sampled) high vertex to the low surface, world space: positive outside the low
    (along the normal of the nearest low face), negative inside. Cached per geometry and placement."""
    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    from . import facets
    key = facets.combine(facets.geometry(low.data), str([list(r) for r in low.matrix_world]),
                         *(facets.geometry(h.data) + facets.modifiers(h) + str([list(r) for r in h.matrix_world])
                           for h in highs))
    if key not in _CAGE_CACHE:
        mw = low.matrix_world
        tree = BVHTree.FromPolygons([mw @ v.co for v in low.data.vertices], [tuple(p.vertices) for p in low.data.polygons])
        d = []
        for p in high_points(highs):
            loc, nrm, _i, dist = tree.find_nearest(Vector(p))
            if dist is not None:
                d.append(dist if (Vector(p) - loc).dot(nrm) >= 0.0 else -dist)
        if len(_CAGE_CACHE) > 64:
            _CAGE_CACHE.clear()
        _CAGE_CACHE[key] = np.array(d, dtype=np.float64)
    return _CAGE_CACHE[key]


def high_distances(low, highs):
    """Distance of every (sampled) high vertex to the low surface, world space (cached, see high_offsets)."""
    import numpy as np
    return np.abs(high_offsets(low, highs))


def auto_cage(low, highs, q=None):
    """Ray extrusion for a pair: 1.25 x the largest distance of a high vertex to the low surface (world space)
    + 0.5 mm, rounded to 0.1 mm. With q, the q-quantile of the distances replaces the largest one."""
    import numpy as np
    d = high_distances(low, highs)
    far = (float(np.quantile(d, q)) if q is not None else float(d.max())) if len(d) else 0.0
    return round(1.25 * far + 0.0005, 4)


def outside_cage(cage, highs):
    """Number of (sampled) high vertices outside the closed cage object (ray parity). Works around the cage's
    centre with a step relative to its size: BVH coordinates are float32, so a fixed tiny step far from the origin
    either re-hits the same face (wrong parity) or never advances (endless loop)."""
    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    me = cage.data
    co = np.empty(len(me.vertices) * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    mw = np.array(cage.matrix_world, dtype=np.float64)
    co = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
    if not len(co):
        return 0
    c = (co.min(axis=0) + co.max(axis=0)) / 2.0
    step = max(1e-6, 1e-5 * float(np.linalg.norm(co.max(axis=0) - co.min(axis=0))))
    tree = BVHTree.FromPolygons([Vector(v) for v in co - c], [tuple(p.vertices) for p in me.polygons])
    pts = high_points(highs)
    if len(pts) > PARITY_SAMPLES:
        pts = pts[::-(-len(pts) // PARITY_SAMPLES)]
    ray = Vector((0.5773, 0.5779, 0.5767)).normalized()  # off-axis: no grazing hits on box-like cages
    limit = len(me.polygons) + 1  # a straight ray crosses each face at most once
    out = 0
    for p in pts - c:
        o, n, last = Vector(p), 0, None
        for _ in range(limit):
            hit = tree.ray_cast(o, ray)
            if hit[0] is None:
                break
            if hit[2] != last:
                n, last = n + 1, hit[2]
            o = hit[0] + ray * step
        out += n % 2 == 0
    return out


def misses(a):
    """{part uid: (missed px, covered px)} of the pair normal units: rays that found no high (holes in the high, a
    cage too small or too large)."""
    from . import ledger
    out = {}
    for k, rec in ledger.current().asset(a.uid)["steps"].items():
        if k.startswith("bake/normal/") and rec.get("miss"):
            u = k.split("/")[2].split(":")[-1]
            m, c = out.get(u, (0, 0))
            out[u] = (m + int(rec["miss"][0]), c + int(rec["miss"][1]))
    return out
