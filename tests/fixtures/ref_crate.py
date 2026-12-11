"""Recreation of the AAA reference Poly Haven 'wooden_crate_01' (stage 3c, docs/referenz.md), loaded inside Blender
with exec(open(path).read()) like crate.py.

build_ref_crate()   scene: collection RefCrate with parts, highs, floaters, Hinge, materials and asset config

Units metres, Z up, front = -Y, bottom at z 0; measured from sections of the reference's mesh (mm):
body 702 x 390 x 307. Front and back: two planks each, 26 thick, over the full length, edges r 4. Ends: three planks
each, 25 thick, between the long planks and 3 mm behind their ends; the top one carries two tabs (|y| 73..151, up to
z 322) that sit in the lid's notches and, between them, a sloped finger grip (14 deep at the top, 67 high). Three
bottom boards inset. Lid: two planks 708 x 195 x 30 (outer top edges r 8, the other edges get the pipeline's bevel) with
notches 48 x 79 x 16 under both ends. Cleats 40 thick, 242 wide at the body and 146 at the face, 37 high, the face's
shallow edges r 6. Rope r 10: a U-loop of arcs and straights over each cleat whose ends go down through holes in it
and are knotted below. Hasp: a wire teardrop (r 2.5) that runs from under a staple on the lid over the lid's front edge
and closes over a ring staple on the body.
Workflows like the reference's look: Body highlow (low = box with the tabs and grips, the end panels recessed; high =
the planks with 1 mm joints, floaters = 19 nail heads), Rope highlow (high = three twisted strands, low = 15-sided
tubes, through the knot as one tube merged with itself so its hidden insides go), the rest midpoly."""
import math

import numpy as np

import bmesh
import bpy

MM = 0.001
EPS = 1e-6
BODY = (351, 195, 307)                 # half x, half y, height
LONG_T, END_T, END_IN = 26, 25, 3      # long plank thickness, end plank thickness, ends behind the long planks' ends
LONG_ROWS = (0, 154, 307)              # long plank rows (z)
END_ROWS = (1, 103, 205, 307)          # end plank rows (z)
TAB = (73, 151, 322)                   # tabs on the top end plank: |y| from, to, top z
GRIP = (240, 14)                       # finger grip (|y| < TAB[0]): starts at this z on the face, this deep at the top
BOTTOM_T = 18
LID = (354, 196, 307, 337)             # half x, half y, z0, z1
NOTCH = (306, 73, 152, 323)            # notch under each lid end: |x| from, |y| from, |y| to, top z
CLEAT = (346, 386, 121, 73, 362, 139, 176)  # x in, x out, half y in, half y out, x where the slope starts, z0, z1
ROPE_R, HOLE = 10, (358, 62)           # rope radius, holes through the cleat (x, |y|)
KNOT = (378, 115)                      # knot centre below the cleat (x, z)
PLANK_R, LID_R = 4.0, 8.0             # plank edges (high), lid top edges (4 segments: under the 30 degree bevel)
JOINT, NAIL_R = 1.0, 5.0
ROPE_SIDES, WIRE_SIDES = 15, 13       # tube sides: facets under 0.5 px at 1024 px/m, edges under the 30 degree bevel


def _mat(name, color, metal, rough):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.use_nodes = True
    b = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    b.inputs["Base Color"].default_value = (*color, 1.0)
    b.inputs["Metallic"].default_value = metal
    b.inputs["Roughness"].default_value = rough
    return m


def _obj(name, bm, coll, mat=None, smooth=False, parent=None):
    me = bpy.data.meshes.new(name)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    if smooth:
        for p in me.polygons:
            p.use_smooth = True
        me.set_sharp_from_angle(angle=math.radians(35.0))  # corners stay crisp, 3-segment bevels smooth
    if mat is not None:
        me.materials.append(mat)
    o = bpy.data.objects.new(name, me)
    coll.objects.link(o)
    if parent is not None:
        o.parent = parent
    return o


