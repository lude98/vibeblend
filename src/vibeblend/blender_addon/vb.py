"""vb - compact helpers for vibecoding Blender (available as `vb` in exec).

Design rules: data API instead of bpy.ops (fast, works headless and without UI
context), sane defaults, names or objects accepted everywhere, angles in degrees,
colours as hex '#rrggbb' (sRGB) or RGB(A) tuples (linear), return the created thing.
Works on Blender 4.2 LTS ... 5.x.
"""
import bisect
import contextlib
import fnmatch
import math
import os

import bmesh
import bpy
from mathutils import Matrix, Vector

from . import compat
from . import nodedsl as _dsl

__all__ = []


def _export(fn):
    __all__.append(fn.__name__)
    return fn


# ---------------------------------------------------------------- basics

@_export
def obj(name):
    """Object by name (accepts an object too). Raises with close matches."""
    if isinstance(name, bpy.types.Object):
        return name
    o = bpy.data.objects.get(name)
    if o is None:
        import difflib
        c = difflib.get_close_matches(name, bpy.data.objects.keys(), 5, 0.4)
        raise KeyError(f"no object '{name}'" + (f"; did you mean {c}" if c else f"; objects: {bpy.data.objects.keys()[:30]}"))
    return o


def _objs(items):
    if items is None:
        return []
    if isinstance(items, (str, bpy.types.Object)):
        items = [items]
    out = []
    for it in items:
        if isinstance(it, str) and any(ch in it for ch in "*?["):
            out += [o for o in bpy.data.objects if fnmatch.fnmatchcase(o.name, it)]
        else:
            out.append(obj(it))
    return out


@_export
def ls(pattern="*", type=None):
    """Objects matching a glob (and optional TYPE) in the current scene."""
    return [o for o in bpy.context.scene.objects if fnmatch.fnmatchcase(o.name, pattern) and (type is None or o.type == type.upper())]


def color(c):
    """'#ff8800' / (r,g,b) / (r,g,b,a) / 0.5 -> linear RGBA tuple."""
    if c is None:
        return None
    if isinstance(c, str):
        if c.startswith("#"):
            return _dsl.hex_to_rgba(c)
        named = {"white": "#ffffff", "black": "#000000", "red": "#ff0000", "green": "#00ff00", "blue": "#0000ff",
                 "yellow": "#ffff00", "orange": "#ff8000", "purple": "#8000ff", "gray": "#808080", "grey": "#808080",
                 "cyan": "#00ffff", "magenta": "#ff00ff", "pink": "#ff80c0", "brown": "#804020", "gold": "#ffc030"}
        if c.lower() in named:
            return _dsl.hex_to_rgba(named[c.lower()])
        raise ValueError(f"colour '{c}': use '#rrggbb' or (r,g,b)")
    if isinstance(c, (int, float)):
        return (float(c),) * 3 + (1.0,)
    c = tuple(float(x) for x in c)
    return c + (1.0,) if len(c) == 3 else c


_export(color)


def _coll(coll):
    if coll is None:
        return bpy.context.collection or bpy.context.scene.collection
    if isinstance(coll, bpy.types.Collection):
        return coll
    return collection(coll)


@_export
def collection(name, parent=None):
    """Get or create a collection (linked under parent or the scene)."""
    c = bpy.data.collections.get(name)
    if c is None:
        c = bpy.data.collections.new(name)
    par = _coll(parent) if parent else bpy.context.scene.collection
    if c.name not in par.children and c != par:
        try:
            par.children.link(c)
        except RuntimeError:
            pass
    return c


@_export
def move(objs, coll):
    """Move object(s) to a collection (unlink from others)."""
    c = _coll(coll)
    for o in _objs(objs):
        for uc in list(o.users_collection):
            uc.objects.unlink(o)
        c.objects.link(o)
    return c


def _rot(rot):
    if rot is None:
        return None
    if isinstance(rot, (int, float)):
        rot = (0, 0, rot)
    return tuple(math.radians(a) for a in rot)


def _place(o, loc=None, rot=None, scale=None, parent=None, coll=None):
    _coll(coll).objects.link(o)
    if loc is not None:
        o.location = loc
    if rot is not None:
        o.rotation_euler = _rot(rot)
    if scale is not None:
        o.scale = (scale,) * 3 if isinstance(scale, (int, float)) else scale
    if parent is not None:
        o.parent = obj(parent)
    return o


# ---------------------------------------------------------------- creation

def _torus(bm, R=1.0, r=0.25, seg=48, rseg=12):
    verts = []
    for i in range(seg):
        a = 2 * math.pi * i / seg
        ca, sa = math.cos(a), math.sin(a)
        ring = []
        for j in range(rseg):
            b = 2 * math.pi * j / rseg
            x = (R + r * math.cos(b)) * ca
            y = (R + r * math.cos(b)) * sa
            z = r * math.sin(b)
            ring.append(bm.verts.new((x, y, z)))
        verts.append(ring)
    for i in range(seg):
        for j in range(rseg):
            a, b = verts[i][j], verts[(i + 1) % seg][j]
            c, d = verts[(i + 1) % seg][(j + 1) % rseg], verts[i][(j + 1) % rseg]
            bm.faces.new((a, b, c, d))


@_export
def mesh(kind, name=None, size=2.0, radius=1.0, depth=2.0, segments=32, rings=16, subdiv=2, fill=True,
         loc=None, rot=None, scale=None, dims=None, mat=None, parent=None, coll=None, smooth=None, minor=0.25,
         bevel=None, bevel_segments=4):
    """Primitive mesh object via bmesh (no bpy.ops, works headless).
    kind: cube plane grid circle uvsphere|sphere icosphere|ico cylinder cone torus monkey.
    size=edge length (cube/plane/grid), radius/depth like bpy.ops defaults, rot in degrees,
    dims=(x,y,z) final dimensions (None keeps an axis), built into the mesh: scale stays as given, so bevels and
    other modifiers work in metres. mat=Material|name, smooth=True|angle_deg.
    bevel=radius in m rounds every edge sharper than 30 deg in the mesh (real objects have no knife edges: pressed
    steel 5-15 mm, cast or moulded 2-6 mm, machined 0.5-1 mm), bevel_segments=4 (22.5 deg steps: the game pipeline
    leaves them as they are; a highlow low: 2-3, a high: 6+; a midpoly part needs none, hardsurface bevels it);
    shades smooth unless smooth is given."""
    k = kind.lower().replace("_", "")
    bm = bmesh.new()
    uv = bm.loops.layers.uv.new("UVMap")
    if k == "cube":
        bmesh.ops.create_cube(bm, size=size, calc_uvs=True)
    elif k in ("plane", "grid"):
        n = 1 if k == "plane" else max(1, int(segments if segments != 32 else 10))
        bmesh.ops.create_grid(bm, x_segments=n, y_segments=n, size=size / 2, calc_uvs=True)
    elif k == "circle":
        bmesh.ops.create_circle(bm, cap_ends=fill, segments=segments, radius=radius, calc_uvs=True)
    elif k in ("uvsphere", "sphere"):
        bmesh.ops.create_uvsphere(bm, u_segments=segments, v_segments=rings, radius=radius, calc_uvs=True)
    elif k in ("icosphere", "ico"):
        bmesh.ops.create_icosphere(bm, subdivisions=subdiv, radius=radius, calc_uvs=True)
    elif k == "cylinder":
        bmesh.ops.create_cone(bm, cap_ends=fill, segments=segments, radius1=radius, radius2=radius, depth=depth, calc_uvs=True)
    elif k == "cone":
        bmesh.ops.create_cone(bm, cap_ends=fill, segments=segments, radius1=radius, radius2=0.0, depth=depth, calc_uvs=True)
    elif k == "torus":
        _torus(bm, radius, minor, segments + 16 if segments == 32 else segments, max(6, rings - 4))
    elif k in ("monkey", "suzanne"):
        bmesh.ops.create_monkey(bm)
    else:
        bm.free()
        raise ValueError(f"unknown mesh kind '{kind}'. kinds: cube plane grid circle sphere ico cylinder cone torus monkey")
    del uv
    if dims is not None:
        sc = (scale,) * 3 if isinstance(scale, (int, float)) else (scale or (1.0, 1.0, 1.0))
        co = [v.co for v in bm.verts]
        f = []
        for i, t in enumerate(tuple(dims) + (None,) * (3 - len(dims))):
            ext = (max(c[i] for c in co) - min(c[i] for c in co)) * abs(sc[i]) if co else 0.0
            f.append(t / ext if t is not None and ext > 1e-12 else 1.0)
        bmesh.ops.scale(bm, vec=f, verts=bm.verts)
    if bevel:
        edges = [e for e in bm.edges if len(e.link_faces) == 2 and e.calc_face_angle(0.0) > math.radians(30)]
        bmesh.ops.bevel(bm, geom=edges, offset=bevel, segments=max(1, int(bevel_segments)), profile=0.5,
                        affect="EDGES", clamp_overlap=True)
        if smooth is None:
            smooth = True
    me = bpy.data.meshes.new(name or kind.capitalize())
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new(name or kind.capitalize(), me)
    _place(o, loc, rot, scale, parent, coll)
    if smooth:
        shade(o, smooth if not isinstance(smooth, bool) else None)
    if mat is not None:
        assign(o, mat)
    return o


@_export
def add(kind, name=None, **kw):
    """Universal creator: mesh kinds (see vb.mesh) plus empty, text, camera, light kinds
    (point sun spot area), curve. kw: loc rot scale parent coll mat ..."""
    k = kind.lower()
    if k in ("point", "sun", "spot", "area"):
        return light(k, name=name, **kw)
    if k == "camera":
        return camera(name=name or "Camera", **kw)
    if k == "empty":
        o = bpy.data.objects.new(name or "Empty", None)
        o.empty_display_type = kw.pop("display", "PLAIN_AXES")
        o.empty_display_size = kw.pop("size", 1.0)
        return _place(o, kw.get("loc"), kw.get("rot"), kw.get("scale"), kw.get("parent"), kw.get("coll"))
    if k == "text":
        return text(kw.pop("body", name or "Text"), name=name, **kw)
    if k == "curve":
        return curve(kw.pop("points"), name=name, **kw)
    return mesh(k, name=name, **kw)


@_export
def text(body, name=None, size=1.0, extrude=0.0, bevel=0.0, align="CENTER", loc=None, rot=None, mat=None, coll=None, parent=None, font=None):
    """3D text object. align: LEFT CENTER RIGHT."""
    cu = bpy.data.curves.new(name or "Text", "FONT")
    cu.body = body
    cu.size = size
    cu.extrude = extrude
    cu.bevel_depth = bevel
    cu.align_x = align.upper()
    cu.align_y = "CENTER"
    if font:
        cu.font = bpy.data.fonts.load(font, check_existing=True)
    o = bpy.data.objects.new(name or "Text", cu)
    _place(o, loc, rot, None, parent, coll)
    if mat is not None:
        assign(o, mat)
    return o


@_export
def curve(points, name=None, kind="POLY", closed=False, bevel=0.0, resolution=12, loc=None, rot=None, mat=None, coll=None, fill_caps=True):
    """Curve through points [(x,y,z),...]. kind: POLY BEZIER(auto handles) NURBS. bevel=tube radius."""
    cu = bpy.data.curves.new(name or "Curve", "CURVE")
    cu.dimensions = "3D"
    cu.resolution_u = resolution
    cu.bevel_depth = bevel
    cu.use_fill_caps = fill_caps
    k = kind.upper()
    if k == "BEZIER":
        sp = cu.splines.new("BEZIER")
        sp.bezier_points.add(len(points) - 1)
        for bp, p in zip(sp.bezier_points, points):
            bp.co = p
            bp.handle_left_type = bp.handle_right_type = "AUTO"
    else:
        sp = cu.splines.new(k)
        sp.points.add(len(points) - 1)
        for pt, p in zip(sp.points, points):
            pt.co = (*p[:3], 1.0)
        if k == "NURBS":
            sp.use_endpoint_u = True
            sp.order_u = min(4, len(points))
    sp.use_cyclic_u = closed
    o = bpy.data.objects.new(name or "Curve", cu)
    _place(o, loc, rot, None, None, coll)
    if mat is not None:
        assign(o, mat)
    return o