def _bevel(bm, width, segments, edges):
    """Bevel (mm) the edges of bm for which edges(a, b) is true (a, b: the edge's vertex positions in metres)."""
    es = [e for e in bm.edges if edges(e.verts[0].co, e.verts[1].co)]
    if es:
        bmesh.ops.bevel(bm, geom=es, offset=width * MM, segments=segments, affect="EDGES", profile=0.5)


def _cuboid(bm, lo, hi, bevel=0.0, segments=2, edges=None):
    """Axis-aligned box from lo to hi (mm) into bm, optionally with its edges bevelled (mm): all of them, or those
    for which edges(a, b) is true."""
    lo, hi = np.array(lo, float) * MM, np.array(hi, float) * MM
    geom = bmesh.ops.create_cube(bm, size=1.0)["verts"]
    bmesh.ops.scale(bm, vec=tuple(hi - lo), verts=geom)
    bmesh.ops.translate(bm, vec=tuple((hi + lo) / 2), verts=geom)
    if bevel:
        es = [e for e in {e for v in geom for e in v.link_edges}
              if edges is None or edges(e.verts[0].co, e.verts[1].co)]
        bmesh.ops.bevel(bm, geom=es, offset=bevel * MM, segments=segments, affect="EDGES", profile=0.5)


def _box_bm(lo, hi, bevel=0.0, segments=2, edges=None):
    bm = bmesh.new()
    _cuboid(bm, lo, hi, bevel, segments, edges)
    return bm


def _prism(bm, poly, axis, a0, a1):
    """Closed prism into bm: the polygon poly (mm, in the two other axes in x, y, z order) extruded along axis
    ('x' | 'y' | 'z') from a0 to a1 (mm)."""
    k = "xyz".index(axis)
    rest = [i for i in range(3) if i != k]

    def v(p, a):
        c = [0.0, 0.0, 0.0]
        c[rest[0]], c[rest[1]], c[k] = p[0] * MM, p[1] * MM, a * MM
        return bm.verts.new(c)

    lo = [v(p, a0) for p in poly]
    hi = [v(p, a1) for p in poly]
    bm.faces.new(lo[::-1])
    bm.faces.new(hi)
    n = len(poly)
    for i in range(n):
        bm.faces.new((lo[i], lo[(i + 1) % n], hi[(i + 1) % n], hi[i]))


def _boolean(bm, others, op="DIFFERENCE"):
    """bm combined with each bmesh of others (op 'DIFFERENCE' | 'UNION'); a new bmesh, the inputs are freed. No others
    with 'UNION': bm merged with itself (its self-intersections resolved, hidden insides removed)."""
    coll = bpy.context.scene.collection

    def mk(b, n):
        me = bpy.data.meshes.new(n)
        bmesh.ops.recalc_face_normals(b, faces=b.faces)
        b.to_mesh(me)
        b.free()
        o = bpy.data.objects.new(n, me)
        coll.objects.link(o)
        return o

    tgt = mk(bm, "_vb_bool")
    cuts = [mk(b, "_vb_cut") for b in others] or [mk(bmesh.new(), "_vb_cut")]
    for c in cuts:
        m = tgt.modifiers.new("b", "BOOLEAN")
        m.operation = op
        m.object = c
        m.use_self = not others
    ev = tgt.evaluated_get(bpy.context.evaluated_depsgraph_get())
    out = bmesh.new()
    out.from_mesh(ev.to_mesh())
    ev.to_mesh_clear()
    bmesh.ops.remove_doubles(out, verts=out.verts[:], dist=1e-6)
    bmesh.ops.dissolve_degenerate(out, edges=out.edges[:], dist=1e-6)
    for o in [tgt] + cuts:
        me = o.data
        bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.meshes.remove(me)
    return out


def _append(bm, other):
    """Join the bmesh other into bm (other is freed)."""
    me = bpy.data.meshes.new("_vb_tmp")
    other.to_mesh(me)
    other.free()
    bm.from_mesh(me)
    bpy.data.meshes.remove(me)


def _grip_cutter(sx):
    """Wedge cutting the finger grip into the end sx: everything in front of the plane through the end planks' face
    at z GRIP[0] and GRIP[1] behind that face at the top, for |y| < TAB[0]."""
    z0, depth = GRIP
    hx, hz = BODY[0], BODY[2]
    face = hx - END_IN
    k = depth / (hz - z0)                 # x per z
    xa, zb = hx + 2, hz + 2
    poly = [(sx * xa, z0 - (xa - face) / k), (sx * xa, zb), (sx * (face - (zb - z0) * k), zb)]
    bm = bmesh.new()
    _prism(bm, poly, "y", -TAB[0], TAB[0])
    return bm


def _vertical(a, b):
    return abs(a.x - b.x) < EPS and abs(a.y - b.y) < EPS


def _frames(pts):
    """Parallel-transport frames (tangent, normal, binormal) along a polyline."""
    t = np.gradient(pts, axis=0)
    t /= np.linalg.norm(t, axis=1, keepdims=True)
    n = np.cross(t[0], (0.0, 0.0, 1.0))
    if np.linalg.norm(n) < 1e-6:
        n = np.cross(t[0], (1.0, 0.0, 0.0))
    ns = [n / np.linalg.norm(n)]
    for i in range(1, len(pts)):
        v = np.cross(t[i - 1], t[i])
        s = np.linalg.norm(v)
        n = ns[-1]
        if s > 1e-9:
            k, ang = v / s, math.atan2(s, float(np.dot(t[i - 1], t[i])))
            n = n * math.cos(ang) + np.cross(k, n) * math.sin(ang) + k * np.dot(k, n) * (1 - math.cos(ang))
        ns.append(n / np.linalg.norm(n))
    n = np.array(ns)
    return t, n, np.cross(t, n)


def _tube(bm, pts, radius, sides):
    """Capped tube of `sides` around the polyline pts (metres)."""
    pts = np.asarray(pts, float)
    _t, n, b = _frames(pts)
    ang = np.arange(sides) * 2 * math.pi / sides
    rings = [[bm.verts.new(tuple(p + radius * (math.cos(a) * n[i] + math.sin(a) * b[i]))) for a in ang]
             for i, p in enumerate(pts)]
    for r0, r1 in zip(rings, rings[1:]):
        for k in range(sides):
            bm.faces.new((r0[k], r0[(k + 1) % sides], r1[(k + 1) % sides], r1[k]))
    bm.faces.new(rings[0][::-1])
    bm.faces.new(rings[-1])


def _ring(bm, centre, ry, rz, radius, segments, sides):
    """Closed elliptical torus (mm) in the y-z plane around centre: radii ry, rz, wire radius. The segments turn the
    tangent by equal angles (360 / segments degrees at every bend): spaced evenly in the ellipse's parameter, the
    tight ends of a 14 x 9 ring bent up to 49 degrees at 13 segments, over the 30 degrees from which hardsurface
    bevels an edge (a 2 mm bevel on a 2 mm wire: faces without area, shade.flat)."""
    th = np.arange(segments) * 2 * math.pi / segments
    f = np.arctan2(rz * np.sin(th), ry * np.cos(th))
    pts = np.stack([np.full_like(f, centre[0]), centre[1] - ry * np.cos(f), centre[2] + rz * np.sin(f)], axis=1) * MM
    _t, n, b = _frames(np.vstack([pts, pts[:1]]))
    # a quarter step: with an odd side count, the facets facing the ring's axis lay in one plane (one face wide, all
    # round the ring), and shade.flat took that strip for a flat area
    ang = (np.arange(sides) + 0.25) * 2 * math.pi / sides
    rings = [[bm.verts.new(tuple(p + radius * MM * (math.cos(a) * n[i] + math.sin(a) * b[i]))) for a in ang]
             for i, p in enumerate(pts)]
    for i in range(segments):
        r0, r1 = rings[i], rings[(i + 1) % segments]
        for k in range(sides):
            bm.faces.new((r0[k], r0[(k + 1) % sides], r1[(k + 1) % sides], r1[k]))


def _resample(pts, step):
    pts = np.asarray(pts, float)
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    u = np.linspace(0.0, s[-1], max(2, int(math.ceil(s[-1] / step)) + 1))
    return np.stack([np.interp(u, s, pts[:, i]) for i in range(3)], axis=1), u