# ---------------------------------------------------------------- hard-surface forms

_AXES = {"X": 0, "Y": 1, "Z": 2}


def _faces(face):
    """'+Y' / '-Z' / '+Y -Y' / ('+X', '-X') -> [(axis index, sign)]."""
    out = []
    for f in (face.replace(",", " ").split() if isinstance(face, str) else face):
        f = f.strip().upper()
        if len(f) != 2 or f[0] not in "+-" or f[1] not in _AXES:
            raise ValueError(f"face '{f}': use +X -X +Y -Y +Z -Z (object bounding box sides), several as '+Y -Y'")
        out.append((_AXES[f[1]], 1.0 if f[0] == "+" else -1.0))
    return out


def _sstep(e0, e1, x):
    import numpy as np
    t = np.clip((x - e0) / max(e1 - e0, 1e-9), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _coords(me):
    import numpy as np
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    return co.reshape(-1, 3)


def _remesh(o, voxel):
    """Replace o's mesh by its voxel remesh (keeps material slots, shades smooth)."""
    rm = o.modifiers.new("_vb_remesh", "REMESH")
    rm.mode, rm.voxel_size = "VOXEL", voxel
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(o.evaluated_get(dg))
    o.modifiers.remove(rm)
    mats = list(o.data.materials)
    old, o.data = o.data, me
    if not me.materials:
        for m in mats:
            me.materials.append(m)
    if old.users == 0:
        bpy.data.meshes.remove(old)
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()


def _fillet(points, r, closed, step=15.0):
    """POLY corners rounded with radius r (arcs of <= step degrees per segment)."""
    P = [Vector(p) for p in points]
    n = len(P)
    out = []
    for i, c in enumerate(P):
        if not closed and i in (0, n - 1):
            out.append(c)
            continue
        a, b = P[i - 1], P[(i + 1) % n]
        da, db = (c - a), (b - c)
        if da.length < 1e-9 or db.length < 1e-9:
            continue
        da.normalize()
        db.normalize()
        turn = da.angle(db, 0.0)
        if turn < 1e-3:
            out.append(c)
            continue
        t = min(r * math.tan(turn / 2), (c - a).length / 2, (b - c).length / 2)
        rr = t / math.tan(turn / 2)
        p1, p2 = c - da * t, c + db * t
        bis = (db - da).normalized()
        ctr = c + bis * (rr / math.cos(turn / 2))
        v1, v2 = p1 - ctr, p2 - ctr
        k = max(2, int(math.ceil(math.degrees(turn) / step)))
        out += [ctr + v1.slerp(v2, j / k).normalized() * rr for j in range(k + 1)]   # slerp gives unit vectors
    return [tuple(p) for p in out]


@_export
def tube(points, radius=0.01, name=None, kind="POLY", closed=False, segments=16, resolution=6, caps=True,
         fillet=0.0, loc=None, rot=None, mat=None, coll=None, parent=None):
    """Smooth mesh tube along points (a curve with bevel, converted): handles, rails, pipes, cables, weld beads, rolled
    rims. kind POLY BEZIER NURBS like vb.curve; segments around (16: faces 22.5 deg apart, so hardsurface keeps
    them smooth), resolution per span (BEZIER/NURBS), caps closes open ends, fillet=bend radius in m for POLY
    corners (bent rod or tube: 1-3 x radius). Returns the mesh object."""
    if fillet and kind.upper() == "POLY" and len(points) > 2:
        points = _fillet(points, fillet, closed)
    c = curve(points, (name or "Tube") + "_vbcurve", kind, closed, bevel=radius, resolution=resolution, coll=coll,
              fill_caps=caps)
    c.data.bevel_resolution = max(0, (int(segments) - 4) // 2)
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(c.evaluated_get(dg))
    cu = c.data
    bpy.data.objects.remove(c)
    bpy.data.curves.remove(cu)
    b = bmesh.new()    # the curve's caps come loose: weld them on, so the rim is a real (bevelable) edge
    b.from_mesh(me)
    bmesh.ops.remove_doubles(b, verts=b.verts, dist=radius * 1e-3)
    b.to_mesh(me)
    b.free()
    me.name = name or "Tube"
    o = bpy.data.objects.new(name or "Tube", me)
    _place(o, loc, rot, None, parent, coll)
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()
    if mat is not None:
        assign(o, mat)
    return o


def _pchip(x, y, xs):
    """Monotone cubic (Fritsch-Carlson) through (x, y), evaluated at xs: smooth, no overshoot between stations."""
    n = len(x)
    if n == 1:
        return [y[0]] * len(xs)
    h = [x[i + 1] - x[i] for i in range(n - 1)]
    d = [(y[i + 1] - y[i]) / h[i] for i in range(n - 1)]
    m = [d[0]] + [0.0] * (n - 2) + [d[-1]]
    for i in range(1, n - 1):
        if d[i - 1] * d[i] > 0.0:
            w1, w2 = 2.0 * h[i] + h[i - 1], h[i] + 2.0 * h[i - 1]
            m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
    out = []
    for t in xs:
        i = min(max(bisect.bisect_right(x, t) - 1, 0), n - 2)
        s = (t - x[i]) / h[i]
        out.append((1 + 2 * s) * (1 - s) ** 2 * y[i] + s * (1 - s) ** 2 * h[i] * m[i]
                   + s * s * (3 - 2 * s) * y[i + 1] + s * s * (s - 1) * h[i] * m[i + 1])
    return out


def _superellipse(w, h, p, segments):
    """Cross-section points (u, v): |2u/w|^p + |2v/h|^p = 1, vertex 0 on +u, counter-clockwise."""
    e = 2.0 / max(p, 0.5)
    out = []
    for k in range(segments):
        a = 2.0 * math.pi * k / segments
        c, s = math.cos(a), math.sin(a)
        out.append((math.copysign(abs(c) ** e, c) * w / 2.0, math.copysign(abs(s) ** e, s) * h / 2.0))
    return out


def _lerp(x, y, t):
    i = min(max(bisect.bisect_right(x, t) - 1, 0), len(x) - 2)
    f = (t - x[i]) / (x[i + 1] - x[i])
    return y[i] + (y[i + 1] - y[i]) * f


@_export
def loft(path, sizes, name=None, shape=2.0, side=None, segments=32, smooth=True, resolution=6, caps=True,
         bevel=None, loc=None, rot=None, mat=None, coll=None, parent=None):
    """Mesh swept along path with a cross-section that changes: tapered and swelling handles, necks, forged heads,
    claws, horns, blades, bottles (a straight path). path: points [(x, y, z), ...] in the object; sizes: one per
    point, (width, height) in m or a number (round: that diameter). width lies along side ('X' 'Y' 'Z' or a vector,
    kept perpendicular to the path; default X, Y for a path that starts along X), height across path and width.
    shape: cross-section |2u/w|^p + |2v/h|^p = 1, one p or one per point (they blend): 2 ellipse, 3-4 rounded
    rectangle (forged, moulded), 6+ nearly a box, < 2 pinched. smooth: one smooth curve through points and sizes
    (monotone, no overshoot; resolution sections per span, 1 where nothing changes); False: straight between
    stations (sharp rings, hardsurface bevels them). caps closes the ends, bevel = their edge radius in m, rolled
    like a sanded handle end (None: a tenth of the end's smaller side, 0.5-5 mm; 0: a sharp rim that hardsurface
    chamfers, so keep the end span longer than the chamfer). segments around (a multiple of 4). Shades smooth.
    Returns the mesh object."""
    P = [Vector(p) for p in path]
    n = len(P)
    if n < 2:
        raise ValueError("loft: path needs at least 2 points")
    S = [(float(s), float(s)) if isinstance(s, (int, float)) else (float(s[0]), float(s[1])) for s in sizes]
    if len(S) == 1:
        S = S * n
    if len(S) != n:
        raise ValueError(f"loft: {len(S)} sizes for {n} path points (one (width, height) per point)")
    shapes = [float(shape)] * n if isinstance(shape, (int, float)) else [float(x) for x in shape]
    if len(shapes) != n:
        raise ValueError(f"loft: {len(shapes)} shapes for {n} path points (one number, or one per point)")
    segments = max(8, int(math.ceil(segments / 4.0)) * 4)
    x = [0.0]
    for i in range(1, n):
        dl = (P[i] - P[i - 1]).length
        if dl < 1e-9:
            raise ValueError(f"loft: path points {i - 1} and {i} coincide")
        x.append(x[-1] + dl)
    chans = [[p[k] for p in P] for k in range(3)] + [[s[0] for s in S], [s[1] for s in S], shapes]

    def at(ts):
        if smooth:
            vals = [_pchip(x, ch, ts) for ch in chans]
        else:
            vals = [[_lerp(x, ch, t) for t in ts] for ch in chans]
        return [(Vector((vals[0][j], vals[1][j], vals[2][j])), max(vals[3][j], 1e-5), max(vals[4][j], 1e-5),
                 vals[5][j]) for j in range(len(ts))]

    def fillet(end, r):
        """A rolled end: a round of radius r between the side, as it slopes at that end, and the flat cap. ->
        (axial length it takes, [(u, rho), ...] towards the cap centre): u measured inward from the end, rho the
        offset of the outline (negative: inward). Nothing to round where side and cap meet under 30 degrees."""
        se, sign, (W, H) = (x[0], 1.0, S[0]) if end == 0 else (x[-1], -1.0, S[-1])
        d = max(min(0.25 * r, 0.25 * x[-1]), 1e-6)
        e, q = at([se, se + sign * d])
        k = ((q[1] + q[2]) - (e[1] + e[2])) / (4.0 * d)  # how the half-size grows going inward
        beta = math.acos(-k / math.hypot(1.0, k))  # inner angle between side and cap
        if r <= 0.0 or math.degrees(math.pi - beta) < 30.0:
            return 0.0, [], 0.0
        v1 = Vector((1.0, k)).normalized()
        tl = min(r / math.tan(beta / 2.0), 0.45 * min(W, H), 0.45 * x[-1] / v1.x)
        r = tl * math.tan(beta / 2.0)
        ctr = (v1 + Vector((0.0, -1.0))).normalized() * (r / math.sin(beta / 2.0))
        a1 = math.atan2(*reversed(tuple(v1 * tl - ctr)))
        a2 = math.atan2(-tl - ctr.y, -ctr.x)
        da = (a2 - a1 + math.pi) % (2.0 * math.pi) - math.pi
        m = max(1, int(math.ceil(abs(da) / math.radians(22.5) - 1e-6)))  # 22.5 degrees per ring
        pts = [(ctr.x + r * math.cos(a1 + da * j / m), ctr.y + r * math.sin(a1 + da * j / m)) for j in range(1, m + 1)]
        return tl * v1.x, [(max(u, 0.0), rho) for u, rho in pts], tl * v1.y

    f0 = f1 = (0.0, [], 0.0)
    if caps:
        auto = [min(max(0.1 * min(e), 0.0005), 0.005) for e in (S[0], S[-1])]  # a tenth of the end, 0.5-5 mm
        r0, r1 = auto if bevel is None else (float(bevel), float(bevel))
        f0, f1 = fillet(0, r0), fillet(1, r1)
    ts = []
    for i in range(n - 1):
        k = resolution if smooth else 1
        if smooth and k > 1:  # spans where nothing changes need no inner sections
            fine = [x[i] + (x[i + 1] - x[i]) * j / 8.0 for j in range(9)]
            a, b, c = at([x[i]])[0], at([x[i + 1]])[0], at(fine)
            dev = 0.0
            for j, q in enumerate(c):
                f = j / 8.0
                lin = a[0].lerp(b[0], f)
                dev = max(dev, (q[0] - lin).length / max(min(q[1], q[2]), 1e-6),
                          abs(q[1] - (a[1] + (b[1] - a[1]) * f)) / q[1], abs(q[2] - (a[2] + (b[2] - a[2]) * f)) / q[2],
                          abs(q[3] - (a[3] + (b[3] - a[3]) * f)) / max(q[3], 1.0))
            if dev < 0.005:
                k = 1
        ts += [x[i] + (x[i + 1] - x[i]) * j / k for j in range(k)]
    ts.append(x[-1])
    lo, hi = x[0] + f0[0], x[-1] - f1[0]
    ts = [lo] + [t for t in ts if lo + 1e-7 < t < hi - 1e-7] + [hi]
    secs = at(ts)
    # tangents and a frame carried along the path (parallel transport: no twist)
    pos = [s[0] for s in secs]
    tang = []
    for j in range(len(pos)):
        a, b = pos[max(j - 1, 0)], pos[min(j + 1, len(pos) - 1)]
        tang.append((b - a).normalized())
    ax = Vector((0.0, 0.0, 0.0))
    if side is None:
        side = "Y" if abs(tang[0].x) > 0.9 else "X"
    if isinstance(side, str):
        ax[_AXES[side.upper().lstrip("+-")]] = 1.0
    else:
        ax = Vector(side).normalized()
    u = ax - tang[0] * ax.dot(tang[0])
    if u.length < 1e-4:
        raise ValueError(f"loft: side {side!r} runs along the path; give an axis across it")
    u.normalize()
    frames = [u]
    for j in range(1, len(tang)):
        u = tang[j - 1].rotation_difference(tang[j]) @ frames[-1]
        u = (u - tang[j] * u.dot(tang[j])).normalized()
        frames.append(u)
    rings = [(pos[j], tang[j], frames[j], secs[j][1], secs[j][2], secs[j][3]) for j in range(len(secs))]

    def roll(ring, f, sign, W, H):
        c, t, u, w, h, p = ring
        u1, pts, rho1 = f
        out = []
        for j, (uj, rho) in enumerate(pts, 1):
            keep = 1.0 - j / len(pts)  # the side ring's own sizes fade into the fillet's
            out.append((c + t * (sign * (u1 - uj)), t, u, max(W + 2 * rho + (w - W - 2 * rho1) * keep, 1e-5),
                        max(H + 2 * rho + (h - H - 2 * rho1) * keep, 1e-5), p))
        return out

    if f0[1]:
        rings = roll(rings[0], f0, -1.0, *S[0])[::-1] + rings
    if f1[1]:
        rings = rings + roll(rings[-1], f1, 1.0, *S[-1])
    b = bmesh.new()
    vs = []
    for c, t, u, w, h, p in rings:
        v = t.cross(u)
        vs.append([b.verts.new(c + u * pu + v * pv) for pu, pv in _superellipse(w, h, p, segments)])
    for i in range(len(vs) - 1):
        for k in range(segments):
            k1 = (k + 1) % segments
            b.faces.new((vs[i][k], vs[i][k1], vs[i + 1][k1], vs[i + 1][k]))
    if caps:
        for ring, ends in ((vs[0], rings[0]), (vs[-1], rings[-1])):
            ctr = b.verts.new(ends[0])
            for k in range(segments):
                b.faces.new((ctr, ring[(k + 1) % segments], ring[k]))
    bmesh.ops.recalc_face_normals(b, faces=b.faces)
    me = bpy.data.meshes.new(name or "Loft")
    b.to_mesh(me)
    b.free()
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()
    o = bpy.data.objects.new(name or "Loft", me)
    _place(o, loc, rot, None, parent, coll)
    if mat is not None:
        assign(o, mat)
    return o


@_export
def stamp(o, face="+Y", pattern="panel", depth=0.004, margin=0.03, width=0.02, count=3, along=None, soft=None,
          voxel=None):
    """Press sheet-metal form into flat sides of a mesh, usually a <Part>_high (the bake carries it to the low):
    face '+X' .. '-Z' (bounding box sides, several: '+Y -Y'). pattern: 'panel' (recessed panel, margin in from
    the edges), 'x' (recessed panel with an X of ridges width wide left standing, jerry-can style), 'ribs' (count
    capsule beads width wide inside the margin, along the longer side or along='X'|'Y'|'Z'). depth in m into the
    surface (< 0 raises: embossed panel, proud beads). soft: shoulder width (default 2 x |depth|). A mesh too
    coarse for the detail is voxel-remeshed first (voxel default soft/3, 0.8-5 mm). Object scale 1. Returns o."""
    import numpy as np
    o = obj(o)
    pat = pattern.lower()
    if pat not in ("panel", "x", "ribs"):
        raise ValueError(f"pattern '{pattern}': panel x ribs")
    sides = _faces(face)
    soft = float(soft) if soft else max(2.0 * abs(depth), 0.002)
    vox = float(voxel) if voxel else min(max(soft / 3.0, 0.0008), 0.005)
    co = _coords(o.data)
    lo, hi = co.min(axis=0), co.max(axis=0)
    tol = max(vox * 0.6, 2e-4)
    need = 0
    for ax, sg in sides:
        on = np.abs(co[:, ax] - (hi[ax] if sg > 0 else lo[ax])) < tol
        u, v = [i for i in range(3) if i != ax]
        area = (hi[u] - lo[u]) * (hi[v] - lo[v])
        need = max(need, area / vox ** 2 * 0.25 - on.sum())
    if need > 0:
        _remesh(o, vox)
        co = _coords(o.data)
    for ax, sg in sides:
        plane = hi[ax] if sg > 0 else lo[ax]
        on = np.abs(co[:, ax] - plane) < tol
        u, v = [i for i in range(3) if i != ax]
        cu, cv = (hi[u] + lo[u]) / 2, (hi[v] + lo[v]) / 2
        hu, hv = (hi[u] - lo[u]) / 2 - margin, (hi[v] - lo[v]) / 2 - margin
        if hu <= 0 or hv <= 0:
            raise ValueError(f"stamp: margin {margin} m leaves nothing of the {'XYZ'[u]}{'XYZ'[v]} side")
        pu, pv = co[on, u] - cu, co[on, v] - cv
        if pat in ("panel", "x"):
            m = _sstep(-soft / 2, soft / 2, np.minimum(hu - np.abs(pu), hv - np.abs(pv)))
            if pat == "x":
                n = math.hypot(hu, hv)
                d = np.minimum(np.abs(hv * pu - hu * pv), np.abs(hv * pu + hu * pv)) / n
                m = m * _sstep(width / 2 - soft / 2, width / 2 + soft / 2, d)
        else:
            lng = (_AXES[along.upper()] if along else (u if hu >= hv else v))
            if lng == ax:
                raise ValueError(f"stamp: along='{along}' is the face normal; use one of the side's axes")
            pl, ps = (pu, pv) if lng == u else (pv, pu)
            hl, hs = (hu, hv) if lng == u else (hv, hu)
            k = max(1, int(count))
            ends = max(hl - width / 2, 0.0)
            dl = np.maximum(np.abs(pl) - ends, 0.0)
            m = np.zeros(len(pl))
            for i in range(k):
                c = -hs + (i + 0.5) * 2 * hs / k
                m = np.maximum(m, 1.0 - _sstep(width / 2 - soft / 2, width / 2 + soft / 2, np.hypot(dl, ps - c)))
        co[on, ax] -= sg * depth * m
    o.data.vertices.foreach_set("co", co.ravel())
    o.data.update()
    return o


@_export
def knurl(o, ribs=36, depth=0.0008, axis="Z"):
    """Knurling: rounded ribs around a round part (cap, knob, grip, bolt head), depth proud of the side; they fade
    out where the side turns into the top (bevel). Needs about 4 vertices per rib around:
    vb.mesh('cylinder', segments=ribs * 4, bevel=...). Object scale 1. Returns o."""
    import numpy as np
    o = obj(o)
    me = o.data
    a = _AXES[axis.upper()]
    u, v = [i for i in range(3) if i != a]
    co = _coords(me)
    fn = np.empty(len(me.polygons) * 3)
    me.polygons.foreach_get("normal", fn)
    nl = np.empty(len(me.polygons), dtype=np.int32)
    me.polygons.foreach_get("loop_total", nl)
    lv = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", lv)
    fw = np.clip(1.0 - np.abs(fn.reshape(-1, 3)[:, a]) * 1.5, 0.0, 1.0) ** 2   # side faces 1, tilted bevel less
    side = np.zeros(len(co))
    np.maximum.at(side, lv, np.repeat(fw, nl))     # a vertex follows its most upright face
    c = (co.min(axis=0) + co.max(axis=0)) / 2
    du, dv = co[:, u] - c[u], co[:, v] - c[v]
    r = np.hypot(du, dv)
    side *= r > 1e-6
    ang = np.arctan2(dv, du)
    k = 1.0 + depth * side * (0.5 + 0.5 * np.cos(int(ribs) * ang)) ** 2 / np.maximum(r, 1e-6)
    co[:, u] = c[u] + du * k
    co[:, v] = c[v] + dv * k
    me.vertices.foreach_set("co", co.ravel())
    me.update()
    return o


def _dome_rings(rings, height, turn=26.0):
    """Rings of a dome (height x radius tall) whose profile bends under turn degrees at every ring: a flat dome bends
    sharply near its base, and hardsurface bevels edges over 30 deg (a bevel wider than the rivet: faces without
    area)."""
    for n in range(rings, 49):
        t = [0.5 * math.pi * k / n for k in range(n + 1)]
        a = [math.atan2(height * (math.sin(t[k + 1]) - math.sin(t[k])), math.cos(t[k + 1]) - math.cos(t[k]))
             for k in range(n)]
        if max(abs(math.degrees(a[k + 1] - a[k])) for k in range(n - 1)) < turn:
            return n
    return 48


@_export
def rivets(points, radius=0.004, normal="+Z", height=0.5, name="Rivets", segments=12, mat=None, coll=None,
           parent=None):
    """Round rivet or bolt heads (domes height x radius tall) at points, all in one mesh: a high's floaters (name
    '<Part>_high_rivets') or real geometry. normal: '+X' .. '-Z', a vector, or one per point. Returns the object."""
    bm_ = bmesh.new()
    rings = _dome_rings(max(3, segments // 3), height)
    for i, p in enumerate(points):
        nn = normal[i] if isinstance(normal, (list, tuple)) and normal and not isinstance(normal[0], (int, float)) \
            and len(normal) == len(points) else normal
        if isinstance(nn, str):
            (ax, sg), = _faces(nn)
            nv = Vector([sg if j == ax else 0.0 for j in range(3)])
        else:
            nv = Vector(nn).normalized()
        rotm = Vector((0, 0, 1)).rotation_difference(nv).to_matrix().to_4x4()
        mtx = Matrix.Translation(Vector(p)) @ rotm @ Matrix.Diagonal((radius, radius, radius * height, 1.0))
        vs = bmesh.ops.create_uvsphere(bm_, u_segments=segments, v_segments=rings * 2, radius=1.0)["verts"]
        bmesh.ops.delete(bm_, geom=[x for x in vs if x.co.z < -1e-6], context="VERTS")   # the dome only
        bmesh.ops.transform(bm_, matrix=mtx, verts=[x for x in vs if x.is_valid])
    me = bpy.data.meshes.new(name)
    bm_.to_mesh(me)
    bm_.free()
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    o = bpy.data.objects.new(name, me)
    _place(o, None, None, None, parent, coll)
    if mat is not None:
        assign(o, mat)
    return o


@_export
def light(kind="AREA", energy=None, color=None, loc=(4, -4, 6), target=(0, 0, 0), size=None, name=None, rot=None, coll=None, angle=None, spot=None, shadow=True):
    """Light. kind: POINT SUN SPOT AREA. energy in W (sun: strength). target aims it (None = use rot).
    size: area size / point radius; spot: cone angle deg; angle: sun angular diameter deg."""
    k = kind.upper()
    defaults = {"POINT": 1000, "SUN": 3, "SPOT": 1000, "AREA": 500}
    lt = bpy.data.lights.new(name or k.capitalize(), k)
    lt.energy = defaults[k] if energy is None else energy
    if color is not None:
        lt.color = globals()["color"](color)[:3] if not isinstance(color, (tuple, list)) or len(color) != 3 else color
    if size is not None:
        if k == "AREA":
            lt.size = size
        else:
            lt.shadow_soft_size = size
    if spot is not None and k == "SPOT":
        lt.spot_size = math.radians(spot)
    if angle is not None and k == "SUN":
        lt.angle = math.radians(angle)
    lt.use_shadow = shadow
    o = bpy.data.objects.new(name or k.capitalize(), lt)
    _place(o, loc, rot, None, None, coll)
    if target is not None and rot is None:
        look_at(o, target)
    return o


@_export
def camera(loc=(7, -7, 5), target=(0, 0, 0), lens=50, name="Camera", active=True, ortho=None, coll=None, dof=None):
    """Camera aimed at target (point or object). ortho=scale for orthographic. dof=focus object/distance.
    Re-uses a camera object of the same name in the current scene."""
    o = bpy.context.scene.objects.get(name)  # only re-use a camera of this scene, never another scene's
    if o is None or o.type != "CAMERA":
        cam = bpy.data.cameras.new(name)
        o = bpy.data.objects.new(name, cam)
        _coll(coll).objects.link(o)
    cam = o.data
    cam.lens = lens
    if ortho:
        cam.type = "ORTHO"
        cam.ortho_scale = ortho
    o.location = loc
    if target is not None:
        look_at(o, target)
    if dof is not None:
        cam.dof.use_dof = True
        if isinstance(dof, (int, float)):
            cam.dof.focus_distance = dof
        else:
            cam.dof.focus_object = obj(dof)
    if active:
        bpy.context.scene.camera = o
    return o


def _world_pos(o):
    """World position without waiting for a depsgraph update (matrix_world is stale right after edits)."""
    if o.parent is None:
        return o.location.copy()
    return (_world_pos_mat(o.parent) @ o.matrix_parent_inverse @ o.matrix_basis).translation


def _world_pos_mat(o):
    if o.parent is None:
        return o.matrix_basis.copy()
    return _world_pos_mat(o.parent) @ o.matrix_parent_inverse @ o.matrix_basis


@_export
def look_at(o, target, up="Y"):
    """Rotate object so -Z (cameras/lights) points at target (point or object)."""
    o = obj(o)
    t = _world_pos(obj(target)) if isinstance(target, (str, bpy.types.Object)) else Vector(target)
    d = t - _world_pos(o)
    if d.length < 1e-9:
        return o
    o.rotation_mode = "XYZ"
    o.rotation_euler = d.to_track_quat("-Z", up).to_euler()
    return o


# ---------------------------------------------------------------- materials

_MAT_KEYS = {
    "color": "Base Color", "base": "Base Color", "metal": "Metallic", "metallic": "Metallic", "rough": "Roughness",
    "roughness": "Roughness", "ior": "IOR", "alpha": "Alpha", "transmission": "Transmission Weight",
    "emit": "Emission Color", "emission": "Emission Color", "emit_strength": "Emission Strength", "strength": "Emission Strength",
    "coat": "Coat Weight", "coat_rough": "Coat Roughness", "sheen": "Sheen Weight", "subsurface": "Subsurface Weight",
    "specular": "Specular IOR Level", "aniso": "Anisotropic", "normal": "Normal",
}


@_export
def mat(name="Material", color=None, metal=None, rough=None, emit=None, emit_strength=None, alpha=None, transmission=None,
        ior=None, coat=None, sheen=None, subsurface=None, specular=None, **inputs):
    """Create or update a Principled BSDF material. color/emit: '#hex' | (r,g,b). Extra Principled inputs by
    name, e.g. **{'Coat Roughness': .1}. emit=colour (emit_strength defaults to 5). alpha<1 enables blending."""
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    if not compat.IS5 and not m.use_nodes:
        m.use_nodes = True
    nt = m.node_tree
    bsdf = next((n for n in nt.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
    if bsdf is None:
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        out = next((n for n in nt.nodes if n.bl_idname == "ShaderNodeOutputMaterial"), None) or nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(bsdf.outputs[0], out.inputs["Surface"])
    vals = {"color": color, "metal": metal, "rough": rough, "emit": emit, "emit_strength": emit_strength, "alpha": alpha,
            "transmission": transmission, "ior": ior, "coat": coat, "sheen": sheen, "subsurface": subsurface, "specular": specular}
    if emit is not None and emit_strength is None and bsdf.inputs["Emission Strength"].default_value == 0:
        vals["emit_strength"] = 5.0
    for k, v in vals.items():
        if v is None:
            continue
        sock = bsdf.inputs[_MAT_KEYS[k]]
        if k in ("color", "emit"):
            v = globals()["color"](v)
            m.diffuse_color = v if k == "color" else m.diffuse_color
        sock.default_value = v
    for k, v in inputs.items():
        key = _MAT_KEYS.get(k, k)
        _dsl.set_value(bsdf, key, v)
    if alpha is not None and alpha < 1:
        try:
            m.surface_render_method = "BLENDED"
        except Exception:
            m.blend_method = "BLEND"
    return m


@_export
def assign(objs, material, slot=None):
    """Assign material (object or name) to object(s): replaces slot `slot`, or the first slot / appends."""
    m = _material(material)
    for o in _objs(objs):
        mats = o.data.materials
        if slot is None:
            if len(mats):
                mats[0] = m
            else:
                mats.append(m)
        else:
            while len(mats) <= slot:
                mats.append(None)
            mats[slot] = m
    return m


@_export
def shader(material, dsl=None, clear=False):
    """Edit a material's node tree with the node DSL (see vb.help('dsl')). Creates the material if needed.
    Returns the summary. Without dsl returns the current graph as DSL."""
    m = _material(material)
    if not compat.IS5 and not m.use_nodes:
        m.use_nodes = True
    if dsl is None:
        return _dsl.dump(m.node_tree)
    res = _Summary(_dsl.apply(m.node_tree, dsl, clear=clear))
    res.material = m  # so vb.assign(o, vb.shader(...)) works too
    return res


class _Summary(str):
    material = None


def _material(material):
    """Material object, name (created if missing) or a vb.shader() result."""
    if isinstance(material, bpy.types.Material):
        return material
    if getattr(material, "material", None) is not None:
        return material.material
    return bpy.data.materials.get(material) or mat(material)


@_export
def nodes(target, dsl=None, clear=False):
    """DSL read/write for any node tree: Material, World, NodeTree, object (GN modifier / active material) or name."""
    tree = _tree_of(target)
    if dsl is None:
        return _dsl.dump(tree)
    return _dsl.apply(tree, dsl, clear=clear)


def _tree_of(t):
    if isinstance(t, bpy.types.NodeTree):
        return t
    if isinstance(t, (bpy.types.Material, bpy.types.World, bpy.types.Light)):
        return t.node_tree
    if isinstance(t, bpy.types.Object):
        for m in t.modifiers:
            if m.type == "NODES" and m.node_group:
                return m.node_group
        if t.active_material:
            return t.active_material.node_tree
        raise ValueError(f"object '{t.name}' has no node tree")
    if isinstance(t, str):
        for coll in (bpy.data.node_groups, bpy.data.materials, bpy.data.worlds):
            x = coll.get(t)
            if x is not None:
                return _tree_of(x)
        if t in bpy.data.objects:
            return _tree_of(bpy.data.objects[t])
    raise ValueError(f"no node tree for {t!r}")


dump = _dsl.dump
_export(dump)


@_export
def gn(o, dsl=None, name=None, clear=False, new=False):
    """Geometry Nodes on object `o`: ensures a NODES modifier + group (Group Input/Output with Geometry),
    applies DSL. Returns the node group. Set modifier inputs with vb.gn_set(o, Name=value)."""
    o = obj(o)
    md = None if new else next((m for m in o.modifiers if m.type == "NODES"), None)
    if md is None:
        md = o.modifiers.new(name or "GeometryNodes", "NODES")
    if md.node_group is None:
        g = bpy.data.node_groups.new(name or f"{o.name}_GN", "GeometryNodeTree")
        g.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        g.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        gi = g.nodes.new("NodeGroupInput")
        go = g.nodes.new("NodeGroupOutput")
        gi.location, go.location = (-300, 0), (300, 0)
        g.links.new(gi.outputs[0], go.inputs[0])
        try:
            g.is_modifier = True
        except Exception:
            pass
        md.node_group = g
    g = md.node_group
    if dsl:
        before = {it.identifier for it in g.interface.items_tree if getattr(it, "item_type", "") == "SOCKET"}
        try:
            _dsl.apply(g, dsl, clear=clear)
        finally:
            # new interface inputs: copy their default into the modifier (Blender keeps the type default otherwise)
            for it in g.interface.items_tree:
                if (getattr(it, "item_type", "") == "SOCKET" and it.in_out == "INPUT" and it.identifier not in before
                        and hasattr(it, "default_value")):
                    try:
                        compat.gn_input_set(md, it.identifier, it.default_value)
                    except Exception:
                        pass
            o.update_tag()
    return g


@_export
def gn_set(o, modifier=None, **values):
    """Set Geometry-Nodes modifier inputs by interface name: vb.gn_set(obj, Count=20, Radius=.5).
    (5.2+ API is md.properties.inputs.Socket_N.value; md['Socket_N'] no longer works.)"""
    o = obj(o)
    md = o.modifiers.get(modifier) if modifier else next((m for m in o.modifiers if m.type == "NODES"), None)
    if md is None or md.node_group is None:
        raise ValueError(f"'{o.name}' has no geometry nodes modifier")
    items = {it.name: it for it in md.node_group.interface.items_tree if getattr(it, "item_type", "") == "SOCKET" and it.in_out == "INPUT"}
    for k, v in values.items():
        k2 = k.replace("_", " ") if k not in items else k
        if k2 not in items:
            raise KeyError(f"no input '{k}'; inputs: {list(items)}")
        it = items[k2]
        if isinstance(v, str) and it.socket_type in ("NodeSocketObject", "NodeSocketMaterial", "NodeSocketCollection", "NodeSocketImage"):
            v = _dsl._datablock(it.socket_type[10:], v)
        elif it.socket_type == "NodeSocketColor":
            v = color(v)
        compat.gn_input_set(md, it.identifier, v)
    o.update_tag()
    return md


@_export
def world(color=None, strength=None, hdri=None, sky=None, rotation=0.0):
    """World background: color ('#hex'|rgb), hdri=path to .hdr/.exr, or sky='MULTIPLE_SCATTERING'|True.
    strength defaults to 1, for sky to 0.25 (Blender's physical sky at 1 overexposes)."""
    if strength is None:
        strength = 0.25 if sky and not hdri else 1.0
    sc = bpy.context.scene
    w = sc.world or bpy.data.worlds.new("World")
    sc.world = w
    if not compat.IS5 and not w.use_nodes:
        w.use_nodes = True
    nt = w.node_tree
    bg = next((n for n in nt.nodes if n.bl_idname == "ShaderNodeBackground"), None) or nt.nodes.new("ShaderNodeBackground")
    out = next((n for n in nt.nodes if n.bl_idname == "ShaderNodeOutputWorld"), None) or nt.nodes.new("ShaderNodeOutputWorld")
    if not bg.outputs[0].is_linked:
        nt.links.new(bg.outputs[0], out.inputs["Surface"])
    bg.inputs["Strength"].default_value = strength
    for n in list(nt.nodes):
        if n.bl_idname in ("ShaderNodeTexEnvironment", "ShaderNodeTexSky") and (hdri or sky or color is not None):
            nt.nodes.remove(n)
    if hdri:
        env = nt.nodes.new("ShaderNodeTexEnvironment")
        env.image = bpy.data.images.load(bpy.path.abspath(hdri), check_existing=True)
        env.location = (-300, 0)
        nt.links.new(env.outputs["Color"], bg.inputs["Color"])
        if rotation:
            tc = nt.nodes.new("ShaderNodeTexCoord")
            mp = nt.nodes.new("ShaderNodeMapping")
            mp.inputs["Rotation"].default_value[2] = math.radians(rotation)
            nt.links.new(tc.outputs["Generated"], mp.inputs["Vector"])
            nt.links.new(mp.outputs["Vector"], env.inputs["Vector"])
            tc.location, mp.location = (-700, 0), (-500, 0)
    elif sky:
        s = nt.nodes.new("ShaderNodeTexSky")
        if isinstance(sky, str):
            s.sky_type = sky
        s.location = (-300, 0)
        nt.links.new(s.outputs["Color"], bg.inputs["Color"])
    elif color is not None:
        bg.inputs["Color"].default_value = globals()["color"](color)
    return w


# ---------------------------------------------------------------- modifiers & shading

@_export
def mod(o, type, name=None, **props):
    """Add a modifier with properties in one call: vb.mod(o,'BEVEL',width=.05,segments=3).
    Object/collection pointer props accept names. Returns the modifier."""
    o = obj(o)
    m = o.modifiers.new(name or type.title(), type.upper())
    if m is None:
        raise ValueError(f"modifier {type} not supported on {o.type}")
    for k, v in props.items():
        p = m.bl_rna.properties.get(k)
        if p is None:
            import difflib
            c = difflib.get_close_matches(k, [x.identifier for x in m.bl_rna.properties], 4, 0.5)
            raise AttributeError(f"{m.bl_rna.identifier} has no '{k}'" + (f"; did you mean {c}" if c else ""))
        if p.type == "POINTER" and isinstance(v, str):
            v = _dsl._datablock(p.fixed_type.identifier, v)
        if p.type == "FLOAT" and p.subtype == "ANGLE" and isinstance(v, (int, float)) and abs(v) > 6.3:
            v = math.radians(v)  # degrees given
        setattr(m, k, v)
    return m


@_export
def shade(objs, angle=None, flat=False):
    """Smooth shading (angle=None: fully smooth; angle=deg: smooth by angle; flat=True: flat)."""
    for o in _objs(objs):
        me = o.data
        if not isinstance(me, bpy.types.Mesh):
            continue
        n = len(me.polygons)
        me.polygons.foreach_set("use_smooth", [not flat] * n)
        if angle is not None and not flat and hasattr(me, "set_sharp_from_angle"):
            me.set_sharp_from_angle(angle=math.radians(angle))
        me.update()
    return objs


smooth = shade
__all__.append("smooth")


def _corner_normals(me):
    """Custom split normals keyed by (face, vertex) so they survive face reversal; None without custom normals."""
    if not me.has_custom_normals:
        return None
    if hasattr(me, "corner_normals"):  # 4.1+
        ns = [c.vector.copy() for c in me.corner_normals]
    else:
        me.calc_normals_split()
        ns = [lp.normal.copy() for lp in me.loops]
    return {(p.index, me.loops[li].vertex_index): ns[li] for p in me.polygons for li in p.loop_indices}


def _set_corner_normals(me, d, xf=None):
    if not d:
        return
    out = []
    for p in me.polygons:
        for li in p.loop_indices:
            n = d.get((p.index, me.loops[li].vertex_index))
            n = (xf @ n if xf is not None else n) if n is not None else p.normal
            out.append(n.normalized())
    if hasattr(me, "use_auto_smooth"):  # < 4.1
        me.use_auto_smooth = True
    me.normals_split_custom_set(out)


@_export
def fix_normals(objs):
    """Make face normals consistent and point outward (inside-out or partly flipped meshes, e.g. from
    from_pydata with mixed winding). Fixes dark glass, broken booleans and backface culling."""
    for o in _objs(objs):
        if isinstance(o.data, bpy.types.Mesh) and o.data.polygons:
            cn = _corner_normals(o.data)
            with bm(o) as b:
                bmesh.ops.recalc_face_normals(b, faces=b.faces)
            _set_corner_normals(o.data, cn)
    return objs


@_export
def uv(objs, size=1.0, method="box"):
    """UV-map meshes for image textures. method='box' (default): world-scale box projection, 1 UV unit =
    `size` metres, so a tiling texture has the same real size on every object (fast, no edit mode).
    method='smart': Smart UV Project, unique islands in 0-1 (baking, non-tiling images).
    A mesh shared by several objects is mapped once, with the first object's scale."""
    done = set()
    for o in _objs(objs):
        me = o.data
        if not isinstance(me, bpy.types.Mesh) or not me.polygons or me.as_pointer() in done:
            continue
        done.add(me.as_pointer())
        if method == "smart":
            with edit(o):
                bpy.ops.mesh.select_all(action="SELECT")
                bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.02)
            continue
        if method != "box":
            raise ValueError("method must be 'box' or 'smart'")
        sx, sy, sz = (abs(v) / size for v in o.matrix_world.to_scale())
        np_ = len(me.polygons)
        co = [0.0] * (3 * len(me.vertices))
        me.vertices.foreach_get("co", co)
        vi = [0] * len(me.loops)
        me.loops.foreach_get("vertex_index", vi)
        nrm = [0.0] * (3 * np_)
        me.polygons.foreach_get("normal", nrm)
        ls = [0] * np_
        me.polygons.foreach_get("loop_start", ls)
        lt = [0] * np_
        me.polygons.foreach_get("loop_total", lt)
        uvs = [0.0] * (2 * len(me.loops))
        for p in range(np_):
            nx, ny, nz = nrm[3 * p] / max(sx, 1e-9), nrm[3 * p + 1] / max(sy, 1e-9), nrm[3 * p + 2] / max(sz, 1e-9)
            ax, ay, az = abs(nx), abs(ny), abs(nz)
            for li in range(ls[p], ls[p] + lt[p]):
                v = 3 * vi[li]
                x, y, z = co[v] * sx, co[v + 1] * sy, co[v + 2] * sz
                if az >= ax and az >= ay:
                    u, w = (x if nz >= 0 else -x), y
                elif ax >= ay:
                    u, w = (y if nx >= 0 else -y), z
                else:
                    u, w = (-x if ny >= 0 else x), z
                uvs[2 * li] = u
                uvs[2 * li + 1] = w
        layer = me.uv_layers.active or me.uv_layers.new(name="UVMap")
        layer.data.foreach_set("uv", uvs)
        me.update()
    return objs


@_export
def apply(objs, what="all"):
    """Apply 'modifiers', 'transforms' (loc/rot/scale into mesh) or 'all' using the data API."""
    for o in _objs(objs):
        if what in ("modifiers", "all") and o.modifiers and o.type == "MESH":
            dg = bpy.context.evaluated_depsgraph_get()
            me = bpy.data.meshes.new_from_object(o.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
            old = o.data
            o.modifiers.clear()
            o.data = me
            me.name = old.name
            if old.users == 0:
                bpy.data.meshes.remove(old)
        if what in ("transforms", "all") and o.data is not None and hasattr(o.data, "transform"):
            if o.data.users > 1:
                o.data = o.data.copy()
            basis = o.matrix_basis.copy()
            is_mesh = isinstance(o.data, bpy.types.Mesh)
            cn = _corner_normals(o.data) if is_mesh else None
            try:
                o.data.transform(basis, shape_keys=True)
            except TypeError:  # MetaBall.transform has no shape_keys
                o.data.transform(basis)
            if basis.determinant() < 0 and is_mesh:  # transform() turns it inside out
                b = bmesh.new()
                b.from_mesh(o.data)
                bmesh.ops.reverse_faces(b, faces=b.faces)
                b.to_mesh(o.data)
                b.free()
            if cn:
                _set_corner_normals(o.data, cn, basis.to_3x3().inverted_safe().transposed())
            for ch in o.children:
                ch.matrix_parent_inverse = basis @ ch.matrix_parent_inverse
            o.matrix_basis = Matrix.Identity(4)
    return objs


# ---------------------------------------------------------------- transforms & layout

@_export
def bbox(o, world=True):
    """(min, max) corner Vectors of the object's bounding box (world space by default, evaluated)."""
    o = obj(o)
    try:
        ev = o.evaluated_get(bpy.context.evaluated_depsgraph_get())
    except Exception:
        ev = o
    mw = ev.matrix_world if world else Matrix.Identity(4)
    pts = [mw @ Vector(c) for c in ev.bound_box]
    mn = Vector(tuple(min(p[i] for p in pts) for i in range(3)))
    mx = Vector(tuple(max(p[i] for p in pts) for i in range(3)))
    return mn, mx


@_export
def ground(objs, z=0.0, on=None, group=False):
    """Move object(s) so their lowest point (children included) sits at height z, or on the surface of object
    `on` (terrain, table: raycast below the centre). group=True moves all by one offset (multi-part models)."""
    from .doctor import surface_z
    bpy.context.view_layer.update()
    allobs = _objs(objs)
    ids = {o.as_pointer() for o in allobs}
    obs = [o for o in allobs if not any(p.as_pointer() in ids for p in _ancestors(o))]  # children move with their parent
    tgt = obj(on) if on is not None else None

    def gap(o):
        mn, mx = bbox(o)
        if tgt is None:
            return mn.z - z
        r = surface_z(tgt, (mn.x + mx.x) / 2, (mn.y + mx.y) / 2)
        return mn.z - (r[0] if r is not None else bbox(tgt)[1].z)

    def subtree_gap(o):  # lowest geometry of o and its children (an Empty root has none of its own)
        parts = [x for x in [o] + list(o.children_recursive) if x.type in _GEOM_TYPES] or [o]
        return min(gap(x) for x in parts)

    if group and obs:
        d = min(subtree_gap(o) for o in obs)
        for o in obs:
            o.location.z -= d
    else:
        for o in obs:
            o.location.z -= subtree_gap(o)
    return objs


_GEOM_TYPES = {"MESH", "CURVE", "SURFACE", "META", "FONT", "CURVES", "POINTCLOUD", "VOLUME", "GREASEPENCIL"}


def _ancestors(o):
    while o.parent is not None:
        o = o.parent
        yield o


@_export
def set_dims(o, x=None, y=None, z=None, uniform=False):
    """Scale object to reach target dimensions (None keeps axis; uniform keeps proportions from the first given)."""
    o = obj(o)
    bpy.context.view_layer.update()
    d = o.dimensions
    tgt = (x, y, z)
    if uniform:
        i = next(i for i, t in enumerate(tgt) if t is not None)
        f = tgt[i] / d[i] if d[i] else 1
        o.scale = tuple(s * f for s in o.scale)
    else:
        o.scale = tuple(s * (t / di) if (t is not None and di) else s for s, t, di in zip(o.scale, tgt, d))
    return o


@_export
def place_on(o, target, offset=0.0):
    """Put object on top of target (centered in XY)."""
    o, target = obj(o), obj(target)
    bpy.context.view_layer.update()
    tmn, tmx = bbox(target)
    omn, omx = bbox(o)
    o.location.x += (tmn.x + tmx.x) / 2 - (omn.x + omx.x) / 2
    o.location.y += (tmn.y + tmx.y) / 2 - (omn.y + omx.y) / 2
    o.location.z += tmx.z - omn.z + offset
    return o


@_export
def measure(a, b=None):
    """Exact distances in world space on the evaluated surfaces. vb.measure(a, b): gap with closest points, touching, overlap depth (+ how far to move to clear the boxes) or inside; vb.measure(a): dims, volume, area, box. One line."""
    from . import measure as _m
    try:
        a = obj(a)
        b = None if b is None else obj(b)
    except KeyError as e:
        return "measure: " + e.args[0]
    return _m.measure(a, b)


@_export
def parent(child, par, keep_transform=True):
    """Parent child(ren) to par keeping world transform."""
    p = obj(par)
    pw = _world_pos_mat(p)  # computed from basis chain: matrix_world may be stale inside one exec
    for c in _objs(child):
        mw = _world_pos_mat(c)
        c.parent = p
        c.matrix_parent_inverse = pw.inverted() if keep_transform else Matrix.Identity(4)
        if keep_transform:
            c.matrix_basis = (pw @ c.matrix_parent_inverse).inverted() @ mw
    return p


@_export
def dup(o, name=None, linked=False, loc=None, rot=None, scale=None, coll=None):
    """Duplicate an object (linked=True shares mesh data). Returns the copy."""
    o = obj(o)
    c = o.copy()
    if o.data is not None and not linked:
        c.data = o.data.copy()
    if name:
        c.name = name
    if c.animation_data and c.animation_data.action and not linked:
        c.animation_data.action = c.animation_data.action.copy()
    (_coll(coll) if coll else (o.users_collection[0] if o.users_collection else _coll(None))).objects.link(c)
    if loc is not None:
        c.location = loc
    if rot is not None:
        c.rotation_euler = _rot(rot)
    if scale is not None:
        c.scale = (scale,) * 3 if isinstance(scale, (int, float)) else scale
    return c


@_export
def grid_layout(objs, spacing=2.5, cols=None, z=None):
    """Arrange objects on an XY grid centred at origin."""
    obs = _objs(objs)
    n = len(obs)
    cols = cols or max(1, math.ceil(math.sqrt(n)))
    rows = math.ceil(n / cols)
    for i, o in enumerate(obs):
        r, c = divmod(i, cols)
        o.location.x = (c - (cols - 1) / 2) * spacing
        o.location.y = ((rows - 1) / 2 - r) * spacing
        if z is not None:
            o.location.z = z
    return obs


@_export
def scatter(source, target=None, count=50, seed=0, area=10.0, scale=(0.8, 1.2), rot_z=True, linked=True, ground_it=True, name=None, spacing=0.0):
    """Scatter linked copies of `source` on target's upward faces (or a square `area` at z=0). Returns copies.

    ground_it: lift each copy so its bottom, not its origin, sits on the surface.
    spacing: minimum XY distance between copies, e.g. the copy size (fewer copies if the surface is full)."""
    import random as rnd
    rnd.seed(seed)
    src = obj(source)
    me = None
    if target is not None:
        import bisect
        import itertools
        t = obj(target)
        dg = bpy.context.evaluated_depsgraph_get()
        me = t.evaluated_get(dg).to_mesh()
        mw = t.matrix_world
        tris = [lt for lt in (me.loop_triangles if me.loop_triangles else [])]
        if not tris:
            me.calc_loop_triangles()
            tris = list(me.loop_triangles)
        nm = mw.inverted_safe().transposed().to_3x3()
        tris = [lt for lt in tris if (nm @ lt.normal).normalized().z > 0.3] or tris  # top faces only
        cum = list(itertools.accumulate(lt.area for lt in tris))
        tot = cum[-1] if cum and cum[-1] > 0 else 1

        def sample():
            lt = tris[min(bisect.bisect_left(cum, rnd.random() * tot), len(tris) - 1)]
            v = [me.vertices[i].co for i in lt.vertices]
            a, b = rnd.random(), rnd.random()
            if a + b > 1:
                a, b = 1 - a, 1 - b
            return mw @ (v[0] + (v[1] - v[0]) * a + (v[2] - v[0]) * b)
    else:
        def sample():
            return Vector(((rnd.random() - 0.5) * area, (rnd.random() - 0.5) * area, 0))
    pts, grid, tries = [], {}, 0
    while len(pts) < count and tries < count * (30 if spacing > 0 else 1):
        tries += 1
        p = sample()
        if spacing > 0:  # rejection sampling on a hash grid (Poisson-disk like)
            kx, ky = math.floor(p.x / spacing), math.floor(p.y / spacing)
            if any((q.xy - p.xy).length < spacing for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                   for q in grid.get((kx + dx, ky + dy), ())):
                continue
            grid.setdefault((kx, ky), []).append(p)
        pts.append(p)
    if me is not None:
        t.evaluated_get(dg).to_mesh_clear()
    coll = collection(name or f"{src.name}_scatter")
    bpy.context.view_layer.update()
    lift = src.matrix_world.translation.z - bbox(src)[0].z if ground_it else 0.0  # origin height above its bottom
    out = []
    for p in pts:
        c = dup(src, linked=linked, coll=coll)
        s = rnd.uniform(*scale) if isinstance(scale, (tuple, list)) else scale
        c.scale = tuple(x * s for x in src.scale)
        if rot_z:
            c.rotation_euler.z = rnd.random() * 2 * math.pi
        c.location = (p[0], p[1], p[2] + lift * s)
        out.append(c)
    return out


@_export
def delete(objs, data=True):
    """Delete object(s) (names, globs, objects) and their unused data."""
    obs = _objs(objs)
    datas = [o.data for o in obs if o.data is not None]
    for o in obs:
        bpy.data.objects.remove(o, do_unlink=True)
    if data:
        for d in datas:
            try:
                if d.users == 0:
                    getattr(bpy.data, _data_coll(d)).remove(d)
            except Exception:
                pass
    return len(obs)


def _data_coll(d):
    for t, name in ((bpy.types.Mesh, "meshes"), (bpy.types.Curve, "curves"), (bpy.types.Camera, "cameras"),
                    (bpy.types.Light, "lights"), (bpy.types.Armature, "armatures"), (bpy.types.Lattice, "lattices")):
        if isinstance(d, t):
            return name
    return "meshes"


@_export
def clear(keep=(), purge_data=True):
    """Delete all objects (except names in keep) and every action no kept object uses (clips with a fake user too),
    and purge orphan data. Fresh scene for a new build."""
    for o in list(bpy.data.objects):
        if o.name not in keep:
            bpy.data.objects.remove(o, do_unlink=True)
    for act in list(bpy.data.actions):
        if act.users - int(act.use_fake_user) <= 0:  # a kept object's action stays
            bpy.data.actions.remove(act)
    if purge_data:
        purge()


@_export
def purge():
    """Remove orphan data blocks recursively. Returns count."""
    try:
        return bpy.data.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    except TypeError:
        n = 0
        while True:
            k = bpy.data.orphans_purge()
            n += k
            if not k:
                return n


@_export
def select(objs=None, active=None, only=True):
    """Select object(s) (deselect others if only) and set active."""
    vl = bpy.context.view_layer
    if only:
        for o in vl.objects:
            o.select_set(False)
    obs = _objs(objs)
    for o in obs:
        o.select_set(True)
    if active or obs:
        vl.objects.active = obj(active) if active else obs[0]
    return obs


@_export
def join(objs, name=None):
    """Join mesh objects into the first one (uses bpy.ops with a safe context override)."""
    obs = _objs(objs)
    if len(obs) < 2:
        return obs[0] if obs else None
    tgt = obs[0]
    with bpy.context.temp_override(active_object=tgt, object=tgt, selected_objects=obs, selected_editable_objects=obs):
        bpy.ops.object.join()
    if name:
        tgt.name = name
    return tgt


# ---------------------------------------------------------------- mesh editing

@_export
@contextlib.contextmanager
def bm(o, normals=True):
    """`with vb.bm(obj) as b:` edit mesh data with bmesh in object mode; written back on exit."""
    o = obj(o)
    me = o.data
    if o.mode == "EDIT":
        b = bmesh.from_edit_mesh(me)
        yield b
        bmesh.update_edit_mesh(me)
        return
    b = bmesh.new()
    b.from_mesh(me)
    try:
        yield b
        if normals:
            b.normal_update()
        b.to_mesh(me)
        me.update()
    finally:
        b.free()


@_export
@contextlib.contextmanager
def edit(o):
    """`with vb.edit(obj):` enter edit mode for bpy.ops.mesh.* (restores object mode)."""
    o = obj(o)
    select(o)
    ovr = compat.view3d_override() or {}
    with bpy.context.temp_override(active_object=o, object=o, **ovr):
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            yield o
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")


@_export
@contextlib.contextmanager
def ctx(**kw):
    """`with vb.ctx():` run bpy.ops with a 3D-viewport context (GUI) + optional overrides."""
    ovr = (compat.view3d_override() or {}) if compat.has_window() else {}
    ovr.update(kw)
    with bpy.context.temp_override(**ovr):
        yield


# ---------------------------------------------------------------- animation

@_export
def animate(target, path, keys, interp=None, index=-1, action=None):
    """Keyframes in one call: vb.animate(obj,'location',{1:(0,0,0),60:(0,0,3)}, interp='LINEAR').
    target: any datablock/struct; path may be nested ('data.energy', 'modifiers["Bevel"].width',
    'nodes["Emission"].inputs[1].default_value' on a node tree). Values per frame are assigned then keyed.
    rotation_euler values are degrees. action='Crate_Open': create or reuse that action, make it the target's active
    action (slot included), keep it with a fake user, then key into it (one call per clip: jointed props use
    <Asset>_<Clip> on SKEL_<Asset>)."""
    tgt = obj(target) if isinstance(target, str) else target
    if action is not None:
        act = bpy.data.actions.get(action) or bpy.data.actions.new(action)
        act.use_fake_user = True
        compat.assign_action(tgt.id_data, act)
    if "." in path or "[" in path:
        owner_path, _, prop = path.rpartition(".")
        owner = tgt.path_resolve(owner_path) if owner_path else tgt
    else:
        owner, prop = tgt, path
    for f, v in sorted(keys.items()):
        cur = getattr(owner, prop)
        if hasattr(cur, "__len__") and not isinstance(cur, str) and isinstance(v, (int, float)):
            v = (v,) * len(cur)
        if prop in ("rotation_euler",) and v is not None:
            v = tuple(math.radians(a) for a in v)
        setattr(owner, prop, v)
        owner.keyframe_insert(prop, frame=f, index=index)
    if interp:
        idb = owner.id_data
        for fc in compat.id_fcurves(idb):
            if fc.data_path.endswith(prop):
                for kp in fc.keyframe_points:
                    kp.interpolation = interp.upper()
    return owner


@_export
def fcurves(target):
    """F-Curves of an object/datablock (works with 5.x slotted actions)."""
    return compat.id_fcurves(obj(target) if isinstance(target, str) else target)


@_export
def channelbag(target, ensure=True):
    """The 5.x channelbag (fcurves/groups) for target's action slot."""
    t = obj(target) if isinstance(target, str) else target
    ad = t.animation_data
    if ad is None or ad.action is None:
        raise ValueError(f"{t.name} has no action (insert a key first)")
    from bpy_extras import anim_utils
    act, slot = ad.action, ad.action_slot
    if ensure and hasattr(anim_utils, "action_ensure_channelbag_for_slot"):
        return anim_utils.action_ensure_channelbag_for_slot(act, slot)
    bag = anim_utils.action_get_channelbag_for_slot(act, slot) if hasattr(anim_utils, "action_get_channelbag_for_slot") else None
    if bag is None and ensure:  # 4.4/4.5: create layer/strip/channelbag manually
        layer = act.layers[0] if act.layers else act.layers.new("Layer")
        strip = layer.strips[0] if layer.strips else layer.strips.new(type="KEYFRAME")
        bag = strip.channelbag(slot, ensure=True)
    return bag


@_export
def frames(start=None, end=None, fps=None, current=None):
    """Set scene frame range / fps / current frame."""
    sc = bpy.context.scene
    if start is not None:
        sc.frame_start = start
    if end is not None:
        sc.frame_end = end
    if fps is not None:
        sc.render.fps = fps
    if current is not None:
        sc.frame_set(current)
    return (sc.frame_start, sc.frame_end, sc.render.fps)


# ---------------------------------------------------------------- render / io

@_export
def engine(name="EEVEE", samples=None, res=None, pct=None, denoise=None, gpu=None):
    """Set render engine (EEVEE|CYCLES|WORKBENCH; 4.x/5.x ids handled) + samples, res=(w,h), pct.
    Cycles uses the best GPU backend automatically; gpu=False forces the CPU."""
    sc = bpy.context.scene
    sc.render.engine = compat.engine_id(name)
    e = sc.render.engine
    if samples is not None:
        if e == "CYCLES":
            sc.cycles.samples = samples
        elif "EEVEE" in e:
            sc.eevee.taa_render_samples = samples
    if denoise is not None and e == "CYCLES":
        sc.cycles.use_denoising = denoise
    if e == "CYCLES":  # gpu=None: GPU when a backend is available; the backend is really enabled (gpu.setup)
        from . import gpu as _gpu
        _gpu.use_gpu(sc, gpu is not False)
    if res:
        sc.render.resolution_x, sc.render.resolution_y = res
    if pct:
        sc.render.resolution_percentage = pct
    return e


@_export
def render(path=None, engine=None, samples=None, res=None, pct=None, camera=None, animation=False):
    """Render still (or animation) to path (default temp PNG). Returns the file path.
    engine/samples/res/pct/camera are one-off overrides, restored afterwards (use vb.engine() to change the scene)."""
    import tempfile
    import time
    sc = bpy.context.scene
    r = sc.render
    saved = [(r, "engine", r.engine), (r, "resolution_x", r.resolution_x), (r, "resolution_y", r.resolution_y),
             (r, "resolution_percentage", r.resolution_percentage), (r, "filepath", r.filepath), (sc, "camera", sc.camera),
             (sc.eevee, "taa_render_samples", sc.eevee.taa_render_samples)]
    if hasattr(sc, "cycles"):
        saved.append((sc.cycles, "samples", sc.cycles.samples))
    imf = r.image_settings
    if not animation:
        if hasattr(imf, "media_type"):
            saved.append((imf, "media_type", imf.media_type))
        saved.append((imf, "file_format", imf.file_format))
    try:
        if engine or samples or res or pct:
            globals()["engine"](engine or r.engine, samples=samples, res=res, pct=pct)
        if camera:
            sc.camera = obj(camera)
        if sc.camera is None:
            raise RuntimeError("no active camera: vb.camera(loc, target)")
        path = bpy.path.abspath(path or os.path.join(tempfile.gettempdir(), "vibeblend_render.png"))
        r.filepath = path
        ext = os.path.splitext(path)[1].lower()
        fmt = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".exr": "OPEN_EXR", ".webp": "WEBP", ".tif": "TIFF", ".tiff": "TIFF"}.get(ext)
        if fmt and not animation:
            try:
                if hasattr(imf, "media_type"):
                    imf.media_type = "IMAGE"
                imf.file_format = fmt
            except Exception:
                pass
        t = time.time()
        try:
            bpy.ops.render.render(write_still=not animation, animation=animation)
        except RuntimeError as e:
            if "OpenImageDenoise" not in str(e) or not getattr(sc, "cycles", None) or not sc.cycles.use_denoising:
                raise
            # some Linux distro builds ship Cycles without OIDN: render without denoising
            saved.append((sc.cycles, "use_denoising", True))
            sc.cycles.use_denoising = False
            print("note: this Blender has no OpenImageDenoise - rendered without denoising")
            bpy.ops.render.render(write_still=not animation, animation=animation)
        msg = f"rendered {r.engine} {r.resolution_x}x{r.resolution_y}@{r.resolution_percentage}% in {time.time() - t:.1f}s"
        if not animation and os.path.splitext(path)[1].lower() in (".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"):
            try:
                from . import frameinfo
                msg += "\n" + frameinfo.image_stats_file(path)
            except Exception:
                pass
        print(msg)
    finally:
        for owner, attr, val in reversed(saved):
            try:
                if getattr(owner, attr) != val:
                    setattr(owner, attr, val)
            except Exception:
                pass
    return path


# ---------------------------------------------------------------- add-on development

@_export
def reload_addon(name):
    """Reload an add-on / extension after editing its files: disable, drop its modules, enable again.
    name: module name or a unique part of it (also 'bl_ext.user_default.my_ext'). Returns a status line."""
    import sys
    import addon_utils
    bpy.utils.refresh_script_paths()  # picks up add-on folders created after startup
    import io
    with contextlib.redirect_stdout(io.StringIO()):  # "reloading addon meta-data ..." chatter
        mods = [m.__name__ for m in addon_utils.modules(refresh=True)]
    hit = [m for m in mods if m == name] or [m for m in mods if m.split(".")[-1] == name] or [m for m in mods if name in m]
    if len(hit) != 1:
        import difflib
        close = hit or difflib.get_close_matches(name, mods, 5, 0.4)
        raise ValueError(f"add-on {name!r} " + ("is ambiguous: " if hit else "not found. close: ") + ", ".join(close[:8]))
    mod = hit[0]
    with contextlib.redirect_stdout(io.StringIO()):
        info = next((m for m in addon_utils.modules() if m.__name__ == mod), None)
    f = getattr(info, "__file__", "") or ""
    if f:  # stale .pyc can survive same-second, same-size edits: drop the add-on's bytecode cache
        root = os.path.dirname(f)
        stem = os.path.splitext(os.path.basename(f))[0]
        if stem == "__init__":  # package: every __pycache__ below it
            caches, pat = [dp for dp, _d, _f in os.walk(root) if os.path.basename(dp) == "__pycache__"], ""
        else:
            caches, pat = [os.path.join(root, "__pycache__")], stem + "."
        for c in caches:
            for x in os.listdir(c) if os.path.isdir(c) else []:
                if x.startswith(pat):
                    with contextlib.suppress(OSError):
                        os.remove(os.path.join(c, x))
    import importlib
    importlib.invalidate_caches()
    was = addon_utils.check(mod)[1]
    if was:
        addon_utils.disable(mod, default_set=False)
    for k in [k for k in sys.modules if k == mod or k.startswith(mod + ".")]:
        del sys.modules[k]
    m = addon_utils.enable(mod, default_set=True, handle_error=None)
    if m is None:
        raise RuntimeError(f"enabling {mod} failed (see printed traceback)")
    return f"reloaded {mod}" + ("" if was else " (was disabled, now enabled)")


# ---------------------------------------------------------------- Poly Haven (free CC0 assets)

@_export
def ph_search(query="", type="hdri", limit=8, category=None):
    """Search Poly Haven (CC0): type hdri|texture|model. Returns 'id  Name  [categories]' lines."""
    from . import assets
    return assets.search_text(query, type, limit, category)


@_export
def ph_hdri(query="studio", res="2k", strength=1.0, rotation=0.0):
    """Download a Poly Haven HDRI (id or search words) and light the world with it. Returns the asset id."""
    from . import assets
    aid, path = assets.hdri_file(query, res)
    world(hdri=path, strength=strength, rotation=rotation)
    return aid


@_export
def ph_texture(query, material=None, res="1k", scale=1.0, objs=None, displacement=False, projection="box"):
    """PBR material from a Poly Haven texture (id or search words): color, roughness, normal, metal
    (+ displacement) with correct color spaces. projection='box' (default): real-world tile size, no UVs
    needed; 'uv': uses the UV map (scale = repeats). Assigns to objs if given. Returns the material."""
    from . import assets
    aid, maps = assets.texture_files(query, res, displacement)
    name = material or aid
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    if not compat.IS5 and not m.use_nodes:
        m.use_nodes = True
    box = projection.lower() == "box"
    tile = assets.tile_size_m(aid) if box else None
    sx, sy = ((1 / tile[0], 1 / tile[1]) if tile else (1.0, 1.0))
    sx, sy = sx * scale, sy * scale
    lines = ["tc = TexCoord", f"map = Mapping; Scale=({sx:.4g},{sy:.4g},{sx:.4g})",
             ("tc.Object" if box else "tc.UV") + " > map.Vector",
             "col = TexImage", "map.Vector > col.Vector", "col.Color > bsdf.Base Color"]
    if "rough" in maps:
        lines += ["rough = TexImage", "map.Vector > rough.Vector", "rough.Color > bsdf.Roughness"]
    if "metal" in maps:
        lines += ["metal = TexImage", "map.Vector > metal.Vector", "metal.Color > bsdf.Metallic"]
    if "normal" in maps:
        lines += ["nor = TexImage", "nmap = NormalMap", "map.Vector > nor.Vector", "nor.Color > nmap.Color",
                  "nmap.Normal > bsdf.Normal"]
    if "disp" in maps:
        lines += ["disp = TexImage", "dnode = Displacement; Scale=0.05", "map.Vector > disp.Vector",
                  "disp.Color > dnode.Height", "dnode.Displacement > out.Displacement"]
    shader(m, "\n".join(lines))
    nt = m.node_tree
    for node, role in (("col", "color"), ("rough", "rough"), ("metal", "metal"), ("nor", "normal"), ("disp", "disp")):
        if role in maps:
            n = nt.nodes[node]
            n.image = assets.load_image(maps[role], non_color=role != "color")
            if box:
                n.projection = "BOX"
                n.projection_blend = 0.2
    if objs is not None:
        assign(objs, m)
    print(f"{m.name}: {', '.join(maps)}" + (f"; tile {tile[0]:.2g}x{tile[1]:.2g}m box-projected" if tile else ""))
    return m


@_export
def ph_model(query, res="1k", loc=None, coll=None):
    """Import a Poly Haven model (id or search words) as glTF into its own collection. Returns the objects."""
    from . import assets
    aid, path = assets.model_file(query, res)
    new = import_file(path)
    c = collection(coll or aid)
    move(new, c)
    if loc is not None:
        for o in new:
            if o.parent is None:
                o.location = Vector(o.location) + Vector(loc)
    return new


@_export
def check(objs=None):
    """Scene doctor as text: floating / sunk / intersecting objects, parts that touch nothing, loose pieces inside
    one mesh, coplanar faces of two objects (z-fighting), negative or non-uniform scale under BEVEL etc., missing
    light / camera / materials, unit mistakes - each with a fix. objs limits the check."""
    from . import doctor
    return doctor.check(objs)


@_export
def intend(objs, *kinds):
    """Mark what is deliberate so vb.check stops flagging it (custom property vb_ok, children inherit it).
    Kinds: 'overlap' hides intersects / bbox-overlaps, overlapping copies and sinks into a floor; 'float' hides floats,
    touches nothing and loose pieces; 'inside' hides 'is inside ... (hidden?)'. The full vb.check lists what it skipped
    in a note. No kinds clears the mark. One line."""
    ks = sorted({str(k).lower() for k in kinds})
    from .doctor import INTENTS
    for k in ks:
        if k not in INTENTS:
            raise ValueError(f"intend: unknown kind {k!r}; kinds: {', '.join(INTENTS)}")
    os_ = _objs(objs)
    if not os_:
        return "intend: no objects match"
    names = ", ".join(o.name for o in os_[:4]) + (f" +{len(os_) - 4}" if len(os_) > 4 else "")
    for o in os_:
        if ks:
            o["vb_ok"] = ",".join(ks)
        elif "vb_ok" in o:
            del o["vb_ok"]
    if not ks:
        return f"intend {names}: cleared"
    again = repr(os_[0].name) if len(os_) == 1 else repr([o.name for o in os_])
    return (f"intend {names}: {', '.join(ks)} (vb.check skips {'it' if len(os_) == 1 else 'them'}; "
            f"vb.intend({again}) clears)")


@_export
def frame(camera=None, subject=None):
    """Composition check as text (no render): objects in frame / cut off / outside, subject fill, margins, hints;
    objects at least half hidden behind others name what hides them.
    subject: names/globs to treat as the subject (default: everything except background planes/walls)."""
    from . import frameinfo
    return frameinfo.frame_report(camera, subject)


@_export
def photo_compare(image, target=None, camera=None, bands=5, out=None):
    """Compare a render from a camera with a reference photo or concept image (PNG/JPG), as numbers: silhouette
    IoU, centre drift, aspect, width per band (top to bottom) and colour statistics, plus an overlay and a side-by-side
    image. The camera must match the photo (lens, angle); a cut-out PNG with alpha gives the cleanest mask.
    target: names/globs/objects (default: all visible geometry); camera: object or name (default: scene camera);
    out: folder for the images (default: temp/vibeblend/photo_compare). At most 5 lines; errors are one line."""
    from . import photocompare
    return photocompare.compare(image, target, camera, bands, out)


@_export
def pick(x, y):
    """What is at a point of the last rendered view? x, y in 0..1 from the top left of that image (use the
    @(x%,y%) positions of view(shading='id') / 100). Returns 'Body face 12 mat Red at (0.10, -0.50, 0.30) m'
    (face of the evaluated mesh, modifiers applied) or 'nothing at (x, y)'. Single views rendered by the view tool
    only: not after quad, sheet or frames, not the GUI offscreen path, not through a scene camera that is no camera."""
    from . import capture
    L = capture.LAST
    if not L:
        return "no single rendered view to pick from; call view first (not quad/sheet/frames)"
    w, h = L["w"], L["h"]
    sx, sy = (x - 0.5) * 2, (0.5 - y) * 2
    m = L["matrix"]
    if L["sensor_fit"] == "VERTICAL":
        span_h = math.tan(L["angle"] / 2) if L["type"] == "PERSP" else L["ortho_scale"] / 2
        span_w = span_h * w / h
    else:
        span_w = math.tan(L["angle"] / 2) if L["type"] == "PERSP" else L["ortho_scale"] / 2
        span_h = span_w * h / w
    if L["type"] == "PERSP":
        origin = m.translation.copy()
        direction = m.to_3x3() @ Vector((sx * span_w, sy * span_h, -1.0))
    else:
        origin = m @ Vector((sx * span_w, sy * span_h, 0.0))
        direction = m.to_3x3() @ Vector((0.0, 0.0, -1.0))
    dg = bpy.context.evaluated_depsgraph_get()
    hit, loc, _n, idx, obj, _m = bpy.context.scene.ray_cast(dg, origin, direction.normalized())
    if not hit:
        return f"nothing at ({x:.2f}, {y:.2f})"
    obj = obj.original
    at = f"at ({loc.x:.2f}, {loc.y:.2f}, {loc.z:.2f}) m"
    mi = 0
    if obj.type == "MESH" and idx >= 0:  # the face index is one of the evaluated mesh (Subdivision, Mirror, ...)
        polys = obj.evaluated_get(dg).data.polygons
        if idx >= len(polys):
            return f"{obj.name} face {idx} (not in its evaluated mesh) {at}"
        mi = polys[idx].material_index
    mat = obj.material_slots[mi].material if mi < len(obj.material_slots) else None
    return f"{obj.name} face {idx} mat {mat.name if mat else '-'} {at}"


@_export
def import_file(path, **kw):
    """Import .obj .fbx .glb/.gltf .stl .ply .usd* .abc .svg .dae(4.x). Returns the new objects."""
    p = bpy.path.abspath(path)
    ext = os.path.splitext(p)[1].lower()
    before = set(bpy.data.objects.keys())
    ops = {".obj": bpy.ops.wm.obj_import, ".stl": bpy.ops.wm.stl_import, ".ply": bpy.ops.wm.ply_import,
           ".fbx": bpy.ops.import_scene.fbx, ".glb": bpy.ops.import_scene.gltf, ".gltf": bpy.ops.import_scene.gltf,
           ".usd": bpy.ops.wm.usd_import, ".usda": bpy.ops.wm.usd_import, ".usdc": bpy.ops.wm.usd_import, ".usdz": bpy.ops.wm.usd_import,
           ".abc": bpy.ops.wm.alembic_import, ".svg": bpy.ops.import_curve.svg}
    if ext not in ops:
        raise ValueError(f"unsupported extension {ext}")
    with ctx():
        ops[ext](filepath=p, **kw)
    return [bpy.data.objects[n] for n in bpy.data.objects.keys() if n not in before]


@_export
def export(path, objs=None, **kw):
    """Export scene or given objects by extension (.glb .gltf .fbx .obj .stl .ply .usd*)."""
    p = bpy.path.abspath(path)
    ext = os.path.splitext(p)[1].lower()
    sel = objs is not None
    if sel:
        select(objs)
    with ctx():
        if ext in (".glb", ".gltf"):
            bpy.ops.export_scene.gltf(filepath=p, use_selection=sel, export_format="GLB" if ext == ".glb" else "GLTF_SEPARATE", **kw)
        elif ext == ".fbx":
            bpy.ops.export_scene.fbx(filepath=p, use_selection=sel, **kw)
        elif ext == ".obj":
            bpy.ops.wm.obj_export(filepath=p, export_selected_objects=sel, **kw)
        elif ext == ".stl":
            bpy.ops.wm.stl_export(filepath=p, export_selected_objects=sel, **kw)
        elif ext == ".ply":
            bpy.ops.wm.ply_export(filepath=p, export_selected_objects=sel, **kw)
        elif ext.startswith(".usd"):
            bpy.ops.wm.usd_export(filepath=p, selected_objects_only=sel, **kw)
        else:
            raise ValueError(f"unsupported extension {ext}")
    return p


@_export
def save(path=None, copy=False):
    """Save the .blend (to path, or current file)."""
    if path:
        bpy.ops.wm.save_as_mainfile(filepath=bpy.path.abspath(path), copy=copy)
    else:
        if not bpy.data.filepath:
            raise RuntimeError("file never saved: vb.save('/path/file.blend')")
        bpy.ops.wm.save_mainfile()
    return bpy.data.filepath if not copy else path


@_export
def info(o):
    """Detailed text about an object (same as inspect)."""
    from . import sceneinfo
    return sceneinfo.object_detail(obj(o))


# ---------------------------------------------------------------- recipes

@_export
def studio(target=None, key=1000, fill=400, rim=600, floor=True, cam=True, bg="#1a1a1a"):
    """Quick 3-point light studio around target (object/point/None=all objects except ground planes):
    key/fill/rim area lights, a floor plane (an existing ground under the subject is re-used) and camera.
    Returns dict of the objects.
    key/fill/rim are watts for a ~4 m subject; they scale with the subject's size so exposure stays the same."""
    from mathutils import Vector as V
    from . import frameinfo
    every = [o for o in bpy.context.scene.objects if o.type in ("MESH", "CURVE", "FONT") and o.visible_get()]
    subj = frameinfo.subject_objects(every)  # without ground planes / backdrops
    if target is None:
        obs = subj
        if obs:
            mns, mxs = zip(*(bbox(o) for o in obs))
            mn = V(tuple(min(m[i] for m in mns) for i in range(3)))
            mx = V(tuple(max(m[i] for m in mxs) for i in range(3)))
        else:
            mn, mx = V((-1, -1, 0)), V((1, 1, 2))
    else:
        mn, mx = bbox(target) if not isinstance(target, (tuple, list)) else (V(target), V(target))
    c = (mn + mx) / 2
    r = max((mx - mn).length / 2, 0.5)
    k = (r / 1.95) ** 2  # lights sit at distances proportional to r: keep the irradiance at the subject constant
    out = {}
    out["key"] = light("AREA", key * k, loc=c + V((r * 2.5, -r * 2.5, r * 2.5)), target=c, size=r * 1.5, name="Key")
    out["fill"] = light("AREA", fill * k, loc=c + V((-r * 3, -r * 1.5, r * 1.5)), target=c, size=r * 2, name="Fill")
    out["rim"] = light("AREA", rim * k, loc=c + V((0, r * 3, r * 2.5)), target=c, size=r, name="Rim")
    if floor:  # re-use a ground that already sits at the subject's base (no coplanar duplicate, no z-fighting)
        def flat_base(g):
            a, b = bbox(g)
            return ((b.z - a.z) <= 0.01 * max(b.x - a.x, b.y - a.y) and abs(b.z - mn.z) <= 0.02 * r + 1e-3
                    and a.x <= c.x <= b.x and a.y <= c.y <= b.y)
        base = [g for g in every if flat_base(g)]
        if base:
            out["floor"] = base[0]
        else:
            out["floor"] = mesh("plane", "Floor", size=r * 20, loc=(c.x, c.y, mn.z), mat=mat("Floor", color="#808080", rough=0.6))
    if cam:
        out["camera"] = camera(loc=c + V((r * 3.2, -r * 3.2, r * 2.0)), target=c, lens=50)
    if bg:
        world(bg, strength=1.0)
    return out


@_export
def frame_camera(cam=None, objs=None, margin=1.15):
    """Move camera along its view axis so the objects fill the frame (default: all visible meshes except
    ground planes/backdrops). Creates a camera (3/4 view) if the scene has none. Check with vb.frame()."""
    sc = bpy.context.scene
    c = obj(cam) if cam else sc.camera
    if objs:
        obs = _objs(objs)
    else:
        from . import frameinfo  # default: everything except ground planes / backdrops
        obs = frameinfo.subject_objects(o for o in sc.objects if o.type in ("MESH", "CURVE", "FONT") and o.visible_get())
    if not obs:
        return c
    pts = []
    for o in obs:
        mn, mx = bbox(o)
        pts += [Vector((x, y, z)) for x in (mn.x, mx.x) for y in (mn.y, mx.y) for z in (mn.z, mx.z)]
    center = sum(pts, Vector()) / len(pts)
    if c is None:  # no scene camera yet: create one with a 3/4 view, fitted below
        c = camera(tuple(center + Vector((1, -1, 0.75)) * 10), None)
    look_at(c, center)
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    co, scale = c.camera_fit_coords(dg, [v for p in pts for v in p])
    if c.data.type == "ORTHO":
        c.data.ortho_scale = scale * margin
        c.location = co
    else:
        d = (co - center)
        c.location = center + d * margin
    return c


# ---------------------------------------------------------------- help

DSL_HELP = _dsl.__doc__


@_export
def help(name=None):
    """vb.help() lists helpers; vb.help('mat') shows one; vb.help('dsl') shows the node DSL."""
    import inspect
    if name == "dsl":
        return DSL_HELP
    g = globals()
    if name:
        fn = g.get(name)
        if fn is None:
            import difflib
            near = difflib.get_close_matches(name, __all__, n=3, cutoff=0.5)
            return f"no vb.{name}" + (f" (did you mean: {', '.join(near)})" if near else "")
        try:
            sig = str(inspect.signature(fn))
        except (TypeError, ValueError):
            sig = "(...)"
        return f"vb.{name}{sig}\n{inspect.getdoc(fn)}" + _step_params_help(name)
    lines = []
    for n in __all__:
        fn = g[n]
        doc = (inspect.getdoc(fn) or "").split("\n")[0]
        try:
            sig = str(inspect.signature(fn))
        except (TypeError, ValueError):
            sig = "(...)"
        if len(sig) > 70:
            sig = sig[:67] + "...)"
        lines.append(f"{n}{sig}: {doc}")
    return "\n".join(lines)


def _step_params_help(name):
    """For a pipeline step: its params with defaults, from the step register (what the step accepts and keeps)."""
    try:
        from .game import step as _step
    except ImportError:
        return ""
    cls = _step.REGISTRY.get({"export_game": "export"}.get(name, name))
    if cls is None or not cls.params:
        return ""
    return ("\nparams (kept for repeats; also asset config): "
            + ", ".join(f"{k}={v!r}" for k, v in cls.params.items()))


# game-asset pipeline commands (game/api.py) as vb.* -------------------------------------------------
def _export_game_api():
    from .game import api as _api
    for _n in _api.__all__:
        globals()[_n] = getattr(_api, _n)
        if _n not in __all__:
            __all__.append(_n)


_export_game_api()