def _spline(pts, step):
    """Catmull-Rom curve through pts (mm), resampled every `step` mm: (n, 3) in metres."""
    p = np.asarray(pts, float)
    p = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
    out = []
    for i in range(1, len(p) - 2):
        p0, p1, p2, p3 = p[i - 1], p[i], p[i + 1], p[i + 2]
        for t in np.linspace(0.0, 1.0, 8, endpoint=False):
            out.append(0.5 * (2 * p1 + (p2 - p0) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t
                              + (3 * p1 - p0 - 3 * p2 + p3) * t ** 3))
    out.append(p[-2])
    return _resample(np.array(out) * MM, step * MM)[0]


def _thin(p, tol):
    """The points of the polyline p (metres) a coarser polyline needs to stay within tol (metres) of it: from each kept
    point the furthest point whose chord passes all points in between within tol."""
    keep, i, n = [0], 0, len(p)
    while i < n - 1:
        j = i + 1
        while j + 1 < n:
            ab = p[j + 1] - p[i]
            q = p[i + 1:j + 1] - p[i]
            if np.linalg.norm(np.cross(q, ab / np.linalg.norm(ab)), axis=1).max() > tol:
                break
            j += 1
        keep.append(j)
        i = j
    return p[keep]


def _unkink(p, rmin, step=0.002, iters=600):
    """The polyline p (metres) resampled every `step` with every bend tighter than radius rmin rounded: a tube of
    radius r folds its inner side where its path turns tighter than r (where the rope leaves the cleat's hole and
    where the knot's ends join it). Points whose circumradius over +-3 samples is below rmin are smoothed together
    with their neighbourhood until none is; wider curves keep their shape and the ends stay."""
    p = _resample(p, step)[0]
    k = 3
    if len(p) <= 2 * k + 2:
        return p
    for _ in range(iters):
        a, b, c = p[:-2 * k], p[k:-k], p[2 * k:]
        cr = np.linalg.norm(np.cross(b - a, c - a), axis=1)
        r = (np.linalg.norm(b - a, axis=1) * np.linalg.norm(c - b, axis=1) * np.linalg.norm(a - c, axis=1)
             / np.maximum(2.0 * cr, 1e-15))
        bad = np.nonzero(r < rmin)[0] + k
        if not len(bad):
            break
        m = np.zeros(len(p), bool)
        for d in range(-2 * k, 2 * k + 1):
            m[np.clip(bad + d, 1, len(p) - 2)] = True
        m[0] = m[-1] = False
        q = p.copy()
        q[1:-1] = 0.5 * p[1:-1] + 0.25 * (p[:-2] + p[2:])
        p = np.where(m[:, None], q, p)
    return p


def _path(pts, tol=0.24, longest=30.0, dense=False, rmin=None):
    """Low-poly path (metres) through the control points pts (mm; dense: pts already is the curve): the Catmull-Rom
    curve thinned to within tol (mm), no segment longer than `longest` (mm). A tube on it shows silhouette facets of at
    most 2 * tol (0.49 px at 1024 px/m). rmin (mm): no bend tighter than this (_unkink)."""
    p = _resample(np.asarray(pts, float) * MM, 0.5 * MM)[0] if dense else _spline(pts, 0.5)
    if rmin:
        p = _resample(_unkink(p, rmin * MM), 0.5 * MM)[0]
    p = _thin(p, tol * MM)
    out = [p[0]]
    for a, b in zip(p, p[1:]):
        n = int(math.ceil(np.linalg.norm(b - a) / (longest * MM)))
        out += [a + (b - a) * k / n for k in range(1, n + 1)]
    return np.array(out)


def _rope_paths(side):
    """Control points (mm) of one handle's rope: {'loop': the U-loop whose ends go into the cleat's holes from above,
    'knot': the end that comes out of hole -y below the cleat, makes the knot and hangs out of it, 'into': the end
    from hole +y that goes into the knot}."""
    hx, hy = HOLE
    xr, zc, yl, zb, rc = 396, CLEAT[6] + 2, 80, 30, 40  # legs at x xr, |y| yl; over the cleat at zc; U bottom, corners
    ro = (xr - hx) / 2
    th = np.linspace(math.pi, 0.0, 41)
    over = np.stack([hx + ro + ro * np.cos(th), -yl + (yl - hy) * (1 + np.cos(th)) / 2, zc + ro * np.sin(th)], axis=1)
    ph = np.linspace(math.pi, 1.5 * math.pi, 31)
    corner = np.stack([np.full_like(ph, xr), -(yl - 2) + rc + rc * np.cos(ph), zb + rc + rc * np.sin(ph)], axis=1)
    half = np.vstack([[(hx, -hy, 165)], over, [(xr, -(yl - 2), zb + rc)], corner])
    loop = np.vstack([half, (half * (1, -1, 1))[::-1]])  # -y half, then the mirrored +y half back to the other hole
    kx, kz = KNOT
    t = np.linspace(0.0, 2 * math.pi, 97)
    tre = np.stack([kx - 20.0 * np.sin(3 * t), 9.5 * (np.sin(t) + 2 * np.sin(2 * t)),
                    kz + 3.0 + 6.0 * (np.cos(t) - 2 * np.cos(2 * t))], axis=1)
    i0 = int(np.argmin(np.linalg.norm(tre[:, 1:] - (-30.0, kz + 25.0), axis=1)))
    tre = np.vstack([tre[i0:-1], tre[:i0]])[:-6]           # the trefoil opened next to the -y hole
    d = tre[-1] - tre[-3]
    tail = tre[-1] + d / np.linalg.norm(d) * 18
    down = [(hx, -hy, 160), (hx, -hy, 141)]
    end = [tuple(tail), tuple(tail + (0, -8, -22))]
    knot = down + [tuple(p) for p in tre] + end
    into = [(hx, hy, 160), (hx, hy, 141), (kx - 6, 22.0, kz + 6), (kx - 4, 10.0, kz + 4)]
    flip = np.array([side, 1.0, 1.0])
    return {k: np.array(v, float) * flip for k, v in (("loop", loop), ("knot", knot), ("into", into))}


def _knot_low(bm, side, paths):
    """The knot's low: the tubes of the knot's end and of the end that goes into it, merged into one surface (an exact
    boolean union with itself): the turns press into each other and their insides go. Following the rope, bake rays
    meet the strands of their own turn; an icosphere shrink-wrapped onto the knot bridged the crevices between the
    turns, and the rendered normals deviated there (bake.compare) because a normal map has no parallax. The knot's
    path is thinned to 0.2 mm: its tight turns would otherwise show 0.51 px facets at 15 sides."""
    k = bmesh.new()
    _tube(k, _path(paths["knot"], rmin=1.3 * ROPE_R, tol=0.2), ROPE_R * MM, ROPE_SIDES)
    _tube(k, _path(paths["into"], rmin=1.3 * ROPE_R, tol=0.2), ROPE_R * MM, ROPE_SIDES)
    _append(bm, _boolean(k, [], "UNION"))


def _strands(bm, path, radius, pitch=0.032, step=0.003, sides=10):
    """Three strands twisted around the path (metres): the high of a rope."""
    pts, u = _resample(_unkink(path, 1.3 * radius), step)
    _t, n, b = _frames(pts)
    for s in range(3):
        th = 2 * math.pi * s / 3 + 2 * math.pi * u / pitch
        c = pts + 0.55 * radius * (np.cos(th)[:, None] * n + np.sin(th)[:, None] * b)
        _tube(bm, c, 0.5 * radius, sides)


def _nail(bm, centre, normal):
    """Flat dome (a nail head) on a face with outward normal `normal`."""
    geom = bmesh.ops.create_uvsphere(bm, u_segments=12, v_segments=6, radius=NAIL_R * MM)["verts"]
    below = [v for v in geom if v.co.z < -1e-7]
    bmesh.ops.delete(bm, geom=below, context="VERTS")
    geom = [v for v in geom if v.is_valid]
    bmesh.ops.scale(bm, vec=(1.0, 1.0, 0.4), verts=geom)
    z = np.array(normal, float)
    z /= np.linalg.norm(z)
    x = np.cross((0.0, 0.0, 1.0), z) if abs(z[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    for v in geom:
        p = v.co.x * x + v.co.y * y + (v.co.z - 0.0005) * z
        v.co = tuple(np.array(centre, float) + p)


def _body_low():
    hx, hy, hz = BODY
    cut = [_grip_cutter(sx) for sx in (-1, 1)]
    for sx in (-1, 1):  # the end panels 3 mm behind the long planks' ends, as in the high
        xa, xb = sorted((sx * (hx - END_IN), sx * (hx + 2)))
        cut.append(_box_bm((xa, -(hy - LONG_T), -1), (xb, hy - LONG_T, hz + 1)))
    bm = _boolean(_box_bm((-hx, -hy, 0), (hx, hy, hz), PLANK_R, 3, _vertical), cut)
    bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(1.0), verts=bm.verts[:], edges=bm.edges[:])
    es = [e for e in bm.edges if e.is_manifold and math.radians(1.0) < e.calc_face_angle(0.0) < math.radians(60.0)]
    bmesh.ops.bevel(bm, geom=es, offset=PLANK_R * MM, segments=3, affect="EDGES", profile=0.5, clamp_overlap=True)
    tabs = []
    for sx in (-1, 1):
        xa, xb = sorted((sx * (hx - END_IN - END_T), sx * (hx - END_IN)))
        for sy in (-1, 1):
            ya, yb = sorted((sy * TAB[0], sy * TAB[1]))
            tabs.append(_box_bm((xa, ya, hz - 1), (xb, yb, TAB[2])))
    return _boolean(bm, tabs, "UNION")


def _body_high(bm):
    hx, hy, hz = BODY
    j = JOINT / 2
    for sy in (-1, 1):  # front and back: two planks over the full length
        y0, y1 = sorted((sy * hy, sy * (hy - LONG_T)))
        for z0, z1 in zip(LONG_ROWS, LONG_ROWS[1:]):
            _cuboid(bm, (-hx, y0, z0 + (j if z0 else 0)), (hx, y1, z1 - (j if z1 < hz else 0)), PLANK_R, 3)
    yi = hy - LONG_T - j
    for sx in (-1, 1):  # ends: three planks between the long ones, the top one with tabs and the finger grip
        x0, x1 = sorted((sx * (hx - END_IN), sx * (hx - END_IN - END_T)))
        for k, (z0, z1) in enumerate(zip(END_ROWS, END_ROWS[1:])):
            lo, hi = (x0, -yi, z0 + (j if k else 0)), (x1, yi, z1 - (j if k < 2 else 0))
            if k < 2:
                _cuboid(bm, lo, hi, PLANK_R, 3)
                continue
            top = _boolean(_box_bm(lo, hi), [_grip_cutter(sx)])  # bevelled after the cut: the grip gets rounded too
            bmesh.ops.dissolve_limit(top, angle_limit=math.radians(1.0), verts=top.verts[:], edges=top.edges[:])
            es = [e for e in top.edges if e.is_manifold and e.calc_face_angle(0.0) > math.radians(1.0)]
            bmesh.ops.bevel(top, geom=es, offset=PLANK_R * MM, segments=3, affect="EDGES", profile=0.5,
                            clamp_overlap=True)
            _append(bm, top)
            for sy in (-1, 1):
                ya, yb = sorted((sy * (TAB[0] + j), sy * TAB[1]))
                _cuboid(bm, (x0, ya, hz - 3), (x1, yb, TAB[2]), 2.0, 3)
    xb = hx - END_IN - END_T - j
    cuts = np.linspace(-yi, yi, 4)
    for ya, yb in zip(cuts, cuts[1:]):  # three bottom boards, inset
        _cuboid(bm, (-xb, ya + j, END_ROWS[0]), (xb, yb - j, END_ROWS[0] + BOTTOM_T), 2.0, 3)
    xk, yk = hx - END_IN - END_T + 2, hy - LONG_T + 2  # backing: gives the joints a bottom, behind the finger grips
    _cuboid(bm, (-xk, -yk, 3), (xk, yk, hz - 2))


def _nails(bm):
    hx, hy, _hz = BODY
    for sy in (-1, 1):
        for sx in (-1, 1):
            for z in (272, 183, 125, 33):
                _nail(bm, (sx * (hx - END_IN - END_T / 2) * MM, sy * hy * MM, z * MM), (0.0, sy, 0.0))
        _nail(bm, (0.0, sy * hy * MM, 23 * MM), (0.0, sy, 0.0))
    _nail(bm, (0.0, hy * MM, 271 * MM), (0.0, 1.0, 0.0))


def _lid_plank(front):
    lx, ly, z0, z1 = LID
    s = -1 if front else 1
    y0, y1 = sorted((s * ly, s * 1.0))
    bm = _box_bm((-lx, y0, z0), (lx, y1, z1))

    def at(p, z):
        return abs(p.z - z * MM) < EPS

    def seam(p):
        return abs(abs(p.y) - MM) < EPS

    def corner(a, b):  # the plank's two outer vertical edges
        return _vertical(a, b) and abs(abs(a.x) - lx * MM) < EPS and abs(abs(a.y) - ly * MM) < EPS

    _bevel(bm, LID_R, 4, lambda a, b: (at(a, z1) and at(b, z1) and not (seam(a) and seam(b))) or corner(a, b))
    nx, ny0, ny1, nz = NOTCH
    cut = []
    for sx in (-1, 1):
        xa, xb = sorted((sx * nx, sx * (lx + 5)))
        ya, yb = sorted((s * ny0, s * ny1))
        cut.append(_box_bm((xa, ya, z0 - 2), (xb, yb, nz)))
    return _boolean(bm, cut)


def _cleat(side):
    xi, xo, yi, yo, xs, z0, z1 = CLEAT
    poly = [(side * x, y) for x, y in ((xi, -yi), (xs, -yi), (xo, -yo), (xo, yo), (xs, yi), (xi, yi))]
    bm = bmesh.new()
    _prism(bm, poly if side > 0 else poly[::-1], "z", z0, z1)
    # the face/slope edges are flatter than the hardsurface bevel's 30 degrees: rounded here
    _bevel(bm, 6.0, 2, lambda a, b: _vertical(a, b) and abs(abs(a.x) - xo * MM) < EPS)
    return bm


def _hasp():
    """The hasp: a wire teardrop hanging from under a staple on the lid, closing over the body's staple; one bmesh with
    the wire and the lid staple."""
    _lx, ly, _z0, z1 = LID
    r, ys = 2.5, -137
    top, ye, ze, re = z1 + r, -ly + LID_R, z1 - LID_R, LID_R + r   # wire over the lid top, its edge arc
    yd, zt, w, h = ye - re, 296, 15.4, 45.5                       # the drop: hangs at y yd from z zt, width, height
    a = np.linspace(0.0, math.pi / 2, 21)
    leg = np.vstack([[(ys - 6, top)], np.stack([ye - re * np.sin(a), ze + re * np.cos(a)], axis=1), [(yd, zt)]])
    t = np.linspace(0.0, 2 * math.pi, 241)                        # teardrop: smooth into both legs at its cusp
    drop = np.stack([-w * np.sin(t) * np.sin(t / 2) ** 2 - 2.5 * np.cos(t / 2) - 3.0 * np.sin(t / 2) ** 2,
                     yd - 6.0 * (1 - np.cos(t)) / 2, zt - h * (1 - np.cos(t)) / 2], axis=1)
    pts = np.vstack([np.column_stack([np.full(len(leg), -2.5), leg]), drop[1:-1],
                     np.column_stack([np.full(len(leg), 2.5), leg])[::-1]])
    bm = bmesh.new()
    _tube(bm, _path(pts, dense=True), r * MM, WIRE_SIDES)
    f = np.linspace(0.0, math.pi, 9)                # the lid staple: a U standing on the lid
    staple = np.stack([6.0 * np.cos(f), np.full_like(f, ys), z1 - 3 + 14.0 * np.sin(f)], axis=1)
    _tube(bm, staple * MM, 2.0 * MM, WIRE_SIDES)
    return bm


def build_ref_crate():
    old = bpy.data.collections.get("RefCrate")
    if old is not None:
        for o in list(old.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.collections.remove(old)
    coll = bpy.data.collections.new("RefCrate")
    bpy.context.scene.collection.children.link(coll)
    # the reference's texture averages (linear base colour, roughness, metallic) per material; wood metallic 0 where
    # its texture says 0.28 (wood is a dielectric)
    wood = _mat("RefWood", (0.166, 0.062, 0.022), 0.0, 0.61)
    rope = _mat("RefRope", (0.153, 0.095, 0.055), 0.0, 0.92)
    iron = _mat("RefIron", (0.075, 0.073, 0.071), 0.75, 0.59)
    hx, hy, hz = BODY

    _obj("Body", _body_low(), coll, wood)
    bm = bmesh.new()
    _body_high(bm)
    _obj("Body_high", bm, coll, wood, smooth=True)
    bm = bmesh.new()
    _nails(bm)
    _obj("Body_high_nails", bm, coll, iron, smooth=True)

    lx, ly, lz0, lz1 = LID
    _obj("Lid_Front", _lid_plank(True), coll, wood, smooth=True)
    _obj("Lid_Back", _lid_plank(False), coll, wood, smooth=True)
    hinge = bpy.data.objects.new("Hinge", None)
    hinge.empty_display_size = 0.05
    coll.objects.link(hinge)
    hinge.location = (0.0, ly * MM, lz0 * MM)

    for side, name in ((-1, "Cleat_L"), (1, "Cleat_R")):
        _obj(name, _cleat(side), coll, wood, smooth=True)

    for side, name in ((-1, "Rope_L"), (1, "Rope_R")):
        paths = _rope_paths(side)
        bm = bmesh.new()
        _tube(bm, _path(paths["loop"], dense=True, rmin=1.3 * ROPE_R), ROPE_R * MM, ROPE_SIDES)
        _knot_low(bm, side, paths)
        _obj(name, bm, coll, rope, smooth=True)
        bm = bmesh.new()
        _strands(bm, paths["loop"] * MM, ROPE_R * MM)
        for k in ("knot", "into"):
            _strands(bm, _spline(paths[k], 3), ROPE_R * MM)
        _obj(name + "_high", bm, coll, rope, smooth=True)

    _obj("Latch", _hasp(), coll, iron, smooth=True)
    bm = bmesh.new()  # the staple on the body the hasp closes over: a ring, its back half in the plank
    _ring(bm, (0.0, -(hy - 2), 264.5), 14.0, 9.0, 2.0, 16, WIRE_SIDES)  # 16: 0.42 px facets where it is flattest
    _obj("Staple", bm, coll, iron, smooth=True)

    xo = CLEAT[1]
    for name, lo, hi in (("UCX_SM_RefCrate_Body_00", (-xo, -hy, 0), (xo, hy, hz)),
                         ("UCX_SM_RefCrate_Lid_00", (-lx, -ly, lz0), (lx, ly, lz1))):
        bm = bmesh.new()
        _cuboid(bm, lo, hi)
        c = _obj(name, bm, coll)
        c.display_type = "WIRE"
        c.hide_render = True

    groups = {"body": ["Body", "Cleat_L", "Cleat_R", "Rope_L", "Rope_R", "Staple"],
              "lid": ["Lid_Front", "Lid_Back", "Latch"]}
    meshes = {"SM_RefCrate_Body": groups["body"], "SM_RefCrate_Lid": groups["lid"]}
    vb.asset("#RefCrate", rigid_groups=groups, merge=meshes, pivots={"SM_RefCrate_Lid": "Hinge"},  # noqa: F821
             part_workflows={"Body": "highlow", "Rope_L": "highlow", "Rope_R": "highlow"},
             camera="first_person", platform="pc_high", texel=2400)
    bpy.context.view_layer.update()
    return {"parts": groups["body"] + groups["lid"], "groups": groups, "meshes": meshes}
